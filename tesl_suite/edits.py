"""Edit existing mod items in place: cards, decks, avatars, card backs, boards, music tracks.

An edit keeps the item's slug, file and game id (decks, stories, modes and saved collections that refer to it keep working);
only the fields given change, the rest stay. A new name changes the name shown in the game, not the id. Every edit is one
undo step (tesl_suite.fsutil). The creators' own helpers (art import, crops, textures, OGG conversion) are reused.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from .fsutil import atomic_write
from .mods import (RULE_FIELDS, _original_cards, _set_attr, collectible, deck_art, deck_rules, find_card, import_art, mod_dir,
                   read_mod)


def _card_file(mod_id: str, card: str) -> Path:
    from .mods import slugify
    root = mod_dir(mod_id) / "cards"
    for p in (root / f"{card}.json", root / f"{slugify(card)}.json"):
        if p.is_file():
            return p
    for p in root.glob("*.json") if root.is_dir() else []:
        c = json.loads(p.read_text(encoding="utf-8"))
        if str(c["ResourceId"]["Id"]) == str(card) or (c.get("Name") or "").lower() == str(card).lower():
            return p
    from .changes import change_file          # an original card this mod changes in place (tesl_suite.changes)
    changed = change_file(mod_id, card)
    if changed is not None:
        return changed
    raise ValueError(f"{mod_id} has no card '{card}'")


def edit_card(game, mod_id: str, card: str, name: str | None = None, cost=None, attack=None, health=None, text: str | None = None,
              rarity: str | None = None, unique: bool | None = None, art: str | None = None, rules_from: str | None = None,
              abilities: list | None = None, keywords: dict | None = None, arena: bool | None = None, attributes=None, types=None) -> dict:
    read_mod(mod_id)
    path = _card_file(mod_id, card)
    c = json.loads(path.read_text(encoding="utf-8"))
    slug = c["ResourceId"]["UniqueName"]
    old_name = c.get("Name")
    from .mods import set_subtypes
    type_notes = set_subtypes(c, attributes, types)   # FRG-39: refused names change nothing
    if name:
        c["Name"] = name
    for attr, value in (("ManaCost", cost), ("Attack", attack), ("MaxHealth", health)):
        if value not in (None, ""):
            _set_attr(c, attr, int(value))
    if rarity:
        c["Rarity"] = rarity
    if unique is not None:
        c["Unique"] = bool(unique)
        c["MaxCopies"] = 1 if unique else 3
    if arena is not None:                     # False: this card stays out of Solo and Versus Arena drafts
        c["InvalidArenaPick"] = not (arena is True or str(arena).lower() in ("1", "true", "yes", "on"))
    notes, borrowed_text = type_notes, False
    if rules_from or abilities is not None or keywords:
        from . import rules
        originals = _original_cards(game)
        meta = c.get("_mod") or {}
        new_rules = bool(rules_from) or abilities is not None    # keywords alone keep the card's rules and its text
        if new_rules:
            base = find_card(game, str(meta.get("rules_template") or meta.get("template") or c["ResourceId"]["Id"]), originals)   # rules_template: the voice moved to another card
            for field in RULE_FIELDS:        # start again from the template's rules, then apply the new ones
                if field in base:
                    c[field] = copy.deepcopy(base[field])
            c["MechanicsEntries"] = copy.deepcopy(base.get("MechanicsEntries") or [])
            rules.copy_rule_attrs(c, base, flags=False)    # rules kept as attributes (Tenmar Swiftclaw's extra attack)
            old = None   # FRG-34: a flag goes only when the "rules from" source changes now and the old source had it
            if meta.get("rules_from"):
                try:
                    old = find_card(game, str(meta["rules_from"]), originals)
                except (KeyError, ValueError):
                    old = None               # unknown old source: keep every flag
            new = find_card(game, rules_from, originals) if rules_from else None
            if old and (new or {}).get("ResourceId") != old.get("ResourceId"):
                notes += rules.drop_source_flags(c, old, new)
        if rules_from:
            donor = find_card(game, rules_from, originals)
            for field in RULE_FIELDS:
                if field in donor:
                    c[field] = copy.deepcopy(donor[field])
            c["MechanicsEntries"] = copy.deepcopy(donor.get("MechanicsEntries") or [])
            notes += rules.copy_rule_attrs(c, donor)
            notes += rules.adapt_item_rules(c, donor)   # FRG-33: an item's rules on a creature: "the wielder" is this card
            if text is None:   # the borrowed text becomes the card's; a keyword turned on in this step adds its sentence to it
                from .mods import own_name_text
                text, n = own_name_text(c, donor.get("Description"), donor, name or c.get("Name"))   # FRG-41
                c["Description"] = text
                notes += n
                if donor.get("Definition") == "Item" and c.get("Definition") not in (None, "Item"):
                    text = c["Description"] = rules.item_text_for_card(text, name or c.get("Name"))
                borrowed_text = True
        if abilities is not None or keywords:
            composed = rules.compose(c, abilities, keywords, lambda ref: find_card(game, ref, originals))
            notes = notes + composed["notes"]
            if (text is None or borrowed_text) and composed["text"] is not None:
                text = composed["text"]
        if new_rules:
            meta.update({"rules_from": rules_from, "abilities": abilities, "keywords": keywords})
        else:
            meta["keywords"] = {**(meta.get("keywords") or {}), **keywords}
        c["_mod"] = meta
    if text is not None:
        c["Description"] = text
    else:   # FRG-41: a card whose text names another card fixes itself when saved
        from .mods import kept_source_text
        kept = kept_source_text(dict(c, Name=old_name), _original_cards(game))
        if kept:
            c["Description"] = c["Description"].replace(kept["Name"], c["Name"])
            notes = notes + [f"Text: now names {c['Name']} where it named {kept['Name']}"]
        elif name and old_name and name != old_name and old_name in (c.get("Description") or ""):
            c["Description"] = c["Description"].replace(old_name, name)   # a renamed card keeps naming itself
    from . import rules as _rules     # FRG-47: a card made before 1.0.9 gets its learned-action text on any save
    originals_now = _original_cards(game)
    fixed = _rules.dynamic_text_repair(c, lambda ref: find_card(game, ref, originals_now), counters=True)
    if fixed:   # FRG-43: and the starting value of a counter those abilities use
        notes = notes + [f"Rules: {', '.join(fixed)}'s abilities now have what the game fills in for them (text, counters)"]
    art_info = import_art(Path(art), mod_dir(mod_id) / "art" / f"{slug}.png") if art else None
    atomic_write(path, json.dumps(c, indent=1, ensure_ascii=False))
    return {"mod": mod_id, "card": {"id": c["ResourceId"]["Id"], "slug": slug, "name": c["Name"], "text": c.get("Description"), "notes": notes},
            "art": art_info}


def edit_deck(game, mod_id: str, deck: str, name: str | None = None, cards_spec: str | list | None = None, art_card: str | None = None,
              description: str | None = None, combine: bool | None = None) -> dict:
    """combine: save an older deck that lists a card twice as it is, with its stored cards combined (every save without a new
    card list does this; the flag lets the app save when nothing else changed)."""
    from .mods import slugify
    read_mod(mod_id)
    path = mod_dir(mod_id) / "decks" / f"{slugify(deck)}.json"
    if not path.is_file():
        raise ValueError(f"{mod_id} has no deck '{deck}'")
    d = json.loads(path.read_text(encoding="utf-8"))
    originals = _original_cards(game)
    if name:
        d["name"] = name
    if description is not None:
        d["description"] = description
    if cards_spec:
        from .mods import deck_entries, merged_entries
        entries = []
        for card, count in merged_entries(deck_entries(game, cards_spec, originals)):
            if not collectible(card):
                raise ValueError(f"'{card['Name']}' is a token or other non-collectible card")
            entries.append({"id": card["ResourceId"]["Id"], "name": card["Name"], "count": count})
        problems = deck_rules([(find_card(game, str(e["id"]), originals), e["count"]) for e in entries])
        if problems:
            raise ValueError("Deck breaks the game's deck rules: " + "; ".join(problems))
        d["cards"] = entries
    else:
        # an older deck that lists a card twice: saving it combines the entries and keeps every copy
        from .mods import mod_cards_shared, merged_deck_cards
        combined = merged_deck_cards(d.get("cards", []))
        if len(combined) < len(d.get("cards", [])):
            own = {c["ResourceId"]["Id"]: c for c in mod_cards_shared(mod_id)}
            found = [(originals.get(e["id"]) or own.get(e["id"]), e["count"]) for e in combined]
            problems = deck_rules([(card, count) for card, count in found if card])
            if problems:
                raise ValueError("This deck lists a card more than once. Combined, it breaks the game's deck rules: " + "; ".join(problems)
                                 + ". Nothing was saved: fix its card list first.")
            d["cards"] = combined
    if art_card:
        art = find_card(game, art_card, originals)
        d["art_card"] = art["ResourceId"]["Id"]
        art_src = mod_dir(mod_id) / "art" / f"{art['ResourceId']['UniqueName']}.png"
        if art.get("_mod") and art_src.is_file():
            d["deck_art"] = deck_art(art_src, mod_dir(mod_id), path.stem)
        else:
            d.pop("deck_art", None)
    atomic_write(path, json.dumps(d, indent=1, ensure_ascii=False))
    return {"mod": mod_id, "deck": {**d, "total_cards": sum(e["count"] for e in d["cards"])}}


def _manifest_entry(module, key: str, mod_id: str, slug: str):
    manifest = module._read(mod_id)
    entry = next((e for e in manifest[key] if e["slug"] == slug or e.get("name", "").lower() == slug.lower()), None)
    if entry is None:
        raise ValueError(f"{mod_id} has no {key[:-1]} '{slug}'")
    return manifest, entry


def edit_avatar(mod_id: str, avatar: str, name: str | None = None, image: str | None = None, head: float | None = None, voice: str | None = None) -> dict:
    from . import avatars
    manifest, entry = _manifest_entry(avatars, "avatars", mod_id, avatar)
    if name:
        entry["name"] = name
    if voice is not None:
        if voice and voice not in {a["unique_name"] for a in avatars.original_avatars()}:
            raise ValueError(f"Unknown voice '{voice}'")
        if voice: entry["voice"] = voice
        else: entry.pop("voice", None)
    if image:
        files = avatars.crops(Path(image), mod_dir(mod_id) / "avatars", entry["slug"], head if head is not None else 0.22)
        entry.update({k: files[k] for k in ("image", "circle")})
    avatars._write(mod_id, manifest)
    return {"mod": mod_id, "avatar": entry}


def edit_cardback(mod_id: str, cardback: str, name: str | None = None, image: str | None = None, price: int | None = None,
                  unlock: str | None = None) -> dict:
    from . import cardbacks
    manifest, entry = _manifest_entry(cardbacks, "cardbacks", mod_id, cardback)
    if name:
        entry["name"] = name
    if price is not None:
        if int(price) < 0:
            raise ValueError("price must be 0 (free) or more gold")
        entry["price"] = int(price)
    if unlock is not None:
        if unlock: entry["unlock"] = unlock
        else: entry.pop("unlock", None)
    if image:
        root = mod_dir(mod_id) / "cardbacks"
        from .fsutil import inside
        face, store = inside(root, entry.get("image")), inside(root, entry.get("store"))
        if face is None or store is None:   # the old paths lead outside the mod: the new picture goes inside it, under the card back's name
            face, store = root / f"{entry['slug']}.png", root / f"{entry['slug']}-store.png"
            entry["image"], entry["store"] = face.name, store.name
        cardbacks.make_texture(Path(image), face, store)
    cardbacks._write(mod_id, manifest)
    return {"mod": mod_id, "cardback": entry}


def edit_board(mod_id: str, board: str, name: str | None = None, image: str | None = None, base: str | None = None, mode: str | None = None) -> dict:
    from . import boards
    manifest, entry = _manifest_entry(boards, "boards", mod_id, board)
    if image:   # re-paint through the creator under the board's own slug (keeps its edits), then keep its name
        old_name = entry["name"]
        boards.new_board(mod_id, entry["slug"], image, base or entry["base"], mode or entry["mode"])
        manifest, entry = _manifest_entry(boards, "boards", mod_id, entry["slug"])
        entry["name"] = name or old_name
    if name:
        entry["name"] = name
    if base:
        if base not in boards.BASES:
            raise ValueError(f"base must be one of {', '.join(boards.BASES)}")
        entry["base"] = base
    if mode:
        if mode not in ("rotation", "replace"):
            raise ValueError("mode must be rotation or replace")
        entry["mode"] = mode
    boards._write(mod_id, manifest)
    return {"mod": mod_id, "board": entry}


def edit_track(mod_id: str, track: str, name: str | None = None, file: str | None = None, contexts: list | None = None,
               mode: str | None = None, volume: float | None = None) -> dict:
    from . import music
    manifest, entry = _manifest_entry(music, "tracks", mod_id, track)
    if name:
        entry["name"] = name
    if contexts is not None:
        known = {c["context"] for c in music.contexts(mod_id)}
        bad = [c for c in contexts if c not in known and not c.startswith(("Board:", "Mode:"))]
        if bad or not contexts:
            raise ValueError(f"Unknown or no context(s): {bad}")
        entry["contexts"] = list(dict.fromkeys(contexts))
    if mode:
        if mode not in ("replace", "rotation"):
            raise ValueError("mode must be replace or rotation")
        entry["mode"] = mode
    if volume is not None:
        entry["volume"] = max(0.0, min(1.0, float(volume)))
    if file:
        from .fsutil import inside
        target = inside(mod_dir(mod_id) / "music", entry.get("file"))
        if target is None:   # the old path leads outside the mod: the new file goes inside it, under the track's name
            target = mod_dir(mod_id) / "music" / f"{entry['slug']}.ogg"
        seconds, dest = music._to_ogg(Path(file), target)
        entry["file"] = dest.name
    music._write(mod_id, manifest)
    return {"mod": mod_id, "track": entry}


KINDS = {"card": "edit_card", "deck": "edit_deck", "avatar": "edit_avatar", "cardback": "edit_cardback", "board": "edit_board", "track": "edit_track"}
NEEDS_GAME = {"card", "deck"}


def edit(game, mod_id: str, kind: str, item: str, fields: dict) -> dict:
    """Edit one item: kind card|deck|avatar|cardback|board|track, item = its slug (or name/id), fields = only what changes."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    fn = globals()[KINDS[kind]]
    fields = {k: v for k, v in (fields or {}).items() if v is not None and v != ""}
    return fn(game, mod_id, item, **fields) if kind in NEEDS_GAME else fn(mod_id, item, **fields)


"""Mod packages: new cards and decks in the game's original card JSON shape, art import, validation, enable/disable.

Layout of a mod folder (mods/<mod-id>/):
  mod.json             id, name, version, author, description
  cards/<slug>.json    one card in the original FullSerializer card JSON form (the shape of data/original-rules)
  art/<slug>.png       card art, square, imported at 1024 x 1024 (the original art size)
  decks/<slug>.json    {"name", "description", "art_card", "cards": [{"id", "name", "count"}]}
  changes/<slug>.json  an original card changed in place: a full copy keeping its id (tesl_suite.changes; offline only)
The offline engine loads enabled mods from deploy/active-mods.json at startup (OfflineMods.cs); no game file changes.
"""
from __future__ import annotations
from .fsutil import atomic_write, trash

import copy
import os
import datetime
import json
import re
from pathlib import Path

from .cards import load_sets
from .game import GameInstall, SUITE_ROOT

MODS = SUITE_ROOT / "mods"
DEPLOY = SUITE_ROOT / "deploy" / "active-mods.json"
ART_SIZE = 1024
RULE_FIELDS = ("TriggeredEffects", "Auras", "ActionPlayInformation", "ActivatedAbility", "PlayRequirements",
               "BetrayRequirements", "StrongHintRequirements", "PlayWeight", "HuntTypes", "UpgradesInto",
               "MobilizeRecruitId", "ArenaDraftSubtypes", "CardFxRelations", "AttackRequirements",
               "DynamicTextAssignments",   # FRG-38: text the game fills from the rules (Hannibal Traven's learned actions)
               "DefaultRareAttributes")    # FRG-43: counters the rules start from (College of Winterhold's starts at 1)
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "card"


def fnv32(text: str) -> int:
    h = 0x811C9DC5
    for b in text.encode("utf-8"):
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h - (1 << 32) if h & 0x80000000 else h


def mod_dir(mod_id: str) -> Path:
    if not isinstance(mod_id, str) or not ID_RE.match(mod_id):
        raise ValueError(f"invalid mod id: {mod_id!r}")
    return MODS / mod_id


def new_mod(mod_id: str, name: str, author: str = "", description: str = "") -> dict:
    if not ID_RE.match(mod_id):
        raise ValueError("Mod id: 2-41 lowercase letters, digits or '-', e.g. 'skyrim-heroes'.")
    root = mod_dir(mod_id)
    if (root / "mod.json").exists():
        raise FileExistsError(f"Mod already exists: {root}")
    for sub in ("cards", "art", "decks"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    meta = {"id": mod_id, "name": name, "version": "1.0.0", "author": author, "description": description,
            "format": 1, "created": datetime.date.today().isoformat()}
    atomic_write((root / "mod.json"), json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"mod": meta, "path": str(root)}


def read_mod(mod_id: str) -> dict:
    path = mod_dir(mod_id) / "mod.json"
    if not path.is_file():
        raise FileNotFoundError(f"No mod '{mod_id}' (run: tesl mod new {mod_id} --name ...)")
    return json.loads(path.read_text(encoding="utf-8"))


_ORIGINALS: dict = {}


def _original_cards(game: GameInstall) -> dict[int, dict]:
    sets = load_sets(game)
    if _ORIGINALS.get("sets") is not sets:
        _ORIGINALS.clear()
        _ORIGINALS["sets"] = sets
        _ORIGINALS["by_id"] = {c["ResourceId"]["Id"]: c for s in sets for c in s.get("Cards") or [] if c and c.get("ResourceId")}
    return _ORIGINALS["by_id"]


_CARD_FILES: dict = {}      # card file -> (size, mtime_ns, text, parsed)


def _card_entries(mod_id: str) -> list[tuple]:
    out = []
    for p in sorted((mod_dir(mod_id) / "cards").glob("*.json")):
        st = p.stat()
        hit = _CARD_FILES.get(str(p))
        if hit is None or hit[0] != st.st_size or hit[1] != st.st_mtime_ns:
            text = p.read_text(encoding="utf-8")
            hit = _CARD_FILES[str(p)] = (st.st_size, st.st_mtime_ns, text, json.loads(text))
        out.append(hit)
    return out


def mod_cards(mod_id: str) -> list[dict]:
    """A mod's cards as fresh copies you may change. Files are read only when they changed (size + modification time)."""
    return [json.loads(e[2]) for e in _card_entries(mod_id)]


def repair_cards(game: GameInstall, mod_id: str) -> list[str]:
    """FRG-47: give each card made before Forge 1.0.9 the text its borrowed abilities fill in (Hannibal Traven's learned
    actions), so the player doesn't have to remove and re-add the ability. Only the missing DynamicTextAssignments are
    added; rules and text stay. Not an undo step: it runs when the mod is opened, so an undo would only bring it back
    (and drop the redo steps). Returns a note per card fixed."""
    from . import fsutil, rules
    originals, notes = _original_cards(game), []
    for p in sorted((mod_dir(mod_id) / "cards").glob("*.json")):
        c = json.loads(p.read_text(encoding="utf-8"))
        if not (c.get("_mod") or {}).get("abilities") and not (c.get("_mod") or {}).get("rules_from"):
            continue
        fixed = rules.dynamic_text_repair(c, lambda ref: find_card(game, ref, originals))
        if fixed:
            fsutil._plain_write(p, json.dumps(c, indent=1, ensure_ascii=False), "utf-8")
            notes.append(f"{c['ResourceId'].get('UniqueName')}: the game now fills in the text of {', '.join(fixed)}'s abilities")
    return notes


def mod_cards_shared(mod_id: str) -> list[dict]:
    """The same cards without copying: shared, read-only (the way originals are shared). For lookups."""
    return [e[3] for e in _card_entries(mod_id)]


def all_mod_ids() -> list[str]:
    return sorted(p.parent.name for p in MODS.glob("*/mod.json") if ID_RE.match(p.parent.name)) if MODS.is_dir() else []


def find_card(game: GameInstall, ref: str, originals: dict[int, dict] | None = None) -> dict:
    """A card by id, exact name (collectible printing first) or 'mod:<mod>/<slug>'."""
    originals = originals if originals is not None else _original_cards(game)
    if re.fullmatch(r"-?\d+", ref.strip()):
        card = originals.get(int(ref))
        if card:
            return card
        for mid in all_mod_ids():
            for c in mod_cards_shared(mid):
                if c["ResourceId"]["Id"] == int(ref):
                    return c
    for mid in all_mod_ids():
        for c in mod_cards_shared(mid):
            if c["Name"].lower() == ref.strip().lower() or f"mod:{mid}/{c['ResourceId']['UniqueName']}" == ref.strip():
                return c
    named = [c for c in originals.values() if (c.get("Name") or "").lower() == ref.strip().lower()]
    if not named:
        raise KeyError(f"No card named '{ref}'")
    named.sort(key=lambda c: (not (c.get("Production") and c.get("ExportCode")), c["ResourceId"]["Id"]))
    return named[0]


def collectible(card: dict) -> bool:
    """Deck-legal: an original card with a deck export code (production), or any mod card."""
    return bool(card.get("Production") and card.get("ExportCode"))


ATTRIBUTES = ("Strength", "Intelligence", "Willpower", "Agility", "Endurance")
# FRG-39: the game's own lists (SPTESL CardSubtype / SubtypeUtils): creature types are Abomination..Wraith, categories
# Animal..Undead. A category comes with a type when every original creature of that type has it.
CREATURE_TYPES = (
    "Abomination", "Animated_Item", "Argonian", "Ash_Creature", "Atronach", "Automaton", "Ayelid", "Baliwog", "Beast", "Breton",
    "Centaur", "Chaurus", "Daedra", "Dark_Elf", "Defense", "Dragon", "Dreugh", "Dwemer", "Egg", "Elytra", "Fabricant", "Factotum",
    "Falmer", "Fish", "Fyr", "Gargoyle", "Giant", "Gnarl", "Goblin", "God", "Grummite", "Harpy", "High_Elf", "Insect", "Imp",
    "Imperial", "Khajiit", "Kwama", "Lurcher", "Mammoth", "Mantikora", "Minotaur", "Mudcrab", "Mummy", "Nereid", "Netch", "Nord",
    "Ogre", "Orc", "Pastry", "Portal", "Reachman", "Redguard", "Reptile", "Scalon", "Skeever", "Skeleton", "Spider", "Spirit",
    "Spriggan", "Trap", "Troll", "Vampire", "Wamasu", "Werewolf", "WillOTheWisp", "Wolf", "Wood_Elf", "Wraith")
TYPE_CATEGORIES = ("Animal", "MonsterHunterTarget", "Undead")
CATEGORIES_OF = {"Beast": ("Animal",), "Fish": ("Animal",), "Mammoth": ("Animal",), "Mudcrab": ("Animal",), "Netch": ("Animal",),
                 "Reptile": ("Animal",), "Spider": ("Animal",), "Wolf": ("Animal",), "Atronach": ("MonsterHunterTarget",),
                 "Daedra": ("MonsterHunterTarget",), "Mummy": ("MonsterHunterTarget", "Undead"), "Skeleton": ("MonsterHunterTarget", "Undead"),
                 "Spirit": ("MonsterHunterTarget", "Undead"), "Vampire": ("MonsterHunterTarget", "Undead")}
MAX_TYPES = 2   # no original creature has more than two types


def _names(value, allowed, what):
    """'Dark Elf, nord' or a list -> the game's names, in the game's order; unknown names are refused."""
    items = value if isinstance(value, (list, tuple)) else [x for x in re.split(r"[,;/]", str(value))]
    lookup = {a.lower().replace("_", "").replace(" ", ""): a for a in allowed}
    out = []
    for x in items:
        key = str(x).strip().lower().replace("_", "").replace(" ", "").replace("-", "")
        if not key:
            continue
        if key not in lookup:
            raise ValueError(f"unknown {what} '{str(x).strip()}' (the game has: {', '.join(a.replace('_', ' ') for a in allowed)})")
        if lookup[key] not in out:
            out.append(lookup[key])
    return sorted(out, key=allowed.index)


def _rules_name_card(card: dict, source: dict) -> bool:
    """True when the card's rules point at the source card itself (Brassilisk summons a Brassilisk): its name in the
    text then means that original card, not this one."""
    sid = str((source.get("ResourceId") or {}).get("Id"))
    return sid not in ("None", "0") and sid in json.dumps([card.get(f) for f in RULE_FIELDS])


def own_name_text(card: dict, text: str | None, source: dict | None, name: str | None) -> tuple[str | None, list[str]]:
    """FRG-41: text kept from another card (the template, or "rules from") names this card where it named that one."""
    old = (source or {}).get("Name")
    if not text or not old or not name or old == name or old not in text:
        return text, []
    if _rules_name_card(card, source):
        return text, [f"The text names {old}, and the rules use {old} itself, so the name was left; check the text"]
    return text.replace(old, name), []


def _source_card(ref, originals: dict) -> dict | None:
    if ref in (None, ""):
        return None
    try:
        return originals.get(int(ref))
    except (TypeError, ValueError):
        low = str(ref).strip().lower()
        return next((c for c in originals.values() if (c.get("Name") or "").lower() == low), None)


def kept_source_text(card: dict, originals: dict) -> dict | None:
    """FRG-41: the template or "rules from" card whose text this card still carries word for word, naming that card
    instead of this one (cards made before Forge 1.0.9); None when the text is the card's own."""
    meta, text, name = card.get("_mod") or {}, card.get("Description") or "", card.get("Name") or ""
    for ref in (meta.get("rules_from"), meta.get("template")):
        src = _source_card(ref, originals)
        if (src and src.get("Name") and src["Name"] != name and src["Name"] in text and text == (src.get("Description") or "")
                and not _rules_name_card(card, src)):
            return src
    return None


def set_subtypes(card: dict, attributes=None, types=None) -> list[str]:
    """FRG-39: a card's own attributes and creature types instead of the template's. attributes: one to three of the five,
    or 'neutral' / empty for a neutral card. types (creatures only): up to two creature types, or empty for none; the
    game's categories (Animal, Undead, the Monster Hunter's targets) follow the types. Other subtypes stay. Returns notes."""
    notes, subs = [], list(card.get("Subtypes") or [])
    if attributes is not None:
        items = [str(a).strip() for a in (attributes if isinstance(attributes, (list, tuple)) else re.split(r"[,;/]", str(attributes)))]
        neutral = [a for a in items if a.lower() in ("neutral", "none")]
        attrs = _names([a for a in items if a and a not in neutral], ATTRIBUTES, "attribute")
        if neutral and attrs:
            raise ValueError("a card is neutral or has attributes, not both")
        if len(attrs) > 3:
            raise ValueError(f"at most three attributes (the game's frames and deck rules know one, two or three): {', '.join(attrs)}")
        subs = (attrs or ["Neutral"]) + [s for s in subs if s not in ATTRIBUTES and s != "Neutral"]
        if len(attrs) == 3:
            notes.append("A three-attribute card: decks with three attributes need 75-100 cards and at least one such card")
    if types is not None:
        if card.get("Definition") != "Creature":
            raise ValueError(f"only creatures have creature types (this card is a {card.get('Definition') or 'card'})")
        chosen = [] if not isinstance(types, (list, tuple)) and str(types).strip().lower() == "none" else _names(types, CREATURE_TYPES, "creature type")
        if len(chosen) > MAX_TYPES:
            raise ValueError(f"at most {MAX_TYPES} creature types (as on the original cards): {', '.join(chosen)}")
        cats = [c for c in TYPE_CATEGORIES if any(c in CATEGORIES_OF.get(t, ()) for t in chosen)]
        colour = [s for s in subs if s in ATTRIBUTES or s == "Neutral"]
        rest = [s for s in subs if s not in colour and s not in CREATURE_TYPES and s not in TYPE_CATEGORIES]
        subs = colour + chosen + cats + rest
        if cats:
            label = {"Animal": "an animal", "Undead": "undead", "MonsterHunterTarget": "a target of cards that hunt monsters"}
            notes.append(f"Creature types {', '.join(t.replace('_', ' ') for t in chosen)}: also counts as " + " and ".join(label[c] for c in cats)
                         + ", as the original cards of that type do")
    if attributes is not None or types is not None:
        card["Subtypes"] = subs
    return notes


def deck_rules(cards: list[tuple[dict, int]]) -> list[str]:
    """TESL constructed-deck rules as the game client checks them (SparkleServices Inventory.Deck.UpdateValidity):
    50-70 cards with one or two attributes; three attributes need 75-100 cards and at least one three-attribute card
    (Houses/Alliances); at most 3 copies (1 if unique); collectible cards only. Neutral is not an attribute."""
    problems = []
    total = sum(n for _, n in cards)
    attrs = sorted({a for c, _ in cards for a in (c.get("Subtypes") or []) if a in ATTRIBUTES})
    tri = any(len([a for a in (c.get("Subtypes") or []) if a in ATTRIBUTES]) == 3 for c, _ in cards)
    if len(attrs) > 3:
        problems.append(f"{len(attrs)} attributes {attrs} (at most 3)")
    elif len(attrs) == 3:
        if total < 75 or total > 100:
            problems.append(f"three attributes {attrs} need 75-100 cards (has {total})")
        if not tri:
            problems.append(f"three attributes {attrs} need at least one three-attribute card")
    elif total < 50 or total > 70:
        problems.append(f"{total} cards (decks need 50-70)")
    for c, n in cards:
        limit = 1 if c.get("Unique") else int(c.get("MaxCopies") or 3)
        if n > limit:
            problems.append(f"{c['Name']} x{n} (limit {limit})")
        if not collectible(c):
            problems.append(f"{c['Name']} is not collectible (token)")
    return problems


def deck_art(src: Path, mod_root: Path, slug: str) -> dict:
    """The two crops original decks use: a 512x128 tile banner (deck lists) and a 256x512 portrait (deck view),
    centred on the upper part of the art where faces usually are."""
    from PIL import Image
    img = Image.open(src).convert("RGBA")
    w, h = img.size
    out = {}
    for kind, (tw, th), centre in (("tile", (512, 128), 0.38), ("large", (256, 512), 0.5)):
        scale = max(tw / w, th / h)
        rw, rh = round(w * scale), round(h * scale)
        r = img.resize((rw, rh), Image.LANCZOS)
        left = (rw - tw) // 2
        top = min(max(0, round(rh * centre - th / 2)), rh - th)
        dest = mod_root / "art" / f"{slug}-deck-{kind}.png"
        r.crop((left, top, left + tw, top + th)).save(dest)
        out[kind] = dest.name
    return out


def _set_attr(card: dict, name: str, value) -> None:
    for a in card.setdefault("EntityAttributes", []):
        if a.get("Name") == name:
            a["Value"] = value
            return
    card["EntityAttributes"].append({"Value": value, "Name": name, "$type": "SPTESL.IntAttribute"})


def import_art(src: Path, dest: Path) -> dict:
    """Square-crop (centre) and resize to the original 1024 x 1024 card-art size; PNG, alpha kept."""
    from PIL import Image
    img = Image.open(src)
    img = img.convert("RGBA") if img.mode not in ("RGB", "RGBA") else img
    w, h = img.size
    side = min(w, h)
    left, top = (w - side) // 2, (h - side) // 2
    img = img.crop((left, top, left + side, top + side)).resize((ART_SIZE, ART_SIZE), Image.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest)
    return {"source": str(src), "file": str(dest), "source_size": [w, h], "cropped_to": side, "size": [ART_SIZE, ART_SIZE]}


def new_card(game: GameInstall, mod_id: str, name: str, template: str, cost=None, attack=None, health=None,
             text: str | None = None, rarity: str | None = None, art: str | None = None, rules_from: str | None = None,
             no_rules: bool = False, unique: bool | None = None, abilities: list | None = None, keywords: dict | None = None,
             attributes=None, types=None) -> dict:
    """abilities/keywords: the no-code rule editor (tesl_suite.rules): abilities copied from any cards with their
    parameters changed, plus keyword toggles. When given, abilities replace the template's rules."""
    meta = read_mod(mod_id)
    originals = _original_cards(game)
    base = find_card(game, template, originals)
    card = copy.deepcopy(base)
    slug = slugify(name)
    path = mod_dir(mod_id) / "cards" / f"{slug}.json"
    if path.exists():
        raise FileExistsError(f"Card already exists in {mod_id}: {path.name}")
    taken = set(originals) | {c["ResourceId"]["Id"] for m in all_mod_ids() for c in mod_cards(m)}
    salt, cid = 0, fnv32(f"tesl-mod:{mod_id}/{slug}")
    while cid in taken or cid in (0, -1):
        salt += 1
        cid = fnv32(f"tesl-mod:{mod_id}/{slug}#{salt}")
    card["ResourceId"] = {"Id": cid, "UniqueName": slug, "CompletionType": "Complete"}
    card["Name"] = name
    card["NameKey"] = {"RawKey": f"mod.{mod_id}.{slug}.title"}
    card["DescriptionKey"] = {"RawKey": f"mod.{mod_id}.{slug}.text"}
    card["AdditionalSearchTokensKey"] = {"RawKey": ""}
    card["Image"] = f"Mods/{mod_id}/{slug}"
    card["Production"] = True
    card["ExportCode"] = "~" + format(cid & 0xFFFFFFFF, "x")
    card["AlternateOfCard"] = {"resourceId": 0}
    card["UpgradesInto"] = []
    card["DoubleCardReferences"] = []
    card["SeasonId"] = 0
    card["ContentPackIndex"] = 0
    card["IsPremiumOnly"] = False
    card["Source"] = "Normal"
    if rarity:
        card["Rarity"] = rarity
    if unique is not None:
        card["Unique"] = unique
        card["MaxCopies"] = 1 if unique else 3
    for attr, value in (("ManaCost", cost), ("Attack", attack), ("MaxHealth", health)):
        if value is not None:
            _set_attr(card, attr, int(value))
    type_notes = set_subtypes(card, attributes, types)   # FRG-39 (checked before anything is written)
    borrowed_text, item_notes = False, []
    if rules_from:
        donor = find_card(game, rules_from, originals)
        for field in RULE_FIELDS:
            if field in donor:
                card[field] = copy.deepcopy(donor[field])
        card["MechanicsEntries"] = copy.deepcopy(donor.get("MechanicsEntries") or [])   # tooltips follow the rules, not the template
        from .rules import copy_rule_attrs, adapt_item_rules, item_text_for_card
        flag_notes = copy_rule_attrs(card, donor)   # rules kept as attributes (Tenmar Swiftclaw's extra attack)
        item_notes = flag_notes + adapt_item_rules(card, donor)   # FRG-33: an item's rules on a creature: "the wielder" is this card
        if text is None:   # the borrowed text becomes the card's; a keyword turned on with it adds its sentence to it
            text, n = own_name_text(card, donor.get("Description"), donor, name)   # FRG-41: names this card
            card["Description"] = text
            item_notes += n
            if donor.get("Definition") == "Item" and card.get("Definition") not in (None, "Item"):
                text = card["Description"] = item_text_for_card(text, name)
            borrowed_text = True
    if no_rules:
        card["MechanicsEntries"] = []
        for field in ("TriggeredEffects", "Auras", "ActionPlayInformation"):
            card[field] = []
        card["ActivatedAbility"] = {"TargetingType": "NoTarget", "TargetSelectors": [], "AbilityGroups": []}
        from .rules import copy_rule_attrs
        copy_rule_attrs(card, {})
        card["Description"] = ""      # no ability text for a keyword's sentence to keep
    composed = None
    if abilities is not None or keywords:
        from . import rules
        composed = rules.compose(card, abilities, keywords, lambda ref: find_card(game, ref, originals))
        if (text is None or borrowed_text) and composed["text"] is not None:
            text = composed["text"]
    name_notes = []
    if text is None:   # FRG-41: the template's text, naming this card where it named the template
        text, name_notes = own_name_text(card, base.get("Description") or "", base, name)
    card["Description"] = text
    card["_mod"] = {"mod": mod_id, "template": base["ResourceId"]["Id"], "template_name": base.get("Name"),
                    "rules_from": rules_from, "abilities": abilities, "keywords": keywords,
                    "created": datetime.datetime.now().isoformat(timespec="seconds")}
    # The template's art framing fits the template's own picture; new art gets a slight step back anchored at the top of
    # the picture, so heads aren't cut off (tesl card frame changes it).
    from .framing import top_frame
    frame = top_frame()
    card["ImageScale"], card["ImageOffsetX"], card["ImageOffsetY"] = frame["scale"], frame["x"], frame["y"]
    from .framing import small_frames
    card.update(small_frames())   # deck list / history / hover views centred on the face height of generated art
    art_info = None
    if art:
        art_info = import_art(Path(art), mod_dir(mod_id) / "art" / f"{slug}.png")
    atomic_write(path, json.dumps(card, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"mod": meta["id"], "card": {"id": cid, "slug": slug, "name": name, "file": str(path), "template": base.get("Name"),
            "rules_from": rules_from or base.get("Name"), "text": card["Description"],
            "notes": type_notes + item_notes + name_notes + (composed["notes"] if composed else [])}, "art": art_info}


def _deck_pieces(game: GameInstall, cards_spec, originals: dict) -> list:
    """Split a deck list into pieces ("Name x3" strings, or (ref, count) pairs for list entries that give a count)."""
    if isinstance(cards_spec, str) and cards_spec.lstrip().startswith("["):
        try:
            cards_spec = json.loads(cards_spec)         # a JSON array given as text (CLI, MCP clients that stringify)
        except ValueError:
            pass
    if isinstance(cards_spec, (list, tuple)):
        pieces = []
        for e in cards_spec:
            if isinstance(e, dict):
                ref = e.get("name") if e.get("name") not in (None, "") else e.get("id")
                if ref in (None, ""):
                    raise ValueError(f"a deck entry needs a card name or id: {e}")
                pieces.append((str(ref).strip(), int(e.get("count", 1))))
            elif isinstance(e, (list, tuple)) and len(e) == 2:
                pieces.append((str(e[0]).strip(), int(e[1])))
            else:
                pieces.append(str(e).strip())
        return pieces
    cards_spec = str(cards_spec)
    if ";" in cards_spec or "\n" in cards_spec:
        return [p.strip() for p in re.split(r"[;\n]", cards_spec)]
    raw, pieces, i = [p.strip() for p in cards_spec.split(",")], [], 0
    while i < len(raw):
        if i + 1 < len(raw):
            joined = raw[i] + ", " + raw[i + 1]
            m = re.fullmatch(r"(.+?)\s*[x*]\s*(\d+)", joined)
            try:
                find_card(game, m.group(1) if m else joined, originals)
                pieces.append(joined); i += 2; continue
            except (ValueError, KeyError):
                pass
        pieces.append(raw[i]); i += 1
    return pieces


def deck_entries(game: GameInstall, cards_spec, originals: dict | None = None) -> list[tuple[dict, int]]:
    """Cards of a deck list. Forms: a real list (strings "Name x3", {name|id, count} objects or [name, count] pairs), a JSON
    array as text, or text with entries separated by ";" or new lines. Comma-separated text still works too ("A x3, B x2");
    a name that contains commas ("Miraak, Dragonborn") is found by joining neighbouring pieces when the joined text is a
    card name. Use ";", new lines or a list when in doubt."""
    originals = originals if originals is not None else _original_cards(game)
    pieces = _deck_pieces(game, cards_spec, originals)
    out = []
    for part in [p for p in pieces if p]:
        if isinstance(part, tuple):
            ref, count = part
        else:
            m = re.fullmatch(r"(.+?)\s*[x*]\s*(\d+)", part)
            ref, count = (m.group(1), int(m.group(2))) if m else (part, 1)
        try:
            card = find_card(game, ref, originals)
        except KeyError as e:
            raise ValueError(e.args[0] if e.args else str(e))
        out.append((card, count))
    if not out:
        raise ValueError("the deck list is empty")
    return out


def merged_entries(entries: list[tuple[dict, int]]) -> list[tuple[dict, int]]:
    """One entry per card, as a saved deck must be: the game fails on a deck that lists a card twice, and the copy limit
    counts all its copies together."""
    out: dict[int, tuple[dict, int]] = {}
    for card, count in entries:
        cid = card["ResourceId"]["Id"]
        out[cid] = (card, count + (out[cid][1] if cid in out else 0))
    return list(out.values())


def merged_deck_cards(cards: list[dict]) -> list[dict]:
    """A stored deck's entries with one entry per card (copies added together), as new entries: the stored deck is unchanged."""
    out: dict[int, dict] = {}
    for e in cards:
        if e["id"] in out:
            out[e["id"]]["count"] += e["count"]
        else:
            out[e["id"]] = dict(e)
    return list(out.values())


def new_deck(game: GameInstall, mod_id: str, name: str, cards_spec, art_card: str | None = None, description: str = "") -> dict:
    read_mod(mod_id)
    originals = _original_cards(game)
    entries = []
    for card, count in merged_entries(deck_entries(game, cards_spec, originals)):
        if not collectible(card):
            raise ValueError(f"'{card['Name']}' is a token or other non-collectible card; the game marks decks containing it as invalid.")
        entries.append({"id": card["ResourceId"]["Id"], "name": card["Name"], "count": count})
    slug = slugify(name)
    problems = deck_rules([(find_card(game, str(e["id"]), originals), e["count"]) for e in entries])
    if problems:
        raise ValueError("Deck breaks the game's deck rules: " + "; ".join(problems))
    art = find_card(game, art_card, originals) if art_card else find_card(game, entries[0]["name"], originals)
    deck = {"name": name, "description": description, "art_card": art["ResourceId"]["Id"], "cards": entries,
            "type_name": f"mod.{mod_id}.deck.{slug}", "type_hash": fnv32(f"tesl-mod-deck:{mod_id}/{slug}")}
    art_src = mod_dir(mod_id) / "art" / f"{art['ResourceId']['UniqueName']}.png"
    if art.get("_mod") and art_src.is_file():
        deck["deck_art"] = deck_art(art_src, mod_dir(mod_id), slug)
    path = mod_dir(mod_id) / "decks" / f"{slug}.json"
    atomic_write(path, json.dumps(deck, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"mod": mod_id, "deck": {**deck, "file": str(path), "total_cards": sum(e["count"] for e in entries)}}


_TYPES: dict = {}


def known_types(game: GameInstall) -> set[str]:
    from .game import card_data
    raw = Path(card_data(game))
    key = (str(raw), raw.stat().st_mtime)
    if key not in _TYPES:
        import gzip
        with gzip.open(raw, "rt", encoding="utf-8") as f:
            _TYPES.clear()
            _TYPES[key] = set(re.findall(r'"\$type"\s*:\s*"([A-Za-z0-9_.+]+)"', f.read()))
    return _TYPES[key]


# Keywords the game prints by itself from the card's attributes (original cards never repeat them in their text).
KEYWORD_LINES = {"Guard": "Taunt", "Breakthrough": "Breakthrough", "Charge": "Charge", "Drain": "Drain", "Lethal": "Deathtouch",
                 "Regenerate": "Regenerate", "Ward": "Ward"}


def validate(game: GameInstall, mod_id: str) -> dict:
    meta = read_mod(mod_id)
    errors, warnings = [], []
    from . import compat as _compat
    warnings += _compat.newer_engine_notes(_compat.features(mod_id))
    originals = _original_cards(game)
    types = known_types(game)
    ids = {}
    for c in mod_cards(mod_id):
        slug = c.get("ResourceId", {}).get("UniqueName", "?")
        cid = c.get("ResourceId", {}).get("Id")
        if cid in originals:
            errors.append(f"{slug}: id {cid} collides with an original card")
        if cid in ids:
            errors.append(f"{slug}: id {cid} duplicates {ids[cid]}")
        ids[cid] = slug
        for field in ("Name", "Definition", "Image", "EntityAttributes"):
            if not c.get(field):
                errors.append(f"{slug}: missing {field}")
        unknown = set(re.findall(r'"\$type"\s*:\s*"([A-Za-z0-9_.+]+)"', json.dumps(c))) - types
        if unknown:
            errors.append(f"{slug}: rule types the game does not have: {sorted(unknown)}")
        on = {a.get("Name") for a in c.get("EntityAttributes") or [] if a.get("Value") not in (0, False, None)}
        lines = [re.sub(r"<[^>]+>", "", x).strip().rstrip(".") for x in re.split(r"<br\s*/?>|\n", c.get("Description") or "")]
        for word, attr in KEYWORD_LINES.items():
            if attr in on and word in lines:
                warnings.append(f"{slug}: the text has a '{word}' line, but the game already shows {word} for cards that have it; remove it from the text so it is not shown twice")
        if not (mod_dir(mod_id) / "art" / f"{slug}.png").is_file():
            warnings.append(f"{slug}: no art (art/{slug}.png); the card shows a blank picture")
        kept = kept_source_text(c, originals)   # FRG-41: cards made before 1.0.9
        if kept:
            warnings.append(f"{slug}: the text still names {kept['Name']} (kept from that card); open it with Edit and save, "
                            f"and the text names {c.get('Name')} instead")
        from . import rules as _rules
        find = lambda ref: find_card(game, ref, originals)
        text_missing = _rules.dynamic_text_repair(c, find)   # c is a copy (mod_cards)
        missing = _rules.dynamic_text_repair(c, find, counters=True)
        if text_missing:   # FRG-47: opening the mod in Forge or saving the card adds it
            warnings.append(f"{slug}: the game can't fill in the text of {', '.join(text_missing)}'s abilities (card made before "
                            f"Forge 1.0.9); open the mod in Forge, or open the card with Edit and save, and it is added")
        elif missing:      # FRG-43: a counter's starting value (College of Winterhold's starts at 1); a save adds it
            warnings.append(f"{slug}: a counter {', '.join(missing)}'s abilities use has no starting value (card made before "
                            f"Forge 1.0.10); open the card with Edit and save, and it is added")
    mod_ids = set(ids)
    own_by_id = {c["ResourceId"]["Id"]: c for c in mod_cards_shared(mod_id)}
    for p in sorted((mod_dir(mod_id) / "decks").glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        for e in d.get("cards", []):
            if e["id"] not in originals and e["id"] not in mod_ids:
                errors.append(f"deck {p.stem}: card {e.get('name')} ({e['id']}) not found")
        combined = merged_deck_cards(d.get("cards", []))
        if len(combined) < len(d.get("cards", [])):
            ids_seen = [e["id"] for e in d["cards"]]
            names_twice = [e.get("name") or str(e["id"]) for e in combined if ids_seen.count(e["id"]) > 1]
            warnings.append(f"deck {p.stem}: lists {', '.join(names_twice)} more than once (the game can fail on this); edit and save the deck to combine them")
        resolved = []
        for e in combined:
            card = originals.get(e["id"]) or own_by_id.get(e["id"])
            if card:
                resolved.append((card, e["count"]))
        for problem in deck_rules(resolved):
            errors.append(f"deck {p.stem}: {problem}")
        if not d.get("deck_art"):
            warnings.append(f"deck {p.stem}: no deck art crops (use a mod card with art as --art-card)")
    from . import fsutil as _fsutil
    errors += _fsutil.outside_paths(mod_dir(mod_id))   # a file named outside the mod, or a link out of it
    from . import replace
    from . import avatars
    rerr, rwarn = replace.check(mod_id)
    errors += rerr; warnings += rwarn
    aerr, awarn = avatars.check(mod_id)
    errors += aerr; warnings += awarn
    errors += avatars.check_extras(mod_id)
    from . import modes, titles
    errors += modes.check(mod_id)
    errors += titles.check(mod_id)
    from . import menus as _menus
    errors += _menus.check(mod_id)
    from . import set_icons
    errors += [n for n in set_icons.check(mod_id) if n.startswith("error")]
    from . import stories
    errors += stories.check(mod_id)
    from . import translations
    terr, twarn = translations.check(mod_id)
    errors += terr; warnings += twarn
    from . import packs
    perr, pwarn = packs.check(game, mod_id)
    errors += perr; warnings += pwarn
    from . import opponents
    oerr, owarn = opponents.check(mod_id)
    errors += oerr; warnings += owarn
    from . import cardbacks
    cerr, cwarn = cardbacks.check(mod_id)
    errors += cerr; warnings += cwarn
    from . import boards
    berr, bwarn = boards.check(mod_id)
    errors += berr; warnings += bwarn
    from . import music
    merr, mwarn = music.check(mod_id)
    errors += merr; warnings += mwarn
    from . import sounds
    serr, swarn = sounds.check(mod_id)
    errors += serr; warnings += swarn
    from . import premium as _premium      # FRG-17: premium looks (preset, mask, values) as the engine treats them
    perr, pwarn = _premium.problems(game, mod_id, mod_cards(mod_id))
    errors += perr; warnings += pwarn
    mine = {x["asset"].lower() for x in replace.list_replacements(mod_id)["images"]}
    active = set(_active())
    for other in all_mod_ids():
        if other != mod_id and str(mod_dir(other).resolve()) in active:
            both = mine & {x["asset"].lower() for x in replace.list_replacements(other)["images"]}
            if both:
                warnings.append(f"also replaced by enabled mod {other} (the mod later in the list wins): {sorted(both)[:5]}")
    from .changes import list_changes, validate_changes
    cerr, cwarn = validate_changes(game, mod_id, types)
    errors += cerr; warnings += cwarn
    story_slugs = [s["slug"] for s in stories.list_stories(mod_id)["stories"]]
    issues = [{"severity": sev, "text": t, **locate(t, set(ids.values()), story_slugs)} for sev, msgs in (("error", errors), ("warning", warnings)) for t in msgs]
    names = {c.get("ResourceId", {}).get("UniqueName"): c.get("Name") for c in mod_cards(mod_id)}
    for x in issues:
        if x["view"] == "cards":
            x["item"] = names.get(x["item"]) or x["item"]
    return {"mod": meta["id"], "cards": len(ids), "decks": len(list((mod_dir(mod_id) / "decks").glob("*.json"))),
            "replacements": len(mine), "avatars": len(avatars.list_avatars(mod_id)["avatars"]),
            "cardbacks": len(cardbacks.list_cardbacks(mod_id)["cardbacks"]), "changes": len(list_changes(game, mod_id)["changes"]),
            "valid": not errors, "errors": errors, "warnings": warnings, "issues": issues}


_LOCATE = [   # message start -> (app page, item group)
    (r"deck ([^:\s]+):", "decks"), (r"AI opponent ([^:]+):", "opponents"), (r"(?:extra emote [^/]+/|avatar )([^:\s]+):", "avatars"),
    (r"board ([^:\s]+):", "boards"), (r"card back ([^:\s]+):", "cardbacks"), (r"music ([^:\s]+):", "music"),
    (r"sound ([^:]+):", "sounds"), (r"card ([^:]+): .*(?:voice|line)", "sounds"), (r"mode ([^:\s]+):", "modes"),
    (r"replacement for ([^:]+):", "remaster"), (r"pack ([^:\s]+):", "packs"), (r"translation ([^:\s]+):", "translations"), (r"also replaced by enabled mod", "remaster"),
]


def locate(text: str, card_slugs=(), story_slugs=()) -> dict:
    """Which app page (and item) a validation message is about, so the app can link straight to it."""
    for pattern, view in _LOCATE:
        m = re.match(pattern, text)
        if m:
            return {"view": view, "item": m.group(1).strip() if m.groups() else None}
    head = re.split(r"[:/]", text, 1)[0].strip()
    if head in story_slugs:
        return {"view": "stories", "item": head}
    if head in card_slugs:
        return {"view": "cards", "item": head}
    return {"view": "overview", "item": None}


def _active() -> list[str]:
    """Enabled mod folders (absolute) in load order. The file stores paths relative to deploy/ (the engine resolves them the
    same way), so moving the whole suite folder keeps mods enabled; older absolute entries still work."""
    if DEPLOY.is_file():
        out = []
        for p in json.loads(DEPLOY.read_text(encoding="utf-8")).get("mods", []):
            path = Path(p) if Path(p).is_absolute() else (DEPLOY.parent / p)
            out.append(str(path.resolve()))
        return out
    return []


def write_active(paths: list[str]) -> list[str]:
    rel = []
    for p in paths:
        try:
            rel.append(Path(os.path.relpath(Path(p).resolve(), DEPLOY.parent.resolve())).as_posix())
        except ValueError:   # another drive: keep absolute
            rel.append(str(p))
    atomic_write(DEPLOY, json.dumps({"format": 1, "mods": rel}, indent=1))
    return rel


def set_enabled(mod_id: str, enabled: bool, force: bool = False) -> dict:
    """Enable (at the end of the load order) or disable a mod. Enabling checks compatibility first (compat.check_enable):
    a mod that would be skipped (missing dependency, declared conflict, newer engine, duplicate, clashing ids) is refused
    unless force=True. Its required engine level is recorded in mod.json."""
    read_mod(mod_id)
    if enabled:
        from . import compat
        compat.stamp(mod_id)
        check = compat.check_enable(mod_id)
        if check["blocked"] and not force:
            raise ValueError("not enabled: " + "; ".join(check["blocked"]) + " (enable anyway with force)")
    path = str(mod_dir(mod_id).resolve())
    mods = [m for m in _active() if m != path]
    if enabled:
        mods.append(path)
    write_active(mods)
    return {"mod": mod_id, "enabled": enabled, "active": mods, "deploy": str(DEPLOY)}


def list_mods() -> list[dict]:
    active = set(_active())
    out = []
    for mid in all_mod_ids():
        meta = read_mod(mid)
        out.append({"id": mid, "name": meta.get("name"), "version": meta.get("version"),
                    "cards": len(mod_cards(mid)), "decks": len(list((mod_dir(mid) / "decks").glob("*.json"))),
                    "enabled": str(mod_dir(mid).resolve()) in active})
    return out

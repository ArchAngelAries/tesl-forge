"""Removing what a user made: new cards, decks, an avatar's own emote lines, translation languages, and bringing back an
uninstalled mod. Every removal moves files to the suite's trash (workspace/trash) through fsutil.trash, so the mod's
Undo brings them back; an uninstalled mod (a whole folder) comes back with restore_mod.

Other kinds keep their own remove functions (avatars, cardbacks, boards, music, packs, opponents, modes, stories, extra
emotes, sounds, card voice lines, replacements, changed originals); this module covers the kinds that had none.
"""
from __future__ import annotations

import datetime
import json
import re
import shutil
from pathlib import Path

from .fsutil import is_link, trash
from .game import CODE_ROOT, workspace
from .mods import MODS, ID_RE, mod_dir, read_mod, slugify

_TEXT = {".json", ".txt", ".csv", ".tsv"}


def _find(mod_id: str, folder: str, ref: str, what: str) -> tuple[Path, dict]:
    """A JSON item in mods/<mod>/<folder>/ by file slug, name (any case) or numeric id."""
    read_mod(mod_id)
    d = mod_dir(mod_id) / folder
    ref = str(ref).strip()
    slug = slugify(ref) if ref else ""
    for p in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            item = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            item = {}
        rid = str((item.get("ResourceId") or {}).get("Id", ""))
        if p.stem in (ref, slug) or (item.get("Name") or item.get("name") or "").lower() == ref.lower() or (rid and rid == ref):
            return p, item
    raise ValueError(f"{mod_id} has no {what} '{ref}'")


def _mentions(mod_id: str, needles: list[str], skip: set[Path]) -> list[str]:
    """Files of the mod (relative paths) whose text mentions any needle: a numeric id as a whole number, or a quoted slug."""
    root = mod_dir(mod_id)
    pats = [re.compile(r"(?<![\d-])" + re.escape(n) + r"(?!\d)") if n.lstrip("-").isdigit() else re.compile('"' + re.escape(n) + '"')
            for n in needles if n]
    out = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in _TEXT or p.resolve() in skip:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if any(pat.search(text) for pat in pats):
            out.append(p.relative_to(root).as_posix())
    return out


_KIND = {"decks": "the deck", "packs": "the pack", "opponents": "the AI opponent", "modes": "the game mode", "stories": "the story",
         "cards": "the card", "changes": "the changed card", "locale": "a translation", "boards": "the board"}


def _label(mod_id: str, rel: str) -> str:
    """A readable name for a file of the mod: "the deck Skyrim Heroes" (its own name when the file has one)."""
    parts = rel.split("/")
    kind = _KIND.get(parts[0])
    if kind is None:
        return rel
    name = parts[1] if len(parts) > 2 else Path(parts[-1]).stem
    if len(parts) == 2 and rel.endswith(".json"):
        try:
            item = json.loads((mod_dir(mod_id) / rel).read_text(encoding="utf-8"))
            name = item.get("Name") or item.get("name") or name
        except (OSError, ValueError):
            pass
    return f"{kind} {name}"


def card_usage(mod_id: str, card: str) -> dict:
    """Where else in the mod a new card is used (decks, packs, opponents, modes, stories, other cards), before removing it."""
    p, c = _find(mod_id, "cards", card, "new card")
    cid = str((c.get("ResourceId") or {}).get("Id", ""))
    files = _mentions(mod_id, [cid, p.stem], {p.resolve()})
    return {"mod": mod_id, "card": c.get("Name") or p.stem, "slug": p.stem, "id": cid, "files": files,
            "used_by": sorted({_label(mod_id, f) for f in files})}


def remove_card(mod_id: str, card: str) -> dict:
    """Delete a new card: its file, its art and its own voice clips go to the trash (Undo brings them back). Decks or other
    items that still use it are listed, and the mod's check flags them, so nothing breaks silently."""
    usage = card_usage(mod_id, card)
    p, c = _find(mod_id, "cards", card, "new card")
    root = mod_dir(mod_id)
    files = [root / "art" / f"{p.stem}.png"]
    files += [root / rel for rel in (c.get("audio") or {}).values() if isinstance(rel, str)]
    for f in files:
        if f.is_file():
            trash(f, mod_id)
    trash(p, mod_id)
    return {"mod": mod_id, "removed": p.stem, "name": usage["card"], "still_used_by": usage["used_by"], "files": usage["files"]}


def remove_deck(mod_id: str, deck: str) -> dict:
    """Delete a deck and its deck-list art."""
    p, d = _find(mod_id, "decks", deck, "deck")
    root = mod_dir(mod_id)
    art = d.get("deck_art") or {}
    for name in (art.values() if isinstance(art, dict) else []):     # mods.deck_art: file names in art/
        if isinstance(name, str) and (root / "art" / name).is_file():
            trash(root / "art" / name, mod_id)
    trash(p, mod_id)
    return {"mod": mod_id, "removed": p.stem, "name": d.get("name") or p.stem,
            "still_used_by": _mentions(mod_id, [d.get("type_name") or "", str(d.get("type_hash") or "")], {p.resolve()})}


def clear_emote(mod_id: str, avatar: str, emote: str) -> dict:
    """Remove an avatar's own line for one emote (text and voice clip); the borrowed voice's line plays again."""
    from . import avatars
    manifest = avatars._read(mod_id)
    slug = slugify(avatar)
    entry = next((a for a in manifest["avatars"] if a["slug"] in (slug, avatar)), None)
    if entry is None:
        raise ValueError(f"{mod_id} has no avatar '{avatar}'")
    kind = next((t for t in avatars.EMOTE_TYPES if t.lower() == str(emote).replace(" ", "").lower()), None)
    line = (entry.get("emotes") or {}).pop(kind, None) if kind else None
    if line is None:
        raise ValueError(f"{entry.get('name', avatar)} has no own '{emote}' line")
    if line.get("audio"):
        f = mod_dir(mod_id) / "avatars" / line["audio"]
        if f.is_file():
            trash(f, mod_id)
    if not entry.get("emotes"):
        entry.pop("emotes", None)
    avatars._write(mod_id, manifest)
    return {"mod": mod_id, "avatar": entry["slug"], "cleared": kind}


def remove_language(mod_id: str, lang: str) -> dict:
    """Delete one translation language of a mod."""
    read_mod(mod_id)
    p = mod_dir(mod_id) / "locale" / f"{lang}.json"
    if not p.is_file():
        raise ValueError(f"{mod_id} has no '{lang}' translation")
    trash(p, mod_id)
    return {"mod": mod_id, "removed": lang}


# ---- uninstalled mods ----------------------------------------------------------------------------------------------------
UNINSTALLED_ROOTS = ("trash", "backups")   # backups: copies Forge 1.0.4 and earlier kept when a mod was replaced


def _uninstalled_dirs() -> list[Path]:
    found = []
    for name in UNINSTALLED_ROOTS:
        t = workspace() / name
        if t.is_dir():
            found += [d for d in t.iterdir() if d.is_dir() and not is_link(d) and (d / "mod.json").is_file()]
    return sorted(found, key=lambda d: d.name, reverse=True)


def _in_uninstalled_root(d: Path) -> bool:
    return any(d.parent == workspace() / name and _inside(d, workspace() / name) for name in UNINSTALLED_ROOTS)


def uninstalled() -> dict:
    """Mods uninstalled from the suite (whole folders in workspace/trash), newest first; restore_mod brings one back."""
    out = []
    for d in _uninstalled_dirs():
        try:
            meta = json.loads((d / "mod.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        mid = meta.get("id") or re.sub(r"-\d{8}-\d{6}$", "", d.name)
        try:   # when it was uninstalled: the folder's own stamp, else the time it was moved
            when = datetime.datetime.strptime(re.search(r"(\d{8}-\d{6})", d.name[len(mid):]).group(1), "%Y%m%d-%H%M%S")
        except (AttributeError, ValueError):
            when = datetime.datetime.fromtimestamp(d.stat().st_mtime)
        out.append({"folder": d.name, "id": mid, "name": meta.get("name") or mid, "installed_again": (MODS / mid).exists(),
                    "uninstalled_at": when.strftime("%Y-%m-%d %H:%M"), "version": meta.get("version"), "_when": when,
                    "kept_by_older_forge": d.parent.name == "backups"})
    _copy_labels(out)
    return {"mods": out}


def _copy_labels(rows: list[dict]) -> None:
    """What Load order shows for each uninstalled copy: its version and when it was uninstalled. Copies of one mod from the
    same minute show the seconds too, and copies that would still look alike are numbered (oldest first)."""
    def base(m, seconds):
        when = m["_when"].strftime("%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M")
        return ((f"version {m['version']}, " if m.get("version") else "") + ("replaced" if m["kept_by_older_forge"] else "uninstalled")
                + f" {when}")
    for m in rows:
        twins = [o for o in rows if o["id"] == m["id"] and o["uninstalled_at"] == m["uninstalled_at"]]
        m["label"] = base(m, len(twins) > 1)
    for m in rows:
        same = sorted((o for o in rows if o["id"] == m["id"] and o["label"] == m["label"]), key=lambda o: o["folder"])
        if len(same) > 1:
            for n, o in enumerate(same, 1):
                o["copy"] = f"copy {n} of {len(same)}"
    for m in rows:
        if m.get("copy"):
            m["label"] += f" ({m.pop('copy')})"
        if m["kept_by_older_forge"]:
            m["label"] += " (kept by an earlier version of Forge)"
        m.pop("_when", None)


def restore_mod(folder: str) -> dict:
    """Move an uninstalled mod back into the mods folder (not enabled; enable it on Load order)."""
    d = next((x for x in _uninstalled_dirs() if x.name == folder), None)
    if d is None:
        raise ValueError(f"No uninstalled mod '{folder}'")
    try:
        mid = json.loads((d / "mod.json").read_text(encoding="utf-8")).get("id")
    except (OSError, ValueError):
        mid = None
    mid = mid or re.sub(r"-\d{8}-\d{6}$", "", d.name)
    if not ID_RE.match(mid):
        raise ValueError(f"'{mid}' is not a valid mod id")
    if (MODS / mid).exists():
        raise ValueError(f"A mod '{mid}' is installed already; uninstall or rename it first")
    MODS.mkdir(parents=True, exist_ok=True)
    shutil.move(str(d), str(MODS / mid))
    return {"mod": mid, "restored_from": d.name}


# ---- deleting a mod permanently (no trash, no undo) ---------------------------------------------------------------------
def _enabled_dirs() -> list[str]:
    from .mods import _active
    return _active()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return path.resolve() != root.resolve()
    except ValueError:
        return False


def _uninstalled_id(d: Path) -> str:
    try:
        mid = json.loads((d / "mod.json").read_text(encoding="utf-8")).get("id")
    except (OSError, ValueError):
        mid = None
    return mid or re.sub(r"-\d{8}-\d{6}$", "", d.name)


def _forget(mod_id: str) -> list[str]:
    """A mod's trash entries (from its own undo history) and the history itself, unless the same id is still installed or
    uninstalled elsewhere."""
    if not ID_RE.match(mod_id) or (MODS / mod_id).exists() or any(_uninstalled_id(d) == mod_id for d in _uninstalled_dirs()):
        return []
    trash_root, history = workspace() / "trash", workspace() / "history" / mod_id
    removed = []
    for step in history.rglob("*.json") if _inside(history, workspace() / "history") else []:
        try:
            files = json.loads(step.read_text(encoding="utf-8")).get("files") or []
        except (OSError, ValueError):
            continue
        for f in files:
            t = Path(f.get("trashed") or "")
            if f.get("mod") == mod_id and f.get("trashed") and _inside(t, trash_root) and t.exists():
                shutil.rmtree(t) if t.is_dir() else t.unlink()
                removed.append(t.name)
    if _inside(history, workspace() / "history") and history.is_dir():
        shutil.rmtree(history)
        removed.append("history")
    return removed


def delete_uninstalled(folder: str) -> dict:
    """Delete an uninstalled mod for good: its folder in the trash, its other trash entries and its undo history."""
    d = next((x for x in _uninstalled_dirs() if x.name == folder), None)
    if d is None or not _in_uninstalled_root(d):
        raise ValueError(f"No uninstalled mod '{folder}'")
    mid = _uninstalled_id(d)
    shutil.rmtree(d)
    return {"mod": mid, "deleted": folder, "also_removed": _forget(mid)}


def delete_mod(mod_id: str) -> dict:
    """Delete an installed mod that is turned off, for good (no trash, no undo). Never an enabled mod, and never a mod in
    TESL Forge's own program folder (a checkout keeps the sample's source there)."""
    if not ID_RE.match(mod_id) or not (MODS / mod_id / "mod.json").is_file():
        raise ValueError(f"No mod '{mod_id}'")
    d = MODS / mod_id
    if not _inside(d, MODS) or _inside(d, CODE_ROOT):
        raise ValueError(f"'{mod_id}' is in TESL Forge's own program folder; it can't be deleted here.")
    if str(d.resolve()) in {str(Path(p).resolve()) for p in _enabled_dirs()}:
        raise ValueError(f"'{mod_id}' is enabled; turn it off first.")
    shutil.rmtree(d)
    return {"mod": mod_id, "deleted": mod_id, "also_removed": _forget(mod_id)}


# ---- one entry point for every kind (agents: MCP remove_item) -----------------------------------------------------------
KINDS = ("card", "deck", "avatar", "avatar_emote", "extra_emote", "cardback", "board", "track", "pack", "opponent", "mode",
         "story", "sound", "card_voice", "replacement", "change", "language", "title", "set_icon",
         "menu_entry", "menu_screen", "menu_tile")


def remove_item(mod_id: str, kind: str, item: str, extra: dict | None = None) -> dict:
    """Remove anything a mod made. item: slug or name (sound id, asset path, language code...). extra: avatar_emote
    {emote}, extra_emote {avatar?}, card_voice {line}. Everything goes to the trash and the mod's Undo brings it back."""
    from . import avatars, boards, cardbacks, changes, modes, music, opponents, packs, replace, sounds, stories, titles
    extra = extra or {}
    calls = {
        "card": lambda: remove_card(mod_id, item),
        "deck": lambda: remove_deck(mod_id, item),
        "avatar": lambda: avatars.remove(mod_id, item),
        "avatar_emote": lambda: clear_emote(mod_id, item, extra["emote"]),
        "extra_emote": lambda: avatars.remove_extra_emote(mod_id, item, extra.get("avatar") or None),
        "cardback": lambda: cardbacks.remove(mod_id, item),
        "board": lambda: boards.remove(mod_id, item),
        "track": lambda: music.remove(mod_id, item),
        "pack": lambda: packs.remove(mod_id, item),
        "opponent": lambda: opponents.remove(mod_id, item),
        "mode": lambda: modes.remove_mode(mod_id, item),
        "story": lambda: stories.remove_story(mod_id, item),
        "sound": lambda: sounds.remove_replacement(mod_id, item),
        "card_voice": lambda: sounds.remove_card_voice(mod_id, item, extra["line"]),
        "replacement": lambda: replace.remove(mod_id, item),
        "change": lambda: changes.remove_change(mod_id, item),
        "language": lambda: remove_language(mod_id, item),
        "title": lambda: titles.remove_title(mod_id, item),
        "set_icon": lambda: __import__("tesl_suite.set_icons", fromlist=["remove_set_icon"]).remove_set_icon(mod_id),
        "menu_entry": lambda: __import__("tesl_suite.menus", fromlist=["remove_entry"]).remove_entry(mod_id, item),
        "menu_screen": lambda: __import__("tesl_suite.menus", fromlist=["remove_screen"]).remove_screen(mod_id, item),
        "menu_tile": lambda: __import__("tesl_suite.menus", fromlist=["remove_tile"]).remove_tile(mod_id, extra["screen"], item),
    }
    if kind not in calls:
        raise ValueError(f"kind: one of {', '.join(KINDS)}")
    return calls[kind]()

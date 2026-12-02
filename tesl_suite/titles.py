"""Player titles: new titles a player can earn and wear, shown in the game's own profile Titles tab like the original ones.

A title has a name (shown after the player's name, e.g. "the Wanderer"), a description (the profile shows it as how to earn
it), a rarity (Common, Rare, Epic, Legendary: the colour of the game's title badge), hidden (not listed until earned) and
starting (every player owns it from the start). Players earn the others from the mod's own rewards: a story choice, a
mode's win or a pack can grant "title:<name>".

Layout: mods/<id>/titles/titles.json {"format": 1, "titles": [{"id", "name", "description", "rarity", "hidden", "starting"}]}.
The engine (host feature everlasting.ui; older versions ignore the file, no mod level) adds them as key "mod.<mod>.title.<id>".
"""
from __future__ import annotations

import json
from pathlib import Path

from .fsutil import atomic_write
from .mods import mod_dir, read_mod, slugify

RARITIES = ["Common", "Rare", "Epic", "Legendary"]


def _path(mod_id: str) -> Path:
    return mod_dir(mod_id) / "titles" / "titles.json"


def _read(mod_id: str) -> dict:
    p = _path(mod_id)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {"format": 1, "titles": []}


def _write(mod_id: str, data: dict) -> None:
    p = _path(mod_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(p, json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def list_titles(mod_id: str) -> dict:
    read_mod(mod_id)
    return {"mod": mod_id, "titles": _read(mod_id)["titles"]}


def save_title(mod_id: str, name: str, description: str = "", rarity: str = "Common", hidden: bool = False,
               starting: bool = False, id_: str | None = None) -> dict:
    """Create or replace a title (matched by id, else by the slug of its name)."""
    read_mod(mod_id)
    name = (name or "").strip()
    if not name:
        raise ValueError("a title needs a name")
    if rarity not in RARITIES:
        raise ValueError(f"rarity must be one of {', '.join(RARITIES)}")
    tid = slugify(id_ or name)
    data = _read(mod_id)
    clash = [t for t in data["titles"] if t["name"].lower() == name.lower() and t["id"] != tid]
    if clash:
        raise ValueError(f"{mod_id} already has a title named '{name}' (id {clash[0]['id']})")
    entry = {"id": tid, "name": name, "description": description, "rarity": rarity}
    if hidden:
        entry["hidden"] = True
    if starting:
        entry["starting"] = True
    data["titles"] = [t for t in data["titles"] if t["id"] != tid] + [entry]
    _write(mod_id, data)
    return {"mod": mod_id, "title": entry, "game_key": f"mod.{mod_id}.title.{tid}", "reward_entry": f"title:{name}",
            "total": len(data["titles"])}


def remove_title(mod_id: str, name_or_id: str) -> dict:
    data = _read(mod_id)
    gone = [t for t in data["titles"] if t["id"] in (name_or_id, slugify(name_or_id)) or t["name"].lower() == name_or_id.lower()]
    if not gone:
        raise ValueError(f"{mod_id} has no title '{name_or_id}'")
    data["titles"] = [t for t in data["titles"] if t not in gone]
    _write(mod_id, data)
    return {"mod": mod_id, "removed": gone[0]["id"]}


def check(mod_id: str) -> list[str]:
    errors, names = [], set()
    for t in _read(mod_id)["titles"]:
        if not t.get("id") or not t.get("name"):
            errors.append("a title needs an id and a name")
            continue
        if t.get("rarity", "Common") not in RARITIES:
            errors.append(f"title {t['id']}: rarity must be one of {', '.join(RARITIES)}")
        if t["name"].lower() in names:
            errors.append(f"title {t['id']}: another title is also named '{t['name']}'")
        names.add(t["name"].lower())
    return errors

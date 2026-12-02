"""Menus: a mod's own entries in the game's real menus and its own screens of tiles, built from the game's own windows.

An entry is a tile in a game menu (the place). Today the engine has one place: "play.solo", the Play > Solo Play landing
beside Story, Practice and Arena. Pressing an entry opens one of the mod's screens, the Game Modes list ("modes") or one
game mode at once ("mode:<mod>/<slug>"). A screen is a title and tiles drawn with the game's own difficulty-panel tiles;
each tile has a title, a subtitle, optional art, an optional locked text (shown instead of opening) and an action:
another screen ("screen:<id>"), the Game Modes list ("modes") or a game mode ("mode:<mod>/<slug>"). Back works natively.

Layout: mods/<id>/ui/menus.json {"format": 1, "entries": [{id, place, title, subtitle, image, order, screen | action}],
"screens": [{id, title, tiles: [{id, title, subtitle, image, locked, action}]}]}, images in ui/art/ (paths relative to
ui/). Engines with the host feature everlasting.ui read it (TESL: Everlasting 1.0.8+); older ones ignore it, no mod level.
"""
from __future__ import annotations

import json
from pathlib import Path

from .fsutil import atomic_write, trash
from .mods import all_mod_ids, mod_dir, read_mod, slugify

PLACES = {"play.solo": "Play > Solo Play, beside Story, Practice and Arena"}   # the engine's OfflineNativeUi.Places
TILE_SIZE = (512, 512)


def _path(mod_id: str) -> Path:
    return mod_dir(mod_id) / "ui" / "menus.json"


def _read(mod_id: str) -> dict:
    p = _path(mod_id)
    d = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    return {"format": 1, "entries": d.get("entries") or [], "screens": d.get("screens") or []}


def _write(mod_id: str, data: dict) -> None:
    p = _path(mod_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(p, json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def _art(mod_id: str, name: str, image: str | None, old: str | None) -> str | None:
    """None keeps the old art, "" removes it, a path stores a square crop in ui/art/ (path relative to ui/)."""
    if image is None:
        return old
    if image == "":
        return None
    from PIL import Image
    src = Path(image)
    if not src.is_file():
        raise ValueError(f"image not found: {image}")
    dest = mod_dir(mod_id) / "ui" / "art" / f"{name}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        im = im.convert("RGBA")
        tw, th = TILE_SIZE
        scale = max(tw / im.width, th / im.height)
        im = im.resize((max(tw, round(im.width * scale)), max(th, round(im.height * scale))), Image.LANCZOS)
        left, top = (im.width - tw) // 2, (im.height - th) // 2
        im.crop((left, top, left + tw, top + th)).save(dest)
    return f"art/{name}.png"


def _mode_keys() -> set[str]:
    keys = set()
    for mid in all_mod_ids():
        p = mod_dir(mid) / "modes" / "modes.json"
        if p.is_file():
            try:
                keys |= {f"{mid}/{m['slug']}" for m in json.loads(p.read_text(encoding="utf-8")).get("modes") or []}
            except (OSError, json.JSONDecodeError, KeyError):
                pass
    return keys


def check_action(mod_id: str, action: str | None, data: dict | None = None) -> str | None:
    """Why an action would not work in the engine, or None."""
    data = data or _read(mod_id)
    if not action:
        return "no action: a screen (screen:<id>), the Game Modes list (modes) or a mode (mode:<mod>/<slug>)"
    if action == "modes":
        return None
    if action.startswith("mode:"):
        key = action[5:]
        return None if key in _mode_keys() else f"no installed game mode {key} (see tesl mode list)"
    if action.startswith("screen:"):
        sid = action[7:]
        if "/" in sid:
            other, _, rest = sid.partition("/")
            if other == mod_id:
                sid = rest
            else:
                d = _read(other) if (mod_dir(other) / "mod.json").is_file() else {"screens": []}
                return None if any(s["id"] == rest for s in d["screens"]) else f"no screen {sid}"
        return None if any(s["id"] == sid for s in data["screens"]) else f"no screen {sid} in this mod"
    return f"unknown action {action} (screen:<id>, modes or mode:<mod>/<slug>)"


def _target(screen: str | None, action: str | None) -> str | None:
    if screen:
        return "screen:" + slugify(screen) if not screen.startswith("screen:") else screen
    return action


def list_menus(mod_id: str) -> dict:
    read_mod(mod_id)
    d = _read(mod_id)
    return {"mod": mod_id, "places": PLACES, "entries": d["entries"], "screens": d["screens"],
            "modes": sorted(_mode_keys())}


def save_entry(mod_id: str, title: str, place: str = "play.solo", subtitle: str = "", screen: str | None = None,
               action: str | None = None, image: str | None = None, order: int = 100, id_: str | None = None) -> dict:
    """Create or replace an entry (matched by id, else the slug of its title). screen: a screen id of this mod, or action."""
    read_mod(mod_id)
    title = (title or "").strip()
    if not title:
        raise ValueError("an entry needs a title")
    if place not in PLACES:
        raise ValueError(f"place {place} is not one the engine has ({', '.join(PLACES)})")
    eid = slugify(id_ or title)
    d = _read(mod_id)
    target = _target(screen, action)
    why = check_action(mod_id, target, d)
    if why:
        raise ValueError(why)
    old = next((e for e in d["entries"] if e["id"] == eid), {})
    entry = {"id": eid, "place": place, "title": title, "subtitle": subtitle or "", "order": int(order)}
    if target.startswith("screen:"):
        entry["screen"] = target[7:]
    else:
        entry["action"] = target
    art = _art(mod_id, "entry-" + eid, image, old.get("image"))
    if art:
        entry["image"] = art
    d["entries"] = [e for e in d["entries"] if e["id"] != eid] + [entry]
    _write(mod_id, d)
    return {"mod": mod_id, "entry": entry, "game_id": f"{mod_id}/{eid}"}


def save_screen(mod_id: str, title: str, id_: str | None = None) -> dict:
    """Create a screen, or rename one (its tiles stay)."""
    read_mod(mod_id)
    title = (title or "").strip()
    if not title:
        raise ValueError("a screen needs a title")
    sid = slugify(id_ or title)
    d = _read(mod_id)
    old = next((s for s in d["screens"] if s["id"] == sid), None)
    if old:
        old["title"] = title
    else:
        d["screens"].append({"id": sid, "title": title, "tiles": []})
    _write(mod_id, d)
    return {"mod": mod_id, "screen": next(s for s in d["screens"] if s["id"] == sid), "action": f"screen:{sid}"}


def save_tile(mod_id: str, screen: str, title: str, action: str | None = None, subtitle: str = "", image: str | None = None,
              locked: str | None = None, id_: str | None = None, to_screen: str | None = None) -> dict:
    """Create or replace a tile on a screen (matched by id, else the slug of its title). action, or to_screen (a screen id)."""
    read_mod(mod_id)
    d = _read(mod_id)
    sid = slugify(screen)
    s = next((x for x in d["screens"] if x["id"] == sid), None)
    if s is None:
        raise ValueError(f"{mod_id} has no screen '{screen}'")
    title = (title or "").strip()
    if not title:
        raise ValueError("a tile needs a title")
    target = _target(to_screen, action)
    why = check_action(mod_id, target, d)
    if why:
        raise ValueError(why)
    if target == f"screen:{sid}":
        raise ValueError("a tile cannot open its own screen")
    tid = slugify(id_ or title)
    old = next((t for t in s["tiles"] if t.get("id") == tid), {})
    tile = {"id": tid, "title": title, "subtitle": subtitle or "", "action": target}
    if locked:
        tile["locked"] = locked
    art = _art(mod_id, f"{sid}-{tid}", image, old.get("image"))
    if art:
        tile["image"] = art
    if old:
        s["tiles"][s["tiles"].index(old)] = tile
    else:
        s["tiles"].append(tile)
    _write(mod_id, d)
    return {"mod": mod_id, "screen": sid, "tile": tile, "tiles": len(s["tiles"])}


def move_tile(mod_id: str, screen: str, tile: str, to_index: int) -> dict:
    d = _read(mod_id)
    s = next((x for x in d["screens"] if x["id"] == slugify(screen)), None)
    if s is None:
        raise ValueError(f"{mod_id} has no screen '{screen}'")
    t = next((x for x in s["tiles"] if x.get("id") in (tile, slugify(tile))), None)
    if t is None:
        raise ValueError(f"screen {screen} has no tile '{tile}'")
    s["tiles"].remove(t)
    s["tiles"].insert(max(0, min(int(to_index), len(s["tiles"]))), t)
    _write(mod_id, d)
    return {"mod": mod_id, "screen": s["id"], "order": [x.get("id") for x in s["tiles"]]}


def _drop_art(mod_id: str, rel: str | None) -> None:
    if rel and (mod_dir(mod_id) / "ui" / rel).is_file():
        trash(mod_dir(mod_id) / "ui" / rel, mod_id)


def remove_entry(mod_id: str, entry: str) -> dict:
    d = _read(mod_id)
    gone = [e for e in d["entries"] if e["id"] in (entry, slugify(entry))]
    if not gone:
        raise ValueError(f"{mod_id} has no menu entry '{entry}'")
    d["entries"] = [e for e in d["entries"] if e not in gone]
    for e in gone:
        _drop_art(mod_id, e.get("image"))
    _write(mod_id, d)
    return {"mod": mod_id, "removed": gone[0]["id"]}


def remove_screen(mod_id: str, screen: str) -> dict:
    """Remove a screen with its tiles; entries and tiles that opened it are reported (they need a new target)."""
    d = _read(mod_id)
    sid = slugify(screen)
    s = next((x for x in d["screens"] if x["id"] == sid), None)
    if s is None:
        raise ValueError(f"{mod_id} has no screen '{screen}'")
    d["screens"].remove(s)
    for t in s["tiles"]:
        _drop_art(mod_id, t.get("image"))
    _write(mod_id, d)
    left = [e["id"] for e in d["entries"] if e.get("screen") == sid] + \
           [f"{x['id']}/{t.get('id')}" for x in d["screens"] for t in x["tiles"] if t.get("action") == f"screen:{sid}"]
    return {"mod": mod_id, "removed": sid, "still_open_it": left}


def remove_tile(mod_id: str, screen: str, tile: str) -> dict:
    d = _read(mod_id)
    s = next((x for x in d["screens"] if x["id"] == slugify(screen)), None)
    if s is None:
        raise ValueError(f"{mod_id} has no screen '{screen}'")
    gone = [t for t in s["tiles"] if t.get("id") in (tile, slugify(tile))]
    if not gone:
        raise ValueError(f"screen {screen} has no tile '{tile}'")
    s["tiles"] = [t for t in s["tiles"] if t not in gone]
    _drop_art(mod_id, gone[0].get("image"))
    _write(mod_id, d)
    return {"mod": mod_id, "screen": s["id"], "removed": gone[0].get("id")}


def check(mod_id: str) -> list[str]:
    """Validation: everything the engine would refuse or skip (it logs the same problems)."""
    p = _path(mod_id)
    if not p.is_file():
        return []
    try:
        d = _read(mod_id)
    except (OSError, json.JSONDecodeError) as e:
        return [f"ui/menus.json is not readable: {e}"]
    errors = []
    sids = [s.get("id") for s in d["screens"]]
    for s in d["screens"]:
        if not s.get("id"):
            errors.append("ui/menus.json: a screen without an id")
            continue
        if sids.count(s["id"]) > 1:
            errors.append(f"menus: screen {s['id']} is defined twice")
        if not s.get("tiles"):
            errors.append(f"menus: screen {s['id']} has no tiles")
        for t in s.get("tiles") or []:
            why = check_action(mod_id, t.get("action"), d)
            if why:
                errors.append(f"menus: screen {s['id']}, tile {t.get('title') or t.get('id')}: {why}")
            if t.get("image") and not (mod_dir(mod_id) / "ui" / t["image"]).is_file():
                errors.append(f"menus: screen {s['id']}, tile {t.get('title')}: image {t['image']} not found")
    for e in d["entries"]:
        if not e.get("id"):
            errors.append("ui/menus.json: an entry without an id")
            continue
        if (e.get("place") or "play.solo") not in PLACES:
            errors.append(f"menus: entry {e['id']}: place {e.get('place')} is not one the engine has ({', '.join(PLACES)})")
        target = "screen:" + e["screen"] if e.get("screen") else e.get("action")
        why = check_action(mod_id, target, d)
        if why:
            errors.append(f"menus: entry {e['id']}: {why}")
        if e.get("image") and not (mod_dir(mod_id) / "ui" / e["image"]).is_file():
            errors.append(f"menus: entry {e['id']}: image {e['image']} not found")
    return errors

"""Premium looks for mod cards (FRG-17): the moving "premium" face a card shows when the player owns a premium copy.

TESL: Everlasting gives a mod card the premium look of an original card (its "preset"): a copy of that card's premium
material with the mod art put on it. What moves, and where, is decided by the card's **mask** (one PNG, the same picture
area as the art), and how strongly by a few values. A card file keeps it all in one block:

    "premium": {"preset": "Aela the Huntress", "mask": "art/<slug>-premium-mask.png",
                "values": {"_PanSpeed": [-0.2, 0, 0, 0.24]}, "off": false}

No block (or no "preset") = the default preset, Cartel Arcanist, with the engine's soft default mask (a still centre and
gentle movement toward the edges). "off": true keeps the normal face on premium copies.

What each mask channel does (read from the game's premium shader, forge/handoff/frg17/MASKS.md):
  red   - the art itself ripples (a wavy warp of the painted picture);
  green - the colours cycle and a light pans across;
  blue  - a drifting overlay (clouds, smoke, snow) covers the art;
  alpha - added light and sparkles glow on top.
White = the full effect, black = none, grey = partly. Only the part of the art the card's window shows matters: a mask
painted outside it does nothing a player sees (framing.window and board_window give that window).

The presets Forge offers come from data/premium-presets.tsv (tools/premium_presets.py reads the game's materials once).
A name is offered only when the engine's own rule finds a premium material for it: the first original card, in the
game's set order, whose name matches, and that card's art folder having a Premium/<art>_premium material.
"""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path

from .fsutil import atomic_write, trash
from .game import ON_MAC
from .mods import mod_dir, read_mod

DATA = Path(__file__).parent / "data" / "premium-presets.tsv"
DEFAULT_PRESET = "Cartel Arcanist"
MASK_SUFFIX = "-premium-mask.png"

CHANNELS = (
    {"channel": "R", "colour": "red", "effect": "Ripple",
     "says": "The art itself ripples, like heat haze, water or cloth in the wind. Paint it on what should sway (a cape, "
             "flames, leaves, water). On a face or a body it only wobbles: nothing makes a figure act or move like animation."},
    {"channel": "G", "colour": "green", "effect": "Colour glow",
     "says": "The colours slowly cycle and a light pans across. Strong on presets with a bright glow, so use a little."},
    {"channel": "B", "colour": "blue", "effect": "Drifting overlay",
     "says": "The preset's overlay (clouds, smoke, snow, leaves) drifts over the art and covers it. Good for skies and "
             "backgrounds."},
    {"channel": "A", "colour": "alpha (opacity)", "effect": "Light and sparkles",
     "says": "Added light and sparkles glow on top: embers, snowflakes, magic, sun rays. Paint it where light should be."},
)

# Strength controls: each scales the preset's own value (1 = as the original card has it). Only ranges seen to look
# sensible in the game are offered (hidden survey run B1, 2026-12-08, forge/handoff/frg17/README.md "Strength controls"):
# speed 0 stopped the movement and x3 was faster and clean; ripple x3 tore the art apart on Altmer Dragonknight, while x1.5
# stayed clean on Altmer Dragonknight, Greybeard Mentor and Aela (run B2), so x1.5 is the top; glow x0 and x0.3 tamed
# Altmer Dragonknight's fiery shield, and changes nothing on Aela (no glow); light x3 brightened Aela, Altmer Dragonknight
# and Cartel Arcanist cleanly but washed the already bright Auridon Paladin white, where x0.5 calmed it (run B2).
CONTROLS = (
    {"key": "speed", "label": "Speed", "property": "_PanSpeed", "parts": (0, 1, 2, 3), "min": 0.0, "max": 3.0, "step": 0.25,
     "says": "How fast everything drifts and ripples. 0 stops the movement (the layers still show)."},
    {"key": "ripple", "label": "Ripple strength (red)", "property": "_DistortionFocus", "parts": (2,), "around": 1.0,
     "min": 0.0, "max": 1.5, "step": 0.1, "says": "How far the art bends where the mask is red. x1.5 stayed clean in the game; x3 tore the art apart on a fire preset."},
    {"key": "glow", "label": "Colour glow (green)", "property": "_HSVStrength", "parts": (3,), "min": 0.0, "max": 1.0, "step": 0.05,
     "says": "How strong the colour cycling and panning light are where the mask is green. Presets without a glow (the default, "
             "Aela the Huntress) show no change."},
    {"key": "light", "label": "Light and sparkles (alpha)", "property": "_AddOverlayStrength", "parts": None,
     "min": 0.0, "max": 3.0, "step": 0.25, "says": "How bright the added light and sparkles are where the mask has alpha. Presets that are already bright "
             "(Auridon Paladin) wash out white above x1; lower it for those."},
)
CONTROL_KEYS = {c["key"]: c for c in CONTROLS}

# Own moving textures (FRG-17, "make their own"): the four pictures that move over the art. By default each comes from
# the preset; a creator can bring their own for any of them (read from the game's premium shader:
# forge/handoff/frg17/OWN-TEXTURES.md). The engine loads them repeating; a picture that fails these checks is refused here,
# and the engine would keep the preset's picture for it.
TEXTURE_SUFFIX = "-premium-{slot}.png"
TEXTURE_SLOTS = (
    {"key": "overlay", "shader": "_Overlay", "label": "Drifting overlay", "mask": "blue", "alpha": True,
     "says": "A picture that drifts across the art in a straight line: clouds, smoke, mist, snow, falling leaves. Its "
             "transparency says where it covers the art (clear = the art shows through), and the mask's blue says where "
             "it may appear at all. It needs real transparency: a picture with none would cover everything."},
    {"key": "light", "shader": "_AddOverlay", "label": "Light and sparkles", "mask": "alpha", "alpha": False,
     "says": "Light added on top: sparkles, embers, snowflakes, rays, magic. Paint bright shapes on black; black adds "
             "nothing, and it can only brighten, never darken. Depending on the preset it scrolls in a straight line or "
             "spins around a point (then the picture's width runs around the circle). The mask's alpha says where it shows."},
    {"key": "pan", "shader": "_AddPan", "label": "Colour pan", "mask": "green", "alpha": False,
     "says": "A soft light pattern that sweeps along a swirl and shifts the art's colours where it passes. Bright on "
             "black, soft shapes: fine detail flickers when the card is small in a hand or on the board. The mask's green "
             "says where."},
    {"key": "ripple", "shader": "_Distortion", "label": "Ripple map", "mask": "red", "alpha": False,
     "says": "Not a picture anyone sees: a data picture that tells the art which way to bend. Its red says left or right, "
             "its green up or down, and mid grey (128) means no push. Smooth, cloudy noise in red and green gives a gentle "
             "ripple; a normal painting or photo gives a messy warp. Start from the preset's map and change it softly. "
             "The mask's red says where the art bends."},
)
TEXTURE_KEYS = {s["key"]: s for s in TEXTURE_SLOTS}
TEXTURE_RULES = ("Every picture moves past its own edges, so it must tile: what leaves on one side comes back on the "
                 "other (check it with the 2x2 view). It must be square, with a side that is a power of two from 16 to "
                 "2048 (512 like the originals is a good choice).")
CANNOT = ("No frame-by-frame animation: each picture is one still image that scrolls, swirls or spins as a whole; a walk, "
          "a blink or a flipbook can't be drawn here.",
          "One direction and speed per picture, for the whole card, and one swirl point; the mask only says where and how "
          "strongly.",
          "One picture per slot: one overlay and one light layer, not two clouds at different speeds.",
          "The light only brightens and the overlay only covers: nothing darkens except the overlay's own dark colours.",
          "The ripple bends what is already painted; it can't show what isn't there, and it fades out at the art's edges.",
          "The frame's glow and colours belong to the card frame, shared by every premium card: they can't be changed per card.")


# ---- effect groups ----------------------------------------------------------------------------------------------------
GROUP_WORDS = (
    ("Fire and embers", ("fire", "ember", "spark", "flame", "lava", "orange", "red")),
    ("Snow and frost", ("snow", "flake", "frost", "ice", "crystal")),
    ("Leaves", ("leaves", "leaf")),
    ("Water", ("caustic", "wav", "water", "ripple", "bubble")),
    ("Lightning and magic", ("electric", "energy", "glowrepeater", "purple", "green", "blue", "circlespots", "rune")),
    ("Light and shine", ("light",)),
    ("Clouds, smoke and mist", ("cloud", "smoke", "whisp", "wisp", "fog", "mist", "puff")),
)
GROUP_ORDER = [g for g, _ in GROUP_WORDS] + ["Other movement"]


def _group_word(name: str) -> str | None:
    low = (name or "").lower()
    if not low:
        return None
    for label, words in GROUP_WORDS:
        if any(w in low for w in words):
            return label
    return None


def group_of(sparkles: str, overlay: str, distortion: str) -> str:
    """The effect group of a premium look, from the names of its moving textures (added light/sparkles, drifting overlay,
    warp pattern): the most specific group any of them names wins (fire first, ..., clouds last)."""
    found = [g for g in (_group_word(sparkles), _group_word(distortion), _group_word(overlay)) if g]
    return min(found, key=GROUP_ORDER.index) if found else "Other movement"


# ---- the preset table -------------------------------------------------------------------------------------------------
_TABLE: dict = {}


def table(path: Path | None = None) -> dict[str, dict]:
    """{material path (lower case, e.g. contentpack000/cards/visuals/x/premium/x_premium): row} from the preset table."""
    p = Path(path or DATA)
    if not p.is_file():
        return {}
    key = (str(p), p.stat().st_mtime_ns)
    if key not in _TABLE:
        with open(p, encoding="utf-8", newline="") as f:
            rows = {r["material"].lower(): r for r in csv.DictReader(f, delimiter="\t")}
        _TABLE.clear()
        _TABLE[key] = rows
    return _TABLE[key]


def material_path(image: str) -> str:
    """The premium material the engine loads for an original card image (OfflinePremiumArt.MaterialPath), lower case."""
    image = image.replace("\\", "/")
    folder, name = os.path.dirname(image), os.path.basename(image)
    return (folder.lower() + "/premium/" + name + "_premium").lower()


def _vector(text: str) -> list[float] | None:
    if not text:
        return None
    try:
        return [float(x) for x in text.split(",")]
    except ValueError:
        return None


def _float(text: str) -> float | None:
    try:
        return float(text) if text not in (None, "") else None
    except ValueError:
        return None


def _entry(card: dict, row: dict) -> dict:
    tex = {k: row.get(k) or "" for k in ("_Distortion", "_Overlay", "_AddOverlay", "_AddPan")}
    return {"name": card.get("Name"), "unique_name": (card.get("ResourceId") or {}).get("UniqueName"),
            "id": (card.get("ResourceId") or {}).get("Id"), "group": row.get("group") or "Other movement",
            "material": row["material"], "textures": tex,
            "base": {"_PanSpeed": _vector(row.get("_PanSpeed")), "_DistortionFocus": _vector(row.get("_DistortionFocus")),
                     "_HSVStrength": _vector(row.get("_HSVStrength")), "_AddOverlayStrength": _float(row.get("_AddOverlayStrength"))},
            "default": (card.get("Name") or "").lower() == DEFAULT_PRESET.lower()}


def _resolver(sets: list[dict], rows: dict) -> tuple[dict, dict]:
    """(first original card by lower-case name or unique name, offered entries by lower-case name) under the engine's rule."""
    first: dict[str, dict] = {}
    for s in sets:
        for c in s.get("Cards") or []:
            image = (c or {}).get("Image") or ""
            if not image or image.lower().startswith("mods/"):
                continue
            for key in ((c.get("Name") or "").strip().lower(), ((c.get("ResourceId") or {}).get("UniqueName") or "").strip().lower()):
                if key:
                    first.setdefault(key, c)
    offered = {}
    for key, c in first.items():
        if key != (c.get("Name") or "").strip().lower():
            continue                                    # list each look once, by the name a player knows
        row = rows.get(material_path(c["Image"]))
        if row:
            offered[key] = _entry(c, row)
    return first, offered


_RESOLVED: dict = {}


def _resolved(game) -> tuple[dict, dict]:
    from .cards import load_sets
    sets, rows = load_sets(game), table()
    key = (id(sets), id(rows))
    if _RESOLVED.get("key") != key:
        _RESOLVED.clear()
        _RESOLVED["key"] = key
        _RESOLVED["value"] = _resolver(sets, rows)
    return _RESOLVED["value"]


def resolve(game, name: str) -> dict | None:
    """The preset a premium block's name loads in the game, or None (the engine would keep the normal face)."""
    first, _ = _resolved(game)
    c = first.get((name or "").strip().lower())
    if c is None:
        return None
    row = table().get(material_path(c["Image"]))
    return _entry(c, row) if row else None


def presets(game, q: str | None = None) -> dict:
    """Every preset name that loads in the game, grouped by effect (groups in a fixed order, names sorted)."""
    _, offered = _resolved(game)
    groups: dict[str, list] = {}
    for e in offered.values():
        if q and q.lower() not in (e["name"] or "").lower() and q.lower() not in e["group"].lower():
            continue
        groups.setdefault(e["group"], []).append(e)
    out = []
    for g in sorted(groups, key=lambda g: GROUP_ORDER.index(g) if g in GROUP_ORDER else len(GROUP_ORDER)):
        out.append({"group": g, "presets": sorted(groups[g], key=lambda e: (e["name"] or "").lower())})
    return {"default": DEFAULT_PRESET, "total": sum(len(g["presets"]) for g in out), "groups": out,
            "channels": CHANNELS, "controls": [{k: v for k, v in c.items() if k != "parts"} for c in CONTROLS],
            "texture_slots": TEXTURE_SLOTS, "texture_rules": TEXTURE_RULES, "cannot": CANNOT}


# ---- values ------------------------------------------------------------------------------------------------------------
def values_for(entry: dict, strengths: dict) -> dict:
    """The premium block's "values" for these strengths (1 = the preset's own value; controls left at 1 write nothing)."""
    out = {}
    for key, k in (strengths or {}).items():
        c = CONTROL_KEYS.get(key)
        if c is None:
            raise ValueError(f"unknown premium strength '{key}' (known: {', '.join(CONTROL_KEYS)})")
        k = float(k)
        if not c["min"] <= k <= c["max"]:
            raise ValueError(f"{c['label']} must be between {c['min']:g} and {c['max']:g} (got {k:g})")
        if abs(k - 1.0) < 1e-9:
            continue
        base = entry["base"].get(c["property"])
        if base is None:
            continue                                     # this preset has no such value: nothing to scale
        around = c.get("around", 0.0)
        if c["parts"] is None:
            out[c["property"]] = round(around + (float(base) - around) * k, 4)
        else:
            v = list(base)
            for i in c["parts"]:
                v[i] = round(around + (v[i] - around) * k, 4)
            out[c["property"]] = v
    return out


def _resize(img, size: int, method=None):
    """Resize a mask channel by channel. A mask's four channels are separate effects: Pillow resizes RGBA with
    premultiplied alpha, which would wipe red, green and blue wherever alpha is 0."""
    from PIL import Image
    method = Image.LANCZOS if method is None else method
    if img.size == (size, size):
        return img
    return Image.merge(img.mode, [band.resize((size, size), method) for band in img.split()])


def mask_part(game, mod_id: str, card: str, part: str) -> Path:
    """The card's mask as an opaque picture: part "rgb" (red, green, blue as they are) or "a" (alpha as grey). Browsers
    premultiply alpha when they draw a picture, so the editor's preview reads the channels from these."""
    from PIL import Image
    from .game import workspace
    info = get(game, mod_id, card)
    if not _own(mod_id, info["mask"]):
        raise FileNotFoundError("this card has no mask of its own")
    img = Image.open(_own(mod_id, info["mask"])).convert("RGBA")
    r, g, b, a = img.split()
    out = Image.merge("RGB", (r, g, b)) if part == "rgb" else Image.merge("RGB", (a, a, a))
    dest = workspace() / "cache" / "premium-guides" / mod_id / f"{info['card']}-mask-{'rgb' if part == 'rgb' else 'a'}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    out.save(dest)
    return dest


# ---- reading and writing a card's block ----------------------------------------------------------------------------
def _card_path(mod_id: str, card: str) -> Path:
    from .edits import _card_file
    return _card_file(mod_id, card)


def _own(mod_id: str, rel) -> Path | None:
    """A file the card's block names, only when it is inside the mod and exists (else None: treated as missing, never read,
    shown or moved)."""
    from .fsutil import inside
    f = inside(mod_dir(mod_id), rel)
    return f if f is not None and f.is_file() else None


def get(game, mod_id: str, card: str) -> dict:
    """A card's premium settings as the editor shows them, with the windows the art shows in (image fractions)."""
    from . import framing
    read_mod(mod_id)
    path = _card_path(mod_id, card)
    c = json.loads(path.read_text(encoding="utf-8"))
    slug = c["ResourceId"]["UniqueName"]
    block = c.get("premium") if isinstance(c.get("premium"), dict) else {}
    name = (block.get("preset") or "").strip() or DEFAULT_PRESET
    entry = resolve(game, name)
    mask = block.get("mask")
    scale, x, y = float(c.get("ImageScale") or 1.0), float(c.get("ImageOffsetX") or 0.0), float(c.get("ImageOffsetY") or 0.0)
    meta = (c.get("_mod") or {}).get("premium") or {}
    own = block.get("textures") if isinstance(block.get("textures"), dict) else {}
    tiling = own.get("tiling") if isinstance(own.get("tiling"), dict) else {}
    textures = {}
    for s in TEXTURE_SLOTS:
        f = own.get(s["key"]) if isinstance(own.get(s["key"]), str) else None
        exists = bool(f) and _own(mod_id, f) is not None
        textures[s["key"]] = {"file": f, "url": f"/mod-file/{mod_id}/{f}" if exists else None, "missing": bool(f) and not exists,
                              "preset_texture": ((entry or {}).get("textures") or {}).get(s["shader"]) or None,
                              "tiling": tiling.get(s["key"])}
    return {"mod": mod_id, "card": slug, "name": c.get("Name"), "off": bool(block.get("off")), "preset": name, "textures": textures,
            "preset_set": bool((block.get("preset") or "").strip()), "preset_loads": entry is not None, "preset_info": entry,
            "mask": mask, "mask_url": f"/mod-file/{mod_id}/{mask}" if mask and _own(mod_id, mask) else None,
            "default_mask": not mask, "values": block.get("values") or {}, "strengths": {k: float(v) for k, v in (meta.get("strengths") or {}).items()},
            "art_url": f"/mod-file/{mod_id}/art/{slug}.png" if (mod_dir(mod_id) / "art" / f"{slug}.png").is_file() else None,
            "windows": {"hand": [round(v, 4) for v in framing.window(scale, x, y)],
                        "board": [round(v, 4) for v in framing.board_window(scale, x, y)]}}


def set_premium(game, mod_id: str, card: str, preset: str | None = None, strengths: dict | None = None, off: bool | None = None,
                default: bool = False) -> dict:
    """Change a card's premium look. preset: an original card's name (only names that load are accepted); strengths:
    {speed, ripple, glow, light} multipliers of the preset's own values (1 = unchanged); off: keep the normal face on
    premium copies; default: back to the default look (no block; the mask file stays in art/ for later)."""
    read_mod(mod_id)
    path = _card_path(mod_id, card)
    c = json.loads(path.read_text(encoding="utf-8"))
    block = dict(c.get("premium")) if isinstance(c.get("premium"), dict) else {}
    meta = c["_mod"] if isinstance(c.get("_mod"), dict) else {}
    pmeta = dict(meta.get("premium") or {})
    if default:
        block, pmeta = {}, {}
    if preset is not None:
        name = preset.strip()
        if name and name.lower() != DEFAULT_PRESET.lower():
            if resolve(game, name) is None:
                raise ValueError(f"'{name}' has no premium look the game can load. Pick a name from the preset list.")
            block["preset"] = resolve(game, name)["name"]
        else:
            block.pop("preset", None)
    if strengths is not None:
        merged = {**{k: float(v) for k, v in (pmeta.get("strengths") or {}).items()}, **{k: float(v) for k, v in strengths.items()}}
        pmeta["strengths"] = {k: v for k, v in merged.items() if abs(v - 1.0) > 1e-9}
    entry = resolve(game, block.get("preset") or DEFAULT_PRESET)
    if entry is None:
        raise ValueError(f"the premium preset '{block.get('preset') or DEFAULT_PRESET}' does not load in this game")
    own = {k: v for k, v in (block.get("values") or {}).items() if k not in {x["property"] for x in CONTROLS}}
    values = {**own, **values_for(entry, pmeta.get("strengths") or {})}   # values the editor doesn't own are kept
    if values:
        block["values"] = values
    else:
        block.pop("values", None)
    if off is not None:
        if off:
            block["off"] = True
        else:
            block.pop("off", None)
    if block:
        c["premium"] = block
    else:
        c.pop("premium", None)
    if pmeta:
        meta["premium"] = pmeta
        c["_mod"] = meta
    else:
        meta.pop("premium", None)
    atomic_write(path, json.dumps(c, indent=1, ensure_ascii=False))
    return get(game, mod_id, card)


def import_mask(game, mod_id: str, card: str, src: str) -> dict:
    """A mask PNG for the card: kept as art/<slug>-premium-mask.png (RGBA, the art's square, resized to 512 x 512 unless it
    is larger already, as the originals), written into the card's premium block. The old mask goes to the trash."""
    from PIL import Image
    read_mod(mod_id)
    path = _card_path(mod_id, card)
    c = json.loads(path.read_text(encoding="utf-8"))
    slug = c["ResourceId"]["UniqueName"]
    img = Image.open(src)
    w, h = img.size
    notes = []
    if img.mode != "RGBA":
        if img.mode in ("L", "LA", "P", "RGB", "I", "I;16", "F", "1"):
            notes.append("The mask had no alpha channel: alpha (light and sparkles) is empty." if img.mode in ("L", "RGB", "P", "1", "I", "I;16", "F")
                         else "The mask was greyscale: every channel got the same value.")
        img = img.convert("RGBA")
        if notes and notes[0].startswith("The mask had no alpha"):
            r, g, b, _ = img.split()
            img = Image.merge("RGBA", (r, g, b, Image.new("L", img.size, 0)))
    if abs(w - h) > max(2, 0.01 * max(w, h)):
        side = min(w, h)
        img = img.crop(((w - side) // 2, (h - side) // 2, (w - side) // 2 + side, (h - side) // 2 + side))
        notes.append(f"The mask was {w} x {h}; its centre square was kept, as the art's is.")
    img = _resize(img, max(512, min(img.size[0], 1024)))
    rel = f"art/{slug}{MASK_SUFFIX}"
    dest = mod_dir(mod_id) / rel
    if dest.exists():
        trash(dest, "premium-mask")
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest)
    block = dict(c.get("premium")) if isinstance(c.get("premium"), dict) else {}
    block["mask"] = rel
    c["premium"] = block
    atomic_write(path, json.dumps(c, indent=1, ensure_ascii=False))
    out = get(game, mod_id, card)
    out["notes"] = notes + coverage_notes(dest, out["windows"])
    return out


def remove_mask(game, mod_id: str, card: str) -> dict:
    """Back to the engine's soft default mask (the file goes to the trash)."""
    read_mod(mod_id)
    path = _card_path(mod_id, card)
    c = json.loads(path.read_text(encoding="utf-8"))
    block = dict(c.get("premium")) if isinstance(c.get("premium"), dict) else {}
    mask = block.pop("mask", None)
    if mask and _own(mod_id, mask):
        trash(_own(mod_id, mask), "premium-mask")
    if block:
        c["premium"] = block
    else:
        c.pop("premium", None)
    atomic_write(path, json.dumps(c, indent=1, ensure_ascii=False))
    return get(game, mod_id, card)


# ---- own moving textures ----------------------------------------------------------------------------------------------
def _slot(key: str) -> dict:
    s = TEXTURE_KEYS.get((key or "").strip().lower())
    if s is None:
        raise ValueError(f"unknown texture slot '{key}' (known: {', '.join(TEXTURE_KEYS)})")
    return s


def check_texture(src, key: str) -> list[str]:
    """Why a picture can't be a slot's texture, in plain words (empty = fine): the engine's own checks (readable, square,
    a power of two from 16 to 2048, and for the overlay some transparency)."""
    from PIL import Image
    s = _slot(key)
    try:
        img = Image.open(src)
        img.load()
    except Exception:
        return [f"This file isn't a picture Forge can read. Save it as a PNG."]
    w, h = img.size
    out = []
    if w != h:
        out.append(f"The picture is {w} x {h}. It must be square (for example 512 x 512).")
    side = max(w, h)
    if w == h and (side < 16 or side > 2048 or side & (side - 1)):
        out.append(f"The picture is {w} x {h}. Its side must be a power of two: 16, 32, 64, 128, 256, 512, 1024 or 2048.")
    if s["alpha"]:
        has_alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
        lowest = img.convert("RGBA").getchannel("A").getextrema()[0] if has_alpha else 255
        if lowest >= 250:
            out.append("The overlay has no transparency, so it would cover the whole art. Save it as a PNG with "
                       "transparency: clear where the art should show through.")
    return out


def _save_block(c: dict, path: Path, block: dict):
    if block:
        c["premium"] = block
    else:
        c.pop("premium", None)
    atomic_write(path, json.dumps(c, indent=1, ensure_ascii=False))


def import_texture(game, mod_id: str, card: str, key: str, src: str) -> dict:
    """The creator's own picture for one moving slot, kept as art/<slug>-premium-<slot>.png and written into the card's
    premium block. A picture that fails check_texture is refused (ValueError with the reasons); nothing is changed then."""
    from PIL import Image
    s = _slot(key)
    why = check_texture(src, s["key"])
    if why:
        raise ValueError(" ".join(why))
    read_mod(mod_id)
    path = _card_path(mod_id, card)
    c = json.loads(path.read_text(encoding="utf-8"))
    slug = c["ResourceId"]["UniqueName"]
    rel = "art/" + slug + TEXTURE_SUFFIX.format(slot=s["key"])
    dest = mod_dir(mod_id) / rel
    if dest.exists():
        trash(dest, "premium-texture")
    dest.parent.mkdir(parents=True, exist_ok=True)
    img = Image.open(src)
    img.convert("RGBA" if s["alpha"] or "A" in img.getbands() else "RGB").save(dest)
    block = dict(c.get("premium")) if isinstance(c.get("premium"), dict) else {}
    tex = dict(block.get("textures")) if isinstance(block.get("textures"), dict) else {}
    tex[s["key"]] = rel
    block["textures"] = tex
    _save_block(c, path, block)
    return get(game, mod_id, card)


def remove_texture(game, mod_id: str, card: str, key: str) -> dict:
    """Back to the preset's own picture for one slot (the file goes to the trash; the slot's tiling stays)."""
    s = _slot(key)
    read_mod(mod_id)
    path = _card_path(mod_id, card)
    c = json.loads(path.read_text(encoding="utf-8"))
    block = dict(c.get("premium")) if isinstance(c.get("premium"), dict) else {}
    tex = dict(block.get("textures")) if isinstance(block.get("textures"), dict) else {}
    rel = tex.pop(s["key"], None)
    if rel and _own(mod_id, rel):
        trash(_own(mod_id, rel), "premium-texture")
    if tex:
        block["textures"] = tex
    else:
        block.pop("textures", None)
    _save_block(c, path, block)
    return get(game, mod_id, card)


def set_tiling(game, mod_id: str, card: str, key: str, tiling) -> dict:
    """A slot's tiling: [x, y] repeats across the art (2 = twice), or [x, y, offset x, offset y]; None = the preset's."""
    s = _slot(key)
    if tiling is not None:
        if not isinstance(tiling, (list, tuple)) or len(tiling) not in (2, 4):
            raise ValueError("Tiling is two numbers (across, down) or four (across, down, shift across, shift down).")
        try:
            tiling = [round(float(v), 4) for v in tiling]
        except (TypeError, ValueError):
            raise ValueError("Tiling must be numbers.")
        if not all(0.05 <= abs(v) <= 16 for v in tiling[:2]):
            raise ValueError("Tiling across and down must be between 0.05 and 16.")
    read_mod(mod_id)
    path = _card_path(mod_id, card)
    c = json.loads(path.read_text(encoding="utf-8"))
    block = dict(c.get("premium")) if isinstance(c.get("premium"), dict) else {}
    tex = dict(block.get("textures")) if isinstance(block.get("textures"), dict) else {}
    til = dict(tex.get("tiling")) if isinstance(tex.get("tiling"), dict) else {}
    if tiling is None:
        til.pop(s["key"], None)
    else:
        til[s["key"]] = tiling
    if til:
        tex["tiling"] = til
    else:
        tex.pop("tiling", None)
    if tex:
        block["textures"] = tex
    else:
        block.pop("textures", None)
    _save_block(c, path, block)
    return get(game, mod_id, card)


def preset_slots(game, preset: str) -> dict:
    """The preset's own four moving pictures as PNGs and its tiling, read once from the game's bundles (UnityPy) and kept
    in the workspace cache: {slot key: {"file": Path | None, "texture": name, "size": [w, h], "tiling": [x, y, ox, oy]}}."""
    from .assets import load_index, by_path
    from .game import workspace
    entry = resolve(game, preset or DEFAULT_PRESET)
    if entry is None:
        raise ValueError(f"'{preset}' has no premium look the game can load")
    cache = workspace() / "cache" / "premium-presets" / entry["material"].replace("/", "_")
    info_file = cache / "slots.json"
    if info_file.is_file():
        out = json.loads(info_file.read_text(encoding="utf-8"))
        return {k: {**v, "file": cache / v["file"] if v.get("file") else None} for k, v in out.items()}
    import UnityPy
    sa = Path(game.streaming_assets)
    hit = by_path(load_index(game)).get("assets/" + entry["material"] + ".mat")
    if hit is None:
        raise FileNotFoundError(f"the game's premium material for {entry['name']} wasn't found in its bundles")
    bundle = sa / hit["bundle"]
    files = [bundle]
    manifest = bundle.with_name(bundle.name + ".manifest")
    if manifest.is_file():
        deps, on = [], False
        for line in manifest.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Dependencies:"):
                on = True
            elif on and line.startswith("- "):
                rel = line[2:].strip().replace("\\", "/").split("/osx/" if ON_MAC else "/windows/", 1)[-1]
                if rel.startswith("common000/"):
                    deps.append(sa / rel)
            elif on:
                on = False
        files += [d for d in deps if d.is_file()]
    env = UnityPy.load(*[str(f) for f in files])
    mat = None
    for path, obj in env.container.items():
        if obj.type.name == "Material" and path.lower() == "assets/" + entry["material"] + ".mat":
            mat = obj.read()
            break
    if mat is None:
        raise FileNotFoundError(f"the game's premium material for {entry['name']} couldn't be read")
    envs = dict(mat.m_SavedProperties.m_TexEnvs)
    cache.mkdir(parents=True, exist_ok=True)
    out = {}
    for s in TEXTURE_SLOTS:
        te = envs.get(s["shader"])
        rec = {"file": None, "texture": None, "size": None, "tiling": [1.0, 1.0, 0.0, 0.0]}
        if te is not None:
            rec["tiling"] = [round(float(te.m_Scale.x), 4), round(float(te.m_Scale.y), 4), round(float(te.m_Offset.x), 4), round(float(te.m_Offset.y), 4)]
            try:
                t = te.m_Texture.read() if te.m_Texture and te.m_Texture.path_id else None
            except Exception:
                t = None
            if t is not None:
                name = f"{s['key']}-{t.m_Name}.png"
                t.image.save(cache / name)
                rec.update(file=name, texture=t.m_Name, size=[t.m_Width, t.m_Height])
        out[s["key"]] = rec
    atomic_write(info_file, json.dumps(out, indent=1))
    return {k: {**v, "file": cache / v["file"] if v.get("file") else None} for k, v in out.items()}


def tile_check(game, mod_id: str, card: str, key: str, out: Path | None = None) -> Path:
    """The slot's picture (the card's own, else the preset's) four times, 2 x 2, with faint lines where the copies meet,
    so seams show before the game: a seam is a visible line or jump along the middle cross."""
    from PIL import Image, ImageDraw
    from .game import workspace
    s = _slot(key)
    info = get(game, mod_id, card)
    own = info["textures"][s["key"]]
    if own["url"]:
        src = _own(mod_id, own["file"])
    else:
        src = preset_slots(game, info["preset"])[s["key"]]["file"]
        if src is None:
            raise FileNotFoundError(f"the preset has no {s['label'].lower()} picture")
    img = Image.open(src).convert("RGBA")
    side = 256
    img = img.resize((side, side), Image.LANCZOS)
    pic = Image.new("RGBA", (side * 2, side * 2), (24, 24, 24, 255))
    for x in (0, side):
        for y in (0, side):
            pic.alpha_composite(img, (x, y))
    d = ImageDraw.Draw(pic)
    for v in range(0, side * 2, 16):                     # dotted, so a real seam is still easy to tell from the marks
        d.line([(side, v), (side, v + 4)], fill=(255, 210, 90, 160))
        d.line([(v, side), (v + 4, side)], fill=(255, 210, 90, 160))
    dest = out or workspace() / "cache" / "premium-guides" / mod_id / f"{info['card']}-tile-{s['key']}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    pic.convert("RGB").save(dest)
    return dest


# ---- the guide picture ------------------------------------------------------------------------------------------------
def coverage(mask_file: Path, window: list[float]) -> dict:
    """Per channel: the share of the mask painted (above 10%) overall and inside the window (image fractions)."""
    from PIL import Image
    img = Image.open(mask_file).convert("RGBA")
    n = img.size[0]
    small = _resize(img, 128) if n > 128 else img
    m = small.size[0]
    l, t, r, b = [min(max(v, 0.0), 1.0) for v in window]
    box = (int(l * m), int(t * m), max(int(l * m) + 1, int(r * m)), max(int(t * m) + 1, int(b * m)))
    out = {}
    for i, ch in enumerate("RGBA"):
        band = small.getchannel(i)
        whole = band.point(lambda v: 255 if v > 25 else 0).histogram()[255] / (m * m)
        inner = band.crop(box)
        inside = inner.point(lambda v: 255 if v > 25 else 0).histogram()[255] / max(1, inner.size[0] * inner.size[1])
        out[ch] = {"painted": round(whole, 3), "in_window": round(inside, 3)}
    return out


def coverage_notes(mask_file: Path, windows: dict) -> list[str]:
    cov = coverage(mask_file, windows["board"])
    notes = []
    names = {c["channel"]: f"{c['colour']} ({c['effect'].lower()})" for c in CHANNELS}
    for ch, v in cov.items():
        if v["painted"] > 0.005 and v["in_window"] < 0.02:
            notes.append(f"Most of the {names[ch]} is painted outside the part of the art the card shows; players won't see it.")
    if cov["A"]["painted"] > 0.97:
        notes.append("Alpha is full everywhere (a picture saved without transparency?): light and sparkles cover the whole "
                     "card. Make the mask transparent except where light should be.")
    if all(v["painted"] <= 0.005 for v in cov.values()):
        notes.append("The mask is black everywhere: nothing will move.")
    return notes


def guide(game, mod_id: str, card: str, channel: str = "all", out: Path | None = None) -> Path:
    """A picture for painting and checking a mask: the art, darkened outside the windows the card shows (hand: solid
    outline; board: dashed), with the mask's channels drawn over it in their colours (red, green, blue; alpha as white).
    channel: all | R | G | B | A | none. Written to the workspace cache (or `out`)."""
    from PIL import Image, ImageDraw
    from .game import workspace
    info = get(game, mod_id, card)
    slug = info["card"]
    art_file = mod_dir(mod_id) / "art" / f"{slug}.png"
    size = 512
    base = Image.open(art_file).convert("RGB").resize((size, size), Image.LANCZOS) if art_file.is_file() else Image.new("RGB", (size, size), (40, 40, 40))
    hand, board = info["windows"]["hand"], info["windows"]["board"]
    px = lambda w: [round(v * size) for v in w]
    shade = Image.new("L", (size, size), 110)
    d = ImageDraw.Draw(shade)
    for w in (board, hand):
        d.rectangle(px(w), fill=255)
    pic = Image.composite(base, Image.new("RGB", (size, size), (0, 0, 0)), shade)
    channel = (channel or "all").upper()
    if info["mask"] and _own(mod_id, info["mask"]) and channel != "NONE":
        mask = _resize(Image.open(_own(mod_id, info["mask"])).convert("RGBA"), size)
        colours = {"R": (255, 40, 40), "G": (40, 230, 70), "B": (60, 120, 255), "A": (255, 255, 255)}
        for i, ch in enumerate("RGBA"):
            if channel not in ("ALL", ch):
                continue
            amount = mask.getchannel(i).point(lambda v: int(v * 0.7))
            pic = Image.composite(Image.new("RGB", (size, size), colours[ch]), pic, amount)
    d = ImageDraw.Draw(pic)
    l, t, r, b = px(board)
    for y in range(t, b, 12):                       # dashed: the board window
        d.line([(l, y), (l, min(y + 6, b))], fill=(255, 210, 90), width=2)
        d.line([(r, y), (r, min(y + 6, b))], fill=(255, 210, 90), width=2)
    for x in range(l, r, 12):
        d.line([(x, t), (min(x + 6, r), t)], fill=(255, 210, 90), width=2)
        d.line([(x, b), (min(x + 6, r), b)], fill=(255, 210, 90), width=2)
    d.rectangle(px(hand), outline=(255, 255, 255), width=3)
    dest = out or workspace() / "cache" / "premium-guides" / mod_id / f"{slug}-{channel.lower()}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    pic.save(dest)
    return dest


def template(game, mod_id: str, card: str, out: Path | None = None) -> Path:
    """A black 1024 x 1024 starting mask with the windows outlined faintly in grey and the art at low opacity, to paint on
    in any paint program (keep the outlines and the faint art out of the final mask: paint the channels, then hide this
    layer)."""
    from PIL import Image, ImageDraw
    from .game import workspace
    info = get(game, mod_id, card)
    slug = info["card"]
    size = 1024
    art_file = mod_dir(mod_id) / "art" / f"{slug}.png"
    pic = Image.new("RGB", (size, size), (0, 0, 0))
    if art_file.is_file():
        pic = Image.blend(pic, Image.open(art_file).convert("RGB").resize((size, size), Image.LANCZOS), 0.35)
    d = ImageDraw.Draw(pic)
    d.rectangle([round(v * size) for v in info["windows"]["board"]], outline=(200, 170, 80), width=3)
    d.rectangle([round(v * size) for v in info["windows"]["hand"]], outline=(220, 220, 220), width=4)
    dest = out or workspace() / "cache" / "premium-guides" / mod_id / f"{slug}-template.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    pic.save(dest)
    return dest


# ---- check -------------------------------------------------------------------------------------------------------------
def problems(game, mod_id: str, cards: list[dict]) -> tuple[list[str], list[str]]:
    """(errors, warnings) for the mod's premium blocks, as the engine would treat them."""
    errors, warnings = [], []
    root = mod_dir(mod_id).resolve()
    for c in cards:
        block = c.get("premium")
        if block is None:
            continue
        slug = (c.get("ResourceId") or {}).get("UniqueName")
        if not isinstance(block, dict):
            errors.append(f"{slug}: \"premium\" must be a block of settings")
            continue
        if block.get("off") is True:
            continue
        name = (block.get("preset") or "").strip()
        if name and resolve(game, name) is None:
            errors.append(f"{slug}: premium preset \"{name}\" has no premium look the game can load (the card keeps its normal face)")
        mask = block.get("mask")
        if mask is not None:
            p = (mod_dir(mod_id) / str(mask)).resolve()
            if root not in p.parents or not p.is_file():
                errors.append(f"{slug}: premium mask {mask} not found (the card keeps its normal face)")
        values = block.get("values")
        if values is not None and not isinstance(values, dict):
            errors.append(f"{slug}: premium \"values\" must be a block of shader values")
        for k, v in (values or {}).items():
            ok = isinstance(v, (int, float)) and not isinstance(v, bool) or (isinstance(v, list) and len(v) == 4
                                                                              and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v))
            if not ok:
                errors.append(f"{slug}: premium value {k} must be a number or 4 numbers")
            elif not k.startswith("_"):
                warnings.append(f"{slug}: premium value {k} is not a shader value name (they start with _); the game ignores it")
        tex = block.get("textures")
        if tex is not None and not isinstance(tex, dict):
            errors.append(f"{slug}: premium \"textures\" must be a block of pictures")
            tex = None
        for k, v in (tex or {}).items():
            if k == "tiling":
                for tk, tv in (v.items() if isinstance(v, dict) else []):
                    if tk not in TEXTURE_KEYS or not (isinstance(tv, list) and len(tv) in (2, 4) and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in tv)):
                        warnings.append(f"{slug}: premium tiling for {tk} must be [across, down] or 4 numbers on overlay, light, pan or ripple; the game ignores it")
                continue
            if k not in TEXTURE_KEYS or not isinstance(v, str):
                warnings.append(f"{slug}: premium texture {k} is not overlay, light, pan or ripple; the game ignores it")
                continue
            p = (mod_dir(mod_id) / v).resolve()
            if root not in p.parents or not p.is_file():
                warnings.append(f"{slug}: premium {k} picture {v} not found; the game uses the preset's")
                continue
            for why in check_texture(p, k):
                warnings.append(f"{slug}: premium {k} picture {v}: {why} The game uses the preset's.")
    return errors, warnings

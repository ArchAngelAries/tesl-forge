"""Set icons: the small emblem of a mod's card set in the game's collection set filter, beside the original sets' icons.

Layout: mods/<id>/art/set-icon.png, 128 x 128 with transparency (the engine also reads "set_icon" in mod.json, a PNG path
in the mod folder). Original set icons are flat light glyphs on transparency; a picture works too and is shown as is.
Without an icon the game shows TESL: Everlasting's default mod-set badge (a ring and a star), so every set has one.
`default_set_icon` draws a badge from the mod's initials instead, for creators who want their own without making art.
Engines before set icons simply show no icon (as before), so no mod level is needed.
"""
from __future__ import annotations

from pathlib import Path

from .fsutil import trash
from .mods import mod_dir, read_mod

ICON_SIZE = 128
GLYPH = (236, 228, 210, 255)   # the light parchment colour of the original glyphs


def _path(mod_id: str) -> Path:
    return mod_dir(mod_id) / "art" / "set-icon.png"


def _has_cards(mod_id: str) -> bool:
    d = mod_dir(mod_id) / "cards"
    return d.is_dir() and any(d.glob("*.json"))


def set_icon_info(mod_id: str) -> dict:
    read_mod(mod_id)
    p = _path(mod_id)
    return {"mod": mod_id, "has_icon": p.is_file(), "path": "art/set-icon.png" if p.is_file() else None,
            "has_cards": _has_cards(mod_id), "shown": "own icon" if p.is_file() else "default badge"}


def save_set_icon(mod_id: str, image: str) -> dict:
    """Use an image as the set icon: centre-cropped to a square and scaled to 128 x 128, transparency kept."""
    from PIL import Image
    read_mod(mod_id)
    src = Path(image)
    if not src.is_file():
        raise ValueError(f"image not found: {image}")
    dest = _path(mod_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        im = im.convert("RGBA")
        side = min(im.width, im.height)
        left, top = (im.width - side) // 2, (im.height - side) // 2
        im.crop((left, top, left + side, top + side)).resize((ICON_SIZE, ICON_SIZE), Image.LANCZOS).save(dest)
    return set_icon_info(mod_id)


def _initials(name: str) -> str:
    words = [w for w in "".join(c if c.isalnum() else " " for c in name).split() if w.lower() not in ("the", "of", "a", "an", "and")]
    if not words:
        return "?"
    return (words[0][0] + (words[1][0] if len(words) > 1 else "")).upper()


def default_set_icon(mod_id: str, text: str | None = None) -> dict:
    """Draw a badge: the mod's initials (or `text`, up to 2 characters) in a ring, light glyph on transparency."""
    from PIL import Image, ImageDraw, ImageFont
    meta = read_mod(mod_id)
    letters = (text or _initials(meta.get("name") or mod_id)).strip()[:2].upper() or "?"
    scale = 4   # drawn large, then scaled down: smooth edges
    n = ICON_SIZE * scale
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    w = 9 * scale
    d.ellipse((5 * scale, 5 * scale, n - 5 * scale, n - 5 * scale), outline=GLYPH, width=w)
    font = ImageFont.load_default(size=(58 if len(letters) > 1 else 70) * scale)
    box = d.textbbox((0, 0), letters, font=font)
    d.text(((n - (box[2] - box[0])) / 2 - box[0], (n - (box[3] - box[1])) / 2 - box[1]), letters, font=font, fill=GLYPH)
    dest = _path(mod_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.resize((ICON_SIZE, ICON_SIZE), Image.LANCZOS).save(dest)
    out = set_icon_info(mod_id)
    out["letters"] = letters
    return out


def remove_set_icon(mod_id: str) -> dict:
    read_mod(mod_id)
    p = _path(mod_id)
    if not p.is_file():
        raise ValueError(f"{mod_id} has no set icon")
    trash(p)
    out = set_icon_info(mod_id)
    out["removed"] = "set-icon"
    return out


def check(mod_id: str) -> list[str]:
    """Validation notes: a missing or unreadable icon (warnings only; the game always shows something)."""
    notes: list[str] = []
    p = _path(mod_id)
    if not p.is_file():
        if _has_cards(mod_id):
            notes.append("warning: no set icon (art/set-icon.png); the collection's set filter shows the default badge")
        return notes
    try:
        from PIL import Image
        with Image.open(p) as im:
            if im.width != im.height:
                notes.append(f"warning: set icon is {im.width}x{im.height}; a square icon (128x128) fits the set filter")
    except Exception as e:  # noqa: BLE001 - any unreadable file is reported, not raised
        notes.append(f"error: set icon is not a readable image ({e})")
    return notes

"""Card art framing: where a mod card's art sits in the card's art window.

The game places card art with three fields of the card (ImageScale, ImageOffsetX, ImageOffsetY). Measured in TESL:
Everlasting's own card renderer (2026-11-10, a position-coded gradient image), the part of a square art image that the
card's art window shows, in image fractions (x right, y down from the top), is:

    width  = 0.537 * scale            height = 0.645 * scale
    centre x = 0.503 + 0.505 * (scale - 1) + ImageOffsetX
    centre y = 0.432 - 0.566 * (scale - 1) - ImageOffsetY

So scale above 1 shows more of the picture (the art looks smaller), +X shows more of the right side, +Y more of the
top. When the window runs past the picture's edge the game smears the edge pixels, so a good frame keeps the window
inside the picture. The top of the window sits under the card's name plate.

A creature on the board uses the same three fields (the client's CardFullView sets them on the card material for every
layout) but shows a taller part of the picture: about as wide as the hand window, starting 0.076 * scale above the
hand window's top and 0.946 * scale tall (measured 2026-12-05 in hidden matches with edge-marked pictures, FRG-29). So a
scale above about 1.05 can't keep the board inside the picture, and a frame whose hand window starts at the picture's
top smears the top edge on the board. TESL: Everlasting 1.0.10 (ENG-118) keeps the board window inside the picture
itself for mod cards, so new cards keep the hand frame they always had; board_safe_frame() and reframe_old() remain an
opt-in for players on older versions.
"""
from __future__ import annotations

import json
from pathlib import Path

from .fsutil import atomic_write
from .mods import mod_dir, read_mod

W0, H0 = 0.537, 0.645
CX0, CX1 = 0.503, 0.505
CY0, CY1 = 0.432, -0.566
NAME_PLATE = 0.06          # share of the window height hidden under the name/type plates
MAX_SCALE = 1.5            # the window's height stays inside the picture up to about 1.55
BOARD_ABOVE, BOARD_H = 0.076, 0.946   # the board's window: starts BOARD_ABOVE * scale above the hand window, BOARD_H * scale tall
BOARD_MARGIN = 0.005       # room kept between the board window and the picture's edge (the measurement is about +-0.01)
BOARD_MAX_SCALE = 1.05     # the largest scale whose board window still fits the picture's height (1 / 0.946 = 1.057)
BOARD_SAFE_SCALE = 1.04    # board_safe_frame(): a slight step back that the board still fits, with a little room


def window(scale: float, x: float = 0.0, y: float = 0.0) -> tuple[float, float, float, float]:
    """(left, top, right, bottom) of the visible window, in image fractions."""
    w, h = W0 * scale, H0 * scale
    cx = CX0 + CX1 * (scale - 1) + x
    cy = CY0 + CY1 * (scale - 1) - y
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


def board_window(scale: float, x: float = 0.0, y: float = 0.0) -> tuple[float, float, float, float]:
    """(left, top, right, bottom) of the part of the picture a creature on the board shows."""
    l, t, r, _ = window(scale, x, y)
    top = t - BOARD_ABOVE * scale
    return l, top, r, top + BOARD_H * scale


def _board_cy(scale: float, cy: float) -> float:
    """The hand window's centre `cy`, moved as little as possible so the board window stays inside the picture's height
    with BOARD_MARGIN of room for the measurement (centred in the picture when the scale is too large for that)."""
    h = H0 * scale
    lo = h / 2 + BOARD_ABOVE * scale + BOARD_MARGIN                     # board top just inside the picture's top
    hi = 1 - BOARD_H * scale + h / 2 + BOARD_ABOVE * scale - BOARD_MARGIN   # board bottom just inside its bottom
    return (lo + hi) / 2 if lo > hi else min(max(cy, lo), hi)


def offsets(scale: float, cx: float, cy: float) -> tuple[float, float]:
    """ImageOffsetX/Y that centre the window on (cx, cy) at this scale."""
    return round(cx - (CX0 + CX1 * (scale - 1)), 3), round((CY0 + CY1 * (scale - 1)) - cy, 3)


def visible_inside(scale: float, x: float, y: float, tolerance: float = 0.01, board: bool = False) -> bool:
    """True when the hand window (and, with `board`, the board window too) stays inside the picture."""
    l, t, r, b = window(scale, x, y)
    if board:
        _, bt, _, bb = board_window(scale, x, y)
        t, b = min(t, bt), max(b, bb)
    return l >= -tolerance and t >= -tolerance and r <= 1 + tolerance and b <= 1 + tolerance


def fit(keep: tuple[float, float, float, float], start_scale: float = 1.05, max_scale: float = 1.25) -> dict:
    """The gentlest frame that shows the `keep` box (x0, y0, x1, y1 in image fractions: a head with a little hair and
    chin) below the name plate: first shift the window to the head (scale `start_scale`, a slight step back), and step
    back further only while the head still doesn't fit inside the picture, up to `max_scale`."""
    x0, y0, x1, y1 = keep
    scale = start_scale
    while True:
        w, h = W0 * scale, H0 * scale
        plate = NAME_PLATE * h + 0.02 * h
        cy = (y0 - plate) + h / 2                        # head top just below the name plate
        cy = min(max(cy, h / 2), 1 - h / 2)              # window stays inside the picture
        cx = min(max((x0 + x1) / 2, w / 2), 1 - w / 2)
        top = cy - h / 2 + plate
        fits = y0 >= top - 0.005 and y1 <= cy + h / 2 - 0.25 * h and x0 >= cx - w / 2 and x1 <= cx + w / 2
        if fits or scale >= max_scale:
            break
        scale = round(scale + 0.02, 2)
    x, y = offsets(scale, cx, cy)
    return {"scale": round(scale, 2), "x": x, "y": y, "window": [round(v, 3) for v in window(scale, x, y)]}


def top_frame(scale: float = 1.12, top: float = 0.0) -> dict:
    """A slight step back with the window anchored at the top of the picture and centred across it: generated card
    art puts the subject's head in its upper part, so this shows the whole head without running past the edges."""
    w, h = W0 * scale, H0 * scale
    cy = min(top + h / 2, 1 - h / 2)
    x, y = offsets(scale, 0.5, cy)
    return {"scale": scale, "x": x, "y": y, "window": [round(v, 3) for v in window(scale, x, y)]}


def board_safe_frame(scale: float = BOARD_SAFE_SCALE) -> dict:
    """The highest frame whose board window stays inside the picture, centred across it (FRG-29). Used only by the
    opt-in reframe_old(): on TESL: Everlasting older than 1.0.10 the board otherwise smears the picture's top row. The
    hand view then starts about 0.09 lower in the picture and the art looks about 8% larger."""
    cy = (_board_cy(scale, 0.0) + _board_cy(scale, 1.0)) / 2   # the board window centred in the room it has
    x, y = offsets(scale, 0.5, cy)
    return {"scale": scale, "x": x, "y": y, "window": [round(v, 3) for v in window(scale, x, y)]}


def head_cut(face: tuple[float, float, float, float], scale: float, x: float, y: float) -> bool:
    """True when the face itself (not just hair) reaches above the name plate or past a side of the window."""
    l, t, r, b = window(scale, x, y)
    return face[1] < t + NAME_PLATE * H0 * scale or face[0] < l or face[2] > r


def default_frame(scale: float = 1.2) -> dict:
    """For art with no head to find (items, creatures, scenes): a slight step back, centred a little high so the name
    plate doesn't cover the subject's top."""
    w, h = W0 * scale, H0 * scale
    cy = max(h / 2, 0.47)
    x, y = offsets(scale, 0.5, min(cy, 1 - h / 2))
    return {"scale": scale, "x": x, "y": y, "window": [round(v, 3) for v in window(scale, x, y)]}


def _card_path(mod_id: str, card: str) -> Path:
    d = mod_dir(mod_id) / "cards"
    for f in sorted(d.glob("*.json")):
        c = json.loads(f.read_text(encoding="utf-8"))
        if card.lower() in (f.stem.lower(), str(c.get("Name", "")).lower(), str(c["ResourceId"]["Id"])):
            return f
    raise ValueError(f"{mod_id} has no card '{card}'")


def current(mod_id: str, card: str) -> dict:
    c = json.loads(_card_path(mod_id, card).read_text(encoding="utf-8"))
    s, x, y = float(c.get("ImageScale") or 1.0), float(c.get("ImageOffsetX") or 0.0), float(c.get("ImageOffsetY") or 0.0)
    return {"scale": s, "x": x, "y": y, "window": [round(v, 3) for v in window(s, x, y)]}


def set_frame(mod_id: str, card: str, scale: float, x: float, y: float) -> dict:
    """Write a card's art frame (ImageScale/ImageOffsetX/ImageOffsetY). The art file itself is not touched."""
    read_mod(mod_id)
    if not 0.5 <= scale <= 2.0:
        raise ValueError("scale must be between 0.5 and 2.0")
    path = _card_path(mod_id, card)
    c = json.loads(path.read_text(encoding="utf-8"))
    before = {"scale": c.get("ImageScale"), "x": c.get("ImageOffsetX"), "y": c.get("ImageOffsetY")}
    c["ImageScale"], c["ImageOffsetX"], c["ImageOffsetY"] = round(scale, 3), round(x, 3), round(y, 3)
    atomic_write(path, json.dumps(c, indent=1, ensure_ascii=False))
    return {"mod": mod_id, "card": c.get("Name"), "before": before, "after": {"scale": c["ImageScale"], "x": c["ImageOffsetX"], "y": c["ImageOffsetY"]},
            "inside_picture": visible_inside(scale, x, y),                       # the hand view
            "board_inside_picture": visible_inside(scale, x, y, board=True)}     # information only (FRG-29)


def small_frames(focus: float = 0.15, hanger_scale: float = 1.0, history_scale: float = 1.75) -> dict:
    """Framing of the small views (deck list row, history log, hover strip) for art whose subject's face or centre sits at
    height `focus` (0 = top). Measured with the game's own deck-list row (2026-11-13): at ListImageScale 1 the row shows an
    18%-tall band whose top is at 0.41 + ListImageOffsetY, so the band is centred on the focus; ListImageOffsetX 0.12 moves a
    centred face right of the card name (the art centre otherwise sits at 66% of the row, under longer names). History and hover views
    shift towards the focus only as far as the art still fills their frame. Generated portraits have faces near 0.12-0.17."""
    def clamp(v, lo, hi):
        return max(lo, min(hi, v))
    out = {"ListImageScale": 1.0, "ListImageOffsetX": 0.12, "ListImageOffsetY": round(clamp(focus - 0.50, -0.41, 0.41), 3)}
    for pre, s in (("HangerImage", hanger_scale), ("HistoryLogItemImage", history_scale)):
        room = max(0.0, (s - 1.0) / 2.0)
        out[pre + "Scale"], out[pre + "OffsetX"], out[pre + "OffsetY"] = s, 0.0, round(clamp((focus - 0.5) * s, -room, room), 3)
    return out


# FRG-29: Forge's standard new-card frame; on TESL: Everlasting older than 1.0.10 the board runs past the picture's top (stretched top row).
OLD_NEW_CARD_FRAME = (1.12, -0.064, 0.003)


def _frame_of(c: dict) -> tuple[float, float, float]:
    return (round(float(c.get("ImageScale") or 1.0), 3), round(float(c.get("ImageOffsetX") or 0.0), 3),
            round(float(c.get("ImageOffsetY") or 0.0), 3))


def _mod_card_files(mod_id: str):
    for f in sorted((mod_dir(mod_id) / "cards").glob("*.json")):
        yield f, json.loads(f.read_text(encoding="utf-8"))


def board_check(mod_id: str) -> dict:
    """Information only: how many of a mod's cards still have the old new-card frame, and how many run past the picture on
    the board (that includes frames chosen on purpose and template frames; nothing is flagged as a problem)."""
    read_mod(mod_id)
    old, outside, total, reframed = [], [], 0, 0
    for _, c in _mod_card_files(mod_id):
        total += 1
        reframed += bool((c.get("_mod") or {}).get("frame_before"))
        fr = _frame_of(c)
        if fr == OLD_NEW_CARD_FRAME:
            old.append(c.get("Name"))
        if not visible_inside(*fr, board=True):
            outside.append(c.get("Name"))
    return {"mod": mod_id, "cards": total, "old_frame": len(old), "old_frame_cards": old, "board_outside": len(outside),
            "reframed": reframed}


def reframe_old(mod_id: str, apply: bool = False) -> dict:
    """The per-mod "fix the board view" action: cards that still have exactly the old new-card frame get the current one
    (board_safe_frame()). Without `apply` it only counts. Each changed card keeps its old frame in _mod.frame_before, so
    restore_old_frames() can put it back; the change is also one undo step (Undo / Overview > History)."""
    read_mod(mod_id)
    new = board_safe_frame()
    after = (new["scale"], new["x"], new["y"])
    rows = []
    for path, c in _mod_card_files(mod_id):
        before = _frame_of(c)
        if before != OLD_NEW_CARD_FRAME:
            continue
        rows.append({"card": c.get("Name"), "before": list(before), "after": list(after)})
        if apply:
            c["ImageScale"], c["ImageOffsetX"], c["ImageOffsetY"] = after
            c.setdefault("_mod", {})["frame_before"] = list(before)
            atomic_write(path, json.dumps(c, indent=1, ensure_ascii=False), encoding="utf-8")
    left = board_check(mod_id)["old_frame"]
    return {"mod": mod_id, "applied": apply, "old_frame_before": len(rows), "changed": len(rows) if apply else 0,
            "old_frame_after": left, "rows": rows}


def restore_old_frames(mod_id: str) -> dict:
    """Undo reframe_old for a mod: cards whose frame is still the one it set get their kept frame back."""
    read_mod(mod_id)
    new = board_safe_frame()
    current = (new["scale"], new["x"], new["y"])
    rows = []
    for path, c in _mod_card_files(mod_id):
        kept = (c.get("_mod") or {}).get("frame_before")
        if not kept:
            continue
        if _frame_of(c) != current:      # changed again since: leave the newer frame, drop nothing
            rows.append({"card": c.get("Name"), "restored": False, "why": "frame changed since"})
            continue
        c["ImageScale"], c["ImageOffsetX"], c["ImageOffsetY"] = kept
        del c["_mod"]["frame_before"]
        atomic_write(path, json.dumps(c, indent=1, ensure_ascii=False), encoding="utf-8")
        rows.append({"card": c.get("Name"), "restored": True, "frame": kept})
    return {"mod": mod_id, "restored": sum(r["restored"] for r in rows), "rows": rows}

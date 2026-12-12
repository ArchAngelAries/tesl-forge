"""Writes tesl_suite/data/premium-presets.tsv: every original premium card material, with the moving textures and base
values its premium look uses and an effect group, so Forge's card editor can offer premium presets grouped by effect.

  python tools/premium_presets.py [--game <game folder>] [--out tesl_suite/data/premium-presets.tsv]

Maintainers only, players never run this (Forge ships the table). Reads the game's bundles with UnityPy and never changes
them. FRG-17: a mod card's "premium" block names an original card; TESL: Everlasting copies that card's premium material
(contentpack.../Cards/Visuals/<art>/Premium/<art>_premium) and puts the mod art and mask on it. Forge offers a name only
when this table has that material, so every name it offers loads in the game.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tesl_suite import game as game_mod  # noqa: E402
from tesl_suite.audio_support import unitypy  # noqa: E402
from tesl_suite.premium import group_of  # noqa: E402

TEXTURES = ("_Distortion", "_Overlay", "_AddOverlay", "_AddPan")
VECTORS = ("_PanSpeed", "_HSVStrength", "_DistortionFocus", "_OverlayPan", "_OverlayTint", "_AddOverlayTint", "_AdditivePanTint")
FLOATS = ("_AddOverlayStrength", "_AddOverlayRadial", "_Brightness")

def _num(v: float) -> str:
    return ("%.3f" % v).rstrip("0").rstrip(".") if v == v else "0"


def read(game) -> list[dict]:
    UnityPy = unitypy()
    sa = Path(game.streaming_assets)
    from tesl_suite import assets
    index = assets.load_index(game)
    # every bundle with a premium card material (the manifests list them; no bundle is opened to find them)
    files = sorted({str(sa / e["bundle"]) for e in index["entries"]
                    if e["kind"] == "material" and "/premium/" in e["path"].lower()})
    # the textures the materials point to, and the premium shader
    files += [str(p) for p in sorted((sa / "common000").glob("texture_*")) if p.suffix != ".manifest"]
    files.append(str(sa / "common000" / "assets_4"))
    env = UnityPy.load(*files)
    rows = []
    for path, obj in env.container.items():
        low = path.lower()
        if obj.type.name != "Material" or "/premium/" not in low or not low.endswith(".mat"):
            continue
        m = obj.read()
        tex = {}
        for name, t in m.m_SavedProperties.m_TexEnvs:
            if name in TEXTURES:
                try:
                    tex[name] = t.m_Texture.read().m_Name if t.m_Texture and t.m_Texture.path_id else ""
                except Exception:
                    tex[name] = ""
        cols = {k: (v.r, v.g, v.b, v.a) for k, v in m.m_SavedProperties.m_Colors}
        floats = dict(m.m_SavedProperties.m_Floats)
        row = {"material": low[len("assets/"):-len(".mat")] if low.startswith("assets/") else low[:-len(".mat")]}
        for k in TEXTURES:
            row[k] = tex.get(k, "")
        for k in VECTORS:
            row[k] = ",".join(_num(x) for x in cols[k]) if k in cols else ""
        for k in FLOATS:
            row[k] = _num(floats[k]) if k in floats else ""
        row["group"] = group_of(tex.get("_AddOverlay", ""), tex.get("_Overlay", ""), tex.get("_Distortion", ""))
        rows.append(row)
    rows.sort(key=lambda r: r["material"])
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--game")
    ap.add_argument("--out", default=str(ROOT / "tesl_suite" / "data" / "premium-presets.tsv"))
    a = ap.parse_args()
    rows = read(game_mod.find_install(a.game))
    cols = ["material", *TEXTURES, *VECTORS, *FLOATS, "group"]
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, cols, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} premium materials -> {a.out}")


if __name__ == "__main__":
    main()

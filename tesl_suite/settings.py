"""User settings of this computer: workspace/settings.json in the Forge home (never shipped, never shared).

  game_dirs   extra TESL install folders (a second copy, a Bethesda.net install)   [list of folders]
  steam_dirs  extra Steam folders to look for the game (and Blender) in             [list of folders]
  blender     path to blender.exe; empty = find it automatically
  ffmpeg      path to ffmpeg; empty = find it on PATH
  ffprobe     path to ffprobe; empty = find it on PATH

Empty values mean "detect automatically". Nothing machine-specific is built into the program: every place on this
computer comes from here, from the Windows registry, from environment variables or from PATH.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

DEFAULTS = {"game_dirs": [], "steam_dirs": [], "blender": "", "ffmpeg": "", "ffprobe": ""}
LISTS = ("game_dirs", "steam_dirs")
PATHS = ("blender", "ffmpeg", "ffprobe")


def path() -> Path:
    from .game import SUITE_ROOT
    return SUITE_ROOT / "workspace" / "settings.json"


def _raw() -> dict:
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load() -> dict:
    """All settings: the saved ones over the defaults (unknown keys are kept, so nothing is lost)."""
    raw = _raw()
    out = {**DEFAULTS, **raw}
    for k in LISTS:
        out[k] = [d for d in out[k] if isinstance(d, str) and d.strip()] if isinstance(out[k], list) else []
    for k in PATHS:
        out[k] = out[k].strip() if isinstance(out[k], str) else ""
    return out


def get(key: str):
    return load().get(key, DEFAULTS.get(key))


def save(changes: dict) -> dict:
    """Change some settings (only the known ones; lists are replaced as a whole). Returns all settings."""
    from .fsutil import atomic_write
    unknown = [k for k in changes if k not in DEFAULTS]
    if unknown:
        raise ValueError(f"Unknown setting {', '.join(unknown)}: one of {', '.join(DEFAULTS)}")
    data = _raw()
    for k, v in changes.items():
        if k in LISTS:
            if isinstance(v, str):
                v = [x for x in v.replace("\n", ";").split(";")]
            data[k] = [str(x).strip() for x in v if str(x).strip()]
        else:
            v = "" if v is None else str(v).strip()
            if v and not Path(v).exists():
                raise ValueError(f"{k}: '{v}' does not exist")
            data[k] = v
    # FRG-42: a game's data folder, a folder inside a game or its .exe is kept as that game folder; a game folder given as a
    # Steam folder moves to the game folders (Save says so, per folder: folder_report)
    from .game import game_root_of, DATA_FOLDER
    if "game_dirs" in changes or "steam_dirs" in changes:
        games = [str(game_root_of(d)) if (game_root_of(d) / DATA_FOLDER).is_dir() else d for d in data.get("game_dirs", [])]
        steam = []
        for d in data.get("steam_dirs", []):
            r = game_root_of(d)
            (games if (r / DATA_FOLDER).is_dir() else steam).append(str(r) if (r / DATA_FOLDER).is_dir() else d)
        dedup = lambda xs: [x for i, x in enumerate(xs) if os.path.normcase(x) not in [os.path.normcase(y) for y in xs[:i]]]
        data["game_dirs"], data["steam_dirs"] = dedup(games), dedup(steam)
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(p, json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return load()


def folder_report(changes: dict) -> list[dict]:
    """FRG-42: per folder given in game_dirs / steam_dirs, what Forge found there (game.describe_folder), in plain words."""
    from .game import describe_folder
    out = []
    for key, steam in (("game_dirs", False), ("steam_dirs", True)):
        v = changes.get(key)
        if v is None:
            continue
        items = v.replace("\n", ";").split(";") if isinstance(v, str) else v
        out += [describe_folder(str(x).strip(), steam) for x in items if str(x).strip()]
    return out


def remember_game_dir(folder: str) -> None:
    dirs = [d for d in get("game_dirs") if d != folder]
    save({"game_dirs": [folder] + dirs})


# ---- finding things on this computer ---------------------------------------------------------------------------
def program_files() -> list[Path]:
    seen, out = set(), []
    for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        v = os.environ.get(var)
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(Path(v))
    return out


def steam_roots() -> list[Path]:
    """Steam folders: the registry, Program Files/Steam, and the ones in the settings."""
    roots: list[Path] = []
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                roots.append(Path(winreg.QueryValueEx(k, "SteamPath")[0]))
        except OSError:
            pass
    roots += [p / "Steam" for p in program_files()]
    if sys.platform == "darwin":
        roots.append(Path.home() / "Library" / "Application Support" / "Steam")
    roots += [Path(d) for d in get("steam_dirs")]
    return roots


def find_tool(name: str) -> str | None:
    """A helper program (ffmpeg, ffprobe): the setting if it works, else PATH."""
    chosen = get(name)
    if chosen and Path(chosen).is_file():
        return chosen
    if sys.platform == "darwin":
        # Homebrew's folders: an app opened from the Finder doesn't have them in its PATH. ffmpeg-full comes first, because
        # the plain ffmpeg there has no Vorbis encoder, which mod audio needs.
        found = shutil.which(name, path=":".join(f"{b}/{d}" for d in ("opt/ffmpeg-full/bin", "bin") for b in ("/opt/homebrew", "/usr/local")))
        if found:
            return found
    return shutil.which(name)


def find_blender() -> str | None:
    chosen = get("blender")
    if chosen and Path(chosen).is_file():
        return chosen
    found = shutil.which("blender")
    if found:
        return found
    mac = Path("/Applications/Blender.app/Contents/MacOS/Blender")
    if sys.platform == "darwin" and mac.is_file():
        return str(mac)
    roots = [p / "Blender Foundation" for p in program_files()] + [r / "steamapps" / "common" / "Blender" for r in steam_roots()]
    exes = sorted((p for r in roots if r.is_dir() for p in r.rglob("blender.exe")), key=lambda p: p.parent.name, reverse=True)
    return str(exes[0]) if exes else None

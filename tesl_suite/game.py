"""Locate TESL installs next to the suite and describe their data folders."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, asdict
from pathlib import Path

GAME_FOLDER = "The Elder Scrolls Legends"
ON_MAC = sys.platform == "darwin"
DATA_FOLDER = "app.app/Contents/Resources/Data" if ON_MAC else "The Elder Scrolls Legends_Data"
# What starts the game. macOS: BepInEx's start script, because the app alone starts without TESL: Everlasting.
START = "run_bepinex.sh" if ON_MAC else "The Elder Scrolls Legends.exe"
CODE_ROOT = Path(__file__).resolve().parent.parent   # the program (a checkout or zip, or the installed app's bundle)
FROZEN = bool(getattr(sys, "frozen", False))          # the installed "TESL Forge.exe"


def _documents() -> Path:
    """The user's Documents folder (also when it is moved, e.g. to OneDrive)."""
    if sys.platform == "win32":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Documents"


def app_data() -> Path:
    """%APPDATA%, where Forge and TESL: Everlasting leave each other a pointer. macOS: ~/.config, the folder the game's Mono
    gives for it."""
    home = Path.home() / ".config" if ON_MAC else Path.home()
    return Path(os.environ.get("APPDATA") or (ON_MAC and os.environ.get("XDG_CONFIG_HOME")) or home)


# Where mods, the workspace and the enabled-mod list live. A checkout or zip keeps them in its own folder; the installed
# app keeps them in Documents/TESL Forge, so updating or uninstalling the program never touches anyone's mods.
# TESL_FORGE_HOME overrides both.
SUITE_ROOT = Path(os.environ["TESL_FORGE_HOME"]) if os.environ.get("TESL_FORGE_HOME") else (_documents() / "TESL Forge" if FROZEN else CODE_ROOT)


def first_run_setup() -> None:
    """Installed app: create the data folder and copy the bundled sample mods in once (never over a mod that exists)."""
    import shutil
    (SUITE_ROOT / "mods").mkdir(parents=True, exist_ok=True)
    (SUITE_ROOT / "deploy").mkdir(exist_ok=True)
    bundled = CODE_ROOT / "bundled-mods"
    if bundled.is_dir():
        for m in bundled.iterdir():
            if m.is_dir() and not (SUITE_ROOT / "mods" / m.name).exists():
                shutil.copytree(m, SUITE_ROOT / "mods" / m.name)


def _steam_libraries() -> list[Path]:
    """Steam library folders (registry SteamPath + steamapps/libraryfolders.vdf)."""
    roots: list[Path] = []
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                roots.append(Path(winreg.QueryValueEx(k, "SteamPath")[0]))
        except OSError:
            pass
    from . import settings
    roots += settings.steam_roots()
    libs: list[Path] = []
    for r in roots:
        vdf = r / "steamapps" / "libraryfolders.vdf"
        try:
            text = vdf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        libs.append(r)
        for line in text.splitlines():
            parts = line.strip().split('"')
            if len(parts) >= 4 and parts[1] == "path":
                libs.append(Path(parts[3].replace("\\\\", "\\")))
    return libs


@dataclass
class GameInstall:
    root: str
    data: str
    streaming_assets: str
    managed: str
    bundles: int
    original_rules: str | None

    def to_dict(self) -> dict:
        return asdict(self)


def game_root_of(folder: str | Path) -> Path:
    """FRG-42: the game folder for a folder a player typed or picked: the game folder itself, its
    "The Elder Scrolls Legends_Data" folder or any folder inside the game folder, the game's .exe, or the folder that
    holds the game folder. Anything else is returned as it was given."""
    p = Path(str(folder).strip().strip('"'))
    if p.suffix.lower() == ".exe":
        p = p.parent
    for q in (p, *p.parents):
        if (q / DATA_FOLDER).is_dir():
            return q
    if (p / GAME_FOLDER / DATA_FOLDER).is_dir():
        return p / GAME_FOLDER
    return p


def _plugin_data(root: Path) -> Path:
    return root / "BepInEx" / "plugins" / "TESLOffline" / "data"


def describe_folder(folder: str, steam: bool = False) -> dict:
    """FRG-42: what Forge finds in a folder from Settings, in plain words. kind: everlasting (a TESL game with
    TESL: Everlasting), game (a TESL game without it), steam (a Steam folder), none (nothing Forge can use)."""
    root = game_root_of(folder)
    inst = _install_at(root)
    used = "" if os.path.normcase(str(root)) == os.path.normcase(str(Path(folder.strip().strip('"')))) else f" (used as the game folder: {root})"
    vdf = Path(folder.strip().strip('"')) / "steamapps" / "libraryfolders.vdf"   # what the Steam lookup itself reads
    ok = False
    if inst and inst.original_rules:
        kind, said, ok = "everlasting", f"{folder}: a TESL game with TESL: Everlasting{used}.", True
    elif inst:
        kind, said = "game", (f"{folder}: a TESL game without TESL: Everlasting{used}; Forge needs TESL: Everlasting there "
                              f"(it looked in {_plugin_data(root)}).")
    elif (root / DATA_FOLDER).is_dir():
        kind, said = "none", (f"{folder}: the game's data folder is there, but without its StreamingAssets folder, so it is "
                              "not a complete TESL game.")
    elif steam and vdf.is_file():
        game = vdf.parent / "common" / GAME_FOLDER
        found = _install_at(game)
        ok = bool(found and found.original_rules)
        kind = "steam"
        said = f"{folder}: a Steam folder" + (
            " with The Elder Scrolls Legends and TESL: Everlasting." if ok else
            " with The Elder Scrolls Legends, without TESL: Everlasting." if found else
            ", without The Elder Scrolls Legends in it.")
    else:
        kind = "none"
        said = (f"{folder}: no TESL game there" + (" and not a Steam folder (no steamapps\\libraryfolders.vdf)" if steam else "")
                + f". A game folder holds the folder \"{DATA_FOLDER}\".")
    if steam and kind in ("everlasting", "game"):
        said += " It is a game folder, not a Steam folder, so Forge uses it as a game folder."
    return {"folder": folder, "game_folder": str(root), "kind": kind, "ok": ok, "message": said}


def _candidates() -> list[Path]:
    env = os.environ.get("TESL_GAME_DIR")
    found = []
    if env:
        found.append(Path(env))
    # The suite lives next to the game folder of the version it mods.
    found.append(CODE_ROOT.parent / GAME_FOLDER)
    # More install folders (a second copy, a Bethesda.net install): "game_dirs" in workspace/settings.json (tesl settings),
    # kept on this computer only, after the Steam libraries.
    # Steam libraries come first (the installed app lives elsewhere); the extra folders are second copies.
    found += [lib / "steamapps" / "common" / GAME_FOLDER for lib in _steam_libraries()]
    from . import settings
    found += [game_root_of(d) for d in settings.get("game_dirs")]   # FRG-42: a _Data folder or .exe counts as its game
    found += [r for r in (game_root_of(d) for d in settings.get("steam_dirs")) if (r / DATA_FOLDER).is_dir()]   # a game folder given as Steam folder
    return found


def _engine_checkouts(game_root: Path) -> list[Path]:
    """TESL: Everlasting development checkouts: the one its build records in %APPDATA%/TESL Everlasting/dev-root.txt, then
    the old <game>/.analysis/offline-engine."""
    out = []
    try:
        pointer = app_data() / "TESL Everlasting" / "dev-root.txt"
        if pointer.is_file():
            out.append(Path(pointer.read_text(encoding="utf-8").strip()))
    except (OSError, ValueError):
        pass
    out.append(game_root / ".analysis" / "offline-engine")
    return out


def card_data(game: GameInstall) -> str:
    """The card data file, or an error that says in plain words where Forge looked and what to do."""
    if game.original_rules and Path(game.original_rules).is_file():
        return game.original_rules
    # FRG-42: every game folder Forge looked in, the extra ones too (a folder named with --game is the only one looked in)
    roots, seen = [Path(game.root)], {os.path.normcase(str(Path(game.root)))}
    lookup = [r for r in _candidates() if _install_at(r)]
    if any(os.path.normcase(str(r)) in seen for r in lookup):
        for r in lookup:
            key = os.path.normcase(str(r))
            if key not in seen:
                seen.add(key)
                roots.append(r)
    if len(roots) == 1:
        raise FileNotFoundError(f"TESL: Everlasting's card data wasn't found. Forge looked in {_plugin_data(roots[0])}. To fix "
                                "this, install TESL: Everlasting in that game folder, or add a game folder that has it under "
                                "Settings > Extra game folders.")
    looked = "; ".join(f"{r} (in {_plugin_data(r)})" for r in roots)
    raise FileNotFoundError(f"TESL: Everlasting's card data wasn't found. Forge looked in these game folders: {looked}. To fix "
                            "this, install TESL: Everlasting in one of them, or add a game folder that has it under "
                            "Settings > Extra game folders.")


def _install_at(root: Path) -> GameInstall | None:
    data = root / DATA_FOLDER
    if not (data.is_dir() and (data / "StreamingAssets").is_dir()):
        return None
    sa = data / "StreamingAssets"
    bundles = sum(1 for p in sa.rglob("*.manifest"))
    # the engine's card rules: a development checkout, else the installed TESL: Everlasting plugin
    rel = Path("data") / "original-rules" / "card-rule-graphs.jsonl.gz"
    rules = next((d / rel for d in _engine_checkouts(root) if (d / rel).is_file()),
                 root / "BepInEx" / "plugins" / "TESLOffline" / rel)
    return GameInstall(str(root), str(data), str(sa), str(data / "Managed"), bundles, str(rules) if rules.is_file() else None)


def find_install(explicit: str | None = None) -> GameInstall:
    """The first game folder that has TESL: Everlasting's card data, in the usual order; if none has it, the first game
    folder (so its page can say what is missing). A folder named on the command line is used as it is."""
    found = None
    for root in [Path(explicit)] if explicit else _candidates():
        install = _install_at(root)
        if install and install.original_rules:
            return install
        found = found or install
    if found:
        return found
    raise FileNotFoundError("No TESL install found. Set TESL_GAME_DIR or pass --game.")


def workspace() -> Path:
    path = SUITE_ROOT / "workspace"
    path.mkdir(exist_ok=True)
    return path


def assert_outside_game(path: Path, game: GameInstall) -> None:
    """The suite never writes into a game folder."""
    target = path.resolve()
    root = Path(game.root).resolve()
    if target == root or root in target.parents:
        raise PermissionError(f"Refusing to write inside the game folder: {target}")


def write_location_pointer() -> None:
    """Tell TESL: Everlasting where TESL Forge is (its enabled-mod list), wherever Forge is installed: a one-line file in
    %APPDATA%/TESL Forge/location.txt, outside the game folder."""
    try:
        target = app_data() / "TESL Forge" / "location.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_text(encoding="utf-8").strip() != str(SUITE_ROOT):
            target.write_text(str(SUITE_ROOT), encoding="utf-8")
    except OSError:
        pass

"""Game-audio support (FMOD) for the installed TESL Forge.

Decoding the game's own sounds needs the FMOD Engine library (fmod.dll, proprietary, Firelight Technologies). Its free
licence doesn't let us redistribute it in TESL Forge (see NOTICE.md), so the installed app ships without it. On request
(the user clicks "Get game-audio support"), it downloads the same fmod_toolkit package that `pip` installs in the zip
version, from PyPI, verifies its SHA-256 from PyPI's own listing, and keeps only fmod.dll in
Documents/TESL Forge/runtime/fmod/, used on this computer only. Everything else in TESL Forge works without it.
Credit: audio decoding uses FMOD Studio by Firelight Technologies Pty Ltd (through fmod_toolkit), when installed.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import io
import json
import os
import sys
import types
import urllib.request
import zipfile
from pathlib import Path

from .game import FROZEN, ON_MAC, SUITE_ROOT

PACKAGE, VERSION = "fmod-toolkit", "0.1.3"   # the version TESL Forge is tested with (requirements: via UnityPy)
MEMBER = "fmod_toolkit/libfmod/" + ("Darwin/libfmod.dylib" if ON_MAC else "Windows/x64/fmod.dll")
WHEEL = "macosx" if ON_MAC else "win_amd64"


def dll() -> Path:
    return SUITE_ROOT / "runtime" / "fmod" / Path(MEMBER).name


def _bundled() -> Path | None:
    """fmod_toolkit's own copy (the zip version: installed by pip on this computer)."""
    # found without importing it: importing loads fmod.dll at once and fails when it is missing
    try:
        import importlib.util
        spec = importlib.util.find_spec("fmod_toolkit")
        if spec is None or not spec.origin:
            return None
        p = Path(spec.origin).parent.parent / MEMBER
        return p if p.is_file() else None
    except Exception:
        return None


def apply() -> bool:
    """Point fmod_toolkit at a downloaded fmod.dll when there is one. Returns whether game audio can be decoded."""
    if dll().is_file():
        os.environ["PYFMODEX_DLL_PATH"] = str(dll())
        return True
    return _bundled() is not None


def unitypy():
    """UnityPy, without loading FMOD. Its export package imports fmod_toolkit for every kind of asset, and that loads
    fmod.dll at once, so without it even pictures fail. A stand-in takes fmod_toolkit's place, and only decoding a sound
    loads the real one."""
    if "fmod_toolkit" not in sys.modules:
        stand_in = types.ModuleType("fmod_toolkit")
        stand_in.__spec__ = importlib.util.find_spec("fmod_toolkit")   # so _bundled() still finds it

        def raw_to_wav(*args, **kwargs):
            apply()
            if sys.modules.get("fmod_toolkit") is stand_in:
                del sys.modules["fmod_toolkit"]
            try:
                return importlib.import_module("fmod_toolkit").raw_to_wav(*args, **kwargs)
            except (ImportError, OSError, RuntimeError) as e:
                sys.modules.setdefault("fmod_toolkit", stand_in)
                raise RuntimeError(f"Decoding the game's own sounds needs game-audio support (FMOD). Get it once from the Sounds page. ({e})") from e

        stand_in.raw_to_wav = raw_to_wav
        sys.modules["fmod_toolkit"] = stand_in
    import UnityPy
    return UnityPy


def status() -> dict:
    return {"available": apply(), "downloaded": dll().is_file(), "installed_app": FROZEN,
            "source": f"https://pypi.org/project/{PACKAGE}/{VERSION}/"}


def install() -> dict:
    """Download fmod_toolkit from PyPI (on the user's request), verify it, keep fmod.dll."""
    with urllib.request.urlopen(f"https://pypi.org/pypi/{PACKAGE}/{VERSION}/json", timeout=30) as r:
        info = json.load(r)
    files = [f for f in info.get("urls", []) if f.get("packagetype") == "bdist_wheel"]
    files.sort(key=lambda f: (WHEEL not in f["filename"], f["filename"]))   # this system's wheel first, else a universal one
    for f in files:
        with urllib.request.urlopen(f["url"], timeout=120) as r:
            data = r.read()
        if hashlib.sha256(data).hexdigest() != f.get("digests", {}).get("sha256"):
            raise ValueError(f"{f['filename']}: checksum does not match PyPI's listing; nothing was kept")
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if MEMBER not in z.namelist():
                continue
            target = dll()
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(z.read(MEMBER))
            tmp.replace(target)
            (target.parent / "SOURCE.txt").write_text(
                f"{target.name} from {f['filename']} ({f['url']}), sha256 of the wheel {f['digests']['sha256']}.\n"
                "FMOD Engine by Firelight Technologies Pty Ltd; proprietary, used on this computer only (https://www.fmod.com/legal).\n",
                encoding="utf-8")
            apply()
            return {**status(), "file": f["filename"]}
    raise ValueError("PyPI has no fmod_toolkit wheel with " + Path(MEMBER).name)

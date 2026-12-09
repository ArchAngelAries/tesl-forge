"""Mod packages: export a mod as a shareable .zip, install mods from a .zip, a folder or an https link, uninstall.

A package is a zip with one folder <mod-id>/ (the mod, as in mods/<mod-id>/) and package.json at the root:
{"format": 1, "id", "name", "version", "requires_engine", "class", "fingerprint", "features"} - what a community index or a
server needs to know (the fingerprint is compat.fingerprint of the mod folder).
Installing only accepts content files (data, images, audio, 3D models, text); programs and scripts are refused, as are paths
that would leave the mod folder. An installed older version is moved to workspace/backups first; uninstalled mods go to
workspace/trash (recoverable). Installed mods are validated and checked for compatibility but not enabled unless asked.
"""
from __future__ import annotations

import datetime
import json
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from . import compat
from .game import workspace
from .mods import ID_RE, MODS, mod_dir, read_mod, set_enabled

ALLOWED = {".json", ".png", ".jpg", ".jpeg", ".ogg", ".wav", ".mp3", ".flac", ".m4a", ".obj", ".mtl", ".glb", ".gltf", ".bin",
           ".txt", ".md", ".tsv", ".csv"}
MAX_FILES, MAX_BYTES = 20000, 4 * 1024 ** 3


def _stamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def export_mod(mod_id: str, out: str | None = None) -> dict:
    meta = read_mod(mod_id)
    from .fsutil import inside, outside_paths
    leaving = outside_paths(mod_dir(mod_id))
    if leaving:   # never copy a file from outside the mod into a package
        raise ValueError("refused: the mod names files outside its folder, so it was not exported: " + "; ".join(leaving[:10]))
    compat.stamp(mod_id)
    feats = compat.features(mod_id)
    info = {"format": 1, "id": mod_id, "name": meta.get("name", mod_id), "version": meta.get("version") or "1.0.0",
            "requires_engine": compat.required_engine(feats), "class": compat.multiplayer_class(feats),
            "fingerprint": compat.fingerprint(mod_id), "features": feats,
            "dependencies": compat.manifest(mod_id)["dependencies"], "conflicts": compat.manifest(mod_id)["conflicts"]}
    target = Path(out) if out else workspace() / "exports" / f"{mod_id}-{info['version']}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    root = mod_dir(mod_id)
    from . import details
    info["description"] = meta.get("description", ""); info["author"] = meta.get("author", "")
    info["changelog"] = (meta.get("changelog") or [])[:20]
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("package.json", json.dumps(info, indent=1, ensure_ascii=False))
        z.writestr("README.md", details.readme(mod_id, feats, info["class"], info["requires_engine"]))
        z.writestr("CHANGELOG.md", details.changelog_md(mod_id))
        preview = inside(root, meta.get("preview"))
        if preview is not None and preview.is_file():
            z.write(preview, "preview.png")
        for p in sorted(x for x in root.rglob("*") if x.is_file() and inside(root, x.relative_to(root).as_posix()) is not None):
            z.write(p, f"{mod_id}/{p.relative_to(root).as_posix()}")
    return {"mod": mod_id, "file": str(target), "bytes": target.stat().st_size, "package": info}


def _check_names(names: list[str]) -> list[str]:
    bad = []
    for n in names:
        p = PurePosixPath(n.replace("\\", "/"))
        if n.endswith("/"):
            continue
        if p.is_absolute() or ".." in p.parts or (p.parts and ":" in p.parts[0]):
            bad.append(f"{n}: path leaves the mod folder")
        elif p.suffix.lower() not in ALLOWED:
            bad.append(f"{n}: file type {p.suffix or '(none)'} is not allowed in mods")
    return bad


def _trash_folder(mod_id: str) -> Path:
    """A new folder name in the trash for a whole mod (Uninstalled mods); never one that exists."""
    kept = workspace() / "trash" / f"{mod_id}-{_stamp()}"
    n = 2
    while kept.exists():
        kept = kept.with_name(f"{mod_id}-{_stamp()}-{n}"); n += 1
    kept.parent.mkdir(parents=True, exist_ok=True)
    return kept


def _same_files(a: Path, b: Path) -> bool:
    """Two mod folders with the same files (mod.json compared without what Forge adds to it, requires_engine)."""
    def files(root: Path) -> dict:
        out = {}
        for p in root.rglob("*"):
            if p.is_file():
                rel = p.relative_to(root).as_posix()
                data = p.read_bytes()
                if rel == "mod.json":
                    try:
                        meta = json.loads(data.decode("utf-8")); meta.pop("requires_engine", None)
                        data = json.dumps(meta, sort_keys=True).encode("utf-8")
                    except ValueError:
                        pass
                out[rel] = data
        return out
    try:
        return files(a) == files(b)
    except OSError:
        return False


def _mod_root(folder: Path) -> Path:
    """The folder holding mod.json (the folder itself or its only mod subfolder)."""
    if (folder / "mod.json").is_file():
        return folder
    found = [p.parent for p in folder.glob("*/mod.json")]
    if len(found) != 1:
        raise ValueError("the package must contain exactly one mod (a folder with mod.json)")
    return found[0]


def install(source: str, enable: bool = False, force: bool = False) -> dict:
    """Install a mod from a .zip, a folder or an https:// link to a .zip."""
    work = Path(tempfile.mkdtemp(prefix="tesl-install-"))
    try:
        src = source
        if source.lower().startswith("https://"):
            dest = work / "download.zip"
            with urllib.request.urlopen(source, timeout=60) as r, open(dest, "wb") as f:
                shutil.copyfileobj(r, f, length=1 << 20)
            src = str(dest)
        elif source.lower().startswith("http://"):
            raise ValueError("only https links are accepted")
        path = Path(src)
        if path.is_dir():
            from .fsutil import outside_paths
            links = [x for x in outside_paths(path) if ": is a link" in x]
            if links:   # copying would follow the link and bring in files from outside the folder
                raise ValueError("refused: " + "; ".join(links[:10]))
            names = [p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()]
            bad = _check_names(names)
            if bad:
                raise ValueError("refused: " + "; ".join(bad[:10]))
            unpacked = work / "mod"
            shutil.copytree(path, unpacked)
        elif zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                infos = [i for i in z.infolist() if not i.is_dir()]
                if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_BYTES:
                    raise ValueError("refused: the package is too large")
                bad = _check_names([i.filename for i in infos if i.filename != "package.json"])
                bad += [f"{i.filename}: is a link; links are not allowed in mods" for i in infos
                        if (i.external_attr >> 16) & 0o170000 == 0o120000]
                if bad:
                    raise ValueError("refused: " + "; ".join(bad[:10]))
                unpacked = work / "mod"
                for i in infos:   # each entry written only inside the unpack folder (the names were checked above too)
                    target = (unpacked / i.filename.replace("\\", "/")).resolve()
                    if unpacked.resolve() not in target.parents:
                        raise ValueError(f"refused: {i.filename}: path leaves the mod folder")
                z.extractall(unpacked)
                (unpacked / "package.json").unlink(missing_ok=True)
        else:
            raise ValueError(f"not a mod folder or .zip: {source}")
        root = _mod_root(unpacked)
        from .fsutil import outside_paths
        leaving = outside_paths(root)
        if leaving:   # a mod that names files outside its own folder is never installed
            raise ValueError("refused: " + "; ".join(leaving[:10]))
        meta = json.loads((root / "mod.json").read_text(encoding="utf-8"))
        mod_id = meta.get("id") or ""
        if not ID_RE.match(mod_id):
            raise ValueError(f"mod.json has an invalid id: {mod_id!r}")
        version = meta.get("version") or "1.0.0"
        target = MODS / mod_id
        replaced = None
        if target.exists():
            if _same_files(root, target):   # the same files: nothing to do
                return {"mod": mod_id, "version": version, "installed": str(target), "replaced": None, "unchanged": True,
                        "note": f"{mod_id} {version} is already installed with the same files; nothing changed",
                        "valid": None, "errors": [], "compatibility": []}
            old = read_mod(mod_id).get("version") or "1.0.0"
            if compat._parse(version) <= compat._parse(old) and not force:
                raise ValueError(f"{mod_id} {old} is already installed (this is {version}); use force to replace it")
            # the installed copy goes to Uninstalled mods (restore or delete it there); the new one takes its place, so it
            # stays enabled or off as it was
            kept = _trash_folder(mod_id)
            try:   # a rename on the same drive: it moves the whole folder or nothing
                target.rename(kept)
            except OSError as e:
                raise ValueError(f"{mod_id} could not be replaced (is one of its files open?); nothing changed: {e}")
            replaced = {"version": old, "kept_as": kept.name}
        else:
            from . import removal
            same = next((d for d in removal._uninstalled_dirs() if removal._uninstalled_id(d) == mod_id and _same_files(root, d)), None)
            if same is not None:   # the same files as an uninstalled copy: bring that one back instead of a second copy
                removal.restore_mod(same.name)
                result = {"mod": mod_id, "version": version, "installed": str(target), "replaced": None, "restored": same.name,
                          "note": f"{mod_id} {version} was in Uninstalled mods with the same files; it is back (turned off)",
                          "valid": None, "errors": [], "compatibility": compat.check_enable(mod_id)["blocked"]}
                if enable:
                    result["enabled"] = set_enabled(mod_id, True, force)["enabled"]
                return result
        try:
            shutil.copytree(root, target)
        except Exception:
            if replaced:   # put the installed copy back exactly as it was
                shutil.rmtree(target, ignore_errors=True)
                (workspace() / "trash" / replaced["kept_as"]).rename(target)
            raise
        from . import removal
        older = [d.name for d in removal._uninstalled_dirs() if removal._uninstalled_id(d) == mod_id]
        note = (f"The copy that was installed ({replaced['version']}) is now under Uninstalled mods; you can restore or delete it there."
                if replaced else "An older copy you uninstalled earlier is still kept under Uninstalled mods; you can delete it there."
                if older else None)
        from .mods import validate
        from . import api
        try:
            game = api._game()
        except Exception:
            game = None
        try:   # the mod is installed now; a check that crashes is reported, never an error that hides the installed mod
            valid = validate(game, mod_id) if game is not None else {"valid": None, "errors": []}
        except Exception as e:
            valid = {"valid": False, "errors": [f"the mod could not be checked ({type(e).__name__}: {e}); open it to see what is wrong"]}
        check = compat.check_enable(mod_id)
        result = {"mod": mod_id, "version": version, "installed": str(target), "replaced": replaced, "note": note, "older_uninstalled": older,
                  "valid": valid.get("valid"), "errors": valid.get("errors", [])[:20], "compatibility": check["blocked"]}
        if enable:
            result["enabled"] = set_enabled(mod_id, True, force)["enabled"]
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


def uninstall(mod_id: str) -> dict:
    read_mod(mod_id)
    try:
        set_enabled(mod_id, False)
    except Exception:
        pass
    trash = _trash_folder(mod_id)
    shutil.move(str(mod_dir(mod_id)), str(trash))
    return {"mod": mod_id, "moved_to": str(trash)}

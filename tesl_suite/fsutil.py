"""Safe file operations shared by every module, and the per-mod undo history.

atomic_write: writes a temporary file next to the target, then replaces it in one step, so a crash or power loss never
leaves a half-written mod.json, story.json or manifest (which would stop the whole mod from loading).
trash: deletes by moving into workspace/trash/<time>-<name>, so removed stories, images, sounds and boards can be restored.
History: inside `operation(label)` (every change from the app, the CLI or an MCP tool) each atomic_write remembers the file's
earlier text and each trash remembers where the file went. The operation is saved per mod in workspace/history/<mod>/;
undo(mod) puts the files back as they were (and saves what it replaced as a redo step), redo(mod) re-applies it.
Binary files copied in place (art, audio) are not versioned; deletes of them are (through the trash).
"""
from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import shutil
import stat
import threading
from pathlib import Path


def is_link(path) -> bool:
    """A symbolic link or a Windows junction (any reparse point). Works on Python 3.10 (Path.is_junction is 3.12+)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))

# ---- paths a mod names (its JSON) ----------------------------------------------------------------------------------------
FILE_EXTS = (".png", ".jpg", ".jpeg", ".ogg", ".wav", ".mp3", ".flac", ".m4a", ".obj", ".mtl", ".glb", ".gltf", ".bin", ".fbx",
             ".blend", ".json", ".txt", ".md", ".tsv", ".csv")


def leaves(rel) -> bool:
    """A file path written in a mod that is absolute (C:/, /x, //server, C:x) or climbs out with "..": it would name a
    file outside the mod's folder, whatever subfolder it is read from."""
    if not isinstance(rel, str) or not rel:
        return False
    s = rel.replace("\\", "/")
    parts = s.split("/")
    return s.startswith("/") or ":" in s or ".." in parts


_WEB = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_DRIVE = re.compile(r"^[A-Za-z]:(?=\S)")


def names_outside(text) -> bool:
    """A string in a mod's JSON shaped like a file path that leaves the mod: it starts at a root (/x, //server, C:/x, C:x)
    or has ".." as one of its folders. A web address (https://.../a.png) or a sentence such as "Note: see readme.txt" is
    not a path, so the check and install don't count it (and no file is ever read from it: inside() refuses both)."""
    if not isinstance(text, str) or not text or _WEB.match(text):
        return False
    s = text.replace("\\", "/")
    return s.startswith("/") or bool(_DRIVE.match(s)) or ".." in s.split("/")


def inside(root, rel) -> Path | None:
    """root / rel when it stays inside root: not absolute, no drive, no "..", and no link on the way that leads out.
    None otherwise, so a caller treats the file as missing and never reads, shows, moves or writes it."""
    if not isinstance(rel, str) or not rel or leaves(rel):
        return None
    base = Path(root)
    full = (base / rel).resolve()
    top = base.resolve()
    if full != top and top not in full.parents:
        return None
    return base / rel


def outside_paths(root) -> list[str]:
    """Every file path in a mod's JSON that leads outside the mod (absolute, a drive, "..") and every link or junction in
    its folder, in plain words. Empty when the mod keeps to its own folder."""
    root = Path(root)
    out = []
    stack = [root]
    while stack:                                   # walk without following links or junctions
        d = stack.pop()
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for p in entries:
            rel = p.relative_to(root).as_posix()
            if is_link(p):
                out.append(f"{rel}: is a link to another place; put the file itself in the mod")
            elif p.is_dir():
                stack.append(p)
            elif p.suffix.lower() == ".json":
                try:
                    data = json.loads(p.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError):
                    continue
                def walk(o, where):
                    if isinstance(o, dict):
                        for k, v in o.items():
                            walk(v, f"{where}.{k}" if where else str(k))
                    elif isinstance(o, list):
                        for i, v in enumerate(o):
                            walk(v, f"{where}[{i}]")
                    elif isinstance(o, str) and o.lower().endswith(FILE_EXTS) and names_outside(o):
                        out.append(f'{rel} {where}: "{o}" points outside the mod\'s folder; use a file inside the mod')
                walk(data, "")
    return out


_local = threading.local()
MAX_STEPS = 200          # history kept per mod
MAX_TEXT = 8 << 20       # larger text files are not versioned


def _suite() -> Path:
    from .game import SUITE_ROOT
    return SUITE_ROOT


def _history_root() -> Path:
    from .game import workspace
    return workspace() / "history"


def _mod_of(path: Path) -> str:
    try:
        rel = path.resolve().relative_to((_suite() / "mods").resolve())
        return rel.parts[0]
    except ValueError:
        return "_suite"


@contextlib.contextmanager
def operation(label: str):
    """Group the file changes of one user action into one undo step (nested calls join the outer one)."""
    if getattr(_local, "op", None) is not None:
        yield _local.op
        return
    _local.op = {"label": label, "time": datetime.datetime.now().isoformat(timespec="seconds"), "files": []}
    try:
        yield _local.op
    finally:
        op, _local.op = _local.op, None
        if op["files"]:
            _save(op, "undo")
            for mod in {f["mod"] for f in op["files"]}:   # a new change clears that mod's redo steps
                shutil.rmtree(_history_root() / mod / "redo", ignore_errors=True)


def _note(text: str) -> None:
    """One plain line for the person, shown after the action (app toast, CLI line, agent result)."""
    op = getattr(_local, "op", None)
    if op is not None and text not in op.setdefault("left_alone", []):
        op["left_alone"].append(text)


def notes() -> list[str]:
    """The plain lines noted so far in the current operation."""
    op = getattr(_local, "op", None)
    return list(op.get("left_alone", [])) if op is not None else []


def _record(entry: dict) -> None:
    op = getattr(_local, "op", None)
    if op is None or getattr(_local, "replaying", False):
        return
    if entry["kind"] == "text" and any(f["kind"] == "text" and f["path"] == entry["path"] for f in op["files"]):
        return   # the first state of a file within one operation is the one to restore
    op["files"].append(entry)


def _save(op: dict, stack: str) -> None:
    by_mod: dict[str, list] = {}
    for f in op["files"]:
        by_mod.setdefault(f["mod"], []).append(f)
    for mod, files in by_mod.items():
        d = _history_root() / mod / stack
        d.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        _plain_write(d / f"{stamp}.json", json.dumps({"label": op["label"], "time": op["time"], "files": files}, ensure_ascii=False))
        steps = sorted(d.glob("*.json"))
        for old in steps[:-MAX_STEPS]:
            old.unlink(missing_ok=True)


def _plain_write(path: Path, text: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding=encoding, newline="") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def atomic_write(path, text: str, encoding: str = "utf-8") -> None:
    path = Path(path)
    if getattr(_local, "op", None) is not None:
        before = None
        if path.is_file() and path.stat().st_size <= MAX_TEXT:
            try:
                with open(path, encoding=encoding, newline="") as fh:   # exactly as on disk (keeps Windows line endings)
                    before = fh.read()
            except (UnicodeDecodeError, OSError):
                before = None
        if not path.is_file() or before is not None:
            _record({"kind": "text", "mod": _mod_of(path), "path": str(path.resolve()), "before": before})
    _plain_write(path, text, encoding)


def trash(path, label: str = "") -> Path | None:
    from .game import workspace
    path = Path(path)
    if not path.exists():
        return None
    mod = _suite() / "mods" / label if label and "/" not in label and "\\" not in label and ".." not in label else None
    if mod is not None and mod.is_dir():   # a remove in a mod moves only that mod's own files (or the mod folder itself)
        top, full = mod.resolve(), path.resolve()
        if full != top and top not in full.parents:   # a file the mod named elsewhere (absolute, "..", a link): leave it alone
            _note(f"Left {full} where it is: it is outside the mod's folder, so only the mod's entry was removed.")
            return None
    home = _suite().resolve()
    if home not in path.resolve().parents:   # a path a mod named (absolute, "..", a link) never moves a file outside Forge
        raise ValueError(f"refused: {path} is outside Forge's folder; nothing was moved")
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = workspace() / "trash" / f"{stamp}-{label + '-' if label else ''}{path.name}"
    target.parent.mkdir(parents=True, exist_ok=True)
    original = str(path.resolve())
    shutil.move(str(path), str(target))
    _record({"kind": "trash", "mod": _mod_of(Path(original)), "path": original, "trashed": str(target)})
    return target


# ---- undo / redo -----------------------------------------------------------------------------------------------------
def history(mod: str, limit: int = 30) -> dict:
    out = {}
    for stack in ("undo", "redo"):
        d = _history_root() / mod / stack
        steps = sorted(d.glob("*.json"), reverse=True) if d.is_dir() else []
        out[stack] = []
        for p in steps[:limit]:
            try:
                s = json.loads(p.read_text(encoding="utf-8"))
                out[stack].append({"id": p.stem, "label": s["label"], "time": s["time"], "files": len(s["files"])})
            except (OSError, json.JSONDecodeError):
                continue
    return {"mod": mod, **out}


def _apply(step: dict) -> list[dict]:
    """Puts each file back as the step remembers it; returns entries describing what it replaced (the opposite step)."""
    inverse = []
    _local.replaying = True
    try:
        for f in reversed(step["files"]):
            path = Path(f["path"])
            if f["kind"] == "text":
                now = None
                if path.is_file():
                    with open(path, encoding="utf-8", newline="") as fh:
                        now = fh.read()
                inverse.append({"kind": "text", "mod": f["mod"], "path": f["path"], "before": now})
                if f["before"] is None:
                    if path.is_file():
                        path.unlink()
                else:
                    _plain_write(path, f["before"])
            elif f["kind"] == "trash":
                trashed = Path(f["trashed"])
                if trashed.exists():
                    if path.exists():   # something new took its place: keep it in the trash too
                        target = trashed.with_name(trashed.name + "-replaced-" + datetime.datetime.now().strftime("%H%M%S%f"))
                        shutil.move(str(path), str(target))
                    path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(trashed), str(path))
                    inverse.append({"kind": "untrash", "mod": f["mod"], "path": f["path"], "trashed": f["trashed"]})
            elif f["kind"] == "untrash":   # redo of a restored delete: delete it again
                if path.exists():
                    Path(f["trashed"]).parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(path), f["trashed"])
                    inverse.append({"kind": "trash", "mod": f["mod"], "path": f["path"], "trashed": f["trashed"]})
    finally:
        _local.replaying = False
    return list(reversed(inverse))


def _step(mod: str, frm: str, to: str) -> dict:
    d = _history_root() / mod / frm
    steps = sorted(d.glob("*.json")) if d.is_dir() else []
    if not steps:
        raise ValueError(f"nothing to {'undo' if frm == 'undo' else 'redo'} for {mod}")
    p = steps[-1]
    step = json.loads(p.read_text(encoding="utf-8"))
    inverse = _apply(step)
    p.unlink()
    if inverse:
        _save({"label": step["label"], "time": step["time"], "files": inverse}, to)
    return {"mod": mod, ("undone" if frm == "undo" else "redone"): step["label"], "files": len(step["files"])}


def undo(mod: str) -> dict:
    return _step(mod, "undo", "redo")


def redo(mod: str) -> dict:
    return _step(mod, "redo", "undo")

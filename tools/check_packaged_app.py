"""Checks that the packaged Windows app finds the game's card data by itself (maintainers only; part of every packaged check).

  .venv\\Scripts\\python.exe tools/check_packaged_app.py --app <"TESL Forge" app folder> --sample <sample mod zip>
      --game <game folder> --work <new folder> [--player [--plain-game <game folder without TESL: Everlasting>]]

Starts the app hidden with a new Forge home and an AppData without pointer files, as a normally started app sees it on
its first run. Nothing tells it where the card data is: TESL_* variables are removed, and the game folder is chosen
in the app's own settings. Then it installs the sample mod and opens its Overview. Use --player with a game folder laid
out like a player's (the full TESL: Everlasting plugin with its data folder); it also gives the app an empty LOCALAPPDATA.
--plain-game is the owner's case: Settings first lists only that folder (Forge must show it and say the card data is
missing), then that folder and --game in that order, saved while the app runs (Forge must switch to --game without a
restart). Only the app it started is closed. The game folder is only read; everything is written in --work.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def call(url: str, body: dict | None = None, expect_error: bool = False):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            answer = json.loads(r.read())
    except urllib.error.HTTPError as e:
        text = e.read().decode('utf-8', 'replace')
        if expect_error:
            return text
        raise SystemExit(f"FAILED {url}: {text[:300]}")
    if expect_error:
        raise SystemExit(f"FAILED {url}: expected an error, got an answer")
    return answer


def same_path(a, b):
    """Windows paths: the same folder whatever the letter case (Forge may report the drive or a folder in another case)."""
    return a is not None and os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def main() -> int:
    ap = argparse.ArgumentParser()
    for name in ("--app", "--sample", "--game", "--work"):
        ap.add_argument(name, required=True)
    ap.add_argument("--player", action="store_true")
    ap.add_argument("--plain-game")
    a = ap.parse_args()
    game = str(Path(a.game).resolve())
    work = Path(a.work).resolve()
    work.mkdir(parents=True)                       # always a new folder: nothing from an earlier run can help
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("TESL_")}
    for key, name in (("TESL_FORGE_HOME", "home"), ("APPDATA", "appdata")) + ((("LOCALAPPDATA", "localappdata"),) if a.player else ()):
        (work / name).mkdir()
        env[key] = str(work / name)
    exe = Path(a.app).resolve() / "TESL Forge.exe"
    hidden = subprocess.STARTUPINFO()
    hidden.dwFlags |= subprocess.STARTF_USESHOWWINDOW   # wShowWindow 0: hidden
    app = subprocess.Popen([str(exe)], cwd=str(exe.parent), env=env, startupinfo=hidden)
    try:
        address = work / "home" / "workspace" / "app-url.txt"
        for _ in range(120):
            if address.is_file() and address.read_text(encoding="utf-8").strip():
                break
            if app.poll() is not None:
                raise SystemExit(f"FAILED: the app closed by itself (exit code {app.returncode})")
            time.sleep(0.5)
        else:
            raise SystemExit("FAILED: the app did not start in 60 seconds")
        url = address.read_text(encoding="utf-8").strip().rstrip("/")
        if a.plain_game:
            plain = str(Path(a.plain_game).resolve())
            call(url + "/api/settings", {"game_dirs": [plain]})
            shown = call(url + "/api/info")["game"]
            said = call(url + "/api/cards?limit=5", expect_error=True)
            print(f"only the plain folder: game shown {shown}; message: {said[:400]}")
            if not same_path(shown, plain) or "Settings > Extra game folders" not in said:
                raise SystemExit("FAILED: the plain folder isn't shown, or the message is missing")
            call(url + "/api/settings", {"game_dirs": [plain, game]})
            shown = call(url + "/api/info")["game"]
            print(f"plain folder first, then the one with TESL: Everlasting, saved without a restart: game shown {shown}")
            if not same_path(shown, game):
                raise SystemExit("FAILED: Forge didn't switch to the game folder that has TESL: Everlasting")
        else:
            call(url + "/api/settings", {"game_dirs": [game]})
        mod = call(url + "/api/mods/install", {"source": str(Path(a.sample).resolve()), "enable": False})["mod"]
        detail = call(f"{url}/api/mods/{mod}")
        validation = detail.get("validation") or {}
        cards = len(call(url + "/api/cards?limit=5").get("cards") or [])
        print(f"version folder: {exe.parent}\nmod Overview opened: {mod}, valid {validation.get('valid')}, errors {validation.get('errors')}; original cards listed: {cards}")
        if not validation.get("valid") or cards != 5:
            raise SystemExit("FAILED: the mod isn't valid or the original cards aren't listed")
    finally:
        if app.poll() is None:
            app.terminate()
            app.wait(20)
    print("PASSED: " + ("a player's layout" if a.player else "this computer's own lookup") + (", two game folders" if a.plain_game else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

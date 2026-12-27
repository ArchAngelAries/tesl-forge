"""TESL Forge tests (standard library only).

Run from the TESL Forge folder:  .venv\\Scripts\\python.exe -X utf8 -m unittest discover -s tests -v
Tests work on throwaway copies of the sample mod (mods/zz-test-*) and remove them afterwards; they never change the
sample mod, other mods or the enabled-mod list. Tests that need the game's card data are skipped when the game is not found.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import uuid
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from tesl_suite import assets, bulk, compat, details, fsutil, mods, opponents, packages, packs, search, settings, starters, translations
from tesl_suite.game import DATA_FOLDER, ON_MAC, START, workspace

try:
    from tesl_suite import api
    GAME = api._game()
except Exception:   # no game install on this computer
    GAME = None

SAMPLE = "sample-skyrim"


def needs_sample(test):
    return unittest.skipIf(not (mods.mod_dir(SAMPLE) / "mod.json").is_file(),
                           "the sample mod is not installed (install TESL-Forge-Sample-Mod from Load order to run this)")(test)


def needs_game(test):
    return unittest.skipIf(GAME is None, "the game install was not found")(test)


def link_folder(target, link):
    """A junction on Windows, a symbolic link elsewhere (the same thing to Forge)."""
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link)


class TempMod:
    """A copy of the sample mod (own ids) that is deleted afterwards, with its undo history."""
    def __init__(self, copy: bool = True):
        self.id = "zz-test-" + uuid.uuid4().hex[:8]
        self.copy = copy

    def __enter__(self):
        self.active_before = mods.DEPLOY.read_bytes() if mods.DEPLOY.is_file() else None
        if self.copy:
            starters.copy_mod(SAMPLE, self.id, "Test copy")
        else:
            mods.new_mod(self.id, "Test mod")
        return self.id

    def __exit__(self, *exc):
        shutil.rmtree(mods.mod_dir(self.id), ignore_errors=True)
        shutil.rmtree(workspace() / "history" / self.id, ignore_errors=True)
        if self.active_before is not None:
            mods.DEPLOY.write_bytes(self.active_before)


class FileSafety(unittest.TestCase):
    def test_atomic_write_undo_redo_keeps_bytes(self):
        with TempMod(copy=False) as mid:
            p = mods.mod_dir(mid) / "note.json"
            p.write_bytes(b'{"a": 1}\r\n')
            before = p.read_bytes()
            with fsutil.operation("change"):
                fsutil.atomic_write(p, '{"a": 2}\n')
            self.assertEqual(p.read_text(encoding="utf-8"), '{"a": 2}\n')
            fsutil.undo(mid)
            self.assertEqual(p.read_bytes(), before, "undo restores the exact bytes, line endings included")
            fsutil.redo(mid)
            self.assertEqual(p.read_text(encoding="utf-8"), '{"a": 2}\n')

    def test_trash_is_undoable(self):
        with TempMod(copy=False) as mid:
            p = mods.mod_dir(mid) / "gone.txt"
            p.write_text("x", encoding="utf-8")
            with fsutil.operation("delete"):
                fsutil.trash(p, mid)
            self.assertFalse(p.exists())
            fsutil.undo(mid)
            self.assertTrue(p.exists())


class Compatibility(unittest.TestCase):
    def test_version_ranges(self):
        for v, r, ok in [("1.2.3", "*", True), ("1.2.3", ">=1.2", True), ("1.1.9", ">=1.2", False), ("1.9.0", "^1.2", True),
                         ("2.0.0", "^1.2", False), ("1.2.9", "~1.2.3", True), ("1.3.0", "~1.2.3", False), ("1.4.0", ">=1.2 <1.5", True)]:
            self.assertEqual(compat.satisfies(v, r), ok, f"{v} in {r}")

    @needs_sample
    def test_features_need_engine_levels(self):
        f = compat.features(SAMPLE)
        for feat in ("cards", "stories", "AI opponents", "card packs"):
            self.assertIn(feat, f)
        self.assertGreaterEqual(compat.required_engine(f), 54)
        self.assertEqual(compat.multiplayer_class(["music", "boards"]), "local")
        self.assertEqual(compat.multiplayer_class(["avatars"]), "cosmetic")
        self.assertEqual(compat.multiplayer_class(["cards"]), "gameplay")


class Starters(unittest.TestCase):
    @needs_sample
    def test_copy_gets_own_ids_and_references(self):
        with TempMod() as mid:
            src = {c["ResourceId"]["Id"] for c in mods.mod_cards(SAMPLE)}
            dst = {c["ResourceId"]["Id"] for c in mods.mod_cards(mid)}
            self.assertEqual(len(src), len(dst))
            self.assertFalse(src & dst, "copied cards need new ids")
            deck = json.loads((mods.mod_dir(mid) / "decks" / "skyrim-heroes.json").read_text(encoding="utf-8"))
            self.assertTrue(deck["type_name"].startswith(f"mod.{mid}."))
            self.assertTrue(all(e["id"] in dst or e["id"] not in src for e in deck["cards"]), "deck points at the copy's cards")
            mode = json.loads((mods.mod_dir(mid) / "modes" / "modes.json").read_text(encoding="utf-8"))["modes"][0]
            self.assertEqual(mode.get("ai"), f"{mid}/draugr-warlord")


class GameModeTiles(unittest.TestCase):
    """Game modes appear as tiles in the game's Play > Solo Play > Game Modes; a mode can carry its own tile art."""
    def test_tile_art_saved_kept_removed_and_checked(self):
        from PIL import Image
        from tesl_suite import modes
        with TempMod(copy=False) as mid:
            src = Path(tempfile.mkdtemp(prefix="forge-mode-art-")) / "wide.png"
            Image.new("RGB", (900, 500), (40, 90, 160)).save(src)
            r = modes.save_mode(None, mid, "Tile Test", "Short line. More text.", image=str(src))
            art = mods.mod_dir(mid) / r["mode"]["image"]
            self.assertEqual(r["mode"]["image"], "modes/art/tile-test.png")
            with Image.open(art) as im:
                self.assertEqual(im.size, modes.TILE_SIZE)
            self.assertEqual(modes.save_mode(None, mid, "Tile Test", "changed")["mode"].get("image"), "modes/art/tile-test.png", "re-saving keeps the art")
            self.assertNotIn("image", modes.save_mode(None, mid, "Tile Test", "no art", image="")["mode"])
            modes.save_mode(None, mid, "Tile Test", "art again", image=str(src))
            art.unlink()
            self.assertTrue(any("tile art" in e for e in modes.check(mid)), "missing tile art is reported")
            with self.assertRaises(ValueError):
                modes.save_mode(None, mid, "Other", image=str(src.parent / "missing.png"))
            self.assertFalse((mods.mod_dir(mid) / "modes" / "art" / "other.png").exists(), "a refused save writes no art")
            shutil.rmtree(src.parent, ignore_errors=True)


class SetIcons(unittest.TestCase):
    def test_save_default_remove_and_check(self):
        from PIL import Image
        from tesl_suite import removal, set_icons
        with TempMod(copy=True) as mid:
            info = set_icons.set_icon_info(mid)
            self.assertFalse(info["has_icon"]); self.assertEqual(info["shown"], "default badge")
            self.assertTrue(any("no set icon" in n for n in set_icons.check(mid)), "a mod with cards and no icon gets a note")
            src = Path(tempfile.mkdtemp(prefix="forge-seticon-")) / "wide.png"
            try:
                Image.new("RGBA", (300, 200), (200, 10, 10, 255)).save(src)
                r = set_icons.save_set_icon(mid, str(src))
                self.assertTrue(r["has_icon"])
                with Image.open(mods.mod_dir(mid) / "art" / "set-icon.png") as im:
                    self.assertEqual(im.size, (128, 128)); self.assertEqual(im.mode, "RGBA")
            finally:
                shutil.rmtree(src.parent, ignore_errors=True)
            self.assertEqual(set_icons.check(mid), [])
            d = set_icons.default_set_icon(mid)
            self.assertEqual(d["letters"], "TC", "initials of 'Test copy'")
            with Image.open(mods.mod_dir(mid) / "art" / "set-icon.png") as im:
                self.assertEqual(im.size, (128, 128))
                self.assertEqual(im.getpixel((1, 1))[3], 0, "transparent corner")
                self.assertGreater(max(im.getpixel((x, 64))[3] for x in range(0, 20)), 200, "the ring is drawn")
            self.assertEqual(set_icons.default_set_icon(mid, "sk")["letters"], "SK")
            self.assertEqual(removal.remove_item(mid, "set_icon", "-")["removed"], "set-icon")
            self.assertFalse(set_icons.set_icon_info(mid)["has_icon"])
            with self.assertRaises(ValueError):
                set_icons.remove_set_icon(mid)


class CardRules(unittest.TestCase):
    """Nexus reports on Forge 1.0.3: FRG-10 (an action's play effect on a creature), FRG-11 (ignores Guards), FRG-12 (stat labels, text)."""

    @needs_game
    def test_play_ability_on_a_creature_becomes_summon(self):
        from tesl_suite import rules
        find = lambda ref: mods.find_card(GAME, ref)
        creature = copy.deepcopy(find("Fifth Legion Trainer")); creature["Name"] = "Grove Keeper"
        out = rules.compose(creature, [{"card": "Blessing of the Grove", "ability": "play:0", "params": {}}], None, find)
        self.assertEqual(creature["ActionPlayInformation"], [], "a creature runs no action play info")
        self.assertEqual(len(creature["TriggeredEffects"]), 1)
        t = creature["TriggeredEffects"][0]
        self.assertEqual(t["TriggerType"], "Summon"); self.assertEqual(t["ClientTargetingType"], "NoTarget")
        self.assertEqual(t["EffectGroup"], find("Blessing of the Grove")["ActionPlayInformation"][0]["EffectGroup"])
        self.assertTrue(out["text"].startswith("<b><color=E9E0CD>Summon:</color></b> Gain 2 health"), out["text"])
        self.assertTrue(any("Summon" in n for n in out["notes"]))
        action = copy.deepcopy(find("Blessing of the Grove"))
        rules.compose(action, [{"card": "Blessing of the Grove", "ability": "play:0", "params": {}}], None, find)
        self.assertEqual(len(action["ActionPlayInformation"]), 1, "an action keeps its play ability")
        targeted = copy.deepcopy(find("Fifth Legion Trainer"))
        rules.compose(targeted, [{"card": "A Night to Remember", "ability": "play:0", "params": {}}], None, find)
        self.assertEqual(targeted["TriggeredEffects"][0]["ClientTargetingType"], "OptionalTarget", "a required target becomes optional on Summon")

    @needs_game
    def test_ignores_guards_keyword_and_sentences(self):
        from tesl_suite import rules
        dragon = mods.find_card(GAME, "Blood Dragon")
        kw = rules.keywords_of(dragon)
        self.assertTrue(kw.get("Ignores Guards") and kw.get("Attacks either lane"), kw)
        card = copy.deepcopy(mods.find_card(GAME, "Fifth Legion Trainer"))
        out = rules.compose(card, [], {"Ignores Guards": True, "Guard": True}, lambda ref: mods.find_card(GAME, ref))
        self.assertTrue(any(a["Name"] == "IgnoreTaunt" and a["Value"] is True for a in card["EntityAttributes"]))
        self.assertNotIn("Guard<", out["text"], "the game draws Guard itself; the originals' texts never name it")
        self.assertEqual(out["text"], "Ignores Guards.")
        out = rules.compose(card, [], {"Ignores Guards": True, "Attacks either lane": True}, lambda ref: mods.find_card(GAME, ref))
        self.assertEqual(out["text"], "Ignores Guards and may attack creatures in any lane.", "Blood Dragon's own words")

    def test_other_numbers_never_rewrite_a_side_of_the_power_and_health_pair(self):
        # Nexus (1.0.3): stepping a value down through 0 rewrote the health side ("+1/+0" became "+1/+1")
        from tesl_suite.rules import _retext
        text, notes = "Other friendly creatures in this lane have +1/+0.", []
        self.assertEqual(_retext(text, [(0, 3, "Times applied")], notes, "x"), text)
        self.assertEqual(_retext(text, [(1, 3, "Times applied")], notes, "x"), text)
        self.assertEqual(len(notes), 2, "the player is told to check the text")
        self.assertEqual(_retext("Gain +2 magicka and +1/+0.", [(2, 5, "Amount")], [], "x"), "Gain +5 magicka and +1/+0.")
        self.assertEqual(_retext("Give it +10/+10.", [(10, 4, "Times applied")], [], "x"), "Give it +10/+10.")

    @unittest.skipUnless(shutil.which("node"), "needs Node to run the app's own input handler")
    def test_app_number_field_keeps_the_power_and_health_pair(self):
        js = (Path(__file__).resolve().parents[1] / "tesl_suite" / "web" / "app.js").read_text(encoding="utf-8")
        start = js.index('const before = p.now, shared = r.text; p.now = inp.value === ""')
        script = ("const f = new Function('p', 'inp', 'r', 'sel', 'textEl', " + json.dumps(js[start:js.index("draw(); };", start)]) + ");"
                  "const run = (label, values) => { const p = {value: 1, now: 1, label}, r = {text: 'They have +1/+0.'};"
                  "const twin = {card: 1, text: r.text}; r.card = 1;"
                  "for (const v of values) f(p, {value: String(v)}, r, {rules: [r, twin]}, {});"
                  "if (twin.text !== r.text) throw new Error('rows of one card differ'); return r.text; };"
                  "console.log(JSON.stringify([run('Times applied', [0, 3]), run('Power change', [0, -1, -2]), run('Health change', [-1])]));")
        out = subprocess.run([shutil.which("node"), "-e", script], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), ["They have +1/+0.", "They have -2/+0.", "They have +1/-1."])

    @needs_game
    def test_stat_labels_and_text_follow_signed_changes(self):
        from tesl_suite import rules
        find = lambda ref: mods.find_card(GAME, ref)
        labels = [p["label"] for a in rules.abilities_of(find("Orc Clan Captain")) for p in a["params"]]
        self.assertEqual(labels, ["Times applied", "Power change"])
        key = ".".join(map(str, next(p for a in rules.abilities_of(find("Fifth Legion Trainer")) for p in a["params"])["path"]))
        card = copy.deepcopy(find("Fifth Legion Trainer"))
        out = rules.compose(card, [{"card": "Fifth Legion Trainer", "ability": "triggered:0", "params": {key: 2}}], None, find)
        self.assertIn("give it +2/+0", out["text"])
        out = rules.compose(card, [{"card": "Fifth Legion Trainer", "ability": "triggered:0", "params": {key: -1}}], None, find)
        self.assertIn("give it -1/+0", out["text"])
        self.assertEqual(rules._retext("Other creatures have +1/+1.", [(1, 3, "Health change")], [], "x"), "Other creatures have +1/+3.")
        self.assertEqual(rules._retext("Deal 2 damage.", [(2, 4, "Damage")], [], "x"), "Deal 4 damage.")


class Menus(unittest.TestCase):
    def test_entries_screens_tiles_checked_against_the_engine(self):
        from PIL import Image
        from tesl_suite import menus, removal
        with TempMod(copy=True) as mid:
            mode = f"{mid}/skyrim-brawl"
            art = Path(tempfile.mkdtemp(prefix="forge-menu-")) / "a.png"
            try:
                Image.new("RGB", (800, 400), (30, 60, 90)).save(art)
                menus.save_screen(mid, "Challenges")
                menus.save_screen(mid, "Hard Ones")
                t = menus.save_tile(mid, "challenges", "Skyrim Brawl", f"mode:{mode}", "Loot and wind", image=str(art))
                self.assertEqual(t["tile"]["image"], "art/challenges-skyrim-brawl.png")
                with Image.open(mods.mod_dir(mid) / "ui" / t["tile"]["image"]) as im:
                    self.assertEqual(im.size, menus.TILE_SIZE)
                menus.save_tile(mid, "challenges", "All modes", "modes")
                menus.save_tile(mid, "challenges", "Harder", to_screen="Hard Ones")
                menus.save_tile(mid, "hard-ones", "Next week", "modes", locked="Unlocks next week")
                e = menus.save_entry(mid, "Challenges", subtitle="Hand-made fights", screen="challenges")
                self.assertEqual(e["entry"]["screen"], "challenges"); self.assertEqual(e["entry"]["place"], "play.solo")
                for bad in (lambda: menus.save_tile(mid, "challenges", "X", "mode:nope/none"), lambda: menus.save_tile(mid, "challenges", "X", "screen:missing"),
                            lambda: menus.save_tile(mid, "challenges", "X", "open"), lambda: menus.save_entry(mid, "X", place="profile.tabs", action="modes"),
                            lambda: menus.save_tile(mid, "challenges", "Self", to_screen="challenges")):
                    with self.assertRaises(ValueError):
                        bad()
                self.assertEqual(menus.check(mid), [])
                self.assertIn("menus", compat.features(mid))
                self.assertEqual(compat.required_engine(["menus"]), 0)
                data = json.loads((mods.mod_dir(mid) / "ui" / "menus.json").read_text(encoding="utf-8"))
                self.assertEqual([t["action"] for t in data["screens"][0]["tiles"]], [f"mode:{mode}", "modes", "screen:hard-ones"])
                self.assertEqual(menus.move_tile(mid, "challenges", "harder", 0)["order"], ["harder", "skyrim-brawl", "all-modes"])
                r = menus.remove_screen(mid, "hard-ones")
                self.assertEqual(r["still_open_it"], ["challenges/harder"])
                self.assertTrue(any("no screen hard-ones" in x for x in menus.check(mid)), "validation catches the dangling tile")
                self.assertEqual(removal.remove_item(mid, "menu_tile", "harder", {"screen": "challenges"})["removed"], "harder")
                self.assertEqual(menus.check(mid), [])
                self.assertEqual(removal.remove_item(mid, "menu_entry", "challenges")["removed"], "challenges")
            finally:
                shutil.rmtree(art.parent, ignore_errors=True)


class CardVoiceLoudness(unittest.TestCase):
    def test_lines_are_levelled_to_the_game_and_adjusted(self):
        from tesl_suite import sounds
        from tesl_suite.settings import find_tool
        if not find_tool("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        import subprocess
        with TempMod(copy=True) as mid:
            card = mods.mod_cards(mid)[0]["Name"]
            quiet = Path(tempfile.mkdtemp(prefix="forge-quiet-")) / "quiet.wav"
            try:   # a quiet 1.5 s voice-like tone, about -38 LUFS (as a reported "plays much quieter" file)
                subprocess.run([find_tool("ffmpeg"), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=1.5",
                                "-af", "volume=-35dB", str(quiet)], check=True)
                r = sounds.card_voice(mid, card, "Play", str(quiet))
                self.assertTrue(r["level"]["levelled"]); self.assertLess(r["level"]["lufs_before"], -30)
                self.assertAlmostEqual(r["level"]["lufs"], sounds.GAME_LOUDNESS_LUFS, delta=1.5)
                r = sounds.card_voice(mid, card, "Attack", str(quiet), volume_db=-6)
                self.assertAlmostEqual(r["level"]["lufs"], sounds.GAME_LOUDNESS_LUFS - 6, delta=1.5)
                r = sounds.card_voice(mid, card, "Death", str(quiet), level=False)
                self.assertFalse(r["level"]["levelled"])
                out = sounds.level_card_voices(mid, 3, card=card, line="Death")
                self.assertEqual(len(out["lines"]), 1); self.assertAlmostEqual(out["lines"][0]["lufs"], sounds.GAME_LOUDNESS_LUFS + 3, delta=1.5)
            finally:
                shutil.rmtree(quiet.parent, ignore_errors=True)


class PicturesWithoutFmod(unittest.TestCase):
    """FRG-18: the Windows app ships without fmod.dll. Pictures don't need it; only the game's own sounds do."""
    CODE = """
import json, sys, tempfile
from pathlib import Path
from tesl_suite import api, assets, audio_support, replace
game = api._game()
entries = assets.load_index(game)["entries"]
picture = next(e for e in entries if e["kind"] == "texture" and "/Cards/Visuals/" in e["path"])
sound = next(e for e in entries if e["kind"] == "audio" and e["path"].endswith("PlaymatIntro.ogg"))
out = Path(tempfile.mkdtemp(prefix="forge-fmod-"))
info = replace.original_info(game, picture)
pic = assets.export(game, [picture], out / "a")[0]
snd = assets.export(game, [sound], out / "b")[0]
print(json.dumps({"picture": "file" in pic and Path(pic["file"]).stat().st_size > 1000, "picture_error": pic.get("error"), "info": bool(info),
                  "sound": bool(snd.get("files")), "sound_error": snd.get("error"), "available": audio_support.apply()}))
import shutil; shutil.rmtree(out, ignore_errors=True)
"""

    def run_with(self, **env):
        e = {k: v for k, v in os.environ.items() if k != "PYFMODEX_DLL_PATH"}
        r = subprocess.run([sys.executable, "-X", "utf8", "-c", self.CODE], env={**e, **env}, capture_output=True, text=True, encoding="utf-8",
                           cwd=str(Path(__file__).resolve().parent.parent))
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    @needs_game
    def test_a_picture_loads_without_fmod_and_a_sound_says_why_it_cannot(self):
        r = self.run_with(PYFMODEX_DLL_PATH=str(Path(tempfile.gettempdir()) / "no-such-fmod.dll"))
        self.assertTrue(r["picture"], r["picture_error"]); self.assertTrue(r["info"])
        self.assertFalse(r["sound"]); self.assertIn("game-audio support", r["sound_error"])

    @needs_game
    def test_sounds_still_decode_after_a_picture_when_fmod_is_there(self):
        from tesl_suite import audio_support
        if audio_support._bundled() is None:
            self.skipTest("fmod.dll is not installed here")
        r = self.run_with()
        self.assertTrue(r["picture"], r["picture_error"]); self.assertTrue(r["available"], "still found after a picture was read")
        self.assertTrue(r["sound"], r["sound_error"])


class EditInBuilder(unittest.TestCase):
    @needs_game
    def test_build_is_exposed_and_an_edit_recomposes(self):
        from tesl_suite import edits, rules
        with TempMod(copy=False) as mid:
            trainer = mods.find_card(GAME, "Fifth Legion Trainer")
            key = ".".join(map(str, rules.abilities_of(trainer)[0]["params"][0]["path"]))
            spec = [{"card": "Fifth Legion Trainer", "ability": "triggered:0", "params": {key: 2}}]
            mods.new_card(GAME, mid, "Drill Sergeant", "Fifth Legion Trainer", abilities=spec, keywords={"Guard": True})
            row = next(c for c in api.mod_detail(mid)["cards"] if c["name"] == "Drill Sergeant")
            self.assertEqual(row["build"]["abilities"], spec); self.assertEqual(row["build"]["keywords"], {"Guard": True})
            self.assertEqual(row["build"]["template_name"], "Fifth Legion Trainer")
            # what the builder sends on Save: the abilities with a changed number, every keyword (Guard off, Ignores Guards on)
            kws = {label: (0 if kind == "int" else False) for label, _, kind in rules.KEYWORDS}
            kws["Ignores Guards"] = True
            r = edits.edit(GAME, mid, "card", row["slug"], {"abilities": [{**spec[0], "params": {key: 3}}], "keywords": kws, "cost": 4})
            self.assertIn("+3/+0", r["card"]["text"]); self.assertIn("Ignores Guards.", r["card"]["text"]); self.assertNotIn(">Guard<", r["card"]["text"])
            c = next(x for x in mods.mod_cards(mid) if x["Name"] == "Drill Sergeant")
            attrs = {a["Name"]: a.get("Value") for a in c["EntityAttributes"]}
            self.assertEqual((attrs.get("Taunt"), attrs.get("IgnoreTaunt"), attrs.get("ManaCost")), (False, True, 4))
            self.assertEqual(c["_mod"]["abilities"][0]["params"][key], 3, "the build is kept for the next edit")


class KeywordChanges(unittest.TestCase):
    """A keyword change never replaces a card's rules or drops its ability text: Edit, the API and command line, and new cards."""
    TRAINER = "When you summon another creature, give it +1/+0."
    ON = "Ignores Guards.<br>"

    @staticmethod
    def _card(mid, name):
        return next(c for c in mods.mod_cards(mid) if c["Name"] == name)

    @staticmethod
    def _rules(card):
        return copy.deepcopy({k: card.get(k) for k in (*mods.RULE_FIELDS, "MechanicsEntries")})

    @staticmethod
    def _edit_screen_keywords(*on):
        from tesl_suite import rules   # the Edit screen sends every keyword, not only the changed one
        return {label: 0 if kind == "int" else label in on for label, _, kind in rules.KEYWORDS}

    @needs_game
    def test_borrowed_rules_stay(self):
        from tesl_suite import edits
        with TempMod(copy=False) as mid:
            slug = mods.new_card(GAME, mid, "Borrower", "Fiery Imp", rules_from="Fifth Legion Trainer")["card"]["slug"]
            before = self._rules(self._card(mid, "Borrower"))
            for kws in ({"Guard": True}, self._edit_screen_keywords("Guard", "Ignores Guards")):
                edits.edit(GAME, mid, "card", slug, {"keywords": kws})
                c = self._card(mid, "Borrower")
                self.assertEqual(self._rules(c), before)
                self.assertEqual(c["_mod"]["rules_from"], "Fifth Legion Trainer")
            self.assertEqual(c["Description"], self.ON + self.TRAINER)

    @needs_game
    def test_template_rules_keep_their_text_on_again_and_off(self):
        from tesl_suite import edits
        with TempMod(copy=False) as mid:
            slug = mods.new_card(GAME, mid, "Keeper", "Fifth Legion Trainer")["card"]["slug"]
            before = self._rules(self._card(mid, "Keeper"))
            on, off = self._edit_screen_keywords("Ignores Guards"), self._edit_screen_keywords()
            for kws, text in ((on, self.ON + self.TRAINER), (on, self.ON + self.TRAINER), (off, self.TRAINER)):
                edits.edit(GAME, mid, "card", slug, {"keywords": kws})
                c = self._card(mid, "Keeper")
                self.assertEqual(c["Description"], text)
                self.assertEqual(self._rules(c), before)
            edits.edit(GAME, mid, "card", slug, {"keywords": {"Guard": True}})
            self.assertIs(self._card(mid, "Keeper")["_mod"]["keywords"]["Ignores Guards"], False, "the other keywords stay saved")

    @needs_game
    def test_own_abilities_and_written_text_stay(self):
        from tesl_suite import edits
        spec = [{"card": "Fifth Legion Trainer", "ability": "triggered:0", "params": {}}]
        with TempMod(copy=False) as mid:
            slug = mods.new_card(GAME, mid, "Custom", "Fiery Imp", text="My own words.", abilities=spec)["card"]["slug"]
            before = self._rules(self._card(mid, "Custom"))
            edits.edit(GAME, mid, "card", slug, {"keywords": {"Guard": True}})
            c = self._card(mid, "Custom")
            self.assertEqual((self._rules(c), c["_mod"]["abilities"], c["Description"]), (before, spec, "My own words."))
            edits.edit(GAME, mid, "card", slug, {"keywords": {"Ignores Guards": True}})
            self.assertEqual(self._card(mid, "Custom")["Description"], self.ON + "My own words.")
            edits.edit(GAME, mid, "card", slug, {"keywords": {"Ward": True}, "text": "New words."})
            self.assertEqual(self._card(mid, "Custom")["Description"], "New words.", "text given with the change wins")

    @needs_game
    def test_changed_original_keeps_its_changed_rules(self):
        from tesl_suite import changes, edits
        with TempMod(copy=False) as mid:
            changes.change_card(GAME, mid, "Cloudrest Illusionist")
            edits.edit_card(GAME, mid, "Cloudrest Illusionist", rules_from="Fifth Legion Trainer")
            read = lambda: changes._entries(mid)[0][1]
            before = self._rules(read())
            edits.edit(GAME, mid, "card", "Cloudrest Illusionist", {"keywords": {"Ignores Guards": True}})
            self.assertEqual((self._rules(read()), read()["Description"]), (before, self.ON + self.TRAINER))

    @needs_game
    def test_command_line_edit(self):
        with TempMod(copy=False) as mid:
            slug = mods.new_card(GAME, mid, "Typed", "Fiery Imp", rules_from="Fifth Legion Trainer")["card"]["slug"]
            before = self._rules(self._card(mid, "Typed"))
            out = subprocess.run([sys.executable, "-X", "utf8", "-m", "tesl_suite.cli", "mod", "edit", mid, "card", slug, "--set", 'keywords={"Ignores Guards": true}'],
                                 cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            c = self._card(mid, "Typed")
            self.assertEqual((self._rules(c), c["Description"]), (before, self.ON + self.TRAINER))

    @needs_game
    def test_new_card_on_its_templates_rules(self):
        with TempMod(copy=False) as mid:
            r = mods.new_card(GAME, mid, "Fresh", "Fifth Legion Trainer", keywords={"Ignores Guards": True})
            self.assertEqual(r["card"]["text"], self.ON + self.TRAINER)
            self.assertEqual(self._card(mid, "Fresh")["TriggeredEffects"], mods.find_card(GAME, "Fifth Legion Trainer")["TriggeredEffects"])
            r = mods.new_card(GAME, mid, "Bare", "Fifth Legion Trainer", no_rules=True, keywords={"Ignores Guards": True})
            self.assertEqual(r["card"]["text"], "Ignores Guards.", "a card with no rules gets no ability text back")
            r = mods.new_card(GAME, mid, "Dragon", "Blood Dragon", keywords={"Ignores Guards": True, "Attacks either lane": True})
            self.assertEqual(r["card"]["text"], mods.find_card(GAME, "Blood Dragon")["Description"], "already on: not said twice")

    def _js(self, start, end, script):
        js = (Path(__file__).resolve().parents[1] / "tesl_suite" / "web" / "app.js").read_text(encoding="utf-8")
        i = js.index(start)
        return json.loads(subprocess.run([shutil.which("node"), "-e", script.replace("CODE", json.dumps(js[i:js.index(end, i)]))],
                                         capture_output=True, text=True, check=True).stdout)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_builder_preview_keeps_the_templates_text(self):
        out = self._js("const autoText = () => {", "const draw = () => {",
                       "const run = (rules, on) => new Function('sel', CODE + ';return autoText()')({rules, keywords: {'Ignores Guards': on}, template: {text: 'Own text.'}});"
                       "console.log(JSON.stringify([run(null, true), run(null, false), run([{text: 'Other.'}], true)]));")
        self.assertEqual(out, ["Ignores Guards.\nOwn text.", "Own text.", "Ignores Guards.\nOther."])

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_edit_screen_sends_abilities_only_when_they_changed(self):
        out = self._js("if (sel.rulesTouched || sel.keywordsTouched) {", "if (f.text.value !== sel.loadedText)",
                       "const run = s => { const body = {}; new Function('sel', 'body', 'kwDefs', CODE)({keywords: {Guard: true}, template: {id: 7}, ...s}, body, [{label: 'Guard'}]); return body; };"
                       "const rules = [{card: 5, ability: 'triggered:0', params: []}];"
                       "console.log(JSON.stringify([run({rules, keywordsTouched: true}), run({rules: null, keywordsTouched: true}),"
                       "run({rules, rulesTouched: true}), run({rules: null, rulesTouched: true}), run({rules})]));")
        kw = {"keywords": {"Guard": True}}
        self.assertEqual(out, [kw, kw, {**kw, "abilities": [{"card": "5", "ability": "triggered:0", "params": {}}]}, {**kw, "rules_from": "7"}, {}])

    @needs_game
    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_edit_uses_the_rules_card_when_the_voice_was_moved(self):
        imp, trainer = (mods.find_card(GAME, n)["ResourceId"]["Id"] for n in ("Fiery Imp", "Fifth Legion Trainer"))
        with TempMod(copy=False) as mid:
            slug = mods.new_card(GAME, mid, "Moved", "Fifth Legion Trainer")["card"]["slug"]
            pick = lambda: self._js("sel.template = { id: b.", "tLabel.textContent", "const sel = {}, b = " +
                                    json.dumps(next(c for c in api.mod_detail(mid)["cards"] if c["name"] == "Moved")["build"]) +
                                    "; new Function('sel', 'b', 'c', CODE)(sel, b, {id: 1}); console.log(JSON.stringify(sel.template.id));")
            self.assertEqual(pick(), trainer, "voice not moved: the template")
            path = mods.mod_dir(mid) / "cards" / f"{slug}.json"
            card = json.loads(path.read_text(encoding="utf-8"))
            card["_mod"].update({"template": imp, "rules_template": trainer})   # the voice moved to Fiery Imp
            path.write_text(json.dumps(card), encoding="utf-8")
            self.assertEqual(pick(), trainer, "never the voice's card")


class HandsOn104(unittest.TestCase):
    """What a hands-on check of 1.0.4 found: FRG-19 (no card data in the installed app) and FRG-20 (Open over Export)."""

    def test_card_data_comes_from_the_plugin_or_the_development_pointer(self):
        from tesl_suite import game
        rel = Path("data") / "original-rules" / "card-rule-graphs.jsonl.gz"

        def make(folder):
            (folder / rel).parent.mkdir(parents=True)
            (folder / rel).write_bytes(b"x")
            return str(folder / rel)

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            root, roaming = tmp / "game", tmp / "roaming"
            (root / game.DATA_FOLDER / "StreamingAssets").mkdir(parents=True)
            roaming.mkdir()
            find = lambda: game.find_install(str(root)).original_rules
            with mock.patch.dict(os.environ, {"APPDATA": str(roaming)}):
                self.assertIsNone(find(), "no card data anywhere")
                # a player: the full plugin, no pointer
                player = make(root / "BepInEx" / "plugins" / "TESLOffline")
                self.assertEqual(find(), player)
                # a development PC: the pointer the engine's build writes comes first
                dev = make(tmp / "checkout")
                (roaming / "TESL Everlasting").mkdir()
                (roaming / "TESL Everlasting" / "dev-root.txt").write_text(str(tmp / "checkout"), encoding="utf-8")
                self.assertEqual(find(), dev)

    def test_missing_card_data_says_where_forge_looked_and_what_to_do(self):
        from tesl_suite import cards, game
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "My Game"
            (root / game.DATA_FOLDER / "StreamingAssets").mkdir(parents=True)
            (Path(tmp) / "roaming").mkdir()
            with mock.patch.dict(os.environ, {"APPDATA": str(Path(tmp) / "roaming")}):
                install = game.find_install(str(root))
            for call in (lambda: cards.load_sets(install), lambda: mods.known_types(install)):
                with self.assertRaises(FileNotFoundError) as caught:
                    call()
                message = str(caught.exception)
                self.assertIn(str(root / "BepInEx" / "plugins" / "TESLOffline" / "data"), message)
                self.assertIn("install TESL: Everlasting in that game folder", message)   # a folder given with --game: only that one
                self.assertIn("Settings > Extra game folders", message)
                self.assertNotIn("original-rules", message, "plain words, not a file inside the data folder")

    def test_uses_the_game_folder_that_has_everlasting(self):
        """A player's setup: a plain Steam copy is found first, and a second copy with Everlasting is an extra folder."""
        from tesl_suite import game
        rel = Path("BepInEx") / "plugins" / "TESLOffline" / "data" / "original-rules" / "card-rule-graphs.jsonl.gz"
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)

            def folder(name, everlasting):
                root = tmp / name
                (root / game.DATA_FOLDER / "StreamingAssets").mkdir(parents=True)
                if everlasting:
                    (root / rel).parent.mkdir(parents=True)
                    (root / rel).write_bytes(b"x")
                return root

            steam, extra, extra2 = folder("steam", False), folder("extra", True), folder("extra2", True)
            plain2, missing = folder("plain2", False), tmp / "not-a-game"
            (tmp / "roaming").mkdir()
            cases = [([steam, extra], extra), ([extra, steam], extra), ([steam, extra, extra2], extra),
                     ([missing, steam, extra], extra), ([steam, plain2], steam), ([missing, plain2], plain2)]
            with mock.patch.dict(os.environ, {"APPDATA": str(tmp / "roaming")}):
                for order, want in cases:
                    with mock.patch.object(game, "_candidates", lambda order=order: list(order)):
                        found = game.find_install()
                    self.assertEqual(found.root, str(want), [p.name for p in order])
                    self.assertEqual(found.original_rules is not None, (want / rel).is_file())
                # a folder named on the command line is used as it is
                self.assertEqual(game.find_install(str(steam)).root, str(steam))

    def test_saving_settings_switches_the_game_without_a_restart(self):
        from tesl_suite import api, settings
        kept = dict(api._state)
        try:
            api._state.update({"game": "old", "catalog": ["old"], "index": {"old": 1}, "game_path": None})
            with mock.patch.object(settings, "save", lambda changes: {"game_dirs": changes.get("game_dirs", [])}):
                api.save_settings({"game_dirs": ["x"]})
            self.assertFalse({"game", "catalog", "index"} & set(api._state), "the next request finds the game again")
            js = (Path(__file__).resolve().parents[1] / "tesl_suite" / "web" / "app.js").read_text(encoding="utf-8")
            save = js[js.index('api("/api/settings", { method: "POST"'):]
            self.assertIn('"#game-path"', save[:600], "the game shown follows the new choice")
            self.assertIn("Forge uses the first game folder that has TESL: Everlasting", js)
        finally:
            api._state.clear(); api._state.update(kept)

    def test_the_app_keeps_its_address_between_launches(self):
        """FRG-22: the tour, theme and text size are kept per address in the window's storage, so the address must not
        change from one launch to the next."""
        import socket
        from tesl_suite import window
        with tempfile.TemporaryDirectory() as tmp:
            first = window._app_port(Path(tmp))
            self.assertEqual(window._app_port(Path(tmp)), first, "the same address on the next launch")
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:   # another program took it
                busy.bind(("127.0.0.1", first))
                busy.listen(1)
                other = window._app_port(Path(tmp))
            self.assertNotEqual(other, first)
            self.assertEqual(window._app_port(Path(tmp)), other, "the new address is kept from then on")

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_load_order_row_has_a_column_for_every_item(self):
        js = (Path(__file__).resolve().parents[1] / "tesl_suite" / "web" / "app.js").read_text(encoding="utf-8")
        start = js.index('h("div", { class: "row", style: `grid-template-columns:32px')
        row = js[start:js.index('"Open")', start) + len('"Open"))')]
        script = ("const h = (tag, attrs, ...kids) => ({ style: (attrs || {}).style, kids });"
                  "const row = new Function('h', 'i', 'id', 'info', 'meta', 'cls', 'skipped', 'enabled', 'return ' + " + json.dumps(row) + ")"
                  "(h, 0, 'a', null, {}, null, true, ['a']);"
                  "console.log(JSON.stringify([row.style.split('grid-template-columns:')[1].split(';')[0], row.kids.length]));")
        columns, items = json.loads(subprocess.run([shutil.which("node"), "-e", script], capture_output=True, text=True, check=True).stdout)
        columns = re.sub(r"repeat\((\d+), *auto\)", lambda m: " ".join(["auto"] * int(m.group(1))), columns)
        self.assertEqual(len(re.sub(r"\([^)]*\)", "", columns).split()), items, "fewer columns than items puts Open on top of Export")


class HandsOn105(unittest.TestCase):
    """The second hands-on check of 1.0.5: FRG-23 Browse, FRG-24 Delete permanently, FRG-25 the unsaved-changes banner."""

    def test_browse_opens_the_folder_picker_only_in_the_app_window(self):
        from tesl_suite import window
        self.assertFalse(window.can_pick_folder(), "no window (tesl serve in a browser): no Browse")

        class FakeWindow:
            def __init__(self, answer): self.answer, self.asked = answer, []
            def create_file_dialog(self, kind, directory=""): self.asked.append((kind, directory)); return self.answer

        for answer, want in ((("C:\\Games\\TESL",), "C:\\Games\\TESL"), ("D:\\TESL", "D:\\TESL"), (None, None), ((), None)):
            fake = FakeWindow(answer)
            with mock.patch.object(window, "_WINDOW", fake):
                self.assertTrue(window.can_pick_folder())
                self.assertEqual(window.pick_folder(), want)
                self.assertEqual(len(fake.asked), 1)
        js = (Path(__file__).resolve().parents[1] / "tesl_suite" / "web" / "app.js").read_text(encoding="utf-8")
        settings = js[js.index("VIEWS.settings = "):js.index("VIEWS.translations = ")]
        self.assertEqual(settings.count("browse("), 2, "a Browse button for each folder list")
        self.assertIn('"/api/pick-folder"', settings)
        self.assertIn("type the folder", settings, "in a browser the page says why there is no Browse")

    def _home(self, tmp):
        """A scratch Forge home: two installed mods, two uninstalled copies, their trash entries and history."""
        from tesl_suite import removal
        home = Path(tmp)
        (home / "mods").mkdir(); (home / "workspace" / "trash").mkdir(parents=True)

        def mod(folder, mid):
            folder.mkdir(parents=True)
            (folder / "mod.json").write_text(json.dumps({"id": mid, "name": mid.title()}), encoding="utf-8")
            (folder / "cards").mkdir(); (folder / "cards" / "a.json").write_text("{}", encoding="utf-8")

        def history(mid, trashed_name):
            trashed = home / "workspace" / "trash" / trashed_name
            trashed.write_text("old", encoding="utf-8")
            step = home / "workspace" / "history" / mid / "undo" / "20261201-120000-000000.json"
            step.parent.mkdir(parents=True)
            step.write_text(json.dumps({"label": "x", "time": "t", "files": [
                {"kind": "trash", "mod": mid, "path": str(home / "mods" / mid / "x.json"), "trashed": str(trashed)}]}), encoding="utf-8")
            return trashed

        mod(home / "workspace" / "trash" / "gone-mod-20261201-120000", "gone-mod")
        mod(home / "workspace" / "trash" / "other-gone-20261201-120000", "other-gone")
        mod(home / "mods" / "keep-me", "keep-me")
        mod(home / "mods" / "spare", "spare")
        files = {"gone": history("gone-mod", "20261201-110000-000001-gone-mod-x.json"),
                 "keep": history("keep-me", "20261201-110000-000002-keep-me-x.json"),
                 "spare": history("spare", "20261201-110000-000003-spare-x.json")}
        patches = [mock.patch.object(removal, "MODS", home / "mods"), mock.patch.object(removal, "workspace", lambda: home / "workspace"),
                   mock.patch.object(removal, "_enabled_dirs", lambda: [str((home / "mods" / "keep-me").resolve())])]
        return home, files, patches

    def test_delete_permanently_removes_only_that_mod(self):
        from tesl_suite import removal
        with tempfile.TemporaryDirectory() as tmp:
            home, files, patches = self._home(tmp)
            with patches[0], patches[1], patches[2]:
                before = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
                r = removal.delete_uninstalled("gone-mod-20261201-120000")
                self.assertEqual(r["mod"], "gone-mod")
                self.assertFalse((home / "workspace" / "trash" / "gone-mod-20261201-120000").exists())
                self.assertFalse(files["gone"].exists(), "its trash entries go too")
                self.assertFalse((home / "workspace" / "history" / "gone-mod").exists(), "and its history")
                self.assertEqual([m["id"] for m in removal.uninstalled()["mods"]], ["other-gone"])
                # an installed mod that is turned off
                removal.delete_mod("spare")
                self.assertFalse((home / "mods" / "spare").exists())
                self.assertFalse(files["spare"].exists())
                self.assertFalse((home / "workspace" / "history" / "spare").exists())
                # never an enabled mod, an unknown one, or a path outside the mod's own folder
                for bad in (lambda: removal.delete_mod("keep-me"), lambda: removal.delete_mod("nope"),
                            lambda: removal.delete_uninstalled("nope"), lambda: removal.delete_uninstalled(".."),
                            lambda: removal.delete_mod("../mods"), lambda: removal.delete_uninstalled("../history")):
                    with self.assertRaises(ValueError):
                        bad()
                after = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
                gone = {p for p in before if p not in after}
                self.assertTrue(all("gone-mod" in str(p) or "spare" in str(p) for p in gone), gone)
                self.assertTrue(all(after[p] == before[p] for p in after), "nothing else changed")

    def test_delete_permanently_keeps_history_while_the_same_id_is_installed(self):
        from tesl_suite import removal
        with tempfile.TemporaryDirectory() as tmp:
            home, files, patches = self._home(tmp)
            (home / "workspace" / "trash" / "keep-me-20261201-120000").mkdir()
            (home / "workspace" / "trash" / "keep-me-20261201-120000" / "mod.json").write_text(json.dumps({"id": "keep-me"}), encoding="utf-8")
            with patches[0], patches[1], patches[2]:
                removal.delete_uninstalled("keep-me-20261201-120000")
                self.assertTrue(files["keep"].exists())
                self.assertTrue((home / "workspace" / "history" / "keep-me").is_dir())

    def test_delete_permanently_never_touches_the_program_folder(self):
        from tesl_suite import removal
        with tempfile.TemporaryDirectory() as tmp:
            home, files, patches = self._home(tmp)
            with patches[0], patches[1], patches[2], mock.patch.object(removal, "CODE_ROOT", home):
                with self.assertRaises(ValueError):   # a checkout keeps its mods (and the sample's source) in its own folder
                    removal.delete_mod("spare")
                self.assertTrue((home / "mods" / "spare").is_dir())

    def test_delete_permanently_in_the_app_cli_api_and_mcp(self):
        root = Path(__file__).resolve().parents[1] / "tesl_suite"
        js = (root / "web" / "app.js").read_text(encoding="utf-8")
        self.assertEqual(js.count('"Delete permanently"'), 2, "uninstalled mods and installed mods that are off")
        self.assertIn("can't be undone", js)
        self.assertIn('p[2] == "delete"', (root / "api.py").read_text(encoding="utf-8"))
        self.assertIn("delete_uninstalled", (root / "cli.py").read_text(encoding="utf-8"))
        self.assertIn('"delete_mod_permanently"', (root / "mcp_server.py").read_text(encoding="utf-8"))

    def test_uninstaller_asks_before_removing_the_forge_data(self):
        """The user's choice at uninstall: keep (the default) or remove Documents\\TESL Forge. Read from the script: the
        real uninstaller isn't run here."""
        iss = (Path(__file__).resolve().parents[1] / "tools" / "installer" / "tesl-forge.iss").read_text(encoding="utf-8")
        code = iss[iss.index("[Code]"):]
        self.assertIn("MB_DEFBUTTON2", code, "No (keep) is the default answer")
        self.assertIn("can''t be undone", code)
        self.assertIn("Documents\\TESL Forge", code, "it says where the data is kept")
        self.assertIn("ExpandConstant('{userdocs}\\TESL Forge')", code, "the folder comes from the installer's own constant")
        self.assertNotIn("GetEnv", code, "never a path from the environment")
        self.assertEqual(code.count("DelTree("), 1, "only that one folder is deleted")
        self.assertIn("if UninstallSilent() then", code, "a silent uninstall keeps the data")
        for guard in ("tesl_suite", ".git", "The Elder Scrolls Legends_Data", "BepInEx"):
            self.assertIn(guard, code, "never a development copy or a game folder")
        self.assertIn("SameFolder(Pointer, Folder)", code, "the pointer goes only if it names this folder")

    def test_uninstaller_leaves_a_linked_forge_folder(self):
        """Forge 1.0.6: when Documents\\TESL Forge is a link or junction to another place, deleting it would delete what is
        inside the link's target, outside Documents. The uninstaller treats it like a development copy: no question, kept."""
        iss = (Path(__file__).resolve().parents[1] / "tools" / "installer" / "tesl-forge.iss").read_text(encoding="utf-8")
        code = iss[iss.index("[Code]"):]
        safe = code[code.index("function SafeToRemove"):code.index("end;", code.index("function SafeToRemove"))]
        self.assertIn("not IsLinkedFolder(Folder)", safe, "a linked folder is never removed")
        linked = code[code.index("function IsLinkedFolder"):code.index("function SafeToRemove")]
        self.assertIn("FindFirst(Folder, FindRec)", linked, "the folder's own attributes are read")
        self.assertIn("$400", linked, "FILE_ATTRIBUTE_REPARSE_POINT: a symbolic link or a junction")
        self.assertIn("FindClose(FindRec)", linked)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_unsaved_changes_banner_names_the_page_and_the_fields(self):
        js = (Path(__file__).resolve().parents[1] / "tesl_suite" / "web" / "app.js").read_text(encoding="utf-8")
        block = js[js.index("const Drafts = {"):js.index("\n};\n", js.index("const Drafts = {")) + 3]
        script = ("const state = { mod: null, view: 'settings', mods: [{ id: 'my-mod', name: 'My Mod' }] }; const h = () => ({});"
                  "const toast = () => {}; const document = { querySelector: s => s.includes('settings') ? { textContent: 'Settings' } : null };"
                  "const store = { 'forge.draft._.settings': 1, 'forge.draft.my-mod.cards': 1, 'forge.draft.old-mod.cards': 1,"
                  "  'forge.draft._.nopage': 1, 'forge.draft.my-mod.story.intro': 1, 'forge.draft.old-mod.story.intro': 1, 'forge.theme': 1 };"
                  "const localStorage = { removeItem: k => delete store[k] }; Object.defineProperty(localStorage, 'keys', { value: () => Object.keys(store) });"
                  + block +
                  "const el = (label, value) => ({ value, labels: [{ textContent: label }], getAttribute: () => null });"
                  "const d = { count: 3, values: ['C:/Games/TESL', '', 'x'] };"
                  "const out = { changed: Drafts.changed(d, [el('Extra game folders', ''), el('Extra Steam folders', ''), el('ffmpeg', 'x')]),"
                  "  wrongShape: Drafts.changed(d, [el('a', '')]), page: Drafts.pageName() };"
                  "Drafts.prune(['my-mod'], ['settings', 'cards', 'welcome'], Object.keys(store)); out.kept = Object.keys(store).sort();"
                  "console.log(JSON.stringify(out));")
        out = json.loads(subprocess.run([shutil.which("node"), "-e", script], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out["changed"], ["Extra game folders"])
        self.assertIsNone(out["wrongShape"], "a draft that no longer fits its page is dropped")
        self.assertEqual(out["page"], "Settings")
        self.assertEqual(out["kept"], ["forge.draft._.settings", "forge.draft.my-mod.cards", "forge.draft.my-mod.story.intro", "forge.theme"])
        watch = block[block.index("watch(main)"):]
        self.assertIn("this.pageName()", watch)
        self.assertIn("changed.join", watch)
        self.assertIn("focus", watch, "Restore takes you to the first changed field")


class InstallAgain(unittest.TestCase):
    """FRG-27: installing a mod whose id is already there never leaves two installed copies (1.0.5 hands-on check)."""
    CODE = r"""
import json, shutil, sys, zipfile
from pathlib import Path
from tesl_suite import mods, packages, removal
src = Path(sys.argv[1])

def package(name, card, version="1.0.0"):
    d = src / name / "zz-again"
    (d / "cards").mkdir(parents=True)
    (d / "mod.json").write_text(json.dumps({"id": "zz-again", "name": "Again", "version": version}), encoding="utf-8")
    (d / "cards" / "a.json").write_text(card, encoding="utf-8")
    z = src / (name + ".zip")
    with zipfile.ZipFile(z, "w") as f:
        for p in d.rglob("*"):
            f.write(p, p.relative_to(src / name).as_posix())
    return str(z)

one, two, three = package("one", '{"v": 1}'), package("two", '{"v": 2}'), package("three", '{"v": 3}', "1.1.0")
def state(step, r=None):
    card = mods.mod_dir("zz-again") / "cards" / "a.json"
    print(json.dumps({"step": step, "installed": [m["id"] for m in mods.list_mods()], "enabled": [m["id"] for m in mods.list_mods() if m["enabled"]],
                      "card": card.read_text(encoding="utf-8") if card.is_file() else None,
                      "uninstalled": [m["id"] for m in removal.uninstalled()["mods"]], "result": r}))

packages.install(one)
mods.set_enabled("zz-again", True, force=True)
r = packages.install(one); state("enabled, same zip", {"unchanged": r.get("unchanged")})
try:
    packages.install(two); state("enabled, other zip without force", "not refused")
except ValueError as e:
    state("enabled, other zip without force", "refused: " + str(e))
r = packages.install(two, force=True); state("enabled, other zip replaced", {"kept_as": bool((r.get("replaced") or {}).get("kept_as")),
                                                                         "note": "is now under Uninstalled mods" in (r.get("note") or "")})
mods.set_enabled("zz-again", False)
r = packages.install(three); state("off, newer zip", {"kept_as": bool((r.get("replaced") or {}).get("kept_as"))})
packages.uninstall("zz-again")
r = packages.install(three); state("uninstalled, same zip", {"restored": bool(r.get("restored"))})
packages.uninstall("zz-again")
r = packages.install(package("four", '{"v": 4}', "1.2.0")); state("uninstalled, other zip", {"restored": bool(r.get("restored"))})
print(json.dumps({"step": "labels", "note": r.get("note"), "dates": [m.get("uninstalled_at") for m in removal.uninstalled()["mods"]]}))
# a replacement that fails partway leaves the installed mod exactly as it was
from unittest import mock
mods.set_enabled("zz-again", True, force=True)
before = sorted(removal.uninstalled()["mods"], key=lambda m: m["folder"])
five = package("five", '{"v": 5}', "2.0.0")
for name, patch in (("moving the old copy fails", mock.patch.object(Path, "rename", side_effect=OSError("locked"))),
                    ("copying the new one fails", mock.patch.object(shutil, "copytree", side_effect=OSError("disk full")))):
    with patch:
        try:
            packages.install(five); outcome = "not refused"
        except Exception as e:
            outcome = "refused"
    state(name, {"outcome": outcome, "same_uninstalled": sorted(removal.uninstalled()["mods"], key=lambda m: m["folder"]) == before})
# a mod whose check crashes is still installed, and the answer says so (it used to be an error with the mod installed)
from tesl_suite import api
with mock.patch.object(api, "_game", return_value=object()), mock.patch.object(mods, "validate", side_effect=KeyError("ResourceId")):
    r = packages.install(package("six", '{"v": 6}', "3.0.0"))
state("a check that crashes", {"valid": r.get("valid"), "said": any("could not be checked" in e for e in r.get("errors") or [])})
"""

    def test_installing_again_replaces_or_restores_never_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, src = Path(tmp) / "home", Path(tmp) / "src"
            home.mkdir(); src.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith("TESL_")}
            env.update({"TESL_FORGE_HOME": str(home), "APPDATA": str(Path(tmp))})
            r = subprocess.run([sys.executable, "-X", "utf8", "-c", self.CODE, str(src)], env=env, capture_output=True, text=True,
                               encoding="utf-8", cwd=str(Path(__file__).resolve().parent.parent))
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            steps = {s["step"]: s for s in map(json.loads, r.stdout.splitlines())}
        same = steps["enabled, same zip"]
        self.assertEqual((same["result"], same["installed"], same["enabled"], same["uninstalled"]), ({"unchanged": True}, ["zz-again"], ["zz-again"], []),
                         "the same zip again: already installed, nothing changed")
        self.assertIn("refused", steps["enabled, other zip without force"]["result"], "a different copy of the same version asks first")
        rep = steps["enabled, other zip replaced"]
        self.assertEqual((rep["card"], rep["enabled"], rep["uninstalled"], rep["result"]), ('{"v": 2}', ["zz-again"], ["zz-again"], {"kept_as": True, "note": True}),
                         "replaced, still enabled; the old copy is in Uninstalled mods")
        off = steps["off, newer zip"]
        self.assertEqual((off["card"], off["enabled"], len(off["uninstalled"])), ('{"v": 3}', [], 2), "replaced, still off")
        back = steps["uninstalled, same zip"]
        self.assertEqual((back["card"], back["installed"], len(back["uninstalled"]), back["result"]), ('{"v": 3}', ["zz-again"], 2, {"restored": True}),
                         "the same files as an uninstalled copy: that copy comes back instead of a second one")
        other = steps["uninstalled, other zip"]
        for name in ("moving the old copy fails", "copying the new one fails"):
            s = steps[name]
            self.assertEqual((s["result"], s["card"], s["enabled"]), ({"outcome": "refused", "same_uninstalled": True}, '{"v": 4}', ["zz-again"]),
                             name + ": the installed mod stays as it was, still enabled, and nothing is added to Uninstalled mods")
        crash = steps["a check that crashes"]
        self.assertEqual((crash["result"], crash["card"], crash["enabled"]), ({"valid": False, "said": True}, '{"v": 6}', ["zz-again"]),
                         "installed, listed and reported as not checked, instead of an error with the mod installed anyway")
        labels = steps["labels"]
        self.assertIn("older copy you uninstalled earlier is still kept under Uninstalled mods", labels["note"])
        self.assertIn("delete it there", labels["note"])
        self.assertTrue(all(re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", d or "") for d in labels["dates"]), labels["dates"])
        self.assertEqual((other["card"], other["installed"], len(other["uninstalled"]), other["result"]), ('{"v": 4}', ["zz-again"], 3, {"restored": False}),
                         "a different zip: installed, and the uninstalled copies stay in Uninstalled mods")

    def test_load_order_and_install_refresh_the_left_mods_list(self):
        """FRG-26: every change on Load order re-reads the left MODS list; the list never comes from the window's storage."""
        js = (Path(__file__).resolve().parents[1] / "tesl_suite" / "web" / "app.js").read_text(encoding="utf-8")
        page = js[js.index("// ---- Load order & compatibility"):]
        page = page[page.index("const draw = async () => {"):]
        self.assertLess(page.index("loadMods()"), page.index('api("/api/compat")'), "Load order's redraw also refreshes the left list")
        load = js[js.index("async function loadMods()"):js.index("function go(")]
        self.assertNotIn("localStorage", load)
        self.assertIn('api("/api/mods")', load)
        box = js[js.index("const installBox"):js.index("const gone = (await api")]
        self.assertIn("Already installed: nothing changed.", box)
        self.assertEqual(box.count("finally { draw(); }"), 2, "a failed install (drop or link) still redraws Load order and the left list")
        self.assertIn('replace(/^\\w+Error: /, "")', box, "the Replace question has no Python error name")
        gone = js[js.index("const gone = (await api"):][:1800]
        self.assertIn("Older copy, ${g.label}", gone)
        self.assertIn("a copy of this mod is installed", gone)


class ReleaseSums(unittest.TestCase):
    def test_sums_cover_every_download_with_lf_line_ends(self):
        """Forge 1.0.9's SHA256SUMS.txt had Windows line ends (a plain `sha256sum -c` failed) and no Setup.exe.zip line."""
        import hashlib
        import importlib.util
        path = Path(__file__).resolve().parents[1] / "tools" / "build_installer.py"
        if not path.is_file():
            self.skipTest("the build script isn't in this package")
        spec = importlib.util.spec_from_file_location("forge_build_installer_sums", path)
        bi = importlib.util.module_from_spec(spec); spec.loader.exec_module(bi)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            for name in ("TESL-Forge-9.9.9.zip", "TESL-Forge-Sample-Mod-9.9.9.zip"):
                (dest / name).write_bytes(name.encode())
            setup = dest / "TESL-Forge-Setup-9.9.9.exe"
            setup.write_bytes(b"MZ setup")
            with zipfile.ZipFile(bi.zip_setup(setup)) as z:
                self.assertEqual(z.namelist(), [setup.name])
            raw = bi.write_sums(dest).read_bytes()
            self.assertNotIn(b"\r", raw)
            lines = raw.decode("utf-8").splitlines()
            self.assertEqual(sorted(l.split("  ", 1)[1] for l in lines),
                             sorted(["TESL-Forge-9.9.9.zip", "TESL-Forge-Sample-Mod-9.9.9.zip", setup.name, setup.name + ".zip"]))
            for l in lines:   # what `sha256sum -c` checks
                digest, name = l.split("  ", 1)
                self.assertEqual(hashlib.sha256((dest / name).read_bytes()).hexdigest(), digest)


class BuildKeepsTheLastBuild(unittest.TestCase):
    def test_the_last_build_is_copied_aside_before_pyinstaller_runs(self):
        import importlib.util
        from unittest import mock
        path = Path(__file__).resolve().parents[1] / "tools" / "build_installer.py"
        if not path.is_file():
            self.skipTest("the build script isn't in this package")
        spec = importlib.util.spec_from_file_location("forge_build_installer", path)
        bi = importlib.util.module_from_spec(spec); spec.loader.exec_module(bi)

        class Stop(Exception):
            pass

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp).resolve()
            exe = out / "forge-build" / "dist" / "TESL Forge" / "TESL Forge.exe"
            exe.parent.mkdir(parents=True)
            kept = lambda: sorted(p.relative_to(out).as_posix() for p in out.rglob("TESL Forge.exe") if p != exe)

            def build():
                with mock.patch.object(sys, "argv", ["build_installer.py", "--out", str(out)]), \
                        mock.patch.object(bi.subprocess, "run", side_effect=Stop):   # stops where PyInstaller would start
                    self.assertRaises(Stop, bi.main)

            build()
            self.assertEqual(kept(), [], "nothing built yet, nothing to keep")
            exe.write_bytes(b"first")
            build(); build()
            self.assertEqual(len(kept()), 1, "the same build is kept once")
            self.assertEqual((out / kept()[0]).read_bytes(), b"first")
            exe.write_bytes(b"second"); os.utime(exe, (1_700_000_000, 1_700_000_000))
            build()
            self.assertEqual(sorted((out / k).read_bytes() for k in kept()), [b"first", b"second"], "an older copy is never replaced")
            exe.write_bytes(b"third"); os.utime(exe, (1_600_000_000, 1_600_000_000))
            with mock.patch.object(sys, "argv", ["build_installer.py", "--out", str(out)]), \
                    mock.patch.object(bi.shutil, "copytree", side_effect=OSError("disk full")), mock.patch.object(bi.subprocess, "run") as run:
                self.assertRaises(OSError, bi.main)
                run.assert_not_called()   # no copy, no build
            self.assertEqual(exe.read_bytes(), b"third")


class ModCardsInPicker(unittest.TestCase):
    @needs_game
    def test_card_search_includes_mod_cards_on_request(self):
        with TempMod(copy=True) as mid:
            name = mods.mod_cards(mid)[0]["Name"]
            plain = api.card_query({"q": name, "collectible": "0"})
            withmods = api.card_query({"q": name, "collectible": "0", "art": "1", "mods": "1"})
            self.assertFalse(any(c.get("mod") == mid for c in plain["cards"]), "originals only by default")
            hit = [c for c in withmods["cards"] if c.get("mod") == mid]
            self.assertTrue(hit, "a mod card is found with mods=1")
            self.assertEqual(hit[0]["set"], "Mod_" + mid)
            self.assertTrue(api.card_query({"q": str(hit[0]["id"]), "mods": "1"})["cards"], "found by id (the rule editor shows its name)")


class PlayerTitles(unittest.TestCase):
    def test_save_list_remove_check_and_feature(self):
        from tesl_suite import compat, titles
        with TempMod(copy=False) as mid:
            r = titles.save_title(mid, "the Wanderer", "Walk every road.", "Epic", starting=True)
            self.assertEqual(r["game_key"], f"mod.{mid}.title.the-wanderer")
            self.assertEqual(r["reward_entry"], "title:the Wanderer")
            titles.save_title(mid, "the Wanderer", "changed", "Legendary")
            self.assertEqual([t["rarity"] for t in titles.list_titles(mid)["titles"]], ["Legendary"], "same name replaces")
            with self.assertRaises(ValueError):
                titles.save_title(mid, "Other", rarity="Mythic")
            with self.assertRaises(ValueError):
                titles.save_title(mid, "the wanderer", id_="second")
            self.assertIn("titles", compat.features(mid))
            self.assertEqual(compat.required_engine(["titles"]), 0, "no level: an older engine ignores titles, the mod still loads")
            self.assertTrue(any("Titles need TESL: Everlasting" in w for w in mods.validate(GAME, mid)["warnings"]) if GAME else True)
            self.assertEqual(titles.check(mid), [])
            from tesl_suite import packages
            out = Path(tempfile.mkdtemp(prefix="forge-title-pkg-"))
            try:
                pkg = packages.export_mod(mid, str(out / "m.teslmod"))
                self.assertTrue(Path(pkg["file"]).is_file(), "a mod with titles packages")
                self.assertIn("titles", pkg["package"].get("features", []))
                self.assertLess(pkg["package"]["requires_engine"], 58, "titles add no level")
            finally:
                shutil.rmtree(out, ignore_errors=True)
            from tesl_suite import removal
            self.assertEqual(removal.remove_item(mid, "title", "the Wanderer")["removed"], "the-wanderer")
            self.assertNotIn("titles", compat.features(mid))


class Details(unittest.TestCase):
    def test_details_and_release(self):
        with TempMod(copy=False) as mid:
            d = details.update(mid, {"dependencies": [{"id": "base-pack", "version": ">=1.2"}], "conflicts": "old-mod other-mod"})
            self.assertEqual(d["dependencies"], [{"id": "base-pack", "version": ">=1.2"}])
            self.assertEqual(d["conflicts"], ["old-mod", "other-mod"])
            for bad in ({"version": "1.2"}, {"conflicts": [mid]}, {"conflicts": ["base-pack"]}, {"dependencies": [{"id": "x-y", "version": "soon"}]}):
                with self.assertRaises(ValueError):
                    details.update(mid, bad)
            r = details.add_change(mid, "First release", "minor")
            self.assertEqual(r["version"], "1.1.0")
            self.assertIn("First release", details.changelog_md(mid))
            with self.assertRaises(ValueError):
                details.add_change(mid, "")


class Content(unittest.TestCase):
    @needs_sample
    @needs_game
    def test_sample_mod_is_valid(self):
        v = mods.validate(GAME, SAMPLE)
        self.assertTrue(v["valid"], v["errors"])

    @needs_sample
    @needs_game
    def test_keyword_written_twice_is_flagged(self):
        from tesl_suite import edits
        with TempMod() as mid:
            card = next(c for c in mods.mod_cards(mid) if c["Name"] == "Whiterun Wolfcaller")
            twice = lambda: [w for w in mods.validate(GAME, mid)["warnings"] if "shown twice" in w]
            self.assertEqual(twice(), [])
            edits.edit_card(GAME, mid, card["ResourceId"]["UniqueName"], text="<b>Guard</b><br>When it attacks, deal 3 damage.")
            self.assertEqual(len(twice()), 1)

    def test_problem_locations(self):
        self.assertEqual(mods.locate("deck heroes: 49 cards")["view"], "decks")
        self.assertEqual(mods.locate("AI opponent Elder: portrait file missing: x"), {"view": "opponents", "item": "Elder"})
        self.assertEqual(mods.locate("pack starter: no cards")["view"], "packs")
        self.assertEqual(mods.locate("translation de: 3 of 9 texts")["view"], "translations")
        self.assertEqual(mods.locate("saga/act-1: x", [], ["saga"])["view"], "stories")

    @needs_sample
    def test_opponent_rules(self):
        with TempMod() as mid:
            r = opponents.save_opponent(mid, {"name": "Test Rival", "portrait": "avatar:draugr", "difficulty": "Expert", "temperament": "Playful"})
            self.assertEqual(r["key"], f"{mid}/test-rival")
            for bad in ({"name": "B", "difficulty": "Godlike"}, {"name": "B", "temperament": "Grumpy"}, {"name": "B", "portrait": "avatar:nobody"}):
                with self.assertRaises(ValueError):
                    opponents.save_opponent(mid, bad)
            opponents.remove(mid, "Test Rival")
            self.assertNotIn(f"{mid}/test-rival", opponents.keys([mid]))

    @needs_sample
    @needs_game
    def test_pack_rules(self):
        with TempMod() as mid:
            r = packs.save_pack(GAME, mid, {"name": "Mix", "pool": ["0_Core", "Skyrim"], "price": 120, "odds": {"common": 1, "rare": 1}})
            self.assertEqual(r["store_key"], f"modpack:{mid}/mix")
            for bad in ({"name": "B", "pool": ["Nope"]}, {"name": "B", "cards": 13}, {"name": "B", "cards_list": [{"card": "Not A Real Card"}]},
                        {"name": "B", "odds": {"common": 0}}, {"name": "B", "price": -1}):
                with self.assertRaises(ValueError):
                    packs.save_pack(GAME, mid, bad)

    @needs_sample
    def test_translations_round_trip(self):
        with TempMod() as mid:
            texts = translations.strings(mid)
            self.assertIn("Whiterun Wolfcaller", texts)
            r = translations.import_csv(mid, "fr", "english,fr\nWhiterun Wolfcaller,Invocateur de loups\nNot in mod,x\n")
            self.assertEqual(r["not_in_mod"], ["Not in mod"])
            rows = {x["english"]: x["translation"] for x in translations.table(mid, "fr")["rows"]}
            self.assertEqual(rows["Whiterun Wolfcaller"], "Invocateur de loups")
            self.assertIn("Invocateur de loups", translations.export_csv(mid, "fr"))
            with self.assertRaises(ValueError):
                translations.save(mid, "../evil", {"a": "b"})

    @needs_sample
    def test_preview_items_match_engine_names(self):
        from tesl_suite import previews
        items = previews.extras(SAMPLE)
        kinds = {k for _, k, _, _ in items}
        self.assertEqual(kinds, {"backs", "decks", "boards"}, items)
        for line, kind, slug, name in items:
            self.assertIn(line.split(":", 1)[0], ("back", "deck", "board"))
            self.assertNotIn("/", name)   # the engine writes board keys (<mod>/<slug>) with '_' in file names
        self.assertEqual(previews._file_safe('a/b\\c:d*e'), "a_b_c_d_e")

    @needs_sample
    def test_search_finds_across_kinds(self):
        r = search.search("draugr")
        kinds = {h["kind"] for h in r["results"] if h["mod"] == SAMPLE}
        self.assertTrue({"cards", "AI opponents"} <= kinds, kinds)
        with self.assertRaises(ValueError):
            search.search("x")


class ApiSafety(unittest.TestCase):
    """The local API answers only this computer's own app."""
    @classmethod
    def setUpClass(cls):
        from tesl_suite import api as api_mod
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api_mod.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close()

    def call(self, path, method="GET", headers=None, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method, headers=headers or {},
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_lists_mods(self):
        status, body = self.call("/api/mods")
        self.assertEqual(status, 200)
        listed = [m["id"] for m in json.loads(body)["mods"]]
        if (mods.mod_dir(SAMPLE) / "mod.json").is_file():
            self.assertIn(SAMPLE, listed)

    def test_foreign_host_refused(self):
        self.assertEqual(self.call("/api/mods", headers={"Host": "evil.example"})[0], 403)

    def test_cross_site_change_refused(self):
        status, _ = self.call(f"/api/mods/{SAMPLE}/undo", "POST", {"Origin": "https://evil.example", "Content-Type": "application/json"}, {})
        self.assertEqual(status, 403)

    def test_path_traversal_refused(self):
        status, _ = self.call("/mod-file/../deploy/active-mods.json")
        self.assertIn(status, (400, 403, 404))
        status, _ = self.call("/api/mods/..%2Fdeploy")
        self.assertIn(status, (400, 403, 404))


class DeckSpecs(unittest.TestCase):
    """Deck lists: ";" / new lines / a real list / a JSON array, and card names that contain commas."""

    def names(self, spec):
        return [(c["Name"], n) for c, n in mods.deck_entries(GAME, spec)]

    @needs_game
    def test_semicolons_and_new_lines(self):
        want = [("Miraak, Dragonborn", 2), ("Fiery Imp", 3), ("Ayrenn, Dominion Queen", 1)]
        self.assertEqual(self.names("Miraak, Dragonborn x2; Fiery Imp x3; Ayrenn, Dominion Queen"), want)
        self.assertEqual(self.names("Miraak, Dragonborn x2\nFiery Imp x3\nAyrenn, Dominion Queen"), want)

    @needs_game
    def test_real_lists(self):
        want = [("Miraak, Dragonborn", 2), ("Fiery Imp", 3)]
        self.assertEqual(self.names(["Miraak, Dragonborn x2", "Fiery Imp x3"]), want)
        self.assertEqual(self.names([{"name": "Miraak, Dragonborn", "count": 2}, {"name": "Fiery Imp", "count": 3}]), want)
        self.assertEqual(self.names(json.dumps(["Miraak, Dragonborn x2", "Fiery Imp x3"])), want)
        self.assertEqual(self.names([["Miraak, Dragonborn", 2], ["Fiery Imp", 3]]), want)
        fiery = mods.find_card(GAME, "Fiery Imp")["ResourceId"]["Id"]
        self.assertEqual(self.names([{"id": fiery, "count": 2}]), [("Fiery Imp", 2)])

    @needs_game
    def test_old_comma_specs_still_work(self):
        self.assertEqual(self.names("Fiery Imp x3, Fiery Imp"), [("Fiery Imp", 3), ("Fiery Imp", 1)])
        self.assertEqual(self.names("Fiery Imp x3, Miraak, Dragonborn x2, Fiery Imp"),
                         [("Fiery Imp", 3), ("Miraak, Dragonborn", 2), ("Fiery Imp", 1)])
        self.assertEqual(self.names("Miraak, Dragonborn, Fiery Imp x2"), [("Miraak, Dragonborn", 1), ("Fiery Imp", 2)])

    @needs_game
    def test_unknown_card_is_a_clear_error(self):
        with self.assertRaises(ValueError) as cm:
            mods.deck_entries(GAME, "Fiery Imp x3; No Such Card Anywhere")
        self.assertIn("No Such Card Anywhere", str(cm.exception))
        with self.assertRaises(ValueError):
            mods.deck_entries(GAME, "")

    @needs_game
    def test_api_passes_lists_through(self):
        spec = [{"name": "Miraak, Dragonborn", "count": 2}]
        self.assertEqual(api._deck_spec(spec), spec)
        self.assertEqual(api._deck_spec("A x2, B"), "A x2, B")
        self.assertEqual(self.names(api._deck_spec(spec)), [("Miraak, Dragonborn", 2)])


class RepeatedDeckCards(unittest.TestCase):
    """The game fails on a deck that lists one card twice (ENG-29): its copies are one entry, and count together for the limit."""

    @needs_game
    def test_a_card_listed_twice_is_one_entry_and_keeps_its_limit(self):
        from tesl_suite import edits
        pool = [c for c in mods._original_cards(GAME).values() if mods.collectible(c) and not c.get("Unique") and int(c.get("MaxCopies") or 3) == 3
                and [a for a in c.get("Subtypes") or [] if a in mods.ATTRIBUTES] == ["Willpower"]][:17]
        self.assertEqual(len(pool), 17)
        ids = [c["ResourceId"]["Id"] for c in pool]
        rest = [{"id": i, "count": 3} for i in ids[1:]]
        split = [{"id": ids[0], "count": 1}] + rest + [{"id": ids[0], "count": 2}]      # 51 cards, the first one twice
        over = [{"id": ids[0], "count": 3}] + rest + [{"id": ids[0], "count": 3}]       # 54 cards, six copies of the first
        with TempMod(copy=False) as mod_id:
            made = mods.new_deck(GAME, mod_id, "Twice", split)["deck"]
            self.assertEqual([e["id"] for e in made["cards"]], ids)
            self.assertEqual((made["cards"][0]["count"], made["total_cards"]), (3, 51))
            edited = edits.edit_deck(GAME, mod_id, "Twice", cards_spec=split)["deck"]
            self.assertEqual([e["id"] for e in edited["cards"]], ids)
            with self.assertRaisesRegex(ValueError, r"x6 \(limit 3\)"):
                mods.new_deck(GAME, mod_id, "Over", over)
            with self.assertRaisesRegex(ValueError, r"x6 \(limit 3\)"):
                edits.edit_deck(GAME, mod_id, "Twice", cards_spec=over)

    @needs_game
    def test_older_decks_are_combined_only_when_saved(self):
        # decks written before Forge combined repeats: reading and validating never changes the file; saving keeps every copy
        from tesl_suite import edits
        pool = [c for c in mods._original_cards(GAME).values() if mods.collectible(c) and not c.get("Unique") and int(c.get("MaxCopies") or 3) == 3
                and [a for a in c.get("Subtypes") or [] if a in mods.ATTRIBUTES] == ["Willpower"]][:17]
        entry = lambda c, n: {"id": c["ResourceId"]["Id"], "name": c["Name"], "count": n}
        with TempMod(copy=False) as mod_id:
            path = None
            for slug, again in (("Old", 2), ("Over", 5)):
                mods.new_deck(GAME, mod_id, slug, [{"id": c["ResourceId"]["Id"], "count": 3} for c in pool])
                path = mods.mod_dir(mod_id) / "decks" / f"{slug.lower()}.json"
                d = json.loads(path.read_text(encoding="utf-8"))
                d["cards"] = [entry(pool[0], 1)] + [entry(c, 3) for c in pool[1:]] + [entry(pool[0], again)]
                path.write_text(json.dumps(d, indent=1), encoding="utf-8")
            old, over = mods.mod_dir(mod_id) / "decks" / "old.json", path
            before = old.read_bytes(), over.read_bytes()

            checked = mods.validate(GAME, mod_id)
            self.assertFalse([e for e in checked["errors"] if "deck old" in e], "51 cards, 3 copies: a legal deck")
            self.assertTrue(any("deck old" in w and pool[0]["Name"] in w and "more than once" in w for w in checked["warnings"]), checked["warnings"])
            self.assertTrue(any("deck over" in e and f"{pool[0]['Name']} x6 (limit 3)" in e for e in checked["errors"]), checked["errors"])
            shown = {k["slug"]: k for k in api.mod_detail(mod_id)["decks"]}
            self.assertEqual((len(shown["old"]["cards"]), shown["old"]["total"], shown["old"]["repeats"]), (17, 51, True))
            self.assertEqual((shown["over"]["cards"][0]["count"], shown["over"]["total"]), (6, 54))
            self.assertEqual((old.read_bytes(), over.read_bytes()), before, "opening and validating must not write")

            with self.assertRaisesRegex(ValueError, r"x6 \(limit 3\)"):
                edits.edit_deck(GAME, mod_id, "Over", name="Renamed")
            self.assertEqual(over.read_bytes(), before[1], "a refused save must not write")
            saved = edits.edit_deck(GAME, mod_id, "Old", name="Renamed")["deck"]
            stored = json.loads(old.read_text(encoding="utf-8"))
            self.assertEqual((stored["name"], len(stored["cards"]), saved["total_cards"]), ("Renamed", 17, 51))
            self.assertEqual(stored["cards"][0], entry(pool[0], 3))
            # cards can share a name (alternate art): an unchanged save keeps each stored id, never a lookup by name
            alike = [c for c in pool if sum(1 for x in mods._original_cards(GAME).values() if x.get("Name") == c["Name"] and mods.collectible(x)) > 1]
            self.assertEqual([e["id"] for e in stored["cards"]], [c["ResourceId"]["Id"] for c in pool])
            self.assertTrue(alike, "the pool needs a name that two cards share")
            old.write_bytes(before[0])
            edits.edit(GAME, mod_id, "deck", "old", {"combine": True})
            again = json.loads(old.read_text(encoding="utf-8"))
            self.assertEqual(([e["id"] for e in again["cards"]], sum(e["count"] for e in again["cards"])), ([c["ResourceId"]["Id"] for c in pool], 51))


class Settings(unittest.TestCase):
    """Machine-specific places come from the settings file, the registry, the environment or PATH: never from the code."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="forge-settings-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(settings, "path", lambda: self.tmp / "workspace" / "settings.json")
        p.start()
        self.addCleanup(p.stop)

    def test_defaults_are_empty(self):
        s = settings.load()
        self.assertEqual((s["game_dirs"], s["steam_dirs"], s["blender"], s["ffmpeg"]), ([], [], "", ""))

    def test_save_roundtrip_keeps_other_keys(self):
        f = settings.path()
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"game_dirs": ["X:/one"], "future_key": 5}), encoding="utf-8")
        out = settings.save({"steam_dirs": "X:/s1;X:/s2"})
        self.assertEqual(out["steam_dirs"], ["X:/s1", "X:/s2"])
        self.assertEqual(out["game_dirs"], ["X:/one"])
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["future_key"], 5)
        settings.remember_game_dir("X:/two")
        self.assertEqual(settings.get("game_dirs"), ["X:/two", "X:/one"])

    def test_unknown_key_and_missing_file_refused(self):
        with self.assertRaises(ValueError):
            settings.save({"nonsense": 1})
        with self.assertRaises(ValueError):
            settings.save({"blender": str(self.tmp / "nope" / "blender.exe")})

    def test_game_dirs_feed_the_candidates(self):
        from tesl_suite import game
        settings.save({"game_dirs": [str(self.tmp / "my-tesl")]})
        self.assertIn(self.tmp / "my-tesl", game._candidates())

    def test_blender_setting_beats_search_and_search_uses_environment(self):
        exe = self.tmp / "pf" / "Blender Foundation" / "Blender 4.2" / "blender.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
        with mock.patch("shutil.which", return_value=None), mock.patch.dict(os.environ, {v: str(self.tmp / "pf") for v in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")}):
            self.assertEqual(settings.find_blender(), str(exe))
            other = self.tmp / "mine" / "blender.exe"
            other.parent.mkdir()
            other.write_bytes(b"")
            settings.save({"blender": str(other)})
            self.assertEqual(settings.find_blender(), str(other))

    def test_ffmpeg_setting(self):
        exe = self.tmp / "ff" / "ffmpeg.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"")
        with mock.patch("shutil.which", return_value=None):
            self.assertIsNone(settings.find_tool("ffmpeg"))
            settings.save({"ffmpeg": str(exe)})
            self.assertEqual(settings.find_tool("ffmpeg"), str(exe))

    def test_no_machine_paths_in_the_code(self):
        root = Path(__file__).resolve().parent.parent
        rx = re.compile(r"\b[A-Za-z]:[\\/]+(?:Program Files|Users|Gaming|Games|Steam|SteamLibrary)|[\\/]Users[\\/][A-Za-z0-9._-]+[\\/]", re.I)
        offenders = []
        for folder in ("tesl_suite", "tools"):
            for f in (root / folder).rglob("*"):
                rel = f.relative_to(root).parts
                if f.suffix in (".py", ".js", ".html", ".cmd", ".iss") and rel[:2] != ("tesl_suite", "data") and f.name != "privacy_scan.py":
                    for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                        if rx.search(line):
                            offenders.append(f"{f.relative_to(root)}:{n}: {line.strip()[:80]}")
        self.assertEqual(offenders, [])


class Caching(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="forge-cache-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for target, name, value in ((mods, "MODS", self.tmp / "mods"), (compat, "_fp_cache_file", lambda: self.tmp / "fp.json")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        compat._FP_CACHE.clear()
        mods._CARD_FILES.clear()
        self.root = self.tmp / "mods" / "zz-cache"
        (self.root / "cards").mkdir(parents=True)
        (self.root / "mod.json").write_text('{"id": "zz-cache"}', encoding="utf-8")
        (self.root / "art.bin").write_bytes(b"abc" * 1000)
        self.card = self.root / "cards" / "a.json"
        self.card.write_text(json.dumps({"Name": "A", "ResourceId": {"Id": 1, "UniqueName": "a"}}), encoding="utf-8")

    def naive(self):
        import hashlib
        h = hashlib.sha256()
        for p in sorted(x for x in self.root.rglob("*") if x.is_file()):
            h.update(p.relative_to(self.root).as_posix().encode("utf-8") + b"\0")
            h.update(p.read_bytes())
        return h.hexdigest()

    def test_fingerprint_value_is_unchanged_and_reused(self):
        first = compat.fingerprint("zz-cache")
        self.assertEqual(first, self.naive())
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("hashed again")):
            self.assertEqual(compat.fingerprint("zz-cache"), first)
            compat._FP_CACHE.clear()      # a new run: remembered in the cache file
            self.assertEqual(compat.fingerprint("zz-cache"), first)

    def test_fingerprint_follows_changes(self):
        before = compat.fingerprint("zz-cache")
        (self.root / "art.bin").write_bytes(b"abd" * 1000)       # same size; the modification time differs
        os.utime(self.root / "art.bin", ns=(10**18, 10**18))
        after = compat.fingerprint("zz-cache")
        self.assertNotEqual(before, after)
        self.assertEqual(after, self.naive())
        (self.root / "new.txt").write_text("x", encoding="utf-8")
        self.assertEqual(compat.fingerprint("zz-cache"), self.naive())

    def test_card_files_are_read_once_until_they_change(self):
        self.assertEqual(mods.mod_cards("zz-cache")[0]["Name"], "A")
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("read again")):
            cards = mods.mod_cards("zz-cache")
            cards[0]["Name"] = "changed by caller"
            self.assertEqual(mods.mod_cards("zz-cache")[0]["Name"], "A", "callers get their own copies")
            self.assertEqual(mods.mod_cards_shared("zz-cache")[0]["Name"], "A")
        self.card.write_text(json.dumps({"Name": "B", "ResourceId": {"Id": 1, "UniqueName": "a"}}), encoding="utf-8")
        os.utime(self.card, ns=(10**18, 10**18))
        self.assertEqual(mods.mod_cards("zz-cache")[0]["Name"], "B")

    def test_asset_lookups_are_built_once(self):
        index = {"entries": [{"path": "Assets/X/One.png", "kind": "texture", "bundle": "b"}, {"path": "Assets/X/Two.png", "kind": "texture", "bundle": "b"}]}
        calls = []

        def key(e):
            calls.append(1)
            return e["path"].lower()
        t1 = assets.lookup(index, "t", key)
        t2 = assets.lookup(index, "t", key)
        self.assertIs(t1, t2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(assets.by_path(index)["assets/x/two.png"]["bundle"], "b")
        self.assertIs(assets.by_path(index), assets.by_path(index))

    def test_asset_index_is_parsed_once(self):
        f = self.tmp / "asset-index.json"
        f.write_text(json.dumps({"game": "G", "entries": []}), encoding="utf-8")
        fake = type("G", (), {"root": "G"})()
        with mock.patch.object(assets, "index_path", lambda: f):
            assets._INDEX_CACHE.clear()
            a = assets.load_index(fake)
            with mock.patch.object(Path, "read_text", side_effect=AssertionError("parsed again")):
                self.assertIs(assets.load_index(fake), a)
            f.write_text(json.dumps({"game": "G", "entries": [{"path": "p", "kind": "other", "bundle": "b"}]}), encoding="utf-8")
            os.utime(f, ns=(10**18, 10**18))
            self.assertEqual(len(assets.load_index(fake)["entries"]), 1)


class BulkSounds(unittest.TestCase):
    @needs_game
    def test_files_are_matched_by_name_with_a_result_each(self):
        from tesl_suite import sounds
        snd = next(s for s in sounds.catalog(GAME) if s["id"].startswith("announcer:") and len(s["clips"]) == 1)
        calls = []
        with mock.patch.object(sounds, "replace_sound", lambda g, m, sid, files, vol=1.0: calls.append((sid, files))), \
                mock.patch.object(bulk, "read_mod", lambda m: {}), mock.patch.object(bulk, "mod_cards", lambda m: []):
            r = bulk.sounds_by_name(GAME, "x", {snd["clips"][0] + ".wav": "/tmp/a.wav", "nothing matches this.wav": "/tmp/b.wav"})
        self.assertEqual(calls, [(snd["id"], ["/tmp/a.wav"])])
        self.assertEqual([x["file"] for x in r["rows"]], [snd["clips"][0] + ".wav"])
        self.assertEqual([x["file"] for x in r["failed"]], ["nothing matches this.wav"])


@unittest.skipUnless(ON_MAC, "macOS only")
class OnMac(unittest.TestCase):
    """The macOS game: app.app beside BepInEx's start script, and the folders macOS uses in place of the registry and %APPDATA%."""

    def test_pointer_is_where_the_game_looks(self):
        from tesl_suite import game
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HOME": tmp}):
            os.environ.pop("APPDATA", None); os.environ.pop("XDG_CONFIG_HOME", None)
            game.write_location_pointer()
            self.assertEqual((Path(tmp) / ".config" / "TESL Forge" / "location.txt").read_text(encoding="utf-8"), str(game.SUITE_ROOT))

    def test_steam_and_homebrew_are_found(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HOME": tmp}):
            self.assertIn(Path(tmp) / "Library" / "Application Support" / "Steam", settings.steam_roots())
        with mock.patch.object(settings, "get", return_value=""), \
                mock.patch("shutil.which", side_effect=lambda name, path=None: path and path.split(":")[0] + "/" + name):
            self.assertEqual(settings.find_tool("ffmpeg"), "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg")

    def test_running_and_start(self):
        from tesl_suite import game, playtest
        listing = lambda text: mock.patch("subprocess.run", return_value=mock.Mock(stdout=text))
        with listing("/Games/TESL/app.app/Contents/MacOS/app --tesl-offline-native\n"):
            self.assertTrue(playtest.running())
        with listing("/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder\n"):
            self.assertFalse(playtest.running())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / DATA_FOLDER / "StreamingAssets").mkdir(parents=True)
            install = game._install_at(root)
            with mock.patch.object(playtest, "running", return_value=False), mock.patch("subprocess.Popen") as popen:
                with self.assertRaises(ValueError):
                    playtest.launch(install)          # the plain Steam game: nothing that loads TESL: Everlasting
                (root / START).write_bytes(b"")
                self.assertTrue(playtest.launch(install)["started"])
            self.assertEqual(popen.call_args.args[0], [str(root / "run_bepinex.sh"), "--tesl-offline-native"])


if __name__ == "__main__":
    unittest.main()


class SmallFrames(unittest.TestCase):
    """Deck-list band centred on the face; history/hover shift never leaves part of the frame empty."""
    def test_values(self):
        from tesl_suite.framing import small_frames
        f = small_frames(0.15)
        self.assertAlmostEqual(0.41 + f["ListImageOffsetY"] + 0.09, 0.15, places=3)
        self.assertLessEqual(abs(f["HistoryLogItemImageOffsetY"]), (f["HistoryLogItemImageScale"] - 1) / 2 + 1e-9)
        self.assertEqual(f["HangerImageOffsetY"], 0.0)   # scale 1 leaves no room to move
        self.assertGreaterEqual(small_frames(0.0)["ListImageOffsetY"], -0.41)


class BoardFrame(unittest.TestCase):
    """FRG-29: a creature on the board shows a taller part of the picture than the hand (same ImageScale/Offset fields).
    TESL: Everlasting 1.0.10 (ENG-118) keeps that part inside the picture itself, so Forge keeps the 1.0.7 frames for the
    hand; the board-safe frame is only an opt-in (reframe_old) for older versions."""
    def test_frames_as_in_1_0_7(self):
        from tesl_suite import framing
        self.assertEqual((lambda f: (f["scale"], f["x"], f["y"]))(framing.top_frame()), framing.OLD_NEW_CARD_FRAME)
        self.assertEqual((lambda f: (f["scale"], f["x"], f["y"]))(framing.default_frame()), (1.2, -0.104, -0.151))
        self.assertEqual(framing.fit((0.4, 0.02, 0.6, 0.25))["scale"], 1.25, "fit steps back as far as in 1.0.7")

    def test_board_safe_frame_keeps_the_board_inside(self):
        from tesl_suite import framing
        self.assertFalse(framing.visible_inside(*framing.OLD_NEW_CARD_FRAME, 0.0, board=True), "the old frame runs past the board's top")
        self.assertTrue(framing.visible_inside(1.0, 0.0, 0.0, 0.0, board=True), "most original cards' frame fits the board")
        f = framing.board_safe_frame()
        l, t, r, b = framing.board_window(f["scale"], f["x"], f["y"])
        self.assertTrue(0.0 <= t and b <= 1.0 and 0.0 <= l and r <= 1.0, f)

    @needs_game
    def test_new_card_frame(self):
        from tesl_suite import framing
        with TempMod(copy=False) as mid:
            r = mods.new_card(GAME, mid, "Board Frame Check", "Fiery Imp")
            c = json.loads(Path(r["card"]["file"]).read_text(encoding="utf-8"))
            self.assertEqual((c["ImageScale"], c["ImageOffsetX"], c["ImageOffsetY"]), framing.OLD_NEW_CARD_FRAME)

    def test_old_frame_reported_as_before(self):
        """`tesl card frame`'s inside_picture is the hand view, as in 1.0.7; the board is extra information."""
        from tesl_suite import framing
        self.assertTrue(framing.visible_inside(*framing.OLD_NEW_CARD_FRAME))
        self.assertFalse(framing.visible_inside(*framing.OLD_NEW_CARD_FRAME, board=True))

    @needs_game
    def test_reframe_old_cards_is_explicit_counted_and_undone(self):
        from tesl_suite import framing
        with TempMod(copy=False) as mid:
            names = ["Old One", "Old Two", "Own Frame"]
            for n in names:
                mods.new_card(GAME, mid, n, "Fiery Imp")
            framing.set_frame(mid, "Old One", *framing.OLD_NEW_CARD_FRAME)
            framing.set_frame(mid, "Old Two", *framing.OLD_NEW_CARD_FRAME)
            framing.set_frame(mid, "Own Frame", 1.3, 0.0, 0.0)     # an author's own frame is never touched
            files = {f.stem: f for f in (mods.mod_dir(mid) / "cards").glob("*.json")}
            snap = {k: f.read_bytes() for k, f in files.items()}
            check = framing.board_check(mid)
            self.assertEqual((check["cards"], check["old_frame"], check["reframed"]), (3, 2, 0))
            dry = framing.reframe_old(mid)
            self.assertEqual((dry["old_frame_before"], dry["changed"], dry["old_frame_after"]), (2, 0, 2))
            self.assertEqual({k: f.read_bytes() for k, f in files.items()}, snap, "counting changes nothing")
            with fsutil.operation("reframe"):
                r = framing.reframe_old(mid, apply=True)
            self.assertEqual((r["old_frame_before"], r["changed"], r["old_frame_after"]), (2, 2, 0))
            for k in ("old-one", "old-two"):
                c = json.loads(files[k].read_text(encoding="utf-8"))
                self.assertTrue(framing.visible_inside(c["ImageScale"], c["ImageOffsetX"], c["ImageOffsetY"], 0.0, board=True))
                self.assertEqual(c["_mod"]["frame_before"], list(framing.OLD_NEW_CARD_FRAME))
            self.assertEqual(files["own-frame"].read_bytes(), snap["own-frame"])
            self.assertEqual(framing.board_check(mid)["reframed"], 2)
            fsutil.undo(mid)
            self.assertEqual({k: f.read_bytes() for k, f in files.items()}, snap, "one undo step puts every card back")
            with fsutil.operation("reframe again"):
                framing.reframe_old(mid, apply=True)
            back = framing.restore_old_frames(mid)
            self.assertEqual(back["restored"], 2)
            self.assertEqual(framing.board_check(mid)["old_frame"], 2)



class ChangedCards(unittest.TestCase):
    """An original card changed in place (tesl_suite.changes): a full copy that keeps the card's id, edited like a mod card."""
    @needs_game
    def test_change_edit_validate_and_restore(self):
        from tesl_suite import changes, edits
        with TempMod(copy=False) as mid:
            r = changes.change_card(GAME, mid, "Cloudrest Illusionist")
            cid = r["change"]["id"]
            self.assertFalse(r["existing"])
            self.assertIn(cid, mods._original_cards(GAME))
            self.assertTrue(changes.change_card(GAME, mid, str(cid))["existing"])   # the same card again: the existing change
            edits.edit_card(GAME, mid, "Cloudrest Illusionist", cost=2, health=5, name="Cloudrest Archillusionist")
            listed = changes.list_changes(GAME, mid)["changes"]
            self.assertEqual(len(listed), 1)
            self.assertEqual((listed[0]["cost"], listed[0]["health"], listed[0]["name"]), (2, 5, "Cloudrest Archillusionist"))
            self.assertEqual(sorted(listed[0]["changed"]), ["cost", "health", "name"])
            v = mods.validate(GAME, mid)
            self.assertTrue(v["valid"], v["errors"])
            self.assertEqual(v["changes"], 1)
            self.assertIn("changed cards", compat.features(mid))
            self.assertGreaterEqual(compat.FEATURE_LEVELS["changed cards"], 57)
            changes.remove_change(mid, "Cloudrest Archillusionist")
            self.assertEqual(changes.list_changes(GAME, mid)["changes"], [])

    @needs_game
    def test_mod_cards_cannot_be_changed(self):
        from tesl_suite import changes
        with TempMod(copy=False) as mid:
            mods.new_card(GAME, mid, "Test Changeling", "Fiery Imp")
            with self.assertRaises(ValueError):
                changes.change_card(GAME, mid, "Test Changeling")


class CardAvailability(unittest.TestCase):
    """How players get a mod's cards (owned / earned) and whether they appear in arena drafts (mod-wide or per card)."""
    @needs_sample
    @needs_game
    def test_collection_and_arena_settings(self):
        from tesl_suite import details, edits
        with TempMod() as mid:
            d = details.get(mid)
            self.assertIn(d["collection"], ("owned", "earn"))
            self.assertTrue(d["arena"])
            d = details.update(mid, {"collection": "earn", "arena": False})
            self.assertEqual((d["collection"], d["arena"]), ("earn", False))
            meta = mods.read_mod(mid)
            self.assertEqual((meta["collection"], meta["arena"]), ("earn", False))
            self.assertIn("arena opt-out", compat.features(mid))
            self.assertEqual(compat.FEATURE_LEVELS.get("arena opt-out", 0), 0)   # older engines still load the mod
            details.update(mid, {"arena": True})
            self.assertNotIn("arena", mods.read_mod(mid))
            with self.assertRaises(ValueError):
                details.update(mid, {"collection": "rent"})
            card = next(c for c in mods.mod_cards(mid) if c["Name"] == "Whiterun Wolfcaller")
            edits.edit_card(GAME, mid, card["ResourceId"]["UniqueName"], arena=False)
            self.assertTrue(next(c for c in mods.mod_cards(mid) if c["Name"] == "Whiterun Wolfcaller")["InvalidArenaPick"])
            edits.edit_card(GAME, mid, card["ResourceId"]["UniqueName"], arena=True)
            self.assertFalse(next(c for c in mods.mod_cards(mid) if c["Name"] == "Whiterun Wolfcaller")["InvalidArenaPick"])



class Removal(unittest.TestCase):
    """Everything a user makes can be deleted (and undone), and an uninstalled mod can be restored (Reddit 2026-11-28)."""
    @classmethod
    def setUpClass(cls):
        from tesl_suite import api as api_mod
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api_mod.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close()

    def call(self, path, method="GET"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    @needs_sample
    def test_new_card_and_deck_delete_and_undo(self):
        from tesl_suite import removal
        with TempMod() as mid:
            root = mods.mod_dir(mid)
            card, art = root / "cards" / "jarl-s-housecarl.json", root / "art" / "jarl-s-housecarl.png"
            self.assertIn("decks/skyrim-heroes.json", removal.card_usage(mid, "jarl-s-housecarl")["files"])
            with fsutil.operation("delete card"):
                r = removal.remove_card(mid, "Jarl's Housecarl")
            self.assertFalse(card.exists() or art.exists())
            self.assertIn("the deck Skyrim Heroes", r["still_used_by"])
            fsutil.undo(mid)
            self.assertTrue(card.is_file() and art.is_file(), "undo brings the card and its art back")
            deck = root / "decks" / "skyrim-heroes.json"
            deck_art = [root / "art" / n for n in json.loads(deck.read_text(encoding="utf-8")).get("deck_art", {}).values()]
            with fsutil.operation("delete deck"):
                removal.remove_deck(mid, "skyrim-heroes")
            self.assertFalse(deck.exists() or any(f.exists() for f in deck_art))
            fsutil.undo(mid)
            self.assertTrue(deck.is_file() and all(f.is_file() for f in deck_art))
            with self.assertRaises(ValueError):
                removal.remove_card(mid, "no-such-card")

    @needs_sample
    def test_emote_line_language_and_every_kind(self):
        from tesl_suite import avatars, removal
        with TempMod() as mid:
            who = avatars.list_avatars(mid)["avatars"][0]["slug"]
            with fsutil.operation("emote"):
                avatars.set_emote(mid, who, "Hello", text="Well met")
            with fsutil.operation("clear emote"):
                removal.remove_item(mid, "avatar_emote", who, {"emote": "Hello"})
            entry = next(a for a in avatars.list_avatars(mid)["avatars"] if a["slug"] == who)
            self.assertNotIn("Hello", entry.get("emotes") or {})
            translations.save(mid, "de", {"Well met": "Sei gegrüßt"})
            lang = mods.mod_dir(mid) / "locale" / "de.json"
            with fsutil.operation("delete language"):
                removal.remove_language(mid, "de")
            self.assertFalse(lang.exists())
            fsutil.undo(mid)
            self.assertTrue(lang.is_file())
            with self.assertRaises(ValueError):
                removal.remove_item(mid, "spaceship", "x")

    def test_uninstall_any_mod_and_restore(self):
        from tesl_suite import packages, removal
        with TempMod(copy=False) as mid:
            moved = Path(packages.uninstall(mid)["moved_to"])
            try:
                self.assertFalse(mods.mod_dir(mid).exists())
                listed = [x for x in removal.uninstalled()["mods"] if x["id"] == mid]
                self.assertEqual(len(listed), 1)
                removal.restore_mod(listed[0]["folder"])
                self.assertTrue((mods.mod_dir(mid) / "mod.json").is_file())
                self.assertFalse(moved.exists())
            finally:
                shutil.rmtree(moved, ignore_errors=True)

    @needs_sample
    def test_api_delete_routes(self):
        with TempMod() as mid:
            status, usage = self.call(f"/api/mods/{mid}/cards/bleak-falls-draugr/usage")
            self.assertEqual(status, 200, usage)
            self.assertIn("decks/skyrim-heroes.json", usage["files"])
            status, r = self.call(f"/api/mods/{mid}/cards/bleak-falls-draugr", "DELETE")
            self.assertEqual(status, 200, r)
            self.assertFalse((mods.mod_dir(mid) / "cards" / "bleak-falls-draugr.json").exists())
            status, r = self.call(f"/api/mods/{mid}/decks/skyrim-heroes", "DELETE")
            self.assertEqual(status, 200, r)
            status, r = self.call(f"/api/mods/{mid}/undo", "POST")
            self.assertEqual(status, 200, r)
            self.assertTrue((mods.mod_dir(mid) / "decks" / "skyrim-heroes.json").is_file(), "API deletes are undo steps")
            status, r = self.call("/api/uninstalled")
            self.assertEqual(status, 200, r)
            self.assertIn("mods", r)


class FirstPicturesAtOnce(unittest.TestCase):
    """Forge 1.0.6: on a fresh data folder the Cards page asks for many thumbnails at once; some answered 400 once
    (the first requests all built the asset index through one shared temporary file, and a picture could be read while
    it was still being written). Every first request now gets its picture."""
    CODE = r"""
import io, json, sys, threading, time
from unittest import mock
from PIL import Image
from tesl_suite import api, assets, cards, fsutil
from tesl_suite.game import workspace

def slow_catalog(game):
    time.sleep(0.2)
    return [{"id": i, "image": f"art{i}"} for i in range(1, 7)]
def slow_index(game):   # as assets.load_index on a fresh data folder: build, then write the index file
    time.sleep(0.2)
    fsutil.atomic_write(workspace() / "asset-index.json", json.dumps({"entries": []}) * 2000)
    return {"entries": [{"path": f"p{i}", "kind": "texture"} for i in range(1, 7)]}
buf = io.BytesIO(); Image.new("RGB", (640, 640), (200, 30, 30)).save(buf, "PNG"); png = buf.getvalue()
def slow_export(game, entries, out, naming=None):   # as UnityPy's save: the file appears before it is complete
    f = out / (naming(entries[0]) + ".png")
    with open(f, "wb") as h:
        h.write(png[: len(png) // 2]); h.flush(); time.sleep(0.3); h.write(png[len(png) // 2 :])
    return [{"file": str(f)}]
errors, good = [], []
def one(i):
    try:
        p = api.card_art(i, "thumb")
        with Image.open(p) as im: im.load()
        good.append(i)
    except Exception as e:
        errors.append(f"{type(e).__name__}: {e}")
with mock.patch.object(api, "_game", return_value=object()), mock.patch.object(cards, "catalog", slow_catalog), \
     mock.patch.object(assets, "load_index", slow_index), mock.patch.object(assets, "by_path", lambda idx: {e["path"]: e for e in idx["entries"]}), \
     mock.patch.object(cards, "art_asset_paths", lambda image: ["p" + image[3:]]), mock.patch.object(assets, "export", slow_export):
    ts = [threading.Thread(target=one, args=(i,)) for i in range(1, 7) for _ in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
print(json.dumps({"good": len(good), "errors": sorted(set(errors))[:5]}))
"""

    def test_first_thumbnail_requests_at_once_all_get_their_picture(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if not k.startswith("TESL_")}
            env.update({"TESL_FORGE_HOME": tmp, "APPDATA": tmp})
            r = subprocess.run([sys.executable, "-X", "utf8", "-c", self.CODE], env=env, capture_output=True, text=True,
                               encoding="utf-8", cwd=str(Path(__file__).resolve().parent.parent))
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            out = json.loads(r.stdout.splitlines()[-1])
        self.assertEqual(out, {"good": 24, "errors": []}, "24 first requests for 6 cards, all answered with a whole picture")


class UninstalledCopiesApart(unittest.TestCase):
    """Forge 1.0.6: copies of one mod uninstalled in the same minute (even the same second) can be told apart in
    Uninstalled mods: each shows its version and, when needed, the seconds and a copy number."""
    CODE = r"""
import json
from tesl_suite import removal
from tesl_suite.game import workspace
for folder, version in (("zz-twin-20261202-083105", "1.0.0"), ("zz-twin-20261202-083142", "1.0.0"),
                        ("zz-twin-20261202-083142-2", "1.0.0"), ("zz-twin-20261202-083150", "1.1.0"), ("zz-solo-20261202-083142", "2.0.0")):
    d = workspace() / "trash" / folder; d.mkdir(parents=True)
    (d / "mod.json").write_text(json.dumps({"id": folder[:7], "name": folder[:7].title(), "version": version}), encoding="utf-8")
print(json.dumps(removal.uninstalled()["mods"]))
"""

    def test_same_minute_copies_have_different_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if not k.startswith("TESL_")}
            env.update({"TESL_FORGE_HOME": tmp, "APPDATA": tmp})
            r = subprocess.run([sys.executable, "-X", "utf8", "-c", self.CODE], env=env, capture_output=True, text=True,
                               encoding="utf-8", cwd=str(Path(__file__).resolve().parent.parent))
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            rows = json.loads(r.stdout.splitlines()[-1])
        shown = {m["folder"]: m.get("label") for m in rows}
        twins = [shown[f] for f in shown if f.startswith("zz-twin")]
        self.assertEqual(len(set(twins)), 4, f"every copy of zz-twin is labelled differently: {shown}")
        self.assertTrue(all(lbl and "1.0" in lbl for lbl in twins), shown)
        self.assertEqual(shown["zz-solo-20261202-083142"], "version 2.0.0, uninstalled 2026-12-02 08:31",
                         "a copy with no twin keeps the short label")
        self.assertEqual(shown["zz-twin-20261202-083150"], "version 1.1.0, uninstalled 2026-12-02 08:31:50")
        self.assertTrue(all(re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", m["uninstalled_at"]) for m in rows))
        js = (Path(__file__).resolve().parent.parent / "tesl_suite" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("g.label", js[js.index("const gone = (await api"):][:1500], "Load order shows the label")


class OldBackupsShown(unittest.TestCase):
    """Forge 1.0.6: copies that Forge 1.0.4 and earlier moved to the hidden workspace/backups when a mod was replaced show
    in Uninstalled mods, where they can be restored or deleted with the same checks as FRG-24."""
    CODE = r"""
import json, os, sys
from tesl_suite import mods, removal
from tesl_suite.game import workspace
def make(root, folder, mid, version):
    d = workspace() / root / folder; d.mkdir(parents=True)
    (d / "mod.json").write_text(json.dumps({"id": mid, "name": mid.title(), "version": version}), encoding="utf-8")
    (d / "cards").mkdir(); (d / "cards" / "a.json").write_text("{}", encoding="utf-8")
make("backups", "zz-old-1.0.0-20261120-101010", "zz-old", "1.0.0")
make("backups", "zz-gone-0.9.0-20261121-111111", "zz-gone", "0.9.0")
(workspace() / "backups" / "not-a-mod").mkdir()
outside = workspace().parent / "outside-keep"; outside.mkdir(); (outside / "keep.txt").write_text("keep", encoding="utf-8")
(outside / "mod.json").write_text(json.dumps({"id": "zz-link", "version": "1.0.0"}), encoding="utf-8")
link = workspace() / "backups" / "zz-link-1.0.0-20261122-121212"
if sys.platform == "win32":
    import _winapi; _winapi.CreateJunction(str(outside), str(link))
else:
    os.symlink(outside, link)
listed = removal.uninstalled()["mods"]
print(json.dumps({"step": "listed", "rows": listed}))
r = removal.restore_mod("zz-old-1.0.0-20261120-101010")
print(json.dumps({"step": "restored", "result": r, "installed": [m["id"] for m in mods.list_mods()],
                  "left": (workspace() / "backups" / "zz-old-1.0.0-20261120-101010").exists()}))
r = removal.delete_uninstalled("zz-gone-0.9.0-20261121-111111")
print(json.dumps({"step": "deleted", "result": r, "left": (workspace() / "backups" / "zz-gone-0.9.0-20261121-111111").exists()}))
for name in ("not-a-mod", "..", "../outside-keep", "outside-keep", "zz-link-1.0.0-20261122-121212"):
    try:
        removal.delete_uninstalled(name); out = "deleted"
    except ValueError:
        out = "refused"
    print(json.dumps({"step": "refuse " + name, "result": out}))
print(json.dumps({"step": "kept", "outside": (outside / "keep.txt").is_file(), "not_a_mod": (workspace() / "backups" / "not-a-mod").is_dir()}))
"""

    def test_old_backups_listed_restorable_and_deletable(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"; home.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith("TESL_")}
            env.update({"TESL_FORGE_HOME": str(home), "APPDATA": tmp})
            r = subprocess.run([sys.executable, "-X", "utf8", "-c", self.CODE], env=env, capture_output=True, text=True,
                               encoding="utf-8", cwd=str(Path(__file__).resolve().parent.parent))
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            steps = {s["step"]: s for s in map(json.loads, r.stdout.splitlines())}
        rows = {m["folder"]: m for m in steps["listed"]["rows"]}
        self.assertEqual(sorted(rows), ["zz-gone-0.9.0-20261121-111111", "zz-old-1.0.0-20261120-101010"], "both old copies listed, nothing else")
        self.assertEqual(rows["zz-old-1.0.0-20261120-101010"]["label"], "version 1.0.0, replaced 2026-11-20 10:10 (kept by an earlier version of Forge)")
        self.assertEqual((steps["restored"]["result"]["mod"], steps["restored"]["left"]), ("zz-old", False))
        self.assertIn("zz-old", steps["restored"]["installed"])
        self.assertEqual((steps["deleted"]["result"]["mod"], steps["deleted"]["left"]), ("zz-gone", False))
        for name in ("not-a-mod", "..", "../outside-keep", "outside-keep", "zz-link-1.0.0-20261122-121212"):
            self.assertEqual(steps["refuse " + name]["result"], "refused", name)
        self.assertEqual((steps["kept"]["outside"], steps["kept"]["not_a_mod"]), (True, True))


class BorrowAndKeywordTogether(unittest.TestCase):
    """Forge 1.0.6: a card that borrows rules and gets a keyword such as Ignores Guards in the same step gets the keyword's
    sentence in its text (new cards, Edit, and Edit's "Use the template's rules as they are")."""
    TRAINER = KeywordChanges.TRAINER
    ON = KeywordChanges.ON

    @needs_game
    def test_new_card_borrowing_rules_with_a_keyword(self):
        with TempMod(copy=False) as mid:
            mods.new_card(GAME, mid, "Both", "Fiery Imp", rules_from="Fifth Legion Trainer", keywords={"Ignores Guards": True})
            self.assertEqual(KeywordChanges._card(mid, "Both")["Description"], self.ON + self.TRAINER)

    @needs_game
    def test_edit_borrowing_rules_with_a_keyword(self):
        from tesl_suite import edits
        kws = KeywordChanges._edit_screen_keywords("Ignores Guards")
        with TempMod(copy=False) as mid:
            slug = mods.new_card(GAME, mid, "Later", "Fiery Imp")["card"]["slug"]
            edits.edit(GAME, mid, "card", slug, {"rules_from": "Fifth Legion Trainer", "keywords": kws})
            c = KeywordChanges._card(mid, "Later")
            self.assertEqual(c["Description"], self.ON + self.TRAINER)
            self.assertEqual(c["_mod"]["rules_from"], "Fifth Legion Trainer")
            trainer = mods.new_card(GAME, mid, "Own", "Fifth Legion Trainer")["card"]
            edits.edit(GAME, mid, "card", trainer["slug"], {"rules_from": str(trainer["template"] if "template" in trainer else
                                                                              KeywordChanges._card(mid, "Own")["_mod"]["template"]), "keywords": kws})
            self.assertEqual(KeywordChanges._card(mid, "Own")["Description"], self.ON + self.TRAINER, "the template's rules as they are")
            edits.edit(GAME, mid, "card", slug, {"rules_from": "Fifth Legion Trainer", "keywords": kws, "text": "My own words."})
            self.assertEqual(KeywordChanges._card(mid, "Later")["Description"], "My own words.", "written text always wins")


class BorrowedExtraAttack(unittest.TestCase):
    """FRG-28 (Nexus report on Forge 1.0.6): Tenmar Swiftclaw's "May attack an extra time each turn" is a card attribute
    (NumAttacksPerTurn 2), not a rule graph; a card that borrows Swiftclaw's effect got its Pilfer +1/+1 but not the extra
    attack. It is listed and borrowed like an ability, comes with "rules from", and goes when the rules are replaced."""
    DONOR = "Tenmar Swiftclaw"

    @staticmethod
    def _attacks(mid, name):
        c = KeywordChanges._card(mid, name)
        return {a["Name"]: a["Value"] for a in c["EntityAttributes"]}.get("NumAttacksPerTurn")

    @needs_game
    def test_extra_attack_is_listed_and_borrowed(self):
        from tesl_suite import edits, rules
        ids = [a["id"] for a in rules.abilities_of(mods.find_card(GAME, self.DONOR))]
        self.assertIn("attr:NumAttacksPerTurn", ids)
        everything = [{"card": self.DONOR, "ability": i} for i in ids]       # the app's "add all abilities of a card"
        with TempMod(copy=False) as mid:
            mods.new_card(GAME, mid, "Borrower", "Fiery Imp", abilities=everything)
            self.assertEqual(self._attacks(mid, "Borrower"), 2)
            mods.new_card(GAME, mid, "Three", "Fiery Imp", abilities=[{"card": self.DONOR, "ability": "attr:NumAttacksPerTurn",
                                                                      "params": {"Value": 3}}])
            self.assertEqual(self._attacks(mid, "Three"), 3)
            mods.new_card(GAME, mid, "Ruled", "Fiery Imp", rules_from=self.DONOR)
            self.assertEqual(self._attacks(mid, "Ruled"), 2, "rules from Swiftclaw")
            slug = mods.new_card(GAME, mid, "Later", "Fiery Imp")["card"]["slug"]
            edits.edit(GAME, mid, "card", slug, {"abilities": everything})
            self.assertEqual(self._attacks(mid, "Later"), 2, "Edit, borrowing")
            edits.edit(GAME, mid, "card", slug, {"abilities": [{"card": self.DONOR, "ability": "triggered:0"}]})
            self.assertEqual(self._attacks(mid, "Later"), 1, "replaced rules drop the extra attack")
            edits.edit(GAME, mid, "card", slug, {"rules_from": self.DONOR})
            self.assertEqual(self._attacks(mid, "Later"), 2, "Edit, rules from Swiftclaw")
            edits.edit(GAME, mid, "card", slug, {"rules_from": "Fiery Imp"})
            self.assertEqual(self._attacks(mid, "Later"), 1, "Edit, back to the template's rules")
            mods.new_card(GAME, mid, "Action", "Firebolt", rules_from="Fiery Imp")
            self.assertIsNone(self._attacks(mid, "Action"), "an action borrowing a creature's rules gets no attack count")
            self.assertNotIn("attr:NumAttacksPerTurn", [a["id"] for a in rules.abilities_of(mods.find_card(GAME, "Fiery Imp"))])


class BorrowedRuleFlags(unittest.TestCase):
    """FRG-34 (Nexus report on Forge 1.0.7): Serpentine Stalker's "May move to attack creatures in the other lane" is a card
    attribute (MoveToAttackOtherLane), not a rule graph; a card borrowing its abilities got the lane move but could not
    target the other lane. "Rules from" now carries every rule flag of the source; a single borrowed ability carries one only
    when the pairing below ties it to that ability."""
    # attribute, the ability shape it belongs to, an original card that has both (and the flag's value there)
    PAIRING = [("MoveToAttackOtherLane", "triggered WhenCardPreparesAttack with a ChangeLane action", "Serpentine Stalker", True),
               ("ExaltCost", "triggered PrepareExalt / PrepareExaltWithRing / Exalt", "Clockwork City Pilgrim", 3)]
    # flags no ability can carry alone (left to "rules from"), with a card that has the flag and a borrowable ability
    NOT_PAIRED = [("CanAttackFriendlies", "Cicero the Betrayer"), ("SlayOnBothTurns", "Brotherhood Executioner")]

    @staticmethod
    def _attr(mid, name, attr):
        c = KeywordChanges._card(mid, name)
        return {a["Name"]: a["Value"] for a in c["EntityAttributes"]}.get(attr)

    def test_the_pairing_table_is_the_code(self):
        from tesl_suite import rules
        self.assertEqual([(a, c) for a, _, c, _ in rules.RULE_FLAG_PAIRS], [(a, c) for a, _, c, _ in self.PAIRING])
        self.assertTrue(set(a for a, _, _, _ in self.PAIRING) <= set(rules.RULE_FLAGS))

    @needs_game
    def test_each_paired_flag_comes_with_its_ability_only(self):
        from tesl_suite import rules
        for attr, _, donor_name, value in self.PAIRING:
            donor = mods.find_card(GAME, donor_name)
            self.assertEqual({a["Name"]: a["Value"] for a in donor["EntityAttributes"]}.get(attr), value, donor_name)
            ids = [a["id"] for a in rules.abilities_of(donor) if a["kind"] == "triggered"]
            needs = [i for i in ids if rules.paired_flags(donor, rules._ability(donor, i)[1])]
            others = [i for i in ids if i not in needs]
            self.assertTrue(needs, donor_name)
            with TempMod(copy=False) as mid:
                mods.new_card(GAME, mid, "With", "Fiery Imp", abilities=[{"card": donor_name, "ability": i} for i in needs])
                self.assertEqual(self._attr(mid, "With", attr), value, f"{donor_name} {needs}")
                if others:
                    mods.new_card(GAME, mid, "Without", "Fiery Imp", abilities=[{"card": donor_name, "ability": i} for i in others])
                    self.assertIn(self._attr(mid, "Without", attr), (None, rules.RULE_FLAGS[attr]), f"{donor_name} {others}")

    @needs_game
    def test_serpentine_stalker_as_reported(self):
        # the report's case: both of Stalker's abilities, or its rules; then back to the template's rules
        from tesl_suite import edits
        with TempMod(copy=False) as mid:
            mods.new_card(GAME, mid, "Both", "Fiery Imp", abilities=[{"card": "Serpentine Stalker", "ability": "triggered:0"},
                                                                     {"card": "Serpentine Stalker", "ability": "triggered:1"}])
            self.assertIs(self._attr(mid, "Both", "MoveToAttackOtherLane"), True)
            slug = mods.new_card(GAME, mid, "Ruled", "Fiery Imp", rules_from="Serpentine Stalker")["card"]["slug"]
            self.assertIs(self._attr(mid, "Ruled", "MoveToAttackOtherLane"), True)
            edits.edit(GAME, mid, "card", slug, {"rules_from": "Fiery Imp"})
            self.assertIs(self._attr(mid, "Ruled", "MoveToAttackOtherLane"), False, "the flag goes with the old rules")

    @needs_game
    def test_a_resave_never_takes_a_flag_away(self):
        # head, 2026-12-08: carrying a flag in is fine; one goes only when the creator changes the "rules from" source in
        # that edit AND the old source had it. A flag set by hand (such as ImmuneToCover or an ExaltCost) stays.
        import json
        from tesl_suite import edits, rules
        with TempMod(copy=False) as mid:
            out = mods.new_card(GAME, mid, "Own", "Fiery Imp", rules_from="Serpentine Stalker")
            self.assertIn("Rule added: MoveToAttackOtherLane (it comes with Serpentine Stalker's rules)", out["card"]["notes"])
            slug, path = out["card"]["slug"], Path(out["card"]["file"])
            c = json.loads(path.read_text(encoding="utf-8"))
            rules._set_attr(c, "ImmuneToCover", True)          # set by hand
            rules._set_attr(c, "ExaltCost", 4)
            path.write_text(json.dumps(c), encoding="utf-8")
            for change in ({"name": "Own"}, {"rules_from": "Serpentine Stalker"}):   # re-saves: nothing / the same source
                res = edits.edit(GAME, mid, "card", slug, change)
                for attr, value in (("ImmuneToCover", True), ("ExaltCost", 4), ("MoveToAttackOtherLane", True)):
                    self.assertEqual(self._attr(mid, "Own", attr), value, f"{change}: {attr}")
                self.assertFalse([n for n in res["card"]["notes"] if n.startswith("Rule")], change)
            res = edits.edit(GAME, mid, "card", slug, {"rules_from": "Fiery Imp"})   # the source changes
            self.assertIs(self._attr(mid, "Own", "MoveToAttackOtherLane"), False, "it came with Serpentine Stalker's rules")
            self.assertIs(self._attr(mid, "Own", "ImmuneToCover"), True, "the card's own flag stays")
            self.assertEqual(self._attr(mid, "Own", "ExaltCost"), 4, "the card's own flag stays")
            self.assertIn("Rule removed: MoveToAttackOtherLane (it came with Serpentine Stalker's rules, which this card "
                          "no longer takes)", res["card"]["notes"])
            # a borrowed ability that needs a flag says so
            res = edits.edit(GAME, mid, "card", slug, {"abilities": [{"card": "Serpentine Stalker", "ability": "triggered:0"},
                                                                     {"card": "Serpentine Stalker", "ability": "triggered:1"}]})
            self.assertIn("Rule added: MoveToAttackOtherLane (Serpentine Stalker's ability needs it)", res["card"]["notes"])
            # the old source can't be found: nothing is taken away
            c = json.loads(path.read_text(encoding="utf-8"))
            c["_mod"]["rules_from"] = "No Such Card Anywhere"
            path.write_text(json.dumps(c), encoding="utf-8")
            res = edits.edit(GAME, mid, "card", slug, {"rules_from": "Fiery Imp"})
            self.assertIs(self._attr(mid, "Own", "MoveToAttackOtherLane"), True, "unknown old source: the flag stays")
            self.assertFalse([n for n in res["card"]["notes"] if n.startswith("Rule removed")])

    @needs_game
    def test_rules_from_carries_every_flag_and_single_abilities_do_not(self):
        from tesl_suite import rules
        originals = [c for s in __import__("tesl_suite.cards", fromlist=["load_sets"]).load_sets(GAME) for c in s.get("Cards") or [] if c]
        with TempMod(copy=False) as mid:
            for attr, default in rules.RULE_FLAGS.items():
                donor = next(c for c in originals if c.get("ResourceId")   # Betray, Empower: actions; Mobilize: items; Colossal: a test card
                             and {a["Name"]: a["Value"] for a in c.get("EntityAttributes") or []}.get(attr) not in (None, default))
                name = "R-" + attr
                mods.new_card(GAME, mid, name, "Fiery Imp", rules_from=str(donor["ResourceId"]["Id"]))
                self.assertNotIn(self._attr(mid, name, attr), (None, default), f"rules from {donor['Name']}: {attr}")
            for attr, donor_name in self.NOT_PAIRED:
                donor = mods.find_card(GAME, donor_name)
                ids = [a["id"] for a in rules.abilities_of(donor) if a["kind"] == "triggered"]
                mods.new_card(GAME, mid, "N-" + attr, "Fiery Imp", abilities=[{"card": donor_name, "ability": i} for i in ids])
                self.assertIn(self._attr(mid, "N-" + attr, attr), (None, False), f"{donor_name}: {attr} is left to rules from")


class CardPicksItself(unittest.TestCase):
    """FRG-30 (Nexus comment on Forge 1.0.6): a card parameter can name the card itself ("This card", sent as "self"), also on a
    new card that has no id until it is saved, as Brassilisk summons a Brassilisk. The server puts the card's own id in."""

    @staticmethod
    def _card_param(donor_name, ability="triggered:0"):
        from tesl_suite import rules
        ab = [a for a in rules.abilities_of(mods.find_card(GAME, donor_name)) if a["id"] == ability][0]
        return ".".join(map(str, [p for p in ab["params"] if p["type"] == "card"][0]["path"]))

    @staticmethod
    def _refs(card):
        out = []
        def walk(o):
            if isinstance(o, dict):
                if isinstance(o.get("CardIdReference"), int) and o["CardIdReference"] not in (0, -1):
                    out.append(o["CardIdReference"])
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(card.get("TriggeredEffects"))
        return out

    @needs_game
    def test_new_and_edited_cards_name_themselves(self):
        from tesl_suite import edits
        brass, alikr = self._card_param("Brassilisk"), self._card_param("Alik'r Survivalist")
        with TempMod(copy=False) as mid:
            r = mods.new_card(GAME, mid, "Selfie", "Fiery Imp", abilities=[{"card": "Brassilisk", "ability": "triggered:0", "params": {brass: "self"}}])
            c = KeywordChanges._card(mid, "Selfie")
            self.assertEqual(self._refs(c), [r["card"]["id"]], "a new card's ability names the new card")
            self.assertIn("summon a Selfie", c["Description"])
            self.assertEqual(c["_mod"]["abilities"][0]["params"][brass], "self", "kept as 'this card' for later edits")
            self.assertEqual([n for n in r["card"]["notes"] if "update the card text" in n], [],
                             "no 'update the card text' check when the text already names the new card")
            imp = mods.find_card(GAME, "Fiery Imp")["ResourceId"]["Id"]
            other = mods.new_card(GAME, mid, "Odd Golem", "Fiery Imp", abilities=[{"card": "Brassilisk", "ability": "triggered:0", "params": {brass: imp}}])
            self.assertTrue([n for n in other["card"]["notes"] if "card changed to Fiery Imp" in n],
                            "another card in place of the donor's own: the text still needs a check")
            r2 = mods.new_card(GAME, mid, "Quartermaster", "Fiery Imp", abilities=[{"card": "Alik'r Survivalist", "ability": "triggered:0",
                                                                                   "params": {alikr: "self"}}])
            c2 = KeywordChanges._card(mid, "Quartermaster")
            self.assertEqual(self._refs(c2), [r2["card"]["id"]])
            self.assertNotIn("Steel Dagger", c2["Description"], "the text names the card itself, not the donor's card")
            self.assertIn("Quartermaster", c2["Description"])
            slug = mods.new_card(GAME, mid, "Later", "Fiery Imp")["card"]["slug"]
            edits.edit(GAME, mid, "card", slug, {"abilities": [{"card": "Brassilisk", "ability": "triggered:0", "params": {brass: "self"}}]})
            later = KeywordChanges._card(mid, "Later")
            self.assertEqual(self._refs(later), [later["ResourceId"]["Id"]], "Edit")


def api_settings_get() -> dict:
    """GET /api/settings through the app's own handler (what the Settings page reads)."""
    from tesl_suite import api
    server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/api/settings", timeout=30).read())
    finally:
        server.shutdown(); server.server_close()


class GameFolderGiven(unittest.TestCase):
    """FRG-42: a game folder entered as its _Data folder, a folder inside it or its .exe (also under Extra Steam folders)
    is used as its game folder, also from settings saved before; Save says per folder what Forge found; the card data
    message names every game folder. Runs with an empty APPDATA (no TESL: Everlasting development pointer)."""

    def setUp(self):
        from tesl_suite import game as g
        self.g = g
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.saved = settings.path().read_bytes() if settings.path().is_file() else None
        self.addCleanup(self._restore)
        env = mock.patch.dict(os.environ, {"APPDATA": str(self.tmp / "appdata")})
        env.start(); self.addCleanup(env.stop)
        libs = mock.patch.object(g, "_steam_libraries", lambda: [])   # this computer's Steam game plays no part
        libs.start(); self.addCleanup(libs.stop)
        os.environ.pop("TESL_GAME_DIR", None)
        (self.tmp / "appdata").mkdir()
        self.ever = self._game("with", plugin=True)       # a TESL game with TESL: Everlasting
        self.plain = self._game("without", plugin=False)  # a TESL game without it
        (self.tmp / "nothing").mkdir()

    def _restore(self):
        if self.saved is None:
            settings.path().unlink(missing_ok=True)
        else:
            settings.path().write_bytes(self.saved)

    def _game(self, name, plugin):
        root = self.tmp / name / "The Elder Scrolls Legends"
        (root / DATA_FOLDER / "StreamingAssets").mkdir(parents=True)
        (root / START).write_bytes(b"")
        if plugin:
            rules = root / "BepInEx" / "plugins" / "TESLOffline" / "data" / "original-rules" / "card-rule-graphs.jsonl.gz"
            rules.parent.mkdir(parents=True)
            rules.write_bytes(b"")
        return root

    def test_folder_forms_give_the_game_folder(self):
        data = self.ever / DATA_FOLDER
        for given in (self.ever, data, data / "StreamingAssets", self.ever / START, self.ever.parent):
            self.assertEqual(self.g.game_root_of(str(given)), self.ever, given)
        self.assertEqual(self.g.game_root_of(str(self.tmp / "nothing")), self.tmp / "nothing")

    def test_settings_saved_before_the_fix_work(self):
        settings.path().parent.mkdir(parents=True, exist_ok=True)
        d = str(self.ever / DATA_FOLDER)
        settings.path().write_text(json.dumps({"game_dirs": [d], "steam_dirs": [d]}), encoding="utf-8")   # as reported
        found = self.g.find_install()
        self.assertEqual(Path(found.root), self.ever)
        self.assertTrue(self.g.card_data(found).endswith("card-rule-graphs.jsonl.gz"))
        settings.path().write_text(json.dumps({"game_dirs": [], "steam_dirs": [d]}), encoding="utf-8")       # Steam field only
        self.assertEqual(Path(self.g.find_install().root), self.ever)

    def test_save_keeps_the_game_folder_and_says_what_it_found(self):
        from tesl_suite import api
        d = str(self.ever / DATA_FOLDER)
        r = api.save_settings({"game_dirs": [d, str(self.plain), str(self.tmp / "nothing")], "steam_dirs": [d, str(self.tmp / "nothing")]})
        self.assertEqual([Path(x) for x in r["game_dirs"]], [self.ever, self.plain, self.tmp / "nothing"])
        self.assertEqual(r["steam_dirs"], [str(self.tmp / "nothing")])
        kinds = [(f["kind"], f["message"]) for f in r["folders"]]
        self.assertEqual([f["ok"] for f in r["folders"]], [True, False, False, True, False])
        self.assertEqual([k for k, _ in kinds], ["everlasting", "game", "none", "everlasting", "none"])
        self.assertIn("a TESL game with TESL: Everlasting (used as the game folder", kinds[0][1])
        self.assertIn("without TESL: Everlasting", kinds[1][1])
        self.assertIn("no TESL game there", kinds[2][1])
        self.assertIn("not a Steam folder, so Forge uses it as a game folder", kinds[3][1])
        self.assertIn("not a Steam folder (no steamapps\\libraryfolders.vdf)", kinds[4][1])
        steam = self.tmp / "steamlib"
        (steam / "steamapps").mkdir(parents=True)
        self.assertEqual(settings.folder_report({"steam_dirs": [str(steam)]})[0]["kind"], "none", "no vdf: Steam lookup skips it")
        (steam / "steamapps" / "libraryfolders.vdf").write_text("\"libraryfolders\" {}", encoding="utf-8")
        f = settings.folder_report({"steam_dirs": [str(steam)]})[0]
        self.assertEqual((f["kind"], f["ok"]), ("steam", False)); self.assertIn("without The Elder Scrolls Legends", f["message"])
        half = self.tmp / "half" / "The Elder Scrolls Legends"
        (half / DATA_FOLDER).mkdir(parents=True)
        f = settings.folder_report({"game_dirs": [str(half)]})[0]
        self.assertEqual((f["kind"], f["ok"]), ("none", False)); self.assertIn("without its StreamingAssets", f["message"])
        self.assertEqual([f["ok"] for f in api_settings_get()["folders"]], [True, False, False, False])   # 3 game + 1 Steam saved

    def test_card_data_message_names_every_game_folder(self):
        settings.save({"game_dirs": [str(self.plain / DATA_FOLDER), str(self.tmp / "nothing")], "steam_dirs": []})
        other = self._game("other", plugin=False)
        settings.save({"game_dirs": [str(self.plain), str(other)]})
        inst = self.g._install_at(self.plain)
        with self.assertRaises(FileNotFoundError) as e:
            self.g.card_data(inst)
        msg = str(e.exception)
        self.assertIn(str(self.plain), msg); self.assertIn(str(other), msg)
        self.assertIn("Settings > Extra game folders", msg)
        lone = self._game("lone", plugin=False)   # named with --game, not in the lookup: only that folder
        with self.assertRaises(FileNotFoundError) as e:
            self.g.card_data(self.g.find_install(str(lone)))
        self.assertIn(str(lone), str(e.exception)); self.assertNotIn(str(other), str(e.exception))


class TextNamesItself(unittest.TestCase):
    """FRG-41: text kept from the template (or from "rules from") names the new card where it named that card;
    older cards are reported by check and fixed when saved."""

    @needs_game
    def test_new_cards_name_themselves(self):
        with TempMod(copy=False) as mid:
            mods.new_card(GAME, mid, "Twin Hunter", "Fiery Imp")
            t = KeywordChanges._card(mid, "Twin Hunter")["Description"]
            self.assertIn("When Twin Hunter attacks", t); self.assertNotIn("Fiery Imp", t)
            mods.new_card(GAME, mid, "Borrowed Heat", "Renowned Legate", rules_from="Fiery Imp")
            self.assertIn("When Borrowed Heat attacks", KeywordChanges._card(mid, "Borrowed Heat")["Description"])
            self.assertEqual(mods.validate(GAME, mid)["errors"], [])
            self.assertFalse([w for w in mods.validate(GAME, mid)["warnings"] if "still names" in w])

    @needs_game
    def test_rules_that_use_the_card_itself_keep_its_name(self):
        o = mods._original_cards(GAME)
        src = next(c for c in o.values() if c.get("Production") and c.get("Definition") == "Creature" and c.get("Name")
                   and c["Name"] in (c.get("Description") or "") and mods._rules_name_card(c, c))
        with TempMod(copy=False) as mid:
            out = mods.new_card(GAME, mid, "Some Copy", str(src["ResourceId"]["Id"]))
            self.assertEqual(KeywordChanges._card(mid, "Some Copy")["Description"], src["Description"])
            self.assertTrue(any("rules use" in n for n in out["card"]["notes"]), out["card"]["notes"])

    @needs_game
    def test_older_cards_reported_then_fixed_by_a_save(self):
        from tesl_suite import edits
        with TempMod(copy=False) as mid:
            mods.new_card(GAME, mid, "Old Hunter", "Fiery Imp")
            path = mods.mod_dir(mid) / "cards" / "old-hunter.json"
            c = json.loads(path.read_text(encoding="utf-8"))
            c["Description"] = mods.find_card(GAME, "Fiery Imp")["Description"]     # as Forge before 1.0.9 kept it
            path.write_text(json.dumps(c), encoding="utf-8")
            self.assertTrue([w for w in mods.validate(GAME, mid)["warnings"] if "still names Fiery Imp" in w])
            r = edits.edit(GAME, mid, "card", "old-hunter", {"cost": 2})
            self.assertTrue(any("now names Old Hunter" in n for n in r["card"]["notes"]), r)
            self.assertIn("When Old Hunter attacks", KeywordChanges._card(mid, "Old Hunter")["Description"])
            self.assertFalse([w for w in mods.validate(GAME, mid)["warnings"] if "still names" in w])
            edits.edit(GAME, mid, "card", "old-hunter", {"name": "New Hunter"})
            self.assertIn("When New Hunter attacks", KeywordChanges._card(mid, "New Hunter")["Description"])
            edits.edit(GAME, mid, "card", "old-hunter", {"text": "Fiery Imp is my friend."})
            edits.edit(GAME, mid, "card", "old-hunter", {"cost": 3})
            self.assertEqual(KeywordChanges._card(mid, "New Hunter")["Description"], "Fiery Imp is my friend.", "own words are kept")


class AttributesAndTypes(unittest.TestCase):
    """FRG-39: a new or edited card's own attributes and creature types, within the game's own lists and limits."""

    @needs_game
    def test_new_card_with_own_attributes_and_types(self):
        with TempMod(copy=False) as mid:
            out = mods.new_card(GAME, mid, "Night Hunter", "Fiery Imp", attributes=["willpower", "Strength"], types="Dark Elf, vampire")
            c = KeywordChanges._card(mid, "Night Hunter")
            self.assertEqual(c["Subtypes"][:6], ["Strength", "Willpower", "Dark_Elf", "Vampire", "MonsterHunterTarget", "Undead"])
            template = [s for s in mods.find_card(GAME, "Fiery Imp")["Subtypes"] if s in mods.CREATURE_TYPES + mods.ATTRIBUTES]
            self.assertFalse(set(template) - {"Strength"} & set(c["Subtypes"]), "the template's own type and attribute are gone")
            self.assertTrue(any("undead" in n for n in out["card"]["notes"]), out["card"]["notes"])
            self.assertFalse([x for x in mods.deck_rules([(c, 50)]) if "attribute" in x], "two attributes are a normal deck")
            mods.new_card(GAME, mid, "Plain One", "Fiery Imp", attributes="neutral")
            p = KeywordChanges._card(mid, "Plain One")
            self.assertIn("Neutral", p["Subtypes"])
            self.assertFalse([s for s in p["Subtypes"] if s in mods.ATTRIBUTES])
            out = mods.new_card(GAME, mid, "Three Way", "Fiery Imp", attributes="Strength,Agility,Endurance")
            self.assertTrue(any("75-100" in n for n in out["card"]["notes"]))
            three = KeywordChanges._card(mid, "Three Way")
            self.assertTrue(any("75-100" in x for x in mods.deck_rules([(three, 50)])), "deck building counts the chosen attributes")
            plain = mods.new_card(GAME, mid, "Same As Template", "Fiery Imp")
            self.assertEqual(KeywordChanges._card(mid, "Same As Template")["Subtypes"], mods.find_card(GAME, "Fiery Imp")["Subtypes"])

    @needs_game
    def test_refused_choices_write_nothing(self):
        with TempMod(copy=False) as mid:
            for kw, why in (({"attributes": "Strength,Agility,Endurance,Willpower"}, "at most three"),
                            ({"attributes": "Neutral,Strength"}, "not both"),
                            ({"attributes": "Luck"}, "unknown attribute"),
                            ({"types": "Dark Elf,Nord,Orc"}, "at most 2"),
                            ({"types": "Hobbit"}, "unknown creature type")):
                with self.assertRaisesRegex(ValueError, why):
                    mods.new_card(GAME, mid, "Bad Card", "Fiery Imp", **kw)
            with self.assertRaisesRegex(ValueError, "only creatures"):
                mods.new_card(GAME, mid, "Bad Card", "Fireball", types="Nord")
            self.assertEqual(mods.mod_cards(mid), [])

    @needs_game
    def test_edit_changes_them_and_keeps_other_subtypes(self):
        from tesl_suite import edits
        with TempMod(copy=False) as mid:
            mods.new_card(GAME, mid, "Changer", "Fiery Imp", types="Skeleton")
            c = KeywordChanges._card(mid, "Changer")
            self.assertIn("Undead", c["Subtypes"])
            others = [s for s in c["Subtypes"] if s not in mods.CREATURE_TYPES + mods.TYPE_CATEGORIES + mods.ATTRIBUTES + ("Neutral",)]
            r = edits.edit(GAME, mid, "card", "changer", {"attributes": "Agility", "types": "Nord"})
            c = KeywordChanges._card(mid, "Changer")
            self.assertEqual(c["Subtypes"], ["Agility", "Nord"] + others, r)
            edits.edit(GAME, mid, "card", "changer", {"types": "none"})
            self.assertEqual(KeywordChanges._card(mid, "Changer")["Subtypes"], ["Agility"] + others)
            edits.edit(GAME, mid, "card", "changer", {"cost": 4})
            self.assertEqual(KeywordChanges._card(mid, "Changer")["Subtypes"], ["Agility"] + others, "other edits leave them alone")

    def test_command_line_agent_tools_and_builder_offer_them(self):
        from tesl_suite import mcp_server
        props = mcp_server.TOOLS["new_card"][0]["inputSchema"]["properties"] if "inputSchema" in mcp_server.TOOLS["new_card"][0] \
            else json.dumps(mcp_server.TOOLS["new_card"][0])
        self.assertIn("attributes", str(props)); self.assertIn("types", str(props))
        self.assertIn("attributes (one to three", json.dumps(mcp_server.TOOLS["edit_item"][0]))
        cli = (Path(__file__).resolve().parents[1] / "tesl_suite" / "cli.py").read_text(encoding="utf-8")
        self.assertIn('cn.add_argument("--attributes"', cli); self.assertIn('cn.add_argument("--types"', cli)
        js = (Path(__file__).resolve().parents[1] / "tesl_suite" / "web" / "app.js").read_text(encoding="utf-8")
        for s in ("subtypeBody(body)", "showSubtypes(c.subtypes, c.type)", 'body.attributes = on.length ? on : ["Neutral"]'):
            self.assertIn(s, js)
        self.assertEqual(len(mods.CREATURE_TYPES), 69)


class RequirementCounts(unittest.TestCase):
    """FRG-40: a requirement's count is an editable value (Namira's Shrine: "if you played four cards this turn"),
    and the card text follows it, number words included."""

    @needs_game
    def test_namiras_shrine_count_is_offered_and_followed_by_the_text(self):
        from tesl_suite import rules
        donor = mods.find_card(GAME, "Namira's Shrine")
        ab = rules.abilities_of(donor)[0]
        counts = [p for p in ab["params"] if p["label"].startswith("Count needed")]
        self.assertEqual([(p["value"], p["label"]) for p in counts], [(4, "Count needed (at least)")])
        key = ".".join(map(str, counts[0]["path"]))
        with TempMod(copy=False) as mid:
            out = mods.new_card(GAME, mid, "Three Shrine", "Namira's Shrine",
                                abilities=[{"card": "Namira's Shrine", "ability": ab["id"], "params": {key: 3}}])
            c = KeywordChanges._card(mid, "Three Shrine")
            req = c["TriggeredEffects"][0]["TriggerPlayerRequirements"][0]["Conditional"]
            self.assertEqual((req["Count_Is"], req["Value"]), ("GreaterThanOrEqualTo", 3))
            self.assertIn("if you played three cards this turn", c["Description"])
            self.assertFalse([n for n in out["card"]["notes"] if "update the card text" in n], out["card"]["notes"])

    @needs_game
    def test_other_counts_offered_and_ai_weights_not(self):
        from tesl_suite import rules
        labels = lambda name: [(p["label"], p["value"]) for a in rules.abilities_of(mods.find_card(GAME, name)) for p in a["params"]
                               if p["label"].startswith("Count needed")]
        self.assertIn(("Count needed (at least)", 3), labels("Smuggler Underboss"))
        self.assertIn(("Count needed (at least)", 2), labels("Shimmerene Peddler"))
        self.assertEqual(labels("Dawn's Wrath"), [], "the AI's weight blocks are not a rule")
        self.assertEqual(labels("Feasting Vulture"), [], "'more than 0' (any) is not offered, as other zero values")

    def test_number_words_in_the_text(self):
        from tesl_suite import rules
        notes = []
        self.assertEqual(rules._retext("Four cards. Draw 2.", [(4, 5, "Count needed (at least)")], notes, "x"), "Five cards. Draw 2.")
        self.assertEqual(rules._retext("one and one", [(1, 2, "Count needed (at least)")], notes, "x"), "one and one")
        self.assertTrue(notes and "update the card text" in notes[-1])


class BorrowedDynamicText(unittest.TestCase):
    """FRG-38 (Nexus report on Forge 1.0.8): a card with Hannibal Traven's abilities showed no learned actions. The game
    lists them through the card's DynamicTextAssignments (method TravenLinks), which Forge didn't copy with the rules."""

    @staticmethod
    def _methods(mid, name):
        return [a.get("Method") for a in KeywordChanges._card(mid, name).get("DynamicTextAssignments") or []]

    @needs_game
    def test_borrowed_abilities_and_rules_from_bring_their_dynamic_text(self):
        from tesl_suite import edits, rules
        donor = mods.find_card(GAME, "Hannibal Traven")
        with TempMod(copy=False) as mid:
            mods.new_card(GAME, mid, "Learner", "Fiery Imp",
                          abilities=[{"card": "Hannibal Traven", "ability": a["id"]} for a in rules.abilities_of(donor)])
            self.assertIn("TravenLinks", self._methods(mid, "Learner"))
            slug = mods.new_card(GAME, mid, "Ruled", "Fiery Imp", rules_from="Hannibal Traven")["card"]["slug"]
            self.assertIn("TravenLinks", self._methods(mid, "Ruled"))
            edits.edit(GAME, mid, "card", slug, {"rules_from": "Fiery Imp"})   # back to the template's rules
            self.assertNotIn("TravenLinks", self._methods(mid, "Ruled"))


class BorrowedItemAbilities(unittest.TestCase):
    """FRG-33 (Nexus report on Forge 1.0.7): Staff of Sparks' "When the wielder attacks, it deals 1 damage to all enemy
    creatures in this lane" given to a creature did nothing (its aura picks "the card equipped with this item"), and the
    text showed the item's raw stat line. On a creature "the wielder" is now the card itself; what can't be translated is
    refused with a note."""

    @staticmethod
    def _selectors(o, out):
        if isinstance(o, dict):
            if "$type" in o and "CardConditionals+" in str(o["$type"]):
                out.append(o["$type"].split("+")[-1] + ":" + str(o.get("Item") or o.get("Role") or ""))
            for v in o.values():
                BorrowedItemAbilities._selectors(v, out)
        elif isinstance(o, list):
            for v in o:
                BorrowedItemAbilities._selectors(v, out)
        return out

    def test_item_text_for_a_card(self):
        from tesl_suite import rules
        for text, want in (
                ("[+[var:103490,3]/+[var:103500,0]]<br>When the wielder attacks, it deals 1 damage to all enemy creatures in this lane.",
                 "When Sparky attacks, it deals 1 damage to all enemy creatures in this lane."),
                ("+[var:103490,1]/+[var:103500,2]<br><b>Summon:</b> The wielder deals 1 damage.", "<b>Summon:</b> Sparky deals 1 damage."),
                ("[if:103490>0, +[var:103490,0]/+[var:103500,0]<br>]<b>Summon:</b> Double the wielder's power.",
                 "<b>Summon:</b> Double Sparky's power."),
                ("[+[var:103490,3]/+[var:103500,3]]", "")):
            got = rules.item_text_for_card(text, "Sparky")
            self.assertEqual(got, want)
            self.assertNotIn("[var:", got)

    @needs_game
    def test_staff_of_sparks_on_a_creature(self):
        from tesl_suite import rules
        with TempMod(copy=False) as mid:
            out = mods.new_card(GAME, mid, "Sparky", "Fiery Imp", abilities=[{"card": "Staff of Sparks", "ability": "aura:0"}])
            c = KeywordChanges._card(mid, "Sparky")
            sel = self._selectors(c["Auras"], [])
            self.assertNotIn("IsEquippedWith:Self", sel)
            self.assertIn("CardRoleType:Self", sel)
            self.assertEqual(c["Description"], "When Sparky attacks, it deals 1 damage to all enemy creatures in this lane.")
            self.assertTrue(any("+3/+0 is the item's own stats" in n for n in out["card"]["notes"]), out["card"]["notes"])
            # rules from the staff: the same translation
            mods.new_card(GAME, mid, "Ruled", "Fiery Imp", rules_from="Staff of Sparks")
            r = KeywordChanges._card(mid, "Ruled")
            self.assertNotIn("IsEquippedWith:Self", self._selectors(r["Auras"], []))
            self.assertNotIn("[var:", r["Description"])
            # an item keeps the item's own rules as they are
            mods.new_card(GAME, mid, "Rod", "Staff of Sparks", abilities=[{"card": "Staff of Sparks", "ability": "aura:0"}])
            self.assertIn("IsEquippedWith:Self", self._selectors(KeywordChanges._card(mid, "Rod")["Auras"], []))

    @needs_game
    def test_what_cannot_be_translated_is_refused(self):
        from tesl_suite import rules
        donor = mods.find_card(GAME, "Covenant Masterpiece")       # When equipped: an item's own trigger
        equipped = [a["id"] for a in rules.abilities_of(donor) if a.get("trigger") == "WhenCardIsEquipped"]
        self.assertTrue(equipped)
        with TempMod(copy=False) as mid:
            with self.assertRaisesRegex(ValueError, "give it to an item instead"):
                mods.new_card(GAME, mid, "Nope", "Fiery Imp", abilities=[{"card": "Covenant Masterpiece", "ability": equipped[0]}])
            with self.assertRaisesRegex(ValueError, "give it to an item instead"):   # names the card the item is equipped to
                mods.new_card(GAME, mid, "Nope2", "Fiery Imp", abilities=[{"card": "Fork of Horripilation", "ability": "aura:0"}])
            with self.assertRaisesRegex(ValueError, "can't go on a creature"):
                mods.new_card(GAME, mid, "Nope3", "Fiery Imp", rules_from="Covenant Masterpiece")
            self.assertEqual(list((mods.mod_dir(mid) / "cards").glob("nope*.json")) if (mods.mod_dir(mid) / "cards").is_dir() else [], [])


class StoryBackground(unittest.TestCase):
    """FRG-16: a story's own picture behind its episode screen, cropped to 16:9 and saved at 1920 x 1080."""
    STORY = "greenwood-saga"

    def _picture(self, folder, name, w, h):
        from PIL import Image
        im = Image.new("RGB", (w, h), (200, 30, 30))                                    # red edges
        cx, cy = w // 2, h // 2
        im.paste((30, 30, 200), (cx - w // 8, cy - h // 8, cx + w // 8, cy + h // 8))   # blue middle
        f = Path(folder) / name
        im.save(f)
        return str(f)

    @needs_sample
    def test_set_crop_validate_remove_and_undo(self):
        from PIL import Image
        from tesl_suite import stories
        with TempMod(copy=True) as mid, tempfile.TemporaryDirectory() as tmp:
            d = stories.story_dir(mid, self.STORY)
            before = (d / "story.json").read_bytes()
            self.assertNotIn("background", stories.read_story(mid, self.STORY))
            self.assertIsNone(stories.background_info(mid, self.STORY)["background"])

            r = stories.set_background(mid, self.STORY, self._picture(tmp, "wide.png", 1920, 1080))
            self.assertEqual((r["background"], r["width"], r["height"], r["warnings"]), ("background.png", 1920, 1080, []))
            self.assertEqual(stories.read_story(mid, self.STORY)["background"], "background.png")
            self.assertNotIn("background.png", stories.files(mid, self.STORY)["images"], "not offered as an ordinary story image")
            self.assertEqual(stories.check_story(mid, stories.read_story(mid, self.STORY), d), [])

            r = stories.set_background(mid, self.STORY, self._picture(tmp, "square.jpg", 1200, 1200))
            self.assertEqual((r["width"], r["height"]), (1920, 1080))
            self.assertEqual(r["cut"], {"left": 0, "top": 262, "width": 1200, "height": 675})
            self.assertEqual(len(r["warnings"]), 2, r["warnings"])
            self.assertIn("top and bottom", r["warnings"][0])
            with Image.open(d / "background.png") as im:
                near = lambda got, want: all(abs(g - w) <= 8 for g, w in zip(got, want))   # a JPG source: colours within a few steps
                self.assertTrue(near(im.getpixel((960, 540)), (30, 30, 200)), "centre kept")
                self.assertTrue(near(im.getpixel((5, 540)), (200, 30, 30)), "edges are the picture's sides")

            r = stories.set_background(mid, self.STORY, self._picture(tmp, "pano.png", 3000, 1000))
            self.assertEqual(r["cut"]["top"], 0)
            self.assertIn("left and right", r["warnings"][0])

            for bad, why in ((self._picture(tmp, "tiny.png", 600, 300), "at least 640 x 360"), (str(Path(tmp) / "none.png"), "not found")):
                with self.assertRaisesRegex(ValueError, why):
                    stories.set_background(mid, self.STORY, bad)
            junk = Path(tmp) / "junk.png"; junk.write_bytes(b"not a picture")
            with self.assertRaisesRegex(ValueError, "readable picture"):
                stories.set_background(mid, self.STORY, str(junk))
            gif = Path(tmp) / "x.gif"; gif.write_bytes(b"GIF89a")
            with self.assertRaisesRegex(ValueError, "PNG or JPG"):
                stories.set_background(mid, self.STORY, str(gif))
            self.assertEqual(stories.read_story(mid, self.STORY)["background"], "background.png", "a refused picture changes nothing")

            data = stories.read_story(mid, self.STORY)
            for value, msg in (("asset:Some/Picture", "must be a PNG file"), ("../escape.png", "must be a PNG file"), ("other.png", "not in the story folder")):
                self.assertTrue(any(msg in e for e in stories.check_story(mid, dict(data, background=value), d)), value)
            with self.assertRaisesRegex(ValueError, "background"):
                stories.save_story(mid, dict(data, background="asset:Some/Picture"))

            # An ordinary image named "background" never replaces the episode picture.
            self.assertEqual(stories.add_file(mid, self.STORY, self._picture(tmp, "background.png", 64, 64))["file"], "background-image.png")

            with fsutil.operation("remove background"):
                r = stories.remove_background(mid, self.STORY)
            self.assertIsNone(r["background"])
            self.assertFalse((d / "background.png").exists())
            self.assertEqual(stories.check_story(mid, stories.read_story(mid, self.STORY), d), [])
            fsutil.undo(mid)
            self.assertEqual(stories.background_info(mid, self.STORY)["width"], 1920, "undo brings the picture back")
            self.assertEqual(stories.read_story(mid, self.STORY)["background"], "background.png")
            stories.remove_background(mid, self.STORY)
            self.assertNotIn("background", stories.read_story(mid, self.STORY))
            self.assertEqual(json.loads((d / "story.json").read_bytes()), json.loads(before), "removing leaves the story as it was")

    @needs_sample
    def test_place_screen_or_panel(self):
        """Where the picture goes: the whole screen (default, nothing written) or behind the story's panel."""
        from tesl_suite import stories
        with TempMod(copy=True) as mid, tempfile.TemporaryDirectory() as tmp:
            d = stories.story_dir(mid, self.STORY)
            stories.set_background(mid, self.STORY, self._picture(tmp, "wide.png", 1920, 1080))
            with_picture = json.loads((d / "story.json").read_bytes())
            self.assertEqual(stories.background_info(mid, self.STORY)["place"], "screen")
            self.assertNotIn("background_place", stories.read_story(mid, self.STORY), "the default is not written")

            r = stories.set_background_place(mid, self.STORY, "panel")
            self.assertEqual((r["place"], r["background"]), ("panel", "background.png"))
            self.assertEqual(stories.read_story(mid, self.STORY)["background_place"], "panel")
            self.assertEqual(stories.check_story(mid, stories.read_story(mid, self.STORY), d), [])

            r = stories.set_background_place(mid, self.STORY, "screen")
            self.assertEqual(r["place"], "screen")
            self.assertEqual(json.loads((d / "story.json").read_bytes()), with_picture, "back to the default leaves the story as before")

            with self.assertRaisesRegex(ValueError, "screen, panel"):
                stories.set_background_place(mid, self.STORY, "sideways")
            data = stories.read_story(mid, self.STORY)
            self.assertTrue(any("background_place" in e for e in stories.check_story(mid, dict(data, background_place="sideways"), d)))

            stories.set_background_place(mid, self.STORY, "panel")
            stories.remove_background(mid, self.STORY)
            self.assertNotIn("background_place", stories.read_story(mid, self.STORY), "removing the picture removes its place")

    @needs_sample
    def test_command_line_and_agent_tool(self):
        from tesl_suite import mcp_server, stories
        with TempMod(copy=True) as mid, tempfile.TemporaryDirectory() as tmp:
            pic = self._picture(tmp, "wide.jpg", 2560, 1440)
            out = subprocess.run([sys.executable, "-X", "utf8", "-m", "tesl_suite.cli", "story", "background", "--mod", mid, "--story", self.STORY, "--image", pic],
                                 cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("background background.png (1920 x 1080), fills the whole screen", out.stdout)
            out = subprocess.run([sys.executable, "-X", "utf8", "-m", "tesl_suite.cli", "story", "background", "--mod", mid, "--story", self.STORY, "--place", "panel"],
                                 cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("behind the story's panel", out.stdout)
            self.assertEqual(stories.read_story(mid, self.STORY)["background_place"], "panel")
            call = lambda args: mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "story_background", "arguments": args}})["result"]
            r = call({"mod": mid, "story": self.STORY})
            self.assertEqual(json.loads(r["content"][0]["text"])["background"], "background.png")
            r = call({"mod": mid, "story": self.STORY, "place": "screen"})
            self.assertEqual(json.loads(r["content"][0]["text"])["place"], "screen")
            self.assertNotIn("background_place", stories.read_story(mid, self.STORY))
            self.assertTrue(call({"mod": mid, "story": self.STORY, "place": "sideways"}).get("isError"))
            r = call({"mod": mid, "story": self.STORY, "remove": True})
            self.assertNotIn("isError", r)
            self.assertNotIn("background", stories.read_story(mid, self.STORY))
            r = call({"mod": mid, "story": self.STORY, "image": str(Path(tmp) / "missing.png")})
            self.assertTrue(r.get("isError"))

    def test_app_has_the_field(self):
        js = (Path(__file__).resolve().parents[1] / "tesl_suite" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function backgroundInput()", js)
        self.assertIn("/background`, { method: \"POST\"", js)
        self.assertIn("aspect-ratio:16/9", js)
        self.assertIn("Behind the story's panel", js)
        self.assertIn("body: { place: place.value }", js)


class RunsOnPython310(unittest.TestCase):
    """The zip says Python 3.10 or newer: no call that only exists from Python 3.12 (Path.is_junction, os.path.isjunction)."""

    def test_no_junction_calls_from_python_312(self):
        root = Path(__file__).resolve().parents[1] / "tesl_suite"
        found = [f"{p.relative_to(root)}:{n}" for p in root.rglob("*.py") for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
                 if re.search(r"\bis_?junction\s*\(", line)]
        self.assertEqual(found, [], "use fsutil.is_link instead (works on Python 3.10)")

    def test_is_link_sees_junctions_and_plain_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, link, plain = Path(tmp) / "target", Path(tmp) / "link", Path(tmp) / "plain"
            target.mkdir(); plain.mkdir()
            link_folder(target, link)
            self.assertEqual((fsutil.is_link(link), fsutil.is_link(plain), fsutil.is_link(Path(tmp) / "missing")), (True, False, False))


class PremiumLooks(unittest.TestCase):
    """FRG-17: a mod card's premium look (preset, mask, strengths) as TESL: Everlasting reads it."""

    def test_effect_groups(self):
        from tesl_suite import premium
        self.assertEqual(premium.group_of("whisps", "clouds_2_Clouds_2", "Fire_Diffuse_0000"), "Fire and embers",
                         "a fire warp beats wisps and clouds")
        self.assertEqual(premium.group_of("", "leaves", "darkCloudsHeight"), "Leaves", "a leaves overlay beats a cloud warp")
        self.assertEqual(premium.group_of("SnowFlakes", "clouds_2_Clouds_2", "darkCloudsHeight"), "Snow and frost")
        self.assertEqual(premium.group_of("", "", ""), "Other movement")
        self.assertEqual(premium.material_path("ContentPack000/Cards/Visuals/Aela_The_Huntress/Aela_The_Huntress"),
                         "contentpack000/cards/visuals/aela_the_huntress/premium/aela_the_huntress_premium")

    def test_only_names_that_load_are_offered(self):
        from tesl_suite import premium
        row = {"material": "cp/cards/visuals/b/premium/b_premium", "group": "Water", "_PanSpeed": "0.1,0,0,0.2",
               "_DistortionFocus": "1,1,1.1,0", "_HSVStrength": "0,0,0,2", "_AddOverlayStrength": "0.5"}
        sets = [{"Cards": [
            {"Name": "Twin", "ResourceId": {"Id": 1, "UniqueName": "twin_a"}, "Image": "CP/Cards/Visuals/a/a"},   # no material
            {"Name": "Twin", "ResourceId": {"Id": 2, "UniqueName": "twin_b"}, "Image": "CP/Cards/Visuals/b/b"},   # has one, but second
            {"Name": "Brook", "ResourceId": {"Id": 3, "UniqueName": "brook"}, "Image": "CP/Cards/Visuals/b/b"},
            {"Name": "Modded", "ResourceId": {"Id": 4, "UniqueName": "m"}, "Image": "Mods/x/b"}]}]
        first, offered = premium._resolver(sets, {row["material"]: row})
        self.assertEqual(sorted(offered), ["brook"], "the engine takes the first card of a name only; mod art never")
        self.assertEqual(first["twin"]["ResourceId"]["Id"], 1)
        self.assertEqual(offered["brook"]["base"]["_PanSpeed"], [0.1, 0.0, 0.0, 0.2])

    def test_strengths_scale_the_presets_own_values(self):
        from tesl_suite import premium
        e = {"base": {"_PanSpeed": [-0.1, 0.0, 0.2, 0.12], "_DistortionFocus": [1.13, 0.8, 1.02, 0.0],
                      "_HSVStrength": [0.0, 0.2, 2.0, 4.0], "_AddOverlayStrength": 0.46}}
        v = premium.values_for(e, {"speed": 0.5, "ripple": 1.5, "glow": 0.25, "light": 2})
        self.assertEqual(v["_PanSpeed"], [-0.05, 0.0, 0.1, 0.06])
        self.assertEqual(v["_DistortionFocus"], [1.13, 0.8, 1.03, 0.0], "ripple scales the distance from 1 (1 = no warp)")
        with self.assertRaises(ValueError):
            premium.values_for(e, {"ripple": 3})          # tore the art apart in the game (survey B1)
        self.assertEqual(v["_HSVStrength"], [0.0, 0.2, 2.0, 1.0], "glow scales only the strength (w)")
        self.assertEqual(v["_AddOverlayStrength"], 0.92)
        self.assertEqual(premium.values_for(e, {"speed": 1}), {}, "x1 writes nothing")
        with self.assertRaises(ValueError):
            premium.values_for(e, {"speed": 9})
        with self.assertRaises(ValueError):
            premium.values_for(e, {"_PanSpeed": 2})

    @needs_game
    def test_offered_presets_resolve_like_the_engine(self):
        from tesl_suite import premium
        p = premium.presets(GAME)
        names = [e["name"] for g in p["groups"] for e in g["presets"]]
        self.assertGreater(len(names), 1000)
        self.assertIn(premium.DEFAULT_PRESET, names)
        self.assertEqual(premium.resolve(GAME, premium.DEFAULT_PRESET)["material"],
                         "contentpack007/cards/visuals/tesl_008_zavi/premium/tesl_008_zavi_premium", "the default is Cartel Arcanist")
        self.assertEqual([g["group"] for g in p["groups"]], [g for g in premium.GROUP_ORDER if g in {x["group"] for x in p["groups"]}])
        for n in names[::50]:
            self.assertIsNotNone(premium.resolve(GAME, n), n)
        self.assertIsNotNone(premium.resolve(GAME, "ayrenn"), "names match without regard to case")
        self.assertIsNone(premium.resolve(GAME, "Queen Ayrenn"), "a material folder name is not a card name (run 1 of FRG-17)")
        self.assertEqual([c["key"] for c in p["controls"]], ["speed", "ripple", "glow", "light"])
        self.assertEqual([c["channel"] for c in p["channels"]], ["R", "G", "B", "A"])

    @needs_game
    @needs_sample
    def test_set_preset_strengths_off_default_and_undo(self):
        from tesl_suite import premium
        with TempMod() as mid:
            f = mods.mod_dir(mid) / "cards" / "jarl-s-housecarl.json"
            before = f.read_bytes()
            with fsutil.operation("premium"):
                r = premium.set_premium(GAME, mid, "jarl-s-housecarl", "altmer dragonknight", {"speed": 0.5})
            c = json.loads(f.read_text(encoding="utf-8"))
            base = premium.resolve(GAME, "Altmer Dragonknight")["base"]["_PanSpeed"]
            self.assertEqual(c["premium"]["preset"], "Altmer Dragonknight", "the name is stored as the card spells it")
            self.assertEqual(c["premium"]["values"]["_PanSpeed"], [round(x * 0.5, 4) for x in base])
            self.assertEqual(c["_mod"]["premium"]["strengths"], {"speed": 0.5})
            self.assertTrue(r["preset_loads"] and r["windows"]["hand"][0] < r["windows"]["hand"][2])
            with fsutil.operation("premium"):
                premium.set_premium(GAME, mid, "jarl-s-housecarl", "Ayrenn")
            c = json.loads(f.read_text(encoding="utf-8"))
            ay = premium.resolve(GAME, "Ayrenn")["base"]["_PanSpeed"]
            self.assertEqual(c["premium"]["values"]["_PanSpeed"], [round(x * 0.5, 4) for x in ay], "a new preset keeps the strengths")
            with self.assertRaises(ValueError):
                premium.set_premium(GAME, mid, "jarl-s-housecarl", "Queen Ayrenn")
            with fsutil.operation("premium"):
                premium.set_premium(GAME, mid, "jarl-s-housecarl", off=True)
            self.assertTrue(json.loads(f.read_text(encoding="utf-8"))["premium"]["off"])
            with fsutil.operation("premium"):
                premium.set_premium(GAME, mid, "jarl-s-housecarl", default=True)
            c = json.loads(f.read_text(encoding="utf-8"))
            self.assertNotIn("premium", c)
            self.assertNotIn("premium", c.get("_mod") or {})
            for _ in range(4):
                fsutil.undo(mid)
            self.assertEqual(f.read_bytes(), before, "every change is one undo step")

    @needs_game
    @needs_sample
    def test_mask_import_guide_template_and_check(self):
        from PIL import Image
        from tesl_suite import premium
        with TempMod() as mid, tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / "outside.png"           # red painted only in the top-left corner, outside the window
            img = Image.new("RGB", (600, 400), (0, 0, 0))
            img.paste((255, 0, 0), (100, 0, 160, 40))
            img.save(outside)
            r = premium.import_mask(GAME, mid, "jarl-s-housecarl", str(outside))
            mask = mods.mod_dir(mid) / "art" / "jarl-s-housecarl-premium-mask.png"
            self.assertEqual(r["mask"], "art/jarl-s-housecarl-premium-mask.png")
            m = Image.open(mask)
            self.assertEqual((m.mode, m.size), ("RGBA", (512, 512)))
            self.assertEqual(m.getchannel("A").getextrema(), (0, 0), "no alpha in the file = no light and sparkles")
            self.assertTrue(any("no alpha" in n for n in r["notes"]))
            self.assertTrue(any("outside" in n for n in r["notes"]), "red painted outside the window is reported")
            self.assertEqual(m.getchannel("R").getextrema()[1], 255, "red stays where alpha is 0 (channels are resized one by one)")
            parts = [Image.open(premium.mask_part(GAME, mid, "jarl-s-housecarl", x)) for x in ("rgb", "a")]
            self.assertEqual([x.mode for x in parts], ["RGB", "RGB"])
            self.assertEqual((parts[0].getchannel("R").getextrema()[1], parts[1].getextrema()[0][1]), (255, 0))
            g = premium.guide(GAME, mid, "jarl-s-housecarl", "R", out=Path(tmp) / "guide.png")
            t = premium.template(GAME, mid, "jarl-s-housecarl", out=Path(tmp) / "template.png")
            self.assertEqual((Image.open(g).size, Image.open(t).size), ((512, 512), (1024, 1024)))
            self.assertTrue(mods.validate(GAME, mid)["valid"])
            premium.remove_mask(GAME, mid, "jarl-s-housecarl")
            self.assertFalse(mask.exists(), "the old mask goes to the trash")
            f = mods.mod_dir(mid) / "cards" / "jarl-s-housecarl.json"
            c = json.loads(f.read_text(encoding="utf-8"))
            c["premium"] = {"preset": "Queen Ayrenn", "mask": "art/missing.png", "values": {"_PanSpeed": [1, 2], "speed": 1}}
            f.write_text(json.dumps(c), encoding="utf-8")
            v = mods.validate(GAME, mid)
            text = " ".join(v["errors"] + v["warnings"])
            self.assertFalse(v["valid"])
            for part in ('"Queen Ayrenn"', "art/missing.png not found", "_PanSpeed must be a number or 4 numbers", "speed is not a shader value"):
                self.assertIn(part, text)

    @needs_game
    @needs_sample
    def test_own_moving_textures(self):
        """FRG-17 make their own: a creator's own pictures for the four moving slots, checked as the engine checks them."""
        from PIL import Image
        from tesl_suite import premium
        with TempMod() as mid, tempfile.TemporaryDirectory() as tmp:
            card = "jarl-s-housecarl"
            f = mods.mod_dir(mid) / "cards" / f"{card}.json"
            def pic(name, size, mode="RGBA", alpha=True):
                img = Image.new(mode, size, (200, 220, 255, 0) if mode == "RGBA" else (200, 220, 255))
                if alpha and mode == "RGBA":
                    img.putalpha(Image.linear_gradient("L").resize(size))
                path = Path(tmp) / name
                img.save(path)
                return str(path)
            before = f.read_bytes()
            for name, size, mode, slot, words in (("wide.png", (60, 40), "RGBA", "light", "must be square"),
                                                  ("odd.png", (96, 96), "RGB", "pan", "power of two"),
                                                  ("opaque.png", (64, 64), "RGB", "overlay", "no transparency")):
                with self.assertRaises(ValueError) as e:
                    premium.import_texture(GAME, mid, card, slot, pic(name, size, mode))
                self.assertIn(words, str(e.exception))
            with self.assertRaises(ValueError):
                premium.import_texture(GAME, mid, card, "sparkles", pic("ok.png", (64, 64)))
            self.assertEqual(f.read_bytes(), before, "a refused picture changes nothing")
            r = premium.import_texture(GAME, mid, card, "overlay", pic("mist.png", (64, 64)))
            r = premium.import_texture(GAME, mid, card, "light", pic("glow.png", (128, 128), "RGB"))
            block = json.loads(f.read_text(encoding="utf-8"))["premium"]
            self.assertEqual(block["textures"], {"overlay": f"art/{card}-premium-overlay.png", "light": f"art/{card}-premium-light.png"})
            self.assertEqual(Image.open(mods.mod_dir(mid) / block["textures"]["overlay"]).mode, "RGBA")
            self.assertTrue(r["textures"]["overlay"]["url"] and r["textures"]["light"]["url"] and not r["textures"]["pan"]["file"])
            self.assertEqual(r["textures"]["pan"]["preset_texture"], "ElectricBlue", "the default preset's own colour pan")
            r = premium.set_tiling(GAME, mid, card, "overlay", [2, 1])
            self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["premium"]["textures"]["tiling"], {"overlay": [2.0, 1.0]})
            with self.assertRaises(ValueError):
                premium.set_tiling(GAME, mid, card, "overlay", [0, 1])
            self.assertTrue(mods.validate(GAME, mid)["valid"])
            ps = premium.preset_slots(GAME, "Cartel Arcanist")
            self.assertEqual((ps["overlay"]["texture"], ps["overlay"]["size"], ps["overlay"]["tiling"]), ("clouds_2_Clouds_2", [512, 512], [0.4, 1.5, 0.0, 0.0]))
            self.assertEqual((ps["light"]["texture"], ps["pan"]["texture"], ps["ripple"]["texture"]), ("ElectricWhite", "ElectricBlue", "darkCloudsHeight"))
            self.assertEqual(Image.open(ps["ripple"]["file"]).size, (512, 512))
            self.assertEqual(premium.preset_slots(GAME, "Cartel Arcanist")["overlay"]["file"], ps["overlay"]["file"], "read once, then cached")
            self.assertEqual(Image.open(premium.tile_check(GAME, mid, card, "overlay", out=Path(tmp) / "t1.png")).size, (512, 512))
            self.assertEqual(Image.open(premium.tile_check(GAME, mid, card, "ripple", out=Path(tmp) / "t2.png")).size, (512, 512), "the preset's when there is no own picture")
            r = premium.remove_texture(GAME, mid, card, "overlay")
            self.assertFalse((mods.mod_dir(mid) / f"art/{card}-premium-overlay.png").exists(), "the old picture goes to the trash")
            self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["premium"]["textures"], {"light": f"art/{card}-premium-light.png", "tiling": {"overlay": [2.0, 1.0]}})
            c = json.loads(f.read_text(encoding="utf-8"))
            (mods.mod_dir(mid) / "art" / "wide.png").write_bytes(Path(pic("wide2.png", (60, 40))).read_bytes())
            c["premium"]["textures"] = {"light": "art/missing.png", "pan": "art/wide.png", "sparkle": "x.png", "tiling": {"pan": [1]}}
            f.write_text(json.dumps(c), encoding="utf-8")
            v = mods.validate(GAME, mid)
            text = " ".join(v["warnings"])
            for part in ("light picture art/missing.png not found", "pan picture art/wide.png: The picture is 60 x 40", "sparkle is not overlay", "tiling for pan"):
                self.assertIn(part, text)
            cat = premium.presets(GAME)
            self.assertEqual([s["key"] for s in cat["texture_slots"]], ["overlay", "light", "pan", "ripple"])
            self.assertIn("data picture", next(s for s in cat["texture_slots"] if s["key"] == "ripple")["says"])
            self.assertTrue(any("frame-by-frame" in t for t in cat["cannot"]))

    @needs_game
    @needs_sample
    def test_api_endpoints(self):
        from tesl_suite import api as api_mod
        server = ThreadingHTTPServer(("127.0.0.1", 0), api_mod.Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def call(path, method="GET", body=None):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                         data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Content-Type": "application/json"} if body is not None else {})
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    data = r.read()
                    return r.status, (json.loads(data or b"{}") if r.headers.get_content_type() == "application/json" else data)
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read() or b"{}")
        try:
            with TempMod() as mid:
                s, p = call("/api/premium/presets?q=fire")
                self.assertEqual(s, 200)
                self.assertTrue(p["groups"] and all("fire" in g["group"].lower() or any("fire" in e["name"].lower() for e in g["presets"]) for g in p["groups"]))
                s, r = call(f"/api/mods/{mid}/premium/jarl-s-housecarl", "POST", {"preset": "Flame Atronach", "strengths": {"glow": 0.5}})
                self.assertEqual((s, r["preset"], r["strengths"]), (200, "Flame Atronach", {"glow": 0.5}))
                s, r = call(f"/api/mods/{mid}/premium/jarl-s-housecarl", "POST", {"preset": "Not A Card"})
                self.assertNotEqual(s, 200)
                s, png = call(f"/api/mods/{mid}/premium/jarl-s-housecarl/guide.png?channel=all")
                self.assertEqual((s, png[:4]), (200, b"\x89PNG"))
                s, r = call(f"/api/mods/{mid}/premium/jarl-s-housecarl")
                self.assertEqual((s, r["preset"], r["default_mask"]), (200, "Flame Atronach", True))
                with tempfile.TemporaryDirectory() as tmp:
                    from PIL import Image
                    opaque, ok = Path(tmp) / "opaque.png", Path(tmp) / "ok.png"
                    Image.new("RGB", (64, 64), (9, 9, 9)).save(opaque)
                    Image.new("RGBA", (64, 64), (9, 9, 9, 100)).save(ok)
                    s, r = call(f"/api/mods/{mid}/premium/jarl-s-housecarl/texture/overlay", "POST", {"file": str(opaque)})
                    self.assertNotEqual(s, 200)
                    self.assertIn("no transparency", json.dumps(r))
                    s, r = call(f"/api/mods/{mid}/premium/jarl-s-housecarl/texture/overlay", "POST", {"file": str(ok)})
                    self.assertEqual((s, r["textures"]["overlay"]["file"]), (200, "art/jarl-s-housecarl-premium-overlay.png"))
                    s, r = call(f"/api/mods/{mid}/premium/jarl-s-housecarl/tiling/overlay", "POST", {"tiling": [3, 2]})
                    self.assertEqual((s, r["textures"]["overlay"]["tiling"]), (200, [3.0, 2.0]))
                    for part in ("texture/overlay/tile.png", "texture/light/preset.png"):
                        s, png = call(f"/api/mods/{mid}/premium/jarl-s-housecarl/{part}")
                        self.assertEqual((s, png[:4]), (200, b"\x89PNG"), part)
                    s, r = call(f"/api/mods/{mid}/premium/jarl-s-housecarl/preset-slots")
                    from tesl_suite import premium as pr
                    self.assertEqual((s, r["light"]["texture"]), (200, pr.resolve(GAME, "Flame Atronach")["textures"]["_AddOverlay"]))
                    s, r = call(f"/api/mods/{mid}/premium/jarl-s-housecarl/texture/overlay", "DELETE")
                    self.assertEqual((s, r["textures"]["overlay"]["file"]), (200, None))
        finally:
            server.shutdown(); server.server_close()

    @needs_game
    @needs_sample
    def test_command_line_and_agent_tools(self):
        from PIL import Image
        from tesl_suite import mcp_server
        root = Path(__file__).resolve().parents[1]
        with TempMod() as mid, tempfile.TemporaryDirectory() as tmp:
            run = lambda *a: subprocess.run([sys.executable, "-X", "utf8", "-m", "tesl_suite.cli", *a], cwd=root, capture_output=True, text=True)
            out = run("card", "premium-presets", "--q", "leaves")
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("Leaves (", out.stdout)
            opaque = Path(tmp) / "opaque.png"
            Image.new("RGBA", (512, 512), (255, 0, 0, 255)).save(opaque)
            out = run("card", "premium", "--mod", mid, "--card", "jarl-s-housecarl", "--preset", "Greybeard Mentor", "--mask", str(opaque),
                      "--strength", "speed=0.5", "--guide", str(Path(tmp) / "g.png"))
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("preset Greybeard Mentor, own mask art/jarl-s-housecarl-premium-mask.png, strengths speed x0.5", out.stdout)
            self.assertIn("Alpha is full everywhere", out.stdout)
            self.assertTrue((Path(tmp) / "g.png").is_file())
            out = run("card", "premium", "--mod", mid, "--card", "jarl-s-housecarl", "--preset", "Queen Ayrenn")
            self.assertNotEqual(out.returncode, 0)
            call = lambda args, name="card_premium": mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                                        "params": {"name": name, "arguments": args}})["result"]
            r = call({"q": "water"}, "premium_presets")
            self.assertTrue(json.loads(r["content"][0]["text"])["groups"])
            r = json.loads(call({"mod": mid, "card": "jarl-s-housecarl", "strengths": {"glow": 0.5}, "no_mask": True})["content"][0]["text"])
            self.assertEqual((r["preset"], r["strengths"], r["default_mask"]), ("Greybeard Mentor", {"speed": 0.5, "glow": 0.5}, True))
            r = json.loads(call({"mod": mid, "card": "jarl-s-housecarl", "off": True})["content"][0]["text"])
            self.assertTrue(r["off"])
            self.assertTrue(call({"mod": mid, "card": "jarl-s-housecarl", "strengths": {"ripple": 3}}).get("isError"))
            r = json.loads(call({"mod": mid, "card": "jarl-s-housecarl", "default": True})["content"][0]["text"])
            self.assertEqual((r["preset"], r["off"], r["strengths"]), ("Cartel Arcanist", False, {}))
            light = Path(tmp) / "light.png"
            Image.new("RGB", (32, 32), (250, 240, 200)).save(light)
            out = run("card", "premium", "--mod", mid, "--card", "jarl-s-housecarl", "--texture", f"light={light}", "--tiling", "light=2,2",
                      "--preset-picture", "overlay", str(Path(tmp) / "start.png"), "--tile-check", "light", str(Path(tmp) / "tile.png"))
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("light: own picture art/jarl-s-housecarl-premium-light.png, tiling 2, 2", out.stdout)
            self.assertTrue((Path(tmp) / "start.png").is_file() and (Path(tmp) / "tile.png").is_file())
            out = run("card", "premium", "--mod", mid, "--card", "jarl-s-housecarl", "--texture", f"overlay={light}")
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("no transparency", out.stdout + out.stderr)
            r = json.loads(call({"mod": mid, "card": "jarl-s-housecarl", "textures": {"light": ""}, "tiling": {"light": None},
                                 "preset_pictures": str(Path(tmp) / "starts")})["content"][0]["text"])
            self.assertEqual((r["textures"]["light"]["file"], r["textures"]["light"]["tiling"]), (None, None))
            self.assertEqual(set(r["preset_pictures"]), {"overlay", "light", "pan", "ripple"})


class CommandLineHelp(unittest.TestCase):
    """Every command and subcommand prints its --help cleanly (a bare % in a help text once printed argparse's internals)."""

    def test_help_for_every_subcommand(self):
        import argparse, contextlib, io
        from tesl_suite import cli

        def walk(parser, path):
            yield path
            for a in parser._actions:
                if isinstance(a, argparse._SubParsersAction):
                    for name, sp in a.choices.items():
                        yield from walk(sp, path + [name])

        paths = list(walk(cli.build_parser(), []))
        self.assertGreater(len(paths), 50)
        for path in paths:
            out = io.StringIO()
            with self.subTest(command=" ".join(["tesl"] + path)), contextlib.redirect_stdout(out):
                with self.assertRaises(SystemExit) as done:
                    cli.build_parser().parse_args(path + ["--help"])
                self.assertEqual(done.exception.code, 0)
                text = out.getvalue()
                self.assertIn("usage: tesl", text)
                self.assertNotIn("option_strings", text)


class PathSafety(unittest.TestCase):
    """A mod never reaches outside its own folder: a package's entries, a folder's links, and the file paths in its JSON
    (absolute, a drive, "..") are refused at install, in the check and at export, and are never read, moved or written."""

    def _zip(self, tmp: Path, name: str, entry: str | None = None, mod_json: dict | None = None, link: bool = False) -> str:
        z = tmp / (name + ".zip")
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("zz-path/mod.json", json.dumps(mod_json or {"id": "zz-path", "name": "Path", "version": "1.0.0"}))
            if entry is not None:
                info = zipfile.ZipInfo(entry)
                if link:
                    info.create_system = 3
                    info.external_attr = 0o120777 << 16
                f.writestr(info, "../../zz-sentinel.png" if link else b"\x89PNG zz-sentinel")
        return str(z)

    def tearDown(self):
        shutil.rmtree(mods.mod_dir("zz-path"), ignore_errors=True)

    def test_inside_and_leaves(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "mod"; (root / "art").mkdir(parents=True); (Path(tmp) / "mod-other").mkdir()
            self.assertEqual(fsutil.inside(root, "art/a.png"), root / "art/a.png")
            for bad in ("../a.png", "art/../../a.png", "..\\a.png", "/a.png", "C:/a.png", "C:a.png", "//server/share/a.png",
                        "../mod-other/a.png", "art/a.png:stream", "", None, 5):
                self.assertIsNone(fsutil.inside(root, bad), bad)
            self.assertTrue(fsutil.leaves("../x.png") and fsutil.leaves("D:\\x.png") and not fsutil.leaves("art/x.png"))

    def test_install_refuses_hostile_package_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for name, entry, link, says in (("dotdot", "zz-path/../../zz-sentinel.png", False, "path leaves the mod folder"),
                                            ("backslash", "zz-path\\..\\..\\zz-sentinel.png", False, "path leaves the mod folder"),
                                            ("absolute", "/zz-sentinel.png", False, "path leaves the mod folder"),
                                            ("drive", "C:/zz-sentinel.png", False, "path leaves the mod folder"),
                                            ("drive-relative", "C:zz-sentinel.png", False, "path leaves the mod folder"),
                                            ("unc", "//localhost/c$/zz-sentinel.png", False, "path leaves the mod folder"),
                                            ("link", "zz-path/art/zz-sentinel.png", True, "is a link; links are not allowed")):
                with self.assertRaises(ValueError, msg=name) as e:
                    packages.install(self._zip(tmp, name, entry, link=link))
                self.assertIn(says, str(e.exception), name)
                self.assertFalse(mods.mod_dir("zz-path").exists(), name)
            self.assertEqual([p for p in tmp.parent.glob("zz-sentinel*")] + [p for p in workspace().parent.rglob("zz-sentinel*")], [])

    def test_install_refuses_a_mod_naming_files_outside(self):
        with tempfile.TemporaryDirectory() as tmp:
            meta = {"id": "zz-path", "name": "Path", "version": "1.0.0", "preview": "../../outside.png"}
            with self.assertRaises(ValueError) as e:
                packages.install(self._zip(Path(tmp), "preview", mod_json=meta))
            self.assertIn("points outside the mod's folder", str(e.exception))
            self.assertFalse(mods.mod_dir("zz-path").exists())

    def test_text_and_web_addresses_are_not_paths(self):
        # other creators' mods must not stop installing for a sentence or a link that only ends like a file name
        for text in ("https://example.com/mods/preview.png", "Full notes at https://example.com/readme.txt",
                     "Note: see readme.txt", "A: see cover.png", "And then... the end. See notes.md", "Old path was ../art.png",
                     "art/a.png", "sounds/x.ogg"):
            self.assertFalse(fsutil.names_outside(text), text)
        for path in ("../a.png", "art/../../a.png", "..\\a.png", "/a.png", "C:/a.png", "C:\\x\\a.png", "C:a.png",
                     "//server/share/a.png", "\\\\server\\share\\a.png", "My Art/../../a.png"):
            self.assertTrue(fsutil.names_outside(path), path)
        with tempfile.TemporaryDirectory() as tmp:
            meta = {"id": "zz-path", "name": "Path", "version": "1.0.0", "homepage": "https://example.com/preview.png",
                    "description": "Note: see readme.txt"}
            packages.install(self._zip(Path(tmp), "text", mod_json=meta))
            self.assertTrue(mods.mod_dir("zz-path").is_dir())
            self.assertEqual(fsutil.outside_paths(mods.mod_dir("zz-path")), [])

    def test_install_refuses_a_folder_with_a_junction(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, outside = Path(tmp) / "zz-path", Path(tmp) / "outside"
            (src / "art").mkdir(parents=True); outside.mkdir()
            (outside / "secret.png").write_bytes(b"\x89PNG secret")
            (src / "mod.json").write_text(json.dumps({"id": "zz-path", "name": "Path", "version": "1.0.0"}), encoding="utf-8")
            link_folder(outside, src / "art" / "linked")
            with self.assertRaises(ValueError) as e:
                packages.install(str(src))
            self.assertIn("is a link to another place", str(e.exception))
            self.assertFalse(mods.mod_dir("zz-path").exists())
            (os.rmdir if sys.platform == "win32" else os.unlink)(src / "art" / "linked")   # the junction only, never what it points to

    def test_check_export_and_edits_keep_to_the_mod(self):
        from tesl_suite import edits, premium
        with tempfile.TemporaryDirectory() as tmp, TempMod(copy=False) as mid:
            outside = Path(tmp) / "secret.png"
            from PIL import Image
            Image.new("RGBA", (64, 64), (1, 2, 3, 100)).save(outside)
            before = outside.read_bytes()
            root = mods.mod_dir(mid)
            meta = json.loads((root / "mod.json").read_text(encoding="utf-8")); meta["preview"] = os.path.relpath(outside, root).replace("\\", "/")
            (root / "mod.json").write_text(json.dumps(meta), encoding="utf-8")
            (root / "cardbacks").mkdir(exist_ok=True)
            (root / "cardbacks" / "cardbacks.json").write_text(json.dumps({"cardbacks": [{"slug": "zz-back", "name": "Back", "image": str(outside),
                                                                                          "store": "../" + "../" * 6 + "x.png"}]}), encoding="utf-8")
            problems = fsutil.outside_paths(root)
            self.assertEqual(len(problems), 3, problems)
            self.assertTrue(all("points outside the mod's folder" in p for p in problems))
            with self.assertRaises(ValueError) as e:
                packages.export_mod(mid, str(Path(tmp) / "out.zip"))
            self.assertIn("so it was not exported", str(e.exception))
            self.assertFalse((Path(tmp) / "out.zip").exists())
            edits.edit_cardback(mid, "zz-back", image=str(outside))   # repair: the new picture goes inside the mod
            entry = json.loads((root / "cardbacks" / "cardbacks.json").read_text(encoding="utf-8"))["cardbacks"][0]
            self.assertEqual((entry["image"], entry["store"]), ("zz-back.png", "zz-back-store.png"))
            self.assertTrue((root / "cardbacks" / "zz-back.png").is_file() and (root / "cardbacks" / "zz-back-store.png").is_file())
            with fsutil.operation("test"):
                self.assertIsNone(fsutil.trash(outside, mid))   # a mod's remove leaves an outside file alone and says so
                self.assertEqual(len(fsutil.notes()), 1)
                self.assertIn("is outside the mod's folder, so only the mod's entry was removed", fsutil.notes()[0])
            with self.assertRaisesRegex(ValueError, "outside Forge's folder; nothing was moved"):
                fsutil.trash(outside)   # without a mod, a path outside Forge is still refused
            self.assertIsNone(premium._own(mid, str(outside)))
            self.assertEqual(outside.read_bytes(), before, "an outside file was changed")

    def test_a_mod_naming_outside_files_can_be_repaired_in_the_app(self):
        # a mod made with 1.0.7 that names files elsewhere on the PC: every remove takes out the entry and leaves the file;
        # a new track file or card back picture goes inside the mod and the entry points at it; nothing outside changes
        from tesl_suite import edits, avatars, boards, cardbacks, music, opponents, replace, packs, removal
        with tempfile.TemporaryDirectory() as tmp, TempMod() as mid:
            root, out = mods.mod_dir(mid), Path(tmp)
            files = {}

            def point(rel, *keys):
                p = root / rel
                d = json.loads(p.read_text(encoding="utf-8-sig")); o = d
                for k in keys[:-1]:
                    o = o[k]
                f = out / f"secret-{len(files):02d}{Path(o[keys[-1]]).suffix or '.png'}"
                src = (p.parent / o[keys[-1]])
                f.write_bytes((src.read_bytes() if src.is_file() else b"") + b"secret")
                files[f.name] = f.read_bytes()
                o[keys[-1]] = str(f)
                p.write_text(json.dumps(d, indent=1), encoding="utf-8")

            J = lambda rel: json.loads((root / rel).read_text(encoding="utf-8"))
            point("music/music.json", "tracks", 0, "file")
            point("cardbacks/cardbacks.json", "cardbacks", 0, "image"); point("cardbacks/cardbacks.json", "cardbacks", 0, "store")
            point("cardbacks/cardbacks.json", "cardbacks", -1, "image")
            point("avatars/avatars.json", "avatars", 1, "image")
            point("avatars/avatars.json", "avatars", 0, "extra_emotes", 0, "audio")
            point("avatars/avatars.json", "avatars", 0, "emotes", "Hello", "audio")
            point("boards/boards.json", "boards", 0, "image")
            point("opponents/opponents.json", "opponents", 0, "portrait")
            point("replace/replace.json", "images", 0, "file")
            point("packs/packs.json", "packs", 0, "art")
            track, back, last_back = J("music/music.json")["tracks"][0]["slug"], J("cardbacks/cardbacks.json")["cardbacks"][0]["slug"], J("cardbacks/cardbacks.json")["cardbacks"][-1]["slug"]
            av = J("avatars/avatars.json")["avatars"]
            ogg = Path(shutil.copyfile(next(p for p in (root / "music").glob("*.ogg")), out.parent / "zz-new-track.ogg"))
            # repair: a new file for the track and a new picture for the card back, inside the mod
            edits.edit_track(mid, track, file=str(ogg))
            ogg.unlink()
            self.assertEqual(J("music/music.json")["tracks"][0]["file"], f"{track}.ogg")
            self.assertTrue((root / "music" / f"{track}.ogg").is_file())
            edits.edit_cardback(mid, back, image=str(root / "avatars" / av[0]["image"]))
            self.assertEqual(J("cardbacks/cardbacks.json")["cardbacks"][0]["image"], f"{back}.png")
            # every remove that named an outside file: the entry goes, the file stays, one plain line says so
            removes = [
                ("extra emote", lambda: avatars.remove_extra_emote(mid, av[0]["extra_emotes"][0]["slug"], av[0]["slug"]),
                 lambda: J("avatars/avatars.json")["avatars"][0].get("extra_emotes", [])),
                ("emote line", lambda: removal.clear_emote(mid, av[0]["slug"], "Hello"), lambda: J("avatars/avatars.json")["avatars"][0].get("emotes", {}).get("Hello")),
                ("avatar", lambda: avatars.remove(mid, av[1]["slug"]), lambda: [a for a in J("avatars/avatars.json")["avatars"] if a["slug"] == av[1]["slug"]]),
                ("board", lambda: boards.remove(mid, J("boards/boards.json")["boards"][0]["slug"]), None),
                ("card back", lambda: cardbacks.remove(mid, last_back), lambda: [c for c in J("cardbacks/cardbacks.json")["cardbacks"] if c["slug"] == last_back]),
                ("AI opponent", lambda: opponents.remove(mid, J("opponents/opponents.json")["opponents"][0]["slug"]), None),
                ("image replacement", lambda: replace.remove(mid, J("replace/replace.json")["images"][0]["asset"]), None),
                ("pack", lambda: packs.remove(mid, J("packs/packs.json")["packs"][0]["slug"]), None),
            ]
            for label, fn, left in removes:
                with fsutil.operation(label):
                    fn()
                    said = fsutil.notes()
                # (an AI opponent's portrait with a drive, like "avatar:" keys, was never treated as a file: no line needed)
                self.assertTrue((said or label == "AI opponent") and all("only the mod's entry was removed" in s for s in said), (label, said))
                if left is not None:
                    self.assertFalse(left(), label)
            self.assertEqual({p.name: p.read_bytes() for p in out.iterdir()}, files, "an outside file was moved or changed")
            self.assertEqual([x for x in fsutil.outside_paths(root) if "secret-" in x], [])

    def test_board_model_zip_entry_outside_is_refused(self):
        from tesl_suite import board_edit
        with tempfile.TemporaryDirectory() as tmp, TempMod(copy=False) as mid:
            z = Path(tmp) / "model.zip"
            with zipfile.ZipFile(z, "w") as f:
                f.writestr("model.obj", "o x\n")
                f.writestr("../../zz-sentinel.mtl", "newmtl x\n")
            with self.assertRaises(ValueError) as e:
                board_edit.import_model(mid, {"slug": "zz-board"}, str(z))
            self.assertIn("leaves its folder", str(e.exception))

    def test_a_remove_in_one_mod_never_moves_another_mods_file(self):
        with TempMod(copy=False) as mid, TempMod(copy=False) as other:
            theirs = mods.mod_dir(other) / "keep.png"
            theirs.write_bytes(b"\x89PNG theirs")
            self.assertIsNone(fsutil.trash(mods.mod_dir(mid) / ".." / other / "keep.png", mid))
            self.assertTrue(theirs.is_file())
            fsutil.trash(theirs, other)   # its own mod's remove still works
            self.assertFalse(theirs.exists())


class Forge1010(unittest.TestCase):
    """Forge 1.0.10 (Nexus reports on Forge 1.0.8/1.0.9 and the 1.0.9 installed check):
    FRG-47 a card made before 1.0.9 with Hannibal Traven's abilities gets its learned-action text without re-adding them;
    FRG-43 College of Winterhold's counter starts at 1 on a card that borrows it; FRG-44 a borrowed activated ability can
    be used (uses per turn); FRG-46 abilities of one card share its sentence once."""

    @staticmethod
    def _file(mid, name):
        return next(p for p in (mods.mod_dir(mid) / "cards").glob("*.json") if json.loads(p.read_text(encoding="utf-8"))["Name"] == name)

    @staticmethod
    def _attrs(card):
        return {a.get("Name"): a.get("Value") for a in card.get("EntityAttributes") or []}

    def _strip(self, mid, name, *fields):
        p = self._file(mid, name)
        c = json.loads(p.read_text(encoding="utf-8"))
        for f in fields:
            c.pop(f, None)
        p.write_text(json.dumps(c, indent=1, ensure_ascii=False), encoding="utf-8")
        return c

    @needs_game
    def test_older_traven_card_gets_learned_action_text_on_open_and_on_save(self):
        from tesl_suite import api, edits, rules
        donor = mods.find_card(GAME, "Hannibal Traven")
        with TempMod(copy=False) as mid:
            slug = mods.new_card(GAME, mid, "Old Learner", "Fiery Imp",
                                 abilities=[{"card": "Hannibal Traven", "ability": a["id"]} for a in rules.abilities_of(donor)])["card"]["slug"]
            made = self._strip(mid, "Old Learner", "DynamicTextAssignments")   # as Forge 1.0.8 saved it
            self.assertTrue(any(w.startswith("old-learner:") and "Forge 1.0.9" in w for w in mods.validate(GAME, mid)["warnings"]))
            undo_before = fsutil.history(mid)["undo"]
            api.mod_detail(mid)                       # opening the mod in Forge repairs it
            fixed = KeywordChanges._card(mid, "Old Learner")
            self.assertIn("TravenLinks", [a.get("Method") for a in fixed.get("DynamicTextAssignments") or []])
            for f in [*mods.RULE_FIELDS, "Description", "EntityAttributes", "_mod"]:
                if f != "DynamicTextAssignments":
                    self.assertEqual(fixed.get(f), made.get(f), f)   # rules and text unchanged
            self.assertEqual(fsutil.history(mid)["undo"], undo_before)   # no undo step (an undo would only bring it back)
            p = self._file(mid, "Old Learner")
            stamp = p.stat().st_mtime_ns
            api.mod_detail(mid)
            self.assertEqual(p.stat().st_mtime_ns, stamp)                # nothing more to add: not written again
            self.assertFalse(any(w.startswith("old-learner:") and "Forge 1.0.9" in w for w in mods.validate(GAME, mid)["warnings"]))
            self._strip(mid, "Old Learner", "DynamicTextAssignments")
            res = edits.edit_card(GAME, mid, slug, cost=3)            # a plain save (no rules sent) repairs it too
            self.assertIn("TravenLinks", [a.get("Method") for a in KeywordChanges._card(mid, "Old Learner").get("DynamicTextAssignments") or []])
            self.assertTrue(any("Hannibal Traven" in n for n in res["card"]["notes"]))

    @needs_game
    def test_borrowed_counters_start_at_their_value(self):
        from tesl_suite import edits
        with TempMod(copy=False) as mid:
            mods.new_card(GAME, mid, "Archive", "Divine Fervor", abilities=[{"card": "College of Winterhold", "ability": "activated:0"}])
            c = KeywordChanges._card(mid, "Archive")
            self.assertIn({"Key": "CollegeOfWinterHoldCounter", "Value": 1}, c.get("DefaultRareAttributes") or [])
            mods.new_card(GAME, mid, "Archive Two", "Divine Fervor", rules_from="College of Winterhold")
            self.assertIn({"Key": "CollegeOfWinterHoldCounter", "Value": 1}, KeywordChanges._card(mid, "Archive Two").get("DefaultRareAttributes") or [])
            mods.new_card(GAME, mid, "Blade", "Divine Fervor", abilities=[{"card": "Goldbrand", "ability": "activated:0"}])
            self.assertIn({"Key": "GoldbrandDamage", "Value": 2}, KeywordChanges._card(mid, "Blade").get("DefaultRareAttributes") or [])
            mods.new_card(GAME, mid, "Plain", "Divine Fervor", abilities=[{"card": "Dark Rift", "ability": "activated:0"}])
            self.assertFalse(KeywordChanges._card(mid, "Plain").get("DefaultRareAttributes"))   # nothing to count: nothing added
            self._strip(mid, "Archive", "DefaultRareAttributes")            # as Forge 1.0.8/1.0.9 saved it
            self.assertTrue(any(w.startswith("archive:") and "counter" in w for w in mods.validate(GAME, mid)["warnings"]))
            edits.edit_card(GAME, mid, "Archive", cost=4)                 # a plain save adds it
            self.assertIn({"Key": "CollegeOfWinterHoldCounter", "Value": 1}, KeywordChanges._card(mid, "Archive").get("DefaultRareAttributes") or [])

    @needs_game
    def test_borrowed_activated_ability_gets_uses(self):
        with TempMod(copy=False) as mid:
            r = mods.new_card(GAME, mid, "Rift Shrine", "Divine Fervor", abilities=[{"card": "Dark Rift", "ability": a}
                                                                                       for a in ("triggered:0", "triggered:1", "activated:0")])
            a = self._attrs(KeywordChanges._card(mid, "Rift Shrine"))
            self.assertEqual((a.get("AbilityUsesPerTurn"), a.get("TotalUsesAllowed")), (1, 5))   # as Dark Rift: it can be used
            self.assertTrue(any(n.startswith("uses: 1 per turn, 5 in all") for n in r["card"]["notes"]))
            r = mods.new_card(GAME, mid, "Rift Imp", "Fiery Imp", abilities=[{"card": "Dark Rift", "ability": "activated:0"}])
            a = self._attrs(KeywordChanges._card(mid, "Rift Imp"))
            self.assertEqual(a.get("AbilityUsesPerTurn"), 1)
            self.assertFalse(a.get("TotalUsesAllowed"))     # the game would remove a creature whose total uses are spent
            self.assertTrue(any("may start an attack instead" in n for n in r["card"]["notes"]))
            mods.new_card(GAME, mid, "Rift Twin", "Dark Rift", abilities=[{"card": "College of Winterhold", "ability": "activated:0"}])
            a = self._attrs(KeywordChanges._card(mid, "Rift Twin"))
            self.assertEqual((a.get("AbilityUsesPerTurn"), a.get("TotalUsesAllowed")), (1, 5))   # its own uses stay
            mods.new_card(GAME, mid, "Mother Shrine", "Divine Fervor", abilities=[{"card": "The Night Mother", "ability": "activated:0"}])
            a = self._attrs(KeywordChanges._card(mid, "Mother Shrine"))
            self.assertEqual((a.get("AbilityUsesPerTurn"), a.get("UnlimitedUses")), (1, True))

    @needs_game
    def test_abilities_of_one_card_share_its_sentence(self):
        from tesl_suite import rules
        donor = mods.find_card(GAME, "Hannibal Traven")
        with TempMod(copy=False) as mid:
            r = mods.new_card(GAME, mid, "Learner", "Fiery Imp",
                              abilities=[{"card": "Hannibal Traven", "ability": a["id"]} for a in rules.abilities_of(donor)])
            self.assertEqual(r["card"]["text"].count("learns it"), 1)
            r = mods.new_card(GAME, mid, "Rift Two", "Divine Fervor", abilities=[
                {"card": "Dark Rift", "ability": "triggered:0", "params": {"TriggerCardRequirements.2.Conditional.Value.ConstantValue": 6}},
                {"card": "Dark Rift", "ability": "triggered:1"},
                {"card": "Dark Rift", "ability": "activated:0", "params": {"EffectGroup.Effects.0.CardActions.0.Action.HealthLoss.ConstantValue": 2}}])
            t = r["card"]["text"]
            self.assertEqual(t.count("Activate:"), 1, t)
            self.assertIn("Deal 2 damage", t)
            self.assertIn("dealt 6 damage", t)
        js = (Path(__file__).resolve().parents[1] / "tesl_suite" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("!parts.includes(r.text)", js)     # the builder preview writes a shared sentence once

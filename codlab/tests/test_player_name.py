"""Tests for Weapon Lab LAN player name detection, sanitization, and launch wiring."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from codlab.app import App
from codlab.config import Config, detect_bwr_player_name, sanitize_player_name
from codlab.games.iw5 import gameconsole


class PlayerNameTests(unittest.TestCase):
    def test_sanitize_player_name_known_good_and_bad(self) -> None:
        self.assertEqual(sanitize_player_name("Nasenbluten"), "Nasenbluten")
        self.assertEqual(sanitize_player_name("  [3AD] Player  "), "[3AD] Player")
        self.assertEqual(sanitize_player_name("A+B"), "A+B")
        self.assertEqual(sanitize_player_name("0123456789" * 4), "0123456789" * 3 + "01")
        # Multi-byte UTF-8 boundary must not split mid-codepoint
        utf8_over = "é" * 20  # 40 bytes
        trimmed = sanitize_player_name(utf8_over)
        self.assertLessEqual(len(trimmed.encode("utf-8")), 32)
        self.assertEqual(trimmed, "é" * 16)

        # Known-bad inputs
        self.assertEqual(sanitize_player_name(""), "")
        self.assertEqual(sanitize_player_name("   "), "")
        self.assertEqual(sanitize_player_name("Unknown Soldier"), "")
        self.assertEqual(sanitize_player_name("UNKNOWN SOLDIER"), "")
        self.assertEqual(sanitize_player_name("Unknown Soldier", allow_unknown=True), "Unknown Soldier")
        self.assertEqual(sanitize_player_name('Bob"Quote'), "")
        self.assertEqual(sanitize_player_name("Bob; quit"), "")
        self.assertEqual(sanitize_player_name(r"Bob\Slash"), "")
        self.assertEqual(sanitize_player_name("Line\nNext"), "")
        self.assertEqual(sanitize_player_name("Bell\x07Name"), "")

    def test_config_priority_bwr_launcher_typed_and_save_strips_derived(self) -> None:
        with tempfile.TemporaryDirectory(prefix="codlab_name_cfg_") as td:
            root = Path(td)
            ws = root / "ws"
            bwr_dir = root / "localapp" / "BotWarfareReborn"
            bwr_dir.mkdir(parents=True)
            prefs = bwr_dir / "updater.json"

            with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(root / "localapp")}):
                # 1. Empty state -> none
                cfg = Config.load(ws)
                self.assertEqual(cfg.effective_name, "")
                self.assertEqual(cfg.name_source, "none")

                # 2. BWR updater.json with Unknown Soldier -> still none
                prefs.write_text(json.dumps({"last_player_name": "Unknown Soldier"}), encoding="utf-8")
                self.assertEqual(detect_bwr_player_name(), "")
                self.assertEqual(cfg.effective_name, "")
                self.assertEqual(cfg.name_source, "none")

                # 3. BWR updater.json with valid name -> bwr fallback
                prefs.write_text(json.dumps({"last_player_name": "Nasenbluten"}), encoding="utf-8")
                self.assertEqual(cfg.effective_name, "Nasenbluten")
                self.assertEqual(cfg.name_source, "bwr")
                self.assertEqual(cfg.as_json()["effectiveName"], "Nasenbluten")
                self.assertEqual(cfg.as_json()["detectedName"], "Nasenbluten")
                self.assertEqual(cfg.as_json()["nameSource"], "bwr")

                # Derived keys must never be persisted into codlab.config.json
                cfg.save()
                saved = json.loads((ws / "codlab.config.json").read_text("utf-8"))
                self.assertNotIn("effectiveName", saved)
                self.assertNotIn("detectedName", saved)
                self.assertNotIn("nameSource", saved)

                # 4. Console-learned launcher_name rejects Unknown Soldier, accepts valid name
                self.assertFalse(cfg.note_launcher_name("Unknown Soldier"))
                self.assertEqual(cfg.launcher_name, "")
                self.assertTrue(cfg.note_launcher_name("[3AD] Player"))
                self.assertEqual(cfg.effective_name, "[3AD] Player")
                self.assertEqual(cfg.name_source, "launcher")

                # 5. Typed player_name wins over both
                cfg.player_name = "CustomHero"
                self.assertEqual(cfg.effective_name, "CustomHero")
                self.assertEqual(cfg.name_source, "typed")

                # 6. Freshness: newer updater.json overrides stale launcher_name
                cfg.player_name = ""
                prefs.write_text(json.dumps({"last_player_name": "FreshPluto"}), encoding="utf-8")
                future_ts = cfg.launcher_name_ts + 60.0
                os.utime(prefs, (future_ts, future_ts))
                self.assertEqual(cfg.effective_name, "FreshPluto")
                self.assertEqual(cfg.name_source, "bwr")

                # Reloading from disk preserves launcherNameTs freshness comparison
                cfg_reloaded = Config.load(ws)
                self.assertEqual(cfg_reloaded.effective_name, "FreshPluto")
                self.assertEqual(cfg_reloaded.name_source, "bwr")

                # Older updater.json yields back to newer launcher_name
                past_ts = cfg_reloaded.launcher_name_ts - 60.0
                os.utime(prefs, (past_ts, past_ts))
                self.assertEqual(cfg_reloaded.effective_name, "[3AD] Player")
                self.assertEqual(cfg_reloaded.name_source, "launcher")

    def test_iw5_client_launch_uses_bwr_fallback_and_learns_from_console(self) -> None:
        with tempfile.TemporaryDirectory(prefix="codlab_name_iw5_") as td:
            root = Path(td)
            ws = root / "ws"
            iw5_inst = root / "iw5"
            iw5_inst.mkdir(parents=True)
            bwr_dir = root / "localapp" / "BotWarfareReborn"
            bwr_dir.mkdir(parents=True)
            (bwr_dir / "updater.json").write_text(
                json.dumps({"last_player_name": "Nasenbluten"}), encoding="utf-8"
            )

            with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(root / "localapp")}):
                app = App(ws)
                app.config.set_path("iw5", install=str(iw5_inst))

                # "Write and launch" sends no `name`: uses BWR fallback and does not pin player_name
                prev = app.preview_client("iw5")
                self.assertIn("+name", prev["args"])
                self.assertEqual(prev["args"][prev["args"].index("+name") + 1], '"Nasenbluten"')
                self.assertEqual(prev["nameSource"], "bwr")

                with mock.patch.object(gameconsole, "launch_client", return_value={"pid": 1234, "args": []}) as lc:
                    app.launch_client("iw5")
                    self.assertEqual(lc.call_args[0][1].name, "Nasenbluten")
                self.assertEqual(app.config.player_name, "")

                # Explicit typed name is remembered; post-launch read_fs_game() must NOT
                # pollute launcher_name with the typed override, so clearing falls back cleanly.
                with mock.patch.object(gameconsole, "launch_client", return_value={"pid": 1235, "args": []}) as lc:
                    app.launch_client("iw5", name="TypedOne")
                    self.assertEqual(lc.call_args[0][1].name, "TypedOne")
                self.assertEqual(app.config.player_name, "TypedOne")

                fake_typed = {"pid": 1235, "tail": ['fs_game is "mods/test"', 'name is "TypedOne"']}
                with mock.patch.object(gameconsole, "send", return_value=fake_typed):
                    app.read_fs_game()
                self.assertEqual(app.config.launcher_name, "")

                with mock.patch.object(gameconsole, "launch_client", return_value={"pid": 1236, "args": []}) as lc:
                    app.launch_client("iw5", name="")
                    self.assertEqual(lc.call_args[0][1].name, "Nasenbluten")
                self.assertEqual(app.config.player_name, "")

                # read_fs_game learns player name passively from console `get name` when no typed override
                fake_send = {"pid": 777, "tail": ['fs_game is "mods/test"', 'name is "ConsoleNick"']}
                with mock.patch.object(gameconsole, "send", return_value=fake_send):
                    pid, fs_game = app.read_fs_game()
                self.assertEqual(pid, 777)
                self.assertEqual(fs_game, "mods/test")
                self.assertEqual(app.config.launcher_name, "ConsoleNick")

                # If user renames in Plutonium later (newer updater.json), BWR name supersedes stale launcher_name
                prefs_path = bwr_dir / "updater.json"
                prefs_path.write_text(json.dumps({"last_player_name": "RenamedPluto"}), encoding="utf-8")
                newer_ts = max(time.time(), app.config.launcher_name_ts) + 60.0
                os.utime(prefs_path, (newer_ts, newer_ts))
                prev_renamed = app.preview_client("iw5")
                self.assertEqual(prev_renamed["effectiveName"], "RenamedPluto")
                self.assertEqual(prev_renamed["nameSource"], "bwr")

                # read_fs_game ignores Unknown Soldier
                fake_unk = {"pid": 777, "tail": ['fs_game is ""', 'name is "Unknown Soldier"']}
                with mock.patch.object(gameconsole, "send", return_value=fake_unk):
                    app.read_fs_game()
                self.assertEqual(app.config.launcher_name, "ConsoleNick")

    def test_build_client_args_rejects_injection_name(self) -> None:
        opts = gameconsole.ClientOptions(name="Alice; quit")
        args = gameconsole.build_client_args(Path("C:/Games/MW3"), opts)
        self.assertNotIn("+name", args)

        opts_ok = gameconsole.ClientOptions(name="A+B")
        args_ok = gameconsole.build_client_args(Path("C:/Games/MW3"), opts_ok)
        self.assertIn("+name", args_ok)
        self.assertEqual(args_ok[args_ok.index("+name") + 1], '"A+B"')


if __name__ == "__main__":
    unittest.main()

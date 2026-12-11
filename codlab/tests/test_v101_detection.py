"""Unit tests for CoD Weapon Lab v1.0.1 mod & game detection upgrades."""

from __future__ import annotations

import importlib
import json
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

importlib.import_module("codlab.games")  # registers game adapters
from codlab import config as codlab_config
from codlab.app import INSTALL_RECEIPT_NAME, App
from codlab.games.base import ApplyResult, Paths
from codlab.games.iw5.adapter import IW5Adapter
from codlab.games.iw5.dvars import PE_AMD64, PE_I386
from codlab.model import AttachmentRules, Weapon


def _make_pe(machine: int) -> bytes:
    """Build a minimal valid PE header carrying the requested COFF machine."""
    dos = bytearray(0x40)
    dos[0:2] = b"MZ"
    dos[0x3C:0x40] = struct.pack("<I", 0x40)
    pe = b"PE\x00\x00" + struct.pack("<H", machine) + b"\x00" * 18
    return bytes(dos) + pe


def _setup_fake_env(root: Path, *, lang: str = "english", exe_machine: int = PE_I386) -> tuple[Path, Path]:
    game = root / "game"
    zone = game / "zone" / lang
    zone.mkdir(parents=True)
    (zone / "common_mp.ff").write_bytes(b"stock-common")
    (zone / "patch_mp.ff").write_bytes(b"stock-patch")
    (game / "iw5mp.exe").write_bytes(_make_pe(exe_machine))
    storage = root / "plutonium" / "storage" / "iw5"
    storage.mkdir(parents=True)
    return game, storage


def _make_app(ws: Path, game: Path, storage: Path) -> App:
    app = App(ws)
    app.config.set_path("iw5", install=str(game), storage=str(storage))
    app.config.protect_install = False
    app.config.save()
    return app


class InstallReceiptAndExternalDetectTests(unittest.TestCase):
    def test_receipt_written_on_install_and_removed_on_uninstall_both_routes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="codlab-test-receipt-") as td:
            root = Path(td)
            game, storage = _setup_fake_env(root)
            ws1 = root / "ws1"
            app1 = _make_app(ws1, game, storage)

            mod = app1.store.create_mod("My Balance", "iw5", "test mod")
            w = Weapon(name="iw5_m4_mp", display="M4A1", category="assault", master={"damage": 45})
            app1.store.save_version(mod.mod_id, {"iw5_m4_mp": w}, AttachmentRules(), "v1 edit")

            for route in ("mod_folder", "core_patch"):
                app1.config.prefer_core_patch = route == "core_patch"
                app1.config.save()

                fake_plan = mock.MagicMock()
                fake_plan.blocked_reason = None
                fake_plan.acknowledgement = None
                fake_plan.writes = {}
                fake_plan.outputs = []
                fake_plan.estimated_bytes = 0
                fake_plan.method = route

                def _fake_apply(weapons, rules, backup_dir, proficiencies=None, progress=None, _route=route):
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    if _route == "core_patch":
                        target = game / "zone" / "english" / "patch_mp.ff"
                        bk = backup_dir / "patch_mp.ff"
                        bk.write_bytes(target.read_bytes())
                        target.write_bytes(b"patched-zone")
                        return ApplyResult(method="core_patch", written=[str(target)], backups={str(target): str(bk)})
                    target = storage / "mods" / mod.mod_id / "mod.ff"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(b"built-mod")
                    return ApplyResult(method="mod_folder", written=[str(target)], backups={})

                def _fake_revert(written, backups):
                    for dest in written:
                        d = Path(dest)
                        src = backups.get(dest)
                        if src and Path(src).exists():
                            d.write_bytes(Path(src).read_bytes())
                        elif d.exists():
                            d.unlink()
                    return [f"reverted {w}" for w in written]

                fake_adapter = mock.MagicMock()
                fake_adapter.apply.side_effect = _fake_apply
                fake_adapter.revert.side_effect = _fake_revert

                with (
                    mock.patch.object(app1, "plan_install", return_value=fake_plan),
                    mock.patch.object(app1, "_adapter_for", return_value=fake_adapter),
                    mock.patch.object(app1, "adapter", return_value=fake_adapter),
                    mock.patch("codlab.games.iw5.gameconsole.is_game_running", return_value=False),
                ):
                    entry = app1.install(mod.mod_id, 1, acknowledged=True)
                    receipt = storage / INSTALL_RECEIPT_NAME
                    self.assertTrue(receipt.is_file(), f"receipt missing for {route}")
                    data = json.loads(receipt.read_text("utf-8"))
                    for key in ("game", "modId", "modName", "version", "label",
                                "method", "installedAt", "workspace", "backupDir"):
                        self.assertIn(key, data)
                    self.assertEqual(data["game"], "iw5")
                    self.assertEqual(data["modId"], mod.mod_id)
                    self.assertEqual(data["modName"], "My Balance")
                    self.assertEqual(data["version"], 1)
                    self.assertEqual(data["label"], "v1 edit")
                    self.assertEqual(data["method"], route)
                    self.assertEqual(data["installedAt"], entry.installed_at)
                    self.assertEqual(data["workspace"], str(ws1))
                    if route == "core_patch":
                        self.assertIsNotNone(data["backupDir"])
                    else:
                        self.assertIsNone(data["backupDir"])

                    # Workspace 1 owns the install -> externalInstall must be None
                    g1 = next(g for g in app1.games() if g["id"] == "iw5")
                    self.assertIsNotNone(g1["installed"])
                    self.assertIsNone(g1["externalInstall"])

                    # Fresh workspace 2 sees the external install from the receipt
                    ws2 = root / f"ws2-{route}"
                    app2 = _make_app(ws2, game, storage)
                    g2 = next(g for g in app2.games() if g["id"] == "iw5")
                    self.assertIsNone(g2["installed"])
                    self.assertIsNotNone(g2["externalInstall"])
                    self.assertEqual(g2["externalInstall"]["source"], "receipt")
                    self.assertEqual(g2["externalInstall"]["method"], route)
                    if route == "core_patch":
                        self.assertTrue(g2["externalInstall"]["corePatch"])
                        self.assertFalse(g2["stockSource"]["ok"])
                        self.assertTrue(g2["stockSource"]["externalCorePatch"])
                        self.assertIn(data["backupDir"], g2["stockSource"]["externalWarning"])
                        self.assertIn(data["backupDir"], g2["stockSource"]["detail"])
                    else:
                        self.assertFalse(g2["externalInstall"]["corePatch"])
                        self.assertTrue(g2["stockSource"]["ok"])
                        self.assertFalse(g2["stockSource"]["externalCorePatch"])
                        self.assertIsNone(g2["stockSource"]["externalWarning"])

                    app1.uninstall("iw5")
                    self.assertFalse(receipt.exists(), f"receipt not removed on uninstall for {route}")

    def test_legacy_markers_detected_in_fresh_workspace(self) -> None:
        with tempfile.TemporaryDirectory(prefix="codlab-test-legacy-") as td:
            root = Path(td)
            game, storage = _setup_fake_env(root)
            app = _make_app(root / "ws", game, storage)

            # Clean storage -> no externalInstall, stockSource ok
            g = next(x for x in app.games() if x["id"] == "iw5")
            self.assertIsNone(g["externalInstall"])
            self.assertTrue(g["stockSource"]["ok"])
            self.assertIsNone(g["stockSource"]["externalWarning"])

            # Legacy perks script only -> possibleCorePatch warning
            gsc = storage / "scripts" / "mp" / "weaponlab_perks.gsc"
            gsc.parent.mkdir(parents=True)
            gsc.write_text("// legacy", encoding="utf-8")
            g = next(x for x in app.games() if x["id"] == "iw5")
            self.assertEqual(g["externalInstall"]["source"], "legacy")
            self.assertFalse(g["externalInstall"]["corePatch"])
            self.assertTrue(g["externalInstall"]["possibleCorePatch"])
            self.assertIn("weaponlab_perks.gsc", g["stockSource"]["externalWarning"])

            # Legacy root weaponlab.cfg -> confirmed core_patch warning, stockSource.ok = False
            (storage / "weaponlab.cfg").write_text("set perk_foo 1\n", encoding="utf-8")
            g = next(x for x in app.games() if x["id"] == "iw5")
            self.assertEqual(g["externalInstall"]["source"], "legacy")
            self.assertEqual(g["externalInstall"]["method"], "core_patch")
            self.assertTrue(g["externalInstall"]["corePatch"])
            self.assertFalse(g["stockSource"]["ok"])
            self.assertTrue(g["stockSource"]["externalCorePatch"])
            self.assertIn("weaponlab.cfg", g["stockSource"]["externalWarning"])


class DetectedModsScannerTests(unittest.TestCase):
    def test_scans_plutonium_mods_folder_only(self) -> None:
        with tempfile.TemporaryDirectory(prefix="codlab-test-mods-") as td:
            root = Path(td)
            game, storage = _setup_fake_env(root)
            mods = storage / "mods"
            (mods / "zeta").mkdir(parents=True)
            (mods / "zeta" / "mod.ff").write_bytes(b"IWffu100" + b"x" * 100)
            (mods / "Alpha").mkdir(parents=True)
            (mods / "Alpha" / "mod.ff").write_bytes(b"IWffu100" + b"y" * 200)
            (mods / "empty_dir").mkdir(parents=True)
            (mods / "readme.txt").write_text("ignore me", encoding="utf-8")

            app = _make_app(root / "ws", game, storage)
            g = next(x for x in app.games() if x["id"] == "iw5")
            detected = g["detectedMods"]
            self.assertEqual([m["name"] for m in detected], ["Alpha", "zeta"])
            self.assertEqual(detected[0]["size"], 208)
            self.assertEqual(detected[1]["size"], 108)
            self.assertTrue(detected[0]["path"].endswith("mod.ff"))
            self.assertIsInstance(detected[0]["mtime"], int)

            # Inspecting a detected mod.ff feeds cleanly into the existing fastfile importer
            insp = app.inspect_import(detected[0]["path"])
            self.assertEqual(insp["kind"], "fastfile")
            self.assertEqual(insp["name"], "Alpha")
            self.assertTrue(insp["importable"])


class GameDetectionTests(unittest.TestCase):
    def test_steam_registry_lookup_hkcu_and_hklm_fallback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="codlab-test-steam-") as td:
            root = Path(td)
            steam_root = root / "CustomSteam"
            extra_lib = root / "ExtraLibrary"
            mw3_dir = extra_lib / "steamapps" / "common" / "Call of Duty Modern Warfare 3"
            mw3_dir.mkdir(parents=True)
            vdf = steam_root / "steamapps" / "libraryfolders.vdf"
            vdf.parent.mkdir(parents=True)
            escaped = str(extra_lib).replace("\\", "\\\\")
            vdf.write_text(f'"libraryfolders"\n{{\n  "1"\n  {{\n    "path"\t\t"{escaped}"\n  }}\n}}\n',
                           encoding="utf-8")

            fake_winreg = types.SimpleNamespace(
                HKEY_CURRENT_USER=1,
                HKEY_LOCAL_MACHINE=2,
            )

            class _FakeKey:
                def __init__(self, value: str) -> None:
                    self._value = value

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            def _open_hkcu(hive, subkey):
                if hive == 1 and subkey == r"Software\Valve\Steam":
                    return _FakeKey(str(steam_root).replace("\\", "/"))
                raise FileNotFoundError(subkey)

            def _open_hklm(hive, subkey):
                if hive == 2 and subkey == r"SOFTWARE\WOW6432Node\Valve\Steam":
                    return _FakeKey(str(steam_root))
                raise FileNotFoundError(subkey)

            fake_winreg.QueryValueEx = lambda key, name: (key._value, 1) if name == "SteamPath" else (_ for _ in ()).throw(FileNotFoundError(name))

            for opener in (_open_hkcu, _open_hklm):
                fake_winreg.OpenKey = opener
                with (
                    mock.patch.dict(sys.modules, {"winreg": fake_winreg}),
                    mock.patch.object(codlab_config, "plutonium_install", return_value=None),
                    mock.patch.object(codlab_config, "_STEAM_LIBRARIES", []),
                ):
                    libs = codlab_config._steam_library_folders()
                    self.assertIn(steam_root / "steamapps" / "common", libs)
                    self.assertIn(extra_lib / "steamapps" / "common", libs)
                    self.assertEqual(codlab_config.detect_install("iw5"), mw3_dir)

    def test_non_english_zone_dir_detection(self) -> None:
        with tempfile.TemporaryDirectory(prefix="codlab-test-lang-") as td:
            root = Path(td)
            # Spanish install with no English folder
            game_es, storage = _setup_fake_env(root / "es", lang="spanish")
            a_es = IW5Adapter(Paths(install=game_es, storage=storage), root / "ws_es")
            self.assertEqual(a_es.zone_dir(), game_es / "zone" / "spanish")
            self.assertEqual([p.name for p in a_es.source_files()], ["common_mp.ff", "patch_mp.ff"])
            self.assertTrue(all(p.exists() for p in a_es.source_files()))

            # Russian install with an empty zone/english and zone/dlc sitting beside it
            game_ru, storage_ru = _setup_fake_env(root / "ru", lang="russian")
            (game_ru / "zone" / "english").mkdir(parents=True)
            (game_ru / "zone" / "dlc").mkdir(parents=True)
            a_ru = IW5Adapter(Paths(install=game_ru, storage=storage_ru), root / "ws_ru")
            self.assertEqual(a_ru.zone_dir(), game_ru / "zone" / "russian")

            # Unlisted custom language folder
            game_ko, storage_ko = _setup_fake_env(root / "ko", lang="korean")
            a_ko = IW5Adapter(Paths(install=game_ko, storage=storage_ko), root / "ws_ko")
            self.assertEqual(a_ko.zone_dir(), game_ko / "zone" / "korean")

    def test_64bit_exe_check_surfaces_plain_english_plutonium_hint(self) -> None:
        with tempfile.TemporaryDirectory(prefix="codlab-test-pe-") as td:
            root = Path(td)
            game64, storage = _setup_fake_env(root / "steam64", exe_machine=PE_AMD64)
            game32, _ = _setup_fake_env(root / "plut32", exe_machine=PE_I386)

            a32 = IW5Adapter(Paths(install=game32, storage=storage), root / "ws32")
            chk32 = a32._exe_check()
            self.assertTrue(chk32["ok"])

            a64 = IW5Adapter(Paths(install=game64, storage=storage), root / "ws64")
            with mock.patch("codlab.config.plutonium_install", return_value=game32):
                chk64 = a64._exe_check()
            self.assertFalse(chk64["ok"])
            self.assertIn("64-bit", chk64["detail"])
            self.assertIn("Plutonium", chk64["detail"])
            self.assertIn("32-bit", chk64["detail"])
            self.assertIn(str(game32), chk64["detail"])
            self.assertNotIn("MW3-LEGACY-RESTORE.md", chk64["detail"])

            # Non-PE file
            (game64 / "iw5mp.exe").write_bytes(b"not a pe")
            chk_bad = a64._exe_check()
            self.assertFalse(chk_bad["ok"])
            self.assertIn("not a readable Windows executable", chk_bad["detail"])


if __name__ == "__main__":
    unittest.main()

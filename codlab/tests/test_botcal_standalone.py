"""Standalone per-mod botcal.dat calibration bridge tests."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from codlab import botmod
from codlab.app import App
from codlab.games.iw5 import botcal
from codlab.model import AttachmentRules, Weapon


def _minimal_weapons(damage: int = 40) -> dict[str, Weapon]:
    return {
        "iw5_m4_mp": Weapon(
            name="iw5_m4_mp",
            display="M4A1",
            category="assault",
            master={
                "weaponType": "bullet",
                "weaponClass": "rifle",
                "inventoryType": "primary",
                "damage": damage,
                "minDamage": 25,
                "maxDamageRange": 1000,
                "minDamageRange": 1800,
                "fireTime": 0.08,
                "clipSize": 30,
                "reloadTime": 2.1,
                "reloadEmptyTime": 2.6,
                "hipSpreadStandMin": 3.0,
                "hipSpreadMax": 7.0,
                "hipSpreadFireAdd": 0.5,
                "hipSpreadDecayRate": 4.0,
                "adsSpread": 0.2,
                "adsViewKickPitchMin": -40.0,
                "adsViewKickPitchMax": -60.0,
                "adsViewKickYawMin": -30.0,
                "adsViewKickYawMax": 30.0,
                "adsViewKickCenterSpeed": 1500.0,
                "locHead": 1.4,
            },
        )
    }


def _make_fake_bwr_iwd(storage: Path) -> Path:
    iwd = storage / botmod.IWD_NAME
    with zipfile.ZipFile(iwd, "w") as z:
        z.writestr(botmod.CAL_MEMBER, b"bot_cal_row( 1, 1, 1 );\n")
        z.writestr(botmod.VERSION_MEMBER, b"version=v1.0.1\n")
    return iwd


class StandaloneBotcalTests(unittest.TestCase):
    def test_check_mod_constants_returns_empty_when_source_absent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(botcal.check_mod_constants(Path(td) / "missing"), [])

    def test_botmod_detect_standalone_botcal_dat_and_core_patch_notice(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            storage = Path(td) / "storage" / "iw5"
            storage.mkdir(parents=True)
            _make_fake_bwr_iwd(storage)

            # Standalone mode: no source tree, compatible iwd -> botcal.dat enabled.
            with mock.patch.object(botmod, "_writable", side_effect=AssertionError("must not probe iwd")):
                m = botmod.detect(storage, source_root=None, game_running=False)
            self.assertEqual(m.state, "lively")
            self.assertTrue(m.can_calibrate)
            self.assertEqual(m.delivery, "botcal_dat")
            self.assertEqual(m.blocked_reason, "")

            # Core patch install surfaces a clear warning on standalone installs.
            m_core = botmod.detect(storage, source_root=None, game_running=False, installed_method="core_patch")
            self.assertIn("Core Patch", m_core.blocked_reason)

    def test_standalone_deploy_and_table_status_read_botcal_dat(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            storage = root / "storage" / "iw5"
            storage.mkdir(parents=True)
            _make_fake_bwr_iwd(storage)

            app = App(ws)
            app.config.paths["iw5"].install = None
            app.config.paths["iw5"].storage = storage
            app.config.save()
            mod = app.store.create_mod("My Balance", "iw5")
            app.store.save_version(
                mod.mod_id,
                _minimal_weapons(damage=48),
                AttachmentRules(),
                "tuned",
                bot={"mode": "absolute", "convergence": "soft"},
            )

            with (
                mock.patch.object(botmod, "source_tree", return_value=None),
                mock.patch.object(app, "_hydrate", return_value=None),
                mock.patch.object(app, "import_stock", side_effect=lambda _g, force=False: _minimal_weapons(damage=40)),
                mock.patch.object(botcal, "app_loadout_classes", return_value={"iw5_m4": "weapon_assault"}),
            ):
                app.open_mod(mod.mod_id)
                res = botcal.deploy(app, {})
                self.assertTrue(res["ok"])
                self.assertEqual(res["stage"], "installed")
                self.assertEqual(res["delivery"], "botcal_dat")
                dat = storage / "mods" / mod.mod_id / botcal.BOTCAL_DAT_NAME
                self.assertTrue(dat.is_file())
                raw = dat.read_bytes()
                self.assertIn(b"BOTCAL-DATA 1", raw)
                self.assertIn(b"[absolute/soft]", raw)
                self.assertIn(b"BOTCAL-DATA END", raw)

                # table_status reads botcal.dat and reports state == "ok".
                st = botcal.table_status(app)
                self.assertEqual(st["where"], "botcal_dat")
                self.assertEqual(st["state"], "ok")
                self.assertEqual(st["mod"], mod.mod_id)
                self.assertEqual(st["mode"], "absolute")
                self.assertEqual(st["convergence"], "soft")

                # Second deploy with identical state reports stage == "same".
                res2 = botcal.deploy(app, {})
                self.assertTrue(res2["ok"])
                self.assertEqual(res2["stage"], "same")


if __name__ == "__main__":
    unittest.main()

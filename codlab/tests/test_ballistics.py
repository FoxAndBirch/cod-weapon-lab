"""Unit tests for ballistics engine fixes (burst TTK, shotguns, moving spread, bolt-action, akimbo)."""

from __future__ import annotations

import unittest

from codlab.ballistics.damage import DamageModel
from codlab.ballistics.recoil import RecoilModel, one_burst
from codlab.ballistics.spread import BURST_COOLDOWN, SpreadModel, analyse as analyse_spread
from codlab.games.iw5.adapter import DUAL_WIELD_TOKEN, IW5Adapter
from codlab.model import Delta, Op, StatChange, Weapon


class BallisticsFixesTests(unittest.TestCase):
    def test_burst_weapon_ttk_includes_sequential_burst_cooldown(self) -> None:
        m = DamageModel.from_stats(
            {
                "damage": 35,
                "minDamage": 25,
                "maxDamageRange": 1000,
                "minDamageRange": 2000,
                "fireTime": 0.06,
                "fireType": "3-Round Burst",
            },
            game="iw5",
        )
        self.assertEqual(m.burst_count, 3)
        self.assertAlmostEqual(m.burst_cooldown, BURST_COOLDOWN, places=6)
        # 3-shot kill fits inside one burst: 2 * fire_time, zero burst breaks.
        self.assertEqual(m.shots_to_kill(100), 3)
        self.assertAlmostEqual(m.time_to_kill(100), 2 * 0.06, places=6)
        # 4-shot kill crosses one burst break: 3 * fire_time + BURST_COOLDOWN.
        self.assertEqual(m.shots_to_kill(2500), 4)
        self.assertAlmostEqual(m.time_to_kill(2500), 3 * 0.06 + BURST_COOLDOWN, places=6)

    def test_shotgun_breakpoints_are_non_empty_within_bullet_range(self) -> None:
        sg = DamageModel.from_stats(
            {
                "weaponClass": "spread",
                "shotCount": 8,
                "damage": 30,
                "minDamage": 10,
                "maxDamageRange": 250,
                "minDamageRange": 650,
                "adsSpread": 3.5,
                "fireTime": 0.25,
            },
            game="iw5",
        )
        bps = sg.breakpoints(health=100, region="torso")
        self.assertTrue(bps, "expected shotgun breakpoints inside bullet_range")
        for dist, stk in bps:
            self.assertGreater(dist, 0.0)
            self.assertLessEqual(dist, sg.bullet_range)
            self.assertGreaterEqual(stk, 2)

    def test_spread_moving_suppresses_decay_in_shots_to_max_and_steady_scale(self) -> None:
        sm = SpreadModel.from_stats(
            {
                "fireTime": 0.1,
                "hipSpreadFireAdd": 0.05,
                "hipSpreadDecayRate": 2.0,  # standing decay (0.2/shot) exceeds fire_add
                "hipSpreadMoveAdd": 0.2,
                "hipSpreadStandMin": 2.0,
                "hipSpreadMax": 6.0,
            }
        )
        # Standing still: decay outpaces fire_add, so it never blooms to max.
        self.assertIsNone(sm.shots_to_max("stand", moving=False))
        self.assertAlmostEqual(sm.steady_scale("stand", moving=False), 0.0, places=6)
        # Moving: decay is suppressed, so shots_to_max and steady_scale bloom to max.
        self.assertEqual(sm.shots_to_max("stand", moving=True), 16)
        self.assertAlmostEqual(sm.steady_scale("stand", moving=True), 1.0, places=6)
        rep = analyse_spread(sm, stance="stand", moving=True)
        self.assertTrue(rep["bloomsToMax"])
        self.assertEqual(rep["shotsToMax"], 16)

    def test_bolt_action_rechamber_time_used_in_recoil_and_spread_while_preserving_fire_time(self) -> None:
        stats = {
            "fireTime": 0.266,
            "rechamberTime": 0.930,
            "boltAction": True,
            "hipSpreadFireAdd": 0.4,
            "hipSpreadDecayRate": 1.0,
            "hipSpreadStandMin": 4.0,
            "hipSpreadMax": 8.0,
            "adsViewKickPitchMin": -60.0,
            "adsViewKickPitchMax": -80.0,
            "adsViewKickCenterSpeed": 1500.0,
        }
        rm = RecoilModel.from_stats(stats)
        self.assertAlmostEqual(rm.fire_time, 0.266, places=6)
        self.assertAlmostEqual(rm.cycle_time, 1.196, places=6)
        self.assertAlmostEqual(rm.gap_after(0), 1.196, places=6)
        burst = one_burst(rm, shots=3, ads=True)
        self.assertAlmostEqual(burst["rpm"], round(60.0 / 1.196, 1), places=1)

        sm = SpreadModel.from_stats(stats)
        self.assertAlmostEqual(sm.cycle_time, 1.196, places=6)
        self.assertAlmostEqual(sm.gap_after(0), 1.196, places=6)
        rep = analyse_spread(sm)
        self.assertAlmostEqual(rep["rpm"], round(60.0 / 1.196, 1), places=1)

        # Non-bolt weapons ignore inert rechamberTime.
        semi = RecoilModel.from_stats({**stats, "boltAction": False})
        self.assertAlmostEqual(semi.cycle_time, 0.266, places=6)

    def test_akimbo_dual_wield_copies_positive_timers_only_and_emits_field_map(self) -> None:
        w = Weapon(
            name="iw5_fmg9_mp",
            display="FMG9",
            category="machine_pistol",
            master={
                "fireTime": 0.06,
                "fireTimeAkimbo": 0.08,
                "reloadTime": 2.0,
                "reloadTimeAkimbo": 2.9,
                "raiseTime": 0.5,
                "raiseTimeAkimbo": 0.0,  # unused slot must not zero out raiseTime
                "sprintOutTime": 0.25,
                "sprintOutTimeAkimbo": 0.35,
            },
            attachments=[DUAL_WIELD_TOKEN],
            deltas={DUAL_WIELD_TOKEN: Delta(DUAL_WIELD_TOKEN, {"fireTime": StatChange(Op.MUL, 1.0)})},
        )
        stats = dict(w.master)
        info = IW5Adapter.dual_wield(None, w, [DUAL_WIELD_TOKEN], stats)  # type: ignore[arg-type]
        self.assertIsNotNone(info)
        assert info is not None
        self.assertAlmostEqual(stats["fireTime"], 0.08, places=6)
        self.assertAlmostEqual(stats["reloadTime"], 2.9, places=6)
        self.assertAlmostEqual(stats["sprintOutTime"], 0.35, places=6)
        self.assertAlmostEqual(stats["raiseTime"], 0.5, places=6)
        self.assertEqual(info["fieldMap"]["reloadTime"], "reloadTimeAkimbo")
        self.assertEqual(info["fieldMap"]["sprintOutTime"], "sprintOutTimeAkimbo")
        self.assertNotIn("raiseTime", info["fieldMap"])


if __name__ == "__main__":
    unittest.main()

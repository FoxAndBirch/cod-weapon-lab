"""Unit tests for ballistics engine fixes (burst TTK, shotguns, moving spread, bolt-action, akimbo)."""

from __future__ import annotations

import unittest

from codlab.ballistics.damage import DamageModel
from codlab.ballistics.recoil import RecoilModel, _GunKick, analyse as analyse_recoil, one_burst, simulate as simulate_recoil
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

    def test_gun_kick_integrator_direction_clamp_and_settle(self) -> None:
        # Negative gunKickPitch kicks the muzzle UP (+aim_offset[1]);
        # positive gunKickPitch dips it DOWN (-aim_offset[1]).
        g_up = _GunKick(accel=650.0, speed_max=2000.0, speed_decay=32.0,
                        static_decay=40.0, max_pitch=8.0, max_yaw=25.0)
        g_up.fire(-40.0, -30.0, 1.0)
        px, py = g_up.advance_peak(0.076)
        self.assertGreater(py, 0.2, "negative gunKickPitch should kick muzzle up")
        self.assertGreater(px, 0.1, "negative gunKickYaw should kick muzzle right")
        # After sufficient recovery time, the deadzone settles it cleanly to 0.
        g_up.advance(0.5)
        self.assertTrue(g_up.is_settled)
        self.assertEqual(g_up.aim_offset, (0.0, 0.0))

        # Positive gunKickPitch (like stock ACR +5..+15) counter-dips downward.
        g_down = _GunKick(accel=800.0, speed_max=2000.0, speed_decay=32.0,
                          static_decay=40.0, max_pitch=8.0, max_yaw=25.0)
        g_down.fire(15.0, 0.0, 1.0)
        _, py_down = g_down.advance_peak(0.085)
        self.assertLess(py_down, -0.05)

        # Hard clamp at gunMaxPitch stops unbounded climb.
        g_clamp = _GunKick(accel=10.0, speed_max=2000.0, speed_decay=0.0,
                           static_decay=0.0, max_pitch=4.0, max_yaw=4.0)
        g_clamp.fire(-500.0, 500.0, 1.0)
        g_clamp.advance(0.1)
        gx, gy = g_clamp.aim_offset
        self.assertLessEqual(abs(gy), 4.0 + 1e-6)
        self.assertLessEqual(abs(gx), 4.0 + 1e-6)

    def test_recoil_channels_view_gun_and_combined_trace(self) -> None:
        stats = {
            "fireTime": 0.076,
            "gunMaxPitch": 8.0,
            "gunMaxYaw": 25.0,
            "adsViewKickPitchMin": 20.0,
            "adsViewKickPitchMax": 40.0,
            "adsViewKickYawMin": -20.0,
            "adsViewKickYawMax": 20.0,
            "adsViewKickCenterSpeed": 1350.0,
            "adsGunKickPitchMin": -60.0,
            "adsGunKickPitchMax": -40.0,
            "adsGunKickYawMin": -30.0,
            "adsGunKickYawMax": 0.0,
            "adsGunKickAccel": 600.0,
            "adsGunKickSpeedMax": 2000.0,
            "adsGunKickSpeedDecay": 20.0,
            "adsGunKickStaticDecay": 20.0,
        }
        rm = RecoilModel.from_stats(stats)
        # View channel matches default simulate() identically.
        self.assertEqual(
            simulate_recoil(rm, shots=10, ads=True, seed=7),
            simulate_recoil(rm, shots=10, ads=True, seed=7, channel="view"),
        )
        av = analyse_recoil(rm, shots=10, ads=True, samples=30, channel="view")
        ag = analyse_recoil(rm, shots=10, ads=True, samples=30, channel="gun")
        ac = analyse_recoil(rm, shots=10, ads=True, samples=30, channel="combined")
        self.assertEqual(av["channel"], "view")
        self.assertEqual(ag["channel"], "gun")
        self.assertEqual(ac["channel"], "combined")
        self.assertGreater(ag["summary"]["maxClimbDeg"], 0.3)
        self.assertGreater(ac["summary"]["totalClimbDeg"], av["summary"]["totalClimbDeg"])

        burst = one_burst(rm, shots=10, ads=True, seed=7, channel="combined")
        self.assertIn("trace", burst)
        self.assertGreater(len(burst["trace"]), 30)
        self.assertGreater(burst["peakGunPitchDeg"], 0.3)
        # Trace rows are [t, vx, vy, vr, gx, gy] and monotonically non-decreasing in t.
        ts = [row[0] for row in burst["trace"]]
        self.assertEqual(ts, sorted(ts))
        self.assertEqual(len(burst["trace"][0]), 6)
        # Known-bad channel falls back cleanly to "view".
        fb = analyse_recoil(rm, shots=5, ads=True, samples=5, channel="bogus")
        self.assertEqual(fb["channel"], "view")

    def test_shots_for_uses_clip_size_when_enabled(self) -> None:
        from codlab.ballistics.analysis import _shots_for
        self.assertEqual(_shots_for({"clipSize": 20}, {"shots": 30, "useMagSize": True}), 20)
        self.assertEqual(_shots_for({"clipSize": 20}, {"shots": 30, "useMagSize": False}), 30)
        self.assertEqual(_shots_for({"clipSize": 200}, {"shots": 30, "useMagSize": True}), 120)
        self.assertEqual(_shots_for({}, {"shots": 18, "useMagSize": True}), 18)


if __name__ == "__main__":
    unittest.main()

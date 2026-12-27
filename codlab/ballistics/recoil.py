"""Recoil: where the bullets actually go.

The single most important thing about recoil in these engines is that there are
two separate systems and only one of them matters for aim:

**View kick** rotates the player's view. ``CL_FinishMove`` adds
``cg.viewKickAngles`` to the player's own ``cl.viewangles`` before deriving the
shot direction, so view kick moves the point of aim and therefore the bullets.

**Gun kick** moves the weapon *model* on screen. It never touches the shot
direction. A gun with violent gun kick and gentle view kick looks wild and
shoots straight, which is why reading the ``GunKick`` fields as "the recoil"
gives answers that feel wrong to anyone who has actually fired the thing.

So this module simulates view kick, and reports gun kick separately and
honestly as cosmetic.

The per-shot sample and the integration loop below are transcribed from
``BG_WeaponFireRecoil`` and ``CG_UpdateViewKick`` in BlackOpsMP.exe and
iw5mp.exe. The quirks -- the assign-not-accumulate on the impulse, the 6% damping
that applies only while travelling back toward centre, the hard 10-degree clamp,
the fixed 5 ms substep -- are all real, and they are what make a CoD recoil
pattern look the way it does rather than like a simple spring.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .spread import BURST_COOLDOWN, SpreadModel, burst_size, deflect

#: The integrator advances in fixed 5 ms slices regardless of framerate.
SUBSTEP_MS = 5.0
#: Movement back toward centre is scaled to 6% of what the speed would give.
RETURN_DAMPING = 0.06
#: View kick is clamped to +/- 10 degrees per axis.
KICK_CLAMP_DEG = 10.0
#: Used when a weapon has no variant definition; never hit in practice.
FALLBACK_CENTER_SPEED = 2400.0
#: Gun-kick integrator constants (``iw5mp.exe`` @ ``0x43a3d0`` / ``0x43a260``,
#: matching ``CoDWaWmp.exe`` @ ``0x426140`` / ``0x426000``).
GUN_KICK_SUBSTEP_S = 0.005
GUN_KICK_SETTLE_ANGLE = 0.25
GUN_KICK_SETTLE_SPEED = 1.0
#: Valid recoil channels for analysis and burst simulation.
RECOIL_CHANNELS = ("view", "gun", "combined")


@dataclass(slots=True)
class RecoilModel:
    """The recoil-relevant slice of a weapon, hip and ADS."""

    fire_time: float
    # view kick, the part that moves your aim
    hip_pitch: tuple[float, float]
    hip_yaw: tuple[float, float]
    ads_pitch: tuple[float, float]
    ads_yaw: tuple[float, float]
    hip_center: float
    ads_center: float
    # gun kick, visual weapon-model recoil (spring-damper in BG_CalculateWeaponMovement_Recoil)
    hip_gun_pitch: tuple[float, float] = (0.0, 0.0)
    hip_gun_yaw: tuple[float, float] = (0.0, 0.0)
    ads_gun_pitch: tuple[float, float] = (0.0, 0.0)
    ads_gun_yaw: tuple[float, float] = (0.0, 0.0)
    hip_gun_accel: float = 0.0
    hip_gun_speed_max: float = 0.0
    hip_gun_speed_decay: float = 0.0
    hip_gun_static_decay: float = 0.0
    ads_gun_accel: float = 0.0
    ads_gun_speed_max: float = 0.0
    ads_gun_speed_decay: float = 0.0
    ads_gun_static_decay: float = 0.0
    gun_max_pitch: float = 10.0
    gun_max_yaw: float = 10.0
    # The first N shots of a magazine kick at a reduced percentage, as
    # ``(bullets, percent)``. The weapon files call these ``*GunKickReducedKick*``
    # and the name is only half true -- see :meth:`reduced`.
    hip_reduced: tuple[int, float] = (0, 100.0)
    ads_reduced: tuple[int, float] = (0, 100.0)
    burst_count: int = 0                     # rounds per trigger pull; 0 = not a burst
    rechamber_time: float = 0.0
    bolt_action: bool = False

    @property
    def cycle_time(self) -> float:
        return self.fire_time + (self.rechamber_time if self.bolt_action else 0.0)

    @classmethod
    def from_stats(cls, s: Mapping[str, Any]) -> "RecoilModel":
        def num(key: str, default: float = 0.0) -> float:
            v = s.get(key, default)
            try:
                return float(v)
            except (TypeError, ValueError):
                return default

        def flag(key: str) -> bool:
            return str(s.get(key, "")).strip().lower() in ("true", "1")

        def pair(a: str, b: str) -> tuple[float, float]:
            # Min/Max are signed and frequently inverted in the shipped files
            # (yaw 30 / -60). The engine lerps min->max regardless of order, so
            # keep them exactly as written rather than sorting them.
            return num(a), num(b)

        return cls(
            fire_time=num("fireTime", 0.1),
            hip_pitch=pair("hipViewKickPitchMin", "hipViewKickPitchMax"),
            hip_yaw=pair("hipViewKickYawMin", "hipViewKickYawMax"),
            ads_pitch=pair("adsViewKickPitchMin", "adsViewKickPitchMax"),
            ads_yaw=pair("adsViewKickYawMin", "adsViewKickYawMax"),
            hip_center=num("hipViewKickCenterSpeed", FALLBACK_CENTER_SPEED),
            ads_center=num("adsViewKickCenterSpeed", FALLBACK_CENTER_SPEED),
            hip_gun_pitch=pair("hipGunKickPitchMin", "hipGunKickPitchMax"),
            hip_gun_yaw=pair("hipGunKickYawMin", "hipGunKickYawMax"),
            ads_gun_pitch=pair("adsGunKickPitchMin", "adsGunKickPitchMax"),
            ads_gun_yaw=pair("adsGunKickYawMin", "adsGunKickYawMax"),
            hip_gun_accel=num("hipGunKickAccel", 0.0),
            hip_gun_speed_max=num("hipGunKickSpeedMax", 0.0),
            hip_gun_speed_decay=num("hipGunKickSpeedDecay", 0.0),
            hip_gun_static_decay=num("hipGunKickStaticDecay", 0.0),
            ads_gun_accel=num("adsGunKickAccel", 0.0),
            ads_gun_speed_max=num("adsGunKickSpeedMax", 0.0),
            ads_gun_speed_decay=num("adsGunKickSpeedDecay", 0.0),
            ads_gun_static_decay=num("adsGunKickStaticDecay", 0.0),
            gun_max_pitch=num("gunMaxPitch", 10.0),
            gun_max_yaw=num("gunMaxYaw", 10.0),
            hip_reduced=(int(num("hipGunKickReducedKickBullets", 0)),
                         num("hipGunKickReducedKickPercent", 100.0)),
            ads_reduced=(int(num("adsGunKickReducedKickBullets", 0)),
                         num("adsGunKickReducedKickPercent", 100.0)),
            burst_count=burst_size(s.get("fireType")),
            rechamber_time=num("rechamberTime"),
            bolt_action=flag("boltAction"),
        )

    def params(self, ads: bool) -> tuple[tuple[float, float], tuple[float, float], float]:
        if ads:
            return self.ads_pitch, self.ads_yaw, self.ads_center
        return self.hip_pitch, self.hip_yaw, self.hip_center

    def gun_params(
        self, ads: bool
    ) -> tuple[tuple[float, float], tuple[float, float], float, float, float, float, float, float]:
        """Gun-kick impulse bounds, spring-damper constants, and angular clamps."""
        if ads:
            return (
                self.ads_gun_pitch,
                self.ads_gun_yaw,
                self.ads_gun_accel,
                self.ads_gun_speed_max,
                self.ads_gun_speed_decay,
                self.ads_gun_static_decay,
                self.gun_max_pitch,
                self.gun_max_yaw,
            )
        return (
            self.hip_gun_pitch,
            self.hip_gun_yaw,
            self.hip_gun_accel,
            self.hip_gun_speed_max,
            self.hip_gun_speed_decay,
            self.hip_gun_static_decay,
            self.gun_max_pitch,
            self.gun_max_yaw,
        )

    def reduced(self, ads: bool) -> tuple[int, float]:
        """The magazine's opening rounds: how many, and at what percentage.

        Filed in the weapon files under ``GunKick`` names, which is misleading
        twice over. ``BG_WeaponFireRecoil`` (``BlackOpsMP.exe`` @ ``0x004E9890``)
        computes **one** scale from the percent and applies it to the view kick
        impulse *and* the gun kick impulse alike::

            scale = 1.0
            if (counter > 0)
                scale = (fullyAimed ? adsGunKickReducedKickPercent
                                    : hipGunKickReducedKickPercent) * 0.01
            ...
            004e9b7e  mulss xmm1, xmm2   ; view kick pitch *= scale
            004e9b82  mulss xmm0, xmm2   ; view kick yaw   *= scale
            ...
            004e9e0c  mulss xmm1, xmm0   ; gun kick pitch  *= scale
            004e9e24  mulss xmm1, xmm0   ; gun kick yaw    *= scale

        So it is not a gun-kick field: it scales the shot's whole recoil, and
        it is the only field outside ``ViewKick*`` that moves where a bullet
        goes. And the ads/hip choice follows the same fully-aimed test that
        picks the ads/hip kick values, so it has to follow the simulated mode
        rather than always reading the hip pair, which is what this did before
        the function was read properly.
        """
        return self.ads_reduced if ads else self.hip_reduced

    def gap_after(self, shot_index: int) -> float:
        """Seconds between shot ``shot_index`` and the next one.

        After a burst's last round the engine adds ``BURST_COOLDOWN`` on top of
        the cycle time, and the view kick keeps recentring through it -- the
        same rule as ``SpreadModel.gap_after``, where the trace is cited.
        """
        base = self.cycle_time
        if self.burst_count > 1 and (shot_index + 1) % self.burst_count == 0:
            return base + BURST_COOLDOWN
        return base


class _ViewKick:
    """One player's view-kick state, integrated exactly as the engine does.

    Checked instruction by instruction against ``iw5mp.exe``:
    ``BG_WeaponFireRecoil`` @ ``0x438680`` (the impulse, assigned into
    ``cg +0x77128``) and ``CG_UpdateViewKick`` @ ``0x4722f0`` (this loop, over
    ``cg +0x77134``). One detail the modes hide: the integrator takes the ADS
    centre speed once the ADS fraction passes 0.5, while the impulse takes the
    ADS kick only at exactly 1.0 -- identical for a gun fully aimed or not
    aimed at all, which are the only two cases simulated here.
    """

    __slots__ = ("angles", "speed", "center")

    def __init__(self, center: float):
        self.angles = [0.0, 0.0, 0.0]   # pitch, yaw, roll -- degrees
        self.speed = [0.0, 0.0, 0.0]    # degrees per second
        self.center = center

    def fire(self, pitch: float, yaw: float, scale: float) -> None:
        """Apply one shot's impulse.

        Note the assignment: a new shot *replaces* the kick velocity rather than
        adding to it, so firing faster than the view can recover does not build
        unbounded speed -- it just keeps resetting the climb.
        """
        self.speed[0] = -pitch * scale
        self.speed[1] = yaw * scale
        self.speed[2] = -0.5 * yaw * scale

    def advance(self, seconds: float) -> None:
        remaining_ms = seconds * 1000.0
        while remaining_ms > 1e-9:
            step_ms = min(remaining_ms, SUBSTEP_MS)
            dt = step_ms * 0.001
            for axis in range(3):
                a, v = self.angles[axis], self.speed[axis]
                if v == 0.0 and a == 0.0:
                    continue
                if a != 0.0:
                    # Constant acceleration back toward zero.
                    v += (-1.0 if a > 0 else 1.0) * self.center * dt
                    self.speed[axis] = v
                d = v * dt
                if a * d < 0:
                    # Travelling back toward centre is heavily damped, which is
                    # why the view snaps up fast and drifts down slowly.
                    d *= RETURN_DAMPING
                na = a + d
                if na * a < 0:            # crossed through zero: settle
                    self.angles[axis] = 0.0
                    self.speed[axis] = 0.0
                else:
                    self.angles[axis] = na
                    if na == 0.0:
                        self.speed[axis] = 0.0
                    elif abs(na) > KICK_CLAMP_DEG:
                        self.angles[axis] = math.copysign(KICK_CLAMP_DEG, na)
                        self.speed[axis] = 0.0
            remaining_ms -= step_ms

    @property
    def aim_offset(self) -> tuple[float, float]:
        """``(right, up)`` in degrees, as a shooter would read it.

        Engine pitch is positive-down and engine yaw is positive-left, so both
        are flipped here to give the orientation a scatter plot wants.
        """
        return (-self.angles[1], -self.angles[0])

    @property
    def roll_deg(self) -> float:
        """Camera roll angle in degrees."""
        return self.angles[2]


class _GunKick:
    """One player's gun-kick (visual weapon-model recoil) state.

    Transcribed instruction-for-instruction from ``iw5mp.exe``:
    ``BG_WeaponFireRecoil`` @ ``0x438680`` (which *adds* the gun-kick impulse
    into ``cg +0x6fdb4`` without negating pitch), and
    ``BG_CalculateWeaponMovement_Recoil`` @ ``0x43a3d0`` + ``0x43a260``
    (matching ``CoDWaWmp.exe`` @ ``0x426140`` + ``0x426000``).
    """

    __slots__ = ("angles", "speed", "accel", "speed_max", "speed_decay",
                 "static_decay", "max_pitch", "max_yaw")

    def __init__(
        self,
        accel: float,
        speed_max: float,
        speed_decay: float,
        static_decay: float,
        max_pitch: float,
        max_yaw: float,
    ) -> None:
        self.angles = [0.0, 0.0]   # engine pitch (+down), yaw (+left) -- degrees
        self.speed = [0.0, 0.0]    # degrees per second
        self.accel = accel
        self.speed_max = abs(speed_max)
        self.speed_decay = speed_decay
        self.static_decay = static_decay
        self.max_pitch = abs(max_pitch)
        self.max_yaw = abs(max_yaw)

    def fire(self, pitch: float, yaw: float, scale: float) -> None:
        """Add one shot's gun-kick velocity impulse.

        Unlike view kick (which replaces velocity), gun kick accumulates across
        rapid shots and keeps the raw sign: negative ``gunKickPitch`` kicks the
        muzzle upward, positive dips it downward against the camera climb.
        """
        self.speed[0] += pitch * scale
        self.speed[1] += yaw * scale

    def _step_axis(self, axis: int, dt: float, max_angle: float) -> bool:
        a = self.angles[axis]
        v = self.speed[axis]
        if abs(a) < GUN_KICK_SETTLE_ANGLE and abs(v) < GUN_KICK_SETTLE_SPEED:
            self.angles[axis] = 0.0
            self.speed[axis] = 0.0
            return True
        a += dt * v
        if a > max_angle:
            a = max_angle
            if v > 0.0:
                v = 0.0
        elif a < -max_angle:
            a = -max_angle
            if v < 0.0:
                v = 0.0
        if a > 0.0:
            v -= self.accel * dt
        elif a < 0.0:
            v += self.accel * dt
        v -= self.speed_decay * v * dt
        if v > 0.0:
            v -= self.static_decay * dt
            if v < 0.0:
                v = 0.0
        else:
            v += self.static_decay * dt
            if v > 0.0:
                v = 0.0
        if v > self.speed_max:
            v = self.speed_max
        elif v < -self.speed_max:
            v = -self.speed_max
        self.angles[axis] = a
        self.speed[axis] = v
        return False

    def advance(self, seconds: float) -> None:
        rem = seconds
        while rem > 1e-9:
            dt = rem if rem <= GUN_KICK_SUBSTEP_S else GUN_KICK_SUBSTEP_S
            rem -= dt
            s0 = self._step_axis(0, dt, self.max_pitch)
            s1 = self._step_axis(1, dt, self.max_yaw)
            if s0 and s1:
                break

    def advance_peak(self, seconds: float) -> tuple[float, float]:
        """Advance across ``seconds`` and return the signed peak ``(right, up)``
        deflection reached during the interval.

        Many rifles snap their gun-kick spring back near zero before the next
        round fires, so sampling only at shot departure misses the mid-cycle
        visual jolt the player actually sees.
        """
        best_x, best_y = self.aim_offset
        rem = seconds
        while rem > 1e-9:
            dt = rem if rem <= GUN_KICK_SUBSTEP_S else GUN_KICK_SUBSTEP_S
            rem -= dt
            s0 = self._step_axis(0, dt, self.max_pitch)
            s1 = self._step_axis(1, dt, self.max_yaw)
            gx, gy = self.aim_offset
            if abs(gx) > abs(best_x):
                best_x = gx
            if abs(gy) > abs(best_y):
                best_y = gy
            if s0 and s1:
                break
        return (best_x, best_y)

    @property
    def is_settled(self) -> bool:
        return (
            self.angles[0] == 0.0
            and self.angles[1] == 0.0
            and self.speed[0] == 0.0
            and self.speed[1] == 0.0
        )

    @property
    def aim_offset(self) -> tuple[float, float]:
        """``(right, up)`` in degrees, matching :attr:`_ViewKick.aim_offset`."""
        return (-self.angles[1], -self.angles[0])


def _norm_channel(channel: str | None) -> str:
    c = (channel or "view").strip().lower()
    return c if c in RECOIL_CHANNELS else "view"


def _pick_offset(
    view: _ViewKick, gun: _GunKick, channel: str
) -> tuple[float, float]:
    if channel == "gun":
        return gun.aim_offset
    if channel == "combined":
        vx, vy = view.aim_offset
        gx, gy = gun.aim_offset
        return (vx + gx, vy + gy)
    return view.aim_offset


def simulate(
    model: RecoilModel,
    *,
    shots: int = 30,
    ads: bool = False,
    seed: int = 0,
    channel: str = "view",
) -> list[tuple[float, float]]:
    """One trigger-hold. Returns ``(right, up)`` degrees at each shot."""
    return _hold(model, shots, ads, random.Random(seed), channel=channel)[1]


def _hold(model: RecoilModel, shots: int, ads: bool, rng: random.Random,
          *, tail: bool = True, channel: str = "view"
          ) -> tuple[_ViewKick, list[tuple[float, float]]]:
    """The trigger-hold loop itself, handing back the view-kick state as well.

    Split out of :func:`simulate` so :func:`release_seconds` can keep
    integrating after the last round without a second copy of the draw order --
    two copies of an engine transcription are how they drift apart. ``tail``
    False stops on the frame the last round leaves instead of advancing past its
    gap, which is the moment a released trigger starts recovering.
    """
    ch = _norm_channel(channel)
    (p_min, p_max), (y_min, y_max), center = model.params(ads)
    (gp_min, gp_max), (gy_min, gy_max), g_acc, g_smax, g_sdec, g_stdec, g_mp, g_my = model.gun_params(ads)
    state = _ViewKick(center)
    gun = _GunKick(g_acc, g_smax, g_sdec, g_stdec, g_mp, g_my)
    out: list[tuple[float, float]] = []

    reduced_bullets, reduced_percent = model.reduced(ads)

    for i in range(shots):
        scale = reduced_percent * 0.01 if i < reduced_bullets else 1.0
        # Draw order matches BG_WeaponFireRecoil: view pitch, view yaw, then
        # gun pitch, gun yaw.
        r1, r2 = rng.random(), rng.random()
        r3, r4 = rng.random(), rng.random()
        state.fire(p_min + r1 * (p_max - p_min),
                   y_min + r2 * (y_max - y_min), scale)
        gun.fire(gp_min + r3 * (gp_max - gp_min),
                 gy_min + r4 * (gy_max - gy_min), scale)
        gap = model.gap_after(i)
        if ch == "gun":
            # Visual gun kick peaks ~20-40 ms after each shot and often settles
            # before the next round fires; capture the signed peak of this shot.
            out.append(gun.advance_peak(gap))
            if tail or i < shots - 1:
                state.advance(gap)
        else:
            # The shot leaves the barrel on the frame the kick is applied, so
            # sample the aim state before advancing time.
            out.append(_pick_offset(state, gun, ch))
            if tail or i < shots - 1:
                state.advance(gap)
                if ch != "view":
                    gun.advance(gap)
    return state, out


def _simulate_both_trace(
    model: RecoilModel,
    *,
    shots: int,
    ads: bool,
    rng: random.Random,
    tail_seconds: float = 0.75,
    max_samples: int = 420,
) -> tuple[list[tuple[float, float, float, float, float]], list[list[float]], float, float]:
    """Run one burst integrating view kick and gun kick together.

    Returns ``(per_shot, trace, fire_duration_s, total_duration_s)`` where:
    - ``per_shot[i]`` is ``(t, view_right, view_up, gun_right, gun_up)`` at shot ``i``;
    - ``trace`` is a continuous list of ``[t, vx, vy, vr, gx, gy]`` covering the
      burst and post-burst recovery tail for smooth real-time playback.
    """
    (p_min, p_max), (y_min, y_max), center = model.params(ads)
    (gp_min, gp_max), (gy_min, gy_max), g_acc, g_smax, g_sdec, g_stdec, g_mp, g_my = model.gun_params(ads)
    view = _ViewKick(center)
    gun = _GunKick(g_acc, g_smax, g_sdec, g_stdec, g_mp, g_my)
    reduced_bullets, reduced_percent = model.reduced(ads)

    fire_dur = sum(model.gap_after(i) for i in range(max(0, shots - 1)))
    est_total = fire_dur + tail_seconds
    sample_dt = max(0.010, est_total / max(60, max_samples))

    per_shot: list[tuple[float, float, float, float, float, float, float]] = []
    trace: list[list[float]] = []

    def emit(t_now: float) -> None:
        vx, vy = view.aim_offset
        gx, gy = gun.aim_offset
        trace.append([
            round(t_now, 4),
            round(vx, 3),
            round(vy, 3),
            round(view.roll_deg, 3),
            round(gx, 3),
            round(gy, 3),
        ])

    t = 0.0
    for i in range(shots):
        scale = reduced_percent * 0.01 if i < reduced_bullets else 1.0
        r1, r2 = rng.random(), rng.random()
        r3, r4 = rng.random(), rng.random()
        view.fire(p_min + r1 * (p_max - p_min),
                  y_min + r2 * (y_max - y_min), scale)
        gun.fire(gp_min + r3 * (gp_max - gp_min),
                 gy_min + r4 * (gy_max - gy_min), scale)
        vx, vy = view.aim_offset
        gx, gy = gun.aim_offset
        t_shot = t
        emit(t)

        # Advance across the gap in sample_dt increments so fast between-shot
        # gun-kick oscillation is captured smoothly, while tracking the signed
        # peak gun-kick excursion for this shot's cycle.
        shot_gap = model.gap_after(i)
        seg = shot_gap if i < shots - 1 else max(shot_gap, tail_seconds)
        best_gx, best_gy = gx, gy
        elapsed = 0.0
        while elapsed < seg - 1e-9:
            step = min(sample_dt, seg - elapsed)
            view.advance(step)
            pgx, pgy = gun.advance_peak(step)
            if elapsed < shot_gap + 1e-9:
                if abs(pgx) > abs(best_gx):
                    best_gx = pgx
                if abs(pgy) > abs(best_gy):
                    best_gy = pgy
            elapsed += step
            t += step
            # Avoid duplicating the next shot's exact timestamp
            if i < shots - 1 and elapsed >= seg - 1e-9:
                break
            emit(t)
            if i == shots - 1:
                v_settled = (
                    view.angles[0] == 0.0 and view.angles[1] == 0.0
                    and view.speed[0] == 0.0 and view.speed[1] == 0.0
                )
                if v_settled and gun.is_settled and elapsed >= max(shot_gap, 0.15):
                    break
        per_shot.append((t_shot, vx, vy, gx, gy, best_gx, best_gy))

    return per_shot, trace, fire_dur, t


def release_seconds(
    model: RecoilModel,
    *,
    shots: int = 10,
    ads: bool = True,
    samples: int = 40,
    seed: int = 1,
    fraction: float = 0.1,
    horizon: float = 1.5,
) -> float:
    """Seconds, after a ``shots``-round hold, for the mean climb to come back.

    Clocked from the frame the last round leaves -- when a released trigger
    starts recovering -- to the first moment after the peak that the mean climb
    is down to ``fraction`` of it. The view keeps rising for a moment after the
    last kick, so the peak is searched for rather than assumed to be that frame.

    Averaged over ``samples`` holds because the kick ranges are signed and often
    straddle zero: one draw, or the midpoint of a range, can say the view does
    not move at all on a gun that plainly climbs. 0.0 for a gun whose mean climb
    is not upward; ``horizon`` if it has not recovered by then.

    The bot calibration's ``recover`` field (``botcal.recoil_curve``).
    """
    step = SUBSTEP_MS / 1000.0
    n = int(round(horizon / step))
    trace = [0.0] * (n + 1)
    for k in range(max(1, samples)):
        state, _ = _hold(model, shots, ads, random.Random(seed + k), tail=False)
        trace[0] += -state.angles[0]
        for j in range(1, n + 1):
            state.advance(step)
            trace[j] += -state.angles[0]
    peak = max(trace)
    if peak <= 0:
        return 0.0
    top = trace.index(peak)
    for j in range(top, n + 1):
        if trace[j] <= fraction * peak:
            return j * step
    return horizon


def one_burst(
    model: RecoilModel,
    *,
    shots: int = 30,
    ads: bool = False,
    seed: int | None = None,
    spread: SpreadModel | None = None,
    stance: str = "stand",
    pellets: int = 1,
    channel: str = "view",
) -> dict[str, Any]:
    """A single trigger pull: where each round went, when it left, and the
    continuous view-kick + gun-kick trace for live sight and 3D model playback.
    """
    ch = _norm_channel(channel)
    used = random.randrange(1 << 30) if seed is None else int(seed)
    per_shot, trace, fire_dur, total_dur = _simulate_both_trace(
        model, shots=shots, ads=ads, rng=random.Random(used)
    )
    srng = random.Random(f"{used}:spread")
    scale = 0.0                  # standing still before the trigger is pulled
    out: list[dict[str, Any]] = []
    for i, (t, vx, vy, gx, gy, pgx, pgy) in enumerate(per_shot):
        cone = spread.fire_cone(scale, ads, stance) if spread is not None else 0.0
        dx, dy = deflect(srng, cone) if pellets <= 1 else (0.0, 0.0)
        if ch == "gun":
            # Peak visual jolt during this shot's cycle (matches analyse(channel="gun")).
            ix, iy = pgx, pgy
        elif ch == "combined":
            ix, iy = vx + gx + dx, vy + gy + dy
        else:
            ix, iy = vx + dx, vy + dy
        out.append({
            "shot": i + 1,
            "yaw": round(ix, 4),
            "pitch": round(iy, 4),
            "aimYaw": round(vx, 4),
            "aimPitch": round(vy, 4),
            "gunYaw": round(gx, 4),
            "gunPitch": round(gy, 4),
            "gunPeakYaw": round(pgx, 4),
            "gunPeakPitch": round(pgy, 4),
            "combYaw": round(vx + gx, 4),
            "combPitch": round(vy + gy, 4),
            "spreadYaw": round(dx, 4),
            "spreadPitch": round(dy, 4),
            "cone": round(cone, 4),
            "t": round(t, 4),
        })
        gap = model.gap_after(i)
        if spread is not None:
            # The add lands after this round has gone, so it reaches only the
            # rounds behind it -- and never while fully aimed (``0x42abc0``).
            if not ads:
                scale = min(1.0, scale + spread.fire_add)
            scale = max(0.0, scale - spread.decay(stance) * gap)
    # Duration of the full burst interval (including the final shot's cycle gap,
    # matching the previous behaviour of one_burst).
    full_burst_s = sum(model.gap_after(i) for i in range(shots))
    peak_gun_up = max((abs(row[5]) for row in trace), default=0.0)
    peak_gun_yaw = max((abs(row[4]) for row in trace), default=0.0)
    return {
        "seed": used,
        "channel": ch,
        "points": out,
        "trace": trace,
        "durationMs": round(full_burst_s * 1000, 1),
        "fireDurationMs": round(fire_dur * 1000, 1),
        "traceDurationMs": round(total_dur * 1000, 1),
        "rpm": round(60.0 / model.cycle_time, 1) if model.cycle_time > 0 else 0.0,
        "pellets": max(1, pellets),
        "peakGunPitchDeg": round(peak_gun_up, 3),
        "peakGunYawDeg": round(peak_gun_yaw, 3),
    }


def analyse(
    model: RecoilModel,
    *,
    shots: int = 30,
    ads: bool = False,
    samples: int = 300,
    seed: int = 1,
    containment: float = 0.9,
    cloud_cap: int = 1500,
    channel: str = "view",
) -> dict[str, Any]:
    """Run many trigger-holds and summarise where the shots (or visual sights) land.

    Three different things get plotted from this and they answer different
    questions. The *mean* trajectory is the recoil pattern -- where the gun
    walks if you do nothing. The *cloud* is every simulated shot, which shows
    how much of that pattern is actually predictable versus random. The
    *envelope* contains ``containment`` of all shots; a plain convex hull would
    be decided by a single worst outlier and would say almost nothing.
    """
    ch = _norm_channel(channel)
    runs = [simulate(model, shots=shots, ads=ads, seed=seed + i, channel=ch)
            for i in range(max(1, samples))]

    per_shot: list[list[tuple[float, float]]] = [[] for _ in range(shots)]
    for run in runs:
        for i, pt in enumerate(run):
            per_shot[i].append(pt)

    mean: list[tuple[float, float]] = []
    climb, drift, spread_band = [], [], []
    trajectory: list[dict[str, Any]] = []
    for i, pts in enumerate(per_shot):
        if not pts:
            continue
        xs = sorted(p[0] for p in pts)
        ys = sorted(p[1] for p in pts)
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        mean.append((mx, my))
        climb.append({"x": i + 1, "y": round(my, 4)})
        # Report the spread the middle 90% of shots occupy, so one freak sample
        # cannot make a tight gun look wild.
        lo, hi = _pct(xs, 0.05), _pct(xs, 0.95)
        drift.append({"x": i + 1, "y": round(hi - lo, 4)})
        spread_band.append({"shot": i + 1, "left": round(lo, 4), "right": round(hi, 4),
                            "low": round(_pct(ys, 0.05), 4), "high": round(_pct(ys, 0.95), 4)})
        trajectory.append({"shot": i + 1, "yaw": round(mx, 4), "pitch": round(my, 4)})

    all_points = [p for run in runs for p in run]
    envelope = _hull(_contain(all_points, containment))

    step = max(1, len(all_points) // cloud_cap)
    cloud = [{"x": round(x, 3), "y": round(y, 3)} for x, y in all_points[::step]]

    (gp, gy, g_acc, g_smax, g_sdec, g_stdec, g_mp, g_my) = model.gun_params(ads)

    return {
        "channel": ch,
        "shots": trajectory,
        "mean": trajectory,
        "cloud": cloud,
        "envelope": [{"x": round(x, 4), "y": round(y, 4)} for x, y in envelope],
        "climb": climb,
        "drift": drift,
        "band": spread_band,
        "containment": containment,
        "summary": {
            "channel": ch,
            "totalClimbDeg": round(mean[-1][1], 3) if mean else 0.0,
            "maxClimbDeg": round(max((m[1] for m in mean), default=0.0), 3),
            "minClimbDeg": round(min((m[1] for m in mean), default=0.0), 3),
            "horizontalRangeDeg": round(
                max((d["y"] for d in drift), default=0.0), 3),
            # Shot 1 always lands dead on -- the kick from a shot only displaces
            # the shots after it -- so the meaningful "one shot of recoil"
            # number is where the second round goes.
            "oneShotClimbDeg": round(abs(mean[1][1]), 3) if len(mean) > 1 else 0.0,
            "centerSpeed": model.ads_center if ads else model.hip_center,
            "pitchRange": list(model.ads_pitch if ads else model.hip_pitch),
            "yawRange": list(model.ads_yaw if ads else model.hip_yaw),
            "gunKickPitch": list(gp),
            "gunKickYaw": list(gy),
            "gunKickAccel": g_acc,
            "gunKickSpeedMax": g_smax,
            "gunKickSpeedDecay": g_sdec,
            "gunKickStaticDecay": g_stdec,
            "gunMaxPitch": g_mp,
            "gunMaxYaw": g_my,
            "reducedBullets": model.reduced(ads)[0],
            "reducedPercent": model.reduced(ads)[1],
        },
    }


def _pct(sorted_vals: Sequence[float], q: float) -> float:
    """Percentile of an already-sorted list."""
    if not sorted_vals:
        return 0.0
    i = min(len(sorted_vals) - 1, max(0, int(round(q * (len(sorted_vals) - 1)))))
    return sorted_vals[i]


def _contain(points: Sequence[tuple[float, float]], fraction: float
             ) -> list[tuple[float, float]]:
    """Drop the outermost points, keeping ``fraction`` of them.

    Distance is measured from the centroid, so the region that survives is the
    bulk of the pattern rather than its worst corner.
    """
    if not points or fraction >= 1.0:
        return list(points)
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)
    ranked = sorted(points, key=lambda p: (p[0] - cx) ** 2 + (p[1] - cy) ** 2)
    keep = max(3, int(len(ranked) * fraction))
    return ranked[:keep]


def _hull(points: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """Convex hull (monotone chain) -- the outline of everywhere shots landed."""
    pts = sorted(set(points))
    if len(pts) <= 2:
        return list(pts)

    def half(seq):
        out: list[tuple[float, float]] = []
        for p in seq:
            while len(out) >= 2 and _cross(out[-2], out[-1], p) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]

    return half(pts) + half(reversed(pts))


def _cross(o, a, b) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

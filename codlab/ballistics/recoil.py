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
    # gun kick, cosmetic only -- reported, not simulated into the pattern
    hip_gun_pitch: tuple[float, float] = (0.0, 0.0)
    hip_gun_yaw: tuple[float, float] = (0.0, 0.0)
    ads_gun_pitch: tuple[float, float] = (0.0, 0.0)
    ads_gun_yaw: tuple[float, float] = (0.0, 0.0)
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


def simulate(
    model: RecoilModel,
    *,
    shots: int = 30,
    ads: bool = False,
    seed: int = 0,
) -> list[tuple[float, float]]:
    """One trigger-hold. Returns ``(right, up)`` degrees at each shot."""
    return _hold(model, shots, ads, random.Random(seed))[1]


def _hold(model: RecoilModel, shots: int, ads: bool, rng: random.Random,
          *, tail: bool = True) -> tuple[_ViewKick, list[tuple[float, float]]]:
    """The trigger-hold loop itself, handing back the view-kick state as well.

    Split out of :func:`simulate` so :func:`release_seconds` can keep
    integrating after the last round without a second copy of the draw order --
    two copies of an engine transcription are how they drift apart. ``tail``
    False stops on the frame the last round leaves instead of advancing past its
    gap, which is the moment a released trigger starts recovering.
    """
    (p_min, p_max), (y_min, y_max), center = model.params(ads)
    state = _ViewKick(center)
    out: list[tuple[float, float]] = []

    reduced_bullets, reduced_percent = model.reduced(ads)

    for i in range(shots):
        scale = reduced_percent * 0.01 if i < reduced_bullets else 1.0
        # Draw order matters only for reproducibility, but match the engine:
        # view pitch, view yaw, then the two gun-kick draws we do not simulate.
        r1, r2 = rng.random(), rng.random()
        rng.random(), rng.random()
        state.fire(p_min + r1 * (p_max - p_min),
                   y_min + r2 * (y_max - y_min), scale)
        # The shot leaves the barrel on the frame the kick is applied, so sample
        # the aim point before advancing time.
        out.append(state.aim_offset)
        if tail or i < shots - 1:
            state.advance(model.gap_after(i))
    return state, out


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
) -> dict[str, Any]:
    """A single trigger pull: where each round went, and when it left.

    :func:`analyse` answers "where do the shots go on average", which is the
    right question for tuning a weapon but not one a player ever experiences.
    This answers the other one -- "where did *that* burst go" -- and the answer
    is different every time, which is exactly the point: a gun with a tight
    average and a wide cloud does not feel like a gun with a tight both.

    A round flies along the view *plus* its kick -- ``CL_FinishMove``
    (``iw5mp.exe`` @ ``0x48a150``) builds the usercmd angles from the player's
    view angles, ``kickAngles`` and the ADS view error, nothing else -- and is
    then thrown off that line by its own draw inside the spread cone
    (:func:`~.spread.deflect`). With ``spread`` given, ``yaw``/``pitch`` are
    that impact, ``aimYaw``/``aimPitch`` the kicked aim alone and ``cone`` the
    half-angle the round was drawn from; without it, the impact is the aim.

    **Many rounds sit at exactly zero yaw, and the engine does that.** The yaw
    impulse is drawn fresh each shot and *assigned*, travel back toward centre
    runs at 6% of speed, and crossing zero stops the axis dead
    (``CG_UpdateViewKick`` @ ``0x4722f0``, transcribed in :class:`_ViewKick`).
    A small kick is out and back before the next round leaves, and a kick
    against the current offset can only drain it to zero. Pitch escapes this
    because its range is usually all one sign. The view does swing sideways
    between those rounds; the rounds just do not leave while it is out.

    The cone uses the hip scale as it stood *before* this round's own add:
    ``FireWeapon`` reads a copy of it (``gclient +0x3630``) that only
    ``0x4f9b80`` writes, outside the think that fires the round. That copy can
    be up to one server frame old, so a real round's cone can be a little wider
    than this -- decay it has not had yet. Not modelled: that lag, the
    client's frame rate quantising the fire interval, stance other than
    ``stance``, and movement.

    A pellet gun fires ``pellets`` independent draws per trigger pull, so one
    point per round would misdraw it; its points stay on the aim line and
    ``cone`` says how wide the pellets go.

    ``seed`` of None means a genuinely different burst on every call. The
    spread draws come from their own stream, so a seed deals the same kick
    pattern with or without them -- and :func:`simulate`, which the bot
    calibration reads, is untouched.
    """
    used = random.randrange(1 << 30) if seed is None else int(seed)
    pts = simulate(model, shots=shots, ads=ads, seed=used)
    srng = random.Random(f"{used}:spread")
    scale = 0.0                  # standing still before the trigger is pulled
    out: list[dict[str, Any]] = []
    t = 0.0
    for i, (x, y) in enumerate(pts):
        cone = spread.fire_cone(scale, ads, stance) if spread is not None else 0.0
        dx, dy = deflect(srng, cone) if pellets <= 1 else (0.0, 0.0)
        # simulate() samples the aim point before advancing time, so this shot
        # goes off at the time accumulated by the ones before it.
        out.append({"shot": i + 1, "yaw": round(x + dx, 4), "pitch": round(y + dy, 4),
                    "aimYaw": round(x, 4), "aimPitch": round(y, 4),
                    "cone": round(cone, 4), "t": round(t, 4)})
        gap = model.gap_after(i)
        if spread is not None:
            # The add lands after this round has gone, so it reaches only the
            # rounds behind it -- and never while fully aimed (``0x42abc0``).
            if not ads:
                scale = min(1.0, scale + spread.fire_add)
            scale = max(0.0, scale - spread.decay(stance) * gap)
        t += gap
    return {"seed": used, "points": out, "durationMs": round(t * 1000, 1),
            "rpm": round(60.0 / model.cycle_time, 1) if model.cycle_time > 0 else 0.0,
            "pellets": max(1, pellets)}


def analyse(
    model: RecoilModel,
    *,
    shots: int = 30,
    ads: bool = False,
    samples: int = 300,
    seed: int = 1,
    containment: float = 0.9,
    cloud_cap: int = 1500,
) -> dict[str, Any]:
    """Run many trigger-holds and summarise where the shots land.

    Three different things get plotted from this and they answer different
    questions. The *mean* trajectory is the recoil pattern -- where the gun
    walks if you do nothing. The *cloud* is every simulated shot, which shows
    how much of that pattern is actually predictable versus random. The
    *envelope* contains ``containment`` of all shots; a plain convex hull would
    be decided by a single worst outlier and would say almost nothing.
    """
    runs = [simulate(model, shots=shots, ads=ads, seed=seed + i) for i in range(max(1, samples))]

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

    return {
        "shots": trajectory,
        "mean": trajectory,
        "cloud": cloud,
        "envelope": [{"x": round(x, 4), "y": round(y, 4)} for x, y in envelope],
        "climb": climb,
        "drift": drift,
        "band": spread_band,
        "containment": containment,
        "summary": {
            "totalClimbDeg": round(mean[-1][1], 3) if mean else 0.0,
            "maxClimbDeg": round(max((m[1] for m in mean), default=0.0), 3),
            "horizontalRangeDeg": round(
                max((d["y"] for d in drift), default=0.0), 3),
            # Shot 1 always lands dead on -- the kick from a shot only displaces
            # the shots after it -- so the meaningful "one shot of recoil"
            # number is where the second round goes.
            "oneShotClimbDeg": round(abs(mean[1][1]), 3) if len(mean) > 1 else 0.0,
            "centerSpeed": model.ads_center if ads else model.hip_center,
            "pitchRange": list(model.ads_pitch if ads else model.hip_pitch),
            "yawRange": list(model.ads_yaw if ads else model.hip_yaw),
            "gunKickPitch": list(model.ads_gun_pitch if ads else model.hip_gun_pitch),
            "gunKickYaw": list(model.ads_gun_yaw if ads else model.hip_gun_yaw),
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

"""Hipfire spread: how wide the cone is, how fast it blooms, and the size of the
crosshair that represents it.

The important thing -- and the thing that is easy to get wrong -- is that
``hipSpreadFireAdd`` and ``hipSpreadDecayRate`` are **not degrees**. The engine
keeps one networked float, ``playerState.aimSpreadScale``, stored 0..255 and used
as a normalised 0..1 blend between the stance's minimum and maximum spread. Fire
add and decay rate act on *that* scale. Reading them as degrees makes a gun look
about five times more accurate under sustained fire than it really is.

So per shot::

    delta = hipSpreadFireAdd - decayRate * fireTime
    s     = clamp(s + delta, 0, 1)
    spread_degrees = min + (max - min) * s

There is no interior equilibrium: the map is a pure drift. Either the add beats
the decay and the cone pins to its maximum after a few rounds, or the decay wins
and the gun never blooms at all. The knife edge is exactly
``hipSpreadFireAdd == decayRate * fireTime``.

Model source: reverse-engineered from BlackOpsMP.exe and iw5mp.exe.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Mapping

from . import units

STANCES = ("stand", "crouch", "prone")

_MIN_FIELD = {"stand": "hipSpreadStandMin", "crouch": "hipSpreadDuckedMin",
              "prone": "hipSpreadProneMin"}
# T5 calls the standing cap ``hipSpreadMax``; IW5 spells it ``hipSpreadStandMax``.
_MAX_FIELD = {"stand": ("hipSpreadMax", "hipSpreadStandMax"),
              "crouch": ("hipSpreadDuckedMax",), "prone": ("hipSpreadProneMax",)}
_DECAY_SCALE = {"stand": None, "crouch": "hipSpreadDuckedDecay",
                "prone": "hipSpreadProneDecay"}

#: The engine draws the reticle in a 640x480 virtual screen and folds in a 3/4
#: factor to turn the horizontal FOV dvar into a vertical half-angle.
VIRTUAL_HEIGHT = 480.0
FOV_ASPECT_FOLD = 0.75

#: Seconds the engine waits after a burst's last round, on top of that round's
#: ``fireTime``. No weapon field sets it in either game: BlackOpsMP.exe reads
#: the dvar ``player_burstFireCooldown`` (default 0.2, applied at ``0x7c0976``)
#: and iw5mp.exe hard-codes 200.0 ms (``0x7e77a0``, applied at ``0x42d1da``).
#: Verified in IW5/T5: burst weapons wait 0.2 s after the last round.
BURST_COOLDOWN = 0.2


def burst_size(fire_type: Any) -> int:
    """Rounds per trigger pull: 3 for ``3-Round Burst``, 0 otherwise.

    ``fireType`` is the only place either game keeps it; there is no
    ``burstCount`` field in the weapon data of T5 or IW5.
    """
    ft = str(fire_type or "").strip().lower()
    if ft.endswith("-round burst"):
        try:
            return int(ft.split("-", 1)[0])
        except ValueError:
            return 0
    return 0


@dataclass(slots=True)
class SpreadModel:
    """The spread-relevant slice of a weapon."""

    fire_time: float
    fire_add: float            # normalised units per shot, NOT degrees
    decay_rate: float          # normalised units per second, NOT degrees
    move_add: float
    turn_add: float
    ads_spread: float          # degrees
    reticle_min_ofs: float
    per_stance: dict[str, tuple[float, float]]   # stance -> (min_deg, max_deg)
    decay_scale: dict[str, float]
    burst_count: int = 0                     # rounds per trigger pull; 0 = not a burst
    rechamber_time: float = 0.0
    bolt_action: bool = False

    @property
    def cycle_time(self) -> float:
        return self.fire_time + (self.rechamber_time if self.bolt_action else 0.0)

    @classmethod
    def from_stats(cls, s: Mapping[str, Any]) -> "SpreadModel":
        def num(key: str, default: float = 0.0) -> float:
            v = s.get(key, default)
            try:
                return float(v)
            except (TypeError, ValueError):
                return default

        def flag(key: str) -> bool:
            return str(s.get(key, "")).strip().lower() in ("true", "1")

        def first(keys: tuple[str, ...], default: float) -> float:
            for k in keys:
                if k in s:
                    return num(k, default)
            return default

        per: dict[str, tuple[float, float]] = {}
        scale: dict[str, float] = {}
        for st in STANCES:
            lo = num(_MIN_FIELD[st])
            hi = first(_MAX_FIELD[st], lo)
            per[st] = (lo, max(lo, hi))
            f = _DECAY_SCALE[st]
            scale[st] = num(f, 1.0) if f else 1.0
        return cls(
            fire_time=num("fireTime", 0.1),
            fire_add=num("hipSpreadFireAdd"),
            decay_rate=num("hipSpreadDecayRate"),
            move_add=num("hipSpreadMoveAdd"),
            turn_add=num("hipSpreadTurnAdd"),
            ads_spread=num("adsSpread"),
            reticle_min_ofs=num("reticleMinOfs"),
            per_stance=per,
            decay_scale=scale,
            burst_count=burst_size(s.get("fireType")),
            rechamber_time=num("rechamberTime"),
            bolt_action=flag("boltAction"),
        )

    # -- the state machine --------------------------------------------------

    def bounds(self, stance: str = "stand") -> tuple[float, float]:
        return self.per_stance.get(stance, self.per_stance["stand"])

    def decay(self, stance: str) -> float:
        return self.decay_rate * self.decay_scale.get(stance, 1.0)

    def degrees(self, s: float, stance: str = "stand") -> float:
        """Cone half-angle for a normalised spread scale."""
        lo, hi = self.bounds(stance)
        return lo + (hi - lo) * max(0.0, min(1.0, s))

    def fire_cone(self, s: float, ads: bool, stance: str = "stand") -> float:
        """Half-angle, in degrees, of the cone a round is actually fired into.

        Not the crosshair's cone. ``FireWeapon`` (``iw5mp.exe`` @ ``0x530920``)
        takes the stance's min/max from ``0x438950`` and ``adsSpread`` from
        ``0x434580`` and blends them by the ADS fraction ``pf``::

            hip  = min + (max - min) * s
            ads  = adsSpread + (max - adsSpread) * s
            cone = hip * (1 - pf) + ads * pf

        So a fully aimed round is only ``adsSpread`` while the scale is at
        zero; the scale would widen it toward the hip maximum. What keeps an
        aimed spray tight is that the scale cannot grow while fully aimed: the
        per-shot add returns early at ``pf == 1.0`` (``0x42abc0``), and the
        continuous update skips the move and turn adds and only decays
        (``0x428526``).
        """
        lo, hi = self.bounds(stance)
        s = max(0.0, min(1.0, s))
        if ads:
            return self.ads_spread + (hi - self.ads_spread) * s
        return lo + (hi - lo) * s

    def gap_after(self, shot_index: int) -> float:
        """Seconds between shot ``shot_index`` (from zero) and the next one."""
        base = self.cycle_time
        if self.burst_count > 1 and (shot_index + 1) % self.burst_count == 0:
            return base + BURST_COOLDOWN
        return base

    def delta_per_shot(self, stance: str = "stand", moving: bool = False) -> float:
        dec = 0.0 if moving else self.decay(stance)
        gap = self.cycle_time
        if self.burst_count > 1:
            gap += BURST_COOLDOWN / self.burst_count
        return self.fire_add - dec * gap

    def rest_scale(self, moving: bool = False) -> float:
        """Where the scale sits before you pull the trigger.

        Movement pushes it up continuously and suppresses decay entirely, so a
        moving player's cone only ever grows.
        """
        return min(1.0, self.move_add) if moving else 0.0

    def shots_to_max(self, stance: str = "stand", moving: bool = False) -> int | None:
        start = self.rest_scale(moving)
        if start >= 1.0:
            return 0
        if self.burst_count <= 1:
            d = self.delta_per_shot(stance, moving)
            if d <= 0:
                return None
            return math.ceil((1.0 - start) / d)
        # Simulate shot-by-shot for burst weapons so intra-burst spikes that
        # hit 1.0 before the inter-burst cooldown are reported accurately.
        dec = 0.0 if moving else self.decay(stance)
        s = start
        for n in range(1, 500):
            s = min(1.0, s + self.fire_add)
            if s >= 1.0 - 1e-9:
                return n
            s = max(start, s - dec * self.gap_after(n - 1))
        return None

    def steady_scale(self, stance: str = "stand", moving: bool = False) -> float:
        d = self.delta_per_shot(stance, moving)
        if d > 0:
            return 1.0
        if d < 0:
            return self.rest_scale(moving)
        return min(1.0, self.rest_scale(moving) + self.fire_add)

    def timeline(self, duration: float, stance: str = "stand",
                 moving: bool = False) -> list[tuple[float, float]]:
        """``(t, spread_degrees)`` while holding the trigger, one point per shot.

        Decay runs between shots, so the curve is a rising sawtooth: a jump at
        each round, a slide back during the gap -- a long one after each burst
        of a burst weapon (see :meth:`gap_after`).
        """
        if self.cycle_time <= 0:
            return [(0.0, self.degrees(self.rest_scale(moving), stance))]
        dec = 0.0 if moving else self.decay(stance)
        s = self.rest_scale(moving)
        out = [(0.0, self.degrees(s, stance))]
        t = 0.0
        n = 0
        while t <= duration:
            s = min(1.0, s + self.fire_add)             # the shot
            out.append((t, self.degrees(s, stance)))
            gap = self.gap_after(n)
            # The gap is a straight slide, so its two ends describe it exactly
            # -- unless the scale bottoms out part way through, which needs its
            # corner marked or a straight line cuts it off. A gap running past
            # the end of the chart ends where the chart does, at the value it
            # has reached by then: a burst cooldown is long enough that
            # plotting its far end there would draw a drop that never happens.
            end = min(t + gap, duration)
            if dec > 0 and 0.0 < s < dec * (end - t):
                out.append((t + s / dec, self.degrees(0.0, stance)))
            out.append((end, self.degrees(max(0.0, s - dec * (end - t)), stance)))
            t += gap
            s = max(0.0, s - dec * gap)                 # the gap
            n += 1
        return out

    def bloom(self, duration: float, stance: str = "stand", moving: bool = False,
              release: float | None = None, samples: int = 300
              ) -> tuple[list[tuple[float, float]], list[float], float]:
        """The cone through a burst *and* the recovery afterwards.

        :meth:`timeline` answers "how wide is it on shot n", which is what a
        line chart wants. An animation wants something different: the cone at
        an arbitrary instant, sampled evenly in time, carried on past the last
        round so the decay is visible. Returns ``(points, shot_times, cycle)``.
        """
        ft = self.fire_time if self.fire_time > 0 else 0.1
        dec = 0.0 if moving else self.decay(stance)
        floor = self.rest_scale(moving)
        # Long enough to fall from the cap back to rest, so the loop shows the
        # whole story rather than cutting off mid-recovery.
        if release is None:
            release = 0.8 if dec <= 0 else max(0.6, min(3.0, 1.0 / dec))
        total = max(duration + release, ft)
        dt = total / max(30, samples)

        s = floor
        pts: list[tuple[float, float]] = []
        shots: list[float] = []
        next_shot = 0.0
        i = 0
        while True:
            t = i * dt
            if t > total + 1e-9:
                break
            while next_shot <= t + 1e-9 and next_shot <= duration + 1e-9:
                s = min(1.0, s + self.fire_add)
                gap = self.gap_after(len(shots))
                shots.append(round(next_shot, 4))
                next_shot += gap if gap > 0 else ft
            pts.append((t, self.degrees(s, stance)))
            s = max(floor, s - dec * dt)
            i += 1
        return pts, shots, total

    # -- screen geometry ------------------------------------------------------

    def crosshair_px(self, spread_deg: float, fov: float, screen_height: int,
                     crosshair_scale: float = 1.0) -> float:
        """Distance from screen centre to a reticle blade, in real pixels.

        This is the engine's own calculation: project the cone half-angle
        through the vertical FOV onto a 480-unit virtual screen, floor it at the
        weapon's ``reticleMinOfs``, then scale to the real resolution.
        """
        tan_half = math.tan(math.radians(max(1.0, fov) / 2.0)) * FOV_ASPECT_FOLD
        if tan_half <= 0:
            return 0.0
        gap480 = (VIRTUAL_HEIGHT / 2.0) * math.tan(
            math.radians(max(0.0, spread_deg) * crosshair_scale)) / tan_half
        gap480 = max(gap480, self.reticle_min_ofs)
        return gap480 * (screen_height / VIRTUAL_HEIGHT)

    def cone_width_units(self, spread_deg: float, distance_units: float) -> float:
        """Full width of the cone, in game units, at a given distance."""
        return 2.0 * distance_units * math.tan(math.radians(max(0.0, spread_deg)))


def deflect(rng: random.Random, cone_deg: float) -> tuple[float, float]:
    """One round's offset from the line it was aimed along, ``(right, up)`` degrees.

    ``Bullet_RandomDir`` (``iw5mp.exe`` @ ``0x4f5190``) makes two draws from the
    game's LCG (``0x421ed0``: ``*214013 + 2531011``, top 15 bits / 32768)::

        theta = rand() * 360      # which way round the aim line
        r     = rand()            # how far out, 0..1 -- NOT sqrt(rand())

    and ``Bullet_Endpos`` (``0x4f5210``) scales ``(r cos theta, r sin theta)`` by
    ``tan(cone) * range`` along the view's right and up vectors.

    The radius is uniform in *distance*, not in area, so rounds crowd the
    middle of the cone: half of them land inside half its radius, where a
    uniform disc would put a quarter there.

    Returned as the yaw and elevation of that end point, so the true angle off
    the aim line is ``atan(r * tan(cone))`` and never exceeds the cone.
    """
    if cone_deg <= 0.0:
        return 0.0, 0.0
    theta = math.radians(rng.random() * 360.0)
    reach = rng.random() * math.tan(math.radians(cone_deg))
    right, up = reach * math.cos(theta), reach * math.sin(theta)
    return (math.degrees(math.atan(right)),
            math.degrees(math.atan2(up, math.hypot(1.0, right))))


def analyse(
    model: SpreadModel,
    *,
    stance: str = "stand",
    moving: bool = False,
    duration: float = 2.0,
    fov: float = 65.0,
    screen_height: int = 1080,
    distance_m: float = 10.0,
) -> dict[str, Any]:
    """Everything the spread tab needs for one weapon."""
    lo, hi = model.bounds(stance)
    rest_deg = model.degrees(model.rest_scale(moving), stance)
    steady_deg = model.degrees(model.steady_scale(stance, moving), stance)

    tl = model.timeline(duration, stance, moving)
    step = max(1, len(tl) // 500)
    pts = [{"x": round(t, 4), "y": round(v, 4)} for t, v in tl[::step]]
    bloom_pts, shot_times, cycle = model.bloom(duration, stance, moving)

    dist_units = units.metres_to_units(distance_m)
    n_to_max = model.shots_to_max(stance, moving)
    return {
        "minDeg": round(rest_deg, 4),
        "maxDeg": round(hi, 4),
        "restDeg": round(rest_deg, 4),
        "steadyDeg": round(steady_deg, 4),
        "adsDeg": round(model.ads_spread, 4),
        "shotsToMax": n_to_max,
        "timeToMaxMs": (None if n_to_max is None
                        else round(sum(model.gap_after(i) for i in range(max(0, n_to_max - 1))) * 1000, 1)),
        "deltaPerShot": round(model.delta_per_shot(stance, moving), 4),
        "bloomsToMax": n_to_max is not None,
        "overTime": pts,
        "crosshair": {
            "minPx": round(model.crosshair_px(rest_deg, fov, screen_height), 2),
            "maxPx": round(model.crosshair_px(hi, fov, screen_height), 2),
            "steadyPx": round(model.crosshair_px(steady_deg, fov, screen_height), 2),
        },
        "coneAtDistance": {
            "distanceM": distance_m,
            "minWidthM": round(units.units_to_metres(
                model.cone_width_units(rest_deg, dist_units)), 3),
            "maxWidthM": round(units.units_to_metres(
                model.cone_width_units(hi, dist_units)), 3),
        },
        "stances": [
            {"stance": st, "min": round(model.degrees(model.rest_scale(moving), st), 4),
             "max": round(model.bounds(st)[1], 4),
             "minPx": round(model.crosshair_px(
                 model.degrees(model.rest_scale(moving), st), fov, screen_height), 2),
             "maxPx": round(model.crosshair_px(model.bounds(st)[1], fov, screen_height), 2)}
            for st in STANCES
        ],
        # Evenly-spaced-in-time samples for the bloom animation, carried past
        # the last round so the recovery is part of the loop.
        "bloom": {
            "cycle": round(cycle, 3),
            "firing": round(duration, 3),
            "shots": shot_times,
            "points": [{"t": round(t, 3), "deg": round(v, 4),
                        "px": round(model.crosshair_px(v, fov, screen_height), 2)}
                       for t, v in bloom_pts],
        },
        "fireAdd": model.fire_add,
        "decayRate": model.decay_rate,
        "rpm": round(units.rpm(model.cycle_time), 1),
    }

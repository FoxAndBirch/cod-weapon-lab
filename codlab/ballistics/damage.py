"""Damage over range, shots to kill, and time to kill.

The falloff model is the same in both engines and is about as simple as it gets:
full ``damage`` out to ``maxDamageRange``, ``minDamage`` from ``minDamageRange``
onward, and a straight line between the two. Everything interesting comes from
what that does to the *shots* needed, because that is a step function -- a one
point damage change can move a breakpoint and take a whole bullet off the kill.

**Shotguns need more than that.** A pellet gun's damage per trigger pull is not
``damage x pellets``: the pellets are scattered across a cone, and past a few
metres most of them miss. Black Ops' SPAS fires 8 pellets doing 10 each at long
range, so a naive reading says 80 damage -- a two-shot kill at any distance,
which is obviously not the gun anyone has played. How many land is
:meth:`DamageModel.expected_hits`, which follows the engine's own draw -- and
in MW3 one pellet of every pull is not drawn at all.

Shotguns also stop dead. The engine traces a spread weapon's pellets only as far
as its own ``minDamageRange`` -- past that they do not exist, so damage is zero
rather than ``minDamage``. Everything else is traced to the global
``bulletrange`` dvar (8192 units, about 208 m). Straight from
``BlackOpsMP.exe`` at 0x00414C48::

    cmp   dword [ecx+0x20], 3        ; weapClass == WEAPCLASS_SPREAD?
    jne   use_bulletrange
    mov   edx, [eax+0x348]           ; shotCount
    movss xmm0, [eax+0x7ac]          ; minDamageRange -> the trace range
    jmp   fire
  use_bulletrange:
    mov   eax, [bulletrange_dvar]
    movss xmm0, [eax+0x18]
    mov   [esp+0xc], 1               ; a single bullet

So ``minDamageRange`` means two different things depending on the weapon: for a
rifle it is where damage stops dropping, for a shotgun it is where the pellets
stop existing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping

from . import units

DEFAULT_HEALTH = 100.0

#: The trace limit for a bullet that is not a pellet. Beyond this it simply
#: does not arrive. Black Ops reads the ``bulletrange`` dvar (default 8192);
#: Modern Warfare 3 has no such dvar but hard-codes the same 8192.0
#: (``Bullet_Fire`` @ ``0x4f6c56`` in ``iw5mp.exe``, loading ``0x7f3344``).
DEFAULT_BULLET_RANGE = {"t4": 8192.0, "t5": 8192.0, "iw5": 8192.0}

#: Games that hand every pellet gun one pellet which is not drawn at random.
#: ``iw5mp.exe``'s ``Bullet_Fire`` (``0x4f6b80``) draws ``shotCount - 1``
#: pellets and then calls ``0x4f6890``, which deals one pellet's damage to every
#: enemy within the pellet range whose bearing lies inside the cone and who can
#: be traced to. Black Ops draws all ``shotCount`` (``0x414c20``) and has no
#: such pass.
CONE_PELLET_GAMES = frozenset({"iw5"})

#: A standing player, in game units, used as the thing pellets have to hit.
TARGET_WIDTH_UNITS = 20.0
TARGET_HEIGHT_UNITS = 70.0

# Which weapon-file multiplier applies to each place you can hit someone.
REGIONS: dict[str, tuple[str, str]] = {
    "head": ("locHead", "Head"),
    "helmet": ("locHelmet", "Helmet"),
    "neck": ("locNeck", "Neck"),
    "torso": ("locTorsoUpper", "Upper torso"),
    "stomach": ("locTorsoLower", "Lower torso"),
    "limb": ("locRightArmUpper", "Limb"),
    "leg": ("locRightLegUpper", "Leg"),
}


@dataclass(slots=True)
class DamageModel:
    """The damage-relevant slice of a weapon, in native game units."""

    damage: float
    min_damage: float
    max_range: float          # game units
    min_range: float          # game units
    fire_time: float          # seconds between shots
    pellets: int = 1
    burst_count: int = 0
    burst_cooldown: float = 0.0
    multipliers: dict[str, float] = field(default_factory=dict)
    #: Cone half-angle the pellets scatter within, degrees. Only meaningful for
    #: multi-pellet weapons; single bullets are assumed to be aimed.
    spread_deg: float = 0.0
    #: Hard trace limit in game units; 0 means no limit. For spread weapons the
    #: engine sets this to minDamageRange, so it is not merely a formality.
    bullet_range: float = 0.0
    #: WEAPCLASS_SPREAD. Decides both the pellet count and the trace limit.
    is_spread: bool = False
    #: Seconds the engine adds between rounds to work the action -- but **only**
    #: when ``bolt_action`` is set. See ``cycle_time``.
    rechamber_time: float = 0.0
    #: WeaponDef + 0x773. The only thing that decides whether ``rechamber_time``
    #: is charged; byte-verified in ``iw5mp.exe`` (NOTES §2).
    bolt_action: bool = False
    #: One pellet of each pull lands on a target inside the cone rather than
    #: being drawn (see ``CONE_PELLET_GAMES``). Set from ``game``.
    cone_pellet: bool = False

    @property
    def cycle_time(self) -> float:
        """Seconds between one round leaving and the next being able to.

        ``fire_time`` alone is the trigger interval, which is the whole story
        for every weapon in the game **except** the six that work an action
        between rounds. For those the engine enters a rechamber state once the
        fire time has run down and assigns ``rechamber_time`` on top -- so the
        two are sequential and the real interval is their sum.

        Gated on ``bolt_action`` and nothing else. ``rechamberTime`` is 0.100 on
        nearly every gun in MW3 and the engine never reads it there; the
        Dragunov ships 1.000 with ``boltAction`` false, so treating the field as
        universal makes a fast semi-auto twenty times too slow. Verified in the
        binary rather than inferred -- the rechamber state machine at
        ``0x428840`` returns immediately when ``BG_WeaponIsBoltAction`` is
        false, and the sole caller of the ``rechamberTime`` accessor sits past
        that gate. Full trace in NOTES §2.

            L96A1    0.266 + 0.930 = 1.196   (50 rpm, not 226)
            KSG      0.365 + 0.629 = 0.994
            Barrett  0.050 + 0     = 0.050   (boltAction false; 0.100 is inert)
        """
        return self.fire_time + (self.rechamber_time if self.bolt_action else 0.0)

    @classmethod
    def from_stats(cls, s: Mapping[str, Any], game: str | None = None) -> "DamageModel":
        """``game`` is the game id (``"t5"``, ``"iw5"``), for the rules the two
        engines apply differently to pellet guns. ``None`` applies neither
        game's extras -- the Black Ops rules, which are the plainer of the two.
        """
        def num(key: str, default: float = 0.0) -> float:
            v = s.get(key, default)
            try:
                return float(v)
            except (TypeError, ValueError):
                return default

        def flag(key: str) -> bool:
            return str(s.get(key, "")).strip().lower() in ("true", "1")

        mult = {k: num(fieldname, 1.0) for k, (fieldname, _) in REGIONS.items()}
        # A shotgun's pellets scatter by its ADS cone when aimed, which is the
        # generous case; hipfire is wider still and covered on the spread tab.
        # Aimed is exactly adsSpread in MW3: the hip scale cannot grow while
        # fully aimed (NOTES, "Where a round goes inside the cone").
        spread = num("adsSpread")
        if not spread:
            spread = num("hipSpreadStandMin")
        from .spread import BURST_COOLDOWN, burst_size

        is_spread = str(s.get("weaponClass", "")).lower() == "spread"
        # MW3 fires a spread-class weapon as pellets only when its rounds are
        # not explosive (0x438f00 -> 0x4311b0 reads bBulletExplosiveDamage);
        # otherwise it is one bullet on the ordinary trace. No stock gun does.
        pellet_gun = is_spread and not (game == "iw5" and flag("bBulletExplosiveDamage"))
        pellets = max(1, int(num("shotCount", 1))) if pellet_gun else 1
        burst_count = burst_size(s.get("fireType")) or int(num("burstCount", 0))
        burst_cooldown = num("burstFireCooldown", 0.0)
        if burst_count > 1 and burst_cooldown <= 0.0:
            burst_cooldown = BURST_COOLDOWN
        return cls(
            is_spread=pellet_gun,
            spread_deg=spread,
            damage=num("damage"),
            min_damage=num("minDamage"),
            max_range=num("maxDamageRange"),
            min_range=num("minDamageRange"),
            fire_time=num("fireTime", 0.1),
            pellets=pellets,
            burst_count=burst_count,
            burst_cooldown=burst_cooldown,
            multipliers=mult,
            # A shotgun's pellets are traced only to minDamageRange -- in MW3
            # too: Bullet_Fire takes it from 0x432a60's first output, which is
            # WeaponDef +0x6a8, minDamageRange.
            bullet_range=num("minDamageRange") if pellet_gun else 0.0,
            rechamber_time=num("rechamberTime"),
            bolt_action=flag("boltAction"),
            cone_pellet=pellet_gun and pellets > 1 and game in CONE_PELLET_GAMES,
        )

    # -- the curve ---------------------------------------------------------

    def at(self, distance_units: float, region: str = "torso") -> float:
        """Damage of one bullet at a distance, including the hit multiplier."""
        base = self._falloff(distance_units)
        return base * self.multipliers.get(region, 1.0)

    def _falloff(self, d: float) -> float:
        lo, hi = self.max_range, self.min_range
        if d <= lo or hi <= lo:
            return self.damage
        if d >= hi:
            return self.min_damage
        t = (d - lo) / (hi - lo)
        return self.damage + (self.min_damage - self.damage) * t

    def expected_hits(self, distance_units: float) -> float:
        """How many pellets of one trigger pull land on a player aimed at.

        Each drawn pellet leaves at ``theta = rand() * 360`` and a radius of
        ``rand() * tan(cone)`` -- linear in the radius, not its square root --
        in both games (``Bullet_RandomDir``: ``0x4f5190`` in ``iw5mp.exe``,
        ``0x826e10`` in ``BlackOpsMP.exe``). So pellets crowd the middle of the
        cone, where the target is, and the share that lands falls off with the
        distance rather than its square. Modeling the cone as a uniform disc
        had the stock
        MW3 shotguns landing 1.1-1.9 pellets at 15 m; the draw and the cone
        pellet below make it 3.0-4.2, and shots to kill there roughly halve.

        In MW3 one pellet is not drawn at all: it lands on anyone inside the
        cone and the pellet range (``cone_pellet``), which a target on the aim
        line always is. So an MW3 shotgun lands ``(n - 1) * share + 1``.
        """
        if self.pellets <= 1 or self.spread_deg <= 0 or distance_units <= 0:
            return float(self.pellets)
        radius = distance_units * math.tan(math.radians(self.spread_deg))
        share = _hit_share(TARGET_WIDTH_UNITS / 2.0, TARGET_HEIGHT_UNITS / 2.0, radius)
        if self.cone_pellet:
            return (self.pellets - 1) * share + 1.0
        return self.pellets * share

    def per_shot(self, distance_units: float, region: str = "torso",
                 all_pellets: bool = False) -> float:
        """Damage of one trigger pull.

        For a single-bullet weapon this is just the bullet. For a pellet gun it
        is the *expected* damage once the cone is taken into account, unless
        ``all_pellets`` asks for the every-pellet-connects best case.
        """
        if self.bullet_range and distance_units > self.bullet_range:
            return 0.0
        count = float(self.pellets) if all_pellets else self.expected_hits(distance_units)
        return self.at(distance_units, region) * count

    def shots_to_kill(self, distance_units: float, region: str = "torso",
                      health: float = DEFAULT_HEALTH,
                      all_pellets: bool = False) -> float:
        d = self.per_shot(distance_units, region, all_pellets)
        if d <= 0:
            return math.inf
        return math.ceil(health / d)

    def time_to_kill(self, distance_units: float, region: str = "torso",
                     health: float = DEFAULT_HEALTH,
                     all_pellets: bool = False) -> float:
        """Seconds from the first bullet landing to the last. Bursts included.

        The gap between rounds is ``cycle_time``, not ``fire_time``, so a
        bolt-action is charged for working the action. That moves this figure
        for exactly four weapons -- the L96A1 and the three pump shotguns; the
        other two bolt guns one-shot at any sane range, so their TTK is 0 either
        way and every non-bolt weapon has ``cycle_time == fire_time``.

        Burst weapons are unaffected on purpose as well as in practice: none of
        them is bolt-action, so within a burst the two are the same number.
        """
        stk = self.shots_to_kill(distance_units, region, health, all_pellets)
        if not math.isfinite(stk) or stk <= 1:
            return 0.0
        gaps = stk - 1
        if self.burst_count and self.burst_count > 1 and self.burst_cooldown > 0:
            # Every gap pays cycle_time; after each completed burst, the engine
            # adds burst_cooldown sequentially on top (matching SpreadModel/RecoilModel).
            breaks = math.floor(gaps / self.burst_count)
            return gaps * self.cycle_time + breaks * self.burst_cooldown
        return gaps * self.cycle_time

    # -- curves for plotting -------------------------------------------------

    def breakpoints(self, health: float = DEFAULT_HEALTH,
                    region: str = "torso") -> list[tuple[float, int]]:
        """Distances where the shots-to-kill steps up, in game units.

        Solved rather than sampled, so the step lands on the exact unit the
        engine would -- a chart that samples every metre can be a metre wrong
        about the most important number on it.
        """
        out: list[tuple[float, int]] = []
        near = self.shots_to_kill(0, region, health)
        max_d = self.bullet_range if self.bullet_range > 0 else max(self.min_range, 1.0) * 2.0
        far = self.shots_to_kill(max_d, region, health)
        if not (math.isfinite(near) and math.isfinite(far)) or near == far:
            return out
        if self.pellets > 1:
            # Expected pellet hits fall nonlinearly with distance, so bisect on
            # per_shot(d) within [0, max_d] for each integer STK transition.
            lo_bound = 0.0
            for n in range(int(near), int(far)):
                need = health / n
                lo, hi = lo_bound, max_d
                if self.per_shot(lo, region, all_pellets=False) < need:
                    continue
                if self.per_shot(hi, region, all_pellets=False) >= need:
                    continue
                for _ in range(32):
                    mid = 0.5 * (lo + hi)
                    if self.per_shot(mid, region, all_pellets=False) >= need:
                        lo = mid
                    else:
                        hi = mid
                if 0 < hi <= max_d:
                    out.append((hi, n + 1))
                    lo_bound = lo
            return out
        mult = self.multipliers.get(region, 1.0) * self.pellets
        if mult <= 0:
            return out
        for n in range(int(near), int(far)):
            # Damage per shot at which n bullets stop being enough.
            need = health / n
            raw = need / mult
            d = self._invert(raw)
            if d is not None and 0 < d <= self.min_range:
                out.append((d, n + 1))
        return out

    def _invert(self, target_damage: float) -> float | None:
        """Distance at which the falloff curve drops below ``target_damage``."""
        hi_d, lo_d = self.damage, self.min_damage
        if hi_d == lo_d or target_damage <= lo_d:
            return None
        if target_damage >= hi_d:
            # The gun deals exactly enough right up to the edge of full damage,
            # then loses a bullet the moment falloff starts. Common whenever the
            # damage divides health evenly -- the M60's 50 into 100, say -- and
            # it is a real breakpoint, not an absent one.
            return self.max_range if target_damage == hi_d else None
        t = (hi_d - target_damage) / (hi_d - lo_d)
        return self.max_range + t * (self.min_range - self.max_range)


def curves(
    model: DamageModel,
    *,
    max_range_display: float,
    display_units: str = "m",
    region: str = "torso",
    health: float = DEFAULT_HEALTH,
    samples: int = 240,
    all_pellets: bool = False,
) -> dict[str, Any]:
    """Damage / STK / TTK series ready for the chart, in display units."""
    max_units = units.from_display(max_range_display, display_units)
    step = max_units / max(1, samples)

    # Sample evenly, but force a sample either side of every breakpoint so the
    # step function draws as a step rather than a ramp.
    xs = [i * step for i in range(samples + 1)]
    for d, _ in model.breakpoints(health, region):
        if 0 < d <= max_units:
            xs += [max(0.0, d - 1e-3), d + 1e-3]
    xs = sorted(set(xs))

    damage_pts, stk_pts, ttk_pts = [], [], []
    for d in xs:
        x = units.convert(d, display_units)
        damage_pts.append({"x": x, "y": round(model.per_shot(d, region, all_pellets), 3)})
        s = model.shots_to_kill(d, region, health, all_pellets)
        stk_pts.append({"x": x, "y": (None if not math.isfinite(s) else s)})
        t = model.time_to_kill(d, region, health, all_pellets)
        ttk_pts.append({"x": x, "y": (None if not math.isfinite(t) else round(t * 1000, 1))})

    marks = [{"x": units.convert(model.max_range, display_units),
              "label": "full damage to"}]
    if model.is_spread:
        # For a shotgun these are the same line and it means the harsher thing.
        marks.append({"x": units.convert(model.min_range, display_units),
                      "label": "pellets stop"})
    else:
        marks.append({"x": units.convert(model.min_range, display_units),
                      "label": "min damage from"})
        if model.bullet_range:
            marks.append({"x": units.convert(model.bullet_range, display_units),
                          "label": "bullets stop"})
    return {
        "damage": damage_pts,
        "stk": [p for p in stk_pts if p["y"] is not None],
        "ttk": [p for p in ttk_pts if p["y"] is not None],
        "marks": [m for m in marks if 0 < m["x"] <= max_range_display],
        "breakpoints": [
            {"range": round(units.convert(d, display_units), 2), "shots": n}
            for d, n in model.breakpoints(health, region)
            if units.convert(d, display_units) <= max_range_display
        ],
        "summary": {
            "damage": model.damage,
            "minDamage": model.min_damage,
            "maxRange": round(units.convert(model.max_range, display_units), 2),
            "minRange": round(units.convert(model.min_range, display_units), 2),
            # cycle_time, not fire_time: a bolt-action's trigger interval is
            # not its rate of fire. The L96A1 reads 50 rpm here, not 226.
            "rpm": round(units.rpm(model.cycle_time), 1),
            "pellets": model.pellets,
            "stkClose": _finite(model.shots_to_kill(0, region, health, all_pellets)),
            "stkFar": _finite(model.shots_to_kill(model.min_range, region, health, all_pellets)),
            "ttkCloseMs": round(model.time_to_kill(0, region, health, all_pellets) * 1000, 1),
            "ttkFarMs": round(model.time_to_kill(model.min_range, region, health,
                                                 all_pellets) * 1000, 1),
            "pelletSpreadDeg": round(model.spread_deg, 3),
            "bulletRange": (round(units.convert(model.bullet_range, display_units), 1)
                            if model.bullet_range else None),
            "effectiveRange": _effective_range(model, region, health, display_units,
                                               all_pellets),
        },
    }


def _finite(v: float) -> float | None:
    return None if not math.isfinite(v) else v


def _hit_share(half_w: float, half_h: float, radius: float) -> float:
    """Share of pellets landing on a centred rectangle, for the engine's draw.

    With the angle uniform and the radius uniform on ``[0, radius]``, the
    chance of landing inside a region is the average, over the angle, of how
    far out along that ray the region reaches, as a fraction of ``radius``::

        share = (1 / 2pi) * integral over theta of min(1, edge(theta) / radius)

    where ``edge`` is the distance from the centre to the rectangle's side.
    That integral has a closed form per quadrant: the ray meets the vertical
    side (``half_w / cos``) until the corner angle and the horizontal side
    after it, and ``integral of sec = asinh(tan)``.
    """
    if radius <= 0:
        return 1.0

    def side(a: float, b: float) -> float:
        # The quarter-turn from the a-axis to the corner, where the edge is
        # a / cos(theta); capped at `radius` wherever the cone ends first.
        corner = math.atan2(b, a)
        reach = min(math.acos(min(1.0, a / radius)), corner)
        return a * math.asinh(math.tan(reach)) + radius * (corner - reach)

    return min(1.0, 2.0 * (side(half_w, half_h) + side(half_h, half_w)) / (math.pi * radius))


def pellet_share_problems(*, area_uniform: bool = False, samples: int = 40000,
                          seed: int = 1) -> list[str]:
    """Where :func:`_hit_share` disagrees with a Monte Carlo of the engine's draw.

    Empty when the closed form holds. ``area_uniform`` draws the radius as
    ``sqrt(rand())`` instead -- the uniform disc this model used to assume --
    so ``tools/check.py`` can prove the check fires on the wrong draw.
    """
    import random

    rng = random.Random(seed)
    a, b = TARGET_WIDTH_UNITS / 2.0, TARGET_HEIGHT_UNITS / 2.0
    out: list[str] = []
    for radius in (8.0, 20.0, 35.0, 60.0, 120.0, 400.0):
        hit = 0
        for _ in range(samples):
            theta = rng.random() * 2.0 * math.pi
            u = rng.random()
            r = (math.sqrt(u) if area_uniform else u) * radius
            hit += abs(r * math.cos(theta)) <= a and abs(r * math.sin(theta)) <= b
        seen = hit / samples
        want = _hit_share(a, b, radius)
        err = math.sqrt(max(seen * (1.0 - seen), 1e-6) / samples)
        if abs(seen - want) > 4.0 * err + 1e-3:
            out.append(f"cone radius {radius:g}u: closed form {want:.4f}, "
                       f"draw lands {seen:.4f}")
    return out


def _effective_range(model: DamageModel, region: str, health: float,
                     display_units: str, all_pellets: bool) -> float | None:
    """Furthest distance the weapon still kills in five shots or fewer.

    Only meaningful for pellet guns, where expected damage decays smoothly to
    nothing rather than flattening out at ``minDamage``. It answers the question
    the damage curve alone does not: where does this thing stop working.
    """
    if model.pellets <= 1:
        return None
    lo, hi = 0.0, model.bullet_range or 4000.0
    if model.shots_to_kill(lo, region, health, all_pellets) > 5:
        return 0.0
    for _ in range(40):
        mid = (lo + hi) / 2.0
        if model.shots_to_kill(mid, region, health, all_pellets) <= 5:
            lo = mid
        else:
            hi = mid
    return round(units.convert(lo, display_units), 2)

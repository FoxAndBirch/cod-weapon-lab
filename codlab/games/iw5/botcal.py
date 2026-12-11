"""Bot calibration: turn a weapon mod into numbers the Bot Warfare fork can use.

The fork keys every weapon-dependent decision off ``weaponclass()`` and nothing
else, so a gun edited here is fought with exactly as its stock class was. This
module measures the edited weapons, expresses each one as a multiplier on its
class baseline, and renders the GSC table the mod reads.

**A profile per weapon, never a ranking.** Every field is a multiplier on a
baseline, and only weapons that actually differ get a row -- so in the default
``relative`` mode an unmodified game emits nothing at all and the mod behaves
exactly as it does without this file. Nothing here decides which gun is best; it
moves soft boundaries. What ``1.0`` means is a real choice, and ``MODES`` below
is where it is made.

``kick`` (§7 step 2), ``hip`` (step 3), ``range`` (step 4), ``head`` (step 5),
``weight`` (step 7) and the three reload fields -- ``reload``, ``refill`` and
``need`` (§11) -- are all implemented. ``bot_cal_row`` defaults any field a
generated table does not pass, so adding one here does not break a table
generated before it existed.

    python -m codlab.games.iw5.botcal mw3-mod-1
"""

from __future__ import annotations

import functools
import hashlib
import math
import re
import statistics
import time
from dataclasses import dataclass, fields as dc_fields, replace as dc_replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ... import botpack
from ...ballistics.damage import DEFAULT_HEALTH, DamageModel
from ...ballistics.recoil import RecoilModel, release_seconds, simulate
from ...ballistics.spread import BURST_COOLDOWN, SpreadModel

#: Profile multipliers are clamped here, not in GSC. A weapon edited into
#: nonsense -- 1 damage, 4000 units of range -- must not be able to produce a
#: bot that stands still in the open, and a clamp the generator applies is one
#: the mod can trust without re-validating every row it reads.
CLAMP = (0.4, 2.5)

#: A row this close to all-1.0 is not worth emitting: the mod's fallback is
#: exactly 1.0, so the row would say nothing and cost a line.
EPSILON = 0.02

#: Classes whose recoil the bots never model, so a profile for them is noise.
#: ``weaponclass()`` returns these strings directly (verified against
#: iw5mp.exe: WeaponDef + 0x30).
SKIP_CLASSES = {"grenade", "rocketlauncher", "turret", "throwingknife",
                "non-player", "item", ""}

#: The engine's placeholder weapon. It passes every structural test below --
#: primary, bullet, aim-down-sight -- and is not a gun anybody carries.
SKIP_NAMES = {"defaultweapon_mp"}


def is_carriable(name: str, stats: Mapping[str, Any]) -> bool:
    """Could a bot actually be holding this?

    The mod decides its own answer from ``statstable.csv`` (``getPrimaries`` /
    ``getSecondaries``), which this function cannot see, so it reconstructs the
    same set from the WeaponDef -- and lets through the MK12 SPR, which has
    weapon files and no MP statstable entry. (The two Plutonium adds, the
    AK-74u and the CheyTac, are in Plutonium's statstable, the copy the game
    reads, and bots draw them; they have no row because their
    ``WeaponCompleteDef`` is absent, see ``has_kill_stats``.) ``profiles()``
    and the panel drop the MK12 with ``in_multiplayer`` when the import cache
    has the table:

    * ``inventoryType`` ``exclusive`` covers the map's own scenery weapons --
      ``artillery_mp``, ``bomb_site_mp``, ``destructible_car`` -- all of which
      are filed as ``rifle`` and would otherwise get rows,
    * ``weaponType`` must be ``bullet``, which drops the riot shield (its class
      is ``rifle`` too) along with projectiles,
    * ``jugg`` variants are excluded by the mod itself, in both ``getPrimaries``
      and ``getSecondaries``, so a row for one could never be read.
    """
    if name in SKIP_NAMES or "jugg" in name:
        return False
    if _class_of(stats) in SKIP_CLASSES:
        return False
    if str(stats.get("inventoryType", "")).strip().lower() != "primary":
        return False
    return str(stats.get("weaponType", "")).strip().lower() == "bullet"


@dataclass(slots=True)
class Profile:
    """One weapon's row. Every field is a multiplier; see MODES for on what."""

    range: float = 1.0
    hip: float = 1.0
    kick: float = 1.0
    weight: float = 1.0
    #: How often the bot goes for the head, relative to what its difficulty
    #: level already chose. See head_weight().
    head: float = 1.0
    #: Seconds to get back into the fight, against the class median. See
    #: reload_speed().
    reload: float = 1.0
    #: Full magazine over first round -- 1.0 for a box mag, 4-8 for a shotgun.
    #: See refill_ratio().
    refill: float = 1.0
    #: Rounds needed for a kill where this gun fights, against the class
    #: median. See kill_rounds_weight().
    need: float = 1.0
    #: **How far the pellets actually kill**, over the stock spread-class
    #: median of the same -- 1.0 for anything that is not a shotgun, because
    #: the metric is only bounded where the engine caps the pellet trace. See
    #: effective_reach() for the shotgun reach cutoff model.
    #:
    #: Separate from ``range`` on purpose: ``range`` is *shape* (where a gun
    #: wants to fight) and lands at four sites with three different squaring
    #: rules, while this is *magnitude* and has exactly one job -- gating
    #: ``isInRange``'s shotgun cut on what the pellets do.
    #:
    #: Because ``bots_maxshotgundistance`` is the stock class median reach at
    #: the fixed ``engagement_budget`` (held there by
    #: ``reach_anchor_problems``), the product
    #: ``bots_maxshotgundistance * reach`` **is this weapon's measured reach in
    #: world units** -- so the multiplier is an absolute answer rather than a
    #: relative nudge. The stock AA-12's 0.727 gives its 450u pellet wall.
    reach: float = 1.0

    def is_neutral(self) -> bool:
        return all(abs(getattr(self, f.name) - 1.0) < EPSILON
                   for f in dc_fields(self))


@dataclass(slots=True)
class RecoilCurve:
    """A weapon's view-kick climb in DEGREES, for the bots' scripted recoil.

    BOT-RECOIL-AND-NOTICING.md, concept A. Unlike every :class:`Profile` field
    this is not a multiplier and has no neutral value: it is the gun's own
    recoil, measured through the engine transcription in ``ballistics.recoil``.
    So it stays out of ``Profile``, whose ``is_neutral`` and the lobby simulator
    both take 1.0 to mean "no opinion".

    The climb as round ``k`` leaves is ``s1 * min(k-1, 5) + s2 * max(0, k-6)``
    degrees (:func:`climb_at`): ``s1`` is the mean climb per round over the
    first five, ``s2`` over the next ten. A burst weapon's ``s1`` is per round
    within one burst and its ``s2`` is 0, because the engine recentres through
    the pause between bursts. ``yaw`` is the half-width of the middle 90% of the
    sideways drift at round 11, per round. ``recover`` is the seconds a
    ten-round aimed climb takes to fall to 10% once the trigger is released
    (``recoil.release_seconds``).

    Fitted and asserted on full-auto and burst weapons, where it tracks the
    simulated mean within :data:`CURVE_TOLERANCE`. A semi-auto reaches the
    engine's 10-degree clamp within a few rounds and the line means little --
    but a bot never holds one down, and the GSC aims by the curve only when
    ``is_cur_full_auto``.
    """

    ads_s1: float
    ads_s2: float
    ads_yaw: float
    hip_s1: float
    hip_s2: float
    hip_yaw: float
    recover: float


#: Holds averaged per weapon and mode. The kick ranges are signed and often
#: straddle zero, so the mean climb needs real averaging to settle.
CURVE_SAMPLES = 100
#: Rounds simulated: the line reads rounds 6 and 16, the drift round 11.
CURVE_SHOTS = 16
#: How far the fitted line may sit from the simulated mean aimed climb over any
#: full-auto or burst weapon's first sixteen rounds: this many degrees, or
#: :data:`CURVE_RELATIVE` of the climb at that round, whichever is larger.
#:
#: **Both, because one absolute number is the wrong shape.** On stock MW3,
#: most automatics sit within 0.3 degrees, but the Skorpion misses
#: by 0.68 and the USAS-12 by 0.42 -- at climbs of 3 to 6 degrees, where a bot is
#: already well off a target at any range. And the bot's own per-burst pull
#: wobbles by +/-0.1 (``bot_rc_comp_roll``), about +/-17% of what is left at
#: skill 4, so a fit tighter than 15% of the climb is finer than the model it
#: feeds. Slopes 30% off still fail, which tools/check.py asserts.
CURVE_TOLERANCE = 0.35
CURVE_RELATIVE = 0.15
#: The engine's per-axis view-kick clamp (``recoil.KICK_CLAMP_DEG``).
CURVE_CLAMP = 10.0


def _mean_climb(model: RecoilModel, ads: bool) -> tuple[list[float], list[float]]:
    """Mean upward climb at each round, and every hold's sideways drift at round 11."""
    ups = [0.0] * CURVE_SHOTS
    drift: list[float] = []
    for seed in range(CURVE_SAMPLES):
        pts = simulate(model, shots=CURVE_SHOTS, ads=ads, seed=seed)
        for i, (_right, up) in enumerate(pts):
            ups[i] += up
        drift.append(pts[10][0])
    return [u / CURVE_SAMPLES for u in ups], sorted(drift)


def _climb_line(mean: Sequence[float], burst: int) -> tuple[float, float]:
    """``(s1, s2)`` from a mean climb: rounds 1-6 and 6-16, or within one burst."""
    if burst > 1:
        s1, s2 = mean[burst - 1] / (burst - 1), 0.0
    else:
        s1, s2 = mean[5] / 5, (mean[15] - mean[5]) / 10
    return (min(CURVE_CLAMP, max(0.0, s1)), min(CURVE_CLAMP, max(0.0, s2)))


def climb_at(k: int, s1: float, s2: float, burst: int = 0) -> float:
    """Degrees of climb as round ``k`` leaves -- ``_bot_recoil::bot_rc_climb``.

    A burst weapon resets each burst here, because the engine recentres
    through the pause; the GSC gets the same effect from the recovery clock.
    """
    if burst > 1:
        return min(CURVE_CLAMP, s1 * ((k - 1) % burst))
    return min(CURVE_CLAMP, s1 * min(max(k - 1, 0), 5) + s2 * max(0, k - 6))


def recoil_curve(stats: Mapping[str, Any]) -> RecoilCurve:
    """This weapon's :class:`RecoilCurve`, through the engine transcription."""
    m = RecoilModel.from_stats(stats)
    vals: dict[str, float] = {}
    for ads, tag in ((True, "ads"), (False, "hip")):
        mean, drift = _mean_climb(m, ads)
        s1, s2 = _climb_line(mean, m.burst_count)
        lo = drift[int(0.05 * (len(drift) - 1))]
        hi = drift[int(0.95 * (len(drift) - 1))]
        vals[f"{tag}_s1"] = round(s1, 4)
        vals[f"{tag}_s2"] = round(s2, 4)
        vals[f"{tag}_yaw"] = round(min(CURVE_CLAMP, max(0.0, (hi - lo) / 20)), 4)
    return RecoilCurve(**vals, recover=round(release_seconds(m, shots=10, ads=True), 3))


def recoil_curves(stats: Mapping[str, Mapping[str, Any]],
                  loadout: Mapping[str, str] | None = None) -> dict[str, RecoilCurve]:
    """A curve for every completely known weapon a bot can carry."""
    out: dict[str, RecoilCurve] = {}
    for name, st in stats.items():
        if not is_carriable(name, st) or not has_kill_stats(st):
            continue
        if loadout and not in_multiplayer(name, loadout):
            continue
        out[name] = recoil_curve(st)
    return dict(sorted(out.items()))


def curve_fit_problems(stats: Mapping[str, Mapping[str, Any]],
                       tolerance: float = CURVE_TOLERANCE,
                       mutate: float = 1.0,
                       relative: float = CURVE_RELATIVE) -> list[str]:
    """Weapons whose fitted line strays from the simulated mean by more than allowed.

    Allowed at each round is ``tolerance`` degrees or ``relative`` of the mean
    climb there, whichever is larger -- see :data:`CURVE_TOLERANCE` for why.

    Full-auto and burst weapons, aimed: those are the only ones the GSC aims by
    the curve, and aimed is how a gun is held at the range recoil decides.
    ``mutate`` scales the fitted slopes, so a caller can prove the check fires
    on a wrong line as well as passing a right one.
    """
    out: list[str] = []
    for name, st in sorted(stats.items()):
        if not is_carriable(name, st):
            continue
        m = RecoilModel.from_stats(st)
        if str(st.get("fireType", "")).strip().lower() != "full auto" and m.burst_count <= 1:
            continue
        # Not shotguns, and not by loosening the tolerance: a bot only fires one
        # inside its measured pellet reach (cal.reach, a few hundred units), where
        # the USAS-12's 0.42-degree misfit is about 3 units -- below anything a
        # hit depends on (the USAS-12 is the only shotgun whose raw curve misfits).
        if _class_of(st) == "spread":
            continue
        mean, _ = _mean_climb(m, True)
        s1, s2 = _climb_line(mean, m.burst_count)
        over = [(abs(climb_at(k, s1 * mutate, s2 * mutate, m.burst_count) - mean[k - 1]),
                 max(tolerance, relative * abs(mean[k - 1])))
                for k in range(1, CURVE_SHOTS + 1)]
        bad = [(err, allowed) for err, allowed in over if err > allowed]
        if bad:
            err, allowed = max(bad)
            out.append(f"{name}: fitted climb is {err:.2f} deg from the engine's mean "
                       f"where {allowed:.2f} is allowed")
    return out


def _clamp(v: float, lo: float = CLAMP[0], hi: float = CLAMP[1]) -> float:
    return max(lo, min(hi, v))


def _mean_abs(pair: tuple[float, float]) -> float:
    """Mean magnitude of a signed min/max impulse pair.

    Min and max are signed and frequently inverted in the shipped files (yaw
    ``30 / -60``); the engine lerps min->max regardless of order, so the average
    magnitude over the lerp is what a shot costs on average.
    """
    return (abs(pair[0]) + abs(pair[1])) / 2.0


def kick_severity(stats: Mapping[str, Any]) -> float:
    """How hard one round is to control, in degrees of aim displacement.

    **View kick only.** Gun kick moves the weapon model and never the bullet
    (NOTES §2), so folding it in here would rate a gun as hard to shoot for
    being visually violent.

    Measured **per shot**, not over a burst, because that is the granularity
    the thing it feeds actually has: ``_bot_recoil::bot_recoil_kick`` returns
    heat *per shot* and the model accumulates it linearly. A burst-length
    metric would have to be divided back out again.

    ADS values, because that is how a gun is aimed at the range where recoil
    decides anything. The mod's own hip/ADS distinction is a separate multiplier
    inside ``bot_recoil_kick`` and is left alone.

    Yaw counts half. Horizontal drift is genuinely easier to fight than climb --
    it is bounded and oscillates, where pitch accumulates in one direction --
    and weighting them equally rates spray-pattern guns as worse than they play.

    Deliberately **not** included: ``adsViewKickCenterSpeed``. Recovery rate is
    real and matters, but the bot heat model decays at a fixed rate that no
    weapon field feeds, so there is nowhere honest to put it -- folding it into
    per-shot heat would misattribute a recovery property to the impulse.
    """
    m = RecoilModel.from_stats(stats)
    return _mean_abs(m.ads_pitch) + 0.5 * _mean_abs(m.ads_yaw)


#: How many rounds count as "a burst from the hip". Hipfire is a close-range
#: exchange decided in a handful of rounds; averaging over a full magazine would
#: be dominated by a steady state nobody ever fires into.
HIP_BURST = 5


def hip_cone(stats: Mapping[str, Any]) -> float:
    """Mean cone half-angle over a short hipfire burst, in degrees.

    Not the resting cone and not the steady state, but the average across the
    rounds actually fired: ``hipSpreadStandMin`` alone flatters a gun that
    blooms violently, and the steady state alone punishes one that blooms slowly
    for a bloom it never reaches in a real exchange.

    Standing, and not moving. Both stance and movement are things the *bot* is
    doing and the mod already scales for them separately (``bot_sway_offset``
    has its own stance and velocity multipliers); folding them in here would
    apply them twice.

    ``fire_add``/``decay_rate`` are normalised 0-1 units on ``aimSpreadScale``,
    not degrees (NOTES section 2), which is why the scale is stepped first and
    converted after.
    """
    m = SpreadModel.from_stats(stats)
    lo, hi = m.bounds("stand")
    if hi <= 0:
        return 0.0

    scale = m.rest_scale(moving=False)
    delta = m.delta_per_shot("stand")
    total = 0.0
    for _ in range(HIP_BURST):
        total += m.degrees(scale, "stand")
        scale = max(0.0, min(1.0, scale + delta))
    return total / HIP_BURST


def hip_quality(stats: Mapping[str, Any], baseline: float) -> float:
    """Hip quality as a multiplier: **inverted**, because tighter is better.

    ``cal.hip`` scales ``bots_noadsdistance`` -- the range under which a bot
    does not bother aiming down sights -- so a gun with half the usual cone
    should let a bot hipfire twice as far out. The ratio therefore goes
    baseline-over-weapon, not the other way round like ``kick``.
    """
    cone = hip_cone(stats)
    if cone <= 0 or baseline <= 0:
        return 1.0
    return baseline / cone


#: Nothing in an MW3 map is fought at more than this. IW5 has no ``bulletrange``
#: dvar (NOTES section 2), so a bullet weapon is otherwise unbounded and the
#: integral below would not converge.
RANGE_CAP = 3000.0

#: Samples across [0, RANGE_CAP] for that integral. The curve is piecewise
#: linear with at most a couple of knees, so this is far more than it needs.
RANGE_SAMPLES = 300

#: Engagement-distance prior, ``exp(-d / RANGE_FALLOFF)``: how much of a match
#: is actually fought at a given distance.
#:
#: **This number is a guess** and is the one most likely to want tuning. It is
#: not derived from anything -- no engagement-distance data for these maps was
#: available -- and 800 units was picked as a plausible mean for MW3's map
#: sizes.
#:
#: It is not decoration. Without a prior, the flat damage tail past
#: ``minDamageRange`` -- identical for every weapon out to the cap -- carries
#: half the integral and drowns the falloff geometry that actually distinguishes
#: guns. Measured before this was added: raising the ACR's ``maxDamageRange``
#: from 500 to 1000 *lowered* its score, because the longer shallow ramp it
#: replaced happened to shift the unweighted median further out.
RANGE_FALLOFF = 800.0


def combat_range(stats: Mapping[str, Any]) -> float:
    """Where this gun's usefulness is concentrated, in world units.

    The distance below which **half** of the weapon's total effectiveness lies,
    integrating expected damage per trigger pull over ``[0, RANGE_CAP]`` and
    weighted by ``exp(-d / RANGE_FALLOFF)`` -- how much of a match is actually
    fought at that distance. A weighted median, in other words, of how good the
    gun is as a function of range.

    Effectiveness is normalised out by the ratio this feeds, so this measures
    the *shape* of a weapon's falloff and not its power. That is the right split:
    ``range`` says where a gun wants to fight, and how hard it hits belongs to
    desirability.

    **Why not a threshold crossing.** The obvious metric -- "the distance where
    damage falls to 60% of close range" -- cliffs, and cliffs badly. Most MW3
    rifles bottom out at ``minDamage/damage`` near 0.6, so a weapon sitting just
    above the threshold returns the cap and one just below returns a real
    distance, with nothing in between. Measured on ``mw3-mod-1``: the SCAR's
    ``maxDamageRange`` and ``minDamageRange`` were **not touched at all** and it
    still scored 1.705, purely because raising ``minDamage`` 20 -> 25 lifted its
    floor across the threshold. The AK-47 scored 1.766 while having its
    ``maxDamageRange`` cut from 1250 to 300. An integral has no such edge.

    Expected damage, not best case, so pellet count and cone are both in it: a
    shotgun given 750 units of ``maxDamageRange`` but the same cone still scores
    low, because most of the pellets miss at that distance. That is the honest
    answer to "will the bots use my buffed shotgun further out", and it is not
    always yes.

    Note what bounds a spread weapon: ``DamageModel`` sets ``bullet_range`` from
    **minDamageRange** for ``WEAPCLASS_SPREAD``, because that is where the engine
    stops tracing pellets at all -- byte-verified in T5, applied to IW5 by
    analogy (NOTES section 2). So raising a shotgun's *maxDamageRange* and
    nothing else moves this number far less than it looks like it should.
    """
    m = DamageModel.from_stats(stats, "iw5")
    if m.per_shot(0.0) <= 0:
        return 0.0

    step = RANGE_CAP / RANGE_SAMPLES

    def eff(d: float) -> float:
        return m.per_shot(d) * math.exp(-d / RANGE_FALLOFF)

    # Trapezoid, and the cumulative sum as we go: the median is read straight
    # out of the running total rather than integrating twice.
    cum = [0.0]
    prev = eff(0.0)
    for i in range(1, RANGE_SAMPLES + 1):
        cur = eff(i * step)
        cum.append(cum[-1] + (prev + cur) / 2.0 * step)
        prev = cur

    total = cum[-1]
    if total <= 0:
        return 0.0

    half = total / 2.0
    for i in range(1, len(cum)):
        if cum[i] >= half:
            # Linear interpolation inside the slice that crosses.
            span = cum[i] - cum[i - 1]
            frac = (half - cum[i - 1]) / span if span > 0 else 0.0
            return (i - 1 + frac) * step
    return RANGE_CAP


#: A payoff of 1.0 means the head takes exactly as many rounds as the chest, so
#: aiming high is strictly worse: a smaller target for no reward. Used only as
#: the fallback median if the stock table somehow yields nothing.
HEAD_NEUTRAL = 1.0

#: How far the head weight may be pushed. Deliberately tighter than CLAMP and
#: never zero: this is a lean, not a ban, and a bot that *never* goes for a head
#: is as conspicuous as one that always does.
HEAD_CLAMP = (0.5, 1.8)

#: Deadband, snapped to exactly 1.0 inside it. Shots-to-kill is integral, so the
#: payoff clusters tightly around a few values and small differences between
#: them are rounding, not signal.
HEAD_EPSILON = 0.12


#: Distances the head/body payoff is sampled at. Shots-to-kill is integral, so
#: the ratio at any single range is a chunky number that can miss a breakpoint
#: entirely; averaging a few points inside normal engagement range smooths that
#: without pretending to a precision it does not have.
HEAD_SAMPLE_RANGES = (0.0, 250.0, 500.0, 750.0)


def head_payoff(stats: Mapping[str, Any]) -> float:
    """How much a headshot is actually worth: body shots-to-kill over head.

    ``locHead`` alone is a proxy and a poor one, because what a bot gains from
    aiming higher is not the damage multiplier but whether that multiplier
    crosses a **shots-to-kill breakpoint**. A 1.4x on a gun that needs four to
    the body and three to the head is worth 1.33; the same 1.4x on one that
    needs three either way is worth exactly nothing, and the bot should be
    aiming at the bigger target. Meanwhile a 2.0x that turns a two-shot kill
    into a one-shot is worth 2.0 and is the best reason in the game to go high.

    Returns 1.0 -- no payoff -- for anything that cannot be evaluated, which
    includes every shotgun, whose ``locHead`` is exactly 1.0 so the two counts
    are equal by construction.
    """
    m = DamageModel.from_stats(stats, "iw5")
    ratios = []
    for d in HEAD_SAMPLE_RANGES:
        body = m.shots_to_kill(d, "torso")
        head = m.shots_to_kill(d, "head")
        if math.isfinite(body) and math.isfinite(head) and head > 0:
            ratios.append(body / head)
    if not ratios:
        return 1.0
    return sum(ratios) / len(ratios)


def head_weight(stats: Mapping[str, Any], baseline: float) -> float:
    """How much this gun rewards going for the head, against the game's norm.

    The bots' bone list is already a difficulty signal -- ``difficulty()`` walks
    it from a broad, centre-and-limb-biased easy pool to a compact
    head/neck/torso unfair pool, using repetition as weight.
    So this must *bias* that list, never replace it, or a calibrated bot would
    stop being a difficulty-1 bot.

    The measurement is against the stock median rather than the weapon's own
    stock self, **in both modes**, and that is deliberate. Whether a headshot
    pays is a physical fact about a gun, not a delta from anything: a shotgun
    takes the same count either way, so the bots are currently picking the
    smallest target on the model for no reward, and that is worth correcting
    whether or not the user has touched the weapon. It is the one field that
    puts rows in the table for an unmodified game; `bots_cal 0` is still the
    A/B.
    """
    if baseline <= 0:
        return 1.0
    w = head_payoff(stats) / baseline
    if abs(w - 1.0) < HEAD_EPSILON:
        return 1.0
    return _clamp(w, *HEAD_CLAMP)


def _class_of(stats: Mapping[str, Any]) -> str:
    v = stats.get("weaponClass", "")
    return str(v).strip().lower() if v is not None else ""


def loadout_classes(tables: Any) -> dict[str, str]:
    """Base weapon name -> the class the bots' **loadout** code files it under.

    ``tables`` is a ``lobbysim.Tables``; its statstable types go through
    ``lobbysim.TYPE_TO_WEAPONCLASS``, which is ``_bot_weaponcal::bot_cal_class_of``
    mirrored. On stock MW3 that disagrees with ``_class_of`` for exactly one
    carriable weapon: the Dragunov, a ``rifle`` to the WeaponDef and
    ``weapon_sniper`` to the statstable. Empty when the table is missing, which
    every consumer treats as "fall back to the WeaponDef".
    """
    from . import lobbysim

    return {name: lobbysim.TYPE_TO_WEAPONCLASS[wtype]
            for name, wtype in getattr(tables, "weapon_type", {}).items()
            if wtype in lobbysim.TYPE_TO_WEAPONCLASS}


def app_loadout_classes(app: Any) -> dict[str, str]:
    """``loadout_classes`` for the import cache, or ``{}`` for an un-imported game."""
    from . import lobbysim

    try:
        # The game's statstable: Plutonium's copy where it is on disk, which
        # lists the AK-74u and the CheyTac (lobbysim.Tables.game_tables).
        return loadout_classes(lobbysim.Tables.game_tables(
            app.adapter("iw5").cache_dir))
    except Exception:  # pragma: no cover - an un-imported game
        return {}


def in_multiplayer(name: str, loadout: Mapping[str, str] | None) -> bool:
    """Can a bot draw this at all? ``getPrimaries``/``getSecondaries`` read the
    statstable, so a weapon it does not list never reaches a bot's hands.

    ``is_carriable`` cannot see that: the MK12 SPR passes it and has weapon
    files but no MP statstable entry. It had been ranked first among the
    rifles. The two Plutonium adds are listed in Plutonium's statstable, the
    one the game reads (``app_loadout_classes``); the stock copy omits them. With no
    table this answers yes, the behaviour before it existed.
    """
    return not loadout or table_key(name) in loadout


def quality_class(name: str, stats: Mapping[str, Any],
                  loadout: Mapping[str, str] | None) -> str:
    """The class a weapon's desirability is timed and compared within.

    The loadout class where the statstable has one, because pick weight is a
    loadout decision -- §10.4's rule, "weaponclass() for combat, statstable for
    loadout" -- and the bots draw the Dragunov as a sniper, beside the RSASS.
    """
    if loadout:
        cls = loadout.get(table_key(name))
        if cls:
            return cls
    return _class_of(stats)


def _quality_medians(weapons: Mapping[str, Mapping[str, Any]], kick_scale: float,
                     loadout: Mapping[str, str] | None) -> dict[str, float]:
    """Median desirability per ``quality_class``, over weapons a bot can draw."""
    by_class: dict[str, list[float]] = {}
    for name, stats in weapons.items():
        if not is_carriable(name, stats) or not in_multiplayer(name, loadout):
            continue
        cls = quality_class(name, stats, loadout)
        v = desirability(stats, kick_scale, cls)
        if v > 0:
            by_class.setdefault(cls, []).append(v)
    return {c: statistics.median(vs) for c, vs in by_class.items() if vs}


def _class_medians(stock: Mapping[str, Mapping[str, Any]],
                   metric) -> dict[str, float]:
    """Median of ``metric`` per class, over complete **stock** weapons."""
    by_class: dict[str, list[float]] = {}
    for name, stats in stock.items():
        if not is_carriable(name, stats) or not has_kill_stats(stats):
            continue
        v = metric(stats)
        if v > 0:
            by_class.setdefault(_class_of(stats), []).append(v)
    return {c: statistics.median(vs) for c, vs in by_class.items() if vs}


def _median_of(weapons: Mapping[str, Mapping[str, Any]], metric) -> float:
    """Median of ``metric`` over every carriable weapon, class-blind.

    The game-wide sibling of ``_class_medians``, for the two quantities that
    are answered against the whole game rather than against a class: whether a
    headshot pays, and the kick scale ``hit_rate`` is expressed in.
    """
    vs = [v for name, stats in weapons.items()
          if is_carriable(name, stats) and has_kill_stats(stats)
          for v in (metric(stats),) if v > 0]
    return statistics.median(vs) if vs else 0.0


#: How far a pick weight may be pushed. Wider than CLAMP because pick rate can
#: reasonably swing further than a behaviour multiplier, but the floor is the
#: load-bearing half: **the worst gun in the mod still turns up**. A calibration
#: that can silently retire a weapon is a solver, which is the one thing this is
#: not meant to be.
WEIGHT_CLAMP = (0.15, 3.0)

#: The convergence exponent, ``w = m * q^k``. Flat is not a special case, it is
#: ``k = 0`` -- one code path for all three.
#:
#: A gun 40% above its class median is picked: equally often at 0, ~18% more at
#: 0.5, ~40% more at 1.0, ~96% more at 2.0.
#:
#: Default is **flat**. While balancing weapons you want lobby composition held
#: still, or a shifting weapon spread confounds every observation you make about
#: the change you actually made.
CONVERGENCE = {"flat": 0.0, "soft": 0.5, "linear": 1.0, "hard": 2.0}

def cycle_time(stats: Mapping[str, Any]) -> float:
    """``DamageModel.cycle_time`` with a floor, which is where the rule lives.

    It used to be implemented here, as a local workaround for ``DamageModel``
    using ``fireTime`` alone. That is fixed at the source now, so this is a thin
    wrapper kept for its callers and for the floor -- and the floor is the only
    thing it adds: ``desirability`` divides by this, and a mod that sets
    ``fireTime`` to 0 would otherwise produce an infinity rather than a very
    fast gun. See ``DamageModel.cycle_time`` for the disassembly and NOTES §2
    for the full trace.

    **What neither models, and cannot.** A bot's rate of fire on anything
    semi-automatic is ``skill["semi_time"]``, which walks 0.9s at difficulty 1
    down to 0.1s at difficulty 7 and is then scaled by the archetype's
    ``semi_mult``. So for a bot a Barrett cycles in 0.1s at best, not 0.05s.
    That is a runtime number and cannot be baked into an export-time table.
    Both the bot recoil-aware timing model and the weapon inspector need this
    same number, so derive it once.
    """
    return max(0.05, DamageModel.from_stats(stats, "iw5").cycle_time)


# ------------------------------------------------------------------ reloads

#: A reload this many times longer to finish than to become usable is
#: **segmented** -- fed round by round, so the first one is back in the fight
#: long before the magazine is full. Only shotguns are, in stock MW3, and the
#: ratio is 4.4x (1887) to 7.8x (Striker) on those, so the test is nowhere near
#: its threshold either way.
SEGMENTED_RATIO = 1.5

#: ``reload`` and ``refill`` clamps. Wider than CLAMP because reload time is not
#: a soft boundary being nudged -- it is a duration, and the shipped game
#: already spans 1.0s to 9.3s within one class.
RELOAD_CLAMP = (0.25, 4.0)
#: ``refill`` cannot be below 1.0: a magazine cannot fill faster than its first
#: round arrives. The ceiling clears the Striker's 7.8x with room to spare.
REFILL_CLAMP = (1.0, 8.0)
NEED_CLAMP = (0.3, 3.0)

#: Deadbands, snapped to exactly 1.0 inside. All three of these correct a
#: *class constant* in the mod, and that constant is the class median, so a gun
#: sitting near its class median needs no row -- the mod is already right about
#: it. ``need`` gets the tightest band because shots-to-kill is integral: 2
#: rounds where the class median is 3 is a 33% difference and a real one.
RELOAD_EPSILON = 0.25
REFILL_EPSILON = 0.25
NEED_EPSILON = 0.20


def reload_times(stats: Mapping[str, Any]) -> tuple[float, float]:
    """Seconds to *usable* and seconds to *full*, which are not the same number.

    ``reloadTime`` on its own is misleading, and on a segmented weapon it is
    misleading by a factor of ten: it is the **per-shell** cost. A KSG from
    empty is ``reloadStartTime`` 1.5 (which banks the first shell, because
    ``reloadStartAdd`` is 1) plus eleven shells at 0.66 plus ``reloadEndTime``
    0.899 -- about 9.7s, slower than an M60's 9.3. But it is *shooting* again
    after 1.5 of those seconds, and the M60 is not.

    Which is why this returns the pair. They are what separate "reload in place,
    you will be fine" from "get behind something first":

        KSG       1.5s usable    9.7s full
        SPAS-12   1.7s usable    7.3s full
        M60       9.3s           9.3s
        ACR       1.9s           1.9s

    Non-empty times (``reloadTime``, not ``reloadEmptyTime``) because the mod
    tops a bot up at 10-35% of a magazine rather than letting it run dry, so the
    partial reload is the one it actually pays. ``reloadEmptyTime`` is between
    5% and 40% longer and would flatter nothing consistently.

    Not modelled, deliberately: ``reloadStartAddTime`` and ``reloadAddTime``, the
    moments *within* each animation at which the round is credited. They are
    more precise in principle and 0.0 on several weapons in practice, which
    would read as "usable instantly" -- a worse answer than the animation
    length.
    """
    def num(key: str, default: float = 0.0) -> float:
        try:
            return float(stats.get(key, default))
        except (TypeError, ValueError):
            return default

    per = num("reloadTime")
    if str(stats.get("segmentedReload", "")).strip().lower() not in ("true", "1"):
        return per, per

    start = num("reloadStartTime")
    end = num("reloadEndTime")
    # reloadStartAdd is how many rounds the start animation itself banks, so a
    # weapon with 1 is usable the moment that animation ends and one with 0 owes
    # a further shell first.
    banked = int(num("reloadStartAdd"))
    clip = max(1, int(num("clipSize", 1)))
    usable = start + (0.0 if banked >= 1 else per)
    full = start + max(0, clip - banked) * per + end
    return usable, max(usable, full)


def reload_speed(stats: Mapping[str, Any], baseline: float) -> float:
    """How long this gun takes to get back into the fight, against its class.

    Time-to-*usable*, so a shotgun that is shooting again after one shell counts
    as fast however long its magazine takes to fill. That is the number every
    decision in ``_bot_reflex::bot_reload_think`` turns on: when to reload in a
    fight, whether to break for cover to do it, whether to draw the other gun
    instead, and -- through ``bot_reload_hold_ms`` -- how long a bot may hold
    its fire while shells go in.
    """
    usable, _ = reload_times(stats)
    if usable <= 0 or baseline <= 0:
        return 1.0
    w = usable / baseline
    if abs(w - 1.0) < RELOAD_EPSILON:
        return 1.0
    return _clamp(w, *RELOAD_CLAMP)


def refill_ratio(stats: Mapping[str, Any]) -> float:
    """How much longer a full magazine takes than the first round of it.

    Normalised against the weapon's **own** time-to-usable rather than against
    anything in the class -- it is already a ratio, so 1.0 falls out for every
    box-magazine weapon in the game and no baseline is needed. That makes it the
    one field whose neutral value is a fact rather than a convention, and it is
    how the mod tells a segmented reload from a box one: no builtin reports
    ``segmentedReload`` (``weaponisboltaction`` is a different question -- the
    Striker is segmented and not bolt-action), and this was already being
    measured.
    """
    usable, full = reload_times(stats)
    if usable <= 0:
        return 1.0
    w = full / usable
    if abs(w - 1.0) < REFILL_EPSILON:
        return 1.0
    return _clamp(w, *REFILL_CLAMP)


def kill_rounds(stats: Mapping[str, Any]) -> float:
    """Rounds this gun needs for a kill, where it fights.

    At ``combat_range`` -- the weapon's own measured range, not a fixed distance
    and not one of the mod's constants -- for the same reason ``desirability``
    samples there: a shotgun judged at 1000 units needs infinitely many rounds
    and a sniper judged at 200 needs one, and neither fact is about the gun.

    Feeds one decision: how many rounds a bot part-way through a segmented
    reload should bank before it stops loading and turns to fight. A gun that
    kills with the first shell should not be feeding a second one first.
    """
    m = DamageModel.from_stats(stats, "iw5")
    reach = combat_range(stats)
    if reach <= 0:
        return 0.0
    stk = m.shots_to_kill(reach)
    return stk if math.isfinite(stk) else 0.0


#: Iterations for the reach bisection. The predicate is monotone in distance
#: and the search interval is at most 4000 units, so this is far more than the
#: sub-unit precision the answer is ever read at.
_REACH_STEPS = 60

#: Seconds a bot is willing to spend killing with a shotgun (fixed constant;
#: see ``engagement_budget``).
ENGAGEMENT_BUDGET = 0.748

#: How far the stock shotgun median reach may sit from ``max_shotgun_distance``
#: before ``reach_anchor_problems`` calls the pair out of step.
REACH_ANCHOR_TOLERANCE = 0.03


def engagement_budget(stock: Mapping[str, Mapping[str, Any]] | None = None) -> float:
    """Seconds a bot is willing to spend killing with a shotgun: **0.748s, fixed.**

    **Fixed at 0.748 s.** Originally solved for the stock median reach equal to
    ``bots_maxshotgundistance`` (which landed on 0.748 s), and kept fixed after
    ``expected_hits`` moved onto the traced pellet draw, which lands far
    more pellets at range, and the same solve collapsed to 0.028s: one trigger
    pull already took the median stock shotgun to the old 500u, so ``reach``
    would have become the one-pull kill distance, penalising every full-auto
    shotgun for the fire rate the budget exists to credit. So the *semantics*
    decided below were kept at the number they had, and the anchor moved to
    the other side: ``bots_maxshotgundistance`` is now the stock median reach
    **at** 0.748s -- 619u, set as 620 -- and ``reach_anchor_problems`` holds
    the two in step. ``stock`` is accepted and ignored, so callers need not
    change. The same day reach moved from the ADS cone to the hip cone a bot
    actually fires with (``reach_cones``) and the median fell to 614u, inside
    the tolerance, so the constant stayed at 620.

    §15.1b left one thing undecided -- not the budget's precision, which the
    ratio makes tolerant, but its *semantics*. Two anchors were on the table:
    a **duel** anchor (0.134s, "kill before an SMG kills you") and an
    **engagement** anchor ("is it worth pulling the trigger at all"). The
    second is right, for two independent reasons:

    * it is the question ``isInRange`` actually asks -- that site gates whether
      a bot fires, not whether it wins a timed exchange;
    * a shotgun is a forgiving weapon. It does not need precision and it works
      while moving and jumping, so holding it to a strict duel clock is the
      wrong standard for it.

    **Originally derived with no free parameter**, which is what made it an
    anchor rather than a chosen 0.6: the budget at which the **stock** spread
    class's *median* reach came out equal to the mod's own
    ``bots_maxshotgundistance``. That was 0.748s, under the old pellet model.

    The point of anchoring is that ``cal.reach`` is **purely redistributive**:
    the median stock shotgun scores 1.0, so the feature moves guns relative to
    each other without shifting the level the mod already chose. It is the same
    construction §17 used for ``hit_rate``, where the median stock weapon sits
    at exactly 0.5 so the constant cannot drift. With the budget fixed, that
    property now rests on the distance constant, which is why it is checked.

    The fixed-point alternative -- evaluate the SMG's kill time at the distance
    the shotgun is reaching for, and solve -- was measured and **collapses back
    onto the duel anchor** (401u -> 402u on stock), because the SMG median TTK
    is flat at 0.134s out to about 350 units and only rises past 450. So it
    offers no third option; recorded so it is not re-attempted.

    At this budget a pump gets 1.75 shots and the AA-12 gets 5.99 against an
    8-round magazine -- so the magazine clip is still not binding, but it is
    now within a quarter of binding rather than a factor of four away.
    """
    return ENGAGEMENT_BUDGET


def stock_median_reach(stock: Mapping[str, Mapping[str, Any]],
                       budget: float = ENGAGEMENT_BUDGET) -> float:
    """Median ``effective_reach`` over the carriable stock shotguns, in units."""
    vals = [effective_reach(s, budget) for n, s in stock.items()
            if is_carriable(n, s) and _class_of(s) == "spread"]
    vals = [v for v in vals if v > 0]
    return statistics.median(vals) if vals else 0.0


def reach_anchor_problems(stock: Mapping[str, Mapping[str, Any]],
                          distance: float | None = None) -> list[str]:
    """Whether ``bots_maxshotgundistance`` still is the stock median reach.

    ``cal.reach`` is divided by the stock median and multiplied back by the
    distance constant in GSC, so the gate is a gun's reach in units only while
    the two agree. A change to the damage model, the budget or the stock import
    moves the median and leaves the constant behind, silently -- the traced
    pellet draw put the median at 619u against a 500u constant. Empty when
    they agree within ``REACH_ANCHOR_TOLERANCE``. ``distance`` overrides the
    constant, so ``tools/check.py`` can prove this fires.
    """
    want = float(MOD_CONSTANTS["max_shotgun_distance"] if distance is None else distance)
    got = stock_median_reach(stock)
    if got <= 0:
        return ["no stock shotgun has a bounded reach -- nothing to anchor to"]
    if abs(got - want) / got > REACH_ANCHOR_TOLERANCE:
        return [f"stock shotgun median reach at {ENGAGEMENT_BUDGET}s is {got:.0f}u, "
                f"but bots_maxshotgundistance is {want:.0f}"]
    return []


def duel_budget(weapons: Mapping[str, Mapping[str, Any]]) -> float:
    """Seconds a shotgun has to land its kill (median stock duel budget).

    The median time an **SMG** takes to kill at the range **shotguns** fight at
    (the spread class's own median ``combat_range``). That is the thing a
    shotgun is losing the fight to, which is what makes it an anchor rather
    than a number somebody picked, and it keeps the whole metric relative per
    §2.3. Comes out at 0.134s on stock and 0.134s on ``mw3-mod-1``, from SMG
    times spanning 0.108-0.210s.

    **Its precision does not matter much and that is a measured claim, not a
    hope.** ``effective_reach`` divides by a class median, so a budget change
    moves numerator and denominator together and only its differential effect
    through cycle time survives: across an 11x budget range the widest swing in
    any shotgun's ``reach`` ratio is 0.24 and four of six move 0.04-0.08, under
    the 0.25 deadband that decides whether a row is emitted at all. What *is*
    worth deciding deliberately is the budget's **semantics** -- this duel
    anchor, versus an engagement anchor of roughly 0.6s ("is it worth pulling
    the trigger", which is what ``isInRange`` actually asks) -- because those
    differ by 4.5x even though the consequence is bounded.
    """
    reaches = [combat_range(s) for n, s in weapons.items()
               if is_carriable(n, s) and _class_of(s) == "spread"]
    if not reaches:
        return 0.0
    at = statistics.median(reaches)
    ttks = []
    for name, stats in weapons.items():
        if not is_carriable(name, stats) or _class_of(stats) != "smg":
            continue
        if not has_kill_stats(stats):
            continue
        t = DamageModel.from_stats(stats, "iw5").time_to_kill(at)
        if t > 0:
            ttks.append(t)
    return statistics.median(ttks) if ttks else 0.0


def reach_shots(stats: Mapping[str, Any], budget: float) -> float:
    """How many shots the reach budget buys, clipped by the magazine.

    Fractional on purpose -- §15.1b -- and extracted from ``effective_reach``
    only so the panel can *show* the clip without keeping a second copy of the
    formula. Which of the two terms wins is the readable fact: at the fixed
    0.748s a pump gets 1.75 shots and the AA-12 gets 5.99 of its 8, so the
    magazine is a quarter away from binding rather than the constraint, and
    "the box mag is not what limits this gun" is worth being able to see.

    0.0 where there is no magazine to clip against, which is the same
    abstention ``effective_reach`` makes.
    """
    try:
        mag = float(stats.get("clipSize", 0) or 0)
    except (TypeError, ValueError):
        mag = 0.0
    if mag <= 0:
        return 0.0
    cycle = DamageModel.from_stats(stats, "iw5").cycle_time or 1e-9
    return min(1.0 + max(0.0, budget) / cycle, mag)


def reach_cones(stats: Mapping[str, Any], shots: float) -> list[tuple[float, float]]:
    """``(cone_deg, weight)`` for each round the reach budget buys, fired the
    way a bot fires a shotgun: **from the hip, always.**

    ``canAds`` refuses the whole spread class, so a bot never aims one in, and
    the engine fires into ``hip * (1 - pf) + ads * pf`` (NOTES, "Where a round
    goes inside the cone") with ``pf`` 0 -- the stance cone, never
    ``adsSpread``. ``DamageModel`` reads ``adsSpread`` because the Lab's charts
    show a person the aimed case, which is the right default there and the
    wrong one for a bot, so the override lives here rather than there. Measuring
    at the ADS cone instead of the wider hipfire cone (0.5-1.0 degrees wider on
    shotguns) would credit them with up to 42 units of reach they do not have.

    Standing and not moving, like ``hip_cone`` and for the same reason. Each
    round sees the scale from before its own add (NOTES, "The scale a round
    sees excludes its own add"), so the first is the stance minimum; between
    rounds the scale decays for the gun's **cycle**, not its ``fireTime``,
    because a pump spends the rechamber not firing. No stock or ``mw3-mod-1``
    shotgun blooms -- stand min equals max on all six -- so today this is one
    cone repeated, but a mod that gives one a bloom must not be credited with
    the rest cone on every round.

    The weights sum to ``shots``: whole rounds weigh 1.0 and the budget's
    fractional last round weighs its fraction, as ``reach_shots`` counts it. A
    gun with no hip spread fields keeps the cone ``DamageModel`` gave it rather
    than firing a perfect zero-degree cone.
    """
    sm = SpreadModel.from_stats(stats)
    model = DamageModel.from_stats(stats, "iw5")
    gap = model.cycle_time
    s = sm.rest_scale(moving=False)
    out: list[tuple[float, float]] = []
    k = 0
    while k < shots:
        cone = sm.fire_cone(s, ads=False, stance="stand") or model.spread_deg
        out.append((cone, min(1.0, shots - k)))
        s = min(1.0, s + sm.fire_add)
        s = max(0.0, s - sm.decay("stand") * gap)
        k += 1
    return out


def effective_reach(stats: Mapping[str, Any], budget: float) -> float:
    """Furthest distance this weapon can actually kill from, in world units.

    §15's gap is that **nothing lets magnitude extend engagement distance**:
    ``combat_range`` is a weighted median and therefore scale-invariant by
    construction, so damage and fire rate cannot move it. This is the magnitude
    answer, for the weapons where it is bounded.

    Three clips, all of them real (§15.1a):

    * the **budget** -- how much damage the gun can deliver in the time it has,
    * the **magazine** -- a reach you can only get to by reloading is not a
      reach, and §11 measured a shotgun reload at 4.4-7.8x its time-to-first-
      round,
    * ``bullet_range`` -- the **wall**. For a spread weapon the engine stops
      tracing pellets at ``minDamageRange`` (byte-verified, NOTES §2), so past
      it the pellets do not merely stop killing, they stop existing.

    **Continuous in the shot count, and that is the whole correction in
    §15.1b.** The obvious formulation -- furthest distance killing *within* the
    budget -- admits ``floor( budget / cycle ) + 1`` shots and is therefore a
    quantised per-weapon shots cap: measured, 0.05s of budget moved one gun's
    answer by 153 units (46%) and produced six different orderings of six
    shotguns across eight budgets. Asking instead how much damage fits in the
    time drops that to 17 units (3.6%) and one ordering. Fractional shots are
    the same expected-value choice ``expected_hits`` already makes for
    fractional pellets.

    **At the hip cone**, round by round (``reach_cones``): a bot never aims a
    shotgun in, so the ADS cone ``DamageModel`` carries is the wrong one.

    Returns 0.0 where the metric is unbounded -- a single-bullet weapon has no
    wall, and §15.1 measured that removing the pellet guard makes this return
    the 4000-unit cap for 33 of 40 bullet weapons, which is the cliff that made
    the first two range metrics wrong. Callers emit 1.0 for those.
    """
    model = DamageModel.from_stats(stats, "iw5")
    if model.pellets <= 1 or not model.bullet_range:
        return 0.0
    shots = reach_shots(stats, budget)
    if shots <= 0:
        return 0.0
    pulls = [(dc_replace(model, spread_deg=cone), weight)
             for cone, weight in reach_cones(stats, shots)]

    def kills(d: float) -> bool:
        return sum(m.per_shot(d) * w for m, w in pulls) >= DEFAULT_HEALTH

    hi = model.bullet_range
    if not kills(0.0):
        return 0.0
    lo = 0.0
    for _ in range(_REACH_STEPS):
        mid = (lo + hi) / 2.0
        if kills(mid):
            lo = mid
        else:
            hi = mid
    return lo


#: ``reach`` clamp and deadband. The clamp is the standard one; the deadband is
#: tighter than ``range``'s because this is a physical distance rather than a
#: shape hint -- 10% of a shotgun's reach is 40-60 world units, which is the
#: difference between firing into a doorway and not.
REACH_CLAMP = (0.4, 2.5)
REACH_EPSILON = 0.10


def reach_weight(stats: Mapping[str, Any], baseline: float,
                 budget: float) -> float:
    """``effective_reach`` over the stock spread-class median of it.

    **Measured against the stock class median in both modes**, which puts this
    in the same small group as ``reload`` and ``need`` rather than with
    ``range``: those are the fields whose *product* with a GSC constant has to
    come out as a real-world quantity, and this one is world units.

    Being relative to the weapon's own stock self would break exactly that. The
    mod's AA-12 reaches 750u against its own stock 450u, so a relative reading
    emits 1.67 and the gate opens to `620 * 1.67 = 1033u` -- 283 units past
    where its pellets stop existing. Against the class median it emits 1.21 and
    the gate lands on **750u**, which is the truth.

    1.0 for anything with no bounded reach, which is every non-shotgun: the
    baseline arrives as 0.0 for those because ``_class_medians`` drops the
    zeroes, so they abstain by construction rather than by a name test.
    """
    if baseline <= 0:
        return 1.0
    r = effective_reach(stats, budget)
    if r <= 0:
        return 1.0
    w = r / baseline
    if abs(w - 1.0) < REACH_EPSILON:
        return 1.0
    return _clamp(w, *REACH_CLAMP)


def class_drift(mod: Mapping[str, Mapping[str, Any]],
                stock: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Class-wide shifts that the per-weapon deadband will swallow whole.

    **The hole this closes.** Every field snaps to exactly 1.0 inside its
    deadband, which is right for a gun sitting near its class median -- the
    mod's class constant is already correct about it. But the deadband is
    applied to each weapon *independently*, so a mod that shifts an entire
    class by less than the band width puts **every** weapon in that class
    inside its own band. Every row is suppressed and the class constant still
    describes stock MW3. A tolerance computed per item cannot see a change that
    is uniform across the population the tolerance is relative to.

    Measured, scaling every rifle ``reloadTime`` against ``RELOAD_EPSILON``
    0.25: at 1.24x the true reload is 3.00s, nothing is emitted, and the bot
    goes on believing the stock 2.42s -- a **19.2% error, and the worst one
    sits just under the threshold**, which is the opposite of how a tolerance
    should fail. Past 1.26x it is exact again.

    **Only ``reload`` is actually exposed**, and the test is three conditions:
    a continuous quantity, a stock class-median baseline, and a product with a
    GSC class constant that has to come out as a real-world quantity.
    ``need`` has the last two but is **integral** -- shots-to-kill moves by
    whole rounds, 33% of a 3-round baseline, which no 20% band can contain --
    and ``range``/``hip``/``kick`` fail the third: they scale behavioural
    constants, so a deadband there correctly means "no opinion". So this
    reports ``reload`` and says why the others are absent rather than being
    silent about them.

    Reported rather than corrected, deliberately: the fix is to emit the class
    constant for the drifted class, which is a change to §3's contract and
    wants deciding rather than doing quietly. Until then this is the difference
    between a latent trap and a visible one.
    """
    out: list[str] = []

    # **Both medians over the same weapon names**, which is the whole
    # correctness of this function. The first version compared
    # _class_medians(mod) against _class_medians(stock) and fired on the real
    # mod every time -- because the stock baseline holds 158 weapons and a mod
    # project holds 156, the missing two being the Plutonium additions
    # (iw5_ak74u_mp, iw5_cheytac_mp), which the editor does not carry. Dropping
    # the AK-74u moves the stock smg reload median 2.53 -> 2.63 all by itself,
    # so a mod that had touched nothing at all was reported as having shifted
    # two classes. That is the "a warning that always fires is a warning nobody
    # reads" failure this project has already had once, from the other
    # direction (NOTES §8, _excl_effect).
    #
    # So the comparison is edits-only: take the names this mod actually has,
    # and read both sides at those names.
    def metric(st: Mapping[str, Any]) -> float:
        return reload_times(st)[0]

    by_class: dict[str, list[tuple[float, float]]] = {}
    for name, m_stats in mod.items():
        s_stats = stock.get(name)
        if s_stats is None or not is_carriable(name, m_stats):
            continue
        m_v, s_v = metric(m_stats), metric(s_stats)
        if m_v > 0 and s_v > 0:
            by_class.setdefault(_class_of(m_stats), []).append((s_v, m_v))

    for cls in sorted(by_class):
        pairs = by_class[cls]
        s = statistics.median([p[0] for p in pairs])
        m = statistics.median([p[1] for p in pairs])
        if s <= 0:
            continue
        w = m / s
        # Inside the band is the dangerous case: outside it, every weapon in
        # the class emits a row and the mod's change arrives intact.
        if abs(w - 1.0) < RELOAD_EPSILON and abs(w - 1.0) > 0.02:
            believed = MOD_CONSTANTS["reload_secs"].get(cls, s)
            out.append(
                f"reload: the {cls} class median moved {(w - 1) * 100:+.1f}% "
                f"({s:.2f}s -> {m:.2f}s) but that is inside the "
                f"{RELOAD_EPSILON:.0%} deadband, so no {cls} emits a reload "
                f"row and bots will still believe {believed:.2f}s "
                f"(true {m:.2f}s, {(believed / m - 1) * 100:+.1f}%)")
    return out


def kill_rounds_weight(stats: Mapping[str, Any], baseline: float) -> float:
    """``kill_rounds`` as a correction to the class median of it."""
    stk = kill_rounds(stats)
    if stk <= 0 or baseline <= 0:
        return 1.0
    w = stk / baseline
    if abs(w - 1.0) < NEED_EPSILON:
        return 1.0
    return _clamp(w, *NEED_CLAMP)


# ------------------------------------------------------------ desirability

#: Seconds charged at a distance where the weapon cannot kill at all. A real
#: cost -- being unable to kill someone is worse than killing them slowly -- but
#: finite, because an infinity would make every shotgun exactly as bad as every
#: other shotgun and the point is to tell them apart. Three seconds is roughly
#: "you lose the fight and respawn".
#:
#: It is also a **ceiling** in ``engagement_ttk``: a kill that would take longer
#: is charged this instead. Without that, 22 shotgun samples on stock were
#: dearer to kill at than to be out of range at -- the KSG took 4.69s at 600
#: units against 3.2s for not killing -- so killing slowly scored worse than not
#: killing, the opposite of the sentence above. Capping it changes no rank
#: outside the shotguns, and there only swaps the USAS-12 and KSG.
NOKILL_SECONDS = 3.0

#: How many distances the engagement integral samples. The curve is piecewise
#: linear with a couple of knees and shots-to-kill is a step function over it,
#: so this is comfortably more than it needs.
ENGAGE_SAMPLES = 120

#: Floor on the trigger interval, so a mod that sets ``fireTime`` to 0 produces
#: a very fast gun rather than a division by zero.
TRIGGER_FLOOR = 0.02


def has_kill_stats(stats: Mapping[str, Any]) -> bool:
    """Is there enough of a ``WeaponCompleteDef`` here to score this weapon?

    ``fireTime`` and ``clipSize`` live in ``WeaponCompleteDef``, which is
    **genuinely absent** for the two weapons Plutonium adds (``iw5_ak74u_mp``,
    ``iw5_cheytac_mp``) -- see NOTES §5. They are left absent rather than
    defaulted precisely so nothing invents a number for them, and this metric
    honours that: without them the ammo term charges a whole reload per round
    and the trigger interval is meaningless, which rated the AK-74u at 0.08 and
    then, once that was guarded, at 1.82. Both were a data gap wearing a
    verdict.

    So an unscoreable weapon abstains -- it gets no pick weight rather than a
    bad one, which is the same convention the stat rows and ``renderDataGap()``
    already follow.
    """
    def num(key: str) -> float:
        try:
            return float(stats.get(key, 0) or 0)
        except (TypeError, ValueError):
            return 0.0

    return num("fireTime") > 0 and num("clipSize") > 0


def settle_time(stats: Mapping[str, Any]) -> float:
    """Seconds for the sights to come back to the target after one shot.

    ``kick_severity / adsViewKickCenterSpeed`` -- the impulse over the recovery
    rate, which is a time, in seconds, out of two fields the engine actually
    uses. Nothing here is invented, and the ordering it produces is the one
    players would give: the MP7 recovers in 0.025s and is the best in the game
    at it, the Desert Eagle takes 0.154s, the bolt snipers 0.19s, the Model 1887
    0.21s.

    ``kick_severity``'s own docstring declines to fold ``adsViewKickCenterSpeed``
    into the per-shot heat figure, and that is right for what *that* feeds --
    the bots' heat model decays at a fixed rate no weapon field touches. It is
    exactly the wrong call here, where the question is how soon a person can
    take the next shot, so this is the one place the field belongs.

    Zero where the field is absent, which is the two Plutonium weapons again.
    """
    try:
        centre = float(stats.get("adsViewKickCenterSpeed", 0) or 0)
    except (TypeError, ValueError):
        centre = 0.0
    if centre <= 0:
        return 0.0
    return kick_severity(stats) / centre


#: Shortest interval at which a trigger is pulled again, in seconds: every
#: single-shot weapon, and between bursts -- never within a burst or on full
#: auto, where the engine fires the rounds itself. A fast tap is six or seven a
#: second; bots wait ``max(semi_time, settle)``, with ``semi_time`` 0.1s at
#: difficulty 7 up to 0.9s at difficulty 1 (``_bot_recoil::bot_semi_wait``).
#: Without it a semi-auto re-pulled at ``fireTime``, 0.06-0.08s on the pistols,
#: which made one fewer shot to kill worth almost nothing. Tuned together with
#: ``HIT_MEDIAN``.
SEMI_TRIGGER_FLOOR = 0.15


def burst_size(stats: Mapping[str, Any]) -> int:
    """Rounds one trigger pull fires: 3 for ``3-Round Burst``, 0 otherwise.

    Read from ``fireType`` because that is the only place MW3 keeps it.
    ``burstCount`` and ``burstFireCooldown`` are Black Ops fields, absent from
    every IW5 weapon, so ``DamageModel`` reads 0 for both on the M16 and Type 95
    and nothing in the Lab had ever treated either as a burst weapon.
    """
    ft = str(stats.get("fireType", "")).strip().lower()
    if ft.endswith("-round burst"):
        try:
            return int(ft.split("-", 1)[0])
        except ValueError:
            return 0
    return 0


def trigger_time(stats: Mapping[str, Any]) -> float:
    """Fastest interval at which rounds can actually keep arriving.

    For a **full-auto** weapon that is the cycle time and nothing else: you hold
    the trigger, the engine fires at its own rate, and what recoil costs you is
    accuracy rather than speed. The same is true **within a burst**; the wait
    between one burst and the next is ``burst_interval``.

    For anything **semi-automatic** it is also gated by how long the sights take
    to come back, because the shot you take before that lands somewhere else,
    and by ``SEMI_TRIGGER_FLOOR``, because nobody re-pulls at ``fireTime``. The
    settle term is what stopped a Barrett .50 being credited with **twenty kills
    a second** (``1/cycle_time`` at ``fireTime`` 0.050): settle alone put it at
    0.131s, and the floor now puts it at 0.15s.

    The bot weapon-timing model wants this same number on the bots' side, where
    ``doSemiTime`` currently waits a flat per-difficulty ``semi_time`` with no
    weapon input at all. Derive it once.
    """
    cycle = DamageModel.from_stats(stats, "iw5").cycle_time
    fire_type = str(stats.get("fireType", "")).strip().lower()
    if "auto" in fire_type or burst_size(stats) > 1:
        return max(TRIGGER_FLOOR, cycle)
    return max(TRIGGER_FLOOR, cycle, settle_time(stats), SEMI_TRIGGER_FLOOR)


def burst_interval(stats: Mapping[str, Any]) -> float:
    """Seconds from the last round of one burst to the first of the next.

    A person has to pull again, so ``SEMI_TRIGGER_FLOOR`` applies, and the sights
    have to come back from the whole burst, so the settle is ``burst_size`` times
    one round's. For a weapon that does not burst this is just ``trigger_time``,
    which lets ``engagement_ttk`` cost every weapon the same way.

    **The engine rests the gun itself, and that is in here.** Once the burst's
    last round has run its fire time down the game sets the weapon's timer to a
    constant 200 ms, in MW3 as in Black Ops: no weapon field, so no mod moves it
    (IW5 burst weapons wait 0.2 s after the last round;
    ``ballistics.spread.BURST_COOLDOWN``). Reckoning the gap from settle alone
    would underrate M16 and Type 95 burst delays (0.150 s vs the engine's
    0.266 and 0.259 s). See ``burst_problems``.
    """
    n = burst_size(stats)
    trigger = trigger_time(stats)
    if n <= 1:
        return trigger
    return max(trigger + BURST_COOLDOWN, SEMI_TRIGGER_FLOOR, n * settle_time(stats))


def burst_problems(interval: Any = None) -> list[str]:
    """Why ``burst_interval`` is not the game's wait between bursts, on made-up guns.

    Three guns that between them take each term: a burst rifle whose sights are
    back at once, so the engine's rest decides; one whose three rounds throw the
    sights for longer than the rest lasts, so the settle decides; and a gun that
    does not burst, which has its own trigger time and nothing added.
    ``interval`` is the function asked, for the caller that has to see this fail.
    """
    interval = interval or burst_interval
    calm = {"fireType": "3-Round Burst", "fireTime": 0.066, "clipSize": 30,
            "adsViewKickPitchMin": 10, "adsViewKickPitchMax": 20,
            "adsViewKickCenterSpeed": 1500}
    wild = dict(calm, adsViewKickCenterSpeed=100)
    single = dict(calm, fireType="Single Shot")
    out: list[str] = []
    for what, stats, want in (
            ("a burst rifle whose sights are back at once", calm, 0.066 + BURST_COOLDOWN),
            ("a burst rifle thrown for longer than the rest", wild, 3 * settle_time(wild)),
            ("a gun that does not burst", single, trigger_time(single))):
        got = interval(stats)
        if abs(got - want) > 1e-9:
            out.append(f"{what}: {got:.3f} s between pulls, wanted {want:.3f}")
    if not 3 * settle_time(wild) > 0.066 + BURST_COOLDOWN > SEMI_TRIGGER_FLOOR:
        out.append("the made-up guns no longer take each term of the wait")
    return out


# ------------------------------------------------------------------ refire
#
# Refire timing scales how expensive a missed shot is for a bot (a fast burst
# weapon recovers much faster than a pump-action shotgun), sourced from the
# active calibration table so custom weapon mods automatically adjust it. Every
# measure above computes some of that and folds into pick weight; this one goes
# to the game.

#: Bounds of ``refire_time``, in seconds. The floor is one server frame, which is
#: also ``cycle_time``'s; the ceiling only stops a pathological mod, the slowest
#: gun a bot carries being the L96A1 at 1.196.
REFIRE_CLAMP = (0.05, 3.0)

#: Whether an answer by a held gun's name carries the sixteenth number, the refire time.
#: Disabled until a runtime reader consumes it, avoiding unnecessary table statements.
#: ``refire_time`` and its checks stay so enabling it restores the column cleanly.
TABLE_REFIRE = False


def refire_time(stats: Mapping[str, Any]) -> float | None:
    """Seconds from one trigger pull's first round to the earliest next pull's first round.

    The gun's own figure and nothing of the person holding it:

    * **full automatic**: the cycle (``DamageModel.cycle_time``: ``fireTime``, and
      the rechamber only where the file's ``boltAction`` is set).
    * **a burst gun**: the rounds of the burst times ``fireTime``, plus the 0.2 s
      the engine rests the gun after the last of them
      (``ballistics.spread.BURST_COOLDOWN``). What a missed burst wastes is the
      pull, and a re-press is counted from the press: 0.398 s on the M16, not the
      0.266 s from its last round.
    * **a pump or a bolt**: the cycle again, which holds the rechamber: 1.196 s on
      the L96A1, 0.994 s on the KSG. No script builtin gives a bolt's time, and the
      mod held every such gun to a flat 0.9 s for want of this number.
    * **anything else single-shot**: the greater of the cycle and ``settle_time``.

    **Deliberately without** ``SEMI_TRIGGER_FLOOR``. How fast a trigger is pressed
    again is the bot's own, by its level, and the mod takes the greater of that
    and this at run time; a floor baked in here would overrule the hardest
    level's 0.1 s on every semi-automatic. So this may be as short as a file's
    fire time (the base game's semi-automatics read 0.05 s) and must never be
    used as a press pace by itself (0.05 s is faster than human trigger speed).

    Rounded to the millisecond, which is the engine's own grain for a weapon
    timer and keeps two variants that differ in the sixth decimal from reading
    as two. ``None`` where the files hold no fire time (the two guns Plutonium
    adds): no figure is invented, and the mod stands on what it does without one.
    """
    if not has_kill_stats(stats):
        return None
    m = DamageModel.from_stats(stats, "iw5")
    rounds = burst_size(stats)
    fire_type = str(stats.get("fireType", "")).strip().lower()
    if rounds > 1:
        value = rounds * m.fire_time + BURST_COOLDOWN
    elif "auto" in fire_type:
        value = m.cycle_time
    else:
        value = max(m.cycle_time, settle_time(stats))
    return round(min(REFIRE_CLAMP[1], max(REFIRE_CLAMP[0], value)), 3)


#: Bounds of the seconds weapon_times() hands the table. A drop may be 0; a kill the gun cannot make at a
#: distance (no damage there) is the top bound, never the damage model's 0.
TIMES_CLAMP = (0.0, 15.0)

#: The distances, in game units, of the five kill times weapon_times() appends after its six seconds. The table
#: carries them too (bot_weapondata_killdist), so the mod never keeps a copy of its own.
KILL_DISTANCES = (0.0, 500.0, 1000.0, 1500.0, 2500.0)


def kill_time(stats: Mapping[str, Any], distance: float, kick_scale: float) -> float:
    """Seconds until a torso at full health is down at one distance, from the first pull: engagement_ttk's
    figure at that distance -- aiming in, every pull recoil makes miss (hit_rate against the stock game's
    median kick, ``kick_scale``), a semi-automatic's press pace (trigger_time) and a burst's rest -- without
    its reload, which the dry-gun choice prices itself. A kill the gun cannot make there (no damage, or past a
    shotgun's pellet trace) is the top bound. The damage model's own time_to_kill is not this: it gives 0 for
    that case, which a price would read as the fastest kill there is, and it counts no miss and no press."""
    m = DamageModel.from_stats(stats, "iw5")
    stk = m.shots_to_kill(distance, "torso")
    hit = hit_rate(stats, kick_scale)
    if not math.isfinite(stk) or hit <= 0:
        return TIMES_CLAMP[1]
    try:
        ads = float(stats.get("adsTransInTime", 0.2) or 0.2)
    except (TypeError, ValueError):
        ads = 0.2
    burst = burst_size(stats)
    again = expected_breaks(int(stk), hit, burst) if burst > 1 else 0.0
    gaps = stk / hit - 1
    fire = max(0.0, (gaps - again) * trigger_time(stats) + again * burst_interval(stats))
    return min(TIMES_CLAMP[1], ads + fire)


def weapon_times(stats: Mapping[str, Any], kill: Any = None, kick_scale: float = 0.0) -> tuple[float, ...] | None:
    """The seconds a bot weighs at a dry gun, for one gun as held: ``(reload, reload_quick, drop, raise,
    drop_quick, raise_quick, kill_0, kill_500, kill_1000, kill_1500, kill_2500)``, or None when the files give
    no empty reload or no raise.

    When a magazine runs dry in a fight the bot reloads, swaps to another gun
    it carries, or reloads in cover, priced by real times -- this gun's empty reload against its drop plus the
    other gun's raise -- read from the weapon files, never invented. So the reload is ``reloadEmptyTime``, and
    for a segmented reload the usable figure of reload_times() (the seconds until it fires again), not the full
    one. ``reload_quick`` is Sleight of Hand's (``specialty_fastreload``: ``reloadQuickEmptyTime``, a segmented
    reload scaled by its ratio to the plain empty one); ``drop_quick`` and ``raise_quick`` are the quick timers,
    which the engine is taken to read under Sleight of Hand Pro (``specialty_quickswap``, the perk table's upgrade
    of Sleight of Hand) -- from the names, not read in the binary. A quick timer the files leave at 0 or out falls
    back to the plain one. The stats are the gun as held: composed with its attachments
    (``stateTimersScale``) and, two at a time, restated by the adapter's dual-wield timers.

    The five kill times are kill_time() at KILL_DISTANCES (``kill`` is the function asked, for the caller that
    has to see weapon_times_problems fail; ``kick_scale`` the stock game's median kick, which build passes). They price each answer in seconds until the enemy is down, not only
    until the bot can shoot: a swap to a pistol fights on with the pistol. Without them a swap won every
    forced ACR + USP try of 20261029-drystage2, 16 of 16, on its shorter time to a raised gun alone.
    """
    def num(key: str) -> float:
        try:
            value = float(stats.get(key, 0.0))
        except (TypeError, ValueError):
            return 0.0
        return value if math.isfinite(value) else 0.0

    empty, raise_, drop = num("reloadEmptyTime"), num("raiseTime"), num("dropTime")
    if empty <= 0 or raise_ <= 0:
        return None
    quick_empty = num("reloadQuickEmptyTime") or empty
    if str(stats.get("segmentedReload", "")).strip().lower() in ("true", "1"):
        usable = reload_times(stats)[0]
        reload_, reload_quick = usable, usable * quick_empty / empty
    else:
        reload_, reload_quick = empty, quick_empty
    kills = tuple((kill or kill_time)(stats, d, kick_scale) for d in KILL_DISTANCES)
    values = (reload_, reload_quick, drop, raise_, num("quickDropTime") or drop, num("quickRaiseTime") or raise_,
              *kills)
    return tuple(round(min(TIMES_CLAMP[1], max(TIMES_CLAMP[0], v)), 3) for v in values)


def weapon_times_problems(kill: Any = None) -> list[str]:
    """Why weapon_times() is not the seconds it names, on made-up guns (and that it can be caught).

    ``kill`` is the kill-time function asked. The control is the damage model's own time_to_kill, which reads a
    gun that does no damage at a distance as a kill in 0 seconds and counts no miss: it must be reported."""
    problems: list[str] = []
    rifle = {"reloadTime": 2.0, "reloadEmptyTime": 2.6, "reloadQuickEmptyTime": 1.6, "raiseTime": 0.8,
             "dropTime": 0.5, "quickRaiseTime": 0.4, "quickDropTime": 0.3}
    got = weapon_times(rifle, kill)
    if got is None or got[:6] != (2.6, 1.6, 0.5, 0.8, 0.3, 0.4):
        problems.append(f"a box magazine: {got}, want the empty reload and the files' timers")
    bare = dict(rifle, reloadQuickEmptyTime=0, quickRaiseTime=0, quickDropTime=0)
    got = weapon_times(bare, kill)
    if got is None or got[:6] != (2.6, 2.6, 0.5, 0.8, 0.5, 0.8):
        problems.append(f"no quick timers: {got}, want the plain ones")
    pump = dict(rifle, segmentedReload="true", reloadStartTime=0.5, reloadAddTime=0.6, reloadEndTime=0.4,
                clipSize=6, reloadAmmoAdd=1)
    got = weapon_times(pump, kill)
    if got is None or not got[0] < 2.6:
        problems.append(f"a segmented reload: {got}, want its usable figure, under the empty one")
    if weapon_times(dict(rifle, reloadEmptyTime=0), kill) is not None or \
            weapon_times(dict(rifle, raiseTime=0), kill) is not None:
        problems.append("a gun with no empty reload or no raise was given times")
    # 40 a round close, falling to 20 between 500 and 1,500 units, a round every 0.1 s: three rounds to 500,
    # five from 1,500 on. Its kill times climb with the falloff, and nobody hits every pull, so each is slower
    # than the damage model's perfect-accuracy figure (0.2 s close).
    armed = dict(rifle, damage=40, minDamage=20, maxDamageRange=500, minDamageRange=1500, fireTime=0.1,
                 fireType="Full Auto")
    got = weapon_times(armed, kill)
    perfect = DamageModel.from_stats(armed, "iw5").time_to_kill(0)
    if got is None or not (got[6] <= got[7] <= got[8] <= got[9] <= got[10] and got[9] > got[6]):
        problems.append(f"kill times of a falling-damage gun: {got and got[6:]}, want them to climb with the falloff")
    elif not got[6] > perfect:
        problems.append(f"a kill time close of {got[6]}: no slower than perfect accuracy ({perfect}), so no miss is counted")
    # No damage at all: no kill at any distance, which is the top bound and never an instant one.
    got = weapon_times(rifle, kill)
    if got is None or got[6:] != (TIMES_CLAMP[1],) * len(KILL_DISTANCES):
        problems.append(f"a gun that does no damage: kill times {got and got[6:]}, want {TIMES_CLAMP[1]} each")
    return problems


def refire_problems(measure: Any = None) -> list[str]:
    """Why ``refire_time`` is not the time until a gun can fire again, on made-up guns.

    One gun of each kind, and the three ways the figure has been got wrong
    before: a rechamber time charged to a gun whose ``boltAction`` is off (the
    Dragunov ships 1.000 there and is a semi-automatic), a file whose fire time
    is a few thousandths of a second, and a gun with no fire time at all.
    ``measure`` is the function asked, for the caller that has to see this fail.
    """
    measure = measure or refire_time
    calm = {"fireTime": 0.076, "clipSize": 30, "rechamberTime": 0.1, "boltAction": "false",
            "adsViewKickPitchMin": 10, "adsViewKickPitchMax": 20,
            "adsViewKickCenterSpeed": 1500}
    rows = (
        ("a full-automatic gun", dict(calm, fireType="Full Auto"), 0.076),
        ("a burst rifle", dict(calm, fireType="3-Round Burst", fireTime=0.066), 0.398),
        ("a semi-automatic whose fire time is the longer", dict(calm, fireType="Single Shot", fireTime=0.4), 0.4),
        ("a semi-automatic whose sights take longer than its action",
         dict(calm, fireType="Single Shot", fireTime=0.05, adsViewKickCenterSpeed=100), 0.15),
        ("a bolt rifle", dict(calm, fireType="Single Shot", fireTime=0.266, rechamberTime=0.93,
                              boltAction="true"), 1.196),
        ("a gun with a rechamber time and no bolt action",
         dict(calm, fireType="Single Shot", fireTime=0.12, rechamberTime=1.0), 0.12),
        ("a file whose fire time is five thousandths of a second",
         dict(calm, fireType="Single Shot", fireTime=0.005), REFIRE_CLAMP[0]),
        ("a mod that made a gun unusable", dict(calm, fireType="Single Shot", fireTime=2.0,
                                                rechamberTime=5.0, boltAction="true"), REFIRE_CLAMP[1]),
        ("a gun whose files hold no fire time", {"fireType": "Full Auto", "clipSize": 30}, None),
    )
    out: list[str] = []
    for what, stats, want in rows:
        got = measure(stats)
        if (got is None) != (want is None) or (got is not None and abs(got - want) > 1e-9):
            out.append(f"{what}: {got if got is None else format(got, '.3f')}, wanted "
                       f"{want if want is None else format(want, '.3f')}")
    return out


def hit_rate(stats: Mapping[str, Any], median_kick: float) -> float:
    """The share of trigger pulls that land, from recoil alone.

    ``1 / (1 + odds x kick / median_kick)``, with ``odds`` set so the median stock
    weapon sits at exactly ``HIT_MEDIAN`` by construction and the constant cannot drift -- **nobody hits every
    shot**, and a gun that kicks harder hits less often. On stock MW3 at a
    ``HIT_MEDIAN`` of 0.8 that runs from 0.88 (MP7) to 0.70 (AS50).

    This is where recoil-as-accuracy belongs, and keeping it separate from
    ``trigger_time`` -- recoil-as-rate -- is deliberate: they are two different
    mechanisms and a weapon can suffer one without the other. A full-auto rifle
    pays here and not there; a revolver pays in both.

    It also fixes the fault that made every sniper score identically. With
    shots-to-kill of 1 the old ``(stk - 1) x rate`` term was zero, so rate of
    fire had no effect on a one-shot weapon at all and the Barrett, AS50, MSR
    and L96A1 came out as the same gun -- which is the exact complaint that
    started this whole pipeline. Charging ``stk / hit_rate`` pulls means a
    one-shot weapon still expects to fire more than once, so how fast it can do
    that matters again.
    """
    if median_kick <= 0:
        return HIT_MEDIAN
    odds = (1.0 - HIT_MEDIAN) / HIT_MEDIAN
    return 1.0 / (1.0 + odds * kick_severity(stats) / median_kick)


#: Width of the engagement-distance hump in ``engage_weight``, in natural-log
#: units: 0.5 puts one standard deviation at 0.6x and 1.65x the class's
#: preferred range. A pistol at 1000 units counts about 15% as much as at 380,
#: and a sniper at 100 units counts for nothing. Like ``RANGE_FALLOFF`` this is
#: a judgement, not a measurement.
ENGAGE_SIGMA = 0.5

#: Share of trigger pulls the median stock weapon lands. ``hit_rate``'s shape is
#: what ranks guns by recoil; this is only its level. The level was nearly inert
#: while reload was amortised over every round -- it stretched every gun alike --
#: but it now decides whether a small magazine runs dry and how much one fewer
#: shot to kill is worth. At 0.5 every gun fired about twice its shots-to-kill,
#: so a .44 Magnum's two-shot kill was 4.4 pulls against the Five-seven's 5.4
#: and the shot it saves hardly counted. 0.8 was chosen together with
#: ``SEMI_TRIGGER_FLOOR`` from a grid search over both; neither alone put the
#: revolvers above the Five-seven. A tuning choice, not a measurement.
HIT_MEDIAN = 0.8


def engage_weight(distance: float, weapon_class: str) -> float:
    """How much of this class's fighting happens at ``distance``.

    A log-normal hump centred on the class's ``preferred_range`` -- the table
    the bots stand at -- rather than one falloff for every gun. Nobody fights
    with a pistol at 1500 units or a semi-auto sniper at 100, and a single
    ``exp(-d / RANGE_FALLOFF)`` weighted both as though they did.

    Only ``engagement_ttk`` uses it. ``combat_range`` keeps the flat prior on
    purpose: its result becomes ``cal.range``, a multiplier on this same class
    range, and centring its integral on the class range would pull every gun's
    answer toward its class median -- the opposite of what it exists to measure.

    A class the table does not name gets 800, the GSC's own default.
    """
    centre = float(MOD_CONSTANTS["preferred_range"].get(weapon_class, 800))
    d = max(distance, 1.0)
    return math.exp(-(math.log(d / centre) ** 2) / (2.0 * ENGAGE_SIGMA ** 2))


def expected_breaks(hits: int, p: float, group: int) -> float:
    """How often the rounds needed for ``hits`` spill past a group of ``group``.

    With ``group`` a magazine, that is the expected number of reloads from a
    full one; with ``group`` a burst, the expected number of extra trigger
    pulls. Each round lands with probability ``p``, so the rounds a kill needs
    are negative-binomial: ``E[breaks] = sum_j P(rounds needed > j * group)``,
    and ``P(rounds needed > r)`` is ``P(Binomial(r, p) < hits)``.

    The probability is the point. Counting whole reloads off the *mean* round
    count cliffs: a kill needing 5.1 rounds from a 5-round magazine is billed an
    entire reload and one needing 4.9 nothing, so a small edit flips a weapon
    between the two -- measured on stock, that moved the AS50 from 0.91s to
    2.69s. Randomness in which pulls miss is what smooths that in a real fight,
    so it is what smooths it here.
    """
    if hits <= 0 or group <= 0 or p <= 0:
        return 0.0
    total = 0.0
    for j in range(1, 1000):
        r = j * group
        tail = sum(math.comb(r, i) * p ** i * (1.0 - p) ** (r - i)
                   for i in range(min(hits, r + 1)))
        total += tail
        if tail < 1e-6:
            break
    return total


def engagement_ttk(stats: Mapping[str, Any], median_kick: float,
                   cls: str | None = None) -> float:
    """Mean seconds to kill somebody, over the distances a match is fought at.

    **One number, and everything enters it where it physically belongs.** That
    is the whole design, and it is a deliberate replacement for a product of
    three hand-picked axes:

        ttk(d) = ads_in + (pulls(d) - 1) x trigger + E[reloads] x reload
        pulls  = shots_to_kill(d) / hit_rate
        mean   = the engagement-weighted average of ttk(d)

    * **range** enters through ``shots_to_kill(d)`` rising with distance, and
      through it going infinite past a shotgun's pellet-trace limit,
    * **damage, pellet count and cone** enter through shots-to-kill,
    * **rate of fire and recoil** enter through ``trigger`` and ``hit_rate``,
    * **handling** enters through ``adsTransInTime``,
    * **burst fire** enters through ``burst_interval``, charged each time a kill
      needs another pull of the trigger (``expected_breaks`` over the burst),
    * **magazine size and reload** enter through ``expected_breaks``: a reload
      is charged only as often as the kill is likely to run the magazine dry,
      at time-to-*usable*, which is what the fight actually waits for.

    Reload used to be ``ammo_cost`` -- full reload over ``clipSize`` -- charged
    on every pull. That is sustained throughput, not the length of a fight, and
    adding it to a fight's length billed a .44 Magnum 2.2s of reload for a
    two-shot kill from a six-round cylinder: 85% of its score was a reload it
    never performs.

    Weighted by ``engage_weight``, a hump on the class's preferred range, so each
    gun is timed at the distances its class is actually fought at. Quality is
    compared within a class, so the hump decides how a class's falloff shapes
    trade against each other; the whole-roster readout compares classes timed at
    different distances, which is accepted because nothing consumes it.

    Why a mean time rather than a product of ratios: a product needs every axis
    to be dimensionless and independently scaled, and getting that wrong is what
    broke the previous version -- ``reach`` entered linearly in world units and
    ``kick_severity`` entered in degrees against a ``1 +`` that assumed 0-2. A
    single quantity in seconds cannot have that class of bug, and it is
    directly interpretable: "1.03 seconds to kill somebody, averaged over the
    ranges you fight at".
    """
    m = DamageModel.from_stats(stats, "iw5")
    ads = 0.2
    try:
        ads = float(stats.get("adsTransInTime", 0.2) or 0.2)
    except (TypeError, ValueError):
        pass

    trigger = trigger_time(stats)
    burst = burst_size(stats)
    between = burst_interval(stats)
    hit = hit_rate(stats, median_kick)
    usable = reload_times(stats)[0]
    try:
        clip = int(float(stats.get("clipSize", 0) or 0))
    except (TypeError, ValueError):
        clip = 0
    cls = cls or _class_of(stats)
    step = RANGE_CAP / ENGAGE_SAMPLES

    # Shots-to-kill takes a handful of values across the range, so the firing
    # and reload costs are worked once per value rather than once per sample.
    cost: dict[float, float] = {}
    wsum = tsum = 0.0
    for i in range(ENGAGE_SAMPLES + 1):
        d = i * step
        w = engage_weight(d, cls)
        stk = m.shots_to_kill(d)
        if math.isfinite(stk) and hit > 0:
            if stk not in cost:
                gaps = stk / hit - 1
                # A burst weapon waits `between` each time the rounds a kill
                # needs spill into another pull -- the same count as a reload,
                # with the burst standing in for the magazine.
                pulls_again = expected_breaks(int(stk), hit, burst) if burst > 1 else 0.0
                # Never dearer than not killing at all -- see NOKILL_SECONDS.
                cost[stk] = min(NOKILL_SECONDS,
                                (gaps - pulls_again) * trigger + pulls_again * between
                                + expected_breaks(int(stk), hit, clip) * usable)
            t = ads + cost[stk]
        else:
            t = ads + NOKILL_SECONDS
        wsum += w
        tsum += w * t
    return tsum / wsum if wsum > 0 else math.inf


def desirability(stats: Mapping[str, Any], median_kick: float = 0.0,
                 cls: str | None = None) -> float:
    """How good this gun is, as kills per second across a match.

    The reciprocal of ``engagement_ttk``, so bigger is better and the units are
    "kills per second if every engagement went as modelled". Normalised by its
    callers -- against the mod's own class median for pick weight (§2.3), and
    against the game-wide median for the readout.

    Deliberately **not** a ranking. It feeds a pick weight that is clamped,
    normalised *within class*, and drawn as a share rather than compared
    (``kit_lean_pick``: each of the equally liked guns is carried in proportion
    to its weight) -- three things stopping it becoming "find the best gun and
    everyone carries it". Per-match jitter and bounded re-rolls are replaced by
    the deterministic per-bot loadout planner.

    Returns 0.0 for a weapon that cannot be scored, which its callers must treat
    as an **abstention** rather than as a bad score; see ``has_kill_stats``.

    ``cls`` is the class the weapon is timed at and compared within. Callers
    that know the weapon's name pass ``quality_class()``, the loadout class;
    without it the WeaponDef's ``weaponClass`` is used.

    **Validated against reputation before being wired to anything**, which is
    the only test available for a quality metric and is how the two earlier
    attempts at the range metric were caught. Check it **within a class**: that
    is what pick weight consumes, and ``engage_weight`` times each class at its
    own distances, so the whole-roster order compares unlike things. On stock
    MW3: pistols Desert Eagle, .44 Magnum, MP412, P99,
    Five-seven, USP .45; rifles FAD, M16, Type 95 ... CM901 last;
    SMGs FMG9 and MP7 level ... Skorpion last; snipers Barrett, AS50, RSASS
    and Dragunov level, MSR, L96A1; shotguns Striker, USAS-12, KSG ... AA-12 last
    (its stock pellets do 15 falling to 5, through the widest cone in the class,
    and stop at 450 units). The pistol ordering was calibrated directly via
    ``HIT_MEDIAN`` and ``SEMI_TRIGGER_FLOOR``.

    Known disagreements and soft spots, left visible rather than tuned away:

    * **The Dragunov is compared as a sniper and fought as a rifle.** Quality
      uses ``quality_class``, the statstable's answer, but every combat field
      and every fork constant keyed off ``weaponclass()`` still treats it as a
      rifle -- a bot draws it as one thing and fights it as another, which is
      what ``lobbysim.class_disagreements`` reports.
    * **SMGs barely separate.** All but the G18 and Skorpion sit within
      0.95-1.05 of their median, so pick weight will hardly tell them apart.
    * **The wait between bursts is inferred, not verified**; see
      ``burst_interval``.
    """
    if not has_kill_stats(stats):
        return 0.0
    t = engagement_ttk(stats, median_kick, cls)
    if not math.isfinite(t) or t <= 0:
        return 0.0
    return 1.0 / t


#: What ``1.0`` means, and it is a real design choice rather than a detail.
#:
#: ``relative`` -- against the weapon's **own stock self**. 1.0 is "unchanged",
#: so an unmodified game emits no rows at all and the mod is provably inert
#: until something is actually edited. Bots respond to exactly what the user
#: changed and to nothing else.
#:
#: ``absolute`` -- against the **stock median of its class**. 1.0 is "a typical
#: weapon of this class", which is what ``bot_recoil_kick``'s per-class constant
#: actually assumes, so this additionally corrects the per-weapon variation the
#: class constant flattens: bots stop treating a stock AK-47 (36% above the
#: rifle median) and a stock ACR as the same gun. More faithful, but the table
#: is never empty and an untouched weapon still gets a row -- so a regression
#: here cannot be isolated by "did the table change".
#:
#: Default is ``relative``. Absolute is the better end state and worth moving to
#: once the pipeline is trusted; it is not the thing to be debugging against.
def head_baseline(stock: Mapping[str, Mapping[str, Any]]) -> float:
    """The game-wide median headshot payoff that ``head`` is measured against.

    One number for the whole game, not per class, and that is the finding
    rather than a simplification: "is a headshot worth taking" is answered
    against the game's norm, and per-class medians would define shotguns as
    normal *among shotguns* and cancel it entirely.
    """
    return statistics.median(
        [head_payoff(st) for n, st in stock.items()
         if is_carriable(n, st) and has_kill_stats(st)]
        or [HEAD_NEUTRAL])


MODES = ("relative", "absolute")


def profiles(mod: Mapping[str, Mapping[str, Any]],
             stock: Mapping[str, Mapping[str, Any]],
             *, mode: str = "relative", convergence: str = "flat",
             overrides: Mapping[str, float] | None = None,
             loadout: Mapping[str, str] | None = None) -> dict[str, Profile]:
    """Every weapon whose profile differs from its baseline.

    Both arguments map weapon name -> composed stat table for the **bare**
    weapon: no attachments, no proficiencies. Attachments are multipliers
    applied on top in GSC, so a base row that already had a grip folded into it
    would count the grip twice.

    Either way the divisor comes from the **stock** game, never the mod's own
    numbers -- the load-bearing half of §2.3. ``kick`` is an absolute fact about
    a weapon, so a mod that calms every gun should produce bots that find every
    gun calmer, not bots that re-normalise and notice nothing. Desirability is
    the one exception and does take the mod's own median.

    ``loadout`` is ``loadout_classes()`` of the game's statstable. With it, a
    weapon the statstable does not list is dropped -- no bot can draw it -- and
    desirability is compared within ``quality_class``, since pick weight is a
    loadout decision: the Dragunov competes with the snipers. Every other field
    stays on ``_class_of``. In relative mode their baseline is the weapon's own
    stock self and the class never enters, and the fork applies them to a held
    gun largely through ``weaponclass()``. Without ``loadout`` both fall back to
    the WeaponDef, which is the behaviour before it existed.
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
    if loadout:
        mod = {n: s for n, s in mod.items() if in_multiplayer(n, loadout)}
        stock = {n: s for n, s in stock.items() if in_multiplayer(n, loadout)}

    k = CONVERGENCE.get(convergence, 0.0)
    overrides = overrides or {}
    # hit_rate needs a kick scale to be dimensionless, and it takes it from the
    # **stock** game even though the desirability medians below come from the
    # mod. Deliberate: the scale is what makes "the typical weapon misses half
    # the time" true, and re-deriving it from a mod that calmed every gun would
    # quietly restore everyone's accuracy to typical. The *comparison* is
    # relative to the mod; the *units* are absolute.
    kick_scale = _median_of(stock, kick_severity)

    # Desirability normalises against **the mod's own** class median, not
    # stock's -- the opposite of every other field, and deliberate (§2.3). The
    # question it answers is "is this a good gun *in this mod*", so a pass that
    # buffs everything should leave pick rates alone rather than making every
    # bot better at everything.
    want_med = _quality_medians(mod, kick_scale, loadout)

    kick_med = _class_medians(stock, kick_severity)
    hip_med = _class_medians(stock, hip_cone)
    range_med = _class_medians(stock, combat_range)
    # Both reload fields are measured against the class median **in both
    # modes**, like head and for the same reason: how long a gun takes to get
    # back into a fight is a physical fact about it, not a delta from anything,
    # and the mod currently uses one flat threshold for every weapon in the
    # game. That is worth correcting whether or not the user has touched the
    # gun. The consequence is rows on an unmodified game; bots_cal 0 is still
    # the A/B.
    #
    # These two are also the only fields whose product with the mod's class
    # constant has to come out as a real quantity -- seconds, and rounds --
    # because GSC compares them against a clock and against getweaponammoclip.
    # So _bot_reflex's per-class constants are these very medians, and
    # check_mod_constants() is what keeps the two copies honest.
    reload_med = _class_medians(stock, lambda s: reload_times(s)[0])
    need_med = _class_medians(stock, kill_rounds)
    # One number for the whole game, not per class: the question "is a headshot
    # worth taking" is answered against the game's norm, and per-class medians
    # would define shotguns as normal among shotguns and cancel the finding.
    head_norm = head_baseline(stock)
    # §15.1b. The median is taken on **stock**, and bots_maxshotgundistance is
    # that median at the fixed budget (reach_anchor_problems) -- which is what
    # makes the emitted multiplier an absolute answer (620 * reach == the gun's
    # reach in units) rather than a relative nudge. Stock for that reason, in
    # both modes; see reach_weight.
    reach_budget = engagement_budget(stock)
    reach_med = _class_medians(stock,
                               lambda s: effective_reach(s, reach_budget))
    out: dict[str, Profile] = {}

    def baseline(name: str, stats: Mapping[str, Any], metric,
                 medians: Mapping[str, float]) -> float:
        """What this weapon's metric is measured against, per the mode."""
        if mode == "relative":
            own = stock.get(name)
            # A weapon this mod added has no stock self to be relative to; its
            # class is the only baseline available.
            if own is not None:
                return metric(own)
        return medians.get(_class_of(stats), 0.0)

    for name, stats in mod.items():
        # Plutonium's AK-74u and CheyTac expose only their WeaponDef half. A
        # partial row would turn absent fire timing, magazine and hit-location
        # values into invented bot behavior, so they stay on the mod's neutral
        # default until those values are measured.
        if not is_carriable(name, stats) or not has_kill_stats(stats):
            continue

        kick_base = baseline(name, stats, kick_severity, kick_med)
        hip_base = baseline(name, stats, hip_cone, hip_med)
        range_base = baseline(name, stats, combat_range, range_med)
        if kick_base <= 0:
            continue

        p = Profile(
            kick=_clamp(kick_severity(stats) / kick_base),
            hip=_clamp(hip_quality(stats, hip_base)),
            range=_clamp(combat_range(stats) / range_base) if range_base > 0 else 1.0,
            head=head_weight(stats, head_norm),
            weight=pick_weight(stats, want_med.get(quality_class(name, stats, loadout), 0.0),
                               k, overrides.get(name, 1.0), kick_scale,
                               cls=quality_class(name, stats, loadout)),
            reload=reload_speed(stats, reload_med.get(_class_of(stats), 0.0)),
            refill=refill_ratio(stats),
            need=kill_rounds_weight(stats, need_med.get(_class_of(stats), 0.0)),
            reach=reach_weight(stats, reach_med.get(_class_of(stats), 0.0),
                               reach_budget),
        )
        if not p.is_neutral():
            out[name] = p

    return dict(sorted(out.items()))


#: A zoom figure's clamp, in degrees of field of view. The game's own run from a
#: sniper scope to a pistol's iron sight is about 15 to 65.
ZOOM_CLAMP = (10, 90)


def best_zoom(stats: Mapping[str, Any]) -> int:
    """A gun's best ADS zoom as its field of view in whole degrees, 0 for none.

    Lower is more zoom: about 15 for a sniper scope, 50 for a rifle's iron sight,
    65 for a pistol. Like :class:`RecoilCurve` it is the gun's own figure, not a
    multiplier, so it stays out of :class:`Profile` (whose neutral rows are not
    written) and reaches :func:`render` as its own ``zooms`` mapping.

    Class roles zoom metric: the
    BASE sight's ``adsZoomFov``. The composed attachment variants carry the same
    figure (measured that day on mw3-mod-1 v49: every MK14 and MSR variant reads
    its base 50 and 15), because no attachment's zoom is modelled, so a scoped
    gun counts at its iron sights until Weapon Lab reads attachment definitions.
    Whole degrees, so the planner's lean is integer arithmetic in both GSC and
    lobbysim.
    """
    try:
        fov = float(stats.get("adsZoomFov", 0) or 0)
    except (TypeError, ValueError):
        return 0
    if fov <= 0:
        return 0
    return int(round(_clamp(fov, *ZOOM_CLAMP)))


def zooms(mod: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
    """:func:`best_zoom` for every carriable gun of a mod, by asset name, nonzero only."""
    out = {}
    for name, stats in mod.items():
        if is_carriable(name, stats):
            z = best_zoom(stats)
            if z:
                out[name] = z
    return dict(sorted(out.items()))


#: Two-shot reach's search: 10-unit steps out to 4,000 units, past every map's long sight line.
TWO_SHOT_STEP = 10
TWO_SHOT_CAP = 4000


def two_shot_reach(stats: Mapping[str, Any]) -> int | None:
    """The furthest distance, in whole world units, at which two torso hits kill a 100-health player.

    0 for a gun that needs three or more hits even point blank; None when the
    files give no kill figures (``has_kill_stats``), which the planner reads as
    no figure. From the weapon file's damage falloff (``DamageModel.shots_to_kill``,
    the model ``kill_time`` uses); no misses, recoil or aim time, so a capability,
    not a duel time. Base gun only: attachments do not change it.

    What it is for: what makes
    a gun a sniper's gun is killing in two hits at long range. The long job's and
    the sniper types' reach floor reads it (``_bot_loadout::kit_need_score``,
    ``_bot_personality::bot_profile_fits``) and nothing else does. ``range`` (a
    falloff shape with power normalised out) cannot see it: the stock MK14 is a
    two-hit kill to 1,960 units and reads 850 there, like every rifle. On stock
    and mw3-mod-1 v49: sniper rifles 4,000, MK14 1,960, M16 1,000, Type 95 970;
    the other rifles and every LMG but the M60 (700) need three hits up close.
    """
    if not has_kill_stats(stats):
        return None
    model = DamageModel.from_stats(stats, "iw5")
    if not model.shots_to_kill(0.0, "torso") <= 2:
        return 0
    far = 0
    for d in range(0, TWO_SHOT_CAP + 1, TWO_SHOT_STEP):
        if model.shots_to_kill(float(d), "torso") <= 2:
            far = d
        else:
            break
    return far


def two_shots(mod: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
    """:func:`two_shot_reach` for every carriable gun of a mod that has kill figures, by asset name (0 included:
    a measured "three hits or more", unlike a missing figure)."""
    out = {}
    for name, stats in mod.items():
        if is_carriable(name, stats):
            t = two_shot_reach(stats)
            if t is not None:
                out[name] = t
    return dict(sorted(out.items()))


def pick_weight(stats: Mapping[str, Any], median: float, k: float,
                manual: float = 1.0, median_kick: float = 0.0,
                cls: str | None = None) -> float:
    """How often a bot should end up carrying this, as ``m * q^k``.

    Applied in GSC by ``kit_lean_pick`` (``_bot_loadout.gsc``) as a SHARE:
    among the guns a bot likes equally (every score field equal), each is
    carried in proportion to its weight, drawn from the bot's fixed taste. So
    it is a lean rather than a filter, and CONVERGENCE's "picked ~40% more"
    holds within such a group, not across a lobby whose archetypes like
    different guns. ``lobbysim.lean_draw`` is the same draw, checked against
    the GSC by ``check_sim_constants``.

    ``WEIGHT_CLAMP`` is not optional even now that ``q`` is well behaved: the
    exponent compresses and the clamp catches whatever is left, and the floor is
    what guarantees the worst gun in the mod still turns up. (It used to be
    load-bearing for a different reason -- ``q`` was a product of three
    differently-scaled terms and the RSASS came out at 10.5x the sniper median.
    §17 fixed that; on stock MW3 the whole game now spans 0.25 to 1.8.)

    There is no per-match jitter, here or in GSC. Lobbies still differ from
    match to match because each bot's taste is drawn once per connection.

    **A weapon that cannot be scored gets the manual weight, not the floor.**
    ``desirability`` returns 0.0 both for "unscoreable" and for "genuinely
    cannot kill", and those want opposite answers: the floor is a verdict and an
    abstention must not deliver one. ``has_kill_stats`` separates them.
    """
    if median <= 0 or k == 0:
        return _clamp(manual, *WEIGHT_CLAMP)
    if not has_kill_stats(stats):
        return _clamp(manual, *WEIGHT_CLAMP)
    q = desirability(stats, median_kick, cls) / median
    if q <= 0:
        return WEIGHT_CLAMP[0]
    return _clamp(manual * (q ** k), *WEIGHT_CLAMP)


# --------------------------------------------------------------- rendering

HEADER = """\
/*
\t_bot_weapondata
\tGENERATED FILE -- DO NOT EDIT BY HAND.

\tWritten by Weapon Lab from a weapon mod for Bot Warfare Reborn.  Everything
\thand-written lives in _bot_weaponcal.gsc, which is why the two are separate:
\tregenerating the numbers must never be able to touch the code that reads them.

\tEach row is one *base* weapon name (getbaseweaponname, so no attachment
\tsuffix) mapped to a profile:

\t  bot_cal_row( range, hip, kick, weight, head, reload, refill, need, reach,
\t               as1, as2, ayaw, hs1, hs2, hyaw, rec, zoom, twoshot )

\tThe seven after reach are the gun's own recoil in DEGREES and seconds, not
\tmultipliers (BOT-RECOIL-AND-NOTICING.md concept A, botcal.RecoilCurve):
\taimed and hipfire climb per round over the first five rounds and the next
\tten, sideways drift per round, and seconds to recover a ten-round climb.
\tEvery weapon a bot can carry has them, so every such weapon has a row.

\tzoom is the gun's best ADS field of view in whole DEGREES (lower is more
\tzoom: about 15 for a sniper scope, 50 for a rifle's iron sight), read from
\tits base sight: a scoped gun counts at its iron sights until the Lab reads
\tattachment definitions. Missing or 0 means no figure.

\ttwoshot, the last, is the furthest distance in whole world units at which two
\ttorso hits kill (100 health), from the base gun's damage falloff; 0 for a gun
\tthat needs three or more hits point blank. Missing means no figure, and the
\tlong job's reach floor then reads the gun's range instead.

\tThe first nine are multipliers and every one is already clamped -- range, hip,
\tkick to [{lo}, {hi}], weight to [{wlo}, {whi}], head to [{hdlo}, {hdhi}],
\treload to [{rlo}, {rhi}], refill to [{flo}, {fhi}], need to [{nlo}, {nhi}],\n\treach to [{clo}, {chi}] --
\tso this file can be trusted without re-validating a single row.

\t{meaning}

\tA weapon with no curve appears only if its multipliers differ, and bot_cal
\tfalls back to all-1.0 and the heat model for anything not listed.

\tAsked with the name a bot HOLDS, bot_weapondata_table( name ) answers for
\tthat gun WITH its attachments: element 0 is 1, elements 1 to 15 are the
\tengine's kick numbers (the fifteenth the fire time, in seconds).  Each
\tanswer is one call of bot_weapondata_kickrow, which builds that array.
\tElement 16, where a table carries it, is a TIME and not a kick: refire,
\tthe seconds from one trigger pull's first round to the earliest next
\tpull's first round, already clamped to [{tlo}, {thi}]; the gun's figure and
\tno press pace.  This generator leaves it out until a reader of it is
\toffered with it (TABLE_REFIRE), so a reader tests isdefined.

\tbot_weapondata_times( name ), asked the same way, answers the six seconds
\tthe dry-gun choice weighs (botcal.weapon_times): element 0 is 1, then the
\tempty reload, the same under Sleight of Hand, the drop, the raise, and the
\tquick drop and raise, then the gun's five kill times (seconds to kill a
\ttorso at full health at the distances bot_weapondata_killdist() answers;
\t15 where it cannot); or element 0 is 0.  Always present, because
\t_bot_weaponcal calls it.

\tsource:  {mod}
\tversion: {version}
\tmode:    {mode}
\tform:    {form}
*/

#include maps\\mp\\bots\\_bot_weaponcal;
"""


#: What "1.0" means, in the header of the file it means it in. A reader of the
#: generated table cannot see which mode produced it, and the two say quite
#: different things about the same number.
MEANING = {
    "relative": "1.0 means unchanged from the stock game for range, hip and\n"
                "\tkick, so a mod that touched none of those emits nothing for them.\n"
                "\tThe exceptions are head, reload, refill and need, which are\n"
                "\tmeasured against the stock game's own norms in either mode --\n"
                "\twhether a headshot pays and how long a reload takes are facts\n"
                "\tabout a gun rather than deltas, and the mod is wrong about them\n"
                "\ton an untouched game too.  So this file is not empty on stock;\n"
                "\tbots_cal 0 is the A/B.",
    "absolute": "1.0 means a typical weapon of this class in the stock game,\n"
                "\tso stock per-weapon variation gets rows of its own.",
}


def table_key(name: str) -> str:
    """The key the mod will look this weapon up under.

    ``bot_cal()`` does ``level.bot_cal_table[ getbaseweaponname( weap ) ]``, and
    ``getbaseweaponname`` is **not** an engine builtin -- it is a stock GSC
    function in ``maps\\mp\\_utility.gsc``, and it is a ``strtok`` on ``"_"``
    that keeps the first token, or the first two for an ``iw5_`` weapon. So it
    strips the ``_mp``: ``iw5_ak47_mp_reflex`` and ``iw5_ak47`` both come back
    as ``iw5_ak47``.

    **This was wrong for the whole life of the table and the failure was
    silent.** Rows were emitted under the WeaponDef *asset* name
    (``iw5_ak47_mp``) against a lookup that produces base names, so every
    lookup missed, every weapon got the all-1.0 default, and §7.2 through §7.5,
    §7.7 and §11 were inert in game while the generator, the panel and the
    menu readout all reported a table full of correct-looking numbers. Nothing
    short of a match or a lifted port of the lookup could have caught it --
    which is the argument for §5's simulator in one sentence.

    Two things make it worth a named function rather than a slice. The rule is
    not "strip ``_mp``": a non-``iw5_`` weapon keeps only its first token, so
    ``riotshield_mp`` is ``riotshield``, and an ``alt_`` weapon takes its
    second and third. And it is the same convention ``statstable.csv`` names
    weapons under, which is why the loadout pool and the table agree once this
    is right.
    """
    parts = name.split("_")
    if parts[0] == "iw5" and len(parts) > 1:
        return f"iw5_{parts[1]}"
    if parts[0] == "alt" and len(parts) > 2:
        return f"{parts[1]}_{parts[2]}"
    return parts[0]


#: Tokens no blocklist may contain, refused here and again in GSC. ``none`` and
#: ``specialty_null`` are what an empty slot *is* -- every picker falls back to
#: one of them -- so excluding them would take away the safe answer rather than
#: an item.
EXCL_NEVER = frozenset({"", "none", "specialty_null"})

#: The scope key for a mod-wide exclusion. Not a weapon name, and cannot
#: collide with one: ``table_key()`` never produces it.
EXCL_ALL = "*"


def exclusion_pairs(mod_wide: Iterable[str] | None,
                    per_weapon: Mapping[str, Iterable[str]] | None = None
                    ) -> list[tuple[str, str]]:
    """``(scope, item)`` pairs for the generated table, sorted and de-duplicated.

    ``per_weapon`` is keyed on the mod's **asset** names, the way
    ``profiles()``'s ``overrides`` is, and comes out keyed the way the game
    looks weapons up -- so ``table_key`` is the only place that convention is
    spelled on this side. An item blocked mod-wide is dropped from the
    per-weapon lists: it would be a second row that could never change an
    answer, and the count in the menu readout should mean something.
    """
    glob = {i for i in (mod_wide or ()) if i not in EXCL_NEVER}
    out = [(EXCL_ALL, i) for i in sorted(glob)]
    for asset, items in sorted((per_weapon or {}).items()):
        key = table_key(asset)
        for item in sorted({i for i in items
                            if i not in EXCL_NEVER and i not in glob}):
            out.append((key, item))
    return out


def _times_lines(raw_times: Mapping[str, Sequence[float]] | None) -> list[str]:
    """The GSC of ``bot_weapondata_times( raw )``: the numbers of weapon_times() for the name a bot holds.

    The same lookup as the kick numbers' (a gun's block, the attachments that change ITS times folded into a mask,
    one call an answer), with names of its own so neither can shadow the other. Always written, with no blocks
    when no gun has times, because _bot_weaponcal calls it: element 0 is 1 and elements 1 to 6 are reload,
    reload_quick, drop, raise, drop_quick and raise_quick, 7 to 11 the kill times at KILL_DISTANCES, or element
    0 is 0. ``bot_weapondata_killdist()`` answers those distances, always written for the same reason.
    """
    guns: dict[str, dict[frozenset[str], tuple[float, ...]]] = {}
    for name, values in sorted((raw_times or {}).items()):
        if (len(values) != 6 + len(KILL_DISTANCES) or any(not math.isfinite(v) for v in values)
                or any(not TIMES_CLAMP[0] <= v <= TIMES_CLAMP[1] for v in values)):
            raise ValueError(f"invalid times for {name}")
        parts = kick_name_parts(name)
        if parts is None:
            raise ValueError(f"times name {name} is not iw5_<gun>_...")
        held = guns.setdefault(parts[0], {}).setdefault(parts[1], tuple(values))
        if held != tuple(values):
            raise ValueError(f"{name}: the same gun and attachments under two names carry different times")
    rel = {gun: kick_relevant(table) for gun, table in guns.items()}
    bits = {tok: 1 << i for i, tok in enumerate(sorted({t for r in rel.values() for t in r}))}
    if len(bits) > 30:
        raise ValueError("more than 30 attachments change a time: one integer mask is too small")
    blocks: list[tuple[str, int, list[tuple[int, tuple[float, ...]]]]] = []
    for gun in sorted(guns):
        rows: dict[int, tuple[float, ...]] = {}
        for atts, values in guns[gun].items():
            rows[sum(bits[t] for t in atts if t in rel[gun])] = values
        blocks.append((gun, sum(bits[t] for t in rel[gun]), sorted(rows.items())))
    chunks: list[list[tuple[str, int, list[tuple[int, tuple[float, ...]]]]]] = [[]]
    filled = 0
    for block in blocks:
        if filled and filled + len(block[2]) > KICK_BLOCKS_PER_FUNCTION:
            chunks.append([])
            filled = 0
        chunks[-1].append(block)
        filled += len(block[2])
    lines = ["\nbot_weapondata_killdist()\n{\n\td = [];\n"
             + "".join(f"\td[ {i} ] = {d:g};\n" for i, d in enumerate(KILL_DISTANCES))
             + "\treturn d;\n}\n",
             "\nbot_weapondata_times( raw )\n{\n\tt = [];\n\tt[ 0 ] = 0;\n"]
    if blocks:
        lines.append("\tif ( !isdefined( raw ) )\n\t{\n\t\treturn t;\n\t}\n"
                     "\ttokens = strtok( raw, \"_\" );\n"
                     "\tif ( tokens.size < 2 || tokens[ 0 ] != \"iw5\" )\n\t{\n\t\treturn t;\n\t}\n"
                     "\tm = bot_weapondata_timemask( tokens );\n")
        for number in range(len(chunks)):
            lines.append(f"\tt = bot_weapondata_time{number}( tokens[ 1 ], m );\n"
                         "\tif ( t[ 0 ] )\n\t{\n\t\treturn t;\n\t}\n")
    lines.append("\treturn t;\n}\n")
    if not blocks:
        return lines
    if bits:
        lines.append("\nbot_weapondata_timemask( tokens )\n{\n\tm = 0;\n"
                     "\tfor ( i = 2; i < tokens.size; i++ )\n\t{\n"
                     "\t\tswitch ( tokens[ i ] )\n\t\t{\n")
        for tok, bit in sorted(bits.items()):
            lines.append(f"\t\t\tcase \"{tok}\":\n\t\t\t\tm = m | {bit};\n\t\t\t\tbreak;\n")
        lines.append("\t\t}\n\t}\n\treturn m;\n}\n")
    else:
        lines.append("\nbot_weapondata_timemask( tokens )\n{\n\treturn 0;\n}\n")
    for number, chunk in enumerate(chunks):
        lines.append(f"\nbot_weapondata_time{number}( name, m )\n{{\n\tt = [];\n")
        for gun, mask, rows_ in chunk:
            lines.append(f"\tif ( name == \"{gun}\" )\n\t{{\n")
            for want, values in rows_:
                numbers = ", ".join(f"{value:.8g}" for value in values)
                lines.append(f"\t\tif ( ( m & {mask} ) == {want} )\n\t\t{{\n"
                             f"\t\t\treturn bot_weapondata_timerow( {numbers} );\n\t\t}}\n")
            lines.append("\t\tt[ 0 ] = 0;\n\t\treturn t;\n\t}\n")
        lines.append("\tt[ 0 ] = 0;\n\treturn t;\n}\n")
    count = 6 + len(KILL_DISTANCES)
    params = ", ".join("n%d" % i for i in range(1, count + 1))
    lines.append("\nbot_weapondata_timerow( " + params + " )\n{\n\tt = [];\n\tt[ 0 ] = 1;\n"
                 + "".join("\tt[ %d ] = n%d;\n" % (i, i) for i in range(1, count + 1))
                 + "\treturn t;\n}\n")
    return lines


def render(profiles_: Mapping[str, Profile], *, mod_name: str,
           version: Any = 1, attachments: Mapping[str, Profile] | None = None,
           stamp: str | None = None, mode: str = "relative",
           exclusions: Sequence[tuple[str, str]] | None = None,
           curves: Mapping[str, RecoilCurve] | None = None,
           raw_kicks: Mapping[str, Sequence[float]] | None = None,
           raw_times: Mapping[str, Sequence[float]] | None = None,
           form: str | None = None,
           zooms: Mapping[str, int] | None = None,
           two_shots: Mapping[str, int] | None = None) -> bytes:
    """The GSC table, ready to write over ``src/maps/mp/bots/_bot_weapondata.gsc``.

    Emitted as three functions matching what ``_bot_weaponcal`` calls. The
    stamp goes in both the header comment and a function, because a comment is
    invisible in game and the menu readout is the only place a stale table shows
    up before it has silently misled somebody for an evening.

    ``form`` is the header's form line; left out, it is :func:`form_mark`, which
    renders made-up tables through this same function and passes a dash.
    """
    stamp = stamp or f"{mod_name} v{version} ({time.strftime('%Y-%m-%d %H:%M')})"
    lines = [HEADER.format(form=form_mark() if form is None else form,
                           lo=CLAMP[0], hi=CLAMP[1],
                           wlo=WEIGHT_CLAMP[0], whi=WEIGHT_CLAMP[1],
                           hdlo=HEAD_CLAMP[0], hdhi=HEAD_CLAMP[1],
                           rlo=RELOAD_CLAMP[0], rhi=RELOAD_CLAMP[1],
                           flo=REFILL_CLAMP[0], fhi=REFILL_CLAMP[1],
                           nlo=NEED_CLAMP[0], nhi=NEED_CLAMP[1],
                           clo=REACH_CLAMP[0], chi=REACH_CLAMP[1],
                           tlo=REFIRE_CLAMP[0], thi=REFIRE_CLAMP[1],
                           mod=mod_name, version=version, mode=mode,
                           meaning=MEANING.get(mode, ''))]

    def row(key: str, p: Profile, c: RecoilCurve | None = None, z: int = 0, t: int | None = None) -> str:
        # The curve's seven are appended only when there is one: an attachment
        # row has none, and GSC hands the missing arguments in as undefined,
        # which bot_cal_row reads as "keep the heat model". The zoom, the
        # seventeenth, follows them on a gun that has both (every carriable gun
        # has a curve); missing, bot_cal_row reads it as 0, no figure. The
        # two-shot reach, the eighteenth, follows the zoom, written as 0 when a
        # gun has a two-shot figure and no zoom (0 there is "no zoom figure").
        tail = ""
        if c is not None:
            tail = (f", {c.ads_s1:.4f}, {c.ads_s2:.4f}, {c.ads_yaw:.4f}, "
                    f"{c.hip_s1:.4f}, {c.hip_s2:.4f}, {c.hip_yaw:.4f}, "
                    f"{c.recover:.3f}")
            if z or t is not None:
                tail += f", {int(z)}"
            if t is not None:
                tail += f", {int(t)}"
        return (f'\tt[ "{key}" ] = bot_cal_row( '
                f"{p.range:.3f}, {p.hip:.3f}, {p.kick:.3f}, "
                f"{p.weight:.3f}, {p.head:.3f}, "
                f"{p.reload:.3f}, {p.refill:.3f}, {p.need:.3f}, "
                f"{p.reach:.3f}{tail} );\n")

    # Every weapon with a profile or a curve. Sorted, which is the order
    # profiles() already returns, so a table with no curves is byte-identical.
    curves = curves or {}
    # Optional per-held-weapon request: only that coefficient array is built.
    # Old callers pass no argument and get the same profile table. Old GSC
    # tables ignore the new argument; their missing numeric schema fails closed.
    # THE KICK NUMBERS, by base gun and by the attachments that change them.
    #
    # Writing one `raw == "<full held name>"` per gun-and-attachment name would emit
    # 2,579 literals for 24 guns (3,899 for all 43), consuming 305-462 whole words of
    # the 2,048-word script string pool; matching by base gun + attachments avoids that.
    # The first server to load the 43-gun table ran out of half words 49 s into a plain match
    # (job 20261011-semikick-load: MT_AllocIndex, 149 bytes). The names stand for 72 sets of
    # numbers, and which set a gun has depends on a few of its attachments, so the lookup
    # asks for the gun and for those attachments. An attachment the generator has not seen
    # change a gun's numbers is ignored for that gun; a combination of the ones that do,
    # which no composed variant had, answers 0 as an unknown name did.
    #
    # NOT the same answer for every name a bot can hold, and the difference is one way: the
    # table of names missed a held name that carries a token no composed name had (the
    # `scope3` of a sight's variant, a sniper's own scope beside two attachments), and such a
    # gun ran on the stand-in. This lookup ignores the token and answers directly
    # so every composed weapon name resolves to the exact same numbers.
    #
    # The blocks live in functions of their own, KICK_BLOCKS_PER_FUNCTION number blocks to a
    # function: inside one braced section the blocks of all 43 guns made a jump longer than a
    # GSC jump can be and the pack did not build. The reader's contract is unchanged: element
    # 0 of the returned array is 1 and elements 1 to 15 the numbers, or element 0 is 0.
    #
    # ELEMENT 16 IS A TIME, NOT A KICK: refire_time() of the gun with those
    # attachments, where the files give one. It rides here and not on bot_cal_row because
    # this answer is by the name a bot holds: Rapid Fire shortens it on every gun that takes
    # it, and on a burst rifle not by Rapid Fire's own factor, since the engine's 0.2 s does
    # not scale; a factor on an attachment row could not say that. No reader in the mod
    # indexed past 14 when it was added, so a pack made before it carries the number and
    # never looks; a reader made after it tests isdefined, for a table made before.
    kick_guns: dict[str, dict[frozenset[str], tuple[float, ...]]] = {}
    for name, values in sorted((raw_kicks or {}).items()):
        if (len(values) not in (15, 16) or any(not math.isfinite(v) for v in values)
                or (len(values) == 16 and not REFIRE_CLAMP[0] <= values[15] <= REFIRE_CLAMP[1])):
            raise ValueError(f"invalid raw recoil payload for {name}")
        parts = kick_name_parts(name)
        if parts is None:
            raise ValueError(f"raw recoil name {name} is not iw5_<gun>_...")
        held = kick_guns.setdefault(parts[0], {}).setdefault(parts[1], tuple(values))
        if held != tuple(values):
            raise ValueError(f"{name}: the same gun and attachments under two names "
                             "carry different kick numbers")
    kick_rel = {gun: kick_relevant(table) for gun, table in kick_guns.items()}
    kick_bits = {tok: 1 << i for i, tok in
                 enumerate(sorted({t for rel in kick_rel.values() for t in rel}))}
    if len(kick_bits) > 30:
        raise ValueError("more than 30 attachments change a kick: one integer mask is too small")
    blocks: list[tuple[str, int, list[tuple[int, tuple[float, ...]]]]] = []
    for gun in sorted(kick_guns):
        rel = kick_rel[gun]
        rows: dict[int, tuple[float, ...]] = {}
        for atts, values in kick_guns[gun].items():
            rows[sum(kick_bits[t] for t in atts if t in rel)] = values
        blocks.append((gun, sum(kick_bits[t] for t in rel), sorted(rows.items())))
    chunks: list[list[tuple[str, int, list[tuple[int, tuple[float, ...]]]]]] = [[]]
    filled = 0
    for block in blocks:
        if filled and filled + len(block[2]) > KICK_BLOCKS_PER_FUNCTION:
            chunks.append([])
            filled = 0
        chunks[-1].append(block)
        filled += len(block[2])
    lines.append("\nbot_weapondata_table( raw )\n{\n\tt = [];\n")
    lines.append("\tif ( isdefined( raw ) )\n\t{\n"
                 "\t\tt[ 0 ] = 0;\n"
                 "\t\ttokens = strtok( raw, \"_\" );\n"
                 "\t\tif ( tokens.size < 2 || tokens[ 0 ] != \"iw5\" )\n\t\t{\n\t\t\treturn t;\n\t\t}\n"
                 "\t\tm = bot_weapondata_kickmask( tokens );\n")
    for number in range(len(chunks)):
        lines.append(f"\t\tt = bot_weapondata_kick{number}( tokens[ 1 ], m );\n"
                     "\t\tif ( t[ 0 ] )\n\t\t{\n\t\t\treturn t;\n\t\t}\n")
    lines.append("\t\treturn t;\n\t}\n")
    zooms = zooms or {}
    two_shots = two_shots or {}
    for name in sorted(set(profiles_) | set(curves)):
        lines.append(row(table_key(name), profiles_.get(name, Profile()),
                         curves.get(name), zooms.get(name, 0), two_shots.get(name)))
    lines.append("\n\treturn t;\n}\n")
    if kick_bits:
        lines.append("\nbot_weapondata_kickmask( tokens )\n{\n\tm = 0;\n"
                     "\tfor ( i = 2; i < tokens.size; i++ )\n\t{\n"
                     "\t\tswitch ( tokens[ i ] )\n\t\t{\n")
        for tok, bit in sorted(kick_bits.items()):
            lines.append(f"\t\t\tcase \"{tok}\":\n\t\t\t\tm = m | {bit};\n"
                         "\t\t\t\tbreak;\n")
        lines.append("\t\t}\n\t}\n\treturn m;\n}\n")
    else:
        # No attachment changes any gun's numbers: nothing to set, and no empty switch.
        lines.append("\nbot_weapondata_kickmask( tokens )\n{\n\treturn 0;\n}\n")
    for number, chunk in enumerate(chunks):
        lines.append(f"\nbot_weapondata_kick{number}( name, m )\n{{\n\tt = [];\n")
        for gun, mask, rows_ in chunk:
            lines.append(f"\tif ( name == \"{gun}\" )\n\t{{\n")
            for want, values in rows_:
                # Emit one statement per answer (not one statement per array element)
                # to keep compiled bytecode well under the engine script pool limit.
                # the same, element for element; bot_weapondata_kickrow builds it.
                numbers = ", ".join(f"{value:.8g}" for value in values)
                lines.append(f"\t\tif ( ( m & {mask} ) == {want} )\n\t\t{{\n"
                             f"\t\t\treturn bot_weapondata_kickrow( {numbers} );\n\t\t}}\n")
            lines.append("\t\tt[ 0 ] = 0;\n\t\treturn t;\n\t}\n")
        lines.append("\tt[ 0 ] = 0;\n\treturn t;\n}\n")
    widths = sorted({len(values) for _, _, rows_ in blocks for _, values in rows_})
    if widths:
        # Element 0 is 1 (found), elements 1 on the numbers in the order they were given.
        # A number only some answers carry is set where it was handed in and not otherwise,
        # so a shorter answer has no such element, as it had none before.
        names = [f"n{index}" for index in range(1, widths[-1] + 1)]
        lines.append(f"\nbot_weapondata_kickrow( {', '.join(names)} )\n{{\n\tt = [];\n\tt[ 0 ] = 1;\n")
        for index, name in enumerate(names, 1):
            if index <= widths[0]:
                lines.append(f"\tt[ {index} ] = {name};\n")
            else:
                lines.append(f"\tif ( isdefined( {name} ) )\n\t{{\n\t\tt[ {index} ] = {name};\n\t}}\n")
        lines.append("\treturn t;\n}\n")
    lines.extend(_times_lines(raw_times))

    lines.append("\nbot_weapondata_attachments()\n{\n\tt = [];\n")
    for token, p in (attachments or {}).items():
        lines.append(row(token, p))
    lines.append("\n\treturn t;\n}\n")

    # §6.1's blocklists. Emitted as calls rather than as keys, which is the
    # whole point: `bot_cal_exclude` builds the lookup key itself, so the
    # nesting convention lives in exactly one place and this side never spells
    # it. The table that came before was keyed by both sides independently and
    # they disagreed silently for the whole life of the feature -- see
    # `table_key`. The one convention still shared is the weapon *name*, and
    # `table_key` is the single mirror of that, with a round-trip test.
    lines.append("\nbot_weapondata_exclusions()\n{\n")
    for scope, item in (exclusions or ()):
        lines.append(f'\tbot_cal_exclude( "{scope}", "{item}" );\n')
    if not exclusions:
        lines.append("\t// nothing blocked in this mod\n")
    lines.append("}\n")

    lines.append("\nbot_weapondata_stamp()\n{\n"
                 f'\treturn "{stamp}";\n' "}\n")

    return "".join(lines).encode("utf-8")


# ------------------------------------------------------------------ the form
#
# The Bots tab's button replaces the table inside the pack that is installed
# (codlab/botpack.py), and that pack's code has only ever been loaded with the
# table it carries. A table of the same FORM with other numbers is what a
# calibration is for. A table of another form -- full-name lookup vs compact
# lookup, say -- changes compiled script shape and pool cost even with similar
# numbers, so form_mark() hashes the rendered script structure.
#
# So every table says which form it is, and the mark is worked out, not kept:
# nobody has to remember to raise it.

#: What a row's columns MEAN, as a number raised by hand. The one case no reading
#: of bytes can see: a column that kept its place and its shape and changed its
#: meaning, with the reader in ``_bot_weaponcal.gsc`` changed to match. Raise it
#: in that commit and every table made before it reads as another form.
TABLE_CONTRACT = 1

#: The header's form line, read back.
FORM_RE = re.compile(r"^\tform:\s+([0-9a-f]{12})\s*$", re.M)


def _form_fixtures() -> list[dict[str, Any]]:
    """Made-up tables that between them take every branch of :func:`render`.

    ``form_problems`` holds them to that: a line of ``render`` these do not reach
    is a way of writing a table that the mark would not notice changing.
    """
    curve = RecoilCurve(0.11, 0.12, 0.13, 0.21, 0.22, 0.23, 0.9)
    # Seven guns of four variants each. Each gun's numbers depend on both
    # attachments, so two mask bits are set; 28 blocks are more than one kick
    # function holds, so there are two.
    kicks: dict[str, tuple[float, ...]] = {}
    for g in range(7):
        for a, atts in enumerate(((), ("alpha",), ("bravo",), ("alpha", "bravo"))):
            name = "_".join((f"iw5_gun{g}_mp",) + atts)
            kicks[name] = tuple(round(g + a / 4 + i / 16, 4) for i in range(15))
            if g % 2:
                # Every other gun with the sixteenth number, the time: both lengths of
                # an answer are written, so the mark holds the one a real table has.
                kicks[name] += (round(0.05 + g / 8 + a / 16, 3),)
    return [
        # The least a table can be: one row with no curve, no kick, nothing blocked.
        dict(profiles_={"iw5_gun0_mp": Profile(kick=1.25)}, mod_name="form", version=0,
             stamp="form"),
        dict(profiles_={"iw5_gun0_mp": Profile(kick=1.25), "iw5_gun1_mp": Profile(range=0.8)},
             mod_name="form", version=0, stamp="form", mode="absolute",
             attachments={"alpha": Profile(hip=1.5)},
             exclusions=[(EXCL_ALL, "item_a"), ("iw5_gun0", "item_b")],
             curves={"iw5_gun0_mp": curve, "iw5_gun2_mp": curve}, raw_kicks=kicks,
             zooms={"iw5_gun0_mp": 15}, two_shots={"iw5_gun0_mp": 4000, "iw5_gun2_mp": 0}),
    ]


def _mark(render_fn: Any = None, contract: int | None = None) -> str:
    h = hashlib.sha256(f"contract {TABLE_CONTRACT if contract is None else contract}\n"
                       .encode("ascii"))
    for fixture in _form_fixtures():
        table = (render_fn or render)(form="-", **fixture)
        h.update(botpack.gsc_code(table).encode("utf-8") + b"\n")
    return h.hexdigest()[:12]


@functools.lru_cache(maxsize=1)
def form_mark() -> str:
    """Twelve hex naming what :func:`render` writes, whatever numbers it is handed.

    The made-up tables above are rendered with the time and the names fixed, their
    comments and white space are taken out, and the rest is hashed with
    ``TABLE_CONTRACT``. It moves exactly when the renderer writes different script
    for the same input, and not when a header comment is reworded.
    """
    return _mark()


def read_form(src: bytes | str | None) -> str | None:
    """The form a table says it is, or None. Legacy unversioned tables say
    nothing, and unknown is treated as different."""
    if src is None:
        return None
    if isinstance(src, bytes):
        src = src.decode("utf-8", errors="replace")
    m = FORM_RE.search(src)
    return m.group(1) if m else None


def form_problems(fixtures: Sequence[Mapping[str, Any]] | None = None) -> list[str]:
    """Is the form mark an instrument? Empty when it is.

    Three things, each able to fail: the made-up tables reach every line of
    ``render`` that is not a refusal; the mark is the same asked twice; and it
    MOVES for a row given one more argument, for a renamed function, for
    fewer kick blocks to a function, and for a raised contract number.

    ``fixtures`` stands in for the made-up tables in the first of those, so that
    ``tools/check.py`` can show the reach test failing on too small a set.
    """
    import ast
    import inspect
    import sys
    import textwrap

    problems: list[str] = []
    lines, first = inspect.getsourcelines(render)
    source = textwrap.dedent("".join(lines))

    def lines_of(code: Any) -> set[int]:
        out = {ln for _, _, ln in code.co_lines() if ln}
        for const in code.co_consts:
            if hasattr(const, "co_lines"):
                out |= lines_of(const)
        return out

    def codes_of(code: Any) -> set[Any]:
        out = {code}
        for const in code.co_consts:
            if hasattr(const, "co_lines"):
                out |= codes_of(const)
        return out

    refusals: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Raise):
            refusals.update(range(node.lineno + first - 1, (node.end_lineno or node.lineno) + first))
    mine = codes_of(render.__code__)
    seen: set[int] = set()

    def tracer(frame: Any, event: str, arg: Any) -> Any:
        if frame.f_code not in mine:
            return None
        seen.add(frame.f_lineno)
        return tracer

    old = sys.gettrace()
    sys.settrace(tracer)
    try:
        for fixture in (_form_fixtures() if fixtures is None else fixtures):
            render(form="-", **fixture)
    finally:
        sys.settrace(old)
    unreached = sorted(lines_of(render.__code__) - refusals - seen)
    if unreached:
        problems.append("the made-up tables do not reach line(s) "
                        + ", ".join(str(n) for n in unreached)
                        + " of render(): the mark would not notice those changing")

    base = _mark()
    if _mark() != base:
        problems.append("the form mark is not the same asked twice")

    def mutated(old_text: str, new_text: str) -> Any:
        if source.count(old_text) != 1:
            problems.append(f"form_problems cannot mutate render(): {old_text!r} is in it "
                            f"{source.count(old_text)} time(s)")
            return None
        scope = dict(globals())
        exec(compile(source.replace(old_text, new_text), "<mutated render>", "exec"), scope)
        return scope["render"]

    for what, old_text, new_text in (
            ("a row given one more argument",
             'f"{p.reach:.3f}{tail} );\\n")', 'f"{p.reach:.3f}{tail}, 1.0 );\\n")'),
            ("the stamp function renamed",
             'lines.append("\\nbot_weapondata_stamp()\\n{\\n"',
             'lines.append("\\nbot_weapondata_stampx()\\n{\\n"')):
        fn = mutated(old_text, new_text)
        if fn is not None and _mark(fn) == base:
            problems.append(f"the form mark did not move for {what}")

    global KICK_BLOCKS_PER_FUNCTION
    keep = KICK_BLOCKS_PER_FUNCTION
    KICK_BLOCKS_PER_FUNCTION = 12
    try:
        if _mark() == base:
            problems.append("the form mark did not move for fewer kick blocks to a function")
    finally:
        KICK_BLOCKS_PER_FUNCTION = keep
    if _mark(contract=TABLE_CONTRACT + 1) == base:
        problems.append("the form mark did not move for a raised contract number")
    return problems


def bare_stats(weapons: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Compose every weapon with no attachments and no proficiencies."""
    return {name: w.compose([]).stats for name, w in weapons.items()}


def build(mod_weapons: Mapping[str, Any], stock_weapons: Mapping[str, Any], *,
          mod_name: str, version: Any = 1, mode: str = "relative",
          convergence: str = "flat",
          overrides: Mapping[str, float] | None = None,
          exclude_all: Iterable[str] | None = None,
          exclude_weapon: Mapping[str, Iterable[str]] | None = None,
          loadout: Mapping[str, str] | None = None,
          unsaved: int = 0,
          dual_wield: Any = None
          ) -> tuple[bytes, dict[str, Profile]]:
    """Weapons in, GSC out. Returns the source and the rows it emitted.

    The exclusion lists are deliberately *not* folded into ``profiles()``: a
    weapon with a blocklist and an otherwise stock profile still has to reach
    the game, and ``profiles()`` drops every neutral row on purpose.

    ``unsaved`` is how many edits the weapons carry that no saved version holds.
    Above zero the stamp says so (``UNSAVED_MARK``): a version number cannot
    record them, and a table stamped v47 that is not v47 is what the server's
    own "Bot Warfare cal:" line would otherwise print for it.
    """
    mod_stats = bare_stats(mod_weapons)
    p = profiles(mod_stats, bare_stats(stock_weapons), mode=mode,
                 convergence=convergence, overrides=overrides, loadout=loadout)
    # The recoil curve is absolute -- the gun's own degrees -- so it is measured
    # on the mod alone, in either mode. BOT-RECOIL-AND-NOTICING.md concept A.
    curves = recoil_curves(mod_stats, loadout)
    stamp = (f"{mod_name} v{version}{UNSAVED_MARK if unsaved else ''} "
             f"[{mode}/{convergence}] ({time.strftime('%Y-%m-%d %H:%M')})")
    # Carry signed native impulse bounds separately from the mean curve.
    # Compose zero/one/two-attachment variants, including overrides; group equal coefficients
    # when rendering. Runtime allocates only weapons actually requested by the
    # default-off feedback model/probe, not every attachment combination.
    from ...model import AttachmentRules, parse_variant
    raw_kicks = {}
    raw_times = {}
    # The dry-gun kill times' miss rate takes the stock game's median kick, as hit_rate's every caller does.
    kick_scale = _median_of(bare_stats(stock_weapons), kick_severity)
    for name, weapon in mod_weapons.items():
        st = mod_stats[name]
        # Emit kick blocks for every carriable weapon regardless of fire type
        # (including semi-auto, burst, bolt, and pump weapons, so follow-up shots
        # like a Barrett carry real per-shot kick data).
        # The blocks are data: nothing in the pack asks for a block of a gun that is
        # not full-automatic until the script's own gate is lifted.
        if (not is_carriable(name, st) or not has_kill_stats(st)
                or (loadout and not in_multiplayer(name, loadout))):
            continue
        for variant, composed in weapon.compose_all(AttachmentRules(max_count=2)).items():
            tokens = parse_variant(variant, weapon.name, weapon.attachments)
            # Held two at a time the game reads timers of its own (each hand's fire time, a
            # bolt's one-handed rechamber, the akimbo reload and raise), which the adapter
            # restates when the caller hands it over; without it an akimbo variant has the
            # figure its composed files give. The kick's fifteen are never restated.
            held = dict(composed.stats)
            if dual_wield is not None and tokens:
                dual_wield(weapon, list(tokens), held)
            # The dry-gun choice's six seconds (weapon_times), by the names the kick numbers
            # use, and for every variant of a carriable gun whether or not it has a kick.
            times = weapon_times(held, kick_scale=kick_scale)
            if times is not None:
                raw_times[variant] = times
                if tokens:
                    raw_times[weapon.name + "_" + "_".join(tokens)] = times
                    if len(tokens) == 2:
                        raw_times[weapon.name + "_" + "_".join(reversed(tokens))] = times
            m = RecoilModel.from_stats(composed.stats)
            if m.fire_time <= 0 or m.hip_center < 0 or m.ads_center < 0:
                continue
            payload = (*m.hip_pitch, *m.hip_yaw, m.hip_center,
                m.hip_reduced[0], m.hip_reduced[1], *m.ads_pitch, *m.ads_yaw,
                m.ads_center, m.ads_reduced[0], m.ads_reduced[1], m.fire_time)
            # The sixteenth number, a time: see refire_time() and render().
            again = refire_time(held) if TABLE_REFIRE else None
            if again is not None:
                payload += (again,)
            raw_kicks[variant] = payload
            # Asset iw5_m4_reflex_mp versus held-name iw5_m4_mp_reflex.
            # A second attachment's held ordering may be reversed; both alias
            # the explicitly composed asset, never a bare-gun approximation.
            if tokens:
                raw_kicks[weapon.name + "_" + "_".join(tokens)] = payload
                if len(tokens) == 2:
                    raw_kicks[weapon.name + "_" + "_".join(reversed(tokens))] = payload
    return render(p, mod_name=mod_name, version=version, stamp=stamp,
                  mode=mode, curves=curves, raw_kicks=raw_kicks, raw_times=raw_times,
                  exclusions=exclusion_pairs(exclude_all, exclude_weapon),
                  zooms=zooms(mod_stats), two_shots=two_shots(mod_stats)), p


# --------------------------------------------------------------------- cli

def kick_name_parts(name: str) -> tuple[str, frozenset[str]] | None:
    """``(gun, attachments)`` of a weapon name as the generated lookup splits it.

    ``iw5_m4_mp_reflex_grip`` (the name a player holds) and ``iw5_m4_reflex_grip_mp`` (the
    asset's) both give ``("m4", {"reflex", "grip"})``: the second token is the gun, ``mp``
    is dropped and every other token after it is an attachment, in any order. This is the
    single mirror of what ``bot_weapondata_table( raw )`` does with ``strtok``.
    """
    toks = name.split("_")
    if len(toks) < 2 or toks[0] != "iw5" or not toks[1]:
        return None
    return toks[1], frozenset(t for t in toks[2:] if t != "mp")


def kick_relevant(table: Mapping[frozenset[str], tuple[float, ...]]) -> frozenset[str]:
    """The attachments a gun's kick numbers depend on.

    Starts from every attachment seen on the gun and drops one at a time, in name order,
    whenever the numbers are still a function of what is left. Deterministic; not
    guaranteed the smallest set, only one that decides every composed variant.
    """
    rel = set().union(*table) if table else set()
    for a in sorted(rel):
        trial = rel - {a}
        seen: dict[frozenset[str], tuple[float, ...]] = {}
        ok = True
        for atts, values in table.items():
            key = frozenset(atts & trial)
            if seen.setdefault(key, values) != values:
                ok = False
                break
        if ok:
            rel = trial
    return frozenset(rel)


#: Kick blocks to one generated function. A GSC jump has a reach, and the blocks of
#: every gun inside one braced section passed it; see render().
KICK_BLOCKS_PER_FUNCTION = 24

#: Where the mod expects the generated table. Relative to the repo root.
DEFAULT_OUT = "botwarfare/src/maps/mp/bots/_bot_weapondata.gsc"


def main(argv: list[str] | None = None, *, read_only: bool = True) -> int:
    """The command line: measure a saved mod, print its rows, write its table.

    Reads its workspace strictly read-only and writes only the file ``--out``
    names (so CLI runs never touch ``settings.json``). Where the workspace
    cannot be read without writing (no parse of stock, unpacked files that are
    no longer current, settings that cannot be read) it stops and explains;
    opening the workspace in Weapon Lab once resolves the first two.

    ``read_only=False`` is ``reader_problems``' control and nothing else: no
    switch of the command line reaches it.
    """
    from ...app import ReadOnlyWorkspace
    from ...config import ConfigUnreadable
    from ..base import ReadOnlyAdapter

    try:
        return _main(argv, read_only)
    except (ReadOnlyWorkspace, ReadOnlyAdapter, ConfigUnreadable) as exc:
        raise SystemExit(f"botcal: {exc}") from exc


def _main(argv: list[str] | None, read_only: bool) -> int:
    import argparse
    from pathlib import Path

    from ...app import App

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mod", help="mod id, as listed by --list")
    ap.add_argument("--version", type=int, default=None,
                    help="mod version to read (default: latest)")
    ap.add_argument("--mode", choices=MODES, default="relative")
    ap.add_argument("--convergence", choices=sorted(CONVERGENCE), default="flat",
                    help="how hard pick rate follows desirability (default: flat)")
    ap.add_argument("--overrides", type=Path, default=None,
                    help='JSON of {"iw5_aa12_mp": 0.4}: manual pick-weight '
                         "multipliers, applied on top of whatever the mode "
                         "computes. This is the stopgap for the editor-side "
                         "editor-side bot calibration override layer, "
                         "which the app now has a control for.")
    ap.add_argument("--workspace", default="workspace")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--list", action="store_true", help="list mods and exit")
    ap.add_argument("-n", "--dry-run", action="store_true",
                    help="print the rows, write nothing")
    args = ap.parse_args(argv)

    app = App(args.workspace, read_only=read_only)
    if args.list:
        for m in app.list_mods():
            print(f"{m['id']:<24} {m['game']:<5} v{m['versions'][-1]['number']}")
        return 0

    # journal=False: generating a table is not an editing session, and beginning
    # one would re-head the crash journal and throw away an unsaved recovery.
    project = app.open_mod(args.mod, args.version, journal=False)
    if project.game != "iw5":
        raise SystemExit(f"{args.mod} is a {project.game} mod; the bot fork is IW5 only")

    # The editor's own override layer first (§6), then the file on top -- so
    # the flag stays a way to try something without committing it, rather than
    # a second source of truth that silently disagrees with the mod.
    overrides = app.bot_overrides()
    if overrides:
        print(f"{len(overrides)} weight override(s) from the mod's bot block")
    if args.overrides:
        import json
        extra = {k: float(v) for k, v in
                 json.loads(args.overrides.read_text(encoding="utf-8")).items()}
        overrides.update(extra)
        print(f"{len(extra)} manual weight override(s) from {args.overrides}")

    # The section 6.1 blocklists. Mod-wide and per weapon, both out of the
    # same `bot` blocks the weights live in.
    excl = app.bot_exclusions()
    excl_all = excl.pop("*", [])
    if excl_all or excl:
        print(f"{len(excl_all)} mod-wide exclusion(s), "
              f"{sum(len(v) for v in excl.values())} on {len(excl)} weapon(s)")

    stock, _ = app.baseline("stock")
    src, rows = build(project.weapons, stock, mod_name=args.mod,
                      version=project.base_version, mode=args.mode,
                      convergence=args.convergence, overrides=overrides,
                      exclude_all=excl_all, exclude_weapon=excl,
                      loadout=app_loadout_classes(app),
                      dual_wield=getattr(app.adapter(project.game), "dual_wield", None))

    for name, p in rows.items():
        print(f"  {name:<24} range={p.range:.3f}  hip={p.hip:.3f}  "
              f"kick={p.kick:.3f}  head={p.head:.3f}  pick={p.weight:.3f}  "
              f"reload={p.reload:.3f}  refill={p.refill:.3f}  need={p.need:.3f}  "
              f"reach={p.reach:.3f}")
    print(f"{count_rows(src)} row(s) ({len(rows)} with multipliers), {args.mode} mode, {args.convergence} convergence, "
          f"from {args.mod} v{project.base_version}")

    # A class the mod moved as a whole, by less than one weapon's deadband --
    # which emits nothing at all and is invisible in the row list above.
    for warning in class_drift(bare_stats(project.weapons), bare_stats(stock)):
        print(f"  warning: {warning}")

    if args.dry_run:
        return 0

    out = Path(args.out)
    out.write_bytes(src)
    print(f"wrote {out} ({len(src)} bytes)")
    return 0



def reader_problems(*, read_only: bool = True) -> list[str]:
    """Does the command line leave the workspace it measures exactly as it was?

    A made-up workspace in a temporary folder: a game folder with two zones and
    a binary that are nothing of the kind, settings as a person might have left
    them, a mod of two made-up guns saved through the store as a real one is,
    the parse of stock and the mark that says the unpacked files are current.
    It is listed by every file's bytes and time; then ``main`` lists the mods,
    prints the rows, and writes a table to a file OUTSIDE the workspace; then
    it is listed again. And a reader's one refusal on this road: when the game
    files are no longer the ones the unpacked files came from, it says so and
    unpacks nothing.

    ``read_only=False`` is the control, for the caller that has to see this
    fail: the same three runs as an ordinary session, which saves the settings
    and remembers what it read from the binary. (It unpacks nothing either:
    the made-up workspace is current. The refusal is asked of the reader alone,
    since an ordinary session would answer it by starting the unpacker.)
    """
    import contextlib
    import io
    import json
    import tempfile

    from ...app import IMPORT_CACHE_VERSION, App
    from ...config import CONFIG_NAME
    from ...model import AttachmentRules, Weapon
    from ..base import GameAdapter

    rifle = {
        "weaponType": "bullet", "weaponClass": "rifle", "inventoryType": "primary",
        "fireType": "Full Auto", "fireTime": 0.08, "clipSize": 30, "damage": 40, "minDamage": 20,
        "maxDamageRange": 1000, "minDamageRange": 2000,
        "adsViewKickPitchMin": 20, "adsViewKickPitchMax": 40,
        "adsViewKickYawMin": -20, "adsViewKickYawMax": 20, "adsViewKickCenterSpeed": 1400,
        "hipViewKickPitchMin": 30, "hipViewKickPitchMax": 60,
        "hipViewKickYawMin": -30, "hipViewKickYawMax": 30, "hipViewKickCenterSpeed": 1400,
        "adsTransInTime": 0.25, "reloadTime": 2.0, "reloadAddTime": 1.4, "reloadEmptyTime": 2.4,
        "hipSpreadStandMin": 2.0, "hipSpreadMax": 7.0, "adsSpread": 0.0,
    }
    pistol = dict(rifle, weaponClass="pistol", fireType="Single Shot", fireTime=0.11, clipSize=12,
                  damage=35, minDamage=17, maxDamageRange=400, minDamageRange=900)

    def guns(**edit: Any) -> dict[str, Weapon]:
        return {"iw5_madeupa_mp": Weapon(name="iw5_madeupa_mp", display="A", category="assault",
                                         master=dict(rifle, **edit)),
                "iw5_madeupb_mp": Weapon(name="iw5_madeupb_mp", display="B", category="pistol",
                                         master=dict(pistol))}

    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="codlab-botcal-") as tmp:
        top = Path(tmp)
        ws, game = top / "workspace", top / "game"
        zone = game / "zone" / "english"
        for folder in (ws, zone, top / "storage"):
            folder.mkdir(parents=True)
        for name in ("common_mp.ff", "patch_mp.ff"):
            (zone / name).write_bytes(b"not a zone: " + name.encode())
        (game / "iw5mp.exe").write_bytes(b"not a binary")
        places = {"install": str(game), "storage": str(top / "storage")}
        settings = json.dumps({"theme": "acid", "aKeyOfAnotherVersion": 1,
                               "paths": {"iw5": places}})
        (ws / CONFIG_NAME).write_text(settings, encoding="utf-8")
        (ws / "installed.json").write_text(json.dumps({"schema": 1, "entries": []}),
                                           encoding="utf-8")

        # Made by an ordinary session and by hand, as a workspace is by a Lab that has
        # been used: the mod, the parse of stock, the mark on the unpacked files.
        lab = App(ws)
        made = lab.store.create_mod("made up", "iw5")
        lab.store.save_version(made.mod_id, guns(fireTime=0.1, damage=45), AttachmentRules(), "one")
        adapter = lab.adapter("iw5")
        key = f"{adapter.stock_cache_key()}-v{IMPORT_CACHE_VERSION}"
        (ws / "cache").mkdir(exist_ok=True)
        (ws / "cache" / f"iw5-{key}.json").write_text(json.dumps(
            {"key": key, "weapons": {k: w.as_json() for k, w in guns().items()}}), encoding="utf-8")
        dump = adapter.cache_dir / "dump"
        (dump / "weapons").mkdir(parents=True)
        (dump / ".source.json").write_text(json.dumps(adapter._source_fingerprint()),
                                           encoding="utf-8")
        (ws / CONFIG_NAME).write_text(settings, encoding="utf-8")       # as a person left it

        def listing() -> dict[str, Any]:
            return {p.relative_to(ws).as_posix():
                    ("folder" if p.is_dir() else (p.read_bytes(), p.stat().st_mtime_ns))
                    for p in sorted(ws.rglob("*"))}

        def changed(before: dict[str, Any]) -> str:
            after = listing()
            return ", ".join(sorted(k for k in set(before) | set(after)
                                    if before.get(k) != after.get(k))[:6])

        if not adapter._dump_matches(adapter._source_fingerprint()):
            # Never from a check: an ordinary session would answer this by unpacking.
            return ["the made-up workspace's unpacked files do not read as current; "
                    "nothing was run on it"]
        before = listing()
        out = top / "table.gsc"
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            for what, argv in (("listing the mods", ["x", "--list"]),
                               ("printing the rows", [made.mod_id, "-n"]),
                               ("writing the table", [made.mod_id, "--out", str(out)])):
                try:
                    code = main(argv + ["--workspace", str(ws)], read_only=read_only)
                except (Exception, SystemExit) as exc:  # noqa: BLE001 - it is the finding
                    problems.append(f"{what} failed: {exc!r}")
                else:
                    if code != 0:
                        problems.append(f"{what} ended with {code}")
        if made.mod_id not in said.getvalue():
            problems.append("the mod was not listed")
        if not out.is_file() or count_rows(out.read_bytes()) != 2:
            problems.append("the measuring run did not write its table of two guns")
        if changed(before):
            problems.append("measuring a mod changed its workspace: " + changed(before))
        if not read_only:
            return problems

        def refuses(what: str, says: str) -> None:
            before = listing()
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    main([made.mod_id, "-n", "--workspace", str(ws)])
                problems.append(f"{what}: the reader measured all the same")
            except SystemExit as exc:
                if says not in str(exc):
                    problems.append(f"{what}: the reader's refusal does not say why: {exc}")
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{what}: the reader did not refuse but failed: {exc!r}")
            if changed(before):
                problems.append(f"{what}: a refused measuring run changed " + changed(before))

        mark = dump / ".source.json"
        current = mark.read_bytes()
        # Unpacked files from before the mark existed carry a key only. An ordinary
        # session adopts them and writes the mark; a reader adopts them and writes nothing.
        mark.unlink()
        (dump / ".key").write_text(GameAdapter.stock_cache_key(adapter), encoding="utf-8")
        before = listing()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                main([made.mod_id, "-n", "--workspace", str(ws)])
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            problems.append(f"unpacked files of the older form were not taken: {exc!r}")
        if changed(before):
            problems.append("taking unpacked files of the older form changed " + changed(before))
        (dump / ".key").unlink()
        mark.write_bytes(current)

        mark.write_text(json.dumps({"common_mp.ff": {"size": 1, "sha256": "of other files"}}),
                        encoding="utf-8")
        refuses("with unpacked files that came from other game files", "does not unpack")
        mark.write_bytes(current)
        (zone / "patch_mp.ff").write_bytes(b"another file under the same name")
        refuses("with game files the parse of stock was not made from", "does not import")
    return problems


# ------------------------------------------------------------------- one button

#: The repo root, so the endpoint can find ``botwarfare/`` without depending on
#: the server's cwd. ``DEFAULT_OUT`` and ``check_mod_constants``' default are
#: both repo-relative and the CLI is always run from the root, but a server
#: started from anywhere is a different matter.
REPO_ROOT = Path(__file__).resolve().parents[3]

#: The stamp ``build()`` writes, read back. One line, and the only thing the
#: game can show about which mod its bots were calibrated against -- the menu
#: readout prints exactly this string.
STAMP_RE = re.compile(
    r'bot_weapondata_stamp\(\)\s*\{\s*return\s+"([^"]*)"\s*;', re.S)

#: Suffix appended to the version in the stamp of a table made from unsaved edits.
#: Keep compatible with ``STAMP_PARTS`` below.
UNSAVED_MARK = "+unsaved"

#: ``<mod> v<n>[+unsaved] [<mode>/<convergence>] (<when>)``. The bracket is
#: optional because tables generated before §2.1's convergence modes existed do
#: not carry it, and a table that old should read as *unparsed on that field*
#: rather than as a mismatch.
STAMP_PARTS = re.compile(
    r"^(?P<mod>.+?) v(?P<version>\d+)(?P<unsaved>\+unsaved)?"
    r"(?: \[(?P<mode>[a-z]+)/(?P<convergence>[a-z]+)\])?"
    r"(?: \((?P<when>[^)]*)\))?$")


def read_stamp(src: bytes | str) -> str | None:
    """The stamp out of a generated table, or None if there is not one.

    Parsed out of the rendered source rather than returned by ``build()``,
    deliberately: the same function then reads the *installed* file, and a
    reader that only works on freshly generated bytes could not have caught
    the staleness this exists to catch.
    """
    if isinstance(src, bytes):
        src = src.decode("utf-8", errors="replace")
    m = STAMP_RE.search(src)
    return m.group(1) if m else None


def parse_stamp(stamp: str) -> dict[str, Any]:
    """Split a stamp into its fields. Unrecognised parts come back None."""
    m = STAMP_PARTS.match(stamp.strip())
    if not m:
        return {"mod": None, "version": None, "mode": None,
                "convergence": None, "when": None, "unsaved": False}
    d = m.groupdict()
    return {**d, "version": int(d["version"]) if d["version"] else None,
            "unsaved": bool(d["unsaved"])}


def count_rows(src: bytes | str) -> int:
    """Rows in a generated table -- the same count the in-game readout prints.

    ``bot_cal_count()`` is ``level.bot_cal_table.size``, so this has to count
    the rows in ``bot_weapondata_table`` and nothing else. Sliced rather than
    counted over the whole file because the header comment spells the row
    signature out, and counting that made 37 weapons read as 38 -- which is
    the one number this is compared against.
    """
    if isinstance(src, bytes):
        src = src.decode("utf-8", errors="replace")
    _, _, rest = src.partition("bot_weapondata_table(")
    table, _, _ = rest.partition("bot_weapondata_attachments")
    return table.count("bot_cal_row(")


def _count_rows_with(src: bytes | str, arguments: int) -> int:
    """Rows of the table's profile function with at least ``arguments`` arguments."""
    if isinstance(src, bytes):
        src = src.decode("utf-8", errors="replace")
    _, _, rest = src.partition("bot_weapondata_table(")
    table, _, _ = rest.partition("bot_weapondata_attachments")
    rows = table.split("bot_cal_row(")[1:]
    return sum(1 for r in rows if r.partition(")")[0].count(",") >= arguments - 1)


def count_zoom_rows(src: bytes | str) -> int:
    """Rows in a generated table that carry a zoom figure (the seventeenth argument).

    Zero in legacy tables without zoom columns, which remain valid:
    the planner reads a missing zoom as no figure and leans on reach alone.
    """
    return _count_rows_with(src, 17)


def count_two_shot_rows(src: bytes | str) -> int:
    """Rows that carry a two-shot reach (the eighteenth argument); zero in legacy tables,
    on which the long job's floor reads range, so sniper-type bots take sniper rifles only."""
    return _count_rows_with(src, 18)


#: Status notes added by table_status for zoom and two-shot reach columns.
ZOOM_NOTE = ("Zoom is each gun's own sight: a scope from an attachment counts at the "
             "gun's iron sights until the Lab reads attachment definitions.")
ZOOMLESS_NOTE = ("This table carries no zoom figures, so sniper-type bots choose by "
                 "reach alone. Calibrate again to give them the zoom.")
TWO_SHOTLESS_NOTE = ("This table carries no two-shot reach, so sniper-type bots take sniper "
                     "rifles only. Calibrate again to let them take any gun that kills in two "
                     "hits at long range.")


def read_botcal_dat_info(src: bytes | str) -> dict[str, Any] | None:
    """Parse summary metadata from a standalone ``BOTCAL-DATA 1`` block, or None."""
    text = src.decode("utf-8", errors="replace") if isinstance(src, bytes) else src
    a = text.find("BOTCAL-DATA 1")
    if a < 0:
        return None
    b = text.find("BOTCAL-DATA END", a)
    if b < 0:
        return None
    stamp: str | None = None
    rows = 0
    zoom_rows = 0
    two_shot_rows = 0
    for raw_line in text[a:b].splitlines()[1:]:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("stamp "):
            stamp = line[6:].strip()
        elif line.startswith("row "):
            parts = line.split()
            n_nums = max(0, len(parts) - 2)
            rows += 1
            if n_nums >= 17:
                zoom_rows += 1
            if n_nums >= 18:
                two_shot_rows += 1
    return {
        "stamp": stamp,
        "rows": rows,
        "zoomRows": zoom_rows,
        "twoShotRows": two_shot_rows,
        "form": form_mark(),
    }


def mod_botcal_path(app: Any, slug: str | None = None) -> Path | None:
    """Where a Mod Folder's standalone ``botcal.dat`` lives in Plutonium storage."""
    from ...modstore import is_safe_mod_slug

    config = getattr(app, "config", None)
    paths = config.paths.get("iw5") if config is not None else None
    if not (paths and paths.storage):
        return None
    project = getattr(app, "project", None)
    mod_slug = slug or (project.mod_id if project is not None else "")
    if not mod_slug or not is_safe_mod_slug(mod_slug):
        return None
    return Path(paths.storage) / "mods" / mod_slug / BOTCAL_DAT_NAME


def installed_pack(app: Any) -> Path | None:
    """Where the bot pack the game loads is, or None when Plutonium's folder is not known."""
    config = getattr(app, "config", None)
    paths = config.paths.get("iw5") if config is not None else None
    return Path(paths.storage) / botpack.IWD_NAME if paths and paths.storage else None


def queue_state() -> Path:
    """Where the headless queue keeps its lock and its recovery marker."""
    return REPO_ROOT / botpack.QUEUE_STATE


def table_status(app: Any, out: Path | str | None = None) -> dict[str, Any]:
    """Compare the game's installed calibration table against the open mod."""
    from ... import botmod

    project = getattr(app, "project", None)
    pack_path = None if out else installed_pack(app)
    dat_path = None if out else mod_botcal_path(app)
    installed = app.store.get_installed("iw5") if getattr(app, "store", None) else None
    has_source_tree = botmod.source_tree(REPO_ROOT) is not None
    # Prefer per-mod botcal.dat whenever it exists for this mod in standalone
    # mode, or when this mod is installed via mod_folder (since botnav.dll
    # loads mods/<slug>/botcal.dat ahead of z_svr_bots.iwd when fs_game is set).
    use_dat = bool(
        dat_path is not None and dat_path.is_file() and (
            not has_source_tree
            or (installed is not None and installed.method == "mod_folder"
                and project is not None and installed.mod_id == project.mod_id)
        )
    )
    path = Path(out) if out else (dat_path if use_dat else (pack_path if has_source_tree else (dat_path or pack_path)))
    where = "file" if out else ("botcal_dat" if use_dat else ("pack" if has_source_tree else "botcal_dat"))
    info: dict[str, Any] = {
        "path": str(path) if path else None, "where": where,
        "stamp": None, "rows": None, "state": "missing",
        "mod": None, "version": None, "mode": None, "convergence": None,
        "when": None, "openMod": None, "openVersion": None, "unsaved": 0,
        "stampUnsaved": False, "form": None, "message": "", "zoomRows": None,
        "zoomless": False, "twoShotRows": None, "twoShotless": False,
    }
    if project is not None:
        info["openMod"] = project.mod_id
        info["openVersion"] = project.base_version

    src: bytes | None = None
    dat_info: dict[str, Any] | None = None
    if out:
        src = path.read_bytes() if path and path.is_file() else None
        if src is not None:
            dat_info = read_botcal_dat_info(src)
    elif use_dat and dat_path is not None:
        try:
            src = dat_path.read_bytes()
            dat_info = read_botcal_dat_info(src)
        except OSError:
            src = None
    elif pack_path is not None and has_source_tree:
        using = botpack.looks(queue_state(), processes=lambda: [])
        if using:
            info["state"] = "busy"
            info["message"] = (
                "The test servers have the bot pack in use, so the one in the game folder "
                "may be a job's and not yours. Nothing is judged until they have finished."
                if all(h.what in ("queue", "marker") for h in using) else using[0].detail)
            return info
        try:
            src = botpack.read_pack(pack_path).table
        except botpack.PackError:
            src = None
        if dat_path is not None and dat_path.is_file() and (
            src is None or (project is not None and parse_stamp(read_stamp(src) or "").get("mod") != project.mod_id)
        ):
            try:
                dat_raw = dat_path.read_bytes()
                parsed_dat = read_botcal_dat_info(dat_raw)
                if parsed_dat is not None:
                    src = dat_raw
                    dat_info = parsed_dat
                    info["path"] = str(dat_path)
                    info["where"] = "botcal_dat"
            except OSError:
                pass
    elif pack_path is not None and pack_path.is_file():
        try:
            src = botpack.read_pack(pack_path).table
            if src is not None:
                info["path"] = str(pack_path)
                info["where"] = "pack"
        except botpack.PackError:
            src = None

    if src is None:
        info["message"] = (
            "No generated table has been built for this mod yet." if out else
            "No per-mod botcal.dat has been written yet. Install as a Mod Folder or click Calibrate & install."
            if not has_source_tree else
            "The bot pack in the game folder holds no weapon table yet."
        )
        return info

    if dat_info is not None:
        stamp = dat_info["stamp"]
        info["rows"] = dat_info["rows"]
        info["form"] = dat_info["form"]
        zoom_rows = dat_info["zoomRows"]
        two_shot_rows = dat_info["twoShotRows"]
    else:
        stamp = read_stamp(src)
        info["rows"] = count_rows(src)
        info["form"] = read_form(src)
        zoom_rows = count_zoom_rows(src)
        two_shot_rows = count_two_shot_rows(src)

    if stamp is None:
        info["state"] = "unstamped"
        info["message"] = ("The table the bots have carries no stamp, so there is no way "
                           "to tell which mod it was generated from.")
        return info

    info["stamp"] = stamp
    parts = parse_stamp(stamp)
    info["stampUnsaved"] = bool(parts.pop("unsaved"))
    info.update(parts)
    info["zoomRows"] = zoom_rows
    info["zoomless"] = bool(info["rows"]) and not info["zoomRows"]
    info["twoShotRows"] = two_shot_rows
    info["twoShotless"] = bool(info["rows"]) and not info["twoShotRows"]
    info.update(_judged(info, project, app, stamp))
    # One note: a table before zoom predates two-shot reach too, so its zoom note covers both.
    info["message"] += " " + (ZOOMLESS_NOTE if info["zoomless"] else
                              TWO_SHOTLESS_NOTE if info["twoShotless"] else ZOOM_NOTE)
    return info


def _judged(info: Mapping[str, Any], project: Any, app: Any, stamp: str) -> dict[str, Any]:
    """:func:`table_status`'s state and message for a stamped table, and its count of
    unsaved changes when it asks."""
    info = dict(info)
    if project is None or project.game != "iw5":
        info["state"] = "unknown"
        info["message"] = f"Calibrated for {stamp}. No IW5 mod is open to compare it against."
        return info

    # Session edits the stamp cannot express, counted before the version
    # comparison because they are the more specific fault: a stale *and* dirty
    # session wants to hear "save first", not "regenerate".
    try:
        info["unsaved"] = int(app.diff_against_stock(scope="session")["count"])
    except Exception:  # pragma: no cover - a project with no saved version yet
        info["unsaved"] = 0

    if info["mod"] != project.mod_id:
        info["state"] = "foreign"
        info["message"] = (
            f"The bots are calibrated for {info['mod']}, not {project.mod_id}. "
            "Every row in the table is about a different mod's weapons.")
    elif info["version"] != project.base_version:
        info["state"] = "stale"
        info["message"] = (
            f"The bots are calibrated against {info['mod']} "
            f"v{info['version']}"
            + (", with edits on top that were never saved" if info["stampUnsaved"] else "")
            + f"; this session is v{project.base_version}. "
            "Nothing in game will say so: the readout still prints a row "
            "count and looks healthy.")
    elif info["stampUnsaved"] and info["unsaved"]:
        info["state"] = "unsaved"
        info["message"] = (
            f"The bots' table was made from unsaved edits on top of v{project.base_version}, "
            f"and {info['unsaved']} unsaved change(s) are open now. A stamp cannot say "
            "whether they are the same ones. Save, then calibrate again.")
    elif info["stampUnsaved"]:
        info["state"] = "stale"
        info["message"] = (
            f"The bots' table was made from edits on top of v{project.base_version} that "
            f"were never saved, and this session is plain v{project.base_version}. "
            "Calibrate again.")
    elif info["unsaved"]:
        info["state"] = "unsaved"
        info["message"] = (
            f"{info['unsaved']} unsaved change(s) since v{project.base_version}. "
            "The table matches the saved version, so the bots have not seen "
            "them; and a version number cannot record them, so a table made now is "
            f"stamped v{project.base_version}{UNSAVED_MARK} and matches no saved "
            "version. Save first.")
    else:
        info["state"] = "ok"
        info["message"] = (
            f"{info['rows']} weapons, calibrated against "
            f"{info['mod']} v{info['version']}.")
    return info


def _after(text: str, marker: str) -> str:
    """Everything from ``marker`` on, or "" if it is not there."""
    i = text.find(marker)
    return text[i:] if i >= 0 else ""


def cutoff_field(src: Path | str) -> list[str]:
    """Which ``cal.`` field the shipped ``isInRange`` gates a shotgun on.

    A drift check, and it exists because the panel got this wrong: ``preview``
    computed the shotgun cut from ``range`` while §7.13 had already moved the
    GSC to ``reach``, which understated the Striker's gate by 19%. Nothing
    could catch that -- ``check_mod_constants`` compares *numbers* and both
    sides of this are code.

    Returns human-readable mismatches; empty means the panel agrees with the
    mod about which multiplier opens the gate.

    The gate lives in ``_bot_trigger::bot_trigger_range`` and ``isInRange``
    delegates to it, so both are read: the delegation and the spread line.
    """
    bots = Path(src) / "maps" / "mp" / "bots"
    f = bots / "_bot_trigger.gsc"
    if not f.is_file():
        return []
    body = f.read_text(encoding="utf-8", errors="replace")
    inr = bots / "_bot_internal.gsc"
    if inr.is_file():
        # Anchored at the start of a line, because GSC calls read
        # `self isInRange( ... )` and an unanchored search finds the first
        # *caller* and then scans that function's body instead.
        m = re.search(r"^isInRange\s*\(.*?^\}", inr.read_text(encoding="utf-8", errors="replace"),
                      re.S | re.M)
        if m and "bot_trigger_range(" not in m.group(0):
            return ["isInRange no longer delegates to bot_trigger_range, so the "
                    "shotgun gate this reads is not the one bots fire by"]
    m = re.search(r"^bot_trigger_range\s*\(.*?^\}", body, re.S | re.M)
    if not m:
        return ["bot_trigger_range's definition not found in _bot_trigger.gsc"]
    # Only the spread line. The akimbo/C4 line below it legitimately reads
    # `cal.range` (§7.13), so a search allowed to run past the spread return
    # fires for the right reason and then blames the wrong line -- measured on
    # the old isInRange: deleting the spread product entirely reported
    # "gates shotguns on cal.range".
    line = next((ln for ln in m.group(0).splitlines() if '"spread"' in ln), "")
    spread = re.search(
        r'==\s*"spread".*?bots_maxshotgundistance\s*\*\s*'
        r"cal\.(?P<field>\w+)\s*\*\s*cal\.(?P<field2>\w+)",
        line)
    if not spread:
        return ["bot_trigger_range's spread line no longer multiplies "
                "bots_maxshotgundistance by a squared cal field"]
    got = spread.group("field")
    if got != spread.group("field2"):
        return [f"bot_trigger_range squares two different fields: cal.{got} * "
                f"cal.{spread.group('field2')}"]
    if got != PANEL_CUTOFF_FIELD:
        return [f"bot_trigger_range gates shotguns on cal.{got}, but preview() shows "
                f"cal.{PANEL_CUTOFF_FIELD}, so the panel's shotgun cutoff is "
                "about a different multiplier than the game's"]
    return []


#: The field ``preview``'s ``shotgunCutoff`` multiplies. Mirrored as a name so
#: ``cutoff_field`` can compare it against the GSC; there is no number to
#: compare here, which is why this drift went unnoticed.
PANEL_CUTOFF_FIELD = "reach"


#: The folder in the workspace where this Lab keeps every pack it makes: a folder a
#: pack, named by the first twelve of its hash, holding the pack, its table as plain
#: text and ``record.json``. The records are what vouch for a pack by lineage
#: (``botpack.vouch``), so they are never cleaned up from here.
PACKS_DIR = "botcal"

#: Notes on runtime string costs not captured by the static literal pool count,
#: written into every calibration record for clarity.
NOT_IN_THE_POOL_FIGURE = (
    "The pool figure counts the table's string literals. It does not show: the strings "
    "the lookup makes at run time (strtok on a weapon's name, each call; _bot_recoil.gsc "
    "keeps the answer by name, so it is not every shot), the entries its arrays take in "
    "the variable table, or its function names in the name buffer, which the compile "
    "pass's canoncheck judges.")

#: What each kind of ``botpack.Held`` is, in words for the person at the button.
HELD_WORDS = {
    "game": "MW3 or one of its servers is running. Close it, then press the button again.",
    "queue": ("A run of the test servers is on, and it holds the bot pack for its whole "
              "list of jobs, which can be more than an hour. Nothing is wrong: press the "
              "button again when the run has ended."),
    "marker": ("The test servers' queue has left its recovery marker: a job has the pack "
               "swapped out, or one stopped half way. The coordinator has to clear it."),
    "dead-queue": ("A run of the test servers died and left its lock behind. The "
                   "coordinator has to look at it before anything touches the pack."),
    "moved": ("The pack in the game changed while the new one was being made. Press the "
              "button again."),
}


def _held(found: Sequence[Any], **more: Any) -> dict[str, Any]:
    """The answer for a press that changed nothing because something has the pack."""
    return {
        "ok": False, "stage": "held",
        "message": "Nothing was changed.",
        "lines": [HELD_WORDS.get(h.what, h.detail) for h in found],
        "held": [{"what": h.what, "detail": h.detail} for h in found],
        **more,
    }


def deploy(app: Any, body: Mapping[str, Any]) -> dict[str, Any]:
    """Generate the weapon calibration table and swap it into the installed bot pack.

    Never rebuilds the mod from source: only the table member inside the
    already-installed pack is replaced, after verifying no game or server
    process holds it.
    ``codlab/botpack.py`` replaces the one table member inside the installed pack,
    so the code in the game after a calibration is the code before it.

    In order, and each step is a place it can stop with nothing changed:

    1. Look for a game or server process, the queue's lock and its recovery
       marker. Any of them: stop before generating anything -- a queue run is
       measuring servers on this machine and a compile beside it is not free.
    2. Read the installed pack, once. Everything below is made from those bytes.
    3. Generate from the **open session**, not the saved version the CLI reads.
       That is the difference between "calibrate this mod" and "calibrate what I
       am looking at", and the second is what a button in the editor means. It
       also avoids ``open_mod``, which would re-head the crash journal and throw
       away an unsaved recovery. Unsaved edits go into the stamp as ``+unsaved``.
    4. Do the table and the pack fit (``botpack.link_problems``), and does the
       pack with the table in it pass the mod's own script passes
       (``botpack.compile_check``)? No: stop, with the reason.
    5. Is it a table like the one the game was last LOADED with: the same form
       (``form_mark``), no call that table did not make, and no more of the
       script pool than it asked plus ``botpack.POOL_ALLOWANCE_UNITS``? No: the
       pack with the new table is made and kept as a CANDIDATE for a load on a
       test server, and the game folder is not touched.
    6. Yes: install it under the queue's lock (``botpack.install``), keeping the
       pack that was there beside it under its own hash.

    Every pack made is kept in the workspace with a record of all of the above,
    whatever happened to it.

    **Scope, stated because §18 asks for it to be:** this calibrates the
    *per-weapon multipliers*. The fork's per-class constants still describe
    stock MW3, which §18.0's research pass established is the right answer for
    every one of them but ``bot_reload_secs`` -- and that one has not drifted
    on this mod. ``class_drift`` is returned so a mod that does trip it says
    so here rather than producing a table quietly missing a class.
    """
    import json
    import os

    # Deferred like main()'s App import, and for the same reason: tools/check.py
    # imports this module on its own and should not pay for the whole app.
    from ... import botmod
    from ...app import SessionError

    project = app.project if getattr(app, "project", None) else None
    if project is None:
        raise SessionError("open a mod before calibrating the bots")
    if project.game != "iw5":
        raise SessionError(f"{project.mod_id} is a {project.game} mod; "
                           "the bot fork is IW5 only")

    mode = body.get("mode") or project.bot.get("mode") or "relative"
    if mode not in MODES:
        mode = "relative"
    convergence = body.get("convergence") or project.bot.get("convergence") or "flat"
    if convergence not in CONVERGENCE:
        convergence = "flat"
    if hasattr(app, "set_bot_settings"):
        app.set_bot_settings(mode=mode, convergence=convergence)

    pack_path = installed_pack(app)
    if pack_path is None:
        raise SessionError("Weapon Lab does not know where Plutonium keeps MW3's files, "
                           "so there is no bot folder to calibrate.")
    fork = botmod.source_tree(REPO_ROOT)
    if fork is None:
        from ...modstore import is_safe_mod_slug

        if not is_safe_mod_slug(project.mod_id):
            raise SessionError(
                f"Mod folder name {project.mod_id!r} is not a valid Plutonium mod slug.")
        stock, _ = app.baseline("stock")
        overrides = app.bot_overrides() if hasattr(app, "bot_overrides") else {}
        excl = app.bot_exclusions() if hasattr(app, "bot_exclusions") else {}
        excl_all = excl.pop("*", [])
        try:
            unsaved = int(app.diff_against_stock(scope="session")["count"])
        except Exception:  # noqa: BLE001
            unsaved = 0
        src, _rows = build(
            project.weapons, stock, mod_name=project.mod_id,
            version=project.base_version, mode=mode, convergence=convergence,
            overrides=overrides, exclude_all=excl_all, exclude_weapon=excl,
            loadout=app_loadout_classes(app), unsaved=unsaved,
            dual_wield=getattr(app.adapter(project.game), "dual_wield", None),
        )
        warnings = list(class_drift(bare_stats(project.weapons), bare_stats(stock)))
        installed = app.store.get_installed("iw5") if getattr(app, "store", None) else None
        if installed is not None and installed.method == "core_patch":
            warnings.append(
                "Your mod is currently installed as a Rebuilt Core Patch (empty fs_game). "
                "Bot Warfare Reborn only reads per-mod botcal.dat when launched with a Mod "
                f"Folder (fs_game \"mods/{project.mod_id}\").")
        dest_dir = pack_path.parent / "mods" / project.mod_id
        try:
            dat_bytes = render_botcal_dat(src)
        except ValueError as exc:
            raise SessionError(f"Could not generate botcal.dat: {exc}") from exc
        dest = dest_dir / BOTCAL_DAT_NAME
        common_dat: dict[str, Any] = {
            "rows": count_rows(src), "stamp": read_stamp(src), "mode": mode,
            "convergence": convergence, "warnings": warnings,
            "delivery": "botcal_dat", "path": str(dest),
        }
        if dest.is_file() and dest.read_bytes() == dat_bytes:
            return {
                **common_dat, "ok": True, "stage": "same", "restart": False,
                "message": f"{dest} is already up to date. Nothing was changed.",
                "lines": [], "table": table_status(app),
            }
        write_mod_botcal_dat(dest_dir, src)
        return {
            **common_dat, "ok": True, "stage": "installed", "restart": True,
            "message": (f"{count_rows(src)} weapons calibrated and written to "
                        f"mods/{project.mod_id}/{BOTCAL_DAT_NAME}."),
            "lines": [
                f"Wrote {dest}.",
                "Bot Warfare Reborn loads this file automatically on map load whenever "
                f"MW3 runs with fs_game \"mods/{project.mod_id}\". Vanilla MW3 stays untouched.",
                "Start a new match or restart MW3 to load the updated calibration.",
            ],
            "table": table_status(app),
        }

    # -- 1. who else has the pack
    state_dir = queue_state()
    try:
        found = botpack.looks(state_dir)
    except botpack.PackError as exc:
        raise SessionError(f"{exc} Nothing was changed.") from exc
    if found:
        return _held(found, table=table_status(app))

    # -- 2. the pack, read once
    try:
        pack = botpack.read_pack(pack_path)
    except botpack.PackError as exc:
        raise SessionError(str(exc)) from exc
    if botmod.CAL_MARKER not in pack.scripts.get(botmod.CAL_MEMBER, b""):
        raise SessionError(f"The bot pack in the game folder is not {botmod.MOD_NAME}: it "
                           "has no reader for a calibration table.")

    # -- 3. generate.  Same call the CLI makes, same override and blocklist
    #       layers, so the button and `python -m ...botcal` cannot disagree.
    stock, _ = app.baseline("stock")
    overrides = app.bot_overrides() if hasattr(app, "bot_overrides") else {}
    excl = app.bot_exclusions() if hasattr(app, "bot_exclusions") else {}
    excl_all = excl.pop("*", [])
    try:
        unsaved = int(app.diff_against_stock(scope="session")["count"])
    except Exception:  # noqa: BLE001 - a project with no saved version yet
        unsaved = 0
    src, rows = build(project.weapons, stock, mod_name=project.mod_id,
                      version=project.base_version, mode=mode,
                      convergence=convergence, overrides=overrides,
                      exclude_all=excl_all, exclude_weapon=excl,
                      loadout=app_loadout_classes(app), unsaved=unsaved,
                      dual_wield=getattr(app.adapter(project.game), "dual_wield", None))
    warnings = list(class_drift(bare_stats(project.weapons), bare_stats(stock)))

    # Raw renderer/generator bytes stay authoritative for Lab semantics. The
    # installed packet determines the physical representation checked and swapped.
    try:
        prepared = botpack.prepare_calibration(pack, src, fork)
    except botpack.PackError as exc:
        raise SessionError(f"{exc} Nothing was changed.") from exc
    physical = prepared.physical
    store = Path(app.config.workspace) / PACKS_DIR
    root = botpack.vouch(pack, REPO_ROOT, botpack.read_records(store), shape=prepared.old_shape)
    shape = prepared.shape
    old_shape = prepared.old_shape
    loaded_shape = root["rootShape"] or old_shape
    common: dict[str, Any] = {
        "rows": count_rows(src), "stamp": read_stamp(src), "mode": mode,
        "convergence": convergence, "warnings": warnings,
        "pack": {"before": pack.sha256, "source": pack.identity.get("src", ""),
                 "vouched": root["vouched"], "how": root["how"], "root": root["root"],
                 "job": root["job"]},
        "pool": {"new": shape["pool"]["units"],
                 "loaded": loaded_shape["pool"]["units"] if loaded_shape else None,
                 "allowance": botpack.POOL_ALLOWANCE_UNITS},
    }
    record: dict[str, Any] = {
        "when": botpack.utc_now(), "action": "",
        "lab": {"form": form_mark(), "contract": TABLE_CONTRACT},
        "base": {"sha256": pack.sha256, "path": str(pack.path),
                 "identity": pack.identity, "shortened": pack.shortened},
        "root": root,
        "table": {"stamp": read_stamp(src), "sha256": botpack.sha256_bytes(src),
                  "rows": count_rows(src), "form": read_form(src), "unsavedEdits": unsaved,
                  "shape": shape},
        "baseTable": {"stamp": read_stamp(pack.table) if pack.table is not None else None,
                      "form": read_form(pack.table), "shape": old_shape},
        "note": NOT_IN_THE_POOL_FIGURE,
    }

    if prepared.codec is not None:
        record["table"]["operandCodec"] = prepared.codec
        record["baseTable"]["logical_sha256"] = botpack.sha256_bytes(prepared.old_logical)
        record["baseTable"]["physical_sha256"] = botpack.sha256_bytes(pack.table)

    if pack.table is not None and physical == pack.table:
        # Pressed twice inside a minute with nothing edited: the stamp's clock is the only
        # thing that tells two tables of one session apart, and it counts in minutes.
        return {**common, "ok": True, "stage": "same", "restart": False,
                "message": ("The weapon table in the bot pack in your game is already this "
                            "one. Nothing was changed."),
                "lines": [], "table": table_status(app)}

    # -- 4. do they fit, and does the pack still pass with the table in it
    misfit = botpack.link_problems(pack, physical)
    if misfit:
        return {**common, "ok": False, "stage": "fit",
                "message": ("Nothing was changed: the table this Lab writes and the bot "
                            "pack in your game do not fit each other."),
                "lines": misfit + ["The game needs a bot pack that reads this table before "
                                   "this Lab can calibrate it."],
                "table": table_status(app)}
    passed, said = botpack.compile_check(pack, physical, fork)
    if not passed:
        return {**common, "ok": False, "stage": "compile", "output": said,
                "message": ("Nothing was changed: the new table does not pass the mod's "
                            "own checks inside the pack that is in your game."),
                "lines": [], "table": table_status(app)}

    # -- 5. is it a table like the one the game was last loaded with
    reasons: list[str] = []
    theirs, ours = read_form(pack.table), form_mark()
    if theirs is None:
        reasons.append("The table in the game does not say which form it is (it was made "
                       "before tables were marked), so the two cannot be shown alike. This "
                       "happens once: when a test server has loaded the pack kept below and "
                       "it is in your game, calibrations go straight in.")
    elif theirs != ours:
        reasons.append(f"The table in the game is form {theirs}; this Lab writes form {ours}.")
    if loaded_shape is None:
        reasons.append("The pack in the game holds no weapon table to compare with.")
    else:
        new_calls = sorted(set(shape["outside"]) - set(loaded_shape["outside"]))
        if new_calls:
            reasons.append("The new table calls " + ", ".join(new_calls) + ", which the table "
                           "the game was last loaded with did not.")
        asked, before = shape["pool"]["units"], loaded_shape["pool"]["units"]
        if asked > before + botpack.POOL_ALLOWANCE_UNITS:
            reasons.append(f"Its strings ask the script pool for {asked} units. The table the "
                           f"game was last loaded with asked for {before}, and "
                           f"{botpack.POOL_ALLOWANCE_UNITS} more is the most that goes in "
                           "without a load.")
        long_new = sorted(set(shape["pool"]["long"]) - set(loaded_shape["pool"]["long"]))
        if long_new:
            reasons.append(f"It holds {len(long_new)} new string(s) of "
                           f"{botpack.POOL_LONG_LITERAL} characters or more, each a large "
                           "block of the script pool by itself.")

    # The pack, made whatever comes next: a candidate is this file, and so is an install.
    store.mkdir(parents=True, exist_ok=True)
    making = store / (botpack.IWD_NAME + ".making")
    try:
        made = botpack.swap_table(pack, physical, making, fork=fork)
    except botpack.PackError as exc:
        raise SessionError(str(exc)) from exc
    folder = store / made["sha256"][:12]
    folder.mkdir(parents=True, exist_ok=True)
    staged = folder / botpack.IWD_NAME
    os.replace(making, staged)
    (folder / Path(botpack.TABLE_MEMBER).name).write_bytes(physical)
    if prepared.codec is not None:
        (folder / "_bot_weapondata.logical.gsc").write_bytes(src)
    record["new"] = {"sha256": made["sha256"], "path": str(staged), "members": made["members"],
                     "same": made["same"], "changed": made["changed"], "added": made["added"]}
    record["reasons"] = reasons
    common["pack"].update(after=made["sha256"], members=made["members"], same=made["same"])

    def keep(action: str, **more: Any) -> None:
        record.update(action=action, **more)
        (folder / "record.json").write_text(json.dumps(record, indent=1), encoding="utf-8")

    if reasons:
        keep("candidate")
        return {**common, "ok": False, "stage": "candidate", "output": said,
                "candidate": {"path": str(staged), "sha256": made["sha256"]},
                "message": ("Not installed: this table is a new form for the bot pack in "
                            "your game."),
                "lines": reasons + [
                    "The bots in your game have never been loaded with a table like it, so "
                    "it stays out until a test server has loaded it.",
                    "The pack with this table in it has been made and kept for that load. "
                    "Nothing in the game folder was touched."],
                "table": table_status(app)}

    # -- 6. install, under the queue's lock
    jobs = botpack.frozen_jobs(pack.sha256, REPO_ROOT)
    try:
        done = botpack.install(staged, pack.path, pack.sha256, state_dir)
    except botpack.Held as held:
        keep("held", held={"what": held.what, "detail": held.detail})
        return _held([held], **common, output=said, table=table_status(app))
    except botpack.PackError as exc:
        keep("failed", error=str(exc))
        return {**common, "ok": False, "stage": "install", "output": said,
                "message": "Nothing was changed." if "Nothing was written" in str(exc)
                           else "The install did not go through.",
                "lines": [str(exc)], "table": table_status(app)}
    keep("installed", install=done, jobsFrozen=jobs)

    lines = [
        f"{made['same']} of {made['members']} files in the pack are byte for byte what was "
        f"there. Only the weapon table differs.",
        f"The pack that was there is kept beside it as {done['backup']}. "
        + ("1 kept pack is" if done["backupsBeside"] == 1 else f"{done['backupsBeside']} kept packs are")
        + " in that folder now; Weapon Lab does not delete any.",
        (f"The pack that was there passed a load on a test server ({root['job']})."
         if root["how"] == "loaded" else
         f"The pack that was there was made from {root['root'][:12]}, which passed a load on "
         f"a test server ({root['job']}), with only its table replaced."
         if root["how"] == "lineage" else
         "The pack that was there is not on the list of packs that passed a load, so nobody "
         "vouches for its code. This press changed none of that code."),
    ]
    if jobs:
        lines.append(f"{len(jobs)} test job file(s) were prepared against the pack this "
                     "replaced. They refuse until the coordinator prepares them again.")
    lines.append(f"For the coordinator: the pack in the game is now {made['sha256']}.")
    if done["leftoverLock"]:
        lines.append("A lock this Lab left behind when it last stopped mid-install was found "
                     "and removed.")
    return {
        **common, "ok": True, "stage": "installed", "output": said,
        "backup": done["backup"], "jobs": jobs,
        # The one thing that has to be said and cannot be shown: GSC is
        # compiled at map load, so the running game is still on the old table.
        "restart": True,
        "message": (f"{count_rows(src)} weapons calibrated. The weapon table inside the bot "
                    "pack in your game was replaced, and nothing else in it."),
        "lines": lines + ["Restart the game. Scripts are compiled when a map loads, so a "
                          "match that is running is still on the old table."],
        "table": table_status(app),
    }


# ------------------------------------------------------------------ preview

#: The mod's own constants, mirrored so the panel can say what a multiplier
#: actually *does* rather than just printing it.
#:
#: **This is a copy, and copies drift.** `check_mod_constants()` reads them back
#: out of the GSC and is run by the test suite for exactly that reason -- if
#: somebody retunes `bot_preferred_range` and this is not updated, the panel
#: quietly starts lying about the thing it exists to explain.
#:
#: Note this is the *only* place the generator knows anything about the mod's
#: internals, and it is deliberately confined to the readout. Nothing that
#: produces a table value reads it: the emitted numbers stay pure multipliers so
#: the mod remains free to retune its own constants.
#:
#: **Two entries are an exception to the freedom, though not to the rule.**
#: `reload_secs` and `kill_rounds` are still not read by anything that produces
#: a table value -- `profiles()` normalises against a median it computes from
#: the stock game -- but their *product* with the emitted multiplier has to come
#: out as real seconds and real rounds, because GSC compares it against a clock
#: and against `getweaponammoclip()`. So those two class tables are the stock
#: medians and the mod is not free to retune them; the rest it is.
MOD_CONSTANTS = {
    # _bot_movement::bot_preferred_range -- how close the bot wants to be.
    "preferred_range": {
        "spread": 240, "smg": 450, "pistol": 380,
        "rifle": 850, "mg": 1050, "sniper": 1900,
    },
    # _bot_internal::SetWeaponDistMulti -- how far off it engages at all.
    "dist_multi": {"rifle": 0.9, "smg": 0.7, "pistol": 0.5},
    # _bot_recoil::bot_recoil_kick -- heat per shot, before situational scaling.
    "kick": {
        "smg": 0.085, "rifle": 0.10, "mg": 0.072,
        "pistol": 0.09, "sniper": 0.55, "spread": 0.30,
    },
    # _bot.gsc init -- stored squared there; these are the linear values.
    "no_ads_distance": 200,
    # 620 is the stock shotgun median reach at the fixed 0.748s budget; see
    # reach_anchor_problems, which keeps it that.
    "max_shotgun_distance": 620,
    # _bot_recoil::bot_hold_fire -- heat at which an average bot stops firing.
    "letgo_heat": 1.15 - 50 * 0.008,
    # _bot_reflex::bot_reload_secs -- seconds to become usable again. Unlike
    # every other entry here these are not arbitrary mod constants: they are the
    # stock class medians this module normalises `reload` against, rounded to
    # 2dp, and the product has to come out as real seconds. So drift here is not
    # a lying panel, it is a wrong decision in game -- which is why
    # check_mod_constants() covers them.
    "reload_secs": {
        "spread": 1.5, "smg": 2.53, "pistol": 1.9,
        "rifle": 2.42, "mg": 8.06, "sniper": 2.87,
    },
    # _bot_reflex::bot_reload_need -- rounds for a kill. Same story.
    "kill_rounds": {
        "spread": 1.0, "smg": 3.0, "pistol": 2.5,
        "rifle": 3.0, "mg": 3.0, "sniper": 1.0,
    },
    # _bot_reflex::bot_reload_infight_frac -- the clip fraction a bot reloads at
    # while it has a threat, by how fast the gun comes back. Segmented always
    # takes the fast branch whatever its seconds say; see the comment there.
    # It lives in its own function because bot_reload_hold has to bank past
    # whatever this says, and two thresholds that must agree cannot be written
    # down twice.
    "in_fight_fast": 0.35,
    "in_fight_slow": 0.02,
    "in_fight": 0.10,
    # ... and the seconds that select between them.
    "in_fight_fast_secs": 1.5,
    "in_fight_slow_secs": 4,
    # _bot_reflex::init -- default of bots_reflex_reload_bank, the spare rounds
    # a bot feeds in beyond the minimum before breaking off. A dvar, so the
    # panel can only report the default; it is mirrored because "banks 1" and
    # "banks 2" are a visible difference in behaviour and the panel would
    # otherwise be out by exactly it.
    "reload_bank": 1,
    # _bot_weaponcal::bot_cal_segmented -- refill above which a reload is fed
    # round by round.
    "segmented_ratio": SEGMENTED_RATIO,
    # _bot_weapon::weapon_swap_offer -- seconds of reload long enough that a
    # dry bot close to its enemy draws its other gun instead (the bail).
    "cover_secs": 2.0,
    # Whether the mod walks a long reload out of the line of fire at all. It
    # went with the replacement and came back as an owned act,
    # _bot_weapon::weapon_cover_offer, at the same 2 s. check_mod_constants
    # holds the mod to this in both directions.
    "reload_cover_walk": True,
    # _bot_reflex::bot_reload_close_sq -- fraction of preferred range inside
    # which there is no time to reload, so the bot fires what it has or draws
    # something else. Shared by the banking gate and the swap.
    "reload_close_frac": 0.6,
}


def preview(stats: Mapping[str, Any], p: Profile,
            head_norm: float | None = None,
            reach_budget: float | None = None) -> dict[str, Any]:
    """What this profile will actually make a bot do, in world units and rounds.

    The panel's whole job: a `kick` of 1.515 means nothing to anyone, but "bursts
    of 5 rounds instead of 8" does.

    ``head_norm`` is the game-wide median headshot payoff the ``head`` lean was
    divided by. Passed in rather than recomputed because it needs the whole
    stock game and this runs per weapon; omitted, the readout simply does not
    show that half of the sum.

    ``reach_budget`` is the seconds ``engagement_budget`` returns, needed for
    the same reason and with the same consequence if it is missing: the reach
    row then shows what the bot believes without the measurement beside it.
    """
    cls = _class_of(stats)
    c = MOD_CONSTANTS

    want = c["preferred_range"].get(cls, 800)
    kick = c["kick"].get(cls, 0.10) * p.kick
    # bot_hold_fire trips once accumulated heat passes the let-go threshold; the
    # bot fires one more round on the tick it crosses.
    burst = math.floor(c["letgo_heat"] / kick) + 1 if kick > 0 else 0
    stock_kick = c["kick"].get(cls, 0.10)
    stock_burst = math.floor(c["letgo_heat"] / stock_kick) + 1 if stock_kick > 0 else 0

    m = DamageModel.from_stats(stats, "iw5")
    at = want * p.range
    stk = m.shots_to_kill(at)

    # §15.1's sentence. The gate is a multiplier and unreadable on its own;
    # what makes it a sentence is the measurement beside it -- how far the
    # pellets still kill, and the distance past which they do not exist.
    # `bullet_range` is only set for a spread weapon (it comes off
    # minDamageRange, byte-verified in NOTES §2), which is exactly the set
    # `reach` is emitted for, so both are None elsewhere by construction
    # rather than by a class test.
    wall = m.bullet_range if m.pellets > 1 else 0.0
    reach_u = (effective_reach(stats, reach_budget)
               if reach_budget and wall else 0.0)
    shots_u = reach_shots(stats, reach_budget) if reach_budget and wall else 0.0

    usable, full = reload_times(stats)
    # What the bot will believe, which is the class constant times the emitted
    # multiplier -- not the measured truth. They differ inside the deadband, and
    # the difference is the point of showing both: it is the panel saying "the
    # mod is already close enough about this gun".
    bot_secs = c["reload_secs"].get(cls, 2.5) * p.reload
    bot_need = c["kill_rounds"].get(cls, 3.0) * p.need
    segmented = p.refill > c["segmented_ratio"]
    # Mirrors bot_reload_infight_frac exactly, segmented override included --
    # the first cut of this omitted it and the panel then reported a KSG
    # reloading at one shell where the mod reloads at four. A panel that
    # disagrees with the mod is worse than no panel.
    if segmented or bot_secs < c["in_fight_fast_secs"]:
        in_fight = c["in_fight_fast"]
    elif bot_secs > c["in_fight_slow_secs"]:
        in_fight = c["in_fight_slow"]
    else:
        in_fight = c["in_fight"]
    clip = max(1, int(float(stats.get("clipSize", 1) or 1)))

    return {
        "class": cls,
        # The class constants themselves, so the panel can show the arithmetic
        # rather than only its result -- "240u x 1.051" explains a number that
        # "252u" only asserts. Sent rather than mirrored in the front end for
        # the same reason MOD_CONSTANTS is drift-checked: one copy.
        "classRange": want,
        "classKick": stock_kick,
        "classReloadSecs": c["reload_secs"].get(cls, 2.5),
        "classKillRounds": c["kill_rounds"].get(cls, 3.0),
        "noAdsDistance": c["no_ads_distance"],
        "letgoHeat": round(c["letgo_heat"], 4),
        "clipSize": clip,
        "preferredRange": round(want * p.range),
        "preferredRangeStock": want,
        "engageMulti": round(c["dist_multi"].get(cls, 1.0) * p.range, 3),
        "hipfireCutoff": round(c["no_ads_distance"] * p.hip),
        "hipfireCutoffStock": c["no_ads_distance"],
        # The shotgun cut. **`reach`, not `range`** -- that is what the
        # shipped `isInRange` reads (§7.13/§15.1), and this said `p.range` for
        # the whole life of the field: on `mw3-mod-1` it understated the
        # Striker's gate by 19% (490u against 605u) and the USAS-12's by 16%.
        # It rendered nowhere, so it misled nobody; the readout below is what
        # renders it, which is why the field had to be right first.
        #
        # Squared at the site and unsquared here on purpose: GSC stores
        # `bots_maxshotgundistance` squared and compares squared distances, so
        # `D * reach * reach > dist^2` is `D * reach` in world units.
        "shotgunCutoff": (round(c["max_shotgun_distance"] * p.reach)
                          if cls == "spread" else None),
        "shotgunCutoffStock": (c["max_shotgun_distance"]
                               if cls == "spread" else None),
        # The measurement the gate is made of, so the panel can say "fights at
        # 299u, still kills to 617u, and the pellets stop existing at 750u"
        # instead of printing 1.234. `shotgunCutoff` is what the bot will
        # believe *after* the 10% deadband and the clamp; `reachUnits` is the
        # truth, and the pair is the point in exactly the way it is for the
        # reload cell -- a 22u gap on the KSG is the panel saying the mod is
        # already close enough about this gun.
        "reachUnits": round(reach_u) if reach_u else None,
        "reachWall": round(wall) if wall else None,
        "reachBudget": round(reach_budget, 3) if reach_budget else None,
        "reachShots": round(shots_u, 2) if shots_u else None,
        "reachMagazine": (int(float(stats.get("clipSize", 0) or 0))
                          if reach_u else None),
        "heatPerShot": round(kick, 4),
        "burstRounds": burst,
        "burstRoundsStock": stock_burst,
        "shotsToKillAtRange": None if not math.isfinite(stk) else int(stk),
        "headLean": round(p.head, 3),
        "headPayoff": round(head_payoff(stats), 3),
        # The divisor, so the panel can show the whole sum. Without it the
        # tooltip states a payoff of 1.00 beside a displayed lean of 0.696 and
        # reads as a contradiction -- which it is not: 1.00 is a *below-median*
        # payoff, because the median weapon's headshot pays 1.44.
        "headNorm": round(head_norm, 3) if head_norm else None,
        # -- reloads (§11). Measured facts first, then what the bot does.
        "reloadUsable": round(usable, 3),
        "reloadFull": round(full, 3),
        "segmentedReload": segmented,
        "botReloadSecs": round(bot_secs, 2),
        "botReloadSecsStock": c["reload_secs"].get(cls, 2.5),
        "botKillRounds": round(bot_need, 2),
        # The clip fraction it reloads at with somebody in front of it, and the
        # same figure in rounds, which is what you can actually watch for.
        # `frac > in_fight` skips, so the round count is the largest clip that
        # still reloads -- and 0 is a real answer meaning "only when empty",
        # which is where an AA-12's eight rounds and a 10% threshold land.
        "botReloadInFight": in_fight,
        "botReloadInFightRounds": math.floor(clip * in_fight),
        "botReloadInCover": c["reload_cover_walk"] and bot_secs >= c["cover_secs"],
        # Only segmented weapons can bank part of a magazine and break off.
        # The margin is a dvar, so this is its default; see MOD_CONSTANTS.
        "botReloadBank": (min(clip, max(1, math.ceil(bot_need)) + c["reload_bank"])
                          if segmented else None),
        # Inside this the bot fires what it has, or draws its other gun,
        # instead of finishing the reload. Beyond it there is time to load.
        # None where neither gate can fire -- a box magazine that reloads
        # inside the cover threshold uses the distance for nothing, and showing
        # it there would advertise a behaviour that weapon does not have.
        "botReloadCloseRange": (round(want * p.range * c["reload_close_frac"])
                                if segmented or bot_secs >= c["cover_secs"]
                                else None),
    }


def check_mod_constants(src: Path | str) -> list[str]:
    """Read MOD_CONSTANTS back out of the GSC and report anything that drifted.

    Cheap insurance against the one coupling this module has. Returns a list of
    human-readable mismatches; empty means the mirror is honest (or no source
    tree is present on this machine).
    """
    root = Path(src)
    if not root.is_dir():
        return []
    out: list[str] = []

    def body(path: str) -> str:
        f = root / path
        return f.read_text(encoding="utf-8", errors="replace") if f.is_file() else ""

    mv = body("maps/mp/bots/_bot_movement.gsc") or body("maps/mp/bots/_bot_weaponcal.gsc")
    rc = body("maps/mp/bots/_bot_recoil.gsc")
    bt = body("maps/mp/bots/_bot.gsc")
    it = body("maps/mp/bots/_bot_internal.gsc")
    rf = body("maps/mp/bots/_bot_reflex.gsc")
    wc = body("maps/mp/bots/_bot_weaponcal.gsc")
    wp = body("maps/mp/bots/_bot_weapon.gsc")

    # The reload-cover walk, marked "// cover" where it decides: bot_reload_think
    # on master, weapon_cover_offer since the replacement. Its presence is held
    # to the mirror both ways, and its seconds to cover_secs.
    if rf or wp:
        walk = re.search(r"secs >= ([0-9.]+) *&&.*// cover", rf + "\n" + wp)
        if (walk is not None) != MOD_CONSTANTS["reload_cover_walk"]:
            out.append(f"reload cover walk: the mod {'has' if walk else 'has no'} one, "
                       f"mirrored as {MOD_CONSTANTS['reload_cover_walk']}")
        elif walk is not None and abs(float(walk.group(1)) - MOD_CONSTANTS["cover_secs"]) > 1e-9:
            out.append(f"reload cover walk seconds is {walk.group(1)}, mirrored as {MOD_CONSTANTS['cover_secs']}")

    def found(text: str, cls: str, var: str) -> float | None:
        # Numeric, not textual: the GSC writes 0.10 where Python renders 0.1,
        # and a string compare reports drift that is only formatting. var None
        # is the if-chain form (bot_weapon_reach: the class in k, the factor in f), not a switch.
        if var is None:
            m = re.search(rf'k == "{cls}" \) f = ([0-9.]+);', text)
        else:
            m = re.search(rf'case "{cls}":\s*\n\s*{var} = ([0-9.]+);', text)
        return float(m.group(1)) if m else None

    for label, text, var, wanted in (
        ("bot_preferred_range", mv, "want", MOD_CONSTANTS["preferred_range"]),
        ("bot_recoil_kick", rc, "kick", MOD_CONSTANTS["kick"]),
        ("bot_weapon_reach", it, None, MOD_CONSTANTS["dist_multi"]),
        # These two matter more than the rest: they are the stock class medians
        # `reload` and `need` are normalised against, so a drifted copy is not a
        # lying panel, it is bots reloading at the wrong moment.
        ("bot_reload_secs", rf, "secs", MOD_CONSTANTS["reload_secs"]),
        ("bot_reload_need", rf, "need", MOD_CONSTANTS["kill_rounds"]),
    ):
        if not text:
            continue
        for cls, want in wanted.items():
            got = found(text, cls, var)
            if got is None:
                out.append(f"{label}: no case for {cls!r} any more")
            elif abs(got - want) > 1e-9:
                out.append(f"{label}: {cls} is {got}, mirrored as {want}")

    if bt:
        for name, want in (("bots_noadsdistance", MOD_CONSTANTS["no_ads_distance"]),
                           ("bots_maxshotgundistance", MOD_CONSTANTS["max_shotgun_distance"])):
            m = re.search(rf"level\.{name} = ([0-9.]+);", bt)
            if m is None:
                out.append(f"{name} is no longer set in _bot::init")
            elif abs(float(m.group(1)) - want) > 1e-9:
                out.append(f"{name} is {m.group(1)}, mirrored as {want}")

    # Bare numbers rather than a class table, so each needs its own pattern.
    for label, text, pattern, want in (
        ("bot_reload_infight_frac (fast)", rf,
         r"return ([0-9.]+); *// fast", MOD_CONSTANTS["in_fight_fast"]),
        ("bot_reload_infight_frac (slow)", rf,
         r"return ([0-9.]+); *// slow", MOD_CONSTANTS["in_fight_slow"]),
        ("bot_reload_infight_frac (typical)", rf,
         r"return ([0-9.]+); *// typical", MOD_CONSTANTS["in_fight"]),
        ("weapon_swap_offer bail seconds", wp,
         r"q\.seconds >= ([0-9.]+) && q\.d2 <", MOD_CONSTANTS["cover_secs"]),
        ("bots_reflex_reload_bank default", rf,
         r'setdvar\( "bots_reflex_reload_bank", ([0-9.]+) \)',
         MOD_CONSTANTS["reload_bank"]),
        # The branch shape, not just the numbers: `segmented ||` is what makes
        # a shotgun take the fast threshold whatever its seconds say, and
        # preview() mirrors that. Losing it would put the panel back to
        # reporting a KSG reloading at one shell instead of four.
        ("bot_reload_infight_frac fast branch", rf,
         r"if \( segmented \|\| secs < ([0-9.]+) \)",
         MOD_CONSTANTS["in_fight_fast_secs"]),
        # Anchored on the return that follows it: bot_reload_think still has an
        # `else if ( secs > N )` of its own, for the out-of-combat top-up, and
        # an unanchored pattern matches that instead.
        ("bot_reload_infight_frac slow branch", rf,
         r"if \( secs > ([0-9.]+) \)\s*\{\s*return [0-9.]+; *// slow",
         MOD_CONSTANTS["in_fight_slow_secs"]),
        ("bot_cal_segmented", wc,
         r"return \( row\.refill > ([0-9.]+) \);", MOD_CONSTANTS["segmented_ratio"]),
        ("bot_reload_close_sq", rf,
         r"bot_preferred_range\( weap \) \* ([0-9.]+); *// close",
         MOD_CONSTANTS["reload_close_frac"]),
    ):
        if not text:
            continue
        m = re.search(pattern, text)
        if m is None:
            out.append(f"{label}: not found any more")
        elif abs(float(m.group(1)) - want) > 1e-9:
            out.append(f"{label} is {m.group(1)}, mirrored as {want}")
    return out


def panel(app: Any, body: Mapping[str, Any]) -> dict[str, Any]:
    """The bot-facing view of the open mod, for the Weapon Lab panel.

    One row per weapon the bots could carry: the profile multipliers plus what
    each one actually does, in world units and rounds. Weapons whose profile is
    neutral are included with all-1.0 rather than dropped -- the panel's job is
    to answer "what will the bots do with this gun", and "exactly what they do
    with the stock one" is a real answer.
    """
    project = getattr(app, "project", None)
    if project is None:
        return {"rows": [], "note": "no mod open"}
    if project.game != "iw5":
        return {"rows": [], "note": f"{project.game} has no bot fork"}

    mode = body.get("mode") or getattr(project, "bot", {}).get("mode") or "relative"
    if mode not in MODES:
        mode = "relative"

    stock, _ = app.baseline("stock")
    mod_stats = bare_stats(project.weapons)
    stock_stats = bare_stats(stock)
    # A weapon the MP statstable does not list gets no row: no bot can draw it,
    # and the MK12 SPR -- weapon files, no MP entry -- was showing as the best
    # rifle.
    loadout = app_loadout_classes(app)
    if loadout:
        mod_stats = {n: s for n, s in mod_stats.items() if in_multiplayer(n, loadout)}
        stock_stats = {n: s for n, s in stock_stats.items() if in_multiplayer(n, loadout)}
    excl = app.bot_exclusions() if hasattr(app, "bot_exclusions") else {}
    excl_groups, excl_items = _excludable(app)
    # The convergence matters here even though the columns below do not show
    # `weight`: a hand override is a multiplier on `q ** k`, and at the default
    # `flat` (k = 0) every computed weight is 1.0, so an override is the whole
    # of the weight rather than a nudge to it. The panel says which.
    convergence = body.get("convergence") or getattr(project, "bot", {}).get("convergence") or "flat"
    if convergence not in CONVERGENCE:
        convergence = "flat"
    overrides = app.bot_overrides() if hasattr(app, "bot_overrides") else {}
    profs = profiles(mod_stats, stock_stats, mode=mode, convergence=convergence,
                     overrides=overrides, loadout=loadout)

    # Quality, shown two ways and computed here rather than in preview() --
    # unlike everything preview() reports, it is not a property of one weapon
    # but of one weapon *against the others in this mod*, so it needs the whole
    # set. See §17: the question "how good is this gun compared to the other
    # current guns" was already the one `q` answers, it was simply never shown.
    kick_scale = _median_of(stock_stats, kick_severity)

    def want(name: str, s: Mapping[str, Any]) -> float:
        return desirability(s, kick_scale, quality_class(name, s, loadout))

    q_class = _quality_medians(mod_stats, kick_scale, loadout)
    game_q = [v for n, s in mod_stats.items() if is_carriable(n, s)
              for v in (want(n, s),) if v > 0]
    q_game = statistics.median(game_q) if game_q else 0.0
    head_norm = head_baseline(stock_stats)
    # Fixed, and paired with a stock median taken once, for the same reason
    # head_norm is: it needs the whole baseline game and this runs per weapon.
    # Stock and not the mod because that is what makes `620 * reach` the
    # weapon's reach in world units -- see engagement_budget.
    reach_budget = engagement_budget(stock_stats)

    only = set(body.get("weapons") or ())
    rows = []
    for name, stats in sorted(mod_stats.items()):
        if not is_carriable(name, stats) or (only and name not in only):
            continue
        p = profs.get(name, Profile())
        q = want(name, stats)
        cm = q_class.get(quality_class(name, stats, loadout), 0.0)
        rows.append({
            "weapon": name,
            "range": round(p.range, 3),
            "hip": round(p.hip, 3),
            "kick": round(p.kick, 3),
            "head": round(p.head, 3),
            # §15.1's ninth field. Shape and magnitude are different questions
            # and `range` answers only the first, which is why this exists:
            # every shotgun in the game has the same shape, so `range` said
            # nothing at the one site that gates whether a bot fires.
            "reach": round(p.reach, 3),
            # The three §11 fields. Not rendered as columns -- "reload 2.195"
            # is exactly the unreadable number the reload work exists to
            # translate -- but the panel's tooltips show the multiplier beside
            # the seconds it produced, which is the one place a reader can
            # check the translation rather than taking it.
            "reload": round(p.reload, 3),
            "refill": round(p.refill, 3),
            "need": round(p.need, 3),
            "calibrated": name in profs,
            # Seconds to kill somebody averaged over engagement distance -- the
            # interpretable form, and the thing both ratios are made of.
            "engageTtk": round(1.0 / q, 3) if q > 0 else None,
            # Against this mod's own class median, which is what pick weight
            # uses (§2.1 guarantee 3 -- convergence must stay inside a class).
            "qClass": round(q / cm, 3) if q > 0 and cm > 0 else None,
            # The class that figure is against, and the one the panel bands the
            # gun under: what the bots *draw* it as. `class` (from preview())
            # stays the WeaponDef's, because it is what they fight it as and
            # the combat tooltips quote its constants.
            "qualityClass": quality_class(name, stats, loadout),
            # Against this mod's whole roster. **Readout only.** A globally-best
            # gun must not be able to drain the lobby, so nothing consumes this.
            "qGame": round(q / q_game, 3) if q > 0 and q_game > 0 else None,
            # False where WeaponCompleteDef is missing, so the panel can say
            # "no data" instead of printing an abstention as a verdict.
            "scored": has_kill_stats(stats),
            # The §6 override layer. `weight` is what gets emitted; `manual` is
            # the hand multiplier that produced it and `manualFrom` says whether
            # it was set on this gun or inherited from its class -- which the
            # control has to distinguish, or clearing a weapon's own override
            # looks like it did nothing when a class default is standing behind
            # it.
            "weight": round(p.weight, 3),
            "manual": overrides.get(name),
            "manualFrom": ("weapon" if _own_bot_weight(app, name) is not None
                           else ("class" if name in overrides else None)),
            # §6.1. This gun's own blocklist, and the attachment tokens it is
            # allowed to have one for -- the pool comes from the game's own
            # statstable rather than from the WeaponDef, because that is what
            # getAttachmentsForGun reads and a mismatch here would offer the
            # user items the bots never draw.
            "excluded": sorted(excl.get(name, ())),
            "excludeItems": excl_items.get(table_key(name), {}),
        })
        rows[-1].update(preview(stats, p, head_norm, reach_budget))

    return {
        "rows": rows,
        "mode": mode,
        "convergence": convergence,
        "calibrated": len(profs),
        # So the control can say what a hand weight will and will not do. At
        # flat convergence there is nothing for it to nudge, which is a fact
        # about the mode rather than about the weapon.
        "classWeights": dict(getattr(app.project, "bot", {}).get("classWeights") or {}),
        "weightRange": list(WEIGHT_CLAMP),
        # §6.1's blocklists, plus the item space they may name. Both come from
        # the game's own stringtables, parsed, not from a list kept here --
        # seven of `intent_perks()`'s fragments were wrong for exactly as long
        # as that table was guessed at, and a hard-coded roster of perk tokens
        # in the UI would be the same mistake with a worse symptom: an item you
        # can tick that the game has never heard of, silently blocking nothing.
        "excludeAll": sorted(getattr(app.project, "bot", {}).get("exclude") or []),
        "excludeNever": sorted(EXCL_NEVER - {""}),
        "excludeItems": excl_groups,
        "drift": (check_mod_constants(body.get("modSrc") or _mod_src())
                  + cutoff_field(body.get("modSrc") or _mod_src())),
        # §18's trap: the generated table on disk carries a stamp, the
        # workspace carries a version, and until now nothing compared them.
        # Reported on every panel refresh because the Bots tab is where
        # somebody sits while making the edits that invalidate it.
        "table": table_status(app),
    }


def _mod_src() -> Path:
    """Where the fork's source is. Anchored at the repo, not at the cwd.

    ``check_mod_constants`` has defaulted to the relative ``"botwarfare/src"``
    since it was written, which is right for the CLI and for ``tools/check.py``
    -- both are run from the root -- and wrong for a server started anywhere
    else. Measured rather than assumed: pointed at a tree that is not there it
    returns **38 mismatches**, not none, so the symptom is a drift banner
    listing every constant in the mod as changed. Loud, and about the wrong
    thing entirely.
    """
    return REPO_ROOT / "botwarfare" / "src"


def _excludable(app: Any) -> tuple[dict[str, list[str]],
                                   dict[str, dict[str, list[str]]]]:
    """Every item a blocklist may name: the mod-wide groups, and the per-gun ones.

    Read out of ``mp/perktable.csv`` and ``mp/statstable.csv`` in the import
    cache -- the same tables the mod's own pool functions read at runtime, so
    the UI cannot offer an item the game does not have. Empty when the tables
    are not in the cache, which is a real state (an un-imported game) and not
    an error: the control then has nothing to show, which is honest.

    Proficiencies come from the mod's own ``getWeaponProfs``, which is a
    hard-coded list per weapon class rather than a table -- so it is mirrored
    in ``lobbysim.WEAPON_PROFS`` and taken from there rather than mirrored
    twice.
    """
    from . import lobbysim

    try:
        # Plutonium's statstable where it is on disk: bots draw the AK-74u and
        # the CheyTac, so their attachments are blockable like any gun's.
        tables = lobbysim.Tables.game_tables(app.adapter("iw5").cache_dir)
    except Exception:  # pragma: no cover - an un-imported game
        return {}, {}

    out: dict[str, list[str]] = {}
    for slot in ("perk1", "perk2", "perk3", "equipment"):
        items = [p for p in tables.perks.get(slot, ()) if p not in EXCL_NEVER]
        if items:
            out[slot] = sorted(set(items))
    profs = {p for row in lobbysim.WEAPON_PROFS.values() for p in row}
    if profs:
        out["proficiency"] = sorted(profs - EXCL_NEVER)
    atts = {a for row in tables.attachments.values() for a in row}
    if atts - EXCL_NEVER:
        out["attachment"] = sorted(atts - EXCL_NEVER)

    # And per gun, keyed the way the game looks a weapon up. Only the two slots
    # that are asked about a *named* weapon: a perk belongs to the class and a
    # bot with Overkill carries two guns, so a per-weapon perk blocklist has no
    # answer to "which gun's". The UI has to say that rather than show ticks
    # that would do nothing -- a third of section 7.10's fragment table was
    # dead for the life of the feature because a thing that silently does
    # nothing looks exactly like a thing that works.
    per: dict[str, dict[str, list[str]]] = {}
    for base, row in tables.attachments.items():
        items = sorted(set(row) - EXCL_NEVER)
        wtype = tables.weapon_type.get(base, "")
        profs = sorted(set(lobbysim.WEAPON_PROFS.get(wtype, ())) - EXCL_NEVER)
        if items or profs:
            per[base] = {"attachment": items, "proficiency": profs}
    return out, per


def _own_bot_weight(app: Any, name: str) -> float | None:
    """This weapon's *own* override, ignoring any class default behind it."""
    project = getattr(app, "project", None)
    w = getattr(project, "weapons", {}).get(name) if project else None
    return (w.bot.get("weight") if w is not None else None)


# -- standalone per-mod botcal.dat (BOTCAL-DATA 1) export -------------------

BOTCAL_DAT_NAME = "botcal.dat"
BOTCAL_DAT_CONTRACT = 2
_BOTCAL_NUM_RE = re.compile(r"-?[0-9][0-9.e+\-]*")


def _extract_gsc_fn_body(text: str, name: str) -> str:
    m = re.search(r"(?m)^" + re.escape(name) + r"\([^)]*\)\s*\{", text)
    if not m:
        return ""
    i, depth = m.end(), 1
    n = len(text)
    while depth and i < n:
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    if depth != 0:
        raise ValueError(f"botcal.dat: unbalanced function {name}")
    return text[m.end():i - 1]


def render_botcal_dat(logical_gsc: bytes, *, contract: int = BOTCAL_DAT_CONTRACT) -> bytes:
    """Convert a logical ``_bot_weapondata.gsc`` table into a standalone ``BOTCAL-DATA 1`` block.

    Matches ``botnav_offload_weapondata.hpp`` (``kBlockVersion=1``, ``kContract=2``) and
    ``botwarfare/tools/weaponblock.py::block`` line-for-line so Weapon Lab can emit
    per-mod ``mods/<slug>/botcal.dat`` files with zero dependency on a sibling
    ``botwarfare`` source tree.
    """
    text = logical_gsc.decode("utf-8").replace("\r\n", "\n")
    sm = re.search(r'bot_weapondata_stamp\(\)\s*\{\s*return "([^"]*)";', text)
    if sm is None:
        raise ValueError("botcal.dat: logical table has no stamp")
    stamp = sm.group(1)
    if "*/" in stamp or "\n" in stamp:
        raise ValueError("botcal.dat: invalid stamp")

    row_re = re.compile(r'\tt\[ "([^"]+)" \] = bot_cal_row\( ([^)]*) \);')
    rows = [(k, [x.strip() for x in v.split(",")])
            for k, v in row_re.findall(_extract_gsc_fn_body(text, "bot_weapondata_table"))]
    atts = [(k, [x.strip() for x in v.split(",")])
            for k, v in row_re.findall(_extract_gsc_fn_body(text, "bot_weapondata_attachments"))]
    excl = re.findall(r'bot_cal_exclude\( "([^"]+)", "([^"]+)" \);',
                      _extract_gsc_fn_body(text, "bot_weapondata_exclusions"))
    if not rows:
        raise ValueError("botcal.dat: logical table has no weapon rows")

    lines = ["BOTCAL-DATA 1", f"stamp {stamp}", f"contract {int(contract)}"]
    for k, vals in rows:
        if not 9 <= len(vals) <= 18 or any(_BOTCAL_NUM_RE.fullmatch(x) is None for x in vals):
            raise ValueError(f"botcal.dat: invalid weapon row {k}")
        lines.append(f"row {k} {' '.join(vals)}")
    for k, vals in atts:
        if not 9 <= len(vals) <= 18 or any(_BOTCAL_NUM_RE.fullmatch(x) is None for x in vals):
            raise ValueError(f"botcal.dat: invalid attachment row {k}")
        lines.append(f"att {k} {' '.join(vals)}")
    for scope, item in excl:
        lines.append(f"excl {scope} {item}")

    for kind, mask_fn, prefix, row_fn, caller in (
        ("kick", "bot_weapondata_kickmask", "bot_weapondata_kick", "bot_weapondata_kickrow", "bot_weapondata_table"),
        ("time", "bot_weapondata_timemask", "bot_weapondata_time", "bot_weapondata_timerow", "bot_weapondata_times"),
    ):
        bits = re.findall(r'case "([^"]+)":\s*m = m \| (\d+);', _extract_gsc_fn_body(text, mask_fn))
        for tok, bit in bits:
            lines.append(f"{kind}bit {tok} {int(bit)}")
        for n in re.findall(r"t = " + re.escape(prefix) + r"(\d+)\( tokens\[ 1 \], m \);",
                            _extract_gsc_fn_body(text, caller)):
            fn_body = _extract_gsc_fn_body(text, f"{prefix}{n}")
            for gm in re.finditer(r'\tif \( name == "([^"]+)" \)\n\t\{\n(.*?)\n\t\tt\[ 0 \] = 0;', fn_body, re.S):
                gun = gm.group(1)
                ifs = re.findall(
                    r"if \( \( m & (\d+) \) == (\d+) \)\s*\{\s*return " + re.escape(row_fn) + r"\( ([^)]*) \);",
                    gm.group(2),
                )
                for mask, want, nums_raw in ifs:
                    nums = [x.strip() for x in nums_raw.split(",")]
                    if any(_BOTCAL_NUM_RE.fullmatch(x) is None for x in nums):
                        raise ValueError(f"botcal.dat: invalid {kind} literal for {gun}")
                    lines.append(f"{kind} {gun} {int(mask)} {int(want)} {' '.join(nums)}")

    lines.append("BOTCAL-DATA END")
    out = ("/*\n" + "\n".join(lines) + "\n*/\n").encode("utf-8")
    if out.count(b"*/") != 1:
        raise ValueError("botcal.dat: unexpected comment terminator in block")
    return out


def build_botcal_dat_for_mod(
    weapons: Mapping[str, Any],
    stock: Mapping[str, Any],
    *,
    mod_name: str,
    version: int,
    bot: Mapping[str, Any] | None = None,
    loadout: Mapping[str, str] | None = None,
    dual_wield: Any = None,
    unsaved: int = 0,
    contract: int = BOTCAL_DAT_CONTRACT,
) -> bytes:
    """Build a standalone ``BOTCAL-DATA 1`` payload directly from a saved mod version."""
    bot_cfg = dict(bot or {})
    mode = str(bot_cfg.get("mode") or "relative")
    if mode not in MODES:
        mode = "relative"
    convergence = str(bot_cfg.get("convergence") or "flat")
    if convergence not in CONVERGENCE:
        convergence = "flat"
    by_class = bot_cfg.get("classWeights") or {}
    loadout_map = dict(loadout or {})
    overrides: dict[str, float] = {}
    excl_weapon: dict[str, list[str]] = {}
    for name, w in weapons.items():
        wbot = getattr(w, "bot", None) or {}
        own = wbot.get("weight")
        if own is not None:
            overrides[name] = float(own)
        elif by_class:
            master = getattr(w, "master", w)
            cls = quality_class(name, master, loadout_map)
            if cls in by_class:
                overrides[name] = float(by_class[cls])
        items = [i for i in (wbot.get("exclude") or []) if i]
        if items:
            excl_weapon[name] = sorted(items)
    excl_all = sorted(i for i in (bot_cfg.get("exclude") or []) if i)
    src, _ = build(
        weapons, stock, mod_name=mod_name, version=version, mode=mode,
        convergence=convergence, overrides=overrides, exclude_all=excl_all,
        exclude_weapon=excl_weapon, loadout=loadout_map, unsaved=unsaved,
        dual_wield=dual_wield,
    )
    return render_botcal_dat(src, contract=contract)


def write_mod_botcal_dat(mod_dir: Path | str, logical_gsc: bytes,
                         *, contract: int = BOTCAL_DAT_CONTRACT) -> Path:
    """Write ``mods/<slug>/botcal.dat`` atomically for Bot Warfare Reborn's native loader."""
    from ...modstore import atomic_write_bytes

    dest_dir = Path(mod_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    data = render_botcal_dat(logical_gsc, contract=contract)
    dest = dest_dir / BOTCAL_DAT_NAME
    atomic_write_bytes(dest, data)
    return dest


# The entry point lives at the very bottom on purpose: it used to sit just
# below main(), which is a third of the way up the file, so running this module
# as a script executed main() before the rest of the module existed -- and the
# first global it reached past that point (MOD_CONSTANTS, via section 15.1's
# engagement_budget) raised NameError. Keep it last.
if __name__ == "__main__":
    raise SystemExit(main())

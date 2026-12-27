"""The analysis endpoints: take a list of weapon/attachment targets, return
chart-ready series.

Everything here composes the variant first, so a chart of "FAMAS + silencer"
is drawn from exactly the stats that would be written into the game -- master
plus deltas plus any pinned override -- rather than from the master alone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Mapping

from .damage import DamageModel, curves
from .recoil import RecoilModel
from .recoil import analyse as analyse_recoil
from .recoil import one_burst
from .spread import SpreadModel
from .spread import analyse as analyse_spread

if TYPE_CHECKING:  # pragma: no cover
    from ..app import App

RECOIL_NOTE = (
    "View kick rotates the camera (moving your aim); gun kick pitches and yaws "
    "the weapon model on a 5 ms spring-damper (visual recoil); combined sums both."
)
SPREAD_NOTE = (
    "Fire-add and decay act on the engine's normalised 0–1 spread scale, not on "
    "degrees; the cone shown is the resulting half-angle."
)
DAMAGE_NOTE = (
    "Full damage to max range, minimum damage from min range, linear in between. "
    "1 game unit = 1 inch."
)


def _targets(app: "App", body: Mapping[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Resolve ``[{weapon, attachments, label}]`` into composed stat tables.

    A target carrying ``baseline: "stock"`` is composed from the stock game
    instead of the session -- the same baseline the Changes view compares
    against -- with the same attachments and proficiencies, so a chart can draw
    a gun beside what it was before the mod touched it. A weapon the mod added
    has no stock self and is skipped.
    """
    out: list[tuple[str, dict[str, Any]]] = []
    project = app.project
    if project is None:
        return out
    stock = None
    for t in body.get("targets", []):
        name = t.get("weapon")
        if not name or name not in project.weapons:
            continue
        if t.get("baseline") == "stock":
            if stock is None:
                stock = app.baseline("stock")
            w = stock[0].get(name)
            if w is None:
                continue
            profs = stock[1]
        else:
            w = project.weapons[name]
            profs = project.proficiencies
        atts = [a for a in t.get("attachments", []) if a in w.attachments]
        dual = bool(t.get("dualWield")) and not t.get("oneHandOnly")
        # In Modern Warfare 3 a gun is only ever held two at a time through its
        # Akimbo attachment, and that attachment brings its own hip spread, so
        # "both hands" without it drew a cone the game never fires into. Black
        # Ops pairs are separate assets and have no such token.
        if dual and "akimbo" in w.deltas and "akimbo" in w.attachments and "akimbo" not in atts:
            atts.append("akimbo")
        extra = {tok: d for tok in t.get("proficiencies", [])
                 if (d := profs.get(tok)) is not None and d.changes}
        composed = w.compose(atts, extra=extra)
        stats = composed.stats
        # Held two at a time, Modern Warfare 3 stops reading the timers that
        # composition produced: each hand cycles on fireTimeAkimbo, and a bolt
        # action on its one-handed rechamber. The adapter restates them, so
        # what follows is one hand's cadence.
        restate = getattr(app.adapter(project.game), "dual_wield", None)
        hands = restate(w, atts, stats) if restate is not None else None
        # An akimbo pair has a timer per hand, so with both triggers held the
        # player puts out a round twice as often as one hand does. Off by
        # default because it is a way of *using* the gun, not a property of it.
        # The rechamber is halved with the fire time where the per-hand cycle
        # is known to include it; Black Ops pairs keep the old fire-time-only
        # rule, which nothing has traced.
        if dual:
            stats = dict(stats)
            for f in ("fireTime", "rechamberTime") if hands else ("fireTime",):
                v = stats.get(f)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
                    stats[f] = v / 2.0
        label = t.get("label") or composed.name
        out.append((label, stats))
    return out


def _one_burst(stats: Mapping[str, Any], *, shots: int, ads: bool,
               seed: int | None, stance: str, channel: str = "view") -> dict[str, Any]:
    """One trigger pull as it lands: the kick, spread draw, and continuous trace."""
    try:
        pellets = int(float(stats.get("shotCount", 1) or 1))
    except (TypeError, ValueError):
        pellets = 1
    return one_burst(RecoilModel.from_stats(stats), shots=shots, ads=ads,
                     seed=seed, spread=SpreadModel.from_stats(stats),
                     stance=stance, pellets=pellets, channel=channel)


def _shots_for(stats: Mapping[str, Any], body: Mapping[str, Any]) -> int:
    """How many rounds to simulate for one weapon.

    When ``useMagSize`` is enabled (the UI default), each weapon fires its own
    composed ``clipSize`` (clamped to 1..120 so LMG belts stay fast), falling
    back to ``body["shots"]`` when a weapon has no clip size.
    """
    fallback = max(1, min(120, int(body.get("shots", 30) or 30)))
    if body.get("useMagSize"):
        try:
            clip = int(round(float(stats.get("clipSize") or 0)))
        except (TypeError, ValueError):
            clip = 0
        if clip > 0:
            return max(1, min(120, clip))
    return fallback


def recoil(app: "App", body: Mapping[str, Any]) -> dict[str, Any]:
    samples = int(body.get("samples", 300))
    ads = body.get("mode") == "ads"
    channel = str(body.get("channel") or "view").strip().lower()
    if channel not in ("view", "gun", "combined"):
        channel = "view"
    # The single burst is seeded by the caller so that re-rolling it is the
    # client's decision: without that, every unrelated redraw would silently
    # deal a new pattern and nothing on the page would hold still.
    burst_seed = body.get("burstSeed")
    stance = body.get("stance") or "stand"
    series = []
    for i, (label, stats) in enumerate(_targets(app, body)):
        shots = _shots_for(stats, body)
        model = RecoilModel.from_stats(stats)
        a = analyse_recoil(model, shots=shots, ads=ads, samples=samples,
                           seed=1 + i * 977, channel=channel)
        # Each weapon gets its own offset from the shared seed, or they would
        # all pull the identical "random" burst and look correlated.
        a["burst"] = _one_burst(
            stats, shots=shots, ads=ads, stance=stance, channel=channel,
            seed=None if burst_seed is None else int(burst_seed) + i * 7919)
        series.append({"label": label, **a})
    return {"series": series, "note": RECOIL_NOTE, "units": "degrees",
            "mode": "ads" if ads else "hip", "channel": channel}


def burst(app: "App", body: Mapping[str, Any]) -> dict[str, Any]:
    """Just the single burst -- no averaging, no cloud, no envelope.

    Separate from :func:`recoil` because the animation deals a fresh pattern
    every time it loops, and re-running three hundred sample trigger-pulls to
    produce one of them would be absurd. This is a few thousand floating point
    operations; the round trip costs more than the simulation.
    """
    ads = body.get("mode") == "ads"
    channel = str(body.get("channel") or "view").strip().lower()
    if channel not in ("view", "gun", "combined"):
        channel = "view"
    seed = body.get("burstSeed")
    stance = body.get("stance") or "stand"
    series = []
    for i, (label, stats) in enumerate(_targets(app, body)):
        shots = _shots_for(stats, body)
        series.append({"label": label, "burst": _one_burst(
            stats, shots=shots, ads=ads, stance=stance, channel=channel,
            seed=None if seed is None else int(seed) + i * 7919)})
    return {"series": series, "mode": "ads" if ads else "hip", "channel": channel}


def spread(app: "App", body: Mapping[str, Any]) -> dict[str, Any]:
    base_duration = float(body.get("duration", 2.0))
    use_mag = bool(body.get("useMagSize"))
    kwargs = dict(
        stance=body.get("stance", "stand"),
        moving=bool(body.get("moving", False)),
        duration=base_duration,
        fov=float(body.get("fov", 65)),
        screen_height=int(body.get("screenHeight", 1080)),
        distance_m=float(body.get("distance", 10)),
    )
    series = []
    for label, stats in _targets(app, body):
        sm = SpreadModel.from_stats(stats)
        per_kwargs = kwargs
        if use_mag:
            try:
                clip = int(round(float(stats.get("clipSize") or 0)))
            except (TypeError, ValueError):
                clip = 0
            if clip > 0:
                mag_s = sum(sm.gap_after(j) for j in range(max(0, min(120, clip) - 1))) + 0.001
                per_kwargs = dict(kwargs, duration=max(0.05, min(6.0, mag_s)))
        series.append({"label": label, **analyse_spread(sm, **per_kwargs)})

    # A player-sized reference box at the quoted distance, so the crosshair
    # picture is judged against something real rather than in the abstract.
    from . import units as u

    dist = u.metres_to_units(kwargs["distance_m"])
    import math

    def px(size_units: float) -> float:
        ang = math.degrees(math.atan2(size_units / 2.0, dist)) * 2.0
        tan_half = math.tan(math.radians(kwargs["fov"] / 2.0)) * 0.75
        return (240.0 * math.tan(math.radians(ang / 2)) / tan_half) * 2 \
            * (kwargs["screen_height"] / 480.0)

    # Full size: px() is the whole height on screen, and the chart draws the
    # box that tall. It used to be halved here as well, which drew the player
    # at half size beside rings drawn at their true radius (a ring whose
    # half-angle spans half a standing player reached halfway up the box),
    # so every cone looked twice the size it is.
    return {
        "series": series,
        "note": SPREAD_NOTE,
        "reference": {
            "width": round(px(u.PLAYER_WIDTH_UNITS), 2),
            "height": round(px(u.PLAYER_HEIGHT_UNITS), 2),
            # The same player as angles from the aim, for charts drawn in
            # degrees (Acid's rail): half his height and half his width.
            "halfHeightDeg": round(math.degrees(math.atan2(u.PLAYER_HEIGHT_UNITS / 2.0, dist)), 4),
            "halfWidthDeg": round(math.degrees(math.atan2(u.PLAYER_WIDTH_UNITS / 2.0, dist)), 4),
            "distance": kwargs["distance_m"],
            "label": f"player at {kwargs['distance_m']:g} m",
        },
    }


def damage(app: "App", body: Mapping[str, Any]) -> dict[str, Any]:
    from .damage import DEFAULT_BULLET_RANGE

    display_units = body.get("units", "m")
    max_range = float(body.get("maxRange", 60))
    region = body.get("region", "torso")
    health = float(body.get("health", 100))
    all_pellets = bool(body.get("allPellets", False))
    game = app.project.game if app.project else ""
    trace = DEFAULT_BULLET_RANGE.get(game, 0.0)

    # A stock ghost is drawn for comparison; its breakpoints are not this
    # mod's and would crowd the marks the chart has room for.
    ghosts = {t.get("label") for t in body.get("targets", []) if t.get("baseline")}
    series, marks, shotgun = [], [], False
    for label, stats in _targets(app, body):
        m = DamageModel.from_stats(stats, game)
        # Spread weapons carry their own trace limit (minDamageRange); every
        # other weapon uses the game-wide one.
        if not m.is_spread:
            m.bullet_range = trace
        shotgun = shotgun or m.pellets > 1
        c = curves(m, max_range_display=max_range, display_units=display_units,
                   region=region, health=health, all_pellets=all_pellets)
        series.append({"label": label, **c})
        if label not in ghosts:
            marks += c["marks"]

    note = DAMAGE_NOTE
    if shotgun:
        extra = (" In this game one pellet of every pull lands on a target inside "
                 "the cone rather than being drawn." if game == "iw5" else "")
        note += (" Pellet guns stop dead at their min damage range, because the "
                 "engine traces pellets no further. Before that they show expected "
                 "damage: pellets crowd the middle of the cone, but past a few "
                 "metres most still miss." + extra
                 if not all_pellets else
                 " Showing the best case where every pellet connects. Real "
                 "damage falls off much faster.")
    return {"series": series, "note": note, "marks": marks[:8],
            "units": display_units, "hasShotgun": shotgun}


def summary_table(app: "App", body: Mapping[str, Any]) -> dict[str, Any]:
    """One row per target: the headline numbers, for side-by-side comparison."""
    rows = []
    game = app.project.game if app.project else ""
    for label, stats in _targets(app, body):
        d = DamageModel.from_stats(stats, game)
        s = SpreadModel.from_stats(stats)
        r = RecoilModel.from_stats(stats)
        rec = analyse_recoil(r, shots=int(body.get("shots", 30)), samples=80)
        from . import units as u

        rows.append({
            "label": label,
            "damage": d.damage,
            "minDamage": d.min_damage,
            "maxRangeM": round(u.units_to_metres(d.max_range), 1),
            "minRangeM": round(u.units_to_metres(d.min_range), 1),
            "rpm": round(u.rpm(d.cycle_time), 1),   # not fire_time; see DamageModel
            "stkClose": d.shots_to_kill(0),
            "ttkCloseMs": round(d.time_to_kill(0) * 1000, 1),
            "hipSpreadMin": s.degrees(s.rest_scale(), "stand"),
            "hipSpreadMax": s.bounds("stand")[1],
            "shotsToMaxSpread": s.shots_to_max(),
            "climbDeg": rec["summary"]["totalClimbDeg"],
            "horizDeg": rec["summary"]["horizontalRangeDeg"],
        })
    return {"rows": rows}

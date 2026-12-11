"""Modern Warfare 3 weapon proficiencies — Kick, Focus, Range, Impact and the rest.

**Note on misleading internal names:** The game's Kick is the perk-table row ``specialty_marksman``
(``cardtitle_kick`` names its title, ``ch_kickstop`` its challenge) and takes 10 in
100 off the gun's recoil. Focus, ``specialty_sharp_focus``, halves the flinch a
player takes from being hit and does nothing to a gun. The list here called the
first "Marksman, identify enemy names further away", charted the second as half
the gun's kick, and carried a token of its own, ``specialty_lesskick``, as
"Kick". ``read_saved`` is how a mod saved under that list is read today.

Proficiencies are not weapon assets. They are perks: the game lists them in the
stringtable ``mp/perktable.csv`` (the rows whose slot column reads
``proficiency``), and their effects are applied at runtime.

They reach the game three different ways, and the tool keeps them apart because
only two of the three can be written back:

``dvar``
    The engine reads a ``perk_*`` dvar. Exported as a ``.cfg`` you exec.

``gsc``
    Plutonium runs its multiplayer scripts from *source*, and loose files under
    ``storage/iw5/`` override them. So a proficiency implemented in
    ``maps/mp/perks/_perkfunctions.gsc`` -- Kick is ``setrecoilscale( 10 )``,
    Speed a scalar of 1.1 -- can be retuned by shipping a script.
    Exported as a generated ``.gsc``.

``engine``
    Applied in compiled engine code with no dvar and no script hook we could
    find. Editable here for the charts; not writable.

Every constant below is sourced. The dvar defaults are read out of the local
``iw5mp.exe``; the script constants come from Plutonium's own GSC sources.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ...model import Delta, Op

#: Slot value in perktable.csv that marks a row as a weapon proficiency.
PROFICIENCY_SLOT = "proficiency"


@dataclass(slots=True)
class Effect:
    """One field a proficiency multiplies (or sets) for charting purposes."""

    field: str
    op: str = "mul"
    value: float | bool = 1.0


@dataclass(slots=True)
class ProficiencySpec:
    """A proficiency, its stock effect, and exactly how it reaches the game."""

    token: str                      # perktable reference, e.g. specialty_sharp_focus
    label: str                      # in-game name, e.g. "Focus"
    help: str = ""
    #: "dvar" | "gsc" | "engine"
    mechanism: str = "engine"
    #: Where the stock number came from, quoted so the UI can show its working.
    source: str = ""
    #: dvar mechanism: the dvar, its stock value, and whether it is a percentage.
    dvar: str = ""
    dvar_default: float | None = None
    dvar_is_percent: bool = False
    #: gsc mechanism: the GSC setter and its stock argument.
    gsc_setter: str = ""
    gsc_default: float | None = None
    #: The single field the tuned value maps onto, for round-tripping the edit.
    primary_field: str = ""
    effects: list[Effect] = field(default_factory=list)

    @property
    def exportable(self) -> bool:
        return self.mechanism in ("dvar", "gsc")

    def as_delta(self) -> Delta:
        d = Delta(self.token, note=self.label)
        for e in self.effects:
            d.set_change(e.field, Op(e.op), e.value)
        return d

    def as_json(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "label": self.label,
            "help": self.help,
            "mechanism": self.mechanism,
            "source": self.source,
            "dvar": self.dvar,
            "dvarDefault": self.dvar_default,
            "gscSetter": self.gsc_setter,
            "gscDefault": self.gsc_default,
            "primaryField": self.primary_field,
            "exportable": self.exportable,
            "group": "proficiency",
        }


_VIEW_KICK = [
    "hipViewKickPitchMin", "hipViewKickPitchMax", "hipViewKickYawMin", "hipViewKickYawMax",
    "adsViewKickPitchMin", "adsViewKickPitchMax", "adsViewKickYawMin", "adsViewKickYawMax",
]
_SWAY = ["adsIdleAmount", "adsSwayMaxAngle", "adsSwayHorizScale", "adsSwayVertScale"]
_RANGES = ["maxDamageRange", "minDamageRange"]


def default_specs(dvars: Mapping[str, float] | None = None) -> dict[str, ProficiencySpec]:
    """The stock proficiency table, keyed by perktable reference."""
    dv = dict(dvars or {})

    def d(name: str, fallback: float) -> float:
        v = dv.get(name)
        return float(v) if v is not None else fallback

    pen = d("perk_bulletPenetrationMultiplier", 2.0)
    breath = d("perk_extraBreath", 5.0)
    # perk_bulletDamage is read as an int percentage and divided by 100.
    dmg_pct = 40.0

    specs = [
        ProficiencySpec(
            token="specialty_bulletpenetration", label="Impact",
            help="Bullets keep more of their damage through walls and cover.",
            mechanism="dvar", dvar="perk_bulletPenetrationMultiplier", dvar_default=pen,
            source="perk_bulletPenetrationMultiplier, read from iw5mp.exe",
            primary_field="penetrateMultiplier",
            effects=[Effect("penetrateMultiplier", "mul", pen)],
        ),
        ProficiencySpec(
            token="specialty_holdbreathwhileads", label="Breath",
            help=f"Hold your breath about {breath:g}s longer while scoped.",
            mechanism="dvar", dvar="perk_extraBreath", dvar_default=breath,
            source="perk_extraBreath, read from iw5mp.exe",
        ),
        ProficiencySpec(
            token="specialty_moredamage", label="Damage",
            help=f"Adds {dmg_pct:g}% to the weapon's bullet damage.",
            mechanism="dvar", dvar="perk_bulletDamage", dvar_default=dmg_pct,
            dvar_is_percent=True,
            source="_perks.gsc: level.bulletdamagemod = getIntProperty("
                   "'perk_bulletDamage', 40) / 100",
            primary_field="damage",
            effects=[Effect("damage", "mul", 1.0 + dmg_pct / 100.0),
                     Effect("minDamage", "mul", 1.0 + dmg_pct / 100.0)],
        ),
        ProficiencySpec(
            token="specialty_sharp_focus", label="Focus",
            help="Flinch less when you are hit: the game halves the view kick a hit "
                 "gives you. It does not change the gun's recoil, so there is nothing "
                 "to chart here, and the Lab does not tune it.",
            mechanism="engine",
            source="_perkfunctions.gsc: setsharpfocus() { self setviewkickscale( 0.5 ); } "
                   "-- and that builtin scales the kick a player takes from being hit, "
                   "nothing of a gun's (verified in iw5mp.exe: '`setviewkickscale` "
                   "scales the flinch from being HIT, one float a player, and nothing of "
                   "the gun's kick')",
        ),
        ProficiencySpec(
            token="specialty_marksman", label="Kick",
            help="Reduces the gun's recoil: the game takes 10 in 100 off every shot's "
                 "kick. Crouching or lying down with a light machine gun or a sniper "
                 "rifle takes off more (10 and 40, 30 and 60), and the larger of the "
                 "two counts, not the sum.",
            # The number here is what is left of the kick, 0.9, so that it reads the way
            # every other multiplier on this page does. The game's own function is
            # handed what is TAKEN OFF, in percent; the export does that sum.
            mechanism="gsc", gsc_setter="setrecoilscale", gsc_default=0.9,
            source="_perkfunctions.gsc: setmarksman() { setrecoilscale( 10 ); }; "
                   "_utility.gsc setrecoilscale hands the engine 100 minus it, and "
                   "BG_WeaponFireRecoil multiplies the shot's view kick by that in 100",
            primary_field="hipViewKickPitchMax",
            effects=[Effect(f, "mul", 0.9) for f in _VIEW_KICK],
        ),
        ProficiencySpec(
            token="specialty_lightweight", label="Speed",
            help="Move 10% faster with the weapon out.",
            mechanism="gsc", gsc_setter="movespeedscaler", gsc_default=1.1,
            source="_utility.gsc: lightweightscalar() { return 1.1; }",
            primary_field="moveSpeedScale",
            effects=[Effect("moveSpeedScale", "mul", 1.1),
                     Effect("adsMoveSpeedScale", "mul", 1.1)],
        ),
        ProficiencySpec(
            token="specialty_reducedsway", label="Stability",
            help="Reduces sight sway while aiming. Applied in engine code; no dvar "
                 "and no script hook, so edits here are chart-only.",
            mechanism="engine",
            effects=[Effect(f, "mul", 1.0) for f in _SWAY],
        ),
        ProficiencySpec(
            token="specialty_longerrange", label="Range",
            help="Extends the distance over which the weapon deals full damage. "
                 "Applied in engine code; edits here are chart-only.",
            mechanism="engine",
            effects=[Effect(f, "mul", 1.0) for f in _RANGES],
        ),
        ProficiencySpec(
            token="specialty_fastermelee", label="Melee",
            help="Recover from a melee swing faster. Applied in engine code; "
                 "edits here are chart-only.",
            mechanism="engine",
        ),
        ProficiencySpec(
            token="specialty_bling", label="Attachments",
            help="Lets the weapon carry a second attachment. Loadout structure "
                 "rather than a number, so there is nothing to tune here.",
            mechanism="engine",
        ),
    ]
    return {s.token: s for s in specs}


def read_perktable(path: Path) -> list[tuple[str, str]]:
    """``[(reference, nameKey)]`` for every proficiency row in perktable.csv."""
    out: list[tuple[str, str]] = []
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            rows = list(csv.reader(fh))
    except OSError:
        return out
    for r in rows:
        if len(r) > 5 and r[5].strip() == PROFICIENCY_SLOT and r[1].strip():
            out.append((r[1].strip(), r[2].strip()))
    return out


def build(perktable: Path | None = None,
          dvars: Mapping[str, float] | None = None) -> list[ProficiencySpec]:
    """The proficiency list, cross-checked against the game's own perk table."""
    known = default_specs(dvars)
    if perktable is None or not perktable.exists():
        return list(known.values())

    out: list[ProficiencySpec] = []
    seen: set[str] = set()
    for ref, name_key in read_perktable(perktable):
        seen.add(ref)
        spec = known.get(ref)
        if spec is None:
            spec = ProficiencySpec(
                token=ref, label=_label_from_key(name_key) or ref,
                help="Listed by the game's perk table; no effect is modelled yet.",
                mechanism="engine")
        out.append(spec)
    # Anything known here that this game's table does not list is kept.
    out += [s for ref, s in known.items() if ref not in seen]
    return out


def _label_from_key(key: str) -> str:
    return key[len("PERKS_"):].replace("_", " ").title() if key.startswith("PERKS_") else ""


def stock_deltas(specs: Iterable[ProficiencySpec]) -> dict[str, Delta]:
    return {s.token: s.as_delta() for s in specs}


def tuned_value(spec: ProficiencySpec, delta: Delta | None) -> float | None:
    """The single number a proficiency's edit boils down to.

    Each exportable proficiency ultimately sets one scalar -- a dvar or one GSC
    setter argument -- so an edit spread across several charted fields has to
    collapse back to one value. The multiplier on ``primary_field`` is that
    value, falling back to the first multiplier present.
    """
    if delta is None or not delta.changes:
        return None
    change = delta.changes.get(spec.primary_field)
    if change is None or change.op is not Op.MUL:
        # Among the fields this proficiency is charted on, when it is charted on any:
        # ignore multipliers left on unrelated fields by legacy saved mods.
        own = [e.field for e in spec.effects]
        pool = ([delta.changes[f] for f in own if f in delta.changes] if own
                else list(delta.changes.values()))
        change = next((c for c in pool if c.op is Op.MUL), None)
    if change is None or not isinstance(change.value, (int, float)):
        return None
    return float(change.value)


def exportable_dvars(specs: Sequence[ProficiencySpec],
                     deltas: Mapping[str, Delta]) -> dict[str, float]:
    """``{dvar: value}`` for the dvar-backed proficiencies."""
    out: dict[str, float] = {}
    for s in specs:
        if s.mechanism != "dvar" or not s.dvar:
            continue
        value = s.dvar_default
        tuned = tuned_value(s, deltas.get(s.token))
        if tuned is not None:
            # A percentage dvar stores "40" for a x1.4 multiplier.
            value = round((tuned - 1.0) * 100.0, 4) if s.dvar_is_percent else tuned
        if value is not None:
            out[s.dvar] = value
    return out


def exportable_gsc(specs: Sequence[ProficiencySpec],
                   deltas: Mapping[str, Delta]) -> dict[str, tuple[str, float]]:
    """``{token: (setter, value)}`` for the script-backed proficiencies."""
    out: dict[str, tuple[str, float]] = {}
    for s in specs:
        if s.mechanism != "gsc" or not s.gsc_setter:
            continue
        value = tuned_value(s, deltas.get(s.token))
        if value is None:
            value = s.gsc_default
        if value is not None:
            out[s.token] = (s.gsc_setter, float(value))
    return out


# ------------------------------------------------------- a mod saved under the old list

#: Which list of proficiencies a saved version was written under. 1 is the legacy
#: list before Kick/Focus mapping was corrected; a version file that does not
#: say is 1. ``codlab/modstore.py`` writes the number into each version and hands a
#: lower one to :func:`read_saved`. Raise it only together with a new branch there.
LIST_VERSION = 2

#: The block the old list gave each of the three tokens it had wrong, as stock: field
#: and multiplier. A saved block equal to one of these was never an edit.
_OLD_STOCK = {
    "specialty_marksman": {"enemyCrosshairRange": 1.0},
    "specialty_sharp_focus": {f: 0.5 for f in _VIEW_KICK},
    "specialty_lesskick": {f: 1.0 for f in _VIEW_KICK},
}


def _multipliers(delta: Delta) -> dict[str, float] | None:
    """``{field: multiplier}`` of a block, or None when it holds anything else."""
    out: dict[str, float] = {}
    for name, change in delta.changes.items():
        if change.op is not Op.MUL or not isinstance(change.value, (int, float)):
            return None
        out[name] = float(change.value)
    return out


def read_saved(deltas: Mapping[str, Delta], saved_under: int = 1
               ) -> tuple[dict[str, Delta], list[str]]:
    """A saved version's proficiency blocks as today's list means them.

    Returns the blocks and what a person should be told, one sentence each. A
    version written under today's list comes back untouched, and so does every
    token the old list had right.

    For the three it had wrong: a block equal to the OLD stock block was never an
    edit, and today's stock block takes its place without a word (the Lab's own
    "Kick" token simply goes). A block that differs was somebody's number under
    the old meaning, and none of the three can be carried:

    * old "Marksman" (``specialty_marksman``) put its number on a crosshair range
      the proficiency never had, and exported it to a function that takes a
      percent off recoil;
    * old "Focus" scaled the gun's own kick in every chart, and Focus does not
      touch the gun;
    * the Lab's "Kick" (``specialty_lesskick``) is a perk no player can equip, so
      its number never reached a game.

    Each is named with its value, so that it can be set again on the real Kick by
    hand. Nothing is ever moved there silently: that would start changing a game.
    """
    if saved_under >= LIST_VERSION:
        return dict(deltas), []
    stock = stock_deltas(default_specs().values())
    out = dict(deltas)
    notes: list[str] = []
    for token, old in _OLD_STOCK.items():
        block = out.get(token)
        if block is None:
            continue
        was = _multipliers(block)
        edited = was != old
        if token in stock:
            out[token] = stock[token]
        else:
            del out[token]
        if not edited:
            continue
        shown = ("something other than plain multipliers" if was is None else
                 ", ".join(f"{k} x{v:g}" for k, v in sorted(was.items())
                           if abs(v - old.get(k, 1.0)) > 1e-9) or "fewer fields than it had")
        notes.append({
            "specialty_marksman":
                f"This mod changed the proficiency the Lab used to call Marksman ({shown}). "
                "That entry is the game's Kick, which takes 10 in 100 off the gun's recoil, "
                "and the old number was not about recoil. It was not carried over; Kick is "
                "at the game's own value.",
            "specialty_sharp_focus":
                f"This mod changed Focus ({shown}). Focus is the flinch from being hit and "
                "does not touch the gun, so the Lab no longer charts or tunes it. The old "
                "number was not carried over.",
            "specialty_lesskick":
                f"This mod changed the Lab's own Kick entry ({shown}), which no player can "
                "equip, so it never reached a game. It is gone. The game's Kick is in the "
                "list under that name; set it there if you want that number.",
        }[token])
    return out, notes


def list_problems() -> list[str]:
    """Does the corrected list read an old mod rightly? Empty when it does.

    ``tools/check.py`` runs it. Each half can fail: the old stock blocks must come back
    as today's with nothing said, an edited one must be named and not carried, and a
    block written under today's list must be left alone even when it looks like an old
    default -- which is the case the list's number exists for.
    """
    problems: list[str] = []
    specs = default_specs()
    stock = stock_deltas(specs.values())

    def old_blocks() -> dict[str, Delta]:
        out = {}
        for token, changes in _OLD_STOCK.items():
            d = Delta(token)
            for name, value in changes.items():
                d.set_change(name, Op.MUL, value)
            out[token] = d
        return out

    if "specialty_lesskick" in specs:
        problems.append("the Lab's own Kick token is back in the list")
    if any(s.gsc_setter == "setviewkickscale" for s in specs.values()):
        problems.append("a proficiency is charted or exported through setviewkickscale, "
                        "which scales the flinch from being hit and nothing of a gun")
    kick = specs.get("specialty_marksman")
    if kick is None or kick.label != "Kick" or {e.field for e in kick.effects} != set(_VIEW_KICK):
        problems.append("specialty_marksman is not the game's Kick on the eight view-kick fields")

    now, notes = read_saved(old_blocks(), 1)
    if notes:
        problems.append(f"old stock blocks were reported as edits: {notes}")
    for token in _OLD_STOCK:
        want = stock.get(token)
        got = now.get(token)
        if (want is None) != (got is None) or (want is not None and got.as_json() != want.as_json()):
            problems.append(f"the old stock block of {token} did not come back as today's")

    for token, name in (("specialty_marksman", "enemyCrosshairRange"),
                        ("specialty_sharp_focus", "hipViewKickPitchMax"),
                        ("specialty_lesskick", "hipViewKickPitchMax")):
        blocks = old_blocks()
        blocks[token].set_change(name, Op.MUL, 0.75)
        out, notes = read_saved(blocks, 1)
        if len(notes) != 1 or "x0.75" not in notes[0]:
            problems.append(f"an edited old {token} was not named with its value: {notes}")
        got, want = out.get(token), stock.get(token)
        if got is not None and (want is None or got.as_json() != want.as_json()):
            problems.append(f"an edited old {token} was carried over")

    kept, notes = read_saved(old_blocks(), LIST_VERSION)
    if notes or any(kept[t].as_json() != old_blocks()[t].as_json() for t in _OLD_STOCK):
        problems.append("blocks written under today's list were read as old ones")
    return problems

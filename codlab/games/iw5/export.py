"""Turning edited MW3 attachments and proficiencies back into game data.

Two different shapes of output, because the game stores the two things in two
very different places.

**Attachments** are real assets. An edited attachment is written back as its
JSON asset and linked into the mod fastfile, exactly like a weapon. The catch is
that they are *global*: there is one ``silencer`` asset shared by every gun that
takes one. The editor keeps a per-weapon copy so the charts can show you a
silenced AK next to a silenced MP5, but on export those copies have to agree.
Where they do not, we say so rather than silently picking one.

**Proficiencies** are perks, and they reach the game two writable ways. The ones
backed by a ``perk_*`` dvar go into a config the game executes. The ones
implemented in Plutonium's own multiplayer scripts go into a generated ``.gsc``
that overrides the stock perk functions -- Plutonium runs those scripts from
source and loose files under ``storage/iw5/`` take precedence, so retuning
``setviewkickscale`` is a matter of shipping a script. What is left is applied
in compiled engine code with neither a dvar nor a script hook; those stay
analysis-only rather than being exported as something inert.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from ...model import Delta, Op, Weapon
from .proficiencies import ProficiencySpec, exportable_dvars, exportable_gsc


@dataclass(slots=True)
class AttachmentExport:
    """What the attachment half of an install will do."""

    #: asset name -> finished JSON bytes
    files: dict[str, bytes] = field(default_factory=dict)
    #: attachments where two weapons disagree about the same global asset
    conflicts: list[str] = field(default_factory=list)
    #: edits that could not be expressed as an attachment scale
    unmapped: list[str] = field(default_factory=list)


#: The one part of an attachment that is not a multiplier: twelve absolute hip
#: spread values, spelt with the weapon's own field names.
HIP_SPREAD_BLOCK = "hipSpread"

#: Those twelve, and equally everything an attachment's ``hipSpreadScale``
#: multiplies: the engine's getters scale every value they return, the add,
#: the decay and both stance decays included, not only the six cone bounds.
HIP_SPREAD_FIELDS = (
    "hipSpreadStandMin", "hipSpreadMax", "hipSpreadDuckedMin", "hipSpreadDuckedMax",
    "hipSpreadProneMin", "hipSpreadProneMax", "hipSpreadDecayRate", "hipSpreadFireAdd",
    "hipSpreadTurnAdd", "hipSpreadMoveAdd", "hipSpreadDuckedDecay", "hipSpreadProneDecay",
)


def primary_hip_spread(data: Mapping[str, Any]) -> dict[str, float] | None:
    """An attachment's own hip spread, where the engine reads it for the gun in hand.

    ``iw5mp.exe`` does not scale hip spread from this block, it **replaces** it:
    all three hip spread getters (``0x435260``, ``0x435410``, ``0x435660``)
    overwrite the weapon's twelve values with the first attachment's block
    (attachment + ``0x50``). Akimbo is the stock case -- stand 5 to 7 on every
    gun that takes it, whatever the gun's own fields say.

    The grenade launchers and the underbarrel shotgun carry a block too, and it
    is not theirs to give to the rifle: they are alt weapons (an underbarrel
    with a class of its own), and the attachment walk (``0x430130``) hands one
    to the getters only in alt mode, unless it has an ``adsSettingsMain`` or an
    ``adsSettingsScaleMain`` that is neither 0 nor 1. None of the four does.
    Verified in IW5: an attachment replaces hip spread wholesale.
    """
    block = data.get(HIP_SPREAD_BLOCK)
    if not isinstance(block, Mapping):
        return None
    alt_weapon = (str(data.get("type", "")).lower() == "underbarrel"
                  and str(data.get("weapClass", "rifle")).lower() != "rifle")
    if alt_weapon and not isinstance(data.get("adsSettingsMain"), Mapping):
        try:
            main_scale = float(data.get("adsSettingsScaleMain") or 0.0)
        except (TypeError, ValueError):
            main_scale = 0.0
        if main_scale in (0.0, 1.0):
            return None
    out = {k: float(v) for k, v in block.items()
           if isinstance(v, (int, float)) and not isinstance(v, bool)}
    return out or None


def hip_spread_edits(
    delta: Delta, stock_block: Mapping[str, float],
) -> tuple[dict[str, float | None] | None, set[str]]:
    """What a delta says the attachment's hip spread block should hold.

    Returns ``(block, written)``: every field of the block with the value to
    write, and the fields the delta sets outright. A field whose value is
    ``None`` was removed from the delta. The asset cannot say that -- the block
    is all twelve or nothing -- so it keeps the stock value and the caller
    reports it.

    A delta holding *none* of the block is one saved before the block was
    imported, not one with all twelve removed: a saved version is installed as
    it was saved, and it must not warn twelve times about edits nobody made.

    ``block`` is ``None`` when the delta multiplies these fields and sets none
    of them: "each gun keeps its own cone, times a penalty". That is the asset
    with **no block at all** and the factor in ``hipSpreadScale`` -- with the
    block left in, the engine would scale the fixed cone instead of the gun's.
    """
    held = [delta.changes[f] for f in stock_block if f in delta.changes]
    if not held:
        return dict(stock_block), set()
    if not any(c.op is Op.SET for c in held) and any(c.op is Op.MUL for c in held):
        return None, set()
    block: dict[str, float | None] = {}
    written: set[str] = set()
    for f, stock_value in stock_block.items():
        change = delta.changes.get(f)
        if change is None:
            block[f] = None
        elif (change.op is Op.SET and isinstance(change.value, (int, float))
              and not isinstance(change.value, bool)):
            block[f] = float(change.value)
            written.add(f)
        else:
            # An offset or a multiplier on a value the engine replaces. Left
            # for the caller's unmapped list, which already names it.
            block[f] = stock_value
    return block, written


def _primary_target(scale: str, targets: Sequence[str], known: Mapping[str, Any]) -> str | None:
    for t in targets:
        if t in known:
            return t
    return targets[0] if targets else None


def attachment_scales(
    delta: Delta,
    scale_targets: Mapping[str, Sequence[str]],
    addon_targets: Mapping[str, str],
) -> tuple[dict[str, float], dict[str, bool], list[str]]:
    """Invert a delta back into the attachment's own scale fields.

    Returns ``(scales, addons, unmapped)``. A field the attachment format has no
    slot for lands in ``unmapped`` -- MW3 attachments can scale damage and recoil
    but there is no attachment field for, say, ``maxDamageRange``, so an edit
    there has nowhere to go and the caller should tell the user.

    The hip spread block is not a scale and is read by ``hip_spread_edits``;
    the fields it writes are listed here as unmapped and taken back out by the
    caller, which is the one place that knows the attachment has a block.
    """
    scales: dict[str, float] = {}
    addons: dict[str, bool] = {}
    claimed: set[str] = set()

    for scale, targets in scale_targets.items():
        for t in targets:
            change = delta.changes.get(t)
            if change is None or change.op is not Op.MUL:
                continue
            if not isinstance(change.value, (int, float)):
                continue
            scales[scale] = float(change.value)
            claimed.update(targets)
            break

    for key, target in addon_targets.items():
        change = delta.changes.get(target)
        if change is not None and change.op is Op.SET:
            addons[key] = bool(change.value)
            claimed.add(target)

    unmapped = sorted(f for f in delta.changes if f not in claimed)
    return scales, addons, unmapped


def render_attachments(
    weapons: Mapping[str, Weapon],
    stock: Mapping[str, dict[str, Any]],
    *,
    scale_targets: Mapping[str, Sequence[str]],
    addon_targets: Mapping[str, str],
    identity: Mapping[str, float],
    default_identity: float = 0.0,
) -> AttachmentExport:
    """Build the attachment assets an edited project implies."""
    out = AttachmentExport()

    # Gather every weapon's opinion of each attachment.
    opinions: dict[str, list[tuple[str, Delta]]] = {}
    for w in weapons.values():
        for token, delta in w.deltas.items():
            if token in stock and delta.changes:
                opinions.setdefault(token, []).append((w.name, delta))

    for token, entries in sorted(opinions.items()):
        base = stock[token]
        stock_block = primary_hip_spread(base) or {}
        rendered = [(name, attachment_scales(d, scale_targets, addon_targets),
                     hip_spread_edits(d, stock_block))
                    for name, d in entries]

        # Most weapons carry an untouched copy of the attachment, so "they
        # disagree" is the normal state the moment you edit one gun's silencer.
        # What matters is how many *distinct edited* versions there are: one is
        # the user's intent, more than one is a genuine conflict.
        stock_shape = _shape_of_stock(base, scale_targets, addon_targets, identity,
                                      default_identity)
        edited = [(name, r, b) for name, r, b in rendered
                  if (r[0], r[1]) != stock_shape or b[0] != stock_block]
        distinct = {(_freeze(r[0]), _freeze(r[1]), None if b[0] is None else _freeze(b[0]))
                    for _, r, b in edited}
        if len(distinct) > 1:
            out.conflicts.append(token)
        chosen = edited[0] if edited else rendered[0]

        _, (scales, addons, unmapped), (block, written) = chosen
        scales = dict(scales)
        notes = [f for f in unmapped if f not in written]
        notes += [f"{f} removed (the attachment still sets it)"
                  for f, v in (block or {}).items() if v is None]
        if written and scales.pop("hipSpreadScale", None) is not None:
            # A copy that both sets the cone and multiplies it. The cone wins:
            # exporting the factor as well would scale the fixed cone.
            delta = dict(entries)[chosen[0]]
            notes += [f for f in stock_block
                      if f in delta.changes and delta.changes[f].op is Op.MUL]
        for f in notes:
            entry = f"{token}: {f}"
            if entry not in out.unmapped:
                out.unmapped.append(entry)

        changed = dict(base)
        touched = False
        for scale, value in scales.items():
            if scale not in changed:
                continue
            if _differs(changed[scale], value):
                changed[scale] = value
                touched = True
        # A scale the user cleared has to go back to the value the engine reads
        # as "inactive" -- 0.0 for most, 1.0 for the two timer scales. Writing
        # 1.0 into gunKickScale would not be a no-op, it would be a change.
        for scale in scale_targets:
            if scale in changed and scale not in scales:
                idle = identity.get(scale, default_identity)
                if _differs(changed[scale], idle):
                    changed[scale] = idle
                    touched = True
        if addons and isinstance(changed.get("addOns"), dict):
            addon_block = dict(changed["addOns"])
            for k, v in addons.items():
                if addon_block.get(k) != v:
                    addon_block[k] = v
                    touched = True
            changed["addOns"] = addon_block
        if stock_block and block is None:
            changed.pop(HIP_SPREAD_BLOCK, None)
            touched = True
        elif stock_block:
            spread = dict(changed[HIP_SPREAD_BLOCK])
            for f, value in block.items():
                if value is not None and _differs(spread.get(f), value):
                    spread[f] = value
                    touched = True
            changed[HIP_SPREAD_BLOCK] = spread

        if touched:
            text = json.dumps(changed, indent=4, sort_keys=True) + "\n"
            out.files[token] = text.encode("utf-8")

    return out


# -- the statstable -------------------------------------------------------------

#: Weapon-file attachment tokens the statstable spells generically. The menu
#: stores ``reflex``, and ``_utility.gsc::attachmentmap`` turns it into
#: ``reflexsmg`` when it builds an SMG's weapon name, so exporting runs that
#: mapping backwards.
STATSTABLE_TOKEN = {
    "reflexsmg": "reflex", "reflexlmg": "reflex",
    "eotechsmg": "eotech", "eotechlmg": "eotech",
    "acogsmg": "acog", "thermalsmg": "thermal",
}

#: The column holding the base weapon name (``iw5_1887``), and the ten columns
#: that ``getAttachmentsForGun`` and the create-a-class menu read a gun's
#: offered attachments from, in menu order.
STATS_NAME_COL = 4
STATS_ATTACH_COLS = range(11, 21)


@dataclass(slots=True)
class StatstableExport:
    """What the statstable half of an install will do."""

    #: the finished ``mp/statstable.csv``, or None when no weapon's attachment
    #: list changed -- an unchanged table is not shipped at all
    data: bytes | None = None
    #: one entry per edited row: ``iw5_1887: +akimbo``
    changes: list[str] = field(default_factory=list)
    #: attachment-list edits the table has no way to express
    unmapped: list[str] = field(default_factory=list)


def attachment_tokens(value: Any) -> list[str]:
    """A weapon file's ``attachments`` value as a list, in its own order."""
    out: list[str] = []
    for part in str(value or "").replace("\n", " ").replace(",", " ").split():
        if part not in out:
            out.append(part)
    return out


def statstable_token(token: str, known: Iterable[str]) -> str | None:
    """The statstable's name for a weapon-file attachment token, if it has one.

    ``<gun>scopevz`` is what ``_class.gsc`` builds from the menu's ``vzscope``.
    A sniper's own ``<gun>scope`` is not a menu item at all -- the class code
    adds it -- so it maps to nothing and is reported rather than guessed.
    """
    if token.endswith("scopevz"):
        token = "vzscope"
    token = STATSTABLE_TOKEN.get(token, token)
    return token if token in set(known) else None


def render_statstable(
    weapons: Mapping[str, Weapon],
    stock_attachments: Mapping[str, Any],
    base: bytes,
    known_tokens: Iterable[str],
) -> StatstableExport:
    """Carry each weapon's attachment-list edits into the statstable.

    Only the *difference* from the stock weapon file is applied, token by token,
    to the base table's own row, so a gun nobody touched keeps its row
    byte-for-byte and so does every cell outside the attachment columns.

    ``base`` has to be the table the game actually uses. Shipping any other
    copy replaces it, and every row that copy lacks disappears from the menus.
    """
    out = StatstableExport()
    known = set(known_tokens)
    lines = base.split(b"\n")
    rows: dict[str, int] = {}
    for i, line in enumerate(lines):
        cells = line.decode("utf-8").split(",")
        if len(cells) > STATS_ATTACH_COLS[-1] and cells[STATS_NAME_COL]:
            rows.setdefault(cells[STATS_NAME_COL], i)

    for name in sorted(weapons):
        if name not in stock_attachments:
            continue
        before = attachment_tokens(stock_attachments[name])
        after = attachment_tokens(
            weapons[name].master.get("attachments", stock_attachments[name]))
        if before == after:
            continue
        key = name[:-3] if name.endswith("_mp") else name
        if key not in rows:
            out.unmapped.append(f"{name}: no statstable row, so no menu offers its attachments")
            continue
        cells = lines[rows[key]].decode("utf-8").split(",")
        offered = [cells[c] for c in STATS_ATTACH_COLS if cells[c]]
        edits: list[str] = []
        for token in [t for t in after if t not in before]:
            mapped = statstable_token(token, known)
            if mapped is None:
                out.unmapped.append(f"{name}: {token} is not a menu attachment")
            elif mapped not in offered:
                offered.append(mapped)
                edits.append(f"+{mapped}")
        for token in [t for t in before if t not in after]:
            mapped = statstable_token(token, known)
            if mapped is None:
                out.unmapped.append(f"{name}: {token} is not a menu attachment")
            elif mapped in offered and not any(
                    statstable_token(t, known) == mapped for t in after):
                offered.remove(mapped)
                edits.append(f"-{mapped}")
        if len(offered) > len(STATS_ATTACH_COLS):
            out.unmapped.append(
                f"{name}: more than {len(STATS_ATTACH_COLS)} menu attachments")
            continue
        if not edits:
            continue
        slots = offered + [""] * (len(STATS_ATTACH_COLS) - len(offered))
        for c, value in zip(STATS_ATTACH_COLS, slots):
            cells[c] = value
        lines[rows[key]] = ",".join(cells).encode("utf-8")
        out.changes.append(f"{key}: {' '.join(edits)}")

    if out.changes:
        out.data = b"\n".join(lines)
    return out


def _differs(a: Any, b: Any, eps: float = 1e-9) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) \
            and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) > eps
    return a != b


def render_proficiency_config(
    specs: Sequence[ProficiencySpec],
    deltas: Mapping[str, Delta],
    stock: Mapping[str, Delta],
) -> tuple[bytes, list[str]]:
    """A dvar config for the exportable proficiencies, plus what was left out.

    Returns ``(config bytes, skipped labels)``. Only proficiencies the engine
    reads from a dvar can be applied this way; the rest are named in the second
    value so the caller can be straight with the user about it.
    """
    values = exportable_dvars(specs, deltas)
    stock_values = exportable_dvars(specs, stock)

    lines = [
        "// Weapon proficiency settings, written by CoD Weapon Lab.",
        "// Execute this from the console or your config:  exec weaponlab.cfg",
        "",
    ]
    wrote = 0
    for spec in specs:
        if not (spec.exportable and spec.dvar):
            continue
        value = values.get(spec.dvar)
        if value is None:
            continue
        was = stock_values.get(spec.dvar)
        # A dvar still at its stock value has nothing to say. Writing it anyway
        # made every install send `set perk_extraBreath 5` and collect a
        # `cheat protected` refusal for a proficiency nobody had touched.
        if was is not None and _fmt(value) == _fmt(was):
            continue
        suffix = f"   // {spec.label}" + (f" (stock {was:g})" if was is not None else "")
        lines.append(f"set {spec.dvar} {_fmt(value)}{suffix}")
        wrote += 1
    if not wrote:
        lines.append("// Nothing to set: no dvar-backed proficiency was changed.")
    lines.append("")

    skipped = [
        s.label for s in specs
        if not s.exportable and deltas.get(s.token) and deltas[s.token].changes
        and _delta_differs(deltas[s.token], stock.get(s.token))
    ]
    return ("\n".join(lines)).encode("utf-8"), skipped


def _delta_differs(a: Delta, b: Delta | None) -> bool:
    if b is None:
        return bool(a.changes)
    return a.changes != b.changes


def _fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def _freeze(d: Mapping[str, Any]) -> tuple:
    return tuple(sorted(d.items()))


def _shape_of_stock(
    base: Mapping[str, Any],
    scale_targets: Mapping[str, Sequence[str]],
    addon_targets: Mapping[str, str],
    identity: Mapping[str, float],
    default_identity: float,
) -> tuple[dict[str, float], dict[str, bool]]:
    """What ``attachment_scales`` would produce for the untouched attachment.

    Used to tell "this weapon still has the stock copy" apart from "the user
    changed this attachment", which is the difference between a false conflict
    on every gun in the game and a real one.
    """
    scales = {
        k: float(v) for k, v in base.items()
        if k in scale_targets and isinstance(v, (int, float))
        and not isinstance(v, bool)
        and float(v) != identity.get(k, default_identity) and float(v) != 1.0
    }
    addons_src = base.get("addOns") or {}
    addons = {k: True for k in addon_targets if isinstance(addons_src, Mapping)
              and addons_src.get(k)}
    return scales, addons


#: Plutonium's scripts reach _hasperk through its namespace, not bare.
HASPERK = r"maps\mp\_utility::_hasperk"

GSC_HEADER = """// Weapon proficiency tuning, generated by CoD Weapon Lab.
//
// Plutonium runs Modern Warfare 3's multiplayer scripts from source and loads
// loose files under storage/iw5 beside them. A proficiency that belongs to the
// player is set here when the player spawns. One that belongs to a weapon (Kick)
// is given and taken by the game at every weapon change, so for that one the
// game's own set function is re-pointed at this file's. Nothing of Plutonium's
// _perkfunctions.gsc is replaced.
//
// Drop it at:  %localappdata%/Plutonium/storage/iw5/scripts/mp/weaponlab_perks.gsc
"""


def render_proficiency_gsc(
    specs: Sequence[ProficiencySpec],
    deltas: Mapping[str, Delta],
    stock: Mapping[str, Delta],
) -> tuple[bytes, list[str]]:
    """A GSC override for the script-backed proficiencies.

    Returns ``(source bytes, changed labels)``. Only emits functions whose value
    actually differs from stock, so the script stays small and every line in it
    is something the user asked for.
    """
    tuned = exportable_gsc(specs, deltas)
    base = exportable_gsc(specs, stock)

    changed = [s for s in specs
               if s.token in tuned and abs(tuned[s.token][1]
                                           - base.get(s.token, ("", 0.0))[1]) > 1e-9]
    # Kick is a weapon's proficiency, and the game gives and takes a weapon's proficiency
    # every time the player changes weapon (stock _weapons.gsc 470-485: giveperk when the
    # weapon held is the one that has it, _unsetperk when it is not). Its set function
    # therefore runs again and again through a match, and a number written once at spawn
    # is gone at the first switch back. So Kick is not applied at spawn: the game's own
    # set function for it is re-pointed at one of this file's.
    kick = next((s for s in changed if s.gsc_setter == "setrecoilscale"), None)
    at_spawn = [s for s in changed if s.gsc_setter != "setrecoilscale"]

    lines = [GSC_HEADER, "", "init()", "{", "    level thread onplayerconnect();"]
    if kick is not None:
        lines.append("    level thread weaponlab_kick();")
    lines += ["}", ""]
    lines += [
        "onplayerconnect()",
        "{",
        "    for ( ;; )",
        "    {",
        '        level waittill( "connected", player );',
        "        player thread onplayerspawned();",
        "    }",
        "}",
        "",
        "onplayerspawned()",
        "{",
        '    self endon( "disconnect" );',
        "    for ( ;; )",
        "    {",
        '        self waittill( "spawned_player" );',
        "        self thread applyproficiencies();",
        "    }",
        "}",
        "",
        "applyproficiencies()",
        "{",
        '    self endon( "disconnect" );',
        '    self endon( "death" );',
        "",
    ]

    if not changed:
        lines.append("    // No script-backed proficiency was changed.")
    elif not at_spawn:
        lines.append("    // Nothing is applied at spawn; see weaponlab_kick() below.")
    for s in at_spawn:
        setter, v = tuned[s.token]
        lines.append(f'    if ( self {HASPERK}( "{s.token}" ) )')
        if setter == "movespeedscaler":
            lines.append(f"    {{  // {s.label}")
            lines.append(f"        self.movespeedscaler = {_g(v)};")
            lines.append(r"        maps\mp\gametypes\_weapons::updatemovespeedscale();")
            lines.append("    }")
        else:
            lines.append(f"        self {setter}( {_g(v)} );   // {s.label}")
        lines.append("")

    lines += ["}", ""]

    if kick is not None:
        # The Lab's number is what is LEFT of the kick; the game's function takes what
        # is taken OFF, in percent, and hands the engine 100 minus it (stock _utility.gsc
        # setrecoilscale). It cannot add recoil: under nought the game takes nothing off.
        left = tuned[kick.token][1]
        off = min(100.0, max(0.0, round((1.0 - left) * 100.0, 4)))
        lines += [
            "// Kick: the game's own set function for it, with the Lab's number. The stock",
            "// one is setmarksman() in maps/mp/perks/_perkfunctions.gsc, and this is that",
            f"// function with {_g(off)} where it has 10.",
            "weaponlab_kick()",
            "{",
            "    // Until the game has filled its own table, or this is overwritten by it.",
            f'    while ( !isdefined( level.perksetfuncs ) || !isdefined( level.perksetfuncs[ "{kick.token}" ] ) )',
            "    {",
            "        wait 0.05;",
            "    }",
            "",
            f'    level.perksetfuncs[ "{kick.token}" ] = ::weaponlab_setkick;',
            "}",
            "",
            "weaponlab_setkick()",
            "{",
            '    self endon( "death" );',
            '    self endon( "disconnect" );',
            '    level endon( "game_ended" );',
            rf"    maps\mp\_utility::setrecoilscale( {_g(off)} );",
            f"    self.recoilscale = {_g(off)};",
            "}",
            "",
        ]
    return ("\n".join(lines)).encode("utf-8"), [s.label for s in changed]


def _g(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"

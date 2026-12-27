"""Call of Duty: Modern Warfare 3 (Infinity Ward IW5) on Plutonium.

MW3 is the mirror image of Black Ops. Where Black Ops pre-generates every
attachment combination as a complete weapon asset, MW3 ships 156 weapons and 40
separate attachment assets, and each weapon simply lists which attachments it
accepts. The attachments are already expressed as *deltas* -- a handful of
multipliers such as ``damageScale 0.75`` for the silencer, plus blocks that
replace part of the weapon wholesale.

That happens to be exactly the model this tool uses everywhere, so MW3's
attachments load straight in as ``MUL`` and ``SET`` deltas with no derivation
step. The one trap is that a scale of ``0.0`` means *inactive*, not "multiply by
zero" -- most attachments leave most scales at zero. Getting that wrong would
zero out half the stats in the game.

Unlike Black Ops, IW5 has no runtime plaintext weapon parser at all: iw5mp.exe
contains no ``WEAPONFILE`` string and no ``weapons/`` path. Dropping raw files
does nothing, so a mod here is always a built fastfile.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import shutil
import struct
import threading
from pathlib import Path
from typing import Any, Mapping, Sequence

from ...model import AttachmentRules, Delta, Op, Weapon
from ..base import (
    ApplyPlan,
    AttachmentSpec,
    FieldSpec,
    GameAdapter,
    GameSchema,
    ManualStep,
    Progress,
    ReadOnlyAdapter,
    register,
)
from ..oat import OatError, dump_zones, find_linker, millisecond_fields
from . import export as export_iw5
from . import proficiencies as prof
from .dvars import PE_AMD64, PE_I386, cached_defaults, pe_machine
from . import zonepeek
from ..weaponfile import WeaponFile

SCHEMA_FILE = Path(__file__).resolve().parents[2] / "schema" / "iw5_fields.json"

# Later zones override earlier ones; patch_mp shadows 30 of common_mp's weapons.
MP_ZONES = ["common_mp", "patch_mp"]

#: The stock dump records the bytes it was unpacked from, in this file beside
#: the weapon files. Every reader compares it with the zones `source_files()`
#: names *now* and re-unpacks on any difference so an installed core patch is
#: never mistakenly read back as stock. The dump's `.key`
#: said as much, but nothing that reads the dump ever looked at it.
STOCK_SOURCE_MARKER = ".source.json"

#: Checks and rebuilds of the dump are serialised. Re-entrant because a rebuild
#: runs inside `import_stock`, which reads attachments through the same guard.
_STOCK_DUMP_LOCK = threading.RLock()

#: sha256 per zone, memoised on (path, size, mtime_ns): every plan builds a
#: fresh adapter, and common_mp is 49 MB.
_ZONE_DIGESTS: dict[tuple[str, int, int], str] = {}

# A mod folder's mod.ff loads on top of every map, and two maps have a limit a
# large mod can cross (the engine XAssetEntry pool limit). Every concrete asset
# in mod.ff takes one of the engine's 42,999 asset entries, whatever its type:
# each edited weapon, and every attachment those weapons name, which the build
# ships as real assets too. Outpost is left with 24 after its own load and
# freezes, with no error, on the 25th (measured on a live client).
# Downturn's figure is Outpost's plus the 84 more free entries its
# zones leave, counted offline; it stays marked as an estimate until a load
# measures it. Bakaara is a different pool: 52 mod weapons fill all 240 weapon
# slots and end its load in a Sys_Error.
#
# None of these forces the route. A mod folder that a map
# cannot load still installs, after the dialog names the map and the user
# confirms; the core patch, which adds no entries, stays offered beside it.
MOD_ASSET_LIMITS = (
    # map, name, concrete assets it can take from a mod.ff, measured on a client
    ("mp_radar", "Outpost", 24, True),
    ("mp_exchange", "Downturn", 108, False),
)
MOD_WEAPON_LIMITS = (
    # map, name, edited weapons it can take from a mod.ff
    ("mp_mogadishu", "Bakaara", 51),
)
OUTPOST_ASSET_LIMIT = MOD_ASSET_LIMITS[0][2]

#: The two ways a weapon mod reaches MW3 on this PC, described for the install
#: dialog so it does not have to carry a copy of this knowledge.
#:
#: Neither one is the server route. A core patch replaces two files the game
#: shipped with, so it applies to every match this PC plays -- other people's
#: servers included -- and it cannot be handed to anybody: a Plutonium server
#: delivers only its fs_game folder. A mod folder is selected with fs_game, touches nothing the game
#: shipped with, and is the same shape a server uses; a server's copy is made by
#: export_server_package, which installs nothing here.
IW5_ROUTES = [
    {
        "id": "mod_folder",
        "title": "Plutonium mod folder",
        "gist": "Installs under Plutonium via fs_game. Leaves base game files "
                "untouched, writes per-mod bot calibration, and can be exported "
                "for servers.",
        "cost": f"Outpost caps mod folders at {OUTPOST_ASSET_LIMIT} assets; "
                "larger mods need Core Patch for Outpost.",
    },
    {
        "id": "core_patch",
        "title": "Rebuilt core patch",
        "gist": "Patches game zones directly. Applies to every match on this PC; "
                "originals are backed up for Uninstall.",
        "cost": "Local only (not hostable). Close MW3 before writing. "
                "Standalone bots stay on stock calibration.",
    },
]


def mod_map_warnings(weapons: int, assets: int) -> list[dict[str, Any]]:
    """The maps a mod folder with ``weapons`` edited weapons and ``assets``
    concrete assets in its mod.ff will not load, each with a sentence that says
    so. Empty when every map loads it."""
    out: list[dict[str, Any]] = []
    for map_id, name, limit, measured in MOD_ASSET_LIMITS:
        if assets <= limit:
            continue
        text = (
            f"{name} will freeze at the end of the loading screen with this mod. "
            f"The map can load up to {limit} mod assets; this build has {assets}. "
            "MW3 does not show an error."
            if measured else
            f"{name} may freeze while loading this mod. Its estimated limit is about "
            f"{limit} mod assets, and this build has {assets}. This limit has not "
            "been measured yet."
        )
        out.append({"map": map_id, "name": name, "limit": limit, "count": assets,
                    "unit": "assets", "measured": measured, "text": text})
    for map_id, name, limit in MOD_WEAPON_LIMITS:
        if weapons <= limit:
            continue
        out.append({"map": map_id, "name": name, "limit": limit, "count": weapons,
                    "unit": "weapons", "measured": True, "text": (
                        f"{name} will not load this mod. The map accepts up to {limit} "
                        f"edited weapons, and this build has {weapons}. MW3 stops with "
                        "\"Exceeded limit of 240 'weapon' assets\".")})
    return out


def _human_size(n: int) -> str:
    """A file's size as the install receipt prints it: 48.4 MB, 15.1 KB."""
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:.1f} KB"


def _wrap(text: str, indent: str, width: int = 76) -> list[str]:
    """One README paragraph as lines, continuation lines indented."""
    import textwrap
    return textwrap.wrap(text, width=width, subsequent_indent=indent,
                         break_long_words=False, break_on_hyphens=False)


def mod_map_names(warnings: list[dict[str, Any]]) -> str:
    """"Outpost", "Outpost and Downturn", "Outpost, Downturn and Bakaara"."""
    names = [w["name"] for w in warnings]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]

# The generated ``mp/statstable.csv`` installs loose, into Plutonium's storage
# folder, and Plutonium parses it at startup however the game is started
# (Plutonium loads an overriding loose statstable at startup). No separate
# restart prompt is needed because each install route's own restart step covers it.


# Verified Model 1887 Akimbo compatibility block, copied from
# multiplayer_patch-iw5. These are the 36 supporting fields from the isolated
# v29 -> v30 change; ``attachments`` is managed separately so another offered
# attachment is never overwritten.
MODEL1887_AKIMBO_WEAPON = "iw5_1887_mp"
MODEL1887_AKIMBO_PRESET: dict[str, Any] = {
    "altDropTimeAkimbo": 0.0,
    "altRaiseTimeAkimbo": 0.0,
    "doNotAllowAttachmentsToOverrideSpread": False,
    "dropTimeAkimbo": 0.75,
    "emptyDropTimeAkimbo": 0.75,
    "emptyRaiseTimeAkimbo": 0.829,
    "fireDelayAkimbo": 0.0,
    "fireTimeAkimbo": 0.25,
    "firstRaiseInterruptableTimeAkimbo": 1.566,
    "firstRaiseTime": 1.25,
    "firstRaiseTimeAkimbo": 1.25,
    "lastShotAnimR": "",
    "meleeChargeDelayAkimbo": 0.1,
    "meleeChargeTimeAkimbo": 1.159,
    "meleeDelayAkimbo": 0.079,
    "meleeTimeAkimbo": 0.8,
    "nightVisionRemoveTimeAkimbo": 0.0,
    "nightVisionWearTimeAkimbo": 0.0,
    "noDualWield": False,
    "quickDropTimeAkimbo": 0.25,
    "quickRaiseTimeAkimbo": 0.75,
    "raiseInterruptableTimeAkimbo": 0.833,
    "raiseTimeAkimbo": 1.233,
    "rechamberBoltTimeAkimbo": 0.649,
    "rechamberTimeAkimbo": 0.75,
    "rechamberTimeOneHandedAkimbo": 1.0,
    "reloadAddTimeAkimbo": 0.6,
    "reloadEmptyTimeAkimbo": 0.85,
    "reloadEndTimeAkimbo": 1.25,
    "reloadStartAddTimeAkimbo": 1.45,
    "reloadStartTimeAkimbo": 1.5,
    "reloadTimeAkimbo": 0.649,
    "soundOverrides": "akimbo none player_akimbo weap_model1887_fire_plr none",
    "sprintInTimeAkimbo": 0.23,
    "sprintLoopTimeAkimbo": 0.579,
    "sprintOutTimeAkimbo": 0.3,
}


# An attachment scale of this value means "leave the weapon alone". For most
# scales that is 0.0 (the field is simply unused); the two timer scales instead
# use a true multiplicative identity.
IDENTITY = {"fireTimersScale": 1.0, "stateTimersScale": 1.0}
DEFAULT_IDENTITY = 0.0

# Which weapon fields each attachment multiplier acts on.
SCALE_TARGETS: dict[str, list[str]] = {
    "damageScale": ["damage"],
    "damageScaleMin": ["minDamage"],
    "ammunitionScale": ["clipSize", "maxAmmo", "startAmmo"],
    "fireTimersScale": ["fireTime", "fireDelay", "rechamberTime", "lastFireTime"],
    "stateTimersScale": [
        "reloadTime", "reloadEmptyTime", "reloadQuickTime", "reloadQuickEmptyTime",
        "raiseTime", "dropTime", "firstRaiseTime", "sprintOutTime",
    ],
    "viewKickScale": [
        "hipViewKickPitchMin", "hipViewKickPitchMax", "hipViewKickYawMin", "hipViewKickYawMax",
        "adsViewKickPitchMin", "adsViewKickPitchMax", "adsViewKickYawMin", "adsViewKickYawMax",
    ],
    "viewCenterScale": ["hipViewKickCenterSpeed", "adsViewKickCenterSpeed"],
    "gunKickScale": [
        "hipGunKickPitchMin", "hipGunKickPitchMax", "hipGunKickYawMin", "hipGunKickYawMax",
        "adsGunKickPitchMin", "adsGunKickPitchMax", "adsGunKickYawMin", "adsGunKickYawMax",
    ],
    # All twelve, not the six bounds: the engine's hip spread getters multiply
    # every value they hand back (0x435260, 0x435410, 0x435660). The standing
    # cap is hipSpreadMax in this game; it was listed as hipSpreadStandMax,
    # which is no IW5 field, so it was the one bound the scale never reached.
    "hipSpreadScale": list(export_iw5.HIP_SPREAD_FIELDS),
    "adsSettingsScale": ["adsTransInTime", "adsTransOutTime"],
    "adsSettingsScaleMain": ["adsTransInTime", "adsTransOutTime"],
    "idleSettingsScale": ["adsIdleAmount", "adsSwayMaxAngle"],
}

#: What ``fireTimersScale`` multiplies in the game: the fire time, and nothing
#: else. Its one reader is ``0x432db0``, which scales the fire time it returns
#: and leaves the delay alone; the rechamber accessors apply no scale at all
#: (akimbo cadence behavior). ``SCALE_TARGETS`` keeps the longer list for
#: the *exporter*, so a version saved while all four were imported still has
#: its scale read back from whichever of them is left.
FIRE_TIMER_TARGETS = ("fireTime",)
LEGACY_FIRE_TIMER_TARGETS = ("fireDelay", "rechamberTime", "lastFireTime")

#: The attachment a gun is held two at a time through. Stock script passes
#: ``giveweapon`` its dual-wield argument when the weapon name contains
#: ``_akimbo``, and that flag, not the attachment, is what the engine tests.
DUAL_WIELD_TOKEN = "akimbo"

# Boolean flags an attachment can force on the weapon.
ADDON_TARGETS = {"silenced": "silenced", "motionTracker": "motionTracker"}

ATTACHMENT_GROUPS = {"scope": "optic", "underbarrel": "under", "other": "other"}

CATEGORIES = {
    "assault": "Assault Rifles",
    "smg": "Submachine Guns",
    "lmg": "Light Machine Guns",
    "sniper": "Sniper Rifles",
    "shotgun": "Shotguns",
    "pistol": "Pistols",
    "launcher": "Launchers",
    "riot": "Riot Shields",
    "equipment": "Equipment",
    "killstreak": "Killstreaks",
    "world": "Scripted & World",
    "notmp": "Not in Multiplayer",
    "other": "Other",
}

#: The groups that hold guns a player could pick. One of these with no row
#: in the multiplayer statstable is not a multiplayer gun at all.
GUN_CATEGORIES = frozenset({"assault", "smg", "lmg", "sniper", "shotgun", "pistol",
                            "launcher", "riot"})

#: The guns with no statstable row in Plutonium's table (111 weapon names):
#: the MK12 SPR, the AT4, and the second
#: riot-shield and XM25 assets (the menus' are riotshield_mp and xm25_mp).
#: Used only until a table is on disk to read.
NOT_MULTIPLAYER = frozenset({"iw5_mk12spr", "at4", "iw5_riotshield", "iw5_xm25"})

_CLASS_MAP = {
    "rifle": "assault", "smg": "smg", "mg": "lmg", "sniper": "sniper",
    "spread": "shotgun", "pistol": "pistol", "rocketlauncher": "killstreak",
    "grenade": "equipment", "turret": "killstreak", "non-player": "killstreak",
    "riot": "riot", "item": "equipment", "beam": "other",
}

#: The launchers a player carries -- the model in your hands -- by asset name
#: without its "_mp". Named rather than derived, because the fields cannot
#: tell them from the killstreak ordnance the game files under the same
#: ``rocketlauncher`` class (AC-130 rounds, the predator and reaper missiles,
#: the laptop controllers; uav_strike_marker_mp is even a primary with the
#: XM25's animation), and the M320 is filed as a grenade. Everything else of
#: that class is a killstreak's. Player-equippable launchers, including the AT4,
#: which the files carry as a player launcher too.
PLAYER_LAUNCHERS = frozenset({
    "iw5_smaw", "iw5_xm25", "xm25", "javelin", "rpg", "stinger", "m320", "at4",
})


def _categorise(name: str, wf: Mapping[str, Any]) -> str:
    """Which sidebar group a weapon belongs in.

    ``weaponClass`` alone is not enough, because Modern Warfare 3 files a great
    deal under ``rifle`` that is not an assault rifle and in several cases is
    not a gun: both riot shields, the Dragunov, the bomb-site and destructible
    prop entities, and the ``none`` placeholder all claimed that class and all
    turned up among the ARs. Each needs a discriminator of its own.
    """
    cls = (wf.get("weaponClass", "") or "").lower()
    typ = (wf.get("weaponType", "") or "").lower()
    inv = (wf.get("inventoryType", "") or "").lower()
    anim = (wf.get("playerAnimType", "") or "").lower()

    # A shield is a shield in every field but its class.
    if typ == "riotshield" or anim == "riotshield":
        return "riot"
    # Script and world entities: the claymore's display name, no damage, a c4
    # animation and an "exclusive" slot no loadout can select. Editable assets,
    # so they are kept -- artillery, bomb sites, the destructible car and toy,
    # the stealth bomb -- but they are props, not weapons.
    if inv == "exclusive" and anim == "c4":
        return "world"
    # The engine's two placeholders. ``none`` is the null weapon -- no type, no
    # display name, no damage; ``defaultweapon`` is the fallback the game hands
    # you when a loadout names something that does not exist, so it is a working
    # rifle asset that no player ever picks. Only the asset name identifies it.
    if typ in ("", "none") or name.split("_")[0] == "defaultweapon":
        return "other"
    if (name[:-3] if name.endswith("_mp") else name) in PLAYER_LAUNCHERS:
        return "launcher"
    # Black Ops' rule, and it holds here too: the Dragunov and the MK12 SPR are
    # filed as rifles but animate as snipers, and their 15 degree ADS zoom
    # against an assault rifle's 50 agrees.
    if cls == "rifle" and "sniper" in anim:
        return "sniper"
    if typ in ("grenade", "projectile") and "launcher" not in cls:
        return "equipment"
    return _CLASS_MAP.get(cls, "other")


def _pretty(name: str) -> str:
    stem = name
    for pre in ("iw5_",):
        if stem.startswith(pre):
            stem = stem[len(pre):]
    for suf in ("_mp", "_sp"):
        if stem.endswith(suf):
            stem = stem[: -len(suf)]
    return stem.replace("_", " ").upper()


def attachment_delta(token: str, data: Mapping[str, Any],
                     fields: Sequence[FieldSpec]) -> Delta:
    """Turn one attachment asset into the stat changes it makes."""
    known = {f.name for f in fields}
    d = Delta(token, note=str(data.get("displayName", "")))

    for scale, targets in SCALE_TARGETS.items():
        if scale not in data:
            continue
        try:
            value = float(data[scale])
        except (TypeError, ValueError):
            continue
        if value == IDENTITY.get(scale, DEFAULT_IDENTITY) or value == 1.0:
            # 0.0 means the scale is inactive (not "multiply by zero"), and a
            # scale of exactly 1.0 is a no-op worth leaving out of the delta.
            continue
        if scale == "fireTimersScale":
            targets = FIRE_TIMER_TARGETS
        for t in targets:
            if t in known:
                d.set_change(t, Op.MUL, value)

    addons = data.get("addOns") or {}
    if isinstance(addons, Mapping):
        for key, target in ADDON_TARGETS.items():
            if addons.get(key) and target in known:
                d.set_change(target, Op.SET, True)

    _adopt_hip_spread(d, data, known)
    return d


def _adopt_hip_spread(d: Delta, data: Mapping[str, Any], known: set[str]) -> None:
    """Give a delta the attachment's own hip spread, where the game applies it.

    The one attachment effect that is not a multiplier. Akimbo carries twelve
    absolute hip spread values and the engine swaps them in for the gun's own
    (``export.primary_hip_spread`` has the trace), so they are SETs: an akimbo
    Skorpion fires into 5 to 7 degrees standing, not its own 1.5 to 6. Reading
    only the scales left the akimbo cone drawn as the bare gun's.

    A delta that already says anything about one of these fields is left as it
    is. That is what makes this safe to run over a saved mod: it fills in a
    delta imported before the block was read, and never overrules an edit.
    No stock attachment has both a block and a ``hipSpreadScale``; if one did,
    the engine would scale the block and this would not.
    """
    block = export_iw5.primary_hip_spread(data)
    if not block or any(name in d.changes for name in block):
        return
    for name, value in block.items():
        if name in known:
            d.set_change(name, Op.SET, value)


def _f32(x: float) -> float:
    """``x`` as the game stores it: rounded to a 32-bit float."""
    return struct.unpack("<f", struct.pack("<f", x))[0]


def _number(change: Any) -> bool:
    return (change is not None and isinstance(change.value, (int, float))
            and not isinstance(change.value, bool))


def _timer_scale(d: Delta) -> float:
    """The fire timer scale one copy of an attachment holds, as the exporter
    reads it: the first of the timer fields that is still multiplied, and no
    scale at all (1.0) when none is."""
    for f in FIRE_TIMER_TARGETS + LEGACY_FIRE_TIMER_TARGETS:
        c = d.changes.get(f)
        if _number(c) and c.op is Op.MUL:
            return float(c.value)
    return 1.0


def _shared_state(d: Delta, block: Mapping[str, float]) -> dict[str, tuple[Op, float]]:
    """What one gun's copy says about the part of an attachment no gun owns.

    An MW3 attachment is one asset, so its hip spread and its fire timer scale
    are one setting for every gun that takes it. Each field comes back with the
    op and value the copy stands for, gaps filled the way the exporter would
    fill them: a cone value the copy does not hold is the stock one, because
    the asset keeps all twelve or none.

    Two shapes. Any value set outright is "one fixed cone" (the stock shape).
    Multipliers and nothing set is "each gun's own cone, times a penalty", and
    the first multiplier found is the penalty for all twelve.
    """
    held = {f: d.changes[f] for f in export_iw5.HIP_SPREAD_FIELDS
            if f in block and f in d.changes}
    sets = {f: c for f, c in held.items() if _number(c) and c.op is Op.SET}
    muls = [c for c in held.values() if _number(c) and c.op is Op.MUL]
    state: dict[str, tuple[Op, float]] = {}
    if muls and not sets:
        for f in block:
            state[f] = (Op.MUL, float(muls[0].value))
    else:
        for f, stock in block.items():
            state[f] = (Op.SET, float(sets[f].value) if f in sets else float(stock))
    state["fireTime"] = (Op.MUL, _timer_scale(d))
    return state


@register
class IW5Adapter(GameAdapter):
    game_id = "iw5"
    display = "Modern Warfare 3"

    _mod_slug: str = "weaponlab"

    #: Take the core-patch route even when a mod folder would do.
    #:
    #: Which of the two routes the user asked for. Both are always open, and
    #: neither is the server choice: a core patch only ever reaches this PC,
    #: and a server ships a mod folder (export_server_package).
    #:
    #: A mod too large for a map (MOD_ASSET_LIMITS) no longer forces the core patch.
    #: The mod folder still installs and
    #: `plan()` names the maps it cannot load and asks for a confirmation,
    #: because a mod that loads everywhere except Outpost is a trade the user
    #: may want -- a server can leave Outpost out. The Model 1887's Akimbo likewise
    #: no longer forces the core patch: its create-a-class entry lives in the loose
    #: statstable beside either route, so it emits a warning instead.
    _prefer_core_patch: bool = False

    @property
    def prefer_core_patch(self) -> bool:
        return self._prefer_core_patch

    @prefer_core_patch.setter
    def prefer_core_patch(self, value: bool) -> None:
        self._prefer_core_patch = bool(value)

    # -- schema -------------------------------------------------------------

    def schema(self) -> GameSchema:
        raw = json.loads(SCHEMA_FILE.read_text("utf-8"))
        atts = self._attachment_specs()
        groups: dict[str, list[str]] = {}
        for a in atts:
            groups.setdefault(a.group or "other", []).append(a.token)
        return GameSchema(
            game_id=self.game_id,
            display=self.display,
            fields=[FieldSpec.from_json(f) for f in raw["fields"]],
            attachments=atts,
            rules=AttachmentRules(
                # MW3 allows one attachment, or two with the Attachments
                # proficiency, and never two of the same slot.
                max_count=2,
                exclusive_groups=[v for k, v in groups.items() if k in ("optic", "under")],
            ),
            proficiencies=[s.as_json() for s in self._proficiency_specs()],
            group_order=raw.get("groupOrder", []),
            categories=CATEGORIES,
        )

    def _proficiency_specs(self):
        """The proficiency table, cross-checked against the game's own perk list."""
        if getattr(self, "_prof_cache", None) is None:
            dvars = {}
            if self.paths.install:
                exe = self.paths.install / "iw5mp.exe"
                if exe.exists():
                    dvars = cached_defaults(exe, self.cache_dir,
                                            write=not getattr(self, "read_only", False))
            self._prof_cache = prof.build(self._perktable_path(), dvars)
        return self._prof_cache

    def _perktable_path(self) -> Path:
        return self.cache_dir / "tables" / "mp" / "perktable.csv"

    def categorise(self, name: str, master: Mapping[str, Any]) -> str:
        cat = _categorise(name, master)
        # Guns no multiplayer menu can offer (such as the MK12 SPR) are kept --
        # a mod may already edit them, and the edit still ships -- but placed in
        # their own category outside the normal gun groups.
        if cat in GUN_CATEGORIES:
            base = (name[:-3] if name.endswith("_mp") else name).lower()
            names = self._multiplayer_names()
            if (base not in names) if names else (base in NOT_MULTIPLAYER):
                return "notmp"
        return cat

    _mp_names: frozenset[str] | None = None

    def _multiplayer_names(self) -> frozenset[str]:
        """Every weapon name the multiplayer menus know: column 4 of the
        statstable, read from a copy already on disk and never built here,
        because this runs for every weapon on every mod load. Plutonium's copy
        adds the AK-74u and CheyTac, so where Plutonium is installed the stock
        copy is not a stand-in for it. Empty when neither is available."""
        if self._mp_names is None:
            plutonium = self.cache_dir / "plutonium_tables" / "mp" / "statstable.csv"
            stock = self.cache_dir / "tables" / "mp" / "statstable.csv"
            path = plutonium if plutonium.is_file() else (
                None if self._plutonium_code_zone() else stock if stock.is_file() else None)
            names: frozenset[str] = frozenset()
            if path is not None:
                rows = csv.reader(io.StringIO(path.read_text("utf-8", errors="replace")))
                names = frozenset(r[4].strip().lower() for r in rows if len(r) > 4 and r[4].strip())
            self._mp_names = names
        return self._mp_names

    def stock_proficiencies(self) -> dict[str, Any]:
        return prof.stock_deltas(self._proficiency_specs())

    def _attachment_specs(self) -> list[AttachmentSpec]:
        out: list[AttachmentSpec] = []
        for token, data in sorted(self._attachments().items()):
            kind = str(data.get("type", "other")).lower()
            out.append(AttachmentSpec(
                token=token,
                label=_attachment_label(token, data),
                group=ATTACHMENT_GROUPS.get(kind, "other"),
                help=_attachment_help(data),
            ))
        # Several attachments share a display name because they are the same
        # optic rebuilt for a different weapon class (acog / acogsmg). Left
        # alone the chips would be indistinguishable, so qualify the duplicates.
        seen: dict[str, list[AttachmentSpec]] = {}
        for spec in out:
            seen.setdefault(spec.label, []).append(spec)
        for label, group in seen.items():
            if len(group) < 2:
                continue
            quals = _qualifiers(label, [s.token for s in group])
            for spec, q in zip(group, quals):
                spec.label = f"{label} ({q})" if q else label
        return out

    def _attachments(self) -> dict[str, dict[str, Any]]:
        if getattr(self, "_att_cache", None) is None:
            self._ensure_stock_dump()
            out: dict[str, dict[str, Any]] = {}
            d = self.cache_dir / "dump" / "attachment"
            if d.is_dir():
                for f in sorted(d.rglob("*.json")):
                    try:
                        out[f.stem] = json.loads(f.read_text("utf-8"))
                    except (OSError, json.JSONDecodeError):
                        continue
            self._att_cache = out
        return self._att_cache

    def hydrate_project(self, weapons: dict[str, Weapon],
                        stock: Mapping[str, Weapon],
                        notices: list[str] | None = None) -> list[str]:
        """Bring an older saved project up to the current IW5 stock roster.

        Version snapshots stay immutable. The open in-memory project gains any
        newly importable stock weapons, and its editor attachment chips are
        reconciled with each weapon file's authoritative ``attachments`` list.
        This is what makes an older 1887 Akimbo edit visible as an Akimbo chip,
        while also making the partial AK-74u and CheyTac definitions available
        without inventing their absent WeaponCompleteDef fields.
        """
        added: list[str] = []
        for name, original in stock.items():
            if name not in weapons:
                weapons[name] = Weapon.from_json(original.as_json())
                added.append(name)
            else:
                # Backfill fields that were absent when a previously partial
                # weapon (e.g. Plutonium's AK-74u / Intervention) was saved,
                # without touching any values the snapshot already holds.
                existing = weapons[name]
                for field, value in original.master.items():
                    if field not in existing.master:
                        existing.master[field] = value

        attachment_defs = self._attachments()
        fields = self.schema().fields
        known = {f.name for f in fields}
        for weapon in weapons.values():
            offered = [t for t in export_iw5.attachment_tokens(
                weapon.master.get("attachments", "")) if t in attachment_defs]
            weapon.attachments = offered
            for token in offered:
                if token not in weapon.deltas:
                    weapon.deltas[token] = attachment_delta(
                        token, attachment_defs[token], fields)
                else:
                    # A delta saved before the attachment's hip spread block
                    # was imported: Akimbo's cone, which the game always had.
                    _adopt_hip_spread(weapon.deltas[token], attachment_defs[token], known)
            for token in list(weapon.deltas):
                if token not in offered:
                    weapon.deltas.pop(token, None)

        # One asset, one setting: bring every gun's copy of a shared attachment
        # to the one an install writes, then drop the timer multipliers the
        # game never applied. In that order -- the first reads the second.
        for report in self.settle_shared(weapons):
            if notices is not None and report["distinct"] > 1:
                notices.append(
                    f"{report['label']}'s hip spread and fire-time multiplier are one "
                    f"setting for every {report['label'].lower()} gun, but this version "
                    f"held {report['distinct']} different ones. The game takes only one, "
                    f"so the Lab now shows the one an install writes "
                    f"(the {report['source']}'s) on all {report['guns']} guns.")
        self._tidy_timer_scales(weapons, attachment_defs)
        return added

    # -- the part of an attachment no gun owns ---------------------------------

    def _shared_block(self, token: str) -> dict[str, float] | None:
        data = self._attachments().get(token)
        return export_iw5.primary_hip_spread(data) if data else None

    def shared_fields(self, token: str) -> frozenset[str]:
        """Delta fields that are one setting for every gun taking ``token``.

        Every MW3 attachment is a single asset, but only this much of one is
        *enforced* as shared: the hip spread an attachment brings with it, and
        that attachment's fire timer scale. Akimbo is the only stock case. The
        editor kept a copy per gun, the exporter took the first edited one, and
        four guns given four Akimbo cones all shipped with the first gun's.
        """
        block = self._shared_block(token)
        return frozenset(block) | {"fireTime"} if block else frozenset()

    def _shared_copies(self, weapons: Mapping[str, Weapon], token: str) -> list[Weapon]:
        return [w for w in weapons.values() if token in w.deltas]

    def settle_shared(self, weapons: Mapping[str, Weapon],
                      prefer: str | None = None) -> list[dict[str, Any]]:
        """Make every gun's copy of a shared attachment say the same thing.

        ``prefer`` names the gun whose copy was just edited and so wins.
        Without one the winner is the copy the exporter would pick -- the first
        that differs from stock -- so what the editor shows is what an install
        of the same weapons writes.

        Returns one report per shared attachment: how many guns carry it, how
        many different settings they held before, and whose was taken.
        """
        reports: list[dict[str, Any]] = []
        fields = self.schema().fields
        known = {f.name for f in fields}
        for token, data in self._attachments().items():
            block = export_iw5.primary_hip_spread(data)
            copies = self._shared_copies(weapons, token) if block else []
            if not copies:
                continue
            stock_state = _shared_state(attachment_delta(token, data, fields), block)
            states = [_shared_state(w.deltas[token], block) for w in copies]
            source = next((i for i, w in enumerate(copies) if w.name == prefer), None)
            if source is None:
                source = next((i for i, s in enumerate(states) if s != stock_state), 0)
            chosen = states[source]
            distinct: list[dict[str, tuple[Op, float]]] = []
            for s in states:
                if s not in distinct:
                    distinct.append(s)
            for w in copies:
                d = w.deltas[token]
                for f, (op, value) in chosen.items():
                    if f not in known:
                        continue
                    if f == "fireTime" and value == 1.0 and stock_state[f][1] == 1.0:
                        d.clear(f)
                    else:
                        d.set_change(f, op, value)
                for f in LEGACY_FIRE_TIMER_TARGETS:
                    c = d.changes.get(f)
                    if c is not None and c.op is Op.MUL:
                        d.clear(f)
            reports.append({
                "token": token, "label": _attachment_label(token, data),
                "guns": len(copies), "distinct": len(distinct),
                "source": copies[source].display or copies[source].name,
            })
        return reports

    def shared_info(self, weapons: Mapping[str, Weapon], token: str) -> dict[str, Any] | None:
        """The shared setting as the editor shows it, read off any one copy."""
        block = self._shared_block(token)
        copies = self._shared_copies(weapons, token) if block else []
        if not copies:
            return None
        state = _shared_state(copies[0].deltas[token], block)
        op, value = state[export_iw5.HIP_SPREAD_FIELDS[0]]
        return {
            "token": token,
            "label": _attachment_label(token, self._attachments()[token]),
            "guns": len(copies),
            "mode": "scaled" if op is Op.MUL else "fixed",
            "penalty": value if op is Op.MUL else None,
            "timerScale": state["fireTime"][1],
            "fields": sorted(block),
        }

    def set_shared(self, weapons: Mapping[str, Weapon], token: str, weapon: str,
                   field: str, op: str, value: Any) -> str:
        """One edit to a shared field, made on one gun and applied to all.

        Returns the sentence the editor shows, so nobody changes twelve guns
        believing they changed one. Raises ``ValueError`` for an edit the asset
        cannot hold.
        """
        block = self._shared_block(token)
        w = weapons.get(weapon)
        if not block or w is None or token not in w.deltas:
            raise ValueError(f"{weapon!r} has no {token!r} attachment")
        info = self.shared_info(weapons, token)
        label, guns = info["label"], info["guns"]
        d = w.deltas[token]
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError(f"{field}: {value!r} is not a number")
        if field == "fireTime":
            if Op(op) is not Op.MUL or not float(value) > 0:
                raise ValueError(
                    f"{label} multiplies the fire time; give the multiplier (stock is "
                    f"{_timer_scale(attachment_delta(token, self._attachments()[token], self.schema().fields)):g}).")
            d.set_change("fireTime", Op.MUL, float(value))
            what = f"fire-time multiplier (now x{float(value):g})"
        else:
            if info["mode"] == "scaled":
                raise ValueError(
                    f"{label} is set to 'each gun keeps its own cone x {info['penalty']:g}', "
                    f"so this value comes from the gun's own hip spread. Change the bare "
                    f"gun's spread, or the {label} penalty, instead.")
            if Op(op) is not Op.SET:
                raise ValueError(
                    f"{label} puts its own value in place of the gun's {field}; "
                    "give the value itself, not an offset.")
            d.set_change(field, Op.SET, float(value))
            what = "hip spread"
        self.settle_shared(weapons, prefer=weapon)
        return (f"{label}'s {what} is one setting shared by all {guns} "
                f"{label.lower()} guns. This change applies to every one of them.")

    def clear_shared(self, weapons: Mapping[str, Weapon], token: str, weapon: str,
                     field: str) -> str:
        """Take a shared field back to what the stock attachment says."""
        data = self._attachments().get(token)
        block = self._shared_block(token)
        if not block or data is None:
            raise ValueError(f"{token!r} has no shared settings")
        stock = _shared_state(attachment_delta(token, data, self.schema().fields), block)
        info = self.shared_info(weapons, token)
        if field != "fireTime" and info and info["mode"] == "scaled":
            raise ValueError(
                f"{info['label']} is set to 'each gun keeps its own cone', so there is "
                f"no {info['label']} value of {field} to reset.")
        op, value = stock[field]
        return self.set_shared(weapons, token, weapon, field, op.value, value)

    def set_spread_mode(self, weapons: Mapping[str, Weapon], token: str, mode: str,
                        scale: float | None = None) -> str:
        """Switch how a shared attachment decides hip spread, on every gun.

        ``fixed``   one cone for every gun: the attachment's own block, back at
                    its stock values (what the game ships).
        ``scaled``  no block; each gun fires into its own hip spread times
                    ``scale``, through the attachment's ``hipSpreadScale``. The
                    engine multiplies all twelve values, so the penalty also
                    scales the bloom per shot and the recovery.
        """
        block = self._shared_block(token)
        copies = self._shared_copies(weapons, token) if block else []
        if not copies:
            raise ValueError(f"no gun in this mod takes {token!r}")
        label = _attachment_label(token, self._attachments()[token])
        known = {f.name for f in self.schema().fields}
        if mode == "scaled":
            k = float(scale if scale is not None else 1.0)
            # 0 is the engine's "no scale": it would leave the gun's own cone
            # untouched, which is what 1 says without the ambiguity.
            if not 0.05 <= k <= 10.0:
                raise ValueError(f"the {label} penalty has to be between 0.05 and 10 (got {k:g})")
            state = {f: (Op.MUL, k) for f in block}
            said = f"its own hip spread x {k:g}"
        elif mode == "fixed":
            state = {f: (Op.SET, float(v)) for f, v in block.items()}
            said = (f"one fixed cone, back at stock ({block.get('hipSpreadStandMin', 0):g} to "
                    f"{block.get('hipSpreadMax', 0):g} standing)")
        else:
            raise ValueError(f"unknown hip spread mode {mode!r}")
        for w in copies:
            d = w.deltas[token]
            for f, (op, value) in state.items():
                if f in known:
                    d.set_change(f, op, value)
        return (f"{label} hip spread is one setting for all {len(copies)} {label.lower()} "
                f"guns: every one of them now fires into {said}.")

    def dual_wield(self, weapon: Weapon, attachments: Sequence[str],
                   stats: dict[str, Any]) -> dict[str, Any] | None:
        """Rewrite composed timers to what the engine reads while dual wielding.

        With the gun held two at a time ``fireTime`` is never read. The fire
        accessor (``0x432db0``) returns ``fireTimeAkimbo`` and
        ``fireDelayAkimbo``, multiplies the fire time alone by the attachments'
        ``fireTimersScale`` and truncates to whole milliseconds; a bolt action
        then waits ``rechamberTimeOneHandedAkimbo``, unscaled (``0x428840``).
        Each hand has a timer of its own, so these are *per hand*.

        ``stats`` is changed in place -- ``fireTime``, ``fireDelay`` and the
        rechamber fields come to mean what the game does with this variant, so
        every chart and rate built on them is right without knowing about
        Akimbo. Returns what was done, or None when this is not dual wielded.
        """
        if DUAL_WIELD_TOKEN not in attachments or DUAL_WIELD_TOKEN not in weapon.deltas:
            return None
        base = stats.get("fireTimeAkimbo")
        if not isinstance(base, (int, float)) or isinstance(base, bool):
            return None
        # The engine holds each scale, and their running product, as a 32-bit
        # float, and that is what decides which side of a whole millisecond a
        # product lands on: 10 ms x 0.7 is 6 there, because 0.7 is held as
        # 0.69999999, and 7 in doubles that were never narrowed.
        scale = 1.0
        for token in attachments:
            d = weapon.deltas.get(token)
            c = d.changes.get("fireTime") if d else None
            if _number(c) and c.op is Op.MUL:
                scale = _f32(scale * _f32(float(c.value)))
        base_ms = int(round(float(base) * 1000.0))
        hand_ms = int(base_ms * scale)              # cvttsd2si: toward zero
        stats["fireTime"] = hand_ms / 1000.0
        moved = ["fireTime"]
        field_map = {"fireTime": "fireTimeAkimbo"}
        for src, dst in (("fireDelayAkimbo", "fireDelay"),
                         ("rechamberTimeOneHandedAkimbo", "rechamberTime"),
                         ("rechamberBoltTimeAkimbo", "rechamberBoltTime")):
            if src in stats and dst in stats:
                stats[dst] = stats[src]
                moved.append(dst)
                field_map[dst] = src
        # Reload / handling akimbo timers: only copy when the weapon actually
        # defines a positive akimbo value (many guns leave unused *Akimbo slots
        # at 0.0, where the engine falls back to the single-hand timer).
        for src, dst in (("reloadTimeAkimbo", "reloadTime"),
                         ("reloadEmptyTimeAkimbo", "reloadEmptyTime"),
                         ("reloadAddTimeAkimbo", "reloadAddTime"),
                         ("raiseTimeAkimbo", "raiseTime"),
                         ("dropTimeAkimbo", "dropTime"),
                         ("quickRaiseTimeAkimbo", "quickRaiseTime"),
                         ("quickDropTimeAkimbo", "quickDropTime"),
                         ("firstRaiseTimeAkimbo", "firstRaiseTime"),
                         ("sprintInTimeAkimbo", "sprintInTime"),
                         ("sprintOutTimeAkimbo", "sprintOutTime")):
            val = stats.get(src)
            if (dst in stats and isinstance(val, (int, float))
                    and not isinstance(val, bool) and float(val) > 0.0):
                stats[dst] = val
                moved.append(dst)
                field_map[dst] = src
        return {"token": DUAL_WIELD_TOKEN, "scale": scale, "baseMs": base_ms,
                "perHandMs": hand_ms, "fireTimeField": "fireTimeAkimbo",
                "fields": moved, "fieldMap": field_map}

    def _tidy_timer_scales(self, weapons: Mapping[str, Weapon],
                           attachment_defs: Mapping[str, Mapping[str, Any]]) -> None:
        """Drop the fire timer multipliers the game never applied.

        ``fireTimersScale`` used to be imported onto ``fireDelay`` and
        ``rechamberTime`` as well as ``fireTime``. A delta saved then still
        carries them, and left alone they would show against a freshly imported
        stock as edits nobody made. Where a copy kept one of those and lost its
        ``fireTime`` multiplier, the scale moves to ``fireTime`` first: that is
        the value the exporter was reading it back from, so the asset an
        install writes does not change.
        """
        for w in weapons.values():
            for token, d in w.deltas.items():
                if token not in attachment_defs:
                    continue
                scale = _timer_scale(d)
                legacy = [f for f in LEGACY_FIRE_TIMER_TARGETS
                          if _number(d.changes.get(f)) and d.changes[f].op is Op.MUL
                          and float(d.changes[f].value) == scale]
                if not legacy:
                    continue
                if "fireTime" not in d.changes and scale != 1.0:
                    d.set_change("fireTime", Op.MUL, scale)
                for f in legacy:
                    d.clear(f)

    def weapon_presets(self, weapon: Weapon) -> list[dict[str, Any]]:
        """Editor actions that are valid for one specific IW5 weapon."""
        # This preset is intentionally not inferred from the presence of an
        # ``akimbo`` attachment. Other weapons need their own proven hand
        # animations, timers and sounds before they can join this allowlist.
        if weapon.name != MODEL1887_AKIMBO_WEAPON:
            return []
        enabled = "akimbo" in export_iw5.attachment_tokens(
            weapon.master.get("attachments", ""))
        return [{
            "id": "model1887_akimbo",
            "label": "Model 1887 Akimbo",
            "enabled": enabled,
            "enableLabel": "Enable Akimbo",
            "disableLabel": "Remove Akimbo",
            "help": (
                "Adds Akimbo to the Model 1887 and applies the owner-tested "
                "animation, timing, sound and dual-wield compatibility fields. "
                "The install also updates mp/statstable.csv so Create a Class "
                "can offer it."
            ),
        }]

    def preset_for_master_edit(self, weapon: Weapon, field: str,
                               value: Any) -> tuple[str, bool] | None:
        """Treat the 1887 dual-wield flag as the complete Akimbo control."""
        if weapon.name == MODEL1887_AKIMBO_WEAPON and field == "noDualWield":
            return "model1887_akimbo", not bool(value)
        return None

    def apply_weapon_preset(self, weapon: Weapon, preset: str, enabled: bool,
                            stock: Weapon) -> None:
        """Apply or remove one validated weapon compatibility preset."""
        if preset != "model1887_akimbo" or weapon.name != MODEL1887_AKIMBO_WEAPON:
            raise ValueError(f"{preset!r} is not available for {weapon.name!r}")

        tokens = export_iw5.attachment_tokens(weapon.master.get("attachments", ""))
        if enabled:
            if "akimbo" not in tokens:
                tokens.append("akimbo")
            weapon.master.update(MODEL1887_AKIMBO_PRESET)
        else:
            tokens = [t for t in tokens if t != "akimbo"]
            for field in MODEL1887_AKIMBO_PRESET:
                if field in stock.master:
                    weapon.master[field] = stock.master[field]
                else:
                    weapon.master.pop(field, None)
        weapon.master["attachments"] = " ".join(tokens)

        weapon.attachments = list(tokens)
        if enabled:
            data = self._attachments().get("akimbo")
            if data is None:
                raise ValueError("the imported IW5 attachment table has no akimbo entry")
            weapon.deltas["akimbo"] = attachment_delta(
                "akimbo", data, self.schema().fields)
        else:
            weapon.deltas.pop("akimbo", None)

    # -- reading ---------------------------------------------------------------

    _PREFERRED_ZONE_LANGS = (
        "english", "englishuk", "french", "german", "spanish",
        "italian", "russian", "polish", "japanese", "portuguese", "czech",
    )

    def zone_dir(self) -> Path:
        if not self.paths.install:
            raise FileNotFoundError("Modern Warfare 3 install folder is not configured")
        base = self.paths.install / "zone"
        if base.is_dir():
            candidates: list[Path] = []
            seen: set[str] = set()
            for lang in self._PREFERRED_ZONE_LANGS:
                p = base / lang
                if p.is_dir():
                    seen.add(p.name.casefold())
                    candidates.append(p)
            try:
                extras = sorted(
                    (c for c in base.iterdir()
                     if c.is_dir() and c.name.casefold() not in seen
                     and c.name.casefold() != "dlc"),
                    key=lambda p: p.name.casefold(),
                )
            except OSError:
                extras = []
            candidates.extend(extras)
            # Prefer a language folder that actually holds the MP retail zones,
            # so an empty zone/english beside a populated non-English zone folder
            # never shadows the real install.
            for cand in candidates:
                if (cand / "common_mp.ff").is_file() or (cand / "patch_mp.ff").is_file():
                    return cand
            if candidates:
                return candidates[0]
        return base / "english"

    def source_files(self) -> Sequence[Path]:
        try:
            d = self.zone_dir()
        except FileNotFoundError:
            return []
        return [self._stock_zone_source(d / "common_mp.ff"),
                self._stock_zone_source(d / "patch_mp.ff")]

    def _stock_zone_source(self, live_zone: Path) -> Path:
        """Use the recorded retail backup while our core patch is installed.

        A core-patch install deliberately replaces the MP zones. Treating
        that live file as an import source would make the mod redefine itself
        as stock on the next restart: genuine edits vanish from Changes and
        exporter normalization appears as fake edits. The install ledger
        already names the hash-verified original, so it remains authoritative
        until Uninstall restores it.
        """
        ledger = self.workspace / "installed.json"
        try:
            entries = json.loads(ledger.read_text("utf-8")).get("entries", [])
        except (OSError, json.JSONDecodeError, AttributeError):
            return live_zone
        live_key = str(live_zone.resolve()).casefold()
        for entry in entries:
            if (not isinstance(entry, Mapping)
                    or entry.get("game") != self.game_id
                    or entry.get("method") != "core_patch"):
                continue
            backups = entry.get("backups") or {}
            if isinstance(backups, Mapping):
                for target, saved in backups.items():
                    try:
                        if str(Path(target).resolve()).casefold() == live_key:
                            return self._named_stock_zone(Path(saved), live_zone.name)
                    except (OSError, TypeError):
                        continue
            # Never fall through to the installed, modified patch. A missing
            # sentinel makes check() and import_stock() fail visibly instead.
            # Older installs replaced only patch_mp; their common_mp is stock.
            # Installs that did not edit Plutonium weapons leave plutonium_common_mp stock.
            if live_zone.name in ("common_mp.ff", "plutonium_common_mp.ff") and not any(
                    str(Path(target).resolve()).casefold() == live_key
                    for target in entry.get("written", [])):
                return live_zone
            return self.workspace / "backups" / "iw5" / ("MISSING-retail-" + live_zone.name)
        return live_zone

    def _named_stock_zone(self, source: Path, zone_name: str) -> Path:
        """Copy a flattened backup to the filename OAT verifies internally."""
        root = self.cache_dir / "stock-source"
        alias = root / zone_name
        marker = root / (zone_name + ".source")
        try:
            stat = source.stat()
            key = f"{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}"
        except OSError:
            return source
        try:
            current = marker.read_text("utf-8")
        except OSError:
            current = ""
        if current != key or not alias.is_file():
            if getattr(self, "read_only", False):
                # A reader copies nothing. The name handed back does not exist,
                # so the stock fingerprint reads "missing", no parse cache
                # answers to it, and the session says stock was not read
                # instead of reading a copy that is no longer the backup's.
                return root / ("NOT-CURRENT-" + zone_name)
            root.mkdir(parents=True, exist_ok=True)
            temp = root / (zone_name + ".tmp")
            shutil.copy2(source, temp)
            temp.replace(alias)
            marker.write_text(key, encoding="utf-8")
        return alias

    def plutonium_zone(self) -> Path | None:
        """Plutonium's own common zone, using the recorded backup while core-patched."""
        if not self.paths.storage:
            return None
        live = self.paths.storage / "zone" / "plutonium_common_mp.ff"
        resolved = self._stock_zone_source(live)
        if resolved.exists():
            return resolved
        # Preserve missing-backup sentinels so a deleted backup never falls through.
        if resolved.name.startswith("MISSING-retail-") and live.exists():
            return resolved
        return None

    def stock_cache_key(self) -> str:
        base = super().stock_cache_key()
        p = self.plutonium_zone()
        if p is None:
            return base
        try:
            st = p.stat()
            extra = f"{p}:{st.st_size}:{int(st.st_mtime)}:full-v1"
        except OSError:
            extra = f"{p}:missing"
        return hashlib.sha256(f"{base}|{extra}".encode()).hexdigest()[:16]

    def _plutonium_cache_key(self, zone: Path) -> str:
        st = zone.stat()
        return f"{st.st_size}:{int(st.st_mtime)}:full-v1"

    def _wrapped_plutonium_common(self) -> Path | None:
        """Cached v1/zlib decrypted copy of ``plutonium_common_mp.ff`` for OAT."""
        zone = self.plutonium_zone()
        if zone is None:
            return None
        key = self._plutonium_cache_key(zone)
        root = self.cache_dir / "plutonium_zones"
        marker = root / ".key"
        dest = root / zone.name
        if (dest.is_file() and marker.is_file()
                and marker.read_text("utf-8").strip() == key):
            return dest
        if getattr(self, "read_only", False):
            return dest if dest.is_file() else None
        zonepeek.rewrap_plutonium_fastfile(zone, dest, decrypt=True)
        marker.write_text(key, encoding="utf-8")
        return dest

    def _plutonium_extra_loads(self, weapon_files: Mapping[str, Any],
                               attachment_files: Mapping[str, Any]) -> list[Path]:
        """Extra OAT ``--load`` zones needed when linking Plutonium-added guns."""
        needs_pluto = (
            any(n in zonepeek.PLUTONIUM_WEAPONS for n in weapon_files)
            or any(n in zonepeek.PLUTONIUM_ATTACHMENTS for n in attachment_files)
        )
        if not needs_pluto:
            return []
        wrapped = self._wrapped_plutonium_common()
        if wrapped is None:
            raise OatError(
                "This mod edits Plutonium's AK-74u or Intervention, which requires "
                "Plutonium's storage/iw5/zone/plutonium_common_mp.ff to link."
            )
        return [wrapped]

    def _extract_plutonium_weapons(self, dump_root: Path, note) -> None:
        """Add the two weapons (and scopes) Plutonium ships outside retail zones.

        Plutonium's ``plutonium_common_mp.ff`` uses v2000/zstd with XOR-masked
        techset and WeaponCompleteDef headers. Rewrapping and unmasking those
        headers lets OpenAssetTools dump full 772-field weapon files plus the
        two CheyTac scope attachments natively. Falls back to partial
        ``WeaponDef`` extraction if OAT cannot dump a future Plutonium format.
        """
        p = self.plutonium_zone()
        if p is None:
            return
        wdir = dump_root / "weapons"
        adir = dump_root / "attachment"
        key = self._plutonium_cache_key(p)
        try:
            wrapped = self._wrapped_plutonium_common()
            if wrapped is not None:
                pdump = self.cache_dir / "plutonium_dump"
                pmarker = pdump / ".key"
                if not (pmarker.is_file()
                        and pmarker.read_text("utf-8").strip() == key
                        and (pdump / "weapons").is_dir()):
                    shutil.rmtree(pdump, ignore_errors=True)
                    dump_zones([wrapped], pdump, assets="weapon,attachment")
                    pmarker.write_text(key, encoding="utf-8")
                pwdir = pdump / "weapons"
                padir = pdump / "attachment"
                copied_weapons = 0
                if pwdir.is_dir():
                    wdir.mkdir(parents=True, exist_ok=True)
                    for wf in sorted(pwdir.iterdir()):
                        if wf.is_file():
                            shutil.copy2(wf, wdir / wf.name)
                            copied_weapons += 1
                if padir.is_dir():
                    adir.mkdir(parents=True, exist_ok=True)
                    for af in sorted(padir.iterdir()):
                        # Never overwrite retail attachments; copy only Plutonium-exclusive ones.
                        if af.is_file() and not (adir / af.name).exists():
                            shutil.copy2(af, adir / af.name)
                if copied_weapons:
                    (dump_root / ".plutonium_key").write_text(key, encoding="utf-8")
                    note(f"Read {copied_weapons} full Plutonium-added weapons from {p.name}")
                    return
        except Exception as exc:            # noqa: BLE001 - fall back to partial read
            note(f"Full dump of {p.name} failed ({exc}); falling back to partial read")
        try:
            found = zonepeek.read_weapons(p)
        except Exception as exc:            # noqa: BLE001 - never block the import
            note(f"Could not read Plutonium's zone ({exc})")
            return
        if not found:
            return
        wdir.mkdir(parents=True, exist_ok=True)
        for name, stats in found.items():
            (wdir / name).write_text(zonepeek.as_weaponfile(stats), encoding="utf-8")
        note(f"Read {len(found)} Plutonium-added weapons from {p.name}")

    def _source_fingerprint(self) -> dict[str, dict[str, Any]]:
        """The bytes the stock dump has to come from: each source zone's sha256.

        Keyed by zone name, not path, on purpose. While a core patch is
        installed `source_files()` names the retail backup's alias; after
        Uninstall it names the restored live file. Both are copy2 copies of the
        same retail file, so a path-keyed check would re-unpack for minutes on
        every install and uninstall for nothing.
        """
        out: dict[str, dict[str, Any]] = {}
        for zone in self.source_files():
            try:
                st = zone.stat()
            except OSError as exc:
                raise OatError(
                    f"Weapon Lab reads stock values from {zone}, and it is missing. "
                    "Nothing will be built until the retail file is back; the "
                    "install's backup is under the workspace's backups/iw5 folder."
                ) from exc
            memo = (str(zone.resolve()), st.st_size, st.st_mtime_ns)
            digest = _ZONE_DIGESTS.get(memo)
            if digest is None:
                h = hashlib.sha256()
                with open(zone, "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                digest = _ZONE_DIGESTS[memo] = h.hexdigest()
            out[zone.name] = {"size": st.st_size, "sha256": digest}
        return out

    def _dump_matches(self, fingerprint: Mapping[str, Any]) -> bool:
        """Whether the stock dump on disk was unpacked from exactly these zones."""
        dump_root = self.cache_dir / "dump"
        try:
            recorded = json.loads((dump_root / STOCK_SOURCE_MARKER).read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            recorded = None
        if recorded is not None:
            return recorded == fingerprint
        # A dump from before the marker carries only the path-keyed `.key`.
        # Adopt it when that key names exactly today's sources -- the trust the
        # old check gave it -- and record the bytes from now on.
        try:
            key = (dump_root / ".key").read_text("utf-8").strip()
        except OSError:
            return False
        if key != super().stock_cache_key() or not (dump_root / "weapons").is_dir():
            return False
        if not getattr(self, "read_only", False):       # a reader adopts it and records nothing
            (dump_root / STOCK_SOURCE_MARKER).write_text(
                json.dumps(dict(fingerprint), indent=1, sort_keys=True), encoding="utf-8")
        return True

    def _ensure_stock_dump(self) -> None:
        """Re-unpack the stock dump unless it came from today's source zones.

        `source_files()` already answers "where is retail" -- the recorded
        backup while a core patch is installed, a MISSING path (which
        `_source_fingerprint` refuses) when that backup is gone. This holds
        every reader of the dump to that answer instead of trusting whichever
        process wrote the dump.
        """
        if not self.source_files():
            return  # no game configured: nothing to compare, nothing to read
        with _STOCK_DUMP_LOCK:
            fingerprint = self._source_fingerprint()
            if not self._dump_matches(fingerprint):
                if getattr(self, "read_only", False):
                    raise ReadOnlyAdapter(
                        f"the unpacked stock files under {self.cache_dir / 'dump'} are not "
                        "from the game files as they are now, and a read-only session does "
                        "not unpack them again. Open that workspace in Weapon Lab once.")
                self._unpack_stock(fingerprint)
            elif not getattr(self, "read_only", False):
                p = self.plutonium_zone()
                dump_root = self.cache_dir / "dump"
                marker = dump_root / ".plutonium_key"
                if p is not None:
                    want = self._plutonium_cache_key(p)
                    if not (marker.is_file() and marker.read_text("utf-8").strip() == want):
                        self._extract_plutonium_weapons(dump_root, lambda *_: None)
                        self._stock_cache = None
                        self._att_cache = None

    def _unpack_stock(self, fingerprint: Mapping[str, Any], note=None) -> None:
        """Unpack the source zones into a fresh dump, then swap it in whole.

        Built beside the live dump and renamed into place, so no reader ever
        sees half of one dump and half of another.
        """
        note = note or (lambda *_: None)
        live = self.cache_dir / "dump"
        fresh = self.cache_dir / "dump.fresh"
        stale = self.cache_dir / "dump.stale"
        for d in (fresh, stale):
            if d.exists():
                shutil.rmtree(d)
        dump_zones(list(self.source_files()), fresh, progress=lambda m: note(m))
        # The perk table -- which defines the weapon proficiencies -- lives
        # in code_post_gfx_mp rather than with the weapons.
        code_zone = self.zone_dir() / "code_post_gfx_mp.ff"
        if code_zone.exists():
            note("Unpacking the perk table…")
            try:
                dump_zones([code_zone], self.cache_dir / "tables",
                           assets="stringtable", progress=lambda m: note(m))
            except OatError:
                pass  # proficiencies fall back to the built-in list
        self._extract_plutonium_weapons(fresh, note)
        if self._source_fingerprint() != dict(fingerprint):
            shutil.rmtree(fresh, ignore_errors=True)
            raise OatError("MW3's zone files changed while Weapon Lab was reading them. "
                           "Nothing was changed; try again.")
        (fresh / ".key").write_text(super().stock_cache_key(), encoding="utf-8")
        (fresh / STOCK_SOURCE_MARKER).write_text(
            json.dumps(dict(fingerprint), indent=1, sort_keys=True), encoding="utf-8")
        try:
            if live.exists():
                live.rename(stale)
            fresh.rename(live)
        except OSError as exc:
            if stale.exists() and not live.exists():
                stale.rename(live)
            raise OatError(f"Could not replace the stock weapon cache ({exc}). "
                           "Close anything holding files under cache/iw5/dump and "
                           "try again.") from exc
        shutil.rmtree(stale, ignore_errors=True)
        self._stock_cache = None
        self._att_cache = None
        self._prof_cache = None

    def import_stock(self, progress: Progress | None = None) -> dict[str, Weapon]:
        def note(msg: str, done: int = 0, total: int = 0) -> None:
            if progress:
                progress.update(msg, done, total)

        dump_root = self.cache_dir / "dump"
        zones = list(self.source_files())
        missing = [p for p in zones if not p.exists()]
        if missing:
            raise FileNotFoundError(
                "Modern Warfare 3 stock zones are missing: "
                + ", ".join(str(p) for p in missing)
            )
        # Keyed on the *game* zones' bytes only: Plutonium's zone is part of
        # the import but not of this dump, and re-running a multi-minute OAT
        # unpack because Plutonium updated would be pure waste.
        with _STOCK_DUMP_LOCK:
            fingerprint = self._source_fingerprint()
            if not self._dump_matches(fingerprint):
                note("Unpacking weapon assets from the game (one-off)…")
                self._unpack_stock(fingerprint, note)
            self._att_cache = None
            self._prof_cache = None
            self._stock_cache = None
            self._extract_plutonium_weapons(dump_root, note)

        wdir = dump_root / "weapons"
        files = {f.name: f for f in sorted(wdir.iterdir())} if wdir.is_dir() else {}
        if not files:
            raise FileNotFoundError(f"No weapon files were produced under {dump_root}")

        fields = self.schema().fields
        types = {f.name: f.type for f in fields}
        attachments = self._attachments()
        deltas = {tok: attachment_delta(tok, data, fields)
                  for tok, data in attachments.items()}

        note("Reading weapon files", 0, len(files))
        weapons: dict[str, Weapon] = {}
        for i, (name, path) in enumerate(files.items()):
            if i % 25 == 0:
                note("Reading weapon files", i, len(files))
            try:
                wf = WeaponFile.load(path)
            except Exception:
                continue
            accepted = _accepted_attachments(wf, attachments)
            w = Weapon(
                name=name,
                display=_pretty(name),
                category=self.categorise(name, wf),
                master=wf.typed(types),
                attachments=accepted,
                # MW3 states its attachment effects outright, so they are copied
                # in rather than inferred from a table of pre-built variants.
                deltas={t: _clone(deltas[t]) for t in accepted if t in deltas},
            )
            weapons[name] = w
        note(f"Imported {len(weapons)} weapons and {len(attachments)} attachments",
             len(files), len(files))
        return weapons

    # -- writing ------------------------------------------------------------------

    def render(self, weapons: Mapping[str, Weapon],
               rules: AttachmentRules) -> dict[str, bytes]:
        """MW3 stores one file per gun, so only the bare weapon is written.

        Attachment effects live in the attachment assets, and those are built
        by :meth:`render_attachments`, not here: an edited delta goes back into
        its asset as scales, add-ons and the hip spread block, and whatever the
        asset has no slot for is reported in the plan as chart-only.
        """
        stock = self._stock_files()
        out: dict[str, bytes] = {}
        for w in weapons.values():
            base = stock.get(w.name)
            if base is None:
                continue
            # Plutonium supplies the AK-74u and CheyTac as partial weapon defs.
            # They are useful in the editor and statstable, but cannot be fed
            # back to OAT: absent infostring values become empty keys and the
            # linker rejects the weapon. Keep them out of the export until a
            # complete WeaponCompleteDef source is available.
            if not base.get("fireTime", "") or not base.get("clipSize", ""):
                continue
            # Time fields in the text the linker turns into the millisecond meant
            # (weaponfile.millisecond_text): the plain spelling loses one on 21
            # values from 1 to 3000 ms.
            edited = base.apply({k: v for k, v in w.master.items() if k in base},
                                ms_fields=millisecond_fields(self.game_id))
            if edited.dumps() == base.dumps():
                continue
            out[w.name] = _repair_overrides(edited).dumps().encode("utf-8")
        return out

    def _partial_weapon_edits(self, weapons: Mapping[str, Weapon]) -> list[str]:
        """Incomplete Plutonium weapons carrying real editor-side changes."""
        types = {field.name: field.type for field in self.schema().fields}
        changed: list[str] = []
        for name, weapon in weapons.items():
            base = self._stock_files().get(name)
            if base is None or (base.get("fireTime", "") and base.get("clipSize", "")):
                continue
            stock = base.typed(types)
            if any(stock.get(field) != value for field, value in weapon.master.items()
                   if field in base):
                changed.append(name)
        return sorted(changed)

    def _plutonium_in_place_diffs(
        self,
        weapons: Mapping[str, Weapon],
        atts: "export_iw5.AttachmentExport",
    ) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], list[str]]:
        """Changed fields on Plutonium weapons/scopes for in-place Core Patching.

        Returns ``(weapon_edits, attachment_edits, unpatchable)``. Scalar, enum,
        bool, millisecond, hit-location, and attachment scale edits patch cleanly
        in-place inside ``plutonium_common_mp.ff`` (0 extra asset-pool entries);
        variable-length string/list edits (such as ``attachments``) are reported
        in ``unpatchable``.
        """
        types = {field.name: field.type for field in self.schema().fields}
        stock_files = self._stock_files()
        stock_atts = self._attachments()
        weapon_edits: dict[str, dict[str, Any]] = {}
        attachment_edits: dict[str, dict[str, Any]] = {}
        unpatchable: list[str] = []

        for name in zonepeek.PLUTONIUM_WEAPONS:
            weapon = weapons.get(name)
            base = stock_files.get(name)
            if weapon is None or base is None:
                continue
            if not base.get("fireTime", "") or not base.get("clipSize", ""):
                continue
            stock_typed = base.typed(types)
            diffs: dict[str, Any] = {}
            for field, value in weapon.master.items():
                if field not in base:
                    continue
                if stock_typed.get(field) == value:
                    continue
                if zonepeek.in_place_patchable_weapon_field(field):
                    diffs[field] = value
                else:
                    unpatchable.append(f"{name}.{field}")
            if diffs:
                weapon_edits[name] = diffs

        for aname in zonepeek.PLUTONIUM_ATTACHMENTS:
            raw = atts.files.get(aname)
            stock_a = stock_atts.get(aname)
            if raw is None or stock_a is None:
                continue
            try:
                edited_a = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            adiffs: dict[str, Any] = {}
            for key, val in edited_a.items():
                if stock_a.get(key) == val:
                    continue
                if key in zonepeek.ATTACHMENT_SCALE_OFFSETS or key in zonepeek.ATTACHMENT_BOOL_OFFSETS:
                    adiffs[key] = val
                else:
                    unpatchable.append(f"{aname}.{key}")
            if adiffs:
                attachment_edits[aname] = adiffs

        return weapon_edits, attachment_edits, sorted(unpatchable)

    def render_attachments(self, weapons: Mapping[str, Weapon]) -> "export_iw5.AttachmentExport":
        """The attachment assets this project's edits imply."""
        return export_iw5.render_attachments(
            weapons, self._attachments(),
            scale_targets=SCALE_TARGETS, addon_targets=ADDON_TARGETS,
            identity=IDENTITY, default_identity=DEFAULT_IDENTITY,
        )

    def mod_asset_count(self, weapons: Mapping[str, Weapon], changed: Mapping[str, bytes],
                        attachment_files: Mapping[str, bytes]) -> int:
        """Concrete assets the mod-folder build puts in mod.ff: what a map's
        asset limit (MOD_ASSET_LIMITS) is measured in.

        build_fastfile keeps every weapon it is given, and every attachment
        those weapons name, as real assets ("a weapon binds its attachments at
        load time"); everything else goes in as a reference, which costs the
        engine nothing. Verified against multi-weapon manifests: weapon and
        attachment counts match every manifest entry.
        """
        defs = self._attachments()
        bound = set(attachment_files)
        for name in changed:
            weapon = weapons.get(name)
            if weapon is not None:
                bound.update(t for t in export_iw5.attachment_tokens(
                    weapon.master.get("attachments", "")) if t in defs)
        return len(changed) + len(bound)

    def render_statstable(self, weapons: Mapping[str, Weapon]) -> "export_iw5.StatstableExport":
        """The ``mp/statstable.csv`` this project's attachment-list edits imply.

        The create-a-class menu and the bots both read a gun's offered
        attachments from this table, so a weapon given ``akimbo`` in its weapon
        file stays out of every class until its row says so too. Nothing is
        read, and nothing shipped, when no weapon's list changed.
        """
        stock = {n: wf.get("attachments", "") for n, wf in self._stock_files().items()}
        edited = {
            n: w for n, w in weapons.items()
            if n in stock and export_iw5.attachment_tokens(w.master.get("attachments", stock[n]))
            != export_iw5.attachment_tokens(stock[n])
        }
        if not edited:
            return export_iw5.StatstableExport()
        base, _source = self.statstable_base()
        return export_iw5.render_statstable(edited, stock, base, self._menu_attachments())

    def statstable_base(self) -> tuple[bytes, str]:
        """The statstable the game uses, and which fastfile it came from.

        Plutonium ships its own copy in ``plutonium_code_post_gfx_mp.ff``: the
        stock 125 rows unchanged, plus the AK-74u and the CheyTac. A mod table
        built from the stock copy would take both guns out of every menu, so
        where Plutonium's zone exists its copy is the base, and failing to read
        it is an error rather than a quiet fallback to stock.
        """
        zone = self._plutonium_code_zone()
        if zone is None:
            path = self.cache_dir / "tables" / "mp" / "statstable.csv"
            if not path.is_file():
                raise OatError("The game's statstable has not been imported yet.")
            return path.read_bytes(), "code_post_gfx_mp.ff"
        st = zone.stat()
        root = self.cache_dir / "plutonium_tables"
        marker = root / ".key"
        table = root / "mp" / "statstable.csv"
        key = f"{st.st_size}:{int(st.st_mtime)}"
        if not (table.is_file() and marker.is_file()
                and marker.read_text("utf-8").strip() == key):
            if self.read_only:
                raise ReadOnlyAdapter(
                    f"statstable cache {table} is stale or missing in read-only mode")
            shutil.rmtree(root, ignore_errors=True)
            wrapped = root / "zone" / zone.name
            _rewrap_for_oat(zone, wrapped)
            dump_zones([wrapped], root, assets="stringtable")
            if not table.is_file():
                raise OatError(
                    f"No mp/statstable.csv came out of {zone.name}. Not shipping a "
                    "statstable, because one built from the stock copy would remove "
                    "Plutonium's AK-74u and CheyTac from the menus.")
            marker.write_text(key, encoding="utf-8")
        return table.read_bytes(), zone.name

    def _plutonium_code_zone(self) -> Path | None:
        """Plutonium's copy of code_post_gfx_mp, which carries its statstable."""
        if not self.paths.storage:
            return None
        p = self.paths.storage / "zone" / "plutonium_code_post_gfx_mp.ff"
        return p if p.exists() else None

    def _menu_attachments(self) -> set[str]:
        """Every attachment token the menus know, from ``mp/attachmenttable.csv``."""
        path = self.cache_dir / "tables" / "mp" / "attachmenttable.csv"
        known: set[str] = set()
        if path.is_file():
            for line in path.read_text("utf-8").splitlines()[1:]:
                cells = line.split(",")
                if len(cells) > 4 and cells[4]:
                    known.add(cells[4])
        return known

    def render_proficiency_config(self, deltas: Mapping[str, Any]) -> tuple[bytes, list[str]]:
        specs = self._proficiency_specs()
        return export_iw5.render_proficiency_config(
            specs, deltas, prof.stock_deltas(specs))

    def render_proficiency_gsc(self, deltas: Mapping[str, Any]) -> tuple[bytes, list[str]]:
        specs = self._proficiency_specs()
        return export_iw5.render_proficiency_gsc(
            specs, deltas, prof.stock_deltas(specs))

    def script_destination(self) -> Path:
        """Where Plutonium loads loose multiplayer scripts from."""
        if not self.paths.storage:
            raise OatError("Plutonium storage folder for MW3 is not configured.")
        return self.paths.storage / "scripts" / "mp" / "weaponlab_perks.gsc"

    def statstable_destination(self) -> Path:
        """Where Plutonium's raw-stringtable loader finds the menu table."""
        if not self.paths.storage:
            raise OatError("Plutonium storage folder for MW3 is not configured.")
        return self.paths.storage / "mp" / "statstable.csv"

    def _stock_files(self) -> dict[str, WeaponFile]:
        if getattr(self, "_stock_cache", None) is None:
            # Everything an install ships is "differs from this", so this is
            # the read that must never see a dump of anything but retail.
            self._ensure_stock_dump()
            out: dict[str, WeaponFile] = {}
            d = self.cache_dir / "dump" / "weapons"
            if d.is_dir():
                for f in sorted(d.iterdir()):
                    if f.is_file():
                        try:
                            out[f.name] = WeaponFile.load(f)
                        except Exception:
                            pass
            self._stock_cache = out
        return self._stock_cache

    @property
    def mod_slug(self) -> str:
        return self._mod_slug

    @mod_slug.setter
    def mod_slug(self, value: str) -> None:
        self._mod_slug = value or "weaponlab"

    def _destination(self) -> Path:
        if not self.paths.storage:
            raise OatError("Plutonium storage folder for MW3 is not configured.")
        return self.paths.storage / "mods" / self._mod_slug / "mod.ff"

    @staticmethod
    def _model1887_akimbo_enabled(weapons: Mapping[str, Weapon]) -> bool:
        weapon = weapons.get(MODEL1887_AKIMBO_WEAPON)
        return bool(weapon and weapon.master.get("noDualWield") is False)

    def plan(self, weapons: Mapping[str, Weapon], rules: AttachmentRules,
             proficiencies: Mapping[str, Any] | None = None) -> ApplyPlan:
        changed = self.render(weapons, rules)
        partial_edits = self._partial_weapon_edits(weapons)
        model1887_akimbo = self._model1887_akimbo_enabled(weapons)
        atts = self.render_attachments(weapons)
        # Maps a mod folder of this edit cannot load. They never force the route:
        # the mod folder asks for a confirmation that names them, and a server
        # package carries the same warning.
        mod_assets = self.mod_asset_count(weapons, changed, atts.files)
        map_warnings = mod_map_warnings(len(changed), mod_assets)
        anything = bool(changed or atts.files)
        server_export = {
            "available": anything,
            "reason": "" if anything else "This version does not change any weapon yet.",
            "warnings": [w["text"] for w in map_warnings],
        }
        if self._prefer_core_patch:
            core_changed = {n: b for n, b in changed.items() if n not in zonepeek.PLUTONIUM_WEAPONS}
            core_atts = {n: b for n, b in atts.files.items() if n not in zonepeek.PLUTONIUM_ATTACHMENTS}
            pluto_w_edits, pluto_a_edits, pluto_unpatchable = self._plutonium_in_place_diffs(weapons, atts)
            has_pluto_patch = bool(pluto_w_edits or pluto_a_edits)
            try:
                stats = self.render_statstable(weapons)
            except OatError as exc:
                return ApplyPlan(
                    method="core_patch",
                    description="This IW5 edit needs a rebuilt core-zone patch.",
                    blocked_reason=f"The patch cannot be built yet: {exc}",
                )
            has_retail_patch = bool(core_changed or core_atts or stats.data)
            if not has_retail_patch and not has_pluto_patch and pluto_unpatchable:
                return ApplyPlan(
                    method="core_patch",
                    description="This IW5 edit needs a rebuilt core-zone patch.",
                    blocked_reason=(
                        "These Plutonium weapon/scope changes cannot be patched in-place "
                        f"({', '.join(pluto_unpatchable[:6])}). Switch to Mod Folder to apply them."
                    ),
                    routes=IW5_ROUTES,
                    server_export=server_export,
                )
            if has_pluto_patch and self.plutonium_zone() is None:
                return ApplyPlan(
                    method="core_patch",
                    description="This IW5 edit needs a rebuilt core-zone patch.",
                    blocked_reason=(
                        "This mod edits Plutonium's AK-74u or Intervention, which requires "
                        "storage/iw5/zone/plutonium_common_mp.ff to patch in-place."
                    ),
                    routes=IW5_ROUTES,
                    server_export=server_export,
                )
            cfg, skipped = self.render_proficiency_config(proficiencies or {})
            gsc, scripted = self.render_proficiency_gsc(proficiencies or {})
            common_dest = self.zone_dir() / "common_mp.ff"
            patch_dest = self.zone_dir() / "patch_mp.ff"
            if not self.paths.storage:
                return ApplyPlan(
                    method="core_patch",
                    description="This IW5 edit needs a rebuilt core-zone patch.",
                    blocked_reason="Plutonium storage for MW3 is not configured.",
                )
            pluto_dest = self.paths.storage / "zone" / "plutonium_common_mp.ff"
            cfg_dest = self.paths.storage / "weaponlab.cfg"
            gsc_dest = self.script_destination()
            stats_dest = self.statstable_destination()
            writes = {cfg_dest: cfg, gsc_dest: gsc}
            if stats.data:
                writes[stats_dest] = stats.data
            zone_names: list[str] = []
            outputs: list[Path] = []
            if has_retail_patch or not has_pluto_patch:
                zone_names += ["common_mp.ff", "patch_mp.ff"]
                outputs += [common_dest, patch_dest]
            if has_pluto_patch:
                zone_names.append("plutonium_common_mp.ff")
                outputs.append(pluto_dest)
            zone_list_text = (
                ", ".join(zone_names[:-1]) + " and " + zone_names[-1]
                if len(zone_names) > 1 else zone_names[0]
            )
            warnings: list[str] = []
            if map_warnings:
                warnings.append(
                    f"Avoids the mod-folder asset limit on {mod_map_names(map_warnings)}."
                )
            if has_pluto_patch:
                warnings.append(
                    "Plutonium's online launcher may overwrite plutonium_common_mp.ff "
                    "on launch; Launch MW3 (LAN) keeps it intact."
                )
            if pluto_unpatchable:
                warnings.append(
                    "Plutonium weapon/scope fields that cannot be patched in-place (use Mod Folder "
                    "for these): " + ", ".join(pluto_unpatchable[:6])
                    + ("…" if len(pluto_unpatchable) > 6 else "")
                )
            if partial_edits:
                warnings.append(
                    "Skipped because Plutonium only provides partial definitions: "
                    + ", ".join(partial_edits) + ". Their edits remain in Weapon Lab."
                )
            if atts.conflicts:
                warnings.append(
                    "Attachments given different values on different guns: "
                    f"{', '.join(atts.conflicts)}. The first weapon's version is exported.")
            if atts.unmapped:
                warnings.append("Chart-only attachment edits: " + "; ".join(atts.unmapped))
            if stats.unmapped:
                warnings.append(
                    "Attachment-list edits left out of the statstable: "
                    + "; ".join(stats.unmapped))
            if skipped:
                warnings.append("Chart-only proficiency changes: " + ", ".join(skipped))
            own_count = len(core_changed) + len(core_atts) + (1 if stats.data else 0)
            pluto_names = sorted(pluto_w_edits) + sorted(pluto_a_edits)
            build_steps: list[str] = []
            build_step_stages: list[int] = []
            if has_retail_patch or not has_pluto_patch:
                build_steps += [
                    f"Stage {len(core_changed)} edited retail weapons"
                    + (f" and {len(core_atts)} edited attachments." if core_atts else "."),
                    "Place each edited weapon in its retail owning zone; keep "
                    "patch overrides in patch_mp.",
                    f"Rebuild both retail MP zones with {own_count} edited assets total.",
                ]
                build_step_stages += [0, 3, 4]
            if has_pluto_patch:
                build_steps.append(
                    f"Patch plutonium_common_mp.ff in-place for {', '.join(pluto_names)} "
                    "(0 extra map asset-pool entries)."
                )
                build_step_stages.append(6)
            build_steps.append(
                "Verify the builds, back up the installed files, then replace "
                "and hash-check them."
            )
            build_step_stages.append(7)
            cfg_sets = [
                ln.split("//")[0].strip()
                for ln in cfg.decode("utf-8", errors="replace").splitlines()
                if ln.strip().startswith("set ")
            ]
            return ApplyPlan(
                method="core_patch",
                description=(
                    f"Patches {zone_list_text}, keeping each edited weapon "
                    "in its original zone."
                ),
                writes=writes,
                outputs=outputs,
                build_steps=build_steps,
                build_step_stages=build_step_stages,
                estimated_bytes=sum(max(1_500_000, p.stat().st_size if p.exists() else 0)
                                    for p in outputs),
                replaces=[p for p in (*outputs, *writes) if p.exists()],
                warnings=warnings,
                routes=IW5_ROUTES,
                acknowledgement=(
                    f"Replace {zone_list_text}. Weapon Lab will "
                    "back up and verify every original for Uninstall."
                ),
                manual_steps=[
                    *(ManualStep("Apply proficiency dvar in the MW3 console.", cmd)
                      for cmd in cfg_sets),
                    *([f"Weapon Lab will apply {len(scripted)} script-backed proficiency "
                       "setting(s) after launch."] if scripted else []),
                ],
            )
        warnings: list[str] = []
        if model1887_akimbo:
            # Allowed on the mod-folder route with an explicit warning.
            warnings.append(
                "Model 1887 Akimbo will remain visible in Create-a-Class when this mod "
                "is not selected. Its menu entry is installed separately from the mod folder.")
        if partial_edits:
            warnings.append(
                "Skipped because Plutonium only provides partial definitions: "
                + ", ".join(partial_edits) + ". Their edits remain in Weapon Lab."
            )
        try:
            stats = self.render_statstable(weapons)
        except OatError as exc:
            # The install itself raises this; the plan says it up front.
            stats = export_iw5.StatstableExport()
            warnings.append(f"The install will fail: {exc}")
        cfg, skipped = self.render_proficiency_config(proficiencies or {})
        gsc, scripted = self.render_proficiency_gsc(proficiencies or {})
        dest = self._destination()
        cfg_dest = dest.parent / "weaponlab.cfg"
        gsc_dest = self.script_destination()
        stats_dest = self.statstable_destination()
        writes = {cfg_dest: cfg, gsc_dest: gsc}
        if stats.data:
            writes[stats_dest] = stats.data

        if stats.unmapped:
            warnings.append(
                "These attachment-list edits have no Create-a-Class entry, so they "
                "cannot be exported: " + "; ".join(stats.unmapped[:6])
                + ("…" if len(stats.unmapped) > 6 else "")
            )
        if atts.conflicts:
            warnings.append(
                "These attachments have conflicting values on different weapons: "
                f"{', '.join(atts.conflicts)}. Weapon Lab exports the first value it finds."
            )
        if atts.unmapped:
            warnings.append(
                "The MW3 attachment format has no place for these edits, so they "
                "remain chart-only: "
                + "; ".join(atts.unmapped[:6])
                + ("…" if len(atts.unmapped) > 6 else "")
            )
        if skipped:
            warnings.append(
                "Weapon Lab cannot export these engine-controlled proficiencies, so "
                "their changes remain chart-only: "
                f"{', '.join(skipped)}."
            )
        if not changed and not atts.files and not stats.data:
            warnings.append("This mod does not change any weapon or attachment yet.")

        # The fastfile carries weapons and attachments only; the menu ignores
        # a packed statstable (it reads the loose copy), so table-only edits
        # build nothing.
        builds = bool(changed or atts.files)
        steps = [
            f"Build a mod fastfile containing {len(changed)} edited "
            f"{'weapon' if len(changed) == 1 else 'weapons'}"
            + (f" and {len(atts.files)} edited "
               f"{'attachment' if len(atts.files) == 1 else 'attachments'}"
               if atts.files else "")
            + f": {mod_assets} game assets with the attachments they use.",
        ] if builds else []
        if stats.data:
            # The loose file is the whole mechanism (Plutonium loads an
            # overriding loose statstable at startup).
            steps.append(
                "Install mp/statstable.csv for the changed Create-a-Class attachment lists "
                f"({'; '.join(stats.changes)}).")
        steps += [
            *([f"Install the result to {dest}."] if builds else []),
            f"Write per-mod bot calibration (botcal.dat) into mods/{self._mod_slug}/.",
            f"Write the proficiency dvars to {cfg_dest.name}.",
            (f"Write {len(scripted)} script-backed "
             f"{'proficiency' if len(scripted) == 1 else 'proficiencies'} "
             f"({', '.join(scripted)}) to {gsc_dest.name}."
             if scripted else
             f"Write {gsc_dest.name} (no script-backed proficiency changed)."),
        ]
        cfg_sets = [
            ln.split("//")[0].strip()
            for ln in cfg.decode("utf-8", errors="replace").splitlines()
            if ln.strip().startswith("set ")
        ]
        return ApplyPlan(
            method="mod_folder",
            description=(
                "Builds the changed weapons and attachments into a Plutonium mod at "
                f"mods/{self._mod_slug} (with per-mod botcal.dat for Bot Warfare Reborn)."
            ),
            writes=writes,
            outputs=[dest] if builds else [],
            build_steps=steps,
            # The build reports from stage 3 to 6; apply() writes every file
            # in one pass at stage 7.
            build_step_stages=[0 if builds and i == 0 else 7 for i in range(len(steps))],
            estimated_bytes=max(20_000, 2_000 * (len(changed) + len(atts.files))),
            replaces=[p for p in ((dest,) if builds else ()) + tuple(writes) if p.exists()],
            warnings=warnings,
            forced_reason="",
            map_warnings=map_warnings if builds else [],
            acknowledgement=(
                f"I understand that {mod_map_names(map_warnings)} will not load with "
                "this mod, on this PC and on any server that runs it."
                if builds and map_warnings else None),
            routes=IW5_ROUTES,
            server_export=server_export,
            manual_steps=[
                ManualStep(
                    "Set fs_game and restart MW3. Clear it to return to the stock game.",
                    f'fs_game "mods/{self._mod_slug}"',
                ),
                *(ManualStep("Apply proficiency dvar in the MW3 console.", cmd)
                  for cmd in cfg_sets),
                ManualStep(
                    "The generated weaponlab_perks.gsc loads automatically from "
                    "storage/iw5/scripts/mp/, so restart the map to pick it up.",
                    "map_restart",
                ),
            ],
        )

    def apply(self, weapons, rules, backup_dir: Path,  # type: ignore[override]
              proficiencies: Mapping[str, Any] | None = None, progress=None,
              botcal_data: bytes | None = None):
        from ..base import ApplyResult, _flatten
        from .install import build_core_fastfiles, build_fastfile

        changed = self.render(weapons, rules)
        partial_edits = self._partial_weapon_edits(weapons)
        atts = self.render_attachments(weapons)
        stats = self.render_statstable(weapons)
        cfg, skipped = self.render_proficiency_config(proficiencies or {})
        gsc, scripted = self.render_proficiency_gsc(proficiencies or {})
        if not changed and not atts.files and not stats.data:
            raise OatError(
                "Nothing to install: no weapon or attachment has been changed.")

        def note(message: str, done: int) -> None:
            if progress is not None:
                progress.update(message, done, 10)

        def mark(target: Path, state: str, sub: str = "") -> None:
            # Each target's fate, for the install dialog's file list: "kept"
            # (its original is backed up), "wrote", "failed", and after a
            # failure "back" (the original put back) or "removed" (a file this
            # install added, taken away again). `sub` is what the receipt
            # prints under it: the size, and the hash where one was checked.
            if progress is not None and hasattr(progress, "file"):
                if sub:
                    progress.file(str(target), state, sub)
                else:
                    progress.file(str(target), state)

        def detail(text: str, sub: str = "") -> None:
            # A line on the receipt that moves no counter (InstallProgress.note).
            if progress is not None and hasattr(progress, "note"):
                progress.note(text, sub)

        build_step = 2

        def build_note(message: str) -> None:
            nonlocal build_step
            build_step = min(build_step + 1, 6)
            note(message, build_step)

        if self._prefer_core_patch:
            from . import gameconsole

            core_changed = {n: b for n, b in changed.items() if n not in zonepeek.PLUTONIUM_WEAPONS}
            core_atts = {n: b for n, b in atts.files.items() if n not in zonepeek.PLUTONIUM_ATTACHMENTS}
            pluto_w_edits, pluto_a_edits, pluto_unpatchable = self._plutonium_in_place_diffs(weapons, atts)
            has_retail_patch = bool(core_changed or core_atts or stats.data)
            has_pluto_patch = bool(pluto_w_edits or pluto_a_edits)
            if not has_retail_patch and not has_pluto_patch:
                if pluto_unpatchable:
                    raise OatError(
                        "These Plutonium weapon/scope changes cannot be patched in-place "
                        f"({', '.join(pluto_unpatchable[:6])}). Switch to Mod Folder to apply them."
                    )
                raise OatError(
                    "Nothing to install: no weapon or attachment has been changed.")

            if gameconsole.list_instances():
                raise OatError(
                    "Close every MW3 client and dedicated server before replacing "
                    "the core zone files.")

            built_common: Path | None = None
            built_patch: Path | None = None
            if has_retail_patch:
                built_common, built_patch = build_core_fastfiles(
                    weapon_files=core_changed,
                    attachment_files=core_atts,
                    stringtable_files={"mp/statstable.csv": stats.data} if stats.data else None,
                    build_root=self.cache_dir / "build-core-patch",
                    zone_dir=self.zone_dir(),
                    progress=build_note,
                    detail=detail,
                )

            built_pluto: Path | None = None
            pluto_patch_report: dict[str, Any] = {}
            if has_pluto_patch:
                pluto_src = self.plutonium_zone()
                if pluto_src is None or not pluto_src.is_file():
                    raise OatError(
                        "This mod edits Plutonium's AK-74u or Intervention, which requires "
                        "storage/iw5/zone/plutonium_common_mp.ff to patch in-place."
                    )
                note("Patching plutonium_common_mp.ff in-place…", 6)
                types = {field.name: field.type for field in self.schema().fields}
                stock_files = self._stock_files()
                stock_typed = {
                    n: stock_files[n].typed(types)
                    for n in pluto_w_edits if n in stock_files
                }
                built_pluto = self.cache_dir / "build-core-patch" / "plutonium_common_mp.ff"
                pluto_patch_report = zonepeek.patch_plutonium_fastfile(
                    pluto_src,
                    built_pluto,
                    weapon_edits=pluto_w_edits,
                    stock_weapons=stock_typed,
                    attachment_edits=pluto_a_edits,
                )
                detail(
                    "Patched plutonium_common_mp.ff in-place",
                    f"{pluto_patch_report['patched_fields']} field(s) across "
                    f"{', '.join(pluto_patch_report['patched_weapons'] + pluto_patch_report['patched_attachments'])}",
                )

            # Recheck immediately before touching the game folder; a build takes
            # long enough that the user could have launched MW3 meanwhile.
            if gameconsole.list_instances():
                raise OatError(
                    "MW3 started while the patch was being built. The build is safe, "
                    "but nothing was installed. Close the game and try again.")
            detail("Still no MW3 client or server running", "checked again after the build")

            if not self.paths.storage:
                raise OatError("Plutonium storage folder for MW3 is not configured.")
            common_dest = self.zone_dir() / "common_mp.ff"
            patch_dest = self.zone_dir() / "patch_mp.ff"
            pluto_dest = self.paths.storage / "zone" / "plutonium_common_mp.ff"
            cfg_dest = self.paths.storage / "weaponlab.cfg"
            gsc_dest = self.script_destination()
            stats_dest = self.statstable_destination()
            targets: list[tuple[Path, Path | bytes]] = []
            if has_retail_patch and built_common is not None and built_patch is not None:
                targets += [(common_dest, built_common), (patch_dest, built_patch)]
            if has_pluto_patch and built_pluto is not None:
                targets.append((pluto_dest, built_pluto))
            targets += [(cfg_dest, cfg), (gsc_dest, gsc)]
            if stats.data:
                targets.append((stats_dest, stats.data))
            backup_dir.mkdir(parents=True, exist_ok=True)
            result = ApplyResult(method="core_patch")

            # Finish every backup and verify it before replacing the first file.
            note("Backing up the current game files…", 7)
            for target, _ in targets:
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    safe = backup_dir / _flatten(target)
                    shutil.copy2(target, safe)
                    original = self._file_sha256(target)
                    if original != self._file_sha256(safe):
                        mark(target, "failed")
                        raise OatError(f"Backup hash mismatch for {target}; install stopped.")
                    result.backups[str(target)] = str(safe)
                    mark(target, "kept", f"{_human_size(safe.stat().st_size)} · "
                                         f"sha256 {original[:8]} = copy")

            staged: list[Path] = []
            installed: list[Path] = []
            current: Path | None = None
            try:
                note("Applying and verifying both rebuilt MP zones…", 8)
                for target, payload in targets:
                    current = target
                    temp = target.with_name(target.name + ".weaponlab.tmp")
                    if temp.exists():
                        temp.unlink()
                    if isinstance(payload, Path):
                        shutil.copy2(payload, temp)
                        expected_hash = self._file_sha256(payload)
                    else:
                        temp.write_bytes(payload)
                        expected_hash = hashlib.sha256(payload).hexdigest()
                    staged.append(temp)
                    if self._file_sha256(temp) != expected_hash:
                        raise OatError(f"Staged file hash mismatch for {target}; install stopped.")
                    detail(f"Staged {target.name}", f"sha256 {expected_hash[:8]} ok")
                    temp.replace(target)
                    staged.remove(temp)
                    installed.append(target)
                    if self._file_sha256(target) != expected_hash:
                        raise OatError(f"Installed file hash mismatch for {target}.")
                    result.written.append(str(target))
                    if has_pluto_patch and target == pluto_dest and built_pluto is not None:
                        # Keep a permanent hash-verified copy beside the stock backup so
                        # Launch MW3 (LAN) and Bot-Play can restore it in milliseconds if
                        # Plutonium's online launcher resets plutonium_common_mp.ff.
                        saved_patched = backup_dir / "patched-plutonium_common_mp.ff"
                        shutil.copy2(built_pluto, saved_patched)
                        if self._file_sha256(saved_patched) == expected_hash:
                            bk_path = result.backups.get(str(target), "")
                            bk_sha = self._file_sha256(Path(bk_path)) if bk_path and Path(bk_path).is_file() else ""
                            result.patched_files[str(target)] = {
                                "source": str(saved_patched),
                                "sha256": expected_hash,
                                "backup": bk_path,
                                "backupSha256": bk_sha,
                            }
                    mark(target, "wrote", f"{_human_size(target.stat().st_size)} · "
                                          "installed hash ok")
            except Exception:
                if current is not None:
                    mark(current, "failed")
                for target in reversed(installed):
                    backup = result.backups.get(str(target))
                    if backup and Path(backup).exists():
                        shutil.copy2(backup, target)
                        mark(target, "back")
                    elif target.exists():
                        target.unlink()
                        mark(target, "removed")
                raise
            finally:
                for temp in staged:
                    if temp.exists():
                        temp.unlink()

            if atts.conflicts:
                result.warnings.append(
                    "Attachments given different values on different guns: "
                    f"{', '.join(atts.conflicts)}")
            if stats.unmapped:
                result.warnings.append(
                    "Attachment-list edits left out of the statstable: "
                    + "; ".join(stats.unmapped))
            if skipped:
                result.warnings.append(
                    "Chart-only proficiency changes: " + ", ".join(skipped))
            all_unpatched = sorted(set(pluto_unpatchable) | set(pluto_patch_report.get("unpatched", [])))
            if has_pluto_patch:
                result.warnings.append(
                    "Plutonium's online launcher updater may restore plutonium_common_mp.ff "
                    "on launch; Weapon Lab's Launch MW3 (LAN) button keeps the patched file intact.")
            if all_unpatched:
                result.warnings.append(
                    "Plutonium weapon/scope fields that could not be patched in-place "
                    "(use Mod Folder for these): " + ", ".join(all_unpatched[:6])
                    + ("…" if len(all_unpatched) > 6 else ""))
            if partial_edits:
                result.warnings.append(
                    "Incomplete Plutonium weapons were not installed: "
                    + ", ".join(partial_edits))
            cfg_sets = [
                ln.split("//")[0].strip()
                for ln in cfg.decode("utf-8", errors="replace").splitlines()
                if ln.strip().startswith("set ")
            ]
            result.manual_steps = [
                "Start MW3 to load both rebuilt MP zones.",
                *(ManualStep("Apply proficiency dvar in the MW3 console.", cmd)
                  for cmd in cfg_sets),
            ]
            if scripted:
                result.manual_steps.append(
                    f"weaponlab_perks.gsc now tunes {', '.join(scripted)}.")
            return result

        # Mod Folder route: check MW3 is closed before building and again before writing.
        from . import gameconsole

        if gameconsole.list_instances():
            raise OatError(
                "Close every MW3 client and dedicated server before installing "
                f"into mods/{self._mod_slug}.")

        builds = bool(changed or atts.files)
        extra_loads = self._plutonium_extra_loads(changed, atts.files) if builds else []
        built = build_fastfile(
            weapon_files=changed,
            attachment_files=atts.files,
            dump_root=self.cache_dir / "dump",
            build_root=self.cache_dir / "build",
            zone_dir=self.zone_dir(),
            project=self._mod_slug,
            extra_loads=extra_loads,
            progress=build_note,
        ) if builds else None

        if gameconsole.list_instances():
            raise OatError(
                "MW3 started while the mod was being built. Close the game and try again.")
        detail("Still no MW3 client or server running", "checked again after the build")

        dest = self._destination()
        cfg_dest = dest.parent / "weaponlab.cfg"
        botcal_dest = dest.parent / "botcal.dat"
        dest.parent.mkdir(parents=True, exist_ok=True)

        result = ApplyResult(method="mod_folder")
        backup_dir.mkdir(parents=True, exist_ok=True)
        gsc_dest = self.script_destination()
        gsc_dest.parent.mkdir(parents=True, exist_ok=True)
        stats_dest = self.statstable_destination()
        note("Backing up and writing the mod files…", 7)
        # Never treat Weapon Lab's own generated botcal.dat as a pre-existing
        # game file to back up and restore on Uninstall.
        targets: list[tuple[Path, Path | bytes, bool]] = [
            *([(dest, built, True)] if builds and built is not None else []),
            (cfg_dest, cfg, True),
            (gsc_dest, gsc, True),
        ]
        if stats.data:
            targets.append((stats_dest, stats.data, True))
        if botcal_data is not None:
            targets.append((botcal_dest, botcal_data, False))

        # Back up and hash-verify pre-existing targets before replacing anything.
        for target, _, keep_backup in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            if keep_backup and target.exists():
                safe = backup_dir / _flatten(target)
                shutil.copy2(target, safe)
                original = self._file_sha256(target)
                if original != self._file_sha256(safe):
                    mark(target, "failed")
                    raise OatError(f"Backup hash mismatch for {target}; install stopped.")
                result.backups[str(target)] = str(safe)
                mark(target, "kept", f"{_human_size(safe.stat().st_size)} · "
                                     f"sha256 {original[:8]} = copy")

        staged: list[Path] = []
        installed: list[Path] = []
        current: Path | None = None
        try:
            for target, payload, _ in targets:
                current = target
                temp = target.with_name(target.name + ".weaponlab.tmp")
                if temp.exists():
                    temp.unlink()
                if isinstance(payload, Path):
                    shutil.copy2(payload, temp)
                    expected_hash = self._file_sha256(payload)
                else:
                    temp.write_bytes(payload)
                    expected_hash = hashlib.sha256(payload).hexdigest()
                staged.append(temp)
                if self._file_sha256(temp) != expected_hash:
                    raise OatError(f"Staged file hash mismatch for {target}; install stopped.")
                temp.replace(target)
                staged.remove(temp)
                installed.append(target)
                if self._file_sha256(target) != expected_hash:
                    raise OatError(f"Installed file hash mismatch for {target}.")
                result.written.append(str(target))
                mark(target, "wrote", _human_size(target.stat().st_size))
        except Exception:
            if current is not None:
                mark(current, "failed")
            for target in reversed(installed):
                backup = result.backups.get(str(target))
                if backup and Path(backup).exists():
                    shutil.copy2(backup, target)
                    mark(target, "back")
                elif target.exists():
                    target.unlink()
                    mark(target, "removed")
            raise
        finally:
            for temp in staged:
                if temp.exists():
                    temp.unlink()

        result.warnings = list(atts.conflicts and
                               [f"Attachments given different values on different guns: "
                                f"{', '.join(atts.conflicts)}"] or [])
        if built is not None:
            from ..oat import zone_manifest
            assets = sum(1 for row in zone_manifest(built) if not row.reference)
            result.warnings[:0] = [w["text"] for w in mod_map_warnings(len(changed), assets)]
        if stats.unmapped:
            result.warnings.append(
                "Attachment-list edits left out of the statstable: "
                + "; ".join(stats.unmapped))
        cfg_sets = [
            ln.split("//")[0].strip()
            for ln in cfg.decode("utf-8", errors="replace").splitlines()
            if ln.strip().startswith("set ")
        ]
        result.manual_steps = [
            ManualStep("Set the fs_game dvar and restart the game.",
                       f'fs_game "mods/{self._mod_slug}"'),
            *(ManualStep("Apply proficiency dvar in the MW3 console.", cmd)
              for cmd in cfg_sets),
        ]
        if scripted:
            result.manual_steps.append(ManualStep(
                f"weaponlab_perks.gsc now tunes {', '.join(scripted)}; "
                "restart the map to load it.",
                "map_restart"))
        if skipped:
            result.warnings.append(
                "Chart-only proficiency changes (applied by compiled game script, "
                f"not writable here): {', '.join(skipped)}.")
        if partial_edits:
            result.warnings.append(
                "Incomplete Plutonium weapons were not installed: "
                + ", ".join(partial_edits))
        return result

    def export_server_package(self, weapons, rules, out_dir: Path,
                              proficiencies: Mapping[str, Any] | None = None, *,
                              title: str = "", progress=None,
                              botcal_data: bytes | None = None) -> dict[str, Any]:
        """Write what a Plutonium server needs to host this mod, into ``out_dir``.

        Not an install and not a third route: nothing on this PC changes, so
        there are no backups, no ledger entry and no MW3-closed check. A server
        hands players only its fs_game folder, so the package is that folder --
        mod.ff from the same build_fastfile call apply() makes for the mod-folder
        route -- plus the proficiency files and a README.

        The create-a-class statstable is left out. The loose copy cannot travel
        with a mod, and the menu does not read one packed inside mod.ff;
        whether in-match scripts would is untested, so it is not shipped.
        """
        from .install import build_fastfile

        changed = self.render(weapons, rules)
        atts = self.render_attachments(weapons)
        if not changed and not atts.files:
            raise OatError("Nothing to export: no weapon or attachment has been changed.")
        partial_edits = self._partial_weapon_edits(weapons)
        cfg, skipped = self.render_proficiency_config(proficiencies or {})
        gsc, scripted = self.render_proficiency_gsc(proficiencies or {})

        extra_loads = self._plutonium_extra_loads(changed, atts.files)
        built = build_fastfile(
            weapon_files=changed,
            attachment_files=atts.files,
            dump_root=self.cache_dir / "dump",
            # Its own folder: build_fastfile empties the one it is given, and an
            # install may be building in the other.
            build_root=self.cache_dir / "build-export",
            zone_dir=self.zone_dir(),
            project=self._mod_slug,
            extra_loads=extra_loads,
            progress=progress,
        )
        slug = self._mod_slug
        mod_dir = out_dir / "mods" / slug
        mod_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(built, mod_dir / "mod.ff")
        files = [f"mods/{slug}/mod.ff"]
        has_botcal = botcal_data is not None
        if botcal_data is not None:
            (mod_dir / "botcal.dat").write_bytes(botcal_data)
            files.append(f"mods/{slug}/botcal.dat")
        dvars = [ln for ln in cfg.decode("utf-8").splitlines() if ln.startswith("set ")]
        if dvars:
            (out_dir / "weaponlab.cfg").write_bytes(cfg)
            files.append("weaponlab.cfg")
        if scripted:
            script = out_dir / "scripts" / "mp" / "weaponlab_perks.gsc"
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_bytes(gsc)
            files.append("scripts/mp/weaponlab_perks.gsc")

        try:
            menu_edits = bool(self.render_statstable(weapons).data)
        except OatError:
            menu_edits = False      # no imported table: there is nothing to leave out
        from ..oat import zone_manifest
        assets = sum(1 for row in zone_manifest(built) if not row.reference)
        map_warnings = mod_map_warnings(len(changed), assets)
        readme = self._server_readme(
            title=title, slug=slug, weapons=len(changed), attachments=len(atts.files),
            dvars=dvars, scripted=scripted, skipped=skipped, partial=partial_edits,
            menu_edits=menu_edits, assets=assets, map_warnings=map_warnings,
            has_botcal=has_botcal)
        (out_dir / "README.txt").write_bytes(readme.replace("\n", "\r\n").encode("utf-8"))
        files.insert(0, "README.txt")
        return {"path": str(out_dir), "files": files, "weapons": len(changed),
                "attachments": len(atts.files), "assets": assets,
                "warnings": [w["text"] for w in map_warnings]}

    @staticmethod
    def _server_readme(*, title: str, slug: str, weapons: int, attachments: int,
                       dvars: list[str], scripted: list[str], skipped: list[str],
                       partial: list[str], menu_edits: bool, assets: int,
                       map_warnings: list[dict[str, Any]],
                       has_botcal: bool = False) -> str:
        """The package's instructions. Only what this project has measured is
        stated as fact; the FastDL mechanics come from Plutonium's own docs and
        say so."""
        what = f"{weapons} edited weapon{'s' if weapons != 1 else ''}"
        if attachments:
            what += f" and {attachments} edited attachment{'s' if attachments != 1 else ''}"
        out = [
            f"{title or slug} -- server package from CoD Weapon Lab",
            "",
            "WHAT IS HERE",
            f"  mods/{slug}/mod.ff    {what}",
        ]
        if has_botcal:
            out.append(f"  mods/{slug}/botcal.dat  per-mod Bot Warfare Reborn calibration")
        if dvars:
            out.append("  weaponlab.cfg         proficiency dvars (see step 3)")
        if scripted:
            out.append("  scripts/mp/weaponlab_perks.gsc   script-backed proficiencies: "
                       + ", ".join(scripted))
        out += [
            "",
            "ON THE SERVER",
            "  1. Copy the mods folder into the server's Plutonium storage folder, so",
            f"     the file ends up at storage/iw5/mods/{slug}/mod.ff.",
            "  2. Start the server with the mod selected, on its command line:",
            f'         +set fs_game "mods/{slug}"',
            f'     or in its config:  set fs_game "mods/{slug}"',
        ]
        step = 3
        if dvars:
            out += [
                f"  {step}. Put these lines in the server's config. Paste them rather than",
                "     exec-ing weaponlab.cfg from the mod folder: an exec there has been",
                "     seen to run past the end of the file.",
                *("         " + d.split("//")[0].rstrip() for d in dvars),
            ]
            if any("perk_bulletPenetrationMultiplier" in d or "perk_extraBreath" in d
                   for d in dvars):
                out.append("     perk_bulletPenetrationMultiplier and perk_extraBreath are "
                           "cheat protected on a normal client; whether a server can set "
                           "them has not been tested.")
            step += 1
        if scripted:
            out += [
                f"  {step}. Copy scripts/mp/weaponlab_perks.gsc into the server's",
                "     storage/iw5/scripts/mp/, where Plutonium loads loose scripts from.",
            ]
        out += [
            "",
            "PLAYERS' COPIES (FastDL)",
            "  Every player needs this same mod.ff, and a Plutonium server hands players",
            "  its fs_game folder and nothing else. Plutonium's FastDL mirrors that",
            "  folder on a web server named by sv_wwwBaseURL:",
            '      set sv_wwwBaseURL "https://example.com/iw5"',
            f"  so that https://example.com/iw5/mods/{slug}/mod.ff is this file. The",
            "  hosted copy must be byte-identical to the server's, or players are",
            '  refused with "invalid file". Plutonium\'s guides:',
            "      https://plutonium.pw/docs/server/iw5/loading-mods/",
            "      https://plutonium.pw/docs/server/iw5/fastdl/",
            "",
        ]
        if map_warnings:
            # The limits are per map and the same on every player's PC, so a
            # server can keep this mod and drop the maps instead.
            out += [
                "MAPS THIS MOD CANNOT LOAD -- leave them out of sv_mapRotation",
                *(line for w in map_warnings
                  for line in _wrap(f"  - {w['text']}", "    ")),
                "  Every player who loads one of these maps with this mod hangs or",
                "  errors on their own PC; nothing the server does changes that.",
                "",
            ]
        else:
            out += [
                f"MAPS: every map loads this mod. It carries {assets} game assets and",
                f"  Outpost, the tightest map, has room for {OUTPOST_ASSET_LIMIT}.",
                "",
            ]
        stays: list[str] = []
        if menu_edits:
            stays += [
                "  - Create-a-class changes (attachment lists, such as Akimbo on the",
                "    Model 1887). The menu reads them from a loose file on each player's",
                "    PC, which a server cannot send, so they are not in this package.",
            ]
        if skipped:
            stays.append("  - Proficiencies the engine applies with no dvar or script hook: "
                         + ", ".join(skipped) + ".")
        if partial:
            stays.append("  - Weapons whose Plutonium definitions are incomplete: "
                         + ", ".join(partial) + ".")
        if stays:
            out += ["WHAT DOES NOT TRAVEL", *stays, ""]
        return "\n".join(out)

    @staticmethod
    def _file_sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _exe_check(self) -> dict[str, Any]:
        """Is the install folder the legacy 32-bit build Plutonium loads?

        Steam's 64-bit MW3 rebuild shipped a 64-bit iw5mp.exe and repacked
        every asset. Pointed at that folder the dvar scan finds nothing (and
        :meth:`_proficiency_specs` swallows the miss) while the fastfiles are
        the wrong vintage, so the import would succeed with quietly wrong
        numbers. Fail loudly instead with a plain-English hint pointing at
        Plutonium's 32-bit MW3 folder.
        """
        r = {"id": "exe", "ok": False, "label": "Legacy 32-bit iw5mp.exe present"}
        if not self.paths.install:
            return {**r, "detail": "install folder is not configured"}
        exe = self.paths.install / "iw5mp.exe"
        if not exe.exists():
            return {**r, "detail": f"{exe} is missing, so proficiency defaults cannot be read"}
        machine = pe_machine(exe)
        if machine == PE_I386:
            return {**r, "ok": True, "detail": f"{exe} (32-bit)"}
        if machine is None:
            return {**r, "detail": f"{exe} is not a readable Windows executable"}
        from ...config import plutonium_install
        plut_hint = ""
        plut_dir = plutonium_install(self.game_id)
        try:
            different = bool(plut_dir and plut_dir.resolve() != self.paths.install.resolve())
        except OSError:
            different = bool(plut_dir)
        if different and plut_dir is not None:
            plut_exe = plut_dir / "iw5mp.exe"
            if plut_exe.is_file() and pe_machine(plut_exe) == PE_I386:
                plut_hint = f" Plutonium is already set to a 32-bit copy at {plut_dir}."
        if machine == PE_AMD64:
            return {**r, "detail": (
                "This folder has Steam's 64-bit iw5mp.exe rebuild, which Plutonium cannot load. "
                "Point Game folder in Settings to Plutonium's 32-bit MW3 folder instead."
                + plut_hint
            )}
        return {**r, "detail": (
            f"{exe} is not a 32-bit MW3 build (PE 0x{machine:04X}). "
            "Point Game folder in Settings to Plutonium's 32-bit MW3 folder instead."
            + plut_hint
        )}

    def check(self) -> list[dict[str, Any]]:
        out = super().check()
        out.append(self._exe_check())
        try:
            out.append({"id": "linker", "ok": True, "label": "Fastfile linker present",
                        "detail": str(find_linker())})
        except OatError as e:
            out.append({"id": "linker", "ok": False, "label": "Fastfile linker present",
                        "detail": str(e)})
        return out


def _rewrap_for_oat(src: Path, dest: Path) -> None:
    """Re-container a Plutonium fastfile so OpenAssetTools will open it.

    Plutonium's zones are ``IWffu100`` version 2000 with a zstd payload, which
    OAT refuses. Rewriting the container as version 1 with a zlib payload lets
    OAT dump ``plutonium_code_post_gfx_mp.ff`` (stringtables) intact; for
    ``plutonium_common_mp.ff`` call ``zonepeek.rewrap_plutonium_fastfile``
    with ``decrypt=True`` to also unmask its techset and weapon headers.
    """
    zonepeek.rewrap_plutonium_fastfile(src, dest, decrypt=False)


def _accepted_attachments(wf: WeaponFile, known: Mapping[str, Any]) -> list[str]:
    """Which attachments a weapon file says it takes."""
    found: list[str] = []
    for key in ("attachments", "attachment"):
        raw = wf.get(key, "") or ""
        for part in str(raw).replace("\n", " ").replace(",", " ").split():
            token = part.strip()
            if token and token in known and token not in found:
                found.append(token)
    return found


def _clone(d: Delta) -> Delta:
    return Delta.from_json(d.as_json())


def _attachment_label(token: str, data: Mapping[str, Any]) -> str:
    name = str(data.get("displayName", "") or "")
    if name.startswith("WEAPON_") and name.endswith("_ATTACHMENT"):
        name = name[len("WEAPON_"):-len("_ATTACHMENT")]
        return name.replace("_", " ").title()
    return token.replace("_", " ").title()


def _qualifiers(label: str, tokens: Sequence[str]) -> list[str]:
    """What each of a set of same-named attachments needs in its bracket.

    The bracket is there to tell duplicates apart, so anything in it that the
    label already says is noise: "Acog (acog)" and "Silencer (silencer)" told
    you nothing the chip did not. Two passes take that out. First the label's
    own name comes off the token, which leaves "acog"/"acogsmg" as ""/"smg";
    then whatever prefix or suffix the whole group still shares comes off, and
    that is what recovers "as50"/"barrett" from the ``*scopevz`` optics, whose
    tokens spell the label's two halves in the wrong order.

    An empty qualifier is the useful answer, not a failure: it means that entry
    is the plain one and should keep the bare label.
    """
    stem = label.lower().replace(" ", "")
    rest = []
    for token in tokens:
        t = token.lower()
        if t == stem:
            t = ""
        elif t.startswith(stem):
            t = t[len(stem):]
        elif t.endswith(stem):
            t = t[: -len(stem)]
        rest.append(t)

    # A shared affix is only worth removing if it is a word rather than a
    # coincidence: "rapidfire" and "rof" share an "r" and mean nothing by it.
    shared = _common_affix(rest)
    if shared:
        head, tail = shared
        rest = [r[len(head): len(r) - len(tail)] for r in rest]
    return rest


def _shared_prefix(parts: Sequence[str]) -> str:
    first, rest = parts[0], parts[1:]
    n = len(first)
    for p in rest:
        n = min(n, len(p))
        while n and p[:n] != first[:n]:
            n -= 1
    return first[:n]


def _common_affix(parts: Sequence[str], least: int = 3) -> tuple[str, str] | None:
    if not parts or any(not p for p in parts):
        return None
    head = _shared_prefix(parts)
    tail = _shared_prefix([p[::-1] for p in parts])[::-1]
    head = head if len(head) >= least else ""
    tail = tail if len(tail) >= least else ""
    if not head and not tail:
        return None
    # Never leave an entry with nothing at all to say; that would make two
    # chips read alike again.
    if any(len(p) <= len(head) + len(tail) for p in parts):
        return None
    return head, tail


def _attachment_help(data: Mapping[str, Any]) -> str:
    bits = []
    for scale, targets in SCALE_TARGETS.items():
        if scale not in data:
            continue
        try:
            v = float(data[scale])
        except (TypeError, ValueError):
            continue
        if v == IDENTITY.get(scale, DEFAULT_IDENTITY) or v == 1.0:
            continue
        bits.append(f"{scale.replace('Scale', '')} x{v:g}")
    block = export_iw5.primary_hip_spread(data)
    if block and "hipSpreadStandMin" in block and "hipSpreadMax" in block:
        bits.append(f"its own hip spread, {block['hipSpreadStandMin']:g}-"
                    f"{block['hipSpreadMax']:g} standing, in place of the gun's")
    return ", ".join(bits) or "no stat changes"


# The override blocks list one asset per line. OpenAssetTools' IW5 dumper writes
# each asset name with a leading comma -- its internal marker for a *reference*
# asset -- but its loader does not strip that comma back off, so relinking an
# untouched weapon fails with:
#   ERROR: Missing asset ",muzzleflashes/ak47_flash_view" of type "fx"
# The comma is not part of the name (the zone lists the fx as
# "muzzleflashes/ak47_flash_view"), so removing it restores the round trip.
_OVERRIDE_FIELDS = ("fxOverrides", "soundOverrides", "animOverrides",
                    "notetrackOverrides", "reloadOverrides")
_REF_MARKER = re.compile(r"(^|\s),(?=\S)")


_PAIRLIST_FIELDS = ("notetrackRumbleMap", "notetrackSoundMap")


def _repair_overrides(wf: WeaponFile) -> WeaponFile:
    fixed = WeaponFile(dict(wf.values), wf.trailing_sep, wf.magic)
    for key in _OVERRIDE_FIELDS:
        value = fixed.values.get(key)
        if value and "," in value:
            fixed.values[key] = _REF_MARKER.sub(r"\1", value)
    # OAT's dumper can emit a notetrack key whose paired value is empty (seen on
    # Plutonium's iw5_cheytac_mp notetrackRumbleMap), which its linker rejects
    # with "Expected 2 values but got new line". Drop unpaired keys.
    for key in _PAIRLIST_FIELDS:
        value = fixed.values.get(key)
        if value:
            lines = value.splitlines()
            if any(len(ln.split()) < 2 for ln in lines if ln.strip()):
                fixed.values[key] = "\n".join(
                    ln for ln in lines if len(ln.split()) >= 2
                )
    return fixed

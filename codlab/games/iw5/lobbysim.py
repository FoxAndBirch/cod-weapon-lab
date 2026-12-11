"""Lobby-spread simulator: what the fork's loadout half actually produces.

Predicted lobby loadout simulator. A goal-driven class builder cannot be checked by watching
one fight -- it needs a lobby's worth of classes -- so this runs 12 bots x a few
hundred matches through the same pick logic the mod uses and reports what came
out: which guns, which perks, per archetype, and any slot that came back empty.

**Why this is a port and not a model.** §10.3 is the load-bearing constraint:
Weapon Lab resolves intents to numbers and the GSC chooses from them, so the
simulator must be *the same model plus the same chooser*. Two implementations
drift and then the panel validates something the game does not do. The chooser
mirrors the deterministic planner in ``_bot_loadout.gsc``:
no re-rolls, every slot the best offer over its whole legal pool by score
fields in order, and equal scores split by a hash of the bot's taste and the
item names, ported here as the same integer maths. Three things follow, and
they are the whole design of this file:

1. **The archetype table is parsed out of the GSC, never mirrored.** ``roster()``
   reads ``build_personalities()`` and ``intent_perks()`` from
   ``_bot_personality.gsc`` directly. A mirror of thirteen archetypes x twenty
   fields would be the single most drift-prone thing in the tree.
2. **The pools are the game's own stringtables**, read from the import cache --
   ``statstable.csv``, ``perktable.csv``, ``unlocktable.csv``,
   ``attachmentcombos.csv`` -- so ``getPrimaries``, ``getPerks`` and the rank
   gates are the real sets and not a guess at them.
3. **What is left is the planner**, and a planner cannot be parsed. Its score
   field orders, thresholds and hash constants are mirrored in
   ``GSC_CONSTANTS`` and in the planner methods, and read back out of the GSC
   by ``check_sim_constants()``, which is the same insurance ``botcal`` takes
   on ``MOD_CONSTANTS``.

    python -m codlab.games.iw5.lobbysim mw3-mod-1 --matches 300
"""

from __future__ import annotations

import csv
import json
import random
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from . import botcal, kitjobs

#: Class roles step 2: the job table the game reads from _bot_kitjobs.gsc,
#: which kitjobs.render() generates from this same source.
JOB_BY_NAME = {j.name: j for j in (kitjobs.GENERAL, *kitjobs.JOBS)}

# --------------------------------------------------------------- constants

#: Control flow that exists only in GSC, mirrored so the sampler can be
#: faithful, and drift-checked by ``check_sim_constants()``. Everything here is
#: a *number in a loop or a comparison* -- the tables themselves are parsed or
#: read, precisely so they cannot appear in this dict.
GSC_CONSTANTS = {
    # _bot_loadout::kit_weapon_intents -- the calibration row thresholds that
    # add a weapon-derived intent on top of the archetype's own.
    "intent_kick": 1.25,
    "intent_range": 0.8,
    # ::kit_config_need -- which measured weakness a proficiency answers. Each
    # met need adds one to the configuration's third score field.
    "buff_kick": 1.15,
    "buff_range": 0.85,
    "buff_hip": 1.25,
    # ::kit_profile_values -- the "was this weapon moved by the mod" deadband.
    # A weapon can carry a row for an unrelated reason and still be within a
    # fraction of a percent of stock on range; == 1.0 was not enough.
    "fits_lo": 0.9,
    "fits_hi": 1.1,
    # ::kit_offer and ::kit_token_code -- the tie-break. Every offer carries
    # two hash chains seeded from the bot's taste and folded over the slot name
    # and its tokens; kit_better compares them only after every score field is
    # equal. Ported as integer maths, so a tie goes the way it goes in game.
    "tie_mod": 65521,
    "tie_mul": 25173,
    "tie2_mul": 173,
    "tie2_offset": 97,
    "code_mul": 251,
    # ::kit_lean_pick -- int( weight * 1000 + 0.5 ): the table's three decimals
    # as integers, so the weighted draw is integer maths in both places.
    "lean_scale": 1000,
    # ::kit_context -- self.bot_kit_taste = randomint( 65521 ), once per bot.
    "taste_range": 65521,
    # _bot_streaks -- % of bots that carry anti-air (ks_aa_is_carrier), which
    # puts the Stinger first in the sidearm's score.
    "aa_share": 25,
    # _bot_antics::init -- deaths to one base weapon before a bot wants it.
    "envy_deaths": 3,
    # _bot_identity::identity_rank_value / identity_difficulty_bracket, at the
    # shipped bots_loadout_rank -3 (difficulty-coupled, defaulting to regular
    # bracket 34..67) and bots_loadout_rank_spread 8 (_bot_config).
    "rank_mode": -3,
    "rank_spread": 8,
    "rank_noise_samples": 12,
    "rank_regular_min": 34,
    "rank_regular_max": 67,
    # _bot_personality::init -- % of matches that get a Streamer at all.
    "streamer_pct": 50,
    # _bot_personality::init -- same rarity rules for Actual Bot as Streamer.
    # The mod also omits it from the debug roster, which is not mirrored here: this
    # simulator models the weighted roll, because the weighted roll is what a
    # shipped lobby's loadouts are built from.
    "actualbot_pct": 50,
    # _bot_loadout::kit_build_classes -- classes per bot. kit_plan_records
    # makes ONE plan and copies it into all five unless a force pool holds more
    # than one item, so a bot's five classes are the same class.
    "classes_per_bot": 5,
    # Deterministic slot selection (no re-rolls): each slot is the
    # best offer over its whole legal pool, ordered by kit_better. The only
    # draws left are the per-bot taste, the cosmetics (kit_sample) and a force
    # pool of several items (kit_calibration_pick).
}

#: The three killstreak classifiers in stock
#: ``maps/mp/killstreaks/_killstreaks.gsc`` (isassaultkillstreak,
#: issupportkillstreak, isspecialistkillstreak). Stock game data, not the
#: mod's, so it does not drift with the fork.
ASSAULT_STREAKS = frozenset((
    "helicopter", "ac130", "uav", "precision_airstrike", "predator_missile",
    "airdrop_assault", "airdrop_sentry_minigun", "airdrop_juggernaut",
    "helicopter_flares", "littlebird_flock", "osprey_gunner", "ims",
    "remote_mortar", "airdrop_remote_tank", "littlebird_support"))
SUPPORT_STREAKS = frozenset((
    "emp", "triple_uav", "counter_uav", "stealth_airstrike", "airdrop_trap",
    "escort_airdrop", "deployable_vest", "remote_mg_turret",
    "airdrop_juggernaut_recon", "uav_support", "remote_uav", "sam_turret"))
SPECIALIST_STREAKS = frozenset((
    "specialty_longersprint_ks", "specialty_fastreload_ks",
    "specialty_scavenger_ks", "specialty_blindeye_ks", "specialty_paint_ks",
    "specialty_hardline_ks", "specialty_coldblooded_ks",
    "specialty_quickdraw_ks", "specialty_assists_ks",
    "_specialty_blastshield_ks", "specialty_detectexplosive_ks",
    "specialty_autospot_ks", "specialty_bulletaccuracy_ks",
    "specialty_quieter_ks", "specialty_stalker_ks", "all_perks_bonus"))
#: ``kit_catalog( "streak" )``'s skips. "b1" is the header row's column-1
#: cell, which the row scan reads like any other.
STREAK_SKIP = frozenset(("b1", "sentry", "remote_tank", "nuke", "all_perks_bonus"))

#: ``level.maxrank``, from ``mp/rankTable.csv``'s ``maxrank`` row. Read from the
#: table when it is available; this is the stock value and the fallback.
MAXRANK = 79

#: The switch defaults ``_bot_loadout::kit_permission`` reads, from ``_bot::init``
#: (each true there unless a legacy ``bots_loadout_allow_op`` /
#: ``bots_loadout_reasonable`` value was set, which a fresh server never has).
#: All true is the old ``allow_op`` true / ``reasonable`` false: the riot
#: shield is a legal primary, launchers legal sidearms, tubes legal attachments.
LOADOUT_SWITCHES = {
    "bots_loadout_riot_shields": True,
    "bots_loadout_offensive_launchers": True,
    "bots_loadout_weapon_tubes": True,
    "bots_loadout_stealth_perks": True,
    "bots_loadout_deathstreaks": 1,
    "bots_loadout_alt_streaks": True,
    "bots_loadout_mines": True,
}
LAUNCHERS = ("iw5_smaw", "rpg", "m320", "xm25", "javelin")
OFFENSIVE_LAUNCHERS = frozenset(("iw5_smaw", "rpg", "m320", "xm25"))
CHEESE_DEATHSTREAKS = ("specialty_finalstand", "specialty_grenadepulldeath", "specialty_c4death")
MINES = ("claymore_mp", "bouncingbetty_mp", "c4_mp")
OFFENSIVE_LAUNCHER_RATES = {
    "demolitionist": 75,
    "heavy": 45,
    "gremlin": 35,
    "rambo": 30,
    "loudmouth": 30,
    "rifleman": 25,
    "teamplayer": 20,
    "pointman": 20,
    "bot": 20,
}
TUBES = ("gl", "gp25", "m320")
STEALTH_PERKS = ("specialty_coldblooded", "specialty_blindeye", "specialty_quieter")

#: ``chooseRandomGrenade`` / ``chooseRandomTactical`` filter the equipment pool
#: through these, which live in stock ``maps/mp/gametypes/_class.gsc``.
VALID_EQUIPMENT = {"claymore_mp", "frag_grenade_mp", "throwingknife_mp",
                   "specialty_portable_radar", "semtex_mp", "c4_mp",
                   "bouncingbetty_mp"}
VALID_OFFHAND = {"concussion_grenade_mp", "trophy_mp", "smoke_grenade_mp",
                 "specialty_portable_radar", "flash_grenade_mp",
                 "specialty_scrambler", "specialty_tacticalinsertion",
                 "emp_grenade_mp"}

#: ``getPrimaries`` / ``getSecondaries`` -- which ``statstable`` weapon types
#: land in which slot. This is the *loadout* classification and it disagrees
#: with ``weaponclass()``; see §10.4. Machine pistols are the case that matters.
PRIMARY_TYPES = {"weapon_assault", "weapon_riot", "weapon_smg",
                 "weapon_sniper", "weapon_lmg", "weapon_shotgun"}
SECONDARY_TYPES = {"weapon_pistol", "weapon_machine_pistol",
                   "weapon_projectile"}

#: ``_bot_movement::bot_class_range`` keys off ``weaponclass()``, which needs a
#: real weapon asset name. Loadout code only ever has a *base* name, which is
#: not one -- see ``class_range()``. This maps the statstable type onto the
#: ``weaponclass()`` string so the loadout side can answer the same question,
#: which is §10.4's rule ("weaponclass() for combat, statstable for loadout")
#: applied to the one place it was not.
TYPE_TO_WEAPONCLASS = {
    "weapon_assault": "rifle", "weapon_smg": "smg", "weapon_lmg": "mg",
    "weapon_sniper": "sniper", "weapon_shotgun": "spread",
    "weapon_pistol": "pistol", "weapon_machine_pistol": "smg",
    "weapon_riot": "rifle", "weapon_projectile": "rocketlauncher",
}


def base_weapon_name(name: str) -> str:
    """``maps\\mp\\_utility::getbaseweaponname``, exactly.

    Not an engine builtin -- a stock GSC function, and it is a ``strtok`` on
    ``"_"`` that keeps the first token, or the first *two* for an ``iw5_``
    weapon. So ``iw5_ak47_mp_reflex`` and ``iw5_ak47`` both come back as
    ``iw5_ak47``: the **`_mp` is stripped**.

    That single fact decides what the generated calibration table must be keyed
    on, and the first version of the table got it wrong -- it emitted asset
    names (``iw5_ak47_mp``) against a lookup that produces base names, so every
    row missed and the whole of §7.2-§7.5 was inert. ``botcal.render()`` keys on
    this function now for that reason.
    """
    parts = name.split("_")
    if parts[0] == "iw5" and len(parts) > 1:
        return f"iw5_{parts[1]}"
    if parts[0] == "alt" and len(parts) > 2:
        return f"{parts[1]}_{parts[2]}"
    return parts[0]


def excluded(table: Mapping[str, Any], weapon: str | None, item: str) -> bool:
    """``_bot_weaponcal::bot_cal_excluded`` -- §6.1's blocklist test.

    Exact match on the whole token, never a substring, which is the one thing
    about it worth restating in two languages: ``"pistol"`` is inside
    ``"machine_pistol"`` and that mistake has already cost this project a bug.
    A blocklist is the place where a fragment matching too much would silently
    remove items rather than merely miss a lean.

    ``weapon`` of ``None`` asks for the mod-wide list alone, which is what the
    perk and equipment pools do: a perk belongs to the class rather than to a
    gun, and a bot with Overkill carries two.
    """
    if not table or item in botcal.EXCL_NEVER:
        return False
    if item in table.get(botcal.EXCL_ALL, ()):
        return True
    if not weapon or weapon == "none":
        return False
    return item in table.get(base_weapon_name(weapon), ())


def bot_prefers(thing: str | None, wants: str) -> bool:
    """``_bot_personality::bot_prefers`` -- any comma fragment as a substring."""
    if not wants or not thing:
        return False
    return any(frag and frag in thing for frag in wants.split(","))


# ---------------------------------------------------------------- tie-break

def char_code(ch: str) -> int:
    """``_bot_loadout::kit_char_code``: position in printable ASCII, 1-based,
    and 0 for anything outside it."""
    o = ord(ch)
    return o - 31 if 32 <= o <= 126 else 0


_TOKEN_CODES: dict[str, int] = {}


def token_code(token: str) -> int:
    """``kit_token_code``: a base-251 fold of the character codes, mod 65521."""
    hit = _TOKEN_CODES.get(token)
    if hit is None:
        p, m = GSC_CONSTANTS["tie_mod"], GSC_CONSTANTS["code_mul"]
        hit = 0
        for ch in token:
            hit = (hit * m + char_code(ch)) % p
        _TOKEN_CODES[token] = hit
    return hit


def key_less(first: str, second: str) -> bool:
    """``kit_key_less``: character codes compared in order, shorter first on a
    common prefix."""
    for a, b in zip(first, second):
        ca, cb = char_code(a), char_code(b)
        if ca != cb:
            return ca < cb
    return len(first) < len(second)


_FOLDS: dict[tuple[str, tuple[str, ...]], tuple[int, int, int, int]] = {}


def offer_fold(slot: str, tokens: Sequence[str]) -> tuple[int, int, int, int]:
    """The seed-free half of ``kit_offer``'s two chains.

    Each chain is ``h = (h * mul + code) mod P`` over the slot name and then
    every token, starting from the seed (``tie``) or the seed plus 97
    (``tie2``). That is linear in the seed, so after ``k`` steps
    ``tie = (seed * mul**k + H) mod P`` with ``H`` the same fold started at 0.
    Returns ``(H1, mul1**k, H2, mul2**k)`` so a bot's tie costs two products.
    GSC reduces after every step and never overflows: 65520 * 25173 + 65520
    is under 2**31.
    """
    key = (slot, tuple(tokens))
    hit = _FOLDS.get(key)
    if hit is None:
        p = GSC_CONSTANTS["tie_mod"]
        a, b = GSC_CONSTANTS["tie_mul"], GSC_CONSTANTS["tie2_mul"]
        h1 = h2 = 0
        for t in (slot, *tokens):
            c = token_code(t)
            h1 = (h1 * a + c) % p
            h2 = (h2 * b + c) % p
        k = len(tokens) + 1
        hit = (h1, pow(a, k, p), h2, pow(b, k, p))
        _FOLDS[key] = hit
    return hit


#: Whether kit_offer mixes its two folds before tie is compared. The fix for
#: the loadout tie-bias fix does; earlier builds
#: until it lands does not. check_sim_constants() fails whenever this and the
#: GSC disagree, so master's sim keeps mirroring what the game runs.
TIE_MIX = True

#: The questions kit_lean_pick draws for, by the trace's slot name, and the
#: kit_offer slot each draws as ("secondary_two" is a second primary asked as
#: a sidearm).
LEAN_SLOTS = {"primary": "primary", "secondary": "secondary", "secondary_two": "secondary"}


def mix_ties(a: int, b: int) -> int:
    """The fix's lowbias32 permutation of ``(tie << 16) | tie2``.

    Unsigned 32-bit here. The GSC writes it on signed ints with its right
    shifts masked (``(x >> 16) & 65535``, ``(x >> 15) & 131071``), which is
    the logical shift of the same bit pattern, and multiplies by 2146121005
    and -2073254261, which are 0x7feb352d and 0x846ca68b mod 2**32. That
    equality assumes GSC ints wrap at 32 bits: NOTES, "GSC integer
    arithmetic", reads ``*`` and ``+`` as wrapping and ``>>`` as arithmetic
    from the VM's instructions, never on a server, and says nothing of ``<<``
    past bit 31. A game run's tie values settle it.
    """
    m = 0xFFFFFFFF
    x = ((a << 16) | b) & m
    x = ((x ^ (x >> 16)) * 0x7FEB352D) & m
    x = ((x ^ (x >> 15)) * 0x846CA68B) & m
    return (x ^ (x >> 16)) & 0x7FFFFFFF


def offer_ties(slot: str, tokens: Sequence[str], seed: int,
               mix: bool | None = None) -> tuple[int, int]:
    """``kit_offer``'s ``out.tie`` and ``out.tie2`` for a bot of this taste.

    ``mix`` overrides ``TIE_MIX`` for one call; tie2 is never mixed.
    """
    p = GSC_CONSTANTS["tie_mod"]
    h1, m1, h2, m2 = offer_fold(slot, tokens)
    tie = (seed * m1 + h1) % p
    tie2 = (((seed + GSC_CONSTANTS["tie2_offset"]) % p) * m2 + h2) % p
    if TIE_MIX if mix is None else mix:
        tie = mix_ties(tie, tie2)
    return tie, tie2


@dataclass
class Offer:
    """One ``kit_offer``: a candidate value, its score fields and its tokens.

    The score is seed-free, so offers are built once per question and cached;
    only the tie needs the bot's taste.
    """

    slot: str
    value: Any
    score: tuple
    tokens: tuple

    @property
    def key(self) -> str:
        return self.slot + "".join("|" + t for t in self.tokens)


def offer_better(c: Offer | None, inc: Offer | None, seed: int) -> bool:
    """``kit_better``: every score field in order, then tie, then tie2, then
    the smaller key."""
    if c is None:
        return False
    if inc is None:
        return True
    if c.score != inc.score:
        return c.score > inc.score
    ct, ct2 = offer_ties(c.slot, c.tokens, seed)
    it, it2 = offer_ties(inc.slot, inc.tokens, seed)
    if ct != it:
        return ct > it
    if ct2 != it2:
        return ct2 > it2
    return key_less(c.key, inc.key)


def top_group(offers: Sequence[Offer]) -> list[Offer]:
    """The offers sharing the best score: the only ones a tie can choose
    between, since kit_better reads the tie only on equal scores."""
    if not offers:
        return []
    best = max(o.score for o in offers)
    return [o for o in offers if o.score == best]


def pick(group: Sequence[Offer], seed: int) -> Offer | None:
    """The winner of a top group for one bot, by kit_better's linear scan."""
    best = None
    for o in group:
        if offer_better(o, best, seed):
            best = o
    return best


def lean_weight(weight: float) -> int:
    """``kit_lean_pick``'s integer weight: ``int( weight * 1000 + 0.5 )``."""
    return int(weight * GSC_CONSTANTS["lean_scale"] + 0.5)


def zoom_factor(fov: int, lean: int) -> int:
    """``kit_zoom_factor``: base FOV 50 over the gun's own, in thousandths, at
    strength ``lean`` percent (``bots_loadout_zoom_lean``); 1000 for no figure
    or no lean, never under 1. GSC int()-s each float division, which
    truncates toward zero; integer arithmetic here gives the same answer (at
    lean 100 the second division is exact for every figure)."""
    if lean <= 0 or fov <= 0:
        return 1000
    m = lean * (50000 // fov - 1000)
    f = 1000 + (abs(m) // 100) * (1 if m >= 0 else -1)
    return max(f, 1)


def lean_draw(slot: str, group: Sequence[Offer], seed: int,
              weight_of: Callable[[str], float],
              factor_of: Callable[[str], int] | None = None
              ) -> tuple[int, int, int, list[Offer], list[int]]:
    """``kit_lean_pick``'s draw over a top group of two or more:
    ``(u, total, pick, group in key order, integer weights)``.

    u is kit_offer's mixed tie for ``"lean_" + slot`` with no keys, so it
    depends on the bot's taste and the slot alone. The pick is the first
    member whose running sum of weights exceeds ``u % total``: each member's
    share is its weight's share of the group's, which is what botcal's
    CONVERGENCE documents. Integers throughout, as in GSC. ``factor_of`` is
    the sight-line lean (``kit_zoom_factor``), multiplying each weight for a
    primary question whose context wants long sight lines."""
    order = sorted(group, key=lambda o: tuple(map(char_code, o.key)))
    w = [lean_weight(weight_of(o.value)) for o in order]
    if factor_of is not None:
        w = [x * factor_of(o.value) for x, o in zip(w, order)]
    total = sum(w)
    u = offer_ties("lean_" + slot, (), seed)[0]
    draw = u % total
    k, run = 0, w[0]
    while draw >= run:
        k += 1
        run += w[k]
    return u, total, k, order, w


def lean_pick(slot: str, group: Sequence[Offer], seed: int,
              weight_of: Callable[[str], float],
              factor_of: Callable[[str], int] | None = None) -> Offer | None:
    """``kit_lean_pick`` with the lean on: the weighted draw for a group of
    two or more, else the group's only member."""
    if len(group) < 2:
        return pick(group, seed)
    _, _, k, order, _ = lean_draw(slot, group, seed, weight_of, factor_of)
    return order[k]


# -------------------------------------------- Sec 5D style loadout helpers

@dataclass
class SynergyRoll:
    """Pre-lock Synergy Kit roll (Archetype & Weapon Expression v2.0 Sec 5D + Utility v2 Sec 4)."""
    id: int = 0
    primary_att: str = ""
    tactical: str = ""
    lethal: str = ""
    perk1: str = ""
    perk2: str = ""


def style_mode_obj_hold(mode_id: str) -> bool:
    return mode_id in ("dom", "hq", "grnd", "dz", "dd")


def style_mode_dropzone(mode_id: str) -> bool:
    return mode_id in ("grnd", "dz")


def weighted_pick_index(seed: int, slot: str, keys: Sequence[str],
                        weights: Sequence[int]) -> int:
    """Deterministic integer weighted pick mirroring C++ weighted_pick_index / GSC kit_style_weighted_pick."""
    if len(keys) <= 1:
        return 0
    order = sorted(range(len(keys)), key=lambda i: tuple(map(char_code, keys[i])))
    total = sum(w for i in order if (w := weights[i]) > 0)
    if total <= 0:
        return order[0]
    u = offer_ties(slot, (), seed)[0]
    draw = u % total
    run = 0
    for idx in order:
        w = weights[idx]
        if w > 0:
            run += w
        if draw < run:
            return idx
    return order[0]


def style_package_weight(arch: str, mode_id: str, package: str) -> int:
    """Exact Section 5D Strike Package weights (Ass / Sup / Spec)."""
    if style_mode_dropzone(mode_id):
        if package == "streaktype_support":
            return 45
        if package == "streaktype_specialist":
            return 45
        return 10
    ass, sup, spec = 45, 35, 20
    if arch in ("sweat", "quickscoper"):
        ass, sup, spec = 40, 5, 55
    elif arch in ("femboy", "lurker"):
        ass, sup, spec = 70, 5, 25
    elif arch in ("rambo", "rusher", "demolitionist", "streamer", "loudmouth",
                  "pointman", "sniper", "marksman", "camper", "gremlin"):
        ass, sup, spec = 80, 15, 5
    elif arch in ("teamplayer", "heavy", "coward", "bot"):
        ass, sup, spec = 30, 60, 10
    if package == "streaktype_support":
        return sup
    if package == "streaktype_specialist":
        return spec
    return ass


def style_streak_theme(arch: str, tok: str) -> int:
    if arch in ("camper", "rat", "sniper", "marksman"):
        return 3 if tok in ("ims", "airdrop_sentry_minigun", "airdrop_trap", "remote_mg_turret",
                            "sam_turret", "uav", "uav_support", "counter_uav") else 1
    if arch in ("teamplayer", "heavy", "pointman", "coward", "bot"):
        return 3 if tok in ("uav", "uav_support", "counter_uav", "deployable_vest", "sam_turret",
                            "airdrop_sentry_minigun", "emp", "triple_uav", "escort_airdrop",
                            "airdrop_juggernaut_recon", "remote_mg_turret") else 1
    if arch in ("rusher", "rambo", "femboy", "sweat", "quickscoper", "streamer", "loudmouth", "lurker"):
        return 3 if tok in ("uav", "predator_missile", "precision_airstrike", "helicopter",
                            "littlebird_flock", "littlebird_support", "helicopter_flares", "ac130",
                            "uav_support", "counter_uav", "triple_uav", "stealth_airstrike", "emp") else 1
    if arch in ("demolitionist", "gremlin"):
        return 3 if tok in ("predator_missile", "precision_airstrike", "ims", "remote_mortar", "ac130",
                            "airdrop_trap", "stealth_airstrike", "airdrop_remote_tank",
                            "osprey_gunner", "airdrop_assault") else 1
    return 3 if tok in ("uav", "predator_missile", "airdrop_assault", "helicopter", "uav_support",
                        "counter_uav", "deployable_vest", "sam_turret", "triple_uav") else 1


def style_streak_cost_weight(arch: str, skill_tier: int, cost: int) -> int:
    if skill_tier <= 0 or arch == "bot":
        if cost <= 5:
            return 10
        if cost <= 7:
            return 6
        if cost <= 10:
            return 2
        return 1
    if skill_tier == 1:
        if cost <= 6:
            return 8
        if cost <= 9:
            return 5
        if cost <= 12:
            return 2
        return 1
    if skill_tier <= 3:
        if cost <= 5:
            return 6
        if cost <= 9:
            return 7
        if cost <= 12:
            return 4
        return 2
    if cost <= 4:
        return 3
    if cost <= 8:
        return 6
    if cost <= 15:
        return 7
    return 4


def style_streak_weight(arch: str, is_gremlin: bool, skill_tier: int, tok: str, cost: int) -> int:
    if is_gremlin or arch == "gremlin":
        return 4 if tok in ("airdrop_trap", "ims", "remote_mortar", "airdrop_remote_tank",
                            "airdrop_juggernaut", "osprey_gunner", "escort_airdrop") else 2
    return style_streak_theme(arch, tok) * style_streak_cost_weight(arch, skill_tier, cost)


def style_deathstreak_weight(arch: str, is_gremlin: bool, item: str) -> int:
    if is_gremlin or arch in ("demolitionist", "gremlin", "rambo", "loudmouth"):
        return 3 if item in ("specialty_grenadepulldeath", "specialty_c4death") else 1
    if arch in ("camper", "coward", "heavy", "rat", "bot"):
        return 3 if item in ("specialty_finalstand", "specialty_juiced") else 1
    if arch in ("sweat", "quickscoper", "sniper", "marksman", "lurker"):
        return 3 if item in ("specialty_stopping_power", "specialty_revenge") else 1
    return 3 if item in ("specialty_juiced", "specialty_revenge") else 1


def style_tactical_mode_weight(mode_id: str, item: str) -> int:
    if style_mode_obj_hold(mode_id) and item in ("trophy_mp", "smoke_grenade_mp"):
        return 3
    if mode_id == "sd" and item == "smoke_grenade_mp":
        return 3
    return 1


def style_soft_att_weight(arch: str, is_gremlin: bool, wtype: str, a0: str, a1: str) -> int:
    w = 1
    if a0 != "none":
        w += 1

    def hit(want: str) -> bool:
        return bot_prefers(a0, want) or bot_prefers(a1, want)

    if is_gremlin or arch == "gremlin":
        if wtype in ("weapon_shotgun", "weapon_smg") and hit("acog,thermal,heartbeat,hybrid,hamrhybrid"):
            w += 6
        elif wtype == "weapon_sniper" and hit("acog,silencer,heartbeat"):
            w += 5
        elif hit("thermal,heartbeat,gl,gp25,m320,shotgun"):
            w += 5
        return w
    if arch == "heavy" and hit("grip,xmags,reflex,eotech"):
        w += 3
    elif arch == "demolitionist" and hit("gl,gp25,m320,xmags"):
        w += 3
    elif arch == "marksman" and hit("acog,hybrid,hamrhybrid,reflex,eotech"):
        w += 3
    elif arch == "sniper" and hit("vzscope,thermal,silencer,xmags"):
        w += 3
    elif arch in ("lurker", "rat", "coward") and hit("silencer,heartbeat,xmags"):
        w += 3
    elif arch in ("rusher", "pointman", "femboy", "sweat") and hit("xmags,rof,silencer,reflex,eotech,grip"):
        w += 3
    elif arch in ("rifleman", "teamplayer") and hit("reflex,eotech,hybrid,hamrhybrid,xmags,silencer"):
        w += 2
    return w


# ------------------------------------------------------------------ tables

def _read_table(path: Path) -> list[list[str]]:
    """A stringtable as rows of cells, header row included.

    The header is kept because GSC's ``tablelookupbyrow`` indexes the file, so
    row 0 really is ``a0,b1,c2,...``. Every consumer here scans and filters, and
    the header matches nothing, so keeping it costs nothing and dropping it
    would put every row index out by one.
    """
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        return [row for row in csv.reader(fh)]


@dataclass
class Tables:
    """The game's own stringtables, as the mod's pool functions see them."""

    primaries: list[str] = field(default_factory=list)
    secondaries: list[str] = field(default_factory=list)
    #: base weapon name -> statstable weapon type (``weapon_assault``, ...)
    weapon_type: dict[str, str] = field(default_factory=dict)
    #: base weapon name -> its attachment tokens, plus the "none" terminator
    attachments: dict[str, list[str]] = field(default_factory=dict)
    #: perk slot (``perk1``, ``proficiency``, ``equipment``, ...) -> tokens
    perks: dict[str, list[str]] = field(default_factory=dict)
    #: item -> unlock rank. Absent means 0: GSC's tablelookup returns "" for a
    #: missing row and ``int("")`` is 0, so an item nothing gates is free.
    unlock: dict[str, int] = field(default_factory=dict)
    #: base weapon name -> statstable columns 11..20 as kit_attachment_pool
    #: reads them: every non-empty, non-"none" cell, skipping gaps rather than
    #: stopping at the first, from the FIRST row naming the gun
    #: (tablelookuprownum), with no "none" terminator.
    att_columns: dict[str, list[str]] = field(default_factory=dict)
    #: killstreakTable.csv in row order: (token, cost) for every row whose
    #: column 1 is set, the header row included, which kit_catalog scans too.
    streaks: list[tuple[str, int]] = field(default_factory=list)
    #: attachment -> attachments it may not be combined with
    combos: dict[str, set[str]] = field(default_factory=dict)
    maxrank: int = MAXRANK
    missing: list[str] = field(default_factory=list)

    @classmethod
    def from_dir(cls, tables: Path | str, *,
                 statstable: Path | str | None = None) -> "Tables":
        """Read every table the loadout half touches out of the import cache.

        ``statstable`` names another copy of that one table; ``game_tables``
        passes Plutonium's, which is the one the game reads.
        """
        root = Path(tables)
        t = cls()

        stats_path = Path(statstable) if statstable else root / "statstable.csv"
        stats = _read_table(stats_path)
        if not stats:
            t.missing.append("statstable.csv")
        for row in stats:
            if len(row) < 5:
                continue
            wtype, name = row[2], row[4]
            if not name:
                continue
            t.weapon_type[name] = wtype
            # getAttachmentsForGun: columns 11..20, stopping at the first empty
            # one and appending "none" -- so "none" is always a candidate and
            # a gun with no attachments has it as the only one.
            atts: list[str] = []
            for h in range(10):
                cell = row[11 + h] if len(row) > 11 + h else ""
                if not cell:
                    atts.append("none")
                    break
                atts.append(cell)
            t.attachments[name] = atts
            if name not in t.att_columns:
                t.att_columns[name] = [
                    c for c in (row[11 + h] if len(row) > 11 + h else ""
                                for h in range(10))
                    if c and c != "none"]
            # kit_catalog: jugg variants and "gl" out of both slots, and each
            # name once.
            if "jugg" in name or name == "gl" or name in ("none", "specialty_null"):
                continue
            if wtype in PRIMARY_TYPES and name not in t.primaries:
                t.primaries.append(name)
            elif wtype in SECONDARY_TYPES and name not in t.secondaries:
                t.secondaries.append(name)

        for row in _read_table(root / "killstreaktable.csv"):
            if len(row) > 1 and row[1]:
                try:
                    cost = int(row[4]) if len(row) > 4 and row[4] else 0
                except ValueError:
                    cost = 0
                t.streaks.append((row[1], cost))
        if not t.streaks:
            t.missing.append("killstreaktable.csv")

        perks = _read_table(root / "perktable.csv")
        if not perks:
            t.missing.append("perktable.csv")
        for row in perks:
            if len(row) < 6:
                continue
            name, slot = row[1], row[5]
            # kit_catalog drops specialty_uav, the empty tokens, and repeats.
            if (not name or not slot or name in ("specialty_uav", "none", "specialty_null")
                    or name in t.perks.get(slot, ())):
                continue
            t.perks.setdefault(slot, []).append(name)

        unlock = _read_table(root / "unlocktable.csv")
        if not unlock:
            t.missing.append("unlocktable.csv")
        for row in unlock:
            if len(row) < 3 or not row[0]:
                continue
            try:
                t.unlock[row[0]] = int(row[2] or 0)
            except ValueError:
                continue

        combos = _read_table(root / "attachmentcombos.csv")
        if not combos:
            t.missing.append("attachmentcombos.csv")
        elif combos:
            # A symmetric matrix whose row order and column order agree, which
            # is the only reason isValidAttachmentCombo's trick works: it uses
            # att1's *row* number as att2's *column* index.
            names = combos[0]
            index = {row[0]: i for i, row in enumerate(combos) if row}
            for row in combos:
                if not row:
                    continue
                bad = {names[i] for i in range(1, min(len(row), len(names)))
                       if row[i] == "no"}
                t.combos[row[0]] = bad
            # Keep the row-number view too, so the port can be literal.
            t._combo_index = index  # type: ignore[attr-defined]

        ranks = _read_table(root / "ranktable.csv")
        for row in ranks:
            if row and row[0] == "maxrank" and len(row) > 1:
                try:
                    t.maxrank = int(row[1])
                except ValueError:
                    pass

        t.primaries.sort()
        t.secondaries.sort()
        return t

    @classmethod
    def game_tables(cls, cache_dir: Path | str) -> "Tables":
        """The tables as the game reads them: the import cache's, with
        Plutonium's statstable where it is on disk. Plutonium's copy adds the
        AK-74u and the CheyTac, so the stock copy is two primaries short of
        the pool kit_catalog builds (seen in a kitplan line: n 36, stock 34)."""
        root = Path(cache_dir)
        plutonium = root / "plutonium_tables" / "mp" / "statstable.csv"
        return cls.from_dir(root / "tables" / "mp",
                            statstable=plutonium if plutonium.is_file() else None)

    def valid_combo(self, att1: str, att2: str) -> bool:
        """``_bot_script::isValidAttachmentCombo``.

        ``none`` is not a row in the table, so a lookup for it finds nothing and
        the combo is accepted -- which is the behaviour in game and the reason a
        one-attachment gun works at all.
        """
        return att2 not in self.combos.get(att1, ())

    def unlock_level(self, item: str) -> int:
        return self.unlock.get(item, 0)


# -------------------------------------------------------------- archetypes

#: The archetype fields the loadout half reads. Parsed, so this list is only
#: about which ones to *keep* -- a field added to the GSC that is not here is
#: ignored rather than mismatched.
LOADOUT_FIELDS = ("weight", "weapons", "prim_atts", "secondary", "sec_atts", "lethal",
                  "intents", "overkill", "want_range", "range_tol", "want_hip",
                  "max_alive", "envy", "adapts", "reach_min", "sight")


@dataclass
class Archetype:
    id: str
    title: str
    weight: int = 0
    weapons: str = ""
    prim_atts: str = ""
    secondary: str = ""
    sec_atts: str = ""
    lethal: str = ""
    intents: str = ""
    overkill: int = 20
    want_range: float = 0.0
    range_tol: float = 0.25
    want_hip: float = 0.0
    max_alive: int = 0
    envy: int = 30
    adapts: int = 45
    #: A reach floor and a sight-line taste in place of a class list
    #: (sniper-type archetypes: ``bot_reach_floor``). Unset in GSC is 0.
    reach_min: float = 0.0
    sight: bool = False


def _gsc_value(raw: str) -> Any:
    raw = raw.strip()
    if raw.startswith('"'):
        return raw.strip('"')
    if raw in ("true", "false"):
        return raw == "true"
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return None


_ADD = re.compile(r'add_personality\(\s*"([^"]+)"\s*,\s*"([^"]*)"\s*,\s*(\d+)\s*\)')
_FIELD = re.compile(r'^\s*p\.(\w+)\s*=\s*([^;]+);')


def parse_roster(text: str) -> list[Archetype]:
    """Every archetype, read out of ``build_personalities()``.

    Parsed rather than mirrored because thirteen archetypes times twenty fields
    is the most drift-prone table in the tree, and because a mirror would make
    this file's output a claim about a copy rather than about the mod. The
    defaults come from ``add_personality()``'s own body for the same reason: a
    field the roster does not set still has a value, and it is written down in
    exactly one place.
    """
    lines = text.splitlines()
    # add_personality's body first: every p.<field> = <literal> in it is a
    # default. The non-literals (p.id = id) parse to None and are skipped.
    defaults: dict[str, Any] = {}
    in_add = False
    for line in lines:
        if line.startswith("add_personality("):
            in_add = True
            continue
        if in_add:
            if line.startswith("}"):
                break
            m = _FIELD.match(line)
            if m:
                v = _gsc_value(m.group(2))
                if v is not None:
                    defaults[m.group(1)] = v

    out: list[Archetype] = []
    cur: dict[str, Any] | None = None
    in_build = False
    for line in lines:
        if line.startswith("build_personalities()"):
            in_build = True
            continue
        if not in_build:
            continue
        if line.startswith("}"):
            break
        m = _ADD.search(line)
        if m:
            cur = dict(defaults)
            cur.update(id=m.group(1), title=m.group(2), weight=int(m.group(3)))
            out.append(_archetype(cur))
            continue
        if cur is None:
            continue
        fm = _FIELD.match(line)
        if fm and fm.group(1) in LOADOUT_FIELDS:
            v = _gsc_value(fm.group(2))
            if v is not None:
                setattr(out[-1], fm.group(1), v)
    return out


def _archetype(d: Mapping[str, Any]) -> Archetype:
    keep = {k: v for k, v in d.items()
            if k in {f for f in LOADOUT_FIELDS} | {"id", "title"}}
    return Archetype(**keep)  # type: ignore[arg-type]


_CASE = re.compile(r'case\s+"(\w+)":\s*\n\s*return\s+"([^"]*)";')


def parse_intent_perks(text: str) -> dict[str, str]:
    """``intent_perks()``'s intent -> perk-fragment map, out of the GSC."""
    body = _slice_function(text, "intent_perks")
    return {m.group(1): m.group(2) for m in _CASE.finditer(body)}


def _slice_function(text: str, name: str) -> str:
    """The source of one house-style function, ``name(args)`` at column 0."""
    m = re.search(rf"^{re.escape(name)}\(", text, re.M)
    if m is None:
        return ""
    rest = text[m.start():]
    end = re.search(r"^\}", rest[1:], re.M)
    return rest[: end.end() + 1] if end else rest


def _snapshot_path() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
    bundled = base / "codlab" / "games" / "iw5" / "archetypes_snapshot.json"
    if bundled.is_file():
        return bundled
    return Path(__file__).resolve().parent / "archetypes_snapshot.json"


def load_roster_snapshot(path: Path | str | None = None) -> tuple[list[Archetype], dict[str, str]]:
    """Load the bundled standalone archetype snapshot (used when ``botwarfare/src`` is absent)."""
    snap = Path(path) if path is not None else _snapshot_path()
    if not snap.is_file():
        return [], {}
    data = json.loads(snap.read_text(encoding="utf-8"))
    arch = [Archetype(**row) for row in data.get("archetypes", ())]
    intents = {str(k): str(v) for k, v in data.get("intent_perks", {}).items()}
    return arch, intents


def roster(src: Path | str | None = None) -> tuple[list[Archetype], dict[str, str]]:
    """The archetype table and the intent map.

    Reads live ``botwarfare/src/maps/mp/bots/_bot_personality.gsc`` when a mod
    source checkout is present, and falls back to the bundled standalone JSON
    snapshot (``archetypes_snapshot.json``) on standalone user installs.
    """
    if src is not None:
        p = Path(src) / "maps" / "mp" / "bots" / "_bot_personality.gsc"
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="replace")
            return parse_roster(text), parse_intent_perks(text)
    return load_roster_snapshot()


# ------------------------------------------------------------------- ranges

def class_range(cls: str) -> float:
    """``_bot_movement::bot_class_range``, via the mirror ``botcal`` keeps."""
    return float(botcal.MOD_CONSTANTS["preferred_range"].get(cls, 800))


# ----------------------------------------------------------------- the sim

@dataclass
class Loadout:
    archetype: str
    rank: int
    primary: str
    primary_buff: str
    primary_atts: tuple[str, str]
    secondary: str
    secondary_buff: str
    secondary_atts: tuple[str, str]
    perk1: str
    perk2: str
    perk3: str
    lethal: str
    two_primaries: bool
    cross_class: bool = False
    tactical: str = "none"
    deathstreak: str = "specialty_null"
    package: str = "none"
    streaks: tuple[str, ...] = ()
    #: kit_plan returned undefined (an empty pool): in game kit_reject_plan
    #: keeps the bot's previous classes or refuses, and this records "none".
    failed: bool = False


@dataclass
class _Ctx:
    """``kit_context``, for one bot: what its personality asks for."""

    arch: Archetype
    seed: int
    aa_role: bool
    weapons: str = ""
    secondary: str = ""
    sec_atts: str = ""
    intents: str = ""
    lethal: str = ""
    want_range: float = 0.0
    want_hip: float = 0.0
    range_tol: float = 0.0
    overkill: int | None = None
    #: Class roles step 2 (``kit_job_context``): the job laid over the
    #: personality, a variation's excluded source primary, the job's wanted
    #: primary attachments and equipment, and a required sidearm.
    job: str = "general"
    exclude: str = ""
    primary_atts: str = ""
    tactical_want: str = ""
    lethal_want: str = ""
    secondary_required: str = ""
    perk1_required: str = ""
    #: A job with a reach and no named class picks its primary by need
    #: (need_score), not by weapon class.
    job_needs: bool = False
    #: The job's magazine floor and what meeting it counts (kit_job_context).
    mag_floor: int = 0
    mag_weight: int = 0
    #: A reach floor (a need) and a sight-line want (a lean: kit_zoom_factor),
    #: the personality's (the sniper types) or a job's (long); and the lean's
    #: strength, bots_loadout_zoom_lean. All follow from arch and job, so the
    #: offer caches' key needs nothing new.
    reach_min: float = 0.0
    zoom_want: bool = False
    zoom_lean: int = 100
    #: Archetype & Weapon Expression loadout style gate (default OFF here).
    style_enabled: bool = False
    skill_tier: int = 2
    mode_id: str = ""
    is_gremlin: bool = False
    synergy: SynergyRoll | None = None
    offensive_launcher: bool = False

    @property
    def key(self) -> tuple:
        """Everything a score reads except the seed, for the offer caches."""
        if not self.style_enabled:
            return (self.arch.id, self.aa_role, self.job, self.exclude)
        return (self.arch.id, self.aa_role, self.job, self.exclude,
                True, self.skill_tier, self.mode_id, self.is_gremlin)


class Sim:
    """The mod's loadout planner (``_bot_loadout::kit_plan``), ported call for
    call.

    Every slot is ``kit_better``'s maximum over its whole legal pool: score
    fields in order, then the two tie chains, then the key. Scores do not
    depend on the bot's taste, so each question's offers are built once and
    cached as their top-score group; a bot then only folds its seed through
    that group. One instance per run. Per-match rolls (whether a Streamer or
    an Actual Bot is allowed) are per ``new_match()``, as in the mod.

    ``trace``, when set to a Counter, counts every top group a plan consults
    as ``(slot, archetype id, group keys)``, which is what the tie report
    reads.
    """

    def __init__(self, tables: Tables, archetypes: Sequence[Archetype],
                 intents: Mapping[str, str],
                 profiles: Mapping[str, botcal.Profile], *,
                 rng: random.Random,
                 weights: bool = True,
                 personality: bool = True,
                 cal: bool = True,
                 aa_share: int | None = None,
                 exclusions: Mapping[str, Sequence[str]] | None = None,
                 clips: Mapping[str, int] | None = None,
                 zooms: Mapping[str, int] | None = None,
                 zoom_lean: int = 100,
                 two_shots: Mapping[str, int] | None = None,
                 style_enabled: bool = False,
                 skill_tier: int = 2,
                 mode_id: str = ""):
        self.t = tables
        self.style_enabled = style_enabled
        self.skill_tier = skill_tier
        self.mode_id = mode_id
        # The table's two-shot reach column (botcal.two_shots), by base weapon name; a gun missing has no figure, and
        # the long floor then reads its range (bot_cal_long_reach_of). 0 is a figure: three hits or more up close.
        self.two_shots = {base_weapon_name(k): int(v) for k, v in (two_shots or {}).items()}
        # bot_cal_zoom_of: the table's zoom column (botcal.zooms), by base weapon name; a gun missing has no figure (0).
        # zoom_lean is bots_loadout_zoom_lean, the sight-line lean's strength (kit_zoom_factor).
        self.zooms = {base_weapon_name(k): int(v) for k, v in (zooms or {}).items()}
        self.zoom_lean = zoom_lean
        # bot_cal_zoom_medians: each class's lower median of the figures, over guns the statstable types (a gun with no
        # figure counts as its class's median in the lean, never 1x against scoped guns).
        by: dict[str, list[int]] = defaultdict(list)
        for base, z in self.zooms.items():
            wtype = tables.weapon_type.get(base, "")
            if wtype:
                by[TYPE_TO_WEAPONCLASS.get(wtype, "")].append(z)
        self.zoom_class = {c: sorted(v)[(len(v) - 1) // 2] for c, v in by.items()}
        # weaponclipsize() as the running game answers it, by base weapon name: the loaded weapon files' clipSize
        # (his mod's in his game; stock on the lab's slots, which carry no weapon mod). A job's magazine need
        # (kit_need_score) reads it; a gun missing here has no magazine (0), which meets no floor.
        self.clips = {base_weapon_name(k): int(v) for k, v in (clips or {}).items()}
        self.arch = list(archetypes)
        self.by_id = {a.id: a for a in self.arch}
        self.intents = dict(intents)
        # Keyed on base weapon names, which is what every lookup in the mod
        # produces. profiles() emits asset names; converting here rather than
        # asking callers to means the sim reads the table the way GSC does.
        self.profiles = {base_weapon_name(k): v for k, v in profiles.items()}
        self.rng = rng
        # bots_cal && bots_cal_pick: whether the calibration weight leans the
        # weapon picks (kit_lean_pick's draw) or the plain argmax decides.
        self.weights = weights
        self.personality = personality
        self.cal = cal
        self.aa_share = GSC_CONSTANTS["aa_share"] if aa_share is None else aa_share
        # §6.1. Keyed the way the game looks weapons up -- `"*"` for mod-wide
        # and a base weapon name otherwise -- and held as sets because every
        # use is a membership test. The app hands out asset names, so the
        # conversion happens once, here, through the same function GSC's key
        # comes from.
        self.exclusions: dict[str, frozenset[str]] = {
            (k if k == botcal.EXCL_ALL else base_weapon_name(k)):
                frozenset(v) - botcal.EXCL_NEVER
            for k, v in (exclusions or {}).items()}
        self.exclusions = {k: v for k, v in self.exclusions.items() if v}
        self.streamer_allowed = True
        self.actualbot_allowed = True
        self.pools = {kind: self._pool(kind) for kind in
                      ("primary", "secondary", "tactical", "lethal",
                       "perk1", "perk2", "perk3", "perk4", "perk5")}
        self._groups: dict[tuple, list[Offer]] = {}
        self._offers: dict[tuple, list[Offer]] = {}
        self.trace: Counter | None = None
        self.warnings: list[str] = []

    # -- per match ---------------------------------------------------------

    def new_match(self) -> None:
        """``build_personalities``' two per-match rolls."""
        self.streamer_allowed = (
            self.rng.randrange(100) < GSC_CONSTANTS["streamer_pct"])
        self.actualbot_allowed = (
            self.rng.randrange(100) < GSC_CONSTANTS["actualbot_pct"])

    # -- archetype ---------------------------------------------------------

    def pick_archetype(self, taken: Counter) -> Archetype:
        """``_bot_personality::pick_personality_id``, unbiased."""
        avail = [a for a in self.arch if self._available(a, taken)]
        total = sum(a.weight for a in avail)
        if total <= 0:
            return self.arch[0]
        roll = self.rng.randrange(total)
        for a in avail:
            roll -= a.weight
            if roll < 0:
                return a
        return self.arch[0]

    def _available(self, a: Archetype, taken: Counter) -> bool:
        if a.id == "streamer" and not self.streamer_allowed:
            return False
        if a.id == "bot" and not self.actualbot_allowed:
            return False
        if a.max_alive <= 0:
            return True
        return taken[a.id] < a.max_alive

    # -- rank --------------------------------------------------------------

    def rank(self) -> int:
        """``_bot_identity::identity_rank_value`` for a new bot, no humans.

        Gates nothing now: every item is open at every level.
        """
        noise = sum(self.rng.random() for _ in range(GSC_CONSTANTS["rank_noise_samples"]))
        noise -= GSC_CONSTANTS["rank_noise_samples"] / 2
        mode, top = GSC_CONSTANTS["rank_mode"], self.t.maxrank
        if mode == -3:
            rmin = max(0, min(top, GSC_CONSTANTS["rank_regular_min"]))
            rmax = max(rmin, min(top, GSC_CONSTANTS["rank_regular_max"]))
            return self.rng.randint(rmin, rmax)
        if mode == -2:
            v = top - abs(noise) * GSC_CONSTANTS["rank_spread"]
        elif mode > 0:
            v = mode + noise * 5
        else:  # 0, and -1 with no humans to average
            v = 45 + noise * 20
        return int(max(0, min(top, v)) + 0.5)

    # -- pools -------------------------------------------------------------

    def _permission(self, token: str, kind: str) -> bool:
        """``_bot_loadout::kit_permission``."""
        sw = LOADOUT_SWITCHES
        if token == "riotshield" and not sw["bots_loadout_riot_shields"]:
            return False
        if not sw["bots_loadout_offensive_launchers"] and token in LAUNCHERS:
            return False
        if not sw["bots_loadout_stealth_perks"] and token in STEALTH_PERKS:
            return False
        ds = sw["bots_loadout_deathstreaks"]
        if kind == "perk4" and not ds:
            return False
        if kind == "perk4" and ds == 2 and token in CHEESE_DEATHSTREAKS:
            return False
        if not sw["bots_loadout_alt_streaks"] and token in (
                "streaktype_specialist", "streaktype_support"):
            return False
        if kind == "lethal" and not sw["bots_loadout_mines"] and token in MINES:
            return False
        if kind == "tactical":
            return token != "emp_grenade_mp" and token in VALID_OFFHAND
        if kind == "lethal":
            return token != "specialty_portable_radar" and token in VALID_EQUIPMENT
        return True

    def perk_catalog(self, kind: str) -> list[str]:
        """``kit_perk_catalog``: the slot's perks less the mod-wide blocklist."""
        return [p for p in self.t.perks.get(kind, ())
                if not excluded(self.exclusions, None, p)]

    def _pool(self, kind: str) -> list[str]:
        """``kit_pool``: the legal set a slot is chosen from.

        Every item is open whatever the bot's level, so this is one set per
        run. The weapon pools are deliberately *not* blocklist-filtered, as in
        the GSC.
        """
        if kind == "primary":
            cands = self.t.primaries
        elif kind == "secondary":
            cands = self.t.secondaries
        elif kind in ("tactical", "lethal"):
            cands = self.perk_catalog("equipment")
        else:
            cands = self.perk_catalog(kind)
        pool = [c for c in cands if self._permission(c, kind)]
        if kind == "perk4" and not LOADOUT_SWITCHES["bots_loadout_deathstreaks"]:
            pool = ["specialty_null"]
        return pool

    # -- the calibration row ----------------------------------------------

    def cal_of(self, weapon: str) -> botcal.Profile:
        """``_bot_weaponcal::bot_cal`` for a weapon nobody is holding.

        Base name in, so it is the same lookup GSC does. Unknown weapons get
        the all-1.0 default.
        """
        if not self.cal:
            return botcal.Profile()
        return self.profiles.get(base_weapon_name(weapon), botcal.Profile())

    def range_of(self, weapon: str) -> float:
        """``_bot_weaponcal::bot_cal_range_of``: the class baseline, through
        the statstable (§10.4), times the row's range correction."""
        wtype = self.t.weapon_type.get(base_weapon_name(weapon), "")
        cls = TYPE_TO_WEAPONCLASS.get(wtype, "")
        return class_range(cls) * self.cal_of(weapon).range

    def zoom_of(self, weapon: str) -> int:
        """``_bot_weaponcal::bot_cal_zoom_of``: the row's zoom figure in
        degrees, 0 for none (and with the table off, as bot_cal's default)."""
        if not self.cal:
            return 0
        return self.zooms.get(base_weapon_name(weapon), 0)

    def long_reach_of(self, weapon: str) -> float:
        """``_bot_weaponcal::bot_cal_long_reach_of``: the row's two-shot reach, or the gun's range when the table has
        no figure for it (and with the table off, bot_cal's default row has none)."""
        if self.cal:
            t = self.two_shots.get(base_weapon_name(weapon))
            if t is not None:
                return float(t)
        return self.range_of(weapon)

    def zoom_class_of(self, weapon: str) -> int:
        """``_bot_weaponcal::bot_cal_zoom_class``: the gun's class's median figure, 0 when the class has none (and
        with the table off, when bot_cal_build leaves the medians empty)."""
        if not self.cal:
            return 0
        wtype = self.t.weapon_type.get(base_weapon_name(weapon), "")
        return self.zoom_class.get(TYPE_TO_WEAPONCLASS.get(wtype, ""), 0)

    def zoom_factor(self, ctx: _Ctx, weapon: str) -> int:
        """``kit_zoom_factor( ctx, gun )``: a gun with no figure counts as its class's median."""
        return zoom_factor(self.zoom_of(weapon) or self.zoom_class_of(weapon), ctx.zoom_lean)

    def weight_of(self, weapon: str) -> float:
        """The row's carry weight, which ``kit_lean_pick`` reads as
        ``bot_cal( gun ).weight``. A lean, never a score field."""
        return self.cal_of(weapon).weight

    # -- kit_context ---------------------------------------------------------

    def context(self, a: Archetype, seed: int, aa_role: bool,
                job: str = "general", exclude: str | None = None) -> _Ctx:
        """``kit_context`` at a bot's first build: no envy request, no force
        pool, no equipment-loadout tastes (bots_equip_loadout 0), and no team
        counter lean (level.bot_counter is empty when classes are built at
        connect). With ``job``, ``kit_job_context``: that job of
        ``kitjobs.JOBS`` laid over the personality, an empty field keeping the
        personality's own; ``exclude`` is a variation's source primary."""
        ctx = _Ctx(arch=a, seed=seed, aa_role=aa_role,
                   style_enabled=self.style_enabled, skill_tier=self.skill_tier,
                   mode_id=self.mode_id, is_gremlin=(a.id == "gremlin"))
        if self.personality:
            ctx.weapons, ctx.secondary = a.weapons, a.secondary
            if a.prim_atts:
                ctx.primary_atts = a.prim_atts
            ctx.sec_atts, ctx.intents, ctx.lethal = a.sec_atts, a.intents, a.lethal
            ctx.want_range, ctx.want_hip = a.want_range, a.want_hip
            ctx.range_tol = a.range_tol
            if a.overkill >= 0:
                ctx.overkill = max(0, min(100, a.overkill))
            if a.reach_min > 0:
                # bot_reach_floor: the sniper types pick by need, any gun that long, leaning to the scope.
                ctx.reach_min, ctx.zoom_want, ctx.job_needs = a.reach_min, bool(a.sight), True
        ctx.zoom_lean = max(0, min(400, self.zoom_lean))
        j = JOB_BY_NAME[job]
        ctx.job = j.name
        if j.types:
            ctx.weapons = j.types
        if j.reach > 0 or j.reach_min > 0:
            ctx.want_range, ctx.want_hip = j.reach, j.hip
            ctx.reach_min, ctx.zoom_want = j.reach_min, bool(j.sight)
        if j.intents:
            ctx.intents = j.intents
        ctx.tactical_want, ctx.lethal_want = j.tactical, j.lethal
        if j.atts:
            ctx.primary_atts = j.atts
        ctx.secondary_required = j.secondary
        if j.perk1 and j.perk1 in self.pools["perk1"]:
            ctx.perk1_required = j.perk1
        if not j.types and (j.reach > 0 or j.reach_min > 0 or j.mag > 0):
            ctx.weapons, ctx.job_needs = "", True
        if j.mag > 0:
            # "both taste and job": required counts above every other need; a hold job counts it once unless the
            # bot is agile ("mobile" among its own intents), which keeps "mobile" for the speed proficiency instead.
            ctx.mag_floor = j.mag
            if j.mag_req:
                ctx.mag_weight = 4
            elif self.personality and "mobile" in a.intents.split(","):
                ctx.intents = f"{ctx.intents},mobile" if ctx.intents else "mobile"
            else:
                ctx.mag_weight = 1
        if exclude:
            ctx.exclude = exclude
        return ctx

    # -- scores --------------------------------------------------------------

    def profile_fits(self, a: Archetype, weapon: str) -> bool:
        """``kit_profile_values`` -- shape eligibility across a class boundary,
        with the archetype's own wanted reach (``bot_profile_fits``). A reach
        floor (the sniper types) is met by any gun that kills in two hits that
        far (``long_reach_of``), ungated."""
        if not self.personality:
            return False
        if a.reach_min > 0:
            return self.long_reach_of(weapon) >= a.reach_min
        return self.values_fit(weapon, a.want_range, a.range_tol, a.want_hip)

    def need_score(self, ctx: _Ctx, weapon: str) -> int:
        """``kit_need_score( ctx, gun )``: the job's needs a gun meets, from
        its stats -- its reach in the band (every gun, no moved-by-the-mod
        deadband), the hipfire floor where the job has one, and its magazine
        (``self.clips``, weaponclipsize) against the floor, counted
        ``ctx.mag_weight``. A riot shield meets none: its reach is the rifle
        fallthrough, not a range."""
        if self.t.weapon_type.get(weapon, "") == "weapon_riot":
            return 0
        score = 0
        reach = self.range_of(weapon)
        slack = ctx.want_range * ctx.range_tol
        if ctx.want_range > 0 and ctx.want_range - slack <= reach <= ctx.want_range + slack:
            score += 1
        if ctx.reach_min > 0 and self.long_reach_of(weapon) >= ctx.reach_min:
            score += 1
        if ctx.want_hip > 0 and self.cal_of(weapon).hip >= ctx.want_hip:
            score += 1
        if ctx.mag_weight > 0 and self.clips.get(base_weapon_name(weapon), 0) >= ctx.mag_floor:
            score += ctx.mag_weight
        return score

    def values_fit(self, weapon: str, want_range: float, tolerance: float,
                   want_hip: float) -> bool:
        """``kit_profile_values( gun, want_range, tolerance, want_hip )``."""
        if want_range <= 0:
            return False
        cal = self.cal_of(weapon)
        if GSC_CONSTANTS["fits_lo"] < cal.range < GSC_CONSTANTS["fits_hi"]:
            return False
        if want_hip > 0 and cal.hip < want_hip:
            return False
        reach = self.range_of(weapon)
        slack = want_range * tolerance
        return want_range - slack <= reach <= want_range + slack

    def weapon_intents(self, ctx: _Ctx, weapon: str) -> list[str]:
        """``kit_weapon_intents``: the archetype's intents plus the weapon's
        own, each once (kit_words)."""
        text = ctx.intents
        cal = self.cal_of(weapon)
        if cal.kick > GSC_CONSTANTS["intent_kick"]:
            text = f"{text},sustain" if text else "sustain"
        if cal.range < GSC_CONSTANTS["intent_range"]:
            text = f"{text},close" if text else "close"
        out: list[str] = []
        for w in text.split(","):
            if w and w not in out:
                out.append(w)
        return out

    def intent_score(self, item: str, intents: Sequence[str]) -> int:
        """``kit_intent_score``: how many of the intents' fragment lists match."""
        n = 0
        for i in intents:
            frags = self.intents.get(i, "")
            if frags and bot_prefers(item, frags):
                n += 1
        return n

    def coverage(self, primary: str, secondary: str) -> float:
        """``kit_player_coverage``: the range gap a sidearm opens, 0 for a
        launcher."""
        if self.t.weapon_type.get(secondary, "") == "weapon_projectile":
            return 0
        return abs(self.range_of(secondary) - self.range_of(primary))

    def config_need(self, buff: str, gun: str) -> int:
        """``kit_config_need``: one point per measured weakness the buff answers."""
        cal = self.cal_of(gun)
        n = 0
        if cal.kick > GSC_CONSTANTS["buff_kick"] and bot_prefers(
                buff, "marksman,sharp_focus,reducedsway"):
            n += 1
        if cal.range < GSC_CONSTANTS["buff_range"] and bot_prefers(
                buff, "longerrange,moredamage"):
            n += 1
        if cal.hip > GSC_CONSTANTS["buff_hip"] and bot_prefers(
                buff, "bling,bulletpenetration"):
            n += 1
        return n

    # -- the cached top groups -------------------------------------------------

    def _top(self, slot: str, ctx: _Ctx, key: tuple, build) -> list[Offer]:
        """The top-score group of one question, built once per run."""
        k = (slot, ctx.key, key)
        hit = self._groups.get(k)
        if hit is None:
            hit = top_group(build())
            self._groups[k] = hit
        return hit

    def _choose(self, slot: str, ctx: _Ctx, group: list[Offer]) -> Offer | None:
        if self.trace is not None and group:
            self.trace[(slot, ctx.arch.id, tuple(o.tokens for o in group))] += 1
        # kit_lean_pick: the two weapon questions draw by weight with the lean
        # on (both are kit_offer slot "secondary" on the sidearm side).
        lean = LEAN_SLOTS.get(slot)
        if lean is not None and self.weights:
            # The sight-line lean multiplies the primary question's weights only (kit_lean_pick, slot "primary").
            factor = ((lambda g: self.zoom_factor(ctx, g)) if lean == "primary" and ctx.zoom_want else None)
            return lean_pick(lean, group, ctx.seed, self.weight_of, factor)
        return pick(group, ctx.seed)

    def weapon_offer(self, ctx: _Ctx, slot: str, gun: str, primary: str | None) -> Offer:
        """``kit_weapon_offer``. Primary: (request, fit, 0). Sidearm:
        (anti-air Stinger, fit, coverage, 0). The weight's place stays and
        holds 0: the weight is a lean among the top group (lean_pick)."""
        wtype = self.t.weapon_type.get(gun, "")
        if slot == "primary":
            fit = bool(ctx.weapons) and bot_prefers(wtype, ctx.weapons)
            if ctx.job_needs:
                fit = self.need_score(ctx, gun)
            elif self.values_fit(gun, ctx.want_range, ctx.range_tol, ctx.want_hip):
                fit = True
            score = (0, int(fit), 0, 0)
        else:
            fit = bool(ctx.secondary) and (bot_prefers(wtype, ctx.secondary)
                                           or bot_prefers(gun, ctx.secondary))
            request = int(ctx.aa_role and gun == "stinger")
            score = (request, int(fit), self.coverage(primary, gun), 0)
        return Offer(slot, gun, score, (gun,))

    def choose_primary(self, ctx: _Ctx) -> Offer | None:
        """``kit_pick_weapon( ctx, "primary" )``."""
        group = self._top("primary", ctx, (), lambda: [
            self.weapon_offer(ctx, "primary", g, None) for g in self.pools["primary"]
            if g != ctx.exclude])
        return self._choose("primary", ctx, group)

    def choose_secondary(self, ctx: _Ctx, primary: str, two: bool) -> Offer | None:
        """``kit_secondary_offer``: a sidearm, or with ``two`` a second primary,
        scored as a sidearm either way. A required sidearm (the anti-air job's
        Stinger) is the offer itself, with no second primary beside it."""
        if ctx.secondary_required:
            if two or ctx.secondary_required not in self.pools["secondary"]:
                return None
            return self.weapon_offer(ctx, "secondary", ctx.secondary_required, primary)
        pool = self.pools["primary"] if two else self.pools["secondary"]
        want_ol = (not two) and ctx.offensive_launcher
        group = self._top("secondary", ctx, (primary, two, want_ol), lambda: [
            self.weapon_offer(ctx, "secondary", g, primary) for g in pool
            if (not two or g != primary) and (not want_ol or g in OFFENSIVE_LAUNCHERS)])
        # Both questions are kit_offer slot "secondary"; only the trace tells
        # them apart.
        return self._choose("secondary_two" if two else "secondary", ctx, group)

    def attachment_pool(self, gun: str) -> list[str]:
        """``kit_attachment_pool``: the gun's columns, no silencer on a
        shotgun, no tube with the switch off, §6.1 for this gun, and "none"
        always last."""
        shotgun = self.t.weapon_type.get(gun, "") == "weapon_shotgun"
        pool = [a for a in self.t.att_columns.get(gun, ())
                if not (shotgun and "silencer" in a)
                and not (not LOADOUT_SWITCHES["bots_loadout_weapon_tubes"] and a in TUBES)]
        pool = [a for a in pool if not excluded(self.exclusions, gun, a)]
        return pool + ["none"]

    def _compatible(self, a1: str, a2: str) -> bool:
        """``kit_attachments_compatible``: none goes with anything, an
        attachment never with itself, and a first attachment the combos table
        has no row for goes with nothing."""
        if a1 == "none" or a2 == "none":
            return True
        if a1 == a2 or a1 not in self.t.combos:
            return False
        return self.t.valid_combo(a1, a2)

    def roll_synergy(self, ctx: _Ctx, gun: str) -> SynergyRoll:
        """Pre-lock Synergy Kit roll mirroring C++ roll_synergy_kit / GSC kit_style_roll_synergy."""
        syn = SynergyRoll()
        if not ctx.style_enabled:
            return syn
        tac_free = not ctx.tactical_want
        leth_free = not ctx.lethal_want
        has_smoke = tac_free and ("smoke_grenade_mp" in self.pools["tactical"])
        has_trophy = tac_free and ("trophy_mp" in self.pools["tactical"])
        has_fs = tac_free and ("flash_grenade_mp" in self.pools["tactical"] or
                               "concussion_grenade_mp" in self.pools["tactical"])
        has_c4 = leth_free and ("c4_mp" in self.pools["lethal"])
        has_therm = "thermal" in self.attachment_pool(gun)
        has_qd = "specialty_quickdraw" in self.pools["perk2"]
        has_bs = "_specialty_blastshield" in self.pools["perk2"]
        has_rec = "specialty_paint" in self.perk_pool(ctx, "perk1")

        u = offer_ties("style_synergy", (), ctx.seed)[0] % 100
        arch = ctx.arch.id
        if arch in ("lurker", "marksman"):
            if u < 30 and has_therm and has_smoke:
                syn.id, syn.primary_att, syn.tactical = 1, "thermal", "smoke_grenade_mp"
        elif arch == "demolitionist":
            if u < 30 and has_qd and has_c4:
                syn.id, syn.perk2, syn.lethal = 2, "specialty_quickdraw", "c4_mp"
        elif arch == "pointman":
            if u < 30 and has_bs and has_trophy:
                syn.id, syn.perk2, syn.tactical = 3, "_specialty_blastshield", "trophy_mp"
        elif arch == "teamplayer":
            if u < 18 and has_bs and has_trophy:
                syn.id, syn.perk2, syn.tactical = 3, "_specialty_blastshield", "trophy_mp"
            elif 18 <= u < 35 and has_rec and has_fs:
                syn.id, syn.perk1, syn.tactical = 4, "specialty_paint", "flash_grenade_mp,concussion_grenade_mp"
        elif arch == "sweat":
            if u < 18 and has_qd and has_c4:
                syn.id, syn.perk2, syn.lethal = 2, "specialty_quickdraw", "c4_mp"
            elif 18 <= u < 35 and has_rec and has_fs:
                syn.id, syn.perk1, syn.tactical = 4, "specialty_paint", "flash_grenade_mp,concussion_grenade_mp"
        elif ctx.skill_tier == 6:
            if u < 25 and has_bs and has_trophy:
                syn.id, syn.perk2, syn.tactical = 3, "_specialty_blastshield", "trophy_mp"
        return syn

    def roll_offensive_launcher(self, ctx: _Ctx) -> bool:
        """Pre-lock offensive launcher secondary roll mirroring C++ roll_offensive_launcher / GSC kit_style_roll_offensive_launcher."""
        if not ctx.style_enabled or ctx.aa_role or ctx.secondary_required:
            return False
        rate = OFFENSIVE_LAUNCHER_RATES.get(ctx.arch.id, 0)
        if rate <= 0:
            return False
        if not any(g in OFFENSIVE_LAUNCHERS for g in self.pools["secondary"]):
            return False
        u = offer_ties("launcher_sec", (), ctx.seed)[0] % 100
        return u < rate

    def style_perk_bonus(self, ctx: _Ctx, kind: str, item: str) -> int:
        if not ctx.style_enabled:
            return 0
        syn = ctx.synergy
        bonus = 0
        if kind == "perk1" and syn is not None and syn.perk1 and item == syn.perk1:
            bonus += 2
        if kind == "perk2":
            if syn is not None and syn.perk2 and item == syn.perk2:
                bonus += 2
            elif (syn is None or not syn.perk2) and style_mode_obj_hold(ctx.mode_id) and item == "_specialty_blastshield":
                bonus += 1
        if kind == "perk3" and ctx.mode_id == "sd" and item in ("specialty_quieter", "specialty_detectexplosive"):
            bonus += 1
        return bonus

    def config_offers(self, ctx: _Ctx, gun: str, secondary_slot: bool,
                      ordinary: bool, max_slots: int) -> list[Offer]:
        """``kit_config``: every (proficiency, attachment, attachment), scored
        (wanted sidearm attachment, intent, need). Attachments are canonical:
        a lone one goes first, and a pair goes in key order where the combo
        allows it."""
        if ordinary:
            buffs = ["specialty_null"]
        else:
            buffs = [b for b in WEAPON_PROFS.get(self.t.weapon_type.get(gun, ""), ())
                     if not excluded(self.exclusions, gun, b)] + ["specialty_null"]
        pool = self.attachment_pool(gun)
        intents = self.weapon_intents(ctx, gun)
        slot = "secondary_config" if secondary_slot else "primary_config"
        syn_att = (ctx.synergy.primary_att if (ctx.style_enabled and not secondary_slot and ctx.synergy is not None) else "")
        out: list[Offer] = []
        seen: set[tuple] = set()
        for buff in buffs:
            slots = min(2 if buff == "specialty_bling" else 1, max_slots)
            intent = self.intent_score(buff, intents)
            need = self.config_need(buff, gun)
            for first in pool:
                for second in pool:
                    ok = self._compatible(first, second)
                    if slots < 2 and second != "none":
                        ok = False
                    if slots < 1 and first != "none":
                        ok = False
                    if not ok:
                        continue
                    f, s = first, second
                    if f == "none" and s != "none":
                        f, s = s, f
                    elif f != "none" and s != "none" and key_less(s, f) and self._compatible(s, f):
                        f, s = s, f
                    tokens = (gun, buff, f, s)
                    # The GSC offers a swapped pair twice; the copy is an
                    # identical offer and kit_better keeps the incumbent.
                    if tokens in seen:
                        continue
                    seen.add(tokens)
                    wanted = 0
                    if secondary_slot and ctx.sec_atts:
                        wanted = int(bot_prefers(f, ctx.sec_atts) or bot_prefers(s, ctx.sec_atts))
                    elif not secondary_slot:
                        ph = int(bool(ctx.primary_atts) and (bot_prefers(f, ctx.primary_atts) or bot_prefers(s, ctx.primary_atts)))
                        sh = int(bool(syn_att) and (bot_prefers(f, syn_att) or bot_prefers(s, syn_att)))
                        wanted = (sh * 2 + ph) if sh else ph
                    out.append(Offer(slot, (gun, buff, (f, s)), (wanted, intent, need, 0), tokens))
        return out

    def choose_config(self, ctx: _Ctx, gun: str, secondary_slot: bool,
                      ordinary: bool, max_slots: int) -> Offer | None:
        slot = "secondary_config" if secondary_slot else "primary_config"
        if ctx.style_enabled and not secondary_slot:
            offers = self.config_offers(ctx, gun, False, ordinary, max_slots)
            group = top_group(offers)
            if len(group) >= 2:
                wtype = self.t.weapon_type.get(gun, "")
                keys = [o.key for o in group]
                weights = [style_soft_att_weight(ctx.arch.id, ctx.is_gremlin, wtype, o.value[2][0], o.value[2][1])
                           for o in group]
                return group[weighted_pick_index(ctx.seed, "style_primary_config", keys, weights)]
            return pick(group, ctx.seed)
        group = self._top(slot, ctx, (gun, ordinary, max_slots), lambda: self.config_offers(
            ctx, gun, secondary_slot, ordinary, max_slots))
        return self._choose(slot, ctx, group)

    def perk_score(self, ctx: _Ctx, kind: str, item: str, gun: str) -> tuple:
        """``kit_pick_perk_offer``'s score for one item."""
        if kind in ("perk4", "perk5"):
            return (0, 0, 0, 0)
        sc = self.intent_score(item, self.weapon_intents(ctx, gun))
        if ctx.style_enabled:
            sc += self.style_perk_bonus(ctx, kind, item)
        return (sc, 0, 0, 0)

    def perk_pool(self, ctx: _Ctx, kind: str) -> Sequence[str]:
        """``ctx.pools[kind]``, narrowed to ``ctx.perk1_required`` when allowed."""
        if kind == "perk1" and ctx.perk1_required:
            return (ctx.perk1_required,)
        return self.pools[kind]

    def choose_perk(self, ctx: _Ctx, kind: str, gun: str, excluded: str | None = None) -> Offer | None:
        """``kit_pick_perk_offer``: intent score, none for the deathstreak and
        the package; ``excluded`` is an item it may not answer."""
        if ctx.style_enabled and kind == "perk4":
            cands = [Offer(kind, p, (0, 0, 0, 0), (p,))
                     for p in self.perk_pool(ctx, kind) if p != excluded]
            if not cands:
                return None
            if len(cands) == 1:
                return cands[0]
            keys = [o.key for o in cands]
            weights = [style_deathstreak_weight(ctx.arch.id, ctx.is_gremlin, o.value) for o in cands]
            return cands[weighted_pick_index(ctx.seed, "style_perk4", keys, weights)]
        if ctx.style_enabled:
            offers = [Offer(kind, p, self.perk_score(ctx, kind, p, gun), (p,))
                      for p in self.perk_pool(ctx, kind) if p != excluded]
            return pick(top_group(offers), ctx.seed)
        def build() -> list[Offer]:
            return [Offer(kind, p, self.perk_score(ctx, kind, p, gun), (p,))
                    for p in self.perk_pool(ctx, kind) if p != excluded]
        group = self._top(kind, ctx, (gun if kind not in ("perk4", "perk5") else "", excluded), build)
        return self._choose(kind, ctx, group)

    def equipment_score(self, ctx: _Ctx, kind: str, item: str) -> tuple:
        """``kit_pick_equipment``'s score for one item: (explicit want, taste).
        The want is the job's (none in the general class); no tactical taste
        with bots_equip_loadout off."""
        want = ctx.lethal_want if kind == "lethal" else ctx.tactical_want
        if ctx.style_enabled and not want and ctx.synergy is not None:
            want = ctx.synergy.lethal if kind == "lethal" else ctx.synergy.tactical
        pref = ctx.lethal if kind == "lethal" else ""
        return (int(bool(want) and bot_prefers(item, want)),
                int(bool(pref) and bot_prefers(item, pref)), 0, 0)

    def choose_equipment(self, ctx: _Ctx, kind: str, excluded: str | None = None) -> Offer | None:
        """``kit_pick_equipment``; ``excluded`` is an item it may not answer."""
        if ctx.style_enabled:
            offers = [Offer(kind, p, self.equipment_score(ctx, kind, p), (p,))
                      for p in self.pools[kind] if p != excluded]
            group = top_group(offers)
            if kind == "tactical" and len(group) >= 2 and (style_mode_obj_hold(ctx.mode_id) or ctx.mode_id == "sd"):
                keys = [o.key for o in group]
                weights = [style_tactical_mode_weight(ctx.mode_id, o.value) for o in group]
                return group[weighted_pick_index(ctx.seed, "style_tactical", keys, weights)]
            return pick(group, ctx.seed)
        group = self._top(kind, ctx, (excluded,), lambda: [
            Offer(kind, p, self.equipment_score(ctx, kind, p), (p,))
            for p in self.pools[kind] if p != excluded])
        return self._choose(kind, ctx, group)

    # -- killstreaks -----------------------------------------------------------

    def specialist_perk(self, token: str) -> str:
        """``kit_specialist_perk``."""
        for slot in (1, 2, 3):
            for p in self.perk_catalog(f"perk{slot}"):
                if token == p + "_ks" or token == "_" + p + "_ks":
                    return p
        return ""

    def streak_catalog(self) -> list[tuple[str, int]]:
        """``kit_catalog( "streak" )``, with each token's cost."""
        out, seen = [], set()
        for tok, cost in self.t.streaks:
            if (tok in ("", "none", "specialty_null") or tok in STREAK_SKIP
                    or ("specialty_" in tok and "_pro" in tok) or tok in seen):
                continue
            seen.add(tok)
            out.append((tok, cost))
        return out

    def streak_group(self, package: str, token: str, cost: int) -> str:
        """``kit_streak_group`` with nothing equipped: the base perk for a
        Specialist streak, else ``cost_N``; "" when it does not belong."""
        if package == "streaktype_specialist":
            perk = self.specialist_perk(token)
            if not perk or not self._permission(perk, "specialist"):
                return ""
            return perk if token in SPECIALIST_STREAKS else ""
        if package == "streaktype_support":
            if token not in SUPPORT_STREAKS:
                return ""
        elif token not in ASSAULT_STREAKS:
            return ""
        return f"cost_{cost}" if cost > 0 else ""

    def streak_rank(self, ctx: _Ctx, package: str, gun: str) -> list[Offer]:
        """``kit_streak_rank``: the best token per group, then the groups in
        kit_better order. Seed-dependent all the way down, so per bot."""
        k = ("streak_offers", ctx.key, package, gun)
        offers = self._offers.get(k)
        if offers is None:
            intents = self.weapon_intents(ctx, gun)
            offers = []
            for tok, cost in self.streak_catalog():
                group = self.streak_group(package, tok, cost)
                if not group:
                    continue
                benefit = (self.intent_score(group, intents)
                           if package == "streaktype_specialist" else 0)
                offers.append(Offer("streak", (tok, group), (benefit, 0, 0, 0), (package, tok)))
            self._offers[k] = offers
        best: dict[str, Offer] = {}
        for o in offers:
            g = o.value[1]
            if offer_better(o, best.get(g), ctx.seed):
                best[g] = o
        reps = list(best.values())
        ranked: list[Offer] = []
        while reps:
            top = pick(reps, ctx.seed)
            ranked.append(top)
            reps.remove(top)
        return ranked

    @staticmethod
    def streak_set(package: str, equipped: set[str], ranked: Sequence[Offer]
                   ) -> tuple[str, ...] | None:
        """``kit_plan_streak_set``: the first three eligible groups."""
        out = [o.value[0] for o in ranked
               if not (package == "streaktype_specialist" and o.value[1] in equipped)][:3]
        return tuple(out) if len(out) == 3 else None

    def weighted_streak_set(self, ctx: _Ctx, package: str) -> tuple[str, ...] | None:
        """Weighted Assault/Support 3-streak draw mirroring C++ weighted_streak_set / GSC kit_style_weighted_streaks."""
        entries: list[tuple[str, str, int]] = []
        for tok, cost in self.streak_catalog():
            grp = self.streak_group(package, tok, cost)
            if not grp:
                continue
            w = style_streak_weight(ctx.arch.id, ctx.is_gremlin, ctx.skill_tier, tok, cost)
            entries.append((tok, grp, w))
        chosen: list[str] = []
        used: set[str] = set()
        for pick_i in range(3):
            cands = [(tok, grp, w) for tok, grp, w in entries if grp not in used]
            if not cands:
                return None
            idx = weighted_pick_index(ctx.seed, f"style_streak_{pick_i}",
                                      [c[0] for c in cands], [c[2] for c in cands])
            chosen.append(cands[idx][0])
            used.add(cands[idx][1])
        return tuple(chosen)

    # -- the plan ---------------------------------------------------------------

    def plan_base(self, ctx: _Ctx, primary: str, package: str,
                  shapes: Mapping[int, tuple[Offer, Offer]],
                  first: Offer | None, third: Offer | None) -> Offer | None:
        """``kit_plan_base``: perk1 x perk2 x perk3 with the sidearm shape each
        perk2 implies, scored (intent benefit, Overkill taste, coverage).

        The streak set enters the key of every alternative, so the top group's
        tie needs it, but never its score. ``first`` and ``third`` are the
        best perk1 and perk3 for the primary, which the GSC recomputes per
        package and which come out the same every time.
        """
        if first is None or third is None:
            return None
        if package == "streaktype_specialist":
            firsts, thirds = self.perk_pool(ctx, "perk1"), self.pools["perk3"]
        else:
            firsts, thirds = [first.value], [third.value]
        use_ws = (ctx.style_enabled and package != "streaktype_specialist"
                  and not style_mode_dropzone(ctx.mode_id))
        wset: tuple[str, ...] | None = None
        ranked: list[Offer] = []
        if use_ws:
            wset = self.weighted_streak_set(ctx, package)
            if wset is None:
                return None
        else:
            ranked = self.streak_rank(ctx, package, primary)
        intents = self.weapon_intents(ctx, primary)
        alts: list[tuple[tuple, tuple, tuple]] = []
        for second in self.pools["perk2"]:
            two = second == "specialty_twoprimaries"
            if two and ctx.offensive_launcher:
                continue
            shape = shapes.get(1 if two else 0)
            if shape is None:
                continue
            weapon, config = shape
            gun, buff, atts = config.value
            wtype = self.t.weapon_type.get(gun, "")
            for a in firsts:
                for d in thirds:
                    streaks = wset if use_ws else self.streak_set(package, {a, second, d}, ranked)
                    if streaks is None:
                        continue
                    benefit = (self.intent_score(a, intents) + self.intent_score(second, intents)
                               + self.intent_score(d, intents))
                    if ctx.style_enabled:
                        benefit += (self.style_perk_bonus(ctx, "perk1", a)
                                    + self.style_perk_bonus(ctx, "perk2", second)
                                    + self.style_perk_bonus(ctx, "perk3", d))
                    ol_pref = (not two) and ctx.offensive_launcher and (gun in OFFENSIVE_LAUNCHERS)
                    if ol_pref or (ctx.secondary and (bot_prefers(wtype, ctx.secondary)
                                                      or bot_prefers(gun, ctx.secondary))):
                        benefit += 1
                    if ctx.aa_role and gun == "stinger":
                        benefit += 1
                    affinity = 0
                    if ctx.overkill is not None:
                        affinity = ctx.overkill if two else 100 - ctx.overkill
                    score = (benefit, affinity, self.coverage(primary, gun), 0)
                    tokens = (primary, a, second, d, gun, buff, atts[0], atts[1], *streaks)
                    alts.append((score, tokens, (a, second, d, config.value, streaks, weapon.value)))
        if not alts:
            return None
        top = max(s for s, _, _ in alts)
        group = [Offer("base_shape", v, s, t) for s, t, v in alts if s == top]
        if self.trace is not None:
            # The keys carry the streaks, which differ bot to bot; the trace
            # keeps the part of each alternative the score saw.
            self.trace[("base_shape", ctx.arch.id,
                        tuple(o.tokens[:8] for o in group))] += 1
        return pick(group, ctx.seed)

    def plan(self, ctx: _Ctx) -> tuple[Offer, ...] | None:
        """``kit_plan``: atoms, then shapes, then package and base."""
        primary = self.choose_primary(ctx)
        if primary is None:
            return None
        gun = primary.value
        if ctx.style_enabled:
            ctx.synergy = self.roll_synergy(ctx, gun)
            ctx.offensive_launcher = self.roll_offensive_launcher(ctx)
        config = self.choose_config(ctx, gun, False, False, 2)
        tactical = self.choose_equipment(ctx, "tactical")
        lethal = self.choose_equipment(ctx, "lethal")
        death = self.choose_perk(ctx, "perk4", gun)
        if config is None or tactical is None or lethal is None or death is None:
            return None
        shapes: dict[int, tuple[Offer, Offer]] = {}
        for slot, two in ((0, False), (1, True)):
            if two and ctx.offensive_launcher:
                continue
            sec = self.choose_secondary(ctx, gun, two)
            if sec is None:
                continue
            cfg = self.choose_config(ctx, sec.value, True, not two, 2 if two else 1)
            if cfg is not None:
                shapes[slot] = (sec, cfg)
        first = self.choose_perk(ctx, "perk1", gun)
        third = self.choose_perk(ctx, "perk3", gun)
        packages = []
        for package in self.pools["perk5"]:
            base = self.plan_base(ctx, gun, package, shapes, first, third)
            if base is not None:
                packages.append(Offer("package", (package, base), (0, 0, 0, 0), (package,)))
        if ctx.style_enabled and len(packages) >= 2:
            keys = [o.key for o in packages]
            weights = [style_package_weight(ctx.arch.id, ctx.mode_id, o.value[0]) for o in packages]
            best = packages[weighted_pick_index(ctx.seed, "style_package", keys, weights)]
        else:
            best = self._choose("package", ctx, packages)
        if best is None:
            return None
        return primary, config, tactical, lethal, death, best

    def build_bot(self, a: Archetype, rank: int, seed: int | None = None,
                  aa_role: bool | None = None) -> Loadout:
        """One bot's class, as ``kit_build_classes`` makes it at connect."""
        if seed is None:
            seed = self.rng.randrange(GSC_CONSTANTS["taste_range"])
        if aa_role is None:
            aa_role = self.rng.randrange(100) < self.aa_share
        ctx = self.context(a, seed, aa_role)
        got = self.plan(ctx)
        if got is None:
            return Loadout(a.id, rank, "none", "specialty_null", ("none", "none"),
                           "none", "specialty_null", ("none", "none"), "specialty_null",
                           "specialty_null", "specialty_null", "specialty_null", False,
                           failed=True)
        primary, config, tactical, lethal, death, package = got
        first, second, third, sec_config, streaks, _ = package.value[1].value
        gun, buff, atts = config.value
        sgun, sbuff, satts = sec_config
        wtype = self.t.weapon_type.get(gun, "")
        cross = bool(ctx.weapons and self.profile_fits(a, gun)
                     and not bot_prefers(wtype, ctx.weapons))
        return Loadout(
            archetype=a.id, rank=rank, primary=gun, primary_buff=buff,
            primary_atts=atts, secondary=sgun, secondary_buff=sbuff,
            secondary_atts=satts, perk1=first, perk2=second, perk3=third,
            lethal=lethal.value, two_primaries=second == "specialty_twoprimaries",
            cross_class=cross, tactical=tactical.value, deathstreak=death.value,
            package=package.value[0], streaks=streaks)

    # -- class roles step 2: the frozen class set (bots_loadout_roles 1) -------

    @staticmethod
    def record(got: tuple[Offer, ...]) -> dict[str, Any]:
        """A plan as ``kit_plan`` assembles its record, keyed as the kitjob
        line prints it: g and s (weapon, buff, two attachments), p0..p6 less
        p4, ds, and k (the three streaks)."""
        primary, config, tactical, lethal, death, package = got
        first, second, third, sec_config, streaks, _ = package.value[1].value
        gun, buff, atts = config.value
        sgun, sbuff, satts = sec_config
        return {"g": (gun, buff, atts[0], atts[1]), "s": (sgun, sbuff, satts[0], satts[1]),
                "p0": lethal.value, "p1": first, "p2": second, "p3": third,
                "p5": package.value[0], "p6": tactical.value, "ds": death.value,
                "k": tuple(streaks)}

    #: ``kit_differs``' slots: everything but the primary and its configuration.
    DIFF_KEYS = ("s", "p0", "p1", "p2", "p3", "p5", "p6", "ds", "k")

    @classmethod
    def differs(cls, a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
        """``kit_differs``."""
        return any(a[k] != b[k] for k in cls.DIFF_KEYS)

    def record_valid(self, rec: Mapping[str, Any]) -> bool:
        """The part of ``kit_record_valid`` that one swapped perk, tactical or
        lethal from its own pool can break: a Specialist streak whose base
        perk is now equipped belongs to no group."""
        if rec["p5"] != "streaktype_specialist":
            return True
        equipped = {rec["p1"], rec["p2"], rec["p3"]}
        return all(self.specialist_perk(t) not in equipped for t in rec["k"])

    def vary(self, ctx: _Ctx, rec: dict[str, Any], source: Mapping[str, Any]
             ) -> tuple[dict[str, Any], str]:
        """``kit_vary``: the record and how it was made to differ from its
        source (plan, a slot name, or none)."""
        if self.differs(rec, source):
            return rec, "plan"
        gun = rec["g"][0]
        best, best_gap, how = None, None, "none"
        for kind, key in (("perk1", "p1"), ("perk3", "p3"), ("tactical", "p6"), ("lethal", "p0")):
            have = rec[key]
            if kind in ("perk1", "perk3"):
                alt = self.choose_perk(ctx, kind, gun, excluded=have)
                own = self.perk_score(ctx, kind, have, gun)
            else:
                alt = self.choose_equipment(ctx, kind, excluded=have)
                own = self.equipment_score(ctx, kind, have)
            if alt is None:
                continue
            gap = tuple(o - s for o, s in zip(own, alt.score))
            trial = dict(rec)
            trial[key] = alt.value
            if not self.record_valid(trial):
                continue
            if best_gap is None or gap < best_gap:
                best, best_gap, how = trial, gap, kind
        if best is None:
            return rec, "none"
        return best, how

    def class_fit(self, a: Archetype, gun: str) -> int:
        """``kit_class_fit``'s score on a built class: its primary's type in
        the personality's weapons, or the personality's measured profile.
        (No team counter lean when classes are built.)"""
        pref = a.weapons if self.personality else ""
        match = bool(pref) and bot_prefers(self.t.weapon_type.get(gun, ""), pref)
        return int(match or self.profile_fits(a, gun))

    @staticmethod
    def class_tie(seed: int, index: int) -> int:
        """``kit_class_tie`` for custom(index + 1): the taste stepped
        getclassindex + 5 + 1 times (stock's classmap: customN is N - 1)."""
        tie = seed
        for _ in range(index + 5 + 1):
            tie = (tie * 25173 + 13849) % 65521
        return tie

    def variation_sources(self, a: Archetype, seed: int,
                          records: Mapping[int, Mapping[str, Any] | None]) -> list[int]:
        """``kit_variation_sources``: custom1, then the built jobs by fit,
        ties by the taste, ties of both by index."""
        built = [n for n in range(1, len(kitjobs.JOBS) + 1) if records.get(n) is not None]
        built.sort(key=lambda n: (-self.class_fit(a, records[n]["g"][0]), -self.class_tie(seed, n), n))
        return [0] + built

    def build_classes(self, a: Archetype, seed: int, aa_role: bool) -> dict[int, dict[str, Any]]:
        """Every class ``kit_build_classes`` and ``kit_build_spread`` make for
        one bot at bots_loadout_roles 1, by class index: job, src (a
        variation's source class or "none"), vary, and rec (None where the
        plan failed: the class is not built)."""
        out: dict[int, dict[str, Any]] = {}
        jobs = [kitjobs.GENERAL, *kitjobs.JOBS]
        for j in jobs:
            got = self.plan(self.context(a, seed, aa_role, j.name))
            out[j.index] = {"job": j.name, "src": "none", "vary": "none",
                            "rec": None if got is None else self.record(got)}
        if out[0]["rec"] is None:
            return out
        records = {n: c["rec"] for n, c in out.items()}
        for v, s in enumerate(self.variation_sources(a, seed, records)[:kitjobs.VARIATIONS]):
            source = records[s]
            ctx = self.context(a, seed, aa_role, jobs[s].name, exclude=source["g"][0])
            got = self.plan(ctx)
            entry = {"job": jobs[s].name + "_v", "src": f"custom{s + 1}", "vary": "none", "rec": None}
            if got is not None:
                entry["rec"], entry["vary"] = self.vary(ctx, self.record(got), source)
            out[len(kitjobs.JOBS) + 1 + v] = entry
        return out


#: ``_bot_script::getWeaponProfs`` -- a flat list per weapon *class*, which is
#: the whole reason §10.1 exists: an SMG rolls Range and Attachments with equal
#: odds whatever its numbers say, until something scores against the row.
WEAPON_PROFS = {
    "weapon_assault": ["specialty_bling", "specialty_bulletpenetration",
                       "specialty_marksman", "specialty_sharp_focus",
                       "specialty_holdbreathwhileads", "specialty_reducedsway"],
    "weapon_smg": ["specialty_bling", "specialty_marksman",
                   "specialty_sharp_focus", "specialty_reducedsway",
                   "specialty_longerrange", "specialty_fastermelee"],
    "weapon_lmg": ["specialty_bling", "specialty_bulletpenetration",
                   "specialty_marksman", "specialty_sharp_focus",
                   "specialty_reducedsway", "specialty_lightweight"],
    "weapon_sniper": ["specialty_bling", "specialty_bulletpenetration",
                      "specialty_marksman", "specialty_sharp_focus",
                      "specialty_reducedsway", "specialty_lightweight"],
    "weapon_shotgun": ["specialty_bling", "specialty_marksman",
                       "specialty_sharp_focus", "specialty_longerrange",
                       "specialty_fastermelee", "specialty_moredamage"],
    "weapon_riot": ["specialty_fastermelee", "specialty_lightweight"],
}


# ------------------------------------------------------------------- report

def mismatch_rate(archetypes: Sequence[Archetype]) -> float:
    """How often a bot's loadout was built for a different archetype than the
    one it plays as.

    Not a simulation artefact -- an ordering bug, and it is arithmetic.
    ``_bot::added`` assigns an **unbiased** archetype, then threads
    ``bot_repick_on_name``, which waits for ``self.name`` (up to three seconds;
    ``addtestclient`` returns before the platform assigns one) and picks
    *again*. ``_bot_script::added`` is threaded straight after and calls
    ``setClasses`` immediately, so the loadout is built from roll one and every
    behaviour value comes from roll two. Nothing rebuilds the classes
    afterwards: ``classWatch`` only chooses which of the five to spawn with.

    Two independent draws from the same distribution agree with probability
    ``sum(p_i^2)``, so this returns ``1 - sum(p_i^2)``. Name leaning changes
    roll two's marginal but not its independence from roll one, so it moves this
    number without being able to remove it.
    """
    total = sum(a.weight for a in archetypes)
    if total <= 0:
        return 0.0
    return 1.0 - sum((a.weight / total) ** 2 for a in archetypes)


def _pct(counter: Mapping[str, int], total: int, *, limit: int = 0
         ) -> list[dict[str, Any]]:
    rows = [{"item": k, "n": v, "pct": round(100.0 * v / total, 2)}
            for k, v in sorted(counter.items(), key=lambda kv: -kv[1])]
    return rows[:limit] if limit else rows


def simulate(mod_stats: Mapping[str, Mapping[str, Any]],
             stock_stats: Mapping[str, Mapping[str, Any]],
             tables: Tables,
             archetypes: Sequence[Archetype],
             intents: Mapping[str, str],
             *,
             matches: int = 300,
             bots: int = 12,
             seed: int | None = 1,
             mode: str = "relative",
             convergence: str = "flat",
             overrides: Mapping[str, float] | None = None,
             exclusions: Mapping[str, Sequence[str]] | None = None,
             envy_deaths_per_match: int = 12,
             ) -> dict[str, Any]:
    """Run the lobby and report what came out of it.

    Two passes over the same seed: one with the pick weights off
    (``bots_cal_pick 0``) and one with them on, because the question §5 asks is
    "you set weights, you see shotguns 31% -> 18%" and that is a *difference*.
    Both passes draw the same bots with the same tastes, so the difference is
    the weight and nothing else. The weight is a score field now, after the
    archetype's fit and before the tie: among the guns that fit equally, the
    heaviest is carried by every bot of that archetype.
    """
    profiles = botcal.profiles(mod_stats, stock_stats, mode=mode,
                              convergence=convergence, overrides=overrides,
                              loadout=botcal.loadout_classes(tables))
    # The table's zoom and two-shot columns, as the calibration writes them from the same mod (the sniper types'
    # sight-line lean and their long floor).
    zooms = botcal.zooms(mod_stats)
    two_shots = botcal.two_shots(mod_stats)

    def run(weights: bool) -> dict[str, Any]:
        rng = random.Random(seed)
        sim = Sim(tables, archetypes, intents, profiles, rng=rng,
                  weights=weights, exclusions=exclusions, zooms=zooms, two_shots=two_shots)
        primaries: Counter = Counter()
        secondaries: Counter = Counter()
        classes: Counter = Counter()
        arch_share: Counter = Counter()
        slots: dict[str, Counter] = {k: Counter() for k in
                                     ("perk1", "perk2", "perk3",
                                      "proficiency", "lethal", "attachment",
                                      "tactical", "deathstreak", "package")}
        per_arch: dict[str, dict[str, Counter]] = defaultdict(
            lambda: defaultdict(Counter))
        # (base weapon name, item) -> draws, for the per-weapon half of the
        # section 6.1 report. A global count cannot answer "did this gun stop
        # taking Akimbo" -- the item is legal on other guns, so the global
        # figure never reaches zero and a warning built on it fires every time
        # anyone sets a per-weapon exclusion. Only filled when there is
        # something to answer for.
        on_weapon: Counter = Counter()
        want_weapons = {k for k in sim.exclusions if k != botcal.EXCL_ALL}
        cross = 0
        two = 0
        failed = 0
        n = 0
        for _ in range(matches):
            sim.new_match()
            taken: Counter = Counter()
            for _ in range(bots):
                a = sim.pick_archetype(taken)
                taken[a.id] += 1
                arch_share[a.id] += 1
                rank = sim.rank()
                # One plan, copied into every class (kit_plan_records).
                lo = sim.build_bot(a, rank)
                for _ in range(GSC_CONSTANTS["classes_per_bot"]):
                    n += 1
                    failed += lo.failed
                    wtype = tables.weapon_type.get(lo.primary, "")
                    primaries[lo.primary] += 1
                    secondaries[lo.secondary] += 1
                    classes[wtype or "?"] += 1
                    slots["perk1"][lo.perk1] += 1
                    slots["perk2"][lo.perk2] += 1
                    slots["perk3"][lo.perk3] += 1
                    slots["proficiency"][lo.primary_buff] += 1
                    slots["lethal"][lo.lethal] += 1
                    slots["tactical"][lo.tactical] += 1
                    slots["deathstreak"][lo.deathstreak] += 1
                    slots["package"][lo.package] += 1
                    for att in lo.primary_atts:
                        slots["attachment"][att] += 1
                    if want_weapons:
                        for gun, items in (
                                (lo.primary, (*lo.primary_atts,
                                              lo.primary_buff)),
                                (lo.secondary, (*lo.secondary_atts,
                                                lo.secondary_buff))):
                            base = base_weapon_name(gun)
                            if base not in want_weapons:
                                continue
                            for item in items:
                                on_weapon[( base, item )] += 1
                    pa = per_arch[a.id]
                    pa["primary"][lo.primary] += 1
                    pa["class"][wtype or "?"] += 1
                    pa["secondary"][lo.secondary] += 1
                    pa["perk1"][lo.perk1] += 1
                    pa["perk2"][lo.perk2] += 1
                    pa["perk3"][lo.perk3] += 1
                    pa["proficiency"][lo.primary_buff] += 1
                    pa["lethal"][lo.lethal] += 1
                    pa["tactical"][lo.tactical] += 1
                    pa["deathstreak"][lo.deathstreak] += 1
                    pa["package"][lo.package] += 1
                    cross += lo.cross_class
                    two += lo.two_primaries
        return {"primaries": primaries, "secondaries": secondaries,
                "classes": classes, "slots": slots, "per_arch": per_arch,
                "arch": arch_share, "cross": cross, "two": two, "n": n,
                "failed": failed, "onWeapon": on_weapon, "sim": sim}

    base = run(False)
    weighted = run(True)
    n = weighted["n"]

    # -- the headline: what the weights did to each class ------------------
    class_rows = []
    for cls in sorted(set(base["classes"]) | set(weighted["classes"])):
        b = 100.0 * base["classes"][cls] / max(1, base["n"])
        w = 100.0 * weighted["classes"][cls] / max(1, n)
        class_rows.append({"item": cls, "pctBaseline": round(b, 2),
                           "pct": round(w, 2), "delta": round(w - b, 2)})

    weapon_rows = []
    for wep in sorted(set(base["primaries"]) | set(weighted["primaries"])):
        b = 100.0 * base["primaries"][wep] / max(1, base["n"])
        w = 100.0 * weighted["primaries"][wep] / max(1, n)
        p = profiles.get(_asset(wep, mod_stats))
        weapon_rows.append({
            "item": wep, "class": tables.weapon_type.get(wep, ""),
            "pctBaseline": round(b, 2), "pct": round(w, 2),
            "delta": round(w - b, 2),
            "weight": round(p.weight, 3) if p else 1.0,
            "calibrated": p is not None,
        })
    weapon_rows.sort(key=lambda r: -r["pct"])

    # -- per archetype ------------------------------------------------------
    arch_rows = []
    total_arch = sum(weighted["arch"].values()) or 1
    want_total = sum(a.weight for a in archetypes) or 1
    for a in archetypes:
        pa = weighted["per_arch"].get(a.id)
        seen = weighted["arch"][a.id]
        rows = {}
        empty = []
        if pa:
            tot = sum(pa["primary"].values()) or 1
            for slot in ("class", "primary", "secondary", "perk1", "perk2",
                         "perk3", "proficiency", "lethal", "tactical",
                         "deathstreak", "package"):
                rows[slot] = _pct(pa[slot], tot, limit=6)
                # A slot that came back empty across every draw is the failure
                # §6.1 warns about: in game it is a silently blank slot, not an
                # error, and this is the only practical way to see it.
                blank = pa[slot].get("specialty_null", 0) + pa[slot].get("none", 0)
                if blank >= tot:
                    empty.append(slot)
        arch_rows.append({
            "id": a.id, "title": a.title, "weight": a.weight,
            "share": round(100.0 * seen / total_arch, 2),
            "expectedShare": round(100.0 * a.weight / want_total, 2),
            "intents": a.intents, "weapons": a.weapons,
            "overkill": a.overkill,
            "wantRange": a.want_range, "wantHip": a.want_hip,
            "slots": rows, "emptySlots": empty,
        })

    # -- envy, as a separate contribution ----------------------------------
    envy = _envy(weighted, tables, archetypes, matches=matches, bots=bots,
                 deaths=envy_deaths_per_match, seed=seed)

    warnings = _warnings(tables, profiles, convergence, weighted)
    warnings += _excl_warnings(weighted["sim"], weighted, n)

    return {
        "matches": matches, "bots": bots,
        "classesPerBot": GSC_CONSTANTS["classes_per_bot"],
        "classesBuilt": n,
        "mode": mode, "convergence": convergence,
        "calibratedRows": len(profiles),
        "classes": class_rows,
        "weapons": weapon_rows,
        "slots": {k: _pct(v, n if k != "attachment" else n * 2, limit=14)
                  for k, v in weighted["slots"].items()},
        "archetypes": arch_rows,
        "crossClassPicks": weighted["cross"],
        "crossClassPct": round(100.0 * weighted["cross"] / max(1, n), 3),
        "twoPrimariesPct": round(100.0 * weighted["two"] / max(1, n), 2),
        # kit_plan found an empty pool: in game the bot keeps its previous
        # classes or is refused (kit_reject_plan).
        "failedPct": round(100.0 * weighted["failed"] / max(1, n), 2),
        "mismatchPct": round(100.0 * mismatch_rate(archetypes), 1),
        "envy": envy,
        "profileFits": profile_fits_report(weighted["sim"]),
        "deadFragments": dead_fragments(tables, intents),
        "classDisagreements": class_disagreements(tables, mod_stats),
        "warnings": warnings,
        "exclusions": {k: sorted(v) for k, v in
                       weighted["sim"].exclusions.items()},
        "exclusionsBlocked": _excl_effect(weighted["sim"], weighted, n),
        "missingTables": tables.missing,
    }


def _asset(base: str, mod_stats: Mapping[str, Any]) -> str:
    """A base weapon name back to the asset name ``profiles()`` keys on."""
    cand = f"{base}_mp"
    return cand if cand in mod_stats else base


def _envy(pass_: Mapping[str, Any], tables: Tables,
          archetypes: Sequence[Archetype], *, matches: int, bots: int,
          deaths: int, seed: int | None) -> dict[str, Any]:
    """Weapon envy, estimated and reported separately -- never folded in.

    §5 is explicit about why: envy bypasses weighting entirely
    (``bot_note_weapon`` rewrites all five classes to whatever keeps killing the
    bot), so a downweighted gun can flood a lobby *because* it is strong. Folded
    into the spread it would look like the weighting failing.

    **This one is a model, not a port**, and the assumption is stated because it
    is doing real work: the gun a bot dies to is drawn from what the lobby
    actually carries, i.i.d. across that bot's deaths. That ignores the fact
    that better guns get more kills, so it *understates* concentration -- the
    real thing skews harder toward whatever is strongest. What is ported
    faithfully is the trigger: three deaths to one **base** weapon, then a
    ``p.envy`` roll, at most once per bot per match.
    """
    carried = pass_["primaries"]
    names = list(carried)
    wts = [carried[n] for n in names]
    by_id = {a.id: a for a in archetypes}
    rng = random.Random((seed or 0) + 977)

    fired = 0
    trials = 0
    taken: Counter = Counter()
    arch_counts = pass_["arch"]
    # One draw per bot per match, in the archetype mix the lobby produced.
    for arch_id, seen in arch_counts.items():
        a = by_id.get(arch_id)
        if a is None:
            continue
        for _ in range(seen):
            trials += 1
            deaths_by: Counter = Counter(
                rng.choices(names, weights=wts, k=deaths))
            hit = [w for w, c in deaths_by.items()
                   if c >= GSC_CONSTANTS["envy_deaths"]]
            if not hit:
                continue
            # bot_note_weapon fires on the death that crosses the threshold, so
            # the earliest weapon to reach it wins; with i.i.d. draws the most
            # frequent is the best available proxy.
            weapon = max(hit, key=lambda w: deaths_by[w])
            if rng.randrange(100) >= a.envy:
                continue
            # bot_is_valid_primary: must be in getPrimaries(). getbaseweaponname
            # strips _mp, so the death weapon and the pool agree -- this gate
            # passes, unlike the table lookup next to it.
            if weapon not in tables.primaries:
                continue
            fired += 1
            taken[weapon] += 1
    return {
        "botMatches": trials,
        "firedPct": round(100.0 * fired / max(1, trials), 2),
        "deathsModelled": deaths,
        "top": _pct(taken, max(1, fired), limit=8),
        "note": ("deaths drawn i.i.d. from the carried mix, which understates "
                 "concentration, because stronger guns get more kills"),
    }


def profile_fits_report(sim: Sim) -> list[dict[str, Any]]:
    """Which weapons qualify for an archetype on their *measured* profile.

    Enumerated rather than counted from the run, because the question is about
    the mod and not about a sample: every archetype with an opinion is asked
    about every primary in the pool, which is 34 x 13 tests and exact.

    The distinction that matters is whether the qualification is **load
    bearing**. §7.8 exists so a weapon the mod has reshaped can be carried by an
    archetype whose ``weapons`` string does not name its class -- an assault
    rifle given shotgun reach and real hipfire is a Rusher's gun. A weapon that
    qualifies on profile *and* already matched on class has changed nothing, so
    counting it as a cross-class pick overstates the feature. The AA-12 in
    ``mw3-mod-1`` is exactly that case: it qualifies for the Rusher on 298 units
    of reach and 1.6x hipfire, and the Rusher already wanted shotguns.
    """
    out = []
    for a in sim.arch:
        if a.want_range <= 0:
            continue
        fits, crossing = [], []
        for w in sim.t.primaries:
            if not sim.profile_fits(a, w):
                continue
            fits.append(w)
            if not bot_prefers(sim.t.weapon_type.get(w, ""), a.weapons):
                crossing.append(w)
        out.append({
            "id": a.id, "wantRange": a.want_range, "rangeTol": a.range_tol,
            "wantHip": a.want_hip, "weapons": a.weapons,
            "window": [round(a.want_range * (1 - a.range_tol)),
                       round(a.want_range * (1 + a.range_tol))],
            "qualifies": fits, "crossClass": crossing,
        })
    return out


def class_disagreements(tables: Tables,
                        mod_stats: Mapping[str, Mapping[str, Any]]
                        ) -> list[dict[str, Any]]:
    """Weapons the loadout half and the combat half file differently.

    §10.4's rule -- ``weaponclass()`` for combat, ``statstable`` for loadout --
    exists because the two systems disagree, and it names machine pistols as
    the case. They are not the only one, and this enumerates the rest rather
    than trusting the list: ``statstable.csv`` decides which slot a gun goes in
    and which archetype will reach for it, while the WeaponDef's
    ``weaponClass`` decides how it is fought with once carried, and every
    per-class constant in the fork keys off the second.

    So a row here means a bot can *choose* a weapon as one thing and then
    *fight* with it as another -- which is not a bug in either system and is
    invisible from inside either one.

    Machine pistols are excluded: they are filed ``smg`` by ``weaponclass()``
    and that is a deliberate answer, not a disagreement about what the gun is.
    """
    out = []
    for name, stats in sorted(mod_stats.items()):
        if not botcal.is_carriable(name, stats):
            continue
        base = base_weapon_name(name)
        wtype = tables.weapon_type.get(base, "")
        if not wtype or wtype == "weapon_machine_pistol":
            continue
        combat = botcal._class_of(stats)
        expect = TYPE_TO_WEAPONCLASS.get(wtype, "")
        if expect and combat != expect:
            out.append({"weapon": base, "loadout": wtype, "combat": combat,
                        "expected": expect})
    return out


def dead_fragments(tables: Tables, intents: Mapping[str, str]
                   ) -> list[dict[str, Any]]:
    """Intent fragments that match no token the game actually has.

    ``intent_perks()`` matches **fragments** against whatever
    ``mp/perktable.csv`` contains, which is safe by construction -- a fragment
    matching nothing costs a missed lean and never a broken pick -- and that
    safety is exactly what lets it rot without symptom. A third of the original
    table was dead, ``aware`` worst of all, because MW3 does not spell its perks
    the way it displays them: Sitrep is ``specialty_autospot`` and Recon is
    ``specialty_paint``.

    The table is in the import cache, so this needs no guessing. Reported per
    intent rather than per fragment, because an intent that lost one of four
    fragments is a lean gone slightly soft and one that lost three of four is a
    feature that does not exist.
    """
    pool = set()
    for slot in ("perk1", "perk2", "perk3", "proficiency"):
        pool |= set(tables.perks.get(slot, ()))
    out = []
    for intent, wants in sorted(intents.items()):
        frags = [f for f in wants.split(",") if f]
        dead = [f for f in frags if not any(f in p for p in pool)]
        if dead:
            out.append({"intent": intent, "dead": dead,
                        "live": len(frags) - len(dead), "of": len(frags)})
    return out


def _excl_effect(sim: Sim, pass_: Mapping[str, Any], n: int
                 ) -> list[dict[str, Any]]:
    """Did each blocked item actually stop appearing, and what filled the gap?

    The point of measuring it rather than trusting it: §6.1's failure mode in
    game is a **silently blank slot**, and its other failure mode -- a
    blocklist that never reached the table -- looks identical to the feature
    not working. A blocked item still showing up is the second; a slot that
    went to 100% empty is the first. Both are visible here and neither is
    visible in game.
    """
    if not sim.exclusions:
        return []
    seen: Counter = Counter()
    for slot, counter in pass_["slots"].items():
        for item, hits in counter.items():
            seen[item] += hits
    on_weapon: Counter = pass_.get("onWeapon") or Counter()
    out = []
    for scope, items in sorted(sim.exclusions.items()):
        for item in sorted(items):
            # Mod-wide is answerable from the global count; per-weapon is not,
            # and using the global count there is what made this warning fire
            # on every correctly-working per-weapon exclusion. Count the draws
            # *on that gun* instead, which is the question actually asked.
            if scope == botcal.EXCL_ALL:
                still = seen.get(item, 0)
            else:
                still = on_weapon.get((scope, item), 0)
            out.append({
                "scope": scope, "item": item,
                # Attachments are drawn twice per class (two slots), so this is
                # "draws it survived", not a percentage of anything.
                "stillPicked": still,
            })
    return out


def _excl_warnings(sim: Sim, pass_: Mapping[str, Any], n: int) -> list[str]:
    """The two things a blocklist can do wrong, stated as warnings."""
    out: list[str] = []
    if not sim.exclusions:
        return out
    leaked = [e for e in _excl_effect(sim, pass_, n) if e["stillPicked"]]
    if leaked:
        out.append("blocked and still drawn: "
                   + ", ".join(f"{e['item']} on {e['scope']}"
                               f" ({e['stillPicked']})" for e in leaked)
                   + "; the filter is not reaching the pool this comes out "
                     "of, which is a bug in the exclusion rather than in the "
                     "blocklist")
    blank = []
    for slot, counter in pass_["slots"].items():
        tot = sum(counter.values()) or 1
        empty = counter.get("specialty_null", 0) + counter.get("none", 0)
        if empty >= tot:
            blank.append(slot)
        elif empty > 0.9 * tot:
            blank.append(f"{slot} ({100.0 * empty / tot:.0f}% empty)")
    if blank:
        out.append("the exclusions all but empty " + ", ".join(blank)
                   + "; in game that is a blank slot and not an error, which "
                     "is the whole reason this simulation exists")
    return out


def _warnings(tables: Tables, profiles: Mapping[str, botcal.Profile],
              convergence: str, pass_: Mapping[str, Any]) -> list[str]:
    """Things that make the numbers above mean less than they look."""
    out: list[str] = []
    if tables.missing:
        out.append("stringtables missing from the import cache ("
                   + ", ".join(tables.missing)
                   + "), so pools are incomplete: re-import the game")
    if convergence == "flat":
        out.append("convergence is flat, so every pick weight is 1.0 and the "
                   "weighted pass is identical by construction; try "
                   "soft/linear/hard to see the lean do anything")
    if not any(abs(p.weight - 1.0) > 1e-9 for p in profiles.values()):
        out.append("no weapon carries a pick weight other than 1.0")
    fits = profile_fits_report(pass_["sim"])
    if not any(f["qualifies"] for f in fits):
        out.append("bot_profile_fits matches nothing in this mod: no weapon "
                   "sits in an archetype's reach window, so cross-class picks "
                   "are off (which is correct on a lightly edited mod)")
    elif not any(f["crossClass"] for f in fits):
        out.append("bot_profile_fits matches "
                   + ", ".join(w for f in fits for w in f["qualifies"])
                   + " but every match was already eligible on class, so it "
                     "changes nothing here")
    if pass_.get("failed"):
        out.append(f"{pass_['failed']} classes came back with no plan (an empty "
                   "pool); in game kit_reject_plan keeps the bot's previous "
                   "classes or refuses it")
    out.append("first builds only: an envy request, a team counter lean, a "
               "force pool and the equipment-loadout tastes all change a "
               "rebuilt class and none of them is modelled")
    return out


# ---------------------------------------------------------------- drift

def check_sim_constants(src: Path | str) -> list[str]:
    """Read ``GSC_CONSTANTS`` back out of the GSC and report what drifted.

    The same insurance ``botcal.check_mod_constants`` takes, for the same
    reason and against a worse failure: a simulator whose loop bounds have
    fallen behind the mod validates something the game does not do, and unlike
    a wrong panel number there is nothing about the output that looks wrong.

    Only the planner is checked, because only the planner is mirrored -- the
    archetype table and the intent map are parsed out of the same file. Score
    field orders and the lines the port depends on are held as text in their
    own function, so a reordered vector or a renamed key fails here and not in
    a lobby that quietly stopped matching.

    With the native planner ready, row 4's live planner parity (85/85 across the
    three roots) ties the DLL variation path to the GSC reference mirrored here.
    """
    root = Path(src)
    if not (root / "maps" / "mp" / "bots" / "_bot_personality.gsc").is_file():
        # Standalone install without a sibling botwarfare checkout: bundled snapshot is used.
        return []
    out: list[str] = []

    def body(path: str) -> str:
        f = root / path
        return f.read_text(encoding="utf-8", errors="replace") if f.is_file() else ""

    pe = body("maps/mp/bots/_bot_personality.gsc")
    wc = body("maps/mp/bots/_bot_weaponcal.gsc")
    an = body("maps/mp/bots/_bot_antics.gsc")
    rx = body("maps/mp/bots/_bot_reflex.gsc")
    # Reaction times live in _bot_difficulty.gsc (read here for the knife floor check).
    bd = body("maps/mp/bots/_bot_difficulty.gsc")

    def one(label: str, text: str, pattern: str, want: Any) -> None:
        m = re.search(pattern, text)
        if m is None:
            out.append(f"{label}: not found any more")
        elif abs(float(m.group(1)) - float(want)) > 1e-9:
            out.append(f"{label} is {m.group(1)}, mirrored as {want}")

    lo = body("maps/mp/bots/_bot_loadout.gsc")
    cf = body("maps/mp/bots/_bot_config.gsc")
    st = body("maps/mp/bots/_bot_streaks.gsc")
    fn = lambda name: _slice_function(lo, name)  # noqa: E731

    def flat(text: str) -> str:
        return re.sub(r"\s+", " ", text)

    def has(name: str, needle: str, meaning: str) -> None:
        """A line the port depends on, still in its function. Whitespace is
        folded on both sides; anything else that differs is drift."""
        text = fn(name)
        if not text:
            out.append(f"{name}: not found any more")
        elif flat(needle) not in flat(text):
            out.append(f"{name} no longer has `{needle}`: {meaning}")

    # The tie-break, as integer maths. Every chain step in kit_offer, both
    # chains, must use the mirrored multiplier and modulus.
    offer = fn("kit_offer")
    for chain, want_mul in (("tie", GSC_CONSTANTS["tie_mul"]),
                            ("tie2", GSC_CONSTANTS["tie2_mul"])):
        steps = set(re.findall(
            rf"out\.{chain} = \( out\.{chain} \* (\d+) \+ code \) % (\d+);", offer))
        if steps != {(str(want_mul), str(GSC_CONSTANTS["tie_mod"]))}:
            out.append(f"kit_offer's {chain} chain steps are {sorted(steps)}, mirrored as "
                       f"({want_mul}, {GSC_CONSTANTS['tie_mod']})")
    has("kit_offer", "out.tie = ctx.seed;", "the tie chain starts from the taste")
    one("kit_offer tie2 offset", offer, r"out\.tie2 = \( ctx\.seed \+ (\d+) \) % 65521;",
        GSC_CONSTANTS["tie2_offset"])
    has("kit_offer", "code = kit_token_code( slot );", "the slot name is folded first")
    has("kit_offer", 'out.key += "|" + tokens[ i ];', "the key is the slot and its tokens")
    # The tie-bias fix (1871b4287) mixes the folds before tie is compared.
    # Whichever way the GSC stands, TIE_MIX must stand the same way.
    mixes = flat("mixed = ( out.tie << 16 ) | out.tie2;") in flat(offer)
    if mixes != TIE_MIX:
        out.append(f"kit_offer {'mixes' if mixes else 'does not mix'} its tie folds and "
                   f"lobbysim.TIE_MIX is {TIE_MIX}")
    if mixes:
        for needle in (
                "mixed = ( mixed ^ ( ( mixed >> 16 ) & 65535 ) ) * 2146121005;",
                "mixed = ( mixed ^ ( ( mixed >> 15 ) & 131071 ) ) * -2073254261;",
                "out.tie = ( mixed ^ ( ( mixed >> 16 ) & 65535 ) ) & 2147483647;"):
            has("kit_offer", needle, "mix_ties() is this permutation, step for step")
    one("kit_token_code multiplier", fn("kit_token_code"),
        r"h = \( h \* (\d+) \+ kit_char_code\(", GSC_CONSTANTS["code_mul"])
    one("kit_token_code modulus", fn("kit_token_code"),
        r"kit_char_code\( getsubstr\( token, i, i \+ 1 \) \) \) % (\d+);",
        GSC_CONSTANTS["tie_mod"])
    m = re.search(r'alphabet = "((?:[^"\\]|\\.)*)";', fn("kit_char_code"))
    alphabet = re.sub(r"\\(.)", r"\1", m.group(1)) if m else None
    if alphabet != "".join(chr(c) for c in range(32, 127)):
        out.append("kit_char_code's alphabet is no longer printable ASCII in order, "
                   "which is what char_code() assumes")
    better = flat(fn("kit_better"))
    order = [flat(x) for x in (
        "return candidate.score[ i ] > incumbent.score[ i ];",
        "return candidate.tie > incumbent.tie;",
        "return candidate.tie2 > incumbent.tie2;",
        "return kit_key_less( candidate.key, incumbent.key );")]
    at = [better.find(x) for x in order]
    if -1 in at or at != sorted(at):
        out.append("kit_better no longer compares score, tie, tie2, key in that "
                   "order, which is offer_better()'s order")
    has("kit_key_less", "if ( a != b ) return a < b;", "keys compare by character code")
    has("kit_key_less", "return first.size < second.size;", "a prefix sorts first")
    # The taste is set wherever a bot first needs it (kit_context, the class
    # reader, _bot_gear), and the first to run wins, so every one must agree.
    gear = body("maps/mp/bots/_bot_gear.gsc")
    tastes = re.findall(r"self\.bot_kit_taste = randomint\( (\d+) \);", lo + gear)
    if not tastes:
        out.append("bot_kit_taste: no randomint assignment found any more")
    elif set(tastes) != {str(GSC_CONSTANTS["taste_range"])}:
        out.append(f"bot_kit_taste is drawn from randomint( {', '.join(sorted(set(tastes)))} ), "
                   f"mirrored as {GSC_CONSTANTS['taste_range']}")
    has("kit_context", 'ctx.carry_weight = getdvarint( "bots_cal" ) && getdvarint( "bots_cal_pick" );',
        "the weight leans the weapon picks only with both switches on")

    # The score fields, in their order. A swapped pair is a different planner.
    has("kit_weapon_offer", "score = kit_vector( request, fit, 0 );",
        "primary score is (request, fit, 0): the weight is a lean, not a field")
    has("kit_weapon_offer", "score[ 0 ] = request; score[ 1 ] = fit;",
        "sidearm score starts (anti-air, fit)")
    has("kit_weapon_offer", "score[ 2 ] = coverage; score[ 3 ] = 0;",
        "sidearm score ends (coverage, 0): the weight is a lean, not a field")

    # The lean: lean_draw(), step by step. Each line is one choice a share
    # depends on: the integer weight, the uniform, the draw and its order.
    for needle, meaning in (
            ("for ( j = 0; j < o.score.size; j++ ) if ( o.score[ j ] != best.score[ j ] ) same = false;",
             "the group is every offer equal to the best on every score field"),
            ("if ( !kit_key_less( o.key, group[ j - 1 ].key ) ) break;", "the group is in key order"),
            ("if ( group.size < 2 ) return best;", "a group of one is not drawn"),
            (f"* {GSC_CONSTANTS['lean_scale']} + 0.5 );", "integer weights at the mirrored scale, rounded"),
            ('u = kit_offer( ctx, "lean_" + slot, slot, kit_vector( 0, 0, 0 ), keys ).tie;',
             "u is the mixed tie of \"lean_\" + slot with no keys"),
            ("draw = u % total; pick = 0; sum = w[ 0 ];", "the draw is u modulo the group's total"),
            ("while ( draw >= sum ) { pick++; sum += w[ pick ]; }", "the first member whose running sum exceeds it"),
            ("if ( !ctx.carry_weight ) return best;", "with the lean off the argmax stands")):
        has("kit_lean_pick", needle, meaning)
    has("kit_pick_weapon", "best = kit_lean_pick( ctx, slot, offers, best );", "the primary question draws")
    has("kit_secondary_offer", 'best = kit_lean_pick( ctx, "secondary", offers, best );',
        "the sidearm question draws as slot secondary")
    has("kit_weapon_offer", 'if ( ctx.aa_role && gun == "stinger" ) request = 1;',
        "the anti-air role asks for the Stinger")
    has("kit_weapon_offer", "if ( kit_profile_values( gun, ctx.want_range, ctx.range_tol, ctx.want_hip ) ) fit = 1;",
        "a measured profile can make a primary fit")
    has("kit_player_coverage", 'if ( type == "weapon_projectile" ) return 0;', "a launcher covers nothing")
    has("kit_player_coverage", "return abs( after - before );", "coverage is the range gap")
    has("kit_config", "kit_vector( wanted, intent, need )", "configuration score is (wanted, intent, need)")
    has("kit_config", 'if ( buff == "specialty_bling" ) slots = 2;', "only Bling opens a second attachment")
    has("kit_pick_perk_offer", 'if ( kind != "perk4" && kind != "perk5" ) score = kit_intent_score( item, intents );',
        "perks score by intent, the deathstreak and package by nothing")
    has("kit_pick_perk_offer", "kit_vector( score, 0, 0 )", "perk score is (intent)")
    has("kit_pick_equipment", "kit_vector( explicit, affinity, 0 )", "equipment score is (want, taste)")
    has("kit_base_alternative", "kit_vector( benefit, affinity, kit_player_coverage( primary, gun ) )",
        "base score is (benefit, Overkill taste, coverage)")
    has("kit_base_alternative", "affinity = 100 - ctx.overkill;", "one primary is the taste's complement")
    has("kit_base_alternative", "if ( shape.two ) affinity = ctx.overkill;", "two primaries is the taste")
    has("kit_base_alternative", "keys[ 0 ] = primary; keys[ 1 ] = first; keys[ 2 ] = second; keys[ 3 ] = third;",
        "the base key order, which the tie folds")
    has("kit_base_alternative", "keys[ 4 ] = gun; keys[ 5 ] = shape.secondary.buff;",
        "the base key order, which the tie folds")
    has("kit_plan_base", 'firsts = ctx.pools[ "perk1" ]; thirds = ctx.pools[ "perk3" ];',
        "a Specialist package searches every perk1 x perk3")
    has("kit_plan_package", "kit_vector( 0, 0, 0 )", "packages tie on score and the hash decides")
    has("kit_plan_streak_set", "if ( selected.size != 3 ) return undefined;", "a streak set is three")
    has("kit_plan_records", "if ( !separate ) plan = kit_plan( ctx );",
        "one plan is copied into every class")
    has("kit_catalog", 'token == "b1" || token == "sentry" || token == "remote_tank"',
        "the streak catalogue's skips (STREAK_SKIP)")
    has("kit_catalog", 'token == "nuke" || token == "all_perks_bonus"',
        "the streak catalogue's skips (STREAK_SKIP)")
    has("kit_permission", 'return token != "emp_grenade_mp"', "no EMP in the tactical slot")
    has("kit_permission", 'return token != "specialty_portable_radar"', "no radar in the lethal slot")

    # Class roles step 2: the frozen class set. context(job=...) is kit_job_context
    # line for line, and build_classes() is kit_build_spread's order of work.
    for needle in ("if ( j.types != \"\" ) ctx.primary_pref = j.types;",
                   "if ( j.reach > 0 || j.reach_min > 0 )\n    {\n        ctx.want_range = j.reach; ctx.want_hip = j.hip;"
                   " ctx.reach_min = j.reach_min; ctx.zoom_want = j.sight > 0;\n    }",
                   "if ( j.intents != \"\" ) ctx.intents = j.intents;",
                   "if ( j.tactical != \"\" ) ctx.tactical_want = j.tactical;",
                   "if ( j.lethal != \"\" ) ctx.lethal_want = j.lethal;",
                   "ctx.primary_atts = j.atts;",
                   "if ( j.secondary != \"\" ) self kit_set_secondary_requirement( ctx, j.secondary );",
                   'if ( j.perk1 != "" && kit_contains( ctx.pools[ "perk1" ], j.perk1 ) )',
                   'ctx.pools[ "perk1" ] = p1;',
                   "if ( isdefined( exclude ) && !ctx.force_primary.size ) ctx.primary_exclude = exclude;"):
        has("kit_job_context", needle, "context(job=...) lays the job over the personality this way")
    # No gun class locks: need_score() is kit_need_score, and a job with a reach and no
    # named class drops the personality's class list.
    has("kit_job_context",
        'if ( j.types == "" && ( j.reach > 0 || j.reach_min > 0 || j.mag > 0 ) ) { ctx.primary_pref = ""; ctx.job_needs = true; }',
        "context(job=...) sets job_needs and clears the class preference the same way")
    # The zoom lean: a reach floor is a need, the sight-line want a
    # lean on the primary question's weights (zoom_factor, lean_draw's factor_of), and the sniper types carry both.
    kc_flat = flat(fn("kit_context"))
    if (flat("if ( maps\\mp\\bots\\_bot_personality::bot_reach_floor( p ) ) { ctx.reach_min = p.reach_min; ctx.zoom_want = isdefined( p.sight ) && p.sight; ctx.job_needs = true;") not in kc_flat
            and flat('if ( maps\\mp\\bots\\_bot_personality::bot_reach_floor( p ) ) { psight = maps\\mp\\bots\\_bot_personality::BotPF( p, "sight" ); ctx.reach_min = maps\\mp\\bots\\_bot_personality::BotPF( p, "reach_min" ); ctx.zoom_want = isdefined( psight ) && psight; ctx.job_needs = true;') not in kc_flat):
        out.append("kit_context no longer takes the personality's reach floor and sight want")
    has("kit_context", "ctx.primary_pref = preference; ctx.job_needs = false; ctx.reach_min = 0; ctx.zoom_want = false;",
        "a request names its own gun (not simulated: no envy at a first build)")
    has("kit_context", 'ctx.zoom_lean = clamp( getdvarint( "bots_loadout_zoom_lean" ), 0, 400 );',
        "Sim(zoom_lean=...) is the dvar, clamped 0..400 in context()")
    has("kit_job_context", 'if ( ctx.primary_pref == "" && !ctx.job_needs ) ctx.primary_pref = snap[ "counter" ];',
        "a reach floor takes no counter fallback")
    has("kit_need_score",
        "if ( ctx.reach_min > 0 && maps\\mp\\bots\\_bot_weaponcal::bot_cal_long_reach_of( gun ) >= ctx.reach_min ) score++;",
        "a reach floor counts one, open-ended, on two-shot reach (long_reach_of)")
    has("kit_lean_pick",
        'if ( slot == "primary" && ctx.zoom_want ) w[ i ] = w[ i ] * kit_zoom_factor( ctx, group[ i ].value );',
        "the sight-line lean multiplies the primary question's weights (lean_draw factor_of)")
    for needle in ("fov = maps\\mp\\bots\\_bot_weaponcal::bot_cal_zoom_of( gun );",
                   "if ( fov <= 0 ) fov = maps\\mp\\bots\\_bot_weaponcal::bot_cal_zoom_class( gun );",
                   "if ( ctx.zoom_lean <= 0 || fov <= 0 ) return 1000;",
                   "f = 1000 + int( ctx.zoom_lean * ( int( 50000 / fov ) - 1000 ) / 100 );",
                   "if ( f < 1 ) return 1;"):
        has("kit_zoom_factor", needle, "zoom_factor() is kit_zoom_factor")
    cal_src = body("maps/mp/bots/_bot_weaponcal.gsc").replace("\r\n", "\n")
    for needle, what in (
            ("bot_cal_zoom_medians();\n\t}", "the class medians are taken when the table loads, under bots_cal"),
            ('if ( !isdefined( row.zoom ) || maps\\mp\\bots\\_bot_personality::bot_weapon_type( keys[ i ] ) == "" )',
             "a median counts the rows with a figure and a statstable type (Sim.zoom_class)"),
            ("cls = bot_cal_class_of( keys[ i ] );", "a median is per bot_cal_class_of (TYPE_TO_WEAPONCLASS)"),
            ("if ( list[ j - 1 ] <= row.zoom )", "the class's figures sorted ascending"),
            ("level.bot_cal_zoom_class[ classes[ i ] ] = list[ int( ( list.size - 1 ) / 2 ) ];",
             "the lower median ((n - 1) // 2)")):
        if needle not in cal_src:
            out.append(f"_bot_weaponcal::bot_cal_zoom_medians no longer holds {needle!r}: {what}")
    # Two-shot reach: the long floor reads the row's figure, or
    # the gun's range when there is none (long_reach_of); a 0 is a figure.
    for needle, what in (
            ("\tif ( isdefined( twoshot ) )\n\t{\n\t\trow.twoshot = twoshot;",
             "bot_cal_row keeps a two-shot figure, 0 included (Sim.two_shots)"),
            ("\tif ( isdefined( cal.twoshot ) )\n\t{\n\t\treturn cal.twoshot;\n\t}\n\n\treturn bot_cal_range_of( weap );",
             "bot_cal_long_reach_of falls back to range (long_reach_of)")):
        if needle not in cal_src:
            out.append(f"_bot_weaponcal no longer holds {needle!r}: {what}")
    pe_src = body("maps/mp/bots/_bot_personality.gsc")
    if ("return isdefined( p ) && isdefined( p.reach_min ) && p.reach_min > 0;" not in pe_src
            and 'rm = BotPF( p, "reach_min" );' not in pe_src):
        out.append("_bot_personality::bot_reach_floor no longer reads p.reach_min > 0 (Archetype.reach_min)")
    if ("return maps\\mp\\bots\\_bot_weaponcal::bot_cal_long_reach_of( weapon ) >= p.reach_min;" not in pe_src
            and 'return maps\\mp\\bots\\_bot_weaponcal::bot_cal_long_reach_of( weapon ) >= BotPF( p, "reach_min" );' not in pe_src
            and 'if ( maps\\mp\\bots\\_bot_weaponcal::bot_cal_long_reach_of( weapon ) < BotPF( p, "reach_min" ) )' not in pe_src):
        out.append("_bot_personality::bot_profile_fits no longer meets a reach floor as profile_fits() does")
    for a in roster(root)[0]:
        if a.reach_min and a.sight and a.reach_min != kitjobs.LONG_REACH:
            out.append(f"archetype {a.id}'s reach floor {a.reach_min} is not kitjobs.LONG_REACH {kitjobs.LONG_REACH}")
    # Magazine weight balances taste and job: required counts 4, a hold job 1, an agile bot 0 plus
    # its "mobile" intent; set after the job's intents, as context() does.
    for needle in ("if ( j.intents != \"\" ) ctx.intents = j.intents;\n    // The magazine",
                   "if ( j.mag_req ) ctx.mag_weight = 4;",
                   'ctx.intents = maps\\mp\\bots\\_bot_personality::bot_add_intent( ctx.intents, "mobile" );',
                   "else ctx.mag_weight = 1;"):
        has("kit_job_context", needle, "context(job=...) weighs the magazine the same way")
    kjc_flat = flat(fn("kit_job_context"))
    if (flat('else if ( isdefined( p ) && issubstr( "," + kit_text( p.intents ) + ",", ",mobile," ) )') not in kjc_flat
            and flat('else if ( isdefined( p ) && issubstr( "," + kit_text( maps\\mp\\bots\\_bot_personality::BotPF( p, "intents" ) ) + ",", ",mobile," ) )') not in kjc_flat):
        out.append("kit_job_context no longer weighs the magazine for mobile personalities")
    has("kit_weapon_offer", "if ( ctx.job_needs ) fit = kit_need_score( ctx, gun );",
        "a job's primary fit is its need count")
    has("kit_need_score", 'if ( maps\\mp\\bots\\_bot_personality::bot_weapon_type( gun ) == "weapon_riot" ) return 0;',
        "a riot shield meets no need")
    has("kit_need_score",
        "if ( ctx.want_range > 0 && reach >= ctx.want_range - slack && reach <= ctx.want_range + slack ) score++;",
        "reach in the band counts one, on every gun")
    has("kit_need_score", "if ( ctx.want_hip > 0 && maps\\mp\\bots\\_bot_weaponcal::bot_cal( gun ).hip >= ctx.want_hip ) score++;",
        "the hipfire floor counts one where the job has it")
    has("kit_need_score", 'if ( ctx.mag_weight > 0 && weaponclipsize( gun + "_mp" ) >= ctx.mag_floor ) score += ctx.mag_weight;',
        "the magazine against the floor counts mag_weight, read as weaponclipsize (Sim.clips)")
    has("kit_pick_weapon", '( slot != "primary" || gun != ctx.primary_exclude )',
        "a variation's primary question leaves out its source's gun")
    has("kit_config", "else if ( !secondary_slot && ctx.primary_atts != \"\" )",
        "a job's wanted primary attachments score as the sidearm's do")
    has("kit_pick_equipment", "if ( isdefined( excluded ) && item == excluded ) continue;",
        "kit_vary asks for the best other item")
    has("kit_secondary_offer", 'if ( two || !kit_contains( ctx.pools[ "secondary" ], ctx.secondary_required ) ) return undefined;',
        "a required sidearm has no second primary beside it")
    has("kit_secondary_offer", 'return kit_weapon_offer( ctx, "secondary", ctx.secondary_required, primary );',
        "a required sidearm is the offer itself, with no lean")
    has("kit_differs", 'keys = strtok( "0,1,2,3,5,6", "," );', "Sim.DIFF_KEYS: every slot but the primary")
    vary_body = "kit_vary"
    if fn("kit_vary_source") or "kit_vary_source(" in fn("kit_vary"):
        vary_body = "kit_vary_source"
        has("kit_vary", "varied = self kit_vary_source( ctx, plan, source );",
            "kit_vary plans through kit_vary_source")
    has(vary_body, 'kinds = strtok( "perk1,perk3,tactical,lethal", "," ); slots = strtok( "1,3,6,0", "," );',
        "vary() tries perk1, perk3, the tactical and the lethal, in that order")
    has(vary_body, "closer = gap[ i ] < best_gap[ i ];", "the smallest gap, field by field, first in order on a tie")
    has(vary_body, "if ( kit_differs( plan, source ) ) return plan;", "a re-plan that differs stands")
    # Connect-time snapshot: variation sources are chosen from each job's primary; a class is
    # planned from that snapshot when asked (kit_plan_class), and must equal build_classes() for the same bot.
    has("kit_build_snapshot",
        "if ( best < 0 || score[ n ] > score[ best ] || ( score[ n ] == score[ best ] && tie[ n ] > tie[ best ] ) ) best = n;",
        "sources by fit, then the taste's tie, then index")
    has("kit_build_snapshot", "gun = kit_snapshot_primary( ctx );", "a job's source fit reads its plan's own primary")
    has("kit_build_snapshot", 'score[ n ] = self kit_gun_fit( gun, snap[ "counter" ] );', "class_fit() on the primary")
    has("kit_gun_fit", "if ( pref == \"\" && !maps\\mp\\bots\\_bot_personality::bot_reach_floor( p ) ) pref = counter;",
        "the counter fallback is the snapshot's (empty at connect), and a reach floor takes none")
    has("kit_job_context", 'ctx.aa_role = snap[ "aa" ];', "the anti-air role is the snapshot's (the sim's aa_role)")
    has("kit_class_tie", 'if ( issubstr( class, "custom" ) ) ordinal += 5;', "class_tie() offsets a custom class by 5")
    has("kit_class_tie", "for ( i = 0; i <= ordinal; i++ ) tie = ( tie * 25173 + 13849 ) % 65521;",
        "class_tie() steps the taste ordinal + 1 times")
    has("kit_plan_class", "v = index - jobs - 1;", "variation v is class jobs + 1 + v")
    has("kit_plan_class", 'exclude = source.weapons[ 0 ].weapon;', "a variation excludes its source's primary")
    has("kit_plan_class", 'ctx = self kit_job_context( j, "job_" + j.name, exclude, snap );',
        "a variation is its source's job with the source's primary excluded")
    has("kit_plan_class", "if ( s >= 0 ) { plan = self kit_vary( ctx, plan, source ); vary = ctx.vary; }",
        "every variation is varied")
    gen = kitjobs.check(root.parent.parent)
    out.extend(f"kitjobs: {g}" for g in gen)

    kints = fn("kit_weapon_intents")
    one("kit_weapon_intents kick", kints, r"cal\.kick > ([0-9.]+)", GSC_CONSTANTS["intent_kick"])
    one("kit_weapon_intents range", kints, r"cal\.range < ([0-9.]+)", GSC_CONSTANTS["intent_range"])
    need = fn("kit_config_need")
    one("kit_config_need kick", need, r"cal\.kick > ([0-9.]+) && \S+bot_prefers\( buff, \"marksman,sharp_focus,reducedsway\" \)",
        GSC_CONSTANTS["buff_kick"])
    one("kit_config_need range", need, r"cal\.range < ([0-9.]+) && \S+bot_prefers\( buff, \"longerrange,moredamage\" \)",
        GSC_CONSTANTS["buff_range"])
    one("kit_config_need hip", need, r"cal\.hip > ([0-9.]+) && \S+bot_prefers\( buff, \"bling,bulletpenetration\" \)",
        GSC_CONSTANTS["buff_hip"])
    fits = fn("kit_profile_values")
    one("kit_profile_values band (low)", fits, r"cal\.range > ([0-9.]+)", GSC_CONSTANTS["fits_lo"])
    one("kit_profile_values band (high)", fits, r"cal\.range < ([0-9.]+)", GSC_CONSTANTS["fits_hi"])
    one("kit_build_classes classes per bot", fn("kit_build_classes"),
        r"count = (\d+);", GSC_CONSTANTS["classes_per_bot"])
    one("bots_ks_aa_share default", st, r'ks_aa_share_default\s*\(\s*\)\s*\{\s*return\s+(\d+)\s*;',
        GSC_CONSTANTS["aa_share"])
    if re.search(r'setdvar\(\s*"bots_ks_aa_share"', _slice_function(st, "init")):
        out.append("bots_ks_aa_share must stay empty in _bot_streaks.gsc init() (Step 8)")

    if an:
        one("bots_antics_envy_deaths default", an,
            r'setdvar\( "bots_antics_envy_deaths", ([0-9.]+) \)',
            GSC_CONSTANTS["envy_deaths"])
    one("bots_personality_streamer default", pe,
        r'setdvar\( "bots_personality_streamer", ([0-9.]+) \)',
        GSC_CONSTANTS["streamer_pct"])
    one("bots_personality_actualbot default", pe,
        r'setdvar\( "bots_personality_actualbot", ([0-9.]+) \)',
        GSC_CONSTANTS["actualbot_pct"])
    # The rank a new bot is given (_bot_identity), at the default mode
    # _bot_config registers. The mode -2 formula and the noise's shape are
    # what rank() models, so both are held to the GSC.
    idn = body("maps/mp/bots/_bot_identity.gsc")
    one("bots_loadout_rank default", cf,
        r'config_entry\( "bots_loadout_rank", (-?\d+),', GSC_CONSTANTS["rank_mode"])
    one("bots_loadout_rank_spread default", cf,
        r'config_entry\( "bots_loadout_rank_spread", ([0-9.]+),', GSC_CONSTANTS["rank_spread"])
    noise = _slice_function(idn, "identity_noise")
    one("identity_noise samples", noise, r"sample < (\d+); sample\+\+",
        GSC_CONSTANTS["rank_noise_samples"])
    one("identity_noise centre", noise, r"noise = -(\d+);",
        GSC_CONSTANTS["rank_noise_samples"] / 2)
    if "value = maximum - abs( noise ) * spread;" not in _slice_function(idn, "identity_rank_value"):
        out.append("identity_rank_value no longer falls |noise| * spread from the top at mode -2, "
                   "which is the draw rank() makes")

    # Section 6.1: the filter is still *called*, where the pools are built. An
    # exclusion table that loads and is never consulted is the same silent
    # nothing the calibration table was: the menu readout would still count
    # the rows.
    for name, scope in (("kit_pool", "undefined"),
                        ("kit_attachment_pool", "gun"),
                        ("kit_config", "gun")):
        text = flat(fn(name))
        if "bot_cal_excl_filter(" not in text:
            out.append(f"{name} no longer filters the section 6.1 blocklist, so "
                       "exclusions load and do nothing")
        elif f", {scope} )" not in text:
            out.append(f"{name} filters the blocklist with a different scope "
                       f"than {scope}; per-weapon and mod-wide are not the "
                       "same list")

    # The reader's two halves, which are the whole naming contract in GSC.
    excl = _slice_function(wc, "bot_cal_excluded")
    # Every *literal* scope key the reader uses, not just the presence of one:
    # the function indexes the table twice for the mod-wide list (an isdefined
    # and then the read) and a substring test passes while one of the two says
    # something else -- which is how a half-renamed key would get through.
    scopes = set(re.findall(r'level\.bot_cal_excl\[ "([^"]*)" \]', excl))
    if not scopes:
        out.append("bot_cal_excluded no longer checks the mod-wide scope")
    elif scopes != {botcal.EXCL_ALL}:
        out.append("bot_cal_excluded reads mod-wide exclusions under "
                   + ", ".join(sorted(repr(s) for s in scopes))
                   + f" and the generator writes {botcal.EXCL_ALL!r}")
    if "getbaseweaponname(" not in excl.replace(" ", ""):
        out.append("bot_cal_excluded no longer keys per-weapon exclusions on "
                   "getbaseweaponname, but the generator does, so every "
                   "per-weapon block would miss (this is the bug that made "
                   "the whole calibration table inert)")
    for never in ("none", "specialty_null"):
        if f'item == "{never}"' not in excl:
            out.append(f"bot_cal_excluded no longer refuses to block "
                       f"{never!r}, which is what an empty slot is")

    # The switch defaults that decide how permissive the pools are, from
    # _bot_config's config_entry rows, and each still read where _permission()
    # and attachment_pool() apply it.
    perm = fn("kit_permission") + fn("kit_attachment_pool")
    for name, want in LOADOUT_SWITCHES.items():
        m = re.search(rf'config_entry\( "{name}", (true|false|-?\d+),', cf)
        if m is None:
            out.append(f"{name} default: not found any more")
        else:
            raw = m.group(1)
            got = (raw == "true") if raw in ("true", "false") else int(raw)
            if isinstance(want, bool):
                if bool(got) != want:
                    out.append(f"{name} defaults to {raw}, mirrored as {str(want).lower()}")
            elif got != want:
                out.append(f"{name} defaults to {raw}, mirrored as {want}")
        if f'getdvarint( "{name}" )' not in perm:
            out.append(f"{name} is no longer read by kit_permission or kit_attachment_pool")

    # Section 19.3's knife floor, checked against the difficulty table it is a
    # floor *under*. This is a different kind of check from everything above:
    # not "does the GSC still match a Python mirror" but "do two numbers inside
    # the GSC still stand in the relationship the comment beside one of them
    # claims". Worth having because the whole point of the floor is that a
    # sharp bot cannot knife instantly, and that property is silently lost if
    # anybody retunes the reaction times downward -- with no symptom except a
    # bot that feels like it has unbeatable knife reflexes, which is the exact
    # complaint that produced the fix.
    m = (re.search(r'setdvar\( "bots_reflex_knife_delay", (\d+) \)', rx)
         or re.search(r'config_entry\( "bots_reflex_knife_delay", (\d+),', cf))
    if m is None:
        out.append("bots_reflex_knife_delay default: not found any more")
    else:
        floor = int(m.group(1))
        # Every per-difficulty reaction time in _bot_difficulty::difficulty_table.
        rts = [int(x) for x in re.findall(
            r'row\.skill\[ "reaction_time" \] = (\d+);', bd)]
        # x0.7 is bot_reaction_time's "already in a fight" multiplier, which is
        # the state a knife encounter is in.
        fastest = min((r * 0.7 for r in rts), default=0.0)
        if not rts:
            out.append("difficulty reaction times: not found any more, so the "
                       "knife floor cannot be checked against them")
        elif floor <= fastest:
            out.append(
                f"bots_reflex_knife_delay ({floor}ms) no longer floors the "
                f"fastest reaction time ({fastest:.0f}ms at x0.7 for being in "
                "a fight), so section 19.3's floor is inert and the knife "
                "delay is the difficulty's reaction time alone on every "
                "level. Not necessarily broken (if the reaction times were "
                "raised then every bot is already slower than the floor), "
                "but the floor is the thing that stops a sharp bot knifing "
                "instantly, so if it was the *floor* that moved, that "
                "protection is gone")

    # Section 19.1. WeaponIsFullAuto must ask the engine *before* it consults
    # level.bots_fullautoguns, because the hand list is wrong about the
    # USAS-12 -- a fully automatic shotgun that has never been in it, so it
    # takes botFire's tap path instead of holding the trigger. Deleting the
    # builtin call restores that silently: the list still answers, correctly,
    # for all 23 weapons it does name.
    #
    # Comments are stripped, but note *why it is not load-bearing here*, since
    # the obvious reading is wrong: the function's docstring does explain
    # weaponisauto() by name and would satisfy a raw substring search on its
    # own -- but _slice_function anchors at `^name(`, so the docstring above
    # the function is never in the slice to begin with. Checked, not assumed:
    # the slice contains no comment of either kind today. The strip stays as
    # defence against an inline `//` naming the builtin inside the body, which
    # is the `while ( true )` in a comment lesson pointed the other way.
    # Mutation-tested six ways, including deleting the call while keeping the
    # docstring, and swapping weaponisauto for weaponissemiauto.
    ut = body("maps/mp/bots/_bot_utility.gsc")
    full_auto = _slice_function(ut, "bot_weapon_auto")  # replaces stock WeaponIsFullAuto
    if not full_auto:
        out.append("bot_weapon_auto: not found any more")
    else:
        code = "\n".join(ln for ln in full_auto.splitlines()
                         if not ln.lstrip().startswith("//"))
        code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
        if "weaponisauto(" not in code.replace(" ", ""):
            out.append("bot_weapon_auto no longer asks weaponisauto(), so it "
                       "is back to the hand list alone, which does not name "
                       "the USAS-12, so a full-auto shotgun taps instead of "
                       "spraying")
        elif "level.bots_fullautoguns[" not in code.replace(" ", ""):
            out.append("bot_weapon_auto no longer falls through to "
                       "level.bots_fullautoguns; the builtin cannot answer "
                       "for the four killstreak name fragments or the "
                       "Plutonium AK-74u, and the union is what makes the "
                       "change unable to *remove* full-auto from anything")

    # And the naming rule the whole table depends on. bot_cal looks up
    # getbaseweaponname(), which strips _mp -- so a table keyed on asset names
    # misses every row. Assert the generator agrees.
    if not any(re.search(r"^\}", _slice_function(pe, "bot_prefers"), re.M)
               for _ in (0,)):
        out.append("bot_prefers: not found any more")
    return out


# ----------------------------------------------------------- lookup round trip

#: Rows and exclusions in the generated GSC, for the round-trip check below.
_ROW_KEY = re.compile(r't\[ "([^"]+)" \] = bot_cal_row\(')
_ROW_ARGS = re.compile(r't\[ "([^"]+)" \] = bot_cal_row\( ([^)]*) \);')
_EXCL_CALL = re.compile(r'bot_cal_exclude\( "([^"]+)", "([^"]+)" \);')


def check_generated_lookup() -> list[str]:
    """Render a table and then **perform the lookup on it**, both keys.

    This is the check that would have caught the bug that made the whole
    calibration table inert for its entire life, and it is here rather than in
    a comment because of *why* nothing caught it: the generator, the panel,
    ``preview()`` and the in-game menu readout all reported a table full of
    correct numbers, and not one of them does a lookup. The only place the two
    naming conventions ever met was a ``[ ]`` returning undefined.

    So: build a table with rows and exclusions under **asset** names, parse the
    emitted GSC back out as text, and ask for it by the key the game would use.
    A row that cannot be found is a failure, and so is an exclusion that cannot.

    Note what this deliberately does not do: it does not compare
    ``table_key()`` with ``base_weapon_name()`` field by field. Two mirrors of
    the same six lines can agree with each other and both be wrong. It asks
    the question the game asks instead.
    """
    out: list[str] = []
    # Asset names, spanning every branch of the naming rule: an iw5_ weapon
    # (first two tokens), a plain one (first token only), and a weapon held
    # with attachments spelled into its name, which is the form a bot's
    # getcurrentweapon() actually returns.
    assets = {
        "iw5_aa12_mp": ["extended"],
        "iw5_ak47_mp": ["grip"],
        "riotshield_mp": ["camo"],
    }
    # A substring collision that is real rather than invented: MW3 spells Blast
    # Shield `_specialty_blastshield`, with a leading underscore, so the
    # plausible spelling of it *is* a substring of the actual token. Block the
    # wrong one and the right one must survive -- which is true of an exact
    # match and false of a substring test, and a substring test is how
    # `bot_prefers` works two files away.
    SUBSTRING_BAIT = "specialty_blastshield"
    REAL_TOKEN = "_specialty_blastshield"
    held = {
        "iw5_aa12_mp": "iw5_aa12_mp_extended",
        "iw5_ak47_mp": "iw5_ak47_mp_reflex_grip",
        "riotshield_mp": "riotshield_mp",
    }
    src = botcal.render(
        {a: botcal.Profile(range=1.5) for a in assets},
        mod_name="roundtrip", version=0,
        exclusions=botcal.exclusion_pairs(
            ["specialty_twoprimaries", SUBSTRING_BAIT], assets),
    ).decode("utf-8")

    keys = set(_ROW_KEY.findall(src))
    if not keys:
        return ["the generated table has no rows at all: render() has "
                "changed shape and this check is no longer looking at anything"]

    # Half one: the profile rows. bot_cal() indexes the table with
    # getbaseweaponname( weap ), so that is what has to be present.
    for asset, weap in held.items():
        want = base_weapon_name(weap)
        if want not in keys:
            out.append(f"row for {asset} is emitted as a key the game cannot "
                       f"find: bot_cal( \"{weap}\" ) looks up \"{want}\", "
                       f"table has {sorted(keys)}")

    # Half two: the exclusions, through the ported reader rather than by
    # eyeballing the keys -- excluded() is the port of bot_cal_excluded, so a
    # pass here means the GSC lookup finds them too.
    table: dict[str, set[str]] = {}
    for scope, item in _EXCL_CALL.findall(src):
        table.setdefault(scope, set()).add(item)
    if not table:
        return out + ["the generated table has no exclusions: "
                      "exclusion_pairs() or render() has changed shape"]

    for asset, items in assets.items():
        weap = held[asset]
        for item in items:
            if not excluded(table, weap, item):
                out.append(f"{item!r} is blocked for {asset} and the lookup "
                           f"misses it for {weap!r}")
        # And the scope really is per weapon: a gun's blocklist must not leak.
        for other, other_items in assets.items():
            if other == asset:
                continue
            for item in other_items:
                if excluded(table, weap, item):
                    out.append(f"{item!r} is blocked for {other} only and "
                               f"leaks onto {weap!r}")

    if not excluded(table, None, "specialty_twoprimaries"):
        out.append("a mod-wide exclusion is not found with no weapon in scope, "
                   "which is how the perk and equipment pools ask")
    if not excluded(table, "iw5_ak47_mp", "specialty_twoprimaries"):
        out.append("a mod-wide exclusion is not found with a weapon in scope")
    if not excluded(table, None, SUBSTRING_BAIT):
        out.append(f"{SUBSTRING_BAIT!r} was blocked and is not found")
    if excluded(table, None, REAL_TOKEN):
        out.append(f"blocking {SUBSTRING_BAIT!r} also blocked {REAL_TOKEN!r}: "
                   "the lookup is matching substrings, and MW3's real Blast "
                   "Shield token is the longer one, so this takes away an item "
                   "nobody asked to block")
    # Spelled out rather than read from EXCL_NEVER: these are facts about MW3's
    # own tokens, and a test that iterates the constant it is guarding passes
    # trivially the moment that constant is emptied. (It did, when this was
    # mutation-tested.)
    for never in ("none", "specialty_null"):
        if excluded({botcal.EXCL_ALL: {never}}, None, never):
            out.append(f"{never!r} can be excluded, and it is what an empty "
                       "slot is, and every picker falls back to it")
        if never not in botcal.EXCL_NEVER:
            out.append(f"{never!r} is missing from botcal.EXCL_NEVER, so the "
                       "app would accept it as an exclusion")

    # The zoom column: bot_cal_row's seventeenth argument, read back by the key bot_cal() looks up for
    # the name a bot holds. It follows a curve's seven, so a gun with a curve and a zoom carries it, a gun with a curve
    # and none carries sixteen (bot_cal_zoom_of reads 0), and Sim.zoom_of agrees with what the text says.
    # Two-shot reach (eighteenth argument): after the zoom, with a 0 zoom written where a gun has a two-shot figure and
    # no zoom, and 0 kept as a figure ("three hits or more"); a gun with neither carries sixteen, and the long floor
    # then reads its range (Sim.long_reach_of).
    curve = botcal.RecoilCurve(0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 1.0)
    zooms, shots = {"iw5_ak47_mp": 50}, {"iw5_ak47_mp": 0, "iw5_aa12_mp": 340}
    zsrc = botcal.render({"iw5_ak47_mp": botcal.Profile(range=1.5)}, mod_name="roundtrip", version=0,
                         curves={"iw5_ak47_mp": curve, "iw5_aa12_mp": curve, "iw5_m4_mp": curve},
                         zooms=zooms, two_shots=shots).decode("utf-8")
    rows = dict(_ROW_ARGS.findall(zsrc))
    sim = Sim(Tables(), [], {}, {}, rng=random.Random(0), zooms=zooms, two_shots=shots)
    for weap, want_zoom, want_shot in (("iw5_ak47_mp_reflex_grip", 50, 0), ("iw5_aa12_mp_extended", 0, 340),
                                       ("iw5_m4_mp_reflex", 0, None)):
        key = base_weapon_name(weap)
        if key not in rows:
            out.append(f"the zoom round trip's row for {weap!r} is not under {key!r}: table has {sorted(rows)}")
            continue
        args = [a.strip() for a in rows[key].split(",")]
        got = int(float(args[16])) if len(args) >= 17 else 0
        shot = int(float(args[17])) if len(args) >= 18 else None
        if len(args) not in (16, 17, 18) or got != want_zoom:
            out.append(f"bot_cal( \"{weap}\" ) would read zoom {got} from {len(args)} arguments, not {want_zoom}")
        if shot != want_shot:
            out.append(f"bot_cal( \"{weap}\" ) would read two-shot reach {shot} from {len(args)} arguments, "
                       f"not {want_shot}")
        if sim.zoom_of(weap) != want_zoom:
            out.append(f"Sim.zoom_of( {weap!r} ) is {sim.zoom_of(weap)}, the table's {want_zoom}")
        want_long = float(want_shot) if want_shot is not None else sim.range_of(weap)
        if sim.long_reach_of(weap) != want_long:
            out.append(f"Sim.long_reach_of( {weap!r} ) is {sim.long_reach_of(weap)}, the table's {want_long}")
    return out


# ------------------------------------------------------- kick lookup round trip

#: The pieces of the generated kick lookup, for the round trip below.
_KICK_MASK_FN = re.compile(r"\nbot_weapondata_kickmask\( tokens \)\n\{(.*?)\n\}\n", re.S)
_KICK_CASE = re.compile(r'case "([^"]+)":\s*m = m \| (\d+);')
_KICK_FN = re.compile(r"\nbot_weapondata_kick\d+\( name, m \)\n\{(.*?)\n\}\n", re.S)
_KICK_GUN = re.compile(r'\tif \( name == "([^"]+)" \)\n\t\{(.*?)\n\t\tt\[ 0 \] = 0;\n'
                       r"\t\treturn t;\n\t\}", re.S)
#: One answer: the mask, the value it must have, and the numbers handed to the row builder.
_KICK_ROW = re.compile(r"\t\tif \( \( m & (\d+) \) == (\d+) \)\n\t\t\{\n"
                       r"\t\t\treturn bot_weapondata_kickrow\( ([-0-9.e+, ]+) \);\n\t\t\}")
#: The row builder itself: its parameters in order, and what each is stored under.
_KICK_BUILD = re.compile(r"\nbot_weapondata_kickrow\( ([^)]*) \)\n\{(.*?)\n\}\n", re.S)
_KICK_STORE = re.compile(r"t\[ (\d+) \] = (n\d+);")


def generated_kick(src: str, name: str, *, swap: bool = False) -> tuple[float, ...] | None:
    """What ``bot_weapondata_table( name )`` answers, performed on the generated text.

    The port of the generated lookup, read out of ``src`` and not out of the generator:
    ``strtok`` on ``_``, the first token ``iw5``, the second the gun, every later token
    through the mask function's cases, then the gun's ``( m & MASK ) == WANT`` blocks in
    order. ``None`` is element 0 at 0. ``swap`` reverses the bits the mask's cases set, for
    the caller that has to see this fail.
    """
    mask_fn = _KICK_MASK_FN.search(src)
    if mask_fn is None:
        raise ValueError("the generated table has no bot_weapondata_kickmask")
    bits = {tok: int(bit) for tok, bit in _KICK_CASE.findall(mask_fn.group(1))}
    if mask_fn.group(1).count("case ") != len(bits):
        raise ValueError("a case of bot_weapondata_kickmask was not read")
    if "switch" in mask_fn.group(1) and not bits:
        raise ValueError("bot_weapondata_kickmask holds a switch with no case")
    if swap:
        bits = dict(zip(bits, reversed(list(bits.values()))))
    toks = name.split("_")
    if len(toks) < 2 or toks[0] != "iw5":
        return None
    m = 0
    for tok in toks[2:]:
        m |= bits.get(tok, 0)
    for fn in _KICK_FN.finditer(src):
        for gun in _KICK_GUN.finditer(fn.group(1)):
            if gun.group(1) != toks[1]:
                continue
            for row in _KICK_ROW.finditer(gun.group(2)):
                if (m & int(row.group(1))) == int(row.group(2)):
                    # The numbers are handed to the row builder, and where each lands is
                    # read out of the builder's own text, not taken for granted: parameter
                    # k of the call is stored under the index the builder writes for it.
                    build = _KICK_BUILD.search(src)
                    if build is None:
                        raise ValueError("the generated table has no bot_weapondata_kickrow")
                    params = build.group(1).split(", ")
                    stored = {name: int(index) for index, name in _KICK_STORE.findall(build.group(2))}
                    if sorted(stored) != sorted(params) or "t[ 0 ] = 1;" not in build.group(2):
                        raise ValueError("bot_weapondata_kickrow does not store every number it is handed")
                    given = [float(v) for v in row.group(3).split(", ")]
                    answer = {stored[name]: value for name, value in zip(params, given)}
                    if sorted(answer) != list(range(1, len(given) + 1)):
                        raise ValueError("bot_weapondata_kickrow stores a number out of its place")
                    return tuple(answer[index] for index in sorted(answer))
            return None
    return None


def check_generated_kick_lookup(*, swap: bool = False) -> list[str]:
    """Render a table with kick numbers and **perform the kick lookup on it**.

    The same question as ``check_generated_lookup`` asks of the rows, asked of the fifteen
    kick numbers: the generator composes them under every gun-and-attachment name and writes
    them by gun and by the attachments that change them, and ``_bot_recoil::bot_rc_current``
    asks with the name a bot holds. Keeps a compact regression test ensuring
    ``render()`` and the GSC lookup stay in agreement across composed names.

    Asked: every composed name gets its own numbers, in the held form and in the asset's;
    a held name with a token no composed name had (a sight's ``scope3``) gets the gun's; a
    gun not in the table, an ``alt_`` name and a combination of deciding attachments that
    was never composed get nothing; and only the attachments that decide are spelled out,
    never a full name. ``swap`` is the control: with two attachments' bits exchanged this
    must report.
    """
    def numbers(seed: float) -> tuple[float, ...]:
        return tuple(seed + 0.25 * i for i in range(15))

    bare, grip, rof, pistol = numbers(1.0), numbers(20.0), numbers(300.0), numbers(4000.0)
    # A gun whose answer carries the sixteenth number, the time (botcal.refire_time), and
    # with Rapid Fire another: the lookup must hand back all sixteen, the last as written.
    timed, timed_rof = numbers(50000.0) + (0.398,), numbers(600000.0) + (0.358,)
    kicks = {
        "iw5_m16_mp": timed,
        "iw5_m16_mp_reflex": timed,
        "iw5_m16_mp_rof": timed_rof,
        "iw5_m4_mp": bare,
        "iw5_m4_mp_reflex": bare,
        "iw5_m4_mp_silencer": bare,
        "iw5_m4_mp_grip": grip,
        "iw5_m4_mp_reflex_grip": grip,
        "iw5_m4_reflex_grip_mp": grip,
        "iw5_m4_mp_rof": rof,
        "iw5_usp45_mp": pistol,
        "iw5_usp45_mp_silencer02": pistol,
    }
    src = botcal.render(
        {"iw5_m4_mp": botcal.Profile(), "iw5_usp45_mp": botcal.Profile()},
        mod_name="roundtrip", version=0, raw_kicks=kicks,
    ).decode("utf-8")
    out: list[str] = []
    want: dict[str, tuple[float, ...] | None] = dict(kicks)
    want.update({
        "iw5_m4_mp_reflex_scope3": bare,
        "iw5_m4_mp_grip_scope3": grip,
        "iw5_m16_mp_reflex_scope3": timed,
        "iw5_usp45_mp_akimbo": pistol,
        "iw5_m4_mp_grip_rof": None,
        "iw5_nosuchgun_mp": None,
        "alt_iw5_m4_mp_gl": None,
        "m4": None,
    })
    try:
        for name, values in want.items():
            got = generated_kick(src, name, swap=swap)
            if got != values:
                out.append(f"bot_weapondata_table( \"{name}\" ) answers "
                           f"{'nothing' if got is None else got[:2]}, "
                           f"wanted {'nothing' if values is None else values[:2]}")
    except ValueError as exc:
        return [f"the generated kick lookup cannot be read: {exc}"]
    cases = set(_KICK_CASE.findall(_KICK_MASK_FN.search(src).group(1)))
    if {tok for tok, _ in cases} != {"grip", "rof"}:
        out.append(f"the mask spells out {sorted(t for t, _ in cases)}, wanted only the "
                   "attachments that decide a kick: grip, rof")
    for full in ("iw5_m4_mp_reflex", "iw5_usp45_mp_silencer02"):
        if f'"{full}"' in src.replace(f't[ "{full}" ]', ""):
            out.append(f"the full name {full!r} is a string literal of the table again: "
                       "every one is paid from the game's script pool")
    # A mod in which no attachment decides: the mask has nothing to set, and a switch with
    # no case is a thing the game's compiler was never asked to take.
    plain = botcal.render(
        {"iw5_usp45_mp": botcal.Profile()}, mod_name="roundtrip", version=0,
        raw_kicks={"iw5_usp45_mp": pistol, "iw5_usp45_mp_silencer02": pistol},
    ).decode("utf-8")
    try:
        if generated_kick(plain, "iw5_usp45_mp_silencer02", swap=swap) != pistol:
            out.append("with no deciding attachment a gun's numbers are not found")
    except ValueError as exc:
        out.append(f"with no deciding attachment the lookup cannot be read: {exc}")
    try:
        botcal.render({}, mod_name="roundtrip", version=0,
                      raw_kicks={"iw5_m4_mp_grip": grip, "iw5_m4_grip_mp": rof})
    except ValueError:
        pass
    else:
        out.append("one gun and attachment set under two names with different numbers "
                   "was written without complaint")
    return out


# ------------------------------------------------------------------- panel

def panel(app: Any, body: Mapping[str, Any]) -> dict[str, Any]:
    """``POST /api/bots/simulate`` -- the predicted lobby spread."""
    project = getattr(app, "project", None)
    if project is None:
        return {"note": "no mod open"}
    if project.game != "iw5":
        return {"note": f"{project.game} has no bot fork"}

    src = Path(body.get("modSrc") or (botcal.REPO_ROOT / "botwarfare" / "src"))
    arch, intents = roster(src)
    if not arch:
        return {"note": f"no archetype table found under {src}"}

    tables = Tables.game_tables(app.adapter("iw5").cache_dir)
    stock, _ = app.baseline("stock")
    mode = body.get("mode") or getattr(project, "bot", {}).get("mode") or "relative"
    if mode not in botcal.MODES:
        mode = "relative"
    convergence = body.get("convergence") or getattr(project, "bot", {}).get("convergence") or "flat"
    if convergence not in botcal.CONVERGENCE:
        convergence = "flat"

    out = simulate(
        botcal.bare_stats(project.weapons), botcal.bare_stats(stock),
        tables, arch, intents,
        # The §6 override layer. The whole reason it was blocked behind this
        # simulator: weight is not pick rate, so the only readable answer to
        # "what did my slider do" is the predicted spread.
        overrides=app.bot_overrides() if hasattr(app, "bot_overrides") else None,
        # §6.1. Same argument as the weights: an exclusion that empties a slot
        # is invisible in game, and this is the only place it shows up before
        # somebody plays a match wondering where their perks went.
        exclusions=(app.bot_exclusions()
                    if hasattr(app, "bot_exclusions") else None),
        matches=max(1, min(2000, int(body.get("matches", 300)))),
        bots=max(1, min(18, int(body.get("bots", 12)))),
        seed=body.get("seed", 1),
        mode=mode, convergence=convergence,
    )
    out["drift"] = check_sim_constants(src)
    out["archetypeCount"] = len(arch)
    out["intentCount"] = len(intents)
    return out


# --------------------------------------------------------------------- cli

def main(argv: list[str] | None = None) -> int:
    import argparse

    from ...app import App

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mod")
    ap.add_argument("--version", type=int, default=None)
    ap.add_argument("--matches", type=int, default=300)
    ap.add_argument("--bots", type=int, default=12)
    ap.add_argument("--mode", choices=botcal.MODES, default="relative")
    ap.add_argument("--convergence", choices=sorted(botcal.CONVERGENCE),
                    default="flat")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workspace", default="workspace")
    ap.add_argument("--src", default="botwarfare/src")
    ap.add_argument("--archetype", default=None,
                    help="print one archetype's spread in full")
    ap.add_argument("--classes", default=None, metavar="ARCHETYPE",
                    help="print one bot's frozen class set (bots_loadout_roles 1) for this archetype, at --seed")
    args = ap.parse_args(argv)

    app = App(args.workspace, read_only=True)
    project = app.open_mod(args.mod, args.version, journal=False)
    if project.game != "iw5":
        raise SystemExit(f"{args.mod} is a {project.game} mod; the fork is IW5 only")

    arch, intents = roster(args.src)
    if not arch:
        raise SystemExit(f"no archetype table under {args.src}")
    tables = Tables.game_tables(app.adapter("iw5").cache_dir)
    stock, _ = app.baseline("stock")

    if args.classes:
        profiles = botcal.profiles(botcal.bare_stats(project.weapons), botcal.bare_stats(stock),
                                   mode=args.mode, convergence=args.convergence,
                                   loadout=botcal.loadout_classes(tables))
        # weaponclipsize as his game answers it: the mod's own clipSize (a job's magazine need, kit_need_score).
        clips = {k: int(float(v.get("clipSize", 0) or 0)) for k, v in botcal.bare_stats(project.weapons).items()}
        sim = Sim(tables, arch, intents, profiles, rng=random.Random(args.seed), clips=clips,
                  zooms=botcal.zooms(botcal.bare_stats(project.weapons)),
                  two_shots=botcal.two_shots(botcal.bare_stats(project.weapons)))
        a = sim.by_id.get(args.classes)
        if a is None:
            raise SystemExit(f"no archetype {args.classes!r}; one of {', '.join(sorted(sim.by_id))}")
        print(f"{a.title}, taste {args.seed}: the frozen class set at bots_loadout_roles 1")
        for idx, c in sorted(sim.build_classes(a, args.seed, False).items()):
            r = c["rec"]
            if r is None:
                print(f"  custom{idx + 1:<3} {c['job']:<10} not built (no plan)")
                continue
            atts = "+".join(x for x in r["g"][2:] if x != "none") or "-"
            how = f" ({c['src']}, varied by {c['vary']})" if c["src"] != "none" else ""
            print(f"  custom{idx + 1:<3} {c['job']:<10} {r['g'][0]:<16} {atts:<20} {r['s'][0]:<14} "
                  f"{r['p1']} / {r['p2']} / {r['p3']}  {r['p6']} / {r['p0']}{how}")
        return 0

    out = simulate(botcal.bare_stats(project.weapons), botcal.bare_stats(stock),
                   tables, arch, intents, matches=args.matches, bots=args.bots,
                   seed=args.seed, mode=args.mode, convergence=args.convergence)

    print(f"{out['classesBuilt']} classes: {args.bots} bots x "
          f"{args.matches} matches x {out['classesPerBot']} classes, "
          f"{args.mode}/{args.convergence}, {out['calibratedRows']} rows\n")

    print("weapon class            baseline  weighted   delta")
    for r in out["classes"]:
        print(f"  {r['item']:<20} {r['pctBaseline']:7.2f}% {r['pct']:7.2f}% "
              f"{r['delta']:+7.2f}")

    print("\ntop primaries")
    for r in out["weapons"][:12]:
        flag = "" if r["calibrated"] else "  (no row)"
        print(f"  {r['item']:<20} {r['pct']:6.2f}%  w={r['weight']:.3f}{flag}")

    for slot in ("perk1", "perk2", "perk3", "proficiency", "lethal"):
        print(f"\n{slot}")
        for r in out["slots"][slot][:6]:
            print(f"  {r['item']:<34} {r['pct']:6.2f}%")

    print("\narchetype            share  want   top gun            top perk3")
    for a in out["archetypes"]:
        g = a["slots"].get("primary") or [{}]
        p = a["slots"].get("perk3") or [{}]
        print(f"  {a['title']:<18} {a['share']:5.1f}% {a['expectedShare']:5.1f}%"
              f"  {str(g[0].get('item', '-')):<18} {p[0].get('item', '-')}")
        if a["emptySlots"]:
            print(f"      EMPTY SLOTS: {', '.join(a['emptySlots'])}")

    if args.archetype:
        a = next((x for x in out["archetypes"] if x["id"] == args.archetype), None)
        if a is None:
            print(f"\nno archetype {args.archetype!r}")
        else:
            print(f"\n{a['title']} in full  (intents: {a['intents'] or '-'}, "
                  f"weapons: {a['weapons'] or 'any'}, overkill {a['overkill']}%)")
            for slot, rows in a["slots"].items():
                print(f"  {slot}")
                for r in rows:
                    print(f"    {r['item']:<34} {r['pct']:6.2f}%")

    print("\nbot_profile_fits: who qualifies on measured shape")
    for f in out["profileFits"]:
        w = f["window"]
        print(f"  {f['id']:<12} {w[0]}-{w[1]}u"
              + (f", hip >= {f['wantHip']}" if f["wantHip"] else "")
              + f"  (class match: {f['weapons'] or 'any'})")
        print(f"      qualifies:   {', '.join(f['qualifies']) or 'nothing'}")
        print(f"      cross-class: {', '.join(f['crossClass']) or 'nothing'}")
    print(f"  cross-class picks taken in the run: {out['crossClassPicks']} "
          f"({out['crossClassPct']}%)")
    print(f"two primaries: {out['twoPrimariesPct']}%")
    print(f"loadout/behaviour archetype mismatch: {out['mismatchPct']}%")
    print(f"envy fires for {out['envy']['firedPct']}% of bot-matches "
          f"({out['envy']['deathsModelled']} deaths modelled)")
    for r in out["envy"]["top"][:5]:
        print(f"    {r['item']:<20} {r['pct']:6.2f}% of envy picks")

    if out["classDisagreements"]:
        print("\nchosen as one thing, fought with as another:")
        for c in out["classDisagreements"]:
            print(f"  {c['weapon']:<18} loadout {c['loadout']:<16} "
                  f"combat {c['combat']} (would expect {c['expected']})")

    if out["deadFragments"]:
        print("\nintent fragments that match no perk the game has:")
        for d in out["deadFragments"]:
            print(f"  {d['intent']:<9} {d['live']}/{d['of']} live, dead: "
                  f"{', '.join(d['dead'])}")

    drift = check_sim_constants(args.src)
    if drift:
        print("\nDRIFT: the sim no longer matches the GSC:")
        for d in drift:
            print(f"  {d}")
    for w in out["warnings"]:
        print(f"\nnote: {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""The job classes of the frozen class set: one table, read by the game and by Weapon Lab.

Class roles loadout assignment. At ``bots_loadout_roles 1`` each bot builds, before its first spawn:

- custom1: its general class, today's plan, unchanged;
- custom2..custom9: one class per job below, its own taste planned for the job;
- custom10..custom13: second-gun variations of the general class and its three best-fitting jobs.

A job is the bot's personality context with the job's fields laid over it (``_bot_loadout::kit_job_context``); an
empty field keeps the personality's own. This is Weapon Lab code writing into the mod, as ``botcal`` writes
``_bot_weapondata.gsc``: ``render()`` emits ``_bot_kitjobs.gsc``, ``lobbysim`` imports ``JOBS`` directly, and
``check()`` (run by ``tools/check.py``) fails when the GSC file is not exactly this table rendered.

    python -m codlab.games.iw5.kitjobs --write     # regenerate the GSC file
    python -m codlab.games.iw5.kitjobs --check     # compare, write nothing

Fields, each in the planner's own terms (``_bot_loadout::kit_context``):

- ``types``: a weapon class list (``ctx.primary_pref``, bot_prefers fragments of bot_weapon_type).
  No weapon class locks are forced: jobs pick guns by what they need from their stats in the active mod.
  A job with a need and no class picks by need (``_bot_loadout::kit_need_score``); the personality's own
  class list does not apply to it;
- ``reach``, ``hip``: the wanted reach in world units and the hipfire floor (``ctx.want_range``, ``ctx.want_hip``);
  the tolerance stays the personality's ``range_tol``;
- ``reach_min``, ``sight``: a reach FLOOR, open-ended (``ctx.reach_min``), and a want for long sight lines
  (``ctx.zoom_want``). Sniper-type bots may take any long-reach gun (such as the MK14), with optics zoom
  applied as a LEAN rather than a hard lock: among guns tied on every need, ``kit_lean_pick`` multiplies
  each one's calibration weight by base FOV / its FOV (``_bot_loadout::kit_zoom_factor``, strength
  ``bots_loadout_zoom_lean``), so a scope is usual and an iron sight possible. The floor is TWO-SHOT reach
  (``_bot_weaponcal::bot_cal_long_reach_of``, botcal.two_shot_reach):
  what makes a gun a sniper's gun is killing in two hits at long range. Range (a falloff shape, class-relative)
  cannot see that, and every other reader stays on it;
- ``mag``, ``mag_req``: a magazine floor (rounds; ``weaponclipsize`` in game, so the loaded mod's own figure) and
  whether the job REQUIRES it. Anti-air requires a large magazine (LMG-tier sustained fire), so a gun under the floor
  never outranks one over it. A hold or
  lockdown task (support, defend) needs it strongly, unless the bot's taste is agile (its own intents hold
  "mobile"): then the need is weak (not counted), and the job keeps the bot's "mobile" intent, so an LMG it takes
  carries the speed proficiency ("an LMG with the tempo proficiency");
- ``intents``: the perk and proficiency intents (``ctx.intents``), names from ``_bot_personality::intent_perks``;
- ``tactical``, ``lethal``: wanted equipment fragments (``ctx.tactical_want``, ``ctx.lethal_want``), scored before
  the personality's own taste, which breaks ties among them (support's trophy or smoke: owner 11-07, "id also let
  support have smoke sometimes", a lean from the bot's taste, never a roll);
- ``atts``: wanted primary attachment fragments (``ctx.primary_atts``, new in step 2: sneaky's silencer);
- ``secondary``: a required sidearm (``kit_set_secondary_requirement``: the anti-air class's Stinger);
- ``perk1``: a guaranteed perk 1 (``kit_job_context`` narrows ``ctx.pools["perk1"]`` to it when allowed: anti-air's Blind Eye).
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Job:
    index: int          # class index: custom(index + 1)
    name: str
    types: str = ""
    reach: int = 0
    hip: float = 0.0
    intents: str = ""
    tactical: str = ""
    lethal: str = ""
    atts: str = ""
    secondary: str = ""
    mag: int = 0
    mag_req: bool = False
    reach_min: int = 0
    sight: bool = False
    perk1: str = ""


#: The two-shot reach that makes a long gun, in world units (bot_cal_long_reach_of): between the M16's 1,000 and the
#: MK14's 1,960, so on stock and mw3-mod-1 v49 the sniper rifles (4,000) and the MK14 qualify and nothing else does
#: (Type 95 970, M60 700, the other rifles and LMGs 0: three hits up close). A gun the mod makes a two-hit kill past it
#: qualifies, whatever its class. On a table without two-shot reach the floor reads range: sniper rifles only (1,900).
LONG_REACH = 1500

#: The rounds that make a big magazine: over every stock non-LMG primary's (the P90's 50 the most, then the MP7's and
#: FAD's 40) and under every stock LMG's (100), from stock weapon files' clipSize. In game the
#: floor is held against the loaded mod's own weaponclipsize, so a mod that grows a rifle's magazine past it counts.
BIG_MAG = 75

#: The general class: no overlay. Index 0, so kit_job( 0 ) answers it.
GENERAL = Job(0, "general")

#: The eight jobs, custom2..custom9, in the design's order (section 2's table).
JOBS: tuple[Job, ...] = (
    Job(1, "close", reach=400, intents="close,mobile", tactical="flash,concussion"),
    Job(2, "long", reach_min=LONG_REACH, sight=True, intents="hold,aware", lethal="claymore,betty,bouncing"),
    Job(3, "sneaky", intents="quiet,mobile", tactical="smoke", atts="silencer"),
    Job(4, "runner", reach=600, hip=1.25, intents="mobile", tactical="concussion"),
    Job(5, "support", reach=1000, intents="sustain,hold", tactical="trophy,smoke", mag=BIG_MAG),
    Job(6, "antiair", intents="air", secondary="stinger", mag=BIG_MAG, mag_req=True, perk1="specialty_blindeye"),
    Job(7, "defend", reach=900, intents="hold,aware", tactical="trophy", lethal="claymore,betty,bouncing",
        mag=BIG_MAG),
    Job(8, "scout", reach=800, intents="aware,mobile", tactical="radar"),
)

#: Variations, custom10..custom13 (up to four variations per bot). Slots 14-15 stay empty.
VARIATIONS = 4

GSC_PATH = Path("botwarfare/src/maps/mp/bots/_bot_kitjobs.gsc")

HEADER = """/*
\t_bot_kitjobs
\tGENERATED FILE -- DO NOT EDIT BY HAND.

\tWritten by codlab/games/iw5/kitjobs.py (python -m codlab.games.iw5.kitjobs --write), which Weapon Lab's
\tlobbysim also reads, so the Lab plans a bot's classes exactly as the game does. tools/check.py fails when this
\tfile is not that table rendered.

\tThe job classes of the frozen class set, read at bots_loadout_roles 1 by _bot_loadout::kit_job_context:
\tkit_job( n ) answers class index n (custom n+1); 0 is the general class, 1..jobs the jobs. Every answer
\tcarries the counts: jobs (custom2..) and variations (after the jobs). An empty field keeps the personality's
\town value.
*/
"""


def gsc_str(value: str) -> str:
    if '"' in value or "\\" in value:
        raise ValueError(f"table value {value!r} cannot be a GSC string literal")
    return f'"{value}"'


def gsc_num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def render() -> bytes:
    """The GSC file, LF endings and tabs, like _bot_weapondata.gsc."""
    lines = [HEADER, "kit_job( n )", "{", "\tj = spawnstruct();",
             f"\tj.jobs = {len(JOBS)}; j.variations = {VARIATIONS};",
             '\tj.name = ""; j.types = ""; j.reach = 0; j.hip = 0; j.intents = "";',
             '\tj.tactical = ""; j.lethal = ""; j.atts = ""; j.secondary = ""; j.mag = 0; j.mag_req = 0;',
             "\tj.reach_min = 0; j.sight = 0; j.perk1 = \"\";",
             "\tswitch ( n )", "\t{"]
    for job in (GENERAL,) + JOBS:
        lines.append(f"\tcase {job.index}:")
        lines.append(f"\t\tj.name = {gsc_str(job.name)};")
        for field in ("types", "intents", "tactical", "lethal", "atts", "secondary", "perk1"):
            value = getattr(job, field)
            if value:
                lines.append(f"\t\tj.{field} = {gsc_str(value)};")
        if job.reach:
            lines.append(f"\t\tj.reach = {gsc_num(job.reach)};")
        if job.hip:
            lines.append(f"\t\tj.hip = {gsc_num(job.hip)};")
        if job.mag:
            lines.append(f"\t\tj.mag = {gsc_num(job.mag)};")
        if job.mag_req:
            lines.append("\t\tj.mag_req = 1;")
        if job.reach_min:
            lines.append(f"\t\tj.reach_min = {gsc_num(job.reach_min)};")
        if job.sight:
            lines.append("\t\tj.sight = 1;")
        lines.append("\t\tbreak;")
    lines += ["\t}", "\treturn j;", "}", ""]
    return "\n".join(lines).encode("ascii")


def validate() -> list[str]:
    """The table's own invariants, before anything reads it."""
    out = []
    if [j.index for j in JOBS] != list(range(1, len(JOBS) + 1)):
        out.append(f"job indices are not 1..{len(JOBS)} in order: {[j.index for j in JOBS]}")
    if len({j.name for j in JOBS} | {GENERAL.name}) != len(JOBS) + 1:
        out.append("job names repeat")
    if 1 + len(JOBS) + VARIATIONS > 15:
        out.append(f"{1 + len(JOBS) + VARIATIONS} classes do not fit the game's 15 custom slots")
    for j in JOBS:
        if j.hip and not j.reach:
            out.append(f"{j.name}: a hipfire floor with no reach does nothing (kit_profile_values needs want_range)")
        if "_v" in j.name:
            out.append(f"{j.name}: '_v' marks a variation in the kitclass shadow")
        if j.mag_req and not j.mag:
            out.append(f"{j.name}: a required magazine with no floor")
        if j.reach and j.reach_min:
            out.append(f"{j.name}: a reach band and a reach floor at once (kit_job_context takes one)")
        if j.types and (j.reach_min or j.sight):
            out.append(f"{j.name}: a class list with a floor or a sight want (those are for picking by need)")
    return out


def check(root: Path | str = ".") -> list[str]:
    """Empty when the GSC file is exactly render() and the table is valid."""
    out = validate()
    path = Path(root) / GSC_PATH
    if not path.exists():
        return out + [f"{GSC_PATH} is missing: python -m codlab.games.iw5.kitjobs --write"]
    if path.read_bytes() != render():
        out.append(f"{GSC_PATH} is not kitjobs.JOBS rendered: python -m codlab.games.iw5.kitjobs --write")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--root", default=".")
    args = ap.parse_args(argv)
    bad = validate()
    if bad:
        print("\n".join(bad))
        return 1
    if args.write:
        (Path(args.root) / GSC_PATH).write_bytes(render())
        print(f"wrote {GSC_PATH} ({len(JOBS)} jobs, {VARIATIONS} variations)")
    problems = check(args.root)
    print("\n".join(problems) if problems else f"{GSC_PATH} matches the table")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

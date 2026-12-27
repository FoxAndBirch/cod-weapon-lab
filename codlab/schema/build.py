"""Turn OpenAssetTools' weapon field tables into the schema the editor renders.

The CSVs under ``source/`` are derived from OAT's ``weapon_fields[]`` parser
tables, which are the same tables the games' own asset compiler used -- so the
field names, types and enum values are authoritative rather than guessed.

What they cannot tell us is what a field *means*, what a sane range for it is,
or whether bigger is better. That judgement lives in ``CURATED`` below, and only
needs to cover the stats a person actually tunes; everything else is carried
through with sensible defaults so nothing is silently dropped.

Run: ``python -m codlab.schema.build``
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
SOURCE = HERE / "source"

# Editor section order. Sections not listed fall to the bottom alphabetically.
GROUP_ORDER = [
    "damage & range",
    "fire rate & burst",
    "recoil",
    "spread/accuracy",
    "ADS/optics",
    "handling/timings",
    "ammo & reload",
    "viewmodel movement",
    "sway/idle",
    "aim assist / lock-on",
    "projectile/explosive",
    "misc/flags",
    "identity/display",
    "HUD/icons",
    "model/anim",
    "model/anim-handIK",
    "sound/fx",
    "turret/vehicle",
    "AI-only",
    "attachment-related",
]

# Sections whose contents are asset references or presentation, never stats.
# Marked non-gameplay wholesale so the editor is not a wall of file paths.
COSMETIC_GROUPS = {
    "model/anim", "model/anim-handIK", "sound/fx", "HUD/icons", "AI-only",
    # Where the weapon model sits on screen while you walk, sprint, go prone.
    # Hundreds of offsets and bob amounts that never touch ballistics.
    "viewmodel movement",
}

# Where the weapon model sits and bobs in each stance. The source table files
# most of these under "handling/timings", but they are viewmodel dressing, not
# handling -- they were the first sixteen fields the variants table picked up,
# which is exactly the wrong thing to lead a stat comparison with.
_VIEWMODEL_POSE = re.compile(
    r"^(sprint|lowReady|dtp|stand|ducked|prone|adsDown|adsUp|hold|throw|slide|mantle|"
    r"parachute|riotshield|dive)"
    r"(Ofs|Rot|Bob|Scale|MoveF|MoveR|MoveU|MinSpeed|Move)[FRUPYRHV]?$"
)


def _is_viewmodel_pose(name: str) -> bool:
    return bool(_VIEWMODEL_POSE.match(name))


# label, help, min, max, step, lowerIsBetter, preferOp
# Shown as the columns of the variants table, in this order. Everything else is
# still editable; this is just what a comparison table leads with.
SUMMARY_FIELDS = [
    "damage", "minDamage", "maxDamageRange", "minDamageRange", "fireTime",
    "clipSize", "shotCount", "hipSpreadStandMin", "hipSpreadMax",
    "hipSpreadFireAdd", "hipViewKickPitchMax", "hipViewKickYawMax",
    "hipViewKickCenterSpeed", "adsTransInTime", "reloadTime", "moveSpeedScale",
]

CURATED: dict[str, dict[str, Any]] = {
    # -- damage ---------------------------------------------------------
    "damage": dict(label="Damage", help="Damage per bullet inside max damage range.",
                   min=0, max=200, step=1),
    "minDamage": dict(label="Min damage", help="Damage per bullet at or beyond min damage range.",
                      min=0, max=200, step=1),
    "maxDamageRange": dict(label="Max damage range", units="units",
                           help="Up to this distance the bullet does full damage. 39.37 units = 1 m.",
                           min=0, max=6000, step=25, prefer_op="mul"),
    "minDamageRange": dict(label="Min damage range", units="units",
                           help="Past this distance damage stops dropping. On a shotgun it means "
                                "something harsher: the engine traces pellets only this far, so "
                                "beyond it they do no damage at all.",
                           min=0, max=8000, step=25, prefer_op="mul"),
    "playerDamage": dict(label="Damage vs players", min=0, max=500, step=5),
    "minPlayerDamage": dict(label="Min damage vs players", min=0, max=500, step=5),
    "meleeDamage": dict(label="Melee damage", min=0, max=200, step=5),
    "locHead": dict(label="Head multiplier", help="Damage multiplier for a headshot.",
                    min=0, max=5, step=0.05, prefer_op="mul"),
    "locHelmet": dict(label="Helmet multiplier", min=0, max=5, step=0.05, prefer_op="mul"),
    "locNeck": dict(label="Neck multiplier", min=0, max=5, step=0.05, prefer_op="mul"),
    "locTorsoUpper": dict(label="Upper torso multiplier", min=0, max=5, step=0.05, prefer_op="mul"),
    "locTorsoLower": dict(label="Lower torso multiplier", min=0, max=5, step=0.05, prefer_op="mul"),
    "locGun": dict(label="Gun-hit multiplier", min=0, max=5, step=0.05),
    "penetrateType": dict(label="Penetration", help="How much material the bullet punches through."),
    "rifleBullet": dict(label="Rifle bullet", help="Uses the rifle penetration table."),
    "armorPiercing": dict(label="Armor piercing"),
    "fullMetalJacket": dict(label="Full metal jacket"),
    "hollowPoint": dict(label="Hollow point"),

    # -- fire rate ------------------------------------------------------
    "fireTime": dict(label="Fire time", units="s",
                     help="Seconds between shots. Rounds per minute = 60 / fireTime.",
                     min=0.02, max=1.5, step=0.001, lower_is_better=True, prefer_op="mul"),
    "fireDelay": dict(label="Fire delay", units="s", min=0, max=1, step=0.01, lower_is_better=True),
    "lastFireTime": dict(label="Last-shot fire time", units="s", min=0, max=2, step=0.01),
    "fireType": dict(label="Fire mode"),
    "burstCount": dict(label="Burst count", min=0, max=10, step=1),
    "burstFireCooldown": dict(label="Burst cooldown", units="s", min=0, max=2, step=0.01,
                              lower_is_better=True),
    "rechamberTime": dict(label="Rechamber time", units="s", min=0, max=3, step=0.01,
                          lower_is_better=True),
    "rechamberBoltTime": dict(label="Rechamber bolt time", units="s", min=0, max=3, step=0.01,
                              lower_is_better=True),
    "boltAction": dict(label="Bolt action"),
    "rapidFire": dict(label="Rapid fire"),
    "continuousFire": dict(label="Continuous fire"),

    # -- recoil: view kick (moves your aim) ------------------------------
    # Every shot draws one pitch and one yaw value uniformly between Min and
    # Max. The pair is a *range*, not a floor and a ceiling on the total: the
    # engine lerps Min->Max whichever way round they are written, and the
    # shipped files frequently invert them (yaw 30 / -60) precisely to make the
    # gun wander both ways.
    "hipViewKickPitchMin": dict(label="Hip view kick pitch min", units="deg-ish",
                                help="Weakest vertical kick a hipfire shot can roll. "
                                     "View kick rotates your view, so it moves where the "
                                     "bullets go. Negative pulls the view down.",
                                min=-200, max=200, step=1),
    "hipViewKickPitchMax": dict(label="Hip view kick pitch max", units="deg-ish",
                                help="Strongest vertical kick a hipfire shot can roll. "
                                     "This is the number that sets how hard the gun climbs.",
                                min=-200, max=200, step=1),
    "hipViewKickYawMin": dict(label="Hip view kick yaw min", units="deg-ish",
                              help="One end of the sideways kick rolled per hipfire shot. "
                                   "Min and Max with opposite signs make the gun wander "
                                   "left and right; the same sign makes it pull one way.",
                              min=-200, max=200, step=1),
    "hipViewKickYawMax": dict(label="Hip view kick yaw max", units="deg-ish",
                              help="The other end of the sideways kick rolled per hipfire shot.",
                              min=-200, max=200, step=1),
    "hipViewKickCenterSpeed": dict(label="Hip recentre speed", units="/s",
                                   help="How hard the view is pulled back to your original aim "
                                        "point between shots. Higher recovers faster. Return "
                                        "travel is damped to 6%, which is why the view snaps up "
                                        "and drifts back down.",
                                   min=0, max=6000, step=25),
    "adsViewKickPitchMin": dict(label="ADS view kick pitch min", units="deg-ish",
                                help="Weakest vertical kick a shot can roll while aiming down "
                                     "sights. The ADS set replaces the hip set entirely when "
                                     "you are scoped in.",
                                min=-200, max=200, step=1),
    "adsViewKickPitchMax": dict(label="ADS view kick pitch max", units="deg-ish",
                                help="Strongest vertical kick while aiming. Usually well below "
                                     "the hipfire value, and that gap is what makes aiming steady.",
                                min=-200, max=200, step=1),
    "adsViewKickYawMin": dict(label="ADS view kick yaw min", units="deg-ish",
                              help="One end of the sideways kick rolled per shot while aiming.",
                              min=-200, max=200, step=1),
    "adsViewKickYawMax": dict(label="ADS view kick yaw max", units="deg-ish",
                              help="The other end of the sideways kick rolled while aiming.",
                              min=-200, max=200, step=1),
    "adsViewKickCenterSpeed": dict(label="ADS recentre speed", units="/s",
                                   help="How hard the view is pulled back to your aim point "
                                        "between shots while scoped in.",
                                   min=0, max=6000, step=25),

    # -- recoil: gun kick (visual weapon movement) -----------------------
    # Drives the weapon model's 5 ms spring-damper (BG_CalculateWeaponMovement_Recoil).
    # From the hip this is purely visual; in MW3 while aiming down sights, the
    # engine also rotates the bullet trace by the gun's own kick angles.
    # Pitch sign is inverted relative to ViewKick: negative kicks the muzzle UP,
    # positive dips the sights DOWN against the camera climb.
    "gunMaxPitch": dict(label="Gun kick max pitch", units="deg", min=0, max=45, step=0.5,
                        help="Hard vertical clamp (in degrees) on how far gun kick can pitch "
                             "the weapon model up or down."),
    "gunMaxYaw": dict(label="Gun kick max yaw", units="deg", min=0, max=45, step=0.5,
                      help="Hard horizontal clamp (in degrees) on how far gun kick can swing "
                           "the weapon model left or right."),
    "hipGunKickPitchMin": dict(label="Hip gun kick pitch min", units="deg", min=-90, max=90, step=1,
                               help="One end of the vertical model kick from the hip (negative "
                                    "kicks the muzzle up, positive dips it down). Cosmetic from "
                                    "the hip: shakes the weapon model without moving hipfire shots."),
    "hipGunKickPitchMax": dict(label="Hip gun kick pitch max", units="deg", min=-90, max=90, step=1,
                               help="Other end of the vertical model kick from the hip (negative "
                                    "kicks up, positive dips down). Cosmetic from the hip."),
    "hipGunKickYawMin": dict(label="Hip gun kick yaw min", units="deg", min=-90, max=90, step=1,
                             help="One end of the sideways model kick from the hip (negative "
                                  "kicks right, positive kicks left). Cosmetic from the hip."),
    "hipGunKickYawMax": dict(label="Hip gun kick yaw max", units="deg", min=-90, max=90, step=1,
                             help="Other end of the sideways model kick from the hip. Cosmetic."),
    "hipGunKickAccel": dict(label="Hip gun kick accel", min=0, max=5000, step=25,
                            help="Return spring strength pulling the weapon model back to centre "
                                 "from the hip. Higher snaps back faster."),
    "hipGunKickSpeedMax": dict(label="Hip gun kick speed max", min=0, max=8000, step=50,
                               help="Ceiling on how fast the weapon model can rotate (deg/s) "
                                    "while firing from the hip."),
    "hipGunKickSpeedDecay": dict(label="Hip gun kick speed decay", min=0, max=200, step=1,
                                 help="Viscous damping bleeding off gun-kick speed from the hip. "
                                      "Higher feels stiffer and less bouncy."),
    "hipGunKickStaticDecay": dict(label="Hip gun kick static decay", min=0, max=200, step=1,
                                  help="Constant friction slowing the weapon model back to rest "
                                       "from the hip."),
    # Filed under GunKick names, but BG_WeaponFireRecoil scales the view kick
    # and the gun kick with the one value -- so despite the name this is the
    # only field outside ViewKick* that moves where a bullet goes from the hip.
    "hipGunKickReducedKickBullets": dict(label="Hip reduced-kick bullets", min=0, max=30, step=1,
                                         help="The first N rounds of a magazine kick at the "
                                              "reduced percentage below. Despite the GunKick "
                                              "name it scales view kick as well, so it does "
                                              "move your aim. Hipfire only."),
    "hipGunKickReducedKickPercent": dict(label="Hip reduced-kick percent", units="%", min=0, max=100, step=5,
                                         help="What those first rounds kick at, as a percentage "
                                              "of normal. 50 means the opening shots are half "
                                              "as violent, view kick and gun kick alike."),
    "adsGunKickPitchMin": dict(label="ADS gun kick pitch min", units="deg", min=-90, max=90, step=1,
                               help="One end of the vertical sight/model kick while aiming "
                                    "(negative kicks the muzzle up, positive dips it down against "
                                    "camera climb). In MW3, aimed shots also follow leftover gun kick."),
    "adsGunKickPitchMax": dict(label="ADS gun kick pitch max", units="deg", min=-90, max=90, step=1,
                               help="Other end of the vertical sight/model kick while aiming "
                                    "(negative kicks up, positive dips down)."),
    "adsGunKickYawMin": dict(label="ADS gun kick yaw min", units="deg", min=-90, max=90, step=1,
                             help="One end of the sideways sight/model kick while aiming "
                                  "(negative kicks right, positive kicks left)."),
    "adsGunKickYawMax": dict(label="ADS gun kick yaw max", units="deg", min=-90, max=90, step=1,
                             help="Other end of the sideways sight/model kick while aiming."),
    "adsGunKickAccel": dict(label="ADS gun kick accel", min=0, max=5000, step=25,
                            help="Return spring strength pulling the sights back to centre while "
                                 "aiming. Higher snaps back faster."),
    "adsGunKickSpeedMax": dict(label="ADS gun kick speed max", min=0, max=8000, step=50,
                               help="Ceiling on sight/model rotation speed (deg/s) while aiming."),
    "adsGunKickSpeedDecay": dict(label="ADS gun kick speed decay", min=0, max=200, step=1,
                                 help="Viscous damping bleeding off sight kick speed while aiming. "
                                      "Higher feels stiffer and less bouncy."),
    "adsGunKickStaticDecay": dict(label="ADS gun kick static decay", min=0, max=200, step=1,
                                  help="Constant friction slowing the sights back to rest while aiming."),
    "adsGunKickReducedKickBullets": dict(label="ADS reduced-kick bullets", min=0, max=30, step=1,
                                         help="First N rounds of a magazine at reduced kick "
                                              "while aiming. Despite the GunKick name it scales "
                                              "view kick as well, so it does move your aim. The "
                                              "engine uses this pair only when fully aimed."),
    "adsGunKickReducedKickPercent": dict(label="ADS reduced-kick percent", units="%", min=0, max=100, step=5,
                                         help="What those opening rounds kick at while aiming, "
                                              "as a percentage of normal. Applies to view kick and gun "
                                              "kick alike."),
    "adsFireAnim": dict(label="ADS fire animation", group="recoil",
                        help="Viewmodel animation played on each aimed shot. Drives built-in "
                             "ADS visual kick; reinstate this gun's stock animation, swap with "
                             "another gun's, or use idle/empty to flatten it."),

    # -- spread ----------------------------------------------------------
    "hipSpreadStandMin": dict(label="Hip spread standing (min)", units="deg",
                              help="Resting hipfire cone half-angle while standing still.",
                              min=0, max=20, step=0.05, lower_is_better=True),
    "hipSpreadMax": dict(label="Hip spread standing (max)", units="deg",
                         help="The cone can never bloom past this.",
                         min=0, max=30, step=0.05, lower_is_better=True),
    "hipSpreadStandMax": dict(label="Hip spread standing (max)", units="deg",
                              min=0, max=30, step=0.05, lower_is_better=True),
    "hipSpreadDuckedMin": dict(label="Hip spread crouched (min)", units="deg", min=0, max=20, step=0.05,
                               lower_is_better=True),
    "hipSpreadDuckedMax": dict(label="Hip spread crouched (max)", units="deg", min=0, max=30, step=0.05,
                               lower_is_better=True),
    "hipSpreadProneMin": dict(label="Hip spread prone (min)", units="deg", min=0, max=20, step=0.05,
                              lower_is_better=True),
    "hipSpreadProneMax": dict(label="Hip spread prone (max)", units="deg", min=0, max=30, step=0.05,
                              lower_is_better=True),
    # NOT degrees -- see codlab/ballistics/spread.py, which has this from
    # disassembly. It acts on aimSpreadScale, a normalised 0-1 blend between
    # the stance minimum and maximum. The min/max fields above ARE degrees.
    "hipSpreadFireAdd": dict(label="Spread added per shot", units="scale",
                             help="Every shot blooms the cone by this much of "
                                  "the way from the stance minimum to the "
                                  "maximum. A 0-1 scale, NOT degrees.",
                             min=0, max=10, step=0.01, lower_is_better=True),
    # Also NOT degrees per second. At 2.5 the cone crosses the WHOLE
    # stance range in 1/2.5 = 0.4s, not "2.5 degrees a second" -- treating it
    # as degrees/s would overestimate settle time by 4x.
    "hipSpreadDecayRate": dict(label="Spread decay rate", units="scale/s",
                               help="How fast the cone shrinks back once you "
                                    "stop firing, as a share of the stance "
                                    "range per second. At 2.5 a full traverse "
                                    "takes 0.4s. NOT degrees per second.",
                               min=0, max=40, step=0.1),
    "hipSpreadDuckedDecay": dict(label="Crouched decay scale", min=0, max=5, step=0.05),
    "hipSpreadProneDecay": dict(label="Prone decay scale", min=0, max=5, step=0.05),
    "hipSpreadMoveAdd": dict(label="Spread added by moving", units="deg", min=0, max=20, step=0.1,
                             lower_is_better=True),
    "hipSpreadTurnAdd": dict(label="Spread added by turning", units="deg", min=0, max=20, step=0.1,
                             lower_is_better=True),
    "adsSpread": dict(label="ADS spread", units="deg",
                      help="Cone while aiming. Zero for most weapons; shotguns and a few others differ.",
                      min=0, max=10, step=0.01, lower_is_better=True),
    "shotCount": dict(label="Pellets per shot", help="Above 1 makes it a shotgun.",
                      min=1, max=32, step=1),

    # -- handling ---------------------------------------------------------
    "adsTransInTime": dict(label="ADS in time", units="s", help="Time to raise the sights.",
                           min=0, max=2, step=0.01, lower_is_better=True, prefer_op="mul"),
    "adsTransOutTime": dict(label="ADS out time", units="s", min=0, max=2, step=0.01,
                            lower_is_better=True, prefer_op="mul"),
    "reloadTime": dict(label="Reload time", units="s", min=0, max=10, step=0.05,
                       lower_is_better=True, prefer_op="mul"),
    "reloadEmptyTime": dict(label="Reload time (empty)", units="s", min=0, max=10, step=0.05,
                            lower_is_better=True, prefer_op="mul"),
    "reloadQuickTime": dict(label="Quick reload time", units="s", min=0, max=10, step=0.05,
                            lower_is_better=True, prefer_op="mul"),
    "reloadQuickEmptyTime": dict(label="Quick reload (empty)", units="s", min=0, max=10, step=0.05,
                                 lower_is_better=True, prefer_op="mul"),
    "raiseTime": dict(label="Raise time", units="s", min=0, max=5, step=0.05, lower_is_better=True),
    "firstRaiseTime": dict(label="First raise time", units="s", min=0, max=5, step=0.05,
                           lower_is_better=True),
    "dropTime": dict(label="Drop time", units="s", min=0, max=5, step=0.05, lower_is_better=True),
    "sprintOutTime": dict(label="Sprint-out time", units="s",
                          help="Delay between letting go of sprint and being able to fire.",
                          min=0, max=2, step=0.01, lower_is_better=True),
    "moveSpeedScale": dict(label="Move speed scale", help="1.0 is base movement speed.",
                           min=0.3, max=1.5, step=0.01, prefer_op="mul"),
    "adsMoveSpeedScale": dict(label="ADS move speed scale", min=0.1, max=1.5, step=0.01,
                              prefer_op="mul"),
    "sprintDurationScale": dict(label="Sprint duration scale", min=0.1, max=2, step=0.01,
                                prefer_op="mul"),

    # -- ammo -------------------------------------------------------------
    "clipSize": dict(label="Magazine size", min=1, max=200, step=1),
    "maxAmmo": dict(label="Reserve magazines", min=0, max=999, step=1),
    "startAmmo": dict(label="Starting reserve", min=0, max=999, step=1),
    "reloadAmmoAdd": dict(label="Ammo added per reload step", min=0, max=50, step=1),
    "segmentedReload": dict(label="Segmented reload", help="Shell-by-shell, like a pump shotgun."),

    # -- ADS/optics --------------------------------------------------------
    "adsZoomFov1": dict(label="ADS field of view", units="deg", min=5, max=80, step=1),
    "adsIdleAmount": dict(label="ADS idle sway amount", min=0, max=20, step=0.1, lower_is_better=True),
    "adsSwayMaxAngle": dict(label="ADS sway max angle", units="deg", min=0, max=20, step=0.1,
                            lower_is_better=True),

    # -- aim assist ---------------------------------------------------------
    "aimAssistRange": dict(label="Aim assist range", units="units", min=0, max=5000, step=50),
    "aimAssistRangeAds": dict(label="Aim assist range (ADS)", units="units", min=0, max=5000, step=50),
    "enemyCrosshairRange": dict(label="Enemy crosshair range", units="units", min=0, max=5000, step=50),

    # -- World at War overheat / bipod / melee -----------------------------
    "overheatWeapon": dict(label="Uses overheat gauge",
                           help="Weapon overheats instead of reloading magazines (e.g. M2 Flamethrower)."),
    "overheatRate": dict(label="Overheat rate", units="/s", min=0, max=200, step=1, lower_is_better=True),
    "cooldownRate": dict(label="Cooldown rate", units="/s", min=0, max=200, step=1),
    "overheatEndVal": dict(label="Overheat resume threshold", min=0, max=100, step=1, lower_is_better=True),
    "coolWhileFiring": dict(label="Cools while firing"),
    "deployTime": dict(label="Bipod deploy time", units="s", min=0, max=5, step=0.05, lower_is_better=True),
    "breakdownTime": dict(label="Bipod breakdown time", units="s", min=0, max=5, step=0.05, lower_is_better=True),
    "reloadEmptyAddTime": dict(label="Empty reload add time", units="s", min=0, max=5, step=0.05, lower_is_better=True),
    "mountableWeapon": dict(label="Bipod mountable"),
    "bayonet": dict(label="Has bayonet"),
    "damageDuration": dict(label="Burn damage duration", units="ms", min=0, max=5000, step=50),
    "damageInterval": dict(label="Burn damage interval", units="ms", min=0, max=2000, step=50, lower_is_better=True),
}

# Fields that are per-variant assets: they legitimately differ between
# attachment combinations and must never be modelled as a composable delta.
PER_VARIANT = {
    "displayName", "hideTags", "gunModel", "handModel", "notetrackSoundMap",
    "worldModel", "viewFlashEffect", "worldFlashEffect", "adsOverlayShader",
    "adsOverlayShaderLowRes", "adsOverlayReticle", "hudIcon", "killIcon",
    "ammoCounterIcon", "attachmentUnique", "szXAnims",
}


def _clean_enum(text: str) -> list[str]:
    return [p.strip() for p in text.split(";") if p.strip()] if text else []


def build(game_id: str, csv_name: str, display: str) -> dict[str, Any]:
    rows = list(csv.DictReader((SOURCE / csv_name).open(encoding="utf-8")))
    fields: list[dict[str, Any]] = []

    for r in rows:
        name = r["name"]
        raw_type = r["type"]
        kind = (
            "float" if raw_type in ("float", "float_seconds_stored_ms") else
            "int" if raw_type == "int" else
            "bool" if raw_type == "bool" else
            "enum" if raw_type == "enum" else
            "string"
        )
        group = r["category"]
        gameplay = r["gameplay"] == "GAMEPLAY" and group not in COSMETIC_GROUPS
        if raw_type.startswith("assetref") or raw_type in (
            "stringlist_newline", "pairlist_newline", "sound_prefix_31_surfaces",
            "scriptstring", "stringlist_newline_attachments",
        ) or raw_type.startswith("tuplelist"):
            gameplay = False
        if name.endswith("Anim") or name.startswith("gunModel") or name.endswith("Sound"):
            gameplay = False
        if _is_viewmodel_pose(name):
            gameplay = False
            group = "viewmodel movement"

        spec: dict[str, Any] = {
            "name": name,
            "type": kind,
            "label": name,
            "group": group,
            "help": "",
            "units": "",
            "min": None, "max": None, "step": None,
            "enum": _clean_enum(r.get("enumValues", "")),
            "default": r.get("default") or None,
            "gameplay": gameplay,
            "lowerIsBetter": False,
            "preferOp": "add",
        }
        cur = CURATED.get(name)
        if cur:
            spec["label"] = cur.get("label", name)
            spec["help"] = cur.get("help", "")
            spec["units"] = cur.get("units", "")
            spec["min"] = cur.get("min")
            spec["max"] = cur.get("max")
            spec["step"] = cur.get("step")
            spec["lowerIsBetter"] = cur.get("lower_is_better", False)
            spec["preferOp"] = cur.get("prefer_op", "add")
            if "group" in cur:
                spec["group"] = cur["group"]
            spec["gameplay"] = True
        if name in PER_VARIANT:
            spec["gameplay"] = False
            spec["perVariant"] = True
        if name in SUMMARY_FIELDS:
            spec["summary"] = SUMMARY_FIELDS.index(name)
        fields.append(spec)

    return {
        "gameId": game_id,
        "display": display,
        "groupOrder": GROUP_ORDER,
        "fields": fields,
    }


def main() -> None:
    for game_id, csv_name, display in (
        ("iw5", "weapon_fields_iw5.csv", "Modern Warfare 3"),
        ("t4", "weapon_fields_t4.csv", "World at War"),
    ):
        data = build(game_id, csv_name, display)
        out = HERE / f"{game_id}_fields.json"
        out.write_text(json.dumps(data, indent=1), encoding="utf-8")
        n_play = sum(1 for f in data["fields"] if f["gameplay"])
        n_cur = sum(1 for f in data["fields"] if f["name"] in CURATED)
        print(f"{out.name}: {len(data['fields'])} fields, {n_play} gameplay, {n_cur} curated")


if __name__ == "__main__":
    main()

"""Build Modern Warfare 3 mod and retail-zone fastfiles.

IW5 has no runtime plaintext weapon parser. Small edits can use a Plutonium
mod folder; larger edits rebuild the retail MP zones.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Callable, Sequence

from ..oat import OatError, link_in_memory_patch, link_minimal, zone_manifest

# Zones to load as sources. A weapon references muzzle-flash effects and shell
# ejects that exist only as *references* inside common_mp, so the zones that
# actually define them have to be loaded too or the link fails on a missing fx.
REQUIRED_LOADS = ["code_post_gfx_mp", "common_mp"]

# Load the retail patch first: OAT keeps the first asset registered for a name,
# and patch_mp deliberately shadows 30 common_mp weapon definitions.
PATCH_DEPENDENCY_LOADS = [
    "common_mp",
    "code_pre_gfx_mp",
    "localized_code_pre_gfx_mp",
    "code_post_gfx_mp",
    "localized_code_post_gfx_mp",
]


def build_fastfile(
    *,
    weapon_files: dict[str, bytes],
    attachment_files: dict[str, bytes] | None = None,
    stringtable_files: dict[str, bytes] | None = None,
    dump_root: Path = None,  # type: ignore[assignment]
    build_root: Path,
    zone_dir: Path,
    project: str = "mod",
    extra_loads: Sequence[Path] = (),
    linker: str | Path | None = None,
    progress: Callable[[str], None] | None = None,
    timeout: int = 1800,
) -> Path:
    attachment_files = dict(attachment_files or {})
    stringtable_files = dict(stringtable_files or {})
    if not weapon_files and not attachment_files and not stringtable_files:
        raise OatError("Nothing to build: this mod does not change any weapon.")
    for name in stringtable_files:
        p = Path(name)
        if p.is_absolute() or ".." in p.parts:
            raise OatError(f"Refusing a stringtable outside the build folder: {name}")

    if build_root.exists():
        try:
            shutil.rmtree(build_root)
        except OSError as exc:
            raise OatError(f"Could not clear previous build folder {build_root}: {exc}") from exc
    (build_root / "zone_source").mkdir(parents=True, exist_ok=True)
    (build_root / "raw" / "weapons").mkdir(parents=True, exist_ok=True)

    # Accuracy graphs are sub-assets of every weapon; without them on disk the
    # link fails on a missing 'aivsai/<class>.accu'.
    acc = dump_root / "accuracy"
    if acc.is_dir():
        shutil.copytree(acc, build_root / "raw" / "accuracy", dirs_exist_ok=True)
    # Attachments are referenced by name from each weapon.
    att = dump_root / "attachment"
    if att.is_dir():
        shutil.copytree(att, build_root / "raw" / "attachment", dirs_exist_ok=True)

    if progress:
        progress(f"Staging {len(weapon_files)} weapon and "
                 f"{len(attachment_files)} attachment files…")
    for name, data in weapon_files.items():
        (build_root / "raw" / "weapons" / name).write_bytes(data)
    for name, data in attachment_files.items():
        (build_root / "raw" / "attachment" / f"{name}.json").write_bytes(data)
    # A stringtable's asset name is its game path (mp/statstable.csv), and the
    # linker looks for it at that same path under raw/.
    for name, data in stringtable_files.items():
        dest = build_root / "raw" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    _repair_model_slots(build_root / "raw" / "attachment")

    return link_minimal(
        build_root=build_root, project=project, game="IW5", zone_dir=zone_dir,
        loads=REQUIRED_LOADS,
        extra_loads=extra_loads,
        own=([("weapon", n) for n in sorted(weapon_files)]
             + [("attachment", n) for n in sorted(attachment_files)]
             + [("stringtable", n) for n in sorted(stringtable_files)]),
        # A weapon binds its attachments at load time, so those have to be real
        # assets in the zone; everything else it drags in can be a reference.
        # A shipped stringtable is the whole table, never a reference.
        keep_types=("weapon", "attachment", "stringtable"),
        linker=linker, progress=progress,
    )


def build_patch_fastfile(
    *,
    weapon_files: dict[str, bytes],
    attachment_files: dict[str, bytes] | None = None,
    stringtable_files: dict[str, bytes] | None = None,
    build_root: Path,
    zone_dir: Path,
    linker: str | Path | None = None,
    unlinker: str | Path | None = None,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Rebuild retail ``patch_mp`` while replacing only edited assets.

    Unchanged assets stay in OAT's in-memory copy of the retail patch.  This is
    deliberately different from a full unlink/relink: shaders, effects, menus,
    vehicles, and every other unrelated asset never need an on-disk conversion.
    """
    attachment_files = dict(attachment_files or {})
    stringtable_files = dict(stringtable_files or {})
    if not weapon_files and not attachment_files and not stringtable_files:
        raise OatError("Nothing to build: this patch does not change any weapon.")
    for name in stringtable_files:
        p = Path(name)
        if p.is_absolute() or ".." in p.parts:
            raise OatError(f"Refusing a stringtable outside the build folder: {name}")

    if build_root.exists():
        try:
            shutil.rmtree(build_root)
        except OSError as exc:
            raise OatError(f"Could not clear previous build folder {build_root}: {exc}") from exc
    (build_root / "zone_source").mkdir(parents=True, exist_ok=True)
    (build_root / "raw" / "weapons").mkdir(parents=True, exist_ok=True)
    if attachment_files:
        (build_root / "raw" / "attachment").mkdir(parents=True, exist_ok=True)

    if progress:
        progress(f"Staging {len(weapon_files)} weapon and "
                 f"{len(attachment_files)} attachment files…")
    for name, data in weapon_files.items():
        (build_root / "raw" / "weapons" / name).write_bytes(data)
    for name, data in attachment_files.items():
        (build_root / "raw" / "attachment" / f"{name}.json").write_bytes(data)
    for name, data in stringtable_files.items():
        dest = build_root / "raw" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    _repair_model_slots(build_root / "raw" / "attachment")

    own = ([('weapon', n) for n in sorted(weapon_files)]
           + [('attachment', n) for n in sorted(attachment_files)]
           + [('stringtable', n) for n in sorted(stringtable_files)])
    patch_zone = zone_dir / "patch_mp.ff"
    dependencies = [zone_dir / f"{name}.ff" for name in PATCH_DEPENDENCY_LOADS]
    return link_in_memory_patch(
        build_root=build_root,
        project="patch_mp",
        game="IW5",
        patch_zone=patch_zone,
        dependency_zones=dependencies,
        own=own,
        # Weapons bind these while patch_mp itself is loading.  Referencing the
        # copies in common_mp makes startup fail on scopes such as as50scope.
        keep_types=("attachment", "attachmentunique"),
        linker=linker,
        unlinker=unlinker,
        progress=progress,
    )


def build_core_fastfiles(
    *,
    weapon_files: dict[str, bytes],
    attachment_files: dict[str, bytes] | None = None,
    stringtable_files: dict[str, bytes] | None = None,
    build_root: Path,
    zone_dir: Path,
    linker: str | Path | None = None,
    unlinker: str | Path | None = None,
    progress: Callable[[str], None] | None = None,
    detail: Callable[[str, str], None] | None = None,
) -> tuple[Path, Path]:
    """Rebuild both retail zones, keeping weapons in their owning zone.

    Adding common-owned weapons to patch_mp exhausts an asset budget on
    Outpost. Keeping those edits in common_mp loaded Outpost in the client.

    ``progress`` takes the build's steps; ``detail(text, sub)`` a line that
    is not a step (the install receipt's), kept apart because the caller
    counts every ``progress`` call as a step.
    """
    common_zone = zone_dir / "common_mp.ff"
    patch_zone = zone_dir / "patch_mp.ff"
    common_names = {row.name for row in zone_manifest(common_zone, unlinker=unlinker)
                    if row.kind == "weapon" and not row.reference}
    patch_names = {row.name for row in zone_manifest(patch_zone, unlinker=unlinker)
                   if row.kind == "weapon" and not row.reference}
    unknown = set(weapon_files) - common_names - patch_names
    if unknown:
        raise OatError("Edited weapons absent from both retail zones: "
                       + ", ".join(sorted(unknown)))
    # A patch-owned definition shadows the same name in common_mp.
    common_edits = {n: data for n, data in weapon_files.items()
                    if n not in patch_names}
    patch_edits = {n: data for n, data in weapon_files.items()
                   if n in patch_names}
    if detail:
        detail("Read both retail zone manifests",
               f"{len(common_edits)} edited weapons owned by common_mp, "
               f"{len(patch_edits)} by patch_mp")
    common_build = build_root / "common"
    if common_build.exists():
        shutil.rmtree(common_build)
    if common_edits:
        (common_build / "zone_source").mkdir(parents=True)
        raw_weapons = common_build / "raw" / "weapons"
        raw_weapons.mkdir(parents=True)
        for name, data in common_edits.items():
            (raw_weapons / name).write_bytes(data)
        if progress:
            progress(f"Rebuilding common_mp with {len(common_edits)} edited weapons…")
        common = link_in_memory_patch(
            build_root=common_build, project="common_mp", game="IW5",
            patch_zone=common_zone,
            dependency_zones=[zone_dir / f"{name}.ff" for name in (
                "code_pre_gfx_mp", "localized_code_pre_gfx_mp",
                "code_post_gfx_mp", "localized_code_post_gfx_mp")],
            own=[("weapon", name) for name in sorted(common_edits)],
            keep_types=("attachment", "attachmentunique"),
            linker=linker, unlinker=unlinker, progress=progress,
        )
    else:
        # No common_mp edits: copy untouched retail common_mp.ff straight into
        # build output so both core zones stay backed up and verified.
        common_out = common_build / "zone_out"
        common_out.mkdir(parents=True, exist_ok=True)
        common = common_out / "common_mp.ff"
        if progress:
            progress("Keeping untouched retail common_mp.ff…")
        shutil.copy2(common_zone, common)

    has_patch_changes = bool(patch_edits or attachment_files or stringtable_files)
    if has_patch_changes:
        patch = build_patch_fastfile(
            weapon_files=patch_edits,
            attachment_files=attachment_files,
            stringtable_files=stringtable_files,
            build_root=build_root / "patch", zone_dir=zone_dir,
            linker=linker, unlinker=unlinker, progress=progress,
        )
    else:
        # Always output patch_mp.ff too so core_patch backups keep retail
        # patch_mp.ff tracked and no older mod's patch_mp.ff lingers.
        patch_out = build_root / "patch" / "zone_out"
        patch_out.mkdir(parents=True, exist_ok=True)
        patch = patch_out / "patch_mp.ff"
        if progress:
            progress("Keeping untouched retail patch_mp.ff…")
        shutil.copy2(patch_zone, patch)
    return common, patch


#: The engine indexes an attachment's model arrays by weapon class, so they are
#: fixed-size tables rather than lists.
MODEL_SLOTS = 16
_SLOTTED = ("worldModels", "viewModels")


def _repair_model_slots(folder: Path) -> int:
    """Give every attachment a real model table, even when it has no models.

    Five of Modern Warfare 3's attachments carry no models at all -- xmags,
    akimbo, rapidfire, rof, tactical. The dumper writes those as an empty list
    and the linker turns an empty list into a **null pointer**, but the shipped
    game has a real table of empty slots there. The engine indexes
    ``worldModels[weapClass]`` without a null check, so an attachment rebuilt
    this way crashes the game the moment a weapon carrying it is set up:

        Access violation reading 0x10   (worldModels == NULL, weapClass == 4)

    Filling the empty lists with explicit "none" slots makes the linker emit the
    table again. The models stay absent -- every slot is still null -- but the
    table exists, which is the part the engine relies on.
    """
    fixed = 0
    if not folder.is_dir():
        return 0
    for f in sorted(folder.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        touched = False
        for key in _SLOTTED:
            value = data.get(key)
            if isinstance(value, list) and not value:
                data[key] = ["none"] * MODEL_SLOTS
                touched = True
        if touched:
            text = json.dumps(data, indent=4, sort_keys=True) + "\n"
            f.write_text(text, encoding="utf-8")
            fixed += 1
    return fixed

"""Driving OpenAssetTools to get weapon assets out of a fastfile.

Unlinker is a separate program, so this is subprocess plumbing plus caching.
Dumping a zone takes a while and the result only changes when the game is
patched, so a dump is keyed on the source files' size and mtime and reused.
"""

from __future__ import annotations

import csv
import functools
import re
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

# Vendored under tools/oat, but a user-supplied copy wins if they set one.
_VENDORED = Path(__file__).resolve().parents[2] / "tools" / "oat"

#: The per-game field tables derived from OAT's ``weapon_fields[]``, which the
#: schema is built from (codlab/schema/build.py).
_FIELD_TABLES = Path(__file__).resolve().parents[1] / "schema" / "source"


class OatError(RuntimeError):
    pass


@functools.lru_cache(maxsize=None)
def millisecond_fields(game_id: str) -> frozenset[str]:
    """The weapon fields the linker stores as whole milliseconds.

    OAT's ``CSPFT_MILLISECONDS``: 108 in IW5, 64 in T5. Read from the same
    table the schema is built from rather than listed here, so the two cannot
    disagree about which fields they are. Empty for a game with no table.
    How the linker turns their text into milliseconds is in
    ``weaponfile.linker_milliseconds``.
    """
    path = _FIELD_TABLES / f"weapon_fields_{game_id}.csv"
    if not path.exists():
        return frozenset()
    with path.open(encoding="utf-8", newline="") as f:
        return frozenset(row["name"] for row in csv.DictReader(f)
                         if row.get("cspType") == "CSPFT_MILLISECONDS")


def find_unlinker(override: str | Path | None = None) -> Path:
    return _find("Unlinker.exe", override)


def find_linker(override: str | Path | None = None) -> Path:
    return _find("Linker.exe", override)


def _find(exe: str, override: str | Path | None) -> Path:
    candidates: list[Path] = []
    if override:
        p = Path(override)
        candidates += [p, p / exe]
    candidates.append(_VENDORED / exe)
    which = shutil.which(exe) or shutil.which(Path(exe).stem)
    if which:
        candidates.append(Path(which))
    for c in candidates:
        if c.is_file():
            return c
    raise OatError(
        f"{exe} not found. Expected it at {_VENDORED / exe}. "
        "Download OpenAssetTools from https://github.com/Laupetin/OpenAssetTools "
        "and point at it in Settings."
    )


@dataclass(slots=True)
class DumpResult:
    root: Path
    zones: list[str]
    weapon_dirs: list[Path]
    attachment_dirs: list[Path]

    def weapon_files(self) -> dict[str, Path]:
        """Asset name -> file, with later zones overriding earlier ones."""
        out: dict[str, Path] = {}
        for d in self.weapon_dirs:
            if not d.is_dir():
                continue
            for f in sorted(d.iterdir()):
                if f.is_file():
                    out[f.name] = f
        return out

    def attachment_files(self) -> dict[str, Path]:
        out: dict[str, Path] = {}
        for d in self.attachment_dirs:
            if not d.is_dir():
                continue
            for f in sorted(d.rglob("*")):
                if f.is_file():
                    out[f.stem] = f
        return out


@dataclass(frozen=True, slots=True)
class ZoneAsset:
    """One OAT manifest row, including whether it is an external reference."""

    kind: str
    name: str
    reference: bool = False

    @property
    def key(self) -> tuple[str, str]:
        return self.kind, self.name


#: Asset types worth dumping for weapon work. Pulling images and models from a
#: 100 MB zone would take minutes and produce a gigabyte we never read.
WEAPON_ASSETS = "weapon,attachment,attachmentunique,weaponcamo"

def dump_zones(
    zones: Sequence[Path],
    out_root: Path,
    *,
    assets: str = WEAPON_ASSETS,
    unlinker: str | Path | None = None,
    search_paths: Iterable[Path] = (),
    progress: Callable[[str], None] | None = None,
    timeout: int = 1800,
) -> DumpResult:
    """Unlink ``zones`` into ``out_root``, writing only ``assets``."""
    exe = find_unlinker(unlinker)
    out_root.mkdir(parents=True, exist_ok=True)
    names: list[str] = []

    for zone in zones:
        if not zone.exists():
            raise OatError(f"zone file not found: {zone}")
        if progress:
            progress(f"Reading {zone.name}…")
        cmd = [
            str(exe),
            "--output-folder", str(out_root),
            "--include-assets", assets,
            "--skip-obj",
            str(zone),
        ]
        if search_paths:
            cmd[1:1] = ["--search-path", ";".join(str(p) for p in search_paths)]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout,
                creationflags=_no_window(),
            )
        except subprocess.TimeoutExpired as e:
            raise OatError(f"Unlinker timed out on {zone.name} after {timeout}s") from e
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-8:]
            raise OatError(
                f"Unlinker failed on {zone.name} (exit {proc.returncode}):\n"
                + "\n".join(tail)
            )
        names.append(zone.stem)

    # Unlinker writes every zone into the same output folder, so a later zone
    # naturally overwrites an earlier one's same-named assets -- which is exactly
    # the precedence the game itself applies when it loads patch_mp after common_mp.
    return DumpResult(out_root, names, [out_root / "weapons"], [out_root / "attachment"])


def list_zone(zone: Path, *, unlinker: str | Path | None = None,
              timeout: int = 900) -> list[tuple[str, str]]:
    """``[(assetType, assetName), ...]`` without writing anything to disk."""
    exe = find_unlinker(unlinker)
    proc = subprocess.run(
        [str(exe), "--list", str(zone)],
        capture_output=True, text=True, timeout=timeout, creationflags=_no_window(),
    )
    if proc.returncode != 0:
        raise OatError(f"Unlinker --list failed on {zone.name}: {proc.stderr.strip()[:400]}")
    out: list[tuple[str, str]] = []
    for line in proc.stdout.splitlines():
        if "," not in line:
            continue
        kind, _, name = line.partition(",")
        kind, name = kind.strip(), name.strip()
        if kind and name:
            out.append((kind, name))
    return out


def _no_window() -> int:
    """Keep console windows from flashing up on Windows."""
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def zone_assets(ff: Path, *, unlinker: str | Path | None = None) -> list[tuple[str, str]]:
    """``[(type, name)]`` for everything a built fastfile contains."""
    return [(a.kind, a.name) for a in zone_manifest(ff, unlinker=unlinker)]


def zone_manifest(ff: Path, *, unlinker: str | Path | None = None) -> list[ZoneAsset]:
    """Read OAT's complete manifest without losing reference rows.

    ``Unlinker --list`` spells a reference as ``type, ,name``.  Keeping that
    middle empty field matters for a core-zone round trip: writing the row back
    as a concrete asset would duplicate something owned by an earlier zone.
    """
    out: list[ZoneAsset] = []
    for raw in _list_raw(ff, unlinker).splitlines():
        line = raw.strip()
        parts = line.split(",", 2)
        if len(parts) < 2:
            continue
        kind = parts[0].strip()
        if not re.fullmatch(r"[a-z][a-z0-9_]*", kind):
            continue
        if len(parts) == 2:
            name = parts[1].strip()
            reference = False
        elif not parts[1].strip():
            name = parts[2].strip()
            reference = True
        else:
            continue
        # IW5 common_mp contains unnamed global effect tables. OAT accepts
        # their empty names when the zone source spells them as quoted strings.
        if name or (not reference and kind in {"impactfx", "surfacefx"}):
            out.append(ZoneAsset(kind, name, reference))
    return out


def _list_raw(ff: Path, unlinker: str | Path | None) -> str:
    exe = find_unlinker(unlinker)
    proc = subprocess.run([str(exe), "--list", str(ff)], capture_output=True,
                          text=True, timeout=900, creationflags=_no_window())
    if proc.returncode != 0:
        raise OatError(f"Unlinker --list failed on {ff.name}: {proc.stderr.strip()[:300]}")
    return proc.stdout


def _zone_asset_name(name: str) -> str:
    """Spell OAT's unnamed IW5 global tables as a quoted empty string."""
    return name or '""'


def write_zone_source(
    path: Path, game: str, project: str,
    real: Sequence[tuple[str, str]],
    references: Sequence[tuple[str, str]] = (),
) -> None:
    """Write a zone definition.

    A ``type,name`` line puts the asset *in* the zone. A ``type,,name`` line --
    the doubled comma -- declares it as a reference: the zone needs it but does
    not carry it, so the engine resolves it from whatever is already loaded.
    That distinction is the whole game for mod size and stability.
    """
    lines = ["// Built by Weapon Lab", f">game,{game}", f">name,{project}", ""]
    lines += [f"{t},{_zone_asset_name(n)}" for t, n in real]
    if references:
        lines.append("")
        lines += [f"{t},,{n}" for t, n in references]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_manifest_zone_source(path: Path, game: str, project: str,
                               assets: Sequence[ZoneAsset]) -> None:
    """Write a complete manifest while preserving each row's ownership."""
    lines = ["// Built by Weapon Lab", f">game,{game}", f">name,{project}", ""]
    lines += [f"{a.kind},{',' if a.reference else ''}{_zone_asset_name(a.name)}"
              for a in assets]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_linker(build_root: Path, project: str, loads: Sequence[Path], *,
               linker: str | Path | None = None, timeout: int = 1800) -> Path:
    """Link ``project`` and return the fastfile it produced."""
    exe = find_linker(linker)
    cmd = [str(exe), "-b", str(build_root)]
    for ff in loads:
        if not ff.exists():
            raise OatError(f"Required zone {ff} not found; cannot link.")
        cmd += ["--load", str(ff)]
    cmd.append(project)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              creationflags=_no_window())
    except subprocess.TimeoutExpired as e:
        raise OatError(f"Linker timed out after {timeout}s") from e
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-12:]
        raise OatError("Linker failed:\n" + "\n".join(tail))
    for candidate in (build_root / "zone_out" / project / f"{project}.ff",
                      build_root / "zone_out" / f"{project}.ff"):
        if candidate.exists():
            return candidate
    raise OatError(f"Linker succeeded but produced no fastfile under "
                   f"{build_root / 'zone_out'}")


def link_minimal(
    *,
    build_root: Path,
    project: str,
    game: str,
    zone_dir: Path,
    loads: Sequence[str],
    own: Sequence[tuple[str, str]],
    keep_types: Sequence[str],
    extra_loads: Sequence[Path] = (),
    linker: str | Path | None = None,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Link a mod fastfile that carries only what it actually changes.

    Linking a weapon pulls its whole dependency tree -- models, animations,
    materials, hundreds of shaders -- and by default the linker writes *copies*
    of all of it into the mod. That bloats a one-gun edit to half a megabyte and,
    worse, means the mod zone now owns duplicates of assets the base zones also
    own. Retail patch zones do not do this: they carry the changed assets and
    reference the rest.

    So we link twice. The first pass exists only to discover the dependency
    closure; the second re-declares everything outside ``keep_types`` as a
    reference and links again. The result is a couple of kilobytes instead of
    half a megabyte.
    """
    zone_path = build_root / "zone_source" / f"{project}.zone"
    load_files = [zone_dir / f"{z}.ff" for z in loads] + [Path(p) for p in extra_loads]

    if progress:
        progress("Resolving dependencies…")
    write_zone_source(zone_path, game, project, own)
    first = run_linker(build_root, project, load_files, linker=linker)

    closure = zone_assets(first, unlinker=None)
    keep = set(keep_types)
    own_set = set(own)
    real = [a for a in closure if a[0] in keep or a in own_set]
    refs = [a for a in closure if a not in set(real)]
    if not refs:
        return first

    if progress:
        progress(f"Trimming {len(refs)} shared assets to references…")
    write_zone_source(zone_path, game, project, real, refs)
    final = run_linker(build_root, project, load_files, linker=linker)
    if progress:
        progress(f"Built {final.name} ({final.stat().st_size / 1024:.0f} KB)")
    return final


def link_in_memory_patch(
    *,
    build_root: Path,
    project: str,
    game: str,
    patch_zone: Path,
    dependency_zones: Sequence[Path],
    own: Sequence[tuple[str, str]],
    keep_types: Sequence[str] = (),
    linker: str | Path | None = None,
    unlinker: str | Path | None = None,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Rebuild a retail patch zone and replace only ``own`` assets from disk.

    The retail patch is loaded first so its assets win name collisions with
    ``common_mp``.  Every untouched manifest row is copied from memory.  The
    first link discovers indirect dependencies pulled in by weapon assets; the
    second writes those dependencies as references to the prerequisite zones,
    except for asset kinds in ``keep_types``. No unrelated asset has to be
    dumped or parsed from disk.
    """
    if not patch_zone.is_file():
        raise OatError(f"Retail patch zone not found: {patch_zone}")
    original = zone_manifest(patch_zone, unlinker=unlinker)
    if not original:
        raise OatError(f"Retail patch manifest is empty: {patch_zone}")

    requested: list[ZoneAsset] = []
    requested_keys: set[tuple[str, str]] = set()
    own_keys = set(own)
    for asset in original:
        # An edited asset must be concrete even if a retail manifest happened
        # to carry only a reference with that name.
        requested.append(ZoneAsset(asset.kind, asset.name,
                                   False if asset.key in own_keys else asset.reference))
        requested_keys.add(asset.key)
    for kind, name in sorted(own_keys):
        if (kind, name) not in requested_keys:
            requested.append(ZoneAsset(kind, name, False))
            requested_keys.add((kind, name))

    zone_path = build_root / "zone_source" / f"{project}.zone"
    loads = [patch_zone, *dependency_zones]
    if progress:
        progress(f"Copying {len(original)} retail patch assets in memory…")
    write_manifest_zone_source(zone_path, game, project, requested)
    first = run_linker(build_root, project, loads, linker=linker)

    closure = zone_manifest(first, unlinker=unlinker)
    keep = set(keep_types)
    extra_by_key: dict[tuple[str, str], ZoneAsset] = {}
    for asset in closure:
        if asset.key not in requested_keys:
            # Some assets are bound while the zone itself is loading and cannot
            # be left as cross-zone references.  IW5 attachments are one such
            # type: a rebuilt patch that referenced common_mp's ``as50scope``
            # failed at startup even though common_mp owns a concrete copy.
            extra_by_key[asset.key] = ZoneAsset(
                asset.kind, asset.name, asset.kind not in keep)
    extras = [extra_by_key[key] for key in sorted(extra_by_key)]

    if progress:
        progress(f"Keeping {len(extras)} shared dependencies as references…")
    expected = requested + extras
    write_manifest_zone_source(zone_path, game, project, expected)
    final = run_linker(build_root, project, loads, linker=linker)

    actual = Counter((a.kind, a.name, a.reference)
                     for a in zone_manifest(final, unlinker=unlinker))
    # OAT may prune explicit dependency references that the final asset graph no
    # longer reaches after the trim.  The retail rows and requested overrides
    # are the invariant; discovered dependency rows are merely link hints.
    wanted = Counter((a.kind, a.name, a.reference) for a in requested)
    missing = list((wanted - actual).elements())
    if missing:
        sample = ", ".join(f"{kind}:{name}" for kind, name, _ in missing[:8])
        raise OatError(
            f"Rebuilt {project}.ff lost {len(missing)} required manifest rows: {sample}")
    if progress:
        progress(f"Built {final.name} ({final.stat().st_size / 1024:.0f} KB)")
    return final

"""Bringing a mod that was made somewhere else into this workspace.

Two things can reasonably be called "an existing weapons mod", and they are not
the same object at all:

**A Weapon Lab mod.** A ``mods/<id>/`` folder -- ``mod.json`` plus a
``versions/`` directory of whole-project snapshots -- or a ``.zip`` of one, or a
single version ``.json`` on its own. This is what one user sends another, and
importing it is a copy: every version, label, note and date survives, because
the snapshots already are the format this workspace stores.

**A built fastfile.** The ``mod.ff`` a mod install actually put in Plutonium's
storage folder. There is no history in it and no record of intent -- it is the
*output* -- so importing one means unlinking it and working backwards to the
edits that would produce it. That is lossy by construction, and this module says
so rather than presenting the result as equivalent to the first route.

Both land in the same place: a new mod in this workspace, with a new id, that
behaves exactly like one created here. Nothing is ever imported over an existing
mod -- an import that could overwrite someone's history would be the one
irreversible button in the app.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .model import Weapon
from .modstore import Mod, ModStore, VersionInfo

#: A mod.json big enough to be a mod and small enough to be metadata. Anything
#: larger is a version snapshot that was named wrongly, and reading it as
#: metadata would produce a mod with no versions and no error.
_MAX_META_BYTES = 4 * 1024 * 1024


class ImportError_(RuntimeError):
    """The source is not something that can be imported, and why."""


@dataclass(slots=True)
class Inspection:
    """What a path turned out to be, without importing any of it.

    The dialog shows this before the user commits, so an unreadable file or a
    mod for the wrong game is refused while it is still a sentence rather than
    half a workspace entry.
    """

    kind: str                       # "weaponlab" | "fastfile"
    path: Path
    name: str = ""
    game: str | None = None
    versions: int = 0
    weapons: int = 0
    detail: str = ""
    problems: list[str] = field(default_factory=list)
    # Set for a zip/nested layout: the folder inside the archive that actually
    # holds mod.json, so the import does not have to find it twice.
    inner: str = ""

    def as_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "path": str(self.path),
            "name": self.name,
            "game": self.game,
            "versions": self.versions,
            "weapons": self.weapons,
            "detail": self.detail,
            "problems": self.problems,
        }


# -- working out what a path is -------------------------------------------

def inspect(source: str | Path) -> Inspection:
    """Identify ``source`` without changing anything on disk.

    Ordered by how certain each shape is: a folder with a ``mod.json`` is
    unambiguous, a ``.ff`` is unambiguous, and the JSON cases have to be read
    before they can be told apart -- a ``mod.json`` and a version snapshot are
    both "a .json file next to a mod".
    """
    p = Path(str(source).strip().strip('"')).expanduser()
    if not p.exists():
        raise ImportError_(f"Nothing is at {p}")

    if p.is_dir():
        meta = p / "mod.json"
        if meta.is_file():
            return _inspect_weaponlab_folder(p)
        # One level of nesting, because unzipping by hand produces
        # `balance-pass/balance-pass/mod.json` more often than not.
        nested = sorted(c for c in p.iterdir() if c.is_dir() and (c / "mod.json").is_file())
        if len(nested) == 1:
            return _inspect_weaponlab_folder(nested[0])
        if len(nested) > 1:
            raise ImportError_(
                f"{p.name} holds {len(nested)} mods. Point at one of them: "
                + ", ".join(c.name for c in nested[:5])
            )
        raise ImportError_(
            f"{p.name} has no mod.json in it, so it is not a Weapon Lab mod folder."
        )

    suffix = p.suffix.lower()
    if suffix == ".zip":
        return _inspect_zip(p)
    if suffix == ".ff":
        return Inspection(
            kind="fastfile", path=p, name=_fastfile_name(p),
            detail=f"Built fastfile, {p.stat().st_size / 1024 / 1024:.1f} MB. "
                   "Weapon Lab can compare its weapons with stock and recover "
                   "the differences it can identify.",
        )
    if suffix == ".json":
        return _inspect_json(p)
    raise ImportError_(
        f"{p.name} is not something this can import. Point at a Weapon Lab mod "
        "folder, a .zip of one, a version .json, or a built mod.ff."
    )


def _fastfile_name(p: Path) -> str:
    """A mod.ff is always called mod.ff, so its folder is the only name it has."""
    return p.parent.name if p.stem.lower() == "mod" else p.stem


def _describe_mod_json(raw: Any, where: str, fallback: str,
                       has_snapshot) -> Inspection:
    """Turn a parsed ``mod.json`` into an :class:`Inspection`.

    ``has_snapshot`` answers "is this version's file actually present", and is
    passed in because the answer comes from two different places: the filesystem
    for a folder, and the archive's name list for a zip. Asking the filesystem
    about a zip's contents is what made every zipped mod report all of its
    snapshots as missing.
    """
    if not isinstance(raw, dict) or "versions" not in raw or "game" not in raw:
        raise ImportError_(
            f"{where} is not a Weapon Lab mod.json (no game and versions in it)."
        )
    versions = raw.get("versions") or []
    problems = [f"missing snapshot: {v.get('file')}"
                for v in versions if not has_snapshot(str(v.get("file", "")))]
    return Inspection(
        kind="weaponlab", path=Path(where),
        name=str(raw.get("name") or fallback),
        game=str(raw.get("game") or "") or None,
        versions=len(versions),
        detail=f"A Weapon Lab mod with {len(versions)} saved "
               f"version{'' if len(versions) == 1 else 's'}."
               + (f" Newest: v{versions[-1].get('number')} "
                  f"“{versions[-1].get('label')}”." if versions else ""),
        problems=problems[:6],
    )


def _inspect_weaponlab_folder(root: Path) -> Inspection:
    meta = root / "mod.json"
    try:
        raw = json.loads(meta.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ImportError_(f"{meta.name} could not be read: {exc}") from exc
    found = _describe_mod_json(
        raw, str(meta), root.name,
        lambda f: bool(f) and (root / "versions" / f).is_file())
    found.path = root
    return found


def _inspect_zip(p: Path) -> Inspection:
    try:
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            metas = [n for n in names if n.rsplit("/", 1)[-1] == "mod.json"]
            if not metas:
                raise ImportError_(
                    f"{p.name} has no mod.json in it, so it holds no Weapon Lab mod.")
            # The shallowest mod.json is the mod's own; anything deeper is a mod
            # that was zipped inside its parent folder.
            meta = min(metas, key=lambda n: n.count("/"))
            inner = meta[: -len("mod.json")].rstrip("/")
            raw = json.loads(z.read(meta).decode("utf-8"))
    except (OSError, zipfile.BadZipFile, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ImportError_(f"{p.name} could not be read as a zipped mod: {exc}") from exc
    # Against the archive's own name list. Reading it off disk would have to
    # unpack the whole archive first, and not unpacking it is the point.
    present = set(names)
    prefix = f"{inner}/" if inner else ""
    found = _describe_mod_json(
        raw, str(p), p.stem,
        lambda f: bool(f) and f"{prefix}versions/{f}" in present)
    found.path = p
    found.inner = inner
    # "A Weapon Lab mod with 2 saved versions" becomes "A zipped Weapon Lab mod
    # with ...". Prefixing a sentence instead read "A zipped Weapon Lab mod. A
    # Weapon Lab mod with 2 saved versions." -- the same noun twice in a row.
    found.detail = found.detail.replace("A Weapon Lab mod", "A zipped Weapon Lab mod", 1)
    return found


def _inspect_json(p: Path) -> Inspection:
    if p.stat().st_size > _MAX_META_BYTES and p.name.lower() == "mod.json":
        raise ImportError_(f"{p.name} is too large to be a mod.json.")
    try:
        raw = json.loads(p.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ImportError_(f"{p.name} could not be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise ImportError_(f"{p.name} does not hold a JSON object.")
    if p.name.lower() == "mod.json" or ("versions" in raw and "weapons" not in raw):
        return _inspect_weaponlab_folder(p.parent)
    if "weapons" in raw and "info" in raw:
        info = raw.get("info") or {}
        return Inspection(
            kind="weaponlab", path=p,
            name=str(info.get("label") or p.stem),
            game=str(raw.get("game") or "") or None,
            versions=1,
            weapons=len(raw.get("weapons") or {}),
            detail=f"One saved version, “{info.get('label')}”, with "
                   f"{len(raw.get('weapons') or {})} weapons. It will become v1 of a new "
                   "mod because this file does not include its earlier history.",
        )
    raise ImportError_(
        f"{p.name} is JSON, but not a Weapon Lab mod.json or version snapshot."
    )


def _safe_extract(z: zipfile.ZipFile, dest: Path, members: list[str] | None = None) -> None:
    """Extract without letting an entry name write outside ``dest``.

    ``ZipFile.extractall`` sanitises absolute paths and ``..`` on its own in
    current Python, but a zip is the one import source that arrives from a
    stranger, so the check is written down rather than relied upon.
    """
    root = dest.resolve()
    for name in members if members is not None else z.namelist():
        target = (dest / name).resolve()
        if target != root and root not in target.parents:
            raise ImportError_(f"Refusing a zip entry that writes outside the folder: {name}")
        z.extract(name, dest)


# -- doing the import ------------------------------------------------------

def import_weaponlab(found: Inspection, store: ModStore, *,
                     name: str | None = None) -> Mod:
    """Copy a Weapon Lab mod into ``store`` under a new id.

    A new id every time, never the source's: two users both starting from
    "Balance Pass" produce the same slug, and an import that adopted it would
    silently merge one person's history into another's.
    """
    if found.kind != "weaponlab":
        raise ImportError_("That source is not a Weapon Lab mod.")
    if found.path.suffix.lower() == ".zip":
        with tempfile.TemporaryDirectory(prefix="codlab-import-") as td:
            with zipfile.ZipFile(found.path) as z:
                _safe_extract(z, Path(td))
            root = Path(td) / found.inner if found.inner else Path(td)
            return _copy_mod_folder(root, store, name or found.name)
    if found.path.is_file():                       # a lone version snapshot
        return _copy_version_file(found, store, name or found.name)
    return _copy_mod_folder(found.path, store, name or found.name)


def _copy_mod_folder(root: Path, store: ModStore, name: str) -> Mod:
    from .modstore import _safe_child

    raw = json.loads((root / "mod.json").read_text("utf-8"))
    if not isinstance(raw, dict):
        raise ImportError_("mod.json is not a valid mod metadata object.")
    src_versions = raw.get("versions") or []
    versions_dir = root / "versions"
    have: list[tuple[dict[str, Any], Path]] = []
    for v in src_versions:
        if not isinstance(v, dict):
            continue
        rel = str(v.get("file", ""))
        try:
            src_path = _safe_child(versions_dir, rel)
        except ValueError as exc:
            raise ImportError_(f"Refusing unsafe version path {rel!r} in mod.json.") from exc
        if src_path.is_file():
            have.append((v, src_path))
    if not have:
        raise ImportError_(
            "Every version snapshot this mod lists is missing from its versions "
            "folder, so there is nothing to import."
        )
    mod = store.create_mod(name, str(raw.get("game") or ""),
                           str(raw.get("description") or ""))
    assert mod.root is not None
    try:
        dest = mod.root / "versions"
        dest.mkdir(parents=True, exist_ok=True)
        infos: list[VersionInfo] = []
        for v, src in have:
            info = VersionInfo(number=int(v["number"]), label=str(v.get("label") or ""),
                               created=str(v.get("created") or ""), note=str(v.get("note") or ""))
            info.path = dest / info.filename
            shutil.copy2(src, info.path)
            infos.append(info)
        mod.versions = sorted(infos, key=lambda i: i.number)
        store._write_mod(mod)                      # noqa: SLF001 - same package
        return store.get_mod(mod.mod_id)
    except Exception:
        shutil.rmtree(mod.root, ignore_errors=True)
        raise


def _copy_version_file(found: Inspection, store: ModStore, name: str) -> Mod:
    from .modstore import atomic_write_text

    raw = json.loads(found.path.read_text("utf-8"))
    if not isinstance(raw, dict):
        raise ImportError_("Version snapshot is not a JSON object.")
    mod = store.create_mod(name, str(raw.get("game") or ""), "")
    assert mod.root is not None
    try:
        info = VersionInfo(number=1, label=str((raw.get("info") or {}).get("label") or "imported"),
                           created=str((raw.get("info") or {}).get("created") or ""),
                           note="Imported from a single version snapshot.")
        info.path = mod.root / "versions" / info.filename
        info.path.parent.mkdir(parents=True, exist_ok=True)
        # Renumber to 1: the snapshot may have been v17 of a history that did not
        # come with it, and a mod whose only version is v17 reads as 16 lost ones.
        raw["info"] = {**(raw.get("info") or {}), "number": 1,
                       "label": info.label, "created": info.created, "note": info.note,
                       "file": info.filename}
        atomic_write_text(info.path, json.dumps(raw, indent=2))
        mod.versions = [info]
        store._write_mod(mod)                      # noqa: SLF001 - same package
        return store.get_mod(mod.mod_id)
    except Exception:
        shutil.rmtree(mod.root, ignore_errors=True)
        raise


# -- the fastfile route ----------------------------------------------------

def read_fastfile_edits(
    ff: Path,
    stock_files: Mapping[str, Any],
    types: Mapping[str, str],
    *,
    progress=None,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Unlink ``ff`` and work out which weapon fields it changed.

    A Weapon Lab mod fastfile holds whole *bare* weapon files -- that is exactly
    what ``IW5Adapter.render`` puts in one -- so recovering the edits is a
    field-by-field comparison against the stock file of the same name. Nothing
    is guessed: a field is reported as edited only when both sides parse and the
    values differ.

    Returns ``(edits, problems)``: ``{weapon: {field: value}}`` for what to
    apply, and the assets that could not be turned into edits, which the caller
    shows rather than swallows. An empty edit set with no problems is a real
    answer -- a fastfile that changes nothing this tool models.
    """
    from .games.oat import WEAPON_ASSETS, dump_zones
    from .games.weaponfile import WeaponFile

    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="codlab-ff-") as td:
        out = Path(td)
        dump_zones([ff], out, assets=WEAPON_ASSETS, progress=progress)
        wdir = out / "weapons"
        files = sorted(wdir.iterdir()) if wdir.is_dir() else []
        if not files:
            raise ImportError_(
                f"{ff.name} unlinked cleanly but holds no weapon assets, so there "
                "is no weapon mod in it."
            )
        # Attachment assets are read back too, but this tool models an
        # attachment as a delta shared by every gun that takes it, and a rebuilt
        # attachment asset cannot say which gun's edit produced it. Reported,
        # never guessed at.
        adir = out / "attachment"
        extra = sorted(f.stem for f in adir.iterdir()) if adir.is_dir() else []
        if extra:
            problems.append(
                f"{len(extra)} attachment asset(s) in the fastfile were not imported "
                "(an attachment's values cannot be traced back to the gun that "
                f"changed them): {', '.join(extra[:6])}"
                + ("…" if len(extra) > 6 else "")
            )

        edits: dict[str, dict[str, Any]] = {}
        for f in files:
            base = stock_files.get(f.name)
            if base is None:
                problems.append(f"{f.name} is not a weapon this game ships, so it "
                                "has no stock values to compare against")
                continue
            try:
                theirs = WeaponFile.load(f)
            except Exception as exc:  # noqa: BLE001 - a bad asset is a problem, not a crash
                problems.append(f"{f.name} could not be parsed: {exc}")
                continue
            changed = _diff_weapon_file(base, theirs, types)
            if changed:
                edits[f.name] = changed
    return edits, problems


#: Separators that survive an unlink differently than they were written.
#: OpenAssetTools dumps a stock zone's list-shaped infostring values with a
#: comma before each item (``view_flash ,muzzleflashes/x``) and a rebuilt one
#: without it, so the same value reads as two different strings.
_SEPARATORS = re.compile(r"[\s,]+")


def _normalise_text(value: Any) -> str:
    """Compare string fields by content, not by separator.

    Verified on a full multi-weapon ``mod.ff`` against the stock dump:
    ``fxOverrides`` was the only string field that differed at all, it differed
    on 26 weapons, and **every one of those differences disappeared** under this
    normalisation -- they are all the comma above. Comparing raw text instead
    would import 26 edits to a field nobody touched, which is exactly the shape
    of damage an import must not do.
    """
    return _SEPARATORS.sub(" ", str(value)).strip()


def _diff_weapon_file(base: Any, theirs: Any, types: Mapping[str, str]) -> dict[str, Any]:
    """Typed field-by-field difference, keyed the way ``Weapon.master`` is.

    Only keys the stock file already had: an infostring key the dump invented
    is not an edit anyone made, and writing one into a master would put a field
    in the editor that the game has no slot for.
    """
    from .games.weaponfile import parse_value

    out: dict[str, Any] = {}
    for key in base:
        if key not in theirs:
            continue
        kind = types.get(key, "string")
        try:
            a = parse_value(str(base[key]), kind)
            b = parse_value(str(theirs[key]), kind)
        except Exception:  # noqa: BLE001 - an unparseable pair is not a difference
            continue
        if isinstance(a, float) and isinstance(b, float):
            if abs(a - b) > 1e-6:
                out[key] = b
        elif isinstance(a, str) and isinstance(b, str):
            if _normalise_text(a) != _normalise_text(b):
                out[key] = b
        elif a != b:
            out[key] = b
    return out


def apply_fastfile_edits(weapons: dict[str, Weapon],
                         edits: Mapping[str, Mapping[str, Any]]) -> tuple[int, list[str]]:
    """Write recovered edits onto a stock weapon table, in place.

    Returns ``(fields_set, skipped)``. The count is what the caller reports --
    "recovered 41 changes across 12 weapons" is checkable and "imported" is not
    -- and ``skipped`` names any weapon the fastfile changed that this game's
    table has no entry for. That list is normally empty; it is returned rather
    than ignored because dropping part of somebody's mod without saying so is
    the one outcome an import must not have.
    """
    n = 0
    skipped: list[str] = []
    for name, fields in edits.items():
        w = weapons.get(name)
        if w is None:
            skipped.append(name)
            continue
        for key, value in fields.items():
            w.master[key] = value
            n += 1
    return n, sorted(skipped)

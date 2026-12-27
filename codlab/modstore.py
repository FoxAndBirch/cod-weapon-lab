"""On-disk storage for mods, their versions, and what is currently installed.

Layout under the workspace root::

    mods/
      <mod-id>/
        mod.json                 metadata: name, game, description, current version
        versions/
          0001-initial.json      a full snapshot of every weapon at that point
          0002-buffed-smgs.json
    installed.json               which mod+version is live in each game, and
                                 where the pristine backups live
    backups/
      <game>/<timestamp>/...     byte-for-byte copies of everything we replaced

Snapshots are whole-project, not diffs. A mod version is a few hundred KB of
JSON at worst, and being able to read any version as a standalone file -- and
to diff two of them with ordinary tools -- is worth far more than the space.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .model import AttachmentRules, Delta, Weapon

SCHEMA_VERSION = 1

_SAFE_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_WIN_RESERVED_NAMES = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})


def is_safe_mod_slug(slug: str) -> bool:
    """True when ``slug`` is safe as a single path segment and Plutonium ``mods/<slug>``."""
    if not slug or not _SAFE_SLUG_RE.fullmatch(slug):
        return False
    if slug.startswith(".") or slug.endswith(".") or ".." in slug:
        return False
    stem = slug.split(".", 1)[0].lower()
    if stem in _WIN_RESERVED_NAMES:
        return False
    return True


def _validate_mod_id(mod_id: str) -> str:
    if not is_safe_mod_slug(mod_id):
        raise ValueError(f"invalid mod id: {mod_id!r}")
    return mod_id


def _safe_child(root: Path, rel: str) -> Path:
    """Resolve ``rel`` inside ``root`` and refuse any traversal outside ``root``."""
    if not rel or "\\" in rel or "/" in rel or rel in (".", ".."):
        raise ValueError(f"invalid relative filename: {rel!r}")
    base = root.resolve()
    target = (base / rel).resolve()
    if not target.is_relative_to(base) or target == base:
        raise ValueError(f"path escapes directory: {rel!r}")
    return root / rel


def _slug(text: str, *, max_len: int = 56) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-.")
    s = s[:max_len].strip("-.")
    if not s:
        s = "untitled"
    if s.split(".", 1)[0].lower() in _WIN_RESERVED_NAMES:
        s = f"mod-{s}"
    return s[:max_len].strip("-.") or "untitled"


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` atomically with a unique temp file (Windows-safe)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = Path(f.name)
            f.write(data)
            f.flush()
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    atomic_write_bytes(path, text.encode(encoding))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(slots=True)
class VersionInfo:
    """A saved point in a mod's history."""

    number: int
    label: str
    created: str
    note: str = ""
    path: Path | None = None

    @property
    def filename(self) -> str:
        return f"{self.number:04d}-{_slug(self.label)}.json"

    def as_json(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "label": self.label,
            "created": self.created,
            "note": self.note,
            "file": self.filename,
        }


#: Per game: the number of the proficiency list this Lab writes, and the function that
#: reads blocks saved under an older one, ``(deltas, saved_under) -> (deltas, notes)``.
#: A game's package registers itself when it is imported (codlab/games/iw5/__init__.py);
#: the store knows nothing about any list. A game that registers nothing is list 1 for ever.
PROFICIENCY_LISTS: dict[str, tuple[int, Any]] = {}


@dataclass(slots=True)
class ModVersion:
    """The full contents of one saved version."""

    info: VersionInfo
    game: str
    weapons: dict[str, Weapon]
    rules: AttachmentRules
    #: Global modifiers that are not attachments (MW3 weapon proficiencies).
    proficiencies: dict[str, Delta] = field(default_factory=dict)
    #: Mod-wide hints for the bot fork: per-class pick-weight defaults that
    #: individual weapons inherit from, and (later) §6.1's exclusion lists.
    #: Free-form for the same reason ``Weapon.bot`` is.
    bot: dict[str, Any] = field(default_factory=dict)
    #: The list of proficiencies ``proficiencies`` is written in (``PROFICIENCY_LISTS``).
    #: A file that does not say was written under list 1.
    prof_list: int = 1
    #: What reading this version under today's list could not carry, for the person
    #: opening it. Never written to the file.
    notices: list[str] = field(default_factory=list)
    #: False only for legacy version snapshots that omitted the "proficiencies" key.
    has_proficiencies: bool = True

    def as_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "info": self.info.as_json(),
            "game": self.game,
            "rules": self.rules.as_json(),
            "proficiencyList": self.prof_list,
            "proficiencies": {k: v.as_json() for k, v in self.proficiencies.items()},
            "bot": self.bot,
            "weapons": {k: w.as_json() for k, w in self.weapons.items()},
        }

    @classmethod
    def from_json(cls, d: dict[str, Any], path: Path | None = None) -> "ModVersion":
        i = d["info"]
        # Blocks saved under an older list are read as today's, here, where every reader
        # of a version file passes: the open session and the saved version it is compared
        # with must be read alike, or a corrected list would make a mod look edited.
        has_profs = "proficiencies" in d and d["proficiencies"] is not None
        raw_profs = d.get("proficiencies") or {}
        profs = {k: Delta.from_json(v) for k, v in raw_profs.items()}
        saved_under = int(d.get("proficiencyList", 1))
        notices: list[str] = []
        current, reader = PROFICIENCY_LISTS.get(d["game"], (saved_under, None))
        if reader is not None and saved_under < current:
            profs, notices = reader(profs, saved_under)
            saved_under = current
        return cls(
            info=VersionInfo(
                number=i["number"],
                label=i["label"],
                created=i["created"],
                note=i.get("note", ""),
                path=path,
            ),
            game=d["game"],
            rules=AttachmentRules.from_json(d.get("rules", {})),
            proficiencies=profs,
            prof_list=saved_under,
            notices=notices,
            has_proficiencies=has_profs,
            bot=dict(d.get("bot", {})),
            weapons={k: Weapon.from_json(v) for k, v in d.get("weapons", {}).items()},
        )


@dataclass(slots=True)
class Mod:
    """A named mod: metadata plus an ordered history of versions."""

    mod_id: str
    name: str
    game: str
    description: str = ""
    created: str = field(default_factory=_now)
    versions: list[VersionInfo] = field(default_factory=list)
    root: Path | None = None

    @property
    def latest(self) -> VersionInfo | None:
        return self.versions[-1] if self.versions else None

    def as_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "id": self.mod_id,
            "name": self.name,
            "game": self.game,
            "description": self.description,
            "created": self.created,
            "versions": [v.as_json() for v in self.versions],
        }

    @classmethod
    def from_json(cls, d: dict[str, Any], root: Path) -> "Mod":
        mod_id = _validate_mod_id(str(d["id"]))
        versions_dir = root / "versions"
        return cls(
            mod_id=mod_id,
            name=d["name"],
            game=d["game"],
            description=d.get("description", ""),
            created=d.get("created", ""),
            versions=[
                VersionInfo(
                    number=v["number"],
                    label=v["label"],
                    created=v["created"],
                    note=v.get("note", ""),
                    path=_safe_child(versions_dir, str(v["file"])),
                )
                for v in d.get("versions", [])
            ],
            root=root,
        )


@dataclass(slots=True)
class Installed:
    """What is live in a game right now."""

    game: str
    mod_id: str
    version: int
    label: str
    installed_at: str
    # files we wrote, so uninstall knows exactly what to remove
    written: list[str] = field(default_factory=list)
    # relpath -> backup location, for files that already existed
    backups: dict[str, str] = field(default_factory=dict)
    method: str = ""
    # target path -> {"source", "sha256", "backup", "backupSha256"} for
    # launcher-managed files (e.g. plutonium_common_mp.ff) that can be auto-restored.
    patched_files: dict[str, dict[str, str]] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        out = {
            "game": self.game,
            "modId": self.mod_id,
            "version": self.version,
            "label": self.label,
            "installedAt": self.installed_at,
            "written": self.written,
            "backups": self.backups,
            "method": self.method,
        }
        if self.patched_files:
            out["patchedFiles"] = self.patched_files
        return out

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Installed":
        raw_patched = d.get("patchedFiles")
        patched = (
            {str(k): dict(v) for k, v in raw_patched.items() if isinstance(v, dict)}
            if isinstance(raw_patched, dict) else {}
        )
        return cls(
            game=d["game"],
            mod_id=d["modId"],
            version=d["version"],
            label=d.get("label", ""),
            installed_at=d.get("installedAt", ""),
            written=list(d.get("written", [])),
            backups=dict(d.get("backups", {})),
            method=d.get("method", ""),
            patched_files=patched,
        )


class ModStore:
    """The workspace: every mod, every version, and the install ledger."""

    def __init__(self, root: str | Path, *, read_only: bool = False):
        self.root = Path(root)
        self.mods_dir = self.root / "mods"
        self.backups_dir = self.root / "backups"
        self.installed_file = self.root / "installed.json"
        # A reader's store makes no folder: see App( read_only ).
        if not read_only:
            self.mods_dir.mkdir(parents=True, exist_ok=True)
            self.backups_dir.mkdir(parents=True, exist_ok=True)

    # -- mods ------------------------------------------------------------

    def list_mods(self, game: str | None = None) -> list[Mod]:
        out: list[Mod] = []
        for d in sorted(self.mods_dir.iterdir()) if self.mods_dir.exists() else []:
            meta = d / "mod.json"
            if not d.is_dir() or not meta.exists():
                continue
            try:
                raw = json.loads(meta.read_text("utf-8"))
                if not isinstance(raw, dict):
                    continue
                mod = Mod.from_json(raw, d)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if game is None or mod.game == game:
                out.append(mod)
        return out

    def get_mod(self, mod_id: str) -> Mod:
        try:
            _validate_mod_id(mod_id)
        except ValueError as exc:
            raise KeyError(f"no such mod: {mod_id}") from exc
        mod_dir = self.mods_dir / mod_id
        meta = mod_dir / "mod.json"
        if not meta.exists():
            raise KeyError(f"no such mod: {mod_id}")
        return Mod.from_json(json.loads(meta.read_text("utf-8")), mod_dir)

    def create_mod(self, name: str, game: str, description: str = "") -> Mod:
        mod_id = self._unique_id(_slug(name))
        root = self.mods_dir / mod_id
        (root / "versions").mkdir(parents=True, exist_ok=True)
        mod = Mod(mod_id=mod_id, name=name, game=game, description=description, root=root)
        self._write_mod(mod)
        return mod

    def delete_mod(self, mod_id: str) -> None:
        """Remove a mod and its history. Refuses while any version is installed."""
        _validate_mod_id(mod_id)
        for inst in self.list_installed():
            if inst.mod_id == mod_id:
                raise RuntimeError(
                    f"{mod_id} is currently installed for {inst.game}; uninstall it first"
                )
        target = (self.mods_dir / mod_id).resolve()
        base = self.mods_dir.resolve()
        if not target.is_relative_to(base) or target == base:
            raise ValueError(f"invalid mod id: {mod_id!r}")
        if not target.exists():
            raise KeyError(f"no such mod: {mod_id}")
        shutil.rmtree(target)

    def rename_mod(self, mod_id: str, *, name: str | None = None,
                   description: str | None = None) -> Mod:
        mod = self.get_mod(mod_id)
        if name is not None:
            mod.name = name
        if description is not None:
            mod.description = description
        self._write_mod(mod)
        return mod

    def _unique_id(self, base: str) -> str:
        candidate, n = base, 2
        while (self.mods_dir / candidate).exists() or not is_safe_mod_slug(candidate):
            suffix = f"-{n}"
            stem = base[: max(1, 64 - len(suffix))].strip("-.") or "mod"
            candidate = f"{stem}{suffix}"
            n += 1
        return candidate

    def _write_mod(self, mod: Mod) -> None:
        assert mod.root is not None
        mod.root.mkdir(parents=True, exist_ok=True)
        _write_json(mod.root / "mod.json", mod.as_json())

    # -- versions --------------------------------------------------------

    def save_version(
        self,
        mod_id: str,
        weapons: dict[str, Weapon],
        rules: AttachmentRules,
        label: str,
        note: str = "",
        proficiencies: dict[str, Delta] | None = None,
        bot: dict[str, Any] | None = None,
    ) -> ModVersion:
        """Commit the current weapon table as a new immutable version."""
        mod = self.get_mod(mod_id)
        assert mod.root is not None
        number = (mod.latest.number + 1) if mod.latest else 1
        info = VersionInfo(number=number, label=label, created=_now(), note=note)
        info.path = mod.root / "versions" / info.filename
        version = ModVersion(info=info, game=mod.game, weapons=weapons, rules=rules,
                             proficiencies=dict(proficiencies or {}),
                             bot=dict(bot or {}),
                             prof_list=PROFICIENCY_LISTS.get(mod.game, (1, None))[0])
        info.path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(info.path, version.as_json())
        mod.versions.append(info)
        self._write_mod(mod)
        return version

    def load_version(self, mod_id: str, number: int | None = None) -> ModVersion:
        """Load a version, or the newest one if ``number`` is omitted."""
        mod = self.get_mod(mod_id)
        if not mod.versions:
            raise KeyError(f"mod {mod_id} has no saved versions")
        info = mod.latest if number is None else next(
            (v for v in mod.versions if v.number == number), None
        )
        if info is None:
            raise KeyError(f"mod {mod_id} has no version {number}")
        assert info.path is not None
        return ModVersion.from_json(json.loads(info.path.read_text("utf-8")), info.path)

    def delete_version(self, mod_id: str, number: int) -> None:
        mod = self.get_mod(mod_id)
        keep = [v for v in mod.versions if v.number != number]
        if len(keep) == len(mod.versions):
            raise KeyError(f"mod {mod_id} has no version {number}")
        if not keep:
            raise RuntimeError("refusing to delete a mod's only version")
        for inst in self.list_installed():
            if inst.mod_id == mod_id and inst.version == number:
                raise RuntimeError(
                    f"{mod_id} v{number} is currently installed for {inst.game}; uninstall it first"
                )
        gone = next(v for v in mod.versions if v.number == number)
        mod.versions = keep
        self._write_mod(mod)
        if gone.path and gone.path.exists():
            gone.path.unlink()

    def duplicate_mod(self, mod_id: str, new_name: str) -> Mod:
        """Fork a mod, carrying its full history across."""
        src = self.get_mod(mod_id)
        assert src.root is not None
        dst = self.create_mod(new_name, src.game, src.description)
        assert dst.root is not None
        shutil.copytree(src.root / "versions", dst.root / "versions", dirs_exist_ok=True)
        dst.versions = [
            VersionInfo(v.number, v.label, v.created, v.note, dst.root / "versions" / v.filename)
            for v in src.versions
        ]
        self._write_mod(dst)
        return dst

    # -- install ledger --------------------------------------------------

    def list_installed(self) -> list[Installed]:
        if not self.installed_file.exists():
            return []
        raw = json.loads(self.installed_file.read_text("utf-8"))
        return [Installed.from_json(v) for v in raw.get("entries", [])]

    def get_installed(self, game: str) -> Installed | None:
        return next((i for i in self.list_installed() if i.game == game), None)

    def set_installed(self, entry: Installed) -> None:
        entries = [i for i in self.list_installed() if i.game != entry.game]
        entries.append(entry)
        _write_json(self.installed_file, {"schema": SCHEMA_VERSION,
                                          "entries": [e.as_json() for e in entries]})

    def clear_installed(self, game: str) -> None:
        entries = [i for i in self.list_installed() if i.game != game]
        _write_json(self.installed_file, {"schema": SCHEMA_VERSION,
                                          "entries": [e.as_json() for e in entries]})

    # -- backups ---------------------------------------------------------

    def new_backup_dir(self, game: str) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        base = self.backups_dir / game
        base.mkdir(parents=True, exist_ok=True)
        for idx in range(1000):
            name = stamp if idx == 0 else f"{stamp}-{idx}"
            d = base / name
            try:
                d.mkdir(parents=False, exist_ok=False)
                return d
            except FileExistsError:
                continue
        raise RuntimeError("could not allocate unique backup directory")

    def iter_backups(self, game: str) -> Iterator[Path]:
        base = self.backups_dir / game
        if base.exists():
            yield from sorted(base.iterdir())


def _write_json(path: Path, data: Any) -> None:
    """Write atomically -- a half-written mod.json would lose a mod's history."""
    atomic_write_text(path, json.dumps(data, indent=2, sort_keys=False))

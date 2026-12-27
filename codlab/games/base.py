"""The contract every game adapter implements.

Two games, two very different engines, one editor. Everything game-specific
lives behind this interface: where the stock stats come from, what the fields
are called, how attachment tokens spell themselves into variant names, and --
the part that actually matters -- how a finished mod gets into the running game.
"""

from __future__ import annotations

import hashlib
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..model import AttachmentRules, Weapon


@dataclass(slots=True)
class ManualStep:
    """One thing the user has to do by hand after an install.

    The point of the shape is that the front end can tell prose from a console
    command. When ``command`` is set it gets rendered on its own line, in mono,
    with a copy button -- which is what the old convention of padding the
    command with double spaces inside the sentence was trying to approximate.

    ``command`` is stored the way the console spells it, *without* a leading
    slash: the slash is a paste convention of the console prompt rather than
    part of the command, so the front end adds it at render time. One command
    per step, deliberately -- a step that wants two commands is two steps, and
    that keeps both the payload and the renderer free of list-in-a-list.
    """

    text: str
    command: str | None = None

    def as_json(self) -> dict[str, Any]:
        return {"text": self.text, "command": self.command}


def manual_steps_json(steps: Sequence[str | ManualStep]) -> list[dict[str, Any]]:
    """Normalise a ``manual_steps`` list for the API payload.

    A bare string is still accepted so an adapter can be converted on its own
    schedule; it serialises as a step with no command.
    """
    return [{"text": s, "command": None} if isinstance(s, str) else s.as_json()
            for s in steps]


@dataclass(slots=True)
class FieldSpec:
    """One editable weapon stat, and everything the UI needs to render it.

    The UI is generated entirely from these, so adding a field to a game means
    adding a row to that game's schema file -- never touching the front end.
    """

    name: str
    type: str  # float | int | bool | string | enum
    label: str = ""
    group: str = "misc"
    help: str = ""
    units: str = ""
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    enum: list[str] = field(default_factory=list)
    default: Any = None
    # Fields a stat modder cares about. Cosmetic/asset references are hidden by
    # default so the editor is not a wall of 300 model and sound paths.
    gameplay: bool = True
    # True when a lower number is the better outcome (fireTime, adsTime...).
    # Drives the direction of the good/bad colouring on delta chips.
    lower_is_better: bool = False
    # Preferred delta operation when deriving from stock data.
    prefer_op: str = "add"
    # Position in the variants table's column order; None means not shown there.
    summary: int | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "label": self.label or self.name,
            "group": self.group,
            "help": self.help,
            "units": self.units,
            "min": self.minimum,
            "max": self.maximum,
            "step": self.step,
            "enum": self.enum,
            "default": self.default,
            "gameplay": self.gameplay,
            "lowerIsBetter": self.lower_is_better,
            "preferOp": self.prefer_op,
            "summary": self.summary,
        }

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "FieldSpec":
        return cls(
            name=d["name"],
            type=d.get("type", "float"),
            label=d.get("label", ""),
            group=d.get("group", "misc"),
            help=d.get("help", ""),
            units=d.get("units", ""),
            minimum=d.get("min"),
            maximum=d.get("max"),
            step=d.get("step"),
            enum=list(d.get("enum", [])),
            default=d.get("default"),
            gameplay=d.get("gameplay", True),
            lower_is_better=d.get("lowerIsBetter", False),
            prefer_op=d.get("preferOp", "add"),
            summary=d.get("summary"),
        )


@dataclass(slots=True)
class AttachmentSpec:
    """An attachment token and how to show it."""

    token: str
    label: str
    group: str = ""  # e.g. "optic" -- members of a group are mutually exclusive
    help: str = ""

    def as_json(self) -> dict[str, Any]:
        return {"token": self.token, "label": self.label, "group": self.group, "help": self.help}

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "AttachmentSpec":
        return cls(d["token"], d.get("label", d["token"]), d.get("group", ""), d.get("help", ""))


@dataclass(slots=True)
class GameSchema:
    """Everything static about a game: its fields, attachments and rules."""

    game_id: str
    display: str
    fields: list[FieldSpec]
    attachments: list[AttachmentSpec]
    rules: AttachmentRules
    # Global modifiers that are not attachments -- Modern Warfare 3's weapon
    # proficiencies. Already serialised, so this module stays game-agnostic.
    proficiencies: list[dict[str, Any]] = field(default_factory=list)
    # Field-group display order in the editor.
    group_order: list[str] = field(default_factory=list)
    # Weapon category -> display label, for the sidebar tree.
    categories: dict[str, str] = field(default_factory=dict)

    def field_map(self) -> dict[str, FieldSpec]:
        return {f.name: f for f in self.fields}

    def prefer_ops(self) -> dict[str, Any]:
        from ..model import Op

        return {f.name: Op(f.prefer_op) for f in self.fields}

    def as_json(self) -> dict[str, Any]:
        return {
            "gameId": self.game_id,
            "display": self.display,
            "fields": [f.as_json() for f in self.fields],
            "attachments": [a.as_json() for a in self.attachments],
            "proficiencies": self.proficiencies,
            "rules": self.rules.as_json(),
            "groupOrder": self.group_order,
            "categories": self.categories,
        }

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "GameSchema":
        return cls(
            game_id=d["gameId"],
            display=d.get("display", d["gameId"]),
            fields=[FieldSpec.from_json(f) for f in d.get("fields", [])],
            attachments=[AttachmentSpec.from_json(a) for a in d.get("attachments", [])],
            proficiencies=list(d.get("proficiencies", [])),
            rules=AttachmentRules.from_json(d.get("rules", {})),
            group_order=list(d.get("groupOrder", [])),
            categories=dict(d.get("categories", {})),
        )


@dataclass(slots=True)
class ApplyPlan:
    """What an install is about to do, before it does any of it.

    Every adapter must be able to produce this without touching the game, so the
    UI can show you exactly which files are going to be written or replaced and
    you can back out.

    Two shapes of install exist. Some adapters just drop files, and describe
    themselves entirely through ``writes``. Others have to *build* something
    first -- Black Ops needs its fastfile relinked -- and describe the build
    through ``build_steps`` and the files it will land through ``outputs``,
    because producing the bytes up front would mean doing the slow work twice.
    """

    method: str
    description: str
    # absolute destination -> file contents, for adapters that just drop files
    writes: dict[Path, bytes] = field(default_factory=dict)
    # files a build step will produce, when the bytes are not known yet
    outputs: list[Path] = field(default_factory=list)
    # human-readable description of the build, shown before it runs
    build_steps: list[str] = field(default_factory=list)
    # The progress stage (InstallProgress.done) at which each build step
    # begins, one per step, so the dialog can light the step the install is
    # on. Empty: the dialog spreads the steps over the stages evenly.
    build_step_stages: list[int] = field(default_factory=list)
    # rough size of what the build will emit, for the confirmation dialog
    estimated_bytes: int = 0
    # destinations that already exist and will therefore be backed up
    replaces: list[Path] = field(default_factory=list)
    # Destinations the installation in place wrote. Filled in by the app,
    # which owns the install record: it comes out before the build, so such a
    # file is written again rather than replaced, and nothing is backed up.
    installed: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # A plan can explain a required delivery route before its safe builder is
    # available. The app refuses it before removing an existing installation.
    blocked_reason: str | None = None
    # High-impact install methods can require a separate checkbox in the final
    # review dialog. The API also requires the corresponding boolean, so a UI
    # bug cannot silently skip the acknowledgement.
    acknowledgement: str | None = None
    # Steps the user has to do by hand, if any (e.g. set a dvar). Entries are
    # ManualStep, or a plain string for a step with no console command.
    manual_steps: list[str | ManualStep] = field(default_factory=list)
    # Where the replaced originals will be kept. Filled in by the app rather
    # than the adapter, which does not own the workspace layout. Shown in the
    # install dialog because a user whose game files are about to be replaced is
    # entitled to know where the originals went *before* agreeing, not only
    # after -- and because it is what makes a manual restore possible if this
    # app is ever gone.
    backup_root: Path | None = None
    # Whether the delivery route was a choice. Empty means it was: the UI may
    # then offer to switch. Non-empty is the reason it is fixed, and offering a
    # switch would be offering an install that cannot work.
    forced_reason: str = ""
    # Routes this adapter can be asked for, so the UI does not have to know.
    routes: list[dict[str, str]] = field(default_factory=list)
    # Whether this version can be written out as a server package, and if not,
    # why: {"available": bool, "reason": str}. None when the game has no such
    # thing, and the UI then offers none.
    server_export: dict[str, Any] | None = None
    # Maps this install will not load, when its route has a per-map limit
    # (IW5's mod folder): {"map", "name", "limit", "count", "unit", "measured",
    # "text"} each. The dialog shows them above the files, and the plan's
    # acknowledgement names them again.
    map_warnings: list[dict[str, Any]] = field(default_factory=list)

    def as_json(self) -> dict[str, Any]:
        replaces, installed = set(self.replaces), set(self.installed)
        files = [
            {"path": str(p), "bytes": len(b), "replaces": p in replaces, "built": False,
             "installed": p in installed}
            for p, b in self.writes.items()
        ]
        files += [
            {"path": str(p), "bytes": self.estimated_bytes, "replaces": p in replaces,
             "built": True, "installed": p in installed}
            for p in self.outputs
        ]
        return {
            "method": self.method,
            "description": self.description,
            "writes": files,
            "buildSteps": self.build_steps,
            "buildStepStages": self.build_step_stages,
            "warnings": self.warnings,
            "canInstall": self.blocked_reason is None,
            "blockedReason": self.blocked_reason,
            "acknowledgement": self.acknowledgement,
            "manualSteps": manual_steps_json(self.manual_steps),
            "backupRoot": str(self.backup_root) if self.backup_root else None,
            "replaceCount": len(replaces),
            "forcedReason": self.forced_reason,
            "routes": self.routes,
            "serverExport": self.server_export,
            "mapWarnings": self.map_warnings,
            "totalBytes": sum(len(b) for b in self.writes.values())
            + self.estimated_bytes * len(self.outputs),
        }


@dataclass(slots=True)
class ApplyResult:
    """What an install actually did."""

    method: str
    written: list[str] = field(default_factory=list)
    backups: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    manual_steps: list[str | ManualStep] = field(default_factory=list)
    # target path -> {"source", "sha256", "backup", "backupSha256"} for files
    # that an external launcher updater may revert and LAN launchers can restore.
    patched_files: dict[str, dict[str, str]] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        out = {
            "method": self.method,
            "written": self.written,
            "backups": self.backups,
            "warnings": self.warnings,
            "manualSteps": manual_steps_json(self.manual_steps),
        }
        if self.patched_files:
            out["patchedFiles"] = self.patched_files
        return out


@dataclass(slots=True)
class Paths:
    """Where a game lives on this machine."""

    install: Path | None = None
    storage: Path | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "install": str(self.install) if self.install else None,
            "storage": str(self.storage) if self.storage else None,
            "installExists": bool(self.install and self.install.exists()),
            "storageExists": bool(self.storage and self.storage.exists()),
        }


class ReadOnlyAdapter(RuntimeError):
    """An adapter of a read-only session was asked for something that unpacks or writes.

    Raised where an ordinary session would unpack the game's files again. The
    session that owns the adapter says what to do about it.
    """


class GameAdapter(ABC):
    """Read stock stats out of a game; write a mod back into it."""

    game_id: str
    display: str

    #: Whether this game is offered in the UI. ``False`` hides it from the game
    #: picker, the New mod dialog and Settings while leaving every line of the
    #: adapter registered and working -- ``App.games()`` is the only thing that
    #: reads it, and ``showUnreleasedGames`` in the workspace config turns the
    #: hidden ones back on without a code change. A game whose support is not
    #: finished has to be *absent* rather than merely rough: a picker entry that
    #: half works reads as a bug in the tool, not as an unfinished port.
    released: bool = True

    def __init__(self, paths: Paths, workspace: Path | None = None):
        self.paths = paths
        # Where caches and build scratch space live. Passed in rather than
        # rediscovered, so an adapter never disagrees with the app about it.
        self.workspace = Path(workspace) if workspace else Path.cwd()
        # Set by a read-only App on the adapters it hands out: such an adapter
        # makes no folder and copies no file. It can answer where things are
        # and what their fingerprint is, and nothing that has to write.
        self.read_only = False

    @property
    def cache_dir(self) -> Path:
        d = self.workspace / "cache" / self.game_id
        if not getattr(self, "read_only", False):
            d.mkdir(parents=True, exist_ok=True)
        return d

    # -- static description ----------------------------------------------

    @abstractmethod
    def schema(self) -> GameSchema:
        """Field/attachment definitions. Cheap; may be called per request."""

    # -- reading -----------------------------------------------------------

    @abstractmethod
    def import_stock(self, progress: "Progress | None" = None) -> dict[str, Weapon]:
        """Read the shipped game data and return it as masters + derived deltas.

        Implementations should parse every weapon variant the game defines, pick
        the attachment-free ones as masters, and call
        :meth:`Weapon.derive_deltas` so the caller gets an editable project
        rather than a flat dump of thousands of variants.
        """

    def stock_cache_key(self) -> str:
        """Fingerprint of the source files, so an import can be cached safely."""
        parts: list[str] = []
        for p in sorted(self.source_files()):
            try:
                st = p.stat()
                parts.append(f"{p}:{st.st_size}:{int(st.st_mtime)}")
            except OSError:
                parts.append(f"{p}:missing")
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]

    def categorise(self, name: str, master: Mapping[str, Any]) -> str:
        """Which sidebar group a weapon belongs in, or "" to leave it alone.

        Called on import *and* every time a project is opened. The category is
        a display classification derived from the weapon's own fields, never
        something the user edits, so a correction to the rules has to reach
        mods that were saved before it -- otherwise the riot shield stays
        filed under assault rifles in every version already on disk.
        """
        return ""

    def stock_proficiencies(self) -> dict[str, Any]:
        """Global modifier deltas the game ships. Empty for games without them.

        Returns ``{token: Delta}``. Black Ops has no equivalent; Modern Warfare 3
        returns its weapon proficiencies.
        """
        return {}

    def botcal_module(self) -> Any:
        """Return this game's bot calibration module, or ``None`` if unsupported."""
        return None

    @abstractmethod
    def source_files(self) -> Sequence[Path]:
        """Files ``import_stock`` reads. Used for cache keys and diagnostics."""

    # -- writing -----------------------------------------------------------

    @abstractmethod
    def plan(self, weapons: Mapping[str, Weapon], rules: AttachmentRules) -> ApplyPlan:
        """Work out what installing this mod would do. Must not touch the disk."""

    def apply(
        self,
        weapons: Mapping[str, Weapon],
        rules: AttachmentRules,
        backup_dir: Path,
    ) -> ApplyResult:
        """Install a mod, backing up anything it replaces.

        The default implementation is enough for every adapter that expresses
        itself as "write these files"; override only if a game needs something
        stranger.
        """
        p = self.plan(weapons, rules)
        result = ApplyResult(method=p.method, warnings=list(p.warnings),
                             manual_steps=list(p.manual_steps))
        backup_dir.mkdir(parents=True, exist_ok=True)
        for dest, data in p.writes.items():
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                safe = _flatten(dest)
                shutil.copy2(dest, backup_dir / safe)
                result.backups[str(dest)] = str(backup_dir / safe)
            dest.write_bytes(data)
            result.written.append(str(dest))
        return result

    def revert(self, written: Sequence[str], backups: Mapping[str, str]) -> list[str]:
        """Undo an install: restore backups, delete files we introduced."""
        restored: list[str] = []
        for dest in written:
            d = Path(dest)
            src = backups.get(dest)
            if src and Path(src).exists():
                shutil.copy2(src, d)
                restored.append(f"restored {dest}")
            elif d.exists():
                d.unlink()
                restored.append(f"removed {dest}")
        return restored

    # -- diagnostics --------------------------------------------------------

    def check(self) -> list[dict[str, Any]]:
        """Pre-flight: is this game usable on this machine, and why not."""
        out: list[dict[str, Any]] = []
        ok_install = bool(self.paths.install and self.paths.install.exists())
        out.append({
            "id": "install",
            "ok": ok_install,
            "label": "Game installation found",
            "detail": str(self.paths.install) if self.paths.install else "not configured",
        })
        ok_storage = bool(self.paths.storage and self.paths.storage.exists())
        out.append({
            "id": "storage",
            "ok": ok_storage,
            "label": "Plutonium storage folder found",
            "detail": str(self.paths.storage) if self.paths.storage else "not configured",
        })
        missing = [str(p) for p in self.source_files() if not p.exists()]
        out.append({
            "id": "sources",
            "ok": not missing,
            "label": "Stock weapon data readable",
            "detail": "; ".join(missing) if missing else "all source files present",
        })
        return out


class Progress:
    """Trivial progress sink so long imports can report to the UI."""

    def __init__(self) -> None:
        self.message = ""
        self.done = 0
        self.total = 0

    def update(self, message: str, done: int = 0, total: int = 0) -> None:
        self.message = message
        self.done = done
        self.total = total

    def as_json(self) -> dict[str, Any]:
        return {"message": self.message, "done": self.done, "total": self.total}


def _flatten(path: Path) -> str:
    """A filesystem-safe backup filename that still shows where it came from."""
    s = str(path).replace(":", "").replace("\\", "__").replace("/", "__")
    return s.lstrip("_")


_REGISTRY: dict[str, type[GameAdapter]] = {}


def register(cls: type[GameAdapter]) -> type[GameAdapter]:
    _REGISTRY[cls.game_id] = cls
    return cls


def adapter_types() -> dict[str, type[GameAdapter]]:
    return dict(_REGISTRY)

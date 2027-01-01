"""Application state: the open project, and the operations the UI performs on it.

The server is a thin HTTP shell over this class. Keeping the logic here means
the whole tool is drivable from a Python REPL or a test without a browser.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import math
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .config import Config
from .games.base import ApplyPlan, GameAdapter, GameSchema, adapter_types
from .journal import Journal
from .model import (AttachmentRules, Composed, Delta, Op, StatChange, Weapon,
                    parse_variant, variant_name)
from .modstore import Installed, Mod, ModStore, ModVersion, _now


#: Bumped whenever the import logic changes shape -- new categories, mirror
#: linking, different field classification. The on-disk parse cache is keyed on
#: the game files, which do not change when *we* do, so without this a code
#: change would silently keep serving the old interpretation.
IMPORT_CACHE_VERSION = 8


class SessionError(RuntimeError):
    """Something the user can fix, phrased for the UI."""


#: An install route as the receipt names it.
_ROUTE_WORDS = {"core_patch": "core patch", "mod_folder": "mod folder"}

#: Written inside Plutonium's storage/<game>/ folder on install and removed on
#: uninstall so a fresh workspace can detect an active install (especially a
#: core patch that replaced common_mp.ff and patch_mp.ff).
INSTALL_RECEIPT_NAME = ".weaponlab-installed.json"


class InstallProgress:
    """Thread-safe status for the one install allowed at a time.

    Besides the latest state, every report of a run is kept as a numbered
    event. The page polls every 200 ms, and a build posts several messages
    inside one poll, so reading only the latest message lost most of them;
    ``as_json(since=n)`` hands over everything after event ``n``. The numbers
    run on across installs, so a page that noted the last one before starting
    a run can never be handed the previous run's events.
    """

    #: Events kept per run: a core patch reports about fifty.
    MAX_EVENTS = 500

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state = "idle"
        self.message = ""
        self.done = 0
        self.total = 10
        self.error = ""
        # destination -> what happened to it: kept, wrote, failed, back, removed
        self.files: dict[str, str] = {}
        self.events: list[dict[str, Any]] = []
        self._seq = 0
        self._t0 = time.monotonic()

    def _event(self, kind: str, text: str, sub: str = "", **extra: Any) -> None:
        """Log one report. The caller holds the lock."""
        self._seq += 1
        self.events.append({"n": self._seq, "kind": kind, "text": text, "sub": sub,
                            "done": self.done, "total": self.total,
                            "t": round(time.monotonic() - self._t0, 2), **extra})
        if len(self.events) > self.MAX_EVENTS:
            del self.events[0]

    def begin(self) -> bool:
        with self._lock:
            if self.state == "running":
                return False
            self.state = "running"
            self.message = "Checking the install plan…"
            self.done = 0
            self.total = 10
            self.error = ""
            self.files = {}
            self.events = []
            self._t0 = time.monotonic()
            self._event("step", self.message)
            return True

    def file(self, path: str, state: str, sub: str = "") -> None:
        """One target's fate so far, as the adapter reaches it. The same fate
        again with nothing new to say is not a new event."""
        with self._lock:
            if self.files.get(str(path)) == state and not sub:
                return
            self.files[str(path)] = state
            self._event("file", state, sub, path=str(path))

    def note(self, text: str, sub: str = "") -> None:
        """A detail of the current step: a check passed, a file staged, the
        previous installation's files going back. Moves no counter."""
        with self._lock:
            self._event("note", text, sub)

    def update(self, message: str, done: int = 0, total: int = 10, sub: str = "") -> None:
        with self._lock:
            self.message = message
            self.done = done
            self.total = total
            self._event("step", message, sub)

    def finish(self) -> None:
        with self._lock:
            self.state = "complete"
            self.message = "Installation complete"
            self.done = self.total
            self._event("done", self.message)

    def fail(self, error: str) -> None:
        with self._lock:
            self.state = "error"
            self.message = "Installation stopped"
            self.error = error
            self._event("fail", error)

    def as_json(self, since: int | None = None) -> dict[str, Any]:
        with self._lock:
            out = {
                "state": self.state,
                "message": self.message,
                "done": self.done,
                "total": self.total,
                "error": self.error,
                "files": dict(self.files),
                "seq": self._seq,
            }
            if since is not None:
                out["events"] = [dict(e) for e in self.events if e["n"] > since]
            return out


def _file_sha256(path: Path) -> bytes:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").digest()


@dataclass(slots=True)
class OpenProject:
    """The mod currently being edited, held in memory until saved."""

    mod_id: str
    game: str
    base_version: int | None
    weapons: dict[str, Weapon]
    rules: AttachmentRules
    #: Global modifiers that are not attachments: MW3's weapon proficiencies.
    #: They are project-wide rather than per-weapon, because that is what they
    #: are in the game -- perks, not assets bolted to one gun.
    proficiencies: dict[str, Delta] = field(default_factory=dict)
    #: Mod-wide bot hints. Today just ``classWeights`` -- a per-weaponclass
    #: pick-weight default that individual weapons inherit from unless they
    #: carry their own.
    bot: dict[str, Any] = field(default_factory=dict)
    dirty: bool = False

    def weapon(self, name: str) -> Weapon:
        w = self.weapons.get(name)
        if w is None:
            raise SessionError(f"no weapon named {name!r} in this mod")
        return w


class ReadOnlyWorkspace(SessionError):
    """A read-only session was asked for something only a writing one can do."""


class App:
    """Everything the UI can do, in one object."""

    def __init__(self, workspace: str | Path, *, read_only: bool = False):
        """``read_only`` is for a READER of a workspace -- ``tools/check.py``.

        Such a session makes no folder, saves no settings and writes no cache:
        it can open what is there and read stock from the parse the workspace
        already holds (``import_stock``), and says so when it holds none. It is
        not a sandbox around every method of this class; it covers what a
        reader calls, and ``read_only_problems`` holds it to that by listing a
        workspace before and after.
        """
        self.read_only = read_only
        self.config = Config.load(workspace, read_only=read_only)
        self.store = ModStore(self.config.workspace, read_only=read_only)
        # Every edit is appended here the moment it happens, so a killed
        # process -- a closed console, a crash -- costs nothing.
        self.journal = Journal(self.config.workspace / "autosave")
        self.project: OpenProject | None = None
        self._lock = threading.RLock()
        self._busy_lock = threading.Lock()
        self._schemas: dict[str, GameSchema] = {}
        self._import_cache: dict[str, tuple[str, dict[str, Weapon]]] = {}
        #: ((mod, version), weapons, proficiencies) for the version the open
        #: session started from -- see :meth:`baseline`. Keyed on the version
        #: number, so saving invalidates it by simply moving on.
        self._base_cache: tuple[tuple[str, int], dict[str, Weapon],
                                dict[str, Delta]] | None = None
        #: ((mod, version), bot_dict) for baseline_bot("session").
        self._base_bot_cache: tuple[tuple[str, int], dict[str, Any]] | None = None
        #: ((mod, older, newer), summary) -- see :meth:`version_changes`.
        self._version_changes_cache: tuple[tuple[str, int, int], dict[str, Any]] | None = None
        self.install_progress = InstallProgress()
        # game id -> weaponart.ModelLibrary, made the first time a scope asks.
        self._model_libraries: dict[str, Any] = {}
        #: Sentences for the user about an edit that reached further than the
        #: gun it was made on -- a setting one attachment shares across every
        #: gun that takes it. Handed out once, with the response to the request
        #: that caused them (:meth:`take_notices`).
        self._notices: list[str] = []

    def take_notices(self) -> list[str]:
        with self._lock:
            out, self._notices = self._notices, []
            return out

    # -- games ------------------------------------------------------------

    def adapter(self, game_id: str) -> GameAdapter:
        types = adapter_types()
        cls = types.get(game_id)
        if cls is None:
            raise SessionError(
                f"no adapter for game {game_id!r} (have: {', '.join(sorted(types)) or 'none'})"
            )
        a = cls(self.config.paths.get(game_id) or _empty_paths(),
                self.config.workspace)
        a.read_only = self.read_only
        return a

    def _adapter_for(self, game_id: str, mod_id: str) -> GameAdapter:
        """An adapter that knows which mod it is installing, so the mod folder
        in the game is named after the mod rather than something generic."""
        a = self.adapter(game_id)
        if hasattr(a, "mod_slug"):
            a.mod_slug = mod_id
        # The delivery route, when the user has asked for one. Set on the
        # instance rather than passed to plan(), because plan()'s signature is
        # the adapter contract and this is an IW5 preference -- the same reason
        # mod_slug arrives this way.
        if hasattr(a, "prefer_core_patch"):
            a.prefer_core_patch = self.config.prefer_core_patch
        return a

    def games(self) -> list[dict[str, Any]]:
        """Every game the UI may offer, newest-supported first.

        A game whose adapter is not ``released`` is left out entirely rather
        than greyed out, so a release cannot show a picker entry it does not
        support. Nothing about that game is deleted: its mods stay on disk, its
        adapter stays registered, and ``showUnreleasedGames`` brings it back.
        """
        out = []
        for game_id, cls in sorted(adapter_types().items()):
            if not getattr(cls, "released", True) and not self.config.show_unreleased_games:
                continue
            paths = self.config.paths.get(game_id) or _empty_paths()
            a = cls(paths, self.config.workspace)
            out.append({
                "id": game_id,
                "display": a.display,
                "paths": paths.as_json(),
                "checks": a.check(),
                "installed": self._installed_json(game_id),
                "externalInstall": self._external_install(game_id),
                "detectedMods": self.detected_mods(game_id),
                "stockSource": self.stock_source(game_id),
                "hasBotcal": a.botcal_module() is not None,
            })
        return out

    def _install_receipt_path(self, game_id: str) -> Path | None:
        paths = self.config.paths.get(game_id)
        if not paths or not paths.storage:
            return None
        return paths.storage / INSTALL_RECEIPT_NAME

    def _write_install_receipt(self, entry: Installed) -> None:
        receipt = self._install_receipt_path(entry.game)
        if receipt is None:
            return
        try:
            mod_name = self.store.get_mod(entry.mod_id).name
        except KeyError:
            mod_name = None
        backups = [str(Path(p).parent) for p in entry.backups.values()]
        payload = {
            "game": entry.game,
            "modId": entry.mod_id,
            "modName": mod_name,
            "version": entry.version,
            "label": entry.label,
            "method": entry.method,
            "installedAt": entry.installed_at,
            "workspace": str(self.config.workspace),
            "backupDir": backups[0] if backups else None,
        }
        if entry.patched_files:
            payload["patchedFiles"] = entry.patched_files
        try:
            from .modstore import atomic_write_text

            atomic_write_text(receipt, json.dumps(payload, indent=2) + "\n")
        except OSError:
            pass

    def _remove_install_receipt(self, game_id: str) -> None:
        receipt = self._install_receipt_path(game_id)
        if receipt is None:
            return
        try:
            receipt.unlink()
        except OSError:
            pass

    def _external_install(self, game_id: str) -> dict[str, Any] | None:
        """Detect a Weapon Lab install made from another workspace.

        Only runs when this workspace's own install ledger has no record for
        ``game_id``. Checks ``storage/<game>/.weaponlab-installed.json`` first,
        then falls back to legacy Weapon Lab markers (``weaponlab.cfg`` and
        ``scripts/mp/weaponlab_perks.gsc``). Never walks storage or touches
        ``storage/demonware``.
        """
        if self.store.get_installed(game_id) is not None:
            return None
        paths = self.config.paths.get(game_id)
        if not paths or not paths.storage or not paths.storage.is_dir():
            return None
        receipt = paths.storage / INSTALL_RECEIPT_NAME
        if receipt.is_file():
            try:
                raw = json.loads(receipt.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                raw = None
            if isinstance(raw, Mapping):
                method = str(raw.get("method") or "unknown")
                is_core = method == "core_patch"
                return {
                    "source": "receipt",
                    "receiptPath": str(receipt),
                    "game": str(raw.get("game") or game_id),
                    "modId": raw.get("modId"),
                    "modName": raw.get("modName"),
                    "version": raw.get("version"),
                    "label": str(raw.get("label") or ""),
                    "method": method,
                    "installedAt": str(raw.get("installedAt") or ""),
                    "workspace": raw.get("workspace"),
                    "backupDir": raw.get("backupDir"),
                    "corePatch": is_core,
                    "possibleCorePatch": is_core,
                    "markers": [str(receipt)],
                }
        cfg_marker = paths.storage / "weaponlab.cfg"
        gsc_marker = paths.storage / "scripts" / "mp" / "weaponlab_perks.gsc"
        markers: list[str] = []
        if receipt.is_file():
            markers.append(str(receipt))
        if cfg_marker.is_file():
            markers.append(str(cfg_marker))
        if gsc_marker.is_file():
            markers.append(str(gsc_marker))
        if not markers:
            return None
        has_root_cfg = cfg_marker.is_file()
        return {
            "source": "legacy",
            "receiptPath": None,
            "game": game_id,
            "modId": None,
            "modName": None,
            "version": None,
            "label": "",
            "method": "core_patch" if has_root_cfg else "unknown",
            "installedAt": "",
            "workspace": None,
            "backupDir": None,
            "corePatch": has_root_cfg,
            "possibleCorePatch": True,
            "markers": markers,
        }

    def detected_mods(self, game_id: str) -> list[dict[str, Any]]:
        """Built fastfile mods found in Plutonium's ``storage/<game>/mods/*/mod.ff``.

        Lists only ``mods/`` directly; never walks the rest of Plutonium
        storage and never touches ``storage/demonware``.
        """
        paths = self.config.paths.get(game_id)
        if not paths or not paths.storage:
            return []
        mods_root = paths.storage / "mods"
        if not mods_root.is_dir():
            return []
        found: list[dict[str, Any]] = []
        try:
            entries = sorted(mods_root.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            return []
        for entry in entries:
            if not entry.is_dir():
                continue
            ff = entry / "mod.ff"
            try:
                if not ff.is_file():
                    continue
                st = ff.stat()
            except OSError:
                continue
            found.append({
                "name": entry.name,
                "path": str(ff),
                "size": st.st_size,
                "mtime": int(st.st_mtime),
            })
        return found

    def _installed_json(self, game_id: str) -> dict[str, Any] | None:
        """The install record, with the things only the store can supply.

        The record itself holds a *version* label ("ksg buff") and a mod id, so
        anything rendered from it alone names the version and never the mod --
        which made Settings offer to uninstall "ksg buff" with no clue which mod
        that was. The mod's display name is resolved here, and the backup folder
        is named because restoring by hand is the one thing a user might have to
        do without this app.
        """
        entry = self.store.get_installed(game_id)
        if entry is None:
            return None
        d = entry.as_json()
        try:
            d["modName"] = self.store.get_mod(entry.mod_id).name
        except KeyError:
            # The mod was deleted from the workspace while still installed. The
            # files are still out there, so say so rather than hiding the entry.
            d["modName"] = None
        backups = [str(Path(p).parent) for p in entry.backups.values()]
        d["backupDir"] = backups[0] if backups else None
        if game_id == "iw5" and entry.method == "core_patch":
            pluto_status = self.plutonium_patch_status(game_id)
            if pluto_status is not None:
                d["plutoniumPatch"] = pluto_status
        return d

    def plutonium_patch_status(self, game_id: str = "iw5") -> dict[str, Any] | None:
        """Read-only check whether Plutonium's launcher reverted ``plutonium_common_mp.ff``."""
        if game_id != "iw5":
            return None
        entry = self.store.get_installed(game_id)
        if entry is None or entry.method != "core_patch":
            return None
        from .games.iw5 import zonepeek

        return zonepeek.inspect_plutonium_patch(
            entry=entry.as_json(),
            workspace=self.config.workspace,
        )

    def reapply_plutonium_patch(
        self,
        game_id: str = "iw5",
        *,
        allow_running_skip: bool = False,
    ) -> dict[str, Any] | None:
        """Re-apply the saved patched ``plutonium_common_mp.ff`` if Plutonium reverted it.

        Only overwrites when the live file matches the exact backed-up stock hash
        and no IW5 process is running.
        """
        if game_id != "iw5" or self.read_only:
            return self.plutonium_patch_status(game_id)
        entry = self.store.get_installed(game_id)
        if entry is None or entry.method != "core_patch":
            return None
        from .games.iw5 import gameconsole, zonepeek

        status = zonepeek.inspect_plutonium_patch(
            entry=entry.as_json(),
            workspace=self.config.workspace,
        )
        if status is None or status["state"] != "reverted":
            return status

        instances = [
            inst for inst in gameconsole.list_instances()
            if not inst.game or inst.game.lower().startswith("iw5")
        ]
        if instances:
            if allow_running_skip:
                return status
            raise SessionError(
                "Close every MW3 client and dedicated server before re-applying "
                "plutonium_common_mp.ff."
            )
        try:
            return zonepeek.ensure_plutonium_patch(
                entry=entry.as_json(),
                workspace=self.config.workspace,
            )
        except zonepeek.ZoneError as exc:
            raise SessionError(str(exc)) from exc

    def stock_source(self, game_id: str) -> dict[str, Any]:
        """Where "the stock game values" are read from right now.

        A core-patch install replaces both MP zones, so once one is live the
        files on disk are *this app's* and importing them as stock
        would quietly redefine a mod as its own output. The adapter already
        prefers the hash-verified backups (``_stock_zone_source``); this reports
        which files it settled on so the New mod dialog can show it instead of
        asking the user to trust it.

        When another workspace installed a core patch (detected via the on-disk
        receipt or legacy markers), this flags it explicitly so a fresh
        workspace never silently treats patched zones as stock.
        """
        try:
            a = self.adapter(game_id)
            files = [Path(p) for p in a.source_files()]
        except Exception as exc:  # noqa: BLE001 - a bad path is an answer here
            return {"ok": False, "files": [], "detail": str(exc), "fromBackup": False,
                    "externalCorePatch": False, "externalWarning": None, "backupDir": None}
        missing = [str(p) for p in files if not p.exists()]
        entry = self.store.get_installed(game_id)
        from_backup = bool(entry and entry.method == "core_patch")
        ext = self._external_install(game_id)
        ext_core = bool(ext and ext.get("corePatch"))
        ext_possible = bool(ext and ext.get("possibleCorePatch"))
        ext_warning: str | None = None
        ext_backup: str | None = ext.get("backupDir") if ext else None
        if ext and (ext_core or ext_possible):
            who = ext.get("modName") or ext.get("modId") or "an external mod"
            if ext.get("version") is not None:
                who = f"{who} v{ext['version']}"
            ws_note = f" from {ext['workspace']}" if ext.get("workspace") else ""
            bk_note = f" Original backups are in {ext_backup}." if ext_backup else ""
            if ext_core and ext.get("source") == "receipt":
                ext_warning = (
                    f"External Weapon Lab core patch active ({who}{ws_note}): "
                    "common_mp.ff and patch_mp.ff are modified, not stock."
                    + bk_note
                    + " Restore the retail backups or uninstall from that workspace before importing stock."
                )
            elif ext_core:
                ext_warning = (
                    "External Weapon Lab core patch detected (weaponlab.cfg in Plutonium storage): "
                    "common_mp.ff and patch_mp.ff may be modified, not stock. "
                    "Restore your retail backups or uninstall from the original workspace before importing stock."
                )
            else:
                ext_warning = (
                    "Legacy Weapon Lab files detected in Plutonium storage "
                    "(scripts/mp/weaponlab_perks.gsc). If a core patch was installed from "
                    "another workspace, common_mp.ff and patch_mp.ff may be modified rather than stock."
                )
        return {
            "ok": not missing and not ext_core,
            "files": [str(p) for p in files],
            "missing": missing,
            "fromBackup": from_backup,
            "externalCorePatch": ext_core,
            "externalWarning": ext_warning,
            "backupDir": ext_backup,
            "detail": (
                "; ".join(missing) if missing
                else ext_warning if ext_warning
                else "read from the backup taken before the patch was installed"
                if from_backup else "read from the game's own files"
            ),
        }

    def schema(self, game_id: str) -> GameSchema:
        s = self._schemas.get(game_id)
        if s is None:
            s = self._schemas[game_id] = self.adapter(game_id).schema()
        return s

    # -- import -----------------------------------------------------------

    def import_stock(self, game_id: str, *, force: bool = False) -> dict[str, Weapon]:
        """Read the shipped weapon table, memoised on the source files' fingerprint."""
        from .modstore import atomic_write_text

        a = self.adapter(game_id)
        key = f"{a.stock_cache_key()}-v{IMPORT_CACHE_VERSION}"
        with self._lock:
            cached = self._import_cache.get(game_id)
            if cached and cached[0] == key and not force:
                return _clone_weapons(cached[1])

        disk = self.config.workspace / "cache" / f"{game_id}-{key}.json"
        if disk.exists() and not force:
            raw = json.loads(disk.read_text("utf-8"))
            weapons = {k: Weapon.from_json(v) for k, v in raw["weapons"].items()}
        else:
            if self.read_only:
                raise ReadOnlyWorkspace(
                    f"the workspace at {self.config.workspace} holds no parse of the stock "
                    f"weapons for the game files as they are now ({disk.name}), and a "
                    "read-only session does not import. Open that workspace in Weapon Lab "
                    "once, or point at a spare that has been read once.")
            weapons = a.import_stock()
            atomic_write_text(
                disk,
                json.dumps({"key": key, "weapons": {k: w.as_json() for k, w in weapons.items()}}),
            )
        self._recategorise(game_id, weapons)
        with self._lock:
            self._import_cache[game_id] = (key, weapons)
            return _clone_weapons(weapons)

    def _recategorise(self, game_id: str, weapons: Mapping[str, Weapon]) -> None:
        """Re-derive every weapon's sidebar group from its own fields.

        The category is classification, not user data, so it is recomputed on
        the way in rather than trusted from disk: a mod saved before a fix to
        the rules -- or a parse cache written before it -- would otherwise keep
        filing the riot shields under assault rifles forever.
        """
        a = self.adapter(game_id)
        for w in weapons.values():
            cat = a.categorise(w.name, w.master)
            if cat:
                w.category = cat

    # -- weapon models, for the Field Unit scope ------------------------------

    def _model_library(self, game_id: str) -> Any:
        from .games.iw5 import weaponart
        lib = self._model_libraries.get(game_id)
        if lib is None:
            lib = self._model_libraries[game_id] = weaponart.ModelLibrary(
                self.adapter(game_id).cache_dir)
        return lib

    def weapon_art(self, game_id: str, name: str, *, variant: str | None = None,
                   retry: bool = False) -> dict[str, Any]:
        """What a scope draws for one weapon, or why it cannot draw it yet.

        The first ask on a machine starts the model extraction in the
        background (weaponart.py) and answers "extracting"; the scope polls
        :meth:`weapon_art_status` and asks again. Always from the stock zone:
        the models are the game's, and an installed core patch changes none.
        """
        if game_id not in ("iw5", "t4"):
            return {"state": "unsupported", "reason": "Models are read for Modern Warfare 3 and World at War."}
        a = self.adapter(game_id)
        zone = next((z for z in a.source_files() if z.name == "common_mp.ff"), None)
        if zone is None or not zone.exists():
            return {"state": "no-game",
                    "reason": f"Set the {a.display} folder in Settings to draw its weapons."}
        lib = self._model_library(game_id)
        if game_id == "t4":
            from .games.t4 import weaponart as t4_art
            running = lib.start(
                zone, lambda: t4_art.wanted_models(self.import_stock(game_id)), retry=retry)
            status = lib.status()
            if running:
                return {**status, "state": "extracting"}
            if status.get("state") == "error":
                return status
            weapon = self.import_stock(game_id).get(name)
            if weapon is None:
                raise KeyError(f"no stock weapon {name!r}")
            return t4_art.plan(weapon, lib, variant=variant)
        from .games.iw5 import weaponart
        extras: list[Path] = []
        try:
            wrapped_pluto = a._wrapped_plutonium_common()
            if wrapped_pluto is not None:
                extras.append(wrapped_pluto)
        except Exception:  # noqa: BLE001 - never block stock model extraction
            pass
        running = lib.start(
            zone, lambda: weaponart.wanted_models(self.import_stock(game_id), a._attachments()),
            extra_zones=extras, retry=retry)
        status = lib.status()
        if running:
            return {**status, "state": "extracting"}
        if status.get("state") == "error":
            return status
        weapon = self.import_stock(game_id).get(name)
        if weapon is None:
            raise KeyError(f"no stock weapon {name!r}")
        return weaponart.plan(weapon, a._attachments(), lib)

    def weapon_art_status(self, game_id: str) -> dict[str, Any]:
        return self._model_library(game_id).status()

    def figure_art(self, game_id: str, *, retry: bool = False) -> dict[str, Any]:
        """The soldier the hipfire charts measure against (weaponart.FigureLibrary),
        or where getting him stands. Read from a map's zone in the game's own
        zone folder -- not beside the stock common_mp the weapons come from,
        which is a backup copy wherever a core patch is installed, with no
        maps beside it."""
        if game_id != "iw5":
            return {"state": "unsupported", "reason": "Only Modern Warfare 3 models are read."}
        from .games.iw5 import weaponart
        a = self.adapter(game_id)
        try:
            zone_dir = a.zone_dir()
        except Exception:  # noqa: BLE001 - no game folder set is the same answer
            zone_dir = None
        if zone_dir is None or not zone_dir.is_dir():
            return {"state": "no-game", "reason": "Set the Modern Warfare 3 folder in Settings."}
        key = game_id + ":figure"
        lib = self._model_libraries.get(key)
        if lib is None:
            lib = self._model_libraries[key] = weaponart.FigureLibrary(a.cache_dir)
        return lib.get(zone_dir, retry=retry)

    def weapon_model(self, game_id: str, model: str) -> dict[str, Any]:
        data = self._model_library(game_id).model(model)
        if data is None:
            raise KeyError(f"no extracted model {model!r}")
        return data

    def weapon_fire_anim(self, game_id: str, anim: str) -> dict[str, Any]:
        """Extracted tag_weapon fire-animation curve for an xanim name, if available."""
        if game_id not in ("iw5", "t4"):
            return {"name": anim, "anim": None}
        lib = self._model_library(game_id)
        return {"name": anim, "anim": lib.fire_anim(anim)}

    # -- mods -------------------------------------------------------------

    def list_mods(self, game_id: str | None = None) -> list[dict[str, Any]]:
        out = []
        for m in self.store.list_mods(game_id):
            d = m.as_json()
            inst = self.store.get_installed(m.game)
            d["installedVersion"] = inst.version if inst and inst.mod_id == m.mod_id else None
            # The folder so it can be revealed, and the open flag so the manage
            # dialog can refuse to delete the mod under the user's own session.
            d["folder"] = str(m.root) if m.root else None
            d["isOpen"] = bool(self.project and self.project.mod_id == m.mod_id)
            out.append(d)
        return out

    def create_mod(self, name: str, game_id: str, description: str = "",
                   from_stock: bool = True) -> Mod:
        if not game_id:
            raise SessionError("no game selected for the new mod")
        adapter = self.adapter(game_id)
        weapons = self.import_stock(game_id) if from_stock else {}
        profs = adapter.stock_proficiencies() if from_stock else {}
        mod = self.store.create_mod(name, game_id, description)
        self.store.save_version(mod.mod_id, weapons, self.schema(game_id).rules,
                                "stock", note="Imported unmodified from the game files.",
                                proficiencies=profs)
        return self.store.get_mod(mod.mod_id)

    def delete_mod(self, mod_id: str) -> dict[str, Any]:
        """Delete a mod and its whole history.

        Closes the session first when it is the open one: leaving a project
        pointed at a folder that no longer exists turns every later save into a
        traceback. The store refuses outright while the mod is installed, which
        stays -- the files in the game would then have no record to restore
        from.
        """
        mod = self.store.get_mod(mod_id)          # raises KeyError if unknown
        name, versions = mod.name, len(mod.versions)
        if self.project and self.project.mod_id == mod_id:
            self.close_mod()
        self.store.delete_mod(mod_id)
        self.journal.discard(mod_id)
        return {"ok": True, "name": name, "versions": versions}

    def rename_mod(self, mod_id: str, *, name: str | None = None,
                   description: str | None = None) -> dict[str, Any]:
        """Rename a mod, or edit its description.

        The mod *id* deliberately does not follow. It is the folder name on
        disk, it is what the install ledger and every backup path point at, and
        it is the Plutonium mod folder the game loads by name -- renaming it
        under a live install would orphan all three. The name is what the UI
        shows everywhere, so the rename is real where it is visible.
        """
        clean = None if name is None else str(name).strip()
        if name is not None and not clean:
            raise SessionError("A mod needs a name.")
        mod = self.store.rename_mod(mod_id, name=clean, description=description)
        return mod.as_json()

    # -- bringing a mod in from outside ------------------------------------

    def inspect_import(self, source: str) -> dict[str, Any]:
        """Say what a path is, before importing any of it.

        Separate from the import so the dialog can show what it found and be
        refused early: "that is a Black Ops mod" is a sentence, and half an
        imported workspace entry is not.
        """
        from . import modimport

        try:
            found = modimport.inspect(source)
        except modimport.ImportError_ as exc:
            raise SessionError(str(exc)) from exc
        d = found.as_json()
        known = {g["id"] for g in self.games()}
        if found.game and found.game not in known:
            d["problems"] = [
                f"This mod is for {found.game}, which this release does not support."
            ] + d["problems"]
            d["importable"] = False
        else:
            d["importable"] = True
        return d

    #: Where a file chosen in the browser lands before it is inspected.
    #:
    #: A file picker hands over *bytes*, never a path: the browser will not tell
    #: a page where a file came from, and that is not something to work around.
    #: So the bytes are written here and everything downstream carries on
    #: working in paths, which is also what the typed-path route gives it.
    IMPORT_STAGING = "import-staging"

    def staging_dir(self) -> Path:
        d = self.config.workspace / "cache" / self.IMPORT_STAGING
        d.mkdir(parents=True, exist_ok=True)
        return d

    def stage_import(self, filename: str, data: bytes) -> dict[str, Any]:
        """Put an uploaded file somewhere the importer can read it.

        One at a time: the directory is emptied first, so a picked-then-changed
        -my-mind file does not sit in the workspace forever. The name is reduced
        to its last component before use -- a browser sends the name the user
        sees, but nothing stops a crafted request sending ``../../mod.json``.
        """
        safe = Path(str(filename or "upload")).name.strip() or "upload"
        if not safe or safe in (".", ".."):
            raise SessionError("That file has no usable name.")
        self.clear_staging()
        dest = self.staging_dir() / safe
        dest.write_bytes(data)
        return {"path": str(dest), "name": safe, "bytes": len(data)}

    def clear_staging(self) -> None:
        """Empty the staging folder. Never raises: it is housekeeping."""
        d = self.config.workspace / "cache" / self.IMPORT_STAGING
        if not d.is_dir():
            return
        for f in d.iterdir():
            try:
                if f.is_file():
                    f.unlink()
                else:
                    shutil.rmtree(f, ignore_errors=True)
            except OSError:
                pass

    def import_mod(self, source: str, *, name: str | None = None,
                   game_id: str | None = None) -> dict[str, Any]:
        """Copy an outside mod into this workspace as a new mod.

        Always a new mod with a new id, never a merge into an existing one: the
        source's own id is a slug of its name, two people who both called theirs
        "Balance Pass" produce the same slug, and adopting it would overwrite a
        history with no way back.
        """
        from . import modimport

        try:
            found = modimport.inspect(source)
            if found.kind == "weaponlab":
                mod = modimport.import_weaponlab(found, self.store, name=name)
                result = {"mod": mod.as_json(), "kind": "weaponlab",
                          "versions": len(mod.versions), "problems": found.problems,
                          "note": f"Imported {len(mod.versions)} version"
                                  f"{'' if len(mod.versions) == 1 else 's'}."}
            else:
                result = self._import_fastfile(found, name=name, game_id=game_id)
        except modimport.ImportError_ as exc:
            raise SessionError(str(exc)) from exc
        # The staged upload has been copied into the mod by now, so the second
        # copy is dead weight -- and a 17 MB fastfile left in the cache after
        # every import adds up quietly.
        self.clear_staging()
        return result

    def _import_fastfile(self, found: Any, *, name: str | None,
                         game_id: str | None) -> dict[str, Any]:
        """Recover a mod from a built fastfile, and say what could not be.

        There is no history in a ``mod.ff`` and no statement of intent -- it is
        the output of an install. So this reads the weapons back out, compares
        each with the stock file of the same name, and lands the differences as
        one saved version on top of a stock import. Everything that could not be
        turned into an edit is carried into the result rather than dropped,
        because a silent partial import of somebody's mod is worse than a
        refusal.
        """
        from . import modimport

        game = game_id or (self.project.game if self.project is not None else "iw5")
        a = self.adapter(game)
        if not hasattr(a, "_stock_files"):
            raise SessionError(
                f"Reading a built fastfile back is not supported for {a.display}.")
        # Stock first: this is what unpacks the game's weapon files, and reading
        # `_stock_files()` before it means a workspace that has never imported
        # is told there is nothing to compare against -- on the one path where
        # the comparison is the whole operation.
        stock_weapons = self.import_stock(game)
        stock_files = a._stock_files()          # noqa: SLF001 - adapter internals
        if not stock_files:
            raise SessionError(
                "The stock weapon files could not be unpacked, so there is nothing "
                "to compare the fastfile against. Check the game folder in Settings.")
        types = {f.name: f.type for f in self.schema(game).fields}
        edits, problems = modimport.read_fastfile_edits(
            Path(found.path), stock_files, types)

        edited_weapons = _clone_weapons(stock_weapons)
        fields, skipped = modimport.apply_fastfile_edits(edited_weapons, edits)
        if skipped:
            problems.append(
                f"{len(skipped)} weapon(s) the fastfile changes are not in this "
                f"game's weapon table, so their edits were not imported: "
                + ", ".join(skipped[:6]) + ("…" if len(skipped) > 6 else ""))
        mod = self.store.create_mod(name or found.name, game, found.detail)
        profs = a.stock_proficiencies()
        self.store.save_version(
            mod.mod_id, stock_weapons, self.schema(game).rules, "stock",
            note="Imported unmodified from the game files.", proficiencies=profs)
        if fields:
            self.store.save_version(
                mod.mod_id, edited_weapons, self.schema(game).rules, "imported",
                note=f"Recovered from {Path(found.path).name}: {fields} field(s) "
                     f"across {len(edits)} weapon(s).",
                proficiencies=profs)
        saved_mod = self.store.get_mod(mod.mod_id)
        return {
            "mod": saved_mod.as_json(),
            "kind": "fastfile",
            "versions": len(saved_mod.versions),
            "problems": problems,
            "note": (f"Recovered {fields} changed field"
                     f"{'' if fields == 1 else 's'} across {len(edits)} weapon"
                     f"{'' if len(edits) == 1 else 's'}."
                     if fields else
                     "Nothing in that fastfile differs from the stock weapons, so "
                     "the new mod is a plain stock import."),
        }

    # -- showing a folder to the user ---------------------------------------

    #: Everything a reveal is allowed to open. A file manager launched on an
    #: arbitrary path is an arbitrary-path opener with a friendly name, and this
    #: server answers to anything that can reach the port.
    def _reveal_roots(self) -> list[Path]:
        roots = [self.config.workspace]
        for paths in self.config.paths.values():
            for p in (paths.install, paths.storage):
                if p:
                    roots.append(p)
        return roots

    def reveal(self, path: str) -> dict[str, Any]:
        """Open a folder in the system file manager.

        Restricted to the workspace and the configured game folders: the UI
        never asks to reveal anything else, and an unrestricted version of this
        would turn a local web page into a way to open any directory on the
        machine.
        """
        import subprocess
        import sys

        p = Path(str(path)).expanduser()
        try:
            resolved = p.resolve()
        except OSError as exc:
            raise SessionError(f"Cannot resolve {p}: {exc}") from exc
        if not any(_is_within(resolved, root) for root in self._reveal_roots()):
            raise SessionError(
                "That folder is outside the workspace and the configured game "
                "folders, so it is not opened from here.")
        if not resolved.exists():
            raise SessionError(f"{resolved} does not exist.")
        target = resolved if resolved.is_dir() else resolved.parent
        try:
            if sys.platform == "win32":
                # explorer returns 1 even when it succeeds, so the return code
                # says nothing and is deliberately not checked.
                subprocess.Popen(["explorer", str(resolved if resolved.is_dir()
                                                  else resolved.parent)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except OSError as exc:
            raise SessionError(f"Could not open a file manager: {exc}") from exc
        return {"ok": True, "path": str(target)}

    def _hydrate(self, game_id: str, weapons: dict[str, Weapon],
                 notices: list[str] | None = None) -> None:
        """Bring a saved version's weapons up to what the importer reads today.

        Saved versions are immutable snapshots, but the game's stock catalog
        can become more complete as import support improves. Let an adapter
        project newly discovered stock entries into the loaded copy so an old
        mod is not permanently stuck with yesterday's roster. No guessed values
        are added: partial definitions remain partial.

        Every copy of a saved version that is *compared* with the open session
        goes through this, not only the session. The diff between the two is
        what counts as unsaved work -- the Changes tab's and ``botcal``'s -- and
        hydrating one side alone opens a mod nobody has touched with as many
        unsaved changes as hydration added fields: 144 on a mod with twelve
        akimbo guns, the day Akimbo's hip spread block was first imported.
        """
        try:
            stock = self.import_stock(game_id)
        except FileNotFoundError:
            stock = {}
        hydrate = getattr(self.adapter(game_id), "hydrate_project", None)
        if hydrate is not None and stock:
            # `notices` only for the copy the user is about to look at: the
            # same thing said again for each baseline would be said three times.
            hydrate(weapons, stock, notices)

    def _shared_fields(self, attachment: str) -> frozenset[str]:
        """The fields of an attachment's delta that every gun shares."""
        fn = getattr(self.adapter(self._require_project().game), "shared_fields", None)
        return fn(attachment) if fn is not None else frozenset()

    def _settle_shared(self, prefer: str | None = None) -> None:
        """Bring every gun's copy of a shared attachment back into step."""
        p = self._require_project()
        fn = getattr(self.adapter(p.game), "settle_shared", None)
        if fn is not None:
            fn(p.weapons, prefer)

    def open_mod(self, mod_id: str, version: int | None = None,
                 journal: bool = True) -> OpenProject:
        v = self.store.load_version(mod_id, version)
        notices = list(v.notices)
        self._hydrate(v.game, v.weapons, notices)
        self._recategorise(v.game, v.weapons)
        profs = (v.proficiencies if v.has_proficiencies
                 else self.adapter(v.game).stock_proficiencies())
        with self._lock:
            self._notices = notices
            if journal:
                self.journal.begin(mod_id, v.game, v.info.number)
            self.project = OpenProject(
                mod_id=mod_id,
                game=v.game,
                base_version=v.info.number,
                weapons=v.weapons,
                rules=v.rules,
                proficiencies=profs,
                bot=copy.deepcopy(v.bot or {}),
            )
            return self.project

    def delete_version(self, mod_id: str, number: int) -> None:
        with self._lock:
            if (self.project is not None and self.project.mod_id == mod_id
                    and self.project.base_version == number):
                raise SessionError(
                    f"{mod_id} v{number} is currently open; open another version first.")
            self.store.delete_version(mod_id, number)
            if self._base_cache is not None and self._base_cache[0] == (mod_id, number):
                self._base_cache = None
            if self._base_bot_cache is not None and self._base_bot_cache[0] == (mod_id, number):
                self._base_bot_cache = None
            if (self._version_changes_cache is not None
                    and self._version_changes_cache[0][0] == mod_id
                    and number in self._version_changes_cache[0][1:]):
                self._version_changes_cache = None

    def close_mod(self) -> None:
        with self._lock:
            self.project = None
            self.journal.path = None

    def save_version(self, label: str, note: str = "") -> ModVersion:
        with self._lock:
            p = self._require_project()
            v = self.store.save_version(p.mod_id, p.weapons, p.rules, label, note,
                                        proficiencies=p.proficiencies, bot=p.bot)
            p.base_version = v.info.number
            p.dirty = False
            self.journal.begin(p.mod_id, p.game, v.info.number)
            return v

    def revert_to_version(self, number: int) -> OpenProject:
        p = self._require_project()
        return self.open_mod(p.mod_id, number)

    def _require_project(self) -> OpenProject:
        if self.project is None:
            raise SessionError("no mod is open")
        return self.project

    # -- editing ----------------------------------------------------------

    def set_master(self, weapon: str, field_name: str, value: Any) -> Weapon:
        p = self._require_project()
        w = p.weapon(weapon)
        coerced = _coerce(self.schema(p.game), field_name, value)
        w.master[field_name] = coerced
        adapter = self.adapter(p.game)
        preset_for_edit = getattr(adapter, "preset_for_master_edit", None)
        intent = preset_for_edit(w, field_name, coerced) if preset_for_edit else None
        if intent is not None:
            preset, enabled = intent
            stock = self.import_stock(p.game).get(weapon)
            apply = getattr(adapter, "apply_weapon_preset", None)
            if stock is None or apply is None:
                raise SessionError(f"cannot apply {preset!r} to {weapon!r}")
            try:
                apply(w, preset, enabled, stock)
            except ValueError as exc:
                raise SessionError(str(exc)) from exc
            # A gun that has just been given an attachment takes the setting
            # the other guns already share, not the stock one it arrived with.
            self._settle_shared()
        p.dirty = True
        self.journal.record("master", weapon=weapon, field=field_name, value=value)
        return w

    def weapon_presets(self, weapon: str) -> list[dict[str, Any]]:
        """Validated whole-weapon actions offered by the current game adapter."""
        p = self._require_project()
        w = p.weapon(weapon)
        describe = getattr(self.adapter(p.game), "weapon_presets", None)
        return list(describe(w)) if describe is not None else []

    def set_weapon_preset(self, weapon: str, preset: str, enabled: bool) -> Weapon:
        """Apply one adapter-owned compatibility preset as a single edit."""
        p = self._require_project()
        w = p.weapon(weapon)
        apply = getattr(self.adapter(p.game), "apply_weapon_preset", None)
        if apply is None:
            raise SessionError(f"{p.game!r} has no weapon presets")
        stock = self.import_stock(p.game).get(weapon)
        if stock is None:
            raise SessionError(f"no stock baseline for {weapon!r}")
        try:
            apply(w, preset, bool(enabled), stock)
        except ValueError as exc:
            raise SessionError(str(exc)) from exc
        self._settle_shared()
        p.dirty = True
        self.journal.record("weapon_preset", weapon=weapon, preset=preset,
                            enabled=bool(enabled))
        return w

    #: How far a hand-set pick weight may push a gun. The same bounds
    #: ``botcal.WEIGHT_CLAMP`` applies to the computed weight, enforced here as
    #: well so the *stored* value is already sane -- a number the generator
    #: would silently clamp is a control that lies about what it did.
    BOT_WEIGHT_RANGE = (0.15, 3.0)

    def set_bot_weight(self, weapon: str, value: float | None) -> Weapon:
        """Hand-set how often bots carry this gun. ``None`` clears the override.

        Multiplies whatever the calibration computed rather than replacing it,
        so a mod that has not been scored yet still responds, and a weapon whose
        measured quality later changes keeps the user's intent rather than
        freezing a number.

        **Not a pick rate**, and the panel has to say so: the fork's bounded
        re-roll gives up after twelve tries and takes whatever it has, which
        floors every weight by construction -- deliberately, because no weapon
        should be removable from the game by a slider. Predicted spread is the
        readable form and that is the §5 simulator's job.
        """
        p = self._require_project()
        w = p.weapon(weapon)
        if value is None:
            w.bot.pop("weight", None)
        else:
            lo, hi = self.BOT_WEIGHT_RANGE
            w.bot["weight"] = max(lo, min(hi, float(value)))
        p.dirty = True
        self.journal.record("bot_weight", weapon=weapon, value=value)
        return w

    def set_bot_class_weight(self, cls: str, value: float | None) -> dict[str, Any]:
        """The same, for every weapon of one ``weaponclass()`` at once.

        A default rather than a bulk edit: it does not write anything onto the
        weapons, so a gun given its own weight keeps it and a gun that is later
        added inherits this. That is the difference between "snipers are
        overrepresented in this mod" and "I set thirty weights by hand", and
        only the first survives the next balance pass.
        """
        p = self._require_project()
        table = p.bot.setdefault("classWeights", {})
        if value is None:
            table.pop(cls, None)
        else:
            lo, hi = self.BOT_WEIGHT_RANGE
            table[cls] = max(lo, min(hi, float(value)))
        p.dirty = True
        self.journal.record("bot_class_weight", cls=cls, value=value)
        return dict(table)

    def botcal_for(self, game_id: str | None = None) -> Any:
        """Resolve the bot calibration module for ``game_id`` via its GameAdapter."""
        gid = game_id
        if gid is None:
            gid = self.project.game if self.project is not None else "iw5"
        adapter = self.adapter(gid)
        mod = adapter.botcal_module() if hasattr(adapter, "botcal_module") else None
        if mod is not None:
            return mod
        if gid == "iw5":
            from .games.iw5 import botcal
            return botcal
        raise SessionError(f"Bot calibration is not available for game {gid!r}.")

    def set_bot_settings(self, *, mode: str | None = None,
                         convergence: str | None = None) -> dict[str, str]:
        """Persist the open mod's Bots-tab Baseline (mode) and Pick Lean (convergence)."""
        with self._lock:
            p = self._require_project()
            botcal = self.botcal_for(p.game)
            changed = False
            if mode is not None:
                if mode not in botcal.MODES:
                    raise ValueError(f"unknown bot mode: {mode!r}")
                if p.bot.get("mode", "relative") != mode:
                    if mode == "relative":
                        p.bot.pop("mode", None)
                    else:
                        p.bot["mode"] = mode
                    changed = True
            if convergence is not None:
                if convergence not in botcal.CONVERGENCE:
                    raise ValueError(f"unknown bot convergence: {convergence!r}")
                if p.bot.get("convergence", "flat") != convergence:
                    if convergence == "flat":
                        p.bot.pop("convergence", None)
                    else:
                        p.bot["convergence"] = convergence
                    changed = True
            if changed:
                p.dirty = True
                self.journal.record(
                    "bot_settings",
                    mode=str(p.bot.get("mode") or "relative"),
                    convergence=str(p.bot.get("convergence") or "flat"),
                )
            return {
                "mode": str(p.bot.get("mode") or "relative"),
                "convergence": str(p.bot.get("convergence") or "flat"),
            }

    def set_bot_exclusion(self, weapon: str | None, item: str,
                          on: bool) -> list[str]:
        """Block or unblock one perk, proficiency, attachment or piece of
        equipment -- mod-wide when ``weapon`` is ``None``, otherwise for that
        gun alone.

        Returns the list the edit landed in, sorted.

        **Weapons are not excludable and that is deliberate**: the pick weight
        is the control for "carried less", and the fork's twelve-try give-up
        floors it on purpose so nothing in the game can be removed by a slider.
        Perks and equipment take the mod-wide scope only -- the perk slot
        belongs to the class rather than to a gun, and a bot with Overkill
        carries two, so "which weapon's blocklist" has no answer. The GSC says
        the same thing in the same words, because the two halves have to agree
        about it and neither can see the other.
        """
        p = self._require_project()
        botcal = self.botcal_for(p.game)
        if item in botcal.EXCL_NEVER:
            raise ValueError(f"{item!r} is what an empty slot is; it cannot be "
                             "excluded")
        if weapon is None:
            table = p.bot.setdefault("exclude", [])
        else:
            table = p.weapon(weapon).bot.setdefault("exclude", [])
        have = set(table)
        if on:
            have.add(item)
        else:
            have.discard(item)
        table[:] = sorted(have)
        if weapon is not None and not table:
            # Keep the block clean rather than leaving an empty list behind: it
            # would show up in the Changes tab as an edit that changes nothing.
            p.weapon(weapon).bot.pop("exclude", None)
        p.dirty = True
        self.journal.record("bot_exclude", weapon=weapon, item=item, on=on)
        return list(table)

    def bot_exclusions(self) -> dict[str, list[str]]:
        """Every blocklist in the mod: ``{"*": [...], "<asset name>": [...]}``.

        Keyed on asset names like :meth:`bot_overrides`, because the generator
        is the one place that knows how the game spells a weapon
        (``botcal.table_key``) and asking two callers to agree about it is the
        mistake that made the whole calibration table inert.
        """
        p = self._require_project()
        out: dict[str, list[str]] = {}
        glob = [i for i in (p.bot.get("exclude") or []) if i]
        if glob:
            out["*"] = sorted(glob)
        for name, w in p.weapons.items():
            items = [i for i in (w.bot.get("exclude") or []) if i]
            if items:
                out[name] = sorted(items)
        return out

    def bot_overrides(self) -> dict[str, float]:
        """Resolved manual weight per weapon: own override, else class default.

        Resolved here rather than in the generator because the inheritance is an
        editor concept -- the exported table is one number per weapon and has no
        idea a class default existed.
        """
        p = self._require_project()
        botcal = self.botcal_for(p.game)
        by_class = p.bot.get("classWeights") or {}
        # A class default is a pick weight, and pick weight is a loadout
        # decision, so it resolves by the class a bot draws the gun as: the
        # Dragunov takes the sniper default, as the panel bands it.
        loadout = botcal.app_loadout_classes(self) if by_class else {}
        out: dict[str, float] = {}
        for name, w in p.weapons.items():
            own = w.bot.get("weight")
            if own is not None:
                out[name] = float(own)
                continue
            cls = botcal.quality_class(name, w.master, loadout)
            if cls in by_class:
                out[name] = float(by_class[cls])
        return out

    def set_delta(self, weapon: str, attachment: str, field_name: str,
                  op: str, value: Any) -> Weapon:
        p = self._require_project()
        w = p.weapon(weapon)
        coerced = _coerce_delta(self.schema(p.game), field_name, op, value)
        if field_name in self._shared_fields(attachment):
            # One asset, one setting: the edit lands on every gun that takes
            # the attachment, and the user is told so in as many words.
            try:
                self._notices.append(self.adapter(p.game).set_shared(
                    p.weapons, attachment, weapon, field_name, op, coerced))
            except ValueError as exc:
                raise SessionError(str(exc)) from exc
        else:
            w.delta_for(attachment).set_change(field_name, Op(op), coerced)
        p.dirty = True
        self.journal.record("delta", weapon=weapon, attachment=attachment,
                            field=field_name, op=op, value=value)
        return w

    def clear_delta(self, weapon: str, attachment: str, field_name: str) -> Weapon:
        p = self._require_project()
        w = p.weapon(weapon)
        if field_name in self._shared_fields(attachment):
            # A shared value cannot be taken out of one gun's copy -- the asset
            # holds it for all of them -- so clearing it means back to stock.
            try:
                self._notices.append(self.adapter(p.game).clear_shared(
                    p.weapons, attachment, weapon, field_name))
            except ValueError as exc:
                raise SessionError(str(exc)) from exc
        else:
            w.delta_for(attachment).clear(field_name)
        p.dirty = True
        self.journal.record("delta_clear", weapon=weapon, attachment=attachment,
                            field=field_name)
        return w

    def shared_info(self, attachment: str) -> dict[str, Any] | None:
        """How an attachment's shared settings stand, for the editor's panel."""
        p = self._require_project()
        fn = getattr(self.adapter(p.game), "shared_info", None)
        return fn(p.weapons, attachment) if fn is not None else None

    def set_shared_spread(self, attachment: str, mode: str,
                          scale: float | None = None) -> dict[str, Any]:
        """Switch how a shared attachment decides hip spread, mod-wide."""
        p = self._require_project()
        fn = getattr(self.adapter(p.game), "set_spread_mode", None)
        if fn is None:
            raise SessionError(f"{p.game!r} has no shared attachment settings")
        try:
            self._notices.append(fn(p.weapons, attachment, mode, scale))
        except ValueError as exc:
            raise SessionError(str(exc)) from exc
        p.dirty = True
        self.journal.record("shared_spread", attachment=attachment, mode=mode, scale=scale)
        return self.shared_info(attachment) or {}

    def set_proficiency(self, token: str, field_name: str, op: str, value: Any) -> Delta:
        """Change what one proficiency does. Project-wide, like the game's own."""
        p = self._require_project()
        d = p.proficiencies.get(token)
        if d is None:
            d = p.proficiencies[token] = Delta(token)
        d.set_change(field_name, Op(op),
                     _coerce_delta(self.schema(p.game), field_name, op, value))
        p.dirty = True
        self.journal.record("proficiency", token=token, field=field_name,
                            op=op, value=value)
        return d

    def clear_proficiency(self, token: str, field_name: str | None = None) -> Delta | None:
        p = self._require_project()
        d = p.proficiencies.get(token)
        if d is None:
            return None
        if field_name is None:
            d.changes.clear()
        else:
            d.clear(field_name)
        p.dirty = True
        self.journal.record("proficiency_clear", token=token, field=field_name)
        return d

    def set_override(self, variant: str, field_name: str, value: Any | None) -> Weapon:
        """Pin one field on one specific variant, escaping composition entirely."""
        p = self._require_project()
        w = self._weapon_for_variant(variant)
        table = w.overrides.setdefault(variant, {})
        if value is None:
            table.pop(field_name, None)
            if not table:
                w.overrides.pop(variant, None)
        else:
            table[field_name] = _coerce(self.schema(p.game), field_name, value)
        p.dirty = True
        self.journal.record("override", variant=variant, field=field_name, value=value)
        return w

    def bulk_scale(self, field_name: str, factor: float, *,
                   weapons: Iterable[str] | None = None) -> int:
        """Multiply one field across many masters at once. Returns how many changed."""
        p = self._require_project()
        targets = list(weapons) if weapons is not None else list(p.weapons)
        n = 0
        for name in targets:
            w = p.weapons.get(name)
            if w is None:
                continue
            cur = w.master.get(field_name)
            if isinstance(cur, (int, float)) and not isinstance(cur, bool):
                w.master[field_name] = type(cur)(cur * factor) if isinstance(cur, int) \
                    else cur * factor
                n += 1
        if n:
            p.dirty = True
            # Order matters for a bulk scale -- it multiplies whatever is
            # there now -- so it is logged as the one operation it was.
            self.journal.record("bulk", field=field_name, factor=factor,
                                weapons=list(weapons) if weapons is not None else None)
        return n

    # -- reading the composed picture --------------------------------------

    def variants(self, weapon: str) -> list[str]:
        p = self._require_project()
        w = p.weapon(weapon)
        return [variant_name(w.name, c, w.attachments) for c in p.rules.combinations(w.attachments)]

    def compose(self, variant: str, proficiencies: Iterable[str] = ()) -> Composed:
        return self._compose(variant, proficiencies)[1]

    def _compose(self, variant: str, proficiencies: Iterable[str] = ()
                 ) -> tuple[Weapon, Composed, dict[str, Any] | None]:
        """The weapon, its composed variant, and what dual wielding did to it.

        Composition is master plus deltas, and held two at a time a gun stops
        reading the fields that says: MW3 takes its fire time from a different
        field altogether. The game's adapter restates those timers, and the
        rows that changed are credited to the attachment, so they read as its
        doing rather than as inherited values.
        """
        p = self._require_project()
        w = self._weapon_for_variant(variant)
        atts = parse_variant(variant, w.name, w.attachments)
        if atts is None:
            raise SessionError(f"{variant!r} is not a variant of {w.name!r}")
        extra = {t: d for t in proficiencies
                 if (d := p.proficiencies.get(t)) is not None and d.changes}
        composed = w.compose(atts, name=variant, extra=extra)
        fn = getattr(self.adapter(p.game), "dual_wield", None)
        dual = fn(w, atts, composed.stats) if fn is not None else None
        if dual:
            for f in dual["fields"]:
                composed.provenance[f] = [
                    (dual["token"], StatChange(Op.SET, composed.stats[f]))]
        return w, composed, dual

    def variant_json(self, variant: str, proficiencies: Iterable[str] = ()) -> dict[str, Any]:
        """A composed variant as the editor reads it, with what it needs to
        know about being dual wielded and about any shared attachment on it."""
        w, composed, dual = self._compose(variant, proficiencies)
        out = composed.as_json()
        if dual:
            out["dual"] = dual
        shared = {a: info for a in w.attachments if (info := self.shared_info(a))}
        if shared:
            out["shared"] = shared
        return out

    def _weapon_for_variant(self, variant: str) -> Weapon:
        p = self._require_project()
        if variant in p.weapons:
            return p.weapons[variant]
        best: Weapon | None = None
        for w in p.weapons.values():
            if parse_variant(variant, w.name, w.attachments) is None:
                continue
            # Longest base name wins, so ``ak74u`` never swallows ``ak74u_gl``.
            if best is None or len(w.name) > len(best.name):
                best = w
        if best is None:
            raise SessionError(f"no weapon in this mod owns the variant {variant!r}")
        return best

    #: What a diff or a revert is measured against.
    #:
    #: ``stock`` is the untouched game -- everything this mod has ever changed.
    #: ``session`` is the version the editor was opened from, which is exactly
    #: the set of edits that would go into the next saved version. They are the
    #: same operation over a different baseline, so they share every line of it:
    #: the entries a session diff hands out undo to the *saved* value, which is
    #: the only sense in which undoing an unsaved edit means anything.
    BASELINES = ("stock", "session")

    def baseline(self, scope: str = "stock") -> tuple[dict[str, Weapon], dict[str, Delta]]:
        """The weapon table and proficiencies a scope compares against.

        Read-only: callers that mutate must clone, as :meth:`revert` does. The
        base version is memoised on (mod, number) because a saved version is
        immutable, and re-reading a 4.6 MB snapshot after every keystroke -- the
        change counts refresh on each edit -- is not something to do twice.
        """
        p = self._require_project()
        # Not a silent fallback: a mistyped scope reaching `revert` would put a
        # field back three versions of tuning instead of one afternoon's, and
        # nothing about the result would look wrong.
        if scope not in self.BASELINES:
            raise SessionError(f"unknown baseline {scope!r} "
                               f"(have: {', '.join(self.BASELINES)})")
        if scope != "session" or p.base_version is None:
            return self.import_stock(p.game), self.adapter(p.game).stock_proficiencies()
        key = (p.mod_id, p.base_version)
        with self._lock:
            held = self._base_cache
            if held is not None and held[0] == key:
                return held[1], held[2]
        v = self.store.load_version(p.mod_id, p.base_version)
        self._hydrate(v.game, v.weapons)
        profs = (v.proficiencies if v.has_proficiencies
                 else self.adapter(v.game).stock_proficiencies())
        with self._lock:
            self._base_cache = held = (key, v.weapons, profs)
            self._base_bot_cache = (key, copy.deepcopy(v.bot or {}))
        return held[1], held[2]

    def baseline_bot(self, scope: str = "stock") -> dict[str, Any]:
        """The mod-wide bot block a scope compares against."""
        p = self._require_project()
        if scope != "session" or p.base_version is None:
            return {}          # the stock import has no bot hints, by definition
        key = (p.mod_id, p.base_version)
        with self._lock:
            held = self._base_bot_cache
            if held is not None and held[0] == key:
                return copy.deepcopy(held[1])
        v = self.store.load_version(p.mod_id, p.base_version)
        bot_copy = copy.deepcopy(v.bot or {})
        with self._lock:
            self._base_bot_cache = (key, bot_copy)
        return copy.deepcopy(bot_copy)

    #: The classes a player carries as a primary or secondary. They are one
    #: population for :meth:`field_habits`: a field every stock gun shares is
    #: a habit of guns, and pooled per class it is not -- stock MW3's ten
    #: assault rifles already agree on 354 of their 429 rows, hip spread and
    #: head multiplier among them, because nobody at the studio varied them
    #: within a class. Categories outside this set are each their own pool.
    GUN_CLASSES = frozenset({"assault", "smg", "lmg", "sniper", "shotgun",
                             "pistol", "launcher", "riot"})

    def field_habits(self, category: str) -> dict[str, Any]:
        """The value most stock weapons like this one hold, field by field.

        The pool is every stock gun when `category` is a gun class, otherwise
        the stock weapons of `category` alone. Per field: the most common
        value, how many hold it and how many have the field at all. Operands
        only -- which share counts as "every gun" is the front end's call.
        Numbers are compared as numbers, so an int 1 and a float 1.0 agree.
        """
        p = self._require_project()
        pool_cats = self.GUN_CLASSES if category in self.GUN_CLASSES else {category}
        stock = self.import_stock(p.game)
        pool = [w for w in stock.values() if w.category in pool_cats]
        counts: dict[str, dict[str, list[Any]]] = {}
        have: dict[str, int] = {}
        for w in pool:
            for f, v in w.master.items():
                if isinstance(v, float) and not math.isfinite(v):
                    continue
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    key = "n:" + repr(float(v))
                else:
                    key = json.dumps(v, sort_keys=True, default=str)
                slot = counts.setdefault(f, {}).setdefault(key, [v, 0])
                slot[1] += 1
                have[f] = have.get(f, 0) + 1
        fields: dict[str, dict[str, Any]] = {}
        for f, seen in counts.items():
            value, n = max(seen.values(), key=lambda s: s[1])
            fields[f] = {"value": value, "n": n, "of": have[f]}
        return {"category": category,
                "pool": sorted({w.category for w in pool}),
                "weapons": len(pool), "fields": fields}

    #: Display order for weapon classes in animation pickers.
    _ANIM_CAT_ORDER = (
        "assault", "smg", "lmg", "sniper", "shotgun", "pistol",
        "rifle", "mg", "spread", "launcher", "projectile",
    )

    def fire_anims(self) -> dict[str, Any]:
        """Stock fire/idle animation catalog for every weapon of the open game.

        Used by the ADS fire animation control so a weapon can reinstate its own
        stock fire animation, flatten to idle, or swap with any other weapon's
        ADS fire animation in one click.
        """
        p = self._require_project()
        stock = self.import_stock(p.game)
        order = {c: i for i, c in enumerate(self._ANIM_CAT_ORDER)}
        items: list[dict[str, str]] = []
        for name, w in stock.items():
            ads = str(w.master.get("adsFireAnim") or "").strip()
            hip = str(w.master.get("fireAnim") or "").strip()
            idle = str(w.master.get("idleAnim") or "").strip()
            if not ads and not hip:
                continue
            items.append({
                "name": name,
                "display": w.display or name,
                "category": w.category or "other",
                "adsFireAnim": ads,
                "fireAnim": hip,
                "idleAnim": idle,
            })
        items.sort(key=lambda x: (order.get(x["category"], 99), x["category"],
                                  x["display"].lower(), x["name"]))
        return {"game": p.game, "weapons": items}

    def version_changes(self, older: int, newer: int) -> dict[str, Any]:
        """Which fields each weapon changed between two saved versions of the
        open mod: names only, for a summary (the Acid Changes sleeve's "since
        v35" frame). Versions are immutable, so the answer is memoised on
        (mod, older, newer)."""
        p = self._require_project()
        key = (p.mod_id, older, newer)
        held = self._version_changes_cache
        if held is not None and held[0] == key:
            return held[1]
        a = self.store.load_version(p.mod_id, older).weapons
        b = self.store.load_version(p.mod_id, newer).weapons
        # Both sides, or a version saved after the importer learned something
        # reads as having changed it on every gun it applies to.
        self._hydrate(p.game, a)
        self._hydrate(p.game, b)
        weapons: dict[str, Any] = {}
        for name, wb in b.items():
            wa = a.get(name)
            fields: set[str] = set()
            if wa is None:
                fields.update(wb.master)
            else:
                for f in set(wa.master) | set(wb.master):
                    if wa.master.get(f) != wb.master.get(f):
                        fields.add(f)
                for att in set(wa.deltas) | set(wb.deltas):
                    da, db = wa.deltas.get(att), wb.deltas.get(att)
                    ca = da.changes if da else {}
                    cb = db.changes if db else {}
                    for f in set(ca) | set(cb):
                        if ca.get(f) != cb.get(f):
                            fields.add(f)
                for v in set(wa.overrides) | set(wb.overrides):
                    oa, ob = wa.overrides.get(v, {}), wb.overrides.get(v, {})
                    for f in set(oa) | set(ob):
                        if oa.get(f) != ob.get(f):
                            fields.add(f)
            if fields:
                weapons[name] = {"display": wb.display or name, "fields": sorted(fields)}
        out = {"from": older, "to": newer, "weapons": weapons}
        self._version_changes_cache = (key, out)
        return out

    def diff_against_stock(self, weapon: str | None = None,
                           scope: str = "stock") -> dict[str, Any]:
        """Everything this mod changes, as a flat list of revertible entries.

        Each entry carries enough information to undo itself, so the Changes
        view and the discard buttons work from exactly the same descriptors --
        whatever you can see, you can throw away.
        """
        p = self._require_project()
        stock, stock_profs = self.baseline(scope)
        names = [weapon] if weapon else sorted(p.weapons)

        weapons: dict[str, Any] = {}
        total = 0
        shared: dict[str, tuple[frozenset[str], dict[str, Any] | None]] = {}
        for name in names:
            cur, orig = p.weapons.get(name), stock.get(name)
            if cur is None or orig is None:
                continue
            entries: list[dict[str, Any]] = []

            for f, v in cur.master.items():
                if orig.master.get(f) != v:
                    entries.append({"kind": "master", "weapon": name, "field": f,
                                    "scope": "base weapon",
                                    "from": orig.master.get(f), "to": v})
            for f, v in orig.master.items():
                if f not in cur.master:
                    entries.append({"kind": "master", "weapon": name, "field": f,
                                    "scope": "base weapon", "from": v, "to": None})

            for att in sorted(set(cur.deltas) | set(orig.deltas)):
                d = cur.deltas.get(att)
                od = orig.deltas.get(att)
                cur_changes = d.changes if d else {}
                orig_changes = od.changes if od else {}
                first = len(entries)
                for f, c in cur_changes.items():
                    was = orig_changes.get(f)
                    if was != c:
                        entries.append({"kind": "delta", "weapon": name, "attachment": att,
                                        "field": f, "scope": att,
                                        "from": was.as_json() if was else None,
                                        "to": c.as_json()})
                for f, c in orig_changes.items():
                    if f not in cur_changes:
                        entries.append({"kind": "delta", "weapon": name, "attachment": att,
                                        "field": f, "scope": att,
                                        "from": c.as_json(), "to": None})
                if len(entries) > first:
                    if att not in shared:
                        shared[att] = (self._shared_fields(att), self.shared_info(att))
                    fields, info = shared[att]
                    for e in entries[first:]:
                        if e["field"] in fields and info:
                            e["shared"] = info["guns"]

            for variant in sorted(set(cur.overrides) | set(orig.overrides)):
                table = cur.overrides.get(variant, {})
                otab = orig.overrides.get(variant, {})
                for f, v in table.items():
                    if otab.get(f) != v:
                        entries.append({"kind": "override", "weapon": name,
                                        "variant": variant, "field": f,
                                        "scope": "pinned on " + variant,
                                        "from": otab.get(f), "to": v})
                for f, v in otab.items():
                    if f not in table:
                        entries.append({"kind": "override", "weapon": name,
                                        "variant": variant, "field": f,
                                        "scope": "pinned on " + variant,
                                        "from": v, "to": None})

            # The bot block is editor-side data rather than a WeaponDef field,
            # but it is still a change to the mod: it wants a Changes row and a
            # discard button like everything else, and the alternative is a
            # setting that silently survives a revert.
            for f, v in cur.bot.items():
                if orig.bot.get(f) != v:
                    entries.append({"kind": "bot", "weapon": name, "field": f,
                                    "scope": "bots",
                                    "from": orig.bot.get(f), "to": v})
            for f, v in orig.bot.items():
                if f not in cur.bot:
                    entries.append({"kind": "bot", "weapon": name, "field": f,
                                    "scope": "bots", "from": v, "to": None})

            if entries:
                weapons[name] = {"display": cur.display or name, "changes": entries}
                total += len(entries)

        profs: dict[str, Any] = {}
        if weapon is None:
            for token in sorted(set(p.proficiencies) | set(stock_profs)):
                d = p.proficiencies.get(token)
                od = stock_profs.get(token)
                cur_changes = d.changes if d else {}
                orig_changes = od.changes if od else {}
                entries = []
                for f, c in cur_changes.items():
                    was = orig_changes.get(f)
                    if was != c:
                        entries.append({"kind": "proficiency", "token": token, "field": f,
                                        "scope": token,
                                        "from": was.as_json() if was else None,
                                        "to": c.as_json()})
                for f, c in orig_changes.items():
                    if f not in cur_changes:
                        entries.append({"kind": "proficiency", "token": token, "field": f,
                                        "scope": token, "from": c.as_json(), "to": None})
                if entries:
                    profs[token] = {"changes": entries}
                    total += len(entries)

        # Mod-wide bot hints. Not attached to any weapon -- a per-class default
        # is precisely the thing that is *not* a per-weapon edit -- so it gets
        # its own group rather than being smeared across every gun it happens
        # to affect.
        bot: dict[str, Any] = {}
        if weapon is None:
            base_bot = self.baseline_bot(scope)
            base = base_bot.get("classWeights") or {}
            cur_cw = p.bot.get("classWeights") or {}
            entries = []
            for cls in sorted(set(base) | set(cur_cw)):
                was, now = base.get(cls), cur_cw.get(cls)
                if was != now:
                    entries.append({"kind": "bot_class", "cls": cls,
                                    "field": cls, "scope": "how often bots carry",
                                    "from": was, "to": now})
            base_exclude = set(base_bot.get("exclude") or ())
            cur_exclude = set(p.bot.get("exclude") or ())
            for item in sorted(base_exclude ^ cur_exclude):
                entries.append({"kind": "bot_exclusion", "item": item,
                                "field": item, "scope": "bot blocklist",
                                "from": "Blocked" if item in base_exclude else "Allowed",
                                "to": "Blocked" if item in cur_exclude else "Allowed"})
            if entries:
                bot = {"changes": entries}
                total += len(entries)

        return {"weapons": weapons, "proficiencies": profs, "bot": bot,
                "count": total}

    # -- crash recovery ------------------------------------------------------

    #: Journal op name -> the method that performs it, so replay is the app
    #: doing the same thing again rather than a parallel implementation.
    _REPLAY = {
        "master": lambda a, e: a.set_master(e["weapon"], e["field"], e["value"]),
        "weapon_preset": lambda a, e: a.set_weapon_preset(
            e["weapon"], e["preset"], e["enabled"]),
        "delta": lambda a, e: a.set_delta(e["weapon"], e["attachment"], e["field"],
                                          e["op"], e["value"]),
        "delta_clear": lambda a, e: a.clear_delta(e["weapon"], e["attachment"], e["field"]),
        "shared_spread": lambda a, e: a.set_shared_spread(e["attachment"], e["mode"],
                                                          e.get("scale")),
        "proficiency": lambda a, e: a.set_proficiency(e["token"], e["field"],
                                                      e["op"], e["value"]),
        "proficiency_clear": lambda a, e: a.clear_proficiency(e["token"], e.get("field")),
        "override": lambda a, e: a.set_override(e["variant"], e["field"], e["value"]),
        "bulk": lambda a, e: a.bulk_scale(e["field"], e["factor"], weapons=e.get("weapons")),
        "bot_weight": lambda a, e: a.set_bot_weight(e["weapon"], e["value"]),
        "bot_class_weight": lambda a, e: a.set_bot_class_weight(e["cls"], e["value"]),
        "bot_exclude": lambda a, e: a.set_bot_exclusion(e.get("weapon"), e["item"],
                                                        e["on"]),
        "bot_settings": lambda a, e: a.set_bot_settings(
            mode=e.get("mode"), convergence=e.get("convergence")),
        # Older journals have no scope and meant stock, which is what the
        # default gives them.
        "revert": lambda a, e: a.revert(e["targets"], e.get("scope", "stock")),
    }

    def pending_recovery(self) -> list[dict[str, Any]]:
        """Journals holding edits that never made it into a version.

        The mod currently open is excluded: its journal is live, not stranded.
        """
        registered = adapter_types()
        with self._lock:
            open_id = self.project.mod_id if self.project else None
        out = []
        for pend in self.journal.pending(skip_mod=open_id):
            if pend.game and pend.game not in registered:
                continue
            try:
                mod = self.store.get_mod(pend.mod_id)
            except KeyError:
                continue        # the mod was deleted; nothing to restore into
            if mod.game not in registered:
                continue
            d = pend.as_json()
            d["modName"] = mod.name
            out.append(d)
        return out

    def recover(self, mod_id: str) -> dict[str, Any]:
        """Reopen a mod and replay its journal, edit by edit."""
        header, ops = self.journal.read(mod_id)
        if header is None:
            raise SessionError(f"no recoverable session for {mod_id!r}")

        with self._lock:
            self.open_mod(mod_id, header.get("baseVersion"), journal=False)
            self.journal.path = None
            done = 0
            failed: list[str] = []
            try:
                for entry in ops:
                    fn = self._REPLAY.get(entry.get("kind", ""))
                    if fn is None:
                        failed.append(f"unknown operation {entry.get('kind')!r}")
                        continue
                    try:
                        fn(self, entry)
                        done += 1
                    except Exception as exc:                       # noqa: BLE001
                        failed.append(f"{entry.get('kind')} {entry.get('field', '')}: {exc}")
            finally:
                p = self._require_project()
                self.journal.attach(mod_id, p.game, p.base_version)
                # Replay notices belong to historical edits; clear them so they
                # do not leak onto the next unrelated request.
                self._notices = []

            net_changes = self.diff_against_stock(scope="session")["count"]
            p.dirty = bool(net_changes)
            edits = len({self.journal._touches(e, i) for i, e in enumerate(ops)})
            return {"replayed": done, "total": len(ops), "edits": edits,
                    "netChanges": net_changes, "failed": failed}

    def discard_recovery(self, mod_id: str) -> bool:
        return self.journal.discard(mod_id)

    # -- discarding changes ------------------------------------------------

    def revert(self, targets: Sequence[Mapping[str, Any]],
               scope: str = "stock") -> int:
        """Put specific changes back to the values they had in ``scope``.

        ``targets`` are the descriptors :meth:`diff_against_stock` hands out,
        plus two coarser ones: ``{"kind": "weapon", "weapon": name}`` for a whole
        gun and ``{"kind": "all"}`` for the entire mod. Returns how many were
        applied, or -1 for a wholesale reset where a count means nothing.

        The scope is the same one the diff was read at, and it has to be: an
        undo offered beside an unsaved edit must land on the saved value, not on
        whatever the game shipped three versions of tuning ago.
        """
        p = self._require_project()
        stock, stock_profs = self.baseline(scope)
        self.journal.record("revert", targets=list(targets), scope=scope)
        done = 0
        shared: set[str] = set()

        for t in targets:
            kind = t.get("kind")

            if kind == "all":
                p.weapons = _clone_weapons(stock)
                p.proficiencies = {k: Delta.from_json(v.as_json())
                                   for k, v in stock_profs.items()}
                # The per-weapon bot blocks come back with the weapons; the
                # mod-wide one lives nowhere else and would otherwise survive a
                # wholesale reset, which is the one thing a reset must not
                # allow.
                p.bot = self.baseline_bot(scope)
                p.dirty = True
                return -1

            if kind == "weapon":
                orig = stock.get(t.get("weapon", ""))
                if orig is not None:
                    p.weapons[orig.name] = Weapon.from_json(orig.as_json())
                    done += 1
                continue

            field_name = t.get("field", "")

            if kind == "bot_class":
                base = (self.baseline_bot(scope).get("classWeights") or {})
                cls = t.get("cls", "")
                table = p.bot.setdefault("classWeights", {})
                if cls in base:
                    table[cls] = base[cls]
                else:
                    table.pop(cls, None)
                done += 1
                continue

            if kind == "bot_exclusion":
                item = t.get("item", field_name)
                base = set(self.baseline_bot(scope).get("exclude") or ())
                current = set(p.bot.get("exclude") or ())
                if item in base:
                    current.add(item)
                else:
                    current.discard(item)
                if current:
                    p.bot["exclude"] = sorted(current)
                else:
                    p.bot.pop("exclude", None)
                done += 1
                continue

            if kind == "proficiency":
                d = p.proficiencies.get(t.get("token", ""))
                if d is None:
                    continue
                od = stock_profs.get(t.get("token", ""))
                if od is not None and field_name in od.changes:
                    d.changes[field_name] = od.changes[field_name]
                else:
                    d.clear(field_name)
                done += 1
                continue

            w = p.weapons.get(t.get("weapon", ""))
            orig = stock.get(t.get("weapon", ""))
            if w is None or orig is None:
                continue

            if kind == "master":
                if field_name in orig.master:
                    w.master[field_name] = orig.master[field_name]
                else:
                    w.master.pop(field_name, None)
                done += 1

            elif kind == "delta":
                att = t.get("attachment", "")
                od = orig.deltas.get(att)
                if od is not None and field_name in od.changes:
                    w.delta_for(att).changes[field_name] = od.changes[field_name]
                else:
                    d = w.deltas.get(att)
                    if d is not None:
                        d.clear(field_name)
                        # A delta the stock game never had and that no longer
                        # changes anything is just noise; drop it.
                        if not d.changes and att not in orig.deltas:
                            w.deltas.pop(att, None)
                if field_name in self._shared_fields(att) and att in w.deltas:
                    # Undone on one gun is undone on all of them: the value
                    # was never this gun's alone.
                    self._settle_shared(prefer=w.name)
                    shared.add(att)
                done += 1

            elif kind == "bot":
                if field_name in orig.bot:
                    w.bot[field_name] = orig.bot[field_name]
                else:
                    w.bot.pop(field_name, None)
                done += 1

            elif kind == "override":
                variant = t.get("variant", "")
                otab = orig.overrides.get(variant, {})
                if field_name in otab:
                    w.overrides.setdefault(variant, {})[field_name] = otab[field_name]
                else:
                    table = w.overrides.get(variant)
                    if table is not None:
                        table.pop(field_name, None)
                        if not table:
                            w.overrides.pop(variant, None)
                done += 1

        if done:
            p.dirty = True
            # A whole gun put back arrives with the baseline's copy of every
            # shared attachment; it takes the setting the others still hold.
            self._settle_shared()
            for att in sorted(shared):
                info = self.shared_info(att)
                if info:
                    self._notices.append(
                        f"{info['label']}'s shared setting was put back on all "
                        f"{info['guns']} {info['label'].lower()} guns, not only this one.")
        return done

    # -- install ------------------------------------------------------------

    def plan_install(self, mod_id: str, version: int | None = None) -> ApplyPlan:
        v = self.store.load_version(mod_id, version)
        plan = _call(self._adapter_for(v.game, mod_id).plan,
                     v.weapons, v.rules, proficiencies=v.proficiencies)
        # The exact folder is stamped with the install's timestamp and so does
        # not exist yet; the parent is what a user needs in order to find it,
        # and it is the same folder for every install of this game.
        plan.backup_root = self.store.backups_dir / v.game
        # The installation in place comes out before the build (install()), so
        # a file it wrote over nothing is gone again by the time this writes:
        # it is written anew, not replaced, and nothing is backed up. One it
        # wrote over an original is replaced again once that is put back.
        current = self.store.get_installed(v.game)
        if current:
            wrote = {Path(p) for p in current.written}
            fresh = wrote - {Path(p) for p in current.backups}
            plan.installed = [p for p in (*plan.writes, *plan.outputs) if Path(p) in wrote]
            plan.replaces = [p for p in plan.replaces if Path(p) not in fresh]
        if self.config.protect_install:
            install = self.config.paths.get(v.game)
            root = install.install if install else None
            if root:
                inside = [p for p in (*plan.writes, *plan.outputs)
                          if _is_within(p, root)]
                if inside and not plan.blocked_reason:
                    plan.blocked_reason = (
                        f"{len(inside)} file(s) write into your game install folder, which is "
                        "protected by Settings. Turn off 'Protect game install' in Settings "
                        "(or switch to Mod Folder) to continue."
                    )
        return plan

    def install(self, mod_id: str, version: int | None = None, *,
                acknowledged: bool = False) -> Installed:
        if not self._busy_lock.acquire(blocking=False):
            raise SessionError("Another install, export, or uninstall is already running.")
        progress = self.install_progress
        if not progress.begin():
            self._busy_lock.release()
            raise SessionError("Another installation is already running.")
        try:
            v = self.store.load_version(mod_id, version)
            plan = self.plan_install(mod_id, version)
            if plan.blocked_reason:
                raise SessionError(plan.blocked_reason)
            if plan.acknowledgement and not acknowledged:
                # The core patch asks this about its backups, a mod folder that
                # some map cannot load about those maps; the plan says which.
                raise SessionError(
                    "This install needs a confirmation. Review the install plan and "
                    "confirm it before continuing: " + plan.acknowledgement)
            if self.config.protect_install:
                install = self.config.paths.get(v.game)
                root = install.install if install else None
                if root and any(_is_within(p, root) for p in (*plan.writes, *plan.outputs)):
                    raise SessionError(
                        "This install method writes into the Steam game folder, which is "
                        "protected. Disable 'protect game install' in Settings to continue."
                    )
            planned = len(plan.writes) + len(plan.outputs)
            size = (sum(len(b) for b in plan.writes.values())
                    + plan.estimated_bytes * len(plan.outputs)) / 1024 / 1024
            progress.note(f"{planned} file{'' if planned == 1 else 's'} planned, "
                          f"about {size:.2f} MB",
                          "confirmation given" if plan.acknowledgement else "")

            # Check before uninstalling a currently working mod (require the
            # target game to be closed so fastfiles are never locked mid-swap).
            if v.game in ("iw5", "t4"):
                from .games.iw5 import gameconsole

                instances = gameconsole.list_instances()
                matching = [
                    inst for inst in instances
                    if not inst.game or inst.game.lower().startswith(v.game)
                ]
                label = "World at War" if v.game == "t4" else "MW3"
                if matching:
                    raise SessionError(
                        f"Close every {label} client and dedicated server before replacing "
                        "common_mp.ff and patch_mp.ff."
                        if plan.method == "core_patch" else
                        f"Close every {label} client and dedicated server before installing into mods/{mod_id}.")
                progress.note(f"No {label} client or server is running")

            progress.update("Preparing the selected version…", 1, 10,
                            sub=f'v{v.info.number} "{v.info.label}"')
            current = self.store.get_installed(v.game)
            if current:
                progress.update("Restoring the previous installation…", 2, 10,
                                sub=f"{current.mod_id} v{current.version} · "
                                    + _ROUTE_WORDS.get(current.method, current.method))
                for line in self._uninstall_unlocked(v.game):
                    verb, _, dest = line.partition(" ")
                    checked = current.method == "core_patch" and dest in current.backups
                    progress.note(("Put back " if verb == "restored" else "Removed ")
                                  + Path(dest).name, "hash checked" if checked else "")

            backup_dir = self.store.new_backup_dir(v.game)
            adapter = self._adapter_for(v.game, mod_id)
            botcal_data: bytes | None = None
            if plan.method == "mod_folder":
                try:
                    botcal_data = self._build_botcal_dat(v, mod_id, adapter)
                except Exception as exc:  # noqa: BLE001 - calibration must not block mod install
                    progress.note("Skipped per-mod botcal.dat", str(exc))
            result = _call(
                adapter.apply,
                v.weapons, v.rules, backup_dir,
                proficiencies=v.proficiencies, progress=progress,
                botcal_data=botcal_data,
            )
            entry = Installed(
                game=v.game,
                mod_id=mod_id,
                version=v.info.number,
                label=v.info.label,
                installed_at=_now(),
                written=result.written,
                backups=result.backups,
                method=result.method,
                patched_files=result.patched_files,
            )
            # An adapter without per-file reports still says what it wrote.
            for dest in result.written:
                progress.file(dest, "wrote")
            progress.update("Recording the installation…", 9, 10,
                            sub=f"v{v.info.number} as the "
                                + _ROUTE_WORDS.get(result.method, result.method))
            self.store.set_installed(entry)
            self._write_install_receipt(entry)
            progress.finish()
            return entry
        except Exception as exc:
            progress.fail(str(exc))
            raise
        finally:
            self._busy_lock.release()

    def _build_botcal_dat(self, v: ModVersion, mod_id: str, adapter: GameAdapter) -> bytes | None:
        try:
            botcal = self.botcal_for(v.game)
        except SessionError:
            return None
        if not hasattr(botcal, "build_botcal_dat_for_mod"):
            return None
        stock = self.import_stock(v.game)
        loadout = botcal.app_loadout_classes(self) if hasattr(botcal, "app_loadout_classes") else {}
        return botcal.build_botcal_dat_for_mod(
            v.weapons, stock, mod_name=mod_id, version=v.info.number,
            bot=v.bot, loadout=loadout,
            dual_wield=getattr(adapter, "dual_wield", None),
        )

    def _build_iw5_botcal_dat(self, v: ModVersion, mod_id: str, adapter: GameAdapter) -> bytes:
        data = self._build_botcal_dat(v, mod_id, adapter)
        if data is None:
            raise SessionError(f"No botcal builder for {v.game!r}")
        return data

    def export_server_package(self, mod_id: str, version: int | None = None) -> dict[str, Any]:
        """Write a version out as a package for a server, into the workspace."""
        if not self._busy_lock.acquire(blocking=False):
            raise SessionError("Another install or export is already running. Try again after it finishes.")
        try:
            if self.install_progress.state == "running":
                raise SessionError("An installation is running. Export after it finishes.")
            v = self.store.load_version(mod_id, version)
            adapter = self._adapter_for(v.game, mod_id)
            if not hasattr(adapter, "export_server_package"):
                raise SessionError("This game has no server package.")
            root = self.config.workspace / "exports"
            out = root / f"{mod_id}-v{v.info.number}"
            if out.exists():
                if not _is_within(out.resolve(), root.resolve()):
                    raise SessionError(f"Refusing to replace {out}: it is outside the exports folder.")
                shutil.rmtree(out)
            out.mkdir(parents=True)
            mod = self.store.get_mod(mod_id)
            title = f"{mod.name} v{v.info.number} \"{v.info.label}\""
            botcal_data: bytes | None = None
            try:
                botcal_data = self._build_botcal_dat(v, mod_id, adapter)
            except Exception:  # noqa: BLE001
                botcal_data = None
            try:
                return _call(
                    adapter.export_server_package,
                    v.weapons, v.rules, out, proficiencies=v.proficiencies,
                    title=title, botcal_data=botcal_data,
                )
            except Exception:
                # Half a package is worse than none: it looks like one.
                shutil.rmtree(out, ignore_errors=True)
                raise
        finally:
            self._busy_lock.release()

    def uninstall(self, game_id: str) -> list[str]:
        if not self._busy_lock.acquire(blocking=False):
            raise SessionError("Another installation is running. Wait for it to finish before uninstalling.")
        try:
            if self.install_progress.state == "running":
                raise SessionError("An installation is running. Wait for it to finish before uninstalling.")
            return self._uninstall_unlocked(game_id)
        finally:
            self._busy_lock.release()

    def _uninstall_unlocked(self, game_id: str) -> list[str]:
        entry = self.store.get_installed(game_id)
        if entry is None:
            return []
        if entry.method == "core_patch" and game_id == "iw5":
            from .games.iw5 import gameconsole

            if gameconsole.is_game_running():
                raise SessionError(
                    "Close every MW3 client and dedicated server before restoring "
                    "the original common_mp.ff and patch_mp.ff.")
            # GameAdapter.revert removes a written file when its backup is
            # absent. That is right for new loose files, never for core zones.
            for dest in entry.written:
                if Path(dest).name not in {"common_mp.ff", "patch_mp.ff"}:
                    continue
                saved = entry.backups.get(dest)
                if not saved or not Path(saved).is_file():
                    raise SessionError(
                        f"Retail backup missing for {dest}. Nothing was restored; "
                        "keep the install record and recover the backup first.")
        notes = self.adapter(game_id).revert(entry.written, entry.backups)
        if entry.method == "core_patch":
            for dest, backup in entry.backups.items():
                target = Path(dest)
                saved = Path(backup)
                if (not target.is_file() or not saved.is_file()
                        or _file_sha256(target) != _file_sha256(saved)):
                    raise SessionError(
                        f"Restored file hash mismatch for {target}. The install record "
                        "was kept so the backup remains available.")
        self.store.clear_installed(game_id)
        self._remove_install_receipt(game_id)
        return notes

    # -- driving a running game ----------------------------------------------
    #
    # An installed mod is inert until two dvars are set, and typing them by hand
    # after every launch is the thing this replaces. Plutonium's console reads
    # input, so the commands the install dialog used to ask for can simply be
    # delivered. See codlab/games/iw5/gameconsole.py for why it needs a helper
    # process to do it.

    def export_botcal_gsc(
        self,
        game_id: str | None = None,
        *,
        out_path: str | Path | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Export a game's generated bot weapon table (e.g. T4 ``_bot_weapondata_t4.gsc``).

        When ``out_path`` is supplied, it must stay inside the workspace or match
        the module's own default repo output path (prevents arbitrary writes).
        """
        gid = game_id or (self.project.game if self.project is not None else "iw5")
        botcal = self.botcal_for(gid)
        if not hasattr(botcal, "export_weapondata_gsc"):
            raise SessionError(f"GSC bot weapon export is not supported for game {gid!r}.")
        resolved_out: Path | None = None
        if out_path is not None:
            cand = Path(out_path).resolve()
            default_out = getattr(botcal, "DEFAULT_GSC_OUT", None)
            allowed = _is_within(cand, self.config.workspace.resolve()) or (
                default_out is not None and cand == Path(default_out).resolve()
            )
            if not allowed:
                raise SessionError(
                    f"Refusing to write bot weapon GSC outside workspace or default target: {cand}"
                )
            resolved_out = cand
        return botcal.export_weapondata_gsc(self, out_path=resolved_out, body=body)

    def bot_mod(self, *, check_game: bool = True, game_id: str | None = None) -> dict[str, Any]:
        """Which bot mod is installed, and may the Bots tab act on it.

        Dispatches through the active game's adapter when it defines
        ``bot_mod_status`` (e.g. World at War T4), leaving MW3/IW5 on its
        existing ``botmod.status`` detector untouched.
        """
        gid = game_id or (self.project.game if self.project is not None else "iw5")
        adapter = self.adapter(gid)
        if hasattr(adapter, "bot_mod_status"):
            return adapter.bot_mod_status(self, game_running=None)

        from . import botmod

        running = None
        if check_game:
            try:
                from .games.iw5 import gameconsole
                running = gameconsole.is_game_running()
            except Exception:  # noqa: BLE001 - not knowing is not a failure here
                running = None
        return botmod.status(self, game_running=running)

    def game_instances(self) -> list[dict[str, Any]]:
        """Which Plutonium processes are up, and what they were started with.

        Doubles as the only chance to learn the launcher's player name: it is
        passed as ``+name`` on every launch and stored nowhere on disk, so a
        running game's command line is where it is read from. Noted here rather
        than at launch time, because the point is to pick up the name from a
        game the *launcher* started.
        """
        from .config import sanitize_player_name
        from .games.iw5 import gameconsole

        instances = gameconsole.list_instances()
        if not self.config.read_only and not sanitize_player_name(self.config.player_name, allow_unknown=True):
            for i in instances:
                if i.kind == "client" and self.config.note_launcher_name(i.name):
                    break
        return [i.as_json() for i in instances]

    def send_console(self, commands: Sequence[str],
                     pid: int | None = None) -> dict[str, Any]:
        from .games.iw5 import gameconsole

        return _console_call(gameconsole.send, list(commands), pid=pid)

    def console_tail(self, pid: int | None = None, lines: int = 40) -> dict[str, Any]:
        from .games.iw5 import gameconsole

        return _console_call(gameconsole.tail, pid=pid, lines=lines)

    def install_commands(self, mod_id: str, version: int | None = None) -> list[str]:
        """The console commands an install leaves the user to run.

        Read off the same plan the install dialog renders, so the two can never
        drift apart: whatever the adapter says to type is what gets sent.
        """
        plan = self.plan_install(mod_id, version)
        steps = [s for s in plan.manual_steps if getattr(s, "command", None)]
        return [s.command for s in steps]

    def send_install_commands(self, mod_id: str, version: int | None = None,
                              pid: int | None = None) -> dict[str, Any]:
        commands = self.install_commands(mod_id, version)
        if not commands:
            raise SessionError("This install has no console commands to send.")
        result = self.send_console(commands, pid=pid)
        result["commands"] = commands
        return result

    def _installed_parts(self, game_id: str) -> tuple[str | None, Path | None]:
        """The mod folder and config an install actually wrote.

        Read off the install record rather than re-planning, so it describes
        what is on disk now -- including after a rename.
        """
        entry = self.store.get_installed(game_id)
        if entry is None:
            return None, None
        mod_folder: str | None = None
        cfg_path: Path | None = None
        for written in entry.written:
            path = Path(written)
            if path.name == "mod.ff":
                mod_folder = path.parent.name
            elif path.suffix == ".cfg":
                cfg_path = path
        return mod_folder, cfg_path

    def installed_apply_commands(self, game_id: str = "iw5") -> list[str]:
        """What to type at a running game to make the installed mod live.

        ``fs_game``, **not** ``loadmod``. Plutonium's own ``loadmod`` command
        looks like the right tool -- it validates and reports success -- but it
        loads the mod's zone on top of the ones the menu already holds, and the
        next map load then dies on ``Exceeded limit of 240 'weapon' assets``.
        Setting the dvar is the route the install dialog has always documented,
        and it needs a game restart to take effect (NOTES: "`loadmod` at runtime
        crashes the next map load").

        The config's ``set`` lines are sent individually rather than ``exec``-ed:
        the engine's rawfile buffer is not terminated at the file's length, so
        ``exec`` of a cfg in a mod folder also runs several hundred lines of
        whatever the last rawfile parse left in the buffer.
        """
        entry = self.store.get_installed(game_id)
        mod_folder, cfg_path = self._installed_parts(game_id)
        if entry is None:
            raise SessionError(
                f"Nothing is installed for {game_id}, so there is nothing to apply.")
        if entry.method == "core_patch":
            commands: list[str] = []
        elif mod_folder is not None:
            commands = [f'fs_game "mods/{mod_folder}"']
        else:
            raise SessionError(
                f"The installed {game_id} entry has no mod fastfile to select.")
        if cfg_path is not None and cfg_path.exists():
            for raw in cfg_path.read_text("utf-8", errors="replace").splitlines():
                line = raw.split("//", 1)[0].strip()
                if line.lower().startswith("set "):
                    commands.append(line)
        return commands

    #: `fs_game is "mods/<x>"`, as the console answers it. The value is quoted
    #: and can carry colour codes, so match the quotes rather than the tail.
    _FS_GAME_ANSWER = re.compile(r'fs_game is "(?:\^\d)?([^"]*?)(?:\^\d)?"')
    #: `name is "<player>"`, as the console answers `get name`.
    _NAME_ANSWER = re.compile(r'(?:^|\s)name is "([^"]*)"')

    def read_fs_game(self, pid: int | None = None) -> tuple[int, str | None]:
        """Ask a running game which mod it has loaded (and passively learn player name).

        Doubles as the readiness probe. It is a *read*: safe to repeat while
        waiting for the main menu, which a mod switch emphatically is not --
        the console queues input during startup rather than refusing it, so a
        send-then-check readiness loop banks one switch per attempt and the game
        runs all of them at once.
        """
        from .config import sanitize_player_name
        from .games.iw5 import gameconsole

        report = _console_call(gameconsole.send, ["get fs_game", "get name"], pid=pid)
        answer = None
        learned_name = None
        for line in report.get("tail") or []:
            m = self._FS_GAME_ANSWER.search(line)
            if m:
                answer = m.group(1)
            mn = self._NAME_ANSWER.search(line)
            if mn:
                learned_name = mn.group(1)
        if (
            learned_name
            and not self.config.read_only
            and not sanitize_player_name(self.config.player_name, allow_unknown=True)
        ):
            self.config.note_launcher_name(learned_name)
        return report["pid"], answer

    def apply_installed(self, game_id: str = "iw5",
                        pid: int | None = None) -> dict[str, Any]:
        """Select the installed mod in a running game and report what took.

        The current `fs_game` is read first, so a game that already has this
        mod selected is left completely alone -- re-running is a no-op rather
        than a second filesystem restart.

        Nothing here trusts that a command worked. The switch is confirmed by
        reading `fs_game` back, and each `set` is checked for the engine's own
        refusal -- two of MW3's three proficiency dvars are cheat protected and
        fail silently otherwise.
        """
        if game_id == "t4":
            entry = self.store.get_installed("t4")
            mod_folder = f"mods/{entry.mod_id}" if entry is not None else ""
            return {
                "game": "t4",
                "ready": True,
                "applied": False,
                "supportsHotApply": False,
                "modFolder": mod_folder,
                "reason": (
                    f"World at War loads {mod_folder} at startup via +set fs_game and cannot hot-swap at the main menu. Launch or restart World at War to load it."
                    if entry is not None else "No World at War mod is currently installed."
                ),
                "tail": [],
            }
        from .games.iw5 import gameconsole

        commands = self.installed_apply_commands(game_id)
        entry = self.store.get_installed(game_id)
        mod_folder, _ = self._installed_parts(game_id)
        if entry and entry.method == "core_patch":
            not_ready = {
                "ready": False, "applied": False, "commands": [], "refused": [],
                "modFolder": None, "tail": [],
                "reason": "The game is still starting up.",
            }
            try:
                pid, current = self.read_fs_game(pid)
            except SessionError as exc:
                gone = "No Plutonium game is running" in str(exc)
                return {"pid": pid, **not_ready,
                        "reason": str(exc) if gone else not_ready["reason"]}
            if current is None:
                return {"pid": pid, **not_ready}
            report = (_console_call(gameconsole.send, commands, pid=pid)
                      if commands else {"tail": []})
            tail = list(report.get("tail") or [])
            refused = sorted({
                line.split(" is cheat protected")[0].strip().lstrip("]")
                for line in tail if " is cheat protected" in line
            })
            return {"pid": pid, "ready": True, "applied": True,
                    "commands": commands, "refused": refused, "modFolder": None,
                    "fsGame": current, "reason": "", "tail": tail[-40:]}

        load, sets = commands[0], commands[1:]
        want = f"mods/{mod_folder}"

        not_ready = {
            "ready": False, "applied": False, "commands": [], "refused": [],
            "modFolder": mod_folder, "tail": [],
            "reason": "The game is still starting up. It has to reach the main "
                      "menu before a mod can be selected.",
        }
        try:
            pid, current = self.read_fs_game(pid)
        except SessionError as exc:
            # In the first seconds of a launch the process exists but its console
            # does not yet, so attaching fails. That is "not ready", not an error
            # -- raising here would abort the caller's wait instead of retrying.
            # "Nothing is running at all" is a different thing and says so.
            gone = "No Plutonium game is running" in str(exc)
            return {"pid": pid, **not_ready,
                    "reason": str(exc) if gone else not_ready["reason"]}
        if current is None:
            # No answer means the console is not draining input yet, which is
            # what "still starting up" looks like from out here.
            return {"pid": pid, **not_ready}

        tail: list[str] = []
        if current != want:
            first = _console_call(gameconsole.send, [load], pid=pid)
            tail += list(first.get("tail") or [])
            if any("Cannot load a mod while in-game" in line for line in tail):
                return {"pid": pid, "ready": False, "applied": False,
                        "commands": [load], "refused": [], "modFolder": mod_folder,
                        "tail": tail[-40:],
                        "reason": "A mod cannot be swapped during a match. Go back "
                                  "to the main menu first."}
            # The filesystem restart floods the console; let it finish before
            # asking anything else.
            time.sleep(3.0)
            pid, current = self.read_fs_game(pid)

        applied = current == want
        sent_cmds = [load]
        if applied and sets:
            second = _console_call(gameconsole.send, sets, pid=pid)
            tail += list(second.get("tail") or [])
            sent_cmds = [load, *sets]
        refused = sorted({
            line.split(" is cheat protected")[0].strip().lstrip("]")
            for line in tail if "is cheat protected" in line
        })
        return {"pid": pid, "ready": True, "applied": applied,
                "commands": sent_cmds if applied else [load],
                "refused": refused, "modFolder": mod_folder, "fsGame": current,
                "reason": "" if applied else
                          f'fs_game came back as "{current}", not the mod.',
                "tail": tail[-40:]}

    #: Deliberately empty. `+set fs_game "mods/<mod>"` and `+exec <cfg>` on the
    #: command line look like they should work and do nothing at all: a mod
    #: cannot be selected during startup, which is exactly when a startup `+set`
    #: is applied -- the engine's own guard is `Too early to loadmod!`, and the
    #: game comes up with `fs_game is ""`. The mod is selected after the main
    #: menu instead, by `apply_installed`. See NOTES: "Selecting a mod".
    LAUNCH_STARTUP_ARGS: list[str] = []

    def launch_client(self, game_id: str = "iw5", **options: Any) -> dict[str, Any]:
        """Start the game with whatever mod is installed already selected."""
        a = self.adapter(game_id)
        if hasattr(a, "launch_client"):
            return a.launch_client(self, options)

        from .games.iw5 import gameconsole

        pluto_patch = (
            self.reapply_plutonium_patch(game_id, allow_running_skip=True)
            if game_id == "iw5" else None
        )
        install, opts = self._client_options(game_id, options, remember=True)
        result = _console_call(gameconsole.launch_client, install, opts)
        result["startup"] = list(opts.startup)
        if pluto_patch is not None:
            result["plutoniumPatch"] = pluto_patch
        return result

    def preview_client(self, game_id: str = "iw5", **options: Any) -> dict[str, Any]:
        a = self.adapter(game_id)
        if hasattr(a, "preview_client_launch"):
            return a.preview_client_launch(self, options)

        from .games.iw5 import gameconsole

        install, opts = self._client_options(game_id, options)
        try:
            apply_commands = self.installed_apply_commands(game_id)
        except SessionError:
            apply_commands = []          # nothing installed: nothing to apply
        return {
            "exe": str(gameconsole.plutonium_root() / "bin" / gameconsole.PROCESS_NAME),
            "cwd": str(gameconsole.plutonium_root()),
            "args": _console_call(gameconsole.build_client_args, install, opts),
            "startup": list(opts.startup),
            # What a mod launch does *in addition* to the command line. The UI
            # shows these next to the button that sends them: the command line
            # alone does not select a mod, and a preview that implies otherwise
            # is worse than no preview.
            "applyCommands": apply_commands,
            # How the installed mod reaches the game, so the panel can stop
            # offering to select a mod folder that a core-patch install does not
            # have. "" when nothing is installed.
            "installedMethod": (e.method if (e := self.store.get_installed(game_id)) else ""),
            # Where the name on that command line came from, so the panel can
            # say so instead of presenting a name from nowhere.
            "nameSource": self.config.name_source,
            "launcherName": self.config.auto_name,
            "detectedName": self.config.detected_name,
            "effectiveName": opts.name,
        }

    def _client_options(self, game_id: str, options: dict[str, Any],
                        *, remember: bool = False):
        """Turn a request body into ClientOptions.

        ``remember`` is off for previews on purpose: the preview refreshes on
        every keystroke, and saving there would persist half-typed arguments and
        overwrite a good value with a passing one. A launch is the deliberate
        act, so a launch is what commits.
        """
        from .config import sanitize_player_name
        from .games.iw5 import gameconsole

        options = dict(options)
        paths = self.config.paths.get(game_id)
        install = paths.install if paths else None
        if not install:
            raise SessionError(
                f"No game folder is set for {game_id}. Set it in Settings first.")

        # Typed values win for this call whether or not they are remembered,
        # so the preview always describes the launch that button would perform.
        raw_name = options.pop("name", None)
        auto_name = self.config.auto_name
        if raw_name is None:
            # No name given: use effective_name (typed override, learned console
            # name, or Bot Warfare Reborn's saved player name).
            name = self.config.effective_name
        else:
            typed = sanitize_player_name(raw_name, allow_unknown=True)
            # Clearing the box falls back to any auto-detected name rather than
            # dropping the user into "Unknown Soldier".
            name = typed or auto_name
        args = options.pop("args", None)
        args = self.config.launch_args if args is None else str(args)
        if remember and not self.config.read_only:
            changed = False
            if raw_name is not None:
                typed = sanitize_player_name(raw_name, allow_unknown=True)
                # A name typed back identically to the auto-detected name is not
                # a choice to pin it: keep player_name empty so future name
                # changes continue tracking automatically.
                new_player_name = "" if (not typed or typed == auto_name) else typed
                if new_player_name != self.config.player_name:
                    self.config.player_name = new_player_name
                    changed = True
            if args != self.config.launch_args:
                self.config.launch_args = args
                changed = True
            if changed:
                self.config.save()

        options["name"] = name
        if "startup" in options:
            startup = list(options["startup"])
        else:
            startup = list(self.LAUNCH_STARTUP_ARGS) + _console_call(
                gameconsole.split_startup_args, args)
        if (game_id == "iw5" and self._installed_raw_statstable(game_id)
                and "com_loadrawstringtables" not in {str(v).lower() for v in startup}):
            # Belt and braces, not a requirement. Plutonium parses the loose
            # mp/statstable.csv at startup on its own even with no such dvar on
            # the command line or archived. This stays
            # because it costs nothing and one machine's Plutonium build is not
            # every build; nothing may be written that depends on it.
            startup = ["+set", "com_loadRawStringtables", "1", *startup]
        options["startup"] = startup

        known = {f.name for f in dataclasses.fields(gameconsole.ClientOptions)}
        unknown = set(options) - known
        if unknown:
            raise SessionError(f"Unknown launch option(s): {', '.join(sorted(unknown))}")
        return install, gameconsole.ClientOptions(**options)

    def _installed_raw_statstable(self, game_id: str) -> Path | None:
        """Return the installed loose menu table recorded in the install ledger."""
        entry = self.store.get_installed(game_id)
        if entry is None:
            return None
        for written in entry.written:
            path = Path(written)
            if path.name.lower() == "statstable.csv" and path.parent.name.lower() == "mp":
                return path if path.is_file() else None
        return None

    def launch_dedicated(self, game_id: str = "iw5", **options: Any) -> dict[str, Any]:
        """Start a local dedicated server, isolated to loopback by default."""
        a = self.adapter(game_id)
        if hasattr(a, "launch_dedicated"):
            return a.launch_dedicated(self, options)

        from .games.iw5 import gameconsole

        pluto_patch = (
            self.reapply_plutonium_patch(game_id, allow_running_skip=True)
            if game_id == "iw5" else None
        )
        install, opts = self._dedicated_options(game_id, options)
        result = _console_call(gameconsole.launch_dedicated, install, opts)
        if pluto_patch is not None:
            result["plutoniumPatch"] = pluto_patch
        return result

    def preview_dedicated(self, game_id: str = "iw5", **options: Any) -> dict[str, Any]:
        """The exact command a launch would run, without running it.

        Built by the same code path as the launch so the two cannot drift: a
        preview that is assembled separately is a preview of nothing.
        """
        a = self.adapter(game_id)
        if hasattr(a, "preview_dedicated_launch"):
            return a.preview_dedicated_launch(self, options)

        from .games.iw5 import gameconsole

        install, opts = self._dedicated_options(game_id, options)
        args = list(_console_call(gameconsole.build_dedicated_args, install, opts))
        return {
            "exe": str(gameconsole.plutonium_root() / "bin" / gameconsole.PROCESS_NAME),
            "cwd": str(gameconsole.plutonium_root()),
            "args": args,
            "connect": f"connect {opts.net_ip}:{int(opts.port)}",
            "warnings": gameconsole.isolation_warnings(opts),
        }

    def _dedicated_options(self, game_id: str, options: dict[str, Any]):
        from .games.iw5 import gameconsole

        options = dict(options)
        paths = self.config.paths.get(game_id)
        install = paths.install if paths else None
        if not install:
            raise SessionError(
                f"No game folder is set for {game_id}. Set it in Settings first.")

        # Run whatever is installed, so the server is testing the mod rather
        # than stock. The user can still override it explicitly.
        if "fs_game" not in options:
            entry = self.store.get_installed(game_id)
            adapter = (self._adapter_for(game_id, entry.mod_id)
                       if entry and entry.method != "core_patch" else None)
            slug = getattr(adapter, "mod_slug", None)
            if slug:
                options["fs_game"] = f"mods/{slug}"

        known = {f.name for f in dataclasses.fields(gameconsole.DedicatedOptions)}
        unknown = set(options) - known
        if unknown:
            raise SessionError(f"Unknown server option(s): {', '.join(sorted(unknown))}")
        return install, gameconsole.DedicatedOptions(**options)


def _console_call(fn, *args, **kwargs):
    """Run a gameconsole call, reporting its failures as things the user can fix.

    Every ConsoleError is already phrased for a person -- "no game is running",
    "that port is outside 1024-65535" -- so it becomes a SessionError (a 400)
    rather than an unhandled 500 with a traceback.
    """
    from .games.iw5.gameconsole import ConsoleError

    try:
        return fn(*args, **kwargs)
    except ConsoleError as exc:
        raise SessionError(str(exc)) from exc


def _call(fn, *args, **kwargs):
    """Call ``fn``, dropping keyword arguments it does not accept.

    Only Modern Warfare 3 has proficiencies; the Black Ops adapter's plan and
    apply take the same shape without them, and this keeps the caller from
    having to know which is which.
    """
    import inspect

    params = inspect.signature(fn).parameters
    allowed = {k: v for k, v in kwargs.items() if k in params}
    return fn(*args, **allowed)


def _clone_weapons(src: Mapping[str, Weapon]) -> dict[str, Weapon]:
    return {k: Weapon.from_json(v.as_json()) for k, v in src.items()}


def _coerce_delta(schema: GameSchema, field_name: str, op: str, value: Any) -> Any:
    """Coerce a *delta's* value, which is not always the field's own type.

    A multiplier is always a ratio: rounding "x0.9" to an int field's type gives
    x1 and silently throws the edit away. An additive offset does share the
    field's type, and a SET is literally the field's value.
    """
    if op == "mul":
        try:
            return float(value)
        except (TypeError, ValueError):
            raise SessionError(f"{field_name}: {value!r} is not a valid multiplier")
    return _coerce(schema, field_name, value)


def _coerce(schema: GameSchema, field_name: str, value: Any) -> Any:
    spec = schema.field_map().get(field_name)
    if spec is None:
        return value
    try:
        if spec.type == "int":
            return int(round(float(value)))
        if spec.type == "float":
            return float(value)
        if spec.type == "bool":
            return bool(value) if not isinstance(value, str) else value.lower() in ("1", "true", "yes")
    except (TypeError, ValueError):
        raise SessionError(f"{field_name} expects a {spec.type}, got {value!r}")
    return value


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _empty_paths():
    from .games.base import Paths

    return Paths()


def read_only_problems(*, read_only: bool = True) -> list[str]:
    """Does opening a workspace read-only, and reading stock from it, leave it as it was?

    Made-up workspaces in a temporary folder, each with what a real one has
    while a weapon patch is installed: game files that are not the retail ones,
    the retail ones kept as backups, the install ledger that says so, and a
    settings file as a person might have left it (a key this version does not
    keep). Every file is listed by its bytes and its time and every folder by
    its name, before and after.

    * A workspace NOBODY HAS READ STOCK IN: a reader asks for the stock
      fingerprint and for stock. Both are places where an ordinary session
      writes (its cache folder; the backups copied under the names the
      unpacker wants; then the import). The reader must refuse and make nothing.
    * A workspace AN ORDINARY SESSION HAS READ STOCK IN ONCE, as a spare is
      primed: a reader must then read stock, and change nothing.
    * Then what a reader refuses without a trace: importing once the parse of
      stock is gone, reading a backup's copy that is no longer the backup's,
      saving its settings, and going on with defaults when the settings cannot
      be read.
    * And an ordinary session: it saves its settings once, leaves a file that
      already says the same alone, and still saves a setting that changed.

    ``read_only=False`` is the control, for the caller that has to see this
    fail: an ordinary session where the reader stood must be reported.
    """
    import importlib
    import os
    import tempfile

    from .config import CONFIG_NAME, ConfigUnreadable

    importlib.import_module(__package__ + ".games")      # importing registers the game adapters
    problems: list[str] = []
    odd_settings = ""

    def make(top: Path) -> Path:
        """A made-up game, storage and workspace under ``top``; the workspace."""
        nonlocal odd_settings
        ws, zone = top / "workspace", top / "game" / "zone" / "english"
        for folder in (ws / "backups" / "iw5", zone, top / "storage"):
            folder.mkdir(parents=True)
        backups = {}
        for name in ("common_mp.ff", "patch_mp.ff"):
            (zone / name).write_bytes(b"a zone with a mod in it: " + name.encode())
            saved = ws / "backups" / "iw5" / ("retail__" + name)
            saved.write_bytes(b"the retail zone: " + name.encode())
            backups[str(zone / name)] = str(saved)
        (ws / "installed.json").write_text(json.dumps({"schema": 1, "entries": [
            {"game": "iw5", "modId": "made-up", "version": 1, "method": "core_patch",
             "written": list(backups), "backups": backups}]}), encoding="utf-8")
        places = {"install": str(top / "game"), "storage": str(top / "storage")}
        odd_settings = json.dumps({"theme": "acid", "aKeyOfAnotherVersion": 1, "port": 8799,
                                   "paths": {"iw5": places}})
        (ws / CONFIG_NAME).write_text(odd_settings, encoding="utf-8")
        return ws

    def listing(top: Path) -> dict[str, Any]:
        return {p.relative_to(top).as_posix():
                ("folder" if p.is_dir() else (p.read_bytes(), p.stat().st_mtime_ns))
                for p in sorted(top.rglob("*"))}

    def changed(top: Path, before: dict[str, Any]) -> str:
        after = listing(top)
        return ", ".join(sorted(k for k in set(before) | set(after)
                                if before.get(k) != after.get(k))[:6])

    def refuses(ws: Path, what: str) -> None:
        try:
            App(ws, read_only=True).import_stock("iw5")
            problems.append(f"{what}: a read-only session read or imported stock all the same")
        except ReadOnlyWorkspace:
            pass
        except Exception as exc:  # noqa: BLE001 - whatever it is, it is the finding
            problems.append(f"{what}: a read-only session did not refuse but failed: {exc!r}")

    with tempfile.TemporaryDirectory(prefix="codlab-readonly-") as tmp:
        # -- a workspace nobody has read stock in
        fresh_top = Path(tmp) / "fresh"
        fresh = make(fresh_top)
        before = listing(fresh_top)
        if read_only:
            App(fresh, read_only=True).adapter("iw5").stock_cache_key()
            refuses(fresh, "a workspace with no parse of stock")
        else:
            App(fresh).adapter("iw5").stock_cache_key()
        if changed(fresh_top, before):
            problems.append("asking a workspace nobody had read stock in changed "
                            + changed(fresh_top, before))

        # -- a workspace an ordinary session has read stock in once
        top = Path(tmp) / "primed"
        ws = make(top)
        key = f"{App(ws).adapter('iw5').stock_cache_key()}-v{IMPORT_CACHE_VERSION}"
        parse = ws / "cache" / f"iw5-{key}.json"
        parse.parent.mkdir(parents=True, exist_ok=True)
        parse.write_text(json.dumps({"key": key, "weapons": {}}), encoding="utf-8")
        (ws / CONFIG_NAME).write_text(odd_settings, encoding="utf-8")   # as a person left it
        before = listing(top)
        try:
            if App(ws, read_only=read_only).import_stock("iw5") != {}:
                problems.append("stock was not read from the workspace's own parse of it")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"reading stock from a workspace that holds it failed: {exc!r}")
        if changed(top, before):
            problems.append("opening a workspace and reading stock changed " + changed(top, before))
        if not read_only:
            return problems

        # -- what a reader refuses, each without a trace
        parse.rename(parse.with_suffix(".aside"))
        before = listing(top)
        refuses(ws, "with the parse of stock gone")
        if changed(top, before):
            problems.append("a refused import changed " + changed(top, before))
        parse.with_suffix(".aside").rename(parse)

        saved = ws / "backups" / "iw5" / "retail__patch_mp.ff"
        os.utime(saved, ns=(2_000_000_000, 2_000_000_000))     # the backup is another file now
        before = listing(top)
        refuses(ws, "with a backup's copy that is no longer the backup's")
        if changed(top, before):
            problems.append("a refused read of stock changed " + changed(top, before))

        try:
            App(ws, read_only=True).config.save()
            problems.append("a read-only session saved its settings")
        except RuntimeError:
            pass
        if changed(top, before):
            problems.append("a refused save changed " + changed(top, before))
        (ws / CONFIG_NAME).write_text("{ these are not settings", encoding="utf-8")
        before = listing(top)
        try:
            App(ws, read_only=True)
            problems.append("settings that cannot be read were taken as defaults")
        except ConfigUnreadable:
            pass
        if changed(top, before):
            problems.append("settings that cannot be read were replaced: " + changed(top, before))

        # -- an ordinary session and its settings file. The time is set back so
        #    that a second write would show.
        plain = Path(tmp) / "plain"
        Config.load(plain)
        settings = plain / CONFIG_NAME
        os.utime(settings, ns=(1_000_000_000, 1_000_000_000))
        again = Config.load(plain)
        if settings.stat().st_mtime_ns != 1_000_000_000:
            problems.append("an ordinary load saved settings that had not changed")
        again.port = 8798
        again.save()
        if json.loads(settings.read_text("utf-8")).get("port") != 8798:
            problems.append("a changed setting was not saved")
    return problems

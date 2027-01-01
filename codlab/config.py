"""Where things live on this machine, and how that gets remembered.

Paths are auto-detected on first run and then persisted, so a user with the
games somewhere unusual sets them once in the UI and never thinks about it.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .games.base import Paths

CONFIG_NAME = "codlab.config.json"


class ConfigUnreadable(ValueError):
    """The settings file is there and cannot be read as settings.

    Raised only for a read-only load. An ordinary start goes on with defaults
    and saves them, which is the right answer for a person at the Lab and the
    wrong one for a reader that was asked to leave the workspace alone.
    """

# Ordered guesses, first hit wins. Steam's default library plus the usual
# alternates people end up with.
_STEAM_LIBRARIES = [
    r"C:\Program Files (x86)\Steam\steamapps\common",
    r"C:\Program Files\Steam\steamapps\common",
    r"D:\Steam\steamapps\common",
    r"D:\SteamLibrary\steamapps\common",
    r"E:\SteamLibrary\steamapps\common",
]

_GAME_DIRS = {
    "iw5": ["Call of Duty Modern Warfare 3", "Call of Duty  Modern Warfare 3"],
    "t4": ["Call of Duty World at War"],
}


def _plutonium_root() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Plutonium"


# Plutonium's launcher records the folder it actually loads, per game.
_PLUTONIUM_PATH_KEYS = {"t4": "t4Path", "t5": "t5Path", "t6": "t6Path", "iw5": "iw5Path"}


def plutonium_install(game_id: str) -> Path | None:
    """The game folder Plutonium itself is configured to load.

    Preferred over any Steam guess. Since Steam's 64-bit MW3 rebuild the
    Steam copy is often *not* the folder Plutonium uses -- and pointing the
    Weapon Lab at the rebuild reads wrong-vintage fastfiles and a 64-bit exe
    that the dvar scan silently gets nothing out of.
    """
    key = _PLUTONIUM_PATH_KEYS.get(game_id)
    if not key:
        return None
    try:
        raw = json.loads((_plutonium_root() / "config.json").read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    value = str(raw.get(key) or "").strip()
    if not value:
        return None
    p = Path(value)
    return p if p.is_dir() else None


def detect_install(game_id: str) -> Path | None:
    p = plutonium_install(game_id)
    if p is not None:
        return p
    for lib in _STEAM_LIBRARIES:
        for name in _GAME_DIRS.get(game_id, []):
            p = Path(lib) / name
            if p.exists():
                return p
    # Fall back to scanning any Steam library folders declared in libraryfolders.vdf.
    for lib in _steam_library_folders():
        for name in _GAME_DIRS.get(game_id, []):
            p = lib / name
            if p.exists():
                return p
    return None


def _steam_registry_roots() -> list[Path]:
    """Read Steam's install folder from the Windows Registry, when available."""
    try:
        import winreg
    except ImportError:
        return []
    roots: list[Path] = []
    seen: set[str] = set()
    lookups = (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
    )
    for hive, subkey, value_name in lookups:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                val, _ = winreg.QueryValueEx(key, value_name)
        except OSError:
            continue
        text = str(val or "").strip()
        if not text:
            continue
        p = Path(text)
        norm = str(p).casefold()
        if norm not in seen:
            seen.add(norm)
            roots.append(p)
    return roots


def _steam_library_folders() -> list[Path]:
    out: list[Path] = []
    seen_roots: set[str] = set()
    seen_libs: set[str] = set()
    roots: list[Path] = []
    for base in (*_steam_registry_roots(),
                 Path(r"C:\Program Files (x86)\Steam"),
                 Path(r"C:\Program Files\Steam")):
        norm = str(base).casefold()
        if norm not in seen_roots:
            seen_roots.add(norm)
            roots.append(base)
    for base in roots:
        common = base / "steamapps" / "common"
        norm_common = str(common).casefold()
        if norm_common not in seen_libs:
            seen_libs.add(norm_common)
            out.append(common)
        vdf = base / "steamapps" / "libraryfolders.vdf"
        if not vdf.exists():
            continue
        try:
            text = vdf.read_text("utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if '"path"' not in line:
                continue
            parts = line.split('"')
            if len(parts) >= 4:
                lib = Path(parts[3].replace("\\\\", "\\")) / "steamapps" / "common"
                norm_lib = str(lib).casefold()
                if norm_lib not in seen_libs:
                    seen_libs.add(norm_lib)
                    out.append(lib)
    return out


def detect_storage(game_id: str) -> Path | None:
    p = _plutonium_root() / "storage" / game_id
    return p if p.exists() else None


_UNSAFE_NAME_CHARS = set('";\\')


def sanitize_player_name(raw: Any, *, allow_unknown: bool = False) -> str:
    """Clean a player name for safe Plutonium LAN launch flags (`+name` / `-name`).

    Trims outer ASCII whitespace, rejects control chars (<0x20, 0x7F) and shell/console
    injection chars (`"`, `;`, `\\`), caps cleanly to <=32 UTF-8 bytes without splitting
    multi-byte sequences, and rejects default `"Unknown Soldier"` when auto-detecting.
    """
    text = str(raw or "").strip(" \t")
    if not text:
        return ""
    for ch in text:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or ch in _UNSAFE_NAME_CHARS:
            return ""
    encoded = text.encode("utf-8")
    if len(encoded) > 32:
        cut = 32
        while cut > 0 and (encoded[cut] & 0xC0) == 0x80:
            cut -= 1
        text = encoded[:cut].decode("utf-8", errors="ignore").rstrip(" \t")
    if not text:
        return ""
    if not allow_unknown and text.casefold() == "unknown soldier":
        return ""
    return text


def _bwr_updater_prefs_path() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "BotWarfareReborn" / "updater.json"


def _detect_bwr_player_name_with_mtime() -> tuple[str, float]:
    """Read the last player name and file mtime from Bot Warfare Reborn's ``updater.json``.

    Safe read-only disk fallback: never inspects Plutonium process command lines or
    ``storage/demonware``. Returns ``("", 0.0)`` when absent, unreadable, or
    ``"Unknown Soldier"``.
    """
    prefs = _bwr_updater_prefs_path()
    try:
        mtime = float(prefs.stat().st_mtime)
        raw = json.loads(prefs.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return "", 0.0
    if not isinstance(raw, dict):
        return "", 0.0
    clean = sanitize_player_name(raw.get("last_player_name"), allow_unknown=False)
    if not clean:
        return "", 0.0
    return clean, mtime


def detect_bwr_player_name() -> str:
    """Read the last player name persisted by Bot Warfare Reborn (`updater.json`), if any.

    Safe read-only disk fallback: never inspects Plutonium process command lines or
    `storage/demonware`. Returns `""` when absent, unreadable, or `"Unknown Soldier"`.
    """
    return _detect_bwr_player_name_with_mtime()[0]


CRT_MODES = ("off", "scopes", "screen")


def crt_mode(value: Any) -> str:
    """The CRT setting as one of CRT_MODES.

    It was a boolean before it had three positions, and ``true`` then meant
    the whole screen, so an old config keeps exactly what it showed.
    """
    if value is True:
        return "screen"
    if isinstance(value, str) and value in CRT_MODES:
        return value
    return "off"


@dataclass(slots=True)
class Config:
    """User settings, persisted next to the workspace."""

    workspace: Path
    paths: dict[str, Paths] = field(default_factory=dict)
    # Never write into the Steam install, even if an adapter would prefer to.
    protect_install: bool = True
    port: int = 8770
    open_browser: bool = True
    # Plutonium stores no player name of its own -- the launcher passes it as
    # `+name` on every launch -- so a launch from here has to carry one too.
    # Empty means "whatever the launcher uses": see `launcher_name` below, and
    # note that an empty effective name puts no `+name` on the command line at
    # all rather than an empty one.
    player_name: str = ""
    # The name last seen on a running Plutonium process's command line, which is
    # the only place the launcher's name can be read -- it lives behind the
    # account token and is written nowhere on disk. Observed, never typed and
    # never shipped: a default here would hard-code one machine's player into
    # everybody else's build.
    launcher_name: str = ""
    # Epoch timestamp when ``launcher_name`` was last observed, so a fresher
    # rename persisted in Bot Warfare Reborn's ``updater.json`` takes precedence.
    launcher_name_ts: float = 0.0
    # Extra `+`/`-` arguments to put on every launch command line, as typed.
    # Kept verbatim rather than parsed so the field reads back the way it was
    # written; the launch splits it.
    launch_args: str = ""
    # Offer games whose adapter is marked `released = False` (Black Ops, for
    # v1). Deliberately not in the Settings UI: it exposes a game the release
    # does not support, so turning it on is an edit to this file made by someone
    # who knows what they are opting into.
    show_unreleased_games: bool = False
    # Always install through the rebuilt core patch, even when a mod folder
    # would carry the edit. A server wants this: a patch is loaded by every
    # client that connects, with no mod to select. Ignored in the other
    # direction -- when an edit *requires* the patch, this cannot turn it off.
    prefer_core_patch: bool = False
    # Which look the UI wears: "fieldunit" (the Win98-and-test-equipment one),
    # "acid" (the record-sleeve one, with the weapon printed in halftone), or
    # "ordnance" (the WWII tactile workbench / Ordnance Desk look).
    # Only a name: the stylesheet decides what it means, and an unknown value
    # opens in Field Unit in the browser. That includes "classic", the dark
    # look that was once a third choice and is still saved in older configs.
    theme: str = "fieldunit"
    # The Field Unit look's CRT: "off", "scopes" (the charts' glass curved,
    # nothing else) or "screen" (that plus scanlines, vignette and rounded
    # corners over the whole window). Off by default: the curve is a filter
    # pass on every animated chart frame.
    crt: str = "off"
    # Whether the stat editor opens showing every field, including the ones a
    # weapon shares with nearly every stock weapon like it. Off: those rows are
    # left out until the pane's All fields switch brings them back, which is a
    # view of the moment and never writes this.
    all_fields: bool = False
    # What a standing hip spread edit does to crouch and prone when a session
    # starts: set them to match it (and their recovery multipliers to 1), or
    # scale them with it. Off, so a gun's own stance steps survive until
    # someone chooses otherwise. The Spread drawer's switch never writes this.
    match_stances: bool = False
    # Loaded by a reader that must leave the workspace exactly as it found it
    # (tools/check.py). Nothing was saved on the way in and save() refuses.
    # Not a setting and never written to the file.
    read_only: bool = False

    @classmethod
    def load(cls, workspace: str | Path, *, read_only: bool = False) -> "Config":
        """The settings of a workspace, made if there are none.

        An ordinary load makes the workspace folder and saves the settings back,
        which fills in a path that was detected and drops what this version no
        longer keeps. ``save`` writes only when the serialized content actually
        differs, so read-only opens do not touch the settings file's mtime.

        ``read_only`` is for a reader: no folder is made, nothing is saved, and
        a settings file that cannot be read is an error (``ConfigUnreadable``)
        instead of a reason to carry on with defaults.
        """
        ws = Path(workspace)
        if not read_only:
            ws.mkdir(parents=True, exist_ok=True)
        f = ws / CONFIG_NAME
        raw: dict[str, Any] = {}
        preserve_existing_on_error = False
        if f.exists():
            try:
                parsed = json.loads(f.read_text("utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                if read_only:
                    raise ConfigUnreadable(
                        f"{f} cannot be read as settings ({exc}); a read-only session "
                        "does not go on with defaults in their place") from exc
                # Do not silently overwrite a transiently unreadable or hand-edited
                # config file with defaults.
                parsed = {}
                preserve_existing_on_error = True
            if not isinstance(parsed, dict):
                if read_only:
                    raise ConfigUnreadable(f"{f} does not hold settings; a read-only session "
                                           "does not go on with defaults in their place")
                parsed = {}
                preserve_existing_on_error = True
            raw = parsed

        # Ensure game adapters are registered before discovering supported game IDs.
        import importlib
        importlib.import_module("codlab.games")
        from .games.base import adapter_types

        game_ids = list(adapter_types().keys()) or ["iw5"]
        paths: dict[str, Paths] = {}
        stored = raw.get("paths", {})
        if not isinstance(stored, dict):
            stored = {}
        for game_id in game_ids:
            s = stored.get(game_id, {})
            if not isinstance(s, dict):
                s = {}
            install = Path(s["install"]) if s.get("install") else detect_install(game_id)
            storage = Path(s["storage"]) if s.get("storage") else detect_storage(game_id)
            paths[game_id] = Paths(install=install, storage=storage)

        raw_launcher_name = raw.get("launcherName", "")
        raw_launcher_ts = raw.get("launcherNameTs")
        launcher_name_ts = 0.0
        if raw_launcher_ts is not None:
            try:
                launcher_name_ts = max(0.0, float(raw_launcher_ts))
            except (TypeError, ValueError):
                launcher_name_ts = 0.0
        elif sanitize_player_name(raw_launcher_name, allow_unknown=False) and f.exists():
            try:
                launcher_name_ts = float(f.stat().st_mtime)
            except OSError:
                launcher_name_ts = 0.0

        cfg = cls(
            workspace=ws,
            paths=paths,
            protect_install=raw.get("protectInstall", True),
            port=raw.get("port", 8770),
            open_browser=raw.get("openBrowser", True),
            player_name=raw.get("playerName", ""),
            launcher_name=raw_launcher_name,
            launcher_name_ts=launcher_name_ts,
            launch_args=raw.get("launchArgs", ""),
            show_unreleased_games=raw.get("showUnreleasedGames", False),
            prefer_core_patch=raw.get("preferCorePatch", False),
            theme=str(raw.get("theme") or "fieldunit"),
            crt=crt_mode(raw.get("crt")),
            all_fields=bool(raw.get("allFields", False)),
            match_stances=bool(raw.get("matchStances", False)),
            read_only=read_only,
        )
        if not read_only and not preserve_existing_on_error:
            cfg.save()
        return cfg

    #: Keys `as_json` computes for the UI that are not settings. They are left
    #: out of the saved file: a derived value written to a file people hand-edit
    #: goes stale the moment they change what it was derived from, and nothing
    #: reads it back, so it would be a lie with no consequence -- which is the
    #: kind that survives longest.
    _DERIVED_KEYS = ("effectiveName", "detectedName", "nameSource")

    def save(self) -> None:
        """Write the settings, unless the file already holds exactly them."""
        if self.read_only:
            raise RuntimeError("this workspace was opened read-only; its settings are not saved")
        f = self.workspace / CONFIG_NAME
        data = {k: v for k, v in self.as_json().items() if k not in self._DERIVED_KEYS}
        # The bytes a text write puts on disk: its newlines become the platform's.
        payload = json.dumps(data, indent=2).replace("\n", os.linesep).encode("utf-8")
        try:
            if f.read_bytes() == payload:
                return
        except OSError:
            pass
        from .modstore import atomic_write_bytes

        atomic_write_bytes(f, payload)

    @property
    def detected_name(self) -> str:
        """Auto-detected player name from Bot Warfare Reborn's updater prefs, if present."""
        return detect_bwr_player_name()

    def _resolve_auto_name(self) -> tuple[str, str]:
        """Resolve best non-typed name + source, preferring whichever record is fresher."""
        launcher = sanitize_player_name(self.launcher_name, allow_unknown=False)
        bwr, bwr_mtime = _detect_bwr_player_name_with_mtime()
        if launcher and bwr:
            if bwr_mtime > self.launcher_name_ts:
                return bwr, "bwr"
            return launcher, "launcher"
        if launcher:
            return launcher, "launcher"
        if bwr:
            return bwr, "bwr"
        return "", "none"

    @property
    def auto_name(self) -> str:
        """Best non-typed player name: fresher of console-learned name and BWR prefs."""
        return self._resolve_auto_name()[0]

    @property
    def name_source(self) -> str:
        """Where ``effective_name`` came from: ``typed``, ``launcher``, ``bwr``, or ``none``."""
        if sanitize_player_name(self.player_name, allow_unknown=True):
            return "typed"
        return self._resolve_auto_name()[1]

    @property
    def effective_name(self) -> str:
        """The name a launch from here would actually carry.

        A name typed in Weapon Lab wins, because it was typed on purpose.
        Otherwise a name learned from a running game's console or persisted by
        Bot Warfare Reborn is used. Both empty is a normal state and not an error:
        the launch then omits ``+name`` / ``-name`` entirely.
        """
        return sanitize_player_name(self.player_name, allow_unknown=True) or self.auto_name

    def note_launcher_name(self, name: str | None) -> bool:
        """Remember a valid player name observed from a running game (ignoring Unknown Soldier).

        Returns whether anything changed, so callers only pay for a write when
        it is a new name (or refreshes an entry shadowed by a newer BWR prefs file).
        """
        clean = sanitize_player_name(name, allow_unknown=False)
        if not clean:
            return False
        _, bwr_mtime = _detect_bwr_player_name_with_mtime()
        if clean == self.launcher_name and self.launcher_name_ts >= bwr_mtime:
            return False
        self.launcher_name = clean
        self.launcher_name_ts = time.time()
        self.save()
        return True

    def set_path(self, game_id: str, *, install: str | None = None,
                 storage: str | None = None) -> None:
        p = self.paths.setdefault(game_id, Paths())
        if install is not None:
            p.install = Path(install) if install else None
        if storage is not None:
            p.storage = Path(storage) if storage else None
        self.save()

    def as_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "workspace": str(self.workspace),
            "protectInstall": self.protect_install,
            "port": self.port,
            "openBrowser": self.open_browser,
            "playerName": self.player_name,
            "launcherName": self.launcher_name,
            "detectedName": self.detected_name,
            "nameSource": self.name_source,
            "effectiveName": self.effective_name,
            "launchArgs": self.launch_args,
            "showUnreleasedGames": self.show_unreleased_games,
            "preferCorePatch": self.prefer_core_patch,
            "theme": self.theme,
            "crt": self.crt,
            "allFields": self.all_fields,
            "matchStances": self.match_stances,
            "paths": {
                g: {
                    "install": str(p.install) if p.install else None,
                    "storage": str(p.storage) if p.storage else None,
                }
                for g, p in self.paths.items()
            },
        }
        if self.launcher_name and self.launcher_name_ts > 0.0:
            out["launcherNameTs"] = self.launcher_name_ts
        return out

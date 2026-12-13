"""What bot mod is on this machine, and can the Lab write to it?

The Bots tab exists to calibrate Bot Warfare to the open weapon mod. Nothing in
codlab had ever been told what an installed bot mod looks like, so the tab was
live whenever the game was MW3 -- `botsAvailable()` was `S.game === 'iw5'` and
nothing more -- and with no mod present it still measured a full calibration
table and reported "the bots are running the mod's own defaults for every
weapon", which asserts the existence of bots that are not there.

That is the whole reason for this module. It answers one question, cheaply
enough to ask on every tab open: **which bot mod is installed, and is it one
this calibration bridge can write to?**

Detection is a zip directory read. `z_svr_bots.iwd` is a plain zip, so the
member list is a seek to the end of the file, and the two members worth opening
are a few KB. No game, no server, no subprocess -- except the optional check for
a running MW3, which the caller asks for explicitly because it costs a
PowerShell round trip and the rest of this does not.

**codlab learns about the mod; the mod never learns about codlab.** Everything
here reads: a path from the user's Plutonium storage, and bytes out of an
archive the mod's own build wrote. The two ship as separate repos and this is
the only seam.
"""

from __future__ import annotations

import json
import subprocess
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: The archive Plutonium loads the bot mod from, in `storage/iw5`.
IWD_NAME = "z_svr_bots.iwd"

#: The member whose presence separates this fork from upstream Bot Warfare:
#: `bot_cal_row(` is the calibration table's row constructor and exists in no
#: upstream release. Sniffing for a function name is a poor way to identify a
#: build -- see `VERSION_MEMBER` -- but it is the only way that works on the
#: releases already in the wild, and it is exactly right about the one thing it
#: is asked: can this mod read a generated table at all.
CAL_MEMBER = "maps/mp/bots/_bot_weaponcal.gsc"
CAL_MARKER = b"bot_cal_row("

#: The generated table itself, when one has already been installed.
TABLE_MEMBER = "maps/mp/bots/_bot_weapondata.gsc"

#: Written by the mod's `build.py` so a shipped `.iwd` can name itself. Absent
#: from early unversioned builds, which is why nothing here *requires*
#: it: an unversioned archive that carries `CAL_MARKER` is still this fork, just
#: one that cannot say which release it is.
#:
#: The format is `key=value` lines, because the obvious alternative -- "the
#: first line is the version" -- puts whatever else the file grows straight into
#: the UI the first time somebody adds a second line. Unknown keys are ignored,
#: so the mod can add to it without this needing to change.
VERSION_MEMBER = "version.txt"

#: Public repository for Bot Warfare Reborn.
BOT_MOD_GITHUB_URL = "https://github.com/FoxAndBirch/bot-warfare-reborn"
PLUTONIUM_URL = "https://plutonium.pw/"
MOD_NAME = "Bot Warfare Reborn"

#: Can codlab deliver a generated table into an **installed** `.iwd` with no
#: source tree beside it?
#:
#: Standalone releases write per-mod ``botcal.dat`` (``BOTCAL-DATA 1``) files
#: beside each installed mod (``mods/<slug>/botcal.dat``) so Bot Warfare Reborn
#: loads the mod's calibration automatically for Mod Folder installs without
#: repacking ``z_svr_bots.iwd``.
CAN_WRITE_IWD = False
CAN_WRITE_BOTCAL_DAT = True

#: Every state, in the order they are tested. `locked` is not a kind of mod --
#: it is a kind of *moment* -- so it rides alongside `mod` rather than replacing
#: the knowledge of what is installed: the panel still wants to name the version
#: while it tells you to close the game.
STATES = ("source", "no_plutonium", "absent", "unreadable", "stock", "lively", "locked")


@dataclass(slots=True)
class BotMod:
    """What was found, and what the Bots tab may therefore do."""

    state: str
    #: What is actually installed, kept separate from `state` so `locked` does
    #: not erase it. One of "source", "stock", "lively", or "" for nothing.
    mod: str = ""
    path: Path | None = None
    version: str = ""
    #: The commit the archive was built from, when it says. Useful exactly when
    #: `version` is empty: an untagged build is still identifiable.
    source_sha: str = ""
    #: Whether a generated table can be written *somewhere the game will read*.
    can_calibrate: bool = False
    #: Whether the Bots view may offer its calibration, blocklist and simulator
    #: tools at all. This is broader than ``can_calibrate``: a released build
    #: can still inspect a compatible installed mod even when Weapon Lab cannot
    #: yet write a new table into its archive.
    can_use_tools: bool = False
    #: Why not, in words the panel can show as-is.
    blocked_reason: str = ""
    headline: str = ""
    detail: str = ""
    #: {label, url} for the one thing to go and do. Empty when there is nothing
    #: useful to link to.
    link: dict[str, str] = field(default_factory=dict)
    #: How calibration is delivered: ``"source"`` (pack swap), ``"botcal_dat"``
    #: (per-mod ``mods/<slug>/botcal.dat``), or ``""``.
    delivery: str = ""

    def as_json(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "mod": self.mod,
            "path": str(self.path) if self.path else None,
            "version": self.version,
            "sourceSha": self.source_sha,
            "canCalibrate": self.can_calibrate,
            "canUseTools": self.can_use_tools,
            "blockedReason": self.blocked_reason,
            "headline": self.headline,
            "detail": self.detail,
            "link": self.link or None,
            "delivery": self.delivery,
        }


def source_tree(root: Path | None) -> Path | None:
    """The mod's source checkout, when this copy of codlab sits beside one.

    Developer mode: the table is written straight into `src/` and `build.py`
    packs and installs it, which is how this repo has always worked. A released
    codlab has no such tree and takes the installed-archive path instead.
    """
    if root is None:
        return None
    src = Path(root) / "botwarfare"
    return src if (src / "build.py").is_file() and (src / "src").is_dir() else None


def detect(storage: Path | str | None, *, source_root: Path | None = None,
           game_running: bool | None = None,
           installed_method: str = "") -> BotMod:
    """Identify the bot mod, cheaply.

    ``storage`` is Plutonium's `storage/iw5`, straight off the Weapon Lab's
    configured paths. ``source_root`` is where to look for a sibling mod
    checkout -- the repo root in development, ``None`` in a release.
    ``game_running`` is passed in rather than discovered: the caller owns the
    decision to spend a process enumeration on it.
    """
    tree = source_tree(source_root)
    if tree is not None:
        mod = BotMod(
            state="source", mod="source", path=tree, can_calibrate=True,
            can_use_tools=True, delivery="source",
            headline=f"{MOD_NAME} source tree",
            detail=(f"Weapon Lab found the {tree.name} source tree. Calibrate & install "
                    "replaces the weapon table inside the bot pack that is in your game. "
                    "It builds nothing, and checks the new table with the tree's tools."),
        )
        if game_running:
            mod.state = "locked"
            mod.can_calibrate = False
            mod.blocked_reason = (
                "Close MW3 before calibrating. The bot mod is loaded at startup and its "
                "file may be locked while the game is running.")
        return mod

    if not storage:
        return BotMod(
            state="no_plutonium",
            headline="Weapon Lab cannot find MW3's Plutonium folder",
            detail=("Weapon Lab checks Plutonium's MW3 storage folder automatically. "
                    "If it has not been created yet, start MW3 through Plutonium once."),
            blocked_reason="Plutonium storage for MW3 is not configured.",
            link={"label": "plutonium.pw", "url": PLUTONIUM_URL},
        )

    root = Path(storage)
    if not root.is_dir():
        return BotMod(
            state="no_plutonium", path=root,
            headline="Plutonium has not been run yet",
            detail=(f"{root} does not exist yet. Start MW3 through Plutonium once, "
                    "then return here."),
            blocked_reason=f"{root} does not exist.",
            link={"label": "plutonium.pw", "url": PLUTONIUM_URL},
        )

    iwd = root / IWD_NAME
    if not iwd.is_file():
        return BotMod(
            state="absent", path=root,
            headline="No bot mod is installed",
            detail=(f"Weapon Lab checked {root} but did not find {IWD_NAME}. "
                    f"Install {MOD_NAME} there to turn on the bot tools."),
            blocked_reason=f"Install {MOD_NAME} before using the bot tools.",
            link=_release_link(),
        )

    try:
        with zipfile.ZipFile(iwd) as z:
            names = set(z.namelist())
            cal = z.read(CAL_MEMBER) if CAL_MEMBER in names else b""
            ident = (read_identity(z.read(VERSION_MEMBER))
                     if VERSION_MEMBER in names else {})
            has_table = TABLE_MEMBER in names
    except (OSError, zipfile.BadZipFile, KeyError) as exc:
        # A file that is there and cannot be read is its own problem: "install
        # the mod" is the wrong advice for somebody whose download was truncated.
        return BotMod(
            state="unreadable", path=iwd,
            headline="The installed bot mod cannot be read",
            detail=(f"{iwd} is not a readable archive ({exc}). Replace it with a "
                    "fresh copy of the mod."),
            blocked_reason=f"{IWD_NAME} is not a readable archive.",
            link=_release_link(),
        )

    if CAL_MARKER not in cal:
        # Upstream Bot Warfare, or a fork without the bridge. Its behaviour is
        # not what this view models, so all three tools stay off instead of
        # presenting Lively Bot Warfare's results as though they apply to it.
        return BotMod(
            state="stock", mod="stock", path=iwd,
            headline="Weapon Lab found a different Bot Warfare build",
            detail=(f"{iwd.name} does not include the Weapon Lab bridge. Install "
                    f"{MOD_NAME} to use calibration, blocklists and lobby simulation."),
            blocked_reason="This Bot Warfare build is not compatible with Weapon Lab.",
            link=_release_link(),
        )

    # Three ways a build can name itself, and they are worth different words.
    # A tagged release is the ordinary case; an untagged build off a source tree
    # is what a developer or an early tester has; legacy builds carry no identity at all.
    version = ident.get("version", "")
    src = ident.get("src", "")
    if version:
        named, how = version, ""
    elif src:
        named, how = "", f" Built from source {src}, which is not a tagged release."
    else:
        named, how = "", (" This build carries no version.txt, so it cannot say which "
                          "release it is — builds made before 2026-09-22 never did.")

    can_cal = CAN_WRITE_IWD or CAN_WRITE_BOTCAL_DAT
    delivery = "botcal_dat" if CAN_WRITE_BOTCAL_DAT and not CAN_WRITE_IWD else ("source" if CAN_WRITE_IWD else "")
    mod = BotMod(
        state="lively", mod="lively", path=iwd, version=version,
        source_sha=src, can_calibrate=can_cal, can_use_tools=True,
        delivery=delivery,
        headline=(f"{MOD_NAME} {named}" if named else MOD_NAME),
        detail=("Installed." + how
                + (" Calibrate & install writes a per-mod botcal.dat file for Mod Folder "
                   "installs (mods/<slug>/botcal.dat) without repacking z_svr_bots.iwd."
                   if delivery == "botcal_dat" else
                   ("" if has_table else
                    " It has no generated table yet, so its bots are on the fork's "
                    "own defaults."))),
    )
    if not can_cal:
        mod.blocked_reason = (
            "Calibration needs the mod's source tree, but only the installed archive "
            f"was found. Put a {MOD_NAME} source checkout beside Weapon Lab. The "
            "measurements on this tab are still valid.")
    elif delivery == "botcal_dat":
        # Standalone botcal.dat never modifies z_svr_bots.iwd, so do not probe
        # _writable(iwd) (which would falsely lock while a server holds the iwd).
        if installed_method == "core_patch":
            mod.blocked_reason = (
                "Your current mod is installed as a Rebuilt Core Patch (empty fs_game). "
                f"{MOD_NAME} only loads per-mod botcal.dat when launched via a Mod Folder "
                "(fs_game mods/<slug>), so bots stay on stock calibration under Core Patch.")
        return mod

    # Locked is a moment, not a mod: keep everything already established and
    # only take the ability to write away.
    if game_running:
        mod.state = "locked"
        mod.can_calibrate = False
        mod.blocked_reason = (
            "Close MW3 before calibrating. The bot mod is loaded at startup and its "
            "file may be locked while the game is running.")
    elif not _writable(iwd):
        mod.state = "locked"
        mod.can_calibrate = False
        mod.blocked_reason = (
            f"{iwd} cannot be opened for writing. Something else is holding it, "
            "or it is marked read-only.")
    return mod


def read_identity(raw: bytes) -> dict[str, str]:
    """The `key=value` pairs out of a `version.txt` member.

    Unknown keys are kept and simply not shown, so the mod can add to this file
    without a matching change here. Nothing is displayed as a whole: the first
    draft returned the file's text and a two-line file put a newline through the
    middle of the panel's heading.
    """
    out: dict[str, str] = {}
    for line in raw.decode("utf-8", "replace").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            out[key.strip().lower()] = value.strip()
    return out


def _release_link() -> dict[str, str]:
    return ({"label": f"Download {MOD_NAME}", "url": BOT_MOD_GITHUB_URL}
            if BOT_MOD_GITHUB_URL
            else {"label": MOD_NAME, "url": ""})


def _writable(path: Path) -> bool:
    """Can this file actually be replaced?

    ``os.access`` answers the permission question and not the "another process
    has it open" question, which on Windows is the one that bites -- the game
    holds every `.iwd` it loaded. Opening for append is the cheap probe that
    covers both, and it changes nothing: zero bytes are written.
    """
    try:
        with open(path, "ab"):
            return True
    except OSError:
        return False


def _plutonium_root_from_storage(storage: Path | str | None) -> Path | None:
    """Derive ``<Plutonium>`` root from ``<Plutonium>/storage/iw5``."""
    if not storage:
        return None
    p = Path(storage)
    if p.parent.name.lower() == "storage":
        return p.parent.parent
    return p.parent


def find_bwr_updater(storage: Path | str | None) -> tuple[Path | None, str]:
    """Return ``(updater_exe_path, manifest_core_version)`` if ``bwr-updater.exe`` exists."""
    pluto_root = _plutonium_root_from_storage(storage)
    if pluto_root is None:
        return None, ""
    bwded_dir = pluto_root / "plugins" / "bwded"
    exe = bwded_dir / "bwr-updater.exe"
    if not exe.is_file():
        return None, ""
    ver = ""
    manifest_p = bwded_dir / "manifest.json"
    if manifest_p.is_file():
        try:
            data = json.loads(manifest_p.read_text(encoding="utf-8"))
            ver = str(data.get("core_version") or "").strip()
        except Exception:
            ver = ""
    return exe, ver


def launch_bwr_updater(app: Any) -> dict[str, Any]:
    """Launch ``<Plutonium>/plugins/bwded/bwr-updater.exe`` as a visible GUI."""
    paths = app.config.paths.get("iw5")
    storage = paths.storage if paths else None
    exe, ver = find_bwr_updater(storage)
    if exe is None:
        return {"ok": False, "error": "bwr-updater.exe was not found in Plutonium plugins/bwded."}
    try:
        # Visible GUI: deliberately omit CREATE_NO_WINDOW.
        subprocess.Popen(
            [str(exe)],
            cwd=str(exe.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError as exc:
        return {"ok": False, "error": f"Could not launch bwr-updater.exe: {exc}"}
    return {"ok": True, "path": str(exe), "version": ver}


def status(app: Any, *, game_running: bool | None = None) -> dict[str, Any]:
    """The Bots tab's answer, from an :class:`codlab.app.App`.

    Kept here rather than in `app.py` so the detection and the words that
    describe it stay in one file; `app.py` supplies only the two paths.
    """
    paths = app.config.paths.get("iw5")
    storage = paths.storage if paths else None
    root = Path(__file__).resolve().parents[1]
    installed = app.store.get_installed("iw5") if getattr(app, "store", None) else None
    method = installed.method if installed is not None else ""
    out = detect(storage, source_root=root, game_running=game_running,
                 installed_method=method).as_json()
    updater_exe, manifest_ver = find_bwr_updater(storage)
    out["bwrUpdaterPath"] = str(updater_exe) if updater_exe else None
    out["bwrInstalledVersion"] = manifest_ver or out.get("version") or ""
    try:
        from .games.iw5 import botcal
        out["table"] = botcal.table_status(app)
    except Exception:
        pass
    return out

"""Talking to a running Plutonium IW5 from outside the game.

Plutonium's client *and* its dedicated server open a real Windows console -- a
``ConsoleWindowClass`` window owned by ``plutonium-bootstrapper-win32.exe`` --
and that console **reads input**. Anything you could type at its prompt can be
delivered from here with ``AttachConsole`` + ``WriteConsoleInput``, which is
what spares the user typing ``fs_game "mods/..."`` and ``exec weaponlab.cfg``
by hand after every install.

Two facts shape this module:

**The attach has to happen in a child process.** ``AttachConsole`` requires the
caller to own no console, so the first call is ``FreeConsole`` -- and in the
Weapon Lab's own process that would throw away the terminal the user started it
from. Every attach therefore runs in a short-lived helper process (either
``python -m codlab.games.iw5.gameconsole`` in source mode, or
``CodLab.exe --codlab-console-helper`` when frozen with PyInstaller).

**The helper cannot talk back over stdout.** Once attached, whatever it writes
lands in the *game's* console window; a helper that raises would print its
traceback into the game log. Results come back through a result file, and the
helper's streams are pointed at devnull before it attaches.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

#: Plutonium injects the game into its own process; there is no ``iw5mp.exe`` in
#: the task list to find, and a firewall rule naming one does nothing.
PROCESS_NAME = "plutonium-bootstrapper-win32.exe"

#: Binding here is what actually isolates a local server -- not the firewall,
#: which never sees loopback traffic at all.
LOOPBACK = "127.0.0.1"

#: The engine's own domain, quoted from its refusal: ``"24" is not a valid value
#: for dvar "sv_maxclients"  Domain is any integer from 1 to 18``.
MAX_CLIENTS_LIMIT = 18

#: Per-game max client caps (IW5 stays 18; Plutonium T4 / World at War allows 64).
MAX_CLIENTS_BY_GAME: dict[str, int] = {
    "iw5mp": MAX_CLIENTS_LIMIT,
    "iw5": MAX_CLIENTS_LIMIT,
    "t4mp": 64,
    "t4": 64,
}


def max_clients_limit(game: str = "iw5mp") -> int:
    """Return the engine client cap for ``game`` (18 for IW5, 64 for T4)."""
    return MAX_CLIENTS_BY_GAME.get(str(game or "iw5mp").lower(), MAX_CLIENTS_LIMIT)

#: Internal flag used when spawning the console helper from a frozen executable.
CONSOLE_HELPER_FLAG = "--codlab-console-helper"

_ARG = re.compile(r'"[^"]*"|\S+')
_MAP_NAME = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_SAFE_LINE = re.compile(r"^[^\r\n\x00]{1,510}$")
_HOSTNAME_BAD = re.compile(r'[\r\n\x00"]')


class ConsoleError(RuntimeError):
    """A game console could not be reached, or refused what we sent it."""


# -- finding what is running ----------------------------------------------

@dataclass
class Instance:
    """One running Plutonium process, and what its public command line says it is."""

    pid: int
    command_line: str
    game: str = ""
    kind: str = "client"          # "client" | "dedicated"
    port: int | None = None
    net_ip: str | None = None
    fs_game: str | None = None
    #: The player name this process was launched with (when passed via ``+name``).
    name: str | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "pid": self.pid, "game": self.game, "kind": self.kind,
            "port": self.port, "netIp": self.net_ip, "fsGame": self.fs_game,
            "name": self.name,
        }


def _split_args(command_line: str) -> list[str]:
    return [a.strip('"') for a in _ARG.findall(command_line)]


def _classify_window_title(title: str) -> tuple[str, str]:
    """Identify game ('t4mp' | 'iw5mp' | '') and kind from a visible window title only.

    Never reads process command lines or memory.
    """
    low = (title or "").strip().lower()
    kind = "dedicated" if ("dedicated" in low or "console" in low) else "client"
    if "t4" in low or "world at war" in low:
        return "t4mp", kind
    if "iw5" in low or "mw3" in low or "modern warfare 3" in low:
        return "iw5mp", kind
    return "", kind


def _parse_tasklist_instances(output: str) -> list[Instance]:
    """Extract Plutonium instances from ``tasklist /V /NH /FO CSV`` output."""
    out: list[Instance] = []
    for row in csv.reader(io.StringIO(output or "")):
        if len(row) < 2:
            continue
        if row[0].strip().lower() != PROCESS_NAME.lower():
            continue
        pid = _as_int(row[1].strip())
        if pid is None or pid <= 0:
            continue
        title = row[8].strip() if len(row) >= 9 else ""
        game, kind = _classify_window_title(title)
        out.append(Instance(pid=pid, command_line="", game=game, kind=kind))
    out.sort(key=lambda inst: inst.pid, reverse=True)
    return out


def _parse_tasklist_pids(output: str) -> list[int]:
    """Extract PIDs for ``PROCESS_NAME`` from ``tasklist /NH /FO CSV`` output."""
    return [inst.pid for inst in _parse_tasklist_instances(output)]


def _as_int(value: str) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def is_game_running() -> bool:
    """Fast check for a running ``plutonium-bootstrapper-win32.exe`` process.

    Uses ``tasklist`` by image name only (never inspects process command lines).
    """
    return bool(list_instances())


def list_instances() -> list[Instance]:
    """Every running Plutonium process, newest PID first.

    Uses ``tasklist /V`` by image name and visible window title only, and never
    reads process command lines so Weapon Lab never touches Plutonium account
    credentials.
    """
    if os.name != "nt":
        return []
    try:
        proc = subprocess.run(
            ["tasklist", "/V", "/FI", f"IMAGENAME eq {PROCESS_NAME}", "/NH", "/FO", "CSV"],
            capture_output=True, text=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ConsoleError(f"Could not list running games: {exc}") from exc
    return _parse_tasklist_instances(proc.stdout)


def find_instance(pid: int | None = None, *, kind: str | None = None) -> Instance:
    """One instance to talk to, or a :class:`ConsoleError` saying what is missing."""
    running = list_instances()
    if not running:
        raise ConsoleError(
            "No Plutonium game is running. Start MW3 first; the console only "
            "exists while the game runs.")
    if pid is not None:
        for inst in running:
            if inst.pid == pid:
                return inst
        raise ConsoleError(f"Process {pid} is not one of the running Plutonium games.")
    if kind:
        matching = [i for i in running if i.kind == kind]
        if not matching:
            raise ConsoleError(f"No running Plutonium {kind} to talk to.")
        return matching[0]
    return running[0]


# -- sending commands ------------------------------------------------------

def send(commands: Sequence[str], *, pid: int | None = None,
         timeout: float = 30.0, settle: float = 1.0,
         read_lines: int = 25) -> dict[str, Any]:
    """Type ``commands`` at a running game's console, one line each.

    Returns the helper's report, including the tail of the console afterwards so
    the caller can show the game's own answer rather than claiming success.

    ``settle`` is how long the helper waits after typing before it reads, and
    ``read_lines`` how many rows it reads (at most 200, a cap of this function: for a
    console's whole buffer see ``screen``); the defaults are what
    every caller had before they existed. A loud match can scroll an answer out
    of a 200-row window in about a second, so a caller that must find its answer
    reads it from here promptly rather than in a second helper launch later.
    """
    lines = [_check_command(c) for c in commands if str(c).strip()]
    if not lines:
        raise ConsoleError("Nothing to send.")
    inst = find_instance(pid)
    report = _run_helper({"mode": "send", "pid": inst.pid, "commands": lines,
                          "settle": max(0.0, float(settle)),
                          "read": max(1, min(200, int(read_lines)))},
                         timeout=timeout)
    report["pid"] = inst.pid
    report["sent"] = lines
    return report


def tail(pid: int | None = None, lines: int = 40, *,
         timeout: float = 30.0) -> dict[str, Any]:
    """Read the last ``lines`` rows of a game console's screen buffer (at most 200, a cap
    of this function; ``screen`` reads the whole buffer). The report also carries the
    buffer's ``geometry`` and ``wrapped``, as every read does."""
    inst = find_instance(pid)
    report = _run_helper(
        {"mode": "read", "pid": inst.pid, "lines": max(1, min(200, int(lines)))},
        timeout=timeout)
    report["pid"] = inst.pid
    return report


def screen(pid: int | None = None, *, timeout: float = 60.0) -> dict[str, Any]:
    """Read a game console's WHOLE screen buffer: every row from its first to the cursor's.

    ``tail`` and ``send`` read at most 200 rows, a cap of ours and not the console's: the
    buffer keeps every row a process has printed until it is full. The report
    carries ``geometry`` (``buffer_rows``, ``width``, ``cursor_row``, ``top_row``,
    ``rows_returned``, ``rows_failed``), ``full`` (the indices of rows that fill the width,
    for ``join_rows``) and ``wrapped``: True when the cursor stands on the buffer's last
    row, which is where it stays once rows have begun to fall off the top. Not wrapped,
    the rows are everything the console has shown since it was made; wrapped, they are its
    last ``buffer_rows`` and nothing says how many went before.
    """
    inst = find_instance(pid)
    report = _run_helper({"mode": "screen", "pid": inst.pid}, timeout=timeout)
    report["pid"] = inst.pid
    return report


def wrapped(geometry: dict[str, Any]) -> bool:
    """Has this screen buffer begun to lose rows off its top? See ``screen``."""
    return int(geometry["cursor_row"]) >= int(geometry["buffer_rows"]) - 1


def join_rows(rows: Sequence[str], full: Sequence[int]) -> list[str]:
    """The screen's rows as the lines that were printed, as far as a screen can say.

    A console cuts a line longer than its width and runs it on in the next row, so a text
    looked for on the screen can lie across two rows. ``full`` names the rows whose last
    cell holds a character; each is joined to the row after it. A HEURISTIC, in both
    directions: a line that ends exactly at the width is joined to the next line, and a long
    line whose cut falls on a blank is not joined (and has lost that blank). The console
    file holds whole lines; this is for a screen, where there is no file with one writer.
    """
    joined: list[str] = []
    carry = ""
    marked = set(int(i) for i in full)
    for index, row in enumerate(rows):
        carry += row
        if index in marked:
            continue
        joined.append(carry)
        carry = ""
    if carry:
        joined.append(carry)
    return joined


def _check_command(command: str) -> str:
    """Reject anything that would smuggle a second line into the console.

    A newline inside a command is not a formatting problem, it is a second
    command the user never saw.
    """
    line = str(command).strip()
    if not _SAFE_LINE.match(line):
        raise ConsoleError(
            f"Refusing to send {line!r}: a console command must be a single line "
            "of at most 510 characters.")
    return line


def _helper_command(req_path: Path, res_path: Path) -> tuple[list[str], Path]:
    """Command line and working directory for the console helper child process.

    When packaged with PyInstaller (``sys.frozen``), ``sys.executable`` is
    ``CodLab.exe`` rather than ``python.exe``, so ``-m`` would fail; route
    via ``CONSOLE_HELPER_FLAG`` handled in ``run.py`` instead.
    """
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return ([str(exe), CONSOLE_HELPER_FLAG, str(req_path), str(res_path)], exe.parent)
    return ([sys.executable, "-m", "codlab.games.iw5.gameconsole",
             str(req_path), str(res_path)], _repo_root())


def _run_helper(request: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    if os.name != "nt":
        raise ConsoleError("Driving the game console is Windows-only.")
    tmp = Path(tempfile.mkdtemp(prefix="codlab-console-"))
    req_path, res_path = tmp / "request.json", tmp / "result.json"
    req_path.write_text(json.dumps(request), encoding="utf-8")
    try:
        cmd, cwd = _helper_command(req_path, res_path)
        subprocess.run(
            cmd,
            cwd=str(cwd), timeout=timeout,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if not res_path.exists():
            raise ConsoleError(
                "The console helper exited without reporting. The game may have "
                "closed between being found and being written to.")
        report = json.loads(res_path.read_text(encoding="utf-8"))
    except subprocess.TimeoutExpired as exc:
        raise ConsoleError("The console helper did not finish in time.") from exc
    except json.JSONDecodeError as exc:
        raise ConsoleError("The console helper wrote an unreadable report.") from exc
    finally:
        for p in (req_path, res_path):
            p.unlink(missing_ok=True)
        try:
            tmp.rmdir()
        except OSError:
            pass
    if not report.get("ok"):
        raise ConsoleError(report.get("error") or "The console refused the command.")
    return report


def _repo_root() -> Path:
    # .../codlab/games/iw5/gameconsole.py -> the folder holding `codlab`
    return Path(__file__).resolve().parents[3]


# -- launching an isolated dedicated server --------------------------------

@dataclass
class DedicatedOptions:
    """What the UI is allowed to choose, and what it is not.

    ``net_ip`` defaults to loopback and ``upnp`` to off because those two are the
    isolation; they are fields rather than constants only so that the warning
    path can exist, not because changing them is expected.
    """

    map_name: str = "mp_dome"
    port: int = 27019
    hostname: str = "weaponlab-local"
    max_clients: int = 18
    fs_game: str | None = None
    net_ip: str = LOOPBACK
    upnp: bool = False
    #: Extra `+set key value` pairs appended after the standard block.
    extra_set: dict = field(default_factory=dict)
    #: Optional config file executed via `+exec <cfg>` (used by T4; IW5 auto-execs server.cfg).
    exec_cfg: str | None = None


def build_dedicated_args(game_path: str | Path, opts: DedicatedOptions,
                         *, game: str = "iw5mp") -> list[str]:
    """The exact argument list, so the UI can show it before anything runs.

    ``dedicated 1`` is *LAN*, not internet -- the enum lives in ``iw5mp.exe`` at
    ``0x403e54`` as listen / LAN / internet = 0 / 1 / 2. ``rcon_password`` is
    deliberately absent: unset means the server answers "the server must set
    'rcon_password' for clients to use 'rcon'", which is the safe default.
    """
    if not _MAP_NAME.match(opts.map_name or ""):
        raise ConsoleError(f"{opts.map_name!r} is not a valid map name.")
    port = int(opts.port)
    if not 1024 <= port <= 65535:
        raise ConsoleError(f"Port {port} is outside 1024-65535.")
    clients = int(opts.max_clients)
    limit = max_clients_limit(game)
    if not 1 <= clients <= limit:
        raise ConsoleError(
            f"sv_maxclients must be 1-{limit} for {game}; the engine rejects "
            f"anything else outright.")
    host = _HOSTNAME_BAD.sub("", str(opts.hostname or "weaponlab-local")).strip()
    if not host:
        raise ConsoleError("The server needs a hostname.")

    def _clean_arg_value(label: str, raw: str) -> str:
        val = str(raw)
        if any(ch in val for ch in ('"', "\r", "\n", "\x00")):
            raise ConsoleError(f"{label} contains unsupported characters.")
        return val

    is_t4 = str(game or "").lower() in ("t4mp", "t4")
    net_ip = _clean_arg_value("net_ip", str(opts.net_ip))
    args: list[str] = [game, f'"{_clean_arg_value("game_path", str(Path(game_path)))}"']
    if not opts.upnp:
        args.append("-no-upnp")
    args += [
        "+set", "dedicated", "1",
        "+set", "net_ip", net_ip,
        "+set", "net_port", str(port),
        "+set", "sv_hostname", f'"{host}"',
    ]
    if is_t4:
        args += ["+set", "ui_maxclients", str(clients)]
    args += ["+set", "sv_maxclients", str(clients)]
    if opts.fs_game:
        args += ["+set", "fs_game", f'"{_clean_arg_value("fs_game", opts.fs_game)}"']
    # Appended before `+map`, because the bootstrapper wants the map last.
    for key, value in (getattr(opts, "extra_set", None) or {}).items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(key)):
            raise ConsoleError(f"{key!r} is not a valid dvar name.")
        args += ["+set", str(key), f'"{_clean_arg_value(str(key), str(value))}"']
    exec_cfg = getattr(opts, "exec_cfg", None)
    if exec_cfg:
        cfg_name = _clean_arg_value("exec_cfg", str(exec_cfg)).strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", cfg_name):
            raise ConsoleError(f"{cfg_name!r} is not a valid exec config filename.")
        args += ["+exec", cfg_name]
    # The bootstrapper scans the command line for `map `/`devmap `/
    # `start_map_rotate` and warns that the server will never come up without
    # one, so this is not optional.
    args += ["+map", _clean_arg_value("map_name", opts.map_name)]
    return args


def isolation_warnings(opts: DedicatedOptions) -> list[str]:
    """Anything the user has unlocked that stops the server being local-only."""
    out: list[str] = []
    if opts.net_ip != LOOPBACK:
        out.append(
            f"net_ip is {opts.net_ip}, not {LOOPBACK}: the server socket will be "
            "reachable from your network, not just this machine. The loopback "
            "binding is what isolates it. A firewall rule never sees loopback "
            "traffic and cannot substitute.")
    if opts.upnp:
        out.append(
            "UPnP is enabled: Plutonium will ask your router to forward the port "
            "and the overlay will advertise a public address for it.")
    return out


def plutonium_root() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Plutonium"


def _spawn(args: Sequence[str], *, what: str, show: int | None = None,
           no_window: bool = False, root: str | Path | None = None) -> int:
    """Start the bootstrapper detached, and return its pid.

    The working directory **must** be the Plutonium root: the bootstrapper
    resolves the exe it injects as ``games\\iw5mp.exe`` relative to the cwd, and
    from anywhere else it dies with "Unable to load binary into memory" without
    ever mentioning the cwd.

    ``show`` is the console WINDOW's show state at start, for a server caller that
    asks for one: 0 hidden, 7 minimised without taking the focus. ``None`` (the
    default, and what the game itself is started with) leaves it to Windows, as
    it always was.

    ``no_window`` (False, the default) starts the console WITHOUT a window
    (CREATE_NO_WINDOW in place of CREATE_NEW_CONSOLE). A show state with it is
    refused.

    ``root`` (None, the default) is the Plutonium root to start from: both the
    bootstrapper that runs and the working directory.
    """
    if os.name != "nt":
        raise ConsoleError("Launching the game is Windows-only.")
    root = plutonium_root() if root is None else Path(root)
    exe = root / "bin" / PROCESS_NAME
    if not exe.exists():
        raise ConsoleError(f"Plutonium's bootstrapper is not at {exe}.")
    # CREATE_NEW_CONSOLE, *not* DETACHED_PROCESS. Detached means the child gets
    # no console at all, and Plutonium's console window is not decoration: it is
    # the game's log and the only way to send it a command. A detached launch
    # comes up with no console window and `send()` can never attach to it.
    flags = (getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    if no_window:
        if show is not None:
            raise ConsoleError("A console without a window has no window to show: "
                               "no_window with a show state.")
        flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    # A show state hides or minimises the WINDOW and nothing else: the console goes on
    # existing, is typed into and read by pid as before (a console with no window is
    # no_window, above). Why a caller wants it: a visible console window takes the foreground
    # when it opens, and a click in it (QuickEdit's selection) pauses its output so the
    # server blocks on its next write until a key is pressed.
    startup = None
    if show is not None:
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = int(show)
    try:
        # Redirect nothing. Naming *any* of stdin/stdout/stderr makes CPython set
        # STARTF_USESTDHANDLES, and the game then writes its log to whatever was
        # named instead of to the console it was just given -- a console window
        # that opens completely empty, with no text and a cursor at 0,0, and no
        # way to read or send anything. Left alone, the child inherits the new
        # console's own handles, which is what Plutonium expects.
        proc = subprocess.Popen(
            f'"{exe}" ' + " ".join(args), cwd=str(root), creationflags=flags,
            close_fds=True, startupinfo=startup,
        )
    except OSError as exc:
        raise ConsoleError(f"Could not start the {what}: {exc}") from exc
    return proc.pid


def _check_game_path(game_path: str | Path) -> Path:
    p = Path(game_path)
    if not p.is_dir():
        raise ConsoleError(f"The game folder {p} does not exist.")
    return p


def launch_dedicated(game_path: str | Path, opts: DedicatedOptions,
                     *, game: str = "iw5mp", show: int | None = None) -> dict[str, Any]:
    """Start an isolated local dedicated server and return its pid.

    ``show`` is ``_spawn``'s: the console WINDOW's show state at start, 0 hidden.
    Headless runners pass 0 so QuickEdit clicks cannot pause server output.
    ``None``, the default, leaves the window visible for interactive Weapon Lab runs.
    """
    _check_game_path(game_path)
    args = build_dedicated_args(game_path, opts, game=game)
    return {
        "pid": _spawn(args, what="dedicated server", show=show),
        "port": int(opts.port),
        "netIp": opts.net_ip,
        "map": opts.map_name,
        "connect": f"connect {opts.net_ip}:{int(opts.port)}",
        "args": args,
        "warnings": isolation_warnings(opts),
    }


# -- launching the game itself ---------------------------------------------

@dataclass
class ClientOptions:
    """A normal game launch, with the install's dvars already applied.

    ``startup`` holds ``+``-prefixed engine arguments -- the install's own
    console commands, translated. Putting ``fs_game`` here rather than typing it
    later is the whole point: a startup ``+set`` is applied before the
    filesystem comes up, so the mod is in the search path from the first frame
    instead of needing the restart the console route forces.
    """

    name: str = ""
    lan: bool = True
    upnp: bool = False
    startup: list[str] = field(default_factory=list)


def split_startup_args(text: str) -> list[str]:
    """Split a typed argument string into command-line tokens.

    Quoted runs stay together, so ``+set sv_hostname "my server"`` survives.
    Nothing is validated here beyond shape -- the game is the authority on which
    dvars exist, and it says so in its own console when one does not.
    """
    tokens: list[str] = []
    for raw in _ARG.findall(str(text or "")):
        token = raw.strip()
        if not token:
            continue
        if not _SAFE_LINE.match(token):
            raise ConsoleError(f"Refusing to put {token!r} on the command line.")
        tokens.append(token)
    return tokens


def build_client_args(game_path: str | Path, opts: ClientOptions,
                      *, game: str = "iw5mp") -> list[str]:
    """The exact argument list for a LAN client launch (offline LAN mode only)."""
    from ...config import sanitize_player_name

    args: list[str] = [game, f'"{Path(game_path)}"']
    if opts.lan:
        args.append("-lan")
    if not opts.upnp:
        args.append("-no-upnp")
    name = sanitize_player_name(opts.name, allow_unknown=True)
    if name:
        name_flag = "-name" if str(game or "").lower() in ("t4mp", "t4") else "+name"
        args += [name_flag, f'"{name}"']
    for token in opts.startup:
        if not _SAFE_LINE.match(str(token)):
            raise ConsoleError(f"Refusing to put {token!r} on the command line.")
        args.append(str(token))
    return args


def launch_client(game_path: str | Path, opts: ClientOptions,
                  *, game: str = "iw5mp") -> dict[str, Any]:
    """Start the game normally, with the installed mod already selected."""
    _check_game_path(game_path)
    args = build_client_args(game_path, opts, game=game)
    return {"pid": _spawn(args, what="game"), "args": args,
            "warnings": [] if not opts.upnp else [
                "UPnP is enabled: Plutonium will ask your router to open a port."]}


# -- the helper process ----------------------------------------------------
#
# Everything below runs in the child, after FreeConsole/AttachConsole. It must
# not print: stdout belongs to the game's console window by then.

def _console_ops():
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _CHAR(ctypes.Union):
        _fields_ = [("UnicodeChar", ctypes.c_wchar), ("AsciiChar", ctypes.c_char)]

    class _KEY_EVENT(ctypes.Structure):
        _fields_ = [("bKeyDown", wintypes.BOOL),
                    ("wRepeatCount", wintypes.WORD),
                    ("wVirtualKeyCode", wintypes.WORD),
                    ("wVirtualScanCode", wintypes.WORD),
                    ("uChar", _CHAR),
                    ("dwControlKeyState", wintypes.DWORD)]

    class _EVENT(ctypes.Union):
        _fields_ = [("KeyEvent", _KEY_EVENT)]

    class _INPUT_RECORD(ctypes.Structure):
        _fields_ = [("EventType", wintypes.WORD), ("Event", _EVENT)]

    class _COORD(ctypes.Structure):
        _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

    class _SMALL_RECT(ctypes.Structure):
        _fields_ = [("Left", ctypes.c_short), ("Top", ctypes.c_short),
                    ("Right", ctypes.c_short), ("Bottom", ctypes.c_short)]

    class _CSBI(ctypes.Structure):
        _fields_ = [("dwSize", _COORD), ("dwCursorPosition", _COORD),
                    ("wAttributes", wintypes.WORD), ("srWindow", _SMALL_RECT),
                    ("dwMaximumWindowSize", _COORD)]

    # Every signature is declared. A console HANDLE is a pointer, and ctypes
    # defaults an undeclared argument to a 32-bit int -- which silently
    # truncates the handle instead of failing, and the call then fails for a
    # reason that has nothing to do with the console.
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                wintypes.HANDLE]
    k32.FreeConsole.restype = wintypes.BOOL
    k32.FreeConsole.argtypes = []
    k32.AttachConsole.restype = wintypes.BOOL
    k32.AttachConsole.argtypes = [wintypes.DWORD]
    k32.WriteConsoleInputW.restype = wintypes.BOOL
    k32.WriteConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_INPUT_RECORD),
                                       wintypes.DWORD, wintypes.LPDWORD]
    k32.GetConsoleScreenBufferInfo.restype = wintypes.BOOL
    k32.GetConsoleScreenBufferInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_CSBI)]
    k32.ReadConsoleOutputCharacterW.restype = wintypes.BOOL
    k32.ReadConsoleOutputCharacterW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR,
                                                wintypes.DWORD, _COORD,
                                                wintypes.LPDWORD]
    k32.CloseHandle.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    return ctypes, k32, _INPUT_RECORD, _COORD, _CSBI


_GENERIC_RW = 0xC0000000
_FILE_SHARE_RW = 0x00000003
_OPEN_EXISTING = 3
_KEY_EVENT_TYPE = 0x0001
_INVALID = -1


def _open_console_handle(ctypes, k32, name: str):
    handle = k32.CreateFileW(name, _GENERIC_RW, _FILE_SHARE_RW, None,
                             _OPEN_EXISTING, 0, None)
    if handle in (None, 0) or ctypes.c_ssize_t(handle).value == _INVALID:
        raise OSError(f"could not open {name}: error {ctypes.get_last_error()}")
    return handle


def _helper_send(ctypes, k32, rec_type, commands: list[str]) -> int:
    conin = _open_console_handle(ctypes, k32, "CONIN$")
    try:
        written = 0
        for command in commands:
            chars = list(command) + ["\r"]
            buf = (rec_type * (len(chars) * 2))()
            i = 0
            for ch in chars:
                for down in (1, 0):
                    rec = buf[i]
                    rec.EventType = _KEY_EVENT_TYPE
                    rec.Event.KeyEvent.bKeyDown = down
                    rec.Event.KeyEvent.wRepeatCount = 1
                    # The console reads the character, not the key; VK_RETURN is set
                    # for the terminator because that is the one it acts on.
                    rec.Event.KeyEvent.wVirtualKeyCode = 13 if ch == "\r" else 0
                    rec.Event.KeyEvent.wVirtualScanCode = 0
                    rec.Event.KeyEvent.uChar.UnicodeChar = ch
                    rec.Event.KeyEvent.dwControlKeyState = 0
                    i += 1
            total = len(buf)
            offset = 0
            while offset < total:
                count = ctypes.c_ulong(0)
                ptr = ctypes.cast(
                    ctypes.byref(buf, offset * ctypes.sizeof(rec_type)),
                    ctypes.POINTER(rec_type),
                )
                ok = k32.WriteConsoleInputW(conin, ptr, total - offset, ctypes.byref(count))
                if not ok or count.value == 0:
                    raise OSError(f"WriteConsoleInput failed: error {ctypes.get_last_error()}")
                offset += count.value
            written += 1
        return written
    finally:
        k32.CloseHandle(conin)


def _helper_read(ctypes, k32, coord_type, csbi_type, lines: int | None) -> dict[str, Any]:
    """The last ``lines`` rows up to the cursor's (None: every row from the buffer's first),
    with the buffer's geometry and which rows fill the width. See ``screen``."""
    conout = _open_console_handle(ctypes, k32, "CONOUT$")
    try:
        return _helper_read_handle(ctypes, k32, coord_type, csbi_type, conout, lines)
    finally:
        k32.CloseHandle(conout)


def _helper_read_handle(ctypes, k32, coord_type, csbi_type, conout, lines: int | None) -> dict[str, Any]:
    info = csbi_type()
    if not k32.GetConsoleScreenBufferInfo(conout, ctypes.byref(info)):
        raise OSError(f"GetConsoleScreenBufferInfo failed: {ctypes.get_last_error()}")
    width = info.dwSize.X
    bottom = info.dwCursorPosition.Y
    top = 0 if lines is None else max(0, bottom - lines + 1)
    out: list[str] = []
    full: list[int] = []
    failed = 0
    buf = ctypes.create_unicode_buffer(width + 1)
    for y in range(top, bottom + 1):
        read = ctypes.c_ulong(0)
        origin = coord_type(0, y)
        if not k32.ReadConsoleOutputCharacterW(conout, buf, width, origin,
                                               ctypes.byref(read)):
            failed += 1
            continue
        cells = buf[:read.value]
        if read.value == width and not cells[-1].isspace():
            full.append(len(out))
        out.append(cells.rstrip())
    while out and not out[-1]:
        out.pop()
    geometry = {"buffer_rows": int(info.dwSize.Y), "width": int(width),
                "cursor_row": int(bottom), "top_row": int(top),
                "rows_returned": len(out), "rows_failed": failed}
    return {"tail": out, "full": [i for i in full if i < len(out)], "geometry": geometry,
            "wrapped": bottom >= info.dwSize.Y - 1}


def _helper_main(argv: list[str]) -> int:
    request_path, result_path = Path(argv[1]), Path(argv[2])
    report: dict[str, Any] = {"ok": False, "error": "helper did not run"}
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
        ctypes, k32, rec_type, coord_type, csbi_type = _console_ops()
        # From here on the process has no streams of its own worth using: after
        # AttachConsole anything printed lands in the game's console window.
        devnull = open(os.devnull, "w")
        sys.stdout = sys.stderr = devnull
        k32.FreeConsole()
        if not k32.AttachConsole(int(request["pid"])):
            raise OSError(
                f"AttachConsole({request['pid']}) failed: error "
                f"{ctypes.get_last_error()}. The game may have just exited.")
        if request["mode"] == "send":
            sent = _helper_send(ctypes, k32, rec_type, list(request["commands"]))
            # Give the game a frame or two to consume the queue and answer, so
            # the tail we return shows its reply rather than the prompt.
            time.sleep(float(request.get("settle", 1.0)))
            report = {"ok": True, "delivered": sent,
                      **_helper_read(ctypes, k32, coord_type, csbi_type,
                                     int(request.get("read", 25)))}
        elif request["mode"] == "screen":
            report = {"ok": True, **_helper_read(ctypes, k32, coord_type, csbi_type, None)}
        else:
            report = {"ok": True,
                      **_helper_read(ctypes, k32, coord_type, csbi_type,
                                     int(request.get("lines", 40)))}
    except Exception as exc:  # noqa: BLE001 - the report is the only channel out
        report = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    try:
        result_path.write_text(json.dumps(report), encoding="utf-8")
    except OSError:
        return 2
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(_helper_main(sys.argv))

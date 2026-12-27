#!/usr/bin/env python3
"""Start CoD Weapon Lab.

    python run.py                 # serve on 127.0.0.1:8770 in Weapon Lab's own window
    python run.py --browser       # ...or in an Edge app window / the browser
    python run.py --port 9000
    python run.py --no-browser
    python run.py --workspace D:\\mods\\weaponlab
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def _default_workspace() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    installed = Path(local) / "CodLab" / "workspace"
    if getattr(sys, "frozen", False) or installed.is_dir():
        return installed
    return HERE / "workspace"


def _frozen_log_path() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "CodLab" / "logs" / "codlab.log"


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    # Frozen PyInstaller helper route for Windows console attach (FreeConsole/AttachConsole
    # must run in a short-lived child process; sys.executable is CodLab.exe when frozen).
    if len(raw_argv) >= 3 and raw_argv[0] == "--codlab-console-helper":
        from codlab.games.iw5 import gameconsole
        return gameconsole._helper_main(["gameconsole", raw_argv[1], raw_argv[2]])

    ap = argparse.ArgumentParser(description="CoD Weapon Lab")
    ap.add_argument("--workspace", default=str(_default_workspace()),
                    help="where mods, versions, backups and caches are kept")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--browser", action="store_true",
                    help="open in an Edge app window or the browser rather than "
                         "Weapon Lab's own window")
    args = ap.parse_args(raw_argv)

    frozen = bool(getattr(sys, "frozen", False))
    mutex = None
    try:
        from codlab import desktop
        if frozen:
            mutex = desktop.acquire_single_instance()
            if mutex is None:
                desktop.show_info_box(
                    "CoD Weapon Lab",
                    "CoD Weapon Lab is already running.",
                )
                return 0

        import codlab.games  # noqa: F401  (importing registers the game adapters)
        from codlab.server import serve

        def _release_mutex_once() -> None:
            nonlocal mutex
            if mutex is not None:
                h = mutex
                mutex = None
                try:
                    desktop.release_single_instance(h)
                except Exception:
                    pass

        ws = Path(args.workspace)
        ws.mkdir(parents=True, exist_ok=True)
        print("CoD Weapon Lab")
        print(f"  workspace: {ws}")
        print(f"  open:      http://{args.host}:{args.port or 8770}/")
        print("  ctrl-c to stop\n")
        serve(ws, host=args.host, port=args.port,
              open_browser=not args.no_browser, own_window=not args.browser,
              on_shutdown_release=_release_mutex_once)
    except KeyboardInterrupt:
        print("\nstopped")
    except Exception:
        if frozen:
            log_path = _frozen_log_path()
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(traceback.format_exc(), encoding="utf-8")
            try:
                from codlab import desktop
                desktop.show_fatal_error(
                    "CoD Weapon Lab",
                    f"CoD Weapon Lab encountered an unexpected error.\n\nDetails were written to:\n{log_path}",
                )
            except Exception:
                pass
            return 1
        raise
    finally:
        if mutex is not None:
            try:
                from codlab import desktop
                desktop.release_single_instance(mutex)
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

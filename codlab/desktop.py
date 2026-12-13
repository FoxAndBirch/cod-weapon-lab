"""Weapon Lab in its own frameless window.

pywebview hosts the page in the Edge engine (WebView2, on every Windows 10/11
box) inside a window with no Windows frame at all, so the page draws the
whole title bar itself -- the concept's bar, not a browser's. The server runs
on a background thread; closing the window stops it. When pywebview is not
installed, or the window cannot be made, :func:`run` falls back to the
chrome-less Edge app window, and failing that the default browser.

What a frameless window gives up, the page puts back through
:class:`WindowControls`: minimise, maximise and close, a drag region (the
title bar), and resizing from its edges -- WinForms draws no resize border
once the frame is gone.
"""

from __future__ import annotations

import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable


def _icon_path() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    bundled = base / "codlab" / "web" / "static" / "weaponlab.ico"
    if bundled.is_file():
        return bundled
    return Path(__file__).resolve().parent / "web" / "static" / "weaponlab.ico"


#: The atom in its tube.
ICON = _icon_path()
#: Who the taskbar thinks this is. Without an app ID of its own the process
#: is python.exe to Windows, and the taskbar shows Python's logo for the
#: window whatever icon the window itself carries.
APP_ID = "CodLab.WeaponLab"
SINGLE_INSTANCE_MUTEX = "Local\\CodLab.WeaponLab.SingleInstance"


def acquire_single_instance(name: str = SINGLE_INSTANCE_MUTEX) -> int | None:
    """Acquire a Windows named mutex; returns handle or ``None`` if already running."""
    if sys.platform != "win32":
        return 1
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        handle = k32.CreateMutexW(None, False, name)
        if not handle:
            return None
        # ERROR_ALREADY_EXISTS == 183
        if ctypes.get_last_error() == 183:
            k32.CloseHandle(ctypes.c_void_p(handle))
            return None
        return int(handle)
    except Exception:  # noqa: BLE001
        return 1


def release_single_instance(handle: int | None) -> None:
    if sys.platform != "win32" or not handle or handle == 1:
        return
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CloseHandle(ctypes.c_void_p(int(handle)))
    except Exception:  # noqa: BLE001
        pass


def show_fatal_error(title: str, message: str) -> None:
    """Show a native Windows error dialog (MB_ICONERROR) for frozen builds."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(message), str(title), 0x10)
    except Exception:  # noqa: BLE001
        pass


def show_info_box(title: str, message: str) -> None:
    """Show a native Windows info dialog (MB_ICONINFORMATION) for frozen builds."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(message), str(title), 0x40)
    except Exception:  # noqa: BLE001
        pass


def _claim_taskbar_identity() -> None:
    """Group the window under Weapon Lab rather than under python.exe. Has to
    happen before the first window exists."""
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception as exc:  # noqa: BLE001 - the window still opens, with Python's icon
        print(f"  could not set the taskbar identity: {exc}")


def available() -> bool:
    """Whether the own window can be tried at all."""
    if sys.platform != "win32":
        return False
    try:
        import webview
    except Exception:  # noqa: BLE001 - a broken install is as good as none
        return False
    return bool(webview)


def wait_listening(host: str, port: int, timeout: float = 15.0, *,
                   server: Any = None, thread: threading.Thread | None = None) -> bool:
    probe = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if thread is not None and not thread.is_alive():
            return False
        if server is not None and not getattr(server, "started", False):
            time.sleep(0.05)
            continue
        try:
            with socket.create_connection((probe, port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.2)
    return False


DEFAULT_BG = "#141513"


class WindowControls:
    """What the page's own title bar asks of the window (``pywebview.api``).

    Private attributes are not exposed to the page; every public method is.
    """

    def __init__(self, transparent: bool = False,
                 background_color: str = DEFAULT_BG) -> None:
        self._window: Any = None
        self._maximized = False
        self._transparent = bool(transparent)
        self._background_color = background_color
        # An opaque window already matches BrowserForm's initial state; a
        # transparent one still needs DWM glass applied once shown/loaded.
        self._transparency_synced = not self._transparent

    def _set_maximized(self, value: bool) -> None:
        self._maximized = value
        if self._window is not None:
            self._window.evaluate_js(
                "document.documentElement.dataset.maximized = %s" % ("'1'" if value else "''"))

    def set_transparent(self, enabled: bool) -> bool:
        """Toggle window transparency at runtime when the UI switches themes."""
        want = bool(enabled)
        if self._window is None:
            self._transparent = want
            self._transparency_synced = False
            return want
        if self._transparency_synced and want == self._transparent:
            return want
        self._transparent = want
        _set_transparent(self._window, want, self._background_color)
        self._transparency_synced = True
        return want

    def _sync_transparency(self) -> None:
        if self._window is not None and self._transparent:
            _set_transparent(self._window, True, self._background_color)
            self._transparency_synced = True

    def minimize(self) -> None:
        self._window.minimize()

    def toggle_maximize(self) -> bool:
        was = self._maximized
        if was:
            self._window.restore()
        else:
            self._fit_maximized_bounds()
            self._window.maximize()
        return not was

    def _fit_maximized_bounds(self) -> None:
        """Keep a maximised window off the taskbar.

        A borderless WinForms form maximises over the whole screen, taskbar
        included (measured: 2560x1440 on a 2560x1440 screen). Its
        MaximizedBounds, set to the screen's working area before maximising,
        is the usual cure; the rectangle is relative to the monitor, and it
        has to be set on the window's own thread.
        """
        form = getattr(self._window, "native", None)
        if form is None:
            return
        try:
            from System import Func, Type
            from System.Drawing import Rectangle
            from System.Windows.Forms import Screen

            def fit():
                screen = Screen.FromControl(form)
                work, full = screen.WorkingArea, screen.Bounds
                form.MaximizedBounds = Rectangle(work.X - full.X, work.Y - full.Y,
                                                 work.Width, work.Height)

            form.Invoke(Func[Type](fit))
        except Exception as exc:  # noqa: BLE001 - maximising over the taskbar is the worst case
            print(f"  could not keep the maximised window off the taskbar: {exc}")

    def close(self) -> None:
        self._window.destroy()

    def size(self) -> list[int]:
        return [int(self._window.width), int(self._window.height)]

    def resize(self, width: int, height: int, edge: str) -> None:
        """Resize from one edge or corner, the opposite one staying put.

        ``edge`` is the grip's compass point (n, se, w...). pywebview's fix
        point names the sides that must not move.
        """
        from webview.window import FixPoint

        fix = (FixPoint.EAST if "w" in edge else FixPoint.WEST) \
            | (FixPoint.SOUTH if "n" in edge else FixPoint.NORTH)
        self._window.resize(int(width), int(height), fix)


def show(url: str, storage: Path, transparent: bool = False,
         on_window_ready: Callable[[Any], None] | None = None) -> None:
    """Open the own window on ``url`` and return when it is closed.

    Main thread only: the window's message loop has to own it.

    ``transparent`` makes the window see-through wherever the page paints
    nothing (pywebview does it for WebView2 only; :func:`_set_transparent`
    makes it last and toggles it live when the theme switches), which the
    Acid look uses to let the desktop show above its sticker bar. Windows
    draws no drop shadow round a see-through window, so Field Unit runs
    opaque with its shadow and toggles transparency on/off live on theme
    changes.
    """
    import webview

    _claim_taskbar_identity()
    # Drag only from the bar and its text themselves: a press on a button
    # inside the bar must stay a click (pywebview walks up to the region).
    webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
    screen = webview.screens[0] if webview.screens else None
    width = min(1600, int(screen.width * 0.92)) if screen else 1500
    height = min(1000, int(screen.height * 0.9)) if screen else 950
    controls = WindowControls(transparent=transparent, background_color=DEFAULT_BG)
    # text_select: pywebview blocks selecting text page-wide by default, and
    # the install plan's paths are there to be copied.
    window = webview.create_window(
        "Weapon Lab", url, js_api=controls, frameless=True, easy_drag=False,
        width=width, height=height, min_size=(1000, 640),
        text_select=True, zoomable=True, background_color=DEFAULT_BG,
        transparent=transparent)
    controls._window = window
    if on_window_ready is not None:
        on_window_ready(window)
    # Both: a transparent window is shown by pywebview's own workaround,
    # and doing it twice is harmless. Also re-syncs if the page reloads
    # after switching themes.
    window.events.shown += controls._sync_transparency
    window.events.loaded += controls._sync_transparency
    window.events.maximized += lambda: controls._set_maximized(True)
    window.events.restored += lambda: controls._set_maximized(False)
    storage.mkdir(parents=True, exist_ok=True)
    # Not private: the page keeps its per-browser conveniences between runs.
    # The icon is the window's and, with the app ID claimed, the taskbar's.
    webview.start(private_mode=False, storage_path=str(storage),
                  icon=str(ICON) if ICON.is_file() else None)


def _set_transparent(window: Any, transparent: bool,
                     background_color: str = DEFAULT_BG) -> None:
    """Switch the frameless WinForms + WebView2 window between see-through and
    opaque (with DWM shadow) at runtime, and keep transparency through resize,
    maximise and restore.

    pywebview's ``transparent`` clears the web view's background at creation
    time but leaves the form's own at Windows' default gray: the page shows
    the desktop until the window is first resized, maximised or restored,
    when the form repaints that gray under it (verified over a magenta
    backdrop: 255,0,255 as opened and after a move, 240,240,240 after a
    resize).

    Making the form black, setting WebView2's ``DefaultBackgroundColor`` to
    transparent, and extending DWM's frame over the whole client area makes
    DWM composite unpainted areas as clear, holds through resize/maximise/
    restore, keeps clicks inside the window, and works live even on a window
    originally opened opaque. Switching back restores ``DefaultBackgroundColor``,
    the form's background, and the 1px DWM frame margin + non-client shadow.
    """
    form = getattr(window, "native", None)
    if form is None:
        return
    try:
        import ctypes

        from System import Func, Type
        from System.Drawing import Color, ColorTranslator

        class MARGINS(ctypes.Structure):
            _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int),
                        ("top", ctypes.c_int), ("bottom", ctypes.c_int)]

        # Use private WinDLL instances rather than ctypes.windll so setting
        # argtypes/restype here never mutates the global user32/dwmapi
        # prototypes that pywebview's WinForms backend calls (e.g. passing
        # None for cx/cy in BrowserForm.move's SetWindowPos call).
        dwmapi = ctypes.WinDLL("dwmapi")
        user32 = ctypes.WinDLL("user32")

        dwm_extend = dwmapi.DwmExtendFrameIntoClientArea
        dwm_extend.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        dwm_extend.restype = ctypes.c_long

        dwm_attr = dwmapi.DwmSetWindowAttribute
        dwm_attr.argtypes = [ctypes.c_void_p, ctypes.c_uint32,
                             ctypes.c_void_p, ctypes.c_uint32]
        dwm_attr.restype = ctypes.c_long

        set_win_pos = user32.SetWindowPos
        set_win_pos.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint32,
        ]
        set_win_pos.restype = ctypes.c_bool

        # SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
        swp_flags = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020

        def apply():
            hwnd = ctypes.c_void_p(form.Handle.ToInt64())
            wv = getattr(form, "webview", None)
            if transparent:
                # Drop DWM non-client shadow (DWMWA_NCRENDERING_POLICY=2 -> DWMNCRP_USEWINDOWSTYLE=0)
                # and disable Win11 system backdrop tint (DWMWA_SYSTEMBACKDROP_TYPE=38 -> DWMSBT_NONE=1;
                # harmlessly ignored on Win10).
                nc = ctypes.c_int(0)
                dwm_attr(hwnd, 2, ctypes.byref(nc), 4)
                sb = ctypes.c_int(1)
                dwm_attr(hwnd, 38, ctypes.byref(sb), 4)
                form.BackColor = Color.Black
                if wv is not None:
                    wv.DefaultBackgroundColor = Color.Transparent
                margins = MARGINS(-1, -1, -1, -1)
                dwm_extend(hwnd, ctypes.byref(margins))
            else:
                bg = ColorTranslator.FromHtml(background_color)
                if wv is not None:
                    wv.DefaultBackgroundColor = bg
                form.BackColor = bg
                margins = MARGINS(1, 1, 1, 1)
                dwm_extend(hwnd, ctypes.byref(margins))
                nc = ctypes.c_int(2)  # DWMNCRP_ENABLED: restore frameless drop shadow
                dwm_attr(hwnd, 2, ctypes.byref(nc), 4)
            set_win_pos(hwnd, None, 0, 0, 0, 0, swp_flags)
            form.Invalidate(True)
            form.Update()

        if getattr(form, "InvokeRequired", False):
            form.Invoke(Func[Type](apply))
        else:
            apply()
    except Exception as exc:  # noqa: BLE001 - a dark/gray strip is the worst case
        print(f"  could not update window transparency: {exc}")


def run(api: Any, host: str, port: int, *, storage: Path,
        fallback: Callable[[str], Any], transparent: bool = False,
        on_shutdown_release: Callable[[], None] | None = None) -> None:
    """Serve ``api`` and show it in the own window until that window closes."""
    import uvicorn

    cfg_kwargs: dict[str, Any] = {"host": host, "port": port, "log_level": "warning"}
    if sys.stdout is None or sys.stderr is None:
        cfg_kwargs["log_config"] = None
    server = uvicorn.Server(uvicorn.Config(api, **cfg_kwargs))
    win_ref: dict[str, Any] = {"window": None}

    def _request_shutdown() -> None:
        if on_shutdown_release is not None:
            try:
                on_shutdown_release()
            except Exception:
                pass
        server.should_exit = True
        w = win_ref.get("window")
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass

    api.state.request_shutdown = _request_shutdown

    thread = threading.Thread(target=server.run, name="weaponlab-server", daemon=True)
    thread.start()
    probe = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
    url = f"http://{probe}:{port}/"
    if not wait_listening(host, port, server=server, thread=thread):
        msg = (f"CoD Weapon Lab could not start its local server on {probe}:{port}. "
               "Another program may already be using that port.")
        print(f"  {msg}")
        if getattr(sys, "frozen", False):
            show_fatal_error("CoD Weapon Lab", msg)
            return
        _hold(server, thread)
        return
    try:
        show(url, storage, transparent, on_window_ready=lambda w: win_ref.__setitem__("window", w))
    except Exception as exc:  # noqa: BLE001 - any failure here has the same answer
        print(f"  the own window could not open ({type(exc).__name__}: {exc}); "
              "using the browser instead")
        fallback(url)
        _hold(server, thread)
        return
    server.should_exit = True
    thread.join(timeout=5)


def _hold(server: Any, thread: threading.Thread) -> None:
    """Keep serving on the background thread until Ctrl-C."""
    try:
        while thread.is_alive():
            thread.join(0.5)
    except KeyboardInterrupt:
        server.should_exit = True
        thread.join(timeout=5)
        raise


if __name__ == "__main__":
    # The own window onto a Weapon Lab that is already running:
    #     python -m codlab.desktop [http://127.0.0.1:8770/]
    here = Path(__file__).resolve().parent.parent
    show(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8770/",
         here / "workspace" / "window")

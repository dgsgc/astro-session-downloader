"""The settings and status page in the app's own window, instead of a browser tab.

    pythonw -s -B -m asdwin.window --port 8090

The tray starts this as a separate process (pywebview needs the main thread of its own process).
It shows the same page the downloader serves at http://localhost:8090, which still works in any
browser, in Microsoft Edge WebView2 (part of Windows 10 and 11). Only one window: opening it again
brings the open one forward. Links to other sites open in the default browser. The window
remembers its size and place, and asks before closing with unsaved changes.
"""

import ctypes
import json
import sys
import threading
from pathlib import Path

from asd import config as config_mod
from asdwin.alert import APP_ID

NAME = "Astro Session Downloader"
APP = Path(__file__).resolve().parents[2]
ICON = APP / "icon.ico"
STATE = Path(config_mod.default_dir()) / "window.json"
GO = STATE.with_name("window-page.txt")          # the page an open window is asked to show
GO_EVENT = "Local\\AstroSessionDownloaderWindowPage"

user32 = ctypes.windll.user32


def bring_forward_existing() -> bool:
    """If the window is already open, show it and return True."""
    hwnd = user32.FindWindowW(None, NAME)
    if not hwnd:
        return False
    user32.ShowWindow(hwnd, 9)                    # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


def go_event():
    k = ctypes.windll.kernel32
    k.CreateEventW.restype = ctypes.c_void_p
    return ctypes.c_void_p(k.CreateEventW(None, False, False, GO_EVENT))


def ask_open_window(path: str):
    """Have the window that's already open show this page."""
    try:
        GO.write_text(path, encoding="utf-8")
        ctypes.windll.kernel32.SetEvent(go_event())
    except OSError:
        pass


def set_icon(hwnd: int):
    if not ICON.exists():
        return
    LR_LOADFROMFILE, IMAGE_ICON, WM_SETICON = 0x10, 1, 0x80
    for size, which in ((16, 0), (32, 1)):        # ICON_SMALL, ICON_BIG
        h = user32.LoadImageW(None, str(ICON), IMAGE_ICON, size, size, LR_LOADFROMFILE)
        if h:
            user32.SendMessageW(hwnd, WM_SETICON, which, h)


def load_place() -> dict:
    try:
        p = json.loads(STATE.read_text(encoding="utf-8"))
        return {k: int(p[k]) for k in ("width", "height", "x", "y") if k in p}
    except (OSError, ValueError, TypeError):
        return {}


def save_place(window):
    try:
        STATE.write_text(json.dumps({"width": window.width, "height": window.height,
                                     "x": window.x, "y": window.y}), encoding="utf-8")
    except Exception:
        pass


class Api:
    """Called by the page (window.pywebview.api) so the window knows about unsaved changes."""

    def __init__(self):
        self.dirty = False

    def set_dirty(self, on):
        self.dirty = bool(on)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    port = 8090
    if "--port" in argv:
        port = int(argv[argv.index("--port") + 1])
    path = "/"
    if "--path" in argv and argv[argv.index("--path") + 1].startswith("/"):
        path = argv[argv.index("--path") + 1]           # e.g. /frames (when the window isn't open yet)

    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\AstroSessionDownloaderWindow")
    if ctypes.windll.kernel32.GetLastError() == 183:             # already open
        if path != "/":
            ask_open_window(path)
        bring_forward_existing()
        return 0
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass

    import webview

    api = Api()
    place = load_place()
    window = webview.create_window(
        NAME, f"http://localhost:{port}{path}", js_api=api,
        width=place.get("width", 900), height=place.get("height", 800),
        x=place.get("x"), y=place.get("y"),
        min_size=(560, 480), background_color="#0f1216", text_select=True)

    def shown():
        try:
            set_icon(int(window.native.Handle.ToInt64()))
        except Exception:
            pass

    def closing():
        save_place(window)
        return leave("Close without saving?")

    def leave(question: str) -> bool:
        if not api.dirty:
            return True
        MB_YESNO, MB_ICONWARNING, IDYES = 0x4, 0x30, 6
        hwnd = 0
        try:
            hwnd = int(window.native.Handle.ToInt64())
        except Exception:
            pass
        answer = user32.MessageBoxW(hwnd, "You've changed some settings without saving them.\n\n"
                                    + question, NAME, MB_YESNO | MB_ICONWARNING)
        return answer == IDYES

    def follow():
        """Another start of the app asked for a page (an alert was clicked)."""
        event = go_event()
        while ctypes.windll.kernel32.WaitForSingleObject(event, 0xFFFFFFFF) == 0:
            try:
                to = GO.read_text(encoding="utf-8")
                GO.unlink()
            except OSError:
                continue
            if to.startswith("/") and leave("Leave this page without saving?"):
                api.dirty = False
                window.load_url(f"http://localhost:{port}{to}")

    window.events.shown += shown
    window.events.closing += closing
    threading.Thread(target=follow, name="follow", daemon=True).start()
    webview.start(gui="edgechromium", private_mode=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

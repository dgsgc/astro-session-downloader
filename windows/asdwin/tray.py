"""The tray icon, with the downloader running inside it.

    pythonw -s -B -m asdwin.tray              the icon, the daily schedule and the settings page
                                              (shown in its own window: asdwin.window)
    pythonw -s -B -m asdwin.tray --uninstall  remove the login entry (the uninstaller runs this)
    pythonw -s -B -m asdwin.tray --open <link>  what Windows runs when an alert is clicked (alert.py)
    python  -s -B -m asdwin.tray --check      build the menu once and exit (for tests)
"""

import ctypes
import datetime as _dt
import logging
import os
import subprocess
import sys
import threading
import time
import webbrowser
import winreg
from pathlib import Path

from asd import WEBSITE, __version__
from asd import config as config_mod
from asd.__main__ import _logging
from asd.service import Service
from asdwin import alert

NAME = "Astro Session Downloader"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP = Path(__file__).resolve().parents[2]          # ...\Astro Session Downloader (holds python\ and app\)
PYTHONW = APP / "python" / "pythonw.exe"
ICON = APP / "icon.ico"
ALERT_ICON = APP / "alert-icon.png"
DATA = Path(config_mod.default_dir())
CONFIG = DATA / "config.toml"

log = logging.getLogger("asdwin")


# --- small Windows helpers ----------------------------------------------------------------------

def message(title: str, text: str, yes_no: bool = False) -> bool:
    MB_YESNO, MB_ICONINFO, MB_TOPMOST, MB_SETFOREGROUND = 0x4, 0x40, 0x40000, 0x10000
    flags = MB_ICONINFO | MB_TOPMOST | MB_SETFOREGROUND | (MB_YESNO if yes_no else 0)
    return ctypes.windll.user32.MessageBoxW(None, text, title, flags) == 6       # IDYES


def single_instance() -> bool:
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\AstroSessionDownloaderTray")
    return ctypes.windll.kernel32.GetLastError() != 183                          # ERROR_ALREADY_EXISTS


def login_command() -> str:
    return f'"{PYTHONW}" -s -B -m asdwin.tray'


# The Microsoft Store (MSIX) app starts at login through its package's startup task (AppxManifest.xml), which
# Windows lets people turn off in Settings → Apps → Startup; a Run entry wouldn't reach the real registry.
PACKAGE = config_mod.windows_package()
STARTUP_TASK = "AstroSessionDownloader"
TASK_KEY = (r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel"
            rf"\SystemAppData\{PACKAGE}\{STARTUP_TASK}")


def at_login() -> bool:
    if PACKAGE:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, TASK_KEY) as k:
                return winreg.QueryValueEx(k, "State")[0] in (2, 4)     # enabled, or enabled by policy
        except OSError:
            return True                                                 # not launched at login yet: Enabled="true"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, NAME)
            return True
    except OSError:
        return False


def set_at_login(on: bool):
    if PACKAGE:
        os.startfile("ms-settings:startupapps")         # only Windows' own setting can change a startup task
        return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, login_command())
        else:
            try:
                winreg.DeleteValue(k, NAME)
            except OSError:
                pass


def version() -> str:
    try:
        return (APP / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return __version__


# --- what the menu shows ------------------------------------------------------------------------

class Tray:
    def __init__(self, svc: Service, port: int):
        self.svc = svc
        self.port = port

    @property
    def url(self) -> str:
        return f"http://localhost:{self.port}"

    @property
    def set_up(self) -> bool:
        cfg = self.svc.cfg
        return CONFIG.exists() and cfg is not None and not self.svc.config_error and not cfg.problems()

    @property
    def status_line(self) -> str:
        if not self.set_up:
            return "Not set up yet: choose Set Up…"
        if self.svc.running():
            return self.svc.progress_text or "Downloading…"
        last = next((h for h in self.svc.history() if not h.get("check")), None) or self.svc.last()
        if not last:
            return "No downloads yet"
        when = last.get("finished_epoch") or 0
        if when:
            day = _dt.datetime.fromtimestamp(when)
            today = _dt.date.today()
            label = ("today" if day.date() == today else "yesterday" if day.date() == today - _dt.timedelta(days=1)
                     else day.strftime("%d %b"))
            return f"{last.get('title', '')}, {label} {day:%H:%M}"
        return last.get("title", "")

    @property
    def update(self):
        cfg = self.svc.cfg
        return self.svc.updates.available if cfg and cfg.notify.check_updates else None

    @property
    def schedule_line(self) -> str:
        cfg = self.svc.cfg
        if not (cfg and self.set_up):
            return ""
        return f"Every day at {cfg.schedule.at}" if cfg.schedule.enabled else "No daily download (schedule off)"

    @property
    def download_root(self) -> str:
        cfg = self.svc.cfg
        return os.path.expanduser(cfg.download_root) if cfg and cfg.download_root else ""

    # actions

    def open_page(self, path: str = "/"):
        """The settings page in the app's own window (window.py), or a browser if that can't start."""
        try:
            subprocess.Popen([str(PYTHONW), "-s", "-B", "-m", "asdwin.window", "--port", str(self.port),
                              "--path", path], creationflags=0x08000000)       # CREATE_NO_WINDOW
        except OSError:
            log.warning("couldn't open the settings window; using the browser", exc_info=True)
            webbrowser.open(self.url.rstrip("/") + path)

    def open_results(self):
        self.open_page("/frames?run=")

    def open_quality(self):
        self.open_page("/frames")

    def download_now(self):
        try:
            self.svc.start_run()
        except Exception as e:
            message("Couldn't start a download", str(e))

    def open_download_folder(self):
        root = self.download_root
        if root and os.path.isdir(root):
            os.startfile(root)
        else:
            message("Couldn't open the download folder", f"{root or 'No folder chosen yet'} isn't there. Is the drive connected?")

    def show_log(self):
        f = DATA / "asd.log"
        os.startfile(str(f if f.exists() else DATA))

    def open_data(self):
        DATA.mkdir(parents=True, exist_ok=True)
        os.startfile(str(DATA))

    def about(self):
        message(NAME, f"Version {version()}.\n\nCopies last night's light frames off your ASIAIRs as soon as imaging "
                "is over, or every morning, and checks every copy. It only ever reads from the ASIAIRs.\n\n"
                f"Settings and logs: {DATA}\n\n{WEBSITE}")


def build_menu(t: Tray, quit_fn):
    import pystray
    from pystray import Menu, MenuItem as Item

    def do(fn):
        return lambda icon, item: fn()

    return Menu(
        Item(lambda _: t.status_line, None, enabled=False),
        Item(lambda _: t.schedule_line, None, enabled=False, visible=lambda _: bool(t.schedule_line)),
        Item(lambda _: f"Version {t.update['version']} Is Out…" if t.update else "",
             lambda icon, item: t.update and webbrowser.open(t.update["url"]), visible=lambda _: bool(t.update)),
        Menu.SEPARATOR,
        Item(lambda _: "Open Settings and Status…" if t.set_up else "Set Up…", do(t.open_page), default=True),
        Item(lambda _: "Downloading…" if t.svc.running() else "Download Now", do(t.download_now),
             enabled=lambda _: t.set_up and not t.svc.running()),
        Item("Open Download Folder", do(t.open_download_folder), enabled=lambda _: bool(t.download_root)),
        Menu.SEPARATOR,
        Item("More", Menu(
            Item("Latest Results…", do(t.open_results), visible=lambda _: t.set_up),
            Item("Frame Quality…", do(t.open_quality), visible=lambda _: t.set_up),
            Item("Show Log", do(t.show_log)),
            Item("Open Settings Folder", do(t.open_data)),
            Item("Website and Help", lambda icon, item: webbrowser.open(WEBSITE)),
        )),
        Item("Start at Login…" if PACKAGE else "Start at Login", lambda icon, item: set_at_login(not at_login()),
             checked=lambda _: at_login()),
        Menu.SEPARATOR,
        Item(f"About {NAME}", do(t.about)),
        Item("Quit (No Downloads Until It's Started Again)", lambda icon, item: quit_fn(icon)),
    )


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # First, and alone: a link can come from anywhere, so it must never reach the other options.
    link = alert.asked(argv)
    wanted = None
    if link is not None:
        wanted = alert.page(link)
        if wanted is None:
            return 1
        argv = []
    if "--uninstall" in argv:
        set_at_login(False)
        return 0

    if "--check" in argv:                     # tests: everything but the icon and the web server
        svc = Service(str(CONFIG), str(DATA))
        t = Tray(svc, (svc.cfg.web.port if svc.cfg else 8090))
        build_menu(t, lambda icon: None)
        print(t.status_line)
        return 0

    first_run = not CONFIG.exists()
    if not single_instance():
        # Already running: open its page instead.
        port = 8090
        try:
            port = config_mod.load(str(CONFIG)).web.port
        except Exception:
            pass
        if wanted:
            Tray(None, port).open_page(wanted)
        else:
            webbrowser.open(f"http://localhost:{port}")
        return 0

    DATA.mkdir(parents=True, exist_ok=True)
    _logging(str(DATA), False)
    svc = Service(str(CONFIG), str(DATA))
    web = svc.cfg.web if svc.cfg else config_mod.Web()
    from asd.web import serve
    try:
        httpd = serve(svc, web.host, web.port)
    except OSError as e:
        log.error("couldn't open the settings page on port %s: %s", web.port, e)
        message(NAME, f"Port {web.port} is in use by another program, so the settings page can't open. "
                "Is the downloader already running from somewhere else?")
        return 1
    log.info("%s %s (Windows app %s): settings page at http://localhost:%s", NAME, __version__, version(), web.port)
    if first_run and not PACKAGE and not at_login():
        try:
            set_at_login(True)
        except OSError:
            pass

    try:
        if not PACKAGE:
            alert.register(PYTHONW, ALERT_ICON)
        svc.alerts.show = lambda title, body, path: alert.show(title, body, path, PACKAGE)
    except OSError:
        log.warning("couldn't register the app's alerts: using the plain ones", exc_info=True)

    stop = threading.Event()
    threading.Thread(target=svc.scheduler_loop, args=(stop,), name="scheduler", daemon=True).start()
    t = Tray(svc, web.port)

    def quit_fn(icon):
        if svc.running() and not message(NAME, "A download is running. Stop it and quit?", yes_no=True):
            return
        svc.stop_run()
        stop.set()
        httpd.shutdown()
        icon.stop()

    import pystray
    from PIL import Image
    icon = pystray.Icon(NAME, Image.open(ICON), NAME, build_menu(t, quit_fn))

    def poll(icon):
        icon.visible = True
        if first_run or wanted:
            t.open_page("/" if first_run else wanted)       # first run: straight to the settings page
        while not stop.is_set():
            try:
                icon.title = (NAME + ": " + t.status_line)[:127]
                icon.update_menu()
            except Exception:
                log.debug("tray update", exc_info=True)
            stop.wait(5)

    icon.run(setup=lambda i: threading.Thread(target=poll, args=(i,), daemon=True).start())
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""The alert on this computer, shown by the Mac or Windows app itself.

On Windows the downloader runs inside the tray app, which shows the alert directly (Desk.show). On a
Mac the downloader runs in the background and can't show an alert under the app's own name, but the
menu bar app can. So the downloader holds each alert out for a moment (in /api/state, which the app
reads every few seconds) and the app takes it. If nobody does, because the menu bar app isn't
running or isn't allowed to show notifications, the plain macOS alert is shown instead.
"""

import logging
import os
import sys
import threading
from typing import Callable, Optional

log = logging.getLogger(__name__)
WAIT_S = 20                 # the app looks every 5 seconds


def _n(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def text(res) -> tuple:
    """(title, body) for a result: short, because the page it opens has the rest."""
    if not res.finished_epoch:                      # the test alert
        return res.title, " ".join(res.lines)
    bits = []
    if res.result == "failed":
        title, bits = "Download failed", list(res.lines[:1])
    else:
        frames = _n(res.copied, "frame", "frames")
        if res.result == "partial":
            title = "The download needs a look"
            bits.append(f"{frames} copied and checked" if res.copied else "No frames copied")
            if res.failed:
                bits.append(f"{res.failed} failed")
            if res.conflicts:
                bits.append(_n(res.conflicts, "name clash", "name clashes"))
            bits += [f"{r.name} skipped" for r in res.rigs if r.state == "skipped"]
        else:
            title = f"{frames} copied and checked" if res.copied else "No new frames"
        got: dict = {}
        for r in res.rigs:
            for t, n in r.targets.items():
                got[t] = got.get(t, 0) + n
        if res.copied and res.result == "ok":
            names = sorted(got, key=lambda t: -got[t])
            bits.append(", ".join(names[:2]) + (f" and {len(names) - 2} more" if len(names) > 2 else ""))
        if res.graded:
            bits.append(f"{len(res.flagged)} to check" if res.flagged else
                        "stars slightly trailed" if res.slight else "all look fine")
        if res.low_space:
            bits.append(f"{' and '.join(res.low_space)} low on space")
    return title, " · ".join(b for b in bits if b)


def link(res) -> str:
    """The page a click opens."""
    return f"/frames?run={res.finished_epoch:.3f}" if res.finished_epoch else "/"


class Desk:
    """At most one alert, waiting for the app to take it."""

    def __init__(self, wait_s: float = WAIT_S):
        self.wait_s = wait_s
        self.lock = threading.Lock()
        self.waiting: Optional[dict] = None
        self.taken = threading.Event()
        self.count = 0
        self.show: Optional[Callable[[str, str, str], bool]] = None    # (title, body, page): the Windows tray's

    @staticmethod
    def app_installed() -> bool:
        return sys.platform == "darwin" and bool(os.environ.get("ASD_APP_BUILD"))

    def offer(self, res, plain: Callable[[], None]):
        """Hold the alert out for the app; plain() shows the ordinary one if the app doesn't take it."""
        if self.show:
            try:
                if self.show(*text(res), link(res)):
                    return
            except Exception:
                log.warning("the app couldn't show the alert: showing the plain one", exc_info=True)
            plain()
            return
        if not self.app_installed():
            plain()
            return
        title, body = text(res)
        with self.lock:
            self.count += 1
            mine = self.count
            self.waiting = {"id": mine, "title": title, "body": body, "path": link(res)}
            self.taken = taken = threading.Event()

        def wait():
            if taken.wait(self.wait_s):
                return
            with self.lock:
                if taken.is_set():
                    return
                if self.waiting and self.waiting["id"] == mine:
                    self.waiting = None
            log.info("the menu bar app didn't take the alert: showing the plain one")
            plain()
        threading.Thread(target=wait, name="alert", daemon=True).start()

    def take(self, which) -> bool:
        """The app is about to show it: True once, and only while the plain one hasn't been shown."""
        with self.lock:
            if not self.waiting or self.waiting["id"] != which:
                return False
            self.waiting = None
            self.taken.set()
            return True

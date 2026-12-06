"""Once a day, ask GitHub whether a newer release is out, so the page and menus can say so.

The apps aren't signed and don't update themselves, so without this nobody would hear about
fixes. It only reads the public "latest release" of the project: nothing about you or your
settings is sent (just the version you have, in the user agent). Off with [notify] check_updates.
"""

import json
import logging
import re
import threading
import urllib.request
from typing import Optional

from . import __version__

log = logging.getLogger(__name__)
LATEST = "https://api.github.com/repos/dgsgc/astro-session-downloader/releases/latest"
EVERY_S = 24 * 3600
FIRST_S = 60                 # after starting, so it doesn't slow the start


def parse(v: str) -> Optional[tuple]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", v.strip())
    return tuple(int(x) for x in m.groups()) if m else None


def newer(latest: str, current: str = __version__) -> bool:
    a, b = parse(latest), parse(current)
    return bool(a and b and a > b)


class Checker:
    def __init__(self, enabled=lambda: True, url: str = LATEST):
        self.enabled = enabled           # read each time, so the setting takes effect without a restart
        self.url = url
        self.available: Optional[dict] = None    # {"version": "1.1.0", "url": release page}

    def check(self) -> Optional[dict]:
        req = urllib.request.Request(self.url, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"astro-session-downloader/{__version__}"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                j = json.load(r)
        except Exception as e:           # offline, rate-limited, or no release yet: try tomorrow
            log.debug("update check: %s", e)
            return self.available
        tag = str(j.get("tag_name") or "")
        if j.get("draft") or j.get("prerelease") or not newer(tag):
            self.available = None
        else:
            self.available = {"version": tag.lstrip("v"), "url": str(j.get("html_url") or "")}
            log.info("version %s is out (this is %s)", self.available["version"], __version__)
        return self.available

    def loop(self, stop: threading.Event):
        wait = FIRST_S
        while not stop.wait(wait):
            if self.enabled():
                self.check()
            else:
                self.available = None
            wait = EVERY_S

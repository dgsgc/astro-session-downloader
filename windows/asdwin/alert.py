"""The alert after a download, under the app's own name and icon, and the link a click on it opens.

Windows only shows an alert under a name it knows. The Store app has one from its package; for the
Setup.exe install the tray registers one for this user when it starts (register()).

A click opens astro-session-downloader:run/<when the download finished>, which Windows hands to
"asdwin.tray --open". Any program or web page can open such a link, so page() accepts only that one
shape and turns it into the results page of a download; everything else is refused.
"""

import logging
import re
from typing import Optional

from asd import notify

log = logging.getLogger("asdwin")

NAME = "Astro Session Downloader"
APP_ID = "dgsgc.AstroSessionDownloader"         # the settings window's too (window.py)
STORE_APP = "AstroSessionDownloader"            # Application Id in msix/AppxManifest.xml
SCHEME = "astro-session-downloader"             # also in msix/AppxManifest.xml and installer.iss
ID_KEY = rf"Software\Classes\AppUserModelId\{APP_ID}"
LINK_KEY = rf"Software\Classes\{SCHEME}"


def link(path: str) -> str:
    """The link for a page of the app: /frames?run=123.456, else just the app."""
    m = re.fullmatch(r"/frames\?run=(\d{1,12}(?:\.\d{1,6})?)", path)
    return f"{SCHEME}:run/{m[1]}" if m else f"{SCHEME}:open"


def page(uri: str) -> Optional[str]:
    """The page a link opens; None when it isn't one of ours."""
    m = re.fullmatch(rf"{SCHEME}:(?://)?(?:open/?|run/(\d{{1,12}}(?:\.\d{{1,6}})?)/?)", uri, re.I | re.A)
    return None if not m else f"/frames?run={m[1]}" if m[1] else "/"


def asked(argv) -> Optional[str]:
    """The link the app was started with, if any: "--open <link>", or just the link (the Store app)."""
    if "--open" in argv:
        i = argv.index("--open") + 1
        return argv[i] if i < len(argv) else ""
    return next((a for a in argv if a.lower().startswith(SCHEME + ":")), None)


def register(pythonw, icon, winreg=None):
    """Tell Windows the app's name and icon for alerts, and what opens its links. This user only;
    the uninstaller removes both keys (installer.iss)."""
    if winreg is None:
        import winreg
    values = [(ID_KEY, "DisplayName", NAME), (ID_KEY, "IconUri", str(icon)),
              (LINK_KEY, "", f"URL:{NAME}"), (LINK_KEY, "URL Protocol", ""),
              (LINK_KEY + r"\shell\open\command", "", f'"{pythonw}" -s -B -m asdwin.tray --open "%1"')]
    for key, name, value in values:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)


def show(title: str, body: str, path: str, package: str = "") -> bool:
    """False if it couldn't be shown (the plain alert is used instead)."""
    app_id = f"{package}!{STORE_APP}" if package else APP_ID
    return notify.windows_toast(title, body, link(path), app_id)

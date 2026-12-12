"""Telling you how the download went: an alert on this computer, and optionally your phone
(ntfy, free app) or a Discord channel."""

import json
import logging
import os
import shutil
import subprocess
import sys
import urllib.request

from . import __version__

log = logging.getLogger(__name__)
USER_AGENT = f"astro-session-downloader/{__version__}"    # Discord refuses Python's default user agent


def send(cfg_notify, res):
    title = res.title
    body = " · ".join(res.lines)
    problem = res.result in ("partial", "failed")
    if cfg_notify.desktop:
        desktop(title, body)
    if cfg_notify.only_problems and not (problem or getattr(res, "low_space", None)):
        return
    if cfg_notify.ntfy_url:
        ntfy(cfg_notify.ntfy_url, title, "\n".join(res.lines), problem)
    if cfg_notify.discord_webhook:
        discord(cfg_notify.discord_webhook, f"**{title}**\n" + "\n".join(res.lines))


def desktop(title: str, body: str):
    try:
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/osascript", "-e", "on run argv",
                            "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                            "-e", "end run", title, body], capture_output=True, timeout=15)
        elif os.name == "nt":
            _windows_toast(title, body)
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", "--app-name=Astro Session Downloader", title, body],
                           capture_output=True, timeout=15)
    except Exception as e:
        log.warning("couldn't show a desktop alert: %s", e)


def _windows_toast(title: str, body: str):
    """A Windows notification using only what ships with Windows 10 and 11."""
    def esc(s):
        return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                 .replace('"', "&quot;").replace("'", "''"))
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] > $null;"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
        f"$x.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text>{esc(title)}</text>"
        f"<text>{esc(body)}</text></binding></visual></toast>');"
        "$t = [Windows.UI.Notifications.ToastNotification]::new($x);"
        # Windows only shows toasts from a registered app; PowerShell's own ID always is.
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($t)"
    )
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _post(url: str, data: bytes, headers: dict):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, **headers}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def ntfy(url: str, title: str, body: str, problem: bool):
    try:
        # Titles go in an HTTP header, so keep them plain ASCII.
        _post(url, body.encode("utf-8"), {
            "Title": title.encode("ascii", "replace").decode(),
            "Tags": "warning" if problem else "telescope",
            "Priority": "high" if problem else "default",
        })
    except Exception as e:
        log.warning("ntfy failed: %s", e)


def discord(webhook: str, text: str):
    try:
        _post(webhook, json.dumps({"content": text[:1900]}).encode(), {"Content-Type": "application/json"})
    except Exception as e:
        log.warning("Discord failed: %s", e)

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


def send(cfg_notify, res, desk=None):
    """desk: where the Mac app picks up the alert on this computer (alerts.py)."""
    title = res.title
    body = " · ".join(res.lines)
    problem = res.result in ("partial", "failed")
    report = getattr(res, "report", "") or ""
    if report and not os.path.isfile(report):
        report = ""
    if cfg_notify.desktop:
        if desk:
            desk.offer(res, lambda: desktop(title, body, report))
        else:
            desktop(title, body, report)
    if cfg_notify.only_problems and not (problem or getattr(res, "low_space", None)):
        return
    attach = report if getattr(cfg_notify, "attach_report", False) else ""
    if cfg_notify.ntfy_url:
        ntfy(cfg_notify.ntfy_url, title, "\n".join(res.lines), problem, attach)
    if cfg_notify.discord_webhook:
        discord(cfg_notify.discord_webhook, f"**{title}**\n" + "\n".join(res.lines), attach)


def desktop(title: str, body: str, report: str = ""):
    try:
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/osascript", "-e", "on run argv",
                            "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                            "-e", "end run", title, body], capture_output=True, timeout=15)
        elif os.name == "nt":
            _windows_toast(title, body, report)
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", "--app-name=Astro Session Downloader", title, body],
                           capture_output=True, timeout=15)
    except Exception as e:
        log.warning("couldn't show a desktop alert: %s", e)


def _windows_toast(title: str, body: str, report: str = ""):
    """A Windows notification using only what ships with Windows 10 and 11."""
    def esc(s):
        return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                 .replace('"', "&quot;").replace("'", "''"))
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] > $null;"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
        f"$x.LoadXml('<toast{_launch(report, esc)}><visual><binding template=\"ToastGeneric\"><text>{esc(title)}</text>"
        f"<text>{esc(body)}</text></binding></visual></toast>');"
        "$t = [Windows.UI.Notifications.ToastNotification]::new($x);"
        # Windows only shows toasts from a registered app; PowerShell's own ID always is.
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($t)"
    )
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _launch(report: str, esc) -> str:
    """Clicking the Windows alert opens the Frame quality report."""
    if not report:
        return ""
    import pathlib
    return f' activationType="protocol" launch="{esc(pathlib.Path(report).as_uri())}"'


def _header(s: str) -> str:
    """An HTTP header value: plain ASCII as it is, anything else RFC 2047 encoded (ntfy reads it)."""
    import base64
    try:
        s.encode("ascii")
        return s.replace("\n", "\\n")
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(s.encode("utf-8")).decode() + "?="


def _post(url: str, data: bytes, headers: dict):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, **headers}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def ntfy(url: str, title: str, body: str, problem: bool, attach: str = ""):
    try:
        head = {
            # Titles go in an HTTP header, so keep them plain ASCII.
            "Title": title.encode("ascii", "replace").decode(),
            "Tags": "warning" if problem else "telescope",
            "Priority": "high" if problem else "default",
        }
        if attach:
            # The report is the request body; the alert's text goes in a header.
            with open(attach, "rb") as f:
                data = f.read()
            _post(url, data, {**head, "Filename": os.path.basename(attach).encode("ascii", "replace").decode(),
                              "Message": _header(body)})
            return
        _post(url, body.encode("utf-8"), head)
    except Exception as e:
        log.warning("ntfy failed: %s", e)


def discord(webhook: str, text: str, attach: str = ""):
    try:
        if attach:
            import uuid
            with open(attach, "rb") as f:
                data = f.read()
            b = uuid.uuid4().hex
            name = os.path.basename(attach).replace('"', "")
            parts = [
                f'--{b}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n'.encode()
                + json.dumps({"content": text[:1900]}).encode() + b"\r\n",
                f'--{b}\r\nContent-Disposition: form-data; name="files[0]"; filename="{name}"\r\nContent-Type: text/html\r\n\r\n'.encode("utf-8")
                + data + b"\r\n",
                f"--{b}--\r\n".encode(),
            ]
            _post(webhook, b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={b}"})
            return
        _post(webhook, json.dumps({"content": text[:1900]}).encode(), {"Content-Type": "application/json"})
    except Exception as e:
        log.warning("Discord failed: %s", e)

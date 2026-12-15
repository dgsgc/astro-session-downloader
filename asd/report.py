"""The Frame quality page as one stand-alone HTML file: the grades, charts and previews of the
frames to check, all inside the file. It opens in any browser (a phone too) with nothing else
running, so it can be saved next to the frames, attached to the morning alert or emailed.
"""

import base64
import datetime as dt
import json
import logging
import os
from typing import List, Optional

from . import grade

log = logging.getLogger(__name__)

STATIC = os.path.join(os.path.dirname(__file__), "web_static")
PREVIEW_WIDTH = 420
PREVIEW_BUDGET = 6_000_000          # bytes of previews at most, so the file stays small enough to send


def _icon() -> str:
    try:
        with open(os.path.join(STATIC, "icon.svg"), "rb") as f:
            return "data:image/svg+xml;base64," + base64.b64encode(f.read()).decode()
    except OSError:
        return ""


def build(state_dir: str, root: str, keys: Optional[List[str]] = None, title: str = "") -> str:
    """keys: the sessions to include (all graded sessions when empty)."""
    sessions = grade.sessions(state_dir, root)
    if keys:
        order = {k: i for i, k in enumerate(keys)}
        sessions = sorted((s for s in sessions if s["key"] in order), key=lambda s: order[s["key"]])
    reports, previews, used = {}, {}, 0
    for s in sessions:
        found = grade.resolve(state_dir, root, s["key"])
        if not found:
            continue
        rep = grade.report(*found)
        rep["path"] = found[0] if s["kind"] == "manual" else ""
        reports[s["key"]] = rep
        pics = {}
        for g in rep["groups"]:
            for r in g["rows"]:
                if not r["flag"] or used > PREVIEW_BUDGET:
                    continue
                try:
                    png = grade.preview_png(os.path.join(found[0], r["file"]), PREVIEW_WIDTH)
                except Exception as e:
                    log.info("no preview of %s: %s", r["file"], e)
                    continue
                used += len(png)
                pics[r["file"]] = "data:image/png;base64," + base64.b64encode(png).decode()
        previews[s["key"]] = pics
    sessions = [{k: v for k, v in s.items() if k != "path"} for s in sessions if s["key"] in reports]
    data = {"sessions": sessions, "reports": reports, "previews": previews,
            "first": sessions[0]["key"] if sessions else None,
            "made": dt.datetime.now().strftime("%d %b %Y, %H:%M")}
    with open(os.path.join(STATIC, "frames.html"), encoding="utf-8") as f:
        page = f.read()
    blob = json.dumps(data).replace("</", "<\\/")
    page = page.replace("{{TOKEN}}", "")
    page = page.replace('src="/icon.svg"', f'src="{_icon()}"').replace('href="/icon.svg"', f'href="{_icon()}"')
    page = page.replace("<script>\nconst TOKEN", f"<script>window.ASD_STATIC = {blob};</script>\n<script>\nconst TOKEN", 1)
    if title:
        page = page.replace("<title>Frame quality · Astro Session Downloader</title>", f"<title>{title}</title>", 1)
    return page


def save_morning(state_dir: str, root: str, keys: List[str], night: str) -> Optional[str]:
    """Write "Frame quality <night>.html" in the download folder; returns its path."""
    if not keys:
        return None
    name = f"Frame quality {night}.html"
    path = os.path.join(root, name)
    html = build(state_dir, root, keys, title=f"Frame quality, {night}")
    tmp = os.path.join(root, f".{name}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(html)
    os.replace(tmp, path)
    from .copier import _tidy_appledouble
    _tidy_appledouble(tmp)
    _tidy_appledouble(path)
    return path

"""Guiding figures for each exposure, from Astro Rig Monitor (which hears the ASIAIR's guiding all
night; this app never connects to the ASIAIR's guiding port itself, see relay.py).

    GET http://<monitor>/api/exposures?rig=<its id for the rig, or the ASIAIR's address>&since=<ISO UTC>
    -> [{"rig", "start": "2026-12-14T21:03:10Z", "end", "exposure_s", "target", "filter",
         "file": "Light_...fit" or null, "rms_total", "rms_ra", "rms_dec", "units": "arcsec",
         "guide_frames", "star_lost", "max_error", "dither_or_settle", "approx"}, ...]

Frames are matched by file name (the monitor hears the ASIAIR save each one), otherwise by the
exposure's start: the frame's DATE-OBS (UTC) within MATCH_S of the monitor's start (APPROX_S for rows
the monitor rebuilt from older recordings, marked "approx"). No monitor, no answer or no match: the
frame is graded on its stars alone.
"""

import datetime as dt
import json
import logging
import urllib.parse
import urllib.request
from typing import Callable, List, Optional

log = logging.getLogger(__name__)

MATCH_S = 15
APPROX_S = 60
HTTP_TIMEOUT_S = 10


def _when(s) -> Optional[float]:
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        return float(s)
    if not isinstance(s, str) or not s:
        return None
    try:
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:                     # FITS DATE-OBS is UTC without a zone
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.timestamp()


def fetch(addr: str, port: int, rig: str, since: str) -> List[dict]:
    q = urllib.parse.urlencode({"rig": rig, "since": since})
    try:
        with urllib.request.urlopen(f"http://{addr}:{port}/api/exposures?{q}", timeout=HTTP_TIMEOUT_S) as r:
            data = json.loads(r.read(20_000_000))
    except (OSError, ValueError) as e:
        log.info("no guiding figures from Astro Rig Monitor at %s:%s (%s)", addr, port, e)
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def _f(v):
    return round(float(v), 3) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def matcher(rows: List[dict]) -> Callable:
    """guiding(date_obs, exposure_s, file=None) -> {"rms_total", "rms_ra", "rms_dec", "star_lost"} or None"""
    by_file = {d["file"].rsplit("/", 1)[-1]: d for d in rows if isinstance(d.get("file"), str)}
    timed = sorted(((_when(d.get("start")), d) for d in rows if _when(d.get("start")) is not None),
                   key=lambda td: td[0])

    def pick(d):
        lost = d.get("star_lost")
        out = {"rms_total": _f(d.get("rms_total")), "rms_ra": _f(d.get("rms_ra")), "rms_dec": _f(d.get("rms_dec")),
               "star_lost": int(lost) if isinstance(lost, (int, float)) and not isinstance(lost, bool) else None}
        return out if out["rms_total"] is not None or out["star_lost"] else None

    def guiding(date_obs, exposure_s=None, file=None):
        if file and file in by_file:
            return pick(by_file[file])
        t = _when(date_obs)
        if t is None or not timed:
            return None
        best = min(timed, key=lambda td: abs(td[0] - t))
        return pick(best[1]) if abs(best[0] - t) <= (APPROX_S if best[1].get("approx") else MATCH_S) else None

    return guiding

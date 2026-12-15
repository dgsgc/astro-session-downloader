"""What's been imaged, for Astro Target Planner's sky map: atp-coverage.json in the download folder.

Each light frame copied is noted (from its FITS header only) in coverage-frames.json in the app's
own folder, so frames moved or deleted later still count. After each download the notes are
grouped into fields (one rig, target and pointing) and written out:

{"format": "atp-coverage", "version": 1, "made": ISO UTC, "source": "Astro Session Downloader x",
 "fields": [{"rig", "target", "camera", "telescope", "focal_mm", "ra", "dec", "angle", "asiair_angle",
             "w", "h", "solved", "nights": {"YYYY-MM-DD": {"Ha": [subs, seconds]}}}]}

Off unless [copy] coverage = true (a test for now). Standard library only.
"""

import datetime as dt
import json
import logging
import math
import os
import re
from typing import Dict, List, Optional

from . import __version__
from .frames import FILTER_NAMES

log = logging.getLogger(__name__)

INDEX = "coverage-frames.json"
OUT = "atp-coverage.json"


def read_header(path: str) -> Dict[str, str]:
    head: Dict[str, str] = {}
    with open(path, "rb") as f:
        for _ in range(40):                                  # 40 blocks of 36 cards is plenty
            block = f.read(2880)
            if len(block) < 2880:
                break
            for i in range(0, 2880, 80):
                card = block[i:i + 80].decode("ascii", "replace")
                key = card[:8].strip()
                if key == "END":
                    return head
                if card[8:10] == "= ":
                    val = card[10:]
                    if val.lstrip().startswith("'"):
                        m = re.match(r"\s*'((?:[^']|'')*)'", val)
                        val = m.group(1).replace("''", "'").rstrip() if m else ""
                    else:
                        val = val.split("/", 1)[0].strip()
                    head.setdefault(key, val)
    return head


def _f(h, k) -> Optional[float]:
    try:
        v = float(h[k])
        return v if math.isfinite(v) else None
    except (KeyError, ValueError):
        return None


def _sexa(s: str, hours: bool) -> Optional[float]:
    """OBJCTRA '20 58 47' (hours) or OBJCTDEC '+44 19 48' in degrees."""
    m = re.match(r"\s*([+-]?)(\d+)[\s:]+(\d+)[\s:]+([\d.]+)", s or "")
    if not m:
        return None
    v = int(m.group(2)) + int(m.group(3)) / 60 + float(m.group(4)) / 3600
    v = -v if m.group(1) == "-" else v
    return v * 15 if hours else v


def _wcs(h) -> Optional[dict]:
    """Centre, angle (east of north) and size from a plate solve, if the header has one."""
    keys = [_f(h, k) for k in ("CRVAL1", "CRVAL2", "CRPIX1", "CRPIX2", "CD1_1", "CD1_2", "CD2_1", "CD2_2")]
    nx, ny = _f(h, "NAXIS1"), _f(h, "NAXIS2")
    if None in keys or not nx or not ny or "TAN" not in h.get("CTYPE1", ""):
        return None
    ra0, dec0, px, py, a, b, c, d = keys
    dx, dy = (nx + 1) / 2 - px, (ny + 1) / 2 - py
    xi, eta = math.radians(a * dx + b * dy), math.radians(c * dx + d * dy)
    r0, d0 = math.radians(ra0), math.radians(dec0)
    den = math.cos(d0) - eta * math.sin(d0)
    ra = math.degrees(r0 + math.atan2(xi, den)) % 360
    dec = math.degrees(math.atan2(math.sin(d0) + eta * math.cos(d0), math.hypot(xi, den)))
    scale = math.sqrt(abs(a * d - b * c))
    return {"ra": round(ra, 5), "dec": round(dec, 5), "angle": round(math.degrees(math.atan2(b, d)) % 360, 2),
            "w": round(nx * scale, 4), "h": round(ny * scale, 4), "solved": True}


def night_of(date_obs: str) -> str:
    """The evening a frame belongs to (local date; the day changes at noon), from its DATE-OBS (UTC)."""
    try:
        t = dt.datetime.fromisoformat(date_obs.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return ""
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return (t.astimezone() - dt.timedelta(hours=12)).date().isoformat()


def frame_record(path: str, rig: str, target: str, night: str = "") -> Optional[dict]:
    """What the map needs from one light frame, or None if its header has no position."""
    try:
        h = read_header(path)
    except OSError as e:
        log.info("coverage: couldn't read %s: %s", path, e)
        return None
    rec = {"rig": rig, "target": target or h.get("OBJECT", "").strip(), "camera": h.get("INSTRUME") or None,
           "telescope": h.get("TELESCOP") or None, "focal_mm": _f(h, "FOCALLEN")}
    w = _wcs(h)
    if w:
        rec.update(w)
    else:
        ra, dec = _f(h, "RA"), _f(h, "DEC")
        if ra is None or dec is None:
            ra, dec = _sexa(h.get("OBJCTRA", ""), True), _sexa(h.get("OBJCTDEC", ""), False)
        if ra is None or dec is None:
            return None
        rec.update(ra=round(ra, 5), dec=round(dec, 5), angle=None, solved=False)
        # XPIXSZ already includes any binning (the ASIAIR and N.I.N.A. both write it so).
        nx, ny, pix, fl = _f(h, "NAXIS1"), _f(h, "NAXIS2"), _f(h, "XPIXSZ"), rec["focal_mm"]
        if nx and ny and pix and fl:
            k = pix / fl * 206.265 / 3600
            rec.update(w=round(nx * k, 4), h=round(ny * k, 4))
        else:
            rec.update(w=None, h=None)
        rot = _f(h, "ROTATOR")
        if rot is not None:
            rec["asiair_angle"] = rot
    filt = h.get("FILTER", "").strip()
    rec["filter"] = FILTER_NAMES.get(filt, filt)
    rec["seconds"] = _f(h, "EXPTIME") or _f(h, "EXPOSURE") or 0
    rec["night"] = night_of(h.get("DATE-OBS", "")) or night
    return rec


def note(state_dir: str, records: Dict[str, dict]):
    """Add frames (key: a stable id such as the copied file's path below the download folder)."""
    if not records:
        return
    path = os.path.join(state_dir, INDEX)
    idx = load_index(state_dir)
    idx.update(records)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(idx, f)
    os.replace(tmp, path)


def load_index(state_dir: str) -> Dict[str, dict]:
    try:
        with open(os.path.join(state_dir, INDEX)) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _sep(a, b) -> float:
    """Angle between two sky positions, degrees."""
    r1, d1, r2, d2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(r1 - r2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def _ang(r):
    """Position angle east of north: the solve's, else from the ASIAIR's camera angle (180 - ROTATOR)."""
    if r.get("angle") is not None:
        return r["angle"]
    if r.get("asiair_angle") is not None:
        return (180 - r["asiair_angle"]) % 360
    return None


def fields(idx: Dict[str, dict]) -> List[dict]:
    """Group frames into fields: same rig and target, centres within a tenth of the smaller side
    (three tenths if either is unsolved, as the mount's position can be 0.2 degrees out; half a
    degree when the size isn't known) and angles within 5 degrees, a half turn counting as the same."""
    out: List[dict] = []
    for r in sorted(idx.values(), key=lambda r: (r.get("rig", ""), r.get("target", ""), r.get("night", ""))):
        match = None
        for f in out:
            if f["rig"] != r.get("rig") or f["target"] != r.get("target"):
                continue
            sides = [v for v in (f.get("w"), f.get("h"), r.get("w"), r.get("h")) if v]
            loose = not (f.get("solved") and r.get("solved"))
            tol = (0.3 if loose else 0.1) * min(sides) if sides else 0.5
            if _sep((f["ra"], f["dec"]), (r["ra"], r["dec"])) > tol:
                continue
            a1, a2 = _ang(f), _ang(r)
            if a1 is not None and a2 is not None and abs((a1 - a2 + 90) % 180 - 90) > 5:
                continue
            match = f
            break
        if match is None:
            match = {k: r.get(k) for k in ("rig", "target", "camera", "telescope", "focal_mm", "ra", "dec",
                                            "angle", "w", "h", "solved")}
            if r.get("asiair_angle") is not None:
                match["asiair_angle"] = r["asiair_angle"]
            match["nights"], match["_n"] = {}, 0
            out.append(match)
        elif r.get("solved") and not match.get("solved"):        # a solve beats the mount's position
            match.update(ra=r["ra"], dec=r["dec"], angle=r.get("angle"), w=r.get("w"), h=r.get("h"),
                         solved=True, _n=0)
            match.pop("asiair_angle", None)
        elif bool(r.get("solved")) == bool(match.get("solved")):
            n = match["_n"]                                   # centre: running mean of the frames
            match["ra"] = round((match["ra"] * n + r["ra"]) / (n + 1), 5)
            match["dec"] = round((match["dec"] * n + r["dec"]) / (n + 1), 5)
        if bool(r.get("solved")) == bool(match.get("solved")):
            match["_n"] += 1
        tally = match["nights"].setdefault(r.get("night") or "", {}).setdefault(r.get("filter") or "", [0, 0])
        tally[0] += 1
        tally[1] = round(tally[1] + (r.get("seconds") or 0), 1)
    for f in out:
        f.pop("_n", None)
    return out


def write(state_dir: str, root: str) -> Optional[str]:
    idx = load_index(state_dir)
    if not idx:
        return None
    doc = {"format": "atp-coverage", "version": 1,
           "made": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "source": f"Astro Session Downloader {__version__}", "fields": fields(idx)}
    path = os.path.join(root, OUT)
    tmp = os.path.join(root, f".{OUT}.tmp")
    with open(tmp, "w") as f:
        json.dump(doc, f, indent=1)
    os.replace(tmp, path)
    from .copier import _tidy_appledouble
    _tidy_appledouble(tmp)
    _tidy_appledouble(path)
    return path


def scan(state_dir: str, root: str, progress=lambda n: None) -> int:
    """Note every light frame already in the download folder (for frames copied before this was on).
    The rig isn't known for these: the folder's first part is used (usually the target or rig)."""
    records, n = {}, 0
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if not d.startswith(".")]
        for name in fn:
            low = name.lower()
            if not low.endswith((".fit", ".fits")) or low.startswith((".", "flat", "dark", "bias")):
                continue
            path = os.path.join(dp, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            h_target = re.match(r"^[Ll]ight_(.+?)_[0-9]+(\.[0-9]+)?m?s_", name)
            rec = frame_record(path, "", h_target.group(1) if h_target else "")
            if rec:
                records[rel] = rec
                n += 1
                if n % 200 == 0:
                    progress(n)
    note(state_dir, records)
    return n

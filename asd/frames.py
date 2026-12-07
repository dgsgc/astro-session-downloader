"""Which files are light frames (and flats), and which folder each one goes in.

These rules match the ASIAIR's own layout: frames are saved under a folder called "Light"
(in Autorun/ or Plan/), usually with a folder per target below it, and names like
  Light_M 31_120.0s_Bin1_2600MC_gain100_20261112-201000_-10.0C_0001.fit
Flats go in a "Flat" folder, named like Flat_170.0ms_Bin1_2600MC_gain100_20261028-111332_0001.fit
(no target in the name; the filter is there for mono cameras, as with lights).
"""

import datetime as _dt
import re
from typing import Optional

FRAME_EXTS = (".fit", ".fits")
CALIBRATION_DIRS = {"flat", "flats", "dark", "darks", "bias", "darkflat", "darkflats"}

_UNSAFE = re.compile(r'[:*?"<>|\\/]')
_TARGET_FROM_NAME = re.compile(r"^[Ll]ight_(.+)_[0-9]+(\.[0-9]+)?m?s_")
# ..._Bin1_533MM_O_gain100_...: camera, then filter (mono cameras with a filter wheel only)
_FILTER_FROM_NAME = re.compile(r"_Bin[0-9]+_[^_]+_([^_]+)_gain[0-9]", re.IGNORECASE)
# The ASIAIR's file-name settings can leave out the camera and gain: ..._Bin1_L_20261207-100526_...
# Then whatever sits between Bin and the timestamp, less any camera, gain or temperature, is the filter.
_BIN_TO_STAMP = re.compile(r"_Bin[0-9]+_(.*?)_?20[0-9]{6}-[0-9]{6}", re.IGNORECASE)
_NOT_A_FILTER = re.compile(r"^(gain[0-9]+|offset[0-9]+|-?[0-9.]+C|(ASI)?[0-9]{3,4}(MM|MC|M|C)([ -]?(Pro|Duo|Air))?)$",
                           re.IGNORECASE)
# The ASIAIR's one-letter narrowband names, spelled out as most people name their folders.
FILTER_NAMES = {"H": "Ha", "O": "OIII", "S": "SII"}
_STAMP = re.compile(r"(20[0-9][0-9])-?([01][0-9])-?([0-3][0-9])[-_T]([0-2][0-9])-?([0-5][0-9])-?([0-5][0-9])")


def safe_name(s: str) -> str:
    """A folder name every drive can store (exFAT and Windows refuse : * ? " < > | \\ /)."""
    s = _UNSAFE.sub("_", s).rstrip(". ").lstrip(" ")
    return s or "Unknown"


FLAT_DIRS = {"flat", "flats"}
DARKFLAT_DIRS = {"darkflat", "darkflats", "dark flat", "dark flats", "flatdark", "flatdarks"}
FLATS_FOLDER = {"flat": "Flats", "darkflat": "Dark Flats"}


def frame_kind(rel: str) -> Optional[str]:
    """"light", "flat", "darkflat", or None for anything else (darks, bias, previews, thumbnails).
    rel: path below the share root, with / separators."""
    parts = rel.split("/")
    if len(parts) < 2 or any(p.startswith(".") for p in parts):
        return None
    name = parts[-1].lower()
    if not name.endswith(FRAME_EXTS):
        return None
    dirs = [p.lower() for p in parts[:-1]]
    if DARKFLAT_DIRS.intersection(dirs) or name.startswith(("darkflat_", "flatdark_")):
        return "darkflat"
    if FLAT_DIRS.intersection(dirs) or name.startswith("flat_"):
        return "flat"
    if "light" in dirs and not CALIBRATION_DIRS.intersection(dirs):
        return "light"
    return None


def is_light(rel: str) -> bool:
    return frame_kind(rel) == "light"


def flats_folders(layout: str, kind: str, targets, scope: str, night: str, rig: str, filt: str) -> list:
    """Where a flat (or dark flat) goes: a "Flats" folder inside the session folder of each target
    the rig shot that night (flats apply to all of them), with the filter's folder when the layout
    has one. A night with no lights (flats taken another day) gets a session folder of its own,
    named "Flats". Without {filter} in the layout, a mono camera's flats get a folder per filter
    inside "Flats", so they don't mix."""
    sub = FLATS_FOLDER[kind]
    if filt and "{filter}" not in layout:
        sub += "/" + safe_name(filt)
    names = sorted(targets) or ["Flats"]
    out = []
    for t in names:
        f = dest_rel(layout, t, scope, night, rig, filt) + "/" + sub
        if f not in out:
            out.append(f)
    return out


def target_for(rel: str) -> str:
    """The folder below "Light" if there is one, else the target in the file name."""
    parts = rel.split("/")
    dirs = parts[:-1]
    lower = [d.lower() for d in dirs]
    if "light" in lower:
        i = len(lower) - 1 - lower[::-1].index("light")
        if i + 1 < len(dirs):
            return safe_name(dirs[i + 1])
    m = _TARGET_FROM_NAME.match(parts[-1])
    return safe_name(m.group(1)) if m else "Unknown"


def filter_for(name: str) -> str:
    """The filter in an ASIAIR file name ("O" becomes "OIII"), or "" for a colour camera."""
    m = _FILTER_FROM_NAME.search(name)
    if m:
        f = m.group(1)
    else:
        m = _BIN_TO_STAMP.search(name)
        words = [w for w in (m.group(1).split("_") if m else []) if w and not _NOT_A_FILTER.match(w)]
        if len(words) != 1:
            return ""
        f = words[0]
    return safe_name(FILTER_NAMES.get(f.upper(), f)) if len(f) <= 1 else safe_name(f)


_PANEL = re.compile(r"(_[0-9]+-[0-9]+| [Pp]anel [0-9]+)$")


def project_for(target: str) -> str:
    """The mosaic a panel belongs to ("NGC 7000_1-2" is a panel of "NGC 7000"), else the target."""
    return _PANEL.sub("", target).rstrip() or target


def night_date(name: str, mtime: Optional[float] = None) -> str:
    """The date the night's session started (YYYY-MM-DD): anything before midday is the night before.

    Uses the timestamp in the file name, else the file's modification time (local time)."""
    m = _STAMP.search(name)
    if m:
        y, mo, d, h = (int(m.group(i)) for i in range(1, 5))
        try:
            when = _dt.datetime(y, mo, d, h)
        except ValueError:
            when = None
    else:
        when = None
    if when is None:
        when = _dt.datetime.fromtimestamp(mtime if mtime is not None else 0)
    day = when.date()
    if when.hour < 12:
        day -= _dt.timedelta(days=1)
    return day.isoformat()


def dest_rel(layout: str, target: str, scope: str, night: str, rig: str, filt: str = "") -> str:
    """The folder (relative to the download folder) from a layout like "{target}_{scope}/{night}".

    {project} is the mosaic for a panel, else the target. {filter} is empty for colour cameras; a folder level left empty by it is dropped,
    as is one that repeats the level above."""
    out = (layout.replace("{project}", project_for(target))
                 .replace("{target}", target)
                 .replace("{filter}", safe_name(filt) if filt else "")
                 .replace("{scope}", safe_name(scope))
                 .replace("{rig}", safe_name(rig))
                 .replace("{night}", night)
                 .replace("{year}", night[:4])
                 .replace("{month}", night[5:7]))
    parts = []
    for p in out.replace("\\", "/").split("/"):
        # skip empty and escaping levels, and a level that repeats the one above
        # ("M 33/M 33" when a single target is its own project)
        if p not in ("", ".", "..") and not (parts and parts[-1] == p):
            parts.append(p)
    return "/".join(parts)

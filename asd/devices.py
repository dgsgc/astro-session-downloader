"""The kinds of imaging computer the downloader can read from, and how each one lays out its frames.

Every device but the Star Tracker Controller shares its storage over SMB (Windows file sharing); what differs is where the frames
are, how they're named, and so which target, filter and night each one belongs to. Each device
type answers three questions about a file (its path below the share, with / separators):

  kind(rel)    "light", "flat", "darkflat", or None for anything not to copy
  target(rel)  the target's name, for the folder layout's {target}
  filter(rel)  the filter ("" for a colour camera), for {filter}

The ASIAIR rules have run against real ASIAIRs since November 2026. The others are marked
"testing" until someone has run them against the real thing: their layouts come from each
maker's documentation and users' reports, and the settings page says so.
"""

import re
from typing import Dict, List, Optional

from . import frames
from .frames import CALIBRATION_DIRS, DARKFLAT_DIRS, FLAT_DIRS, FRAME_EXTS, safe_name


def _parts(rel: str):
    """(folders, file name), or None for a hidden file or a file that isn't a FITS frame."""
    parts = rel.split("/")
    if any(p.startswith(".") for p in parts) or not parts[-1].lower().endswith(FRAME_EXTS):
        return None
    return parts[:-1], parts[-1]


def _last_index(items: List[str], wanted) -> int:
    for i in range(len(items) - 1, -1, -1):
        if items[i] in wanted:
            return i
    return -1


LIGHT_DIRS = {"light", "lights"}
# Folder names that say where a device keeps things, never what the target was.
NOT_A_TARGET = {"light", "lights", "flat", "flats", "dcim", "touptek", "image", "images", "sequence",
                "capture plan", "plan", "plans", "autorun", "pictures", "myworks", "my works", "fits",
                "emmc images", "data"}
# Stacked results and previews that some devices save next to the frames.
_NOT_A_FRAME = re.compile(r"^(ls_|stacked|stack_|master|integration)|masterlight|_stacked", re.IGNORECASE)
_CALIB_NAME = re.compile(r"^(dark|bias|offset|flat|darkflat|flatdark)[_ -]", re.IGNORECASE)

KNOWN_FILTERS = {"l": "L", "lum": "L", "r": "R", "g": "G", "b": "B", "red": "R", "green": "G", "blue": "B",
                 "ha": "Ha", "h": "Ha", "halpha": "Ha", "oiii": "OIII", "o3": "OIII", "o": "OIII",
                 "sii": "SII", "s2": "SII", "s": "SII", "uvir": "UVIR", "uv/ir": "UVIR",
                 "lp": "LP", "ircut": "IRCUT", "duo": "Duo", "lextreme": "L-eXtreme", "l-extreme": "L-eXtreme",
                 "lenhance": "L-eNhance", "l-enhance": "L-eNhance", "lpro": "L-Pro", "l-pro": "L-Pro"}


def _filter_word(text: str) -> str:
    """A known filter name among the _ or space separated words of a name, after the first."""
    words = re.split(r"[_ ]+", re.sub(r"\.fits?$", "", text, flags=re.IGNORECASE))
    for w in words[1:]:
        f = KNOWN_FILTERS.get(w.lower())
        if f:
            return f
    return ""


class Device:
    key = ""
    label = ""
    share = ""                 # the usual share name ("" = use Find shares)
    shares: List[str] = []     # share names to try when the system can't list them
    guest = True               # shares as guest (no username)
    plan_signal = False        # tells us when its plan ends (the ASIAIR's port 4400)
    http = False               # talks to the device's own web address, not a network share
    tested = False             # run against the real device
    hint = ""                  # shown under the device type on the settings page

    def kind(self, rel: str) -> Optional[str]:
        raise NotImplementedError

    def target(self, rel: str) -> str:
        raise NotImplementedError

    def filter(self, rel: str) -> str:
        return frames.filter_for(rel.rsplit("/", 1)[-1]) or _filter_word(rel.rsplit("/", 1)[-1])

    def info(self) -> dict:
        return {"key": self.key, "label": self.label, "share": self.share, "guest": self.guest,
                "plan_signal": self.plan_signal, "http": self.http, "tested": self.tested, "hint": self.hint}


class Asiair(Device):
    key, label, share = "asiair", "ASIAIR", "EMMC Images"
    plan_signal = tested = True
    hint = ("Frames from Autorun and Plan, in their Light folders. Must be on your home Wi-Fi "
            "(station mode).")

    def kind(self, rel):
        return frames.frame_kind(rel)

    def target(self, rel):
        return frames.target_for(rel)

    def filter(self, rel):
        return frames.filter_for(rel.rsplit("/", 1)[-1])


class Seestar(Asiair):
    """ZWO Seestar S50 / S30. With "Save each frame" on, frames go in MyWorks/<target>_sub/ as
    Light_<target>_10.0s_IRCUT_20261206-221500.fit; the <target> folder beside it holds the
    Seestar's own stacked image, which isn't copied."""
    key, label, share = "seestar", "Seestar", "EMMC Images"
    plan_signal = tested = False
    hint = ('Turn on “Save each frame” in the Seestar app and put the Seestar on your home Wi-Fi '
            "(station mode). Its stacked images aren't copied, only the frames.")
    _FILTER = re.compile(r"_[0-9]+(?:\.[0-9]+)?m?s_([A-Za-z][A-Za-z0-9-]*)_20[0-9]{6}")

    def kind(self, rel):
        p = _parts(rel)
        if not p:
            return None
        dirs, name = p
        if not dirs or not dirs[-1].lower().endswith("_sub") or _NOT_A_FRAME.search(name):
            return None
        if _CALIB_NAME.match(name):
            return None
        return "light"

    def target(self, rel):
        dirs, name = rel.split("/")[:-1], rel.split("/")[-1]
        m = frames._TARGET_FROM_NAME.match(name)
        if m:
            return safe_name(m.group(1))
        if dirs and dirs[-1].lower().endswith("_sub"):
            return safe_name(dirs[-1][:-4])
        return "Unknown"

    def filter(self, rel):
        m = self._FILTER.search(rel.rsplit("/", 1)[-1])
        return safe_name(m.group(1)) if m else ""


class Ekos(Device):
    """StellarMate, Astroberry and anything else running KStars/Ekos. Ekos's usual layout is
    <target>/Light/<filter>/<target>_Light_<filter>_300_secs_2026-12-06T22-15-05_001.fits
    (the filter folder only with a filter wheel), with flats in <target>/Flat/<filter>/."""
    key, label, share = "ekos", "StellarMate / Astroberry (Ekos)", ""
    shares = ["stellarmate", "Pictures", "astroberry", "home", "pi", "share"]
    guest = False
    hint = ("Reads Ekos's usual folders: target, then Light, then filter. Use Find shares, and the "
            "username and password of the device's file sharing.")
    _TYPE = re.compile(r"_(light|flat|dark|bias|darkflat|dark flat)_", re.IGNORECASE)

    def _type_index(self, dirs: List[str]):
        lower = [d.lower() for d in dirs]
        for wanted, kind in ((DARKFLAT_DIRS, "darkflat"), (FLAT_DIRS, "flat"), (LIGHT_DIRS, "light")):
            i = _last_index(lower, wanted)
            if i >= 0:
                return i, kind
        if CALIBRATION_DIRS.intersection(lower):
            return -1, None
        return -1, ""

    def kind(self, rel):
        p = _parts(rel)
        if not p:
            return None
        dirs, name = p
        if _NOT_A_FRAME.search(name):
            return None
        i, kind = self._type_index(dirs)
        if kind is None:
            return None
        if kind:
            return kind
        m = self._TYPE.search(name)
        if m:
            t = m.group(1).lower().replace(" ", "")
            return {"light": "light", "flat": "flat", "darkflat": "darkflat"}.get(t)
        return None

    def target(self, rel):
        dirs, name = rel.split("/")[:-1], rel.split("/")[-1]
        i, kind = self._type_index(dirs)
        if i >= 1 and dirs[i - 1].lower() not in NOT_A_TARGET:
            return safe_name(dirs[i - 1])
        m = re.match(r"^(.+?)_(light|flat)_", name, re.IGNORECASE)
        if m:
            return safe_name(m.group(1))
        return "Unknown"

    def filter(self, rel):
        dirs, name = rel.split("/")[:-1], rel.split("/")[-1]
        i, kind = self._type_index(dirs)
        if 0 <= i < len(dirs) - 1:
            return safe_name(KNOWN_FILTERS.get(dirs[i + 1].lower(), dirs[i + 1]))
        m = re.search(r"_(?:light|flat)_([^_]+)_", name, re.IGNORECASE)
        if m and not re.fullmatch(r"[0-9.]+", m.group(1)):
            return safe_name(KNOWN_FILTERS.get(m.group(1).lower(), m.group(1)))
        return ""


class StarTracker(Device):
    """Star Tracker Controller (astroimagingtools.com): a DSLR on a star tracker. Its photos stay on the
    camera's card. sources.StcSource makes their paths: kind/target/folder on the card/IMG_1234.CR2."""
    key, label, share = "stc", "Star Tracker Controller (DSLR)", ""
    http = True
    hint = ("Copies the photos from its imaging runs off the camera's card, and leaves them on the card. Leave the "
            "controller and the camera switched on, on your home Wi-Fi, until the copy is done: about 15 to 20 "
            "seconds a photo.")

    def kind(self, rel):
        k = rel.split("/", 1)[0]
        return k if k in ("light", "flat", "darkflat") else None

    def target(self, rel):
        return rel.split("/")[1]

    def filter(self, rel):
        return ""


class Generic(Device):
    """Any FITS frame that isn't a calibration frame or a stacked result. The target is the folder
    above a Light folder, or the folder the frame is in, or the name in the file name."""
    key, label, share = "other", "Other (any shared folder)", ""
    guest = False
    hint = ("Copies every .fit and .fits frame in the share (or in the folder you choose below), "
            "except darks, bias frames and stacked results. The target is the folder a frame is in.")

    def kind(self, rel):
        p = _parts(rel)
        if not p:
            return None
        dirs, name = p
        lower = [d.lower() for d in dirs]
        if _NOT_A_FRAME.search(name) or any("stack" in d for d in lower):
            return None
        if DARKFLAT_DIRS.intersection(lower) or name.lower().startswith(("darkflat_", "flatdark_")):
            return "darkflat"
        if FLAT_DIRS.intersection(lower) or name.lower().startswith("flat_"):
            return "flat"
        if CALIBRATION_DIRS.intersection(lower) or _CALIB_NAME.match(name):
            return None
        return "light"

    def target(self, rel):
        dirs, name = rel.split("/")[:-1], rel.split("/")[-1]
        lower = [d.lower() for d in dirs]
        i = _last_index(lower, LIGHT_DIRS)
        if i >= 1 and lower[i - 1] not in NOT_A_TARGET:
            return safe_name(dirs[i - 1])
        if i >= 0 and i + 1 < len(dirs):                        # ASIAIR style: Light/<target>/
            return safe_name(dirs[i + 1])
        for d in reversed(dirs):
            if d.lower() not in NOT_A_TARGET and not re.fullmatch(r"[0-9_.-]+", d):
                return safe_name(d)
        m = frames._TARGET_FROM_NAME.match(name)
        return safe_name(m.group(1)) if m else "Unknown"


DEVICES: Dict[str, Device] = {d.key: d for d in (Asiair(), Seestar(), Ekos(), StarTracker(), Generic())}


def get(key: str) -> Device:
    return DEVICES.get(key or "asiair", DEVICES["asiair"])


def keys() -> List[str]:
    return list(DEVICES)

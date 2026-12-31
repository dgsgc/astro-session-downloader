"""Grading light frames on the copies: star count, HFR, star shape and sky background. Frames well
outside the rest of the night's frames of the same target, filter and exposure are flagged, with a
likely reason.

Only reads: nothing on the device or the drive is changed or deleted. The grades go in a
grades.csv in each session folder (rewritten each time that folder gets new frames).

Measuring works on the copy just made, never the device. Colour frames (BAYERPAT in the header) are
summed 2x2 into one grey pixel; mono frames are binned 2x2 too, so both are measured the same way
and quickly (about half a second for a 26 MP frame on a Mac). HFR is given in the frame's own
pixels, as N.I.N.A. and the ASIAIR do.
"""

import csv
import logging
import os
import re
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional

import numpy as np

log = logging.getLogger(__name__)

GRADES_FILE = "grades.csv"
MIN_GROUP = 5                 # fewer frames than this of one target/filter/exposure: measure, don't flag
JUMPED = "trailed (jump)"
SNR = 5.0                     # a star peaks this many noise levels above the sky
BOX = 7                       # half-size of the box round each star, in binned pixels
# A jump: the mount or a cable knocked part way through a frame prints every star twice, and each copy can
# still be round. Too faint to see beside one star, the copy shows when many stars are laid on top of each
# other. Tried on 794 real frames: 0.026 of a star's light at most, and no false alarms.
JUMP_REACH = 40               # looks this far round each star, in binned pixels (80 of the frame's own)
JUMP_LIGHT = 0.035            # the copy's light, as a part of the star's
JUMP_SNR = 9.0
JUMP_STARS = 300
MAX_STARS = 400               # HFR and shape from the brightest unsaturated stars, at most this many
# Trailing: how far the stars are stretched the same way across the whole frame (1 = not at all). Tilt,
# coma and noise stretch stars too, but not all in one direction, so good frames stay under about 1.08.
TRAILED = 1.15                # flag the frame, whatever the rest of its night looks like
SLIGHT = 1.10                 # say so about the whole set when its usual figure is this high
TRAIL_STARS = 50              # fewer measured stars than this can't tell


HOT = 0.75                    # a "star" with this much of its light in one pixel is a hot pixel
HOT_BAYER = 0.88              # colour cameras: a red star can put most of its light in the red pixel


GRADED_EXTS = (".fit", ".fits", ".cr2")
TRAILED_PHOTO = 1.20          # a DSLR's photos are measured on a JPEG, which stretches faint stars a little by itself


class NotAFrame(ValueError):
    pass


def read_fits(path: str):
    """(header dict, 2-D float32 array) for a plain 2-D FITS image (8, 16, 32-bit or float)."""
    head: Dict[str, str] = {}
    with open(path, "rb") as f:
        while True:
            block = f.read(2880)
            if len(block) < 2880:
                raise NotAFrame("header ends early")
            done = False
            for i in range(0, 2880, 80):
                card = block[i:i + 80].decode("ascii", "replace")
                key = card[:8].strip()
                if key == "END":
                    done = True
                    break
                if card[8:10] == "= ":
                    val = card[10:]
                    if val.lstrip().startswith("'"):
                        m = re.match(r"\s*'((?:[^']|'')*)'", val)
                        val = m.group(1).replace("''", "'").rstrip() if m else ""
                    else:
                        val = val.split("/", 1)[0].strip()
                    head[key] = val
            if done:
                break
        try:
            bitpix, naxis = int(head["BITPIX"]), int(head["NAXIS"])
            w, h = int(head["NAXIS1"]), int(head["NAXIS2"])
        except (KeyError, ValueError):
            raise NotAFrame("not a FITS image")
        if naxis != 2:
            raise NotAFrame(f"{naxis} axes")
        dtype = {8: ">u1", 16: ">i2", 32: ">i4", -32: ">f4", -64: ">f8"}.get(bitpix)
        if dtype is None:
            raise NotAFrame(f"BITPIX {bitpix}")
        data = np.fromfile(f, dtype=dtype, count=w * h)
    if data.size != w * h:
        raise NotAFrame("data ends early")
    img = data.reshape(h, w).astype(np.float32)
    bzero, bscale = float(head.get("BZERO", 0) or 0), float(head.get("BSCALE", 1) or 1)
    if bscale != 1:
        img *= bscale
    if bzero:
        img += bzero
    return head, img


def read_cr2(path: str):
    """(header like a FITS one, grey image, red image) for a Canon CR2, from the full-size JPEG that every
    CR2 holds: decoding the raw data itself is far too slow in Python. Values are 0 to 255."""
    import datetime as dt
    import io
    import struct
    from PIL import Image
    with open(path, "rb") as f:
        d = f.read()
    try:
        e = {b"II": "<", b"MM": ">"}[d[:2]]

        def tags(at):
            n = struct.unpack_from(e + "H", d, at)[0]
            return {t: v for t, _, _, v in (struct.unpack_from(e + "HHII", d, at + 2 + 12 * i) for i in range(n))}
        main = tags(struct.unpack_from(e + "I", d, 4)[0])
        exif = tags(main[0x8769])
        secs, of = struct.unpack_from(e + "II", d, exif[0x829A])
        taken = d[exif[0x9003]:exif[0x9003] + 19].decode("ascii")
        with Image.open(io.BytesIO(d[main[0x111]:main[0x111] + main[0x117]]), formats=["JPEG"]) as im:
            rgb = np.asarray(im.convert("RGB"))
    except (KeyError, struct.error, OSError, UnicodeDecodeError) as err:
        raise NotAFrame(f"not a CR2 this can read ({err})")
    head = {"BITPIX": "8", "EXPTIME": f"{secs / (of or 1):.1f}"}
    try:                                                 # the camera's clock is local time; DATE-OBS is UTC
        t = dt.datetime.strptime(taken, "%Y:%m:%d %H:%M:%S").astimezone(dt.timezone.utc)
        head["DATE-OBS"] = t.strftime("%Y-%m-%dT%H:%M:%S")
    except (ValueError, OSError, OverflowError):
        pass
    return head, rgb.sum(axis=2, dtype=np.float32) / 3, rgb[:, :, 0].astype(np.float32)


def read_image(path: str):
    """(header, image, the image to look for jumps in). Red shows a jump best through a narrowband
    filter on a colour camera, and as well as any without one."""
    if path.lower().endswith(".cr2"):
        return read_cr2(path)
    head, img = read_fits(path)
    return head, img, img


def _bin2(img):
    h, w = img.shape[0] // 2 * 2, img.shape[1] // 2 * 2
    i = img[:h, :w]
    return i[0::2, 0::2] + i[0::2, 1::2] + i[1::2, 0::2] + i[1::2, 1::2]


def _background(img, tile=64):
    """Sky level per tile (median), spread back to every pixel, and the sky's noise."""
    h, w = img.shape
    th, tw = max(1, h // tile), max(1, w // tile)
    cut = img[:th * tile, :tw * tile] if h >= tile and w >= tile else img
    if cut is img:
        med = float(np.median(img))
        return np.full_like(img, med), _noise(img - med)
    tiles = cut.reshape(th, tile, tw, tile).swapaxes(1, 2).reshape(th, tw, -1)
    bg = np.median(tiles, axis=2)
    ys = np.minimum(np.arange(h) // tile, th - 1)
    xs = np.minimum(np.arange(w) // tile, tw - 1)
    full = bg[ys][:, xs]
    return full, _noise((img - full)[::3, ::3])


def _noise(sample):
    """The sky's noise: standard deviation with stars clipped. (Not the MAD alone: 12-bit cameras
    store steps of 16, which makes the MAD jump between a few values.)"""
    a = sample.ravel()
    sd = float(1.4826 * np.median(np.abs(a - np.median(a)))) or float(a.std()) or 1.0
    for _ in range(3):
        a = a[np.abs(a) < 3 * sd]
        if len(a) < 100:
            break
        sd = float(a.std()) or sd
    return sd or 1.0


@dataclass
class Measure:
    stars: int = 0
    hfr: Optional[float] = None          # median, in the frame's own pixels
    shape: Optional[float] = None        # median elongation: 1 round, higher is longer
    jump: float = 0.0                    # the stars are printed twice, this many of the frame's pixels apart; 0 no
    trail: float = 0.0                   # stretch the stars share in one direction: 1 none; 0 can't tell
    background: float = 0.0              # median sky, ADU
    noise: float = 0.0


def measure(img, bayer: bool = False, saturation: float = 65535.0) -> Measure:
    b = _bin2(img)
    sat = saturation * 4 * 0.9
    bg, noise = _background(b)
    r = b - bg
    thresh = SNR * noise
    # Local maxima above the threshold, away from the edges.
    core = r[1:-1, 1:-1]
    peak = core > thresh
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy or dx:
                nb = r[1 + dy:r.shape[0] - 1 + dy, 1 + dx:r.shape[1] - 1 + dx]
                peak &= core >= nb if (dy, dx) > (0, 0) else core > nb
    ys, xs = np.nonzero(peak)
    ys, xs = ys + 1, xs + 1
    keep = (ys >= BOX) & (xs >= BOX) & (ys < r.shape[0] - BOX) & (xs < r.shape[1] - BOX)
    ys, xs = ys[keep], xs[keep]
    # Hot pixels: a real star spreads over all four pixels of a bin, a hot pixel fills just one. Without
    # this, cloud that hides the stars leaves thousands of tiny sharp "stars" and the frame looks fine.
    top = np.maximum.reduce([img[2 * ys + i, 2 * xs + j] for i in (0, 1) for j in (0, 1)])
    real = top - bg[ys, xs] / 4 < (HOT_BAYER if bayer else HOT) * r[ys, xs]
    r[ys[~real], xs[~real]] = 0                      # nor do they widen a star they sit beside
    ys, xs = ys[real], xs[real]
    m = Measure(stars=int(len(ys)), background=float(np.median(bg)) / 4, noise=noise / 2)
    if not len(ys):
        return m
    order = np.argsort(-r[ys, xs])
    unsat = b[ys[order], xs[order]] < sat
    pick = order[unsat][:MAX_STARS]
    if not len(pick):
        return m
    yy, xx = np.mgrid[-BOX:BOX + 1, -BOX:BOX + 1].astype(np.float32)
    # Peaks map, to skip stars with a neighbour bright enough to spoil their box.
    peaks = np.zeros(r.shape, dtype=np.float32)
    peaks[ys, xs] = r[ys, xs]
    hfrs, shapes, ways = [], [], []
    for k in pick:
        y, x = ys[k], xs[k]
        near = peaks[y - BOX:y + BOX + 1, x - BOX:x + BOX + 1]
        if (near > 0.1 * r[y, x]).sum() > 1:
            continue
        cut = r[y - BOX:y + BOX + 1, x - BOX:x + BOX + 1]
        f = np.where(cut > 2 * noise, cut, 0)        # sky noise would add width that isn't there
        tot = f.sum()
        if tot <= 0:
            continue
        cy, cx = (f * yy).sum() / tot, (f * xx).sum() / tot
        dy, dx = yy - cy, xx - cx
        hfrs.append(float((f * np.hypot(dy, dx)).sum() / tot))
        a, c, bxy = (f * dx * dx).sum() / tot, (f * dy * dy).sum() / tot, (f * dx * dy).sum() / tot
        d = np.sqrt(((a - c) / 2) ** 2 + bxy ** 2)
        l1, l2 = (a + c) / 2 + d, (a + c) / 2 - d
        if l2 > 0:
            shapes.append(float(np.sqrt(l1 / l2)))
            ways.append(((a - c) / (a + c), 2 * bxy / (a + c)))
    if hfrs:
        m.hfr = round(2 * float(np.median(hfrs)), 2)     # back to the frame's own pixels
    if shapes:
        m.shape = round(float(np.median(shapes)), 2)
    if len(ways) >= TRAIL_STARS:
        e = float(np.hypot(*np.median(np.asarray(ways), axis=0)))    # stretches in different directions cancel out
        m.trail = round(float(np.sqrt((1 + e) / (1 - e))), 2)
    return m


def _box_mean(a, n):
    p = n // 2
    c = np.pad(a.astype(np.float64), ((p + 1, p), (p + 1, p)), mode="symmetric")
    c[0], c[:, 0] = 0, 0
    c = c.cumsum(0).cumsum(1)
    return ((c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n]) / (n * n)).astype(np.float32)


def _highest(a, n):
    """The highest value within n // 2 pixels of each pixel, each way."""
    p = n // 2
    for ax in (0, 1):
        b = np.pad(a, [(p, p) if i == ax else (0, 0) for i in (0, 1)], mode="edge")
        a = np.maximum.reduce([b[k:k + a.shape[0]] if ax == 0 else b[:, k:k + a.shape[1]] for k in range(n)])
    return a


def jump(img, hfr: Optional[float]) -> float:
    """How far the stars jumped part way through the frame, in its own pixels; 0 when they didn't. The
    method is the Star Adventurer controller's tail_px, made to allow for the size of the stars."""
    R = JUMP_REACH
    if min(img.shape) < 6 * R:
        return 0.0
    a = _bin2(img.astype(np.float32)) / 4
    a -= _box_mean(a, 41)
    noise = 1.4826 * max(0.25, float(np.median(np.abs(a[::4, ::4]))))
    y, x = np.nonzero((a > 8 * noise) & (a == _highest(a, 7)))
    keep = (y > R) & (x > R) & (y < a.shape[0] - R - 1) & (x < a.shape[1] - R - 1)
    y, x = y[keep], x[keep]
    top = a[y, x]
    beside = sum(a[y + i, x + j] for i in (-1, 0, 1) for j in (-1, 0, 1)) - top
    keep = beside > 0.8 * top                             # a hot pixel has nothing round it
    y, x, top = y[keep], x[keep], top[keep]
    if len(y) < TRAIL_STARS:
        return 0.0
    pick = np.argsort(-top)[:JUMP_STARS]
    each = np.sort(np.stack([np.clip(a[y[i] - R:y[i] + R + 1, x[i] - R:x[i] + R + 1] / top[i], -1, 1) for i in pick]), axis=0)
    drop = int(0.3 * len(pick))                            # a few stars' neighbours, or a satellite, mustn't count
    mean = _box_mean(each[drop:len(pick) - drop].mean(0), 3)
    yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
    away = np.hypot(yy, xx)
    ring = (away >= max(5.0, 1 + 1.25 * (hfr or 0))) & (away <= R)      # clear of the star itself
    sky = float(np.median(mean[ring]))
    spread = 1.4826 * float(np.median(np.abs(mean[ring] - sky)))
    k = int(np.argmax(np.where(ring, mean, -np.inf)))
    light = float(mean.flat[k]) - sky
    if light < JUMP_LIGHT or light < JUMP_SNR * max(spread, 1e-6):
        return 0.0
    return round(2 * float(away.flat[k]), 1)


def measure_file(path: str) -> Measure:
    head, img, red = read_image(path)
    bits = int(head.get("BITPIX", 16))
    sat = float(2 ** bits - 1) if bits > 0 else float(np.max(img))
    m = measure(img, bayer=bool(head.get("BAYERPAT")), saturation=sat)
    m.jump = jump(red, m.hfr)
    m.background, m.noise = round(m.background, 1), round(m.noise, 1)
    return m


# --- grading a session folder -------------------------------------------------------------------

FIELDS = ["file", "date_obs", "filter", "exposure_s", "stars", "hfr", "shape", "trail", "jump", "background",
          "flag", "reason"]


@dataclass
class Row:
    file: str
    date_obs: str = ""
    filter: str = ""
    exposure_s: str = ""
    stars: Optional[int] = None
    hfr: Optional[float] = None
    shape: Optional[float] = None
    trail: Optional[float] = None        # None: graded by a version before this was measured
    jump: Optional[float] = None         # likewise
    background: Optional[float] = None
    flag: str = ""
    reason: str = ""


def _num(s, cast=float):
    try:
        return cast(s) if s not in ("", None) else None
    except ValueError:
        return None


def night_of(date_obs: str) -> str:
    """The evening a frame belongs to (local time, the day changes at noon), from its DATE-OBS."""
    import datetime as dt
    try:
        t = dt.datetime.fromisoformat(date_obs.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return ""
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return (t.astimezone() - dt.timedelta(hours=12)).date().isoformat()


def load_grades(folder: str, store: Optional[str] = None) -> Dict[str, Row]:
    """The saved grades: grades.csv in the folder, or store (a file in the app's own folder)."""
    path = store or os.path.join(folder, GRADES_FILE)
    out = {}
    try:
        with open(path, newline="") as f:
            for d in csv.DictReader(f):
                if not d.get("file"):
                    continue
                r = Row(d["file"], d.get("date_obs", ""), d.get("filter", ""), d.get("exposure_s", ""))
                for k in ("hfr", "shape", "trail", "jump", "background"):
                    setattr(r, k, _num(d.get(k)))
                r.stars = _num(d.get("stars"), int)
                r.flag, r.reason = d.get("flag", ""), d.get("reason", "")
                out[r.file] = r
    except FileNotFoundError:
        pass
    except Exception as e:
        log.warning("couldn't read %s: %s", path, e)
    return out


def _robust(vals):
    a = np.asarray([v for v in vals if v is not None], dtype=float)
    if not len(a):
        return None, None
    med = float(np.median(a))
    return med, float(1.4826 * np.median(np.abs(a - med)))


def _trailed(r: Row) -> bool:
    return (r.trail or 0) >= (TRAILED_PHOTO if r.file.lower().endswith(".cr2") else TRAILED)


def flag_group(rows: List[Row]):
    """Mark the frames to check in one group (same filter and exposure, one session folder): trailed
    ones on their own figure, the rest by comparing them with the group."""
    for r in rows:
        r.flag, r.reason = "", ""
    if len(rows) < MIN_GROUP:
        for r in rows:
            if r.jump or _trailed(r):
                r.flag, r.reason = "check", JUMPED if r.jump else "trailed"
        return
    counts = [r.stars for r in rows if r.stars is not None]
    s_ref = float(np.percentile(counts, 80)) if counts else None     # the clearer frames
    h_med, h_sd = _robust(r.hfr for r in rows)
    e_med, e_sd = _robust(r.shape for r in rows)
    b_med, b_sd = _robust(r.background for r in rows)
    for r in rows:
        why = []
        # Cloud comes and goes; the slow fall in stars as a target sinks stays well above this.
        few = s_ref and r.stars is not None and r.stars < 0.6 * s_ref
        bright = b_med and r.background is not None and r.background > b_med + max(5 * (b_sd or 0), 0.25 * b_med)
        if few:
            why.append("cloud" if bright or (r.background or 0) >= b_med else "few stars")
        elif bright:
            why.append("bright sky")
        if not few:
            trailed = _trailed(r) or (
                e_med and r.shape is not None and r.shape > max(e_med + 4 * (e_sd or 0), e_med + 0.15))
            soft = h_med and r.hfr is not None and r.hfr > max(h_med + 4 * (h_sd or 0), 1.25 * h_med)
            if r.jump:
                why.append(JUMPED)
            elif trailed:
                why.append("trailed")
            elif soft:
                why.append("soft stars")
        if r.stars is None:
            why = ["couldn't measure"]
        if why:
            r.flag, r.reason = "check", ", ".join(why)


def slightly_trailed(rows: List[Row]) -> bool:
    """Is the whole group a little trailed? (Its frames look alike, so comparing them wouldn't show it.)"""
    vals = [r.trail for r in rows if r.trail]
    return len(vals) >= MIN_GROUP and float(np.median(vals)) >= SLIGHT


def write_grades(folder: str, rows: List[Row], store: Optional[str] = None):
    path = store or os.path.join(folder, GRADES_FILE)
    tmp = os.path.join(os.path.dirname(path), f".{os.path.basename(path)}.tmp")
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r.date_obs, r.file)):
            w.writerow({k: ("" if v is None else v) for k, v in asdict(r).items()})
    os.replace(tmp, path)
    if not store:
        from .copier import _tidy_appledouble             # macOS leaves ._ files on exFAT drives
        _tidy_appledouble(tmp)
        _tidy_appledouble(path)


def _groups(rows: List[Row]) -> Dict[tuple, List[Row]]:
    """Frames compared with each other: same night, filter and exposure."""
    out: Dict[tuple, List[Row]] = {}
    for r in rows:
        out.setdefault((night_of(r.date_obs), r.filter, r.exposure_s), []).append(r)
    return out


@dataclass
class FolderGrades:
    folder: str
    measured: int = 0
    frames: int = 0
    flagged: List[Row] = field(default_factory=list)
    slight: List[str] = field(default_factory=list)       # filters whose whole set is slightly trailed


def _lights(folder: str, names) -> List[str]:
    """The light frames among a folder's files. A DSLR's file names don't say what a photo is, but
    folders called Darks, Flats or Bias do."""
    calib = os.path.basename(os.path.normpath(folder)).lower().startswith(("dark", "flat", "bias", "offset"))
    return [n for n in names if _is_light(n) and not (calib and n.lower().endswith(".cr2"))]


def _is_light(name: str) -> bool:
    n = name.lower()
    return n.endswith(GRADED_EXTS) and not n.startswith((".", "flat", "dark", "bias"))


def grade_folder(folder: str, stop=lambda: False, store: Optional[str] = None,
                 measured=lambda: None) -> FolderGrades:
    """Measure the light frames in one folder that haven't been measured yet, flag outliers
    and save the grades: to grades.csv in the folder, or to store. measured() is called after each frame measured."""
    old = load_grades(folder, store)
    out = FolderGrades(folder)
    rows: List[Row] = []
    for name in sorted(_lights(folder, os.listdir(folder))):
        r = old.get(name)
        if r is None or r.stars is None or r.trail is None or r.jump is None:
            if stop():
                if r is not None:
                    rows.append(r)                        # keep the grades it had
                continue
            before, r = r, Row(name)
            try:
                head, img, red = read_image(os.path.join(folder, name))
                bits = int(head.get("BITPIX", 16))
                m = measure(img, bayer=bool(head.get("BAYERPAT")),
                            saturation=float(2 ** bits - 1) if bits > 0 else float(np.max(img)))
                r.date_obs, r.filter = head.get("DATE-OBS", ""), head.get("FILTER", "")
                r.exposure_s = head.get("EXPTIME", head.get("EXPOSURE", ""))
                r.stars, r.hfr, r.shape, r.trail = m.stars, m.hfr, m.shape, m.trail
                r.jump = jump(red, m.hfr)
                r.background = round(m.background, 1)
                out.measured += 1
                measured()
            except Exception as e:
                log.warning("couldn't measure %s: %s", name, e)
                r = before or r                           # keep the grades it had
        rows.append(r)
    for g in _groups(rows).values():
        flag_group(g)
        if slightly_trailed(g) and g[0].filter not in out.slight:
            out.slight.append(g[0].filter)
    out.frames = len(rows)
    out.flagged = [r for r in rows if r.flag]
    if any(r.stars is not None for r in rows):            # nothing measurable: no file
        write_grades(folder, rows, store)
    return out


# --- for the Frames page ------------------------------------------------------------------------

GRADED_LIST = "graded.json"          # in the app's state folder: session folders graded, newest first
KEEP_LISTED = 300


def note_graded(state_dir: str, rels: List[str], when: float):
    import json
    path = os.path.join(state_dir, GRADED_LIST)
    try:
        with open(path) as f:
            old = [d for d in json.load(f) if isinstance(d, dict) and isinstance(d.get("folder"), str)]
    except (OSError, ValueError):
        old = []
    new = [{"folder": r, "when": when} for r in rels]
    keep = new + [d for d in old if d["folder"] not in rels]
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(keep[:KEEP_LISTED], f)
    os.replace(tmp, path)


MANUAL_LIST = "graded-folders.json"  # folders you graded by hand: {"id", "path", "top", "when"}
MANUAL_DIR = "graded-folders"         # their grades, one file each (nothing is written in your folders)


def _read_json(path: str) -> list:
    import json
    try:
        with open(path) as f:
            d = json.load(f)
        return [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def _write_json(path: str, obj):
    import json
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def _counts(folder, store=None):
    rows = load_grades(folder, store)
    nights = sorted({night_of(r.date_obs) for r in rows.values()} - {""})
    slight = any(slightly_trailed(g) for g in _groups(list(rows.values())).values())
    return len(rows), sum(1 for r in rows.values() if r.flag), nights, slight


def sessions(state_dir: str, root: str) -> List[dict]:
    """Everything graded, newest first: the download's session folders (key "d:<folder below the
    download folder>") and folders graded by hand (key "m:<id>")."""
    out = []
    for d in _read_json(os.path.join(state_dir, GRADED_LIST)):
        rel = d.get("folder")
        folder = inside(root, rel) if isinstance(rel, str) else None
        if not folder:
            continue
        n, check, nights, slight = _counts(folder)
        if n:
            out.append({"key": "d:" + rel, "title": rel, "when": d.get("when"), "frames": n, "check": check,
                        "nights": nights, "trailed": slight, "kind": "download"})
    for d in _read_json(os.path.join(state_dir, MANUAL_LIST)):
        if not isinstance(d.get("id"), str) or not isinstance(d.get("path"), str):
            continue
        store = os.path.join(state_dir, MANUAL_DIR, d["id"] + ".csv")
        n, check, nights, slight = _counts(d["path"], store)
        if n:
            top = d.get("top") or d["path"]
            title = os.path.relpath(d["path"], os.path.dirname(top.rstrip(os.sep)) or top).replace(os.sep, "/")
            out.append({"key": "m:" + d["id"], "title": title, "when": d.get("when"), "frames": n,
                        "check": check, "nights": nights, "trailed": slight, "kind": "manual", "path": d["path"]})
    out.sort(key=lambda x: -(x.get("when") or 0))
    return out


def resolve(state_dir: str, root: str, key: str):
    """(folder, store) for a session key, or None."""
    if not isinstance(key, str):
        return None
    if key.startswith("d:"):
        folder = inside(root, key[2:])
        return (folder, None) if folder else None
    if key.startswith("m:"):
        for d in _read_json(os.path.join(state_dir, MANUAL_LIST)):
            if d.get("id") == key[2:] and isinstance(d.get("path"), str) and os.path.isdir(d["path"]):
                return d["path"], os.path.join(state_dir, MANUAL_DIR, d["id"] + ".csv")
    return None


def _has_lights(names) -> bool:
    return any(_is_light(n) for n in names)


def grade_tree(top: str, state_dir: str, progress=lambda done, total, where: None, stop=lambda: False) -> dict:
    """Grade every folder with light frames in top (and below), keeping the grades in the app's
    own folder. Frames are compared with others from the same night, filter and exposure."""
    import hashlib
    import time as _time
    top = os.path.realpath(top)
    if not os.path.isdir(top):
        raise ValueError(f"Not a folder: {top}")
    folders = []
    for dp, dn, fn in os.walk(top):
        dn[:] = sorted(d for d in dn if not d.startswith("."))
        lights = _lights(dp, fn)
        if lights:
            folders.append((dp, len(lights)))
    if not folders:
        raise ValueError("No light frames (.fit, .fits or .cr2) in that folder or below it.")
    os.makedirs(os.path.join(state_dir, MANUAL_DIR), exist_ok=True)
    total, done = sum(n for _, n in folders), 0
    index = _read_json(os.path.join(state_dir, MANUAL_LIST))
    keys, frames, check = [], 0, 0
    when = _time.time()
    for folder, n in folders:
        if stop():
            break
        fid = hashlib.sha1(folder.encode("utf-8", "surrogateescape")).hexdigest()[:16]
        store = os.path.join(state_dir, MANUAL_DIR, fid + ".csv")
        before = done

        def one():
            nonlocal done
            done += 1
            progress(done, total, folder)
        g = grade_folder(folder, store=store, stop=stop, measured=one)
        done = before + n
        progress(done, total, folder)
        if g.frames:
            index = [d for d in index if d.get("id") != fid]
            index.insert(0, {"id": fid, "path": folder, "top": top, "when": when})
            keys.append("m:" + fid)
            frames += g.frames
            check += len(g.flagged)
    _write_json(os.path.join(state_dir, MANUAL_LIST), index[:KEEP_LISTED])
    return {"folders": len(keys), "frames": frames, "check": check, "keys": keys, "stopped": stop()}


def forget_manual(state_dir: str, key: str):
    """Drop a hand-graded folder from the list (its frames are not touched)."""
    if not key.startswith("m:"):
        return
    fid = key[2:]
    index = _read_json(os.path.join(state_dir, MANUAL_LIST))
    _write_json(os.path.join(state_dir, MANUAL_LIST), [d for d in index if d.get("id") != fid])
    try:
        os.remove(os.path.join(state_dir, MANUAL_DIR, fid + ".csv"))
    except OSError:
        pass


def inside(root: str, rel: str) -> Optional[str]:
    """The folder rel below root, or None if it isn't one (or points outside root)."""
    if not root or not rel or "\0" in rel:
        return None
    base = os.path.realpath(root)
    p = os.path.realpath(os.path.join(base, *rel.replace("\\", "/").split("/")))
    if p != base and not p.startswith(base.rstrip(os.sep) + os.sep):
        return None
    return p if os.path.isdir(p) else None


def report(folder: str, store: Optional[str] = None) -> dict:
    rows = sorted(load_grades(folder, store).values(), key=lambda r: (r.date_obs, r.file))
    out = []
    for (night, filt, exp), rs in sorted(_groups(rows).items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        med = {}
        for k in ("stars", "hfr", "shape", "trail", "background"):
            m, _ = _robust(getattr(r, k) for r in rs)
            med[k] = None if m is None else round(m, 2)
        out.append({"night": night, "filter": filt, "exposure_s": _num(exp), "median": med, "trailed": slightly_trailed(rs),
                    "rows": [asdict(r) for r in rs]})
    return {"groups": out, "frames": len(rows), "check": sum(1 for r in rows if r.flag)}


def preview_png(path: str, width: int = 960) -> bytes:
    """A small stretched grey PNG of a frame (standard library zlib, no image packages)."""
    import struct
    import zlib
    head, img, _ = read_image(path)
    img = _bin2(img)
    step = max(1, int(np.ceil(img.shape[1] / width)))
    if step > 1:
        h, w = img.shape[0] // step * step, img.shape[1] // step * step
        img = img[:h, :w].reshape(h // step, step, w // step, step).mean(axis=(1, 3))
    if path.lower().endswith(".cr2"):                  # a wide lens: sky glow and dark corners hide the stars
        img = img - _box_mean(img, 301)
    med = float(np.median(img))
    sd = _noise(img - med)
    lo, hi = med - 2.5 * sd, float(np.percentile(img, 99.9))
    x = np.clip((img - lo) / max(hi - lo, 1e-6), 0, 1)
    x = np.arcsinh(x * 30) / np.arcsinh(30)              # a gentle astro stretch
    g = (x * 255).astype(np.uint8)
    raw = b"".join(b"\0" + g[i].tobytes() for i in range(g.shape[0]))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", g.shape[1], g.shape[0], 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))

"""One download run: connect, wait for the last frame, plan, copy and check, report.

The same steps as the Mac script version that has run unattended since November 2026,
with the same results:
  ok       everything copied and checked (or nothing new)
  partial  something needs a look: a frame that wouldn't copy, a name clash, a rig skipped
  failed   couldn't start: no download folder, drive missing, not writable, too full
  idle     no rig answered: a night off
"""

import dataclasses
import datetime as _dt
import hashlib
import json
import logging
import os
import shutil
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set

from . import copier
from .config import Config, Rig
from . import devices
from .frames import dest_rel, flats_folders, night_date
from .sources import NotConfigured, Offline, OpenFailed, open_source

log = logging.getLogger(__name__)
log.setLevel(logging.INFO)          # each run's own log file records every frame


@dataclass
class RigResult:
    name: str
    state: str = "waiting"          # off, skipped, ready
    note: str = ""
    frames: int = 0                 # light frames on the rig
    flats: int = 0                  # flats and dark flats on the rig
    copied: int = 0
    targets: Dict[str, int] = field(default_factory=dict)
    free_bytes: Optional[int] = None
    since: str = ""                 # frames from nights before this are left on the device
    older: int = 0                  # how many light frames that leaves
    older_bytes: int = 0
    new_bytes: int = 0              # what this run has to copy from it


@dataclass
class PlanFolder:
    rig: str
    folder: str
    new: int = 0
    already: int = 0


@dataclass
class Result:
    result: str = ""
    title: str = ""
    lines: List[str] = field(default_factory=list)
    started: str = ""
    finished: str = ""
    finished_epoch: float = 0
    copied: int = 0
    already: int = 0
    conflicts: int = 0
    failed: int = 0
    bytes_copied: int = 0
    need_bytes: int = 0
    short: bool = False             # the drive hasn't room for them
    free_bytes: Optional[int] = None
    rigs: List[RigResult] = field(default_factory=list)
    plan: List[PlanFolder] = field(default_factory=list)
    check: bool = False
    log: str = ""
    low_space: List[str] = field(default_factory=list)   # devices running out of space
    graded: int = 0                                      # light frames measured this run
    flagged: List[dict] = field(default_factory=list)    # {"folder", "file", "reason"} to look at
    slight: List[str] = field(default_factory=list)      # folders whose stars are all slightly trailed
    graded_folders: List[str] = field(default_factory=list)     # what this run graded, for the results page
    stopped: bool = False                                # Stop was pressed
    report: str = ""                                     # the stand-alone Frame quality page saved

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


UNKNOWN_SIZE = 40_000_000       # room to allow for a photo whose size the device can't say


class Busy(Exception):
    pass


_run_lock = threading.Lock()


class Run:
    """sleep and now are injectable for the tests."""

    def __init__(self, cfg: Config, state_dir: str, check: bool = False,
                 notify: Optional[Callable[[Result], None]] = None,
                 progress: Optional[Callable[[str], None]] = None,
                 sleep=time.sleep, now=time.time, quiet_s: Optional[float] = None,
                 latest: bool = False):
        self.cfg, self.state_dir, self.check = cfg, state_dir, check
        self.quiet_s = quiet_s       # an early start has already watched the frames go quiet
        self.latest = latest         # the first look: only each device's newest night
        self.notify, self.progress = notify, progress or (lambda s: None)
        self.sleep, self.now = sleep, now
        self.res = Result(check=check)
        self._log_handler = None
        self.cancelled = False

    # --- logging -----------------------------------------------------------------------

    def _say(self, level, msg):
        log.log(level, msg)
        if level >= logging.INFO:
            self.progress(msg)

    def info(self, msg): self._say(logging.INFO, msg)
    def warn(self, msg): self._say(logging.WARNING, msg)
    def error(self, msg): self._say(logging.ERROR, msg)

    def _start_log(self):
        logs = os.path.join(self.state_dir, "logs")
        os.makedirs(logs, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = os.path.join(logs, f"download-{stamp}.log")
        h = logging.FileHandler(path, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
        log.addHandler(h)
        self._log_handler = h
        self.res.log = path
        cutoff = self.now() - 90 * 86400
        for fn in os.listdir(logs):
            p = os.path.join(logs, fn)
            try:
                if fn.endswith(".log") and os.path.getmtime(p) < cutoff:
                    os.remove(p)
            except OSError:
                pass

    def _stop_log(self):
        if self._log_handler:
            log.removeHandler(self._log_handler)
            self._log_handler.close()
            self._log_handler = None

    # --- the run -----------------------------------------------------------------------

    def run(self) -> Result:
        if not _run_lock.acquire(blocking=False):
            raise Busy("a download is already running")
        sources = []
        try:
            os.makedirs(self.state_dir, exist_ok=True)
            if not self.check:
                self._start_log()
            self.res.started = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.info(("Check" if self.check else "Download") + " starting")
            self._steps(sources)
        except _Stop:
            pass
        finally:
            for s in sources:
                s.close()
            self.res.finished = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.res.finished_epoch = self.now()
            if not self.check:
                self.info(f"Result: {self.res.result}")
                save_status(self.state_dir, self.res)
            self._stop_log()
            _run_lock.release()
        if self.notify and not self.check:
            try:
                self.notify(self.res)
            except Exception:
                log.exception("notification failed")
        return self.res

    def _finish(self, result: str, title: str, lines: List[str]):
        if self.check:              # "Check: nothing to download", "Check failed"
            title = title.replace("Frame download", "Check", 1)
        self.res.result, self.res.title, self.res.lines = result, title, lines
        for l in lines:
            self.info(f"Summary: {l}")
        raise _Stop()

    def _fail(self, msg: str):
        self.error(msg)
        self._finish("failed", "Frame download failed", [msg])

    def _steps(self, sources):
        cfg, res = self.cfg, self.res
        rigs = [r for r in cfg.rigs if r.enabled]
        if not rigs:
            self._fail("No ASIAIRs or other devices set up yet.")

        # 1. Connect
        src: Dict[str, object] = {}
        for rig in rigs:
            rr = RigResult(rig.name)
            res.rigs.append(rr)
            try:
                s = open_source(rig)
                sources.append(s)
                src[rig.name] = s
                self.info(f"{rig.name}: reading from {s.label}")
            except NotConfigured:
                rr.state, rr.note = "skipped", "not set up"
            except Offline:
                rr.state = "off"
                self.info(f"{rig.name}: not reachable, treating it as switched off")
            except OpenFailed as e:
                rr.state, rr.note = "skipped", f"couldn't open its share: {e}"
            if rr.state == "skipped":
                self.warn(f"{rig.name}: skipped ({rr.note})")

        if all(r.state == "off" for r in res.rigs):
            msg = "No rig reachable (switched off?). Nothing to download."
            self._finish("idle", "Frame download: nothing to download", [msg])

        # 2. Download drive
        root = cfg.download_root
        if not root:
            self._fail("No download folder chosen.")
        if cfg.volume_path:
            if not os.path.ismount(cfg.volume_path):
                self._fail(f"Drive {cfg.volume_path} is not connected.")
            rp, vp = os.path.realpath(root), os.path.realpath(cfg.volume_path)
            if not (rp == vp or rp.startswith(vp.rstrip(os.sep) + os.sep)):
                self._fail(f"The download folder is not on {cfg.volume_path}.")
        if not os.path.isdir(root):
            self._fail(f"Download folder not found: {root}")
        if not self.check:
            probe = os.path.join(root, f".asd-write-test.{os.getpid()}")
            try:
                with open(probe, "w"):
                    pass
                os.remove(probe)
                copier._tidy_appledouble(probe)
            except PermissionError as e:
                if sys.platform == "darwin" and e.errno == 1:
                    self._fail(f"macOS blocked access to {root}. Give Astro Session Downloader access to "
                               "removable volumes, or Full Disk Access (see the guide).")
                self._fail(f"Download folder is not writable: {root} ({e.strerror})")
            except OSError as e:
                self._fail(f"Download folder is not writable: {root} ({e.strerror})")
        self.info(f"Download folder OK: {root}")

        # 3. Wait for each rig's frames to stop changing
        by_name = {r.name: r for r in res.rigs}
        listing: Dict[str, list] = {}
        sig: Dict[str, str] = {}
        since: Dict[str, float] = {}
        quiet = 0 if self.check else (self.quiet_s if self.quiet_s is not None else cfg.wait.quiet_minutes * 60)
        start = self.now()
        waiting = [r for r in rigs if by_name[r.name].state == "waiting"]
        while waiting:
            still = []
            for rig in waiting:
                rr = by_name[rig.name]
                try:
                    entries = sorted(src[rig.name].walk())
                except Exception as e:
                    rr.state, rr.note = "skipped", f"couldn't list its frames: {str(e)[:120]}"
                    self.warn(f"{rig.name}: skipped ({rr.note})")
                    continue
                s = hashlib.sha256(json.dumps(entries).encode()).hexdigest()
                if s != sig.get(rig.name) or getattr(src[rig.name], "busy", False):
                    sig[rig.name], since[rig.name], listing[rig.name] = s, self.now(), entries
                if not entries or self.now() - since[rig.name] >= quiet:
                    rr.state = "ready"
                    kind = devices.get(rig.device).kind
                    rr.frames = sum(1 for e in entries if kind(e[0]) == "light")
                    rr.flats = len(entries) - rr.frames
                    self.info(f"{rig.name}: ready, {rr.frames} light frames"
                              + (f" and {rr.flats} flats" if rr.flats else "") + " there")
                elif self.now() - start >= cfg.wait.timeout_minutes * 60:
                    rr.state = "skipped"
                    rr.note = f"frames still changing after {cfg.wait.timeout_minutes:g} min"
                    self.warn(f"{rig.name}: skipped ({rr.note})")
                else:
                    still.append(rig)
            waiting = still
            if waiting:
                self.progress(f"Waiting for {', '.join(r.name for r in waiting)} to finish saving frames")
                self.sleep(min(cfg.wait.poll_seconds, quiet))

        # 4. Plan and check space
        jobs = []
        plan: Dict[tuple, PlanFolder] = {}
        for rig in rigs:
            if by_name[rig.name].state != "ready":
                continue
            # Lights first; flats go into the sessions of the targets this rig shot that night
            # (every light still on the ASIAIR counts, copied today or before).
            dev = devices.get(rig.device)
            rr = by_name[rig.name]
            lights, flats, nights = [], [], {}
            rr.since = rig.since
            if self.latest:
                rr.since = max((night_date(rel.rsplit("/", 1)[-1], mtime) for rel, size, mtime in listing[rig.name]
                                if dev.kind(rel) == "light"), default="")
            for rel, size, mtime in listing[rig.name]:
                name = rel.rsplit("/", 1)[-1]
                night = night_date(name, mtime)
                if dev.kind(rel) == "light":
                    if night < rr.since:
                        rr.older += 1
                        rr.older_bytes += max(size, 0)
                        continue
                    target = dev.target(rel)
                    nights.setdefault(night, set()).add(target)
                    folder = dest_rel(cfg.folder_layout, target, rig.scope_or_name, night, rig.name,
                                      dev.filter(rel))
                    lights.append((rel, size, target, folder))
            if cfg.copy.flats:
                for rel, size, mtime in listing[rig.name]:
                    kind = dev.kind(rel)
                    if kind not in ("flat", "darkflat"):
                        continue
                    name = rel.rsplit("/", 1)[-1]
                    night = night_date(name, mtime)
                    if night < rr.since:
                        continue
                    for folder in flats_folders(cfg.folder_layout, kind, nights.get(night, ()),
                                                rig.scope_or_name, night, rig.name, dev.filter(rel)):
                        flats.append((rel, size, "flats", folder))
            for rel, size, target, folder in lights + flats:
                destdir = os.path.join(root, *folder.split("/"))
                pf = plan.setdefault((rig.name, folder), PlanFolder(rig.name, folder))
                if os.path.lexists(os.path.join(destdir, rel.rsplit("/", 1)[-1])):
                    pf.already += 1
                else:
                    pf.new += 1
                    room = size if size >= 0 else UNKNOWN_SIZE
                    res.need_bytes += room
                    rr.new_bytes += room
                    if self.check:
                        rr.targets[target] = rr.targets.get(target, 0) + 1
                jobs.append((rig, rel, size, target, destdir))
            away = getattr(src[rig.name], "away", "")
            waiting_there = sum(p.new for p in plan.values() if p.rig == rig.name)
            if away and waiting_there:
                rr.state, rr.note = "skipped", f"{waiting_there} new photos, but {away}"
                self.warn(f"{rig.name}: skipped ({rr.note})")
                res.need_bytes -= rr.new_bytes
                rr.new_bytes, rr.targets = 0, {}
                jobs = [j for j in jobs if j[0] is not rig]
                plan = {k: p for k, p in plan.items() if p.rig != rig.name}
        res.plan = sorted(plan.values(), key=lambda p: (p.rig, p.folder))
        try:
            res.free_bytes = shutil.disk_usage(root).free
        except OSError:
            res.free_bytes = None
        min_free = int(cfg.min_free_gb * 1024 ** 3)
        short = res.free_bytes is not None and res.free_bytes - res.need_bytes < min_free

        res.short = short

        if self.check:
            lines = []
            for rr in res.rigs:
                if rr.state == "off":
                    lines.append(f"{rr.name}: switched off or not reachable")
                elif rr.state == "skipped":
                    lines.append(f"{rr.name}: skipped ({rr.note})")
                else:
                    lines.append(f"{rr.name}: {rr.frames} light frames there"
                                 + (f", {rr.flats} flats" + ("" if cfg.copy.flats else " (not copied: flats are off)")
                                    if rr.flats else "")
                                 + (f". {rr.older} from before {rr.since} are left on it" if rr.older else ""))
            new = sum(p.new for p in res.plan)
            lines.append(f"{new} new frames, {human(res.need_bytes)}; the drive has {human(res.free_bytes)} free.")
            if short:
                lines.append(f"Not enough space: {cfg.min_free_gb:g} GB must stay free.")
            self._finish("check", "Check", lines)

        for rr in res.rigs:
            if rr.older:
                self.info(f"{rr.name}: leaving {rr.older} light frames from before {rr.since} on it")
        self.info(f"Need {human(res.need_bytes)}, download drive has {human(res.free_bytes)} free")
        if short:
            self._fail(f"Not enough space on the download drive: need {human(res.need_bytes)}, "
                       f"{human(res.free_bytes)} free, {cfg.min_free_gb:g} GB must stay free.")

        # 5. Copy and check
        total = sum(1 for j in jobs if not os.path.lexists(os.path.join(j[4], j[1].rsplit('/', 1)[-1])))
        done = 0
        new_lights: Set[str] = set()                     # session folders that got light frames
        covered: Dict[str, tuple] = {}                    # for atp-coverage.json: path -> (rig, target)
        for rig, rel, size, target, destdir in jobs:
            if self.cancelled:
                self.warn("Stopped before finishing")
                break
            rr = by_name[rig.name]
            attempt = 0
            while True:
                rc = copier.copy_verify(src[rig.name], rel, size, destdir)
                if rc in (copier.FAILED, copier.MISMATCH) and attempt < self.cfg.copy.retries:
                    attempt += 1
                    self.warn(f"Copy attempt failed (code {rc}): {rig.name}: {rel}. Retrying in "
                              f"{self.cfg.copy.retry_seconds:g} s ({attempt} of {self.cfg.copy.retries})")
                    self.sleep(self.cfg.copy.retry_seconds)
                    continue
                break
            if attempt and rc == copier.COPIED:
                self.info(f"Retry worked: {rig.name}: {rel}")
            shown = os.path.relpath(destdir, root).replace(os.sep, "/")
            if rc == copier.COPIED:
                res.copied += 1
                res.bytes_copied += size if size >= 0 else os.path.getsize(
                    os.path.join(destdir, rel.rsplit("/", 1)[-1]))
                rr.copied += 1
                rr.targets[target] = rr.targets.get(target, 0) + 1
                if target != "flats":
                    new_lights.add(destdir)
                    covered[os.path.join(destdir, rel.rsplit("/", 1)[-1])] = (rig.name, target)
                done += 1
                self.info(f"Copied: {rig.name}: {rel} -> {shown}/")
                self.progress(f"Copied {done} of {total}")
            elif rc == copier.ALREADY:
                res.already += 1
            elif rc == copier.CONFLICT:
                res.conflicts += 1
                self.error(f"Conflict: {shown}/{rel.rsplit('/', 1)[-1]} already exists with a different size. "
                           "Left both untouched.")
            elif rc == copier.MISMATCH:
                res.failed += 1
                self.error(f"Checksum mismatch: {rig.name}: {rel} (not saved, will retry next run)")
            else:
                res.failed += 1
                self.error(f"Copy failed: {rig.name}: {rel} (will retry next run)")
        self.info(f"Copied {res.copied}, already there {res.already}, conflicts {res.conflicts}, failed {res.failed}")
        if cfg.copy.grade and new_lights and not self.cancelled:
            self._grade(new_lights, root)
        if cfg.copy.coverage and covered:
            self._coverage(covered, root)

        # 6. Summary
        lines, free_parts, problem = [], [], self.cancelled
        res.stopped = self.cancelled
        for rig in rigs:
            rr = by_name[rig.name]
            if rr.state == "off":
                lines.append(f"{rr.name}: off")
                continue
            if rr.state != "ready":
                lines.append(f"{rr.name}: skipped ({rr.note})")
                problem = True
                continue
            if rr.copied == 0:
                lines.append(f"{rr.name}: no new frames")
            else:
                parts = ", ".join(f"{t} {n}" for t, n in sorted(rr.targets.items()))
                lines.append(f"{rr.name}: {rr.copied} new ({parts})")
            rr.free_bytes = src[rig.name].free_bytes()
            if rr.free_bytes is not None:
                free_parts.append(f"{rr.name} {human(rr.free_bytes)}")
                if rr.free_bytes < cfg.notify.rig_low_gb * 1024 ** 3:
                    res.low_space.append(rr.name)
        if res.conflicts + res.failed:
            problem = True
            lines.append(f"{res.failed} failed, {res.conflicts} conflicts: see the log")
        else:
            lines.append("All files checked.")
        if res.graded:
            lines.append(grade_line(res))
        if free_parts:
            lines.append("Free space on the rigs: " + ", ".join(free_parts))
        if res.low_space:
            lines.append(f"Space is running low on {' and '.join(res.low_space)}: "
                         "delete the frames you've already copied before the next night.")
        if problem:
            self._finish("partial", "Frame download needs a look", lines)
        self._finish("ok", "Frames downloaded" if res.copied else "Frame download: no new frames", lines)


    def _coverage(self, frames: Dict[str, tuple], root: str):
        """Note the new light frames for Astro Target Planner's map. Never fails the download."""
        try:
            from . import coverage
            recs = {}
            for path, (rig, target) in frames.items():
                r = coverage.frame_record(path, rig, target)
                if r:
                    recs[os.path.relpath(path, root).replace(os.sep, "/")] = r
            coverage.note(self.state_dir, recs)
            out = coverage.write(self.state_dir, root)
            self.info(f"Noted {len(recs)} frames for the planner's map: {out}")
        except Exception as e:
            self.warn(f"Couldn't write the planner's field list: {e}")

    def _grade(self, folders: Set[str], root: str):
        """Measure and flag the new light frames (see grade.py). Never fails the download."""
        try:
            from . import grade
        except ImportError as e:
            self.warn(f"Grading skipped: {e}")
            return
        self.progress("Grading the new frames")
        done = []
        for folder in sorted(folders):
            if self.cancelled:
                break
            shown = os.path.relpath(folder, root).replace(os.sep, "/")
            try:
                g = grade.grade_folder(folder, stop=lambda: self.cancelled)
            except Exception as e:
                self.warn(f"Couldn't grade {shown}: {e}")
                continue
            self.res.graded += g.measured
            if g.frames:
                done.append(shown)
                self.res.graded_folders.append(shown)
            for r in g.flagged:
                self.res.flagged.append({"folder": shown, "file": r.file, "reason": r.reason})
                self.info(f"Check: {shown}/{r.file} ({r.reason})")
            self.info(f"Graded {shown}: {g.frames} frames, {len(g.flagged)} to check")
            if g.slight:
                self.res.slight.append(shown)
                self.info(f"Stars slightly trailed all through {shown}")
        try:
            grade.note_graded(self.state_dir, done, time.time())
            if self.res.graded:
                from . import report
                night = (_dt.datetime.now() - _dt.timedelta(hours=12)).date().isoformat()
                self.res.report = report.save_morning(self.state_dir, root, ["d:" + d for d in done], night) or ""
                if self.res.report:
                    self.info(f"Frame quality report: {self.res.report}")
        except Exception as e:
            self.warn(f"Couldn't save the frame quality report: {e}")


def grade_line(res: "Result") -> str:
    slight = f" Stars slightly trailed all through {', '.join(res.slight)}." if res.slight else ""
    if not res.flagged:
        return f"Graded {res.graded} frames: " + (f"none to check.{slight}" if slight else "all look fine.")
    why: Dict[str, int] = {}
    for f in res.flagged:
        for w in f["reason"].split(", "):
            why[w] = why.get(w, 0) + 1
    parts = ", ".join(f"{n} {w}" for w, n in sorted(why.items(), key=lambda x: -x[1]))
    return f"Graded {res.graded} frames: {len(res.flagged)} to check ({parts}).{slight} See Frame quality in the app."


class _Stop(Exception):
    pass


def human(n: Optional[int]) -> str:
    if n is None:
        return "unknown"
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} GB"
    return f"{n // 1024 ** 2} MB"


# --- Status and history ------------------------------------------------------------------

def save_status(state_dir: str, res: Result):
    d = res.to_dict()
    _write_json(os.path.join(state_dir, "last-run.json"), d)
    hist_path = os.path.join(state_dir, "history.json")
    hist = load_json(hist_path, [])
    brief = {k: d[k] for k in ("result", "title", "lines", "finished", "finished_epoch", "copied",
                               "already", "conflicts", "failed", "bytes_copied", "log",
                               # for the results page, when a later look has taken last-run.json's place
                               "rigs", "low_space", "free_bytes", "graded", "graded_folders", "stopped")}
    hist = ([brief] + hist)[:60]
    _write_json(hist_path, hist)


def load_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path: str, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)

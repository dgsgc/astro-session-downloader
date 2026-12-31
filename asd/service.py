"""The background service: runs the download each morning, and serves the settings page.

Scheduling lives here rather than in launchd, Task Scheduler or systemd, so it behaves the
same everywhere. Those only have to start the service at login (tools/install_service_*).
"""

import contextlib
import datetime as _dt
import logging
import os
import subprocess
import sys
import threading
import time
from typing import Callable, Optional

from . import config as config_mod
from . import alerts, devices, early, engine, notify, updates
from .planwatch import PlanWatch

log = logging.getLogger(__name__)
TICK_S = 30
RETRY_FAILED_S = 3600


@contextlib.contextmanager
def keep_awake():
    """Stop the computer idle-sleeping while a download runs (the screen can still sleep).
    Call it on the thread doing the work: on Windows the request belongs to the thread."""
    proc = None
    try:
        if sys.platform == "darwin" and os.path.exists("/usr/bin/caffeinate"):
            # -w: let go by itself if this process ends without tidying up
            proc = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)   # CONTINUOUS | SYSTEM_REQUIRED
    except Exception:
        log.debug("keep awake", exc_info=True)
    try:
        yield
    finally:
        try:
            if proc:
                proc.terminate()
                proc.wait(5)
            elif os.name == "nt":
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        except Exception:
            pass


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def due(cfg: config_mod.Config, last: Optional[dict], now: _dt.datetime) -> bool:
    """Whether the scheduled download should run now.

    It runs once a day from the set time; if the computer was off or asleep then, it runs as soon
    as it's back, up to the catch-up time. A day counts as done after an ok or idle (night off)
    result, or after partial (something needs a look; running again would only repeat the alert).
    After failed (it couldn't start, for example the drive wasn't plugged in) it tries again every
    hour until the catch-up time.
    """
    s = cfg.schedule
    if not s.enabled:
        return False
    mins = now.hour * 60 + now.minute
    if not (_minutes(s.at) <= mins < _minutes(s.catchup_until)):
        return False
    if not last or not last.get("finished_epoch"):
        return True
    start_today = now.replace(hour=_minutes(s.at) // 60, minute=_minutes(s.at) % 60, second=0, microsecond=0)
    if last["finished_epoch"] < start_today.timestamp():
        return True
    if last.get("result") == "failed":
        return now.timestamp() - last["finished_epoch"] >= RETRY_FAILED_S
    return False


# The first copy, while someone watches: long enough to see that no frame is still being saved,
# not the ten minutes that say a rig has finished for the night.
FIRST_QUIET_S = 15


class Service:
    def __init__(self, config_path: str, state_dir: str):
        self.config_path = config_path
        self.state_dir = state_dir
        self.cfg: Optional[config_mod.Config] = None
        self.config_error = ""
        self.current: Optional[engine.Run] = None
        self.progress_text = ""
        self.lock = threading.Lock()
        self.nightwatch = early.NightWatch()
        self.planwatch = PlanWatch()
        # The Microsoft Store app is updated by the Store, so it doesn't look on GitHub.
        store = bool(config_mod.windows_package())
        self.updates = updates.Checker(lambda: bool(self.cfg and self.cfg.notify.check_updates and not store))
        self.alerts = alerts.Desk()
        self.early_reason = ""
        self.paused = False                 # while the first setup saves and starts its own copy
        self.clock = _dt.datetime.now       # injectable for the tests, with run_opts (the engine's sleep and now)
        self.run_opts: dict = {}
        self.reload()

    def reload(self):
        try:
            self.cfg = config_mod.load(self.config_path)
            self.config_error = ""
        except FileNotFoundError:
            self.cfg = config_mod.Config(path=self.config_path)
            self.config_error = ""
        except config_mod.ConfigError as e:
            self.config_error = str(e)
            log.error("settings: %s", e)

    def last(self) -> Optional[dict]:
        return engine.load_json(f"{self.state_dir}/last-run.json", None)

    def history(self) -> list:
        return engine.load_json(f"{self.state_dir}/history.json", [])

    def find_run(self, which: str = "") -> Optional[dict]:
        """A past download by when it finished; without that, the newest with something to show: not a
        later look that found nothing new."""
        runs = [r for r in [self.last()] + self.history() if r and not r.get("check")]
        if which:
            try:
                at = float(which)
            except ValueError:
                return None
            return next((r for r in runs if abs((r.get("finished_epoch") or 0) - at) < 0.01), None)
        return next((r for r in runs if r.get("copied") or r.get("result") in ("partial", "failed")),
                    runs[0] if runs else None)

    def early_state(self) -> dict:
        return engine.load_json(f"{self.state_dir}/early.json", {})

    def done_night(self, now: float) -> str:
        """The night an early start already covered (a failed one tries again after an hour)."""
        e = self.early_state()
        if e.get("result") == "failed" and now - e.get("finished_epoch", 0) >= RETRY_FAILED_S:
            return ""
        return e.get("night", "")

    def tonight(self) -> dict:
        rigs = {}
        for name, r in self.nightwatch.to_dict().items():
            pw = self.planwatch.get(name)
            rigs[name] = dict(r, plan=pw.to_dict() if pw else None)
        return {"night": self.nightwatch.night, "reason": self.early_reason, "rigs": rigs,
                "early": self.early_state()}

    def _notify(self, cfg, res: engine.Result, early_run: bool):
        if not early_run and res.result in ("ok", "idle") and res.copied == 0:
            e = self.early_state()
            if e.get("result") in ("ok", "partial") and e.get("night") == early.night_of(self.clock()):
                log.info("nothing new since this morning's early download: no alert")
                return
        notify.send(cfg.notify, res, self.alerts)

    def running(self) -> bool:
        return self.current is not None

    def start_run(self, check: bool = False, wait: bool = False,
                  early_run: bool = False, first: bool = False) -> Optional[engine.Result]:
        """Start a download (or check) in the background. Raises engine.Busy if one is running."""
        with self.lock:
            if self.current is not None:
                raise engine.Busy("a download is already running")
            if self.cfg is None:
                raise engine.Busy(self.config_error or "settings not loaded")
            cfg = self.cfg
            run = engine.Run(cfg, self.state_dir, check=check,
                             notify=(lambda r: self._notify(cfg, r, early_run)), progress=self._progress,
                             quiet_s=early.EARLY_QUIET_S if early_run else FIRST_QUIET_S if first else None,
                             **self.run_opts)
            self.current = run
        result_box = {}

        def go():
            try:
                with keep_awake():
                    result_box["r"] = r = run.run()
                if early_run:
                    engine._write_json(f"{self.state_dir}/early.json",
                                       {"night": early.night_of(self.clock()), "result": r.result,
                                        "finished_epoch": r.finished_epoch})
            except engine.Busy as e:
                log.warning("%s", e)
            except Exception:
                log.exception("download crashed")
            finally:
                with self.lock:
                    self.current = None
                    self.progress_text = ""
        if wait:
            go()
            return result_box.get("r")
        threading.Thread(target=go, name="download", daemon=True).start()
        return None

    def stop_run(self):
        if self.current:
            self.current.cancelled = True

    def _progress(self, text: str):
        self.progress_text = text

    def scheduler_loop(self, stop: threading.Event):
        threading.Thread(target=self.updates.loop, args=(stop,), name="updates", daemon=True).start()
        try:
            while not stop.is_set():
                try:
                    self.tick(self.clock())
                except Exception:
                    log.exception("scheduler")
                stop.wait(TICK_S)
        finally:
            self.planwatch.stop()

    def tick(self, now: _dt.datetime):
        cfg = self.cfg
        ready = cfg is not None and not self.config_error and not cfg.problems()
        s = cfg.schedule if cfg else None
        listen = ready and s.enabled and s.early and s.plan_signal
        self.planwatch.watch({r.name: r.host for r in cfg.rigs
                              if r.enabled and r.host and devices.get(r.device).plan_signal}
                             if listen else {})
        if not ready or self.running() or self.paused:
            return
        if due(cfg, self.last(), now):
            log.info("scheduled download starting")
            self.start_run()
            return
        if not (s.enabled and s.early):
            self.early_reason = ""
            return
        done = self.done_night(now.timestamp())
        if done == early.night_of(now):
            self.early_reason = "done for tonight"
            return
        mins = now.hour * 60 + now.minute
        if _minutes(s.at) <= mins < _minutes(s.catchup_until):
            self.early_reason = "daytime: the morning download handles it"
            return
        if self.nightwatch.due(now.timestamp()):
            self.nightwatch.look(cfg, now)
            plans, listening = {}, {}
            for name in self.nightwatch.rigs:
                pw = self.planwatch.get(name)
                plans[name] = pw.plan_ended if pw else None
                listening[name] = bool(pw and (pw.connected or pw.plan_ended))
            go, self.early_reason = early.decide(cfg, self.nightwatch.rigs, plans, now, done, listening)
            if go:
                log.info("early download starting: %s", self.early_reason)
                self.start_run(early_run=True)

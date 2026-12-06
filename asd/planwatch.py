"""Listening for an ASIAIR's plan finishing, for the early start.

Every ASIAIR serves PHD2's documented event stream on port 4400 (its guiding). Through gotos,
autofocus, filter changes and meridian flips an ASIAIR plan keeps the guide camera looping; it
only stops it (LoopingExposuresStopped, after guiding) when the plan has finished. Astro Rig
Monitor relies on the same sign (seen 13 Nov 2026: guiding stopped, mount homed, camera
stopped).

This only listens: it never sends anything to the ASIAIR. It reconnects quietly whenever a rig
is switched off or the link drops, and a rig that can't be reached is simply not listened to.
"""

import json
import logging
import socket
import threading
import time
from typing import Callable, Dict, Optional

log = logging.getLogger(__name__)

PORT = 4400
RECONNECT_S = 60
READ_TIMEOUT_S = 90       # no event for this long (ASIAIRs send one at least every few seconds
                          # while looping or guiding): reconnect

GUIDING_EVENTS = {"StartGuiding", "GuideStep", "Resumed", "SettleDone", "GuidingDithered"}


class RigWatch:
    """What one ASIAIR's guiding says. Times are Unix seconds."""

    def __init__(self):
        self.connected = False
        self.guiding_seen: Optional[float] = None    # last sign of guiding
        self.plan_ended: Optional[float] = None      # the guide camera stopped after guiding
        self.last_event: Optional[float] = None

    def on_event(self, event: str, now: float):
        self.last_event = now
        if event in GUIDING_EVENTS or event == "LoopingExposures":
            if event in GUIDING_EVENTS:
                self.guiding_seen = now
            self.plan_ended = None                   # running again
        elif event == "LoopingExposuresStopped":
            if self.guiding_seen is not None:
                self.plan_ended = now

    def to_dict(self) -> dict:
        return {"connected": self.connected, "guiding_seen": self.guiding_seen,
                "plan_ended": self.plan_ended, "last_event": self.last_event}


class PlanWatch:
    """One listening thread per ASIAIR address. start() and stop() may be called repeatedly as
    settings change."""

    def __init__(self, now: Callable[[], float] = time.time):
        self.now = now
        self.rigs: Dict[str, RigWatch] = {}
        self._threads: Dict[str, threading.Thread] = {}
        self._stops: Dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def watch(self, hosts: Dict[str, str]):
        """hosts: rig name -> address. Starts listening to new ones and stops the rest."""
        with self._lock:
            for name in list(self._threads):
                if name not in hosts or self._threads[name].name != f"planwatch {name} {hosts[name]}":
                    self._stops.pop(name).set()
                    self._threads.pop(name)
            for name, host in hosts.items():
                if name in self._threads or not host:
                    continue
                rw = self.rigs.setdefault(name, RigWatch())
                stop = threading.Event()
                t = threading.Thread(target=self._listen, args=(host, rw, stop),
                                     name=f"planwatch {name} {host}", daemon=True)
                self._threads[name], self._stops[name] = t, stop
                t.start()
            for name in list(self.rigs):
                if name not in hosts:
                    del self.rigs[name]

    def stop(self):
        self.watch({})

    def get(self, name: str) -> Optional[RigWatch]:
        return self.rigs.get(name)

    def _listen(self, host: str, rw: RigWatch, stop: threading.Event):
        while not stop.is_set():
            try:
                with socket.create_connection((host, PORT), timeout=5) as s:
                    s.settimeout(READ_TIMEOUT_S)
                    rw.connected = True
                    log.info("listening to %s's guiding (port %d) for the end of its plan", host, PORT)
                    buf = b""
                    while not stop.is_set():
                        chunk = s.recv(65536)
                        if not chunk:
                            break
                        buf += chunk
                        while b"\n" in buf:
                            line, buf = buf.split(b"\n", 1)
                            self._line(line, rw, host)
                        if len(buf) > 1_000_000:          # never a real event: drop it
                            buf = b""
            except (OSError, ValueError):
                pass
            if rw.connected:
                log.info("stopped hearing %s's guiding (switched off?)", host)
            rw.connected = False
            stop.wait(RECONNECT_S)

    def _line(self, line: bytes, rw: RigWatch, host: str = ""):
        try:
            msg = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            return
        event = msg.get("Event") if isinstance(msg, dict) else None
        if isinstance(event, str):
            before = rw.plan_ended
            rw.on_event(event, self.now())
            if rw.plan_ended and not before:
                log.info("%s: plan finished (the guide camera stopped)", host)

"""Starting the download as soon as imaging is over, instead of waiting for the morning time.

Through the night the service looks at each rig's frames every few minutes (a listing only, the
same as the download's own wait step). The download starts early once every rig that imaged
tonight has finished:

* its frames haven't changed for the quiet time (Wait.quiet_minutes), and
* its plan has ended (the ASIAIR stopped its guide camera after guiding, heard through Astro Rig
  Monitor's relay; see planwatch), or dawn has come (needs your latitude and longitude). An
  ASIAIR with no relay, and other devices, go by dawn.

A rig that is switched off, or that hasn't saved anything tonight, doesn't hold the others up.
Nothing happens early on a night nobody imaged. The morning download still runs at the set time
and picks up anything that came in later; after a good early start it doesn't alert you again
unless it copied something.
"""

import datetime as _dt
import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from . import config as config_mod
from . import devices
from . import sun
from .sources import NotConfigured, Offline, open_source

log = logging.getLogger(__name__)

POLL_S = 300                # how often to look at each rig's frames during the night
DAWN_LIMIT = -18.0          # astronomical dawn
EARLY_QUIET_S = 60          # the download's own wait, after an early start (quiet already seen)


def night_of(now: _dt.datetime) -> str:
    """The night a moment belongs to: before midday counts as the night before."""
    d = now.date() if now.hour >= 12 else now.date() - _dt.timedelta(days=1)
    return d.isoformat()


def night_start(night: str) -> float:
    """Midday at the start of that night, local time, as Unix seconds."""
    return _dt.datetime.fromisoformat(night).replace(hour=12).timestamp()


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


@dataclass
class RigNight:
    """What one rig has done tonight, from looking at its frames."""
    online: bool = False
    sig: str = ""                  # fingerprint of the frame listing
    last_change: Optional[float] = None   # when the listing last changed tonight (None: not tonight)
    looked: Optional[float] = None
    note: str = ""

    def to_dict(self) -> dict:
        return {"online": self.online, "last_change": self.last_change, "looked": self.looked,
                "note": self.note}


def decide(cfg: config_mod.Config, rigs: Dict[str, RigNight], plans: Dict[str, Optional[float]],
           now: _dt.datetime, done_night: str,
           listening: Optional[Dict[str, bool]] = None) -> Tuple[bool, str]:
    """Whether to start early now, and why (or why not, for the settings page).

    rigs: what each enabled rig did tonight. plans: when each rig's plan ended tonight (None if
    it hasn't, or isn't being listened to). done_night: the night an early start already covered.
    listening: which rigs' guiding is being heard (None: every rig the settings allow).
    """
    s = cfg.schedule
    if not (s.enabled and s.early):
        return False, "off"
    mins = now.hour * 60 + now.minute
    if _minutes(s.at) <= mins < _minutes(s.catchup_until):
        return False, "daytime: the morning download handles it"
    night = night_of(now)
    if done_night == night:
        return False, "done for tonight"
    t = now.timestamp()
    active = {n: r for n, r in rigs.items() if r.online and r.last_change is not None}
    if not active:
        return False, "no rig has saved frames tonight"
    has_location = s.latitude is not None and s.longitude is not None
    dawn = has_location and sun.is_dawn(t, s.latitude, s.longitude, DAWN_LIMIT)
    quiet = cfg.wait.quiet_minutes * 60
    waiting = []
    signal = {r.name: s.plan_signal and devices.get(r.device).plan_signal
                      and (listening is None or bool(listening.get(r.name))) for r in cfg.rigs}
    for name, r in sorted(active.items()):
        if t - r.last_change < quiet:
            waiting.append(f"{name} is still saving frames")
            continue
        ended = plans.get(name)
        if ended is not None and ended >= night_start(night):
            continue
        if dawn:
            continue
        waiting.append(f"{name}: waiting for its plan to end"
                       + ("" if has_location else " (or set your location for dawn)")
                       if signal.get(name, s.plan_signal and (listening is None or bool(listening.get(name))))
                       else
                       f"{name}: waiting for dawn" + ("" if has_location else " (set your location)"))
    if waiting:
        return False, "; ".join(waiting)
    return True, "every rig has finished: " + ", ".join(sorted(active))


class NightWatch:
    """Looks at each enabled rig's frames every POLL_S during the night. Called from the
    scheduler's loop; now() and opener are injectable for the tests."""

    def __init__(self, opener: Callable = open_source):
        self.opener = opener
        self.rigs: Dict[str, RigNight] = {}
        self.night = ""
        self._next = 0.0

    def due(self, t: float) -> bool:
        return t >= self._next

    def look(self, cfg: config_mod.Config, now: _dt.datetime):
        t = now.timestamp()
        self._next = t + POLL_S
        night = night_of(now)
        if night != self.night:                       # a new night: forget the last one's activity
            self.night = night
            for r in self.rigs.values():
                r.last_change = None
        names = [r.name for r in cfg.rigs if r.enabled]
        for gone in set(self.rigs) - set(names):
            del self.rigs[gone]
        for rig in cfg.rigs:
            if not rig.enabled:
                continue
            rn = self.rigs.setdefault(rig.name, RigNight())
            rn.looked = t
            src = None
            try:
                src = self.opener(rig)
                entries = sorted(src.walk())
                busy = getattr(src, "busy", False)    # it says itself that a run is going
            except (NotConfigured, Offline):
                rn.online, rn.note = False, "switched off"
                continue
            except Exception as e:                    # OpenFailed, or the listing broke off
                rn.online, rn.note = False, f"couldn't look: {str(e)[:80]}"
                continue
            finally:
                if src is not None:
                    try:
                        src.close()
                    except Exception:
                        pass
            sig = hashlib.sha256(json.dumps(entries).encode()).hexdigest()
            if busy or rn.sig and sig != rn.sig:
                if rn.last_change is None:
                    log.info("%s: new frames tonight", rig.name)
                rn.last_change = t
            elif not rn.sig and entries and _newest(entries) >= night_start(night):
                rn.last_change = _newest(entries)     # first look: frames already saved tonight
            rn.online, rn.sig, rn.note = True, sig, ""

    def to_dict(self) -> Dict[str, dict]:
        return {n: r.to_dict() for n, r in self.rigs.items()}


def _newest(entries: List[tuple]) -> float:
    return max(e[2] for e in entries)

"""Working alongside Astro Rig Monitor: each app can say what it is and which ASIAIRs it knows, so the
second one set up can offer the first one's rigs. They stay separate: nothing is added without the
user, and neither ever changes the other.

Both answer GET /api/suite, with no passwords, folders, alert links or location in it:

    {"app": "astro-rig-monitor", "version": "1.0.10", "set_up": true, "page": "/",
     "rigs": [{"id": "refractor", "name": "Refractor", "scope": "", "host": "192.168.1.50", "device": "asiair"}]}

"id" is the app's own name for the rig (the monitor's is the one /api/relay calls "rig"); "host" is as
the user typed it, so it can be a name. The rigs are left out for a visitor who may only see the
status, and for one who came by a web address that isn't this computer's (see web.py).

The monitor is looked for by Bonjour, then on this computer, then (only when asked to look
thoroughly, as "Find devices" does) at its usual port on each address of the home network. A monitor
without /api/suite still lists its ASIAIRs at /api/relay when its relay is on (see relay.py).
"""

import ipaddress
import json
import logging
import re
import threading
import time
import urllib.request
from typing import Callable, List, Optional, Tuple

from . import relay

log = logging.getLogger(__name__)

APP = "astro-session-downloader"
MONITOR = "astro-rig-monitor"
HTTP_TIMEOUT_S = 3
CACHE_S = 300
MAX_RIGS = 32
_LOCAL_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}\.(local|home|lan)", re.I)


def _text(v, most: int = 60) -> str:
    """One line of plain text from another computer's answer."""
    return "".join(c for c in v if c.isprintable()).strip()[:most] if isinstance(v, str) else ""


def _host(v) -> str:
    """An address on a home network, or a name on one; "" for anything else."""
    v = _text(v, 80)
    try:
        ip = ipaddress.ip_address(v)
    except ValueError:
        return v if _LOCAL_NAME.fullmatch(v) else ""
    return v if ip.version == 4 and ip.is_private and not (
        ip.is_loopback or ip.is_link_local or ip.is_unspecified) else ""


def _rigs(rows) -> List[dict]:
    out, seen = [], set()
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or r.get("device", "asiair") != "asiair":
            continue
        host = _host(r.get("host"))
        if host and host not in seen:
            seen.add(host)
            out.append({"id": _text(r.get("id")), "name": _text(r.get("name")), "scope": _text(r.get("scope")), "host": host, "device": "asiair"})
    return out[:MAX_RIGS]


def about(cfg, version: str, full: bool) -> dict:
    """This app's own answer. The rigs only for someone who may see the settings."""
    out = {"app": APP, "version": version, "set_up": bool(cfg and not cfg.problems()), "page": "/"}
    if full:
        out["rigs"] = [{"id": r.name, "name": r.name, "scope": r.scope, "host": r.host, "device": r.device}
                       for r in (cfg.rigs if cfg else []) if r.enabled and r.host]
    return out


def _get(addr: str, port: int, path: str):
    try:
        with urllib.request.urlopen(f"http://{addr}:{port}{path}", timeout=HTTP_TIMEOUT_S) as r:
            return json.loads(r.read(100_000))
    except (OSError, ValueError):
        return None


def ask(addr: str, port: int, get: Callable = _get) -> Optional[dict]:
    """The Astro Rig Monitor at this address, or None if it isn't one."""
    d = get(addr, port, "/api/suite")
    if isinstance(d, dict):
        if d.get("app") != MONITOR:
            return None
        return {"address": addr, "port": port, "version": _text(d.get("version"), 20),
                "set_up": d.get("set_up") is True, "rigs": _rigs(d.get("rigs"))}
    d = get(addr, port, "/api/relay")                      # before /api/suite: only with its relay on
    rows = [{"id": x.get("rig"), "name": x.get("rig"), "host": x.get("asiair")} for x in d
            if isinstance(x, dict) and isinstance(x.get("4400"), int)] if isinstance(d, list) else []
    rigs = _rigs(rows)
    return {"address": addr, "port": port, "version": "", "set_up": True, "rigs": rigs} if rigs else None


class Monitor:
    """find() -> the Astro Rig Monitor on the home network, or None; looks again at most every
    CACHE_S unless asked to look thoroughly."""

    def __init__(self, browse: Callable = None, scan: Callable = relay.scan, ask: Callable = ask,
                 now: Callable = time.monotonic):
        self.browse = browse or (lambda: relay.browse(any_monitor=True))
        self.scan, self.ask, self.now = scan, ask, now
        self._lock = threading.Lock()
        self._at: Optional[float] = None
        self._found: Optional[dict] = None

    def find(self, thorough: bool = False) -> Optional[dict]:
        with self._lock:
            if not thorough and self._at is not None and self.now() - self._at < CACHE_S:
                return self._found
            tried: set = set()
            known = [(self._found["address"], self._found["port"])] if self._found else []
            found = self._first(known + [relay.LOCAL], tried) or self._first(self.browse() or [], tried)
            if not found and thorough:
                found = self._first(self.scan(), tried)
            self._found, self._at = found, self.now()
            return found

    def _first(self, places: List[Tuple[str, int]], tried: set) -> Optional[dict]:
        for place in places:
            if place in tried:
                continue
            tried.add(place)
            found = self.ask(*place)
            if found:
                return found
        return None


def merge(found: List[dict], monitor: Optional[dict], ipv4: Callable = relay._ipv4) -> List[dict]:
    """The devices found on the network, with the monitor's names for them, then the ASIAIRs only the
    monitor knows (switched off just now, or on another part of the network)."""
    out = [dict(d) for d in found]
    by_host = {d["host"]: d for d in out}
    for r in (monitor or {}).get("rigs", []):
        d = by_host.get(r["host"]) or by_host.get(ipv4(r["host"]))
        if d is None:
            d = {"host": r["host"], "device": "asiair", "name": "", "away": True}
            out.append(d)
            by_host[r["host"]] = d
        elif d["device"] != "asiair":
            continue
        d["rig"], d["scope"] = r["name"] or r["scope"], r["scope"]
    return out

"""Finding Astro Rig Monitor's ASIAIR relay, for hearing when a plan ends.

An ASIAIR lets only two devices at a time onto its guiding and control ports (4400 and 4700),
usually the ASIAIR app and Astro Rig Monitor; a third is told "Exceed the maximum number of
connections" and turned away. So this app never connects to those ports itself overnight. When
Astro Rig Monitor (0.3.25 or later) runs on the home network with its relay on, it passes each
ASIAIR's guiding through its own place, and this app listens there instead.

The monitor announces itself by Bonjour (_arm._tcp, with relay=1 in its TXT record) and lists its
relays at GET /api/relay:
    [{"rig": "refractor", "asiair": "192.168.1.50", "4400": 14400, "4700": 14700}, ...]
It only answers computers on the home network. Everything here is stdlib: a one-shot mDNS query
and one small HTTP request, repeated every few minutes at most.

Bonjour answers don't always get through: Windows Firewall only lets Windows' own service receive
them, and a Docker container on a bridge network never sees them. So when Bonjour finds nothing,
this also tries the monitor's usual web port (8080) on every address of the home network, as
Find devices does (a second or two, only opening connections), at most every SCAN_S, and
remembers where it found one.
"""

import json
import logging
import socket
import struct
import threading
import time
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple

from . import mdns

log = logging.getLogger(__name__)

SERVICE = "_arm._tcp.local"
MDNS = ("224.0.0.251", 5353)
BROWSE_S = 1.5
HTTP_TIMEOUT_S = 3
CACHE_S = 300
SCAN_S = 3 * 3600                  # look round the network for a monitor at most this often
WEB_PORT = 8080                    # the monitor's default web port
LOCAL = ("127.0.0.1", WEB_PORT)    # on this computer


_name = mdns.read_name


def query() -> bytes:
    """An mDNS question for the monitor's service, asking for a unicast answer."""
    q = b"".join(bytes([len(p)]) + p.encode() for p in SERVICE.split(".")) + b"\0"
    return struct.pack(">6H", 0, 0, 1, 0, 0, 0) + q + struct.pack(">2H", 12, 0x8001)


def parse(buf: bytes) -> List[Tuple[int, Dict[str, str]]]:
    """The (port, TXT) of each Astro Rig Monitor in one mDNS answer."""
    _, _, qd, an, ns, ar = struct.unpack(">6H", buf[:12])
    i = 12
    for _ in range(qd):
        _, i = _name(buf, i)
        i += 4
    srv: Dict[str, int] = {}
    txt: Dict[str, Dict[str, str]] = {}
    for _ in range(an + ns + ar):
        name, i = _name(buf, i)
        rtype, _, _, rdlen = struct.unpack(">HHIH", buf[i:i + 10])
        i += 10
        data = buf[i:i + rdlen]
        if name.lower().endswith(SERVICE):
            if rtype == 33 and len(data) >= 6:                     # SRV: priority, weight, port
                srv[name.lower()] = struct.unpack(">H", data[4:6])[0]
            elif rtype == 16:                                     # TXT
                kv, j = {}, 0
                while j < len(data):
                    s = data[j + 1:j + 1 + data[j]].decode("utf-8", "replace")
                    j += 1 + data[j]
                    k, _, v = s.partition("=")
                    kv[k] = v
                txt[name.lower()] = kv
        i += rdlen
    return [(port, txt.get(name, {})) for name, port in srv.items()]


def browse(timeout: float = BROWSE_S, any_monitor: bool = False) -> List[Tuple[str, int]]:
    """(address, web port) of each Astro Rig Monitor with a relay that answers within timeout
    (any_monitor: with or without a relay)."""
    found = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.settimeout(0.2)
        s.sendto(query(), MDNS)
        end = time.time() + timeout
        while time.time() < end:
            try:
                buf, (addr, _) = s.recvfrom(9000)
            except socket.timeout:
                continue
            try:
                answers = parse(buf)
            except (ValueError, IndexError, struct.error):
                continue
            for port, kv in answers:
                if (any_monitor or kv.get("relay") == "1") and (addr, port) not in found:
                    found.append((addr, port))
    except OSError:
        pass
    finally:
        s.close()
    return found


def fetch(addr: str, port: int) -> List[dict]:
    """The monitor's relay list ([] if it has none or doesn't answer)."""
    try:
        with urllib.request.urlopen(f"http://{addr}:{port}/api/relay", timeout=HTTP_TIMEOUT_S) as r:
            data = json.loads(r.read(100_000))
    except (OSError, ValueError):
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def scan(port: int = WEB_PORT) -> List[Tuple[str, int]]:
    """(address, port) of each computer on the home network with that port open."""
    from . import discover
    me = discover.this_address()
    if not me:
        return []
    import ipaddress
    from concurrent.futures import ThreadPoolExecutor
    net = ipaddress.ip_network(f"{me}/24", strict=False)
    hosts = [str(h) for h in net.hosts() if str(h) != me]
    with ThreadPoolExecutor(64) as pool:
        open_ = pool.map(lambda h: discover.is_open(h, port), hosts)
        return [(h, port) for h, ok in zip(hosts, open_) if ok]


def _ipv4(host: str) -> str:
    try:
        return socket.gethostbyname(mdns.resolve(host))
    except (OSError, UnicodeError):
        return host


class Relays:
    """find(asiair host) -> (monitor address, relay port for 4400), or None. Looks again at most
    every CACHE_S; browse, scan and fetch are injectable for the tests."""

    def __init__(self, browse: Callable = browse, fetch: Callable = fetch, now: Callable = time.time,
                 scan: Callable = scan):
        self.browse, self.fetch, self.now, self.scan = browse, fetch, now, scan
        self._lock = threading.Lock()
        self._at = None
        self._scanned = None
        self._known: List[Tuple[str, int]] = []      # monitors found before (kept between looks)
        self._map: Dict[str, Tuple[str, int]] = {}
        self._web: Dict[str, Tuple[str, int]] = {}     # asiair -> the monitor's own web address

    def _ask(self, monitors, found, web=None) -> List[Tuple[str, int]]:
        answered = []
        for addr, port in monitors:
            for d in self.fetch(addr, port):
                if not isinstance(d, dict):
                    continue
                asiair, guide = d.get("asiair"), d.get("4400")
                if isinstance(asiair, str) and isinstance(guide, int):
                    if (addr, port) not in answered:
                        answered.append((addr, port))
                    found.setdefault(asiair, (addr, guide))
                    if web is not None:
                        web.setdefault(asiair, (addr, port, d.get("rig") if isinstance(d.get("rig"), str) else ""))
        return answered

    def refresh(self):
        found: Dict[str, Tuple[str, int]] = {}
        web: Dict[str, Tuple[str, int]] = {}
        monitors = list(self.browse() or [])
        for m in self._known + [LOCAL]:
            if m not in monitors:
                monitors.append(m)
        answered = self._ask(monitors, found, web)
        if not answered and (self._scanned is None or self.now() - self._scanned >= SCAN_S):
            self._scanned = self.now()
            answered = self._ask([m for m in self.scan() if m not in monitors], found, web)
            if answered:
                log.info("found Astro Rig Monitor's relay at %s", ", ".join(f"{a}:{p}" for a, p in answered))
        if answered:
            self._known = [m for m in answered if m != LOCAL]
        self._map, self._web = found, web

    def find(self, host: str) -> Optional[Tuple[str, int]]:
        with self._lock:
            if self._at is None or self.now() - self._at >= CACHE_S:
                self.refresh()
                self._at = self.now()
            return self._map.get(_ipv4(host)) or self._map.get(host)

    def monitor(self, host: str) -> Optional[Tuple[str, int, str]]:
        """(address, web port, its name for the rig) of the Astro Rig Monitor that relays this
        ASIAIR, or None."""
        if self.find(host) is None:
            return None
        with self._lock:
            return self._web.get(_ipv4(host)) or self._web.get(host)

    def forget(self):
        """Look again next time (after a relay refused or went away)."""
        with self._lock:
            self._at = None

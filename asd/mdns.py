"""Looking up .local names (2600air.local) when the system can't.

Macs, Windows and most Linux desktops answer .local names themselves. A Docker container, a bare
Linux server or a NAS often can't: there the name is asked for here instead, with one multicast
DNS question, the same way the device would be found by Bonjour. Stdlib only.
"""

import socket
import struct
import time
from typing import Dict, Optional, Tuple

MDNS = ("224.0.0.251", 5353)
WAIT_S = 1.5
CACHE_S = 300

_cache: Dict[str, Tuple[float, str]] = {}


def read_name(buf: bytes, i: int) -> Tuple[str, int]:
    """A DNS name at buf[i], following compression pointers. Returns (name, index after it)."""
    labels, end, hops = [], None, 0
    while True:
        n = buf[i]
        if n & 0xC0 == 0xC0:
            if end is None:
                end = i + 2
            i = ((n & 0x3F) << 8) | buf[i + 1]
            hops += 1
            if hops > 20:
                raise ValueError("DNS name loop")
            continue
        if n == 0:
            return ".".join(labels), (end if end is not None else i + 1)
        labels.append(buf[i + 1:i + 1 + n].decode("utf-8", "replace"))
        i += 1 + n


def question(name: str) -> bytes:
    """An mDNS question for name's IPv4 address, asking for a unicast answer."""
    q = b"".join(bytes([len(p)]) + p.encode() for p in name.rstrip(".").split(".")) + b"\0"
    return struct.pack(">6H", 0, 0, 1, 0, 0, 0) + q + struct.pack(">2H", 1, 0x8001)


def answer(buf: bytes, name: str) -> Optional[str]:
    """The IPv4 address for name in one mDNS reply, if it has one."""
    want = name.rstrip(".").lower()
    _, _, qd, an, ns, ar = struct.unpack(">6H", buf[:12])
    i = 12
    for _ in range(qd):
        _, i = read_name(buf, i)
        i += 4
    for _ in range(an + ns + ar):
        rname, i = read_name(buf, i)
        rtype, _, _, rdlen = struct.unpack(">HHIH", buf[i:i + 10])
        i += 10
        if rtype == 1 and rdlen == 4 and rname.rstrip(".").lower() == want:
            return socket.inet_ntoa(buf[i:i + 4])
        i += rdlen
    return None


def ask(name: str, timeout: float = WAIT_S) -> Optional[str]:
    """Ask the network for name's IPv4 address by multicast DNS."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.settimeout(0.2)
        s.sendto(question(name), MDNS)
        end = time.time() + timeout
        while time.time() < end:
            try:
                buf, _ = s.recvfrom(9000)
            except socket.timeout:
                continue
            try:
                addr = answer(buf, name)
            except (ValueError, IndexError, struct.error):
                continue
            if addr:
                return addr
    except OSError:
        pass
    finally:
        s.close()
    return None


def resolve(host: str) -> str:
    """host as an address to connect to. A .local name the system can't look up is asked for by
    multicast DNS; anything else, or a name nobody answers for, comes back unchanged."""
    if not host.lower().rstrip(".").endswith(".local"):
        return host
    try:
        return socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
    except (OSError, UnicodeError, IndexError):
        pass
    key = host.lower().rstrip(".")
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1]
    addr = ask(key)
    if addr:
        _cache[key] = (time.time(), addr)
        return addr
    return host

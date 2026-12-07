"""Find the ASIAIRs (and other imaging devices) on your home network, for the "Find" button.

ASIAIRs don't announce themselves (and every one calls itself the same), so this looks for them:
it tries every address on this computer's network (the usual home /24, 254 addresses) for file
sharing (445), then, on the few that have it, for an ASIAIR's guiding port (4400) or the
Seestar's control port (4700), and asks the router for the device's name (StellarMate,
Astroberry and StellaVita are known by name). It only opens and closes connections: nothing is
sent to any device and nothing on it changes. A few seconds in all.
"""

import ipaddress
import os
import socket
from concurrent.futures import ThreadPoolExecutor
import re
from typing import List, Optional

GUIDING, SMB, SEESTAR = 4400, 445, 4700
TIMEOUT_S = 0.8


def this_address() -> Optional[str]:
    """This computer's address on the home network (the one its default route uses)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.255.255", 9))      # UDP connect sends nothing; it just picks the route
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def is_open(host: str, port: int, timeout: float = TIMEOUT_S) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def looks_like_asiair(host: str) -> bool:
    return is_open(host, GUIDING) and is_open(host, SMB)


def name_of(host: str) -> str:
    """The device's name as the router knows it ("" if it doesn't say)."""
    try:
        name = socket.gethostbyaddr(host)[0]
    except (OSError, UnicodeError):
        return ""
    return "" if name == host else name.split(".")[0]


_BY_NAME = [(re.compile(r"seestar|^s[35]0[-_]", re.I), "seestar"),
            (re.compile(r"stellarmate|astroberry|kstars|ekos", re.I), "ekos"),
            (re.compile(r"stellavita|touptek", re.I), "stellavita"),
            (re.compile(r"asiair", re.I), "asiair")]


def identify(host: str) -> Optional[dict]:
    """What a device with file sharing is, or None if it doesn't look like an imaging device
    (a PC or a NAS, say)."""
    name = name_of(host)
    for pattern, device in _BY_NAME:
        if name and pattern.search(name):
            return {"host": host, "device": device, "name": name}
    if is_open(host, GUIDING):
        return {"host": host, "device": "asiair", "name": name}
    if is_open(host, SEESTAR):
        return {"host": host, "device": "seestar", "name": name}
    return None


def find(address: Optional[str] = None) -> dict:
    address = address or this_address()
    if not address:
        return {"ok": False, "error": "This computer doesn't seem to be on a network."}
    ip = ipaddress.ip_address(address)
    if not ip.is_private or ip.is_loopback:
        return {"ok": False, "error": f"This computer's address ({address}) isn't a home network one, "
                                      "so there's nothing to look through. Type the device's address."}
    net = ipaddress.ip_network(f"{address}/24", strict=False)
    hosts = [str(h) for h in net.hosts() if str(h) != address]
    with ThreadPoolExecutor(max_workers=64) as pool:
        sharing = [h for h, yes in zip(hosts, pool.map(lambda h: is_open(h, SMB), hosts)) if yes]
        found: List[dict] = [d for d in pool.map(identify, sharing) if d]
    out = {"ok": True, "network": str(net), "found": found}
    if not found and os.environ.get("ASD_CONTAINER") == "1":
        out["hint"] = ("Inside Docker it may only see Docker's own network. Type the ASIAIR's address, "
                       "or run the container with the host's network.")
    return out

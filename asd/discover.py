"""Find the ASIAIRs on your home network, for the "Find ASIAIRs" button.

ASIAIRs don't announce themselves (and every one calls itself the same), so this looks for them:
it tries every address on this computer's network (the usual home /24, 254 addresses) for the
two things an ASIAIR always has open: its guiding port (4400) and file sharing (445). It only
opens and closes a connection: nothing is sent to the ASIAIR and nothing on it changes. A few
seconds in all.
"""

import ipaddress
import os
import socket
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional

GUIDING, SMB = 4400, 445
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


def find(address: Optional[str] = None) -> dict:
    address = address or this_address()
    if not address:
        return {"ok": False, "error": "This computer doesn't seem to be on a network."}
    ip = ipaddress.ip_address(address)
    if not ip.is_private or ip.is_loopback:
        return {"ok": False, "error": f"This computer's address ({address}) isn't a home network one, "
                                      "so there's nothing to look through. Type the ASIAIR's address."}
    net = ipaddress.ip_network(f"{address}/24", strict=False)
    hosts = [str(h) for h in net.hosts() if str(h) != address]
    with ThreadPoolExecutor(max_workers=64) as pool:
        found: List[str] = [h for h, yes in zip(hosts, pool.map(looks_like_asiair, hosts)) if yes]
    out = {"ok": True, "network": str(net), "found": found}
    if not found and os.environ.get("ASD_CONTAINER") == "1":
        out["hint"] = ("Inside Docker it may only see Docker's own network. Type the ASIAIR's address, "
                       "or run the container with the host's network.")
    return out

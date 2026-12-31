"""Reading frames from an ASIAIR (or another device: see devices.py, which decides which files count).

Three kinds of source, with the same few methods:
  SmbSource     talks to the ASIAIR's network share directly (SMB, the same as Windows file
                sharing), with the smbprotocol package. Nothing is mounted, so it works the
                same on Mac, Windows and Linux, needs no admin rights, and is read-only by
                design: files are only ever opened for reading.
  FolderSource  reads a folder: a share the computer has already mounted, a USB drive taken
                out of the ASIAIR, or the fake ASIAIRs in the tests.
  StcSource     asks a Star Tracker Controller for the photos its camera took. They're on the
                camera's own card; the controller hands them over one at a time and deletes nothing.
"""

import http.client
import json
import logging
import os
import shutil
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import BinaryIO, Dict, Iterator, List, Optional, Tuple

from .config import Rig
from . import devices, mdns
from .frames import safe_name

SMB_PORT = 445
log = logging.getLogger(__name__)


_NTLM_PATCHED = False


def _smbclient():
    """The smbclient module, set up for this system.

    On Windows, pyspnego hands NTLM to Windows' own SSPI, which refuses a guest login with no
    password ("The credentials supplied to the package were not recognized"), so an ASIAIR's
    share can't be opened. pyspnego's built-in NTLM, which Mac and Linux use anyway, works, so
    use it there too. It's only ever this app's own logins to the devices."""
    global _NTLM_PATCHED
    import smbclient
    if os.name == "nt" and not _NTLM_PATCHED:
        import spnego
        original = spnego.client

        def client(*args, **kwargs):
            if kwargs.get("protocol") == "ntlm":
                kwargs["options"] = (kwargs.get("options") or spnego.NegotiateOptions.none) \
                    | spnego.NegotiateOptions.use_ntlm
            return original(*args, **kwargs)

        spnego.client = client
        _NTLM_PATCHED = True
    return smbclient


class NotConfigured(Exception):
    pass


class Offline(Exception):
    """Nothing answers at the address: the rig is switched off (normal on a night off)."""


class OpenFailed(Exception):
    """The rig answers but its share couldn't be read."""


Entry = Tuple[str, int, float]     # relative path with / separators, size in bytes (-1: not known), modification time


def host_online(host: str, timeout: float = 3.0, port: int = SMB_PORT) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class FolderSource:
    def __init__(self, root: str, device: str = "asiair", folder: str = ""):
        self.root = os.path.join(root, *folder.split("/")) if folder else root
        self.label = self.root
        self.kind = devices.get(device).kind

    def walk(self, keep=None) -> Iterator[Entry]:
        keep = keep or self.kind
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                if fn.startswith("."):
                    continue
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, self.root).replace(os.sep, "/")
                if not keep(rel):
                    continue
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                yield rel, st.st_size, st.st_mtime

    def open(self, rel: str) -> BinaryIO:
        return open(os.path.join(self.root, *rel.split("/")), "rb")

    def mtime(self, rel: str) -> Optional[float]:
        try:
            return os.stat(os.path.join(self.root, *rel.split("/"))).st_mtime
        except OSError:
            return None

    def free_bytes(self) -> Optional[int]:
        try:
            return shutil.disk_usage(self.root).free
        except OSError:
            return None

    def close(self):
        pass


class SmbSource:
    def __init__(self, rig: Rig, timeout: float = 15, address: str = ""):
        try:
            smbclient = _smbclient()
        except ImportError:
            raise OpenFailed("the smbprotocol package isn't installed (pip install smbprotocol)")
        self._smb = smbclient
        # address: rig.host already looked up (a .local name the system can't resolve, see mdns)
        self.host, self.share = address or rig.host, rig.share
        self.root = f"\\\\{self.host}\\{rig.share}" + ("\\" + rig.folder.replace("/", "\\") if rig.folder else "")
        self.label = f"//{rig.host}/{rig.share}" + (f"/{rig.folder}" if rig.folder else "")
        self.kind = devices.get(rig.device).kind
        user = rig.username or "guest"
        try:
            # A guest session has no signing key, so SMB 3's check of the negotiated dialect
            # (secure negotiate) can't be done and smbprotocol would refuse the share. Only for guests.
            smbclient.ClientConfig(require_secure_negotiate=bool(rig.username))
        except TypeError:           # older smbprotocol without the option
            pass
        try:
            try:
                # ASIAIRs share as guest, and guest sessions can't sign messages.
                smbclient.register_session(self.host, username=user, password=rig.password,
                                           connection_timeout=timeout, auth_protocol="ntlm",
                                           require_signing=bool(rig.username))
            except TypeError:       # older smbprotocol without require_signing
                smbclient.register_session(self.host, username=user, password=rig.password,
                                           connection_timeout=timeout, auth_protocol="ntlm")
            smbclient.listdir(self.root)
        except Exception as e:      # smbprotocol raises many kinds; all mean "couldn't read it"
            raise OpenFailed(_smb_reason(e))

    def _path(self, rel: str) -> str:
        return self.root + "\\" + rel.replace("/", "\\")

    def walk(self, keep=None) -> Iterator[Entry]:
        keep = keep or self.kind
        stack = [""]
        while stack:
            rel_dir = stack.pop()
            path = self.root + ("\\" + rel_dir.replace("/", "\\") if rel_dir else "")
            for e in self._smb.scandir(path):
                if e.name.startswith("."):
                    continue
                rel = f"{rel_dir}/{e.name}" if rel_dir else e.name
                if e.is_dir():
                    stack.append(rel)
                elif keep(rel):
                    st = e.stat()
                    yield rel, st.st_size, st.st_mtime

    def open(self, rel: str) -> BinaryIO:
        return self._smb.open_file(self._path(rel), mode="rb")

    def mtime(self, rel: str) -> Optional[float]:
        try:
            return self._smb.stat(self._path(rel)).st_mtime
        except Exception:
            return None

    def free_bytes(self) -> Optional[int]:
        try:
            from smbclient._os import stat_volume
            return int(stat_volume(self.root).caller_available_size)
        except Exception:
            return None

    def close(self):
        try:
            self._smb.delete_session(self.host)
        except Exception:
            pass


class StcSource:
    """A Star Tracker Controller: GET /frames lists the photos from its imaging runs, and
    GET /file?folder=&name= fetches one. Paths here are made up as kind/target/folder/name, so
    that devices.StarTracker can answer from the path alone, like every other device."""

    LIST_S, FILE_S = 20, 300         # a RAW takes several seconds off a camera before the first byte arrives

    def __init__(self, rig: Rig, address: str, port: int = 80):
        self.base = f"http://{address}" + (f":{port}" if port != 80 else "")
        self.label = f"{rig.host} (the camera's card)"
        self.kind = devices.get(rig.device).kind
        self.busy = False            # a run is going: its next photos are still to come
        self.away = ""               # why its photos can't be fetched just now, though they can be listed
        self._files: Dict[str, Tuple[str, str, float]] = {}
        self._list()

    def _get(self, path: str, timeout: float):
        # Straight to the device: a proxy set on this computer can't reach it
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(self.base + path, timeout=timeout)

    def _list(self) -> List[Entry]:
        try:
            with self._get("/frames", self.LIST_S) as r:
                got = json.load(r)
            frames, camera = got["frames"], got.get("camera", True)
            self.busy = bool(got.get("busy"))
            self.away = "" if camera else "its camera isn't connected: switch the camera on and check its USB cable"
            out, files = [], {}
            for f in frames:
                folder, name = str(f["folder"]), str(f["name"])
                size, when = int(f.get("size") or 0), float(f.get("time") or 0)
                if when <= 0 or name.startswith(".") or "/" in name or "\\" in name:
                    log.warning("%s: left out %s (no time)", self.label, name)
                    continue
                rel = "/".join([str(f.get("kind") or "light").lower(), safe_name(str(f.get("target") or "")),
                                *[p for p in folder.split("/") if p], name])
                files[rel] = (folder, name, when)
                out.append((rel, size if size > 0 else -1, when))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise OpenFailed("its software is too old to share its photos: update the Star Tracker Controller")
            raise OpenFailed(f"it answered with error {e.code}")
        except (OSError, http.client.HTTPException) as e:
            raise OpenFailed(f"it stopped answering ({e})")
        except (ValueError, KeyError, TypeError, AttributeError):
            raise OpenFailed("it doesn't answer like a Star Tracker Controller (check the address)")
        if files and camera and not self.busy:           # asking the camera would hold up a run
            there = self._on_card()
            if there is not None:
                out = [e for e in out if files[e[0]][:2] in there]
        self._files = files
        return out

    def _on_card(self) -> Optional[set]:
        """What the card holds now: the list of photos remembers ones deleted since. None if it can't say."""
        try:
            with self._get("/files", 60) as r:
                return {(str(f["folder"]), str(f["name"])) for f in json.load(r)["files"]}
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as e:
            log.info("%s: couldn't list the card: %s", self.label, e)
            return None

    def walk(self, keep=None) -> Iterator[Entry]:
        keep = keep or self.kind
        for e in self._list():
            if keep(e[0]):
                yield e

    def open(self, rel: str) -> BinaryIO:
        folder, name, _ = self._files[rel]
        return self._get("/file?" + urllib.parse.urlencode({"folder": folder, "name": name}), self.FILE_S)

    def mtime(self, rel: str) -> Optional[float]:
        return self._files[rel][2]

    def free_bytes(self) -> Optional[int]:
        return None

    def close(self):
        pass


def listing(rig: Rig, limit: int = 20000) -> str:
    """Every file on the device (names, sizes and dates only; nothing is read from inside a file),
    with what each device type would make of it: for "Send a folder listing", so the frame rules
    for a device can be checked against a real one."""
    import datetime as _dt
    src = open_source(rig)
    try:
        rows = []
        for rel, size, mtime in src.walk(keep=lambda rel: True):
            rows.append((rel, size, mtime))
            if len(rows) >= limit:
                break
    finally:
        src.close()
    rows.sort()
    from . import __version__
    out = [f"Astro Session Downloader {__version__}: folder listing of {src.label}",
           f"Device type set: {rig.device}. Files: {len(rows)}" + (" (stopped at the limit)" if len(rows) >= limit else ""),
           "Columns: size, date, path; then, for frames, what each device type makes of it (kind target filter).",
           ""]
    for rel, size, mtime in rows:
        when = _dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
        line = f"{size:>12} {when}  {rel}"
        if rel.lower().endswith((".fit", ".fits")):
            seen = []
            for key, dev in devices.DEVICES.items():
                k = dev.kind(rel)
                seen.append(f"{key}={k + ':' + dev.target(rel) + (':' + dev.filter(rel) if dev.filter(rel) else '') if k else '-'}")
            line += "    [" + " ".join(seen) + "]"
        out.append(line)
    return "\n".join(out) + "\n"


def _smb_reason(e: Exception) -> str:
    text = str(e) or e.__class__.__name__
    if "OBJECT_NAME_NOT_FOUND" in text or "OBJECT_PATH_NOT_FOUND" in text:
        return "no folder with that name in the share (check the folder under More)"
    if "BAD_NETWORK_NAME" in text:
        return "no share with that name (use Find shares)"
    if "authenticated as a guest" in text:
        # Samba and many NAS boxes quietly turn a login they don't accept into a guest login
        return ("it only let you in as a guest, which usually means the username or password is wrong "
                "(or there's no account with that name)")
    if "LOGON_FAILURE" in text or "ACCESS_DENIED" in text:
        return "it refused the login (check the username and password)"
    return text.splitlines()[0][:200]


def open_source(rig: Rig):
    """Raises NotConfigured, Offline or OpenFailed."""
    if devices.get(rig.device).http:
        if not rig.host:
            raise NotConfigured("no address")
        host, _, port = rig.host.removeprefix("http://").rstrip("/").partition(":")
        port = int(port) if port.isdigit() else 80
        address = mdns.resolve(host)
        if not host_online(address, port=port):
            raise Offline(rig.host)
        return StcSource(rig, address, port)
    if rig.path:
        if not os.path.isdir(rig.path):
            # A mounted share disappears when the ASIAIR is off.
            raise Offline(f"folder not found: {rig.path}")
        return FolderSource(rig.path, rig.device, rig.folder)
    if not (rig.host and rig.share):
        raise NotConfigured("no address or share")
    address = mdns.resolve(rig.host)
    if not host_online(address):
        raise Offline(rig.host)
    return SmbSource(rig, address=address)


def list_shares(host: str, username: str = "", password: str = "", device: str = "asiair") -> List[str]:
    """The disk shares a device offers, for the settings page's "Find shares".

    For a guest share, asks the operating system's own tool first (smbutil on Mac, net view on
    Windows, smbclient on Linux when installed). Then, and always with a login, tries the usual
    share names for the device (logging in, but opening nothing)."""
    host = mdns.resolve(host)
    if not host_online(host):
        raise Offline(host)
    if not username:
        for tool in (_shares_smbutil, _shares_netview, _shares_smbclient):
            names = [n for n in tool(host) if not n.endswith("$")]     # print$ and other system shares
            if names:
                return names
    names = list(devices.get(device).shares) + [n for n in CANDIDATE_SHARES if n not in devices.get(device).shares]
    return _shares_by_trying(host, username or "guest", password, names)


def _run(cmd: List[str]) -> Optional[str]:
    import subprocess
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))   # no console flash on Windows
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def parse_smbutil(out: str) -> List[str]:
    """macOS `smbutil view`: a header, a dashed line, then "name   Disk   comment" rows."""
    names = []
    for line in out.splitlines()[2:]:
        cols = [c for c in line.split("  ") if c.strip()]
        if len(cols) >= 2 and cols[1].strip() == "Disk":
            names.append(cols[0].strip())
    return names


def parse_netview(out: str) -> List[str]:
    """Windows `net view \\\\host /all`: rows of "name   Disk   comment"."""
    names = []
    for line in out.splitlines():
        cols = [c for c in line.split("  ") if c.strip()]
        if len(cols) >= 2 and cols[1].strip() == "Disk":
            names.append(cols[0].strip())
    return names


def parse_smbclient(out: str) -> List[str]:
    """Linux `smbclient -L host -N -g`: "Disk|name|comment" rows."""
    return [l.split("|")[1] for l in out.splitlines() if l.startswith("Disk|") and l.count("|") >= 2]


def _shares_smbutil(host: str) -> List[str]:
    if not os.path.exists("/usr/bin/smbutil"):
        return []
    out = _run(["/usr/bin/smbutil", "view", "-G", "-N", f"//guest@{host}"])
    return parse_smbutil(out) if out else []


def _shares_netview(host: str) -> List[str]:
    if os.name != "nt":
        return []
    out = _run(["net", "view", f"\\\\{host}", "/all"])
    return parse_netview(out) if out else []


def _shares_smbclient(host: str) -> List[str]:
    if not shutil.which("smbclient"):
        return []
    out = _run(["smbclient", "-L", host, "-N", "-g"])
    return parse_smbclient(out) if out else []


def _shares_by_trying(host: str, user: str, password: str, names: List[str]) -> List[str]:
    try:
        smbclient = _smbclient()
    except ImportError:
        raise OpenFailed("the smbprotocol package isn't installed (pip install smbprotocol)")
    try:
        smbclient.ClientConfig(require_secure_negotiate=user != "guest")    # see SmbSource
    except TypeError:
        pass
    try:
        try:
            smbclient.register_session(host, username=user, password=password, auth_protocol="ntlm",
                                       require_signing=user != "guest")
        except TypeError:
            smbclient.register_session(host, username=user, password=password, auth_protocol="ntlm")
    except Exception as e:
        raise OpenFailed(_smb_reason(e))
    found = []
    for name in names:
        try:
            smbclient.listdir(f"\\\\{host}\\{name}")
            found.append(name)
        except Exception:
            pass
    try:
        smbclient.delete_session(host)
    except Exception:
        pass
    return found


# Share names to try when no listing tool is available. "EMMC Images" is the ASIAIR's built-in
# storage (confirmed on an ASIAIR mini and a 2600MC Air); the others are guesses for a USB drive or card.
CANDIDATE_SHARES = ["EMMC Images", "Udisk Images", "TF Images", "SD Images", "Images"]

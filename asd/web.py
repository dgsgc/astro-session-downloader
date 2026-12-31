"""The settings and status page: http://localhost:8090

The whole page is for this computer (or everyone, with [web] changes_from_lan). Changing anything
only works from the page itself (a token in the page, and the Origin header checked), so another
website can't make your browser change it.

With [web] host "0.0.0.0" ("Let other devices on this network see the status page"), a phone at
home gets a different, view-only page: view.html, fed by App.view(), which lists what it may show.
Everything else (settings, logs, folders, addresses, frames) is refused to it.

Whoever may see what, the page only answers to its own address (own_name): otherwise a website could
point its name at this computer and use the page through a browser at home.
"""

import dataclasses
import datetime as _dt
import ipaddress
import json
import logging
import os
import platform
import re
import secrets
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from . import __version__
from . import config as config_mod
from . import devices, discover, engine, notify, sources, suite
from .service import Service, due

log = logging.getLogger(__name__)
STATIC = os.path.join(os.path.dirname(__file__), "web_static")
LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
LOCAL_NAMES = {"localhost", "127.0.0.1", "::1"}


def lan_changes_env() -> bool:
    """ASD_CHANGES_FROM_LAN=1: changes from other computers too, whatever the settings file says.
    The Docker image sets it: there every request comes through Docker's network, never from
    this computer's own loopback."""
    return os.environ.get("ASD_CHANGES_FROM_LAN") == "1"


MASK = "••••••"
SHARED = "/frames"                  # where the Docker image expects the NAS share


VIEW_PATHS = {"/", "/index.html", "/view", "/api/view", "/api/suite", "/icon.svg"}


def _bare(host: str) -> str:
    """host or host:port, without the port."""
    host = host.strip().lower()
    return host[1:host.find("]")] if host.startswith("[") else host.rsplit(":", 1)[0].rstrip(".")


def _host_name(h) -> str:
    """The name or address the visitor typed, without the port."""
    return _bare(h.headers.get("Host", ""))


def allowed_hosts() -> set:
    """ASD_ALLOWED_HOSTS: other names the page answers to, such as a reverse proxy's, separated by
    commas. A whole address (https://asd.example.com/) works too."""
    names = os.environ.get("ASD_ALLOWED_HOSTS", "").replace(",", " ").split()
    return {_bare(n.split("://", 1)[-1].split("/", 1)[0]) for n in names} - {""}


def _at_home(ip) -> bool:
    """An address on a home network (or this computer), never one out on the internet."""
    return ip.is_loopback or ip.is_link_local or (
        ip.version == 4 and any(ip in n for n in HOME_NETS)) or (ip.version == 6 and ip in HOME_NET6)


HOME_NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
HOME_NET6 = ipaddress.ip_network("fc00::/7")


# Endings only a home network's own router or devices hand out: nobody can register a website under them.
HOME_ENDINGS = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain", ".fritz.box")


def own_name(name: str) -> bool:
    """Whether a website couldn't have pointed this name here: an IP address, a plain name (nas), a
    home network's name (nas.local), this computer's full name, or one in ASD_ALLOWED_HOSTS. A
    container can't tell what its NAS is called, so any such name will do."""
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return ("." not in name or name.endswith(HOME_ENDINGS) or name == socket.gethostname().lower()
                or name in allowed_hosts())


class App:
    def __init__(self, service: Service):
        self.svc = service
        self.job = GradeJob()
        self.token = secrets.token_urlsafe(24)
        self.page: Optional["Page"] = None      # what serves it (set by serve)
        self.monitor = suite.Monitor()          # Astro Rig Monitor, if there's one at home

    # --- who may change things ------------------------------------------------------------

    def everyone(self) -> bool:
        """Whether other computers may use the whole page, settings included."""
        cfg = self.svc.cfg
        return bool(cfg and cfg.web.changes_from_lan) or lan_changes_env()

    def access(self, h) -> str:
        """What this visitor may see: "full", "view" (the status page only) or "" (nothing)."""
        name = _host_name(h)
        if not own_name(name):
            return ""
        if self.everyone():
            return "full"
        try:
            ip = ipaddress.ip_address(h.client_address[0])
            ip = getattr(ip, "ipv4_mapped", None) or ip
        except ValueError:
            return ""
        if ip.is_loopback and name in LOCAL_NAMES:
            return "full"
        if self.page and self.page.shared() and _at_home(ip):
            return "view"
        return ""

    def refuse(self, h, post: bool) -> Optional[str]:
        if not post:
            return None
        if not own_name(_host_name(h)):
            return self.wrong_name(h)
        if not self.everyone():
            if h.client_address[0] not in LOOPBACK:
                return "Changes only work on the computer the downloader runs on."
            if _host_name(h) not in LOCAL_NAMES:
                return "Open the page as http://localhost:<port> to make changes."
        if not secrets.compare_digest(h.headers.get("X-ASD-Token", ""), self.token):
            return "Reload the page and try again."
        origin = h.headers.get("Origin")
        if origin and not self._from_page(origin, h.headers.get("Host", "")):
            return ("Changes are only accepted from the page itself. Behind a reverse proxy, add its name to "
                    "ASD_ALLOWED_HOSTS.")
        return None

    @staticmethod
    def _from_page(origin: str, host: str) -> bool:
        """Sent by the page itself. A reverse proxy may add https and may change the Host it passes on,
        so a name in ASD_ALLOWED_HOSTS counts too."""
        scheme, _, site = origin.lower().partition("://")
        return scheme in ("http", "https") and (site == host.lower() or _bare(site) in allowed_hosts())

    def wrong_name(self, h) -> str:
        return (f"This page doesn't answer to the name {_host_name(h) or '(none)'}. Open it by its IP address or its "
                "name on your home network, or add this name to ASD_ALLOWED_HOSTS (see the Docker guide).")

    # --- answers ------------------------------------------------------------------------------

    def state(self) -> dict:
        svc = self.svc
        cfg = svc.cfg or config_mod.Config()
        d = config_mod.to_dict(cfg)
        for r in d["rig"]:
            if r.get("password"):
                r["password"] = MASK
        last = svc.last()
        return {
            "version": __version__,
            "system": platform.system(),
            "container": os.environ.get("ASD_CONTAINER") == "1",
            # Nothing saved and nothing ever run: the page shows the three-step setup instead of the tabs.
            "first_run": not os.path.exists(svc.config_path) and not svc.config_error and not last,
            "config_path": svc.config_path,
            "config": d,
            "config_error": svc.config_error,
            "problems": cfg.problems(),
            "running": svc.running(),
            "check_running": bool(svc.current and svc.current.check),
            "progress": svc.progress_text,
            "last": last,
            "history": svc.history()[:30],
            "due_now": due(cfg, last, _dt.datetime.now()) if not cfg.problems() else False,
            "tonight": svc.tonight(),
            "update": svc.updates.available if cfg.notify.check_updates else None,
            "devices": [d.info() for d in devices.DEVICES.values()],
            "phone": self.page.phone() if self.page else None,
            "alert": svc.alerts.waiting,            # for the Mac app to show (alerts.py)
        }

    def results(self, query: str) -> dict:
        """One download for the results page: how it went, and which graded folders it brought."""
        run = self.svc.find_run((urllib.parse.parse_qs(query).get("run") or [""])[0])
        if not run:
            return {"run": None}
        folders = run.get("graded_folders")
        if folders is None:                 # saved by a version before this page: the folders with new frames
            folders = [p["folder"] for p in run.get("plan") or [] if p.get("new")] if run.get("graded") else []
        return {"run": {
            "result": run.get("result", ""), "lines": run.get("lines") or [], "stopped": bool(run.get("stopped")),
            "finished_epoch": run.get("finished_epoch", 0), "copied": run.get("copied", 0),
            "already": run.get("already", 0), "size": engine.human(run.get("bytes_copied") or 0),
            "failed": run.get("failed", 0), "conflicts": run.get("conflicts", 0),
            "drive_free": engine.human(run["free_bytes"]) if run.get("free_bytes") is not None else "",
            "low_space": run.get("low_space") or [], "graded": run.get("graded", 0),
            "keys": ["d:" + f for f in folders],
            "rigs": [{"name": r.get("name", ""), "state": r.get("state", ""), "note": r.get("note", ""),
                      "copied": r.get("copied", 0), "targets": r.get("targets") or {},
                      "free": engine.human(r["free_bytes"]) if r.get("free_bytes") is not None else ""}
                     for r in run.get("rigs") or []]},
            "grading_on": bool(self.svc.cfg and self.svc.cfg.copy.grade)}

    def view(self) -> dict:
        """What a phone may see. Built up from nothing, so a new setting or message can't slip in:
        no passwords, alert links, location, addresses, folders, file names or logs."""
        svc = self.svc
        cfg = svc.cfg or config_mod.Config()
        last, tonight, s = svc.last(), svc.tonight(), cfg.schedule
        m = re.match(r"Copied (\d+) of (\d+)$", svc.progress_text or "")
        return {
            "set_up": not cfg.problems() and not svc.config_error,
            "running": svc.running(),
            "checking": bool(svc.current and svc.current.check),
            "done": int(m[1]) if m else None,
            "total": int(m[2]) if m else None,
            "at": s.at if s.enabled else "",
            "last": last and {
                "result": last.get("result", ""), "title": last.get("title", ""),
                "finished_epoch": last.get("finished_epoch", 0), "copied": last.get("copied", 0),
                "size": engine.human(last.get("bytes_copied") or 0),
                "failed": last.get("failed", 0), "conflicts": last.get("conflicts", 0),
                "to_check": len(last.get("flagged") or []),
                "drive_free": engine.human(last["free_bytes"]) if last.get("free_bytes") is not None else "",
                "rigs": [{"name": r.get("name", ""), "state": r.get("state", ""), "copied": r.get("copied", 0),
                          "targets": r.get("targets") or {}, "low": r.get("name") in (last.get("low_space") or []),
                          "free": engine.human(r["free_bytes"]) if r.get("free_bytes") is not None else ""}
                         for r in last.get("rigs") or []]},
            "history": [{"result": x.get("result", ""), "finished_epoch": x.get("finished_epoch", 0),
                         "copied": x.get("copied", 0)} for x in svc.history()[:14]],
            "tonight": [{"name": n, "online": bool(r.get("online")), "last_change": r.get("last_change"),
                         "plan_ended": (r.get("plan") or {}).get("plan_ended")}
                        for n, r in tonight["rigs"].items()] if s.enabled and s.early else [],
        }

    def save(self, body: dict) -> dict:
        new = body.get("config") or {}
        old = self.svc.cfg or config_mod.Config()
        old_pw = {r.name: r.password for r in old.rigs}
        for r in new.get("rig", []):
            if r.get("password") == MASK:
                r["password"] = old_pw.get(r.get("name"), "")
        cfg = config_mod.from_dict(new, self.svc.config_path)
        os.makedirs(os.path.dirname(self.svc.config_path) or ".", exist_ok=True)
        config_mod.save(cfg, self.svc.config_path)
        self.svc.reload()
        if self.page:
            self.page.follow()
        return {"ok": True, "problems": cfg.problems()}

    # --- alongside Astro Rig Monitor (suite.py) ---------------------------------------------------

    def find_devices(self) -> dict:
        """The imaging devices on the network, and any ASIAIRs Astro Rig Monitor already has."""
        with ThreadPoolExecutor(max_workers=1) as pool:
            looking = pool.submit(self.monitor.find, True)
            out = discover.find()
            monitor = looking.result()
        rows = suite.merge(out.get("found") or [], monitor)
        if rows:
            out = {**out, "ok": True, "found": rows}
        out["monitor"] = bool(monitor and monitor["rigs"])
        return out

    def companion(self) -> dict:
        """Where Astro Rig Monitor's page is, for the link under the status."""
        m = self.monitor.find()
        return {"found": bool(m), "address": m["address"] if m else "", "port": m["port"] if m else 0}

    # --- the three-step first setup -------------------------------------------------------------

    def first_look(self, body: dict) -> dict:
        """What the newest night on each device holds, from settings not saved yet. Copies nothing."""
        cfg = config_mod.from_dict(body.get("config") or {}, self.svc.config_path)
        if cfg.problems():
            raise ValueError(" ".join(cfg.problems()))
        if self.svc.running():
            raise engine.Busy("a download is already running")
        res = engine.Run(cfg, self.svc.state_dir, check=True, latest=True, **self.svc.run_opts).run()
        # A device with nothing to show (off, or empty) starts from last night, so that its older
        # frames don't all arrive by surprise the first time it answers.
        last_night = (self.svc.clock() - _dt.timedelta(hours=24)).date().isoformat()
        return {"ok": res.result == "check", "lines": res.lines, "short": res.short,
                "need": engine.human(res.need_bytes), "free": engine.human(res.free_bytes),
                "rigs": [{"name": r.name, "state": r.state, "note": r.note, "night": r.since,
                          "since": r.since or last_night, "targets": r.targets,
                          "new": sum(r.targets.values()), "size": engine.human(r.new_bytes),
                          "older": r.older, "older_bytes": r.older_bytes} for r in res.rigs]}

    def first_copy(self, body: dict) -> dict:
        """Save the settings and start copying straight away."""
        self.svc.paused = True              # the morning schedule mustn't start its own run in between
        try:
            out = self.save(body)
            if not out["problems"]:
                self.svc.start_run(first=True)
            return out
        finally:
            self.svc.paused = False

    def older_nights(self) -> dict:
        """Copy what the first setup left on the devices too."""
        cfg = self.svc.cfg
        if cfg is None or self.svc.config_error:
            raise ValueError("The settings file has a problem.")
        if self.svc.running():
            raise engine.Busy("a download is already running")
        d = config_mod.to_dict(cfg)
        for r in d["rig"]:
            r["since"] = ""
        return self.first_copy({"config": d})

    def folders(self) -> dict:
        """In a container: the folders shared with it, to pick from (there's no folder chooser)."""
        if os.environ.get("ASD_CONTAINER") != "1" or not os.path.isdir(SHARED):
            return {"folders": []}
        subs = []
        try:
            subs = sorted(e.path for e in os.scandir(SHARED)
                          if e.is_dir() and not e.name.startswith((".", "@", "#")))
        except OSError:
            pass
        return {"folders": [SHARED] + subs[:40]}

    def check_folder(self, body: dict) -> dict:
        path = os.path.expanduser(str(body.get("path") or ""))
        vol = os.path.expanduser(str(body.get("volume") or ""))
        out = {"path": path, "exists": os.path.isdir(path)}
        if out["exists"]:
            try:
                out["free"] = engine.human(shutil.disk_usage(path).free)
            except OSError:
                pass
        if vol:
            out["volume_connected"] = os.path.ismount(vol)
        else:
            # Suggest the drive when the folder is on an external one.
            p = os.path.realpath(path) if out["exists"] else ""
            while p and p != os.path.dirname(p):
                if os.path.ismount(p) and p != "/" and not p.startswith("/System"):
                    out["suggest_volume"] = p
                    break
                p = os.path.dirname(p)
        return out

    def find_shares(self, body: dict) -> dict:
        host = str(body.get("host") or "").strip()
        if not host:
            raise ValueError("Enter the device's address first.")
        password = body.get("password") or ""
        if password == MASK:            # the page never sees a saved password: use the saved one
            saved = next((r for r in (self.svc.cfg.rigs if self.svc.cfg else []) if r.host == host), None)
            password = saved.password if saved else ""
        try:
            names = sources.list_shares(host, body.get("username") or "", password,
                                        str(body.get("device") or "asiair"))
        except sources.Offline:
            return {"ok": False, "error": f"Nothing answered at {host}. Is it on, and on the same network?"}
        except sources.OpenFailed as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "shares": names}

    def listing(self, body: dict) -> dict:
        """A text file of every file name on one saved rig, for checking a device's layout."""
        cfg = self.svc.cfg
        name = str(body.get("name") or "")
        rig = next((r for r in (cfg.rigs if cfg else []) if r.name == name), None)
        if rig is None:
            raise ValueError("Save your settings first, then make the listing.")
        try:
            text = sources.listing(rig)
        except (sources.NotConfigured, sources.Offline):
            if rig.path:
                return {"ok": False, "error": f"The folder {rig.path} isn't on this computer. Is the share "
                                              "mounted? (Or empty “Or read from a folder instead” to use "
                                              "the address and share.)"}
            return {"ok": False, "error": f"{name} isn't answering. Is it on, and on the same network?"}
        except sources.OpenFailed as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:
            return {"ok": False, "error": f"The listing broke off: {str(e)[:160]}"}
        safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in name)
        downloads = os.path.join(os.path.expanduser("~"), "Downloads")
        where = downloads if os.path.isdir(downloads) else os.path.dirname(self.svc.config_path)
        path = os.path.join(where, f"asd-listing-{safe}.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return {"ok": True, "path": path}

    def test_notify(self, body: dict) -> dict:
        n = config_mod.from_dict({"notify": body.get("notify") or {}}).notify
        res = engine.Result(result="ok", title="Astro Session Downloader: test alert",
                            lines=["This is how the morning summary will arrive."])
        notify.send(n, res, self.svc.alerts)
        return {"ok": True}

    # --- the Frames page ------------------------------------------------------------------------

    def _root(self) -> str:
        return (self.svc.cfg.download_root if self.svc.cfg else "") or ""

    def grades(self, query: str) -> dict:
        from . import grade
        q = urllib.parse.parse_qs(query)
        key = (q.get("key") or [""])[0]
        if not key:
            return {"sessions": grade.sessions(self.svc.state_dir, self._root()), "job": self.job.state()}
        found = grade.resolve(self.svc.state_dir, self._root(), key)
        if not found:
            raise ValueError("Those frames aren't there any more.")
        return {"key": key, "path": found[0], **grade.report(*found)}

    def preview(self, query: str) -> bytes:
        from . import grade
        q = urllib.parse.parse_qs(query)
        found = grade.resolve(self.svc.state_dir, self._root(), (q.get("key") or [""])[0])
        name = (q.get("file") or [""])[0]
        if not found or not name or "/" in name or "\\" in name or name.startswith(".") \
                or not name.lower().endswith(grade.GRADED_EXTS):
            raise ValueError("not a frame")
        return grade.preview_png(os.path.join(found[0], name))

    def report_html(self, query: str) -> bytes:
        from . import report
        q = urllib.parse.parse_qs(query)
        keys = [k for k in (q.get("key") or []) if k]
        return report.build(self.svc.state_dir, self._root(), keys).encode("utf-8")

    def open_folder(self, body: dict) -> dict:
        from . import grade
        found = grade.resolve(self.svc.state_dir, self._root(), str(body.get("key") or ""))
        if not found:
            raise ValueError("That folder isn't there any more.")
        if os.environ.get("ASD_CONTAINER") == "1":
            raise ValueError("Open the folder from your NAS's own file browser.")
        _reveal(found[0])
        return {"ok": True}

    def pick_folder(self, body: dict) -> dict:
        """A folder chooser on this computer (Mac and Windows); elsewhere the page asks for a path."""
        if os.environ.get("ASD_CONTAINER") == "1":
            return {"path": None, "type": True}
        prompt = ("Choose where your frames go" if body.get("for") == "download" else
                  "Grade the frames in this folder")
        try:
            if sys.platform == "darwin":
                r = subprocess.run(["/usr/bin/osascript", "-e", 'tell application "System Events" to activate',
                                    "-e", f'POSIX path of (choose folder with prompt "{prompt}")'],
                                   capture_output=True, encoding="utf-8", timeout=600)
                return {"path": r.stdout.strip() or None}
            if os.name == "nt":
                # UTF-8 both ways, or a folder name with an accent comes back garbled.
                ps = ("[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false;"
                      "Add-Type -AssemblyName System.Windows.Forms;"
                      "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
                      f"$d.Description = '{prompt}';"
                      "$f = New-Object System.Windows.Forms.Form -Property @{TopMost=$true};"
                      "if ($d.ShowDialog($f) -eq 'OK') { $d.SelectedPath }")
                r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], capture_output=True, encoding="utf-8",
                                   timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                return {"path": r.stdout.strip() or None}
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("folder chooser: %s", e)
        return {"path": None, "type": True}

    def grade_folder(self, body: dict) -> dict:
        path = str(body.get("path") or "").strip()
        if not path:
            raise ValueError("Choose a folder.")
        self.job.start(os.path.expanduser(path), self.svc.state_dir)
        return {"ok": True, "job": self.job.state()}

    def forget(self, body: dict) -> dict:
        from . import grade
        grade.forget_manual(self.svc.state_dir, str(body.get("key") or ""))
        return {"ok": True}

    def log_tail(self, query: str) -> dict:
        which = (urllib.parse.parse_qs(query).get("run") or [""])[0]
        run = (self.svc.find_run(which) if which else self.svc.last()) or {}
        path = run.get("log") or ""
        logs = os.path.realpath(os.path.join(self.svc.state_dir, "logs"))
        if not path or not os.path.realpath(path).startswith(logs + os.sep):
            return {"text": ""}
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            return {"text": ""}
        return {"text": "".join(lines[-400:]), "path": path}


def _reveal(folder: str):
    if sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", folder])
    elif os.name == "nt":
        os.startfile(folder)
    else:
        subprocess.Popen(["xdg-open", folder])


class GradeJob:
    """Grading a folder you chose, in the background, one job at a time."""

    def __init__(self):
        self.lock = threading.Lock()
        self.thread = None
        self.stop = False
        self.info = {"running": False}

    def state(self) -> dict:
        with self.lock:
            return dict(self.info)

    def start(self, path: str, state_dir: str):
        from . import grade
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise engine.Busy("Already grading a folder.")
            if not os.path.isdir(path):
                raise ValueError(f"Not a folder: {path}")
            self.stop = False
            self.info = {"running": True, "path": path, "done": 0, "total": 0, "where": "", "result": None, "error": None}

        def progress(done, total, where):
            with self.lock:
                self.info.update(done=done, total=total, where=where)

        def run():
            try:
                res = grade.grade_tree(path, state_dir, progress, lambda: self.stop)
                with self.lock:
                    self.info.update(running=False, result=res)
            except Exception as e:
                log.warning("grading %s: %s", path, e)
                with self.lock:
                    self.info.update(running=False, error=str(e))
        self.thread = threading.Thread(target=run, name="grade-folder", daemon=True)
        self.thread.start()

    def cancel(self):
        self.stop = True


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"AstroSessionDownloader/{__version__}"

        def log_message(self, fmt, *args):
            log.debug("web: " + fmt, *args)

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, obj):
            self._send(code, json.dumps(obj).encode(), "application/json")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1_000_000:
                raise ValueError("request too large")
            raw = self.rfile.read(n) if n else b"{}"
            try:
                return json.loads(raw or b"{}")
            except ValueError:
                raise ValueError("not JSON")

        def do_GET(self):
            path, _, query = self.path.partition("?")
            may = app.access(self)
            if may != "full" and not (may == "view" and path in VIEW_PATHS):
                self._json(403, {"error": "Only the status can be seen from here." if may else
                                 app.wrong_name(self) if app.everyone() else
                                 "Open the page as http://localhost:<port> on the computer the downloader runs on."})
                return
            try:
                if path == "/api/view":
                    self._json(200, app.view())
                elif path == "/api/suite":
                    self._json(200, suite.about(app.svc.cfg, __version__, may == "full"))
                elif path == "/view" or (may == "view" and path in ("/", "/index.html")):
                    with open(os.path.join(STATIC, "view.html"), "rb") as f:
                        self._send(200, f.read(), "text/html; charset=utf-8")
                elif path in ("/", "/index.html"):
                    with open(os.path.join(STATIC, "index.html"), "rb") as f:
                        page = f.read().replace(b"{{TOKEN}}", app.token.encode())
                    self._send(200, page, "text/html; charset=utf-8")
                elif path in ("/frames", "/frames.html"):
                    with open(os.path.join(STATIC, "frames.html"), "rb") as f:
                        page = f.read().replace(b"{{TOKEN}}", app.token.encode())
                    self._send(200, page, "text/html; charset=utf-8")
                elif path == "/api/results":
                    self._json(200, app.results(query))
                elif path == "/api/grades":
                    try:
                        self._json(200, app.grades(query))
                    except ValueError as e:
                        self._json(404, {"error": str(e)})
                elif path == "/api/report":
                    self._send(200, app.report_html(query), "text/html; charset=utf-8")
                elif path == "/api/preview":
                    try:
                        self._send(200, app.preview(query), "image/png")
                    except (ValueError, OSError) as e:
                        self._json(404, {"error": str(e)})
                elif path == "/icon.svg":
                    with open(os.path.join(STATIC, "icon.svg"), "rb") as f:
                        self._send(200, f.read(), "image/svg+xml")
                elif path == "/api/state":
                    self._json(200, app.state())
                elif path == "/api/log":
                    self._json(200, app.log_tail(query))
                else:
                    self._json(404, {"error": "not found"})
            except Exception as e:
                log.exception("web GET")
                self._json(500, {"error": f"{type(e).__name__}: {e}"})

        do_HEAD = do_GET

        def do_POST(self):
            path = self.path.partition("?")[0]
            why = app.refuse(self, True)
            if why:
                self._json(403, {"error": why})
                return
            try:
                body = self._body()
                if path == "/api/settings":
                    self._json(200, app.save(body))
                elif path == "/api/run":
                    app.svc.start_run(check=False)
                    self._json(200, {"ok": True})
                elif path == "/api/first-look":
                    self._json(200, app.first_look(body))
                elif path == "/api/first-copy":
                    self._json(200, app.first_copy(body))
                elif path == "/api/older-nights":
                    self._json(200, app.older_nights())
                elif path == "/api/folders":
                    self._json(200, app.folders())
                elif path == "/api/check":
                    res = app.svc.start_run(check=True, wait=True)
                    self._json(200, {"ok": True, "result": res.to_dict() if res else None})
                elif path == "/api/stop":
                    app.svc.stop_run()
                    self._json(200, {"ok": True})
                elif path in ("/api/find-devices", "/api/find-asiairs"):
                    self._json(200, app.find_devices())
                elif path == "/api/companion":
                    self._json(200, app.companion())
                elif path == "/api/listing":
                    self._json(200, app.listing(body))
                elif path == "/api/find-shares":
                    self._json(200, app.find_shares(body))
                elif path == "/api/check-folder":
                    self._json(200, app.check_folder(body))
                elif path == "/api/open-folder":
                    self._json(200, app.open_folder(body))
                elif path == "/api/pick-folder":
                    self._json(200, app.pick_folder(body))
                elif path == "/api/grade-folder":
                    self._json(200, app.grade_folder(body))
                elif path == "/api/grade-stop":
                    app.job.cancel()
                    self._json(200, {"ok": True})
                elif path == "/api/forget":
                    self._json(200, app.forget(body))
                elif path == "/api/take-alert":
                    self._json(200, {"ok": app.svc.alerts.take(body.get("id"))})
                elif path == "/api/test-notify":
                    self._json(200, app.test_notify(body))
                else:
                    self._json(404, {"error": "not found"})
            except engine.Busy as e:
                self._json(409, {"error": str(e)})
            except (ValueError, config_mod.ConfigError) as e:
                self._json(400, {"error": str(e)})
            except Exception as e:
                log.exception("web POST")
                self._json(500, {"error": f"{type(e).__name__}: {e}"})

    return Handler


TOKEN_FILE = ".page-token"


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # HTTPServer's own version also looks up this computer's full name, which nothing here uses
        # and which can hang for many seconds on a Mac whose network doesn't answer.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Page:
    """The page's own small web server. When "Let other devices…" is switched on or off it moves
    between this computer only (127.0.0.1) and the network, without a restart."""

    def __init__(self, app: App, host: str, port: int):
        self.app, self.host, self.port = app, host, port
        self.fixed = bool(os.environ.get("ASD_HOST"))     # a container: the address isn't ours to change
        self.error = ""
        self.lock = threading.Lock()
        self._open(host)
        self.port = self.httpd.server_address[1]
        app.page = self

    def _open(self, host: str):
        self.httpd = _Server((host, self.port), make_handler(self.app))
        self.host = host
        threading.Thread(target=self.httpd.serve_forever, args=(0.1,), name="web", daemon=True).start()

    def follow(self):
        """Listen where the settings now say. If that fails, stay where it was."""
        want = self.app.svc.cfg.web.host if self.app.svc.cfg else self.host
        with self.lock:
            self.error = ""
            if self.fixed or want == self.host:
                return
            was = self.host
            self.shutdown()
            self.server_close()
            try:
                self._open(want)
                log.info("the page now answers on %s", want)
            except OSError as e:
                log.warning("the page couldn't answer on %s: %s", want, e)
                self._open(was)
                self.error = "Couldn't open the page to your network. It still works on this computer."

    def shared(self) -> bool:
        return self.host not in LOCAL_NAMES

    def phone(self) -> Optional[dict]:
        """For the settings page: whether other devices can see it, and the address to open."""
        if self.fixed:
            return None
        address = self.host if self.host not in ("0.0.0.0", "::") else discover.this_address()
        try:
            home = bool(address) and _at_home(ipaddress.ip_address(address)) and self.shared()
        except ValueError:
            home = False
        return {"on": self.shared(), "changes": self.app.everyone(), "error": self.error,
                "address": f"http://{address}:{self.port}" if home else ""}

    @property
    def server_address(self):
        return self.httpd.server_address

    def shutdown(self):
        self.httpd.shutdown()

    def server_close(self):
        self.httpd.server_close()


def serve(service: Service, host: str, port: int) -> Page:
    app = App(service)
    # The Mac menu's "Download Now" reads the token from here (only this user can read it).
    try:
        path = os.path.join(service.state_dir, TOKEN_FILE)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(f"{port} {app.token}\n")
    except OSError:
        log.warning("couldn't write %s", TOKEN_FILE)
    return Page(app, host, port)

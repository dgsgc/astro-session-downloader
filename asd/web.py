"""The settings and status page: http://localhost:8090

Viewing works from anywhere the page is served to. Changing anything (settings, Download now,
Find shares) only works from this computer, unless [web] changes_from_lan is on, and only from
the page itself (a token in the page, and the Origin header checked), so another website can't
make your browser change it.
"""

import dataclasses
import json
import logging
import os
import platform
import secrets
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from . import __version__
from . import config as config_mod
from . import devices, discover, engine, notify, sources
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


class App:
    def __init__(self, service: Service):
        self.svc = service
        self.token = secrets.token_urlsafe(24)

    # --- who may change things ------------------------------------------------------------

    def refuse(self, h, post: bool) -> Optional[str]:
        if not post:
            return None
        cfg = self.svc.cfg
        if not ((cfg and cfg.web.changes_from_lan) or lan_changes_env()):
            if h.client_address[0] not in LOOPBACK:
                return "Changes only work on the computer the downloader runs on."
            host = h.headers.get("Host", "")
            name = host[1:host.find("]")] if host.startswith("[") else host.rsplit(":", 1)[0]
            if name.lower() not in LOCAL_NAMES:
                return "Open the page as http://localhost:<port> to make changes."
        if not secrets.compare_digest(h.headers.get("X-ASD-Token", ""), self.token):
            return "Reload the page and try again."
        origin = h.headers.get("Origin")
        if origin and origin != f"http://{h.headers.get('Host', '')}":
            return "Changes are only accepted from the page itself."
        return None

    # --- answers ------------------------------------------------------------------------------

    def state(self) -> dict:
        svc = self.svc
        cfg = svc.cfg or config_mod.Config()
        d = config_mod.to_dict(cfg)
        for r in d["rig"]:
            if r.get("password"):
                r["password"] = MASK
        import datetime as _dt
        last = svc.last()
        return {
            "version": __version__,
            "system": platform.system(),
            "container": os.environ.get("ASD_CONTAINER") == "1",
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
        return {"ok": True, "problems": cfg.problems()}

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
                                              "mounted? (Or empty \"Or read from a folder instead\" to use "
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
        notify.send(n, res)
        return {"ok": True}

    def log_tail(self, query: str) -> dict:
        last = self.svc.last() or {}
        path = last.get("log") or ""
        logs = os.path.realpath(os.path.join(self.svc.state_dir, "logs"))
        if not path or not os.path.realpath(path).startswith(logs + os.sep):
            return {"text": ""}
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            return {"text": ""}
        return {"text": "".join(lines[-400:]), "path": path}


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
            try:
                if path in ("/", "/index.html"):
                    with open(os.path.join(STATIC, "index.html"), "rb") as f:
                        page = f.read().replace(b"{{TOKEN}}", app.token.encode())
                    self._send(200, page, "text/html; charset=utf-8")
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
                elif path == "/api/check":
                    res = app.svc.start_run(check=True, wait=True)
                    self._json(200, {"ok": True, "result": res.to_dict() if res else None})
                elif path == "/api/stop":
                    app.svc.stop_run()
                    self._json(200, {"ok": True})
                elif path in ("/api/find-devices", "/api/find-asiairs"):
                    self._json(200, discover.find())
                elif path == "/api/listing":
                    self._json(200, app.listing(body))
                elif path == "/api/find-shares":
                    self._json(200, app.find_shares(body))
                elif path == "/api/check-folder":
                    self._json(200, app.check_folder(body))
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


def serve(service: Service, host: str, port: int) -> ThreadingHTTPServer:
    app = App(service)
    # The Mac menu's "Download Now" reads the token from here (only this user can read it).
    try:
        path = os.path.join(service.state_dir, TOKEN_FILE)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(f"{port} {app.token}\n")
    except OSError:
        log.warning("couldn't write %s", TOKEN_FILE)
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="web", daemon=True).start()
    return httpd

"""The view-only page for a phone: who may open it, what it shows, and switching it on and off."""

import http.client
import json
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

from asd import config as config_mod
from asd import service, web

HOME = "192.168.1.9"


class Phone(unittest.TestCase):
    def setUp(self):
        for k in ("ASD_HOST", "ASD_CHANGES_FROM_LAN", "ASD_CONTAINER"):
            p = mock.patch.dict(os.environ); p.start(); self.addCleanup(p.stop)
            os.environ.pop(k, None)
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "config.toml")
        cfg = config_mod.Config(download_root="/Secret/Folder", volume_path="/Secret")
        cfg.rigs = [config_mod.Rig(name="Rig A", scope="scopeSecret", host="10.9.8.7", username="userSecret",
                                   password="pwSecret", folder="folderSecret")]
        cfg.notify.ntfy_url = "https://ntfy.example/topicSecret"
        cfg.notify.discord_webhook = "https://discord.example/hookSecret"
        cfg.schedule.latitude, cfg.schedule.longitude = 12.3456, 65.4321
        config_mod.save(cfg, self.path)
        last = {"result": "partial", "title": "Frame download needs a look", "lines": ["/Secret/line"],
                "finished": "x", "finished_epoch": 1766560000, "copied": 5, "bytes_copied": 5_000_000,
                "failed": 1, "conflicts": 0, "log": "/Secret/log", "report": "/Secret/report", "free_bytes": 10**12,
                "flagged": [{"folder": "Secret", "file": "Secret.fit", "reason": "cloud"}], "low_space": ["Rig A"],
                "rigs": [{"name": "Rig A", "state": "ready", "note": "Secret note", "copied": 5,
                          "targets": {"M 31": 5}, "free_bytes": 10**9}],
                "plan": [{"rig": "Rig A", "folder": "Secret/folder"}]}
        for name, obj in (("last-run.json", last), ("history.json", [last])):
            with open(os.path.join(self.tmp, name), "w") as f:
                json.dump(obj, f)
        self.svc = service.Service(self.path, self.tmp)
        self.page = web.serve(self.svc, "127.0.0.1", 0)
        self.addCleanup(lambda: (self.page.shutdown(), self.page.server_close()))
        self.app = self.page.app

    def ask(self, path, host="localhost", body=None, token=None):
        c = http.client.HTTPConnection("127.0.0.1", self.page.port, timeout=10)
        try:
            h = {"Host": f"{host}:{self.page.port}"}
            if body is not None:
                h["X-ASD-Token"] = self.app.token if token is None else token
            c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), h)
            r = c.getresponse()
            return r.status, r.read().decode()
        finally:
            c.close()

    def switch(self, on, **web_settings):
        conf = json.loads(self.ask("/api/state")[1])["config"]
        conf["web"].update({"host": "0.0.0.0" if on else "127.0.0.1", **web_settings})
        code, text = self.ask("/api/settings", body={"config": conf})
        self.assertEqual(code, 200, text)

    def visitor(self, ip, host):
        return self.app.access(types.SimpleNamespace(client_address=(ip, 1), headers={"Host": host + ":8090"}))

    def test_off_by_default(self):
        self.assertEqual(config_mod.Config().web.host, "127.0.0.1")
        self.assertFalse(self.app.state()["phone"]["on"])
        self.assertEqual(self.app.state()["phone"]["address"], "")
        self.assertEqual(self.page.server_address[0], "127.0.0.1")
        for path in ("/", "/api/view", "/api/state"):
            self.assertEqual(self.ask(path, HOME)[0], 403, path)

    def test_switching_on_and_off_without_a_restart(self):
        port = self.page.port
        with mock.patch.object(web.discover, "this_address", lambda: HOME):
            self.switch(True)
            phone = json.loads(self.ask("/api/state")[1])["phone"]
        self.assertEqual(phone, {"on": True, "changes": False, "error": "", "address": f"http://{HOME}:{port}"})
        self.assertEqual(self.page.server_address, ("0.0.0.0", port))
        self.assertIn("View only", self.ask("/", HOME)[1])
        self.assertIn("const TOKEN", self.ask("/")[1])             # this computer still gets the whole page
        self.switch(False)
        self.assertEqual(self.page.server_address, ("127.0.0.1", port))
        self.assertEqual(self.ask("/", HOME)[0], 403)
        self.assertEqual(config_mod.load(self.path).rigs[0].password, "pwSecret")

    def test_never_waits_for_a_name_lookup(self):
        with mock.patch("socket.getfqdn", side_effect=AssertionError("looked up this computer's name")):
            self.switch(True)
            self.assertEqual(self.ask("/", HOME)[0], 200)
            self.switch(False)

    def test_shows_the_status_and_nothing_private(self):
        self.switch(True)
        self.svc.progress_text = "Copied: Rig A: Secret/file.fit -> Secret/"
        code, text = self.ask("/api/view", HOME)
        v = json.loads(text)
        self.assertEqual((code, v["last"]["copied"], v["last"]["to_check"]), (200, 5, 1))
        self.assertEqual(v["last"]["rigs"][0]["targets"], {"M 31": 5})
        self.assertTrue(v["last"]["rigs"][0]["low"])
        page = self.ask("/", HOME)[1]
        for hidden in ("Secret", "10.9.8.7", "12.3456", "65.4321", self.tmp, self.app.token):
            self.assertNotIn(hidden, text)
            self.assertNotIn(hidden, page)
        self.svc.progress_text = "Copied 3 of 9"
        v = json.loads(self.ask("/api/view", HOME)[1])
        self.assertEqual((v["done"], v["total"]), (3, 9))

    def test_everything_else_is_refused(self):
        self.switch(True)
        for path in ("/api/state", "/api/log", "/api/grades", "/api/report", "/api/preview?key=a&file=b.fit",
                     "/frames", "/nothing"):
            self.assertEqual(self.ask(path, HOME)[0], 403, path)
        for path in ("/api/run", "/api/stop", "/api/settings", "/api/first-copy", "/api/older-nights",
                     "/api/pick-folder", "/api/find-devices", "/api/test-notify"):
            self.assertEqual(self.ask(path, HOME, body={})[0], 403, path)     # even with the page's token
            self.assertFalse(self.svc.running())

    def test_who_gets_what(self):
        self.switch(True)
        name = web.socket.gethostname().split(".")[0]
        for ip, host, may in (("127.0.0.1", "localhost", "full"), ("::1", "[::1]", "full"),
                              ("192.168.1.20", HOME, "view"), ("::ffff:192.168.1.20", HOME, "view"),
                              ("192.168.1.20", name + ".local", "view"),
                              ("192.168.1.20", "localhost", "view"),        # a made-up Host gets no further
                              ("8.8.8.8", HOME, ""), ("2001:4860::1", HOME, ""),      # the internet
                              ("192.168.1.20", "evil.example", ""),         # a website pointing its name here
                              ("127.0.0.1", "evil.example", "")):
            self.assertEqual(self.visitor(ip, host), may, (ip, host))

    def test_changes_from_lan_still_gives_the_whole_page(self):
        self.switch(True, changes_from_lan=True)
        self.assertEqual(self.visitor("192.168.1.20", HOME), "full")
        self.assertTrue(json.loads(self.ask("/api/state", HOME)[1])["phone"]["changes"])

    def test_docker_is_as_before(self):
        with mock.patch.dict(os.environ, {"ASD_HOST": "0.0.0.0", "ASD_CHANGES_FROM_LAN": "1"}):
            page = web.serve(self.svc, "127.0.0.1", 0)
            self.addCleanup(lambda: (page.shutdown(), page.server_close()))
            self.assertIsNone(page.phone())
            self.assertEqual(page.app.access(types.SimpleNamespace(
                client_address=("172.17.0.1", 1), headers={"Host": "nas.example:8090"})), "full")
            self.svc.cfg.web.host = "0.0.0.0"
            page.follow()
            self.assertEqual(page.server_address[0], "127.0.0.1")

    def test_stays_where_it_was_if_it_cannot_open(self):
        conf = json.loads(self.ask("/api/state")[1])["config"]
        conf["web"]["host"] = "203.0.113.1"                 # not an address of this computer
        self.assertEqual(self.ask("/api/settings", body={"config": conf})[0], 200)
        phone = json.loads(self.ask("/api/state")[1])["phone"]
        self.assertFalse(phone["on"])
        self.assertIn("Couldn't open", phone["error"])


if __name__ == "__main__":
    unittest.main()

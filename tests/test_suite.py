"""Working alongside Astro Rig Monitor: what each app says about itself, finding the monitor, and
offering its ASIAIRs without trusting what another computer sends."""

import json
import unittest
from unittest import mock

from asd import relay, suite
from tests import test_early, test_phone

HOME = test_phone.HOME
RIG = {"id": "refractor", "name": "Refractor", "scope": "scope1", "host": "192.168.1.50", "device": "asiair"}


def monitor(rigs=(RIG,), **extra):
    return {"app": "astro-rig-monitor", "version": "1.1.0", "set_up": True, "page": "/", "rigs": list(rigs), **extra}


class Ask(unittest.TestCase):
    def ask(self, **answers):
        return suite.ask("192.168.1.9", 8080, lambda a, p, path: answers.get(path.rsplit("/", 1)[1]))

    def test_monitor(self):
        m = self.ask(suite=monitor())
        self.assertEqual((m["address"], m["port"], m["version"], m["rigs"]), ("192.168.1.9", 8080, "1.1.0", [RIG]))

    def test_other_things_on_that_port(self):
        for d in (None, [], "x", 5, {}, {"app": "something-else"}, {"app": suite.APP, "rigs": [RIG]}):
            self.assertIsNone(self.ask(suite=d), d)

    def test_monitor_without_suite(self):
        rows = [{"rig": "Widefield", "asiair": "192.168.1.51", "4400": 14402}, {"rig": "x"}, "x"]
        self.assertEqual(self.ask(relay=rows)["rigs"],
                         [{"id": "Widefield", "name": "Widefield", "scope": "", "host": "192.168.1.51", "device": "asiair"}])
        self.assertIsNone(self.ask(relay=[]))

    def test_only_home_asiairs(self):
        bad = ["8.8.8.8", "127.0.0.1", "169.254.1.1", "0.0.0.0", "evil.example", "localhost", "a b.local",
               "192.168.1.5/x", "", None, 7, ["192.168.1.5"]]
        rigs = [{**RIG, "host": h} for h in bad] + [{**RIG, "device": "nina"}, "x", RIG, RIG, {**RIG, "host": "air.local"}]
        self.assertEqual([r["host"] for r in self.ask(suite=monitor(rigs))["rigs"]], ["192.168.1.50", "air.local"])
        self.assertEqual(self.ask(suite=monitor(rigs=[{**RIG, "name": "a\n\x00b" + "c" * 90}]))["rigs"][0]["name"],
                         ("ab" + "c" * 90)[:60])
        many = [{**RIG, "host": f"192.168.1.{i}"} for i in range(1, 200)]
        self.assertEqual(len(self.ask(suite=monitor(many))["rigs"]), suite.MAX_RIGS)
        self.assertEqual(self.ask(suite=monitor(rigs=()) | {"rigs": "x"})["rigs"], [])


class Find(unittest.TestCase):
    def look(self, at, browse=(), scan=()):
        self.asked, self.t = [], [0.0]

        def ask(addr, port):
            self.asked.append(addr)
            return {"address": addr, "port": port, "rigs": []} if addr in at else None
        self.scans = 0

        def scanner():
            self.scans += 1
            return [(a, 8080) for a in scan]
        return suite.Monitor(lambda: [(a, 8080) for a in browse], scanner, ask, lambda: self.t[0])

    def test_this_computer_first(self):
        m = self.look({"127.0.0.1", "192.168.1.9"}, browse=["192.168.1.9"])
        self.assertEqual(m.find()["address"], "127.0.0.1")
        self.assertEqual(self.asked, ["127.0.0.1"])

    def test_bonjour_then_the_network_only_when_asked(self):
        m = self.look({"192.168.1.9"}, browse=["192.168.1.9"])
        self.assertEqual(m.find()["address"], "192.168.1.9")
        m = self.look({"192.168.1.9"}, scan=["192.168.1.3", "192.168.1.9"])
        self.assertIsNone(m.find())
        self.assertEqual(self.scans, 0)
        self.assertEqual(m.find(thorough=True)["address"], "192.168.1.9")
        self.t[0] = suite.CACHE_S + 1
        self.assertEqual(m.find()["address"], "192.168.1.9")          # remembered, without another scan
        self.assertEqual(self.scans, 1)

    def test_looks_again_only_now_and_then(self):
        m = self.look(set())
        m.find(); m.find()
        self.assertEqual(self.asked, ["127.0.0.1"])
        self.t[0] = suite.CACHE_S + 1
        m.find()
        self.assertEqual(self.asked, ["127.0.0.1"] * 2)

    def test_bonjour_without_a_relay(self):
        """relay.browse gives only monitors with a relay unless told otherwise."""
        packet = test_early.Relay().answer().replace(b"relay=1", b"relay=0")

        class Sock:
            def __init__(self, *a): self.left = [packet]
            def setsockopt(self, *a): pass
            settimeout = sendto = setsockopt
            def close(self): pass
            def recvfrom(self, n):
                if not self.left:
                    raise relay.socket.timeout()
                return self.left.pop(), ("192.168.1.9", 5353)
        with mock.patch.object(relay.socket, "socket", Sock):
            self.assertEqual(relay.browse(0.01), [])
            self.assertEqual(relay.browse(0.01, any_monitor=True), [("192.168.1.9", 8080)])


class Merge(unittest.TestCase):
    def test_names_and_missing(self):
        found = [{"host": "192.168.1.50", "device": "asiair", "name": "asiair"},
                 {"host": "192.168.1.60", "device": "seestar", "name": "seestar"}]
        rigs = [{**RIG, "host": "air.local"}, {**RIG, "name": "", "scope": "scope2", "host": "192.168.1.70"},
                {**RIG, "name": "Wrong", "host": "192.168.1.60"}]
        out = suite.merge(found, {"rigs": rigs}, {"air.local": "192.168.1.50"}.get)
        self.assertEqual([(d["host"], d.get("rig"), d.get("scope"), d.get("away", False)) for d in out],
                         [("192.168.1.50", "Refractor", "scope1", False), ("192.168.1.60", None, None, False),
                          ("192.168.1.70", "scope2", "scope2", True)])
        self.assertNotIn("rig", found[0])
        self.assertEqual(suite.merge(found, None), found)


class Page(test_phone.Phone):
    """The page's side, on the phone tests' settings (which are full of things that must stay private)."""

    locals().update({n: None for n in dir(test_phone.Phone) if n.startswith("test_")})    # not run twice

    def setUp(self):
        super().setUp()
        self.app.monitor = mock.Mock()
        self.app.monitor.find.return_value = None

    def test_about(self):
        code, text = self.ask("/api/suite")
        d = json.loads(text)
        self.assertEqual((code, d["app"], d["set_up"]), (200, "astro-session-downloader", True))
        self.assertEqual(d["rigs"], [{"id": "Rig A", "name": "Rig A", "scope": "scopeSecret", "host": "10.9.8.7", "device": "asiair"}])
        for secret in ("pwSecret", "userSecret", "/Secret", "folderSecret", "topicSecret", "hookSecret", "12.3456"):
            self.assertNotIn(secret, text)

    def test_about_from_another_device(self):
        self.assertEqual(self.ask("/api/suite", HOME)[0], 403)
        self.switch(True)
        with mock.patch.object(self.app, "access", return_value="view"):
            d = json.loads(self.ask("/api/suite", HOME)[1])
        self.assertEqual(sorted(d), ["app", "page", "set_up", "version"])

    def test_rigs_not_for_another_web_address(self):
        """Docker answers every visitor; a website whose name was pointed here still gets no rigs."""
        with mock.patch.dict("os.environ", {"ASD_CHANGES_FROM_LAN": "1"}):
            self.assertIn("rigs", json.loads(self.ask("/api/suite", HOME)[1]))
            self.assertNotIn("rigs", json.loads(self.ask("/api/suite", "evil.example")[1]))

    def test_monitor_not_set_up(self):
        m = suite.ask("192.168.1.9", 8080, lambda a, p, path: monitor(rigs=(), set_up=False))
        self.assertEqual((m["set_up"], m["rigs"]), (False, []))

    def test_companion(self):
        self.assertEqual(json.loads(self.ask("/api/companion", body={})[1]), {"found": False, "address": "", "port": 0})
        self.app.monitor.find.return_value = {"address": "192.168.1.9", "port": 8080, "rigs": []}
        self.assertEqual(json.loads(self.ask("/api/companion", body={})[1])["address"], "192.168.1.9")
        self.assertEqual(self.ask("/api/companion", body={}, token="wrong")[0], 403)

    def test_find_devices(self):
        self.app.monitor.find.return_value = {"address": "192.168.1.9", "port": 8080, "rigs": [RIG]}
        with mock.patch("asd.discover.find", return_value={"ok": False, "error": "not on a network"}):
            d = json.loads(self.ask("/api/find-devices", body={})[1])
        self.assertEqual((d["ok"], d["monitor"], d["found"][0]["rig"]), (True, True, "Refractor"))
        self.app.monitor.find.return_value = None
        with mock.patch("asd.discover.find", return_value={"ok": False, "error": "not on a network"}):
            d = json.loads(self.ask("/api/find-devices", body={})[1])
        self.assertEqual((d["ok"], d["monitor"], d["error"]), (False, False, "not on a network"))


if __name__ == "__main__":
    unittest.main()

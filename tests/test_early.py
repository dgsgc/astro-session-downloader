"""Flats, and starting early once imaging is over. Fake ASIAIR folders and a fake ASIAIR guiding
port on this computer; never touches a real drive or ASIAIR.

    python -m unittest discover -s tests
"""

import datetime as _dt
import json
import os
import socket
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from asd import config as config_mod, early, frames, planwatch, relay, service, sun  # noqa: E402
from test_engine import CAVE_TARGET, Base, frame  # noqa: E402

FLAT = "Flat_1.0ms_Bin1_533MM_gain100_20261112-180000_-10.0C_0001.fit"


class Flats(Base):
    def test_off_by_default(self):
        res = self.run_dl(check=True)
        self.assertIn("ASIAIR mini: 4 light frames there, 1 flats (not copied: flats are off)", res.lines)
        res = self.run_dl()
        self.assertFalse([n for _, _, fn in os.walk(self.wip) for n in fn if n.startswith("Flat_")])

    def test_flats_go_into_each_session(self):
        res = self.run_dl(self.cfg(copy={"flats": True}))
        self.assertEqual(res.result, "ok")
        self.assertTrue(os.path.isfile(self.w("NGC 7000_102ed", "2026-11-12", "Flats", FLAT)))
        self.assertTrue(os.path.isfile(self.w(f"{CAVE_TARGET}_102ed", "2026-11-12", "Flats", FLAT)))
        names = [n for _, _, fn in os.walk(self.wip) for n in fn]
        self.assertFalse([n for n in names if n.startswith("Dark_")], "darks never copied")
        again = self.run_dl(self.cfg(copy={"flats": True}))
        self.assertEqual(again.copied, 0)

    def test_dark_flats_and_no_lights(self):
        m = os.path.join(self.rigs, "mini", "Autorun")
        frame(f"{m}/DarkFlat/DarkFlat_1.0ms_Bin1_533MM_gain100_20261112-181000_-10.0C_0001.fit")
        frame(f"{m}/Flat/Flat_1.0ms_Bin1_533MM_Ha_gain100_20261120-180000_-10.0C_0001.fit")
        self.run_dl(self.cfg(copy={"flats": True}))
        self.assertTrue(os.path.isfile(self.w("NGC 7000_102ed", "2026-11-12", "Dark Flats",
                                              "DarkFlat_1.0ms_Bin1_533MM_gain100_20261112-181000_-10.0C_0001.fit")))
        self.assertTrue(os.path.isfile(self.w("Flats_102ed", "2026-11-20", "Flats", "Ha",
                                              "Flat_1.0ms_Bin1_533MM_Ha_gain100_20261120-180000_-10.0C_0001.fit")),
                        "a night with flats only, filter folder added")

    def test_folder_rules(self):
        f = frames.flats_folders
        self.assertEqual(f("Home/{project}/{target}/{night}/{filter}", "flat", {"M 33"}, "s", "2026-12-02", "r", "OIII"),
                         ["Home/M 33/2026-12-02/OIII/Flats"])
        self.assertEqual(f("Home/{project}/{target}/{night}/{filter}", "darkflat", set(), "s", "2026-12-02", "r", ""),
                         ["Home/Flats/2026-12-02/Dark Flats"])
        self.assertEqual(frames.frame_kind("Autorun/Flat/x.fit"), "flat")
        self.assertEqual(frames.frame_kind("Autorun/Dark/Dark_1.fit"), None)
        self.assertEqual(frames.frame_kind("Plan/FlatDark/x.fits"), "darkflat")
        self.assertEqual(frames.frame_kind("Autorun/Flat/x_thn.jpg"), None)


class FakeGuiding:
    """A fake ASIAIR guiding port: sends PHD2 events to whoever connects."""

    def __init__(self):
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.clients = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            c.sendall(b'{"Event":"Version","PHDVersion":"2.6.11"}\r\n')
            self.clients.append(c)

    def send(self, *events):
        for c in self.clients:
            for e in events:
                c.sendall((json.dumps({"Event": e}) + "\r\n").encode())

    def close(self):
        for c in self.clients:
            c.close()
        self.srv.close()


def wait_for(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class PlanEnd(unittest.TestCase):
    def test_events(self):
        rw = planwatch.RigWatch()
        rw.on_event("LoopingExposuresStopped", 1)
        self.assertIsNone(rw.plan_ended, "a stop without guiding first means nothing")
        rw.on_event("StartGuiding", 2)
        rw.on_event("GuideStep", 3)
        rw.on_event("LoopingExposuresStopped", 4)
        self.assertEqual(rw.plan_ended, 4)
        rw.on_event("LoopingExposures", 5)
        self.assertIsNone(rw.plan_ended, "running again")

    def test_listens_through_the_relay(self):
        fake = FakeGuiding()                     # stands in for the relay's port on the monitor
        pw = planwatch.PlanWatch(relays=StubRelays({"10.0.0.7": ("127.0.0.1", fake.port)}))
        try:
            if True:
                pw.watch({"mini": "10.0.0.7"})
                self.assertTrue(wait_for(lambda: pw.get("mini").connected and fake.clients))
                self.assertEqual(pw.get("mini").via, f"127.0.0.1:{fake.port}")
                fake.send("StartGuiding", "GuideStep", "GuidingDithered", "SettleDone")
                fake.send("LoopingExposuresStopped")
                self.assertTrue(wait_for(lambda: pw.get("mini").plan_ended))
                fake.send("LoopingExposures")
                self.assertTrue(wait_for(lambda: pw.get("mini").plan_ended is None))
                pw.watch({})
                self.assertIsNone(pw.get("mini"))
        finally:
            pw.stop()
            fake.close()

    def test_no_relay_means_no_connection(self):
        relays = StubRelays({})
        pw = planwatch.PlanWatch(relays=relays)
        with mock.patch.object(socket, "create_connection", side_effect=AssertionError("connected")):
            pw.watch({"air": "10.0.0.8"})
            self.assertTrue(wait_for(lambda: "no Astro Rig Monitor relay" in pw.get("air").note))
            pw.stop()
        self.assertFalse(pw.get("air") and pw.get("air").connected)

    def test_relay_off(self):
        relays = StubRelays({"10.0.0.8": ("127.0.0.1", 1)})
        pw = planwatch.PlanWatch(relays=relays)
        with mock.patch.object(planwatch, "NO_RELAY_S", 0.05):
            pw.watch({"air": "10.0.0.8"})
            self.assertTrue(wait_for(lambda: relays.forgot >= 2), "looks for the relay again")
            self.assertFalse(pw.get("air").connected)
            pw.stop()

    def test_turned_away(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        def refuse():
            while True:
                try:
                    c, _ = srv.accept()
                except OSError:
                    return
                c.sendall(b'{"Event":"Alert","Msg":"Exceed the maximum number of connections","Type":"error"}\r\n')
                c.close()
        threading.Thread(target=refuse, daemon=True).start()
        pw = planwatch.PlanWatch(relays=StubRelays({"10.0.0.9": ("127.0.0.1", srv.getsockname()[1])}))
        try:
            with self.assertLogs("asd.planwatch", "INFO") as logs:
                pw.watch({"air": "10.0.0.9"})
                self.assertTrue(wait_for(lambda: "turned the relay away" in pw.get("air").note))
                time.sleep(0.2)
            self.assertFalse(pw.get("air").connected, "an alert isn't guiding")
            self.assertEqual(sum("turned the relay away" in m for m in logs.output), 1, "logged once")
            self.assertFalse([m for m in logs.output if "listening to" in m])
        finally:
            pw.stop()
            srv.close()

    def test_routine_drops(self):
        """An ASIAIR drops every silent client after ~16 s: two staggered links, no gap, no noise."""
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(8)
        clients = []
        def serve():
            n = 0
            while True:
                try:
                    c, _ = srv.accept()
                except OSError:
                    return
                n += 1
                c.sendall(b'{"Event":"Version","Timestamp":"%d"}\r\n' % n)
                clients.append(c)
                threading.Timer(0.4, c.close).start()     # the routine drop, sped up
        threading.Thread(target=serve, daemon=True).start()
        def send(*events):
            line = b"".join(json.dumps({"Event": e, "Timestamp": time.time()}).encode() + b"\r\n" for e in events)
            for c in list(clients):
                try:
                    c.sendall(line)
                except OSError:
                    pass
        pw = planwatch.PlanWatch(relays=StubRelays({"10.0.0.5": ("127.0.0.1", srv.getsockname()[1])}))
        try:
            with mock.patch.object(planwatch, "ROUTINE_S", 0.3), mock.patch.object(planwatch, "STAGGER_S", 0.2), \
                    self.assertLogs("asd.planwatch", "INFO") as logs:
                pw.watch({"newton": "10.0.0.5"})
                self.assertTrue(wait_for(lambda: pw.get("newton").connected))
                time.sleep(1.5)                           # several drops on each link
                self.assertTrue(pw.get("newton").connected)
                send("StartGuiding", "GuideStep")
                send("LoopingExposuresStopped")
                self.assertTrue(wait_for(lambda: pw.get("newton").plan_ended))
            self.assertEqual(sum("listening to" in m for m in logs.output), 1, logs.output)
            self.assertFalse([m for m in logs.output if "stopped hearing" in m])
            self.assertEqual(sum("plan finished" in m for m in logs.output), 1, "heard on both links, used once")
        finally:
            pw.stop()
            srv.close()

    def test_refusal_line(self):
        self.assertTrue(planwatch.refused_by(b'{"Event":"Alert","Msg":"Exceed the maximum number of connections","Type":"error"}'))
        self.assertFalse(planwatch.refused_by(b'{"Event":"Alert","Msg":"Star lost"}'))
        self.assertFalse(planwatch.refused_by(b'not json'))


class StubRelays:
    """relay.Relays with a fixed answer."""

    def __init__(self, table):
        self.table, self.forgot = table, 0

    def find(self, host):
        return self.table.get(host)

    def forget(self):
        self.forgot += 1


class Relay(unittest.TestCase):
    def answer(self):
        """An mDNS answer like the monitor's: PTR, SRV (port 8080), TXT relay=1."""
        import struct
        def name(n):
            return b"".join(bytes([len(p)]) + p.encode() for p in n.split(".")) + b"\0"
        inst = "Astro Rig Monitor._arm._tcp.local"
        def rr(n, t, data):
            return name(n) + struct.pack(">HHIH", t, 0x8001, 120, len(data)) + data
        txt = b"".join(bytes([len(x)]) + x for x in (b"version=0.3.25", b"path=/", b"relay=1"))
        body = (rr("_arm._tcp.local", 12, name(inst)) + rr(inst, 33, struct.pack(">3H", 0, 0, 8080) + name("mac.local"))
                + rr(inst, 16, txt))
        return struct.pack(">6H", 0, 0x8400, 0, 3, 0, 0) + body

    def test_parse(self):
        self.assertEqual(relay.parse(self.answer()), [(8080, {"version": "0.3.25", "path": "/", "relay": "1"})])
        self.assertTrue(relay.query().endswith(b"\x00\x0c\x80\x01"))

    def test_find(self):
        t = [0.0]
        calls = []
        table = [{"rig": "refractor", "asiair": "192.168.1.50", "4400": 14400, "4700": 14700},
                 {"rig": "newton", "asiair": "192.168.1.51", "4400": 14401, "4700": 14701}, "junk"]
        def fetch(addr, port):
            calls.append((addr, port))
            return table if addr == "192.168.1.10" else []
        r = relay.Relays(browse=lambda: [("192.168.1.10", 8080)], fetch=fetch, now=lambda: t[0],
                         scan=lambda: self.fail("no scan when Bonjour found it"))
        self.assertEqual(r.find("192.168.1.51"), ("192.168.1.10", 14401))
        self.assertIsNone(r.find("192.168.1.52"))
        self.assertEqual(len(calls), 2, "the monitor found and this computer, once")
        t[0] = relay.CACHE_S + 1
        r.find("192.168.1.50")
        self.assertEqual(len(calls), 4, "looks again after a while")
        r.forget()
        r.find("192.168.1.50")
        self.assertEqual(len(calls), 6)

    def test_scan_when_bonjour_finds_nothing(self):
        """Windows Firewall and Docker bridges stop Bonjour answers: look round the network."""
        t, scans, calls = [0.0], [], []
        table = [{"rig": "newton", "asiair": "192.168.1.51", "4400": 14401, "4700": 14701}]
        def fetch(addr, port):
            calls.append(addr)
            return table if addr == "192.168.1.10" else []
        def scan():
            scans.append(t[0])
            return [("192.168.1.1", 8080), ("192.168.1.10", 8080)]
        r = relay.Relays(browse=lambda: [], fetch=fetch, now=lambda: t[0], scan=scan)
        self.assertEqual(r.find("192.168.1.51"), ("192.168.1.10", 14401))
        self.assertEqual(len(scans), 1)
        t[0] = relay.CACHE_S + 1
        calls.clear()
        self.assertEqual(r.find("192.168.1.51"), ("192.168.1.10", 14401))
        self.assertEqual(len(scans), 1, "remembers where the monitor is")
        self.assertIn("192.168.1.10", calls)
        none = relay.Relays(browse=lambda: [], fetch=lambda a, p: [], now=lambda: t[0], scan=scan)
        scans.clear()
        none.find("192.168.1.51")
        none.forget()
        none.find("192.168.1.51")
        self.assertEqual(len(scans), 1, "no monitor: look round at most every few hours")
        t[0] += relay.SCAN_S
        none.forget()
        none.find("192.168.1.51")
        self.assertEqual(len(scans), 2)


class Dawn(unittest.TestCase):
    def test_london_december(self):
        utc = lambda h, m=0: _dt.datetime(2026, 12, 5, h, m, tzinfo=_dt.timezone.utc).timestamp()
        self.assertFalse(sun.is_dawn(utc(3), 51.5, 0, -18))
        self.assertTrue(sun.is_dawn(utc(7), 51.5, 0, -18))
        self.assertFalse(sun.is_dawn(utc(17), 51.5, 0, -18), "dusk isn't dawn")

    def test_london_midsummer(self):
        utc = lambda h: _dt.datetime(2026, 6, 21, h, tzinfo=_dt.timezone.utc).timestamp()
        self.assertFalse(sun.is_dawn(utc(23) - 86400, 51.5, 0, -18))
        self.assertTrue(sun.is_dawn(utc(3), 51.5, 0, -18), "the sun never reaches -18 in June")


def cfg_for(**sched):
    return config_mod.from_dict({"wait": {"quiet_minutes": 10},
                                 "schedule": {"at": "08:00", "catchup_until": "18:00", **sched}})


class Decide(unittest.TestCase):
    NIGHT = _dt.datetime(2026, 12, 4, 12)

    def at(self, h, m=0):
        d = self.NIGHT + _dt.timedelta(days=1 if h < 12 else 0)
        return d.replace(hour=h, minute=m)

    def rig(self, online=True, change=None):
        return early.RigNight(online=online, last_change=change.timestamp() if change else None)

    def test_plan_end(self):
        c = cfg_for()
        rigs = {"mini": self.rig(change=self.at(1, 0)), "air": self.rig(online=False)}
        go, why = early.decide(c, rigs, {}, self.at(1, 5), "")
        self.assertFalse(go)
        self.assertIn("still saving", why)
        go, why = early.decide(c, rigs, {}, self.at(1, 20), "")
        self.assertFalse(go)
        self.assertIn("waiting for its plan to end", why)
        go, why = early.decide(c, rigs, {"mini": self.at(1, 2).timestamp()}, self.at(1, 20), "")
        self.assertTrue(go, why)
        stale = {"mini": self.at(1, 2).timestamp() - 86400}
        self.assertFalse(early.decide(c, rigs, stale, self.at(1, 20), "")[0], "last night's plan end")
        go, why = early.decide(c, rigs, {}, self.at(1, 20), "", listening={"mini": False})
        self.assertIn("mini: waiting for dawn (set your location)", why, "no relay: dawn")

    def test_every_active_rig_must_finish(self):
        c = cfg_for()
        rigs = {"mini": self.rig(change=self.at(1)), "air": self.rig(change=self.at(3))}
        plans = {"mini": self.at(1, 2).timestamp()}
        self.assertFalse(early.decide(c, rigs, plans, self.at(3, 30), "")[0])
        plans["air"] = self.at(3, 1).timestamp()
        self.assertTrue(early.decide(c, rigs, plans, self.at(3, 30), "")[0])
        rigs["idle"] = self.rig()             # on, but no frames tonight
        self.assertTrue(early.decide(c, rigs, plans, self.at(3, 30), "")[0])

    def test_dawn(self):
        rigs = {"mini": self.rig(change=self.at(5))}
        london = cfg_for(latitude=51.5, longitude=0.0)
        self.assertFalse(early.decide(london, rigs, {}, self.at(5, 30), "")[0])
        # 07:00 UTC is after astronomical dawn in London in December
        t7 = _dt.datetime(2026, 12, 5, 7, tzinfo=_dt.timezone.utc).astimezone().replace(tzinfo=None)
        if 0 < t7.hour < 8:
            self.assertTrue(early.decide(london, rigs, {}, t7, "")[0])
        self.assertIn("set your location", early.decide(cfg_for(), rigs, {}, self.at(7), "")[1])

    def test_not_when(self):
        rigs = {"mini": self.rig(change=self.at(1))}
        plans = {"mini": self.at(1, 2).timestamp()}
        self.assertFalse(early.decide(cfg_for(), {}, plans, self.at(2), "")[0], "nobody imaged")
        self.assertFalse(early.decide(cfg_for(), rigs, plans, self.at(2), "2026-12-04")[0], "done already")
        self.assertFalse(early.decide(cfg_for(early=False), rigs, plans, self.at(2), "")[0])
        self.assertFalse(early.decide(cfg_for(enabled=False), rigs, plans, self.at(2), "")[0])
        self.assertFalse(early.decide(cfg_for(), rigs, plans, self.at(9), "")[0], "daytime")

    def test_night_of(self):
        self.assertEqual(early.night_of(_dt.datetime(2026, 12, 5, 3)), "2026-12-04")
        self.assertEqual(early.night_of(_dt.datetime(2026, 12, 5, 21)), "2026-12-05")


class SettingsFile(unittest.TestCase):
    def test_location(self):
        c = config_mod.from_dict({"schedule": {"latitude": 51.48, "longitude": -0.01}})
        again = config_mod.from_dict(__import__("tomllib").loads(config_mod.dumps(c)))
        self.assertEqual((again.schedule.latitude, again.schedule.longitude), (51.48, -0.01))
        unset = config_mod.from_dict(__import__("tomllib").loads(config_mod.dumps(config_mod.Config())))
        self.assertIsNone(unset.schedule.latitude)
        for bad in ({"latitude": 95, "longitude": 0}, {"latitude": 51.5}, {"latitude": "51", "longitude": 0}):
            with self.assertRaises(config_mod.ConfigError):
                config_mod.from_dict({"schedule": bad})


class EarlyRun(Base):
    """The service through one night: imaging, the plan ending, the early download, and a quiet
    morning run."""

    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.cfg_path = os.path.join(self.home, "config.toml")
        cfg = self.cfg(schedule={"at": "08:00", "catchup_until": "18:00"}, wait={"quiet_minutes": 10, "timeout_minutes": 60})
        cfg.rigs[1].enabled = False
        cfg.rigs[0].host = "127.0.0.1"          # its guiding: the fake below
        self.fake = FakeGuiding()                # the monitor's relay for that rig
        self.port = mock.patch.object(relay.Relays, "find",
                                      lambda r, host: ("127.0.0.1", self.fake.port) if host == "127.0.0.1" else None)
        self.port.start()
        config_mod.save(cfg, self.cfg_path)
        self.svc = service.Service(self.cfg_path, self.home)
        old = _dt.datetime(2026, 11, 13, 10).timestamp()        # the fixture's frames: an old night
        for dp, _, fn in os.walk(self.rigs):
            for n in fn:
                os.utime(os.path.join(dp, n), (old, old))
        self.t = [0.0]
        self.svc.run_opts = {"sleep": lambda s: self.t.__setitem__(0, self.t[0] + s), "now": lambda: self.t[0]}
        self.sent = []
        real_start = self.svc.start_run
        self.svc.start_run = lambda **kw: real_start(wait=True, **kw)

    def tearDown(self):
        self.svc.planwatch.stop()
        self.port.stop()
        self.fake.close()
        super().tearDown()

    def test_one_night(self):
        night = _dt.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
        if _dt.datetime.now().hour < 12:
            night -= _dt.timedelta(days=1)
        at = lambda h, m=0: (night + _dt.timedelta(days=1 if h < 12 else 0)).replace(hour=h, minute=m)
        m = os.path.join(self.rigs, "mini", "Autorun", "Light", "M 33")
        new = lambda i: frame(f"{m}/Light_M 33_300.0s_Bin1_533MM_gain100_20261112-2{i}0000_-10.0C_0001.fit")
        def tick(when):
            self.svc.clock = lambda: when
            self.svc.tick(when)
        with mock.patch.object(service.notify, "send", lambda n, r, desk=None: self.sent.append(r)):
            tick(at(21))                                   # first look
            self.assertIn("no rig has saved frames tonight", self.svc.early_reason)
            new(1)
            tick(at(21, 6))
            self.assertIn("still saving", self.svc.early_reason)
            tick(at(21, 7))                                # not time to look again yet
            self.assertTrue(wait_for(lambda: getattr(self.svc.planwatch.get("ASIAIR mini"), "connected", False)),
                            "listening by now (in a real night, minutes have passed)")
            tick(at(21, 30))
            self.assertIn("waiting for its plan to end", self.svc.early_reason)
            self.assertTrue(wait_for(lambda: self.fake.clients))
            self.fake.send("StartGuiding", "GuideStep", "LoopingExposuresStopped")
            self.assertTrue(wait_for(lambda: self.svc.planwatch.get("ASIAIR mini").plan_ended))
            tick(at(21, 36))
            self.assertTrue(os.path.isfile(self.w("M 33_102ed", "2026-11-12",
                                                  "Light_M 33_300.0s_Bin1_533MM_gain100_20261112-210000_-10.0C_0001.fit")))
            st = self.svc.early_state()
            self.assertEqual((st["result"], st["night"]), ("ok", night.date().isoformat()))
            self.assertEqual(len(self.sent), 1, "the early download alerts once")
            tick(at(23))
            self.assertEqual(self.svc.early_reason, "done for tonight")
            self.assertEqual(len(self.sent), 1)
            # the morning run: nothing new, so no second alert
            tick(at(8, 0))
            self.assertEqual(self.svc.last()["result"], "ok", self.svc.last()["lines"])
            self.assertEqual(len(self.sent), 1, "no alert for a morning with nothing new")

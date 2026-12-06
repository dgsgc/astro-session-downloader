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

from asd import config as config_mod, early, frames, planwatch, service, sun  # noqa: E402
from test_engine import CAVE_TARGET, Base, frame  # noqa: E402

FLAT = "Flat_1.0ms_Bin1_533MM_gain100_20261112-180000_-10.0C_0001.fit"


class Flats(Base):
    def test_off_by_default(self):
        res = self.run_dl(check=True)
        self.assertIn("ASIAIR mini: 4 light frames on the ASIAIR, 1 flats (not copied: flats are off)", res.lines)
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

    def test_listens_to_a_fake_asiair(self):
        fake = FakeGuiding()
        pw = planwatch.PlanWatch()
        try:
            with mock.patch.object(planwatch, "PORT", fake.port):
                pw.watch({"mini": "127.0.0.1"})
                self.assertTrue(wait_for(lambda: pw.get("mini").connected and fake.clients))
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

    def test_nobody_there(self):
        pw = planwatch.PlanWatch()
        with mock.patch.object(planwatch, "PORT", 1), mock.patch.object(planwatch, "RECONNECT_S", 0.05):
            pw.watch({"air": "127.0.0.1"})
            time.sleep(0.3)
            self.assertFalse(pw.get("air").connected)
            pw.stop()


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
        self.fake = FakeGuiding()
        self.port = mock.patch.object(planwatch, "PORT", self.fake.port)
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
        with mock.patch.object(service.notify, "send", lambda n, r: self.sent.append(r)):
            tick(at(21))                                   # first look
            self.assertIn("no rig has saved frames tonight", self.svc.early_reason)
            new(1)
            tick(at(21, 6))
            self.assertIn("still saving", self.svc.early_reason)
            tick(at(21, 7))                                # not time to look again yet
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

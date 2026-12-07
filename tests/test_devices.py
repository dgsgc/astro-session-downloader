"""Each device type's frame rules, and whole downloads from pretend Seestar, Ekos, StellaVita and
"Other" folders. Never touches a real drive or device."""

import datetime as _dt
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from asd import config as config_mod, devices, early, engine, sources  # noqa: E402


def frame(path, size=4096):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(os.urandom(size))


SEESTAR = "MyWorks/M 81_sub/Light_M 81_10.0s_IRCUT_20261206-224521.fit"
EKOS = "M31/Light/Ha/M31_Light_Ha_300_secs_2026-12-06T22-15-05_001.fits"


class Rules(unittest.TestCase):
    def check(self, device, rel, kind, target=None, filt=None):
        d = devices.get(device)
        self.assertEqual(d.kind(rel), kind, rel)
        if target is not None:
            self.assertEqual(d.target(rel), target, rel)
        if filt is not None:
            self.assertEqual(d.filter(rel), filt, rel)

    def test_asiair_unchanged(self):
        self.check("asiair", "Autorun/Light/M 31/Light_M 31_120.0s_Bin1_2600MC_gain100_20261112-201000_-10.0C_0001.fit",
                   "light", "M 31", "")
        self.check("asiair", "Plan/Light/NGC 7000/Light_NGC 7000_300.0s_Bin1_533MM_O_gain100_20261112-201000_-10.0C_0001.fit",
                   "light", "NGC 7000", "OIII")
        self.assertIs(devices.get(""), devices.get("asiair"))

    def test_seestar(self):
        self.check("seestar", SEESTAR, "light", "M 81", "IRCUT")
        self.check("seestar", "MyWorks/NGC 7000_sub/Light_NGC 7000_20.0s_LP_20261206-231000.fit", "light", "NGC 7000", "LP")
        self.check("seestar", "MyWorks/M 81/Stacked_210_M 81_10.0s_IRCUT_20261206-235900.fit", None)
        self.check("seestar", "MyWorks/M 81/Stacked_210_M 81_10.0s_IRCUT_20261206-235900.jpg", None)
        self.check("seestar", "MyWorks/M 81_sub/Light_M 81_10.0s_IRCUT_20261206-224521_thn.jpg", None)
        # an unexpected name still lands under the folder's target
        self.check("seestar", "MyWorks/Moon_sub/frame0001.fit", "light", "Moon", "")

    def test_ekos(self):
        self.check("ekos", EKOS, "light", "M31", "Ha")
        self.check("ekos", "Pictures/M31/Light/M31_Light_L_120_secs_2026-12-06T22-15-05_002.fits", "light", "M31", "L")
        self.check("ekos", "M31/Light/M31_Light_300_secs_2026-12-06T22-15-05_003.fits", "light", "M31", "")
        self.check("ekos", "M31/Flat/Ha/M31_Flat_Ha_1_secs_2026-12-07T07-00-00_001.fits", "flat", "M31", "Ha")
        self.check("ekos", "M31/Dark/M31_Dark_300_secs_2026-12-07T07-00-00_001.fits", None)
        self.check("ekos", "M31/Bias/M31_Bias_0_secs_2026-12-07T07-00-00_001.fits", None)
        # no folders at all: from the file name
        self.check("ekos", "M42_Light_OIII_60_secs_2026-12-06T22-15-05_001.fits", "light", "M42", "OIII")

    def test_stellavita(self):
        self.check("stellavita", "DCIM/ToupTek/sequence/M31_Mosaic/M31_1/Light/Light_M31_1_60s_20261206-221500.fit",
                   "light", "M31_1")
        self.check("stellavita", "DCIM/ToupTek/image/NGC 7000/NGC7000_0001.fits", "light", "NGC 7000")
        self.check("stellavita", "DCIM/ToupTek/Live Stacking/LS_MasterLight_NGC5272_20260427_224246.fits", None)
        self.check("stellavita", "DCIM/ToupTek/sequence/Dark/Dark_60s_0001.fit", None)
        self.check("stellavita", "DCIM/ToupTek/sequence/M31/Flat/Flat_0001.fit", "flat")

    def test_other(self):
        self.check("other", "Comet C2026/frame_0001.fit", "light", "Comet C2026")
        self.check("other", "M33/2026-12-06/frame_0001.fit", "light", "M33")
        self.check("other", "M33/Light/frame_R_0001.fit", "light", "M33", "R")
        self.check("other", "Light/M33/frame_0001.fit", "light", "M33")
        self.check("other", "M33/Darks/dark_0001.fit", None)
        self.check("other", "M33/bias_0001.fit", None)
        self.check("other", "M33/stacked/result.fit", None)
        self.check("other", "M33/master_light.fit", None)
        self.check("other", "M33/notes.txt", None)


class Config(unittest.TestCase):
    def test_device_saved_and_checked(self):
        cfg = config_mod.from_dict({"rig": [{"name": "S50", "host": "10.0.0.8", "device": "seestar",
                                             "folder": "/MyWorks/"}]})
        self.assertEqual(cfg.rigs[0].device, "seestar")
        self.assertEqual(cfg.rigs[0].folder, "MyWorks")
        again = config_mod.from_dict(__import__("tomllib").loads(config_mod.dumps(cfg)))
        self.assertEqual((again.rigs[0].device, again.rigs[0].folder), ("seestar", "MyWorks"))
        with self.assertRaises(config_mod.ConfigError):
            config_mod.from_dict({"rig": [{"name": "X", "host": "h", "device": "toaster"}]})

    def test_old_settings_are_asiairs(self):
        cfg = config_mod.from_dict({"rig": [{"name": "mini", "host": "10.0.0.7"}]})
        self.assertEqual(cfg.rigs[0].device, "asiair")


class Downloads(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="asd-dev-")
        self.wip = os.path.join(self.tmp, "wip")
        os.makedirs(self.wip)
        r = lambda *p: os.path.join(self.tmp, "rigs", *p)
        frame(r("s50", SEESTAR))
        frame(r("s50", "MyWorks/M 81_sub/Light_M 81_10.0s_IRCUT_20261207-011000.fit"))
        frame(r("s50", "MyWorks/M 81/Stacked_210_M 81_10.0s_IRCUT_20261206-235900.fit"))
        frame(r("smate", "Pictures", EKOS))
        frame(r("smate", "Pictures/M31/Flat/Ha/M31_Flat_Ha_1_secs_2026-12-07T07-00-00_001.fits"))
        frame(r("smate", "Pictures/M31/Dark/M31_Dark_300_secs_2026-12-07T07-00-00_001.fits"))
        frame(r("sv", "DCIM/ToupTek/sequence/M31_Mosaic/M31_1/Light/Light_M31_1_60s_20261206-221500.fit"))
        frame(r("sv", "DCIM/ToupTek/Live Stacking/LS_MasterLight_M31_20261206_224246.fits"))
        frame(r("pc", "Comet C2026/frame_0001.fit"))
        frame(r("pc", "Comet C2026/darks/dark_0001.fit"))
        self.cfg = config_mod.from_dict({
            "download_root": self.wip, "min_free_gb": 0,
            "wait": {"quiet_minutes": 0, "poll_seconds": 1, "timeout_minutes": 1},
            "copy": {"flats": True, "retries": 0},
            "notify": {"desktop": False},
            "rig": [
                {"name": "Seestar", "scope": "s50", "device": "seestar", "path": r("s50")},
                {"name": "StellarMate", "scope": "rc8", "device": "ekos", "path": r("smate"), "folder": "Pictures"},
                {"name": "StellaVita", "scope": "fra", "device": "stellavita", "path": r("sv")},
                {"name": "PC", "scope": "c11", "device": "other", "path": r("pc")},
            ]})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_each_device(self):
        res = engine.Run(self.cfg, os.path.join(self.tmp, "state"), notify=lambda r: None, sleep=lambda s: None).run()
        self.assertEqual(res.result, "ok", res.lines)
        got = sorted(os.path.relpath(os.path.join(dp, n), self.wip).replace(os.sep, "/")
                     for dp, _, fn in os.walk(self.wip) for n in fn)
        comet = [g for g in got if g.startswith("Comet C2026_c11/")]
        self.assertEqual(len(comet), 1, got)            # the night comes from the file's time
        self.assertTrue(comet[0].endswith("/frame_0001.fit"))
        self.assertEqual([g for g in got if g not in comet], [
            "M 81_s50/2026-12-06/Light_M 81_10.0s_IRCUT_20261206-224521.fit",
            "M 81_s50/2026-12-06/Light_M 81_10.0s_IRCUT_20261207-011000.fit",
            "M31_1_fra/2026-12-06/Light_M31_1_60s_20261206-221500.fit",
            "M31_rc8/2026-12-06/Flats/Ha/M31_Flat_Ha_1_secs_2026-12-07T07-00-00_001.fits",
            "M31_rc8/2026-12-06/M31_Light_Ha_300_secs_2026-12-06T22-15-05_001.fits",
        ])

    def test_listing(self):
        rig = self.cfg.rigs[0]
        text = sources.listing(rig)
        self.assertIn("MyWorks/M 81/Stacked_210_M 81_10.0s_IRCUT_20261206-235900.fit", text)
        self.assertIn("seestar=light:M 81:IRCUT", text)
        self.assertIn("seestar=-", text)                 # the stacked image isn't a frame

    def test_dawn_not_plan_for_others(self):
        cfg = config_mod.from_dict({"download_root": self.wip,
                                    "rig": [{"name": "Seestar", "host": "h", "device": "seestar"}]})
        now = _dt.datetime(2026, 12, 7, 2, 0)
        rigs = {"Seestar": early.RigNight(online=True, last_change=now.timestamp() - 3600)}
        go, why = early.decide(cfg, rigs, {}, now, "")
        self.assertFalse(go)
        self.assertIn("waiting for dawn", why)


if __name__ == "__main__":
    unittest.main()

"""Download runs against fake ASIAIR folders. Never touches a real drive or ASIAIR.

    python -m unittest discover -s tests
"""

import datetime as _dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from asd import config as config_mod, copier, engine, frames, service, sources  # noqa: E402

# An ASIAIR can name a target folder "Sh2-155: Cave"; Windows can't create that, so the fake
# ASIAIR there uses a name it can, and the colon handling is only tested elsewhere.
CAVE_DIR, CAVE_TARGET = ("Sh2-155 Cave", "Sh2-155 Cave") if os.name == "nt" else ("Sh2-155: Cave", "Sh2-155_ Cave")
NGC = "Light_NGC 7000_300.0s_Bin1_533MM_gain100_{}_-10.0C_{:04d}.fit"


def frame(path, when=None, size=65536):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(os.urandom(size))
    if when:
        t = _dt.datetime.strptime(when, "%Y%m%d%H%M").timestamp()
        os.utime(path, (t, t))


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def fingerprint(root):
    out = []
    for dp, dn, fn in os.walk(root):
        for n in sorted(fn):
            p = os.path.join(dp, n)
            out.append((os.path.relpath(p, root), sha(p), os.stat(p).st_mtime))
        dn.sort()
    return sorted(out)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="asd-test-")
        self.rigs = os.path.join(self.tmp, "rigs")
        self.wip = os.path.join(self.tmp, "wip")
        os.makedirs(self.wip)
        m = os.path.join(self.rigs, "mini", "Autorun")
        frame(f"{m}/Light/NGC 7000/" + NGC.format("20261112-213015", 1))
        frame(f"{m}/Light/NGC 7000/" + NGC.format("20261112-235500", 2))
        frame(f"{m}/Light/NGC 7000/" + NGC.format("20261113-021500", 3))
        with open(f"{m}/Light/NGC 7000/" + NGC.format("20261112-213015", 1)[:-4] + "_thn.jpg", "w") as f:
            f.write("thumb")
        with open(f"{m}/Light/NGC 7000/._" + NGC.format("20261112-213015", 1), "w") as f:
            f.write("junk")
        frame(f"{m}/Flat/Flat_1.0ms_Bin1_533MM_gain100_20261112-180000_-10.0C_0001.fit")
        frame(f"{m}/Light/{CAVE_DIR}/Light_Sh2-155_300.0s_Bin1_533MM_gain100_20261112-220000_-10.0C_0001.fit")
        a = os.path.join(self.rigs, "air")
        frame(f"{a}/Plan/Light/NGC 7000/Light_NGC 7000_180.0s_Bin1_2600MC_gain100_20261113-013000_-10.0C_0001.fit")
        frame(f"{a}/Autorun/Light/Light_M 31_120.0s_Bin1_2600MC_gain100_20261112-201000_-10.0C_0001.fits")
        frame(f"{a}/Autorun/Light/M 81/frame-without-timestamp.fit", when="202611131000")
        frame(f"{a}/Autorun/Dark/Dark_300.0s_Bin1_2600MC_gain100_20261113-060000_-10.0C_0001.fit")
        self.src_before = fingerprint(self.rigs)
        self.state = os.path.join(self.tmp, "state")
        self.sleeps = []

    def tearDown(self):
        for dp, dn, fn in os.walk(self.rigs):
            for n in fn:
                os.chmod(os.path.join(dp, n), 0o644)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cfg(self, **kw):
        raw = {
            "download_root": self.wip, "min_free_gb": 0,
            "wait": {"quiet_minutes": 0, "poll_seconds": 1, "timeout_minutes": 1},
            "copy": {"retries": 2, "retry_seconds": 0},
            "notify": {"desktop": False},
            "rig": [
                {"name": "ASIAIR mini", "scope": "102ed", "path": os.path.join(self.rigs, "mini")},
                {"name": "2600MC Air", "scope": "sqa55", "path": os.path.join(self.rigs, "air")},
            ],
        }
        for k, v in kw.items():
            if isinstance(v, dict) and isinstance(raw.get(k), dict):
                raw[k] = {**raw[k], **v}
            else:
                raw[k] = v
        return config_mod.from_dict(raw)

    def run_dl(self, cfg=None, check=False, sleep=None):
        self.notified = []
        r = engine.Run(cfg or self.cfg(), self.state, check=check, notify=self.notified.append,
                       sleep=sleep or self.sleeps.append)
        return r.run()

    def w(self, *p):
        return os.path.join(self.wip, *p)


class FirstDownload(Base):
    def test_first_run(self):
        res = self.run_dl()
        self.assertEqual(res.result, "ok")
        self.assertEqual(res.copied, 7)
        f1 = self.w("NGC 7000_102ed", "2026-11-12", NGC.format("20261112-213015", 1))
        src1 = os.path.join(self.rigs, "mini/Autorun/Light/NGC 7000", NGC.format("20261112-213015", 1))
        self.assertTrue(os.path.isfile(f1))
        self.assertTrue(os.path.isfile(self.w("NGC 7000_102ed", "2026-11-12", NGC.format("20261113-021500", 3))),
                        "02:15 frame stays with the evening")
        self.assertTrue(os.path.isfile(self.w("NGC 7000_sqa55", "2026-11-12",
                        "Light_NGC 7000_180.0s_Bin1_2600MC_gain100_20261113-013000_-10.0C_0001.fit")))
        self.assertTrue(os.path.isfile(self.w("M 31_sqa55", "2026-11-12",
                        "Light_M 31_120.0s_Bin1_2600MC_gain100_20261112-201000_-10.0C_0001.fits")),
                        "target from the file name")
        self.assertTrue(os.path.isfile(self.w("M 81_sqa55", "2026-11-12", "frame-without-timestamp.fit")),
                        "night from the file time")
        self.assertTrue(os.path.isdir(self.w(f"{CAVE_TARGET}_102ed", "2026-11-12")), "colon replaced")
        allfiles = [n for _, _, fn in os.walk(self.wip) for n in fn]
        self.assertFalse([n for n in allfiles if n.endswith(".jpg")], "no thumbnails")
        self.assertFalse([n for n in allfiles if n.startswith(("Flat_", "Dark_"))], "no calibration frames")
        self.assertFalse([n for n in allfiles if n.startswith("._") or n.endswith(".partial")])
        self.assertEqual(sha(f1), sha(src1))
        self.assertEqual(int(os.stat(f1).st_mtime), int(os.stat(src1).st_mtime), "file time kept")
        self.assertIn(f"ASIAIR mini: 4 new (NGC 7000 3, {CAVE_TARGET} 1)", res.lines)
        self.assertEqual(res.title, "Frames downloaded")
        self.assertEqual(len(self.notified), 1)
        st = engine.load_json(os.path.join(self.state, "last-run.json"), {})
        self.assertEqual(st["result"], "ok")
        self.assertTrue(os.path.isfile(st["log"]))
        self.assertEqual(fingerprint(self.rigs), self.src_before, "ASIAIR folders unchanged")

    def test_second_run_nothing_new(self):
        self.run_dl()
        res = self.run_dl()
        self.assertEqual((res.result, res.copied, res.already), ("ok", 0, 7))
        self.assertIn("ASIAIR mini: no new frames", res.lines)
        self.assertEqual(res.title, "Frame download: no new frames")
        self.assertEqual(len(engine.load_json(os.path.join(self.state, "history.json"), [])), 2)


class Problems(Base):
    def test_conflict(self):
        self.run_dl()
        f1 = self.w("NGC 7000_102ed", "2026-11-12", NGC.format("20261112-213015", 1))
        with open(f1, "ab") as f:
            f.write(b"extra")
        size = os.path.getsize(f1)
        res = self.run_dl()
        self.assertEqual((res.result, res.conflicts), ("partial", 1))
        self.assertEqual(os.path.getsize(f1), size, "existing file untouched")
        self.assertEqual(res.title, "Frame download needs a look")

    def test_interrupted_copy_recovers(self):
        self.run_dl()
        f1 = self.w("NGC 7000_102ed", "2026-11-12", NGC.format("20261112-213015", 1))
        os.remove(f1)
        partial = os.path.join(os.path.dirname(f1), "." + os.path.basename(f1) + ".partial")
        with open(partial, "w") as f:
            f.write("garbage")
        res = self.run_dl()
        self.assertEqual((res.result, res.copied), ("ok", 1))
        self.assertFalse(os.path.exists(partial))

    def test_rig_not_set_up(self):
        cfg = self.cfg()
        cfg.rigs[1].path = ""
        res = self.run_dl(cfg)
        self.assertEqual(res.result, "partial")
        self.assertIn("2600MC Air: skipped (not set up)", res.lines)

    def test_one_rig_off(self):
        cfg = self.cfg()
        cfg.rigs[1].path, cfg.rigs[1].host, cfg.rigs[1].share = "", "192.0.2.1", "EMMC Images"
        res = self.run_dl(cfg)
        self.assertEqual(res.result, "ok")
        self.assertIn("2600MC Air: off", res.lines)

    def test_all_off_is_idle_even_without_drive(self):
        cfg = self.cfg(download_root=os.path.join(self.tmp, "missing"))
        for r in cfg.rigs:
            r.path = os.path.join(self.tmp, "share-not-mounted")
        res = self.run_dl(cfg)
        self.assertEqual((res.result, res.copied), ("idle", 0))
        self.assertEqual(res.title, "Frame download: nothing to download")
        self.assertEqual(self.run_dl(cfg, check=True).title, "Check: nothing to download")

    def test_rig_still_writing(self):
        cfg = self.cfg(wait={"quiet_minutes": 5, "timeout_minutes": 0})
        res = self.run_dl(cfg)
        self.assertEqual(res.result, "partial")
        self.assertTrue(any("frames still changing" in l for l in res.lines))

    def test_waits_until_quiet(self):
        clock = [1000.0]
        cfg = self.cfg(wait={"quiet_minutes": 10, "poll_seconds": 60, "timeout_minutes": 60})
        added = []

        def sleep(s):
            clock[0] += s
            if not added:      # a frame arrives during the first wait
                frame(os.path.join(self.rigs, "mini/Autorun/Light/NGC 7000", NGC.format("20261113-030000", 4)))
                added.append(1)
        r = engine.Run(cfg, self.state, sleep=sleep, now=lambda: clock[0])
        res = r.run()
        self.assertEqual(res.result, "ok")
        self.assertEqual(res.copied, 8, "the late frame is included")
        self.assertGreaterEqual(clock[0] - 1000, 600)

    def test_drive_not_connected(self):
        cfg = self.cfg(volume_path=os.path.join(self.tmp, "not-a-drive"))
        res = self.run_dl(cfg)
        self.assertEqual(res.result, "failed")
        self.assertIn("not connected", res.lines[0])
        self.assertEqual(os.listdir(self.wip), [])

    def test_folder_missing(self):
        res = self.run_dl(self.cfg(download_root=os.path.join(self.tmp, "nope")))
        self.assertEqual(res.result, "failed")

    def test_not_enough_space(self):
        res = self.run_dl(self.cfg(min_free_gb=10 ** 7))
        self.assertEqual(res.result, "failed")
        self.assertIn("Not enough space", res.lines[0])

    def flaky(self, fail_times, name_part):
        """Make reading frames whose name contains name_part fail, like a Wi-Fi drop mid-copy."""
        real = engine.open_source
        left = {"n": fail_times}

        class Flaky(sources.FolderSource):
            def open(self, rel):
                if name_part in rel and left["n"] > 0:
                    left["n"] -= 1
                    raise OSError("connection reset")
                return super().open(rel)

        def fake(rig):
            src = real(rig)
            return Flaky(src.root) if isinstance(src, sources.FolderSource) else src
        engine.open_source = fake
        self.addCleanup(setattr, engine, "open_source", real)

    def test_retry_then_success(self):
        self.flaky(1, "0001.fits")
        tries = []
        res = self.run_dl(sleep=tries.append)
        self.assertEqual((res.result, res.copied, res.failed), ("ok", 7, 0))
        self.assertEqual(len(tries), 1)

    def test_retry_keeps_failing(self):
        self.flaky(99, "0001.fits")
        tries = []
        res = self.run_dl(self.cfg(copy={"retries": 1}), sleep=tries.append)
        self.assertEqual((res.result, res.failed, res.copied), ("partial", 1, 6))
        self.assertEqual(len(tries), 1)
        self.assertFalse([n for _, _, fn in os.walk(self.wip) for n in fn if n.endswith(".partial")])

    def test_low_space_on_a_rig(self):
        res = self.run_dl(self.cfg(notify={"rig_low_gb": 10 ** 7}))
        self.assertEqual(res.result, "ok")
        self.assertEqual(res.low_space, ["ASIAIR mini", "2600MC Air"])
        self.assertIn("Space is running low on ASIAIR mini and 2600MC Air: delete the frames "
                      "you've already copied before the next night.", res.lines)

    def test_low_space_off(self):
        res = self.run_dl(self.cfg(notify={"rig_low_gb": 0}))
        self.assertEqual(res.low_space, [])
        self.assertFalse([l for l in res.lines if "running low" in l])

    def test_no_rigs(self):
        res = self.run_dl(self.cfg(rig=[]))
        self.assertEqual(res.result, "failed")


class CheckAndLayout(Base):
    def test_check_copies_nothing(self):
        self.run_dl()
        frame(os.path.join(self.rigs, "air/Autorun/Light/M 81/Light_M 81_60.0s_Bin1_2600MC_gain100_20261114-210000_-10.0C_0001.fit"))
        before = fingerprint(self.wip)
        hist = engine.load_json(os.path.join(self.state, "history.json"), [])
        res = self.run_dl(check=True)
        self.assertEqual(res.result, "check")
        self.assertEqual(fingerprint(self.wip), before)
        self.assertEqual(engine.load_json(os.path.join(self.state, "history.json"), []), hist, "not recorded")
        self.assertEqual(self.notified, [], "no alert")
        plan = {(p.rig, p.folder): (p.new, p.already) for p in res.plan}
        self.assertEqual(plan[("2600MC Air", "M 81_sqa55/2026-11-14")], (1, 0))
        self.assertEqual(plan[("ASIAIR mini", "NGC 7000_102ed/2026-11-12")], (0, 3))

    def test_custom_layout(self):
        res = self.run_dl(self.cfg(folder_layout="{year}/{night}/{target} ({rig})"))
        self.assertEqual(res.result, "ok")
        self.assertTrue(os.path.isdir(self.w("2026", "2026-11-12", "NGC 7000 (ASIAIR mini)")))

    def test_layout_cannot_escape_folder(self):
        self.assertEqual(frames.dest_rel("../../{target}/{night}", "M 31", "s", "2026-11-12", "r"),
                         "M 31/2026-11-12")

    def test_filter_from_name(self):
        f = frames.filter_for
        self.assertEqual(f("Light_IC 5070_300.0s_Bin1_533MM_O_gain100_20261027-183942_93deg_0.0C_0001.fit"), "OIII")
        self.assertEqual(f("Light_NGC 281_300.0s_Bin1_533MM_H_gain100_20261028-000159_93deg_0.0C_0001.fit"), "Ha")
        self.assertEqual(f("Light_M 31_120.0s_Bin1_2600MM_Lum_gain100_20261112-201000_-10.0C_0001.fit"), "Lum")
        # colour cameras: no filter
        self.assertEqual(f("Light_M 31_120.0s_Bin1_2600MC_gain100_20261112-201000_-10.0C_0001.fit"), "")
        self.assertEqual(f("Light_M 33_300.0s_Bin1_20261112-214006_267deg_0001.fit"), "")
        # file names without the camera and gain (an ASIAIR naming setting)
        self.assertEqual(f("Light_ASD Test_10.0s_Bin1_L_20261207-100526_278.4deg_0001.fit"), "L")
        self.assertEqual(f("Light_M 33_300.0s_Bin1_O_20261207-100526_0001.fit"), "OIII")
        self.assertEqual(f("Light_M 33_300.0s_Bin1_533MM_Ha_20261207-100526_0001.fit"), "Ha")
        self.assertEqual(f("Light_M 33_300.0s_Bin1_2600MC_20261207-100526_0001.fit"), "")
        self.assertEqual(f("Light_M 33_300.0s_Bin1_gain100_20261207-100526_-10.0C_0001.fit"), "")

    def test_target_from_name_with_ms_exposure(self):
        self.assertEqual(frames.target_for(
            "Autorun/Light_10 Lacertae_200.0ms_Bin1_533MM_8_gain100_20261114-193011_93deg_-0.5C_0001.fit"),
            "10 Lacertae")

    def test_project_and_filter_layout(self):
        lay = "KKRO/{project}/{target}/{night}/{filter}"
        self.assertEqual(frames.dest_rel(lay, "NGC 7000_1-2", "s", "2026-11-12", "r", "OIII"),
                         "KKRO/NGC 7000/NGC 7000_1-2/2026-11-12/OIII")
        self.assertEqual(frames.dest_rel(lay, "M 33", "s", "2026-11-12", "r", ""),
                         "KKRO/M 33/2026-11-12")
        self.assertEqual(frames.project_for("Gum 12 Panel 3"), "Gum 12")


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("hdiutil"), "macOS only")
class ExFat(Base):
    """Most astro SSDs are exFAT: no hard links, and macOS adds ._ files."""

    def setUp(self):
        super().setUp()
        self.img = os.path.join(self.tmp, "t.dmg")
        self.vol = os.path.join(self.tmp, "vol")
        os.makedirs(self.vol)
        subprocess.run(["hdiutil", "create", "-quiet", "-size", "32m", "-fs", "ExFAT", "-volname", "ASDTEST",
                        "-o", self.img], check=True)
        subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", self.vol, self.img], check=True)
        self.wip = os.path.join(self.vol, "WIP")
        os.makedirs(self.wip)

    def tearDown(self):
        subprocess.run(["hdiutil", "detach", "-quiet", "-force", self.vol])
        super().tearDown()

    def test_exfat(self):
        res = self.run_dl(self.cfg(download_root=self.wip, volume_path=self.vol))
        self.assertEqual((res.result, res.copied), ("ok", 7))
        names = [n for _, _, fn in os.walk(self.wip) for n in fn]
        self.assertFalse([n for n in names if n.startswith("._") or n.endswith(".partial")], names)
        res = self.run_dl(self.cfg(download_root=self.wip, volume_path=self.vol))
        self.assertEqual((res.result, res.already), ("ok", 7))


class Frames(unittest.TestCase):
    def test_rules(self):
        self.assertTrue(frames.is_light("Autorun/Light/M 31/a.FIT"))
        self.assertFalse(frames.is_light("Autorun/Light/M 31/a.jpg"))
        self.assertFalse(frames.is_light("Autorun/Flat/a.fit"))
        self.assertFalse(frames.is_light("Autorun/Light/Darks/a.fit"))
        self.assertFalse(frames.is_light("a.fit"))
        self.assertFalse(frames.is_light("Autorun/Light/.hidden/a.fit"))
        self.assertEqual(frames.target_for("Plan/Light/NGC 7000/x.fit"), "NGC 7000")
        self.assertEqual(frames.target_for("Autorun/Light/Light_M 31_120.0s_Bin1_x.fit"), "M 31")
        self.assertEqual(frames.target_for("Autorun/Light/odd.fit"), "Unknown")
        self.assertEqual(frames.night_date("Light_x_20260101-011500_0001.fit"), "2025-12-31")
        self.assertEqual(frames.night_date("Light_x_20261112-213015_0001.fit"), "2026-11-12")
        self.assertEqual(frames.safe_name('a:b*c?. '), "a_b_c_")


class Schedule(unittest.TestCase):
    def cfg(self):
        return config_mod.from_dict({"schedule": {"at": "08:00", "catchup_until": "18:00"}})

    def test_due(self):
        c = self.cfg()
        day = _dt.datetime(2026, 12, 3)
        at = lambda h, m=0: day.replace(hour=h, minute=m)
        self.assertFalse(service.due(c, None, at(7, 59)))
        self.assertTrue(service.due(c, None, at(8, 0)))
        self.assertFalse(service.due(c, None, at(18, 0)))
        done_today = {"result": "ok", "finished_epoch": at(8, 20).timestamp()}
        self.assertFalse(service.due(c, done_today, at(9)))
        yesterday = {"result": "ok", "finished_epoch": (at(8, 20) - _dt.timedelta(days=1)).timestamp()}
        self.assertTrue(service.due(c, yesterday, at(9)))
        failed = {"result": "failed", "finished_epoch": at(8, 0).timestamp()}
        self.assertFalse(service.due(c, failed, at(8, 30)))
        self.assertTrue(service.due(c, failed, at(9, 1)), "failed runs retry hourly")
        partial = {"result": "partial", "finished_epoch": at(8, 0).timestamp()}
        self.assertFalse(service.due(c, partial, at(12)), "partial doesn't repeat the alert")
        c.schedule.enabled = False
        self.assertFalse(service.due(c, None, at(9)))


class ConfigFile(unittest.TestCase):
    def test_round_trip(self):
        d = tempfile.mkdtemp()
        try:
            c = config_mod.from_dict({"download_root": "/x", "rig": [{"name": 'A "quoted" rig', "host": "h",
                                                                      "password": "p\\w"}]})
            p = os.path.join(d, "config.toml")
            config_mod.save(c, p)
            again = config_mod.load(p)
            self.assertEqual(again.rigs[0].name, 'A "quoted" rig')
            self.assertEqual(again.rigs[0].password, "p\\w")
            if os.name != "nt":
                self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
        finally:
            shutil.rmtree(d)

    def test_errors(self):
        with self.assertRaises(config_mod.ConfigError):
            config_mod.from_dict({"nonsense": 1})
        with self.assertRaises(config_mod.ConfigError):
            config_mod.from_dict({"schedule": {"at": "8am"}})

    def test_read_from_folder_needs_full_path(self):
        # A friend typed the share's name here; the app then looked for a folder of that name
        with self.assertRaises(config_mod.ConfigError) as e:
            config_mod.from_dict({"rig": [{"name": "SV", "host": "h", "path": "astrostation"}]})
        self.assertIn("full path", str(e.exception))
        full = os.path.abspath(os.sep + "Volumes" + os.sep + "rig")
        cfg = config_mod.from_dict({"rig": [{"name": "A", "path": " " + full + " "}]})
        self.assertEqual(cfg.rigs[0].path, full)
        self.assertEqual(config_mod.from_dict({"rig": [{"name": "A", "host": "h", "share": "s"}]}).rigs[0].path, "")

    def test_problems(self):
        self.assertEqual(len(config_mod.Config().problems()), 2)


class SharesParsing(unittest.TestCase):
    def test_parsers(self):
        mac = ("Share                                           Type    Comments\n"
               "-------------------------------\n"
               "EMMC Images                                     Disk    \n"
               "IPC$                                            Pipe    IPC Service\n\n2 shares listed\n")
        self.assertEqual(sources.parse_smbutil(mac), ["EMMC Images"])
        win = ("Shared resources at 192.168.1.50\n\nShare name   Type  Used as  Comment\n\n"
               "-------------------------------------------------------------------------------\n"
               "EMMC Images  Disk\nThe command completed successfully.\n")
        self.assertEqual(sources.parse_netview(win), ["EMMC Images"])
        self.assertEqual(sources.parse_smbclient("Disk|EMMC Images|\nIPC|IPC$|IPC Service\n"), ["EMMC Images"])


class WebPage(Base):
    """The settings page: viewing, saving, and refusing changes without the page's token."""

    def setUp(self):
        super().setUp()
        from asd import web
        self.cfg_path = os.path.join(self.tmp, "home", "config.toml")
        os.makedirs(os.path.dirname(self.cfg_path))
        self.svc = service.Service(self.cfg_path, os.path.dirname(self.cfg_path))
        self.httpd = web.serve(self.svc, "127.0.0.1", 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        page = urllib.request.urlopen(self.base + "/").read().decode()
        self.token = page.split('const TOKEN = "')[1].split('"')[0]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        super().tearDown()

    def post(self, path, body, token=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              "X-ASD-Token": self.token if token is None else token})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_settings_and_run(self):
        st = json.loads(urllib.request.urlopen(self.base + "/api/state").read())
        self.assertEqual(len(st["problems"]), 2)
        conf = config_mod.to_dict(self.cfg())
        code, j = self.post("/api/settings", {"config": conf}, token="wrong")
        self.assertEqual(code, 403)
        self.assertFalse(os.path.exists(self.cfg_path))
        code, j = self.post("/api/settings", {"config": conf})
        self.assertEqual((code, j["problems"]), (200, []))
        self.assertEqual(len(config_mod.load(self.cfg_path).rigs), 2)
        code, j = self.post("/api/check", {})
        self.assertEqual(j["result"]["result"], "check")
        self.assertEqual(sum(p["new"] for p in j["result"]["plan"]), 7)
        code, _ = self.post("/api/run", {})
        self.assertEqual(code, 200)
        for _ in range(100):
            if not self.svc.running() and self.svc.last():
                break
            time.sleep(0.05)
        self.assertEqual(self.svc.last()["copied"], 7)
        st = json.loads(urllib.request.urlopen(self.base + "/api/state").read())
        self.assertEqual(st["history"][0]["result"], "ok")
        log = json.loads(urllib.request.urlopen(self.base + "/api/log").read())
        self.assertIn("Copied:", log["text"])

    def test_password_kept_when_masked(self):
        conf = config_mod.to_dict(self.cfg())
        conf["rig"][0]["password"] = "secret-pw"
        self.post("/api/settings", {"config": conf})
        st = json.loads(urllib.request.urlopen(self.base + "/api/state").read())
        self.assertNotIn("secret-pw", json.dumps(st))
        self.post("/api/settings", {"config": st["config"]})
        self.assertEqual(config_mod.load(self.cfg_path).rigs[0].password, "secret-pw")


if __name__ == "__main__":
    unittest.main()


class FirstSetup(Base):
    """The three-step page: only the newest night first, and older ones only when asked for."""

    def setUp(self):
        super().setUp()
        for night in ("20261015", "20261101"):
            frame(f"{self.rigs}/mini/Autorun/Light/NGC 7000/" + NGC.format(night + "-220000", 9))
            frame(f"{self.rigs}/mini/Autorun/Flat/Flat_1.0ms_Bin1_533MM_gain100_{night}-180000_-10.0C_0001.fit")
        self.home = os.path.join(self.tmp, "home", "config.toml")
        self.clock = [1e9]
        self.svc = service.Service(self.home, self.state)
        self.svc.run_opts = {"sleep": self.nap, "now": lambda: self.clock[0]}
        from asd import web
        self.app = web.App(self.svc)

    def nap(self, s):
        self.sleeps.append(s)
        self.clock[0] += s

    def raw(self, **kw):
        d = config_mod.to_dict(self.cfg(**kw))
        d["wait"] = {"quiet_minutes": 10, "poll_seconds": 60, "timeout_minutes": 60}
        return d

    def finish(self):
        for _ in range(500):
            if not self.svc.running():
                return self.svc.last()
            time.sleep(0.02)
        self.fail("still running")

    def names(self):
        return sorted(n for _, _, fn in os.walk(self.wip) for n in fn)

    def first(self, **kw):
        look = self.app.first_look({"config": self.raw(**kw)})
        d = self.raw(**kw)
        for r, seen in zip(d["rig"], look["rigs"]):
            r["since"] = seen["since"]
        return look, d

    def test_look_shows_the_newest_night_and_changes_nothing(self):
        self.assertTrue(self.app.state()["first_run"])
        look, _ = self.first()
        mini, air = look["rigs"]
        self.assertTrue(look["ok"])
        self.assertEqual((mini["night"], mini["new"], mini["older"]), ("2026-11-12", 4, 2))
        self.assertEqual(mini["targets"]["NGC 7000"], 3)
        self.assertEqual((air["night"], air["older"]), ("2026-11-12", 0))
        self.assertEqual(self.names(), [])
        self.assertFalse(os.path.exists(self.home))
        self.assertTrue(self.app.state()["first_run"], "looking isn't setting up")

    def test_older_nights_stay_until_asked_for(self):
        _, d = self.first()
        self.assertEqual(self.app.first_copy({"config": d})["problems"], [])
        last = self.finish()
        self.assertEqual((last["result"], last["copied"]), ("ok", 7))
        self.assertLessEqual(sum(self.sleeps), 60, "no ten-minute wait with someone watching")
        self.assertFalse(self.app.state()["first_run"])
        self.svc.start_run()                                # the next morning's own download
        self.assertEqual(self.finish()["copied"], 0, "the older frames must not arrive by themselves")
        self.app.older_nights()
        self.assertEqual(self.finish()["copied"], 2)
        self.assertEqual([r.since for r in config_mod.load(self.home).rigs], ["", ""])

    def test_old_flats_stay_too(self):
        _, d = self.first(copy={"flats": True})
        self.app.first_copy({"config": d})
        self.finish()
        self.assertFalse([n for n in self.names() if "20261015" in n or "20261101" in n])
        self.assertTrue([n for n in self.names() if n.startswith("Flat_") and "20261112" in n])

    def test_a_device_that_is_off_starts_from_last_night(self):
        self.svc.clock = lambda: _dt.datetime(2026, 11, 13, 11, 0)
        d = self.raw()
        d["rig"][1]["path"] = os.path.join(self.rigs, "switched-off")
        look = self.app.first_look({"config": d})
        self.assertEqual((look["rigs"][1]["state"], look["rigs"][1]["since"]), ("off", "2026-11-12"))
        self.assertEqual(look["rigs"][0]["new"], 4)

    def test_schedule_waits_for_the_first_copy(self):
        self.svc.paused = True
        os.makedirs(os.path.dirname(self.home))
        config_mod.save(self.cfg(), self.home)
        self.svc.reload()
        self.svc.cfg.schedule.plan_signal = False
        self.svc.tick(_dt.datetime(2026, 11, 13, 9, 0))
        self.assertFalse(self.svc.running())
        self.assertIsNone(self.svc.last())

    def test_the_starting_night_in_the_settings_file(self):
        cfg = self.cfg()
        self.assertNotIn("since", config_mod.dumps(cfg), "older versions refuse settings they don't know")
        cfg.rigs[0].since = "2026-11-12"
        self.assertIn('since = "2026-11-12"', config_mod.dumps(cfg))
        cfg.rigs[0].since = "yesterday"
        with self.assertRaises(config_mod.ConfigError):
            config_mod.from_dict(config_mod.to_dict(cfg))

    def test_docker_offers_the_shared_folders(self):
        from unittest import mock
        from asd import web
        self.assertEqual(self.app.folders()["folders"], [], "only in a container")
        for d in ("Astro", "@eaDir", ".hidden"):
            os.makedirs(os.path.join(self.wip, d))
        with mock.patch.dict(os.environ, {"ASD_CONTAINER": "1"}), mock.patch.object(web, "SHARED", self.wip):
            self.assertEqual(self.app.folders()["folders"], [self.wip, os.path.join(self.wip, "Astro")])

    def test_chooser_keeps_accented_folder_names(self):
        from unittest import mock
        from asd import web
        made = subprocess.run
        name = "/Volumes/Astrofotograf\u00eda \u0141\u00f3d\u017a/"
        def chooser(cmd, **kw):
            return made([sys.executable, "-c", f"import sys; sys.stdout.buffer.write({(name + chr(10)).encode()!r})"], **kw)
        for system in ("darwin", "win32"):
            with mock.patch.object(web.sys, "platform", system), mock.patch.object(web.subprocess, "run", chooser), \
                    mock.patch.object(web.os, "name", "nt" if system == "win32" else "posix"):
                got = self.app.pick_folder({"for": "download"})
            self.assertEqual(got["path"], name)

    def test_a_full_drive_is_seen_before_copying(self):
        look, _ = self.first(min_free_gb=10 ** 9)
        self.assertTrue(look["short"])

    def test_everything_is_copied_without_a_starting_night(self):
        self.assertEqual(self.run_dl().copied, 9)           # as every version before


class Grading(Base):
    def setUp(self):
        super().setUp()
        from tests.test_grade import star_field, write_fits
        d = os.path.join(self.rigs, "graded", "Autorun", "Light", "M 42")
        os.makedirs(d)
        for i in range(6):
            img = star_field(seed=i, w=300, h=200, n=60, **({"flux": 15.0, "sky": 1300.0} if i == 3 else {}))
            write_fits(f"{d}/Light_M 42_60.0s_Bin1_533MM_gain100_20261112-2200{i:02d}_-10.0C_000{i + 1}.fit", img,
                       {"EXPTIME": 60.0, "DATE-OBS": f"2026-11-12T22:00:{i:02d}"})

    def rig_cfg(self, **copy):
        return self.cfg(rig=[{"name": "Graded", "scope": "rc", "path": os.path.join(self.rigs, "graded")}],
                        copy={"grade": True, **copy})

    def test_flags_the_cloudy_frame(self):
        res = self.run_dl(self.rig_cfg())
        self.assertEqual(res.result, "ok", res.lines)
        self.assertEqual(res.graded, 6)
        self.assertEqual([f["reason"] for f in res.flagged], ["cloud"])
        self.assertIn("0004.fit", res.flagged[0]["file"])
        self.assertIn("Graded 6 frames: 1 to check (1 cloud). See Frame quality in the app.", res.lines)
        folders = [dp for dp, dn, fn in os.walk(self.wip) if "grades.csv" in fn]
        self.assertEqual(len(folders), 1)
        self.assertTrue(res.report.startswith(self.wip) and os.path.isfile(res.report))
        self.assertTrue(os.path.basename(res.report).startswith("Frame quality "))
        res = self.run_dl(self.rig_cfg())             # nothing new: nothing graded again
        self.assertEqual(res.graded, 0)

    def test_off_until_asked_for(self):
        self.assertFalse(config_mod.from_dict({}).copy.grade)
        cfg = self.rig_cfg()
        cfg.copy.grade = config_mod.Copy().grade
        res = self.run_dl(cfg)
        self.assertEqual(res.copied, 6)               # copying doesn't depend on it
        self.assertFalse([l for l in res.lines if l.startswith("Graded 6 frames") or "Frame quality" in l])
        self.assertEqual(res.graded, 0)
        self.assertFalse([dp for dp, dn, fn in os.walk(self.wip) if "grades.csv" in fn])

    def test_updating_keeps_it_on_and_new_installs_start_off(self):
        d = os.path.join(self.state, "home")
        os.makedirs(d)
        path = os.path.join(d, "config.toml")

        def loaded(text):
            with open(path, "w") as f:
                f.write(text)
            return config_mod.load(path).copy.grade
        self.assertTrue(loaded("[copy]\nretries = 2\n"))       # saved before the setting existed
        self.assertTrue(loaded(""))
        self.assertTrue(loaded("[copy]\ngrade = true\n"))
        self.assertFalse(loaded("[copy]\ngrade = false\n"))    # turned off: stays off
        config_mod.save(config_mod.Config(), path)             # a new install's first save
        self.assertFalse(config_mod.load(path).copy.grade)
        cfg = config_mod.load(path)
        cfg.copy.grade = True                                  # ticked on the page
        config_mod.save(cfg, path)
        self.assertTrue(config_mod.load(path).copy.grade)

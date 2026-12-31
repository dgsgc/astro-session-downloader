"""The Star Tracker Controller as a device: a pretend one on this computer, with a pretend camera card."""

import datetime as _dt
import http.server
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import unittest
import urllib.parse

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from asd import config as config_mod, devices, early, engine, grade, sources  # noqa: E402
from tests.test_grade import star_field  # noqa: E402

CARD = "/store_00020001/DCIM/100CANON"
NIGHT = _dt.datetime(2026, 12, 30, 22, 0)


def cr2(img, when=NIGHT, secs=180):
    """A file laid out like a CR2: a TIFF whose first picture is a full-size JPEG."""
    from PIL import Image
    b = io.BytesIO()
    Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).convert("RGB").save(b, "JPEG", quality=95)
    jpg = b.getvalue()
    # header 16, first directory (3 tags) 42, EXIF (2 tags) 30, exposure 8, date 20
    ifd, exif, exp, date, pic = 16, 58, 88, 96, 116
    def tags(*t):
        return struct.pack("<H", len(t)) + b"".join(struct.pack("<HHII", *x) for x in t) + struct.pack("<I", 0)
    out = b"II*\0" + struct.pack("<I", ifd) + b"CR\x02\0" + b"\0" * 4
    out += tags((0x111, 4, 1, pic), (0x117, 4, 1, len(jpg)), (0x8769, 4, 1, exif))
    out += tags((0x829A, 5, 1, exp), (0x9003, 2, 20, date))
    out += struct.pack("<II", secs * 10, 10) + when.strftime("%Y:%m:%d %H:%M:%S").encode() + b"\0"
    assert len(out) == pic
    return out + jpg


def photo(seed=0, jumped=False):
    img = star_field(n=150, sigma=1.8, w=900, h=700, sky=60, noise=2, flux=90, seed=seed)
    return cr2(0.6 * img + 0.4 * np.roll(img, (18, 24), (0, 1)) if jumped else img)


class FakeStc:
    def __init__(self):
        self.frames, self.data, self.asked = [], {}, []
        self.listed = 0
        self.camera, self.busy, self.old, self.cut = True, False, False, 0
        rig = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path, _, query = self.path.partition("?")
                q = urllib.parse.parse_qs(query)
                if path == "/frames" and not rig.old:
                    body = json.dumps({"v": 1, "camera": rig.camera, "busy": rig.busy, "frames": rig.frames}).encode()
                elif path == "/files" and rig.camera and not rig.busy:
                    rig.listed += 1
                    body = json.dumps({"files": [{"folder": f, "name": n} for f, n in rig.data]}).encode()
                elif path == "/file" and (q["folder"][0], q["name"][0]) in rig.data:
                    body = rig.data[q["folder"][0], q["name"][0]]
                    rig.asked.append(q["name"][0])
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if path == "/file" and rig.cut:          # the Wi-Fi drops part way
                    rig.cut -= 1
                    body = body[:len(body) // 2]
                self.wfile.write(body)

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.host = f"127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def add(self, name, data, when=NIGHT, kind="light", target="California", folder=CARD):
        self.data[folder, name] = data
        self.frames.append({"folder": folder, "name": name, "size": len(data), "time": when.timestamp(),
                            "kind": kind, "target": target, "exposure_s": 180})

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


class Stc(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="asd-stc-")
        self.root = os.path.join(self.tmp, "frames")
        os.makedirs(self.root)
        self.stc = FakeStc()
        self.cfg = config_mod.from_dict({
            "download_root": self.root, "min_free_gb": 0, "wait": {"quiet_minutes": 0}, "copy": {"retry_seconds": 0},
            "rig": [{"name": "Star Adventurer", "scope": "50mm", "device": "stc", "host": self.stc.host, "share": ""}]})

    def tearDown(self):
        self.stc.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_it(self, **k):
        return engine.Run(self.cfg, os.path.join(self.tmp, "state"), sleep=lambda s: None, **k).run()

    def files(self):
        return sorted(os.path.relpath(os.path.join(d, n), self.root).replace(os.sep, "/")
                      for d, _, fs in os.walk(self.root) for n in fs)

    def test_needs_only_an_address(self):
        self.assertEqual(self.cfg.problems(), [])
        self.cfg.rigs[0].host = ""
        self.assertEqual(self.cfg.problems(), ["Star Adventurer: needs an address."])

    def test_a_night_is_copied_like_any_other(self):
        self.stc.add("IMG_1967.CR2", b"a" * 5000)
        self.stc.add("IMG_1968.CR2", b"b" * 5000, NIGHT + _dt.timedelta(hours=5))        # after midnight: same night
        self.stc.add("IMG_2091.CR2", b"c" * 5000, NIGHT + _dt.timedelta(hours=6), target="Rosette: Cone panel 2")
        self.stc.add("IMG_2130.CR2", b"d" * 5000, kind="dark")
        self.stc.add("IMG_2140.CR2", b"e" * 5000, kind="flat")
        r = self.run_it()
        self.assertEqual((r.result, r.copied, r.failed), ("ok", 3, 0))
        want = ["California_50mm/2026-12-30/IMG_1967.CR2", "California_50mm/2026-12-30/IMG_1968.CR2",
                "Rosette_ Cone panel 2_50mm/2026-12-30/IMG_2091.CR2"]
        self.assertEqual(self.files(), want)
        p = os.path.join(self.root, *want[0].split("/"))
        self.assertAlmostEqual(os.path.getmtime(p), NIGHT.timestamp(), delta=2)
        self.stc.asked.clear()
        r = self.run_it()                                 # nothing is fetched twice
        self.assertEqual((r.copied, r.already, self.stc.asked), (0, 3, []))

    def test_flats_when_asked_for(self):
        self.cfg.copy.flats = True
        self.stc.add("IMG_1967.CR2", b"a" * 5000)
        self.stc.add("IMG_2140.CR2", b"e" * 5000, kind="flat")
        self.run_it()
        self.assertIn("California_50mm/2026-12-30/Flats/IMG_2140.CR2", self.files())

    def test_wifi_drop_is_tried_again(self):
        self.stc.add("IMG_1967.CR2", b"a" * 50000)
        self.stc.cut = 1
        r = self.run_it()
        self.assertEqual((r.result, r.copied, len(self.stc.asked)), ("ok", 1, 2))
        self.stc.add("IMG_1968.CR2", b"a" * 50000)
        self.stc.cut = 99
        r = self.run_it()
        self.assertEqual((r.result, r.failed), ("partial", 1))
        self.assertEqual(self.files(), ["California_50mm/2026-12-30/IMG_1967.CR2"])

    def test_waits_for_a_run_to_end(self):
        self.stc.add("IMG_1967.CR2", b"a" * 5000)
        self.stc.busy = True
        self.cfg.wait.quiet_minutes = 10
        t = [1000.0]

        def sleep(s):
            t[0] += s
            if t[0] > 1000 + 20 * 60:
                self.stc.busy = False
        r = engine.Run(self.cfg, os.path.join(self.tmp, "state"), sleep=sleep, now=lambda: t[0]).run()
        self.assertEqual(r.copied, 1)
        self.assertGreaterEqual(t[0], 1000 + 29 * 60)

    def test_night_watch_sees_a_run(self):
        self.stc.add("IMG_1967.CR2", b"a" * 5000)
        self.stc.busy = True
        w = early.NightWatch()
        for m in (0, 30):                                 # one long exposure: the list doesn't change
            now = NIGHT + _dt.timedelta(minutes=m)
            w.look(self.cfg, now)
            self.assertEqual(w.rigs["Star Adventurer"].last_change, now.timestamp())

    def test_what_can_be_wrong(self):
        self.stc.add("IMG_1967.CR2", b"a" * 5000)
        self.stc.camera = False
        r = self.run_it()
        self.assertEqual((r.result, r.need_bytes, self.stc.asked), ("partial", 0, []))
        self.assertIn("1 new photos, but its camera isn't connected", r.rigs[0].note)
        self.stc.camera = True
        self.run_it()
        self.stc.camera = False                           # nothing waiting on it: no need for the camera
        self.assertEqual(self.run_it().result, "ok")
        self.stc.camera, self.stc.old = True, True
        self.assertIn("update the Star Tracker Controller", self.run_it().rigs[0].note)
        self.stc.stop()
        self.assertEqual(self.run_it().rigs[0].state, "off")
        self.stc = FakeStc()

    def test_a_photo_without_a_size(self):
        self.stc.add("IMG_1.CR2", b"a" * 50000)
        self.stc.frames[0]["size"] = None
        self.stc.cut = 1                                  # still notices half a photo
        r = self.run_it()
        self.assertEqual((r.result, r.copied, r.bytes_copied, len(self.stc.asked)), ("ok", 1, 50000, 2))
        self.assertEqual((self.run_it().already, len(self.stc.asked)), (1, 2))

    def test_photos_no_longer_on_the_card(self):
        self.stc.add("IMG_1.CR2", b"a" * 5000)
        self.stc.add("IMG_2.CR2", b"b" * 5000)
        del self.stc.data[CARD, "IMG_1.CR2"]              # the list remembers it, the card doesn't
        r = self.run_it()
        self.assertEqual((r.result, r.copied, r.failed), ("ok", 1, 0))

    def test_card_is_not_listed_during_a_run(self):
        self.stc.add("IMG_1.CR2", b"a" * 5000)
        self.stc.busy = True
        s = sources.open_source(self.cfg.rigs[0])
        self.assertEqual((len(list(s.walk())), self.stc.listed), (1, 0))

    def test_no_target(self):
        d = devices.get("stc")
        self.stc.add("IMG_1.CR2", b"a" * 10, target="")
        s = sources.open_source(config_mod.Rig(device="stc", host=self.stc.host))
        rel = [e[0] for e in s.walk()][0]
        self.assertEqual((d.kind(rel), d.target(rel), d.filter(rel)), ("light", "Unknown", ""))

    def test_photos_are_graded(self):
        self.cfg.copy.grade = True
        for i in range(6):
            self.stc.add(f"IMG_{i:04d}.CR2", photo(i, jumped=i == 3), NIGHT + _dt.timedelta(minutes=3 * i))
        r = self.run_it()
        self.assertEqual((r.graded, [(f["file"], f["reason"]) for f in r.flagged]), (6, [("IMG_0003.CR2", "trailed (jump)")]))
        d = os.path.join(self.root, "California_50mm", "2026-12-30")
        g = grade.report(d)["groups"][0]
        self.assertEqual((g["night"], g["exposure_s"], len(g["rows"])), ("2026-12-30", 180.0, 6))
        self.assertTrue(grade.preview_png(os.path.join(d, "IMG_0003.CR2")).startswith(b"\x89PNG"))
        with open(r.report, encoding="utf-8") as f:
            self.assertIn("IMG_0003.CR2", f.read())


class Cr2(unittest.TestCase):
    def test_not_a_cr2(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "IMG_1.CR2")
            for junk in (b"", b"II*\0", b"x" * 500, b"II*\0" + b"\xff" * 500, photo()[:4000]):
                with open(p, "wb") as f:
                    f.write(junk)
                with self.assertRaises(grade.NotAFrame):
                    grade.read_image(p)

    def test_darks_and_flats_by_hand_are_left_out(self):
        self.assertEqual(grade._lights("/x/Darks", ["IMG_1.CR2", "Light_1.fit"]), ["Light_1.fit"])
        self.assertEqual(grade._lights("/x/Lights", ["IMG_1.CR2", "IMG_1.JPG"]), ["IMG_1.CR2"])


if __name__ == "__main__":
    unittest.main()

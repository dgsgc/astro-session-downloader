import json
import os
import tempfile
import unittest

import numpy as np

from asd import coverage
from tests.test_grade import write_fits

BLANK = np.full((20, 30), 1000.0)
ASIAIR = {"FILTER": "H", "EXPTIME": 300.0, "DATE-OBS": "2026-12-14T22:00:00", "RA": 314.7, "DEC": 44.3,
          "FOCALLEN": 765, "XPIXSZ": 3.76, "XBINNING": 2, "ROTATOR": 93, "INSTRUME": "ZWO ASI533MM Pro"}


class Coverage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def frame(self, name, **extra):
        p = os.path.join(self.d, name)
        write_fits(p, BLANK, {**ASIAIR, **extra})
        return p

    def test_unsolved_asiair_frame(self):
        r = coverage.frame_record(self.frame("Light_a.fit"), "102ED", "NGC 7000_1-2")
        self.assertEqual((r["rig"], r["target"], r["filter"], r["seconds"]), ("102ED", "NGC 7000_1-2", "Ha", 300.0))
        self.assertEqual((r["ra"], r["dec"], r["angle"], r["asiair_angle"], r["solved"]), (314.7, 44.3, None, 93.0, False))
        # XPIXSZ already includes binning: 30 px x 3.76 um / 765 mm
        self.assertAlmostEqual(r["w"], 30 * 3.76 / 765 * 206.265 / 3600, places=4)
        self.assertEqual(r["night"], coverage.night_of("2026-12-14T22:00:00"))

    def test_solved_frame_uses_the_solve(self):
        s = 1e-3                                             # degrees per pixel, north up, rotated 90
        r = coverage.frame_record(self.frame("Light_b.fit", CTYPE1="RA---TAN", CTYPE2="DEC--TAN", CRVAL1=10.0,
                                             CRVAL2=50.0, CRPIX1=15.5, CRPIX2=10.5, CD1_1=0.0, CD1_2=s,
                                             CD2_1=-s, CD2_2=0.0), "rig", "M 31")
        self.assertTrue(r["solved"])
        self.assertAlmostEqual(r["ra"], 10.0, places=4)
        self.assertAlmostEqual(r["dec"], 50.0, places=4)
        self.assertAlmostEqual(r["angle"], 90.0, places=2)
        self.assertAlmostEqual(r["w"], 0.03, places=4)
        self.assertNotIn("asiair_angle", r)

    def test_no_position_is_skipped(self):
        p = os.path.join(self.d, "Light_c.fit")
        write_fits(p, BLANK, {"FILTER": "L", "EXPTIME": 60.0})
        self.assertIsNone(coverage.frame_record(p, "rig", "x"))

    def test_fields_group_pointings_and_nights(self):
        idx = {}
        for i, (ra, night, filt) in enumerate([(314.7, "2026-12-14", "Ha"), (314.701, "2026-12-14", "Ha"),
                                               (314.7, "2026-12-15", "OIII"), (316.0, "2026-12-15", "Ha")]):
            idx[str(i)] = {"rig": "102ED", "target": "NGC 7000", "ra": ra, "dec": 44.3, "angle": None,
                           "asiair_angle": 93.0, "w": 1.4, "h": 0.9, "solved": False, "filter": filt,
                           "seconds": 300.0, "night": night}
        f = coverage.fields(idx)
        self.assertEqual(len(f), 2)
        self.assertEqual(f[0]["nights"], {"2026-12-14": {"Ha": [2, 600.0]}, "2026-12-15": {"OIII": [1, 300.0]}})
        self.assertEqual(f[0]["asiair_angle"], 93.0)

    def test_flips_and_unsolved_frames_join_solved_ones(self):
        base = {"rig": "r", "target": "IC 5070", "w": 0.9, "h": 0.9, "filter": "Ha", "seconds": 300.0,
                "night": "2026-12-14"}
        idx = {"a": {**base, "ra": 312.65, "dec": 44.35, "angle": 87.3, "solved": True},
               "b": {**base, "ra": 312.65, "dec": 44.35, "angle": 267.0, "solved": True},     # meridian flip
               "c": {**base, "ra": 312.89, "dec": 44.46, "angle": None, "asiair_angle": 93.0, "solved": False}}
        f = coverage.fields(idx)
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["ra"], f[0]["solved"], f[0]["nights"]["2026-12-14"]["Ha"][0]), (312.65, True, 3))
        self.assertNotIn("asiair_angle", f[0])

    def test_write(self):
        with tempfile.TemporaryDirectory() as state:
            coverage.note(state, {"a": coverage.frame_record(self.frame("Light_a.fit"), "102ED", "NGC 7000")})
            out = coverage.write(state, self.d)
            with open(out) as f:
                doc = json.load(f)
            self.assertEqual((doc["format"], doc["version"], len(doc["fields"])), ("atp-coverage", 1, 1))
            self.assertNotIn("filter", doc["fields"][0])


if __name__ == "__main__":
    unittest.main()

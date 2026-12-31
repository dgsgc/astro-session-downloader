import os
import tempfile
import unittest

import numpy as np

from asd import grade


def star_field(n=200, sigma=1.5, stretch=1.0, w=600, h=400, sky=1000.0, noise=10.0, seed=1, flux=3000.0):
    rng = np.random.default_rng(seed)
    img = rng.normal(sky, noise, (h, w))
    yy, xx = np.mgrid[0:h, 0:w]
    pos = np.random.default_rng(42)          # same stars in every frame
    for _ in range(n):
        y, x = pos.uniform(20, h - 20), pos.uniform(20, w - 20)
        f = flux * pos.uniform(0.5, 2)
        sx, sy = sigma * stretch, sigma
        img += f * np.exp(-((xx - x) ** 2 / (2 * sx * sx) + (yy - y) ** 2 / (2 * sy * sy)))
    return np.clip(img, 0, 65535)


def write_fits(path, img, extra=None):
    cards = [("SIMPLE", "T"), ("BITPIX", "16"), ("NAXIS", "2"), ("NAXIS1", str(img.shape[1])),
             ("NAXIS2", str(img.shape[0])), ("BZERO", "32768"), ("BSCALE", "1")]
    for k, v in (extra or {}).items():
        cards.append((k, f"'{v}'" if isinstance(v, str) else str(v)))
    head = "".join(f"{k:<8}= {v:>20}".ljust(80) for k, v in cards) + "END".ljust(80)
    head = head.ljust((len(head) + 2879) // 2880 * 2880)
    data = (np.round(img).astype(np.int32) - 32768).astype(">i2").tobytes()
    with open(path, "wb") as f:
        f.write(head.encode("ascii"))
        f.write(data)
        f.write(b"\0" * (-len(data) % 2880))


class Measure(unittest.TestCase):
    def test_reads_what_it_wrote(self):
        with tempfile.TemporaryDirectory() as d:
            img = star_field()
            write_fits(os.path.join(d, "a.fit"), img, {"FILTER": "Ha", "EXPTIME": 300.0})
            head, got = grade.read_fits(os.path.join(d, "a.fit"))
            self.assertEqual(head["FILTER"], "Ha")
            self.assertEqual(float(head["EXPTIME"]), 300.0)
            self.assertTrue(np.allclose(got, np.round(img)))

    def test_counts_stars_and_hfr_grows_with_blur(self):
        sharp = grade.measure(star_field(sigma=1.2))
        soft = grade.measure(star_field(sigma=2.4))
        self.assertGreater(sharp.stars, 150)
        self.assertLess(sharp.stars, 260)
        self.assertGreater(soft.hfr, sharp.hfr * 1.5)

    def test_trailed_stars_are_long(self):
        round_ = grade.measure(star_field(sigma=1.5))
        trailed = grade.measure(star_field(sigma=1.5, stretch=2.5))
        self.assertLess(round_.shape, 1.3)
        self.assertGreater(trailed.shape, 1.6)

    def test_trailing_is_stretch_in_one_direction(self):
        self.assertLess(grade.measure(star_field(sigma=1.8)).trail, 1.05)
        self.assertGreater(grade.measure(star_field(sigma=1.8, stretch=1.25)).trail, grade.TRAILED)

    def test_stretch_in_all_directions_is_not_trailing(self):
        # Tilt or coma: each star is long, but the left half one way and the right half the other.
        a, b = star_field(sigma=1.8, stretch=1.4), star_field(sigma=1.8, stretch=1.4, w=400, h=600).T
        both = np.concatenate([a, b], axis=1)
        m = grade.measure(both)
        self.assertGreater(m.shape, 1.2)
        self.assertLess(m.trail, grade.SLIGHT)

    def test_too_few_stars_cannot_tell(self):
        self.assertEqual(grade.measure(star_field(n=20, stretch=1.4)).trail, 0)

    def test_cloud_loses_stars(self):
        clear = grade.measure(star_field())
        cloud = grade.measure(star_field(flux=15.0, sky=1300.0))
        self.assertLess(cloud.stars, clear.stars * 0.6)

    def test_blank_frame(self):
        m = grade.measure(np.random.default_rng(0).normal(1000, 10, (300, 300)))
        self.assertLess(m.stars, 5)


class Flagging(unittest.TestCase):
    def rows(self, n=10):
        return [grade.Row(f"f{i}", stars=1000 + i, hfr=3.0 + i * 0.01, shape=1.1, background=900.0) for i in range(n)]

    def test_good_night_flags_nothing(self):
        rows = self.rows()
        grade.flag_group(rows)
        self.assertEqual([r.reason for r in rows if r.flag], [])

    def test_reasons(self):
        rows = self.rows()
        rows[1].stars, rows[1].background = 300, 1400.0
        rows[2].shape = 1.6
        rows[3].hfr = 4.5
        grade.flag_group(rows)
        got = {r.file: r.reason for r in rows if r.flag}
        self.assertEqual(got, {"f1": "cloud", "f2": "trailed", "f3": "soft stars"})

    def test_a_whole_night_trailed_is_flagged(self):
        rows = self.rows()
        for r in rows:
            r.trail = 1.2                       # all alike, so comparing them shows nothing
        grade.flag_group(rows)
        self.assertEqual({r.reason for r in rows}, {"trailed"})

    def test_slightly_trailed_night_is_noted_not_flagged(self):
        rows = self.rows()
        for r in rows:
            r.trail = 1.12
        grade.flag_group(rows)
        self.assertEqual([r for r in rows if r.flag], [])
        self.assertTrue(grade.slightly_trailed(rows))
        for r in rows:
            r.trail = 1.05
        self.assertFalse(grade.slightly_trailed(rows))
        for r in rows:
            r.trail = None                      # graded by an older version
        self.assertFalse(grade.slightly_trailed(rows))

    def test_small_groups_are_not_flagged(self):
        rows = self.rows(4)
        rows[0].stars = 10
        grade.flag_group(rows)
        self.assertFalse(any(r.flag for r in rows))

    def test_slow_fall_as_target_sinks_is_not_cloud(self):
        rows = self.rows(20)
        for i, r in enumerate(rows):
            r.stars = int(7000 - i * 120)      # 7000 down to 4700
        grade.flag_group(rows)
        self.assertFalse(any(r.flag for r in rows))


class Folder(unittest.TestCase):
    def test_grades_new_frames_only(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(6):
                write_fits(os.path.join(d, f"Light_M 31_60.0s_{i:04d}.fit"), star_field(seed=i, w=300, h=200, n=60),
                           {"FILTER": "L", "EXPTIME": 60.0, "DATE-OBS": f"2026-12-14T21:0{i}:00"})
            write_fits(os.path.join(d, "Flat_1.0ms_0001.fit"), star_field(n=0, w=100, h=100))
            g = grade.grade_folder(d)
            self.assertEqual((g.frames, g.measured), (6, 6))
            rows = grade.load_grades(d)
            self.assertGreater(rows["Light_M 31_60.0s_0000.fit"].stars, 0)
            self.assertNotIn("Flat_1.0ms_0001.fit", rows)
            g = grade.grade_folder(d)
            self.assertEqual(g.measured, 0)

    def test_reads_grades_saved_with_guiding_columns(self):
        """1.2.1 and earlier saved four guiding columns; those files still load, and are kept."""
        with tempfile.TemporaryDirectory() as d:
            head = "file,date_obs,filter,exposure_s,stars,hfr,shape,background,rms_total,rms_ra,rms_dec,star_lost,flag,reason"
            with open(os.path.join(d, grade.GRADES_FILE), "w") as f:
                f.write(head + "\nLight_a.fit,2026-12-14T21:00:00,L,60.0,500,3.1,1.1,900.0,1.9,1.2,1.4,2,check,cloud\n")
            r = grade.load_grades(d)["Light_a.fit"]
            self.assertEqual((r.stars, r.hfr, r.flag, r.reason), (500, 3.1, "check", "cloud"))
            self.assertEqual(grade.report(d)["check"], 1)
            write_fits(os.path.join(d, "Light_a.fit"), star_field(n=5, w=100, h=100))
            self.assertEqual(grade.grade_folder(d).measured, 1)             # once more, for its trailing
            self.assertEqual(grade.grade_folder(d).measured, 0)
            with open(os.path.join(d, grade.GRADES_FILE)) as f:
                self.assertNotIn("rms_total", f.readline())

    def test_grades_from_before_trailing_are_measured_again(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(6):
                write_fits(os.path.join(d, f"Light_{i}.fit"), star_field(sigma=1.8, stretch=1.25, seed=i))
            grade.grade_folder(d)
            old = grade.load_grades(d)
            for r in old.values():
                r.trail, r.flag, r.reason = None, "", ""
            grade.write_grades(d, list(old.values()))
            g = grade.grade_folder(d, stop=lambda: True)          # stopped: the old grades stay
            self.assertEqual((g.measured, g.frames), (0, 6))
            real = grade.read_fits
            grade.read_fits = lambda p: 1 / 0                     # can't be read just now: likewise
            try:
                self.assertEqual(grade.grade_folder(d).measured, 0)
            finally:
                grade.read_fits = real
            self.assertTrue(all(r.stars for r in grade.load_grades(d).values()))
            g = grade.grade_folder(d)
            self.assertEqual((g.measured, len(g.flagged)), (6, 6))
            self.assertEqual(g.slight, [""])
            self.assertEqual(grade.grade_folder(d).measured, 0)

    def test_unreadable_frame_is_listed_not_fatal(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "Light_x_0001.fit"), "wb") as f:
                f.write(b"not a fits file")
            g = grade.grade_folder(d)
            self.assertEqual(g.frames, 1)
            self.assertEqual(g.measured, 0)


class Jump(unittest.TestCase):
    """The stars printed twice, by a knock part way through the frame."""

    def jumped(self, px, part, seed=1, **k):
        img = star_field(n=150, sigma=1.8, w=900, h=700, seed=seed, **k)
        dy, dx = px
        return (1 - part) * img + part * np.roll(img, (dy, dx), (0, 1))

    def test_round_twice_is_still_caught(self):
        for px, part in (((18, 24), 0.3), ((0, -30), 0.5), ((-40, 45), 0.15)):
            img = self.jumped(px, part)
            m = grade.measure(img)
            self.assertAlmostEqual(grade.jump(img, m.hfr), np.hypot(*px), delta=3)

    def test_steady_frames_are_left_alone(self):
        for sigma in (1.2, 1.8, 4.0):
            for seed in range(4):
                img = star_field(n=150, sigma=sigma, w=900, h=700, seed=seed)
                self.assertEqual(grade.jump(img, grade.measure(img).hfr), 0, (sigma, seed))

    def test_a_few_stars_with_a_neighbour_dont_count(self):
        img = star_field(n=150, sigma=1.8, w=900, h=700)
        extra = np.roll(img, (15, 20), (0, 1)) - 1000
        extra[:, 180:] = 0                                # a fifth of the frame
        self.assertEqual(grade.jump(img + 0.5 * extra, 2.0), 0)

    def test_too_few_stars_or_too_small(self):
        self.assertEqual(grade.jump(star_field(n=20, w=900, h=700), 2.0), 0)
        self.assertEqual(grade.jump(star_field(w=200, h=200), 2.0), 0)

    def test_flagged_and_saved(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(6):
                write_fits(os.path.join(d, f"Light_{i}.fit"), self.jumped((18, 24), 0.3 if i == 3 else 0, seed=i))
            g = grade.grade_folder(d)
            self.assertEqual([(r.file, r.reason) for r in g.flagged], [("Light_3.fit", "trailed (jump)")])
            self.assertAlmostEqual(grade.load_grades(d)["Light_3.fit"].jump, 30, delta=3)
            self.assertEqual(grade.grade_folder(d).measured, 0)
        rows = [grade.Row("a", jump=30.0, trail=1.0), grade.Row("b", jump=0.0, trail=1.0)]
        grade.flag_group(rows)                            # too few to compare: a jump still shows
        self.assertEqual([r.reason for r in rows], ["trailed (jump)", ""])


class HotPixels(unittest.TestCase):
    def spoil(self, img, n=400):
        rng = np.random.default_rng(5)
        img = np.array(img, dtype=np.float32)
        img[rng.integers(0, img.shape[0], n), rng.integers(0, img.shape[1], n)] += 3000
        return img

    def test_hot_pixels_are_not_stars(self):
        sky = np.random.default_rng(1).normal(1000, 10, (600, 800)).astype(np.float32)
        self.assertLess(grade.measure(self.spoil(sky)).stars, 12)        # only the odd touching pair

    def test_real_stars_still_count(self):
        img = star_field(seed=3, w=800, h=600, n=120)
        clean, hot = grade.measure(img), grade.measure(self.spoil(img))
        self.assertGreater(clean.stars, 80)
        self.assertLess(abs(hot.stars - clean.stars), 0.15 * clean.stars)
        self.assertLess(abs(hot.hfr - clean.hfr), 0.1 * clean.hfr)


class ByHand(unittest.TestCase):
    def make(self, d, nights=2, n=6):
        for night in range(nights):
            for i in range(n):
                img = star_field(seed=night * 10 + i, w=300, h=200, n=60,
                                 **({"flux": 15.0, "sky": 1300.0} if (night, i) == (0, 2) else {}))
                write_fits(os.path.join(d, f"Light_M 31_60.0s_{night}{i:03d}.fit"), img,
                           {"FILTER": "L", "EXPTIME": 60.0, "DATE-OBS": f"2026-12-{10 + night}T22:0{i}:00"})

    def test_grades_a_tree_without_writing_in_it(self):
        with tempfile.TemporaryDirectory() as top, tempfile.TemporaryDirectory() as state:
            sub = os.path.join(top, "M 31", "L")
            os.makedirs(sub)
            self.make(sub)
            before = sorted(os.listdir(sub))
            seen = []
            res = grade.grade_tree(top, state, lambda d, t, w: seen.append((d, t)))
            self.assertEqual(sorted(os.listdir(sub)), before)          # nothing written there
            self.assertEqual((res["folders"], res["frames"], res["check"]), (1, 12, 1))
            self.assertEqual(seen[-1], (12, 12))
            s = grade.sessions(state, "")
            self.assertEqual([x["title"] for x in s], [os.path.basename(top) + "/M 31/L"])
            self.assertEqual(s[0]["nights"], ["2026-12-10", "2026-12-11"])
            folder, store = grade.resolve(state, "", s[0]["key"])
            rep = grade.report(folder, store)
            self.assertEqual([g["night"] for g in rep["groups"]], ["2026-12-10", "2026-12-11"])
            grade.forget_manual(state, s[0]["key"])
            self.assertEqual(grade.sessions(state, ""), [])

    def test_no_frames(self):
        with tempfile.TemporaryDirectory() as top, tempfile.TemporaryDirectory() as state:
            with self.assertRaises(ValueError):
                grade.grade_tree(top, state)

    def test_download_folders_stay_inside_the_download_folder(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(grade.resolve("", root, "d:../.."))
            self.assertIsNone(grade.resolve("", root, "m:nothing"))

    def test_report_is_one_file(self):
        from asd import report
        with tempfile.TemporaryDirectory() as top, tempfile.TemporaryDirectory() as state:
            self.make(top, nights=1)
            res = grade.grade_tree(top, state)
            html = report.build(state, "", res["keys"])
            self.assertIn("window.ASD_STATIC", html)
            self.assertIn("data:image/png;base64,", html)            # the flagged frame's preview
            self.assertNotIn('src="/icon.svg"', html)


class SummaryLine(unittest.TestCase):
    def test_says_when_a_set_is_slightly_trailed(self):
        from asd import engine
        res = engine.Result(result="ok", title="")
        res.graded, res.slight = 10, ["M 31/2026-12-30/Ha"]
        self.assertEqual(engine.grade_line(res), "Graded 10 frames: none to check. "
                         "Stars slightly trailed all through M 31/2026-12-30/Ha.")
        res.slight = []
        self.assertEqual(engine.grade_line(res), "Graded 10 frames: all look fine.")


class Alerts(unittest.TestCase):
    def test_report_attached_only_when_asked(self):
        from unittest import mock
        from asd import config as config_mod, notify
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "Frame quality 2026-12-15.html")
            with open(path, "w") as f:
                f.write("<html></html>")
            res = mock.Mock(title="Frames downloaded", lines=["Graded 6 frames: 1 to check (1 cloud)."],
                            result="ok", low_space=[], report=path)
            for attach, want in ((False, b"Graded"), (True, b"<html></html>")):
                cfg = config_mod.Notify(desktop=False, ntfy_url="https://ntfy.example/x", attach_report=attach)
                with mock.patch.object(notify, "_post") as post:
                    notify.send(cfg, res)
                data, head = post.call_args[0][1], post.call_args[0][2]
                self.assertTrue(data.startswith(want))
                self.assertEqual("Filename" in head, attach)


if __name__ == "__main__":
    unittest.main()

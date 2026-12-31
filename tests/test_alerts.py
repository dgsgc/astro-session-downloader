"""The alert the Mac app shows, and the results page it opens."""

import json
import os
import threading
import unittest
from unittest import mock

from asd import alerts, config as config_mod, engine, notify
from tests import test_phone


def result(kind="ok", **k):
    rig = engine.RigResult("rc6")
    rig.state, rig.copied, rig.targets = "ready", k.get("copied", 0), k.pop("targets", {})
    return engine.Result(result=kind, title="old title", lines=["line one", "line two"],
                         finished_epoch=1766560000.25, rigs=k.pop("rigs", [rig]), **k)


class Text(unittest.TestCase):
    def test_success(self):
        t = alerts.text(result(copied=31, targets={"FOV": 1, "NGC 2244": 30}, graded=65,
                               flagged=[{"reason": "cloud"}] * 8, low_space=["rc6"]))
        self.assertEqual(t, ("31 frames copied and checked", "NGC 2244, FOV · 8 to check · rc6 low on space"))

    def test_one_frame_all_fine(self):
        self.assertEqual(alerts.text(result(copied=1, targets={"M 31": 1}, graded=1)),
                         ("1 frame copied and checked", "M 31 · all look fine"))

    def test_nothing_new(self):
        self.assertEqual(alerts.text(result())[0], "No new frames")

    def test_problems_never_read_as_success(self):
        off = engine.RigResult("mini"); off.state = "skipped"
        t = alerts.text(result("partial", copied=9, failed=2, conflicts=1, rigs=[off]))
        self.assertEqual(t, ("The download needs a look",
                             "9 frames copied and checked · 2 failed · 1 name clash · mini skipped"))
        self.assertEqual(alerts.text(result("failed")), ("Download failed", "line one"))
        self.assertEqual(alerts.text(result("partial", failed=3))[1], "No frames copied · 3 failed")

    def test_link(self):
        self.assertEqual(alerts.link(result()), "/frames?run=1766560000.250")
        self.assertEqual(alerts.link(engine.Result(title="test")), "/")


class Desk(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(alerts.Desk, "app_installed", staticmethod(lambda: True))
        p.start(); self.addCleanup(p.stop)
        self.shown = threading.Event()

    def test_the_app_takes_it(self):
        d = alerts.Desk(wait_s=0.2)
        d.offer(result(copied=1), self.shown.set)
        self.assertEqual(d.waiting["title"], "1 frame copied and checked")
        self.assertTrue(d.take(d.waiting["id"]))
        self.assertFalse(d.take(1))
        self.assertIsNone(d.waiting)
        self.assertFalse(self.shown.wait(0.5))

    def test_plain_one_when_nobody_takes_it(self):
        d = alerts.Desk(wait_s=0.05)
        d.offer(result(), self.shown.set)
        self.assertTrue(self.shown.wait(5))
        self.assertIsNone(d.waiting)
        self.assertFalse(d.take(1))             # too late: it would show twice

    def test_a_second_alert_doesnt_lose_the_first(self):
        d = alerts.Desk(wait_s=0.1)
        d.offer(result(), self.shown.set)
        d.offer(result(copied=2), lambda: None)
        self.assertEqual(d.waiting["id"], 2)
        self.assertTrue(d.take(2))
        self.assertTrue(self.shown.wait(5))

    def test_straight_away_without_the_app(self):
        with mock.patch.object(alerts.Desk, "app_installed", staticmethod(lambda: False)):
            d = alerts.Desk()
            d.offer(result(), self.shown.set)
        self.assertTrue(self.shown.is_set())
        self.assertIsNone(d.waiting)

    def test_only_when_alerts_on_this_computer_are_on(self):
        d = mock.Mock()
        notify.send(config_mod.Notify(desktop=False), result(), d)
        d.offer.assert_not_called()
        notify.send(config_mod.Notify(desktop=True), result(), d)
        d.offer.assert_called_once()


class Results(test_phone.Phone):
    def results(self, query=""):
        code, text = self.ask("/api/results" + query)
        self.assertEqual(code, 200, text)
        return json.loads(text)["run"]

    def save(self, **k):
        r = result(**k)
        engine.save_status(self.tmp, r)
        return r

    def test_the_run_the_alert_was_about(self):
        r = self.save(copied=31, targets={"M 31": 31}, graded=31, graded_folders=["M 31/x/Ha"], low_space=["rc6"])
        later = result(copied=0); later.finished_epoch += 3600
        engine.save_status(self.tmp, later)             # a later look that found nothing
        for q in ("?" + alerts.link(r).split("?")[1], "", "?run="):
            got = self.results(q)
            self.assertEqual((got["copied"], got["keys"], got["low_space"]), (31, ["d:M 31/x/Ha"], ["rc6"]), q)
            self.assertEqual(got["rigs"][0]["targets"], {"M 31": 31})
        self.assertEqual(self.results(f"?run={later.finished_epoch}")["copied"], 0)
        self.assertIsNone(self.results("?run=5"))
        self.assertIsNone(self.results("?run=rubbish"))

    def test_history_from_an_older_version(self):
        self.assertEqual(self.results()["keys"], [])
        self.assertEqual(self.results()["result"], "partial")

    def test_a_phone_cant_see_it_or_take_alerts(self):
        self.switch(True)
        self.assertEqual(self.visitor(test_phone.HOME, test_phone.HOME), "view")
        self.assertEqual(self.ask("/api/take-alert", body={"id": 1}, token="wrong")[0], 403)
        self.assertNotIn("alert", self.app.view())

    def test_take_over_the_page(self):
        with mock.patch.object(alerts.Desk, "app_installed", staticmethod(lambda: True)):
            self.svc.alerts.offer(result(copied=3), lambda: None)
        waiting = json.loads(self.ask("/api/state")[1])["alert"]
        self.assertEqual(waiting["title"], "3 frames copied and checked")
        self.assertEqual(json.loads(self.ask("/api/take-alert", body={"id": waiting["id"]})[1]), {"ok": True})
        self.assertEqual(json.loads(self.ask("/api/take-alert", body={"id": waiting["id"]})[1]), {"ok": False})
        self.assertIsNone(json.loads(self.ask("/api/state")[1])["alert"])

    def test_log_of_that_run(self):
        os.makedirs(os.path.join(self.tmp, "logs"))
        path = os.path.join(self.tmp, "logs", "a.log")
        with open(path, "w") as f:
            f.write("hello")
        r = self.save(copied=1, log=path)
        self.assertEqual(json.loads(self.ask(f"/api/log?run={r.finished_epoch}")[1])["text"], "hello")
        self.assertEqual(json.loads(self.ask("/api/log?run=5")[1])["text"], "")


if __name__ == "__main__":
    unittest.main()

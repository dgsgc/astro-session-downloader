import unittest
from unittest import mock

from asd import config as config_mod, engine, notify


def result(kind, low=()):
    return engine.Result(result=kind, title="t", lines=["a"], low_space=list(low))


class OnlyProblems(unittest.TestCase):
    def sent(self, res):
        cfg = config_mod.Notify(desktop=False, ntfy_url="https://ntfy.example/x", only_problems=True)
        with mock.patch.object(notify, "ntfy") as ntfy:
            notify.send(cfg, res)
        return ntfy.called

    def test_quiet_when_all_is_well(self):
        self.assertFalse(self.sent(result("ok")))

    def test_problem_goes_to_the_phone(self):
        self.assertTrue(self.sent(result("partial")))

    def test_low_space_goes_to_the_phone(self):
        self.assertTrue(self.sent(result("ok", ["ASIAIR mini"])))


if __name__ == "__main__":
    unittest.main()

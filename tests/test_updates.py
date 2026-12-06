import json
import os
import tempfile
import unittest
from pathlib import Path

from asd import updates


class TestUpdates(unittest.TestCase):
    def test_newer(self):
        self.assertTrue(updates.newer("v1.0.1", "1.0.0"))
        self.assertTrue(updates.newer("1.10.0", "1.9.9"))
        self.assertFalse(updates.newer("v1.0.0", "1.0.0"))
        self.assertFalse(updates.newer("v0.9.0", "1.0.0"))
        self.assertFalse(updates.newer("nightly", "1.0.0"))

    def release(self, **j):
        d = tempfile.mkdtemp()
        p = Path(d) / "latest.json"
        p.write_text(json.dumps(j))
        self.addCleanup(lambda: (p.unlink(), os.rmdir(d)))
        return p.as_uri()

    def test_check(self):
        c = updates.Checker(url=self.release(tag_name="v99.0.0", html_url="https://example.com/r"))
        self.assertEqual(c.check(), {"version": "99.0.0", "url": "https://example.com/r"})
        c = updates.Checker(url=self.release(tag_name="v0.0.1", html_url="x"))
        self.assertIsNone(c.check())
        c = updates.Checker(url=self.release(tag_name="v99.0.0", prerelease=True))
        self.assertIsNone(c.check())

    def test_offline_keeps_last_answer(self):
        c = updates.Checker(url="file:///no/such/file.json")
        c.available = {"version": "9.9.9", "url": "u"}
        self.assertEqual(c.check(), {"version": "9.9.9", "url": "u"})


if __name__ == "__main__":
    unittest.main()

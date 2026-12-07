import unittest
from unittest import mock

from asd import discover


class TestDiscover(unittest.TestCase):
    def find(self, open_ports, names=None):
        names = names or {}
        with mock.patch.object(discover, "is_open", lambda h, p, timeout=0: (h, p) in open_ports), \
             mock.patch.object(discover, "name_of", lambda h: names.get(h, "")):
            return discover.find("10.0.0.2")

    def test_finds_asiair_and_seestar(self):
        j = self.find({("10.0.0.7", 4400), ("10.0.0.7", 445), ("10.0.0.8", 4700), ("10.0.0.8", 445),
                       ("10.0.0.9", 445)})
        self.assertEqual(j["found"], [{"host": "10.0.0.7", "device": "asiair", "name": ""},
                                      {"host": "10.0.0.8", "device": "seestar", "name": ""}])
        self.assertEqual(j["network"], "10.0.0.0/24")

    def test_known_by_name(self):
        j = self.find({("10.0.0.5", 445), ("10.0.0.6", 445), ("10.0.0.9", 445)},
                      {"10.0.0.5": "stellarmate", "10.0.0.6": "StellaVita-1234", "10.0.0.9": "nas"})
        self.assertEqual([(d["host"], d["device"]) for d in j["found"]],
                         [("10.0.0.5", "ekos"), ("10.0.0.6", "stellavita")])

    def test_guiding_port_without_sharing_is_not_listed(self):
        self.assertEqual(self.find({("10.0.0.7", 4400)})["found"], [])

    def test_public_address_refused(self):
        self.assertFalse(discover.find("8.8.8.8")["ok"])


if __name__ == "__main__":
    unittest.main()

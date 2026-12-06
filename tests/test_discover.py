import unittest
from unittest import mock

from asd import discover


class TestDiscover(unittest.TestCase):
    def test_finds_hosts_with_both_ports(self):
        open_ports = {("10.0.0.7", 4400), ("10.0.0.7", 445), ("10.0.0.9", 445)}
        with mock.patch.object(discover, "is_open", lambda h, p, timeout=0: (h, p) in open_ports):
            j = discover.find("10.0.0.2")
        self.assertEqual(j["found"], ["10.0.0.7"])
        self.assertEqual(j["network"], "10.0.0.0/24")

    def test_public_address_refused(self):
        self.assertFalse(discover.find("8.8.8.8")["ok"])


if __name__ == "__main__":
    unittest.main()

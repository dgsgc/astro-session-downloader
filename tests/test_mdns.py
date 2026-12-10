import socket
import struct
import unittest
from unittest import mock

from asd import mdns


def reply(name: str, addr: str, compress: bool = False) -> bytes:
    """An mDNS answer giving name's IPv4 address (optionally pointing back to the question's name)."""
    qname = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"
    head = struct.pack(">6H", 0, 0x8400, 1, 1, 0, 0)
    question = qname + struct.pack(">2H", 1, 1)
    owner = b"\xc0\x0c" if compress else qname
    record = owner + struct.pack(">HHIH", 1, 0x8001, 120, 4) + socket.inet_aton(addr)
    return head + question + record


class TestMdns(unittest.TestCase):
    def test_question_asks_for_ipv4_with_unicast_answer(self):
        q = mdns.question("2600air.local")
        self.assertEqual(q[12:], b"\x072600air\x05local\x00" + struct.pack(">2H", 1, 0x8001))

    def test_reads_answer(self):
        self.assertEqual(mdns.answer(reply("2600air.local", "192.168.1.228"), "2600air.local"),
                         "192.168.1.228")

    def test_reads_compressed_answer_any_case(self):
        self.assertEqual(mdns.answer(reply("2600Air.local", "10.0.0.7", compress=True), "2600air.local"),
                         "10.0.0.7")

    def test_ignores_answer_for_another_name(self):
        self.assertIsNone(mdns.answer(reply("other.local", "10.0.0.7"), "2600air.local"))

    def test_addresses_and_ordinary_names_pass_through(self):
        with mock.patch.object(mdns, "ask") as ask:
            self.assertEqual(mdns.resolve("192.168.1.205"), "192.168.1.205")
            self.assertEqual(mdns.resolve("nas.example.com"), "nas.example.com")
            ask.assert_not_called()

    def test_system_lookup_first(self):
        with mock.patch.object(socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.3", 0))]), \
             mock.patch.object(mdns, "ask") as ask:
            self.assertEqual(mdns.resolve("2600air.local"), "10.0.0.3")
            ask.assert_not_called()

    def test_asks_network_when_system_cannot(self):
        mdns._cache.clear()
        with mock.patch.object(socket, "getaddrinfo", side_effect=socket.gaierror), \
             mock.patch.object(mdns, "ask", return_value="192.168.1.228") as ask:
            self.assertEqual(mdns.resolve("2600air.local"), "192.168.1.228")
            self.assertEqual(mdns.resolve("2600AIR.local"), "192.168.1.228")    # cached
            ask.assert_called_once()

    def test_nobody_answers(self):
        mdns._cache.clear()
        with mock.patch.object(socket, "getaddrinfo", side_effect=socket.gaierror), \
             mock.patch.object(mdns, "ask", return_value=None):
            self.assertEqual(mdns.resolve("gone.local"), "gone.local")


if __name__ == "__main__":
    unittest.main()

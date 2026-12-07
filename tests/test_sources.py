"""SMB set-up details that differ by system. Never touches the network."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from asd import sources  # noqa: E402

try:
    import spnego
except ImportError:          # smbprotocol not installed: nothing to check
    spnego = None


@unittest.skipIf(spnego is None, "smbprotocol isn't installed")
class WindowsNtlm(unittest.TestCase):
    def setUp(self):
        self.original = spnego.client
        self.calls = []
        spnego.client = lambda *a, **kw: self.calls.append(kw)
        sources._NTLM_PATCHED = False

    def tearDown(self):
        spnego.client = self.original
        sources._NTLM_PATCHED = False

    def test_windows_uses_builtin_ntlm(self):
        # Windows' SSPI refuses the ASIAIR's guest login, so NTLM must not go through it.
        with mock.patch.object(sources.os, "name", "nt"):
            sources._smbclient()
            sources._smbclient()                      # patched once only
        spnego.client("guest", "", protocol="ntlm", options=spnego.NegotiateOptions.session_key)
        opts = self.calls[-1]["options"]
        self.assertTrue(opts & spnego.NegotiateOptions.use_ntlm)
        self.assertTrue(opts & spnego.NegotiateOptions.session_key)
        spnego.client("user", "pw", protocol="kerberos")
        self.assertNotIn("options", self.calls[-1])

    def test_other_systems_unchanged(self):
        with mock.patch.object(sources.os, "name", "posix"):
            sources._smbclient()
        spnego.client("guest", "", protocol="ntlm")
        self.assertNotIn("options", self.calls[-1])


class LoginMessages(unittest.TestCase):
    def test_guest_fallback_explained(self):
        # Samba turns a login it doesn't accept into a guest login; smbprotocol then refuses it
        e = Exception("SMB encryption or signing was required but session was authenticated as a guest "
                      "which does not support encryption or signing")
        self.assertIn("username or password is wrong", sources._smb_reason(e))


class FindShares(unittest.TestCase):
    def test_system_shares_left_out(self):
        # Windows' net view /all lists print$ as a Disk share on an ASIAIR
        with mock.patch.object(sources, "host_online", return_value=True), \
                mock.patch.object(sources, "_shares_smbutil", return_value=[]), \
                mock.patch.object(sources, "_shares_netview",
                                  return_value=["EMMC Images", "print$", "Udisk Images"]):
            self.assertEqual(sources.list_shares("10.0.0.5"), ["EMMC Images", "Udisk Images"])


if __name__ == "__main__":
    unittest.main()

"""The Windows alert: what it says, and what the link behind a click may open. The parts that need
Windows itself are stood in for."""

import os
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from asd import alerts, notify

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "windows"))
from asdwin import alert  # noqa: E402


class Toast(unittest.TestCase):
    def xml(self, *a, **k):
        script = notify.toast_script(*a, **k)
        quoted = re.search(r"LoadXml\('(.*?)'\)", script)[1]
        self.assertTrue(script.isascii())
        return script, ET.fromstring(quoted)

    def test_any_name_survives(self):
        for name in ("Thor\u2019s Helmet", "Barnard's Loop", 'a "b" <c> & d', "Čeština \u2018x\u2019 \u201b", "'); calc; ('"):
            script, x = self.xml(name, name + " · 3")
            self.assertEqual([t.text for t in x.iter("text")], [name, name + " · 3"])
            self.assertEqual(script.count("'") % 2, 0)
            self.assertNotIn("; calc", script.replace("&#39;); calc", ""))

    def test_link_and_name(self):
        script, x = self.xml("t", "b", "astro-session-downloader:run/5", "My.App")
        self.assertEqual((x.get("activationType"), x.get("launch")), ("protocol", "astro-session-downloader:run/5"))
        self.assertIn("CreateToastNotifier('My.App')", script)
        self.assertIsNone(self.xml("t", "b")[1].get("launch"))

    def test_store_app_uses_its_package_name(self):
        for package, want in (("", "dgsgc.AstroSessionDownloader"), ("Pub.App_x1", "Pub.App_x1!AstroSessionDownloader")):
            with mock.patch.object(notify, "windows_toast", return_value=True) as t:
                self.assertTrue(alert.show("t", "b", "/frames?run=5.250", package))
            t.assert_called_once_with("t", "b", "astro-session-downloader:run/5.250", want)

    def test_says_when_windows_refuses(self):
        with mock.patch.object(notify.subprocess, "run", return_value=mock.Mock(returncode=1, stderr=b"no")):
            with self.assertLogs("asd.notify", "WARNING"):
                self.assertFalse(notify.windows_toast("t", "b"))


class Link(unittest.TestCase):
    def test_there_and_back(self):
        for path in ("/frames?run=1766560000.250", "/"):
            self.assertEqual(alert.page(alert.link(path)), path)
        self.assertEqual(alert.page("ASTRO-SESSION-DOWNLOADER://run/12.5/"), "/frames?run=12.5")

    def test_nothing_else_gets_through(self):
        for bad in ("", "astro-session-downloader:", "astro-session-downloader:run/", "astro-session-downloader:run/1&x=2",
                    "astro-session-downloader:run/../api/state", "astro-session-downloader:settings", "http://example.com/",
                    "astro-session-downloader:run/1\n", "astro-session-downloader:run/1 --uninstall", "x astro-session-downloader:open",
                    "astro-session-downloader:run/\u0661", "--uninstall"):
            self.assertIsNone(alert.page(bad), bad)

    def test_how_it_was_started(self):
        self.assertIsNone(alert.asked([]))
        self.assertIsNone(alert.asked(["--uninstall"]))
        self.assertEqual(alert.asked(["--open", "astro-session-downloader:open"]), "astro-session-downloader:open")
        self.assertEqual(alert.asked(["astro-session-downloader:run/5"]), "astro-session-downloader:run/5")      # the Store app
        self.assertEqual(alert.asked(["--open"]), "")
        self.assertIsNone(alert.page(alert.asked(["--open", "x", "--uninstall"])))

    def test_same_names_everywhere(self):
        def read(*p):
            with open(os.path.join(ROOT, "windows", *p), encoding="utf-8") as f:
                return f.read()
        manifest, installer = read("msix", "AppxManifest.xml"), read("installer.iss")
        ET.fromstring(manifest)
        self.assertIn(f'<uap:Protocol Name="{alert.SCHEME}">', manifest)
        self.assertIn(f'<Application Id="{alert.STORE_APP}"', manifest)
        for key in (alert.ID_KEY, alert.LINK_KEY):
            self.assertIn(f'Subkey: "{key}"; Flags: dontcreatekey uninsdeletekey', installer)

    def test_registers_for_this_user(self):
        reg = mock.MagicMock()
        alert.register(r"C:\A b\python\pythonw.exe", r"C:\A b\alert-icon.png", reg)
        self.assertTrue(all(c.args[0] is reg.HKEY_CURRENT_USER for c in reg.CreateKeyEx.call_args_list))
        self.assertEqual(reg.SetValueEx.call_args.args[-1],
                         r'"C:\A b\python\pythonw.exe" -s -B -m asdwin.tray --open "%1"')


class Tray(unittest.TestCase):
    """The downloader inside the tray app shows it directly."""

    def offer(self, show):
        from tests.test_alerts import result
        plain, desk = mock.Mock(), alerts.Desk()
        desk.show = show
        desk.offer(result(copied=1), plain)
        return plain.called

    def test_shown_once(self):
        show = mock.Mock(return_value=True)
        self.assertFalse(self.offer(show))
        self.assertEqual(show.call_args.args[0], "1 frame copied and checked")
        self.assertEqual(show.call_args.args[2], "/frames?run=1766560000.250")

    def test_plain_one_if_it_cant(self):
        self.assertTrue(self.offer(mock.Mock(return_value=False)))
        with self.assertLogs("asd.alerts", "WARNING"):
            self.assertTrue(self.offer(mock.Mock(side_effect=OSError("no powershell"))))


if __name__ == "__main__":
    unittest.main()

import unittest
from unittest.mock import Mock
from host_gui import ScreenroomPageLauncher


class ScreenroomLauncherTests(unittest.TestCase):
    def test_auto_opens_once_and_throttles_reconnect(self):
        opener=Mock(return_value=True)
        clock=Mock(return_value=100)
        launcher=ScreenroomPageLauncher(opener,clock)
        first='http://127.0.0.1:12345/session-token/'
        second='http://127.0.0.1:23456/next-token/'
        self.assertTrue(launcher.open(first,automatic=True))
        self.assertFalse(launcher.open(first,automatic=True))
        clock.return_value=110
        self.assertFalse(launcher.open(second,automatic=True))
        clock.return_value=131
        self.assertTrue(launcher.open(second,automatic=True))
        self.assertEqual(opener.call_count,2)
        self.assertTrue(launcher.open(second))
        opener.assert_called_with(second,new=2)

    def test_only_local_sharing_pages_and_safe_browser_failure(self):
        opener=Mock(side_effect=OSError('browser unavailable'))
        launcher=ScreenroomPageLauncher(opener)
        for url in ('https://example.com/','http://127.0.0.1/','http://127.0.0.1:3/a/?x=1'):
            self.assertFalse(launcher.open(url,automatic=True))
        opener.assert_not_called()
        self.assertFalse(launcher.open('http://127.0.0.1:1234/token/'))
        opener.assert_called_once()

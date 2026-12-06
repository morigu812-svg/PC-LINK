"""Regression test: the normal distribution must never launch DirectWindow."""
import unittest
from unittest.mock import patch
import host_gui

class LauncherTests(unittest.TestCase):
    def test_distribution_always_starts_render_window(self):
        for argv in (['PC-LINK'], ['PC-LINK','--legacy-render'], ['PC-LINK','--direct-https']):
            with self.subTest(argv=argv), \
                 patch.object(host_gui.sys, 'argv', argv), \
                 patch.object(host_gui.host, 'configure_platform'), \
                 patch.object(host_gui.tk, 'Tk') as tk_root, \
                 patch.object(host_gui, 'HostWindow') as window, \
                 patch.object(host_gui.platform, 'system', return_value='Other'):
                host_gui.main()
                window.assert_called_once_with(tk_root.return_value)
                tk_root.return_value.mainloop.assert_called_once()

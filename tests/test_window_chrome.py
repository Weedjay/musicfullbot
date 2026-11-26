import ctypes
from ctypes import wintypes
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from musicfull.window_chrome import DesktopChrome, _maximized_outer_bounds
import musicfull.window_chrome as chrome


class WorkareaTests(unittest.TestCase):
    def test_maximize_fills_client_area_and_reserves_taskbar_at_any_edge(self):
        # Outer-to-client insets are measured, never fixed to one DPI/theme.
        for window, client, work, expected in (
            ((0, 0, 1920, 1030), (8, 8, 1912, 1022), (0, 0, 1920, 1030), (-8, -8, 1928, 1038)),
            ((0, 0, 1920, 1080), (12, 12, 1908, 1068), (50, 0, 1920, 1080), (38, -12, 1932, 1092)),
            ((-1920, -1080, 0, 0), (-1912, -1072, -8, -8), (-1920, -1040, 0, 0), (-1928, -1048, 8, 8)),
            ((0, 0, 1920, 1080), (8, 8, 1912, 1072), (0, 0, 1870, 1080), (-8, -8, 1878, 1088)),
            ((0, 0, 1920, 1030), (0, 0, 1920, 1030), (0, 0, 1920, 1030), (0, 0, 1920, 1030)),
        ):
            with self.subTest(work=work):
                self.assertEqual(_maximized_outer_bounds(
                    wintypes.RECT(*window), wintypes.RECT(*client), wintypes.RECT(*work)), expected)

    def test_maximized_client_fit_is_stable_on_subsequent_configures(self):
        window = wintypes.RECT(-8, -8, 1928, 1038)
        work = wintypes.RECT(0, 0, 1920, 1030)
        self.assertEqual(_maximized_outer_bounds(window, work, work), (-8, -8, 1928, 1038))

    def test_drag_posts_screen_coordinates_without_synchronous_send(self):
        for x, y in ((310, 180), (-1700, -240)):
            with self.subTest(x=x, y=y):
                native = SimpleNamespace(PostMessageW=Mock(return_value=1), ReleaseCapture=Mock(),
                                         SendMessageW=Mock(side_effect=AssertionError('Synchronous drag is unsafe')))
                frame = SimpleNamespace(_closed=False, _hwnd=0xABCDEF01234)
                event = SimpleNamespace(x_root=x, y_root=y)
                with patch.object(chrome.sys, 'platform', 'win32'), patch.object(chrome.ctypes.windll, 'user32', native):
                    DesktopChrome._drag(frame, event)
                expected_point = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
                native.PostMessageW.assert_called_once_with(frame._hwnd, 0x00A1, 2, expected_point)
                native.ReleaseCapture.assert_called_once_with()
                native.SendMessageW.assert_not_called()
                self.assertEqual(native.PostMessageW.argtypes,
                                 [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM])

    def test_closed_chrome_never_posts_drag(self):
        native = SimpleNamespace(PostMessageW=Mock(), ReleaseCapture=Mock(), SendMessageW=Mock())
        with patch.object(chrome.ctypes.windll, 'user32', native):
            DesktopChrome._drag(SimpleNamespace(_closed=True), SimpleNamespace())
        native.PostMessageW.assert_not_called()
        native.ReleaseCapture.assert_not_called()
        native.SendMessageW.assert_not_called()

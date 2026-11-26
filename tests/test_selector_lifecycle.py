"""Popup resource ownership without creating native windows."""
import ctypes
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import customtkinter as ctk
from musicfull.selectors import SearchableOptionMenu


class SelectorLifecycleTests(unittest.TestCase):
    def test_destroyed_popup_releases_its_two_scaling_registry_keys_only(self):
        root, popup, other = object(), object(), object()
        windows = {root: ['root callback'], popup: [], other: ['other callback']}
        dpi = {root: 1.25, popup: 1.25, other: 2.0}
        selector = SimpleNamespace(_popup=popup, _clear_popup_references=Mock())
        with patch.object(ctk.ScalingTracker, 'window_widgets_dict', windows), \
                patch.object(ctk.ScalingTracker, 'window_dpi_scaling_dict', dpi):
            SearchableOptionMenu._popup_destroyed(selector, SimpleNamespace(widget=popup))
        self.assertEqual(windows, {root: ['root callback'], other: ['other callback']})
        self.assertEqual(dpi, {root: 1.25, other: 2.0})
        selector._clear_popup_references.assert_called_once_with()

    def test_child_destroy_event_never_unregisters_its_popup(self):
        popup, child = object(), object()
        windows, dpi = {popup: ['callback']}, {popup: 1.25}
        selector = SimpleNamespace(_popup=popup, _clear_popup_references=Mock())
        with patch.object(ctk.ScalingTracker, 'window_widgets_dict', windows), \
                patch.object(ctk.ScalingTracker, 'window_dpi_scaling_dict', dpi):
            SearchableOptionMenu._popup_destroyed(selector, SimpleNamespace(widget=child))
        self.assertIn(popup, windows)
        self.assertIn(popup, dpi)
        selector._clear_popup_references.assert_not_called()

    def test_already_unregistered_popup_is_safe(self):
        popup = object()
        selector = SimpleNamespace(_popup=popup, _clear_popup_references=Mock())
        with patch.object(ctk.ScalingTracker, 'window_widgets_dict', {}), \
                patch.object(ctk.ScalingTracker, 'window_dpi_scaling_dict', {}):
            SearchableOptionMenu._popup_destroyed(selector, SimpleNamespace(widget=popup))
        selector._clear_popup_references.assert_called_once_with()

    def test_monitor_structure_type_is_reused_between_placement_queries(self):
        native = SimpleNamespace(MonitorFromWindow=Mock(return_value=123), GetMonitorInfoW=Mock(return_value=0))
        selector = SimpleNamespace(winfo_id=lambda: 456, winfo_vrootx=lambda: 0, winfo_vrooty=lambda: 0,
                                   winfo_vrootwidth=lambda: 1920, winfo_vrootheight=lambda: 1080)
        real_pointer = ctypes.POINTER
        with patch('musicfull.selectors.sys.platform', 'win32'), \
                patch('ctypes.windll', SimpleNamespace(user32=native), create=True), \
                patch('ctypes.WinDLL', return_value=native, create=True), \
                patch('ctypes.POINTER', wraps=real_pointer) as pointer:
            for _ in range(10):
                SearchableOptionMenu._screen_bounds(selector)
        types = {call.args[0] for call in pointer.call_args_list}
        self.assertLessEqual(len(types), 1, 'Fresh Structure types fill ctypes global pointer cache indefinitely.')


if __name__ == '__main__':
    unittest.main()

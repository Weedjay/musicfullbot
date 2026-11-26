"""Mock native popup placement without creating windows or using a monitor."""
import ctypes
from ctypes import wintypes
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from musicfull.selectors import SearchableOptionMenu, _move_windows_toplevel


class SelectorPlacementTests(unittest.TestCase):
    def test_negative_coordinates_move_native_wrapper_with_pointer_sized_handles(self):
        client = 0x123456789AB
        wrapper = 0xABCDEF01234
        window = SimpleNamespace(winfo_id=Mock(return_value=client))
        native = SimpleNamespace(GetAncestor=Mock(return_value=wrapper), SetWindowPos=Mock(return_value=1))
        with patch('ctypes.WinDLL', return_value=native, create=True) as load:
            self.assertTrue(_move_windows_toplevel(window, -1600, -300, 560, 471))
        load.assert_called_once_with('user32', use_last_error=True)
        native.GetAncestor.assert_called_once_with(client, 2)
        native.SetWindowPos.assert_called_once_with(wrapper, None, -1600, -300, 560, 471, 0x0014)
        self.assertEqual(native.GetAncestor.argtypes, [wintypes.HWND, wintypes.UINT])
        self.assertIs(native.GetAncestor.restype, wintypes.HWND)
        self.assertEqual(native.SetWindowPos.argtypes, [wintypes.HWND, wintypes.HWND,
                                                       ctypes.c_int, ctypes.c_int,
                                                       ctypes.c_int, ctypes.c_int, wintypes.UINT])
        self.assertIs(native.SetWindowPos.restype, wintypes.BOOL)

    def test_missing_native_wrapper_never_moves_client_child(self):
        native = SimpleNamespace(GetAncestor=Mock(return_value=0), SetWindowPos=Mock())
        window = SimpleNamespace(winfo_id=lambda: 1234)
        with patch('ctypes.WinDLL', return_value=native, create=True):
            self.assertFalse(_move_windows_toplevel(window, -800, 20, 500, 400))
        native.SetWindowPos.assert_not_called()

    def picker(self, origin):
        picker = SearchableOptionMenu.__new__(SearchableOptionMenu)
        picker._popup = SimpleNamespace(geometry=Mock(), update_idletasks=Mock())
        picker._option_list = SimpleNamespace()
        picker._filtered_values = list(range(11))
        picker._screen_bounds = lambda: (origin, 0, 1920, 1080)
        picker._px = round
        picker.winfo_width = lambda: 800
        picker.winfo_height = lambda: 38
        picker.winfo_rootx = lambda: origin + 100
        picker.winfo_rooty = lambda: 100
        return picker

    def test_positive_coordinates_keep_tk_geometry_without_native_move(self):
        picker = self.picker(0)
        with patch('musicfull.selectors.sys.platform', 'win32'), patch('musicfull.selectors._move_windows_toplevel') as move:
            picker._position_popup()
        picker._popup.geometry.assert_called_once_with('560x471+100+143')
        move.assert_not_called()

    def test_negative_monitor_uses_absolute_wrapper_placement(self):
        picker = self.picker(-1920)
        with patch('musicfull.selectors.sys.platform', 'win32'), patch('musicfull.selectors._move_windows_toplevel') as move:
            picker._position_popup()
        picker._popup.geometry.assert_called_once_with('560x471-1820+143')
        picker._popup.update_idletasks.assert_called_once_with()
        move.assert_called_once_with(picker._popup, -1820, 143, 560, 471)


if __name__ == '__main__':
    unittest.main()

"""Pure state checks; do not create Tk or launch the installation engine."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from installer import ui
from installer.ui import _centered_position, _progress_step_states


class InstallerProgressStepsTests(unittest.TestCase):
    def test_native_shortcuts_do_not_complete_configuration(self):
        self.assertEqual(_progress_step_states('shortcuts'),
                         ('complete', 'pending', 'active'))

    def test_configuration_keeps_already_created_shortcuts_complete(self):
        self.assertEqual(_progress_step_states('configuring'),
                         ('complete', 'active', 'complete'))

    def test_copying_only_activates_files(self):
        self.assertEqual(_progress_step_states('copying'),
                         ('active', 'pending', 'pending'))

    def test_native_operations_end_before_overall_confirmation(self):
        for phase in ('finalizing', 'completed'):
            with self.subTest(phase=phase):
                self.assertEqual(_progress_step_states(phase), ('complete',) * 3)

    def test_preparation_cancellation_rollback_and_unknown_do_not_show_checks(self):
        for phase in ('checking', 'backing-up', 'restoring', 'cancelling',
                      'cancelled', 'failed', 'blocked', 'unknown', ''):
            with self.subTest(phase=phase):
                self.assertEqual(_progress_step_states(phase), ('pending',) * 3)


class InstallerCenteringTests(unittest.TestCase):
    def test_centering_in_work_areas_with_negative_origins(self):
        cases = (
            ((0, 0, 1920, 1030), (1268, 900), (326, 65)),
            ((-1920, 0, 1920, 1030), (1268, 900), (-1594, 65)),
            ((0, -1080, 1920, 1030), (1268, 900), (326, -1015)),
            ((-1920, -1080, 1920, 1030), (1268, 900), (-1594, -1015)),
            ((-1920, 0, 800, 600), (1000, 720), (-1920, 0)),
        )
        for work_area, size, expected in cases:
            with self.subTest(work_area=work_area):
                self.assertEqual(_centered_position(work_area, size), expected)

    def test_win32_uses_absolute_coordinates_without_resizing_or_activation(self):
        window = SimpleNamespace(_hwnd=123, winfo_width=lambda: 1268,
                                 winfo_height=lambda: 900, geometry=Mock())
        user = SimpleNamespace(SetWindowPos=Mock(return_value=True))
        with patch.object(ui.sys, 'platform', 'win32'), patch.object(ui.ctypes, 'WinDLL', return_value=user):
            ui.InstallerWindow._center_window(window, (-1920, -1080, 1920, 1030))
        user.SetWindowPos.assert_called_once_with(123, None, -1594, -1015, 0, 0, 0x0015)
        self.assertEqual(user.SetWindowPos.restype, ui.wintypes.BOOL)
        window.geometry.assert_not_called()


if __name__ == '__main__':
    unittest.main()

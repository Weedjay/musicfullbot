"""Theme legibility and actual CTk progress timers without Tk or installation."""

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import customtkinter as ctk

from installer import art, ui


def _contrast(first, second):
    def luminance(color):
        channels = [int(color[index:index+2], 16)/255 for index in (1, 3, 5)]
        linear = [value/12.92 if value <= .04045 else ((value+.055)/1.055)**2.4 for value in channels]
        return sum(value*weight for value, weight in zip(linear, (.2126, .7152, .0722)))
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light+.05)/(dark+.05)


class _ProgressClock:
    # Exercise the dependency's real scheduling rules. The view must stop this
    # clock before displaying measured progress or destroying its parent.
    start = ctk.CTkProgressBar.start
    stop = ctk.CTkProgressBar.stop
    _internal_loop = ctk.CTkProgressBar._internal_loop

    def __init__(self):
        self._mode = 'determinate'
        self._loop_running = False
        self._loop_after_id = None
        self._determinate_value = self._indeterminate_value = 0
        self._determinate_speed = self._indeterminate_speed = 1
        self.jobs = {}
        self.serial = 0

    def after(self, milliseconds, callback):
        self.serial += 1
        name = 'progress-'+str(self.serial)
        self.jobs[name] = callback
        return name

    def after_cancel(self, name):
        self.jobs.pop(name, None)

    def _draw(self):
        pass

    def configure(self, *, mode):
        self._mode = mode

    def set(self, value):
        self._determinate_value = value

    def tick(self):
        for name, callback in list(self.jobs.items()):
            self.jobs.pop(name, None)
            callback()


class InstallerUIThemeTests(unittest.TestCase):
    def test_body_text_remains_readable_on_both_light_surfaces(self):
        self.assertGreater(_contrast(art.BG, '#000000'), 17)
        for surface in (art.BG, art.PANEL):
            for text in (art.TEXT, art.MUTED, art.ACCENT_TEXT):
                with self.subTest(text=text, surface=surface):
                    self.assertGreaterEqual(_contrast(text, surface), 4.5)
        self.assertGreaterEqual(_contrast(art.ON_ACCENT, art.ACCENT), 4.5)

    def test_decoration_resources_are_application_owned_and_scale_without_disk_writes(self):
        expected = Path(art.__file__).resolve().parent/'assets'
        with patch.object(art.sys, 'frozen', False, create=True):
            self.assertEqual(art.asset_path('brand_wave.png'), expected/'brand_wave.png')
        for size in (64, 180, 288):
            with self.subTest(size=size):
                logo = art.original_logo(size)
                self.assertEqual(logo.width, size)
                self.assertGreater(logo.height, 0)
                self.assertEqual(logo.mode, 'RGBA')

    def test_optional_font_is_private_once_and_missing_font_keeps_system_fallback(self):
        for registered, expected in ((0, 'Segoe UI'), (1, 'Manrope')):
            with self.subTest(registered=registered), patch.object(ui, '_FONT_ATTEMPTED', False), patch.object(ui, 'FONT', 'Segoe UI'):
                register = Mock(return_value=registered)
                gdi = Mock(AddFontResourceExW=register)
                with patch.object(ui.sys, 'platform', 'win32'), patch.object(ui.ctypes, 'WinDLL', return_value=gdi):
                    self.assertEqual(ui._load_private_font(), expected)
                    first_count = register.call_count
                    self.assertEqual(ui._load_private_font(), expected)
                fonts = set(art.asset_path('fonts').glob('*.ttf'))
                self.assertTrue(fonts)
                self.assertEqual(first_count, len(fonts))
                self.assertEqual(register.call_count, first_count)
                self.assertEqual({Path(call.args[0]) for call in register.call_args_list}, fonts)
                for call in register.call_args_list:
                    font_path, flags, reserved = call.args
                    self.assertTrue(Path(font_path).is_relative_to(Path(art.__file__).resolve().parent/'assets'))
                    self.assertEqual(flags, 0x10)  # FR_PRIVATE: no global font registration.
                    self.assertIsNone(reserved)


class InstallerUITimerTests(unittest.TestCase):
    def window(self):
        window = object.__new__(ui.InstallerWindow)
        window._destroyed = window._busy = False
        window.progress_bar = _ProgressClock()
        window.progress_percent = Mock()
        window.progress_message = Mock()
        window.progress_steps = [(Mock(), Mock()) for _ in range(3)]
        window.error_panel = Mock()
        window._show_page = Mock()
        window.set_busy = Mock(side_effect=lambda busy: setattr(window, '_busy', bool(busy)))
        return window

    def test_measured_progress_never_drifts_and_indeterminate_updates_keep_one_timer(self):
        window = self.window()
        for _ in range(4):
            window.show_progress(None, 'checking', 'Preparing fixture')
            self.assertEqual(len(window.progress_bar.jobs), 1)
            window.progress_bar.tick()
            self.assertEqual(len(window.progress_bar.jobs), 1)
        for value in (5, 43.7, 99):
            window.show_progress(value, 'copying', 'Measured native progress')
            self.assertEqual(window.progress_bar.jobs, {})
            window.progress_bar.tick()
            self.assertEqual(window.progress_bar._determinate_value, value/100)
        window.show_progress(None, 'restoring', 'Restoring fixture')
        self.assertEqual(len(window.progress_bar.jobs), 1)
        window.show_welcome()
        self.assertEqual(window.progress_bar.jobs, {})
        window.show_progress(None, 'finalizing', 'Finalizing fixture')
        window.show_success()
        self.assertEqual(window.progress_bar.jobs, {})

    def test_destroy_and_click_that_closes_cancel_real_progress_timer_once(self):
        window = self.window()
        window.show_progress(None, 'checking', 'Preparing fixture')
        parent = Mock(side_effect=lambda: self.assertEqual(window.progress_bar.jobs, {}))
        with patch.object(ctk.CTk, 'destroy', parent):
            button = Mock(_state='normal', _command=window.destroy)
            ui._Button._clicked(button)
            window.destroy()
        parent.assert_called_once()
        button.after.assert_not_called()
        self.assertEqual(window.progress_bar.jobs, {})


class InstallerDragTests(unittest.TestCase):
    def test_pointer_deltas_use_physical_coordinates_including_negative_monitors(self):
        cases = (
            ((100, 90, 30, 40), (165, 120), (95, 70)),
            ((-1800, -900, -1900, -1000), (-1700, -850), (-1800, -950)),
            ((-5, 5, -110, 20), (15, -15), (-90, 0)),
            ((1600, 1200, 1500, 1000), (1300, 975), (1200, 775)),
        )
        for anchor, pointer, expected in cases:
            with self.subTest(anchor=anchor, pointer=pointer):
                self.assertEqual(ui._dragged_position(anchor, pointer), expected)

    def test_native_motion_never_resizes_and_release_or_destroy_prevents_further_moves(self):
        window = SimpleNamespace(_destroyed=False, _drag_anchor=(-1800, -900, -1900, -1000),
                                 _hwnd=123, geometry=Mock())
        event = SimpleNamespace(x_root=-1700, y_root=-850)
        user = Mock(SetWindowPos=Mock(return_value=True))
        with patch.object(ui.sys, 'platform', 'win32'), patch.object(ui.ctypes, 'WinDLL', return_value=user):
            ui.InstallerWindow._drag_motion(window, event)
            user.SetWindowPos.assert_called_once_with(123, None, -1800, -950, 0, 0, 0x0015)
            ui.InstallerWindow._drag_end(window)
            ui.InstallerWindow._drag_motion(window, event)
            self.assertEqual(user.SetWindowPos.call_count, 1)
            window._drag_anchor = (-1800, -900, -1900, -1000)
            window._destroyed = True
            ui.InstallerWindow._drag_motion(window, event)
            self.assertEqual(user.SetWindowPos.call_count, 1)
        window.geometry.assert_not_called()
        user.PostMessageW.assert_not_called()
        user.SendMessageW.assert_not_called()
        user.ReleaseCapture.assert_not_called()

    def test_drag_anchor_uses_outer_native_rect_to_avoid_a_client_border_jump(self):
        window = SimpleNamespace(_destroyed=False, _hwnd=123, winfo_rootx=lambda: -1892, winfo_rooty=lambda: -992)
        def rectangle(handle, output):
            output._obj.left, output._obj.top = -1900, -1000
            return True
        user = Mock(GetWindowRect=Mock(side_effect=rectangle))
        with patch.object(ui.sys, 'platform', 'win32'), patch.object(ui.ctypes, 'WinDLL', return_value=user):
            ui.InstallerWindow._drag(window, SimpleNamespace(x_root=-1800, y_root=-900))
        self.assertEqual(window._drag_anchor, (-1800, -900, -1900, -1000))


if __name__ == '__main__':
    unittest.main()

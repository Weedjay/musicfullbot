from pathlib import Path
import json
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from installer.setup import SetupController


class FakeWindow:
    def __init__(self, path, **callbacks):
        self.callbacks = callbacks
        self.calls = []
        self._destroyed = False

    def after(self, *args):
        pass

    def show_progress(self, *args):
        self.calls.append(('progress', args))

    def show_success(self):
        self.calls.append(('success',))

    def show_error(self, *args):
        self.calls.append(('error', args))

    def show_cancelled(self, *args):
        self.calls.append(('cancelled', args))

    def destroy(self):
        self._destroyed = True


class FakeDestination:
    def trace_add(self, event, callback):
        self.callback = callback

    def set(self, path):
        self.callback()


class PathWindow(FakeWindow):
    def __init__(self, path, **callbacks):
        super().__init__(path, **callbacks)
        self.destination = FakeDestination()

    def set_install_path(self, path):
        self.destination.set(path)


class SetupControllerTests(unittest.TestCase):
    def setUp(self):
        prerequisite = patch('installer.setup.webview_runtime_status', return_value={
            'available': True, 'message': 'Fixture ready', 'download_url': 'https://developer.microsoft.com/'})
        prerequisite.start()
        self.addCleanup(prerequisite.stop)

    def controller(self, runner):
        return SetupController(window_factory=FakeWindow, runner=runner)

    def test_only_verified_result_opens_success_and_worker_never_touches_ui(self):
        observer_threads = []
        result = SimpleNamespace(success=True, cancelled=False, app_path=Path('app.exe'))
        def runner(path, desktop, callback, cancel, **kwargs):
            observer_threads.append(threading.current_thread())
            callback(SimpleNamespace(percent=43, phase='copying', message='real', cancelable=True))
            return result
        controller = self.controller(runner)
        controller.install('somewhere', True)
        controller.worker.join(2)
        self.assertNotIn(('success',), controller.window.calls)
        controller.drain()
        self.assertIn(('progress', (43, 'copying', 'real')), controller.window.calls)
        self.assertEqual(controller.window.calls[-1], ('success',))
        self.assertIsNot(observer_threads[0], threading.current_thread())

    def test_cancel_keeps_window_until_engine_finishes_rollback(self):
        entered, released = threading.Event(), threading.Event()
        result = SimpleNamespace(success=False, cancelled=True, message='cancelled', log_path=Path('log'))
        def runner(path, desktop, callback, cancel, **kwargs):
            entered.set()
            released.wait(2)
            return result
        controller = self.controller(runner)
        controller.install('somewhere', True)
        self.assertTrue(entered.wait(2))
        controller.cancel()
        self.assertTrue(controller.cancel_event.is_set())
        self.assertFalse(controller.window._destroyed)
        released.set()
        controller.worker.join(2)
        controller.drain()
        self.assertEqual(controller.window.calls[-1][0], 'cancelled')
        self.assertNotIn(('success',), controller.window.calls)

    def test_close_during_commit_waits_for_true_result(self):
        entered, released = threading.Event(), threading.Event()
        def runner(*args, **kwargs):
            entered.set()
            released.wait(2)
            return SimpleNamespace(success=True, cancelled=False)
        controller = self.controller(runner)
        controller.install('somewhere', True)
        self.assertTrue(entered.wait(2))
        controller.cancelable = False
        controller.cancel()
        self.assertFalse(controller.cancel_event.is_set())
        self.assertFalse(controller.window._destroyed)
        released.set()
        controller.worker.join(2)
        controller.drain()
        self.assertEqual(controller.window.calls[-1], ('success',))

    def test_finish_cannot_launch_without_confirmed_success(self):
        controller = self.controller(lambda *args, **kwargs: None)
        controller.finish(True)
        self.assertFalse(controller.window._destroyed)

    def test_finish_opens_verified_app_only_when_checked(self):
        for checked in (False, True):
            with self.subTest(checked=checked):
                controller = self.controller(lambda *args, **kwargs: None)
                app_path = Path('verified-app/MusicFullBot.exe')
                controller.result = SimpleNamespace(success=True, app_path=app_path)
                with patch('installer.engine.controller.launch_installed_app') as launch:
                    controller.finish(checked)
                    self.assertEqual(launch.call_count, int(checked))
                    if checked:
                        launch.assert_called_once_with(app_path)
                self.assertTrue(controller.window._destroyed)

    def test_failure_never_exposes_done(self):
        result = SimpleNamespace(success=False, cancelled=False, message='failure', log_path=Path('log'))
        controller = self.controller(lambda *args, **kwargs: result)
        controller.install('somewhere', False)
        controller.worker.join(2)
        controller.drain()
        self.assertEqual(controller.window.calls[-1][0], 'error')
        self.assertNotIn(('success',), controller.window.calls)

    def test_missing_prerequisite_blocks_native_worker_with_official_link(self):
        native_calls = []
        controller = self.controller(lambda *args, **kwargs: native_calls.append(args))
        missing = {'available': False, 'message': 'WebView2 Runtime necessário.',
                   'download_url': 'https://developer.microsoft.com/microsoft-edge/webview2/'}
        with patch('installer.setup.webview_runtime_status', return_value=missing):
            controller.install(str(controller.initial_default_path), True)
        self.assertIsNone(controller.worker)
        self.assertEqual(native_calls, [])
        self.assertEqual(controller.window.calls[-1][0], 'error')
        self.assertIn(missing['message'], controller.window.calls[-1][1][0])
        self.assertIn(missing['download_url'], controller.window.calls[-1][1][0])
        self.assertNotIn(('success',), controller.window.calls)
        self.assertFalse(controller.window._destroyed)

    def test_engine_diagnostic_requires_the_actual_webview_child_interface(self):
        from installer import setup
        with tempfile.TemporaryDirectory(prefix='musicfull-setup-report-fixture-') as temporary:
            root = Path(temporary).resolve()
            result = SimpleNamespace(success=True, cancelled=False, exit_code=0, message='fixture',
                                     app_path=root / 'frozen-app/MusicFullBot.exe', log_path=root / 'native.log')
            for interface, expected in (('legacy', False), ('webview2', True)):
                with self.subTest(interface=interface):
                    def launch(app_path, *, arguments):
                        child_report = Path(arguments[1])
                        child_report.write_text(json.dumps({'success': True, 'isolated_data': True,
                            'ui_opened_and_closed': True, 'version': setup.INSTALLER_VERSION,
                            'interface': interface}), encoding='utf-8')
                        return SimpleNamespace(wait=lambda timeout: 0)
                    report = root / 'result.json'
                    argv = ['setup', '--self-test-engine-report', str(report),
                            '--qa-engine', str(root / 'fixture-engine.exe'), '--qa-root', str(root)]
                    with patch.object(sys, 'argv', argv), patch.object(setup, 'run_install', return_value=result), \
                         patch('installer.engine.controller.launch_installed_app', side_effect=launch), \
                         patch.object(setup.logging, 'basicConfig'):
                        self.assertEqual(setup.main(), 0 if expected else 1)
                    self.assertEqual(json.loads(report.read_text(encoding='utf-8'))['success'], expected)

    def test_permission_fallback_is_opt_in_only_for_untouched_default(self):
        captured = []
        def runner(path, desktop, callback, cancel, **kwargs):
            captured.append(kwargs['allow_default_fallback'])
            return SimpleNamespace(success=False, cancelled=False, message='fixture', log_path=Path('log'))
        controller = self.controller(runner)
        controller.install(str(controller.initial_default_path), True)
        controller.worker.join(2)
        controller.drain()
        self.assertEqual(captured, [True])
        controller._path_changed()
        controller.install(str(controller.initial_default_path), True)
        controller.worker.join(2)
        controller.drain()
        self.assertEqual(captured, [True, False])

    def test_internal_path_refresh_does_not_count_as_user_edit_on_retry(self):
        captured = []
        def runner(path, desktop, callback, cancel, **kwargs):
            captured.append(kwargs['allow_default_fallback'])
            return SimpleNamespace(success=False, cancelled=False, message='close app first',
                                   log_path=Path('log'), app_path=Path(path) / 'MusicFullBot.exe')
        controller = SetupController(window_factory=PathWindow, runner=runner)
        for _ in range(2):
            controller.install(str(controller.initial_default_path), True)
            controller.worker.join(2)
            controller.drain()
        self.assertEqual(captured, [True, True])


if __name__ == '__main__':
    unittest.main()

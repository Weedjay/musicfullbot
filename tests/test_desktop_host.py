"""Native-host lifecycle contracts without a WebView, browser or personal data."""

from concurrent.futures import Future
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from musicfull.desktop import NativeHost, Services, isolated_data


class DesktopHostTests(unittest.TestCase):
    def test_idle_close_preserves_resumable_journals_and_never_requests_user_stop(self):
        with tempfile.TemporaryDirectory() as temporary, isolated_data(temporary):
            directory = Path(temporary)
            pending = directory/'pending_generation.json'
            execution = directory/'execution.json'
            pending.write_bytes(b'{"tracks":["pending-test-id"],"state":"submitted"}\n')
            execution.write_bytes(b'{"state":"running","saved":[]}\n')
            before = pending.read_bytes(), execution.read_bytes()
            services = Services(allow_generation=False)
            try:
                with patch.object(services.worker, 'request_stop') as user_stop:
                    services.close()
                user_stop.assert_not_called()
                self.assertFalse(services.worker.thread.is_alive())
                self.assertFalse(services.worker.user_stop.is_set())
                self.assertEqual((pending.read_bytes(), execution.read_bytes()), before)
                self.assertFalse((directory/'stopped_batches').exists())
            finally:
                services.close()

    def test_dispatch_marshals_native_action_and_completes_future_off_ui_thread(self):
        host = NativeHost(test_mode=True)
        self.addCleanup(lambda: host._completion.shutdown(wait=True, cancel_futures=True))
        callbacks = []
        host.window = SimpleNamespace(native=SimpleNamespace(BeginInvoke=callbacks.append))
        host._execute = Mock(return_value='selected-path')
        with patch.dict(sys.modules, {'System': SimpleNamespace(Action=lambda callback: callback)}):
            future = host.dispatch('dialog.folder', {})
        self.assertIsInstance(future, Future)
        self.assertFalse(future.done())
        host._execute.assert_not_called()
        completed = threading.Event()
        threads = []
        future.add_done_callback(lambda result: (threads.append(threading.current_thread().name), completed.set()))
        callbacks[0]()
        self.assertEqual(future.result(timeout=2), 'selected-path')
        self.assertTrue(completed.wait(2))
        self.assertTrue(threads[0].startswith('musicfull-host-result'))
        host._execute.assert_called_once_with('dialog.folder', {})

    def test_history_folder_opens_existing_parent_even_when_song_was_moved(self):
        host = NativeHost(test_mode=True)
        self.addCleanup(lambda: host._completion.shutdown(wait=True, cancel_futures=True))
        with tempfile.TemporaryDirectory() as temporary:
            missing_song = Path(temporary)/'moved-song.mp3'
            with patch.dict(sys.modules, {'webview': SimpleNamespace()}), patch('musicfull.desktop.os.startfile', create=True) as start:
                host._execute('history.open', {'path': str(missing_song), 'folder': True})
                start.assert_called_once_with(str(missing_song.parent))
                with self.assertRaises(FileNotFoundError):
                    host._execute('history.open', {'path': str(missing_song), 'folder': False})

    def test_close_drain_failure_preserves_recovery_and_releases_closing_state(self):
        host = NativeHost(test_mode=True)
        self.addCleanup(lambda: host._completion.shutdown(wait=True, cancel_futures=True))
        host._closing = True
        bridge = SimpleNamespace(lock=threading.RLock(), status='', activity=[], busy=True, revision=1)
        host.services = SimpleNamespace(bridge=bridge, stop_worker=Mock(side_effect=OSError('fixture disk unavailable')),
            persist=Mock(), preserve_unsaved=Mock(return_value=Path('recovery-fixture.json')))
        host.window = SimpleNamespace(destroy=Mock())
        with self.assertLogs('musicfull.desktop', level='ERROR'):
            host._finish_close()
        host.services.preserve_unsaved.assert_called_once()
        self.assertFalse(host._closing)
        self.assertTrue(host._allow_close)
        self.assertFalse(bridge.busy)
        host.window.destroy.assert_not_called()


if __name__ == '__main__':
    unittest.main()

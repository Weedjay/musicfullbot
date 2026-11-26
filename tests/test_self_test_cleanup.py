"""A failed packaged smoke check must release its isolated worker."""
from pathlib import Path
from types import SimpleNamespace
import queue
import tempfile
import unittest
from unittest.mock import Mock, patch

from main import _dispose_app
from musicfull.tasks import Worker


class SelfTestCleanupTests(unittest.TestCase):
    def test_partial_constructor_failure_releases_real_idle_worker(self):
        with tempfile.TemporaryDirectory() as directory, patch('musicfull.tasks.DATA', Path(directory)):
            worker = Worker(queue.Queue())
            app = SimpleNamespace(worker=worker, diagnostics=Mock(),
                                  close=Mock(side_effect=AttributeError('titlebar not built')),
                                  update=Mock(), destroy=Mock())
            _dispose_app(app)
            self.assertFalse(worker.thread.is_alive())
            self.assertTrue(worker.stop.is_set())
            app.diagnostics.close.assert_called_once()
            app.destroy.assert_called_once()

    def test_assertion_failure_after_construction_closes_before_temp_data_is_removed(self):
        with tempfile.TemporaryDirectory() as directory, patch('musicfull.tasks.DATA', Path(directory)):
            worker = Worker(queue.Queue())
            def close():
                self.assertTrue(Path(directory).is_dir())
                worker.stop.set()
                worker.submit('close', {})
            app = SimpleNamespace(worker=worker, diagnostics=Mock(), close=close,
                                  update=Mock(), destroy=Mock())
            with self.assertRaisesRegex(AssertionError, 'missing resource'):
                try:
                    raise AssertionError('missing resource')
                finally:
                    _dispose_app(app)
            self.assertFalse(worker.thread.is_alive())
            app.destroy.assert_called_once()

    def test_cleanup_tolerates_failure_before_worker_exists(self):
        app = SimpleNamespace(close=Mock(side_effect=AttributeError('worker')), destroy=Mock())
        _dispose_app(app)
        app.destroy.assert_called_once()

    def test_cleanup_tolerates_failure_before_tcl_initialization(self):
        from tkinter import Tk
        # Does not create a window or Tcl interpreter. getattr() on this
        # partial object used to recurse through Tk.__getattr__.
        _dispose_app(Tk.__new__(Tk))

    def test_normal_cleanup_processes_scheduled_window_teardown(self):
        exists = [True]
        app = SimpleNamespace(close=Mock(), diagnostics=Mock(), destroy=Mock(),
                              winfo_exists=lambda: exists[0],
                              update=Mock(side_effect=lambda: exists.__setitem__(0, False)))
        _dispose_app(app)
        app.update.assert_called_once()

    def test_tk_cleanup_uses_mainloop_until_scheduled_destroy(self):
        exists = [True]
        app = SimpleNamespace(close=Mock(), diagnostics=Mock(), destroy=Mock(),
                              winfo_exists=lambda: exists[0], after=Mock(), quit=Mock(),
                              mainloop=Mock(side_effect=lambda: exists.__setitem__(0, False)), update=Mock())
        _dispose_app(app)
        app.mainloop.assert_called_once()
        app.update.assert_not_called()


if __name__ == '__main__':
    unittest.main()

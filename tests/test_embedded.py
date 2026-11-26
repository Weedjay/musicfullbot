"""Pure embedded-controller policies; no .NET, browser, credentials or credits."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from musicfull.embedded import EmbeddedMusicful, allowed_download, allowed_navigation, safe_location


class Event:
    def __init__(self): self.handlers = []
    def __iadd__(self, handler): self.handlers.append(handler); return self
    def __isub__(self, handler): self.handlers.remove(handler); return self
    def fire(self):
        for handler in list(self.handlers): handler(None, None)


class EmbeddedTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.form = SimpleNamespace(IsDisposed=False, Controls=Mock())
        self.manager = EmbeddedMusicful(SimpleNamespace(native=self.form), self.root/'data')
        self.manager._marshal = lambda callback: callback()

    def ready(self):
        self.manager._state_change(ready=True)
        return self.manager

    def download(self, uri='https://cdn.example.test/fixture.mp3'):
        operation = SimpleNamespace(Uri=uri, State='InProgress', StateChanged=Event(), InterruptReason='UserCanceled')
        def cancel():
            operation.State = 'Interrupted'
            operation.StateChanged.fire()
        operation.Cancel = Mock(side_effect=cancel)
        args = SimpleNamespace(Handled=False, Cancel=False, DownloadOperation=operation, ResultFilePath='untrusted-name')
        return operation, args

    def test_constructor_is_inert_and_status_never_exposes_profile_or_auth_tokens(self):
        self.assertFalse(self.manager.profile.exists())
        self.manager._endpoint = 'http://127.0.0.1:12345'
        self.manager._state_change(url=safe_location('https://account.musicful.ai/login?code=secret#private'))
        snapshot = self.manager.status()
        self.assertEqual(snapshot['url'], 'https://account.musicful.ai/login')
        self.assertNotIn('secret', repr(snapshot))
        self.assertNotIn('endpoint', snapshot)
        self.assertNotIn('profile_path', snapshot)

    def test_initial_hidden_viewport_uses_client_pixels_and_leaves_native_titlebar_visible(self):
        self.form.DeviceDpi = 144
        self.form.ClientSize = SimpleNamespace(Width=1440, Height=900)
        self.assertEqual(self.manager._default_rectangle(), (0, 48, 1440, 852))

    def test_hide_covers_live_browser_without_stopping_rendering(self):
        manager = self.ready()
        manager._view = Mock()
        self.form.webview = Mock()
        manager.hide().result()
        self.assertTrue(manager._view.Visible)
        manager._view.SendToBack.assert_called_once()
        self.form.webview.BringToFront.assert_called_once()
        self.assertFalse(manager.status()['visible'])

    def test_default_header_uses_real_window_scale_and_primary_zoom_instead_of_device_dpi(self):
        self.form.DeviceDpi = 96
        self.form._scale = 1.25
        self.form.webview = SimpleNamespace(ZoomFactor=1.25)
        self.form.ClientSize = SimpleNamespace(Width=1440, Height=900)
        self.assertEqual(self.manager._default_rectangle(), (0, 50, 1440, 850))

    def test_navigation_has_exact_https_official_hosts_and_explicit_qa_loopback_only(self):
        for url in ('https://www.musicful.ai/ai-music-generator/', 'https://account.musicful.ai/login', 'https://musicful.ai:443/'):
            self.assertTrue(allowed_navigation(url))
        for url in ('http://musicful.ai/', 'https://musicful.ai.evil.test/', 'https://evil.musicful.ai/',
                    'https://user:password@musicful.ai/', 'https://musicful.ai:444/', 'file:///private', 'javascript:alert(1)'):
            with self.subTest(url=url): self.assertFalse(allowed_navigation(url))
        self.assertTrue(allowed_navigation('http://127.0.0.1:1234/fixture', 'http://127.0.0.1:1234'))
        self.assertFalse(allowed_navigation('http://127.0.0.1:1235/fixture', 'http://127.0.0.1:1234'))
        for origin in ('http://localhost:1234', 'http://127.0.0.1:1234/path', 'https://example.test'):
            with self.assertRaises(ValueError): EmbeddedMusicful(None, self.root, qa_origin=origin)

    def test_downloads_allow_https_cdn_and_official_blob_but_no_file_or_foreign_blob(self):
        self.assertTrue(allowed_download('https://cdn.example.test/music.mp3'))
        self.assertTrue(allowed_download('blob:https://www.musicful.ai/uuid'))
        for url in ('file:///private.mp3', 'javascript:alert(1)', 'blob:https://unrelated.test/id', 'http://cdn.test/music.mp3'):
            self.assertFalse(allowed_download(url))

    def test_script_redirect_cannot_open_browser_and_user_external_link_is_explicit(self):
        with patch('musicfull.embedded.webbrowser.open') as external:
            args = SimpleNamespace(Uri='https://external.test/', Cancel=False, IsUserInitiated=False, IsRedirected=False)
            self.manager._navigation(None, args)
            self.assertTrue(args.Cancel); external.assert_not_called()
            args.IsUserInitiated, args.IsRedirected = True, True
            self.manager._navigation(None, args); external.assert_not_called()
            args.IsRedirected = False
            self.manager._navigation(None, args)
            external.assert_called_once_with('https://external.test/')

    def test_official_login_popup_stays_in_same_native_control(self):
        self.manager._core = Mock()
        args = SimpleNamespace(Uri='https://account.musicful.ai/login', Handled=False, IsUserInitiated=True)
        with patch('musicfull.embedded.webbrowser.open') as external:
            self.manager._popup(None, args)
        self.assertTrue(args.Handled)
        self.manager._core.Navigate.assert_called_once_with(args.Uri)
        external.assert_not_called()

    def test_blob_top_level_navigation_stays_blocked_even_with_armed_capture(self):
        manager = self.ready()
        def args(url): return SimpleNamespace(Uri=url, Cancel=False, IsUserInitiated=False, IsRedirected=False)
        original = args('blob:https://www.musicful.ai/fixture')
        manager._navigation(None, original); self.assertTrue(original.Cancel)
        manager.capture_download(self.root/'blob.mp3')
        official = args(original.Uri)
        manager._navigation(None, official); self.assertTrue(official.Cancel)
        foreign = args('blob:https://external.test/fixture')
        manager._navigation(None, foreign); self.assertTrue(foreign.Cancel)
        manager.cancel_download().result()

    def test_capture_arms_before_return_and_completes_exact_fixed_path_only_once(self):
        manager = self.ready()
        target = self.root/'download.mp3'
        future = manager.capture_download(target)
        self.assertIs(manager._capture['future'], future)
        self.assertFalse(future.done())
        operation, args = self.download()
        manager._download_starting(None, args)
        self.assertTrue(args.Handled); self.assertFalse(args.Cancel)
        self.assertEqual(args.ResultFilePath, str(target))
        extra, extra_args = self.download()
        manager._download_starting(None, extra_args)
        self.assertTrue(extra_args.Cancel)
        target.write_bytes(b'exact fixture bytes')
        operation.State = 'Completed'; operation.StateChanged.fire()
        self.assertEqual(future.result()['bytes'], len(b'exact fixture bytes'))
        self.assertEqual(future.result()['path'], str(target))
        self.assertFalse(manager.status()['downloading'])
        self.assertEqual(operation.StateChanged.handlers, [])

    def test_unarmed_uri_mismatch_and_second_capture_cannot_steal_download(self):
        manager = self.ready()
        operation, args = self.download()
        manager._download_starting(None, args); self.assertTrue(args.Cancel)
        future = manager.capture_download(self.root/'expected.mp3', expected_uri='https://cdn.test/exact.mp3')
        with self.assertRaises(RuntimeError): manager.capture_download(self.root/'second.mp3').result()
        manager._download_starting(None, args)
        self.assertTrue(args.Cancel); self.assertFalse(future.done())
        manager.cancel_download().result()
        with self.assertRaises(InterruptedError): future.result()

    def test_existing_file_and_file_created_after_arming_are_never_overwritten(self):
        manager = self.ready()
        target = self.root/'keep.mp3'; target.write_bytes(b'keep')
        with self.assertRaises(FileExistsError): manager.capture_download(target).result()
        target.unlink()
        future = manager.capture_download(target)
        target.write_bytes(b'new keep')
        operation, args = self.download()
        manager._download_starting(None, args)
        self.assertTrue(args.Cancel)
        with self.assertRaises(FileExistsError): future.result()
        self.assertEqual(target.read_bytes(), b'new keep')

    def test_cancel_active_native_operation_preserves_interrupted_error_and_detaches_handler(self):
        manager = self.ready()
        future = manager.capture_download(self.root/'cancel.mp3')
        operation, args = self.download()
        manager._download_starting(None, args)
        self.assertTrue(manager.cancel_download().result())
        operation.Cancel.assert_called_once()
        with self.assertRaises(InterruptedError): future.result()
        self.assertEqual(operation.StateChanged.handlers, [])
        self.assertFalse(manager.cancel_download().result())

    def test_cancelling_future_cancels_native_capture_and_dispose_is_idempotent(self):
        manager = self.ready()
        future = manager.capture_download(self.root/'cancel.mp3')
        self.assertTrue(future.cancel())
        self.assertIsNone(manager._capture)
        manager._view = Mock()
        manager.dispose().result(); manager.dispose().result()
        manager._view.Dispose.assert_called_once()
        self.assertTrue(manager.status()['disposed'])
        with self.assertRaises(RuntimeError): manager.capture_download(self.root/'after.mp3').result()

    def test_late_prepare_callback_cannot_make_disposed_control_ready_again(self):
        self.manager._state_change(disposed=True)
        self.manager._state_change(ready=True, visible=True)
        self.assertEqual((self.manager.status()['ready'], self.manager.status()['visible']), (False, False))

    def test_native_callback_failure_resolves_future_and_never_escapes_event(self):
        manager = self.ready()
        future = manager.capture_download(self.root/'error.mp3')
        operation, args = self.download()
        with patch.object(manager, '_accept_download', side_effect=OSError('fixture native failure')):
            manager._download_starting(None, args)
        self.assertTrue(args.Handled); self.assertTrue(args.Cancel)
        with self.assertRaises(OSError): future.result()
        self.assertFalse(manager.status()['downloading'])

    def test_timeout_racing_file_stat_does_not_raise_across_native_completion(self):
        manager = self.ready()
        future = manager.capture_download(self.root/'race.mp3')
        capture = manager._capture
        operation, args = self.download()
        manager._download_starting(None, args)
        def stat():
            future.cancel()
            return SimpleNamespace(st_size=8)
        capture['path'] = Mock(stat=stat)
        operation.State = 'Completed'
        operation.StateChanged.fire()
        self.assertTrue(future.cancelled())
        self.assertIsNone(manager._capture)
        self.assertFalse(manager.status()['downloading'])


if __name__ == '__main__': unittest.main()

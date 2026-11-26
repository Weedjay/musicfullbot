"""Trial-only contract tests: fake CDP/DOM and temporary transfer bytes."""
import asyncio
from concurrent.futures import Future
import io
import logging
from pathlib import Path
import queue
import sys
import tempfile
import threading
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

TRIAL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TRIAL))

from musicfull import internal_browser as internal
from musicfull import tasks


def resolved(value=None, error=None):
    future = Future()
    if error:
        future.set_exception(error)
    else:
        future.set_result(value)
    return future


class LoginPage:
    def __init__(self, url='https://account.musicful.ai/login', *, caption='Log In', forms=1, emails=1, passwords=1, submits=1,
                 text_email=False, js_button=False):
        self.url = url
        self.goto = AsyncMock()
        self.email = SimpleNamespace(count=AsyncMock(return_value=emails), fill=AsyncMock())
        self.submit = SimpleNamespace(count=AsyncMock(return_value=submits),
            inner_text=AsyncMock(return_value=caption), evaluate=AsyncMock(return_value=True),
            is_enabled=AsyncMock(return_value=True), click=AsyncMock(), get_attribute=AsyncMock(return_value=None))
        self.submit.filter = Mock(return_value=self.submit)
        self.form = SimpleNamespace(count=AsyncMock(return_value=forms), get_attribute=AsyncMock(return_value=None))
        self.password = SimpleNamespace(count=AsyncMock(return_value=passwords), fill=AsyncMock(),
            locator=Mock(return_value=self.form), wait_for=AsyncMock())
        def form_locator(selector):
            if selector in (internal._EMAIL, internal._ACCOUNT_EMAIL):
                return SimpleNamespace(count=AsyncMock(return_value=0)) if text_email and selector == internal._EMAIL else self.email
            if js_button and selector != 'button[type="button"]:visible':
                return SimpleNamespace(count=AsyncMock(return_value=0))
            return self.submit
        self.form.locator = Mock(side_effect=form_locator)
        self.locator = Mock(return_value=self.password)


class LoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_official_login_fills_and_submits_exactly_once(self):
        for host in internal.OFFICIAL_HOSTS:
            page = LoginPage('https://'+host+'/login')
            await internal.login(page, ' fixture@example.invalid ', ' fixture secret ')
            page.email.fill.assert_awaited_once_with('fixture@example.invalid', timeout=5000)
            page.password.fill.assert_awaited_once_with(' fixture secret ', timeout=5000)
            page.submit.click.assert_awaited_once_with(timeout=5000)

    async def test_unofficial_or_insecure_urls_never_receive_credentials(self):
        for url in ('http://www.musicful.ai/login', 'https://musicful.ai.evil.invalid/',
                    'https://evil.musicful.ai/', 'https://www.musicful.ai:444/',
                    'https://user@www.musicful.ai/', 'https://evil.invalid/', 'about:blank'):
            page = LoginPage(url)
            with self.assertRaisesRegex(RuntimeError, 'formulário'):
                await internal.login(page, 'fixture@example.invalid', 'PRIVATE_PASSWORD')
            page.locator.assert_not_called()

    async def test_ambiguous_signup_or_missing_form_never_fills_or_submits(self):
        for kwargs in ({'forms': 0}, {'forms': 2}, {'emails': 2}, {'passwords': 2},
                       {'submits': 2}, {'caption': 'Sign Up'}, {'caption': 'Generate'}, {'caption': 'Continue'}):
            page = LoginPage(**kwargs)
            with self.assertRaises(RuntimeError):
                await internal.login(page, 'fixture@example.invalid', 'PRIVATE_PASSWORD')
            page.email.fill.assert_not_awaited()
            page.password.fill.assert_not_awaited()
            page.submit.click.assert_not_awaited()

    async def test_navigation_after_email_prevents_password_fill(self):
        page = LoginPage()
        async def redirect(*args, **kwargs):
            page.url = 'https://evil.invalid/'
        page.email.fill.side_effect = redirect
        with self.assertRaises(RuntimeError):
            await internal.login(page, 'fixture@example.invalid', 'PRIVATE_PASSWORD')
        page.password.fill.assert_not_awaited()
        page.submit.click.assert_not_awaited()

    async def test_other_official_path_after_email_prevents_password_and_submit(self):
        for destination in ('https://account.musicful.ai/signup', 'https://account.musicful.ai/reset-password',
                            'https://www.musicful.ai/login'):
            page = LoginPage()
            async def redirect(*args, **kwargs):
                page.url = destination
            page.email.fill.side_effect = redirect
            with self.assertRaisesRegex(RuntimeError, 'formulário'):
                await internal.login(page, 'fixture@example.invalid', 'PRIVATE_PASSWORD')
            page.email.fill.assert_awaited_once()
            page.password.fill.assert_not_awaited()
            page.submit.click.assert_not_awaited()

    async def test_other_official_path_after_password_prevents_submit(self):
        page = LoginPage()
        async def redirect(*args, **kwargs):
            page.url = 'https://account.musicful.ai/signup'
        page.password.fill.side_effect = redirect
        with self.assertRaises(RuntimeError):
            await internal.login(page, 'fixture@example.invalid', 'PRIVATE_PASSWORD')
        page.password.fill.assert_awaited_once()
        page.submit.click.assert_not_awaited()

    async def test_submit_caption_and_actions_revalidated_after_password(self):
        for change in ('caption', 'action', 'formaction'):
            page = LoginPage()
            async def replace_submit(*args, **kwargs):
                if change == 'caption':
                    page.submit.inner_text.return_value = 'Sign Up'
                else:
                    node = page.form if change == 'action' else page.submit
                    node.get_attribute.return_value = 'https://evil.invalid/authenticate'
            page.password.fill.side_effect = replace_submit
            with self.assertRaises(RuntimeError):
                await internal.login(page, 'fixture@example.invalid', 'PRIVATE_PASSWORD')
            page.password.fill.assert_awaited_once()
            page.submit.click.assert_not_awaited()

    async def test_external_form_action_or_submit_override_never_receives_credentials(self):
        for attribute in ('action', 'formaction'):
            page = LoginPage()
            node = page.form if attribute == 'action' else page.submit
            node.get_attribute.return_value = 'https://evil.invalid/authenticate'
            with self.assertRaises(RuntimeError):
                await internal.login(page, 'fixture@example.invalid', 'PRIVATE_PASSWORD')
            page.email.fill.assert_not_awaited()
            page.password.fill.assert_not_awaited()
            page.submit.click.assert_not_awaited()

    async def test_observed_member_center_text_email_and_js_login_button(self):
        page = LoginPage(text_email=True, js_button=True, caption='Login')
        await internal.login(page, 'fixture@example.invalid', 'PRIVATE_PASSWORD')
        page.goto.assert_not_awaited()
        page.email.fill.assert_awaited_once()
        page.password.fill.assert_awaited_once()
        page.submit.filter.assert_called_once_with(has_text=internal._ACCOUNT_BUTTON)
        page.submit.click.assert_awaited_once()

    async def test_editor_without_form_gets_observed_official_account_once_then_submits(self):
        page = LoginPage('https://www.musicful.ai/ai-music-generator/', text_email=True, js_button=True, caption='Login', passwords=0)
        async def account_get(*args, **kwargs):
            page.url = 'https://account.musicful.ai/login?site_initializing=www.musicful.ai'
            page.password.count.return_value = 1
        page.goto.side_effect = account_get
        await internal.login(page, 'fixture@example.invalid', 'PRIVATE_PASSWORD')
        page.goto.assert_awaited_once_with(internal.ACCOUNT_LOGIN_URL, wait_until='domcontentloaded', timeout=30000)
        page.password.wait_for.assert_awaited_once_with(state='visible', timeout=15000)
        page.submit.click.assert_awaited_once()

    async def test_account_redirect_must_end_at_exact_official_login_path(self):
        for destination in ('https://evil.invalid/login', 'https://account.musicful.ai/signup',
                            'https://www.musicful.ai/login', 'http://account.musicful.ai/login'):
            page = LoginPage('https://www.musicful.ai/ai-music-generator/', passwords=0)
            async def redirect(*args, **kwargs):
                page.url = destination
                page.password.count.return_value = 1
            page.goto.side_effect = redirect
            with self.assertRaises(RuntimeError):
                await internal.login(page, 'fixture@example.invalid', 'PRIVATE_PASSWORD')
            page.email.fill.assert_not_awaited()
            page.password.fill.assert_not_awaited()
            page.submit.click.assert_not_awaited()

    async def test_text_email_and_js_button_not_generalized_to_other_official_paths(self):
        for url in ('https://account.musicful.ai/signup', 'https://www.musicful.ai/login'):
            page = LoginPage(url, text_email=True, js_button=True, caption='Login')
            with self.assertRaises(RuntimeError):
                await internal.login(page, 'fixture@example.invalid', 'PRIVATE_PASSWORD')
            page.email.fill.assert_not_awaited()
            page.password.fill.assert_not_awaited()
            page.submit.click.assert_not_awaited()

    async def test_playwright_fill_failure_does_not_retain_secret_error_chain(self):
        page = LoginPage()
        private_password = 'PRIVATE_PASSWORD'
        page.password.fill.side_effect = RuntimeError('Call log: filling '+private_password)
        try:
            await internal.login(page, 'fixture@example.invalid', private_password)
        except RuntimeError as error:
            rendered = ''.join(traceback.format_exception(error))
            self.assertNotIn('PRIVATE_PASSWORD', rendered)
            self.assertIsNone(error.__context__)
            self.assertIsNone(error.__cause__)
        else:
            self.fail('Expected a sanitized login failure')
        page.submit.click.assert_not_awaited()


class ConnectTests(unittest.IsolatedAsyncioTestCase):
    def fixture(self, ids):
        pages = [SimpleNamespace(goto=AsyncMock(), set_default_timeout=Mock(), add_init_script=AsyncMock()) for _ in ids]
        sessions = [SimpleNamespace(send=AsyncMock(return_value={'targetInfo': {'targetId': identity}}),
                                    detach=AsyncMock()) for identity in ids]
        context = SimpleNamespace(pages=pages, close=AsyncMock(),
                                  new_cdp_session=AsyncMock(side_effect=sessions))
        browser = SimpleNamespace(contexts=[context], close=AsyncMock())
        playwright = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=AsyncMock(return_value=browser)))
        manager = SimpleNamespace(prepare=Mock(return_value=resolved({'endpoint': 'http://127.0.0.1:9456',
                                               'target_id': 'musicful-native', 'profile_path': 'unused'})))
        return playwright, manager, browser, context, pages, sessions

    async def test_exact_native_target_not_host_first_page_and_no_download_defaults(self):
        pw, manager, browser, context, pages, sessions = self.fixture(['host-bridge', 'musicful-native'])
        attached, page = await internal.connect(pw, manager)
        self.assertIs(page, pages[1])
        pages[0].goto.assert_not_awaited()
        pages[1].goto.assert_awaited_once_with(internal.URL, wait_until='domcontentloaded', timeout=45000)
        pw.chromium.connect_over_cdp.assert_awaited_once_with('http://127.0.0.1:9456', timeout=15000, no_defaults=True)
        for session in sessions:
            session.detach.assert_awaited_once()
        await attached.close()
        await attached.close()
        browser.close.assert_not_awaited()
        context.close.assert_not_awaited()
        self.assertTrue(attached.released)

    async def test_absent_or_ambiguous_target_never_navigates_or_closes_native(self):
        for ids in (['host-bridge'], ['musicful-native', 'musicful-native']):
            pw, manager, browser, context, pages, sessions = self.fixture(ids)
            with self.assertRaisesRegex(RuntimeError, 'única'):
                await internal.connect(pw, manager)
            for page in pages:
                page.goto.assert_not_awaited()
            browser.close.assert_not_awaited()
            context.close.assert_not_awaited()

    async def test_non_loopback_or_malformed_endpoint_rejected_before_attach(self):
        for endpoint in ('https://127.0.0.1:9456', 'http://remote.invalid:9456',
                         'http://user:password@127.0.0.1:9456', 'http://127.0.0.1:9456/?token=secret', None):
            pw, manager, *_ = self.fixture(['musicful-native'])
            manager.prepare.return_value = resolved({'endpoint': endpoint, 'target_id': 'musicful-native'})
            with self.assertRaises(RuntimeError):
                await internal.connect(pw, manager)
            pw.chromium.connect_over_cdp.assert_not_awaited()

    async def test_missing_manager_never_starts_driver(self):
        pw, *_ = self.fixture([])
        with self.assertRaises(RuntimeError):
            await internal.connect(pw, None)
        pw.chromium.connect_over_cdp.assert_not_awaited()

    async def test_worker_prepare_timeout_does_not_cancel_shared_native_future(self):
        pw, manager, *_ = self.fixture([])
        preparing = Future()
        manager.prepare.return_value = preparing
        with patch.object(internal, 'PREPARE_TIMEOUT', .005):
            with self.assertRaises(TimeoutError):
                await internal.connect(pw, manager)
        self.assertFalse(preparing.cancelled())
        preparing.set_result({'endpoint': 'http://127.0.0.1:9456', 'target_id': 'late'})
        await asyncio.sleep(0)


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    def fixture(self, directory, *, uri=None, capture_error=None):
        operations = []
        capture = Future()
        page = SimpleNamespace(locator=Mock(return_value=SimpleNamespace(click=AsyncMock())))
        option = SimpleNamespace(get_attribute=AsyncMock(return_value=uri))
        manager = SimpleNamespace()
        def arm(destination, *, expected_uri=None):
            operations.append(('arm', Path(destination), expected_uri))
            if capture_error:
                capture.set_exception(capture_error)
            return capture
        def cancel():
            operations.append(('cancel',))
            if not capture.done():
                capture.set_exception(InterruptedError('fixture cancellation'))
            return resolved(True)
        manager.capture_download = Mock(side_effect=arm)
        manager.cancel_download = Mock(side_effect=cancel)
        adapter = internal.IntegratedMusicful(page, threading.Event(), manager)
        async def click(**kwargs):
            operations.append(('click-mp3',))
            target = Path(directory)/'download.mp3'
            target.write_bytes(b'ID3 fixture bytes')
            capture.set_result({'path': str(target), 'uri': uri or 'https://cdn.invalid/fixture.mp3', 'bytes': target.stat().st_size})
        option.click = AsyncMock(side_effect=click)
        row = SimpleNamespace(locator=Mock(return_value=SimpleNamespace(click=AsyncMock())))
        adapter.config = {'description': 'description', 'download': 'download'}
        adapter.tracks = AsyncMock(return_value={'locked-id': row})
        adapter.mp3_option = AsyncMock(return_value=option)
        return adapter, manager, option, capture, operations

    async def test_capture_armed_before_mp3_click_without_expect_download(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter, manager, option, capture, operations = self.fixture(directory)
            result, suffix = await adapter.download('locked-id', directory)
            self.assertEqual([row[0] for row in operations], ['arm', 'click-mp3'])
            self.assertEqual(result, (Path(directory)/'download.mp3').resolve())
            self.assertEqual(suffix, '.mp3')
            self.assertIsNone(operations[0][2])
            manager.cancel_download.assert_not_called()

    async def test_real_direct_href_passed_as_exact_native_uri(self):
        with tempfile.TemporaryDirectory() as directory:
            uri = 'https://cdn.invalid/signed.mp3?fixture=1'
            adapter, manager, option, capture, operations = self.fixture(directory, uri=uri)
            await adapter.download('locked-id', directory)
            self.assertEqual(operations[0][2], uri)

    async def test_failed_capture_registration_prevents_click(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter, manager, option, *_ = self.fixture(directory, capture_error=RuntimeError('fixture register failed'))
            with self.assertRaisesRegex(RuntimeError, 'register'):
                await adapter.download('locked-id', directory)
            option.click.assert_not_awaited()
            manager.cancel_download.assert_called_once()

    async def test_click_failure_cancels_native_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter, manager, option, capture, _ = self.fixture(directory)
            option.click.side_effect = RuntimeError('fixture click failed')
            with self.assertRaises(RuntimeError):
                await adapter.download('locked-id', directory)
            manager.cancel_download.assert_called_once()
            self.assertTrue(capture.done())

    async def test_stop_and_timeout_cancel_native_capture(self):
        for stop in (True, False):
            with tempfile.TemporaryDirectory() as directory:
                adapter, manager, option, capture, _ = self.fixture(directory)
                async def pending(**kwargs):
                    if stop:
                        adapter.stop.set()
                option.click.side_effect = pending
                with patch.object(internal, 'DOWNLOAD_TIMEOUT', .005), patch.object(internal, 'DOWNLOAD_POLL', .001):
                    with self.assertRaises(InterruptedError):
                        await adapter.download('locked-id', directory)
                manager.cancel_download.assert_called_once()
                self.assertTrue(capture.done())

    async def test_wrong_path_or_size_never_returns_download(self):
        for kind in ('path', 'bytes', 'empty'):
            with tempfile.TemporaryDirectory() as directory:
                adapter, manager, option, capture, _ = self.fixture(directory)
                async def incorrect(**kwargs):
                    target = Path(directory)/'download.mp3'
                    target.write_bytes(b'' if kind == 'empty' else b'ID3 fixture')
                    capture.set_result({'path': str(target.with_name('wrong.mp3') if kind == 'path' else target),
                                        'uri': 'https://cdn.invalid/fixture.mp3',
                                        'bytes': 999 if kind == 'bytes' else target.stat().st_size})
                option.click.side_effect = incorrect
                with self.assertRaises(RuntimeError):
                    await adapter.download('locked-id', directory)
                manager.cancel_download.assert_called_once()


class WorkerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def worker(self):
        worker = tasks.Worker.__new__(tasks.Worker)
        worker.events, worker.commands = queue.Queue(), queue.Queue()
        worker.stop, worker.user_stop, worker.stop_queued = (threading.Event() for _ in range(3))
        worker.embedded = object()
        worker._integrated_active = False
        return worker

    async def test_login_without_integrated_connection_scrubs_options_without_driver(self):
        worker = self.worker()
        options = {'email': 'fixture@example.invalid', 'password': 'PRIVATE_PASSWORD'}
        worker.commands.put(('account.login', options))
        worker.commands.put(('close', {}))
        with tempfile.TemporaryDirectory() as directory, patch.object(tasks, 'DATA', Path(directory)), \
                patch('playwright.async_api.async_playwright') as driver, patch.object(internal, 'login', AsyncMock()) as login:
            await worker.async_loop()
        self.assertEqual(options, {})
        driver.assert_not_called()
        login.assert_not_awaited()
        self.assertTrue(any(kind == 'error' and 'Conecte' in value for kind, value in worker.events.queue))

    async def test_integrated_factory_run_and_login_error_keep_secrets_out_of_logs(self):
        worker = self.worker()
        options = {'email': 'PRIVATE_EMAIL@example.invalid', 'password': 'PRIVATE_PASSWORD'}
        for command, data in [('connect', {'browser': 'integrated'}), ('account.login', options), ('run', {}), ('close', {})]:
            worker.commands.put((command, data))
        page = SimpleNamespace(is_closed=Mock(return_value=False))
        context = SimpleNamespace(close=AsyncMock())
        editor = SimpleNamespace(check=AsyncMock(), apply_prompt=AsyncMock())
        driver = AsyncMock()
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        logger = logging.getLogger('musicfull.worker')
        logger.addHandler(handler)
        old_level = logger.level
        logger.setLevel(logging.INFO)
        worker.run = AsyncMock()
        try:
            with tempfile.TemporaryDirectory() as directory, patch.object(tasks, 'DATA', Path(directory)), \
                    patch('playwright.async_api.async_playwright', return_value=driver), \
                    patch.object(internal, 'connect', AsyncMock(return_value=(context, page))) as integrated_connect, \
                    patch.object(tasks, 'connect', AsyncMock()) as external_connect, \
                    patch.object(internal, 'IntegratedMusicful', return_value=editor) as factory, \
                    patch.object(internal, 'login', AsyncMock(side_effect=RuntimeError('Call log PRIVATE_PASSWORD PRIVATE_EMAIL@example.invalid'))) as login:
                await worker.async_loop()
            self.assertEqual(options, {})
            integrated_connect.assert_awaited_once()
            external_connect.assert_not_awaited()
            self.assertEqual(factory.call_count, 1)
            worker.run.assert_awaited_once_with(editor, {})
            login.assert_awaited_once()
            context.close.assert_awaited_once()
            driver.__aexit__.assert_awaited_once()
            for output in (stream.getvalue(), repr(list(worker.events.queue))):
                self.assertNotIn('PRIVATE_PASSWORD', output)
                self.assertNotIn('PRIVATE_EMAIL', output)
        finally:
            logger.setLevel(old_level)
            logger.removeHandler(handler)

    async def test_reconnect_same_native_page_reuses_one_cdp_attachment(self):
        worker = self.worker()
        for command, options in [('connect', {'browser': 'integrated'}),
                                 ('connect', {'browser': 'integrated'}), ('close', {})]:
            worker.commands.put((command, options))
        page = SimpleNamespace(is_closed=Mock(return_value=False), goto=AsyncMock())
        context = SimpleNamespace(close=AsyncMock())
        editor = SimpleNamespace(check=AsyncMock(), apply_prompt=AsyncMock())
        driver = AsyncMock()
        with tempfile.TemporaryDirectory() as directory, patch.object(tasks, 'DATA', Path(directory)), \
                patch('playwright.async_api.async_playwright', return_value=driver) as factory, \
                patch.object(internal, 'connect', AsyncMock(return_value=(context, page))) as attach, \
                patch.object(internal, 'IntegratedMusicful', return_value=editor):
            await worker.async_loop()
        attach.assert_awaited_once()
        factory.assert_called_once()
        page.goto.assert_awaited_once_with(internal.URL, wait_until='domcontentloaded', timeout=45000)
        context.close.assert_awaited_once()  # final shutdown, not reconnect
        driver.__aexit__.assert_awaited_once()

    async def test_integrated_guest_connect_never_requires_or_prepares_editor(self):
        worker = self.worker()
        worker.commands.put(('connect', {'browser': 'integrated'}))
        worker.commands.put(('close', {}))
        context = SimpleNamespace(close=AsyncMock())
        guest_page = SimpleNamespace(is_closed=Mock(return_value=False))
        driver = AsyncMock()
        with tempfile.TemporaryDirectory() as directory, patch.object(tasks, 'DATA', Path(directory)), \
                patch('playwright.async_api.async_playwright', return_value=driver), \
                patch.object(internal, 'connect', AsyncMock(return_value=(context, guest_page))), \
                patch.object(internal, 'IntegratedMusicful', side_effect=AssertionError('Guest must not prepare editor')) as factory:
            await worker.async_loop()
        factory.assert_not_called()
        self.assertFalse(any(kind == 'error' for kind, value in worker.events.queue))
        self.assertTrue(any(kind == 'status' and 'Musicful aberto dentro' in value for kind, value in worker.events.queue))
        self.assertEqual(sum(kind == 'idle' for kind, value in worker.events.queue), 2)

    async def test_switch_from_integrated_disconnects_driver_before_external_attach(self):
        worker = self.worker()
        for command, options in [('connect', {'browser': 'integrated'}),
                                 ('connect', {'browser': 'brave'}), ('close', {})]:
            worker.commands.put((command, options))
        page = SimpleNamespace(is_closed=Mock(return_value=False))
        context = SimpleNamespace(close=AsyncMock())
        external_context = SimpleNamespace(close=AsyncMock())
        editor = SimpleNamespace(check=AsyncMock(), apply_prompt=AsyncMock())
        first_driver, second_driver = AsyncMock(), AsyncMock()
        async def external_attach(*args):
            first_driver.__aexit__.assert_awaited_once()
            return external_context, page
        with tempfile.TemporaryDirectory() as directory, patch.object(tasks, 'DATA', Path(directory)), \
                patch('playwright.async_api.async_playwright', side_effect=[first_driver, second_driver]) as factory, \
                patch.object(internal, 'connect', AsyncMock(return_value=(context, page))), \
                patch.object(tasks, 'connect', AsyncMock(side_effect=external_attach)), \
                patch.object(internal, 'IntegratedMusicful', return_value=editor), patch.object(tasks, 'Musicful', return_value=editor):
            await worker.async_loop()
        self.assertEqual(factory.call_count, 2)
        context.close.assert_awaited_once()
        external_context.close.assert_awaited_once()
        second_driver.__aexit__.assert_awaited_once()

    async def test_failed_cdp_attach_releases_driver_and_retries_even_if_exit_raises(self):
        worker = self.worker()
        for command, options in [('connect', {'browser': 'integrated'}),
                                 ('connect', {'browser': 'integrated'}), ('close', {})]:
            worker.commands.put((command, options))
        context = SimpleNamespace(close=AsyncMock())
        page = SimpleNamespace(is_closed=Mock(return_value=False))
        editor = SimpleNamespace(check=AsyncMock(), apply_prompt=AsyncMock())
        failed_driver, recovered_driver = AsyncMock(), AsyncMock()
        failed_driver.__aexit__.side_effect = RuntimeError('fixture driver exit failure')
        with tempfile.TemporaryDirectory() as directory, patch.object(tasks, 'DATA', Path(directory)), \
                patch('playwright.async_api.async_playwright', side_effect=[failed_driver, recovered_driver]) as factory, \
                patch.object(internal, 'connect', AsyncMock(side_effect=[RuntimeError('fixture attach failure'), (context, page)])) as attach, \
                patch.object(internal, 'IntegratedMusicful', return_value=editor), self.assertLogs('musicfull.worker', level='WARNING'):
            await worker.async_loop()
        self.assertEqual(factory.call_count, 2)
        self.assertEqual(attach.await_count, 2)
        failed_driver.__aexit__.assert_awaited_once()
        recovered_driver.__aexit__.assert_awaited_once()
        context.close.assert_awaited_once()

    def test_command_summary_never_copies_login_values(self):
        self.assertEqual(tasks.command_summary('account.login', {'password': 'secret', 'email': 'secret'}), {'command': 'account.login'})


if __name__ == '__main__':
    unittest.main()

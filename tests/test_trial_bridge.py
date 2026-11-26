"""No real browser, credentials, profile, Store or Musicful network is used."""
from concurrent.futures import Future
import copy
import json
import os
from pathlib import Path
import queue
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from musicfull.desktop_bridge import BridgeError, DesktopBridge


class StoreFixture:
    def __init__(self, directory):
        self._data = Path(directory)
        self.settings = {'folder': directory, 'quantity': 4}
        self.library, self.history, self.receipts, self.saved = [], [], set(), []

    def save(self):
        self.saved.append(copy.deepcopy(self.settings))


class WorkerFixture:
    def __init__(self):
        self.thread = SimpleNamespace(is_alive=lambda: True)
        self.commands = []

    def submit(self, name, options):
        self.commands.append((name, options))


class TrialBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.store = StoreFixture(self.temporary.name)
        self.worker = WorkerFixture()
        self.events = queue.Queue()
        self.host_calls = []
        self.status = {'ready': True, 'visible': False, 'url': 'https://www.musicful.ai/create?token=fixture#private',
                       'endpoint': 'http://127.0.0.1:9876', 'profile': 'PRIVATE-PROFILE', 'password': 'PRIVATE-SECRET'}
        self.embedded = SimpleNamespace(status=lambda: self.status)
        self.bridge = DesktopBridge(self.store, self.worker, self.events, host_dispatch=self.host,
                                    embedded=self.embedded)

    def host(self, name, payload):
        self.host_calls.append((name, payload))
        future = Future()
        future.set_result({'ok': True})
        return future

    def connect(self):
        self.bridge.dispatch('musicful.open')
        self.events.put(('idle', None))
        self.bridge.drain_events()

    def test_integrated_default_and_safe_snapshot(self):
        state = self.bridge.state()
        self.assertEqual(state['settings']['browser'], 'integrated')
        self.assertTrue(state['runtime']['embeddedStatus']['available'])
        self.assertEqual(state['runtime']['embeddedStatus']['url'], 'https://www.musicful.ai/create')
        encoded = json.dumps(state)
        for secret in ('PRIVATE-SECRET', 'PRIVATE-PROFILE', '127.0.0.1:9876', '?token=', '#private'):
            self.assertNotIn(secret, encoded)
        self.assertEqual(self.store.saved, [])

    def test_bad_manager_snapshot_does_not_break_state(self):
        self.status['url'] = 'https://[invalid'
        self.assertEqual(self.bridge.state()['runtime']['embeddedStatus']['url'], '')
        self.embedded.status = lambda: (_ for _ in ()).throw(RuntimeError('private endpoint'))
        self.assertNotIn('private endpoint', json.dumps(self.bridge.state()))

    def test_open_connects_integrated_and_external_remains_available(self):
        self.connect()
        self.assertEqual(self.worker.commands[0][0], 'connect')
        self.assertEqual(self.worker.commands[0][1]['browser'], 'integrated')
        self.assertTrue(self.bridge.connected)
        self.assertEqual(self.bridge.state()['session']['connectionBrowser'], 'integrated')
        self.bridge.dispatch('settings.save', {'browser': 'chrome'})
        self.assertFalse(self.bridge.connected)
        self.bridge.dispatch('connection.connect')
        self.assertEqual(self.worker.commands[-1][1]['browser'], 'chrome')

    def test_show_preserves_css_pixels_and_hide_does_not_initialize(self):
        bounds = {'x': 253.5, 'y': 309, 'width': 912.25, 'height': 540}
        result = self.bridge.dispatch('musicful.show', {'bounds': bounds})
        self.assertEqual(self.host_calls[-1], ('musicful.show', {'bounds': bounds}))
        self.assertEqual(self.bridge.operation(result['operationId'])['status'], 'complete')
        self.bridge.dispatch('musicful.hide')
        self.assertEqual(self.host_calls[-1], ('musicful.hide', {}))
        self.assertEqual(self.worker.commands, [])

    def test_bounds_validation(self):
        valid = {'x': 0, 'y': 32, 'width': 800, 'height': 500}
        for key, value in [('x', True), ('x', float('nan')), ('y', float('inf')),
                           ('width', 0), ('height', -1), ('width', '800'), ('x', 100001)]:
            with self.subTest(key=key, value=value), self.assertRaises(BridgeError):
                self.bridge.dispatch('musicful.show', {'bounds': {**valid, key: value}})
        self.assertEqual(self.host_calls, [])

    def test_login_credentials_are_not_saved_hashed_or_cached(self):
        self.connect()
        before = copy.deepcopy(self.store.saved)
        fixture = {'email': 'qa@example.invalid', 'password': '  TEST-ONLY-PASSWORD  '}
        with patch('musicfull.desktop_bridge.hashlib.sha256', side_effect=AssertionError('secret hashed')):
            self.bridge.dispatch('account.login', fixture, request_id='same-request')
        self.assertEqual(self.worker.commands[-1], ('account.login', fixture))
        self.assertEqual(self.store.saved, before)
        self.assertNotIn('same-request', self.bridge._requests)
        self.assertNotIn(fixture['password'], json.dumps(self.bridge.state()))
        self.events.put(('idle', None)); self.bridge.drain_events()
        self.bridge.dispatch('account.login', fixture, request_id='same-request')
        self.assertEqual(sum(name == 'account.login' for name, _ in self.worker.commands), 2)
        self.assertFalse(self.bridge.state()['session']['authenticationVerified'])

    def test_login_requires_connected_integrated_session(self):
        with self.assertRaises(BridgeError):
            self.bridge.dispatch('account.login', {'email': 'qa@example.invalid', 'password': 'fixture'})
        self.assertEqual(self.worker.commands, [])

    def test_login_submit_error_cannot_expose_call_log(self):
        self.connect()
        self.worker.submit = lambda *_: (_ for _ in ()).throw(RuntimeError('PASSWORD-IN-CALL-LOG'))
        with self.assertRaises(BridgeError) as error:
            self.bridge.dispatch('account.login', {'email': 'qa@example.invalid', 'password': 'fixture'})
        self.assertNotIn('PASSWORD-IN-CALL-LOG', str(error.exception))
        self.assertFalse(self.bridge.busy)

    def test_preview_cannot_open_native_site(self):
        self.bridge.host_dispatch = None
        with self.assertRaises(BridgeError) as error:
            self.bridge.dispatch('musicful.open')
        self.assertEqual(error.exception.code, 'host_unavailable')
        self.assertEqual(self.worker.commands, [])

    @unittest.skipUnless(os.environ.get('MUSICFULL_TRIAL_WEB_QA') == '1', 'Optional isolated headless frontend QA')
    def test_frontend_native_contract_and_responsive_pages(self):
        from musicfull.browser import find_browser
        from musicfull.desktop_bridge import BridgeServer
        from playwright.sync_api import sync_playwright
        server = BridgeServer(self.bridge).start()
        self.addCleanup(server.close)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(find_browser('brave')), headless=True)
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 1000}, reduced_motion='reduce')
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(server.launch_url)
                page.wait_for_selector('#startup-intro', state='hidden')
                for theme in ('dark', 'light'):
                    page.evaluate('(value)=>document.documentElement.dataset.theme=value', theme)
                    for width, height in ((1440, 1000), (1280, 900), (1100, 900), (900, 640), (760, 900), (390, 844)):
                        page.set_viewport_size({'width': width, 'height': height})
                        for name in ('create', 'musicful', 'library', 'history', 'diagnostics', 'settings', 'about'):
                            # Use the actual navigation button; small-view sidebar is
                            # collapsed and force targets the same click listener.
                            page.locator(f'.nav-item[data-page="{name}"]').dispatch_event('click')
                            page.wait_for_timeout(20)
                            self.assertTrue(page.locator('#page-'+name).is_visible())
                            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), width+1,
                                                 (theme, width, name))
                page.set_viewport_size({'width': 1440, 'height': 1000})
                self.connect()
                page.wait_for_timeout(650)
                page.locator('.nav-item[data-page="musicful"]').click()
                page.wait_for_timeout(150)
                self.assertEqual(page.locator('iframe').count(), 0)
                page.locator('#toggle-account').click()
                page.locator('#account-email').fill('qa@example.invalid')
                page.locator('#account-password').fill('TEST-ONLY-TRANSIENT')
                page.locator('#account-login').click()
                page.wait_for_timeout(100)
                self.assertEqual(page.locator('#account-password').input_value(), '')
                self.assertTrue(page.locator('#integrated-account').is_hidden())
                self.assertEqual(self.worker.commands[-1][0], 'account.login')
                self.events.put(('idle', None)); self.bridge.drain_events()
                page.wait_for_timeout(100)
                page.evaluate("document.getElementById('confirm-dialog').showModal()")
                page.wait_for_timeout(150)
                self.assertEqual(self.host_calls[-1][0], 'musicful.hide')
                page.evaluate("document.getElementById('confirm-dialog').close()")
                page.wait_for_timeout(150)
                self.assertEqual(self.host_calls[-1][0], 'musicful.show')
                page.locator('.nav-item[data-page="library"]').click()
                page.wait_for_timeout(150)
                self.assertEqual(self.host_calls[-1][0], 'musicful.hide')
                self.assertEqual(errors, [])
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main()

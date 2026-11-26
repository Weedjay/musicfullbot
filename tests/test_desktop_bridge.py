"""Loopback security and UI/Worker contracts; no browser, GUI or generation."""

from concurrent.futures import Future
import copy
import http.client
import hashlib
import json
from pathlib import Path
import queue
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from musicfull.desktop_bridge import BridgeError, BridgeServer, DesktopBridge
from musicfull.diagnostics import DiagnosticLog
from musicfull.storage import ROOT, Store, read


PROMPTS = [
    {'id': 'one', 'name': 'One', 'category': 'Trap', 'subcategory': 'A', 'styles': 'Original one', 'tags': [], 'favorite': False},
    {'id': 'two', 'name': 'Two', 'category': 'Trap', 'subcategory': 'B', 'styles': 'Original two', 'tags': [], 'favorite': False},
    {'id': 'three', 'name': 'Three', 'category': 'Lo-Fi', 'subcategory': 'A', 'styles': 'Original three', 'tags': [], 'favorite': True},
]


class FakeWorker:
    def __init__(self):
        self.thread = SimpleNamespace(is_alive=lambda: True)
        self.stop = threading.Event()
        self.commands = []
        self.stops = 0

    def submit(self, name, payload):
        self.commands.append((name, copy.deepcopy(payload)))

    def request_stop(self):
        self.stops += 1
        self.stop.set()


class DesktopBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.addCleanup(self.temporary.cleanup)
        self.data = self.root/'data'
        self.patch_data = patch('musicfull.storage.DATA', self.data)
        self.patch_data.start()
        self.addCleanup(self.patch_data.stop)
        self.store = Store()
        self.store.library = copy.deepcopy(PROMPTS)
        self.folder = self.root/'songs'
        self.folder.mkdir()
        self.store.settings.update(folder=str(self.folder), brave='', quantity=4, secret_token='must-not-leak')
        self.store.save()
        self.worker, self.events = FakeWorker(), queue.Queue()
        self.diag = DiagnosticLog(self.data)
        self.addCleanup(self.diag.close)
        self.host_calls = []
        self.future = Future()
        def host(action, payload):
            self.host_calls.append((action, payload, threading.current_thread().name))
            return self.future
        self.bridge = DesktopBridge(self.store, self.worker, self.events, self.diag, host)
        self.bridge.connected = True  # Fake context only; no browser or SDK starts.
        self.bridge._connected_browser = 'brave'
        self.browser_patch = patch('musicfull.browser.list_browser_status', return_value={
            name: {'id': name, 'name': name, 'available': True, 'installed': True}
            for name in ('brave', 'chrome', 'edge')})
        self.browser_patch.start()
        self.addCleanup(self.browser_patch.stop)
        self.addCleanup(self.bridge.close)

    def test_state_is_allowlisted_and_does_not_claim_login(self):
        state = self.bridge.state()
        self.assertNotIn('secret_token', json.dumps(state))
        self.assertFalse(state['session']['authenticationVerified'])
        self.assertFalse(state['session']['creditsVerified'])
        self.assertEqual(state['counts']['prompts'], 3)
        self.assertEqual(state['settings']['theme'], 'light')

    def test_manual_start_preserves_edited_text_and_receipts_without_library_mutation(self):
        self.store.receipts.add('already-acknowledged')
        text = '  do not normalize\nthis prompt  '
        self.bridge.dispatch('generation.start', {'promptId': 'one', 'category': 'Trap', 'subcategory': 'A',
                                                'quantity': 4, 'random': False, 'text': text}, 'start-once')
        command, payload = self.worker.commands[0]
        self.assertEqual(command, 'run')
        self.assertEqual(payload['prompt']['styles'], text)
        self.assertEqual(payload['pool'], [])
        self.assertTrue(payload['prompt']['id'].startswith('manual-'))
        self.assertIn('already-acknowledged', payload['acknowledged_ids'])
        self.assertEqual(self.store.library[0]['styles'], 'Original one')
        self.assertTrue(self.bridge.state()['session']['running'])

    def test_manual_start_needs_no_library_identifier_and_keeps_originals_exact(self):
        before = copy.deepcopy(self.store.library)
        self.bridge.dispatch('generation.start', {'text': 'My manual instrumental', 'category': 'New musical style',
                                                'quantity': 2, 'random': False})
        options = self.worker.commands[0][1]
        self.assertEqual(options['prompt']['name'], 'Prompt personalizado')
        self.assertEqual(options['prompt']['category'], 'New musical style')
        self.assertEqual(options['prompt']['styles'], 'My manual instrumental')
        self.assertEqual(self.store.library, before)

    def test_unchanged_selected_prompt_keeps_original_identity_and_is_an_execution_copy(self):
        self.bridge.dispatch('generation.start', {'promptId': 'one', 'text': PROMPTS[0]['styles'],
                                                'quantity': 1, 'random': False})
        prompt = self.worker.commands[0][1]['prompt']
        self.assertEqual(prompt, PROMPTS[0])
        prompt['name'] = 'Execution-local mutation'
        self.assertEqual(self.store.library[0], PROMPTS[0])

    def test_random_pool_is_exact_and_manual_limit_uses_utf16_before_worker(self):
        self.bridge.dispatch('generation.start', {'category': 'Trap', 'subcategory': 'A', 'quantity': 2, 'random': True})
        self.assertEqual([item['id'] for item in self.worker.commands[0][1]['pool']], ['one'])
        self.events.put(('idle', None)); self.bridge.drain_events()
        with self.assertRaises(BridgeError) as error:
            self.bridge.dispatch('generation.start', {'text': '😀'*101, 'quantity': 1, 'random': False})
        self.assertEqual(error.exception.code, 'prompt_too_long')
        self.assertEqual(len(self.worker.commands), 1)

    def test_http_retry_idempotency_never_submits_a_second_run(self):
        body = {'promptId': 'one', 'quantity': 1, 'random': True, 'category': 'Trap'}
        first = self.bridge.dispatch('generation.start', body, 'same-request')
        second = self.bridge.dispatch('generation.start', body, 'same-request')
        self.assertEqual(first, second)
        self.assertEqual(len(self.worker.commands), 1)
        with self.assertRaises(BridgeError):
            self.bridge.dispatch('generation.start', dict(body, quantity=2), 'same-request')

    def test_stop_calls_cooperative_worker_api_and_waits_for_idle(self):
        self.bridge.dispatch('generation.stop')
        self.bridge.dispatch('generation.stop')
        self.assertEqual(self.worker.stops, 1)
        self.assertTrue(self.bridge.state()['session']['busy'])
        self.events.put(('idle', None))
        self.bridge.drain_events()
        self.assertFalse(self.bridge.state()['session']['busy'])

    def test_worker_history_is_persisted_once_and_receipts_are_kept_after_removal(self):
        record = {'file': '1.mp3', 'path': str(self.folder/'1.mp3'), 'date': '2026-11-23',
                  'category': 'Trap', 'prompt': 'Original', 'track_id': 'track-once'}
        self.events.put(('history', record)); self.events.put(('history', record))
        self.bridge.drain_events()
        self.assertEqual(len(self.store.history), 1)
        self.assertEqual(len(read(self.data/'history.json', [])), 1)
        identifier = self.bridge.history()['items'][0]['id']
        self.bridge.dispatch('history.remove', {'id': identifier})
        self.assertEqual(self.store.history, [])
        self.assertIn('track-once', read(self.data/'history_receipts.json', []))

    def test_restored_downloads_only_set_timing_baseline(self):
        self.bridge.timing.start()
        self.events.put(('metrics', {'generated': 72, 'downloaded': 72, 'pending': 8, 'failures': 0, 'target': 80}))
        self.bridge.drain_events()
        self.assertIsNone(self.bridge.state()['session']['eta'])
        self.assertEqual(self.bridge.timing._baseline, 72)

    def test_clear_history_requires_confirmation_and_idle_without_touching_files(self):
        for payload in ({}, {'confirmed': False}, {'confirmed': 'true'}):
            with self.subTest(payload=payload), self.assertRaises(BridgeError) as error:
                self.bridge.dispatch('history.clear', payload)
            self.assertEqual((error.exception.code, error.exception.status), ('confirmation_required', 409))
        for field in ('busy', 'running', 'stopping'):
            setattr(self.bridge, field, True)
            with self.subTest(field=field), self.assertRaises(BridgeError) as error:
                self.bridge.dispatch('history.clear', {'confirmed': True})
            self.assertEqual((error.exception.code, error.exception.status), ('busy', 409))
            setattr(self.bridge, field, False)

    def test_clear_history_keeps_audio_receipts_and_execution_across_reload_and_retry(self):
        audio = self.folder/'0042.mp3'
        audio.write_bytes(b'actual existing audio bytes fixture')
        records = [{'track_id': 'saved-track', 'file': audio.name, 'path': str(audio), 'date': '2026-11-23'}]
        self.store.history = copy.deepcopy(records)
        self.store.receipts.add('previously-removed-track')
        self.store.save()
        ledger = self.data/'execution.json'
        ledger.write_text(json.dumps({'state': 'running', 'saved': records}), encoding='utf-8')
        before_ledger = ledger.read_bytes()
        self.bridge.metrics.update(downloaded=72, generated=73, target=80)
        self.bridge.timing.start()
        self.bridge.timing.observe(72, 80)
        metrics, baseline, revision = self.bridge.metrics.copy(), self.bridge.timing._baseline, self.bridge.history_revision
        self.worker.thread = SimpleNamespace(is_alive=lambda: False)
        response = self.bridge.dispatch('history.clear', {'confirmed': True}, 'clear-once')
        self.assertEqual(response['cleared'], 1)
        self.assertEqual(self.bridge.dispatch('history.clear', {'confirmed': True}, 'clear-once'), response)
        self.assertEqual(self.bridge.history_revision, revision+1)
        self.assertEqual(self.store.history, [])
        self.assertEqual(audio.read_bytes(), b'actual existing audio bytes fixture')
        self.assertEqual(ledger.read_bytes(), before_ledger)
        self.assertEqual(self.bridge.metrics, metrics)
        self.assertEqual(self.bridge.timing._baseline, baseline)
        reloaded = Store()
        self.assertEqual(reloaded.history, [])
        self.assertTrue({'saved-track', 'previously-removed-track'}.issubset(reloaded.receipts))

    def test_clear_history_save_failure_restores_memory_and_does_not_publish_revision(self):
        record = {'track_id': 'not-yet-receipted', 'file': 'fixture.mp3'}
        self.store.history = [record]
        self.store.receipts.add('previous-receipt')
        before_receipts = self.store.receipts.copy()
        before_revision = self.bridge.revision, self.bridge.history_revision
        with patch.object(self.store, 'save', side_effect=OSError('fixture disk failure')):
            with self.assertRaises(OSError):
                self.bridge.dispatch('history.clear', {'confirmed': True})
        self.assertEqual(self.store.history, [record])
        self.assertEqual(self.store.receipts, before_receipts)
        self.assertEqual((self.bridge.revision, self.bridge.history_revision), before_revision)

    def test_host_dialog_is_async_and_path_result_is_saved_only_on_completion(self):
        response = self.bridge.dispatch('dialog.folder', {})
        identifier = response['operationId']
        self.assertEqual(self.bridge.operation(identifier)['status'], 'pending')
        self.future.set_result(self.root/'chosen')
        self.assertEqual(self.bridge.operation(identifier)['status'], 'complete')
        self.assertEqual(self.store.settings['folder'], str(self.root/'chosen'))
        self.assertEqual(self.host_calls[0][0], 'dialog.folder')

    def test_host_ui_future_callback_does_not_perform_persistence_inline(self):
        response = self.bridge.dispatch('dialog.folder', {})
        with patch.object(self.store, 'save', wraps=self.store.save) as save:
            self.future.set_result(str(self.root/'chosen'))
            save.assert_not_called()
            self.bridge.operation(response['operationId'])
            save.assert_called_once()

    def test_shutdown_rejects_new_commands_without_owning_worker_lifecycle(self):
        self.bridge.begin_close()
        with self.assertRaises(BridgeError):
            self.bridge.dispatch('connection.connect')
        self.assertEqual(self.worker.commands, [])
        self.bridge.dispatch('generation.stop')
        self.assertEqual(self.worker.stops, 1)

    def test_import_appends_and_skips_existing_ids_and_normalized_text(self):
        with self.assertRaises(BridgeError):
            self.bridge.dispatch('library.import', {})
        target = self.root/'import.json'
        before = copy.deepcopy(self.store.library)
        new = dict(PROMPTS[2], id='new-import', name='New import', category='New category', styles='New unique imported text')
        changed_original = dict(PROMPTS[0], name='Attempted overwrite', styles='Altered original')
        duplicate_text = dict(new, id='another-new', styles='  ORIGINAL ONE  ')
        target.write_text(json.dumps([new, changed_original, duplicate_text]), encoding='utf-8')
        response = self.bridge.dispatch('library.import', {'confirmed': True})
        self.future.set_result(target)
        operation = self.bridge.operation(response['operationId'])
        self.assertEqual(operation['status'], 'complete')
        self.assertEqual(operation['result']['added'], 1)
        self.assertEqual(operation['result']['skipped'], 2)
        self.assertEqual(self.store.library[:3], before)
        self.assertEqual(self.store.library[3]['id'], 'new-import')

    def test_theme_persists_and_unknown_settings_are_rejected(self):
        self.bridge.dispatch('settings.save', {'theme': 'light'})
        self.assertEqual(read(self.data/'settings.json', {})['theme'], 'light')
        with self.assertRaises(BridgeError):
            self.bridge.dispatch('settings.save', {'cookies': 'secret'})

    def test_theme_defaults_to_light_in_memory_and_preserves_explicit_choices(self):
        for saved, expected in ((None, 'light'), ('invalid', 'light'), ('dark', 'dark'), ('light', 'light')):
            with self.subTest(saved=saved):
                if saved is None:
                    self.store.settings.pop('theme', None)
                else:
                    self.store.settings['theme'] = saved
                with patch.object(self.store, 'save') as save:
                    bridge = DesktopBridge(self.store, self.worker, self.events)
                try:
                    save.assert_not_called()
                    self.assertEqual(self.store.settings['theme'], expected)
                    self.assertEqual(bridge.state()['settings']['theme'], expected)
                finally:
                    bridge.close()

    def test_known_history_id_is_required_for_file_actions(self):
        with self.assertRaises(BridgeError):
            self.bridge.dispatch('history.open', {'path': str(self.root/'private.txt')})
        self.assertEqual(self.host_calls, [])

    def test_all_browser_and_renderer_profiles_are_protected_from_media_and_reports(self):
        for name in ('browser-profile', 'browser-profiles/chrome', 'browser-profiles/edge', 'ui-profile', 'webview-profile'):
            with self.subTest(profile=name):
                path = self.data/name/'cached.mp3'
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'private profile data fixture')
                record = {'track_id': name, 'file': path.name, 'path': str(path), 'date': '2026-11-23'}
                self.store.history.append(record)
                identifier = self.bridge.history()['items'][0]['id']
                with self.assertRaises(BridgeError):
                    self.bridge.media_path(identifier)
                with self.assertRaises(ValueError):
                    self.diag.export_report(path.parent/'support.txt')

    def test_library_filter_is_exact_and_existing_prompts_cannot_be_removed(self):
        result = self.bridge.library(category='Trap')
        self.assertEqual([item['id'] for item in result['items']], ['one', 'two'])
        with self.assertRaises(BridgeError) as error:
            self.bridge.dispatch('library.delete', {'id': 'one', 'confirmed': True})
        self.assertEqual(error.exception.code, 'readonly')

    def test_library_only_adds_new_custom_prompt_and_category_without_changing_originals(self):
        before = copy.deepcopy(self.store.library)
        originals = [ROOT/name for name in ('presets.json', 'prompt_pack_2800.json', 'prompt_catalog_v2.json', 'prompt_pack_gym_comedy.json')]
        hashes = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in originals}
        item = dict(PROMPTS[0], source='spoofed', favorite=True)
        with self.assertRaises(BridgeError) as error:
            self.bridge.dispatch('library.save', {'item': item})
        self.assertEqual(error.exception.code, 'readonly')
        new = dict(item, id='unknown-client-id', category='A brand new genre', name='My addition', styles='Unique additional style')
        response = self.bridge.dispatch('library.add', {'item': new})
        self.assertTrue(response['id'].startswith('custom-'))
        self.assertNotEqual(response['id'], 'unknown-client-id')
        self.assertEqual(self.store.library[:3], before)
        self.assertEqual(self.store.library[-1]['source'], 'custom')
        self.assertEqual(hashes, {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in originals})
        self.assertIn('A brand new genre', [item['name'] for item in self.bridge.library()['categories']])
        with self.assertRaises(BridgeError):
            self.bridge.dispatch('library.add', {'item': dict(new, favorite=float('nan'))})

    def test_browser_preference_is_enum_and_requires_reconnecting_without_legacy_override(self):
        self.store.settings['brave'] = 'old-brave-path'
        self.bridge.dispatch('settings.save', {'browser': 'chrome'})
        self.assertFalse(self.bridge.connected)
        self.assertEqual(self.store.settings['brave'], 'old-brave-path')
        with self.assertRaises(BridgeError) as error:
            self.bridge.dispatch('generation.start', {'text': 'Manual text', 'random': False, 'quantity': 1})
        self.assertEqual(error.exception.code, 'not_connected')
        self.bridge.dispatch('connection.connect')
        self.assertEqual(self.worker.commands[-1][1]['browser'], 'chrome')
        self.assertEqual(self.worker.commands[-1][1]['brave'], '')
        self.assertEqual({item['id'] for item in self.bridge.state()['runtime']['browsers']}, {'brave', 'chrome'})
        for provider in ('edge', 'unknown'):
            with self.subTest(provider=provider), self.assertRaises(BridgeError):
                self.bridge.dispatch('settings.save', {'browser': provider})

    def test_saved_edge_or_unknown_provider_falls_back_consistently_without_removing_profiles(self):
        profile = self.data/'browser-profiles'/'edge'/'keep-profile.json'
        profile.parent.mkdir(parents=True)
        profile.write_bytes(b'untouched legacy profile fixture')
        for provider in ('edge', 'unknown'):
            with self.subTest(provider=provider):
                self.store.settings['browser'] = provider
                self.store.save()
                bridge = DesktopBridge(self.store, self.worker, self.events, self.diag)
                try:
                    self.assertEqual(read(self.data/'settings.json', {})['browser'], provider)
                    self.assertEqual(bridge.state()['settings']['browser'], 'brave')
                    bridge.dispatch('connection.connect')
                    self.assertEqual(self.worker.commands[-1][1]['browser'], 'brave')
                    self.assertEqual(read(self.data/'settings.json', {})['browser'], 'brave')
                    self.events.put(('idle', None)); bridge.drain_events()
                    self.assertTrue(bridge.connected)
                    bridge.dispatch('generation.start', {'text': 'Manual text', 'random': False, 'quantity': 1})
                    self.assertEqual(self.worker.commands[-1][1]['browser'], 'brave')
                    self.events.put(('idle', None)); bridge.drain_events()
                    self.assertEqual(profile.read_bytes(), b'untouched legacy profile fixture')
                finally:
                    bridge.close()

    def test_provider_changed_while_connecting_does_not_mark_another_provider_connected(self):
        self.bridge.dispatch('connection.connect')
        self.bridge.dispatch('settings.save', {'browser': 'chrome'})
        self.events.put(('idle', None))
        self.bridge.drain_events()
        self.assertFalse(self.bridge.connected)
        self.assertEqual(self.bridge.state()['session']['connectionBrowser'], 'brave')
        with self.assertRaises(BridgeError):
            self.bridge.dispatch('generation.start', {'text': 'Manual text', 'random': False, 'quantity': 1})

    def make_server(self):
        ui = self.root/'web'
        ui.mkdir()
        (ui/'index.html').write_text('<!doctype html><html data-theme="dark"><title>Bridge fixture</title>', encoding='utf-8')
        (ui/'app.js').write_text('/* fixture */', encoding='utf-8')
        (ui/'edge.ico').write_bytes(b'icon fixture')
        server = BridgeServer(self.bridge, assets_dir=ui, resource_root=self.root).start()
        self.addCleanup(server.close)
        return server

    def request(self, server, path, *, method='GET', body=None, token=True, origin=None, host=None):
        address = server.httpd.server_address
        connection = http.client.HTTPConnection(address[0], address[1], timeout=3)
        headers = {}
        if token: headers['Authorization'] = 'Bearer '+server.token
        if origin is not None: headers['Origin'] = origin
        if host is not None: headers['Host'] = host
        if body is not None:
            body = json.dumps(body)
            headers['Content-Type'] = 'application/json'
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        data = response.read()
        result = response.status, dict(response.getheaders()), data
        connection.close()
        return result

    def test_http_auth_origin_host_and_no_cors(self):
        server = self.make_server()
        self.assertEqual(self.request(server, '/api/state', token=False)[0], 401)
        self.assertEqual(self.request(server, '/api/state', origin='https://attacker.invalid')[0], 403)
        self.assertEqual(self.request(server, '/api/state', host='attacker.invalid')[0], 403)
        status, headers, body = self.request(server, '/api/state')
        self.assertEqual(status, 200)
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        self.assertNotIn(server.token.encode(), body)
        self.assertNotIn(b'must-not-leak', body)
        self.assertEqual(headers['Cache-Control'], 'no-store')

    def test_mutations_require_same_origin_and_json(self):
        server = self.make_server()
        request = {'action': 'settings.save', 'payload': {'theme': 'light'}}
        self.assertEqual(self.request(server, '/api/action', method='POST', body=request)[0], 403)
        self.assertEqual(self.request(server, '/api/action', method='POST', body=request, origin=server.base_url)[0], 200)
        self.assertEqual(self.store.settings['theme'], 'light')

    def test_static_and_api_paths_never_expose_internal_json(self):
        server = self.make_server()
        for name in ('/../data/settings.json', '/%2e%2e/data/settings.json', '/assets/../data/settings.json', '/settings.json'):
            with self.subTest(name=name):
                self.assertEqual(self.request(server, name, token=False)[0], 404)
        self.assertEqual(self.request(server, '/', token=False)[0], 200)

    def test_initial_html_honors_only_allowlisted_saved_theme_and_static_icons_work(self):
        server = self.make_server()
        self.store.settings['theme'] = 'light'
        status, headers, content = self.request(server, '/', token=False)
        self.assertEqual(status, 200)
        self.assertIn(b'data-theme="light"', content)
        self.assertEqual(int(headers['Content-Length']), len(content))
        self.store.settings['theme'] = '<script>untrusted</script>'
        content = self.request(server, '/', token=False)[2]
        self.assertIn(b'data-theme="light"', content)
        self.assertNotIn(b'<script>', content)
        (server.assets_dir/'index.html').write_text('<html data-theme="light">', encoding='utf-8')
        self.store.settings['theme'] = 'dark'
        self.assertIn(b'data-theme="dark"', self.request(server, '/', token=False)[2])
        self.assertEqual(self.request(server, '/edge.ico', token=False)[0], 200)

    def test_server_refuses_public_network_binding(self):
        with self.assertRaises(ValueError):
            BridgeServer(self.bridge).start(host='0.0.0.0')

    def test_media_is_authenticated_and_resolves_only_known_audio(self):
        audio = self.folder/'1.mp3'
        audio.write_bytes(b'fixture audio')
        self.store.history.append({'track_id': 'one', 'path': str(audio), 'file': audio.name, 'date': '2026-11-23'})
        server = self.make_server()
        identifier = self.bridge.history()['items'][0]['id']
        self.assertEqual(self.request(server, '/api/media/'+identifier, token=False)[0], 401)
        self.assertEqual(self.request(server, '/api/media/not-a-record')[0], 404)
        status, _, data = self.request(server, '/api/media/'+identifier)
        self.assertEqual(status, 200)
        self.assertEqual(data, b'fixture audio')


if __name__ == '__main__':
    unittest.main()

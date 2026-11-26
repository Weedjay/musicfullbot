import json
import logging
from pathlib import Path
import tempfile
import threading
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from musicfull.diagnostics import DiagnosticLog, environment_info, redact_text, sanitize_details
from musicfull.version import APP_VERSION, BUILD_ID


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='musicfull-diagnostic-test-')
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def log(self, **options):
        log = DiagnosticLog(self.directory, **options)
        self.addCleanup(log.close)
        return log

    def test_persistence_reopen_and_idempotent_close(self):
        log = self.log()
        self.assertEqual(log.logger.name, 'musicfull')
        self.assertFalse(log.logger.propagate)
        log.logger.info('Conexão preparada', extra={'details': {'track_id': '123', 'quantity': 4}})
        before = log.snapshot()
        self.assertGreater(log.revision, 0)
        log.close()
        log.close()
        self.assertNotIn(log._handler, log.logger.handlers)
        reopened = self.log()
        self.assertEqual(reopened.snapshot(), before)
        self.assertIn('Conexão preparada', reopened.render())

    def test_rotation_reloads_retained_files_oldest_first(self):
        log = self.log(max_bytes=700)
        for index in range(30):
            log.logger.info('Registro %02d %s', index, 'x' * 80)
        log.close()
        paths = [self.directory / f'diagnostics.jsonl.{number}' for number in (3, 2, 1)]
        paths.append(self.directory / 'diagnostics.jsonl')
        self.assertTrue(all(path.exists() for path in paths))
        expected = [json.loads(line)['message'] for path in paths for line in path.read_text(encoding='utf-8').splitlines()]
        reopened = self.log(max_bytes=700)
        self.assertEqual([item['message'] for item in reopened.snapshot()], expected)
        self.assertEqual(expected[-1], 'Registro 29 ' + 'x' * 80)
        self.assertFalse((self.directory / 'diagnostics.jsonl.4').exists())

    def test_thread_safe_capture_and_independent_snapshot(self):
        log = self.log()
        logger = logging.getLogger('musicfull.worker')
        threads = [threading.Thread(target=lambda n=number: [logger.info('worker-%d-item-%d', n, item)
                                                            for item in range(40)]) for number in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        records = log.snapshot()
        self.assertEqual(len(records), 240)
        self.assertEqual(len({item['message'] for item in records}), 240)
        self.assertTrue(all(item['source'] == 'musicfull.worker' for item in records))
        records[0]['details']['injected'] = 'changed'
        self.assertNotIn('injected', log.snapshot()[0]['details'])
        self.assertEqual(len(self.directory.joinpath('diagnostics.jsonl').read_text(encoding='utf-8').splitlines()), 240)

    def test_level_and_query_filter_searches_details_and_traceback(self):
        log = self.log()
        log.logger.info('Música pronta')
        log.logger.warning('Aguardar', extra={'details': {'track_id': '987654'}})
        try:
            raise ValueError('Falha de decodificação')
        except ValueError:
            log.logger.exception('Download falhou')
        log.logger.critical('Falha grave')
        log.logger.debug('Não registrar debug')
        self.assertEqual(len(log.snapshot()), 4)
        self.assertEqual(len(log.snapshot('Erros')), 2)
        self.assertEqual(len(log.snapshot('Somente erros')), 2)
        self.assertEqual(len(log.snapshot('Avisos e erros')), 3)
        self.assertEqual(len(log.snapshot('Avisos', '987654')), 1)
        self.assertEqual(len(log.snapshot(query='DECODIFICAÇÃO')), 1)
        rendered = log.render('ERROR')
        self.assertIn('ValueError', rendered)
        self.assertIn('Rastreamento', rendered)

    def test_mismatch_text_preserves_whitespace_repr_lengths_and_boundary(self):
        log = self.log()
        expected, actual = '  Piano 🎵\n', 'Piano 🎵'
        log.logger.error('Descrição divergente', extra={'details': {'expected': expected, 'observed': actual,
                                                                  'expected_mode': 'Simple', 'track_id': '77'}})
        details = log.snapshot()[0]['details']
        self.assertEqual(details['expected']['text'], expected)
        self.assertEqual(details['expected']['repr'], repr(expected))
        self.assertEqual(details['expected']['length'], len(expected))
        self.assertEqual(details['expected']['utf16_units'], len(expected.encode('utf-16-le')) // 2)
        self.assertIn(repr(expected).replace('\\', '\\\\'), log.render())
        long = sanitize_details({'actual': '\n' * 5000})['actual']
        self.assertEqual(len(long['text']), 4000)
        self.assertEqual(long['length'], 5000)
        self.assertTrue(long['truncated'])
        log.logger.error('Texto longo', extra={'details': {'actual': '\n' * 4000}})
        before = log.snapshot()[-1]['details']
        log.close()
        self.assertEqual(self.log().snapshot()[-1]['details'], before)

    def test_redaction_removes_headers_tokens_url_credentials_and_home_paths(self):
        secrets = ['my-password', 'my-token', 'cookie-private', 'bearer-private', 'url-password',
                   'query-private', 'fragment-private', 'quoted-secret', 'key-private']
        text = (
            'password=my-password token=my-token\nCookie: sid=cookie-private; other=cookie-private\n'
            'Authorization: Bearer bearer-private\n'
            'https://user:url-password@musicful.ai/song/123?token=query-private#fragment-private\n'
            '{"password": "quoted-secret", "api_key": "key-private"}\n'
            r'C:\Users\Friend Name\AppData\Local\MusicFull Bot\file.json' + '\n'
            r'C:\Users\Other Friend\Desktop\4.mp3'
        )
        safe = redact_text(text)
        for secret in secrets:
            self.assertNotIn(secret, safe)
        self.assertNotIn('Friend Name', safe)
        self.assertNotIn('Other Friend', safe)
        self.assertIn('https://musicful.ai/song/123', safe)
        self.assertIn('%LOCALAPPDATA%', safe)
        self.assertEqual(redact_text(safe), safe)
        self.assertNotIn('password with spaces', redact_text('password=my password with spaces track_id=123'))
        self.assertIn('track_id=123', redact_text('password=my password with spaces track_id=123'))
        self.assertEqual(redact_text('/api/music?email=relative-private#x'), '/api/music')
        self.assertNotIn('PRIVATE_BLOCK', redact_text('-----BEGIN RSA PRIVATE KEY-----\nPRIVATE_BLOCK\n-----END RSA PRIVATE KEY-----'))
        with patch.dict('os.environ', {'USERPROFILE': r'C:\Users\Me', 'LOCALAPPDATA': r'C:\Users\Me\AppData\Local'}):
            self.assertEqual(redact_text(r'C:\Users\Me\AppData\Local\MusicFull Bot'), r'%LOCALAPPDATA%\MusicFull Bot')
            self.assertNotIn('Me', redact_text(r'C:\\Users\\Me\\Downloads\\audio.mp3'))

    def test_structured_secrets_are_hidden_while_track_ids_and_quantities_remain(self):
        details = sanitize_details({'headers': {'Authorization': 'sensitive-A', 'Cookie': 'sensitive-B'},
                                    'refreshToken': 'sensitive-C', 'client_secret': 'sensitive-D',
                                    'credentials': {'user': 'sensitive-E'}, 'token_value': 'sensitive-F',
                                    'browser-profile': {'Cookies': 'sensitive-G'},
                                    'track_id': '123456', 'quantity': 4})
        encoded = json.dumps(details)
        self.assertNotIn('sensitive-', encoded)
        self.assertEqual(details['track_id'], '123456')
        self.assertEqual(details['quantity'], 4)

    def test_text_secret_assignments_hide_entire_nested_values(self):
        cases = (
            ('session=PRIVATE_SESSION_FIXTURE', 'PRIVATE_SESSION_FIXTURE'),
            ("cookies='PRIVATE_COOKIE_FIXTURE'", 'PRIVATE_COOKIE_FIXTURE'),
            ('{"cookies":[{"name":"sid","value":"PRIVATE_COOKIE_FIXTURE"}],"quantity":4}', 'PRIVATE_COOKIE_FIXTURE'),
            ('session=[{"one":["PRIVATE_NESTED_A",{"two":"PRIVATE_NESTED_B"}]},'
             '["PRIVATE_NESTED_C",{"escaped":"quote\\\" and ] }"}]] track_id=123', 'PRIVATE_NESTED_'),
        )
        for text, secret in cases:
            with self.subTest(text=text):
                safe = redact_text(text)
                self.assertNotIn(secret, safe)
                self.assertIn('[OCULTO]', safe)
                self.assertEqual(redact_text(safe), safe)
        safe_json = json.loads(redact_text(cases[2][0]))
        self.assertEqual(safe_json, {'cookies': '[OCULTO]', 'quantity': 4})
        self.assertIn('track_id=123', redact_text(cases[3][0]))
        self.assertNotIn('PRIVATE_BROKEN', redact_text('session=[{"value":"PRIVATE_BROKEN"}'))

    def test_raw_message_and_traceback_secret_values_never_reach_memory_disk_or_report(self):
        log = self.log()
        fixtures = (
            'session=PRIVATE_SESSION_FIXTURE',
            "cookies='PRIVATE_COOKIE_FIXTURE'",
            '{"cookies":[{"name":"sid","value":"PRIVATE_COOKIE_FIXTURE"}]}',
            '{"session":{"nested":["PRIVATE_NESTED_A",{"cookies":["PRIVATE_NESTED_B",'
            '{"other":"PRIVATE_NESTED_C"}]}]},"track_id":"123"}',
        )
        for message in fixtures:
            log.logger.error(message)
            try:
                raise RuntimeError(message)
            except RuntimeError:
                log.logger.exception('Exceção com diagnóstico de autenticação')
        combined = (json.dumps(log.snapshot(), ensure_ascii=False)
                    + self.directory.joinpath('diagnostics.jsonl').read_text(encoding='utf-8')
                    + log.build_report())
        for secret in ('PRIVATE_SESSION_FIXTURE', 'PRIVATE_COOKIE_FIXTURE', 'PRIVATE_NESTED_A',
                       'PRIVATE_NESTED_B', 'PRIVATE_NESTED_C'):
            self.assertNotIn(secret, combined)
        self.assertIn('RuntimeError', combined)
        self.assertIn('123', combined)

    def test_secret_values_do_not_reach_jsonl_tracebacks_or_export(self):
        log = self.log()
        try:
            raise RuntimeError('password=exception-private')
        except RuntimeError:
            log.logger.exception('Bearer message-private', extra={'details': {'api_key': 'detail-private'}})
        report = log.export_report(self.directory / 'support.txt')
        combined = self.directory.joinpath('diagnostics.jsonl').read_text(encoding='utf-8') + report.read_text(encoding='utf-8')
        for secret in ('exception-private', 'message-private', 'detail-private'):
            self.assertNotIn(secret, combined)
        self.assertIn('RuntimeError', combined)

    def test_report_allowlist_includes_requested_and_ledger_quantities_without_personal_stores(self):
        log = self.log()
        profile = self.directory / 'browser-profile'
        profile.mkdir()
        (profile / 'Cookies').write_text('COOKIE_DATABASE_NEVER_INCLUDE', encoding='utf-8')
        for name in ('settings.json', 'library.json', 'history.json'):
            (self.directory / name).write_text(json.dumps({'private': 'STORE_NEVER_INCLUDE'}), encoding='utf-8')
        execution = {'state': 'running', 'quantity': 4, 'completed_before': 0, 'failures': 1,
                     'generated_ids': ['991', '992'],
                     'saved': [{'track_id': '991', 'prompt': 'SAVED_PROMPT_NEVER_INCLUDE'}],
                     'cookies': 'LEDGER_SECRET_NEVER_INCLUDE',
                     'plan': {'random': True, 'prompt': {'id': 'dropbot-TRP-001', 'styles': ' Exact piano\n'},
                              'pool': [{'styles': 'POOL_NEVER_INCLUDE'}]}}
        pending = {'state': 'waiting', 'mode': 'simple', 'instrumental': True, 'expected': 2,
                   'before': ['001'], 'tracks': ['991', '992'], 'saved': [], 'prompt': ' Exact piano\n',
                   'metadata': {'quantity': 4, 'completed_before': 0, 'secret': 'METADATA_SECRET_NEVER_INCLUDE'}}
        (self.directory / 'execution.json').write_text(json.dumps(execution), encoding='utf-8')
        (self.directory / 'pending_generation.json').write_text(json.dumps(pending), encoding='utf-8')
        report = log.build_report({'requested_quantity': 2, 'selected_category': 'Trap', 'selected_variation': 'Dark Piano',
                                   'selected_prompt_id': 'dropbot-TRP-001', 'busy': True, 'running_music': True,
                                   'arbitrary_private': 'METRIC_SECRET_NEVER_INCLUDE'})
        for secret in ('COOKIE_DATABASE_NEVER_INCLUDE', 'STORE_NEVER_INCLUDE', 'SAVED_PROMPT_NEVER_INCLUDE',
                       'POOL_NEVER_INCLUDE', 'LEDGER_SECRET_NEVER_INCLUDE', 'METADATA_SECRET_NEVER_INCLUDE',
                       'METRIC_SECRET_NEVER_INCLUDE'):
            self.assertNotIn(secret, report)
        for value in ('"requested_quantity": 2', '"quantity": 4', '"expected": 2', '991', 'simple', 'Dark Piano',
                      APP_VERSION, BUILD_ID, 'Exact piano'):
            self.assertIn(value, report)

    def test_corrupt_ledger_and_jsonl_are_reported_without_crashing(self):
        self.directory.joinpath('diagnostics.jsonl').write_text('broken json\n{"wrong": "schema"}\n', encoding='utf-8')
        self.directory.joinpath('execution.json').write_text('[1, 2, 3]', encoding='utf-8')
        self.directory.joinpath('pending_generation.json').write_text('{broken', encoding='utf-8')
        log = self.log()
        self.assertEqual(log.snapshot()[0]['level'], 'WARNING')
        log.logger.info('Logging continua')
        report = log.build_report()
        self.assertIn('inválido; esperado objeto JSON', report)
        self.assertIn('erro de leitura', report)
        self.assertIn('JSONDecodeError', report)
        self.assertIn('Logging continua', report)
        log.close()
        self.assertTrue(any(item['message'] == 'Logging continua' for item in self.log().snapshot()))

    def test_jsonl_partial_tail_does_not_consume_next_complete_record(self):
        self.directory.joinpath('diagnostics.jsonl').write_bytes(b'{"partial":')
        log = self.log()
        log.logger.info('Registro completo')
        log.close()
        self.assertTrue(any(item['message'] == 'Registro completo' for item in self.log().snapshot()))

    def test_unicode_surrogates_cannot_break_capture_or_export(self):
        log = self.log()
        log.logger.error('Invalid character: \ud800', extra={'details': {'expected': 'Piano\ud800'}})
        self.assertIsNone(log.persistence_error)
        log.export_report(self.directory / 'unicode.txt')
        self.assertIn('\\ud800', self.directory.joinpath('unicode.txt').read_text(encoding='utf-8'))

    def test_persistence_failure_keeps_memory_and_does_not_raise_to_caller(self):
        log = self.log()
        with patch.object(log, '_persist', side_effect=OSError('password=write-private')):
            log.logger.error('Geração falhou de verdade', extra={'details': {'quantity': 4}})
        self.assertEqual(len(log.snapshot()), 1)
        self.assertIn('OSError', log.persistence_error)
        self.assertNotIn('write-private', log.persistence_error)
        self.assertIn('Geração falhou de verdade', log.build_report())
        log.logger.info('Persistência restaurada')
        self.assertIsNone(log.persistence_error)

    def test_unwritable_directory_still_accepts_memory_logging(self):
        occupied = self.directory / 'occupied'
        occupied.write_text('a file', encoding='utf-8')
        log = DiagnosticLog(occupied)
        self.addCleanup(log.close)
        log.logger.info('Diagnóstico em memória')
        self.assertIsNotNone(log.persistence_error)
        self.assertIn('Diagnóstico em memória', log.render())

    def test_unique_export_is_atomic_and_safe_during_background_logging(self):
        log = self.log()
        target = self.directory / 'support.txt'
        target.write_text('original report', encoding='utf-8')
        with patch('musicfull.diagnostics.os.replace', side_effect=OSError('injected failure')):
            with self.assertRaises(OSError):
                log.export_report(target)
        self.assertEqual(target.read_text(encoding='utf-8'), 'original report')
        self.assertFalse(list(self.directory.glob('.musicfull-report-*.tmp')))
        producer = threading.Thread(target=lambda: [log.logger.info('Background %d', number) for number in range(80)])
        producer.start()
        for _ in range(4):
            self.assertEqual(log.export_report(target), target)
            self.assertTrue(target.read_text(encoding='utf-8').startswith('MUSICFULL BOT'))
        producer.join()
        log.export_report(target)
        self.assertIn('Background 79', target.read_text(encoding='utf-8'))
        with self.assertRaises(ValueError):
            log.export_report(log.path)

    def test_export_never_overwrites_legacy_log_or_personal_files(self):
        log = self.log()
        for name in ('musicfull.log', 'settings.json', 'library.json', 'history.json'):
            path = self.directory / name
            path.write_bytes(b'original personal data')
            with self.subTest(name=name), self.assertRaises(ValueError):
                log.export_report(path)
            self.assertEqual(path.read_bytes(), b'original personal data')
        with self.assertRaises(ValueError):
            log.export_report(self.directory / 'browser-profile' / 'Cookies')
        with self.assertRaises(ValueError):
            log.export_report(self.directory / 'browser-profile' / 'support.txt')
        with self.assertRaises(ValueError):
            log.export_report(self.directory / 'stopped_batches' / 'support.txt')
        with self.assertRaises(ValueError):
            log.export_report(self.directory / 'arbitrary.json')
        self.assertFalse(self.directory.joinpath('browser-profile').exists())

    def test_memory_is_bounded_and_ui_render_does_not_limit_full_report(self):
        log = self.log(max_records=350)
        for index in range(400):
            log.logger.info('Sequence-%03d', index)
        self.assertEqual(len(log.snapshot()), 350)
        self.assertIn('Sequence-050', log.build_report())
        self.assertNotIn('Sequence-050', log.render())
        self.assertIn('últimos 300 de 350', log.render())

    def test_environment_labels_windows_11_by_build_without_hostname(self):
        with patch('musicfull.diagnostics.platform.system', return_value='Windows'), \
             patch('musicfull.diagnostics.platform.node', side_effect=AssertionError('hostname must not be collected')):
            for build, expected in ((19045, 'Windows 10'), (21999, 'Windows 10'),
                                    (22000, 'Windows 11'), (22631, 'Windows 11')):
                with self.subTest(build=build), patch.object(sys, 'getwindowsversion',
                        return_value=SimpleNamespace(major=10, minor=0, build=build), create=True):
                    info = environment_info()
                    self.assertEqual(info['os'], expected)
                    self.assertEqual(info['windows_build'], str(build))
                    self.assertEqual(info['app_version'], APP_VERSION)
                    self.assertEqual(info['build_id'], BUILD_ID)
                    for key in ('os', 'windows_build', 'architecture', 'python', 'app_version', 'build_id'):
                        self.assertIsInstance(info[key], str)

    def test_environment_reports_real_windows_11_under_compatibility_emulation(self):
        version = SimpleNamespace(major=6, minor=2, build=9200, platform_version=(10, 0, 22631))
        with patch('musicfull.diagnostics.platform.system', return_value='Windows'), \
             patch.object(sys, 'getwindowsversion', return_value=version, create=True):
            info = environment_info()
        self.assertEqual(info['os'], 'Windows 11')
        self.assertEqual(info['windows_build'], '22631')
        self.assertEqual(info['reported_version'], '6.2.9200')
        self.assertEqual(info['windows_version_source'], 'sys.getwindowsversion().platform_version')

    def test_invalid_platform_version_falls_back_to_reported_windows_fields(self):
        for actual in (None, (10, 0), (10, 0, '22631'), [10, 0, 22631],
                       (True, 0, 22631), (-1, 0, 22631)):
            version = SimpleNamespace(major=10, minor=0, build=19045, platform_version=actual)
            with self.subTest(actual=actual), \
                 patch('musicfull.diagnostics.platform.system', return_value='Windows'), \
                 patch.object(sys, 'getwindowsversion', return_value=version, create=True):
                info = environment_info()
                self.assertEqual(info['os'], 'Windows 10')
                self.assertEqual(info['windows_build'], '19045')
                self.assertNotIn('reported_version', info)


if __name__ == '__main__':
    unittest.main()

import asyncio
import json
import logging
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from musicfull.musicful import Musicful, PromptMismatchError
from musicfull.storage import read, write
from musicfull.tasks import Worker, command_summary


MISMATCH_MESSAGE = 'Uma faixa nova não corresponde ao prompt desta execução. Download interrompido.'


class DiagnosticEventTests(unittest.TestCase):
    def worker(self):
        worker = Worker.__new__(Worker)
        worker.events = queue.Queue()
        worker.commands = queue.Queue()
        worker.stop = threading.Event()
        worker.user_stop = threading.Event()
        worker.stop_queued = threading.Event()
        return worker

    def adapter(self, directory, expected, observed):
        page = SimpleNamespace(locator=Mock(side_effect=AssertionError('No generation or download is allowed')))
        adapter = Musicful(page, threading.Event())
        adapter.journal = Path(directory) / 'pending_generation.json'
        adapter.check = AsyncMock()
        adapter.is_ready = AsyncMock(return_value=True)
        matching = SimpleNamespace(locator=Mock(return_value=SimpleNamespace(inner_text=AsyncMock(return_value=expected))))
        mismatching = SimpleNamespace(locator=Mock(return_value=SimpleNamespace(inner_text=AsyncMock(return_value=observed))))
        adapter.tracks = AsyncMock(return_value={'101': matching, '102': mismatching})
        return adapter

    def test_legacy_custom_mismatch_retains_exact_evidence_pending_journal_and_submission_guard(self):
        expected = '  🎵 Piano, 80 BPM\nCalm  '
        observed = ' 🎵 Piano, 81 BPM\nCalm '
        with tempfile.TemporaryDirectory() as directory:
            adapter = self.adapter(directory, expected, observed)
            job = {'prompt': expected, 'before': [str(i) for i in range(1, 31)], 'expected': 2,
                   'tracks': ['101', '102'], 'saved': [{'track_id': '101', 'file': '1.mp3'}],
                   'state': 'submitting', 'mode': 'custom', 'instrumental': True,
                   'metadata': {'record': {'name': 'Temporary test'}, 'quantity': 2}}
            write(adapter.journal, job)
            with self.assertRaises(PromptMismatchError) as caught:
                asyncio.run(adapter.wait_generation())
            error = caught.exception
            self.assertIsInstance(error, RuntimeError)
            self.assertEqual(str(error), MISMATCH_MESSAGE)
            details = error.diagnostic_details
            self.assertEqual(details['expected_prompt'], expected)
            self.assertEqual(details['observed_prompt'], observed)
            self.assertEqual(details['track_id'], '102')
            self.assertEqual(details['expected_length'], len(expected))
            self.assertEqual(details['observed_length'], len(observed))
            self.assertEqual(details['expected_utf16_length'], len(expected) + 1)
            self.assertEqual(details['observed_utf16_length'], len(observed) + 1)
            self.assertEqual(details['first_difference_index'], 1)
            self.assertEqual(details['mode'], 'custom')
            self.assertEqual(details['track_ids'], ['101', '102'])
            self.assertEqual(details['before_count'], 30)
            self.assertEqual(details['before_ids'], job['before'][:20])
            self.assertEqual(json.loads(json.dumps(details, ensure_ascii=False)), details)
            self.assertEqual(read(adapter.journal, {}), dict(job, tracks=['101', '102'], state='waiting'))
            with self.assertRaisesRegex(RuntimeError, 'lote pendente'):
                asyncio.run(adapter.generate(expected))
            adapter.page.locator.assert_not_called()
            self.assertEqual(adapter.tracks.await_count, 1)

    def test_whitespace_only_difference_keeps_existing_strip_comparison(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = self.adapter(directory, '  Exact prompt  ', '\nExact prompt\t')
            write(adapter.journal, {'prompt': '  Exact prompt  ', 'before': [], 'expected': 2,
                                    'tracks': [], 'saved': [], 'state': 'submitting'})
            self.assertEqual(asyncio.run(adapter.wait_generation()), ['101', '102'])
            adapter.page.locator.assert_not_called()

    def test_mismatch_prefix_difference_and_id_samples_are_bounded(self):
        error = PromptMismatchError('abc', 'ab', '500', {
            'tracks': [str(i) for i in range(100)], 'before': [str(i) for i in range(1000)]})
        details = error.diagnostic_details
        self.assertEqual(details['first_difference_index'], 2)
        self.assertNotIn('mode', details)
        self.assertEqual(len(details['track_ids']), 20)
        self.assertEqual(len(details['before_ids']), 20)
        self.assertEqual((details['track_count'], details['before_count']), (100, 1000))

    def test_status_activity_and_direct_errors_are_logged_once_without_bulk_events(self):
        worker = self.worker()
        with self.assertLogs('musicfull.worker', level='INFO') as captured:
            worker.emit('status', 'Waiting for durations')
            worker.emit('activity', 'One excess track remains in the account')
            worker.emit('error', 'Direct operation error')
            for _ in range(50):
                worker.emit('metrics', {'generated': 2, 'downloaded': 1})
                worker.emit('progress', (1, 2))
            worker.emit('history', {'prompt': 'Do not copy history into diagnostics'})
        self.assertEqual(len(captured.records), 3)
        self.assertEqual([record.event for record in captured.records], ['status', 'activity', 'error'])
        self.assertEqual([record.levelno for record in captured.records], [logging.INFO, logging.INFO, logging.ERROR])
        self.assertEqual(worker.events.qsize(), 104)

    def test_command_summary_excludes_options_prompt_text_pool_history_and_credentials(self):
        options = {'quantity': 100, 'random': True,
                   'prompt': {'id': 'p1', 'name': 'My prompt', 'category': 'Lo-Fi', 'styles': '🎵 Secret musical text'},
                   'pool': [{'styles': 'Secret pool contents'}] * 3,
                   'downloaded_ids': ['private-history'], 'history': ['private-history'],
                   'settings': {'cookie': 'private-cookie'}, 'cookies': ['private-cookie'],
                   'brave': 'private-brave-path', 'folder': 'private-output-folder'}
        summary = command_summary('run', options)
        self.assertEqual(summary, {'command': 'run', 'target': 100, 'random': True, 'pool_count': 3,
                                  'prompt': {'id': 'p1', 'name': 'My prompt', 'category': 'Lo-Fi',
                                             'length': len(options['prompt']['styles']),
                                             'utf16_length': len(options['prompt']['styles']) + 1}})
        serialized = json.dumps(summary)
        for secret in ('Secret musical text', 'Secret pool contents', 'private-history', 'private-cookie',
                       'private-brave-path', 'private-output-folder'):
            self.assertNotIn(secret, serialized)
        self.assertEqual(command_summary('connect', options), {'command': 'connect'})

    def test_worker_operation_error_has_one_traceback_details_and_one_ui_event(self):
        worker = self.worker()
        context = SimpleNamespace(close=AsyncMock())
        page = SimpleNamespace(is_closed=Mock(return_value=False))
        editor = SimpleNamespace(check=AsyncMock(), apply_prompt=AsyncMock())
        manager = AsyncMock()
        manager.__aenter__.return_value = object()
        failure = PromptMismatchError('Expected original', 'Observed original', '102', {'tracks': ['101', '102']})

        async def fail_run(adapter, options):
            raise failure

        worker.run = AsyncMock(side_effect=fail_run)
        worker.commands.put(('connect', {'brave': 'private-brave-path'}))
        worker.commands.put(('run', {'quantity': 2, 'random': False,
                                     'prompt': {'id': 'p1', 'name': 'Temporary', 'category': 'Lo-Fi',
                                                'styles': 'Never log command prompt text'},
                                     'pool': [{'styles': 'Never log pool text'}]}))
        worker.commands.put(('stop', {}))
        worker.commands.put(('close', {}))
        with tempfile.TemporaryDirectory() as directory, patch('musicfull.tasks.DATA', Path(directory)), \
                patch('playwright.async_api.async_playwright', return_value=manager), \
                patch('musicfull.tasks.connect', AsyncMock(return_value=(context, page))), \
                patch('musicfull.tasks.Musicful', return_value=editor), \
                patch('musicfull.tasks.logging.basicConfig') as configure_root, \
                self.assertLogs('musicfull.worker', level='INFO') as captured:
            asyncio.run(worker.async_loop())
        configure_root.assert_not_called()
        errors = [record for record in captured.records if record.levelno >= logging.ERROR]
        self.assertEqual(len(errors), 1)
        self.assertIs(errors[0].exc_info[0], PromptMismatchError)
        self.assertIsNotNone(errors[0].exc_info[2])
        self.assertEqual(errors[0].details, failure.diagnostic_details)
        self.assertIn('Traceback (most recent call last)', logging.Formatter().format(errors[0]))
        self.assertEqual([value for kind, value in list(worker.events.queue) if kind == 'error'], [MISMATCH_MESSAGE])
        commands = [record.details for record in captured.records if record.event == 'command_started']
        self.assertEqual([item['command'] for item in commands], ['connect', 'run', 'stop', 'close'])
        self.assertNotIn('Never log', json.dumps(commands))
        self.assertNotIn('private-brave-path', json.dumps(commands))
        self.assertTrue(any(record.event == 'status' for record in captured.records))

    def test_worker_startup_exception_retains_traceback_and_ui_prefix(self):
        worker = self.worker()
        worker.async_loop = AsyncMock(side_effect=RuntimeError('Temporary driver startup failure'))
        with self.assertLogs('musicfull.worker', level='INFO') as captured:
            worker.loop()
        errors = [record for record in captured.records if record.levelno >= logging.ERROR]
        self.assertEqual(len(errors), 1)
        self.assertIs(errors[0].exc_info[0], RuntimeError)
        self.assertIsNotNone(errors[0].exc_info[2])
        self.assertEqual(errors[0].details, {})
        self.assertEqual(list(worker.events.queue), [
            ('error', 'Falha ao inicializar navegador: Temporary driver startup failure'), ('idle', None)])

    def test_stop_request_is_logged_without_changing_stop_semantics(self):
        worker = self.worker()
        with self.assertLogs('musicfull.worker', level='INFO') as captured:
            worker.request_stop()
        self.assertEqual(captured.records[0].details, {'command': 'stop'})
        self.assertTrue(worker.stop.is_set() and worker.user_stop.is_set() and worker.stop_queued.is_set())
        self.assertEqual(worker.commands.get_nowait(), ('stop', {}))


if __name__ == '__main__':
    unittest.main()

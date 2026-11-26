"""Regression for Simple style summaries, pinned batches and legacy recovery."""
import asyncio
import copy
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from musicfull.musicful import Musicful, BatchIdentityError, PromptMismatchError
from musicfull.storage import read, write
from musicfull.tasks import Worker

PROMPT = ('Merry Christmas instrumental, cheerful jingling bells, cozy piano, gentle sleigh percussion, '
          'warm festive melody, family holiday vibe.')
STYLE = 'Christmas, instrumental, cozy'
IDS = ['55419233751105542', '55419233751367686']
RECORD = {'id': 'dropbot-XMS-001', 'name': 'Merry Christmas Bells', 'styles': PROMPT, 'category': 'Natal'}


class SimpleStylesTests(unittest.TestCase):
    def adapter(self, directory):
        page = SimpleNamespace(locator=Mock(side_effect=AssertionError('No browser generation or download')))
        adapter = Musicful(page, threading.Event())
        adapter.journal = Path(directory) / 'pending_generation.json'
        adapter.is_ready = AsyncMock(return_value=True)
        field = SimpleNamespace(count=AsyncMock(return_value=1), inner_text=AsyncMock(return_value=STYLE))
        row = SimpleNamespace(locator=Mock(return_value=field))
        adapter.tracks = AsyncMock(return_value={IDS[1]: row, IDS[0]: row})
        return adapter, row, field

    def job(self, verified=False):
        job = {'prompt': PROMPT, 'before': [str(i) for i in range(1, 27)], 'expected': 2,
               'tracks': IDS.copy(), 'saved': [], 'state': 'waiting', 'mode': 'simple', 'instrumental': True,
               'metadata': {'record': RECORD.copy()}}
        if verified:
            job['editor_check'] = {'version': 1, 'mode': 'simple', 'instrumental': True,
                                   'prompt_sha256': Musicful.prompt_digest(PROMPT)}
        return job

    def test_friend_legacy_summary_resumes_same_ids_without_another_click(self):
        self.assertEqual((len(PROMPT), len(STYLE)), (134, 29))
        with tempfile.TemporaryDirectory() as directory:
            adapter, _, _ = self.adapter(directory)
            write(adapter.journal, self.job())
            with self.assertLogs('musicfull.musicful', level='INFO') as logged:
                self.assertEqual(asyncio.run(adapter.wait_generation()), IDS)
            self.assertEqual(logged.records[0].event, 'simple_style_summary')
            self.assertEqual(logged.records[0].details['editor_verification'], 'legacy-simple')
            self.assertEqual(read(adapter.journal, {})['tracks'], IDS)
            self.assertEqual(asyncio.run(adapter.wait_generation()), IDS)
            adapter.page.locator.assert_not_called()

    def test_verified_simple_keeps_complete_prompt_and_records_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter, _, field = self.adapter(directory)
            job = self.job(verified=True)
            write(adapter.journal, job)
            with self.assertLogs('musicfull.musicful', level='INFO') as logged:
                self.assertEqual(asyncio.run(adapter.wait_generation()), IDS)
            self.assertEqual(logged.records[0].details['expected_prompt'], PROMPT)
            self.assertEqual(logged.records[0].details['styles'][0]['observed_prompt'], STYLE)
            self.assertEqual(read(adapter.journal, {}), job)
            self.assertEqual(field.inner_text.await_count, 2)
            adapter.page.locator.assert_not_called()

    def test_locked_batch_cannot_be_replaced_by_two_other_visible_songs(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter, row, _ = self.adapter(directory)
            job = self.job()
            adapter.tracks.return_value = {'9991': row, '9992': row}
            write(adapter.journal, job)
            with self.assertRaises(BatchIdentityError) as caught:
                asyncio.run(adapter.wait_generation())
            self.assertEqual(caught.exception.diagnostic_details['reason'], 'locked-ids-replaced')
            self.assertEqual(read(adapter.journal, {}), job)
            adapter.is_ready.assert_not_awaited()

    def test_first_pair_is_pinned_before_ready_and_cannot_change_on_next_poll(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter, row, _ = self.adapter(directory)
            job = self.job(verified=True)
            job['tracks'] = []
            job['state'] = 'submitting'
            write(adapter.journal, job)
            adapter.is_ready.return_value = False

            async def change_cards(seconds):
                adapter.tracks.return_value = {'9991': row, '9992': row}

            adapter.pause = change_cards
            with self.assertRaises(BatchIdentityError):
                asyncio.run(adapter.wait_generation())
            self.assertEqual(read(adapter.journal, {})['tracks'], IDS[::-1])
            self.assertEqual(adapter.tracks.await_count, 2)

    def test_missing_pinned_song_waits_without_overwriting_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter, row, _ = self.adapter(directory)
            adapter.tracks.side_effect = [{IDS[0]: row}, {IDS[1]: row, IDS[0]: row}]
            adapter.pause = AsyncMock()
            write(adapter.journal, self.job())
            self.assertEqual(asyncio.run(adapter.wait_generation()), IDS)
            adapter.pause.assert_awaited_once_with(1)
            self.assertEqual(read(adapter.journal, {})['tracks'], IDS)

    def test_extra_external_songs_still_block_even_with_valid_simple_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter, row, _ = self.adapter(directory)
            adapter.tracks.return_value['9999'] = row
            job = self.job(verified=True)
            write(adapter.journal, job)
            with self.assertRaisesRegex(RuntimeError, 'além do lote esperado'):
                asyncio.run(adapter.wait_generation())
            self.assertEqual(read(adapter.journal, {}), job)

    def test_corrupt_ids_counts_receipts_or_prompt_attestation_block_before_browser_read(self):
        variants = []
        for field, value in [('tracks', ['7', '7']), ('tracks', ['7']), ('tracks', ['1', '2']),
                             ('tracks', ['not-an-id', IDS[1]]), ('before', ['1', '1']),
                             ('before', None), ('expected', True), ('expected', 4),
                             ('saved', [{'track_id': 'not-in-batch'}]), ('state', 'stopped'),
                             ('prompt', PROMPT + ' altered'), ('editor_check', None)]:
            job = self.job(verified=True)
            job[field] = value
            variants.append(job)
        job = self.job(verified=True)
        job['metadata']['record']['styles'] = 'changed metadata'
        variants.append(job)
        job = self.job(verified=True)
        job['editor_check']['version'] = True
        variants.append(job)
        for job in variants:
            with self.subTest(job=job), tempfile.TemporaryDirectory() as directory:
                adapter, _, _ = self.adapter(directory)
                write(adapter.journal, job)
                with self.assertRaises(BatchIdentityError):
                    asyncio.run(adapter.wait_generation())
                adapter.tracks.assert_not_awaited()
                self.assertEqual(read(adapter.journal, {}), job)

    def test_custom_unknown_mode_or_instrumental_off_keep_strict_styles_comparison(self):
        for mode, instrumental in [('custom', True), (None, True), ('simple', False)]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                adapter, _, _ = self.adapter(directory)
                job = self.job()
                job.update(mode=mode, instrumental=instrumental)
                write(adapter.journal, job)
                with self.assertRaises(PromptMismatchError):
                    asyncio.run(adapter.wait_generation())

    def test_simple_missing_or_timed_out_style_is_informative_not_batch_identity(self):
        from playwright.async_api import TimeoutError
        for missing in (True, False):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
                adapter, _, field = self.adapter(directory)
                if missing:
                    field.count.return_value = 0
                else:
                    field.inner_text.side_effect = TimeoutError('local test')
                write(adapter.journal, self.job(verified=True))
                self.assertEqual(asyncio.run(adapter.wait_generation()), IDS)
                adapter.page.locator.assert_not_called()

    def test_partial_receipt_and_stop_during_wait_preserve_pinned_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter, _, _ = self.adapter(directory)
            job = self.job()
            job['saved'] = [{'track_id': IDS[0], 'file': '7.mp3'}]
            write(adapter.journal, job)
            self.assertEqual(asyncio.run(adapter.wait_generation()), IDS)
            adapter.is_ready.return_value = False
            adapter.pause = AsyncMock(side_effect=InterruptedError('local stop'))
            with self.assertRaises(InterruptedError):
                asyncio.run(adapter.wait_generation())
            self.assertEqual(read(adapter.journal, {}), job)

    def test_worker_recovers_seventh_and_eighth_then_finishes_30_without_regenerating_pair(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / 'mp3'
            output.mkdir()
            worker = Worker.__new__(Worker)
            worker.events, worker.commands = queue.Queue(), queue.Queue()
            worker.stop, worker.user_stop, worker.stop_queued = (threading.Event() for _ in range(3))
            adapter, row, _ = self.adapter(directory)
            adapter.stop = worker.stop
            adapter.check = AsyncMock()
            bank = {str(i): row for i in range(1, 7)} | {identifier: row for identifier in IDS}
            adapter.tracks = AsyncMock(side_effect=lambda: dict(bank))
            records = []
            for i in range(1, 7):
                path = output / f'{i}.mp3'
                path.write_bytes(f'existing-{i}'.encode())
                records.append({'track_id': str(i), 'file': path.name, 'path': str(path),
                                'prompt': PROMPT, 'category': 'Natal', 'date': 'local regression'})
            options = {'quantity': 30, 'folder': str(output), 'random': False,
                       'prompt': RECORD.copy(), 'pool': [RECORD.copy()], 'downloaded_ids': [str(i) for i in range(1, 7)]}
            execution = {'quantity': 30, 'folder': str(output), 'state': 'running', 'completed_before': 0,
                         'saved': records, 'generated_ids': [str(i) for i in range(1, 7)], 'failures': 1,
                         'plan': {key: copy.deepcopy(options[key]) for key in ('random', 'prompt', 'pool')}}
            write(root / 'execution.json', execution)
            job = self.job()
            job['before'] = [str(i) for i in range(1, 7)]
            job['metadata'].update(folder=str(output), quantity=30, completed_before=6)
            write(adapter.journal, job)
            generated, downloaded = [], []

            async def generate(prompt, metadata):
                pair = [str(9 + len(generated) * 2), str(10 + len(generated) * 2)]
                before = list(bank)
                generated.append(pair)
                bank.update({identifier: row for identifier in pair})
                pending = self.job(verified=True)
                pending.update(before=before, tracks=[], state='submitting', metadata=metadata)
                write(adapter.journal, pending)
                return await adapter.wait_generation()

            async def download(identifier, temporary):
                downloaded.append(identifier)
                path = Path(temporary) / 'local.mp3'
                path.write_bytes(f'simulated-audio-{identifier}'.encode())
                return path, '.mp3'

            adapter.generate, adapter.download = generate, download
            # The regression exercises identity/recovery/counting/real file
            # commits; audio decoding itself has separate tests.
            with patch('musicfull.tasks.validate_audio'):
                asyncio.run(worker.run(adapter, options))
            self.assertEqual(downloaded[:2], IDS)
            self.assertEqual((len(generated), len(downloaded), len(set(downloaded))), (11, 24, 24))
            self.assertEqual(len(list(output.glob('*.mp3'))), 30)
            for i in range(1, 7):
                self.assertEqual((output / f'{i}.mp3').read_bytes(), f'existing-{i}'.encode())
            ledger = read(root / 'execution.json', {})
            self.assertEqual((ledger['state'], len(ledger['saved']), ledger['failures']), ('complete', 30, 1))
            self.assertFalse(adapter.journal.exists())
            metrics = [value for kind, value in list(worker.events.queue) if kind == 'metrics']
            self.assertEqual(metrics[-1], {'generated': 30, 'downloaded': 30, 'pending': 0, 'failures': 1, 'target': 30})
            adapter.page.locator.assert_not_called()


if __name__ == '__main__':
    unittest.main()

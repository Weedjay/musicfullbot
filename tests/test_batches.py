import asyncio
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from musicfull.tasks import Worker
from musicfull.storage import read, write

PROMPT = {'name': 'Local', 'styles': 'local prompt', 'category': 'Lo-Fi'}

class Adapter:
    def __init__(self, folder, stop):
        self.journal = Path(folder) / 'pending_generation.json'
        self.calls = 0
        self.prompts = []
        self.downloads = []
        self.stop = stop
        self.fail_at = None
        self.stop_after_batch = False
    async def check(self):
        pass
    async def generate(self, prompt, metadata):
        self.calls += 1
        self.prompts.append(prompt)
        tracks = [str(self.calls * 2 - 1), str(self.calls * 2)]
        write(self.journal, {'metadata': metadata, 'saved': [], 'tracks': tracks})
        return tracks
    async def wait_generation(self):
        return read(self.journal, {})['tracks']
    async def download(self, identifier, temporary):
        if self.fail_at == identifier:
            raise RuntimeError('local injected failure')
        self.downloads.append(identifier)
        source = Path(temporary) / 'source.mp3'
        source.write_bytes(b'local test')
        return source, '.mp3'

class BatchTests(unittest.TestCase):
    def worker(self):
        worker = Worker.__new__(Worker)
        worker.events = queue.Queue()
        worker.stop = threading.Event()
        worker.user_stop = threading.Event()
        worker.stop_queued = threading.Event()
        worker.commands = queue.Queue()
        return worker
    def options(self, folder, quantity):
        return {'folder': str(folder), 'quantity': quantity, 'downloaded_ids': [],
                'random': False, 'prompt': PROMPT, 'pool': [PROMPT]}
    def execute(self, worker, adapter, options):
        def commit(source, folder, suffix):
            if adapter.stop_after_batch and len(adapter.downloads) == 2:
                worker.stop.set()
            return Path(folder) / f'{len(adapter.downloads)}.mp3'
        with patch('musicfull.tasks.validate_audio'), patch('musicfull.tasks.commit_numbered', side_effect=commit):
            asyncio.run(worker.run(adapter, options))

    def metrics(self, worker):
        return [value for kind, value in list(worker.events.queue) if kind == 'metrics']

    def test_odd_target_metrics_count_generated_excess_without_extra_download(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            self.execute(worker, adapter, self.options(directory, 3))
            metrics = self.metrics(worker)
            self.assertEqual(metrics[0], {'generated': 0, 'downloaded': 0, 'pending': 3,
                                          'failures': 0, 'target': 3})
            self.assertIn({'generated': 2, 'downloaded': 2, 'pending': 1,
                           'failures': 0, 'target': 3}, metrics)
            self.assertEqual(metrics[-1], {'generated': 4, 'downloaded': 3, 'pending': 0,
                                           'failures': 0, 'target': 3})
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(ledger['generated_ids'], ['1', '2', '3', '4'])
            self.assertEqual(adapter.downloads, ['1', '2', '3'])

    def test_metrics_resume_keeps_failures_and_deduplicates_generated_tracks(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.fail_at = '2'
            with self.assertRaises(RuntimeError):
                self.execute(worker, adapter, self.options(directory, 3))
            self.assertEqual(self.metrics(worker)[-1], {
                'generated': 2, 'downloaded': 1, 'pending': 2, 'failures': 1, 'target': 3})
            # A new Worker models reopening the application, with durable data only.
            restarted = self.worker()
            adapter.stop = restarted.stop
            adapter.fail_at = None
            self.execute(restarted, adapter, self.options(directory, 3))
            metrics = self.metrics(restarted)
            self.assertEqual(metrics[0], {
                'generated': 2, 'downloaded': 1, 'pending': 2, 'failures': 1, 'target': 3})
            self.assertEqual(metrics[-1], {
                'generated': 4, 'downloaded': 3, 'pending': 0, 'failures': 1, 'target': 3})
            self.assertLessEqual(max(m['generated'] for m in metrics), 4)
            self.assertEqual(adapter.calls, 2)
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(ledger['failures'], 1)
            self.assertEqual(ledger['generated_ids'], ['1', '2', '3', '4'])

    def test_explicit_stop_does_not_increment_failure_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            original_download = adapter.download

            async def stop_on_second(identifier, temporary):
                if identifier == '2':
                    worker.request_stop()
                    raise InterruptedError('User stopped')
                return await original_download(identifier, temporary)

            adapter.download = stop_on_second
            with self.assertRaises(InterruptedError):
                self.execute(worker, adapter, self.options(directory, 3))
            self.assertEqual(self.metrics(worker)[-1], {
                'generated': 2, 'downloaded': 1, 'pending': 2, 'failures': 0, 'target': 3})
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(ledger['state'], 'stopped')
            self.assertEqual(ledger.get('failures', 0), 0)

    def test_changed_destination_or_quantity_starts_zeroed_metrics(self):
        for change in ('folder', 'quantity'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                worker = self.worker(); adapter = Adapter(directory, worker.stop)
                adapter.fail_at = '2'
                with self.assertRaises(RuntimeError):
                    self.execute(worker, adapter, self.options(directory, 10))
                worker.events = queue.Queue()
                adapter.fail_at = None
                target = 3 if change == 'quantity' else 10
                folder = Path(directory) / 'new' if change == 'folder' else Path(directory)
                self.execute(worker, adapter, self.options(folder, target))
                metrics = self.metrics(worker)
                self.assertEqual(metrics[0], {
                    'generated': 0, 'downloaded': 0, 'pending': target, 'failures': 0, 'target': target})
                self.assertEqual(metrics[-1], {
                    'generated': ((target + 1) // 2) * 2, 'downloaded': target,
                    'pending': 0, 'failures': 0, 'target': target})
                ledger = read(Path(directory) / 'execution.json', {})
                self.assertNotIn('1', ledger['generated_ids'])
                self.assertNotIn('2', ledger['generated_ids'])

    def test_failed_resume_preflight_preserves_existing_progress_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.fail_at = '2'
            with self.assertRaises(RuntimeError):
                self.execute(worker, adapter, self.options(directory, 3))

            async def fail_check():
                raise RuntimeError('Musicful editor is unavailable')

            adapter.check = fail_check
            worker.events = queue.Queue()
            with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                self.execute(worker, adapter, self.options(directory, 3))
            self.assertEqual(self.metrics(worker)[-1], {
                'generated': 2, 'downloaded': 1, 'pending': 2, 'failures': 2, 'target': 3})
            self.assertEqual(read(Path(directory) / 'execution.json', {})['failures'], 2)

    def test_arbitrary_targets_exact_count(self):
        for quantity in (1, 3, 10, 20, 30, 100, 1000):
            with self.subTest(quantity=quantity), tempfile.TemporaryDirectory() as directory:
                worker = self.worker(); adapter = Adapter(directory, worker.stop)
                self.execute(worker, adapter, self.options(directory, quantity))
                self.assertEqual(adapter.calls, (quantity + 1) // 2)
                self.assertEqual(len(adapter.downloads), quantity)
                self.assertEqual(read(Path(directory) / 'execution.json', {})['state'], 'complete')
    def test_resume_partial_batch_no_new_submission(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.fail_at = '2'
            with self.assertRaises(RuntimeError):
                self.execute(worker, adapter, self.options(directory, 3))
            adapter.fail_at = None
            self.execute(worker, adapter, self.options(directory, 3))
            self.assertEqual(adapter.calls, 2)
            self.assertEqual(adapter.downloads, ['1', '2', '3'])
    def test_resume_between_batches_preserves_count(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.stop_after_batch = True
            with self.assertRaises(InterruptedError):
                self.execute(worker, adapter, self.options(directory, 4))
            self.assertFalse(adapter.journal.exists())
            worker.stop.clear(); adapter.stop_after_batch = False
            self.execute(worker, adapter, self.options(directory, 4))
            self.assertEqual(adapter.downloads, ['1', '2', '3', '4'])
            self.assertEqual(adapter.calls, 2)
    def test_resume_retains_original_prompt_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.stop_after_batch = True
            options = self.options(directory, 4)
            options['random'] = True
            with self.assertRaises(InterruptedError):
                self.execute(worker, adapter, options)
            worker.stop.clear(); adapter.stop_after_batch = False
            options['pool'] = [dict(PROMPT, styles='different category')]
            self.execute(worker, adapter, options)
            self.assertEqual(adapter.prompts, ['local prompt', 'local prompt'])
    def test_acknowledged_receipt_not_reemitted_on_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.fail_at = '2'
            with self.assertRaises(RuntimeError):
                self.execute(worker, adapter, self.options(directory, 2))
            worker.events = queue.Queue()
            options = self.options(directory, 2)
            options['acknowledged_ids'] = ['1']
            adapter.fail_at = None
            self.execute(worker, adapter, options)
            history = [value for kind, value in list(worker.events.queue) if kind == 'history']
            self.assertEqual([record['track_id'] for record in history], ['2'])
    def test_failed_preflight_allows_new_folder_quantity_and_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            original = adapter.generate
            async def fail_preflight(prompt, metadata):
                raise RuntimeError('Musicful não confirmou texto aplicado')
            adapter.generate = fail_preflight
            with self.assertRaisesRegex(RuntimeError, 'texto aplicado'):
                self.execute(worker, adapter, self.options(directory, 30))
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(ledger['saved'], [])
            self.assertFalse(adapter.journal.exists())
            adapter.generate = original
            options = self.options(Path(directory) / 'NATAL', 3)
            options['prompt'] = dict(PROMPT, styles='Christmas instrumental')
            self.execute(worker, adapter, options)
            self.assertEqual(adapter.downloads, ['1', '2', '3'])
            self.assertEqual(adapter.prompts, ['Christmas instrumental'] * 2)
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(ledger['quantity'], 3)
            self.assertEqual(ledger['folder'], options['folder'])
            self.assertEqual(ledger['state'], 'complete')

    def test_changed_folder_detaches_submitted_batch_without_downloads(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.fail_at = '1'
            with self.assertRaises(RuntimeError):
                self.execute(worker, adapter, self.options(directory, 30))
            self.assertTrue(adapter.journal.exists())
            self.assertEqual(read(Path(directory) / 'execution.json', {})['saved'], [])
            adapter.fail_at = None
            self.execute(worker, adapter, self.options(Path(directory) / 'NATAL', 10))
            self.assertEqual(adapter.downloads, [str(number) for number in range(3, 13)])
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(len(ledger['saved']), 10)
            self.assertEqual(ledger['state'], 'complete')
            archives = list((Path(directory) / 'stopped_batches').glob('*.json'))
            self.assertEqual(len(archives), 1)
            self.assertEqual(read(archives[0], {})['generation']['tracks'], ['1', '2'])

    def test_completed_run_allows_new_folder_and_fresh_count(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            self.execute(worker, adapter, self.options(directory, 3))
            self.execute(worker, adapter, self.options(Path(directory) / 'second', 2))
            self.assertEqual(adapter.downloads, ['1', '2', '3', '5', '6'])
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(len(ledger['saved']), 2)
            self.assertEqual(ledger['folder'], str(Path(directory) / 'second'))

    def test_explicit_stop_partial_detaches_batch_and_allows_new_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.fail_at = '2'
            original_download = adapter.download
            async def stop_on_second(identifier, temporary):
                if identifier == '2':
                    worker.request_stop()
                    raise InterruptedError()
                return await original_download(identifier, temporary)
            adapter.download = stop_on_second
            with self.assertRaises(InterruptedError):
                self.execute(worker, adapter, self.options(directory, 100))
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(ledger['state'], 'stopped')
            self.assertEqual(len(ledger['saved']), 1)
            self.assertFalse(adapter.journal.exists())
            archives = list((Path(directory) / 'stopped_batches').glob('*.json'))
            self.assertEqual(len(archives), 1)
            self.assertEqual(read(archives[0], {})['generation']['tracks'], ['1', '2'])
            worker.stop.clear(); adapter.fail_at = None; adapter.download = original_download
            self.execute(worker, adapter, self.options(Path(directory) / 'new', 100))
            self.assertEqual(adapter.downloads, ['1'] + [str(number) for number in range(3, 103)])
            self.assertEqual(len(read(Path(directory) / 'execution.json', {})['saved']), 100)

    def test_explicit_stop_between_batches_allows_new_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.stop_after_batch = True
            original_emit = worker.emit
            def emit(kind, value):
                original_emit(kind, value)
                if kind == 'progress' and value[0] == 2:
                    worker.request_stop()
            worker.emit = emit
            with self.assertRaises(InterruptedError):
                self.execute(worker, adapter, self.options(directory, 100))
            self.assertEqual(read(Path(directory) / 'execution.json', {})['state'], 'stopped')
            worker.stop.clear(); adapter.stop_after_batch = False; worker.emit = original_emit
            self.execute(worker, adapter, self.options(Path(directory) / 'second', 1))
            self.assertEqual(adapter.downloads, ['1', '2', '3'])
            self.assertEqual(len(read(Path(directory) / 'execution.json', {})['saved']), 1)

    def test_idle_stop_after_error_preserves_existing_files_and_releases_plan(self):
        from musicfull.downloads import commit_numbered
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            folder = Path(directory) / 'music'; folder.mkdir()
            existing = folder / '1.mp3'; existing.write_bytes(b'existing audio')
            adapter.fail_at = '2'
            with self.assertRaises(RuntimeError):
                self.execute(worker, adapter, self.options(folder, 100))
            worker.request_stop()
            worker.end_execution(adapter.journal)
            worker.user_stop.clear(); worker.stop.clear(); adapter.fail_at = None
            with patch('musicfull.tasks.validate_audio'), patch('musicfull.tasks.commit_numbered', side_effect=commit_numbered):
                asyncio.run(worker.run(adapter, self.options(folder, 1)))
            self.assertEqual(existing.read_bytes(), b'existing audio')
            self.assertEqual((folder / '2.mp3').read_bytes(), b'local test')
            self.assertEqual(len(read(Path(directory) / 'execution.json', {})['saved']), 1)

    def test_idle_stop_merges_pending_receipt_before_archiving(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            record = {'track_id': '1', 'file': '1.mp3'}
            write(Path(directory) / 'execution.json', {'state': 'running', 'saved': []})
            write(adapter.journal, {'saved': [record], 'tracks': ['1', '2']})
            worker.end_execution(adapter.journal)
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(ledger['saved'], [record])
            self.assertEqual(ledger['state'], 'stopped')
            self.assertFalse(adapter.journal.exists())
    def test_satisfied_running_ledger_finalizes_before_new_folder_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.calls = 1  # The old generation produced IDs 1 and 2.
            old_folder = Path(directory) / 'old'
            old_records = [{'track_id': str(number), 'file': f'{number}.mp3'} for number in (1, 2)]
            write(Path(directory) / 'execution.json', {
                'state': 'running', 'folder': str(old_folder), 'quantity': 2,
                'completed_before': 0, 'saved': old_records,
                'plan': {'random': False, 'prompt': PROMPT, 'pool': [PROMPT]}})
            write(adapter.journal, {'saved': old_records, 'tracks': ['1', '2'],
                  'metadata': {'folder': str(old_folder), 'quantity': 2, 'record': PROMPT}})
            options = self.options(Path(directory) / 'new', 3)
            options['downloaded_ids'] = ['1', '2']
            self.execute(worker, adapter, options)
            self.assertEqual(adapter.downloads, ['3', '4', '5'])
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(ledger['folder'], options['folder'])
            self.assertEqual(ledger['quantity'], 3)
            self.assertEqual(len(ledger['saved']), 3)
            self.assertEqual(ledger['state'], 'complete')
            archives = list((Path(directory) / 'stopped_batches').glob('*.json'))
            self.assertEqual(len(archives), 1)
            self.assertEqual(read(archives[0], {})['execution']['state'], 'complete')
            self.assertEqual(read(archives[0], {})['generation']['saved'], old_records)

    def test_changed_quantity_detaches_previous_plan_and_starts_fresh(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.fail_at = '2'
            with self.assertRaises(RuntimeError):
                self.execute(worker, adapter, self.options(directory, 10))
            adapter.fail_at = None
            self.execute(worker, adapter, self.options(directory, 20))
            self.assertEqual(adapter.downloads, ['1'] + [str(number) for number in range(3, 23)])
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(ledger['quantity'], 20)
            self.assertEqual(len(ledger['saved']), 20)
            archives = list((Path(directory) / 'stopped_batches').glob('*.json'))
            self.assertEqual(len(archives), 1)
            self.assertEqual(len(read(archives[0], {})['execution']['saved']), 1)

    def test_old_120_target_with_72_saved_starts_new_folder_target_100(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(); adapter = Adapter(directory, worker.stop)
            adapter.calls = 73
            old_folder = Path(directory) / 'Lo-Fi 1'
            old_folder.mkdir()
            old_file = old_folder / '1.mp3'
            old_file.write_bytes(b'keep old audio')
            records = [{'track_id': str(number), 'file': f'{number}.mp3',
                        'path': str(old_folder / f'{number}.mp3')} for number in range(1, 73)]
            write(Path(directory) / 'execution.json', {
                'state': 'running', 'folder': str(old_folder), 'quantity': 120,
                'completed_before': 0, 'saved': records,
                'plan': {'random': False, 'prompt': PROMPT, 'pool': [PROMPT]}})
            write(adapter.journal, {'saved': [], 'tracks': ['145', '146'],
                  'metadata': {'folder': str(old_folder), 'quantity': 120,
                               'completed_before': 72, 'record': PROMPT}})
            async def must_not_resume_old_batch():
                raise AssertionError('Old submitted generation was adopted into new plan')
            adapter.wait_generation = must_not_resume_old_batch
            options = self.options(Path(directory) / 'Lo-Fi 2', 100)
            options['prompt'] = dict(PROMPT, styles='new selected style')
            options['downloaded_ids'] = [str(number) for number in range(1, 73)]
            self.execute(worker, adapter, options)
            self.assertEqual(adapter.downloads, [str(number) for number in range(147, 247)])
            self.assertEqual(adapter.prompts, ['new selected style'] * 50)
            ledger = read(Path(directory) / 'execution.json', {})
            self.assertEqual(ledger['folder'], options['folder'])
            self.assertEqual(ledger['quantity'], 100)
            self.assertEqual(len(ledger['saved']), 100)
            self.assertEqual(ledger['state'], 'complete')
            self.assertEqual(old_file.read_bytes(), b'keep old audio')
            archives = list((Path(directory) / 'stopped_batches').glob('*.json'))
            self.assertEqual(len(archives), 1)
            archive = read(archives[0], {})
            self.assertEqual(archive['generation']['tracks'], ['145', '146'])
            self.assertEqual(len(archive['execution']['saved']), 72)
            progress = [value for kind, value in list(worker.events.queue) if kind == 'progress']
            self.assertEqual(progress[0], (0, 100))
            self.assertEqual(progress[-1], (100, 100))

class ReceiptTests(unittest.TestCase):
    def test_removed_history_is_not_resurrected(self):
        import musicfull.storage as storage
        with tempfile.TemporaryDirectory() as directory, patch.object(storage, 'DATA', Path(directory)):
            record = {'track_id': '123', 'file': '1.mp3'}
            write(Path(directory) / 'execution.json', {'saved': [record]})
            store = storage.Store()
            self.assertEqual(store.history, [record])
            store.history.clear()
            store.save()
            self.assertEqual(storage.Store().history, [])

if __name__ == '__main__':
    unittest.main()

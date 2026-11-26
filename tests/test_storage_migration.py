"""Storage failure/concurrency tests using temporary data, never the real profile."""
import concurrent.futures
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from musicfull import storage
from musicfull import catalog


class StorageMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle_root = storage.ROOT
        cls.historical = storage.load_default_library(legacy_catalog=True)
        cls.defaults = storage.load_default_library()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='musicfull-storage-review-')
        self.addCleanup(self.temporary.cleanup)
        self.data = Path(self.temporary.name)
        self.patch_data = patch.object(storage, 'DATA', self.data)
        self.patch_data.start()
        self.addCleanup(self.patch_data.stop)

    def old_profile(self, items=None):
        storage.write(self.data / 'library.json', copy.deepcopy(self.historical if items is None else items))
        storage.write(self.data / 'library_packs.json', [storage.PROMPT_PACK_ID])

    def files(self):
        return {path.name: path.read_bytes() for path in self.data.iterdir()
                if path.is_file() and not path.name.startswith('.')}

    def journal(self):
        return self.data / f'library-migration-{catalog.CATALOG_ID}.json'

    def record(self, identifier):
        return {'track_id': identifier, 'file': f'{identifier}.mp3', 'prompt': 'Original local historical text'}

    def fail_marker(self):
        actual = storage.write

        def fail(path, value):
            if path.name == 'library_packs.json':
                raise OSError('Injected marker failure')
            actual(path, value)
        return patch.object(storage, 'write', side_effect=fail)

    def test_marker_failure_has_own_receipt_and_retry_does_not_refresh_again(self):
        self.old_profile()
        before = (self.data / 'library.json').read_bytes()
        with self.fail_marker(), self.assertRaisesRegex(OSError, 'marker failure'):
            storage.Store()
        committed = (self.data / 'library.json').read_bytes()
        self.assertNotEqual(committed, before)
        receipt = storage.read(self.journal(), {})
        self.assertEqual(receipt['after_hash'], storage._file_hash(self.data / 'library.json'))
        with patch.object(catalog, 'refresh_library', side_effect=AssertionError('Must not refresh twice')):
            recovered = storage.Store()
        self.assertEqual((self.data / 'library.json').read_bytes(), committed)
        self.assertEqual(len(recovered.library), 2100)
        self.assertIn(catalog.CATALOG_ID, storage.read(self.data / 'library_packs.json', []))
        self.assertFalse(self.journal().exists())
        self.assertEqual((self.data / f'library.before-{catalog.CATALOG_ID}.json').read_bytes(), before)

    def test_external_edit_after_marker_failure_is_preserved_instead_of_replaced(self):
        self.old_profile()
        with self.fail_marker(), self.assertRaises(OSError):
            storage.Store()
        items = storage.read(self.data / 'library.json', [])
        items.pop()
        items[0]['name'] = 'A personal correction made after the interrupted update'
        storage.write(self.data / 'library.json', items)
        edited = (self.data / 'library.json').read_bytes()
        with self.assertRaises(storage.StorageConflictError):
            storage.Store()
        self.assertEqual((self.data / 'library.json').read_bytes(), edited)
        self.assertNotIn(catalog.CATALOG_ID, storage.read(self.data / 'library_packs.json', []))
        self.assertTrue(self.journal().exists())

    def test_one_v2_item_in_partial_import_is_not_treated_as_completed_migration(self):
        old_ids = {item['id'] for item in self.historical}
        old_texts = {storage.normalized_prompt(item['styles']) for item in self.historical}
        partial = next(item for item in self.defaults if item['id'] not in old_ids
                       and storage.normalized_prompt(item['styles']) not in old_texts)
        self.old_profile(self.historical + [copy.deepcopy(partial)])
        original = (self.data / 'library.json').read_bytes()
        with patch.object(catalog, 'refresh_library', wraps=catalog.refresh_library) as refresh:
            store = storage.Store()
        refresh.assert_called_once()
        self.assertEqual(len(store.library), 2100)
        self.assertEqual(len({item['category'] for item in store.library}), 21)
        self.assertEqual((self.data / f'library.before-{catalog.CATALOG_ID}.json').read_bytes(), original)

    def test_failed_library_publication_keeps_original_and_retries_from_receipt(self):
        self.old_profile()
        original = (self.data / 'library.json').read_bytes()
        actual = storage.write

        def fail(path, value):
            if path.name == 'library.json':
                raise OSError('Injected library publication failure')
            actual(path, value)

        with patch.object(storage, 'write', side_effect=fail), self.assertRaises(OSError):
            storage.Store()
        self.assertEqual((self.data / 'library.json').read_bytes(), original)
        self.assertTrue(self.journal().exists())
        self.assertNotIn(catalog.CATALOG_ID, storage.read(self.data / 'library_packs.json', []))
        self.assertEqual(len(storage.Store().library), 2100)

    def test_backup_failure_does_not_publish_migration_or_modify_user_files(self):
        self.old_profile()
        original = self.files()
        for stage in ('fsync', 'link'):
            with self.subTest(stage=stage), patch.object(storage.os, stage, side_effect=OSError('Backup failed')):
                with self.assertRaisesRegex(OSError, 'Backup failed'):
                    storage.Store()
            self.assertEqual(self.files(), original)
            self.assertFalse(list(self.data.glob('library-backup-*.tmp')))
            self.assertFalse(self.journal().exists())

    def test_invalid_existing_backup_never_allows_library_replacement(self):
        self.old_profile()
        original = (self.data / 'library.json').read_bytes()
        backup = self.data / f'library.before-{catalog.CATALOG_ID}.json'
        for content in (b'', b'{broken', b'{}'):
            with self.subTest(content=content):
                backup.write_bytes(content)
                with self.assertRaises(ValueError):
                    storage.Store()
                self.assertEqual((self.data / 'library.json').read_bytes(), original)
                self.assertEqual(backup.read_bytes(), content)
                self.assertNotIn(catalog.CATALOG_ID, storage.read(self.data / 'library_packs.json', []))

    def test_corrupted_inputs_abort_before_migration_and_preserve_all_bytes(self):
        values = {'settings.json': {'folder': 'keep', 'quantity': 10},
                  'history.json': [self.record('old')], 'history_receipts.json': ['old'],
                  'execution.json': {'state': 'running', 'saved': []},
                  'pending_generation.json': {'state': 'waiting', 'saved': []}}
        for filename in ('library.json', 'library_packs.json', *values):
            with self.subTest(filename=filename):
                self.old_profile()
                for name, value in values.items():
                    storage.write(self.data / name, value)
                path = self.data / filename
                valid = path.read_bytes()
                path.write_bytes(b'{ invalid JSON \xff')
                before = self.files()
                with self.assertRaises(ValueError):
                    storage.Store()
                self.assertEqual(self.files(), before)
                path.write_bytes(valid)

    def test_invalid_saved_schemas_are_not_replaced_with_defaults(self):
        for filename, value in (('library.json', []), ('library_packs.json', {}),
                                ('settings.json', []), ('history.json', {}),
                                ('history_receipts.json', 'not-receipts'),
                                ('execution.json', {'saved': 'not-records'}),
                                ('pending_generation.json', [])):
            with self.subTest(filename=filename):
                self.old_profile()
                path = self.data / filename
                storage.write(path, value)
                before = self.files()
                with self.assertRaises(ValueError):
                    storage.Store()
                self.assertEqual(self.files(), before)
                path.unlink()

    def test_missing_installed_library_does_not_recreate_removed_or_personal_entries(self):
        storage.write(self.data / 'library_packs.json', [catalog.CATALOG_ID])
        with self.assertRaisesRegex(storage.StorageCorruptionError, 'library.json'):
            storage.Store()
        self.assertFalse((self.data / 'library.json').exists())

    def test_missing_studio_marker_without_receipt_does_not_restore_removed_presets(self):
        storage.write(self.data / 'library.json', copy.deepcopy(self.defaults[1:]))
        original = (self.data / 'library.json').read_bytes()
        with self.assertRaisesRegex(storage.StorageCorruptionError, 'library_packs.json'):
            storage.Store()
        self.assertEqual((self.data / 'library.json').read_bytes(), original)
        self.assertFalse((self.data / 'library_packs.json').exists())

    def test_fresh_marker_failure_without_prior_registry_recovers_from_own_receipt(self):
        with self.fail_marker(), self.assertRaises(OSError):
            storage.Store()
        committed = (self.data / 'library.json').read_bytes()
        self.assertFalse((self.data / 'library_packs.json').exists())
        self.assertTrue(self.journal().exists())
        self.assertEqual(len(storage.Store().library), 2100)
        self.assertEqual((self.data / 'library.json').read_bytes(), committed)

    def test_corrupt_migration_receipt_leaves_library_and_markers_untouched(self):
        self.old_profile()
        for receipt in ({'version': 99, 'catalog': catalog.CATALOG_ID},
                        {'version': 1, 'catalog': catalog.CATALOG_ID, 'before_hash': None, 'after_hash': 'x' * 64},
                        {'version': 1, 'catalog': catalog.CATALOG_ID, 'after_hash': 'a' * 64}):
            with self.subTest(receipt=receipt):
                storage.write(self.journal(), receipt)
                before = self.files()
                with self.assertRaises(storage.StorageCorruptionError):
                    storage.Store()
                self.assertEqual(self.files(), before)

    def test_migration_does_not_rewrite_history_settings_pending_or_execution(self):
        self.old_profile()
        records = [self.record('old')]
        objects = {'settings.json': {'folder': 'keep', 'quantity': 30}, 'history.json': records,
                   'history_receipts.json': ['old'], 'execution.json': {'saved': [], 'state': 'running'},
                   'pending_generation.json': {'saved': [], 'state': 'waiting'}}
        for name, value in objects.items():
            (self.data / name).write_bytes(json.dumps(value, separators=(',', ':')).encode('utf-8') + b'\n')
        original = {name: (self.data / name).read_bytes() for name in objects}
        storage.Store().save()
        self.assertEqual({name: (self.data / name).read_bytes() for name in objects}, original)

    def test_stale_settings_save_does_not_restore_a_deleted_catalog_item(self):
        first, second = storage.Store(), storage.Store()
        removed = first.library[0]['id']
        first.library = first.library[1:]
        first.save()
        committed = (self.data / 'library.json').read_bytes()
        second.settings['quantity'] = 35
        second.save()
        self.assertEqual((self.data / 'library.json').read_bytes(), committed)
        self.assertNotIn(removed, {item['id'] for item in storage.Store().library})

    def test_conflicting_library_edit_preserves_newer_disk_and_unsaved_local_copy(self):
        first, second = storage.Store(), storage.Store()
        first.library[0]['name'] = 'First instance saved edit'
        first.save()
        committed = (self.data / 'library.json').read_bytes()
        second.library[1]['name'] = 'Second instance unsaved edit'
        with self.assertRaises(storage.StorageConflictError):
            second.save()
        self.assertEqual((self.data / 'library.json').read_bytes(), committed)
        self.assertEqual(second.library[1]['name'], 'Second instance unsaved edit')

    def test_replacement_import_survives_a_stale_instance_saving_settings(self):
        first, stale = storage.Store(), storage.Store()
        personal = {'id': 'mine', 'name': 'Exact custom prompt', 'category': 'Personal',
                    'styles': '  Preserve my custom text.\nAnd this line.  ', 'favorite': True}
        first.library = [personal]
        first.save()
        stale.settings['quantity'] = 9
        stale.save()
        self.assertEqual(storage.Store().library, [personal])

    def test_settings_merge_independent_fields_and_reject_same_field_conflict(self):
        first, second = storage.Store(), storage.Store()
        first.settings['folder'] = 'selected-by-first'
        first.save()
        second.settings['quantity'] = 25
        second.save()
        self.assertEqual(storage.read(self.data / 'settings.json', {})['folder'], 'selected-by-first')
        self.assertEqual(storage.read(self.data / 'settings.json', {})['quantity'], 25)
        third, fourth = storage.Store(), storage.Store()
        third.settings['folder'] = 'third-choice'
        third.save()
        fourth.settings['folder'] = 'fourth-unsaved-choice'
        with self.assertRaises(storage.StorageConflictError):
            fourth.save()
        self.assertEqual(storage.read(self.data / 'settings.json', {})['folder'], 'third-choice')

    def test_store_keeps_its_isolated_data_directory_after_global_patch_changes(self):
        instance = storage.Store()
        other = self.data / 'other-profile'
        with patch.object(storage, 'DATA', other):
            instance.settings['quantity'] = 47
            instance.save()
        self.assertEqual(storage.read(self.data / 'settings.json', {})['quantity'], 47)
        self.assertFalse(other.exists())

    def test_concurrent_history_additions_and_removals_preserve_receipt_tombstones(self):
        first, second = storage.Store(), storage.Store()
        first.history.append(self.record('a'))
        first.save_history()
        second.history.append(self.record('b'))
        second.save_history()
        self.assertEqual([r['track_id'] for r in second.history], ['a', 'b'])
        first.history.clear()
        first.save_history()
        self.assertEqual([r['track_id'] for r in first.history], ['b'])
        second.history.append(self.record('c'))
        second.save_history()
        self.assertEqual([r['track_id'] for r in second.history], ['b', 'c'])
        storage.write(self.data / 'pending_generation.json', {'saved': [self.record('a')]})
        pending = (self.data / 'pending_generation.json').read_bytes()
        reopened = storage.Store()
        self.assertEqual([r['track_id'] for r in reopened.history], ['b', 'c'])
        self.assertEqual(reopened.receipts, {'a', 'b', 'c'})
        self.assertEqual((self.data / 'pending_generation.json').read_bytes(), pending)

    def test_two_threads_migrate_once_with_one_byte_exact_backup(self):
        self.old_profile()
        before = (self.data / 'library.json').read_bytes()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: storage.Store(), range(2)))
        self.assertTrue(all(len(result.library) == 2100 for result in results))
        self.assertEqual((self.data / f'library.before-{catalog.CATALOG_ID}.json').read_bytes(), before)
        self.assertEqual(storage.read(self.data / 'library_packs.json', []).count(catalog.CATALOG_ID), 1)

    def test_atomic_writers_publish_complete_json_and_leave_no_shared_temp(self):
        target = self.data / 'atomic.json'
        barrier = threading.Barrier(8)

        def publish(number):
            barrier.wait(timeout=5)
            storage.write(target, {'writer': number, 'payload': str(number) * 30000})

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(publish, range(8)))
        final = storage.read(target, {})
        self.assertIn(final['writer'], range(8))
        self.assertEqual(final['payload'], str(final['writer']) * 30000)
        self.assertFalse(list(self.data.glob('.atomic.json-*.tmp')))

    def test_atomic_write_failure_keeps_original_and_cleans_its_temporary_file(self):
        target = self.data / 'atomic.json'
        target.write_bytes(b'{"original":true}\n')
        original = target.read_bytes()
        for owner, name in ((storage.os, 'fsync'), (Path, 'replace')):
            with self.subTest(stage=name), patch.object(owner, name, side_effect=OSError('Publish interrupted')):
                with self.assertRaisesRegex(OSError, 'Publish interrupted'):
                    storage.write(target, {'replacement': True})
            self.assertEqual(target.read_bytes(), original)
            self.assertFalse(list(self.data.glob('.atomic.json-*.tmp')))

    @unittest.skipUnless(os.name == 'nt', 'Windows sharing errors only')
    def test_atomic_publication_retries_a_transient_windows_sharing_error(self):
        target = self.data / 'atomic.json'
        storage.write(target, {'original': True})
        actual = Path.replace
        attempts = []

        def replace(source, destination):
            attempts.append(source)
            if len(attempts) == 1:
                self.assertEqual(storage.read(target, {}), {'original': True})
                failure = PermissionError('Temporary sharing violation')
                failure.winerror = 32
                raise failure
            return actual(source, destination)

        with patch.object(Path, 'replace', autospec=True, side_effect=replace):
            storage.write(target, {'replacement': True})
        self.assertEqual(len(attempts), 2)
        self.assertEqual(storage.read(target, {}), {'replacement': True})

    def start_child(self, body, *arguments):
        preamble = ('import sys,time,os,json\nfrom pathlib import Path\nfrom musicfull import storage\n'
                    'storage.DATA=Path(sys.argv[1]); storage.ROOT=Path(sys.argv[2])\n')
        process = subprocess.Popen([sys.executable, '-c', preamble + body, str(self.data),
                                    str(self.bundle_root), *map(str, arguments)], cwd=self.bundle_root,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        def cleanup_child():
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)
        self.addCleanup(cleanup_child)
        return process

    def wait_file(self, path, process):
        deadline = time.monotonic() + 8
        while not path.exists() and time.monotonic() < deadline:
            if process.poll() is not None:
                self.fail(f'Child exited before readiness: {process.communicate(timeout=2)}')
            time.sleep(0.02)
        self.assertTrue(path.exists(), 'Child did not reach readiness')

    def test_process_lock_times_out_and_is_released_when_owner_exits(self):
        ready, release = self.data / 'ready', self.data / 'release'
        body = ("with storage.data_lock(storage.DATA):\n"
                " Path(sys.argv[3]).write_text('ready')\n"
                " deadline=time.monotonic()+5\n"
                " while not Path(sys.argv[4]).exists() and time.monotonic()<deadline: time.sleep(.02)\n")
        child = self.start_child(body, ready, release)
        self.wait_file(ready, child)
        with self.assertRaises(storage.StorageBusyError):
            with storage.data_lock(self.data, timeout=0.15):
                self.fail('Concurrent process acquired the held lock')
        release.write_text('release')
        output, errors = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 0, output + errors)
        with storage.data_lock(self.data, timeout=0.15):
            pass

    def test_process_crash_does_not_leave_a_stale_lock(self):
        ready = self.data / 'ready'
        child = self.start_child("with storage.data_lock(storage.DATA):\n Path(sys.argv[3]).write_text('ready')\n os._exit(23)\n", ready)
        self.wait_file(ready, child)
        child.communicate(timeout=8)
        self.assertEqual(child.returncode, 23)
        with storage.data_lock(self.data, timeout=0.15):
            pass

    def test_two_processes_create_one_complete_default_library(self):
        barrier = self.data / 'go'
        body = ("Path(sys.argv[3]).write_text('ready')\n"
                "deadline=time.monotonic()+8\n"
                "while not Path(sys.argv[4]).exists() and time.monotonic()<deadline: time.sleep(.02)\n"
                "instance=storage.Store()\nprint(json.dumps({'count':len(instance.library)}))\n")
        children = []
        for number in range(2):
            ready = self.data / f'ready-{number}'
            child = self.start_child(body, ready, barrier)
            children.append(child)
            self.wait_file(ready, child)
        barrier.write_text('go')
        for child in children:
            output, errors = child.communicate(timeout=20)
            self.assertEqual(child.returncode, 0, output + errors)
            self.assertEqual(json.loads(output)['count'], 2100)
        storage.validate_library(storage.read(self.data / 'library.json', []))
        self.assertEqual(storage.read(self.data / 'library_packs.json', []), [catalog.CATALOG_ID, catalog.EXTRA_PACK_ID, catalog.RETIREMENT_ID])
        self.assertFalse(self.journal().exists())
        self.assertFalse(list(self.data.glob('*.tmp')))


if __name__ == '__main__':
    unittest.main()

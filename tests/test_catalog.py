import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import musicfull.storage as storage


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.legacy = storage.read(storage.ROOT / 'presets.json', [])
        self.temporary = tempfile.TemporaryDirectory(prefix='musicfull-catalog-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / 'bundle'
        self.data = Path(self.temporary.name) / 'data'
        self.root.mkdir()
        self.data.mkdir()
        self.pack = [
            {'id': f'dropbot-TST-{number:04d}', 'source_id': f'TST-{number:04d}',
             'source': storage.PROMPT_PACK_ID, 'name': f'Test prompt {number}',
             'category': 'Test category', 'subcategory': 'Test subcategory',
             'styles': f'Instrumental test loop {number:04d}, soft keys, 80 BPM.',
             'tags': ['instrumental', 'test'], 'favorite': False}
            for number in range(1, 2801)
        ]
        storage.write(self.root / 'presets.json', self.legacy)
        self.save_pack(self.pack)
        for name, value in (('ROOT', self.root), ('DATA', self.data)):
            patcher = patch.object(storage, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def save_pack(self, items):
        storage.write(self.root / storage.PROMPT_PACK_FILE, items)

    def stored_library(self):
        return storage.read(self.data / 'library.json', [])

    def markers(self):
        return storage.read(self.data / 'library_packs.json', [])

    def custom_prompt(self):
        return {'id': 'my-custom', 'name': 'My custom prompt', 'category': 'Personal',
                'styles': 'My own exact prompt, 2026.\nKeep this line.',
                'tags': ['personal'], 'favorite': True}

    def test_fresh_install_persists_all_prompts_before_any_save(self):
        store = storage.Store(legacy_catalog=True)
        self.assertEqual(len(store.library), 2829)
        self.assertEqual(store.library[:29], self.legacy)
        self.assertEqual(self.stored_library(), store.library)
        self.assertEqual(self.markers(), [storage.PROMPT_PACK_ID])
        self.assertEqual(storage.load_default_library(legacy_catalog=True), store.library)
        self.assertFalse(list(self.data.glob('library.before-*.json')))
        # Original prompts over the new limit must remain untouched.
        self.assertTrue(any(len(item['styles']) > 200 for item in self.legacy))

    def test_existing_edits_favorites_and_custom_prompts_are_preserved(self):
        edited = dict(self.legacy[0], styles='My edited legacy music description.', favorite=True)
        edited_pack = dict(self.pack[0], name='Renamed by me', styles='My edited pack description.', favorite=True)
        existing = [edited, edited_pack, self.custom_prompt()]
        storage.write(self.data / 'library.json', existing)
        store = storage.Store(legacy_catalog=True)
        self.assertEqual(store.library[:3], existing)
        self.assertEqual(len(store.library), 2802)
        self.assertNotIn(self.legacy[1], store.library)
        self.assertEqual(self.stored_library(), store.library)

    def test_existing_ids_and_normalized_texts_skip_incoming_duplicates(self):
        same_id = dict(self.pack[0], styles='Previously edited text.', favorite=True)
        same_text = dict(self.pack[1], id='my-imported-copy',
                         styles='  ' + self.pack[1]['styles'].upper() + ',  ')
        existing = [same_id, same_text, self.custom_prompt()]
        storage.write(self.data / 'library.json', existing)
        store = storage.Store(legacy_catalog=True)
        self.assertEqual(store.library[:3], existing)
        self.assertEqual(len(store.library), 2801)
        self.assertFalse(any(item['id'] == self.pack[1]['id'] for item in store.library))
        self.assertEqual(sum(item['id'] == same_id['id'] for item in store.library), 1)
        storage.validate_library(store.library)

    def test_applied_pack_does_not_restore_deleted_prompts_or_replacement_import(self):
        store = storage.Store(legacy_catalog=True)
        removed_id = self.pack[0]['id']
        store.library = [item for item in store.library if item['id'] != removed_id]
        store.save()
        reopened = storage.Store(legacy_catalog=True)
        self.assertEqual(len(reopened.library), 2828)
        self.assertFalse(any(item['id'] == removed_id for item in reopened.library))
        reopened.library = [self.custom_prompt()]
        reopened.save()
        self.assertEqual(storage.Store(legacy_catalog=True).library, [self.custom_prompt()])
        self.assertEqual(self.markers(), [storage.PROMPT_PACK_ID])

    def test_backup_is_byte_exact_and_never_overwritten(self):
        existing = [self.custom_prompt()]
        original = json.dumps(existing, ensure_ascii=False).encode('utf-8') + b'\n'
        library_path = self.data / 'library.json'
        library_path.write_bytes(original)
        storage.Store(legacy_catalog=True)
        backup = self.data / f'library.before-{storage.PROMPT_PACK_ID}.json'
        self.assertEqual(backup.read_bytes(), original)
        # Simulate a retry with a pre-existing first backup and a changed library.
        library_path.write_text(json.dumps(existing + [self.legacy[0]]), encoding='utf-8')
        (self.data / 'library_packs.json').unlink()
        storage.Store(legacy_catalog=True)
        self.assertEqual(backup.read_bytes(), original)

    def test_marker_write_failure_retries_without_duplicate_or_overwrite(self):
        existing = [self.custom_prompt()]
        storage.write(self.data / 'library.json', existing)
        actual_write = storage.write

        def fail_marker(path, value):
            if path.name == 'library_packs.json':
                raise OSError('Injected marker write failure')
            actual_write(path, value)

        with patch.object(storage, 'write', side_effect=fail_marker):
            with self.assertRaisesRegex(OSError, 'marker write'):
                storage.Store(legacy_catalog=True)
        first_library = self.stored_library()
        self.assertEqual(len(first_library), 2801)
        self.assertFalse((self.data / 'library_packs.json').exists())
        store = storage.Store(legacy_catalog=True)
        self.assertEqual(store.library, first_library)
        self.assertEqual(store.library[0], existing[0])
        self.assertEqual(self.markers(), [storage.PROMPT_PACK_ID])
        self.assertEqual(storage.read(self.data / f'library.before-{storage.PROMPT_PACK_ID}.json', []), existing)

    def test_backup_failure_never_publishes_partial_bytes_or_applies_pack(self):
        existing = [self.custom_prompt()]
        storage.write(self.data / 'library.json', existing)
        for stage in ('fsync', 'link'):
            with self.subTest(stage=stage), patch.object(storage.os, stage, side_effect=OSError('Backup interrupted')):
                with self.assertRaisesRegex(OSError, 'Backup interrupted'):
                    storage.Store(legacy_catalog=True)
            self.assertEqual(self.stored_library(), existing)
            self.assertFalse(self.markers())
            self.assertFalse(list(self.data.glob('library.before-*.json')))
            self.assertFalse(list(self.data.glob('library-backup-*.tmp')))
        self.assertEqual(len(storage.Store(legacy_catalog=True).library), 2801)

    def test_failed_library_write_never_marks_pack_as_applied(self):
        existing = [self.custom_prompt()]
        storage.write(self.data / 'library.json', existing)
        actual_write = storage.write

        def fail_library(path, value):
            if path.name == 'library.json':
                raise OSError('Injected library write failure')
            actual_write(path, value)

        with patch.object(storage, 'write', side_effect=fail_library):
            with self.assertRaisesRegex(OSError, 'library write'):
                storage.Store(legacy_catalog=True)
        self.assertEqual(self.stored_library(), existing)
        self.assertFalse((self.data / 'library_packs.json').exists())
        self.assertEqual(len(storage.Store(legacy_catalog=True).library), 2801)

    def test_other_pack_markers_are_preserved(self):
        storage.write(self.data / 'library_packs.json', ['prior-pack-v1'])
        storage.Store(legacy_catalog=True)
        self.assertEqual(self.markers(), ['prior-pack-v1', storage.PROMPT_PACK_ID])

    def test_pack_limit_uses_utf16_and_preserves_legacy_text(self):
        boundary = copy.deepcopy(self.pack)
        boundary[0]['styles'] = '🎵' * 100
        self.save_pack(boundary)
        self.assertEqual(storage.load_default_library(legacy_catalog=True)[29]['styles'], '🎵' * 100)
        self.assertEqual(storage.load_default_library(legacy_catalog=True)[:29], self.legacy)
        boundary[0]['styles'] = '🎵' * 101
        self.save_pack(boundary)
        with self.assertRaisesRegex(ValueError, '200 caracteres'):
            storage.load_default_library(legacy_catalog=True)

    def test_pack_validation_rejects_wrong_count_duplicates_and_invalid_metadata(self):
        cases = []
        cases.append(self.pack[:-1])
        duplicate_text = copy.deepcopy(self.pack)
        duplicate_text[1]['styles'] = '  ' + duplicate_text[0]['styles'].upper() + ', '
        cases.append(duplicate_text)
        duplicate_id = copy.deepcopy(self.pack)
        duplicate_id[1]['id'] = duplicate_id[0]['id']
        cases.append(duplicate_id)
        for field, value in (('styles', 'x' * 201), ('source_id', ''),
                             ('source', 'unrecognized-pack'), ('subcategory', ''),
                             ('favorite', True), ('tags', [42]), ('id', 'wrong-id')):
            invalid = copy.deepcopy(self.pack)
            invalid[0][field] = value
            cases.append(invalid)
        for number, items in enumerate(cases):
            with self.subTest(case=number):
                self.save_pack(items)
                with self.assertRaises(ValueError):
                    storage.load_default_library(legacy_catalog=True)
        self.assertFalse((self.data / 'library.json').exists())

    def test_default_library_requires_all_29_original_prompts(self):
        storage.write(self.root / 'presets.json', self.legacy[:-1])
        with self.assertRaisesRegex(ValueError, '29 prompts'):
            storage.load_default_library(legacy_catalog=True)


if __name__ == '__main__':
    unittest.main()

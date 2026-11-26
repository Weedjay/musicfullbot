"""Additive category updates preserve existing profiles and recover cleanly."""
import collections
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from musicfull import storage, catalog


class GymComedyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='musicfull-gym-comedy-')
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        patcher = patch.object(storage, 'DATA', self.data)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.base = copy.deepcopy(catalog.load_catalog())
        self.extra = catalog.load_extra_pack()

    def profile_140(self):
        storage.write(self.data / 'library.json', self.base)
        storage.write(self.data / 'library_packs.json', [catalog.CATALOG_ID])

    def test_fresh_install_has_2100_unique_prompts_21_categories(self):
        store = storage.Store()
        self.assertEqual(len(store.library), 2100)
        self.assertEqual(len({p['category'] for p in store.library}), 21)
        self.assertEqual(set(collections.Counter(p['category'] for p in store.library).values()), {100})
        self.assertEqual(storage.read(self.data / 'library_packs.json', []), [catalog.CATALOG_ID, catalog.EXTRA_PACK_ID, catalog.RETIREMENT_ID])
        self.assertFalse(list(self.data.glob('library.before-*.json')))

    def test_existing_library_edits_favorites_deletions_and_ledgers_are_unchanged(self):
        self.base.pop(12)
        self.base[0].update(styles='My exact edited description.\nKeep both lines.', favorite=True)
        self.base.append({'id': 'personal', 'name': 'Personal', 'category': 'Personal',
                          'styles': 'My own exact prompt', 'favorite': True})
        self.profile_140()
        for name, value in [('settings.json', {'quantity': 30, 'folder': 'chosen'}),
                            ('execution.json', {'saved': [], 'state': 'running'}),
                            ('pending_generation.json', {'saved': [], 'prompt': 'exact pending'})]:
            storage.write(self.data / name, value)
        original = (self.data / 'library.json').read_bytes()
        ledgers = {name: (self.data / name).read_bytes() for name in ('settings.json', 'execution.json', 'pending_generation.json')}
        with patch.object(catalog, 'refresh_library', side_effect=AssertionError('No Studio refresh during additive update')):
            store = storage.Store()
        retained = [p for p in self.base if p['category'] not in catalog.RETIRED_CATEGORIES]
        self.assertEqual(store.library[:len(retained)], retained)
        self.assertEqual(store.library[len(retained):], self.extra)
        self.assertEqual((self.data / f'library.before-{catalog.EXTRA_PACK_ID}.json').read_bytes(), original)
        for name, content in ledgers.items():
            self.assertEqual((self.data / name).read_bytes(), content)

    def test_update_is_once_and_deleted_new_prompt_does_not_return(self):
        self.profile_140()
        first = storage.Store()
        first.library = [p for p in first.library if p['id'] != self.extra[0]['id']]
        first.save()
        before = (self.data / 'library.json').read_bytes()
        self.assertEqual(len(storage.Store().library), 2099)
        self.assertEqual((self.data / 'library.json').read_bytes(), before)

    def test_existing_new_id_and_same_text_are_not_duplicated_or_overwritten(self):
        custom = copy.deepcopy(self.extra[0])
        custom.update(styles='My personal version of this GYM prompt', favorite=True)
        same_text = {**self.extra[1], 'id': 'personally-imported', 'name': 'My existing import'}
        self.base += [custom, same_text]
        self.profile_140()
        store = storage.Store()
        self.assertEqual(len(store.library), 2100)
        self.assertIn(custom, store.library)
        self.assertIn(same_text, store.library)
        self.assertNotIn(self.extra[1]['id'], {p['id'] for p in store.library})

    def test_marker_failure_recovers_committed_addition_without_reapplying(self):
        self.profile_140()
        actual = storage.write
        def fail(path, value):
            if path.name == 'library_packs.json':
                raise OSError('marker failed')
            actual(path, value)
        with patch.object(storage, 'write', side_effect=fail), self.assertRaisesRegex(OSError, 'marker failed'):
            storage.Store()
        committed = (self.data / 'library.json').read_bytes()
        # The independent retirement transaction still follows the addition.
        with patch.object(catalog, 'append_extra_pack', side_effect=AssertionError('No double addition')):
            self.assertEqual(len(storage.Store().library), 2100)
        committed_items = json.loads(committed.decode('utf-8'))
        self.assertEqual(storage.read(self.data / 'library.json', []), [p for p in committed_items if p['category'] not in catalog.RETIRED_CATEGORIES])

    def test_publication_failure_keeps_previous_library_and_retries(self):
        self.profile_140()
        before = (self.data / 'library.json').read_bytes()
        actual = storage.write
        def fail(path, value):
            if path.name == 'library.json':
                raise OSError('publication failed')
            actual(path, value)
        with patch.object(storage, 'write', side_effect=fail), self.assertRaisesRegex(OSError, 'publication failed'):
            storage.Store()
        self.assertEqual((self.data / 'library.json').read_bytes(), before)
        self.assertNotIn(catalog.EXTRA_PACK_ID, storage.read(self.data / 'library_packs.json', []))
        self.assertEqual(len(storage.Store().library), 2100)

    def test_pack_text_length_instrumental_groups_and_complete_numbering(self):
        for category in catalog.EXTRA_CATEGORIES:
            items = [p for p in self.extra if p['category'] == category]
            self.assertEqual({p['pack_number'] for p in items}, set(range(1, 101)))
            self.assertEqual(set(collections.Counter(p['subcategory'] for p in items).values()), {20})
            self.assertEqual(len({p['subcategory'] for p in items}), 5)
            for item in items:
                self.assertLessEqual(len(item['styles'].encode('utf-16-le')) // 2, 170)
                self.assertIn('instrumental', item['styles'])
                self.assertIn('no vocals', item['styles'])

    def test_valentine_retirement_is_backed_up_and_keeps_history_and_audio(self):
        self.profile_140()
        valentine = next(p for p in self.base if p['category'] == 'Dia dos Namorados')
        audio = self.data / 'existing.mp3'
        audio.write_bytes(b'existing user file; not generated or decoded by this test')
        history = [{'track_id': 'previous', 'file': audio.name, 'category': valentine['category']}]
        storage.write(self.data / 'history.json', history)
        result = storage.Store()
        self.assertNotIn('Dia dos Namorados', {p['category'] for p in result.library})
        backup = storage.read(self.data / f'library.before-{catalog.RETIREMENT_ID}.json', [])
        self.assertTrue(any(p['category'] == 'Dia dos Namorados' for p in backup))
        self.assertEqual(result.history, history)
        self.assertEqual(audio.read_bytes(), b'existing user file; not generated or decoded by this test')

    def test_retirement_applies_even_if_addition_was_already_installed(self):
        storage.write(self.data / 'library.json', self.base + self.extra)
        storage.write(self.data / 'library_packs.json', [catalog.CATALOG_ID, catalog.EXTRA_PACK_ID])
        self.assertEqual(len(storage.Store().library), 2100)
        self.assertIn(catalog.RETIREMENT_ID, storage.read(self.data / 'library_packs.json', []))

    def test_retirement_marker_failure_recovers_without_second_removal(self):
        storage.write(self.data / 'library.json', self.base + self.extra)
        storage.write(self.data / 'library_packs.json', [catalog.CATALOG_ID, catalog.EXTRA_PACK_ID])
        actual = storage.write
        def fail(path, value):
            if path.name == 'library_packs.json':
                raise OSError('retirement marker failed')
            actual(path, value)
        with patch.object(storage, 'write', side_effect=fail), self.assertRaises(OSError):
            storage.Store()
        committed = (self.data / 'library.json').read_bytes()
        with patch.object(catalog, 'retire_categories', side_effect=AssertionError('Do not retire twice')):
            self.assertEqual(len(storage.Store().library), 2100)
        self.assertEqual((self.data / 'library.json').read_bytes(), committed)

    def test_missing_registry_with_only_addition_journal_never_restores_removed_presets(self):
        self.profile_140()
        actual = storage.write
        def fail(path, value):
            if path.name == 'library_packs.json':
                raise OSError('marker failed')
            actual(path, value)
        with patch.object(storage, 'write', side_effect=fail), self.assertRaises(OSError):
            storage.Store()
        (self.data / 'library_packs.json').unlink()
        before = (self.data / 'library.json').read_bytes()
        with self.assertRaises(storage.StorageCorruptionError):
            storage.Store()
        self.assertEqual((self.data / 'library.json').read_bytes(), before)

    def test_invalid_pack_is_rejected(self):
        pack = storage.read(storage.ROOT / catalog.EXTRA_PACK_FILE, {})
        actual = storage.read
        for kind in ('count', 'duplicate', 'length', 'identity', 'group'):
            bad = copy.deepcopy(pack)
            if kind == 'count': bad['prompts'].pop()
            elif kind == 'duplicate': bad['prompts'][1]['styles'] = bad['prompts'][0]['styles']
            elif kind == 'length': bad['prompts'][0]['styles'] = '🎵' * 86
            elif kind == 'identity': bad['prompts'][0]['pack_number'] = True
            else: bad['prompts'][0]['subcategory'] = 'Wrong group'
            def read(path, default):
                return bad if path.name == catalog.EXTRA_PACK_FILE else actual(path, default)
            with self.subTest(kind=kind), patch.object(storage, 'read', side_effect=read), self.assertRaises(ValueError):
                catalog.load_extra_pack()


if __name__ == '__main__':
    unittest.main()

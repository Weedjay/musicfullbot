import collections
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from musicfull import storage
from musicfull.catalog import CATALOG_FILE, CATALOG_ID, EXTRA_PACK_FILE, EXTRA_PACK_ID, RETIREMENT_ID, load_catalog, refresh_library
from musicfull.catalog_text import compact_prompt, units
from musicfull.visual_assets import CATEGORY_ASSETS, asset_path


class StudioCatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = storage.read(storage.ROOT / CATALOG_FILE, {})
        self.historical = storage.load_default_library(legacy_catalog=True)
        self.temporary = tempfile.TemporaryDirectory(prefix='musicfull-studio-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / 'bundle'
        self.data = Path(self.temporary.name) / 'data'
        self.root.mkdir()
        self.data.mkdir()
        for name in ('presets.json', storage.PROMPT_PACK_FILE, CATALOG_FILE, EXTRA_PACK_FILE):
            (self.root / name).write_bytes((storage.ROOT / name).read_bytes())
        for name, value in (('ROOT', self.root), ('DATA', self.data)):
            patcher = patch.object(storage, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def previous(self, items=None):
        storage.write(self.data / 'library.json', self.historical if items is None else items)
        storage.write(self.data / 'library_packs.json', [storage.PROMPT_PACK_ID])

    def test_fresh_install_has_21_categories_100_each_and_170_unit_limit(self):
        store = storage.Store()
        self.assertEqual(len(store.library), 2100)
        self.assertEqual(set(collections.Counter(p['category'] for p in store.library).values()), {100})
        self.assertEqual(len({p['category'] for p in store.library}), 21)
        self.assertTrue(all(max(len(p['styles']), units(p['styles'])) <= 170 for p in store.library))
        self.assertEqual(storage.read(self.data / 'library_packs.json', []), [CATALOG_ID, EXTRA_PACK_ID, RETIREMENT_ID])
        self.assertEqual(storage.read(self.data / 'library.json', []), store.library)
        self.assertFalse(list(self.data.glob('library.before-*.json')))

    def test_old_factory_catalog_reduces_to_100_and_keeps_unselected_favorite(self):
        existing = copy.deepcopy(self.historical)
        default_ids = {item['id'] for item in self.catalog['prompts']}
        favorite = next(item for item in existing if item['id'] not in default_ids and item['id'].startswith('dropbot-'))
        favorite['favorite'] = True
        self.previous(existing)
        store = storage.Store()
        self.assertEqual(len(store.library), 2100)
        self.assertEqual(set(collections.Counter(p['category'] for p in store.library).values()), {100})
        kept = next(item for item in store.library if item['id'] == favorite['id'])
        self.assertTrue(kept['favorite'])
        self.assertLessEqual(units(kept['styles']), 170)
        self.assertEqual(storage.read(self.data / f'library.before-{CATALOG_ID}.json', []), existing)

    def test_personal_edits_custom_text_settings_and_history_are_preserved(self):
        existing = copy.deepcopy(self.historical)
        existing[0].update(styles='My carefully edited exact description.\nKeep this.', favorite=True)
        personal = {'id': 'mine', 'name': 'Mine', 'category': 'Personal', 'styles': 'My original music prompt', 'favorite': True}
        existing.append(personal)
        self.previous(existing)
        storage.write(self.data / 'settings.json', {'folder': 'keep-me', 'quantity': 30})
        history = [{'track_id': 'local-1', 'prompt': 'exact historical prompt', 'file': '1.mp3'}]
        storage.write(self.data / 'history.json', history)
        store = storage.Store()
        self.assertEqual(next(item for item in store.library if item['id'] == existing[0]['id']), existing[0])
        self.assertIn(personal, store.library)
        self.assertEqual(store.settings, {'folder': 'keep-me', 'quantity': 30})
        self.assertEqual(store.history, history)
        storage.validate_library(store.library)

    def test_prior_removal_is_respected_and_later_deletion_does_not_reappear(self):
        removed = self.catalog['prompts'][0]['id']
        self.previous([p for p in self.historical if p['id'] != removed])
        store = storage.Store()
        self.assertNotIn(removed, {p['id'] for p in store.library})
        another = store.library[0]['id']
        store.library = [p for p in store.library if p['id'] != another]
        store.save()
        self.assertNotIn(another, {p['id'] for p in storage.Store().library})

    def test_backup_is_byte_exact_and_retry_never_replaces_original_backup(self):
        self.previous()
        original = (self.data / 'library.json').read_bytes() + b'\n'
        (self.data / 'library.json').write_bytes(original)
        storage.Store()
        backup = self.data / f'library.before-{CATALOG_ID}.json'
        self.assertEqual(backup.read_bytes(), original)
        storage.write(self.data / 'library_packs.json', [storage.PROMPT_PACK_ID])
        storage.Store()
        self.assertEqual(backup.read_bytes(), original)

    def test_marker_failure_recovers_without_refreshing_twice(self):
        self.previous()
        actual = storage.write
        def fail(path, value):
            if path.name == 'library_packs.json':
                raise OSError('marker failed')
            actual(path, value)
        with patch.object(storage, 'write', side_effect=fail):
            with self.assertRaisesRegex(OSError, 'marker failed'):
                storage.Store()
        first = storage.read(self.data / 'library.json', [])
        self.assertEqual(len(first), 2100)
        self.assertEqual(storage.Store().library, first)
        self.assertIn(CATALOG_ID, storage.read(self.data / 'library_packs.json', []))

    def test_backup_or_library_failure_never_changes_marker_or_original(self):
        self.previous()
        old = (self.data / 'library.json').read_bytes()
        with patch.object(storage.os, 'fsync', side_effect=OSError('backup failed')):
            with self.assertRaisesRegex(OSError, 'backup failed'):
                storage.Store()
        self.assertEqual((self.data / 'library.json').read_bytes(), old)
        actual = storage.write
        def fail(path, value):
            if path.name == 'library.json':
                raise OSError('library failed')
            actual(path, value)
        with patch.object(storage, 'write', side_effect=fail):
            with self.assertRaisesRegex(OSError, 'library failed'):
                storage.Store()
        self.assertEqual((self.data / 'library.json').read_bytes(), old)
        self.assertNotIn(CATALOG_ID, storage.read(self.data / 'library_packs.json', []))

    def test_catalog_checks_counts_duplicates_and_utf16_boundary(self):
        valid = copy.deepcopy(self.catalog)
        valid['prompts'][0]['styles'] = '🎵' * 85
        storage.write(self.root / CATALOG_FILE, valid)
        self.assertEqual(units(load_catalog()[0]['styles']), 170)
        for change in ('count', 'duplicate', 'length', 'source'):
            bad = copy.deepcopy(self.catalog)
            if change == 'count':
                bad['prompts'].pop()
            elif change == 'duplicate':
                bad['prompts'][1]['styles'] = bad['prompts'][0]['styles']
            elif change == 'length':
                bad['prompts'][0]['styles'] = '🎵' * 86
            else:
                bad['prompts'][0]['source'] = 'wrong'
            storage.write(self.root / CATALOG_FILE, bad)
            with self.subTest(change=change), self.assertRaises(ValueError):
                load_catalog()

    def test_pdf_ideas_all_present_and_new_styles_are_instrumental(self):
        items = load_catalog()
        self.assertEqual({p['pdf_prompt'] for p in items if 'pdf_prompt' in p}, set(range(1, 20)))
        # These tempos follow the nineteen externally supplied PDF entries.
        tempos = [105, 100, 140, 118, 90, 130, 94, 100, 88, 96, 110, 98, 110, 100, 125, 95, 130, 115, 112]
        references = {p['pdf_prompt']: p for p in items if 'pdf_prompt' in p}
        for number, tempo in enumerate(tempos, start=1):
            with self.subTest(pdf_prompt=number):
                self.assertIn(f'{tempo} BPM', references[number]['styles'])
                self.assertEqual(references[number]['category'], 'Miami / GTA VI')
        self.assertEqual(references[16]['subcategory'], 'G-funk sombrio')
        self.assertEqual(references[17]['subcategory'], 'Perseguição e ação')
        self.assertIn('Miami police chase', references[13]['styles'])
        self.assertIn('Miami crime thriller', references[19]['styles'])
        self.assertIn('explosive climax', references[19]['styles'])
        new = [p for p in items if p['id'].startswith('studio-')]
        self.assertEqual(len(new), 600)
        self.assertTrue(all('instrumental' in p['styles'].casefold() for p in new))
        frequency = [p for p in items if 'frequency_hz' in p]
        self.assertEqual(len(frequency), 100)
        self.assertTrue({244, 823} <= {p['frequency_hz'] for p in frequency})
        self.assertTrue(all(p['frequency_mode'] == 'creative-reference' for p in frequency))

    def test_category_art_has_twenty_one_distinct_existing_files(self):
        self.assertEqual(len(set(CATEGORY_ASSETS.values())), 21)
        self.assertTrue(all(asset_path(name).is_file() for name in CATEGORY_ASSETS.values()))

    def test_compaction_keeps_genre_tempo_and_word_boundaries(self):
        text = ('Instrumental Miami West Coast G-funk, smooth electric guitar and warm Rhodes, '
                'laid-back live-style drum pocket, 94 BPM, vintage analog tape warmth, '
                'loop-ready structure, dreamy coastal cruising, no vocals.')
        result = compact_prompt(text)
        self.assertLessEqual(units(result), 170)
        self.assertIn('G-funk', result)
        self.assertIn('94 BPM', result)
        self.assertIn('guitar', result)
        self.assertTrue(result.endswith('.'))

    def test_compaction_preserves_instrumental_at_end_and_complete_clauses(self):
        text = ('Dark piano trap, E minor piano ostinato, heavy 808 bass, crisp drum rolls, '
                'gentle evolving harmony, vintage analog tape warmth, cinematic late-night street atmosphere, '
                '145 BPM, instrumental.')
        result = compact_prompt(text)
        self.assertIn('instrumental', result.lower())
        self.assertIn('145 BPM', result)
        self.assertIn('E minor', result)
        self.assertLessEqual(units(result), 170)
        without = compact_prompt('Ambient piano, warm pads, no drums.', require_instrumental=True)
        self.assertTrue(without.startswith('Instrumental '))
        self.assertIn('no drums', without)
        with self.assertRaisesRegex(ValueError, 'revisão editorial'):
            compact_prompt('Instrumental ' + 'x' * 180)

    def test_all_bundled_styles_retain_explicit_instrumental_and_category_diversity(self):
        items = load_catalog()
        self.assertTrue(all('instrumental' in item['styles'].casefold() for item in items))
        grouped = collections.defaultdict(collections.Counter)
        for item in items:
            grouped[item['category']][item['subcategory']] += 1
        self.assertTrue(all(len(groups) == 10 and set(groups.values()) == {10} for groups in grouped.values()))

    def test_loader_rejects_changed_diversity_pdf_frequency_and_source_identity(self):
        for change in ('category_name', 'subcategory', 'pdf_missing', 'pdf_duplicate', 'frequency', 'source_id'):
            bad = copy.deepcopy(self.catalog)
            if change == 'category_name':
                old = bad['categories'][0]
                bad['categories'][0] = 'Unknown factory category'
                for item in bad['prompts']:
                    if item['category'] == old:
                        item['category'] = bad['categories'][0]
            elif change == 'subcategory':
                bad['prompts'][0]['subcategory'] = 'One extra subgroup'
            elif change.startswith('pdf_'):
                references = [item for item in bad['prompts'] if 'pdf_prompt' in item]
                if change == 'pdf_missing':
                    references[0].pop('pdf_prompt')
                else:
                    references[0]['pdf_prompt'] = references[1]['pdf_prompt']
            elif change == 'frequency':
                next(item for item in bad['prompts'] if 'frequency_hz' in item)['frequency_mode'] = 'guaranteed-medical-result'
            else:
                bad['prompts'][0]['source_id'] = 'unrelated-id'
            storage.write(self.root / CATALOG_FILE, bad)
            with self.subTest(change=change), self.assertRaises(ValueError):
                load_catalog()

    def test_favorite_wins_when_its_shortened_text_matches_new_factory_preset(self):
        existing = copy.deepcopy(self.historical)
        defaults = copy.deepcopy(self.catalog['prompts'])
        selected_ids = {item['id'] for item in defaults}
        favorite = next(item for item in existing if item['id'].startswith('dropbot-') and item['id'] not in selected_ids)
        favorite['favorite'] = True
        collision = next(item for item in defaults if item['category'] == favorite['category'])
        collision['styles'] = compact_prompt(favorite['styles'], require_instrumental=True)
        removed_id = collision['id']
        with patch('musicfull.catalog.load_catalog', return_value=defaults):
            refreshed = refresh_library(existing, [storage.PROMPT_PACK_ID])
        kept = next(item for item in refreshed if item['id'] == favorite['id'])
        self.assertTrue(kept['favorite'])
        self.assertEqual(kept['styles'], collision['styles'])
        self.assertNotIn(removed_id, {item['id'] for item in refreshed})
        self.assertEqual(set(collections.Counter(item['category'] for item in refreshed).values()), {100})

    def test_favorite_that_matches_personal_shortened_text_keeps_exact_original(self):
        existing = copy.deepcopy(self.historical)
        selected_ids = {item['id'] for item in self.catalog['prompts']}
        favorite = next(item for item in existing if item['id'].startswith('dropbot-')
                        and item['id'] not in selected_ids and len(item['styles']) > 170)
        favorite['favorite'] = True
        personal = {'id': 'personal-copy', 'name': 'My arranged version', 'category': favorite['category'],
                    'styles': compact_prompt(favorite['styles'], require_instrumental=True), 'favorite': False}
        existing.append(personal)
        refreshed = refresh_library(existing, [storage.PROMPT_PACK_ID])
        self.assertEqual(next(item for item in refreshed if item['id'] == favorite['id']), favorite)
        self.assertIn(personal, refreshed)
        storage.validate_library(refreshed)

    def test_personal_metadata_and_more_than_100_explicit_favorites_are_preserved(self):
        existing = copy.deepcopy(self.historical)
        existing[0]['my_note'] = 'Keep my personal metadata exactly.'
        favorites = [item for item in existing if item['category'] == 'Trap' and item['id'].startswith('dropbot-')]
        for item in favorites:
            item['favorite'] = True
        refreshed = refresh_library(existing, [storage.PROMPT_PACK_ID])
        self.assertIn(existing[0], refreshed)
        retained = {item['id']: item for item in refreshed}
        self.assertTrue(all(item['id'] in retained and retained[item['id']]['favorite'] for item in favorites))
        self.assertEqual(refresh_library(refreshed, [storage.PROMPT_PACK_ID, CATALOG_ID]), refreshed)

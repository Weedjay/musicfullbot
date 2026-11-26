import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from musicfull.musicful import Musicful
from musicfull.storage import read, write


class EditorClock:
    """Advance preparation time without waiting on Musicful or wall time."""
    def __init__(self):
        self.now = 0

    def monotonic(self):
        return self.now

    async def pause(self, seconds):
        self.now += seconds


class EditorControl:
    def __init__(self, page, kind):
        self.page, self.kind = page, kind

    async def count(self):
        return 1

    async def is_visible(self):
        return self.kind == 'simple' or self.page.mode == 'simple'

    async def is_enabled(self):
        return True

    async def wait_for(self, **kwargs):
        if not await self.is_visible():
            raise RuntimeError('Editor is not visible')

    async def get_attribute(self, name):
        if self.kind == 'simple' and name == 'aria-pressed':
            return str(self.page.mode == 'simple').lower()
        if self.kind == 'instrumental' and name == 'aria-checked':
            return str(self.page.instrumental).lower()
        if self.kind == 'description' and name == 'maxlength':
            return self.page.maxlength
        return None

    async def is_checked(self):
        return self.page.instrumental

    async def evaluate(self, script):
        return {'receives_pointer':True,'same_form_footer':False,'modal_visible':False,
                'target_visible':True,'disabled':False,'is_switch':True}

    async def fill(self, value):
        self.page.fills.append(value)
        self.page.reads_since_fill = 0
        self.page.value = '' if len(self.page.fills) <= self.page.discard_fills else value

    async def input_value(self):
        self.page.reads_since_fill += 1
        if self.page.reads_since_fill <= self.page.delayed_reads:
            return ''
        return self.page.value

    async def press(self, key):
        self.page.blur = key

    async def click(self):
        self.page.clicks.append(self.kind)
        if self.kind == 'simple':
            self.page.mode = 'simple'
        elif self.kind == 'instrumental_toggle':
            self.page.instrumental = not self.page.instrumental if self.page.retain_instrumental else False
        elif self.kind == 'generate':
            # Submission must observe the complete editor configuration.
            if self.page.mode != 'simple' or not self.page.instrumental:
                raise AssertionError('Create Song reached without Simple + Instrumental')
            if self.page.value != self.page.expected_prompt:
                raise AssertionError('Create Song reached without exact description')
            if self.page.uncertain_click:
                raise RuntimeError('Submission outcome is uncertain')


class EditorPage:
    url = 'https://www.musicful.ai/ai-music-generator/'

    def __init__(self, mode='custom', instrumental=False):
        self.mode, self.instrumental = mode, instrumental
        self.config = {}
        self.value = ''
        self.expected_prompt = ''
        self.maxlength = '2000'
        self.retain_instrumental = True
        self.discard_fills = self.delayed_reads = self.reads_since_fill = 0
        self.uncertain_click = False
        self.fills, self.clicks = [], []
        self.blur = None

    def locator(self, selector):
        for kind in ('simple', 'description', 'instrumental', 'instrumental_toggle', 'generate'):
            if selector == self.config[kind]:
                return EditorControl(self, kind)
        raise AssertionError('Unexpected editor control: ' + selector)


class Field:
    def __init__(self, text='', count=1, visible=True):
        self.text, self.number, self.visible = text, count, visible

    async def count(self):
        return self.number

    async def inner_text(self):
        return self.text

    async def is_visible(self):
        return self.visible


class Card:
    def __init__(self, duration, pending=False, prompt='test prompt'):
        self.duration, self.pending, self.prompt = duration, pending, prompt

    async def get_attribute(self, name):
        return 'song-card is-pending' if self.pending else 'song-card'

    def locator(self, selector):
        return Field(self.duration if selector == '.song-duration' else self.prompt)


class GenerationTests(unittest.TestCase):
    def adapter(self, page=None):
        return Musicful(page, threading.Event())

    def editor_adapter(self, page, temporary):
        adapter = self.adapter(page)
        page.config = adapter.config
        adapter.journal = Path(temporary) / 'job.json'
        adapter.wait_existing_generations = AsyncMock()
        adapter.tracks = AsyncMock(return_value={})
        adapter.wait_generation = AsyncMock(return_value=['101', '102'])
        clock = EditorClock()
        adapter.pause = clock.pause
        return adapter, clock

    def test_new_generation_waits_for_previous_processing_to_finish(self):
        pending = AsyncMock()
        pending.count.side_effect = [2, 1, 0]
        class Page:
            def locator(self, selector):
                return pending
        adapter = self.adapter(Page())
        adapter.pause = AsyncMock()
        asyncio.run(adapter.wait_existing_generations())
        self.assertEqual(adapter.pause.await_count, 2)
        self.assertEqual(pending.count.await_count, 3)

    def test_prompt_confirmation_waits_for_reactive_update(self):
        with tempfile.TemporaryDirectory() as temporary:
            page = EditorPage()
            page.delayed_reads = 2
            adapter, clock = self.editor_adapter(page, temporary)
            prompt = 'preserve exact prompt, 90 BPM, 2026'
            with patch('musicfull.musicful.time', clock):
                asyncio.run(adapter.apply_prompt(prompt))
            self.assertEqual(page.value, prompt)
            self.assertEqual(page.blur, 'Tab')
            self.assertEqual(page.fills, [prompt])
            self.assertGreaterEqual(page.reads_since_fill, 4)
            self.assertEqual(page.mode, 'simple')
            self.assertTrue(page.instrumental)
            self.assertNotIn('generate', page.clicks)

    def test_generation_switches_custom_to_simple_and_enables_instrumental(self):
        with tempfile.TemporaryDirectory() as temporary:
            page = EditorPage(mode='custom', instrumental=False)
            adapter, clock = self.editor_adapter(page, temporary)
            page.expected_prompt = 'exact music description'
            with patch('musicfull.musicful.time', clock):
                tracks = asyncio.run(adapter.generate(page.expected_prompt))
            self.assertEqual(tracks, ['101', '102'])
            self.assertEqual(page.clicks, ['simple', 'instrumental_toggle', 'generate'])
            self.assertEqual(page.fills, [page.expected_prompt])
            journal = read(adapter.journal, {})
            self.assertEqual(journal['mode'], 'simple')
            self.assertIs(journal['instrumental'], True)
            self.assertEqual(journal['prompt'], page.expected_prompt)
            self.assertEqual(journal['editor_check'], {
                'version': 1, 'mode': 'simple', 'instrumental': True,
                'prompt_sha256': adapter.prompt_digest(page.expected_prompt)})
            adapter.wait_generation.assert_awaited_once()

    def test_already_enabled_instrumental_is_never_toggled_off(self):
        with tempfile.TemporaryDirectory() as temporary:
            page = EditorPage(mode='simple', instrumental=True)
            adapter, clock = self.editor_adapter(page, temporary)
            with patch('musicfull.musicful.time', clock):
                asyncio.run(adapter.apply_prompt('keep instrumental'))
                asyncio.run(adapter.apply_prompt('keep instrumental'))
            self.assertTrue(page.instrumental)
            self.assertEqual(page.clicks, [])

    def test_reactive_replacement_reapplies_description_without_duplicate_submission(self):
        with tempfile.TemporaryDirectory() as temporary:
            page = EditorPage()
            page.discard_fills = 1
            page.expected_prompt = 'description replaced once by reactive editor'
            adapter, clock = self.editor_adapter(page, temporary)
            with patch('musicfull.musicful.time', clock):
                asyncio.run(adapter.generate(page.expected_prompt))
            self.assertEqual(page.fills, [page.expected_prompt, page.expected_prompt])
            self.assertEqual(page.clicks.count('generate'), 1)
            self.assertEqual(page.clicks.count('instrumental_toggle'), 1)

    def test_unstable_instrumental_or_description_blocks_submission(self):
        for failure in ('instrumental', 'description'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary:
                page = EditorPage()
                page.expected_prompt = 'must remain applied'
                if failure == 'instrumental':
                    page.retain_instrumental = False
                else:
                    page.discard_fills = 99
                adapter, clock = self.editor_adapter(page, temporary)
                with patch('musicfull.musicful.time', clock):
                    with self.assertRaisesRegex(RuntimeError, 'Nenhuma geração enviada'):
                        asyncio.run(adapter.generate(page.expected_prompt))
                self.assertNotIn('generate', page.clicks)
                self.assertFalse(adapter.journal.exists())
                adapter.wait_generation.assert_not_awaited()

    def test_state_changed_during_track_snapshot_is_repaired_before_single_click(self):
        with tempfile.TemporaryDirectory() as temporary:
            page = EditorPage()
            page.expected_prompt = 'repair snapshot race'
            adapter, clock = self.editor_adapter(page, temporary)

            async def snapshot_with_editor_rerender():
                page.mode = 'custom'
                page.instrumental = False
                page.value = ''
                return {'100': object()}

            adapter.tracks = AsyncMock(side_effect=snapshot_with_editor_rerender)
            with patch('musicfull.musicful.time', clock):
                asyncio.run(adapter.generate(page.expected_prompt))
            self.assertEqual(page.fills, [page.expected_prompt, page.expected_prompt])
            self.assertEqual(page.clicks.count('generate'), 1)
            self.assertEqual(page.clicks[-1], 'generate')
            self.assertEqual(read(adapter.journal, {})['before'], ['100'])

    def test_uncertain_create_click_keeps_journal_and_is_not_repeated(self):
        with tempfile.TemporaryDirectory() as temporary:
            page = EditorPage()
            page.expected_prompt = 'one request only'
            page.uncertain_click = True
            adapter, clock = self.editor_adapter(page, temporary)
            with patch('musicfull.musicful.time', clock):
                with self.assertRaisesRegex(RuntimeError, 'uncertain'):
                    asyncio.run(adapter.generate(page.expected_prompt))
                with self.assertRaisesRegex(RuntimeError, 'lote pendente'):
                    asyncio.run(adapter.generate(page.expected_prompt))
            self.assertEqual(page.clicks.count('generate'), 1)
            self.assertEqual(read(adapter.journal, {})['state'], 'submitting')
            adapter.wait_generation.assert_not_awaited()

    def test_description_over_site_limit_is_preserved_without_filling_or_submitting(self):
        for prompt, limit in (('exact prompt must not be truncated', '10'), ('🎵🎵🎵', '5')):
            with self.subTest(prompt=prompt), tempfile.TemporaryDirectory() as temporary:
                page = EditorPage()
                page.maxlength = limit
                adapter, clock = self.editor_adapter(page, temporary)
                with patch('musicfull.musicful.time', clock):
                    with self.assertRaisesRegex(ValueError, 'Texto preservado'):
                        asyncio.run(adapter.generate(prompt))
                self.assertEqual(page.fills, [])
                self.assertNotIn('generate', page.clicks)
                self.assertFalse(adapter.journal.exists())

    def test_duration_required_even_with_download_icon(self):
        adapter = self.adapter()
        for duration in ('', '0:00', '50 %', '2:99'):
            self.assertFalse(asyncio.run(adapter.is_ready(Card(duration))))
        self.assertFalse(asyncio.run(adapter.is_ready(Card('2:10', pending=True))))
        self.assertTrue(asyncio.run(adapter.is_ready(Card('2:10'))))

    def test_atomic_identification_deduplicates_rendered_cards(self):
        class Locator:
            first = object()

            async def evaluate_all(self, script, argument):
                return ['desktop-song-card-123', 'desktop-song-card-123',
                        'desktop-song-card-null', None, 'desktop-song-card-456']

        class Page:
            def locator(self, selector):
                return Locator()

        tracks = asyncio.run(self.adapter(Page()).tracks())
        self.assertEqual(list(tracks), ['123', '456'])

    def test_resume_waits_for_both_durations_without_click(self):
        with tempfile.TemporaryDirectory() as temporary:
            adapter = self.adapter()
            adapter.journal = Path(temporary) / 'job.json'
            write(adapter.journal, {'before': ['1'], 'expected': 2, 'prompt': 'test prompt',
                                    'tracks': [], 'saved': []})
            first, second = Card('2:10'), Card('')
            adapter.tracks = AsyncMock(return_value={'1': Card('1:00'), '2': first, '3': second})

            async def finish_second(seconds):
                second.duration = '3:01'

            adapter.pause = finish_second
            self.assertEqual(asyncio.run(adapter.wait_generation()), ['2', '3'])
            self.assertEqual(adapter.tracks.await_count, 2)

    def test_recovery_does_not_submit_a_second_generation(self):
        with tempfile.TemporaryDirectory() as temporary:
            adapter = self.adapter()
            adapter.journal = Path(temporary) / 'job.json'
            write(adapter.journal, {'state': 'submitting'})
            adapter.check = AsyncMock()
            with self.assertRaisesRegex(RuntimeError, 'lote pendente'):
                asyncio.run(adapter.generate('test prompt'))

    def test_mp3_selection_excludes_hidden_and_other_formats(self):
        class Menu:
            def __init__(self, items):
                self.items = items
                self.first = self

            def filter(self, has_text):
                return Menu([item for item in self.items if has_text.search(item['text'])])

            async def wait_for(self, **kwargs):
                pass

            async def count(self):
                return len(self.items)

        class Page:
            def locator(self, selector):
                self.selector = selector
                items = [{'text': 'MP3', 'visible': False}, {'text': ' MP3 ', 'visible': True},
                         {'text': 'WAV', 'visible': True}, {'text': 'MP3 preview', 'visible': True}]
                return Menu([item for item in items if item['visible']] if ':visible' in selector else items)

        page = Page()
        selected = asyncio.run(self.adapter(page).mp3_option())
        self.assertEqual([item['text'] for item in selected.items], [' MP3 '])

    def test_multiple_visible_mp3_menus_do_not_download_wrong_song(self):
        menu = AsyncMock()
        menu.first = menu
        menu.count.return_value = 2
        class Page:
            def locator(self, selector):
                class Locator:
                    def filter(self, **kwargs):
                        return menu
                return Locator()
        with self.assertRaisesRegex(RuntimeError, 'Mais de um menu MP3'):
            asyncio.run(self.adapter(Page()).mp3_option())


if __name__ == '__main__':
    unittest.main()

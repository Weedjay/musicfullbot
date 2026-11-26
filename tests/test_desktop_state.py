"""Desktop state regressions that do not need Tk windows or Musicful."""
import json
from pathlib import Path
import tempfile
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from musicfull.category_cards import CategoryCard
from musicfull.ui import App


class DesktopStateTests(unittest.TestCase):
    def card(self):
        card = CategoryCard.__new__(CategoryCard)
        card._selected = card._hovered = False
        card._painted_state = 'normal'
        card.configure = Mock()
        card.text_label = SimpleNamespace(configure=Mock())
        card.count_label = SimpleNamespace(configure=Mock())
        card.winfo_rootx = card.winfo_rooty = lambda: 100
        card.winfo_width = lambda: 172
        card.winfo_height = lambda: 66
        return card

    def test_selected_card_does_not_repaint_for_same_state_or_hover(self):
        card = self.card()
        card.set_selected(False)
        card.configure.assert_not_called()
        card.set_selected(True)
        card.configure.reset_mock()
        card.text_label.configure.reset_mock()
        card.set_selected(True)
        card._enter()
        card._leave()
        card.configure.assert_not_called()
        card.text_label.configure.assert_not_called()
        self.assertTrue(card._selected)

    def test_hover_crossing_card_children_does_not_clear_hover_or_repaint_text(self):
        card = self.card()
        card._enter()
        card._enter()
        card._leave(SimpleNamespace(x_root=120, y_root=125))
        self.assertTrue(card._hovered)
        self.assertEqual(card.configure.call_count, 1)
        card.text_label.configure.assert_not_called()
        card._leave(SimpleNamespace(x_root=600, y_root=125))
        self.assertFalse(card._hovered)
        self.assertEqual(card.configure.call_count, 2)

    def test_pool_reads_selection_once_and_returns_an_independent_list(self):
        item = {'id': 'one', 'category': 'Trap', 'subcategory': 'Dark Piano'}
        category, variation = Mock(return_value='Trap'), Mock(return_value='Dark Piano')
        app = SimpleNamespace(category=SimpleNamespace(get=category), subcategory=SimpleNamespace(get=variation),
                              _library_by_category={'Trap': (item,)},
                              _library_by_variation={('Trap', 'Dark Piano'): (item,)})
        pool = App.pool(app)
        self.assertEqual(pool, [item])
        category.assert_called_once_with()
        variation.assert_called_once_with()
        pool.clear()
        self.assertEqual(App.pool(app), [item])

    def test_local_library_change_refreshes_indexes_even_when_save_conflicts(self):
        old = {'id': 'one', 'name': 'Old', 'category': 'Trap', 'styles': 'Old instrumental', 'tags': []}
        edited = {**old, 'name': 'Edited', 'styles': 'Exact edited instrumental.\n '}
        app = SimpleNamespace(store=SimpleNamespace(library=[old], save=Mock(side_effect=RuntimeError('Other instance changed disk'))),
                              refresh_library=Mock())
        with self.assertRaisesRegex(RuntimeError, 'Other instance'):
            App.apply_library_update(app, [edited])
        self.assertEqual(app.store.library, [edited])
        app.refresh_library.assert_called_once_with()

    def closing_app(self, directory):
        store = SimpleNamespace(_data=directory, library=[{'id': 'local', 'styles': 'Local exact edit.\n '}],
                                settings={'quantity': 7}, history=[{'track_id': '123'}], receipts={'123'},
                                save=Mock(side_effect=RuntimeError('Other instance changed disk')))
        app = SimpleNamespace(worker=SimpleNamespace(thread=SimpleNamespace(is_alive=lambda: False)),
                              store=store, poll=Mock(), logger=Mock(), diagnostics=SimpleNamespace(close=Mock()),
                              destroy=Mock())
        app.preserve_unsaved_state = MethodType(App.preserve_unsaved_state, app)
        return app

    def test_close_conflict_preserves_unique_recovery_without_overwriting_disk(self):
        with tempfile.TemporaryDirectory(prefix='musicfull-close-test-') as temporary:
            directory = Path(temporary)
            target = directory / 'library.json'
            target.write_bytes(b'External revision must survive')
            app = self.closing_app(directory)
            with patch('musicfull.ui.messagebox.showwarning') as warning:
                App.finish_close(app)
            files = list(directory.joinpath('recovery').glob('unsaved-*.json'))
            self.assertEqual(len(files), 1)
            recovered = json.loads(files[0].read_text(encoding='utf-8'))
            for name in ('library', 'settings', 'history'):
                self.assertEqual(recovered[name], getattr(app.store, name))
            self.assertEqual(recovered['receipts'], ['123'])
            self.assertEqual(target.read_bytes(), b'External revision must survive')
            app.diagnostics.close.assert_called_once_with()
            app.destroy.assert_called_once_with()
            warning.assert_called_once()
            self.assertIn(str(files[0]), warning.call_args.args[1])
            second = app.preserve_unsaved_state(RuntimeError('Another save attempt'))
            self.assertNotEqual(second, files[0])

    def test_close_still_destroys_window_when_recovery_and_warning_fail(self):
        with tempfile.TemporaryDirectory(prefix='musicfull-close-test-') as temporary:
            app = self.closing_app(Path(temporary))
            with patch('musicfull.ui.write', side_effect=OSError('Disk unavailable')), \
                    patch('musicfull.ui.messagebox.showwarning', side_effect=RuntimeError('Warning unavailable')):
                App.finish_close(app)
            app.diagnostics.close.assert_called_once_with()
            app.destroy.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()

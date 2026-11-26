"""Check native UI with isolated data; no Musicful generation.

--scale simulates CTk widget scaling, without changing Windows DPI settings.
Requested 4K geometry may be limited by the current screen/window manager.
"""
import argparse
import copy
import hashlib
import logging
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import customtkinter as ctk
import musicfull.storage as storage
import musicfull.tasks as tasks
from musicfull.presentation import SessionTiming


def backend_hashes():
    names = ['musicfull/musicful.py', 'musicfull/tasks.py', 'musicfull/downloads.py',
             'musicfull/browser.py', 'musicfull/storage.py', 'musicful_selectors.json', 'presets.json',
             'prompt_pack_2800.json']
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in names}


def bounds(widget):
    left, top = widget.winfo_rootx(), widget.winfo_rooty()
    return left, top, left + widget.winfo_width(), top + widget.winfo_height()


def assert_within(child, parent, vertical=True):
    left, top, right, bottom = bounds(child)
    outer_left, outer_top, outer_right, outer_bottom = bounds(parent)
    assert left >= outer_left - 2 and right <= outer_right + 2, f'Largura excedida: {child}: {bounds(child)} / {bounds(parent)}'
    if vertical:
        assert top >= outer_top - 2 and bottom <= outer_bottom + 2, f'Altura excedida: {child}'


def assert_separate(widgets):
    rectangles = [bounds(widget) for widget in widgets]
    for index, first in enumerate(rectangles):
        for second in rectangles[index + 1:]:
            overlap_x = min(first[2], second[2]) - max(first[0], second[0])
            overlap_y = min(first[3], second[3]) - max(first[1], second[1])
            assert overlap_x <= 0 or overlap_y <= 0, f'Controles sobrepostos: {first} / {second}'


def wait_for(app, condition, timeout=3):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        app.update()
        time.sleep(0.02)
    assert condition(), 'A interface não alcançou o estado esperado no prazo.'


def check_layout(app, scale):
    sizes = ('960x720', '1400x950', '1920x1080', '3840x2160') if scale == 1 else ('1920x1080', '3840x2160')
    for geometry in sizes:
        app.geometry(geometry)
        app.update()
        print(f'Checando: pedido={geometry}, real={app.winfo_width()}x{app.winfo_height()}, escala={scale:g}x', flush=True)
        app.set_quantity(1000)
        assert app.quantity.get() == '1000'
        assert app.quantity.winfo_width() >= 100 * scale
        assert app.start_button.winfo_width() >= 140 * scale
        for control in (app.start_button, app.connect_button, app.stop_button, app.status):
            assert control.winfo_ismapped(), 'Ações e status devem permanecer acessíveis.'
            assert_within(control, app)
        assert_separate((app.start_button, app.connect_button, app.stop_button))
        assert app.category_columns >= 2
        visible_categories = [card for card in app.category_buttons.values() if card.winfo_ismapped()]
        assert 1 <= len(visible_categories) <= 8
        for control in visible_categories:
            assert_within(control, app.category_grid)
        assert_separate(visible_categories)
        if app.mode_inline:
            header_controls = (*app.style_heading.winfo_children(), app.mode_row, app.category_navigation)
            for control in header_controls:
                assert_within(control, app.style_heading)
            assert_separate(header_controls)
        for card in app.metric_cards:
            assert_within(card, app.metrics_grid)
        assert_separate(app.metric_cards)
        for page, controls in (('Biblioteca de prompts', app.library_actions), ('Histórico', app.history_actions)):
            app.show_page(page)
            app.update()
            for control in controls:
                assert control.winfo_width() >= 100 * scale
                assert_within(control, app.content, vertical=False)
            assert_separate(controls)
        app.show_page('Configurações')
        app.update()
        assert app.brave.get() == app.store.settings.get('brave', '')
        app.show_page('Criar músicas')
        app.update()
        print(f'Layout aprovado: categorias={app.category_columns}, métricas={app.metric_columns}', flush=True)
    app.geometry('1400x950' if scale == 1 else '1920x1080')
    app.update()


def check_editable_prompt_and_timing(app, directory):
    library_before = copy.deepcopy(app.store.library)
    pool_before = copy.deepcopy(app.pool())
    selected = app.selected_prompt()
    text = '  Piano atmosférico, 85 BPM, instrumental.\nTexto exato para 2026.  '
    app.random_each.set(True)
    app.preview.delete('1.0', 'end')
    app.preview.insert('1.0', text)
    app.update()
    assert not app.random_each.get(), 'Editar deve desmarcar sorteio a cada geração.'
    assert app.prompt_count.cget('text') == f'{len(text)} caracteres'
    app.folder.set(directory)
    app.set_quantity(100)
    clock = [100.0]
    app.session_timing = SessionTiming(clock=lambda: clock[0])
    with patch.object(app.worker, 'submit') as submit, patch('musicfull.ui.messagebox.showerror') as error:
        app.start()
        error.assert_not_called()
        submit.assert_called_once()
        command, options = submit.call_args.args
        assert command == 'run' and options['prompt']['styles'] == text
        assert options['prompt'] is not selected
        assert options['pool'] == pool_before and options['random'] is False
        assert app.store.library == library_before, 'Edição da execução não pode regravar biblioteca.'
        assert app.running_music and app.busy
        app.render_metrics({'generated': 72, 'downloaded': 72, 'pending': 28, 'failures': 0, 'target': 100})
        clock[0] += 30
        app.render_metrics({'generated': 74, 'downloaded': 73, 'pending': 27, 'failures': 0, 'target': 100})
        assert app.session_timing.eta is None
        clock[0] += 30
        app.render_metrics({'generated': 74, 'downloaded': 74, 'pending': 26, 'failures': 0, 'target': 100})
        assert app.session_timing.eta == 780
        assert app.elapsed_label.cget('text').endswith('01:00')
        assert app.eta_label.cget('text').endswith('13:00')
        app.set_busy(False)
        assert not app.running_music
        clock[0] += 120
        app.update_clock_labels()
        assert app.session_timing.elapsed == 60
        assert app.session_timing.eta is None
    with patch.object(app.worker, 'submit') as submit:
        app.connect()
        assert submit.call_args.args[0] == 'connect'
        assert app.busy and not app.running_music, 'Conectar não inicia relógio da geração.'
        assert app.session_timing.elapsed == 60
    app.set_busy(False)
    app.preview.delete('1.0', 'end')
    app.preview.insert('1.0', ' \n ')
    app.update()
    with patch.object(app.worker, 'submit') as submit, patch('musicfull.ui.messagebox.showerror') as error:
        app.start()
        submit.assert_not_called()
        error.assert_called_once()
        assert not app.busy and not app.running_music
    app.preview_prompt()
    assert app.preview.get('1.0', 'end-1c') == selected['styles']
    category = next(name for name in app.category_buttons if name != app.category.get())
    app.select_category(category)
    app.draw()
    assert app.selected_prompt()['category'] == category
    assert app.preview.get('1.0', 'end-1c') == app.selected_prompt()['styles']
    assert app.store.library == library_before
    print('Prompt editável, sorteio, biblioteca e elapsed/ETA verificados sem geração.', flush=True)


def check_expanded_catalog(app, directory):
    library_before = copy.deepcopy(app.store.library)
    packed = [p for p in app.store.library if p.get('source') == 'musicfull-studio-v2']
    assert len(packed) == 1900 and len(app.store.library) == len(storage.load_default_library())
    assert len(app.category_buttons) == 21
    assert all(len(p['styles']) <= 170 and len(p['styles'].encode('utf-16-le')) // 2 <= 170 for p in packed)
    for category, variation in [('Natal', 'Christmas Lo-Fi'), ('Halloween', 'Spooky Lo-Fi'),
                                ('Ano Novo', 'Countdown Lo-Fi'), ('Trap', 'Dark Piano'),
                                ('Basquete / NBA', 'Dunk Highlights')]:
        app.select_category(category)
        app.subcategory_menu.set(variation)
        app.refresh_prompt_choices()
        assert len(app.pool()) == 10 and len(app.prompt_map) == 10
        assert all(p['subcategory'] == variation for p in app.pool())
        for _ in range(5):
            app.draw()
            assert app.selected_prompt()['subcategory'] == variation
            assert app.preview.get('1.0', 'end-1c') == app.selected_prompt()['styles']
    app.folder.set(directory)
    app.set_quantity(4)
    app.random_each.set(True)
    with patch.object(app.worker, 'submit') as submit, patch('musicfull.ui.messagebox.showerror') as error:
        app.start()
        error.assert_not_called()
        command, options = submit.call_args.args
        assert command == 'run' and options['random']
        assert len(options['pool']) == 10
        assert all(p['category'] == 'Basquete / NBA' and p['subcategory'] == 'Dunk Highlights'
                   for p in options['pool'])
    app.set_busy(False)
    app.random_each.set(False)
    app.select_category('Lo-Fi')
    assert app.subcategory.get() == 'Todas as variações' and len(app.pool()) == 100
    assert len(app.library_map) == len(storage.load_default_library())
    assert app.store.library == library_before
    print('2.100 prompts, 21 categorias, variações e sorteio filtrado verificados.', flush=True)


def check_history_metrics_and_stop(app, directory):
    app.events.put(('metrics', {'generated': 12, 'downloaded': 7, 'pending': 3, 'failures': 2, 'target': 10}))
    app.poll(schedule=False)
    assert {key: label.cget('text') for key, label in app.metric_values.items()} == {
        'generated': '12', 'downloaded': '7', 'pending': '3', 'failures': '2'}
    assert all(prompt['id'] not in label for label, prompt in app.prompt_map.items())
    app.store.history = [{'file': f'{i}.mp3', 'date': 'teste local', 'track_id': str(i),
                          'path': str(Path(directory) / f'{i}.mp3'), 'category': 'Lo-Fi', 'prompt': 'teste local'}
                         for i in range(1, 1001)]
    app.refresh_history()
    assert app.history_page == 9 and len(app.history_map) == 100
    assert any('1000.mp3' in key for key in app.history_map)
    app.move_history(-100)
    assert app.history_page == 0 and any('1.mp3' in key for key in app.history_map)
    app.move_history(100)
    assert app.history_page == 9
    for i in range(400):
        app.log(f'teste de atividade {i}')
    assert int(app.activity.index('end-1c').split('.')[0]) <= 301
    app.toggle_activity()
    app.update()
    assert app.activity_visible and app.activity.winfo_ismapped()
    app.toggle_activity()
    assert not app.activity_visible
    storage.write(Path(directory) / 'execution.json', {
        'state': 'running', 'folder': str(Path(directory) / 'lofi 1'),
        'quantity': 100, 'saved': app.store.history[:1]})
    app.stop_execution()
    wait_for(app, lambda: not app.busy, timeout=5)
    assert storage.read(Path(directory) / 'execution.json', {})['state'] == 'stopped'
    assert app.start_button.cget('state') == 'normal'
    print('Histórico de 1000 registros, log, atividade e Parar verificados.', flush=True)


def check_status_and_shutdown(app):
    app.set_busy(True)
    assert app.robot_status.cget('text') == 'Em atividade'
    app.set_busy(False)
    waiting_text = app.robot_status.cget('text')
    initial_phase = app.status_bright
    wait_for(app, lambda: app.status_bright != initial_phase, timeout=2)
    assert app.robot_status.cget('text') == waiting_text
    hovered = (app.start_button, app.connect_button, app.stop_button)
    for button in hovered:
        button._on_enter()
        assert button._animation_job is not None
    assert not hasattr(app, 'banner'), 'O painel decorativo foi removido.'
    assert app.session_clock_job is not None
    app.close()
    assert all(getattr(app, name) is None for name in (
        'poll_job', 'status_animation_job', 'session_clock_job', 'maximize_job'))
    assert all(button._animation_job is None for button in hovered)
    assert not app.session_timing.running
    print('Status e cancelamento hover/polling/relógio verificados; sem banner.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scale', type=float, choices=(1.0, 1.5, 2.0), default=1.0)
    args = parser.parse_args()
    original_hashes = backend_hashes()
    ctk.set_widget_scaling(args.scale)
    with tempfile.TemporaryDirectory(prefix='musicfull-design-') as directory:
        storage.DATA = tasks.DATA = Path(directory)
        from musicfull.ui import App
        app = App(start_maximized=False)
        callback_errors = []
        app.report_callback_exception = lambda *error: callback_errors.append(error)
        try:
            check_layout(app, args.scale)
            check_expanded_catalog(app, directory)
            check_editable_prompt_and_timing(app, directory)
            check_history_metrics_and_stop(app, directory)
            check_status_and_shutdown(app)
        finally:
            if not app.closing:
                app.close()
            app.mainloop()
            logging.shutdown()
        assert not callback_errors, f'Callbacks falharam: {callback_errors}'
        assert backend_hashes() == original_hashes, 'Verificação não pode modificar backend.'
        print('Backend preservado: hashes SHA-256 idênticos antes/depois.', flush=True)


if __name__ == '__main__':
    main()

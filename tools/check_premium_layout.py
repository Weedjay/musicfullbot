"""Exercise the premium desktop layout with temporary data and no generation.

Widget scales simulate CTk scaling, not a physical monitor or Windows DPI.
Geometry requests are recorded alongside the actual screen-limited sizes.
"""
import argparse
import copy
import ctypes
import hashlib
import json
import logging
import sys
import tempfile
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import customtkinter as ctk
import musicfull.storage as storage
import musicfull.tasks as tasks
import musicfull.musicful as musicful
import musicfull.paths as paths
from musicfull.widgets import SearchableOptionMenu
from musicfull.presentation import SessionTiming


def backend_hashes():
    names = ('musicfull/browser.py', 'musicfull/downloads.py', 'musicfull/musicful.py',
             'musicfull/tasks.py', 'musicfull/storage.py', 'musicfull/presentation.py',
             'musicful_selectors.json', 'presets.json', 'prompt_pack_2800.json')
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in names}


def bounds(widget):
    left, top = widget.winfo_rootx(), widget.winfo_rooty()
    return left, top, left + widget.winfo_width(), top + widget.winfo_height()


def within(child, parent):
    left, top, right, bottom = bounds(child)
    outer_left, outer_top, outer_right, outer_bottom = bounds(parent)
    assert left >= outer_left - 2 and right <= outer_right + 2, (str(child), bounds(child), bounds(parent))
    assert top >= outer_top - 2 and bottom <= outer_bottom + 2, (str(child), bounds(child), bounds(parent))


def separate(widgets):
    rectangles = [bounds(widget) for widget in widgets]
    for index, first in enumerate(rectangles):
        for second in rectangles[index + 1:]:
            overlap_x = min(first[2], second[2]) - max(first[0], second[0])
            overlap_y = min(first[3], second[3]) - max(first[1], second[1])
            assert overlap_x <= 0 or overlap_y <= 0, ('Controles sobrepostos', first, second)


def wait_for(app, condition, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        try:
            app.update()
        except tk.TclError:
            if condition():
                return
            raise
        time.sleep(0.02)
    assert condition(), 'A interface não alcançou o estado esperado.'


def descendant(child, ancestor):
    while child is not None:
        if child is ancestor:
            return True
        child = getattr(child, 'master', None)
    return False


def check_native_chrome(app, result):
    chrome = app.titlebar
    assert type(chrome).__name__ == 'DesktopChrome'
    assert 'MusicFull' in app.title()
    assert chrome.winfo_ismapped()
    buttons = (chrome.minimize_button, chrome.maximize_button, chrome.close_button)
    for button in buttons:
        assert button.winfo_ismapped() and button.cget('command')
        within(button, chrome)
    separate(buttons)
    if hasattr(chrome, '_logo_frames'):
        wait_for(app, lambda: chrome._surface_image is not None)
        phase = chrome._glow_step
        before = chrome.icon_label.cget('image')
        wait_for(app, lambda: chrome._glow_step != phase, timeout=2)
        assert chrome.icon_label.cget('image') is not before, 'O brilho não avançou na interface.'
        for button in buttons:
            base = button._resolved_base()
            button._on_enter()
            wait_for(app, lambda: button._animation_job is None)
            assert button.winfo_rgb(button._display_color) != button.winfo_rgb(base), 'O hover não mudou suavemente o preenchimento.'
            button._on_leave()
            wait_for(app, lambda: button._animation_job is None)
            assert button.winfo_rgb(button._display_color) == button.winfo_rgb(base)
        result['neon_titlebar'] = {'logo_animation_advanced': True, 'hover_transitions': 3,
                                  'surface_rendered': True, 'native_content': True}
    assert not app.overrideredirect(), 'A janela deve manter resize/taskbar nativos.'
    if sys.platform == 'win32':
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        user32.GetAncestor.restype = wintypes.HWND
        handle = user32.GetAncestor(app.winfo_id(), 2)
        get_style = user32.GetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user32.GetWindowLongW
        get_style.argtypes = (wintypes.HWND, ctypes.c_int)
        get_style.restype = ctypes.c_ssize_t
        wait_for(app, lambda: not get_style(handle, -16) & 0x00C00000)
        style = get_style(handle, -16)
        assert not style & 0x00C00000, 'A barra de título nativa continua visível.'
        for flag in (0x00040000, 0x00020000, 0x00010000, 0x00080000):
            assert style & flag, ('Flag nativa de janela ausente', hex(flag))
    chrome.minimize_button.invoke()
    wait_for(app, lambda: app.state() == 'iconic')
    app.deiconify()
    app.state('normal')
    wait_for(app, lambda: app.state() == 'normal')
    app.update()
    normal_before = (app.winfo_x(), app.winfo_y(), app.winfo_width(), app.winfo_height())
    chrome.maximize_button.invoke()
    wait_for(app, lambda: chrome.is_maximized and app.state() == 'zoomed')
    app.update()
    if hasattr(chrome, '_control_images'):
        assert chrome.maximize_button.cget('image') is chrome._control_images['restore']
    if sys.platform == 'win32':
        class MonitorInfo(ctypes.Structure):
            _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT),
                        ('work', wintypes.RECT), ('flags', wintypes.DWORD)]

        user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        user32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        user32.GetClientRect.restype = wintypes.BOOL
        user32.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
        user32.ClientToScreen.restype = wintypes.BOOL
        user32.IsZoomed.argtypes = (wintypes.HWND,)
        user32.IsZoomed.restype = wintypes.BOOL
        assert user32.IsZoomed(handle), 'O clamp perdeu o estado maximizado nativo.'
        monitor = MonitorInfo()
        monitor.size = ctypes.sizeof(monitor)
        assert user32.GetMonitorInfoW(user32.MonitorFromWindow(handle, 2), ctypes.byref(monitor))
        client = wintypes.RECT()
        assert user32.GetClientRect(handle, ctypes.byref(client))
        origin, end = wintypes.POINT(client.left, client.top), wintypes.POINT(client.right, client.bottom)
        assert user32.ClientToScreen(handle, ctypes.byref(origin))
        assert user32.ClientToScreen(handle, ctypes.byref(end))
        work = [monitor.work.left, monitor.work.top, monitor.work.right, monitor.work.bottom]
        rectangles = {'maximized_client_rect': [origin.x, origin.y, end.x, end.y],
                      'maximized_titlebar_rect': list(bounds(chrome)),
                      'maximized_close_button_rect': list(bounds(chrome.close_button))}
        result.update(monitor_work_area=work, native_is_zoomed=True, **rectangles)
        assert rectangles['maximized_client_rect'] == work, (
            'A área visível deve preencher a área útil sem expor a janela atrás', rectangles, work)
        canvas = app.create._parent_canvas
        canvas.yview_moveto(0)
        app.update()
        result['maximized_creation_view'] = {
            'canvas': list(bounds(canvas)), 'style': list(bounds(app.style_panel)),
            'settings': list(bounds(app.creation_settings)), 'activity': list(bounds(app.activity_panel)),
            'banner_removed': not hasattr(app, 'banner'),
            'scroll_fraction': list(canvas.yview()),
        }
        logical_width = app.content._reverse_widget_scaling(app.winfo_width())
        logical_height = app.content._reverse_widget_scaling(app.winfo_height())
        if logical_width >= 1200 and logical_height >= 800:
            for panel in (app.style_panel, app.creation_settings, app.activity_panel):
                within(panel, canvas)
            result['maximized_creation_view']['entire_form_visible'] = True
        for name, rectangle in rectangles.items():
            left, top, right, bottom = rectangle
            assert left >= work[0] - 6 and top >= work[1] - 6, (name, rectangle, work)
            assert right <= work[2] + 6 and bottom <= work[3] + 6, (name, rectangle, work)
    chrome.maximize_button.invoke()
    wait_for(app, lambda: not chrome.is_maximized and app.state() == 'normal')
    app.update()
    if hasattr(chrome, '_control_images'):
        assert chrome.maximize_button.cget('image') is chrome._control_images['maximize']
    normal_after = (app.winfo_x(), app.winfo_y(), app.winfo_width(), app.winfo_height())
    assert all(abs(before - after) <= 4 for before, after in zip(normal_before, normal_after)), (
        'Restaurar alterou a geometria normal', normal_before, normal_after)
    result.update(normal_geometry_before=list(normal_before), normal_geometry_after=list(normal_after),
                  restore_geometry_preserved=True)


def check_native_drag(app, result):
    """Exercise caption dispatch without moving the desktop pointer or using hooks."""
    if sys.platform != 'win32':
        result['native_drag'] = {'skipped': 'Windows only'}
        return
    from ctypes import wintypes
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    user.GetAncestor.restype = wintypes.HWND
    user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user.PostMessageW.restype = wintypes.BOOL
    bound_user = ctypes.windll.user32
    native_post = bound_user.PostMessageW
    native_post.argtypes = user.PostMessageW.argtypes
    native_post.restype = wintypes.BOOL
    handle = user.GetAncestor(app.winfo_id(), 2)
    assert handle
    original_geometry = app.geometry()
    errors = []
    rounds = []
    try:
        for number in range(3):
            targets = (app.titlebar.caption._label, app.titlebar.icon_label._label, app.titlebar.surface)
            target = targets[number]
            local_x = target.winfo_width() // 2 if number == 2 else 15
            local_y = target.winfo_height() // 2 if number == 2 else 10
            x = target.winfo_rootx() + local_x
            y = target.winfo_rooty() + local_y
            point = ((y & 0xFFFF) << 16) | (x & 0xFFFF)

            def cancel_move():
                # This helper never touches Tk. Cancel the native move loop even
                # if it starts after the first queued cancellation message.
                for _ in range(3):
                    time.sleep(0.10)
                    for message, wparam, lparam in ((0x001F, 0, 0), (0x0202, 0, 0), (0x00A2, 2, point)):
                        if not user.PostMessageW(handle, message, wparam, lparam):
                            errors.append((message, ctypes.get_last_error()))

            helper = threading.Thread(target=cancel_move, daemon=True)
            helper.start()
            started = time.monotonic()
            # CTkLabel.bind targets its native label/canvas, not the wrapper
            # frame. Verify the actual command reached the real native API.
            with patch.object(bound_user, 'PostMessageW', wraps=native_post) as posted:
                target.event_generate('<ButtonPress-1>', x=local_x, y=local_y, rootx=x, rooty=y,
                                      time=10000 + number * 2000)
                app.update()
                posted.assert_called_once_with(handle, 0x00A1, 2, point)
            helper.join(timeout=2)
            assert not helper.is_alive() and not errors, ('Cancelamento do drag falhou', errors)
            target.event_generate('<ButtonRelease-1>', x=local_x, y=local_y, rootx=x, rooty=y,
                                  time=10001 + number * 2000)
            app.update()
            assert app.worker.thread.is_alive() and not app.closing
            rounds.append({'round': number + 1, 'seconds': round(time.monotonic() - started, 3),
                           'native_post_verified': True, 'surface': ('caption', 'logo', 'waves')[number]})
        before = (app.winfo_x(), app.winfo_y())
        app.geometry(f'+{before[0] + 12}+{before[1] + 12}')
        app.update()
        after = (app.winfo_x(), app.winfo_y())
        assert after != before, 'A janela não respondeu ao movimento programático.'
        result['native_drag'] = {'rounds': rounds, 'before': list(before), 'after': list(after),
                                 'cancel_mode': True, 'pointer_moved': False}
    finally:
        app.geometry(original_geometry)
        app.update()


def check_visible_cards(app):
    visible = {name: card for name, card in app.category_buttons.items() if card.winfo_ismapped()}
    assert 1 <= len(visible) <= 8, ('Faixa de categorias não paginada', len(visible))
    separate(list(visible.values()))
    for name, card in visible.items():
        within(card, app.category_grid)
        assert 60 <= card._reverse_widget_scaling(card.winfo_height()) <= 70, (name, card.winfo_height())
        if hasattr(card, 'image_label') and hasattr(card, 'text_label'):
            assert card.image_label.cget('image') is not None, name
            assert bounds(card.image_label)[2] <= bounds(card.text_label)[0] + 2, name
            within(card.image_label, card)
            within(card.text_label, card)
            if hasattr(card, 'count_label'):
                within(card.count_label, card)
                assert bounds(card.text_label)[3] <= bounds(card.count_label)[1] + 2, name
        else:
            assert card.cget('image') is not None and card.cget('compound') == 'top', name
    return set(visible)


def check_category_pages(app):
    for category, query in (('Miami / GTA VI', 'miami'), ('Meditação', 'meditacao'),
                            ('Frequências / Ambient', 'frequencias'), ('Jesus / Adoração', 'jesus')):
        app.category_menu._open_dropdown_menu()
        app.update()
        app.category_menu._search_entry.insert(0, query)
        app.category_menu._filter_options()
        assert app.category_menu._option_list.size() == 1
        app.category_menu._search_entry.event_generate('<Return>')
        app.update()
        assert app.category.get() == category and app.category_buttons[category].winfo_ismapped()
        assert app.category_menu._popup is None
    app.move_category_page(-1000)
    app.update()
    seen = set()
    for _ in range(len(app.category_buttons) + 1):
        seen.update(check_visible_cards(app))
        if app.category_next.cget('state') == 'disabled':
            break
        previous_page = app.category_page
        app.category_next.invoke()
        app.update()
        assert app.category_page != previous_page, 'Avançar não mudou a página de categorias.'
    assert seen == set(app.category_buttons), ('Categorias inacessíveis', set(app.category_buttons) - seen)
    app.category_previous.invoke()
    app.update()
    for name in app.category_buttons:
        app.select_category(name)
        app.update()
        assert app.category_buttons[name].winfo_ismapped(), ('Seleção não revelou a categoria', name)
        app.category_buttons[name].invoke()
        assert app.selected_prompt()['category'] == name
    return len(seen)


def check_layout(app, scale, result):
    assert len(app.store.library) == len(storage.load_default_library()) and len(app.category_buttons) == 21
    geometries = ('960x720', '1280x800', '1600x1000', '1920x1080') if scale == 1 else ('1280x800', '1920x1080')
    result['geometries'] = []
    for requested in geometries:
        app.geometry(requested)
        app.update()
        app.show_page('Criar músicas')
        app.update()
        within(app.titlebar, app)
        for control in (app.sidebar_status_card, app.robot_status, app.status_dot, *app.nav_buttons.values()):
            assert control.winfo_ismapped()
            within(control, app.sidebar)
            within(control, app)
        app.set_busy(True)
        app.update()
        within(app.robot_status, app.sidebar_status_card)
        app.set_busy(False)
        controls = (app.connect_button, app.start_button, app.stop_button, app.status)
        for control in controls:
            assert control.winfo_ismapped()
            within(control, app)
            assert not any(descendant(control, page) for page in app.pages.values()), 'Ação fixa dentro da rolagem.'
        separate(controls[:3])
        fixed_positions = [bounds(control) for control in controls]
        app.create._parent_canvas.yview_moveto(1)
        app.update()
        assert [bounds(control) for control in controls] == fixed_positions
        app.create._parent_canvas.yview_moveto(0)
        app.update()
        reached = check_category_pages(app)
        for page in app.pages:
            app.show_page(page)
            app.update()
            assert all(control.winfo_ismapped() for control in controls)
        app.show_page('Criar músicas')
        app.update()
        result['geometries'].append({'requested': requested,
                                     'actual': [app.winfo_width(), app.winfo_height()],
                                     'category_columns': app.category_columns,
                                     'categories_reached': reached})
    original = app.store.library
    try:
        app.store.library = original + [{'id': 'premium-check-category', 'name': 'Temporary extra category',
                                         'category': 'Categoria adicional de teste',
                                         'styles': 'Temporary instrumental category check.', 'tags': [], 'favorite': False}]
        app.refresh_library()
        app.update()
        assert len(app.category_buttons) == 22
        assert check_category_pages(app) == 22
    finally:
        app.store.library = original
        app.refresh_library()
        app.update()
        assert app.category_buttons[app.category.get()].winfo_ismapped(), 'Remover uma categoria ocultou a seleção substituta.'


def check_prompt_behavior(app, directory):
    library_before = copy.deepcopy(app.store.library)
    packed = [item for item in app.store.library if item.get('source') == 'musicfull-studio-v2']
    assert len(packed) == 1900 and len(app.library_map) == len(storage.load_default_library())
    assert all(len(item['styles'].encode('utf-16-le')) // 2 <= 170 for item in packed)
    for category in ('Miami / GTA VI', 'Relaxamento', 'Frequências / Ambient', 'Yoga', 'Meditação', 'Jesus / Adoração', 'GYM / Motivação', 'Funny / Comedy'):
        app.select_category(category)
        app.update()
        assert len(app.pool()) == 100
        assert bool(app.frequency_hint.winfo_ismapped()) == (category == 'Frequências / Ambient')
        app.draw()
        assert app.preview.get('1.0', 'end-1c') == app.selected_prompt()['styles']
    chosen = next(item for item in packed if item['category'] == 'Trap')
    app.select_category(chosen['category'])
    app.subcategory_menu.set(chosen['subcategory'])
    app.refresh_prompt_choices()
    expected = [item for item in packed if item['category'] == chosen['category']
                and item['subcategory'] == chosen['subcategory']]
    assert app.pool() == expected and len(app.prompt_map) == len(expected) == 10
    for _ in range(5):
        app.draw()
        assert app.selected_prompt() in expected
        assert app.preview.get('1.0', 'end-1c') == app.selected_prompt()['styles']
    text = '  Texto instrumental exato, 2026.\nEspaços preservados.  '
    app.random_each.set(True)
    app.preview.delete('1.0', 'end')
    app.preview.insert('1.0', text)
    app.update()
    assert not app.random_each.get()
    app.folder.set(directory)
    app.set_quantity(3)
    with patch.object(app.worker, 'submit') as submit, patch('musicfull.ui.messagebox.showerror') as error:
        app.start()
        error.assert_not_called()
        command, options = submit.call_args.args
        assert command == 'run' and options['prompt']['styles'] == text
        assert options['pool'] == expected and not options['random']
        assert options['prompt'] is not app.selected_prompt()
    app.set_busy(False)
    app.random_each.set(True)
    app.random_mode_changed()
    with patch.object(app.worker, 'submit') as submit, patch('musicfull.ui.messagebox.showerror') as error:
        app.start()
        error.assert_not_called()
        _, options = submit.call_args.args
        assert options['random'] and options['pool'] == expected
    app.set_busy(False)
    app.random_each.set(False)
    assert app.store.library == library_before


def check_compact_picker(app, scale, result):
    host = ctk.CTkToplevel(app)
    host.geometry('1280x650')
    variable = ctk.StringVar(value='Opção inicial')
    selected = []
    values = ['Opção inicial', 'Ação com acento'] + list(app.library_map)
    menu = SearchableOptionMenu(host, width=1200, values=values, variable=variable, command=selected.append)
    menu.pack(fill='x', padx=10, pady=10)
    try:
        app.update()
        anchor_width = menu._reverse_widget_scaling(menu.winfo_width())
        assert anchor_width > 560, 'O anchor do teste deve ser largo.'
        menu._open_dropdown_menu()
        app.update()
        popup = menu._popup
        assert popup is not None
        popup_width = menu._reverse_widget_scaling(popup.winfo_width())
        assert popup_width <= 560, ('Popup largo demais', popup_width, scale)
        left, top, right, bottom = bounds(popup)
        screen_left, screen_top = popup.winfo_vrootx(), popup.winfo_vrooty()
        assert left >= screen_left and right <= screen_left + popup.winfo_vrootwidth()
        assert top >= screen_top and bottom <= screen_top + popup.winfo_vrootheight()
        assert menu.get() == variable.get() == 'Opção inicial' and not selected
        menu._search_entry.insert(0, 'acao acento')
        menu._filter_options()
        assert menu._filtered_values == ['Ação com acento'] and not selected
        menu._accept_popup_selection()
        assert selected == ['Ação com acento'] and variable.get() == 'Ação com acento'
        assert menu._popup is None
        menu._open_dropdown_menu()
        menu._search_entry.insert(0, 'zzzz_no_such_prompt_zzzz')
        menu._filter_options()
        assert menu._filtered_values == []
        menu._accept_popup_selection()
        assert selected == ['Ação com acento']
        menu.configure(state='disabled')
        assert menu._popup is None
        menu.configure(state='normal', values=['Replacement label'])
        menu.set('Replacement label')
        assert menu.get() == variable.get() == 'Replacement label'
        menu._open_dropdown_menu()
        app.update()
        assert menu._filtered_values == ['Replacement label']
        menu.destroy()
        assert menu._popup is None
        result['picker'] = {'anchor_logical_width': anchor_width,
                            'popup_logical_width': popup_width, 'options': len(values)}
    finally:
        menu.close_dropdown()
        host.destroy()


def check_session_reflow(app, result):
    """Resize across the compact threshold without replaying restored receipts."""
    previous_geometry = app.geometry()
    previous_minimum = (app._min_width, app._min_height)
    previous_maximum = (app._max_width, app._max_height)
    native_maximum = tk.Tk.maxsize(app)
    previous_timing = app.session_timing
    clock = [1000.0]
    timing = app.session_timing = SessionTiming(clock=lambda: clock[0])
    timing.start()
    app.running_music = True
    app.set_busy(True)
    app.render_metrics({'generated': 72, 'downloaded': 72, 'pending': 28, 'failures': 3, 'target': 100})
    clock[0] += 60
    expected_metrics = {'generated': 76, 'downloaded': 74, 'pending': 26, 'failures': 3, 'target': 100}
    app.render_metrics(expected_metrics)
    app.progress.set(0.74)
    app.progress_percent.configure(text='74%')
    app.download_count.configure(text='74 de 100 músicas baixadas')
    result['session_reflow'] = []
    try:
        # A small monitor cannot show 640 logical pixels at every widget scale.
        # Allow this isolated test window to extend beyond the physical screen;
        # it verifies presentation reconstruction, not monitor compatibility.
        app.minsize(960, 300)
        app.maxsize(6000, 6000)
        with patch.object(timing, 'observe', wraps=timing.observe) as observe:
            for logical_height in (640, 440, 640, 440):
                physical_height = app.content._apply_widget_scaling(logical_height)
                request_height = round(app._reverse_window_scaling(physical_height))
                app.geometry(f'1280x{request_height}')
                app.update()
                effective_height = app.content._reverse_widget_scaling(app.winfo_height())
                expected_scroll = logical_height < 500
                assert (effective_height < 500) == expected_scroll, ('Resize não cruzou o limiar', effective_height)
                assert app.session_in_scroll == expected_scroll
                assert app.session_panel.master is (app.create if expected_scroll else app.content)
                assert app.session_timing is timing and timing.running and app.running_music
                assert timing._baseline == 72 and timing.downloaded == 74 and timing.target == 100
                assert timing.elapsed == 60 and timing.eta == 780
                assert app.latest_metrics == expected_metrics
                assert {key: label.cget('text') for key, label in app.metric_values.items()} == {
                    'generated': '76', 'downloaded': '74', 'pending': '26', 'failures': '3'}
                assert abs(app.progress.get() - 0.74) < 0.00001
                assert app.progress_percent.cget('text') == '74%'
                assert app.download_count.cget('text') == '74 de 100 músicas baixadas'
                assert app.elapsed_label.cget('text').endswith('01:00')
                assert app.eta_label.cget('text').endswith('13:00')
                observe.assert_not_called()
                if expected_scroll:
                    app.show_page('Criar músicas')
                    app.create._parent_canvas.yview_moveto(1)
                    app.update()
                    within(app.session_panel, app.create._parent_canvas)
                result['session_reflow'].append({'actual': [app.winfo_width(), app.winfo_height()],
                                                  'effective_logical_height': effective_height,
                                                  'session_in_scroll': expected_scroll,
                                                  'restored_baseline': timing._baseline,
                                                  'elapsed_seconds': timing.elapsed, 'eta_seconds': timing.eta})
            observe.assert_not_called()
    finally:
        app.running_music = False
        app.session_timing = previous_timing
        app.set_busy(False)
        app.minsize(*previous_minimum)
        app.maxsize(*previous_maximum)
        tk.Tk.maxsize(app, *native_maximum)
        app.geometry(previous_geometry)
        app.update()


def check_shutdown(app):
    hovered = (app.connect_button, app.start_button, app.stop_button)
    for button in hovered:
        button._on_enter()
    assert not hasattr(app, 'banner')
    app.category_menu._open_dropdown_menu()
    app.update()
    assert app.category_menu._popup is not None
    with patch.object(app, 'destroy', wraps=app.destroy) as destroyed:
        app.titlebar.close_button.invoke()
        assert app.closing
        assert all(getattr(app, name) is None for name in
                   ('poll_job', 'status_animation_job', 'session_clock_job', 'maximize_job'))
        assert all(button._animation_job is None for button in hovered)
        assert app.titlebar._native_job is None and app.titlebar._workarea_job is None
        assert app.titlebar._glow_job is None and app.titlebar._redraw_job is None
        timed_out = []

        def timeout():
            timed_out.append(True)
            app.quit()

        watchdog = app.after(15000, timeout)
        try:
            # Match normal desktop shutdown: mainloop exits as soon as Tk is
            # destroyed; update() can drain deleted CTk callbacks after that.
            app.mainloop()
        finally:
            try:
                app.after_cancel(watchdog)
            except tk.TclError:
                pass
        assert not timed_out and destroyed.called, 'O fechamento não encerrou a janela no prazo.'
    assert not app.worker.thread.is_alive()
    assert app.prompt_menu._popup is None
    assert app.category_menu._popup is None
    assert not app.session_timing.running


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scale', type=float, choices=(1.0, 1.5, 2.0), default=1.0)
    parser.add_argument('--report', type=Path)
    parser.add_argument('--trace-stalls', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--drag-only', action='store_true', help='Run the native drag regression in an isolated process.')
    mode.add_argument('--chrome-only', action='store_true', help='Run native maximize/restore and shutdown checks only.')
    args = parser.parse_args()
    if args.trace_stalls:
        import faulthandler
        faulthandler.dump_traceback_later(20, repeat=True)
    result = {'success': False, 'widget_scale': args.scale, 'real_generation': False,
              'isolated_data': True, 'checks': []}
    baseline = backend_hashes()
    ctk.set_widget_scaling(args.scale)
    app = None
    callback_errors = []
    started = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix='musicfull-premium-') as directory, \
                patch.object(paths, 'documents_directory', side_effect=lambda: Path(directory) / 'Documents'):
            storage.DATA = tasks.DATA = musicful.DATA = Path(directory)
            import musicfull.ui as ui
            ui.DATA = Path(directory)
            from musicfull.ui import App
            app = App(start_maximized=False)
            assert app.folder.get() == str(Path(directory) / 'Documents/MusicFull Bot/songs')
            app.report_callback_exception = lambda *error: callback_errors.append(''.join(traceback.format_exception(*error)))
            app.update()
            try:
                checks = (
                    ('native_chrome', lambda: check_native_chrome(app, result)),
                    ('responsive_layout_and_22_categories', lambda: check_layout(app, args.scale, result)),
                    ('catalog_and_exact_prompt', lambda: check_prompt_behavior(app, directory)),
                    ('compact_searchable_picker', lambda: check_compact_picker(app, args.scale, result)),
                    ('session_resize_preserves_restored_baseline', lambda: check_session_reflow(app, result)),
                    ('chrome_close_and_timer_shutdown', lambda: check_shutdown(app)),
                )
                if args.drag_only:
                    checks = (('native_drag_cancel_and_move', lambda: check_native_drag(app, result)),
                              ('chrome_close_and_timer_shutdown', lambda: check_shutdown(app)))
                elif args.chrome_only:
                    checks = (('native_chrome', lambda: check_native_chrome(app, result)),
                              ('chrome_close_and_timer_shutdown', lambda: check_shutdown(app)))
                for name, check in checks:
                    check()
                    result['checks'].append(name)
                    print(f'OK: {name}', flush=True)
            finally:
                if not app.closing:
                    app.close()
                if app.worker.thread.is_alive():
                    wait_for(app, lambda: not app.worker.thread.is_alive(), timeout=15)
                try:
                    if app.winfo_exists():
                        app.finish_close()
                except tk.TclError:
                    pass
                logging.shutdown()
            assert not callback_errors, callback_errors
            assert backend_hashes() == baseline, 'Arquivos do backend foram alterados durante a verificação.'
            result.update(success=True, backend_preserved=True, library_prompts=len(app.store.library),
                          categories=len(app.category_buttons), callback_errors=callback_errors)
    except Exception as error:
        result.update(error=str(error), traceback=traceback.format_exc(), callback_errors=callback_errors,
                      backend_preserved=backend_hashes() == baseline)
        print(result['traceback'], file=sys.stderr)
    finally:
        logging.shutdown()
        result['duration_seconds'] = round(time.monotonic() - started, 3)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in result.items() if key != 'traceback'}, ensure_ascii=False), flush=True)
    return 0 if result['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

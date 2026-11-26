"""Check the Diagnostic page using temporary data and synthetic errors only.

No Musicful connection, generation, credentials or real clipboard changes.
--scale simulates CTk widget scaling, without changing Windows DPI settings.
The result describes only the local OS; it does not certify Windows 11 or 4K.
"""
import argparse
import json
import logging
import platform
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


INFO = 'DIAG_INFO_FIXTURE_7409'
WARNING = 'DIAG_WARNING_FIXTURE_7411'
ERROR = 'DIAG_ERROR_FIXTURE_7421'
TK_ERROR = 'DIAG_TK_FIXTURE_7431'
EXPECTED = 'Simple ativo; checked=true; aria-checked=true'
OBSERVED = 'Custom ativo; checked=false; aria-checked=false'


def visible_text(app):
    app.refresh_diagnostics(force=True)
    app.update()
    return app.diagnostic_text.get('1.0', 'end-1c')


def filter_view(app, level='Todos', query=''):
    app.diagnostic_level.set(level)
    app.diagnostic_search.delete(0, 'end')
    app.diagnostic_search.insert(0, query)
    return visible_text(app)


def assert_within(child, parent):
    left, top = child.winfo_rootx(), child.winfo_rooty()
    right, bottom = left + child.winfo_width(), top + child.winfo_height()
    outer_left, outer_top = parent.winfo_rootx(), parent.winfo_rooty()
    outer_right = outer_left + parent.winfo_width()
    outer_bottom = outer_top + parent.winfo_height()
    assert left >= outer_left - 2 and right <= outer_right + 2, 'Navegação excede largura da sidebar.'
    assert top >= outer_top - 2 and bottom <= outer_bottom + 2, 'Navegação excede altura da sidebar.'


def check_navigation(app, scale):
    expected = ('Criar músicas', 'Biblioteca de prompts', 'Histórico', 'Configurações', 'Diagnóstico')
    assert set(app.pages) == set(expected)
    assert app.diagnostic_tab is app.pages['Diagnóstico']
    assert len(app.store.library) == len(storage.load_default_library())
    library_before = json.dumps(app.store.library, ensure_ascii=False, sort_keys=True)
    geometries = ('960x720', '1400x950') if scale == 1 else ('1920x1080',)
    sizes = []
    for geometry in geometries:
        app.geometry(geometry)
        app.update()
        sizes.append([app.winfo_width(), app.winfo_height()])
        for name in expected:
            app.show_page(name)
            app.update()
            assert app.current_page == name
            assert app.pages[name].winfo_ismapped()
            for control in app.nav_buttons.values():
                assert control.winfo_ismapped()
                assert_within(control, app.sidebar)
    assert json.dumps(app.store.library, ensure_ascii=False, sort_keys=True) == library_before
    app.show_page('Diagnóstico')
    app.update()
    return sizes


def check_logs_and_filters(app):
    logger = logging.getLogger('musicfull')
    revision_before = app.diagnostics.revision
    logger.info(INFO)
    logger.warning(WARNING)
    try:
        raise RuntimeError('Instrumental não confirmado na fixture local')
    except RuntimeError:
        logger.exception(ERROR, extra={'details': {'expected': EXPECTED, 'observed': OBSERVED}})
    assert app.diagnostics.revision > revision_before
    text = filter_view(app)
    assert all(marker in text for marker in (INFO, WARNING, ERROR))
    assert 'Traceback' in text
    assert EXPECTED in text and OBSERVED in text
    assert any(label in text for label in ('INFO', 'Informação', 'INFORMAÇÃO'))
    assert any(label in text for label in ('ERROR', 'Erro', 'ERRO'))

    errors = filter_view(app, 'Somente erros')
    assert ERROR in errors and INFO not in errors and WARNING not in errors
    warnings = filter_view(app, 'Avisos e erros')
    assert ERROR in warnings and WARNING in warnings and INFO not in warnings
    search = filter_view(app, 'Todos', ERROR)
    assert ERROR in search and INFO not in search and WARNING not in search
    detail_search = filter_view(app, 'Todos', 'aria-checked=false')
    assert ERROR in detail_search and INFO not in detail_search
    empty = filter_view(app, 'Todos', 'DIAG_NO_MATCH_9999')
    assert all(marker not in empty for marker in (INFO, WARNING, ERROR))
    filter_view(app)


def check_tk_callback(app):
    def broken_callback():
        raise ValueError(TK_ERROR)

    app.after(0, broken_callback)
    app.update()
    text = visible_text(app)
    assert TK_ERROR in text, 'Tk callback exceptions must reach the Diagnostic journal.'
    assert 'ValueError' in text
    assert 'broken_callback' in text


def check_export_and_clipboard(app, data_directory, report_directory):
    sensitive = {
        'cookie': 'PRIVATE_COOKIE_9E17',
        'token': 'PRIVATE_ACCESS_TOKEN_C482',
        'authorization': 'Bearer PRIVATE_AUTHORIZATION_165A',
        'user_path': str(Path.home() / 'PrivateDiagnosticFixture' / 'browser-profile' / 'Cookies'),
        'other_home': r'C:\Users\PrivateDiagnosticFixture\browser-profile\Cookies',
    }
    logging.getLogger('musicfull').error(
        'DIAG_PRIVACY_FIXTURE',
        extra={'details': {'cookies': sensitive['cookie'], 'access_token': sensitive['token'],
                           'Authorization': sensitive['authorization'], 'path': sensitive['user_path'],
                           'profile': sensitive['other_home']}})
    requested = report_directory / 'diagnostico-teste.txt'
    requested.parent.mkdir(parents=True, exist_ok=True)
    exported = app.export_diagnostic_report(path=requested)
    assert exported is not None
    exported = Path(exported)
    assert exported.is_file() and exported.suffix.casefold() == '.txt'
    assert not exported.is_relative_to(data_directory)
    text = exported.read_text(encoding='utf-8-sig')
    assert ERROR in text and TK_ERROR in text and 'Traceback' in text
    assert EXPECTED in text and OBSERVED in text
    for name, value in sensitive.items():
        assert value not in text, f'Export exposed a private fixture: {name}'
    assert str(Path.home()) not in text, 'Export must hide the current home path too.'

    with patch.object(app, 'clipboard_clear') as clear, patch.object(app, 'clipboard_append') as append:
        app.copy_diagnostic_report()
        clear.assert_called_once_with()
        append.assert_called_once()
        copied = append.call_args.args[0]
        assert isinstance(copied, str) and ERROR in copied and TK_ERROR in copied
        for name, value in sensitive.items():
            assert value not in copied, f'Copy exposed a private fixture: {name}'
    return exported.name


def close_and_check(app):
    app.close()
    deadline = time.monotonic() + 10
    while app.worker.thread.is_alive() and time.monotonic() < deadline:
        app.update()
        time.sleep(0.02)
    assert not app.worker.thread.is_alive(), 'Worker did not close in time.'
    app.mainloop()
    for name in ('poll_job', 'status_animation_job', 'session_clock_job', 'maximize_job'):
        assert getattr(app, name) is None, f'{name} was not cancelled.'
    assert not hasattr(app, 'banner')
    assert not app.session_timing.running
    for name, value in vars(app).items():
        if 'diagnostic' in name and name.endswith('_job'):
            assert value is None, f'{name} was not cancelled.'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scale', type=float, choices=(1.0, 1.5, 2.0), default=1.0)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    ctk.set_widget_scaling(args.scale)
    result = {'success': False, 'scale': args.scale,
              'local_os': {'system': platform.system(), 'release': platform.release(),
                           'version': platform.version(), 'machine': platform.machine()},
              'live_musicful_test': False, 'real_clipboard_changed': False,
              'windows_11_certified': False, 'real_4k_test': False}
    with tempfile.TemporaryDirectory(prefix='musicfull-diagnostics-check-') as temporary:
        root = Path(temporary)
        data = root / 'data'
        data.mkdir()
        storage.DATA = tasks.DATA = data
        from musicfull.diagnostics import DiagnosticLog
        from musicfull.ui import App
        app = None
        try:
            with patch('musicfull.ui.messagebox.showerror'), patch('musicfull.ui.messagebox.showinfo'), \
                    patch('musicfull.tasks.connect', side_effect=AssertionError('No Musicful connection in this test.')):
                app = App(start_maximized=False)
                app.update()
                result['actual_window_sizes'] = check_navigation(app, args.scale)
                check_logs_and_filters(app)
                check_tk_callback(app)
                result['exported_report'] = check_export_and_clipboard(app, data, root / 'reports')
                close_and_check(app)
                app = None
            reopened = DiagnosticLog(data)
            try:
                persisted = json.dumps(reopened.snapshot(), ensure_ascii=False)
                assert ERROR in persisted and TK_ERROR in persisted
            finally:
                reopened.close()
            library = storage.read(data / 'library.json', [])
            assert len(library) == len(storage.load_default_library())
            result.update(success=True, prompts_preserved=len(library), navigation_pages=5,
                          severity_and_search=True, traceback_and_mismatch=True,
                          tk_callback_captured=True, persistence=True, private_export=True,
                          mocked_clipboard=True, timers_closed=True)
        finally:
            if app is not None:
                try:
                    if not app.closing:
                        app.close()
                    app.mainloop()
                finally:
                    app.diagnostics.close()
            logging.shutdown()
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

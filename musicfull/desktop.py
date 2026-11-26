"""WebView2 desktop host for the same frontend served in the Codex preview.

The existing Store, Worker and music-generation engine retain their contracts.
Only native presentation and its lifecycle live here; no browser is started
until the user explicitly requests a Musicful connection.
"""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
import copy
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import uuid

from . import storage, tasks, musicful, browser, paths
from .desktop_bridge import DesktopBridge, BridgeServer
from .diagnostics import DiagnosticLog, redact_text
from .version import APP_VERSION, BUILD_ID

LOGGER = logging.getLogger('musicfull.desktop')


@contextmanager
def isolated_data(directory):
    """Scope every engine data reference before constructing its services."""
    directory = Path(directory).resolve()
    modules = (storage, tasks, musicful, browser)
    previous = [(module, module.DATA) for module in modules]
    documents = paths.documents_directory
    try:
        for module in modules:
            module.DATA = directory
        paths.documents_directory = lambda: directory / 'Documents'
        yield directory
    finally:
        for module, value in previous:
            module.DATA = value
        paths.documents_directory = documents


class Services:
    def __init__(self, host_dispatch=None, *, allow_generation=True):
        self._closed = False
        self.diagnostics = self.worker = self.bridge = self.server = None
        try:
            self.diagnostics = DiagnosticLog(storage.DATA)
            self.store = storage.Store()
            self.events = queue.Queue()
            self.worker = tasks.Worker(self.events)
            self.bridge = DesktopBridge(self.store, self.worker, self.events, self.diagnostics,
                                        host_dispatch, allow_generation=allow_generation)
            self.server = BridgeServer(self.bridge)
        except Exception:
            self._release_partial_startup()
            raise

    def _release_partial_startup(self):
        if self.worker is not None:
            self.worker.stop.set()
            self.worker.submit('close', {})
            self.worker.thread.join()
        if self.server is not None:
            self.server.close()
        elif self.bridge is not None:
            self.bridge.close()
        if self.diagnostics is not None:
            self.diagnostics.close()

    def start(self, port=0):
        try:
            self.server.start(port=port)
        except Exception:
            self._release_partial_startup()
            raise
        return self

    def stop_worker(self):
        # Close retains resumable work, unlike the explicit Stop command.
        self.worker.stop.set()
        self.worker.submit('close', {})
        while self.worker.thread.is_alive():
            self.worker.thread.join(.15)
        self.bridge.drain_events()

    def persist(self):
        with self.bridge.lock:
            self.store.save()

    def preserve_unsaved(self, error):
        target = self.store._data / 'recovery' / ('unsaved-' + uuid.uuid4().hex + '.json')
        storage.write(target, {'version': APP_VERSION, 'build': BUILD_ID,
            'created_at': datetime.now().astimezone().isoformat(),
            'reason': redact_text(str(error)), 'library': copy.deepcopy(self.store.library),
            'settings': copy.deepcopy(self.store.settings), 'history': copy.deepcopy(self.store.history),
            'receipts': sorted(self.store.receipts)})
        return target

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.stop_worker()
            self.persist()
        finally:
            self.server.close()
            self.diagnostics.close()


class NativeHost:
    """Marshal native UI work to WinForms' STA without HTTP-thread dialogs."""
    def __init__(self, *, test_mode=False):
        self.window = None
        self.services = None
        self.test_mode = test_mode
        self._allow_close = self._closing = False
        self._maximized = True
        self.embedded = None
        self._completion = ThreadPoolExecutor(max_workers=2, thread_name_prefix='musicfull-host-result')

    def dispatch(self, action, payload):
        future = Future()
        if self.window is None or self.window.native is None:
            future.set_exception(RuntimeError('A janela desktop ainda está sendo preparada.'))
            return future

        def complete(value=None, error=None):
            # Future callbacks may read/import/export files. Run them away from
            # the GUI thread so returning from a native dialog stays immediate.
            def finish():
                if future.done():
                    return
                future.set_exception(error) if error is not None else future.set_result(value)
            self._completion.submit(finish)

        def execute():
            try:
                value = self._execute(action, payload)
                if isinstance(value, Future):
                    def settled(inner):
                        try:
                            complete(inner.result())
                        except Exception as error:
                            complete(error=error)
                    value.add_done_callback(settled)
                else:
                    complete(value)
            except Exception as error:
                LOGGER.exception('Falha em uma ação nativa: %s', action)
                complete(error=error)

        from System import Action
        self.window.native.BeginInvoke(Action(execute))
        return future

    def _execute(self, action, payload):
        import webview
        window = self.window
        if action in ('musicful.show', 'musicful.hide'):
            if self.embedded is None:
                raise RuntimeError('O navegador integrado ainda está sendo preparado.')
            if action == 'musicful.hide':
                return self.embedded.hide()
            raw = payload.get('bounds') or {}
            try:
                import math
                numbers = [float(raw[key]) for key in ('x', 'y', 'width', 'height')]
                if not all(math.isfinite(value) for value in numbers):
                    raise ValueError()
            except (KeyError, TypeError, ValueError):
                raise ValueError('Área de visualização inválida.')
            if numbers[2] < 1 or numbers[3] < 1:
                return self.embedded.hide()
            # WinForms DeviceDpi can report 96 while WebView2 rasterizes at
            # 125%. Use the HWND's real DPI and the primary control's zoom.
            import ctypes
            from ctypes import wintypes
            from System.Drawing import Point
            form, primary = window.native, window.native.webview
            user = ctypes.WinDLL('user32', use_last_error=True)
            user.GetDpiForWindow.argtypes = [wintypes.HWND]
            user.GetDpiForWindow.restype = wintypes.UINT
            dpi = int(user.GetDpiForWindow(form.Handle.ToInt64()))
            if dpi <= 0:
                raise RuntimeError('Não foi possível confirmar a escala desta janela.')
            scale = dpi / 96 * float(primary.ZoomFactor)
            origin = form.PointToClient(primary.PointToScreen(Point(0, 0)))
            x, y, width, height = (round(value * scale) for value in numbers)
            x, y = x + origin.X, y + origin.Y
            client = form.ClientSize
            left, top = max(origin.X, x), max(origin.Y + round(32 * scale), y)
            right = min(client.Width, origin.X + primary.ClientSize.Width, x+width)
            bottom = min(client.Height, origin.Y + primary.ClientSize.Height, y+height)
            if right <= left or bottom <= top:
                return self.embedded.hide()
            return self.embedded.show((left, top, right-left, bottom-top))
        if action.startswith('dialog.') or action in ('library.import', 'library.export', 'diagnostics.export'):
            settings = self.services.store.settings
            if action == 'dialog.folder':
                initial = paths.destination_dialog_directory(settings.get('folder', ''))
                result = window.create_file_dialog(webview.FileDialog.FOLDER, directory=str(initial))
            elif action == 'dialog.brave':
                current = settings.get('brave', '')
                initial = Path(current).parent if current else Path(os.environ.get('PROGRAMFILES', 'C:/'))
                result = window.create_file_dialog(webview.FileDialog.OPEN, directory=str(initial),
                    file_types=('Aplicativo Brave (*.exe)',))
            elif action == 'library.import':
                result = window.create_file_dialog(webview.FileDialog.OPEN,
                    directory=str(paths.documents_directory()), file_types=('Biblioteca JSON (*.json)',))
            else:
                library = action == 'library.export'
                result = window.create_file_dialog(webview.FileDialog.SAVE,
                    directory=str(paths.documents_directory()),
                    save_filename='MusicFull-Prompts.json' if library else 'MusicFull-Diagnostico.txt',
                    file_types=('Biblioteca JSON (*.json)',) if library else ('Relatório de texto (*.txt)',))
            return str(result[0]) if result else None
        if action == 'diagnostics.copy':
            from System.Windows.Forms import Clipboard
            Clipboard.SetText(payload['text'])
            return {'ok': True}
        if action == 'history.open':
            target = Path(payload['path'])
            if payload.get('folder'):
                target = target.parent
            if not target.exists():
                raise FileNotFoundError('Este arquivo não foi encontrado. Ele pode ter sido movido ou removido.')
            os.startfile(str(target))
            return {'ok': True}
        if action == 'window.minimize':
            window.minimize()
        elif action == 'window.maximize':
            window.toggle_fullscreen()
            self._maximized = bool(window.native.is_fullscreen)
            if not self._maximized:
                # The old window size may come from a larger/DPI-different
                # monitor. Fit the restored window to its current work area.
                from System.Windows.Forms import Screen
                from System.Drawing import Size, Point
                form = window.native
                work = Screen.FromControl(form).WorkingArea
                width, height = min(form.Width, work.Width), min(form.Height, work.Height)
                form.Size = Size(width, height)
                form.Location = Point(max(work.Left, min(form.Left, work.Right-width)),
                                      max(work.Top, min(form.Top, work.Bottom-height)))
        elif action == 'window.close':
            self.begin_close()
        else:
            raise ValueError('Ação desktop desconhecida.')
        return {'ok': True}

    def on_closing(self):
        if self._allow_close:
            return True
        self.begin_close()
        return False

    def begin_close(self):
        if self._closing:
            return
        self._closing = True
        bridge = self.services.bridge
        bridge.begin_close()
        with bridge.lock:
            bridge.status = 'Encerrando o navegador e preservando seus dados…'
            bridge.busy = True
            bridge.revision += 1
        threading.Thread(target=self._finish_close, name='musicfull-close', daemon=True).start()

    def _finish_close(self):
        try:
            self.services.stop_worker()
            self.services.persist()
            if self.embedded is not None:
                self.embedded.dispose().result(timeout=15)
        except Exception as error:
            LOGGER.exception('Não foi possível salvar todos os dados ao encerrar.')
            try:
                recovery = self.services.preserve_unsaved(error)
                message = 'As alterações foram preservadas para recuperação. Consulte Logs e diagnóstico. Clique em fechar novamente para sair.'
                LOGGER.warning('Cópia de recuperação preservada em %s', recovery)
            except Exception:
                LOGGER.exception('Não foi possível criar a cópia de recuperação.')
                message = 'Não foi possível salvar os dados. Confira espaço e permissões e consulte os logs antes de fechar novamente.'
            with self.services.bridge.lock:
                self.services.bridge.status = message
                self.services.bridge.activity.append({'kind': 'error', 'message': message})
                self.services.bridge.busy = False
                self.services.bridge.revision += 1
            self._closing = False
            self._allow_close = True
            return
        self._allow_close = True
        self.window.destroy()

    def run(self, check=None):
        from .webview_runtime import require_webview_runtime
        require_webview_runtime()
        import webview
        self.services = Services(self.dispatch, allow_generation=not self.test_mode).start()
        try:
            self.window = webview.create_window('MusicFull Bot', self.services.server.launch_url,
                width=1440, height=960, min_size=(360, 240), resizable=True, frameless=True,
                easy_drag=False, text_select=True, zoomable=False, fullscreen=not self.test_mode,
                background_color=('#ffffff' if self.services.store.settings.get('theme') == 'light' else '#111513'),
                confirm_close=False)
            self._maximized = not self.test_mode
            from .embedded import EmbeddedMusicful
            self.embedded = EmbeddedMusicful(self.window, self.services.store._data)
            self.services.worker.embedded = self.embedded
            self.services.bridge.embedded = self.embedded
            self.window.events.closing += self.on_closing
            LOGGER.info('MusicFull Studio iniciado', extra={'details': {'version': APP_VERSION, 'build': BUILD_ID}})
            webview.start(func=(lambda: check(self)) if check else None, gui='edgechromium',
                debug=False, private_mode=self.test_mode,
                storage_path=str(self.services.store._data / 'webview-profile'),
                icon=str(storage.ROOT / 'assets/musicfull.ico'))
        finally:
            try:
                self.services.close()
            finally:
                self._completion.shutdown(wait=False, cancel_futures=True)


def run():
    NativeHost().run()


def show_startup_error(error):
    """Keep a missing runtime or startup failure readable in a windowed build."""
    import ctypes
    from .webview_runtime import webview_runtime_status
    status = webview_runtime_status()
    message = (status['message'] + '\n\n' + status['download_url']) if not status['available'] else redact_text(str(error))
    ctypes.windll.user32.MessageBoxW(None,
        'Não foi possível abrir o MusicFull Bot.\n\n' + message +
        '\n\nSeus dados ficam em:\n' + str(storage.DATA),
        'MusicFull Bot — Não foi possível iniciar', 0x10)


def self_test(report_path):
    """Launch the actual WebView2 window and exercise its shared DOM safely."""
    result = {'success': False, 'version': APP_VERSION, 'build': BUILD_ID,
              'interface': 'webview2', 'isolated_data': True, 'live_musicful': False}
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='musicfull-studio-check-') as temporary, isolated_data(temporary):
        host = NativeHost(test_mode=True)

        def check(current):
            try:
                def eventually(predicate, message, timeout=12):
                    limit = time.monotonic() + timeout
                    while time.monotonic() < limit:
                        if predicate():
                            return
                        time.sleep(.08)
                    raise AssertionError(message)

                def js(source):
                    return current.window.evaluate_js(source)

                assert current.window.events.loaded.wait(25), 'A interface não terminou de carregar.'
                deadline = time.monotonic() + 30
                ready = False
                while time.monotonic() < deadline:
                    ready = current.window.evaluate_js("Boolean(document.getElementById('category-grid')?.children.length > 5 && !document.getElementById('connection-notice')?.classList.contains('error') && !document.querySelector('.app-shell')?.inert && document.getElementById('startup-intro')?.hidden)")
                    if ready:
                        break
                    time.sleep(.1)
                assert ready, 'A biblioteca não foi carregada na interface WebView2.'
                result['ui_ready_seconds'] = round(time.perf_counter()-started, 4)
                assert js("document.getElementById('startup-logo').complete && document.getElementById('startup-logo').naturalWidth >= 1024"), 'A logo vetorial da abertura não foi carregada.'
                result['startup_intro'] = {'logo_loaded': True, 'format': 'svg', 'released_main_interface': True}
                eventually(lambda: js("document.fonts.check('14px Manrope') && [...document.querySelectorAll('#category-grid img')].filter(i=>{const r=i.getBoundingClientRect();return r.bottom>0&&r.top<innerHeight}).every(i=>i.complete&&i.naturalWidth>0)"), 'A fonte ou as imagens visíveis não carregaram.')
                summary = js("JSON.stringify({title:document.title, theme:document.documentElement.dataset.theme,categories:document.getElementById('category-grid').children.length,font:getComputedStyle(document.body).fontFamily,fontLoaded:document.fonts.check('14px Manrope')})")
                summary = json.loads(summary) if isinstance(summary, str) else summary
                result['dom'] = summary
                assert summary['categories'] == 21, 'Esperadas 21 categorias reais.'
                assert 'Manrope' in summary['font'] and summary['fontLoaded'], 'A fonte local não foi aplicada.'
                effects = js("JSON.stringify({waves:document.querySelectorAll('.brand-wave').length,animation:getComputedStyle(document.querySelector('.brand-wave .wave-bar')).animationName,reducedMotion:matchMedia('(prefers-reduced-motion:reduce)').matches,scrollbar:getComputedStyle(document.documentElement,'::-webkit-scrollbar-thumb').backgroundImage})")
                effects = json.loads(effects) if isinstance(effects, str) else effects
                assert effects['waves'] >= 2, 'A wave não foi aplicada à identidade visual.'
                assert effects['reducedMotion'] or effects['animation'] != 'none', 'A animação da wave não foi carregada.'
                assert 'linear-gradient' in effects['scrollbar'], 'O estilo das barras de rolagem não foi aplicado.'
                result['visual_effects'] = effects
                window_icon = current.window.native.Icon.ToBitmap()
                try:
                    pixel = window_icon.GetPixel(window_icon.Width // 2, window_icon.Height // 2)
                    result['window_icon_center_rgb'] = [pixel.R, pixel.G, pixel.B]
                    assert pixel.G > 220 and pixel.G > pixel.R and pixel.G > pixel.B, 'O ícone nativo não usa a wave verde.'
                    result['green_window_icon'] = True
                finally:
                    window_icon.Dispose()
                pages = ('create', 'musicful', 'library', 'history', 'diagnostics', 'settings', 'about')
                for page in pages:
                    js(f"document.querySelector('.nav-item[data-page={page}]').click()")
                    assert js(f"!document.getElementById('page-{page}').hidden"), f'Falha ao abrir {page}.'
                    assert js('document.documentElement.scrollWidth <= innerWidth'), f'Conteúdo horizontal cortado em {page}.'
                assert js("document.getElementById('page-about').textContent.includes('Sebastian Freitas')"), 'Autoria ausente.'
                js("document.querySelector('.nav-item[data-page=settings]').click();document.querySelector('[data-theme-option=dark]').click()")
                eventually(lambda: current.services.store.settings.get('theme') == 'dark', 'O tema escuro não foi salvo.')
                js("document.querySelector('[data-theme-option=light]').click()")
                eventually(lambda: current.services.store.settings.get('theme') == 'light', 'O tema claro não foi salvo.')
                assert js("document.querySelectorAll('[data-browser-card]').length") == 3, 'As opções devem incluir o Musicful integrado e os dois navegadores de compatibilidade.'
                js("document.querySelector('.nav-item[data-page=create]').click();document.getElementById('manual-prompt').click();document.getElementById('prompt-text').value='Gentle piano, warm strings, peaceful instrumental';document.getElementById('prompt-text').dispatchEvent(new Event('input',{bubbles:true}))")
                assert js("document.getElementById('prompt-select').value") == '__manual__', 'Prompt manual não foi desvinculado.'
                js("document.querySelector('.nav-item[data-page=library]').click();document.getElementById('new-prompt').click()")
                assert js("document.getElementById('add-prompt-dialog').open"), 'O modal de adição não abriu.'
                js("document.getElementById('cancel-add-prompt').click()")
                js("document.querySelector('[data-window-action=\"window.maximize\"]').click()")
                eventually(lambda: current._maximized and js("!document.querySelector('[data-window-action=\"window.maximize\"]').disabled && !document.querySelector('[data-window-action=\"window.maximize\"]').hasAttribute('aria-busy')"), 'O botão de maximizar não respondeu.')
                js("document.querySelector('[data-window-action=\"window.maximize\"]').click()")
                eventually(lambda: not current._maximized, 'O botão de restaurar não respondeu.')
                result['flows'] = {'pages': list(pages), 'themes_persisted': True, 'manual_prompt': True,
                                   'add_dialog': True, 'browser_cards': 3, 'window_maximize_restore': True}
                from .visual_assets import ASSET_NAMES, CATEGORY_ASSETS, asset_path
                assert all(asset_path(name).is_file() for name in ASSET_NAMES)
                assert len(current.services.store.library) == 2100
                import wave
                from .downloads import validate_audio
                audio = Path(temporary) / 'check.wav'
                with wave.open(str(audio), 'wb') as output:
                    output.setnchannels(1); output.setsampwidth(2); output.setframerate(8000)
                    output.writeframes(b'\0' * 16000)
                validate_audio(audio, threading.Event())
                original_audio = audio.read_bytes()
                # A real local test WAV exercises clearing records without
                # involving Musicful or changing any personal history/files.
                current.services.events.put(('history', {'file': audio.name, 'path': str(audio),
                    'date': datetime.now().astimezone().isoformat(), 'category': 'Lo-Fi',
                    'prompt': 'Isolated desktop verification', 'track_id': 'desktop-self-test-audio'}))
                js("document.querySelector('.nav-item[data-page=history]').click()")
                eventually(lambda: js("!document.getElementById('clear-history').disabled"), 'A limpeza do histórico não foi habilitada.')
                js("document.getElementById('clear-history').click()")
                assert js("document.getElementById('confirm-dialog').open"), 'A limpeza não pediu confirmação.'
                js("document.getElementById('confirm-accept').click()")
                eventually(lambda: not current.services.store.history and
                    'desktop-self-test-audio' in current.services.store.receipts,
                    'Os registros não foram limpos preservando o controle de downloads.')
                assert audio.read_bytes() == original_audio, 'A limpeza alterou o arquivo de áudio.'
                result['flows']['history_clear_preserves_audio_and_receipts'] = True
                exported = current.services.diagnostics.export_report(Path(temporary) / 'diagnostic-report.txt',
                                                                     metrics=current.services.bridge.metrics)
                report = exported.read_text(encoding='utf-8')
                assert APP_VERSION in report and BUILD_ID in report, 'O relatório de diagnóstico não identifica a versão.'
                result.update(success=True, diagnostics=True, diagnostic_export=True,
                    banner_removed=True, library=2100, prompt_pack=2100, categories=21,
                    max_prompt_characters=max(len(p['styles']) for p in current.services.store.library),
                    distinct_category_art=len(CATEGORY_ASSETS), ffmpeg=True,
                    distribution=('onedir' if Path(getattr(sys, '_MEIPASS', '')).name == '_internal' else 'onefile')
                        if getattr(sys, 'frozen', False) else 'source',
                    ui_opened_and_closed=True, dom=summary)
            except Exception as error:
                result['error'] = f'{type(error).__name__}: {error}'
                LOGGER.exception('Falha no teste isolado do desktop WebView2.')
            finally:
                current.begin_close()

        try:
            host.run(check)
            assert not host.services.worker.thread.is_alive()
        except Exception as error:
            result.update(success=False, error=f'{type(error).__name__}: {error}')
        result['self_test_seconds'] = round(time.perf_counter()-started, 4)
    Path(report_path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['success'] else 1

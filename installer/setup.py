"""Visual setup entry point; all native installation runs off the Tk thread."""
import argparse
import logging
import os
from pathlib import Path
import queue
import sys
import threading
import traceback
import tempfile
import uuid
from datetime import datetime

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from installer.engine import default_install_dir, run_install
from installer.engine.protocol import APP_VERSION as INSTALLER_VERSION
from installer.ui import InstallerWindow
from musicfull.webview_runtime import webview_runtime_status


class SetupController:
    def __init__(self, *, window_factory=InstallerWindow, runner=run_install):
        self.runner = runner
        self.events = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker = None
        self.result = None
        self.last_percent = None
        self.last_phase = 'checking'
        self.cancelable = True
        self.initial_default_path = Path(default_install_dir()).resolve()
        self.path_edited = False
        self._programmatic_path_update = False
        self.window = window_factory(self.initial_default_path, on_install=self.install,
            on_cancel=self.cancel, on_finish=self.finish, on_browse=self.browse)
        if hasattr(self.window, 'destination'):
            self.window.destination.trace_add('write', self._path_changed)
        self.window.report_callback_exception = self.callback_error
        self.window.after(75, self.drain)

    def install(self, path, desktop):
        if self.worker is not None and self.worker.is_alive():
            return
        self.cancel_event.clear()
        self.result = None
        self.last_percent, self.last_phase = None, 'checking'
        self.cancelable = True
        prerequisite = webview_runtime_status()
        if not prerequisite['available']:
            self.window.show_error(prerequisite['message'] + '\n\n' + prerequisite['download_url'])
            return
        self.window.show_progress(None, 'checking', 'Verificando a instalação…')
        can_fallback = not self.path_edited and Path(path).resolve() == self.initial_default_path
        self.worker = threading.Thread(target=self._install_worker,
            args=(path, desktop, can_fallback), name='MusicFullBot-Setup', daemon=False)
        self.worker.start()

    def _path_changed(self, *args):
        if not self._programmatic_path_update:
            self.path_edited = True

    def browse(self):
        from tkinter import filedialog
        path = filedialog.askdirectory(parent=self.window, title='Pasta de instalação',
            initialdir=self.window.destination.get(), mustexist=False)
        if path:
            self.path_edited = True
        return path or None

    def _install_worker(self, path, desktop, can_fallback):
        try:
            result = self.runner(path, desktop,
                lambda event: self.events.put(('status', event)), self.cancel_event,
                allow_default_fallback=can_fallback)
            self.events.put(('result', result))
        except Exception:
            # Keep unexpected Python failures visible; the engine itself waits
            # for native rollback and never leaves a child behind on UI errors.
            self.events.put(('unexpected', traceback.format_exc()))

    def drain(self):
        try:
            for _ in range(200):
                kind, value = self.events.get_nowait()
                if kind == 'status':
                    self.last_percent, self.last_phase = value.percent, value.phase
                    self.cancelable = value.cancelable
                    message = (value.message if value.phase in ('cancelling', 'rolling-back', 'restoring')
                        else 'Cancelamento solicitado. Terminando a operação atual antes de reverter…'
                        if self.cancel_event.is_set() else value.message)
                    self.window.show_progress(value.percent, value.phase, message)
                elif kind == 'result':
                    self.result = value
                    if getattr(value, 'app_path', None) and hasattr(self.window, 'set_install_path'):
                        self._programmatic_path_update = True
                        try:
                            self.window.set_install_path(value.app_path.parent)
                        finally:
                            self._programmatic_path_update = False
                    if value.success:
                        self.window.show_success()
                    elif value.cancelled:
                        method = getattr(self.window, 'show_cancelled', self.window.show_error)
                        method(value.message, value.log_path)
                    else:
                        self.window.show_error(value.message, value.log_path)
                elif kind == 'unexpected':
                    self.window.show_error('Falha inesperada no instalador. ' + value.splitlines()[-1])
                    logging.error('Setup worker failed: %s', value)
        except queue.Empty:
            pass
        if not getattr(self.window, '_destroyed', False):
            self.window.after(75, self.drain)

    def cancel(self):
        if self.worker is not None and self.worker.is_alive():
            if not self.cancelable:
                message = ('Cancelando com segurança. Aguarde o término…' if self.cancel_event.is_set()
                    else 'Restaurando a instalação anterior. Aguarde o término…' if self.last_phase == 'restoring'
                    else 'Concluindo a instalação. Aguarde a confirmação…')
                self.window.show_progress(self.last_percent, self.last_phase,
                    message)
                return
            self.cancel_event.set()
            self.window.show_progress(self.last_percent, self.last_phase,
                'Cancelando com segurança. Aguarde o término…')
            return
        # A completed installation remains installed when closing this window.
        self.window.destroy()

    def finish(self, open_app):
        if self.result is None or not self.result.success:
            return
        if open_app:
            try:
                from installer.engine.controller import launch_installed_app
                launch_installed_app(self.result.app_path)
            except (OSError, ValueError) as error:
                from tkinter import messagebox
                messagebox.showerror('MusicFull Bot instalado',
                    f'O aplicativo foi instalado, mas não foi possível abri-lo agora.\n'
                    f'Use o atalho do MusicFull Bot.\n\n{error}', parent=self.window)
                return
        self.window.destroy()

    def callback_error(self, exception_type, error, tb):
        logging.error('Setup UI callback failed', exc_info=(exception_type, error, tb))
        if self.worker is not None and self.worker.is_alive():
            self.cancel_event.set()
            self.window.show_progress(self.last_percent, self.last_phase,
                'Ocorreu um erro na interface. Cancelando com segurança…')
        else:
            self.window.show_error(str(error))

    def run(self):
        self.window.mainloop()


def main():
    parser = argparse.ArgumentParser(description=f'Instalar MusicFull Bot {INSTALLER_VERSION}')
    parser.add_argument('--self-test-report', type=Path,
        help='Verifica somente a interface em pasta temporária; não instala o aplicativo.')
    parser.add_argument('--scale', type=float, default=1.0)
    parser.add_argument('--self-test-engine-report', type=Path,
        help='QA explícito do processo nativo; requer um engine compilado com QA_MODE.')
    parser.add_argument('--qa-engine', type=Path)
    parser.add_argument('--qa-root', type=Path)
    args = parser.parse_args()
    if args.self_test_engine_report:
        if not args.qa_engine or not args.qa_root:
            parser.error('--self-test-engine-report exige --qa-engine e --qa-root.')
        import json
        from installer.engine import QaOptions
        root = args.qa_root.resolve()
        root.mkdir(parents=True, exist_ok=True)
        # Match normal setup's file logging. A transient shared status-file
        # warning belongs in diagnostics, while Tcl/runtime stderr stays clear.
        logging.basicConfig(filename=root / 'setup-diagnostic.log', encoding='utf-8',
                            level=logging.INFO, force=True,
                            format='%(asctime)s [%(levelname)s] %(message)s')
        events = []
        # Production Inno refuses MFQAROOT. The separately compiled QA engine
        # has a different AppId and redirects ALL shortcuts into this root.
        result = run_install(root / 'frozen-app', False, events.append, threading.Event(),
                             engine_path=args.qa_engine.resolve(), qa_options=QaOptions(root))
        child_check = None
        if result.success:
            import subprocess
            from installer.engine.controller import launch_installed_app
            child_report = root / ('frozen-launched-app-' + uuid.uuid4().hex + '.json')
            try:
                child = launch_installed_app(result.app_path,
                    arguments=('--self-test-report', str(child_report)))
                code = child.wait(timeout=90)
                child_check = json.loads(child_report.read_text(encoding='utf-8'))
                child_check['exit_code'] = code
                from installer.engine.protocol import APP_VERSION
                if (code or not child_check.get('success') or not child_check.get('isolated_data')
                        or not child_check.get('ui_opened_and_closed')
                        or child_check.get('interface') != 'webview2'
                        or child_check.get('version') != APP_VERSION):
                    child_check['success'] = False
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                child_check = {'success': False, 'error': str(error)}
        report = {'success': result.success, 'cancelled': result.cancelled,
                  'exit_code': result.exit_code, 'message': result.message,
                  'app_path': str(result.app_path), 'log_path': str(result.log_path),
                  'frozen': bool(getattr(sys, 'frozen', False)),
                  'qa_mode': True, 'production_installation': False,
                  'installed_app_child_check': child_check,
                  'phases': list(dict.fromkeys(event.phase for event in events))}
        if result.success and not (child_check and child_check.get('success')):
            report['success'] = False
        args.self_test_engine_report.parent.mkdir(parents=True, exist_ok=True)
        args.self_test_engine_report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        return 0 if report['success'] else 1
    if args.qa_engine or args.qa_root:
        parser.error('--qa-engine/--qa-root só podem ser usados no diagnóstico explícito do engine.')
    if args.self_test_report:
        from installer.ui import main as ui_self_test
        sys.argv = [sys.argv[0], '--self-test-report', str(args.self_test_report), '--scale', str(args.scale)]
        return ui_self_test()
    try:
        logs = Path(os.environ.get('LOCALAPPDATA', tempfile.gettempdir())) / 'MusicFull Bot/installer-logs'
        logs.mkdir(parents=True, exist_ok=True)
        log = logs / ('frontend-' + datetime.now().strftime('%Y%m%d-%H%M%S') + f'-{os.getpid()}.log')
        logging.basicConfig(filename=log, encoding='utf-8', level=logging.INFO,
                            format='%(asctime)s [%(levelname)s] %(message)s')
    except OSError:
        pass
    SetupController().run()


if __name__ == '__main__':
    raise SystemExit(main())

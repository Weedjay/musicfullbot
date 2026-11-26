"""Run in a worker thread. Never imports Tk or terminates an installer process."""

import configparser
import errno
from contextlib import contextmanager
from dataclasses import dataclass, replace
import logging
import os
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from .protocol import APP_ID, APP_MUTEX, APP_VERSION, MARKER_NAME, OWNED_FILES_NAME, PROTOCOL_VERSION, QA_APP_ID, QA_APP_MUTEX, InstallEvent, StatusReader
from .snapshot import BackupCancelled, UpgradeSnapshot, owned_paths
from .markers import read_install_marker
from . import snapshot as snapshot_module

logger = logging.getLogger('musicfull.installer')
_DLL_SEARCH_LOCK = threading.RLock()


@dataclass(frozen=True)
class QaOptions:
    root: Path
    mutex_name: str = QA_APP_MUTEX


@dataclass(frozen=True)
class InstallResult:
    exit_code: int | None
    success: bool
    cancelled: bool
    app_path: Path
    log_path: Path
    message: str
    status_path: Path
    session_dir: Path
    restart_required: bool = False


def _registered_install_dir():
    if sys.platform == 'win32':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf'Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1') as key:
                value, _ = winreg.QueryValueEx(key, 'InstallLocation')
                if value and Path(value).is_absolute():
                    return Path(value)
        except OSError:
            pass
    return None


def _fresh_install_dir():
    drive = os.environ.get('SystemDrive', 'C:').rstrip('\\/')
    return Path(drive + r'\MusicFull Bot')


def _fallback_install_dir():
    return Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'Programs/MusicFull Bot'


def default_install_dir():
    """Read-only default resolution: previous install, otherwise system drive."""
    return _registered_install_dir() or _fresh_install_dir()


def _probe_install_writable(directory):
    """At Install time only; remove only our probe and empty directories made."""
    missing, cursor = [], Path(directory)
    while not cursor.exists():
        missing.append(cursor)
        cursor = cursor.parent
    created = []
    probe = None
    try:
        for parent in reversed(missing):
            try:
                parent.mkdir()
                created.append(parent)
            except FileExistsError:
                if not parent.is_dir():
                    raise
        with tempfile.NamedTemporaryFile(dir=directory, prefix='.musicfull-write-probe-', delete=False) as stream:
            probe = Path(stream.name)
            stream.write(b'MusicFull installation write probe\n')
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        if probe is not None:
            probe.unlink(missing_ok=True)
        for parent in reversed(created):
            try:
                parent.rmdir()
            except OSError:
                # Another process may have created content. Never recurse.
                pass


def _engine_path():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    return base / 'engine/setup-engine.exe' if getattr(sys, 'frozen', False) else base / 'build-output/setup-engine.exe'


def _mutex_exists(name):
    if sys.platform != 'win32':
        return False
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenMutexW(0x00100000, False, name)  # SYNCHRONIZE; query only
    if handle:
        kernel.CloseHandle(handle)
        return True
    # Access denied still means a named object is present. Never treat it as safe to update.
    return ctypes.get_last_error() == 5


def _validate_destination(directory, qa_options):
    raw = os.fspath(directory)
    if any(character in raw for character in ('\x00', '\r', '\n', '"')):
        raise ValueError('A pasta de instalação contém caracteres inválidos.')
    directory = Path(directory)
    if not directory.is_absolute() or directory == directory.parent:
        raise ValueError('Escolha uma pasta de instalação completa, dentro de uma unidade.')
    directory = directory.resolve()
    if directory.exists() and not directory.is_dir():
        raise ValueError('O destino selecionado é um arquivo.')
    windows = Path(os.environ.get('SystemRoot', r'C:\Windows')).resolve()
    if directory == windows or directory.is_relative_to(windows) or windows.is_relative_to(directory):
        raise ValueError('A pasta do Windows e seus ancestrais não podem ser usados para instalar o aplicativo.')
    if qa_options is not None:
        qa_root = Path(qa_options.root).resolve()
        if directory == qa_root or not directory.is_relative_to(qa_root):
            raise ValueError('A instalação QA deve ficar dentro de MFQAROOT.')
    else:
        data = (Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'MusicFull Bot').resolve()
        if directory == data or directory.is_relative_to(data) or data.is_relative_to(directory):
            raise ValueError('A pasta de dados pessoais não pode ser usada para instalar o aplicativo.')
    return directory


def _managed_destination(directory, qa_options):
    if not directory.exists() or not any(directory.iterdir()):
        return False
    try:
        parser = read_install_marker(directory)
        previous = parser['MusicFullBot']
        expected = QA_APP_ID if qa_options is not None else APP_ID
        if (previous.get('AppId') == expected and previous.get('Protocol') == str(PROTOCOL_VERSION)
                and previous.get('Executable') == 'MusicFullBot.exe' and (directory / OWNED_FILES_NAME).is_file()):
            return True
    except (OSError, UnicodeError, configparser.Error, KeyError):
        pass
    raise ValueError('A pasta escolhida já contém arquivos de origem desconhecida. Escolha uma pasta vazia ou a instalação gerenciada do MusicFull Bot.')


def _session_directory(qa_options):
    try:
        parent = (Path(qa_options.root).resolve()/'logs' if qa_options is not None else
                  Path(os.environ.get('LOCALAPPDATA', Path.home()/'AppData/Local'))/'MusicFull Bot/installer-logs')
        parent.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix='setup-', dir=parent))
    except OSError:
        return Path(tempfile.mkdtemp(prefix='MusicFullBot-Setup-'))


def _verify_product(directory, qa_options):
    try:
        parser = read_install_marker(directory)
        section = parser['MusicFullBot']
        expected = QA_APP_ID if qa_options is not None else APP_ID
        return (section.get('AppId') == expected and section.get('Version') == APP_VERSION
                and section.get('Protocol') == str(PROTOCOL_VERSION) and section.get('Executable') == 'MusicFullBot.exe'
                and all(path.is_file() for path in owned_paths(directory)))
    except (OSError, UnicodeError, ValueError, configparser.Error, KeyError):
        return False


def _write_cancel(path):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w', encoding='ascii') as stream:
        stream.write('cancel\n')
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def _child_environment():
    environment = os.environ.copy()
    bundle = getattr(sys, '_MEIPASS', None)
    if getattr(sys, 'frozen', False) and bundle:
        bundle = Path(bundle).resolve()
        clean_path = []
        for part in environment.get('PATH', '').split(os.pathsep):
            try:
                if part and Path(part.strip('"')).resolve().is_relative_to(bundle):
                    continue
            except (OSError, ValueError):
                pass
            clean_path.append(part)
        environment['PATH'] = os.pathsep.join(clean_path)
        environment['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    return environment


@contextmanager
def _native_child_context():
    """Undo onefile's DLL search override just for CreateProcess, then restore."""
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        yield
        return
    import ctypes
    from ctypes import wintypes
    with _DLL_SEARCH_LOCK:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetDllDirectoryW.argtypes = [wintypes.DWORD, wintypes.LPWSTR]
        kernel.GetDllDirectoryW.restype = wintypes.DWORD
        kernel.SetDllDirectoryW.argtypes = [wintypes.LPCWSTR]
        kernel.SetDllDirectoryW.restype = wintypes.BOOL
        size = kernel.GetDllDirectoryW(0, None)
        previous = ctypes.create_unicode_buffer(size + 1)
        if size:
            kernel.GetDllDirectoryW(len(previous), previous)
        if not kernel.SetDllDirectoryW(None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            if not kernel.SetDllDirectoryW(previous.value if size else None):
                # The child already exists; never turn a restore warning into
                # an exception that would orphan an active native installation.
                logger.error('Could not restore setup process DLL search directory')


def launch_installed_app(app_path, *, arguments=()):
    """Finish action only: spawn the verified native app with clean child state."""
    app_path = Path(app_path).resolve()
    if not app_path.is_file():
        raise FileNotFoundError('O executável instalado não foi encontrado.')
    with _native_child_context():
        return subprocess.Popen([str(app_path), *map(str, arguments)], cwd=app_path.parent, env=_child_environment(),
                                shell=False, close_fds=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _rollback_checkpoint(session_dir, **state):
    temporary = session_dir/'rollback.tmp'
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump(state, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(session_dir/'rollback.json')


def _compensating_uninstall(directory, session_dir, qa_options):
    """Undo the committed package using only its verified native uninstaller.

    Inno's very-silent window cannot take a normal Cancel (its source requires
    IsWindowVisible/CanFocus). Waiting for commit and undoing through Inno keeps
    both install/uninstall logs authoritative and preserves unowned user files.
    """
    if not _verify_product(directory, qa_options):
        raise ValueError('A instalação não passou na validação necessária para reverter com segurança.')
    app_id = QA_APP_ID if qa_options is not None else APP_ID
    tree = snapshot_module.registry_tree(app_id)
    if tree is None:
        raise ValueError('A entrada de desinstalação não foi encontrada. A reversão automática foi interrompida.')
    values = {name: value for name, value, _ in tree['values']}
    location = values.get('InstallLocation')
    command = values.get('UninstallString')
    if (not isinstance(location, str) or not Path(location).is_absolute()
            or Path(location).resolve() != directory.resolve() or not isinstance(command, str)):
        raise ValueError('A entrada de desinstalação não pertence ao destino autorizado.')
    command = command.strip()
    if command.startswith('"'):
        if not command.endswith('"') or command.count('"') != 2:
            raise ValueError('O comando de desinstalação é inesperado.')
        command = command[1:-1]
    uninstaller = Path(command).resolve()
    if (not uninstaller.is_file() or uninstaller.parent != directory.resolve()
            or not re.fullmatch(r'unins[0-9]{3}\.exe', uninstaller.name, re.IGNORECASE)
            or not uninstaller.with_suffix('.dat').is_file()):
        raise ValueError('O desinstalador não pertence ao pacote instalado.')
    mutex_name = qa_options.mutex_name if qa_options is not None else APP_MUTEX
    if _mutex_exists(mutex_name):
        raise OSError('Feche o MusicFull Bot para permitir a recuperação. Nenhum aplicativo foi encerrado.')
    paths = owned_paths(directory)
    paths += [uninstaller.with_suffix(suffix) for suffix in ('.exe', '.dat', '.msg')]
    log = session_dir/'rollback-uninstall.log'
    _rollback_checkpoint(session_dir, stage='uninstall-starting', app_id=app_id,
                         install_dir=str(directory), uninstaller=str(uninstaller), log_path=str(log))
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
    with _native_child_context():
        process = subprocess.Popen([str(uninstaller), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', f'/LOG={log}'],
                                   cwd=session_dir, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, shell=False, close_fds=True,
                                   creationflags=flags, env=_child_environment())
    # No timeout/kill while native removal mutates files or registry.
    while process.poll() is None:
        time.sleep(.05)
    if process.returncode != 0:
        raise OSError(f'Não foi possível reverter o pacote (desinstalador {process.returncode}). Consulte {log}.')
    # Official Inno source: the first phase exits just before the TEMP helper
    # removes its original EXE. Wait for that final deletion before restoring an
    # old executable/uninstaller, so the helper cannot delete restored bytes.
    deadline = time.monotonic() + 30
    while True:
        remaining = [path for path in paths if path.exists()]
        registration = snapshot_module.registry_tree(app_id)
        if not remaining and registration is None:
            break
        if time.monotonic() >= deadline:
            raise OSError('A reversão nativa ainda possui arquivos ou registro pendentes. Backup preservado; consulte '+str(log)+'.')
        time.sleep(.05)
    _rollback_checkpoint(session_dir, stage='uninstall-complete', app_id=app_id,
                         install_dir=str(directory), log_path=str(log), native_exit_code=process.returncode)


def run_install(install_dir, desktop_shortcut, event_callback, cancel_event, engine_path=None, qa_options=None, *, allow_default_fallback=False):
    """Blocking worker API; callback receives immutable InstallEvent objects.

    Set cancel_event to request native cooperative cancellation, then continue
    waiting for this function to return. There is deliberately no terminate,
    kill or automatic timeout during native file/registry/rollback operations.
    The frontend owns launching the installed app after successful completion.
    Logs/status survive in a per-user installer-logs session (QA: root/logs).
    """
    session = str(uuid.uuid4())
    session_dir = _session_directory(qa_options)
    status_path, cancel_path, log_path = (session_dir / name for name in ('status.jsonl', 'cancel.request', 'install.log'))
    log_path.write_text(f'MusicFull Bot Setup {APP_VERSION} - iniciando verificação.\n', encoding='utf-8')
    app_path = Path(install_dir) / 'MusicFullBot.exe'
    snapshot = None
    callback_sequence = 0

    def notify(value):
        nonlocal callback_sequence
        callback_sequence += 1
        try:
            if event_callback is not None:
                event_callback(replace(value, sequence=callback_sequence))
        except Exception:
            logger.exception('Installer status observer failed')

    def local_event(phase, message, cancelable=False, kind='state'):
        notify(InstallEvent(PROTOCOL_VERSION, session, 1, kind, phase, message, cancelable=cancelable))

    def result(code, success=False, cancelled=False, message='', restart=False):
        return InstallResult(code, success, cancelled, app_path, log_path, message, status_path, session_dir, restart)

    try:
        destination = _validate_destination(install_dir, qa_options)
        app_path = destination / 'MusicFullBot.exe'
        engine = Path(engine_path) if engine_path is not None else _engine_path()
        if not engine.is_file():
            raise FileNotFoundError('O mecanismo de instalação não foi encontrado. Gere ou obtenha novamente o Setup completo.')
        if cancel_event.is_set():
            return result(2, cancelled=True, message='Instalação cancelada antes de iniciar.')
        mutex_name = qa_options.mutex_name if qa_options is not None else APP_MUTEX
        if _mutex_exists(mutex_name):
            message = 'Feche o MusicFull Bot e tente instalar novamente. Nenhum aplicativo foi encerrado.'
            log_path.write_text(message+'\n', encoding='utf-8')
            return result(7, message=message)
        managed = _managed_destination(destination, qa_options)
        if (allow_default_fallback and qa_options is None and not managed and _registered_install_dir() is None
                and destination == _fresh_install_dir().resolve()):
            local_event('checking-destination', 'Verificando permissão para instalar em '+str(destination)+'.', cancelable=True)
            try:
                _probe_install_writable(destination)
            except OSError as error:
                if not (isinstance(error, PermissionError) or error.errno in (errno.EACCES, errno.EPERM, errno.EROFS)):
                    raise
                preferred = destination
                destination = _validate_destination(_fallback_install_dir(), qa_options)
                managed = _managed_destination(destination, qa_options)
                _probe_install_writable(destination)
                app_path = destination / 'MusicFullBot.exe'
                message = ('Sem permissão para instalar em '+str(preferred)+'. A instalação usará '+str(destination)+
                           ', sem solicitar privilégios de administrador.')
                with log_path.open('a', encoding='utf-8') as stream:
                    stream.write(message+'\n')
                local_event('destination-fallback', message, cancelable=True)
        local_event('backing-up', 'Protegendo os arquivos da instalação anterior.' if managed else 'Protegendo os atalhos existentes antes da instalação.', cancelable=True)
        snapshot = UpgradeSnapshot(destination, session_dir, qa_options)
        snapshot.capture(cancel_event, include_installation=managed)
        if cancel_event.is_set():
            return result(2, cancelled=True, message='Instalação cancelada antes de alterar arquivos.')
        command = [str(engine.resolve()), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/SP-', '/NORESTART',
                   '/NOCLOSEAPPLICATIONS', '/NOFORCECLOSEAPPLICATIONS', '/NORESTARTAPPLICATIONS',
                   '/RESTARTEXITCODE=3010', f'/DIR={destination}', f'/TASKS={"desktopicon" if desktop_shortcut else ""}',
                   f'/LOG={log_path}', f'/MFSTATUS={status_path}', f'/MFCANCEL={cancel_path}', f'/MFSESSION={session}']
        if qa_options is not None:
            command.append(f'/MFQAROOT={Path(qa_options.root).resolve()}')
        if managed:
            command.append(f'/MFUPGRADEBACKUP={snapshot.ready_path}')
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
        with _native_child_context():
            process = subprocess.Popen(command, cwd=engine.resolve().parent, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False,
                                       close_fds=True, creationflags=flags, env=_child_environment())
    except BackupCancelled:
        return result(2, cancelled=True, message='Cópia de segurança cancelada. A instalação anterior foi preservada.')
    except (OSError, ValueError) as error:
        log_path.write_text(str(error)+'\n', encoding='utf-8')
        return result(None, message=str(error))

    reader = StatusReader(status_path, session)
    last = None
    completed = False
    native_cancelled = False
    cancel_written = False
    status_warning_logged = False

    def deliver():
        nonlocal last, completed, native_cancelled, status_warning_logged
        events = reader.read()
        if reader.read_error is not None and not status_warning_logged:
            status_warning_logged = True
            logger.warning('Could not observe native status; continuing to wait for the installer: %s', reader.read_error)
        for event in events:
            last = event
            completed = completed or event.event == 'completed'
            native_cancelled = native_cancelled or event.event == 'cancelled'
            if cancel_event.is_set() and event.event == 'completed':
                notify(replace(event, event='state', phase='cancelling', percent=None, current=None, total=None,
                               cancelable=False, message='A operação atual terminou. Revertendo a instalação solicitada.'))
            else:
                notify(event)
        return len(events)

    while process.poll() is None:
        deliver()
        if cancel_event.is_set() and not cancel_written:
            try:
                _write_cancel(cancel_path)
                cancel_written = True
            except OSError:
                logger.exception('Could not publish cooperative installation cancellation')
        time.sleep(.05)
    # SaveStringToFile closes after each complete line. Drain any bounded batches
    # remaining after exit, while ignoring a partial final write.
    while deliver():
        pass
    exit_code = process.returncode
    product_verified = _verify_product(destination, qa_options)
    if cancel_event.is_set() and product_verified and exit_code in (0, 12):
        local_event('rolling-back', 'Revertendo o pacote instalado pelo mecanismo nativo. Aguarde o término.')
        try:
            _compensating_uninstall(destination, session_dir, qa_options)
            local_event('restoring', 'Restaurando os arquivos e atalhos anteriores ao início da instalação.')
            snapshot.restore()
            _rollback_checkpoint(session_dir, stage='cancelled-and-restored', native_install_exit_code=exit_code,
                                 native_uninstall_exit_code=0, install_dir=str(destination), previous_installation=managed)
        except (OSError, ValueError) as error:
            with log_path.open('a', encoding='utf-8') as stream:
                stream.write('\nCOMPENSATING ROLLBACK ERROR: '+str(error)+'\n')
            return result(exit_code, message='Não foi possível confirmar o cancelamento completo. '+str(error))
        local_event('cancelled', 'Instalação cancelada e alterações revertidas.', kind='cancelled')
        return result(exit_code, cancelled=True, message='Instalação cancelada e alterações revertidas com segurança.')
    if exit_code == 0 and completed and product_verified and not cancel_event.is_set():
        if snapshot is not None:
            try:
                snapshot.discard_after_success()
            except OSError:
                logger.exception('Could not clean the completed upgrade snapshot')
        return result(exit_code, success=True, message='O MusicFull Bot foi instalado.')
    # Native0/11/12 mean the new package committed. For a fresh installation
    # that fails product confirmation (e.g. a QA previous-version fixture),
    # keep its uninstall entry available for diagnosis/removal rather than
    # replacing it with the empty pre-install baseline while files remain.
    if snapshot is not None and (managed or exit_code not in (0, 11, 12)):
        local_event('restoring', 'Restaurando a instalação anterior. Aguarde o término da recuperação.')
        try:
            snapshot.restore()
        except (OSError, ValueError) as error:
            with log_path.open('a', encoding='utf-8') as stream:
                stream.write('\nRECOVERY ERROR: '+str(error)+'\n')
            return result(exit_code, message=str(error))
    if native_cancelled and exit_code != 0:
        return result(exit_code, cancelled=True, message='Instalação cancelada. O mecanismo nativo terminou o cancelamento.')
    message = last.message if last is not None and last.event in ('error', 'blocked') else 'A instalação não foi confirmada. Consulte o log antes de tentar novamente.'
    return result(exit_code, message=f'{message} (Código {exit_code}.)', restart=exit_code == 3010)

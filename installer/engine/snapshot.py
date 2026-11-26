"""Upgrade recovery for installer-owned files, shortcuts and one HKCU key.

No application DATA or music directory is traversed. Native Inno cancellation
undoes its new work; this snapshot restores overwritten previous-version files.
"""

import base64
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import sys
import tempfile

from .protocol import APP_ID, MARKER_NAME, OWNED_FILES_NAME, QA_APP_ID


class BackupCancelled(Exception):
    pass


def uninstall_key(app_id):
    return rf'Software\Microsoft\Windows\CurrentVersion\Uninstall\{app_id}_is1'


def registry_tree(app_id):
    if sys.platform != 'win32':
        return None
    import winreg
    def read_key(key):
        result = {'values': [], 'children': {}}
        children, values, _ = winreg.QueryInfoKey(key)
        for index in range(values):
            name, value, kind = winreg.EnumValue(key, index)
            if isinstance(value, bytes):
                value = {'base64': base64.b64encode(value).decode('ascii')}
            result['values'].append([name, value, kind])
        for index in range(children):
            name = winreg.EnumKey(key, index)
            with winreg.OpenKey(key, name) as child:
                result['children'][name] = read_key(child)
        return result
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, uninstall_key(app_id)) as key:
            return read_key(key)
    except FileNotFoundError:
        return None


def restore_registry(app_id, tree):
    if sys.platform != 'win32':
        return
    import winreg
    def delete_key(parent, name):
        try:
            with winreg.OpenKey(parent, name, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
                for _ in range(winreg.QueryInfoKey(key)[0]):
                    delete_key(key, winreg.EnumKey(key, 0))
            winreg.DeleteKey(parent, name)
        except FileNotFoundError:
            pass
    def write_key(key, value):
        for name, data, kind in value['values']:
            if isinstance(data, dict) and 'base64' in data:
                data = base64.b64decode(data['base64'])
            winreg.SetValueEx(key, name, 0, kind, data)
        for name, child in value['children'].items():
            with winreg.CreateKeyEx(key, name, 0, winreg.KEY_WRITE) as subkey:
                write_key(subkey, child)
    name = uninstall_key(app_id)
    delete_key(winreg.HKEY_CURRENT_USER, name)
    if tree is not None:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, name, 0, winreg.KEY_WRITE) as key:
            write_key(key, tree)


def shortcut_paths(qa_options=None):
    if qa_options is not None:
        root = Path(qa_options.root).resolve() / 'shortcuts'
        return [root/'start-menu/MusicFull Bot.lnk', root/'desktop/MusicFull Bot.lnk']
    if sys.platform != 'win32':
        raise OSError('Os atalhos nativos exigem Windows.')
    import ctypes
    from ctypes import wintypes
    shell = ctypes.WinDLL('shell32', use_last_error=True)
    shell.SHGetFolderPathW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR]
    shell.SHGetFolderPathW.restype = wintypes.LONG
    paths = []
    for csidl, suffix in ((2, 'MusicFull Bot/MusicFull Bot.lnk'), (16, 'MusicFull Bot.lnk')):
        buffer = ctypes.create_unicode_buffer(260)
        if shell.SHGetFolderPathW(None, csidl, None, 0, buffer) != 0:
            raise OSError('Não foi possível localizar a pasta de atalhos do usuário.')
        paths.append(Path(buffer.value)/suffix)
    return paths


def owned_paths(directory):
    """Treat an incomplete/unsafe old manifest as a reason to stop, not guess."""
    manifest = directory / OWNED_FILES_NAME
    try:
        if manifest.stat().st_size > 4*1024*1024:
            raise ValueError('O manifesto da instalação anterior é grande demais.')
        lines = manifest.read_text(encoding='utf-8-sig').splitlines()
    except (OSError, UnicodeError) as error:
        raise ValueError('A instalação anterior não possui um manifesto de arquivos válido. Nenhum arquivo foi alterado.') from error
    if not lines or len(lines) > 20000:
        raise ValueError('O manifesto da instalação anterior é inválido.')
    paths = []
    for line in lines:
        relative = PureWindowsPath(line)
        if not line or relative.is_absolute() or relative.drive or '..' in relative.parts or ':' in line:
            raise ValueError('O manifesto anterior contém um caminho inseguro.')
        target = directory.joinpath(*relative.parts)
        if not target.resolve().is_relative_to(directory.resolve()) or target == directory:
            raise ValueError('O manifesto anterior aponta para fora da instalação.')
        paths.append(target)
    if directory/'MusicFullBot.exe' not in paths:
        raise ValueError('O manifesto anterior não identifica o executável principal.')
    paths += [directory/MARKER_NAME, manifest]
    # Only our managed application may occupy this directory. Inno's own
    # uninstall log/executable also need recovery if finalization fails.
    paths += [directory/name for name in ('unins000.exe', 'unins000.dat', 'unins000.msg') if (directory/name).is_file()]
    return list(dict.fromkeys(paths))


def _copy(source, target, cancel_event=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open('rb') as incoming, target.open('xb') as outgoing:
        while chunk := incoming.read(1024*1024):
            if cancel_event is not None and cancel_event.is_set():
                raise BackupCancelled()
            outgoing.write(chunk)
        outgoing.flush()
        os.fsync(outgoing.fileno())
    shutil.copystat(source, target)


def _hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


class UpgradeSnapshot:
    def __init__(self, directory, session_dir, qa_options):
        self.directory = directory.resolve()
        self.session_dir = session_dir.resolve()
        self.backup_dir = self.session_dir/'upgrade-backup'
        self.ready_path = self.backup_dir/'ready.ini'
        self.manifest_path = self.backup_dir/'snapshot.json'
        self.app_id = QA_APP_ID if qa_options is not None else APP_ID
        self.qa_options = qa_options
        self.records = []
        self.registry = None

    def capture(self, cancel_event, *, include_installation=True):
        self.backup_dir.mkdir()
        self.registry = registry_tree(self.app_id)
        paths = (owned_paths(self.directory) if include_installation else []) + shortcut_paths(self.qa_options)
        for index, path in enumerate(paths):
            if cancel_event.is_set():
                raise BackupCancelled()
            record = {'path': str(path), 'existed': path.is_file(), 'backup': None, 'sha256': None}
            if path.exists() and not path.is_file():
                raise ValueError('Um arquivo da instalação foi substituído por uma pasta. A atualização foi interrompida.')
            if record['existed']:
                backup = self.backup_dir/f'{index:05d}.bin'
                _copy(path, backup, cancel_event)
                record.update(backup=backup.name, sha256=_hash(backup))
                if _hash(path) != record['sha256']:
                    raise ValueError('Um arquivo da instalação mudou durante a cópia de segurança. Feche o aplicativo e tente novamente.')
            self.records.append(record)
        data = dict(schema=1, app_id=self.app_id, install_dir=str(self.directory), files=self.records, registry=self.registry)
        with self.manifest_path.open('x', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        # Only after every byte and registry value is recoverable may Inno
        # enter ssInstall and overwrite the previous package.
        with self.ready_path.open('x', encoding='utf-16') as stream:
            stream.write(f'[UpgradeBackup]\nAppId={self.app_id}\nInstallDir={self.directory}\n')
            stream.flush()
            os.fsync(stream.fileno())

    def restore(self):
        failures = []
        for record in self.records:
            target = Path(record['path'])
            temporary = None
            try:
                if record['existed']:
                    backup = self.backup_dir/record['backup']
                    if _hash(backup) != record['sha256']:
                        raise ValueError('A cópia de segurança não passou na verificação de integridade.')
                    if target.is_file() and _hash(target) == record['sha256']:
                        # A preflight blocker may have left the old executable
                        # running and unchanged. Never rewrite it needlessly.
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.musicfull-restore-', delete=False) as stream:
                        temporary = Path(stream.name)
                        with backup.open('rb') as source:
                            shutil.copyfileobj(source, stream, 1024*1024)
                        stream.flush()
                        os.fsync(stream.fileno())
                    shutil.copystat(backup, temporary)
                    temporary.replace(target)
                    if _hash(target) != record['sha256']:
                        raise ValueError('A restauração não passou na verificação de integridade.')
                elif target.exists():
                    # Only explicit package/shortcut paths from the snapshot;
                    # no directory recursion and no user-data cleanup.
                    target.unlink()
            except (OSError, ValueError) as error:
                failures.append(f'{target.name}: {error}')
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        try:
            if registry_tree(self.app_id) != self.registry:
                restore_registry(self.app_id, self.registry)
        except OSError as error:
            failures.append(f'registro: {error}')
        if failures:
            raise OSError('A restauração exige recuperação manual. Backup preservado em '+str(self.backup_dir)+'. '+'; '.join(failures))

    def discard_after_success(self):
        # This tree was created exclusively by capture(), under this run's
        # private session. Never recursively remove the installation itself.
        if self.backup_dir.resolve().is_relative_to(self.session_dir) and self.backup_dir.parent == self.session_dir:
            shutil.rmtree(self.backup_dir)

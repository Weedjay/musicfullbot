"""Inspect QA shortcuts; --execute explicitly launches diagnostic clones only.

Never creates desktop/start-menu links or starts an installer. The optional
GUI smoke check launches a literal cloned .lnk with isolated self-test args.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from installer.engine.protocol import MARKER_NAME, QA_APP_ID, PROTOCOL_VERSION, APP_VERSION
from installer.engine import read_install_marker

QA_PARENT = ROOT / '.test-data'
POWERSHELL = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$data = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:MUSICFULL_LINK_DATA)) | ConvertFrom-Json
$shell = New-Object -ComObject WScript.Shell
$source = $shell.CreateShortcut([string]$data.source)
if ($data.operation -eq 'clone') {
    $link = $shell.CreateShortcut([string]$data.destination)
    $link.TargetPath = $source.TargetPath
    $link.Arguments = [string]$data.arguments
    $link.WorkingDirectory = $source.WorkingDirectory
    $link.IconLocation = $source.IconLocation
    $link.Description = 'MusicFull Bot isolated shortcut diagnostic'
    $link.WindowStyle = $source.WindowStyle
    $link.Save()
} else { $link = $source }
[pscustomobject]@{target=$link.TargetPath; arguments=$link.Arguments;
    working_directory=$link.WorkingDirectory; icon=$link.IconLocation;
    window_style=$link.WindowStyle} | ConvertTo-Json -Compress
'''

# A separate helper process supplies the child environment without mutating
# this runner's environment. ShellExecuteEx opens the .lnk itself, not its EXE.
LAUNCH_HELPER = r'''
import ctypes, json, os, sys
from ctypes import wintypes
class ShellInfo(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('fMask', wintypes.ULONG),
        ('hwnd', wintypes.HWND), ('lpVerb', wintypes.LPCWSTR),
        ('lpFile', wintypes.LPCWSTR), ('lpParameters', wintypes.LPCWSTR),
        ('lpDirectory', wintypes.LPCWSTR), ('nShow', ctypes.c_int),
        ('hInstApp', wintypes.HINSTANCE), ('lpIDList', ctypes.c_void_p),
        ('lpClass', wintypes.LPCWSTR), ('hkeyClass', wintypes.HKEY),
        ('dwHotKey', wintypes.DWORD), ('hIcon', wintypes.HANDLE),
        ('hProcess', wintypes.HANDLE)]
data = json.loads(os.environ['MUSICFULL_LINK_LAUNCH'])
shell = ctypes.WinDLL('shell32', use_last_error=True)
kernel = ctypes.WinDLL('kernel32', use_last_error=True)
ole = ctypes.WinDLL('ole32', use_last_error=True)
ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
ole.CoInitializeEx.restype = ctypes.c_long
initialized = ole.CoInitializeEx(None, 2) >= 0
shell.ShellExecuteExW.argtypes = [ctypes.POINTER(ShellInfo)]
shell.ShellExecuteExW.restype = wintypes.BOOL
kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel.WaitForSingleObject.restype = wintypes.DWORD
kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel.GetExitCodeProcess.restype = wintypes.BOOL
kernel.GetProcessId.argtypes = [wintypes.HANDLE]
kernel.GetProcessId.restype = wintypes.DWORD
kernel.CloseHandle.argtypes = [wintypes.HANDLE]
info = ShellInfo()
info.cbSize = ctypes.sizeof(info)
info.fMask = 0x40 | 0x100 | 0x400  # NOCLOSEPROCESS, NOASYNC, FLAG_NO_UI
info.lpVerb = 'open'
info.lpFile, info.lpDirectory = data['link'], data['cwd']
info.nShow = 1
if not shell.ShellExecuteExW(ctypes.byref(info)):
    raise ctypes.WinError(ctypes.get_last_error())
if not info.hProcess:
    raise RuntimeError('ShellExecuteEx did not return the diagnostic process handle.')
try:
    pid = kernel.GetProcessId(info.hProcess)
    status = kernel.WaitForSingleObject(info.hProcess, round(data['timeout'] * 1000))
    if status == 0x102:
        print(json.dumps({'timed_out': True, 'pid': pid, 'exit_code': None}), flush=True)
        sys.exit(2)
    if status != 0:
        raise ctypes.WinError(ctypes.get_last_error())
    code = wintypes.DWORD()
    if not kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code)):
        raise ctypes.WinError(ctypes.get_last_error())
    print(json.dumps({'timed_out': False, 'pid': pid, 'exit_code': code.value}), flush=True)
finally:
    kernel.CloseHandle(info.hProcess)
    if initialized:
        ole.CoUninitialize()
'''


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_qa_root(path):
    root = Path(path).resolve()
    parent = QA_PARENT.resolve()
    if root == parent or not root.is_relative_to(parent) or not root.is_dir():
        raise ValueError('Use uma instalação QA existente dentro de .test-data.')
    app = root / 'app'
    parser = read_install_marker(app)
    section = parser['MusicFullBot']
    if (section.get('AppId') != QA_APP_ID or section.get('Protocol') != str(PROTOCOL_VERSION)
            or section.get('Executable') != 'MusicFullBot.exe'):
        raise ValueError('O destino precisa ter o marcador do AppId de QA, separado da instalação real.')
    executable = (app / 'MusicFullBot.exe').resolve()
    if not executable.is_relative_to(root) or not executable.is_file():
        raise ValueError('Executável QA ausente ou fora da pasta de QA.')
    return root, executable


def validate_metadata(value, executable):
    if Path(value['target']).resolve() != executable:
        raise ValueError('O atalho não aponta para o executável QA esperado.')
    if Path(value['working_directory']).resolve() != executable.parent:
        raise ValueError('WorkingDirectory do atalho difere da pasta instalada.')
    if value.get('arguments', '').strip():
        raise ValueError('O atalho original possui argumentos inesperados.')
    icon = value.get('icon', '').rsplit(',', 1)[0].strip().strip('"')
    if not icon or Path(icon).resolve() != executable:
        raise ValueError('O ícone do atalho não aponta para o executável instalado.')


def validate_desktop_report(value):
    """The 3.1 smoke must exercise WebView2, not only the legacy Tk window."""
    if (not isinstance(value, dict) or value.get('success') is not True
            or value.get('version') != APP_VERSION or value.get('interface') != 'webview2'
            or value.get('isolated_data') is not True or value.get('ui_opened_and_closed') is not True
            or value.get('library') != 2100 or value.get('categories') != 21
            or value.get('ffmpeg') is not True):
        raise ValueError('Relatório desktop inválido: requer WebView2 3.1, dados isolados, catálogo e fechamento verificados.')
    return value


def shell_link(source, *, destination=None, arguments='', environment=None):
    if sys.platform != 'win32':
        raise RuntimeError('A inspeção COM de atalhos exige Windows.')
    payload = {'source': str(source), 'operation': 'clone' if destination else 'read',
               'destination': str(destination) if destination else '', 'arguments': arguments}
    environment = dict(environment or os.environ)
    environment['MUSICFULL_LINK_DATA'] = base64.b64encode(json.dumps(payload).encode('utf-8')).decode('ascii')
    command = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    encoded = base64.b64encode(POWERSHELL.encode('utf-16le')).decode('ascii')
    process = subprocess.run([str(command), '-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
        env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), encoding='utf-8', errors='replace')
    if process.returncode:
        raise RuntimeError('Falha ao ler/clonar atalho: ' + process.stderr[-4000:])
    return json.loads(process.stdout.lstrip('\ufeff'))


def isolated_environment(directory):
    environment = os.environ.copy()
    for variable in ('PYTHONHOME', 'PYTHONPATH', 'TCL_LIBRARY', 'TK_LIBRARY', 'VIRTUAL_ENV'):
        environment.pop(variable, None)
    # Shell links can contain a KnownFolder block relative to USERPROFILE.
    # Changing that variable makes COM/ShellExecute resolve a different EXE.
    # Isolate application data and temp files; self-test additionally redirects
    # Store.DATA before constructing the app. No real Store/profile is read.
    for variable, child in (('LOCALAPPDATA', 'local'), ('APPDATA', 'roaming'),
                            ('TEMP', 'temp'), ('TMP', 'temp')):
        path = directory / child
        path.mkdir(parents=True, exist_ok=True)
        environment[variable] = str(path)
    windows = Path(environment.get('SystemRoot', r'C:\Windows'))
    environment['PATH'] = os.pathsep.join((str(windows / 'System32'), str(windows)))
    return environment


def launch_literal_link(link, cwd, environment, timeout):
    environment = dict(environment)
    environment['MUSICFULL_LINK_LAUNCH'] = json.dumps({'link': str(link), 'cwd': str(cwd), 'timeout': timeout})
    process = subprocess.run([sys.executable, '-c', LAUNCH_HELPER], cwd=cwd, env=environment,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout + 15,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), encoding='utf-8', errors='replace')
    if process.returncode and not process.stdout.strip():
        raise RuntimeError('Falha ao abrir .lnk literal: ' + process.stderr[-4000:])
    value = json.loads(process.stdout)
    value.update(helper_exit_code=process.returncode, helper_stderr=process.stderr[-4000:])
    return value


def _run_checks(qa_root, *, execute=False, timeout=90, reader=shell_link, launcher=launch_literal_link,
                runtime_directory=None):
    root, executable = validate_qa_root(qa_root)
    links = sorted((root / 'shortcuts').rglob('*.lnk'))
    if len(links) != 2:
        raise ValueError('São esperados dois atalhos QA: área de trabalho e menu Iniciar.')
    for link in links:
        if not link.resolve().is_relative_to(root):
            raise ValueError('Atalho QA fora da pasta controlada.')
    report = {'success': False, 'mode': 'execute-diagnostic-clones' if execute else 'inspect-only',
              'production_shortcuts_modified': False, 'qa_appid': QA_APP_ID, 'links': []}
    diagnostic = root / 'shortcut-diagnostics' / uuid.uuid4().hex
    if execute:
        diagnostic.mkdir(parents=True)
        environment = isolated_environment(runtime_directory)
        foreign_cwd = diagnostic / 'foreign-cwd'
        foreign_cwd.mkdir()
    for index, link in enumerate(links, 1):
        original = sha256(link)
        metadata = reader(link)
        validate_metadata(metadata, executable)
        record = {'shortcut': link.relative_to(root).as_posix(), 'sha256': original,
                  'target_valid': True, 'working_directory_valid': True, 'icon_valid': True,
                  'original_arguments_empty': True, 'original_metadata': metadata}
        if execute:
            clone = diagnostic / f'diagnostic-{index}.lnk'
            output = diagnostic / f'diagnostic-{index}.json'
            arguments = subprocess.list2cmdline(['--self-test-report', str(output)])
            cloned = reader(link, destination=clone, arguments=arguments)
            if (Path(cloned['target']).resolve() != executable or cloned['arguments'] != arguments
                    or Path(cloned['working_directory']).resolve() != executable.parent):
                raise RuntimeError('O clone do atalho não preservou target/CWD/argumentos diagnósticos: ' + repr(cloned))
            started = time.perf_counter()
            outcome = launcher(clone, foreign_cwd, environment, timeout)
            record.update(outcome, seconds=round(time.perf_counter() - started, 3),
                          opened_literal_lnk=True, launcher_foreign_cwd=True,
                          python_removed_from_path=True, native_profile_resolution_preserved=True,
                          isolated_app_data=True, clone_metadata=cloned,
                          report=output.relative_to(root).as_posix())
            if outcome.get('timed_out'):
                # Do not kill a process or conceal it. Preserve PID for the
                # operator; this runner never starts native installation work.
                report['links'].append(record)
                report['error'] = 'O autoclose não terminou no prazo; consulte o PID registrado.'
                return report
            result = json.loads(output.read_text(encoding='utf-8'))
            record['self_test'] = result
            try:
                validate_desktop_report(result)
            except ValueError as error:
                record['report_error'] = str(error)
            if (outcome.get('exit_code') != 0 or outcome.get('helper_exit_code') != 0
                    or outcome.get('helper_stderr', '').strip()
                    or record.get('report_error')):
                report['links'].append(record)
                report['error'] = 'O diagnóstico do atalho falhou.'
                return report
        if sha256(link) != original:
            raise RuntimeError('O atalho original foi alterado durante a verificação.')
        record['original_unchanged'] = True
        report['links'].append(record)
    report['success'] = True
    return report


def run_checks(qa_root, *, execute=False, timeout=90, reader=shell_link, launcher=launch_literal_link):
    if not execute:
        return _run_checks(qa_root, reader=reader, launcher=launcher)
    # Chromium creates deep profile paths. Keep its disposable environment
    # under the normal short TEMP, not QAroot/UUID/shortcut-diagnostics/UUID.
    # Links and reports stay in QAroot; this directory is ours and is always
    # removed after the diagnostic child has exited.
    with tempfile.TemporaryDirectory(prefix='mf-lnk-') as temporary:
        return _run_checks(qa_root, execute=True, timeout=timeout, reader=reader, launcher=launcher,
                           runtime_directory=Path(temporary).resolve())


def check_shortcuts(qa_root, execute=True, timeout=90):
    """QA integration API: validates QA AppId before optional GUI diagnostics."""
    return run_checks(qa_root, execute=execute, timeout=timeout)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qa-root', type=Path, required=True)
    parser.add_argument('--execute', action='store_true', help='Open diagnostic cloned .lnk files; GUI opens and autocloses.')
    parser.add_argument('--timeout', type=float, default=90)
    parser.add_argument('--report', type=Path, help='JSON report inside QAroot, outside app/shortcuts/personal data.')
    args = parser.parse_args(argv)
    if not 5 <= args.timeout <= 300:
        parser.error('--timeout precisa ficar entre 5 e 300 segundos.')
    root, _ = validate_qa_root(args.qa_root)
    destination = (args.report or root / ('shortcuts-execution-report.json' if args.execute else
                                         'shortcuts-inspection-report.json')).resolve()
    if (not destination.is_relative_to(root) or destination.suffix.casefold() != '.json'
            or any(destination.is_relative_to(root / part) for part in
                   ('app', 'shortcuts', 'personal', 'roaming', 'browser-profile'))):
        parser.error('--report precisa ser um JSON dentro de QAroot, fora dos arquivos instalados e pessoais.')
    try:
        report = check_shortcuts(root, execute=args.execute, timeout=args.timeout)
    except Exception as error:
        report = {'success': False, 'error': f'{type(error).__name__}: {error}', 'gui_requested': args.execute}
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

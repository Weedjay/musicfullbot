"""Verify the frozen visual setup and its child engine with isolated QA data.

The native phase requires a separate QA_MODE engine, whose AppId and shortcuts
are distinct from production. The supplied setup must never be run normally by
this checker. Production installation/data are never used.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import winreg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from installer.engine import read_install_marker
from installer.engine.protocol import QA_APP_ID

KEY = rf'Software\Microsoft\Windows\CurrentVersion\Uninstall\{QA_APP_ID}_is1'


def registration():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            return Path(winreg.QueryValueEx(key, 'InstallLocation')[0]).resolve()
    except FileNotFoundError:
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--setup', type=Path, required=True)
    parser.add_argument('--qa-engine', type=Path)
    args = parser.parse_args()
    executable = args.setup.resolve()
    assert executable.is_file()
    if args.qa_engine and registration() is not None:
        raise ValueError('A QA AppId already exists; refusing to modify another test run.')
    root = (ROOT / '.test-data/i32' / ('f-' + uuid.uuid4().hex[:8])).resolve()
    root.mkdir(parents=True)
    environment = os.environ.copy()
    windows = Path(environment.get('SystemRoot', r'C:\Windows'))
    environment.update(LOCALAPPDATA=str(root / 'local'), APPDATA=str(root / 'roaming'),
                       PATH=os.pathsep.join((str(windows / 'System32'), str(windows))))
    for name in ('PYTHONHOME', 'PYTHONPATH', 'TCL_LIBRARY', 'TK_LIBRARY', 'VIRTUAL_ENV'):
        environment.pop(name, None)
    result = {'success': False, 'setup': str(executable), 'root': str(root),
              'python_removed_from_path': True, 'foreign_cwd': True, 'checks': []}

    def run(arguments, output):
        started = time.perf_counter()
        process = subprocess.run([str(executable), *map(str, arguments)], cwd=root, env=environment,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=240,
            creationflags=subprocess.CREATE_NO_WINDOW)
        value = json.loads(output.read_text(encoding='utf-8'))
        assert process.returncode == 0 and value['success'], (process.returncode, value)
        assert not process.stderr.strip(), process.stderr.decode('utf-8', errors='replace')
        return {'success': True, 'exit_code': process.returncode, 'stderr_empty': True,
                'seconds': round(time.perf_counter()-started, 3), 'report': value}

    try:
        for scale in (1, 1.25, 1.5):
            output = root / f'ui-{scale}.json'
            record = run(('--self-test-report', output, '--scale', scale), output)
            result['checks'].append({'name': 'ui', 'scale': scale, **record})
            print(json.dumps({'name': 'ui', 'scale': scale, 'success': True}), flush=True)
        if args.qa_engine:
            output = root / 'engine-and-child.json'
            record = run(('--self-test-engine-report', output, '--qa-engine', args.qa_engine.resolve(),
                          '--qa-root', root), output)
            assert record['report']['frozen'] and record['report']['qa_mode']
            assert record['report']['installed_app_child_check']['success']
            result['checks'].append({'name': 'engine-and-finish-child', **record})
            print(json.dumps({'name': 'engine-and-finish-child', 'success': True}), flush=True)
        result['success'] = True
    finally:
        if args.qa_engine:
            registered = registration()
            destination = root / 'frozen-app'
            # Even when a diagnostic fails, clean ONLY a confirmed QA install
            # owned by this new root. Leave any unknown registration untouched.
            if registered == destination.resolve():
                marker = read_install_marker(destination)
                if marker['MusicFullBot']['AppId'] != QA_APP_ID:
                    raise ValueError('Unexpected AppId in QA cleanup.')
                uninstaller = (destination / 'unins000.exe').resolve()
                assert uninstaller.is_relative_to(root) and uninstaller.is_file()
                cleanup = subprocess.run([str(uninstaller), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
                    '/LOG=' + str(root / 'uninstall.log')], cwd=root, env=environment,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)
                result['cleanup'] = {'exit_code': cleanup.returncode, 'qa_registration_remaining': str(registration())}
                assert cleanup.returncode == 0 and registration() is None
            elif registered is not None:
                result['success'] = False
                result['cleanup'] = {'error': 'Unknown QA registration left untouched.'}
        (root / 'report.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print('Frozen setup QA report: ' + str(root / 'report.json'), flush=True)


if __name__ == '__main__':
    main()

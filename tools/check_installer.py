"""Real Windows installer QA, restricted to a new directory below .test-data.

Uses the separately compiled QA AppId and redirected shortcuts. Never installs
the production AppId. Does not connect to Musicful or read a personal Store.
"""
import argparse
import configparser
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import uuid
import winreg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from installer.engine import QaOptions, read_install_marker, run_install
from installer.engine.protocol import QA_APP_ID, QA_APP_MUTEX, MARKER_NAME, APP_VERSION
from installer.build.check_shortcuts import validate_desktop_report
from musicfull.installation import application_session

KEY = rf'Software\Microsoft\Windows\CurrentVersion\Uninstall\{QA_APP_ID}_is1'


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def registry():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            return {name: winreg.QueryValueEx(key, name)[0] for name in ('InstallLocation', 'DisplayVersion')}
    except FileNotFoundError:
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', type=Path, required=True)
    parser.add_argument('--browser', action='store_true')
    parser.add_argument('--previous-engine', type=Path)
    parser.add_argument('--skip-runtime', action='store_true')
    parser.add_argument('--resume-root', type=Path,
        help='Retomar somente o QA AppId já instalado abaixo de .test-data/installer-3.1.')
    args = parser.parse_args()
    assert args.engine.is_file()
    if registry() is not None and not args.resume_root:
        raise RuntimeError('Existing QA AppId found. Refusing to change or remove a pre-existing QA installation.')
    parent = (ROOT / '.test-data/installer-3.1').resolve()
    parent.mkdir(parents=True, exist_ok=True)
    qa = args.resume_root.resolve() if args.resume_root else parent / uuid.uuid4().hex
    if qa == parent or not qa.is_relative_to(parent):
        raise ValueError('QA root outside the permitted test directory.')
    if args.resume_root:
        registered = registry()
        if not registered or Path(registered['InstallLocation']).resolve() != (qa / 'app').resolve():
            raise ValueError('Resume must match the existing QA AppId installation exactly.')
    else:
        qa.mkdir()
    destination = qa / 'app'
    options = QaOptions(qa)
    report_path = qa / 'report.json'
    report = json.loads(report_path.read_text(encoding='utf-8')) if args.resume_root else {
        'success': False, 'root': str(qa), 'production_appid_used': False,
        'actual_windows': sys.getwindowsversion().build, 'stages': []}
    report['success'] = False
    music = qa / 'personal/music/1.mp3'
    history = qa / 'personal/MusicFull Bot/history.json'
    for path, data in ((music, b'QA music preservation fixture'), (history, b'{"qa":"keep"}')):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    original_data = {str(path): sha(path) for path in (music, history)}

    def record(name, value):
        report['stages'].append({'name': name, **value})
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'name': name, **value}, ensure_ascii=False), flush=True)

    def install(name, cancel_at=None, dest=destination, engine=None):
        events, cancel = [], threading.Event()
        def status(event):
            events.append(event)
            if cancel_at is not None and event.phase == 'copying' and event.percent is not None and cancel_at <= event.percent < 95:
                cancel.set()
        start = time.perf_counter()
        result = run_install(dest, True, status, cancel, engine_path=(engine or args.engine).resolve(), qa_options=options)
        record(name, {'success': result.success, 'cancelled': result.cancelled,
            'exit_code': result.exit_code, 'message': result.message, 'log': str(result.log_path),
            'seconds': round(time.perf_counter()-start, 3),
            'events': len(events), 'phases': list(dict.fromkeys(event.phase for event in events)),
            'measured_percentages': sorted(set(event.percent for event in events if event.percent is not None)),
            'cancel_requested': cancel.is_set()})
        return result

    def personal_preserved():
        assert all(sha(Path(path)) == digest for path, digest in original_data.items())

    try:
        if args.previous_engine and not args.resume_root:
            prior = install('previous-package-fixture-install', engine=args.previous_engine)
            assert prior.exit_code == 0 and not prior.success and not prior.cancelled
            marker = read_install_marker(destination)
            previous_version = marker['MusicFullBot']['Version']
            assert previous_version and previous_version != APP_VERSION
            assert registry()['DisplayVersion'] == previous_version
            record('previous-package-fixture', {'native_install_completed': True,
                'package_version': previous_version, 'payload_is_current_app_fixture': True,
                'note': 'Not a historical release; tests the real native package-version upgrade.'})
        if args.resume_root:
            # The package version can stay the same while a release candidate
            # changes. Install the supplied engine before testing its links/UI.
            first = install('resume-upgrade-current-payload')
        else:
            first = install('upgrade-from-previous-package' if args.previous_engine else 'fresh-install')
        assert first.success, first
        songs = qa / 'personal/Documents/MusicFull Bot/songs'
        assert songs.is_dir(), 'Installer did not create the redirected Documents songs directory'
        marker = read_install_marker(destination)
        assert Path(marker['MusicFullBot']['SongsDirectory']).resolve() == songs.resolve()
        document_music = songs / 'Trap/keep.mp3'
        document_music.parent.mkdir(exist_ok=True)
        document_music.write_bytes(b'User-organized songs preservation fixture')
        original_data[str(document_music)] = sha(document_music)
        record('documents-songs-created', {'success': True, 'relative_path': str(songs.relative_to(qa)),
            'user_subfolder_created': 'Trap', 'marker_unicode_supported': True})
        user_file = destination / 'my-music/do-not-delete.mp3'
        user_file.parent.mkdir(exist_ok=True)
        user_file.write_bytes(b'Unowned user music inside app directory - keep')
        original_data[str(user_file)] = sha(user_file)
        assert registry()['DisplayVersion'] == APP_VERSION
        assert (destination / MARKER_NAME).is_file()
        links = list((qa / 'shortcuts').rglob('*.lnk'))
        assert len(links) == 2, links
        record('shortcuts-created', {'count': len(links), 'paths': [str(path.relative_to(qa)) for path in links]})
        if not args.skip_runtime:
            from installer.build.check_shortcuts import check_shortcuts
            shortcuts_result = check_shortcuts(qa, execute=True)
            assert shortcuts_result['success'], shortcuts_result
            record('literal-shortcuts-opened', shortcuts_result)
            environment = os.environ.copy()
            environment.update(LOCALAPPDATA=str(qa / 'personal'), APPDATA=str(qa / 'roaming'),
                PATH=os.pathsep.join([os.environ.get('SystemRoot', 'C:\\Windows') + '\\System32',
                                      os.environ.get('SystemRoot', 'C:\\Windows')]))
            for variable in ('PYTHONHOME', 'PYTHONPATH', 'TCL_LIBRARY', 'TK_LIBRARY', 'VIRTUAL_ENV'):
                environment.pop(variable, None)
            other = qa / 'foreign-cwd'
            other.mkdir(exist_ok=True)
            for flag, name in [('--self-test-report', 'installed-runtime')] + ([('--self-test-browser-report', 'installed-browser')] if args.browser else []):
                target = qa / f'{name}.json'
                process = subprocess.run([str(first.app_path), flag, str(target)], cwd=other, env=environment,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                value = json.loads(target.read_text(encoding='utf-8'))
                assert process.returncode == 0 and value['success'], (process.returncode, value)
                if flag == '--self-test-report':
                    validate_desktop_report(value)
                assert not process.stderr.strip(), process.stderr.decode('utf-8', errors='replace')
                record(name, {'success': True, 'python_removed_from_path': True,
                              'foreign_cwd': True, 'stderr_empty': True, 'result': value})
        personal_preserved()
        with application_session(QA_APP_MUTEX):
            blocked = install('running-app-blocked')
            assert not blocked.success and not blocked.cancelled and blocked.exit_code == 7
        # Mutate only a package-owned license to prove cancellation restores
        # the OLD bytes rather than merely leaving equivalent executable code.
        previous = destination / 'LICENSES/InnoSetup-LICENSE.txt'
        previous.write_bytes(b'QA previous installation content - restore me exactly\r\n')
        old_hash = sha(previous)
        update_cancel = install('upgrade-cancel', cancel_at=5)
        assert update_cancel.cancelled and not update_cancel.success, update_cancel
        assert sha(previous) == old_hash, 'Previous file bytes not restored'
        assert registry()['DisplayVersion'] == APP_VERSION
        assert len(list((qa / 'shortcuts').rglob('*.lnk'))) == 2
        personal_preserved()
        updated = install('upgrade-retry')
        assert updated.success, updated
        assert sha(previous) != old_hash, 'New payload not installed'
        assert len(list((qa / 'shortcuts').rglob('*.lnk'))) == 2
        assert len(list(destination.glob('unins*.exe'))) == 1
        relocated = install('relocation-blocked', dest=qa / 'other-app')
        assert not relocated.success and not (qa / 'other-app/MusicFullBot.exe').exists()
        uninstaller = (destination / 'unins000.exe').resolve()
        assert uninstaller.is_relative_to(qa) and uninstaller.is_file()
        outcome = subprocess.run([str(uninstaller), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
            '/LOG=' + str(qa / 'uninstall.log')], cwd=qa, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW)
        assert outcome.returncode == 0
        # Inno can finish deletion via a helper after its parent returns.
        deadline = time.monotonic() + 10
        while (destination / 'MusicFullBot.exe').exists() and time.monotonic() < deadline:
            time.sleep(.1)
        assert registry() is None
        assert not list((qa / 'shortcuts').rglob('*.lnk'))
        assert not (destination / 'MusicFullBot.exe').exists()
        assert songs.is_dir()
        personal_preserved()
        record('uninstall-preserves-personal-data', {'success': True, 'exit_code': outcome.returncode})
        fresh_destination = qa / 'fresh-cancel-app'
        cancelled = install('fresh-partial-cancel', cancel_at=5, dest=fresh_destination)
        assert cancelled.cancelled and not cancelled.success
        assert registry() is None
        assert not (fresh_destination / 'MusicFullBot.exe').exists()
        assert not list((qa / 'shortcuts').rglob('*.lnk'))
        personal_preserved()
        report['success'] = True
    finally:
        report['qa_registration_remaining'] = registry()
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print('QA report: ' + str(report_path), flush=True)


if __name__ == '__main__':
    main()

"""Explicit native QA fixture; never discovered/executed by the unit suite.

Requires --run-native-qa, the exclusive QA AppId to be unused, and a root under
this workspace's .test-data. Installs only dummy payload files, never launches
the dummy EXE, never accesses production AppId/Documents/Desktop/profile data.
"""

import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from installer.engine import QaOptions, read_install_marker, run_install
from installer.engine import controller, snapshot as snapshots
from installer.engine.protocol import OWNED_FILES_NAME, QA_APP_ID


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run-native-qa', action='store_true', required=True)
    parser.add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    if not root.is_relative_to((ROOT/'.test-data').resolve()) or root.exists():
        raise ValueError('Use a NEW fixture root below workspace/.test-data.')
    if snapshots.registry_tree(QA_APP_ID) is not None:
        raise RuntimeError('QA AppId already occupied. Refusing to change that installation.')
    root.mkdir(parents=True)
    payload, build, qa = root/'payload', root/'build', root/'qa'
    for directory in (payload/'data', payload/'LICENSES', build, qa):
        directory.mkdir(parents=True)
    (payload/'MusicFullBot.exe').write_bytes(b'Native QA dummy file; DO NOT EXECUTE.\r\n')
    (payload/'LICENSES/InnoSetup-LICENSE.txt').write_bytes(b'QA package license fixture\r\n')
    for index in range(64):
        (payload/'data'/f'chunk-{index:03d}.bin').write_bytes(os.urandom(512*1024))
    engine = build/'fixture-engine.exe'
    command = [str(ROOT/'.tools/InnoSetup/ISCC.exe'), '/DQA_MODE', '/DQA_FILE_DELAY_MS=15', '/DQA_PREPARE_DELAY_MS=200',
               f'/DPayloadDir={payload}', f'/DEngineOutputDir={build}', '/DEngineBaseName=fixture-engine',
               str(ROOT/'installer/engine/musicfull.iss')]
    with (root/'compile.log').open('w', encoding='utf-8') as log:
        process = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
    assert process.returncode == 0, root/'compile.log'
    report = {'success': False, 'production_app_id_used': False, 'real_documents_used': False,
              'app_executed': False, 'fixture_delay_qa_only_ms_per_file': 15, 'cases': []}
    options = QaOptions(qa)
    created = []
    native_popen = subprocess.Popen
    def launch(*args, **kwargs):
        process = native_popen(*args, **kwargs)
        created.append(process)
        return process
    def save():
        (root/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str)+'\n', encoding='utf-8')
    def install(name, destination, cancel=False, early=False):
        request = threading.Event()
        events, cancellation = [], {}
        installer_index = len(created)
        def status(value):
            events.append(asdict(value))
            if early and value.phase == 'preparing' and not request.is_set():
                cancellation.update(phase=value.phase, installer_alive=created[installer_index].poll() is None)
                request.set()
            if cancel and not request.is_set() and value.phase == 'copying' and value.percent is not None and 5 <= value.percent < 100:
                cancellation.update(percent=value.percent, installer_alive=created[installer_index].poll() is None)
                keep = destination/'user-music/KEEP.mp3'
                keep.parent.mkdir(exist_ok=True)
                keep.write_bytes(b'User file not owned by the installer')
                request.set()
        started = time.perf_counter()
        result = run_install(destination, True, status, request, engine, options)
        value = {'name': name, 'seconds': round(time.perf_counter()-started, 3),
                 'result': asdict(result), 'cancellation': cancellation, 'events': events}
        report['cases'].append(value)
        save()
        print(json.dumps({'case': name, 'success': result.success, 'cancelled': result.cancelled,
                          'exit': result.exit_code, 'seconds': value['seconds'], 'cancellation': cancellation}), flush=True)
        if cancel or early:
            assert request.is_set() and cancellation['installer_alive'], 'Cancel must occur during real native copy.'
            assert not any(item['event'] == 'completed' for item in events), 'No completed UI event while cancelling.'
        return result
    destination = qa/'installed'
    try:
        with patch.object(controller.subprocess, 'Popen', side_effect=launch):
            early_destination = qa/'early-cancel'
            early = install('early-cancel-during-preparation', early_destination, early=True)
            assert early.cancelled and not early.success, early
            assert not early_destination.exists() and snapshots.registry_tree(QA_APP_ID) is None
            assert not (qa/'personal/Documents/MusicFull Bot/songs').exists()
            fresh = qa/'fresh-cancel'
            cancelled = install('fresh-cancel-at-five-percent', fresh, cancel=True)
            assert cancelled.cancelled and not cancelled.success, cancelled
            assert not (fresh/'MusicFullBot.exe').exists() and snapshots.registry_tree(QA_APP_ID) is None
            assert (fresh/'user-music/KEEP.mp3').read_bytes() == b'User file not owned by the installer'
            assert not list((qa/'shortcuts').rglob('*.lnk'))
            first = install('fresh-install-for-upgrade', destination)
            assert first.success, first
            license = destination/'LICENSES/InnoSetup-LICENSE.txt'
            license.write_bytes(b'Previous user-edited package-owned license bytes\r\n')
            old_hash = sha(license)
            old_registry = snapshots.registry_tree(QA_APP_ID)
            # Simulate an older package not containing this particular file.
            new_file = destination/'data/chunk-063.bin'
            new_file.unlink()
            owned = destination/OWNED_FILES_NAME
            owned.write_text('\n'.join(line for line in owned.read_text(encoding='utf-8').splitlines()
                                       if line.replace('\\', '/') != 'data/chunk-063.bin')+'\n', encoding='utf-8')
            document_song = qa/'personal/Documents/MusicFull Bot/songs/Trap/KEEP.mp3'
            document_song.parent.mkdir(parents=True, exist_ok=True)
            document_song.write_bytes(b'Preserve redirected Documents songs')
            rolled_back = install('upgrade-cancel-at-five-percent', destination, cancel=True)
            assert rolled_back.cancelled and not rolled_back.success, rolled_back
            assert sha(license) == old_hash
            assert not new_file.exists(), 'New package-only file must be removed before restoring old state.'
            assert snapshots.registry_tree(QA_APP_ID) == old_registry
            assert len(list((qa/'shortcuts').rglob('*.lnk'))) == 2
            assert document_song.read_bytes() == b'Preserve redirected Documents songs'
            assert (destination/'user-music/KEEP.mp3').is_file()
            cleanup = qa/'cleanup'
            cleanup.mkdir()
            controller._compensating_uninstall(destination, cleanup, options)
            assert snapshots.registry_tree(QA_APP_ID) is None and not (destination/'MusicFullBot.exe').exists()
            assert (destination/'user-music/KEEP.mp3').is_file() and document_song.is_file()
            report['success'] = True
    finally:
        report['qa_registry_remaining'] = snapshots.registry_tree(QA_APP_ID) is not None
        report['native_processes_remaining'] = [process.pid for process in created if process.poll() is None]
        save()
    print(json.dumps({'success': report['success'], 'report': str(root/'report.json'),
                      'qa_registry_remaining': report['qa_registry_remaining']}), flush=True)


if __name__ == '__main__':
    main()

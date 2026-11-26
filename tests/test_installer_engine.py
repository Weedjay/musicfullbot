"""Installer contracts using temporary files and fake processes; never install."""

from contextlib import ExitStack
import ctypes
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from installer.engine import controller, read_install_marker
from installer.engine import snapshot as snapshot_module
from installer.engine import protocol as protocol_module
from installer.engine.protocol import APP_ID, APP_VERSION, MARKER_NAME, OWNED_FILES_NAME, QA_APP_ID, InstallEvent, StatusReader


def event(session='session', sequence=1, kind='progress', **extra):
    value = dict(schema=1, session=session, sequence=sequence, event=kind, phase='copying',
                 message='Copiando arquivos e ações ☃', current=50, total=100, percent=50, cancelable=True)
    value.update(extra)
    return value


class StatusProtocolTests(unittest.TestCase):
    def test_partial_utf8_line_waits_for_newline(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'status.jsonl'
            encoded = json.dumps(event(), ensure_ascii=False).encode('utf-8') + b'\n'
            split = encoded.index('☃'.encode('utf-8')) + 1
            path.write_bytes(encoded[:split])
            reader = StatusReader(path, 'session')
            self.assertEqual(reader.read(), [])
            with path.open('ab') as stream:
                stream.write(encoded[split:])
            self.assertEqual(reader.read()[0].message, 'Copiando arquivos e ações ☃')
            self.assertEqual(reader.read(), [])

    def test_wrong_session_duplicate_and_out_of_order_events_are_ignored(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'status.jsonl'
            records = [event('old'), event(sequence=2), event(sequence=2), event(sequence=1), event(sequence=3)]
            path.write_text('\n'.join(json.dumps(value) for value in records)+'\n', encoding='utf-8')
            reader = StatusReader(path, 'session')
            self.assertEqual([item.sequence for item in reader.read()], [2, 3])

    def test_invalid_json_and_values_do_not_become_success(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'status.jsonl'
            records = [event(sequence=True), event(percent=101), event(current=101), event(cancelable='yes')]
            path.write_text('not json\n'+'\n'.join(json.dumps(value) for value in records)+'\n', encoding='utf-8')
            reader = StatusReader(path, 'session')
            self.assertEqual(reader.read(), [])
            self.assertEqual(reader.invalid_lines, 5)

    def test_indeterminate_progress_is_explicit(self):
        value = InstallEvent.from_dict(event(current=None, total=None, percent=None), 'session')
        self.assertIsNone(value.percent)
        self.assertIsNone(value.total)

    def test_io_error_does_not_escape_status_observation(self):
        reader = StatusReader('fixture-status.jsonl', 'session')
        with patch.object(protocol_module, '_shared_status_stream', side_effect=OSError('fixture sharing error')):
            self.assertEqual(reader.read(), [])
        self.assertIn('sharing error', reader.read_error)

    @unittest.skipUnless(os.name == 'nt', 'Native Windows file-sharing contract')
    def test_shared_reader_allows_append_and_rename(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'status.jsonl'
            path.write_bytes(b'previous\n')
            with protocol_module._shared_status_stream(path) as reader:
                with path.open('ab') as writer:
                    writer.write(b'appended\n')
                renamed = path.with_suffix('.old')
                path.rename(renamed)
                path.write_bytes(b'replaced\n')
                self.assertEqual(reader.read(), b'previous\nappended\n')
            self.assertEqual(path.read_bytes(), b'replaced\n')

    def test_oversized_line_is_bounded_and_next_valid_line_survives(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'status.jsonl'
            path.write_bytes(b'x'*2000+b'\n'+json.dumps(event(sequence=2)).encode()+b'\n')
            reader = StatusReader(path, 'session')
            reader.MAX_LINE_BYTES, reader.MAX_READ_BYTES = 512, 256
            events = []
            for _ in range(20):
                events.extend(reader.read())
                self.assertLessEqual(len(reader.pending), reader.MAX_LINE_BYTES)
            self.assertEqual([item.sequence for item in events], [2])


class FakeProcess:
    def __init__(self, code=0, ticks=1, action=None):
        self.returncode = code
        self.ticks = ticks
        self.calls = 0
        self.action = action

    def poll(self):
        self.calls += 1
        if self.action:
            self.action(self.calls)
        return None if self.calls <= self.ticks else self.returncode

    def terminate(self):
        raise AssertionError('Native installation must never be terminated.')

    kill = terminate


class InstallerControllerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.engine = self.root / 'native engine.exe'
        self.engine.write_bytes(b'compile fixture only')
        self.destination = self.root / 'installed app'
        self.run_number = 0
        self.stack = ExitStack()
        self.stack.enter_context(patch.object(controller, '_mutex_exists', return_value=False))
        self.stack.enter_context(patch.object(controller, '_registered_install_dir', return_value=None))
        self.stack.enter_context(patch.object(controller.time, 'sleep'))
        self.stack.enter_context(patch.dict(os.environ, {'LOCALAPPDATA': str(self.root / 'data')}))
        self.stack.enter_context(patch.object(controller.tempfile, 'mkdtemp', side_effect=self.make_session))
        self.stack.enter_context(patch.object(snapshot_module, 'registry_tree', return_value=None))
        self.stack.enter_context(patch.object(snapshot_module, 'restore_registry'))
        self.stack.enter_context(patch.object(snapshot_module, 'shortcut_paths', return_value=[self.root/'menu.lnk', self.root/'desktop.lnk']))
        self.addCleanup(self.stack.close)
        self.addCleanup(self.temporary.cleanup)

    def make_session(self, **kwargs):
        self.run_number += 1
        path = self.root / f'session-{self.run_number}'
        path.mkdir()
        return str(path)

    def marker(self, **overrides):
        values = dict(AppId=APP_ID, Version=APP_VERSION, Protocol='1', Executable='MusicFullBot.exe')
        values.update(overrides)
        self.destination.mkdir(exist_ok=True)
        (self.destination / 'MusicFullBot.exe').write_bytes(b'test app')
        (self.destination / MARKER_NAME).write_text('[MusicFullBot]\n'+'\n'.join(f'{key}={value}' for key, value in values.items()), encoding='utf-8')
        (self.destination / OWNED_FILES_NAME).write_text('MusicFullBot.exe\n', encoding='utf-8')

    def fake_start(self, completed=True, code=0, records=None):
        def start(command, **kwargs):
            args = {part.split('=', 1)[0]: part.split('=', 1)[1] for part in command if '=' in part}
            session = args['/MFSESSION']
            values = records if records is not None else [event(session=session, kind='completed' if completed else 'progress')]
            Path(args['/MFSTATUS']).write_text('\n'.join(json.dumps(value) for value in values)+'\n', encoding='utf-8')
            return FakeProcess(code)
        return start

    def run_install(self, callback=None, cancel=None, shortcut=True, qa=None, **options):
        return controller.run_install(self.destination, shortcut, callback, cancel or threading.Event(), self.engine, qa, **options)

    def test_default_path_resolution_never_probes_and_preserves_registered_path(self):
        with patch.object(controller, '_probe_install_writable') as probe, patch.object(controller, '_registered_install_dir', return_value=self.destination):
            self.assertEqual(controller.default_install_dir(), self.destination)
        probe.assert_not_called()
        with patch.dict(os.environ, {'SystemDrive': 'Z:'}), patch.object(controller, '_probe_install_writable') as probe:
            self.assertEqual(controller.default_install_dir(), Path(r'Z:\MusicFull Bot'))
        probe.assert_not_called()

    def test_default_permission_failure_falls_back_before_native_mutations(self):
        preferred, fallback = self.root/'preferred', self.root/'fallback'
        self.destination = preferred
        observed = []
        def start(command, **kwargs):
            target = next(value.split('=', 1)[1] for value in command if value.startswith('/DIR='))
            self.assertEqual(Path(target), fallback.resolve())
            self.destination = Path(target)
            self.marker()
            return self.fake_start()(command, **kwargs)
        with patch.object(controller, '_fresh_install_dir', return_value=preferred), patch.object(controller, '_fallback_install_dir', return_value=fallback), patch.object(controller, '_probe_install_writable', side_effect=[PermissionError('preferred denied'), None]) as probe, patch.object(controller.subprocess, 'Popen', side_effect=start):
            result = self.run_install(observed.append, allow_default_fallback=True)
        self.assertTrue(result.success)
        self.assertEqual(result.app_path.parent, fallback.resolve())
        self.assertEqual([call.args[0] for call in probe.call_args_list], [preferred.resolve(), fallback.resolve()])
        self.assertTrue(any(value.phase == 'destination-fallback' and str(fallback.resolve()) in value.message for value in observed))
        self.assertFalse(preferred.exists())

    def test_explicit_custom_path_is_never_silently_changed(self):
        with patch.object(controller, '_fresh_install_dir', return_value=self.destination), patch.object(controller, '_probe_install_writable') as probe, patch.object(controller.subprocess, 'Popen', side_effect=PermissionError('native destination denied')):
            result = self.run_install(allow_default_fallback=False)
        probe.assert_not_called()
        self.assertEqual(result.app_path.parent, self.destination.resolve())
        self.assertFalse(result.success)

    def test_registered_install_is_never_subject_to_default_fallback(self):
        with patch.object(controller, '_fresh_install_dir', return_value=self.destination), patch.object(controller, '_registered_install_dir', return_value=self.destination), patch.object(controller, '_probe_install_writable') as probe, patch.object(controller.subprocess, 'Popen', side_effect=PermissionError('native destination denied')):
            result = self.run_install(allow_default_fallback=True)
        probe.assert_not_called()
        self.assertEqual(result.app_path.parent, self.destination.resolve())

    def test_write_probe_removes_only_created_probe_directories(self):
        target = self.root/'new-probe/inside/app'
        controller._probe_install_writable(target)
        self.assertFalse((self.root/'new-probe').exists())
        existing = self.root/'existing-probe'
        existing.mkdir()
        user_file = existing/'keep.txt'
        user_file.write_bytes(b'keep')
        controller._probe_install_writable(existing)
        self.assertEqual(list(existing.iterdir()), [user_file])
        self.assertEqual(user_file.read_bytes(), b'keep')

    def test_write_probe_permission_failure_cleans_created_empty_directory(self):
        target = self.root/'denied-probe/app'
        with patch.object(controller.tempfile, 'NamedTemporaryFile', side_effect=PermissionError('fixture permission')):
            with self.assertRaises(PermissionError):
                controller._probe_install_writable(target)
        self.assertFalse((self.root/'denied-probe').exists())

    def test_unicode_marker_and_legacy_marker_share_the_same_reader(self):
        self.marker()
        self.assertEqual(read_install_marker(self.destination)['MusicFullBot']['Version'], APP_VERSION)
        path = self.destination/MARKER_NAME
        songs = str(self.root/'José/Documentos/MusicFull Bot/songs')
        text = path.read_text(encoding='utf-8')+'\nSongsDirectory='+songs+'\n'
        path.write_text(text, encoding='utf-16')
        self.assertEqual(read_install_marker(self.destination)['MusicFullBot']['SongsDirectory'], songs)
        self.assertTrue(controller._managed_destination(self.destination, None))
        self.assertTrue(controller._verify_product(self.destination, None))

    def test_success_requires_native_done_exit_and_matching_product(self):
        self.marker()
        observed = []
        with patch.object(controller.subprocess, 'Popen', side_effect=self.fake_start()) as start:
            result = self.run_install(observed.append)
        self.assertTrue(result.success)
        self.assertFalse(result.cancelled)
        self.assertIsInstance(observed[0], InstallEvent)
        self.assertTrue(result.session_dir.is_dir())
        self.assertTrue(result.status_path.is_file())
        self.assertTrue(result.log_path.is_file())
        start.assert_called_once()  # The engine does not open the installed app.

    def test_exit_zero_without_done_is_not_success(self):
        self.marker()
        with patch.object(controller.subprocess, 'Popen', side_effect=self.fake_start(completed=False)):
            self.assertFalse(self.run_install().success)

    def test_fresh_committed_previous_fixture_keeps_its_uninstall_registration(self):
        state = {'tree': None}
        previous_tree = {'values': [['DisplayVersion', '2.9.9', 1]], 'children': {}}
        def start(command, **kwargs):
            self.marker(Version='2.9.9')
            state['tree'] = previous_tree
            return self.fake_start()(command, **kwargs)
        def restore(app_id, tree):
            state['tree'] = tree
        with patch.object(snapshot_module, 'registry_tree', side_effect=lambda app_id: state['tree']), patch.object(snapshot_module, 'restore_registry', side_effect=restore), patch.object(controller.subprocess, 'Popen', side_effect=start):
            result = self.run_install()
        self.assertFalse(result.success)
        self.assertFalse(result.cancelled)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(state['tree'], previous_tree)
        self.assertEqual(read_install_marker(self.destination)['MusicFullBot']['Version'], '2.9.9')

    def test_native_done_with_nonzero_exit_is_not_success(self):
        self.marker()
        with patch.object(controller.subprocess, 'Popen', side_effect=self.fake_start(code=4)):
            result = self.run_install()
        self.assertFalse(result.success)
        self.assertFalse(result.cancelled)
        self.assertEqual(result.exit_code, 4)

    def test_native_abort_without_cancellation_acknowledgement_is_failure(self):
        self.marker()
        with patch.object(controller.subprocess, 'Popen', side_effect=self.fake_start(completed=False, code=5)):
            result = self.run_install()
        self.assertFalse(result.success)
        self.assertFalse(result.cancelled)
        self.assertEqual(result.exit_code, 5)

    def test_wrong_or_missing_manifest_is_not_success(self):
        for overrides in ({'Version': '2.0.0'}, {'AppId': QA_APP_ID}, {'Protocol': '99'}):
            with self.subTest(overrides=overrides):
                self.marker(**overrides)
                with patch.object(controller.subprocess, 'Popen', side_effect=self.fake_start()):
                    self.assertFalse(self.run_install().success)
        (self.destination / MARKER_NAME).unlink()
        with patch.object(controller.subprocess, 'Popen', side_effect=self.fake_start()):
            self.assertFalse(self.run_install().success)

    def test_command_preserves_spaces_and_cannot_force_close_or_restart(self):
        self.marker()
        for shortcut in (False, True):
            with self.subTest(shortcut=shortcut), patch.object(controller.subprocess, 'Popen', side_effect=self.fake_start()) as start:
                self.run_install(shortcut=shortcut)
                command = start.call_args.args[0]
                self.assertIn('/DIR='+str(self.destination.resolve()), command)
                self.assertIn('/TASKS='+('desktopicon' if shortcut else ''), command)
                self.assertIn('/NOCLOSEAPPLICATIONS', command)
                self.assertIn('/NOFORCECLOSEAPPLICATIONS', command)
                self.assertIn('/NORESTART', command)
                self.assertNotIn('/NOCANCEL', command)
                self.assertFalse(start.call_args.kwargs['shell'])

    def test_cancel_before_spawn_never_starts_engine(self):
        cancel = threading.Event()
        cancel.set()
        with patch.object(controller.subprocess, 'Popen') as start:
            result = self.run_install(cancel=cancel)
        self.assertTrue(result.cancelled)
        self.assertFalse(result.success)
        start.assert_not_called()

    def test_cancel_waits_for_native_cancel_exit_without_kill(self):
        cancel = threading.Event()
        captured = {}
        def start(command, **kwargs):
            args = {part.split('=', 1)[0]: part.split('=', 1)[1] for part in command if '=' in part}
            path = Path(args['/MFSTATUS'])
            path.write_text(json.dumps(event(session=args['/MFSESSION']))+'\n', encoding='utf-8')
            def action(tick):
                if tick == 2:
                    captured['request_exists'] = Path(args['/MFCANCEL']).is_file()
                    with path.open('a', encoding='utf-8') as stream:
                        stream.write(json.dumps(event(session=args['/MFSESSION'], sequence=2, kind='cancelled', phase='cancelled'))+'\n')
            captured['process'] = FakeProcess(code=5, ticks=3, action=action)
            return captured['process']
        with patch.object(controller.subprocess, 'Popen', side_effect=start):
            result = self.run_install(callback=lambda value: cancel.set() if value.phase == 'copying' else None, cancel=cancel)
        self.assertTrue(captured['request_exists'])
        self.assertGreaterEqual(captured['process'].calls, 4)
        self.assertTrue(result.cancelled)
        self.assertFalse(result.success)

    def test_cancel_after_copy_is_compensated_before_returning_cancelled(self):
        self.marker()
        cancel = threading.Event()
        with patch.object(controller.subprocess, 'Popen', side_effect=self.fake_start()), patch.object(controller, '_compensating_uninstall') as undo:
            result = self.run_install(callback=lambda value: cancel.set() if value.event == 'completed' else None, cancel=cancel)
        self.assertFalse(result.success)
        self.assertTrue(result.cancelled)
        undo.assert_called_once()

    def test_cancellation_is_not_reported_if_compensating_uninstall_fails(self):
        self.marker()
        cancel = threading.Event()
        with patch.object(controller.subprocess, 'Popen', side_effect=self.fake_start()), patch.object(controller, '_compensating_uninstall', side_effect=OSError('fixture rollback denied')):
            result = self.run_install(callback=lambda value: cancel.set() if value.event == 'completed' else None, cancel=cancel)
        self.assertFalse(result.success)
        self.assertFalse(result.cancelled)
        self.assertIn('rollback denied', result.message)
        self.assertTrue((result.session_dir/'upgrade-backup/snapshot.json').is_file())

    def test_completed_is_internal_only_once_cancellation_has_been_requested(self):
        self.marker()
        cancel, observed = threading.Event(), []
        def start(command, **kwargs):
            args = {part.split('=', 1)[0]: part.split('=', 1)[1] for part in command if '=' in part}
            records = [event(session=args['/MFSESSION']), event(session=args['/MFSESSION'], sequence=2, kind='completed')]
            Path(args['/MFSTATUS']).write_text('\n'.join(json.dumps(value) for value in records)+'\n', encoding='utf-8')
            return FakeProcess()
        def status(value):
            observed.append(value)
            if value.phase == 'copying':
                cancel.set()
        with patch.object(controller.subprocess, 'Popen', side_effect=start), patch.object(controller, '_compensating_uninstall'):
            result = self.run_install(status, cancel=cancel)
        self.assertTrue(result.cancelled)
        self.assertFalse(any(value.event == 'completed' for value in observed))

    def test_running_app_blocks_before_spawning_and_leaves_log(self):
        with patch.object(controller, '_mutex_exists', return_value=True), patch.object(controller.subprocess, 'Popen') as start:
            result = self.run_install()
        start.assert_not_called()
        self.assertFalse(result.success)
        self.assertIn('Feche', result.message)
        self.assertTrue(result.log_path.read_text(encoding='utf-8'))

    def test_spawn_failure_keeps_actionable_log(self):
        with patch.object(controller.subprocess, 'Popen', side_effect=OSError('access denied fixture')):
            result = self.run_install()
        self.assertFalse(result.success)
        self.assertIn('access denied', result.log_path.read_text(encoding='utf-8'))

    def test_observer_failure_does_not_orphan_native_install(self):
        self.marker()
        with patch.object(controller.subprocess, 'Popen', side_effect=self.fake_start()), self.assertLogs('musicfull.installer', level='ERROR'):
            result = self.run_install(callback=Mock(side_effect=RuntimeError('observer fixture')))
        self.assertTrue(result.success)

    def test_qa_routes_to_explicit_root_and_accepts_only_qa_manifest(self):
        self.marker(AppId=QA_APP_ID)
        qa = controller.QaOptions(self.root)
        with patch.object(controller.subprocess, 'Popen', side_effect=self.fake_start()) as start:
            result = self.run_install(qa=qa)
        self.assertTrue(result.success)
        self.assertIn('/MFQAROOT='+str(self.root.resolve()), start.call_args.args[0])
        with self.assertRaises(ValueError):
            controller._validate_destination(self.root.parent/'outside', qa)

    def test_rejects_relative_root_file_and_personal_data_destination(self):
        existing = self.root/'existing-file'
        existing.write_text('preserve', encoding='utf-8')
        for destination in (Path('relative'), Path(self.root.anchor), existing, self.root/'data/MusicFull Bot/subdirectory'):
            with self.subTest(destination=destination), self.assertRaises(ValueError):
                controller._validate_destination(destination, None)

    def test_unknown_nonempty_destination_never_starts_native_engine(self):
        self.destination.mkdir()
        personal = self.destination/'personal.txt'
        personal.write_bytes(b'preserve')
        with patch.object(controller.subprocess, 'Popen') as start:
            result = self.run_install()
        start.assert_not_called()
        self.assertFalse(result.success)
        self.assertEqual(personal.read_bytes(), b'preserve')

    def test_data_and_windows_ancestors_are_rejected(self):
        with self.assertRaises(ValueError):
            controller._validate_destination(self.root/'data', None)
        with patch.dict(os.environ, {'SystemRoot': str(self.root/'system/Windows')}):
            for destination in (self.root/'system', self.root/'system/Windows', self.root/'system/Windows/child'):
                with self.subTest(destination=destination), self.assertRaises(ValueError):
                    controller._validate_destination(destination, None)

    def test_upgrade_failure_restores_overwritten_previous_file(self):
        self.marker()
        previous = (self.destination/'MusicFullBot.exe').read_bytes()
        def start(command, **kwargs):
            self.assertTrue(any(value.startswith('/MFUPGRADEBACKUP=') for value in command))
            (self.destination/'MusicFullBot.exe').write_bytes(b'broken upgrade')
            return self.fake_start(completed=False, code=4)(command, **kwargs)
        phases = []
        with patch.object(controller.subprocess, 'Popen', side_effect=start):
            result = self.run_install(lambda value: phases.append(value.phase))
        self.assertFalse(result.success)
        self.assertEqual((self.destination/'MusicFullBot.exe').read_bytes(), previous)
        self.assertIn('backing-up', phases)
        self.assertIn('restoring', phases)

    def test_backup_failure_stops_before_mutations(self):
        self.marker()
        previous = (self.destination/'MusicFullBot.exe').read_bytes()
        with patch.object(snapshot_module, '_copy', side_effect=OSError('disk full fixture')), patch.object(controller.subprocess, 'Popen') as start:
            result = self.run_install()
        start.assert_not_called()
        self.assertFalse(result.success)
        self.assertEqual((self.destination/'MusicFullBot.exe').read_bytes(), previous)

    def test_backup_can_be_cancelled_without_changing_previous_installation(self):
        self.marker()
        cancel = threading.Event()
        with patch.object(controller.subprocess, 'Popen') as start:
            result = self.run_install(lambda value: cancel.set(), cancel=cancel)
        start.assert_not_called()
        self.assertTrue(result.cancelled)
        self.assertEqual((self.destination/'MusicFullBot.exe').read_bytes(), b'test app')


class FrozenChildTests(unittest.TestCase):
    def test_launch_finish_supports_explicit_qa_arguments_without_shell(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory)/'MusicFullBot.exe'
            app.write_bytes(b'fixture only')
            report = Path(directory)/'QA report.json'
            with patch.object(controller.subprocess, 'Popen') as start:
                controller.launch_installed_app(app, arguments=('--self-test-report', report))
            self.assertEqual(start.call_args.args[0], [str(app.resolve()), '--self-test-report', str(report)])
            self.assertFalse(start.call_args.kwargs['shell'])

    def test_launch_finish_uses_native_app_and_clean_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory)/'MusicFullBot.exe'
            app.write_bytes(b'fixture only')
            with patch.object(controller.subprocess, 'Popen') as start:
                controller.launch_installed_app(app)
            self.assertEqual(start.call_args.args[0], [str(app.resolve())])
            self.assertEqual(start.call_args.kwargs['cwd'], app.resolve().parent)
            self.assertFalse(start.call_args.kwargs['shell'])

    def test_qa_logs_are_durable_under_explicit_qa_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            session = controller._session_directory(controller.QaOptions(root))
            self.assertEqual(session.parent, root/'logs')

    def test_child_path_excludes_bundle_only_and_environment_is_not_mutated(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory)/'bundle'
            unrelated = Path(directory)/'system'
            original = os.pathsep.join((str(bundle), str(bundle/'sub'), str(unrelated)))
            with patch.object(controller.sys, 'frozen', True, create=True), patch.object(controller.sys, '_MEIPASS', str(bundle), create=True), patch.dict(os.environ, {'PATH': original}):
                child = controller._child_environment()
                self.assertEqual(child['PATH'], str(unrelated))
                self.assertEqual(child['PYINSTALLER_RESET_ENVIRONMENT'], '1')
                self.assertEqual(os.environ['PATH'], original)

    def test_dll_directory_is_restored_even_if_create_process_raises(self):
        original = r'C:\fixture\bundle'
        def get_directory(length, buffer):
            if buffer is not None:
                buffer.value = original
            return len(original)
        native = SimpleNamespace(GetDllDirectoryW=Mock(side_effect=get_directory), SetDllDirectoryW=Mock(return_value=1))
        with patch.object(controller.sys, 'platform', 'win32'), patch.object(controller.sys, 'frozen', True, create=True), patch.object(ctypes, 'WinDLL', return_value=native, create=True):
            with self.assertRaisesRegex(OSError, 'fixture'):
                with controller._native_child_context():
                    raise OSError('fixture')
        self.assertEqual([call.args[0] for call in native.SetDllDirectoryW.call_args_list], [None, original])


class UpgradeSnapshotTests(unittest.TestCase):
    def test_unchanged_old_files_are_not_rewritten_during_blocked_upgrade(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            app, session = root/'app', root/'run'
            app.mkdir()
            session.mkdir()
            (app/'MusicFullBot.exe').write_bytes(b'old app still running')
            (app/OWNED_FILES_NAME).write_text('MusicFullBot.exe\n', encoding='utf-8')
            snapshot = snapshot_module.UpgradeSnapshot(app, session, None)
            with patch.object(snapshot_module, 'registry_tree', return_value=None), patch.object(snapshot_module, 'shortcut_paths', return_value=[]):
                snapshot.capture(threading.Event())
                with patch.object(Path, 'replace', side_effect=PermissionError('running exe')), patch.object(snapshot_module, 'restore_registry') as restore_registry:
                    snapshot.restore()
            restore_registry.assert_not_called()

    def test_restore_previous_owned_files_registry_and_shortcuts_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            app = root/'app-ação'
            app.mkdir()
            (app/'_internal').mkdir()
            expected = {'MusicFullBot.exe': b'previous exe', '_internal/resource.bin': b'previous resource',
                        MARKER_NAME: b'[MusicFullBot]\nVersion=2.9.0', 'unins000.exe': b'old uninstaller',
                        'unins000.dat': b'old uninstall log'}
            for name, data in expected.items():
                (app/name).write_bytes(data)
            (app/OWNED_FILES_NAME).write_text('MusicFullBot.exe\n_internal\\resource.bin\n', encoding='utf-8')
            custom = app/'custom-user-file.txt'
            custom.write_bytes(b'leave custom file')
            data = root/'DATA/library.json'
            data.parent.mkdir()
            data.write_bytes(b'leave personal library')
            menu, desktop = root/'menu.lnk', root/'desktop.lnk'
            menu.write_bytes(b'old shortcut')
            registry = {'values': [['DisplayVersion', '2.9.0', 1]], 'children': {}}
            session = root/'run'
            session.mkdir()
            snapshot = snapshot_module.UpgradeSnapshot(app, session, None)
            with patch.object(snapshot_module, 'registry_tree', return_value=registry), patch.object(snapshot_module, 'shortcut_paths', return_value=[menu, desktop]):
                snapshot.capture(threading.Event())
            self.assertTrue(snapshot.ready_path.read_bytes().startswith(b'\xff\xfe'))
            self.assertIn(str(app), snapshot.ready_path.read_text(encoding='utf-16'))
            record = json.loads(snapshot.manifest_path.read_text(encoding='utf-8'))
            self.assertNotIn(str(custom), [item['path'] for item in record['files']])
            self.assertNotIn(str(data), [item['path'] for item in record['files']])
            for name in expected:
                (app/name).write_bytes(b'changed by interrupted upgrade')
            (app/'_internal/resource.bin').unlink()
            menu.unlink()
            desktop.write_bytes(b'new shortcut')
            with patch.object(snapshot_module, 'restore_registry') as restore:
                snapshot.restore()
            restore.assert_called_once_with(APP_ID, registry)
            for name, content in expected.items():
                self.assertEqual((app/name).read_bytes(), content)
            self.assertEqual(menu.read_bytes(), b'old shortcut')
            self.assertFalse(desktop.exists())
            self.assertEqual(custom.read_bytes(), b'leave custom file')
            self.assertEqual(data.read_bytes(), b'leave personal library')

    def test_owned_manifest_cannot_escape_application_or_use_absolute_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for entry in ('..\\secret', 'C:\\secret', '\\secret', 'folder:stream', '.'):
                (root/OWNED_FILES_NAME).write_text('MusicFullBot.exe\n'+entry+'\n', encoding='utf-8')
                with self.subTest(entry=entry), self.assertRaises(ValueError):
                    snapshot_module.owned_paths(root)

    def test_corrupt_backup_is_not_restored_and_recovery_copy_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            app, session = root/'app', root/'run'
            app.mkdir()
            session.mkdir()
            (app/'MusicFullBot.exe').write_bytes(b'old')
            (app/OWNED_FILES_NAME).write_text('MusicFullBot.exe\n', encoding='utf-8')
            snapshot = snapshot_module.UpgradeSnapshot(app, session, None)
            with patch.object(snapshot_module, 'registry_tree', return_value=None), patch.object(snapshot_module, 'shortcut_paths', return_value=[]):
                snapshot.capture(threading.Event())
            record = snapshot.records[0]
            (snapshot.backup_dir/record['backup']).write_bytes(b'corrupt backup')
            (app/'MusicFullBot.exe').write_bytes(b'new')
            with patch.object(snapshot_module, 'restore_registry'), self.assertRaisesRegex(OSError, 'recuperação manual'):
                snapshot.restore()
            self.assertEqual((app/'MusicFullBot.exe').read_bytes(), b'new')
            self.assertTrue(snapshot.manifest_path.exists())


if __name__ == '__main__':
    unittest.main()

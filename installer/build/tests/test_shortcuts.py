"""Pure fixtures: no COM, GUI, installed application or personal profile."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from installer.build import check_shortcuts as check


class ShortcutFixtureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='musicfull-shortcuts-test-')
        self.addCleanup(temporary.cleanup)
        self.parent = Path(temporary.name).resolve() / '.test-data'
        self.qa = self.parent / 'qa-run'
        app = self.qa / 'app'
        app.mkdir(parents=True)
        self.executable = app / 'MusicFullBot.exe'
        self.executable.write_bytes(b'not-an-executable-fixture')
        (app / check.MARKER_NAME).write_text(
            '[MusicFullBot]\nAppId=' + check.QA_APP_ID + '\nProtocol=1\nExecutable=MusicFullBot.exe\n',
            encoding='utf-8')
        for area in ('desktop', 'start-menu'):
            path = self.qa / 'shortcuts' / area / 'MusicFull Bot.lnk'
            path.parent.mkdir(parents=True)
            path.write_bytes(b'original-link-fixture')
        patcher = patch.object(check, 'QA_PARENT', self.parent)
        patcher.start()
        self.addCleanup(patcher.stop)

    def metadata(self, source, **options):
        if options.get('destination'):
            options['destination'].write_bytes(b'clone-fixture')
        return {'target': str(self.executable), 'arguments': options.get('arguments', ''),
                'working_directory': str(self.executable.parent),
                'icon': str(self.executable) + ',0', 'window_style': 1}

    def test_inspection_does_not_clone_or_launch(self):
        def reader(source, **options):
            self.assertFalse(options)
            return self.metadata(source)

        def forbidden(*args):
            self.fail('Inspection must never launch a GUI')

        report = check.run_checks(self.qa, reader=reader, launcher=forbidden)
        self.assertTrue(report['success'])
        self.assertEqual(report['mode'], 'inspect-only')
        self.assertEqual(len(report['links']), 2)
        self.assertTrue(all(record['original_unchanged'] for record in report['links']))
        self.assertFalse((self.qa / 'shortcut-diagnostics').exists())

    def test_execute_uses_literal_clone_and_isolated_data_with_no_python_on_path(self):
        old_environment = os.environ.copy()
        launches = []
        runtime_roots = []

        def launcher(link, cwd, environment, timeout):
            self.assertEqual(link.suffix, '.lnk')
            self.assertTrue(link.is_relative_to(self.qa / 'shortcut-diagnostics'))
            self.assertNotEqual(cwd, self.executable.parent)
            runtime = Path(environment['TEMP']).parent
            runtime_roots.append(runtime)
            self.assertTrue(runtime.name.startswith('mf-lnk-'))
            for variable in ('LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP'):
                self.assertTrue(Path(environment[variable]).is_relative_to(runtime))
            self.assertLess(len(str(Path(environment['TEMP']) / 'musicfull-studio-check-abcdefgh/webview-profile/EBWebView/Default')), 220)
            self.assertEqual(environment.get('USERPROFILE'), old_environment.get('USERPROFILE'))
            self.assertFalse(any(name in environment for name in ('VIRTUAL_ENV', 'PYTHONHOME', 'PYTHONPATH')))
            self.assertNotIn('.venv', environment['PATH'])
            result = link.with_suffix('.json')
            result.write_text(json.dumps({'success': True, 'isolated_data': True,
                                          'ui_opened_and_closed': True, 'interface': 'webview2',
                                          'version': check.APP_VERSION, 'library': 2100,
                                          'categories': 21, 'ffmpeg': True}), encoding='utf-8')
            launches.append(link)
            return {'timed_out': False, 'pid': 123, 'exit_code': 0,
                    'helper_exit_code': 0, 'helper_stderr': ''}

        report = check.run_checks(self.qa, execute=True, reader=self.metadata, launcher=launcher)
        self.assertTrue(report['success'])
        self.assertEqual(len(launches), 2)
        self.assertEqual(os.environ, old_environment)
        self.assertTrue(all(not path.exists() for path in runtime_roots))
        self.assertTrue(all(record['opened_literal_lnk'] for record in report['links']))

    def test_bad_qa_marker_target_arguments_or_working_directory_never_launch(self):
        def forbidden(*args):
            self.fail('Invalid shortcuts must never launch')

        for field, value in (('target', str(self.qa.parent / 'other.exe')),
                             ('arguments', '--unexpected'),
                             ('working_directory', str(self.qa)), ('icon', 'wrong.ico')):
            with self.subTest(field=field):
                def reader(source, **options):
                    return {**self.metadata(source), field: value}
                with self.assertRaises(ValueError):
                    check.run_checks(self.qa, execute=True, reader=reader, launcher=forbidden)
        marker = self.executable.parent / check.MARKER_NAME
        marker.write_text(marker.read_text().replace(check.QA_APP_ID, 'PRODUCTION-DO-NOT-TOUCH'), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'AppId'):
            check.run_checks(self.qa, reader=self.metadata, launcher=forbidden)
        with self.assertRaisesRegex(ValueError, '.test-data'):
            check.validate_qa_root(self.parent.parent)

    def test_timeout_retains_pid_in_report_without_starting_second_clone(self):
        def launcher(*args):
            return {'timed_out': True, 'pid': 456, 'exit_code': None, 'helper_exit_code': 2}
        report = check.run_checks(self.qa, execute=True, reader=self.metadata, launcher=launcher)
        self.assertFalse(report['success'])
        self.assertEqual(len(report['links']), 1)
        self.assertEqual(report['links'][0]['pid'], 456)
        self.assertIn('autoclose', report['error'])

    def test_windows_launch_helper_compiles_without_running(self):
        compile(check.LAUNCH_HELPER, '<shortcut-launch-helper>', 'exec')

    def test_host_report_requires_webview_and_rejects_legacy_or_incomplete_smoke(self):
        valid = {'success': True, 'isolated_data': True, 'ui_opened_and_closed': True,
                 'interface': 'webview2', 'version': check.APP_VERSION,
                 'library': 2100, 'categories': 21, 'ffmpeg': True}
        self.assertIs(check.validate_desktop_report(valid), valid)
        for value in ({**valid, 'interface': 'legacy'}, {**valid, 'version': '3.0.0'},
                      {**valid, 'isolated_data': False}, {**valid, 'ui_opened_and_closed': False},
                      {**valid, 'library': 0}, {**valid, 'ffmpeg': False}, [], None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                check.validate_desktop_report(value)

    def test_qa_marker_supports_utf16_unicode_and_legacy_utf8(self):
        marker = self.executable.parent / check.MARKER_NAME
        text = ('[MusicFullBot]\nAppId=' + check.QA_APP_ID + '\nProtocol=1\n'
                'Executable=MusicFullBot.exe\nSongsDirectory=C:\\Usuários\\João\\Músicas\n')
        for encoding in ('utf-16', 'utf-8-sig', 'utf-8'):
            with self.subTest(encoding=encoding):
                marker.write_bytes(text.encode(encoding))
                root, executable = check.validate_qa_root(self.qa)
                self.assertEqual(root, self.qa)
                self.assertEqual(executable, self.executable)


if __name__ == '__main__':
    unittest.main()

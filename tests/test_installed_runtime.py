import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from musicfull.browser import find_brave
from musicfull.installation import application_session


class BrowserLocationTests(unittest.TestCase):
    def test_foreign_computer_setting_falls_back_to_installed_brave(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            brave = root / 'BraveSoftware/Brave-Browser/Application/brave.exe'
            brave.parent.mkdir(parents=True)
            brave.write_bytes(b'fixture')
            environment = {'PROGRAMFILES': str(root), 'PROGRAMFILES(X86)': '', 'LOCALAPPDATA': ''}
            with patch.dict(os.environ, environment):
                self.assertEqual(find_brave(str(root / 'old-user/brave.exe')), str(brave.resolve()))

    def test_explicit_environment_path_resolves_without_working_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            brave = Path(temporary) / 'custom/brave.exe'
            brave.parent.mkdir()
            brave.write_bytes(b'fixture')
            with patch.dict(os.environ, {'MF_TEST_BRAVE': str(brave.parent)}):
                self.assertEqual(find_brave('%MF_TEST_BRAVE%/brave.exe'), str(brave.resolve()))

    def test_missing_environment_roots_cannot_resolve_relative_brave(self):
        with patch.dict(os.environ, {'PROGRAMFILES': '', 'PROGRAMFILES(X86)': '', 'LOCALAPPDATA': ''}):
            with self.assertRaisesRegex(FileNotFoundError, 'Configurações'):
                find_brave('relative/folder/brave.exe')

    def test_explicit_command_uses_path_lookup(self):
        with tempfile.TemporaryDirectory() as temporary:
            brave = Path(temporary) / 'brave.exe'
            brave.write_bytes(b'fixture')
            with patch('musicfull.browser.shutil.which', return_value=str(brave)) as lookup:
                self.assertEqual(find_brave('brave.exe'), str(brave.resolve()))
                lookup.assert_called_once_with('brave.exe')


@unittest.skipUnless(os.name == 'nt', 'Win32 mutex runtime')
class ApplicationSessionTests(unittest.TestCase):
    def test_installer_detects_lifetime_and_releases_after_exception(self):
        from installer.engine.controller import _mutex_exists
        name = 'Local\\MusicFullBot.Test.' + uuid.uuid4().hex
        self.assertFalse(_mutex_exists(name))
        with self.assertRaisesRegex(RuntimeError, 'fixture'):
            with application_session(name):
                self.assertTrue(_mutex_exists(name))
                raise RuntimeError('fixture')
        self.assertFalse(_mutex_exists(name))

    def test_multiple_instances_keep_mutex_until_last_exit(self):
        from installer.engine.controller import _mutex_exists
        name = 'Local\\MusicFullBot.Test.' + uuid.uuid4().hex
        with application_session(name):
            with application_session(name):
                self.assertTrue(_mutex_exists(name))
            self.assertTrue(_mutex_exists(name))
        self.assertFalse(_mutex_exists(name))


if __name__ == '__main__':
    unittest.main()

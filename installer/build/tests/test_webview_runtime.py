"""Read-only prerequisite fixtures, with no CLR, WebView, browser or GUI."""
import unittest
from unittest.mock import patch

from musicfull import webview_runtime as runtime


class RuntimeRequirementTests(unittest.TestCase):
    def run_fixture(self, versions, release=533325):
        def registry(hive, path, name):
            return release if name == 'Release' else versions.get((hive, 'WOW6432Node' in path))
        with patch.object(runtime.sys, 'platform', 'win32'), patch.object(runtime, '_registry_value', registry):
            return runtime.webview_runtime_status()

    def test_machine_runtime_and_dotnet_are_available(self):
        status = self.run_fixture({('HKEY_LOCAL_MACHINE', True): '157.0.4341.60'})
        self.assertTrue(status['available'])
        self.assertEqual(status['runtime_version'], '157.0.4341.60')
        self.assertTrue(status['dotnet_available'])

    def test_missing_empty_or_zero_runtime_never_claims_success(self):
        for value in (None, '', '0.0.0.0', 'invalid'):
            with self.subTest(value=value):
                status = self.run_fixture({('HKEY_LOCAL_MACHINE', True): value})
                self.assertFalse(status['available'])
                self.assertIn('WebView2 Runtime', status['message'])
                self.assertEqual(status['download_url'], runtime.WEBVIEW2_DOWNLOAD_URL)

    def test_user_runtime_and_latest_version_are_supported(self):
        status = self.run_fixture({('HKEY_LOCAL_MACHINE', True): '99.0.0.0',
                                   ('HKEY_CURRENT_USER', False): '157.0.4341.60'})
        self.assertTrue(status['available'])
        self.assertEqual(status['runtime_version'], '157.0.4341.60')

    def test_missing_dotnet_blocks_and_has_correct_official_link(self):
        status = self.run_fixture({('HKEY_LOCAL_MACHINE', True): '157.0.4341.60'}, release=461808)
        self.assertFalse(status['available'])
        self.assertEqual(status['download_url'], runtime.DOTNET_DOWNLOAD_URL)
        with patch.object(runtime, 'webview_runtime_status', return_value=status):
            with self.assertRaisesRegex(RuntimeError, '.NET Framework 4.8'):
                runtime.require_webview_runtime()

    def test_non_windows_does_not_read_registry(self):
        with patch.object(runtime.sys, 'platform', 'linux'), \
             patch.object(runtime, '_registry_value', side_effect=AssertionError('No registry on this platform')):
            self.assertFalse(runtime.webview_runtime_status()['available'])


if __name__ == '__main__':
    unittest.main()

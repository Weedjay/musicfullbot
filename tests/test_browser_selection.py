"""Executable/profile fixtures only: no real Chromium process or login."""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from musicfull import browser


class BrowserSelectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='musicfull-browser-selection-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.environment = {name: str(self.root / name) for name in
                            ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA')}
        environment = patch.dict(os.environ, self.environment)
        environment.start()
        self.addCleanup(environment.stop)
        data = patch.object(browser, 'DATA', self.root / 'app-data')
        data.start()
        self.addCleanup(data.stop)

    def executable(self, provider, environment='PROGRAMFILES'):
        path = Path(self.environment[environment]) / browser.BROWSERS[provider][1]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'not-an-executable-fixture')
        return path

    def test_all_providers_resolve_absolute_known_paths_in_each_root(self):
        for provider in browser.BROWSERS:
            for environment in self.environment:
                with self.subTest(provider=provider, environment=environment):
                    executable = self.executable(provider, environment)
                    self.assertEqual(browser.find_browser(provider), str(executable))
                    self.assertTrue(Path(browser.find_browser(provider)).is_absolute())
                    executable.unlink()

    def test_explicit_legacy_environment_path_and_missing_saved_path(self):
        executable = self.executable('brave')
        with patch.dict(os.environ, {'MUSICFULL_BROWSER_FIXTURE': str(executable.parent)}):
            self.assertEqual(browser.find_brave('%MUSICFULL_BROWSER_FIXTURE%/brave.exe'), str(executable))
            self.assertEqual(browser.find_browser('brave', str(self.root / 'other-computer/brave.exe')), str(executable))
        with patch('musicfull.browser.shutil.which', return_value=str(executable)) as lookup:
            self.assertEqual(browser.find_brave('brave.exe'), str(executable))
            lookup.assert_called_once_with('brave.exe')

    def test_does_not_switch_provider_or_use_cwd_relative_paths(self):
        self.executable('brave')
        with self.assertRaisesRegex(FileNotFoundError, 'Navegador selecionado não encontrado'):
            browser.find_browser('chrome')
        with self.assertRaisesRegex(ValueError, 'Navegador inválido'):
            browser.find_browser('../brave')
        relative = self.root / 'relative/chrome.exe'
        relative.parent.mkdir()
        relative.write_bytes(b'fixture')
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            with self.assertRaises(FileNotFoundError):
                browser.find_browser('chrome', 'relative/chrome.exe')
        finally:
            os.chdir(previous)

    def test_status_cards_have_no_paths_and_do_not_create_data(self):
        self.executable('edge', 'PROGRAMFILES(X86)')
        status = browser.list_browser_status()
        self.assertEqual(set(status), {'brave', 'chrome', 'edge'})
        self.assertFalse(status['brave']['available'])
        self.assertTrue(status['edge']['available'])
        self.assertEqual(set(status['edge']), {'id', 'name', 'available', 'installed'})
        self.assertFalse(browser.DATA.exists())


class BrowserProfileTests(unittest.IsolatedAsyncioTestCase):
    async def test_connect_routes_only_app_owned_separate_profiles_and_legacy_default(self):
        with tempfile.TemporaryDirectory(prefix='musicfull-browser-profiles-') as temporary:
            root = Path(temporary).resolve()
            for provider in ('brave', 'chrome', 'edge'):
                with self.subTest(provider=provider), patch.object(browser, 'DATA', root / 'data'), \
                     patch.object(browser, 'find_browser', return_value=str(root / (provider + '.exe'))) as locate:
                    page = SimpleNamespace(set_default_timeout=MagicMock(), goto=AsyncMock())
                    context = SimpleNamespace(pages=[page], new_page=AsyncMock(), close=AsyncMock())
                    launch = AsyncMock(return_value=context)
                    playwright = SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=launch))
                    if provider == 'brave':
                        returned = await browser.connect(playwright, 'old-brave-setting')
                        profile = root / 'data/browser-profile'
                        locate.assert_called_once_with('brave', 'old-brave-setting')
                    else:
                        # An old saved Brave path must not override Chrome/Edge.
                        returned = await browser.connect(playwright, 'C:/old/Brave/Application/brave.exe', provider)
                        profile = root / 'data/browser-profiles' / provider
                        locate.assert_called_once_with(provider, '')
                    self.assertEqual(returned, (context, page))
                    self.assertEqual(launch.call_args.kwargs['user_data_dir'], str(profile))
                    self.assertFalse(launch.call_args.kwargs['headless'])
                    page.goto.assert_awaited_once_with(browser.URL, wait_until='domcontentloaded', timeout=45000)
                    self.assertFalse((root / 'data').exists(), 'Mocks must not create a profile')

    async def test_failed_page_navigation_closes_context(self):
        page = SimpleNamespace(set_default_timeout=MagicMock(), goto=AsyncMock(side_effect=RuntimeError('fixture failure')))
        context = SimpleNamespace(pages=[page], close=AsyncMock())
        playwright = SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=AsyncMock(return_value=context)))
        with patch.object(browser, 'find_browser', return_value='C:/fixture/chrome.exe'):
            with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
                await browser.connect(playwright, browser='chrome')
        context.close.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()

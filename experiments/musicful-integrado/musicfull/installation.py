"""Small Windows integration for shortcuts and safe installer updates."""
from contextlib import contextmanager
import ctypes
import logging
import sys


def browser_self_test(report_path):
    """Check the shipped driver against external Brave using a disposable profile.

    No Musicful page, login, existing profile, Store or generation is involved.
    This diagnostic entry point is also available in the frozen distribution.
    """
    import asyncio
    import json
    from pathlib import Path
    import tempfile
    from .browser import find_brave

    result = {'success': False, 'isolated_profile': True, 'page': 'about:blank',
              'live_musicful': False, 'frozen': bool(getattr(sys, 'frozen', False))}

    async def check(profile):
        from playwright.async_api import async_playwright
        executable = find_brave()
        async with async_playwright() as playwright:
            context = await playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile), executable_path=executable,
                headless=False, accept_downloads=False)
            try:
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto('about:blank', wait_until='domcontentloaded')
                assert page.url == 'about:blank'
                result.update(brave_found=True, bundled_driver_started=True,
                              browser_opened_and_closed=True)
            finally:
                await context.close()

    try:
        with tempfile.TemporaryDirectory(prefix='musicfull-browser-check-') as temporary:
            asyncio.run(check(Path(temporary) / 'profile'))
        result['success'] = True
    except Exception as error:
        result['error'] = f'{type(error).__name__}: {error}'
    Path(report_path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['success'] else 1

APP_MUTEX = r'Local\MusicFullBot.IntegratedTrial'
APP_USER_MODEL_ID = 'MusicFullBot.IntegratedTrial'


@contextmanager
def application_session(mutex_name=APP_MUTEX):
    """Advertise a running app without blocking another desktop instance."""
    if sys.platform != 'win32':
        yield
        return
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateMutexW(None, False, mutex_name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        try:
            shell = ctypes.WinDLL('shell32', use_last_error=True)
            shell.SetCurrentProcessExplicitAppUserModelID.argtypes = (wintypes.LPCWSTR,)
            shell.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
            shell.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except (AttributeError, OSError):
            logging.getLogger('musicfull.ui').debug('Identificação da barra de tarefas indisponível.', exc_info=True)
        yield
    finally:
        kernel.CloseHandle(handle)

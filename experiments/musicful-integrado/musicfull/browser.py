import os
import shutil
from pathlib import Path
from .storage import DATA

URL = 'https://www.musicful.ai/ai-music-generator/'
BROWSERS = {
    'brave': ('Brave', 'BraveSoftware/Brave-Browser/Application/brave.exe'),
    'chrome': ('Google Chrome', 'Google/Chrome/Application/chrome.exe'),
    'edge': ('Microsoft Edge', 'Microsoft/Edge/Application/msedge.exe'),
}


def _browser_key(browser):
    key = browser.strip().casefold() if isinstance(browser, str) else ''
    if key not in BROWSERS:
        raise ValueError('Navegador inválido. Escolha Brave, Google Chrome ou Microsoft Edge.')
    return key


def find_browser(browser='brave', explicit=''):
    """Resolve only the selected provider; detection never creates a profile."""
    browser = _browser_key(browser)
    candidates = []
    if explicit:
        selected = Path(os.path.expandvars(explicit)).expanduser()
        if selected.is_absolute():
            candidates.append(str(selected))
        elif selected.name == str(selected):
            located = shutil.which(str(selected))
            if located:
                candidates.append(str(Path(located).resolve()))
    for root in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        location = os.getenv(root)
        if location and Path(location).is_absolute():
            candidates.append(str(Path(location) / BROWSERS[browser][1]))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate).resolve())
    raise FileNotFoundError('Navegador selecionado não encontrado: ' + BROWSERS[browser][0] +
                            '. Instale esse navegador ou escolha outro disponível nas Preferências.')


def find_brave(explicit=''):
    """Legacy API and error retained for the 3.0 runtime checks/settings."""
    try:
        return find_browser('brave', explicit)
    except FileNotFoundError:
        raise FileNotFoundError('Brave não encontrado neste computador. Instale o Brave ou selecione brave.exe em Configurações.') from None


def list_browser_status():
    """Public card data only: no executable paths or filesystem mutations."""
    result = {}
    for key, (name, _) in BROWSERS.items():
        try:
            find_browser(key)
            available = True
        except FileNotFoundError:
            available = False
        result[key] = {'id': key, 'name': name, 'available': available, 'installed': available}
    return result


async def connect(playwright, executable='', browser='brave'):
    """Connect the chosen provider; executable is the legacy Brave override."""
    browser = _browser_key(browser)
    profile = DATA / 'browser-profile' if browser == 'brave' else DATA / 'browser-profiles' / browser
    selected_executable = executable if browser == 'brave' else ''
    context = await playwright.chromium.launch_persistent_context(
        user_data_dir=str(profile), executable_path=find_browser(browser, selected_executable),
        headless=False, accept_downloads=True, viewport={'width': 1366, 'height': 900})
    try:
        page = context.pages[0] if context.pages else await context.new_page()
        page.set_default_timeout(5000)
        await page.goto(URL, wait_until='domcontentloaded', timeout=45000)
    except Exception:
        await context.close()
        raise
    return context, page

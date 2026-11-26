"""Read-only Windows prerequisites for the desktop shell; never installs them."""
import re
import sys

WEBVIEW2_CLIENT = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
WEBVIEW2_DOWNLOAD_URL = 'https://developer.microsoft.com/microsoft-edge/webview2/#download-section'
DOTNET_DOWNLOAD_URL = 'https://dotnet.microsoft.com/download/dotnet-framework/net48'
MIN_DOTNET_RELEASE = 528040  # .NET Framework 4.8; later in-place versions qualify.


def _registry_value(hive, path, name):
    import winreg
    try:
        root = getattr(winreg, hive)
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d+\.\d+\.\d+\.\d+', value.strip()):
        return ()
    result = tuple(int(part) for part in value.strip().split('.'))
    return result if any(result) else ()


def webview_runtime_status():
    """Return available/message/download_url and diagnostic metadata.

    Microsoft documents pv in the machine and per-user EdgeUpdate client keys.
    Checking the registry neither starts Edge/WebView2 nor creates a profile.
    """
    result = {'available': False, 'webview2_available': False, 'runtime_version': '',
              'dotnet_available': False, 'dotnet_release': 0,
              'download_url': WEBVIEW2_DOWNLOAD_URL, 'dotnet_download_url': DOTNET_DOWNLOAD_URL}
    if sys.platform != 'win32':
        result['message'] = 'Esta edição desktop requer Windows com Microsoft Edge WebView2 Runtime.'
        return result
    candidates = []
    for hive, path in (
        ('HKEY_LOCAL_MACHINE', r'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients' + '\\' + WEBVIEW2_CLIENT),
        ('HKEY_LOCAL_MACHINE', r'SOFTWARE\Microsoft\EdgeUpdate\Clients' + '\\' + WEBVIEW2_CLIENT),
        ('HKEY_CURRENT_USER', r'Software\Microsoft\EdgeUpdate\Clients' + '\\' + WEBVIEW2_CLIENT),
    ):
        value = _registry_value(hive, path, 'pv')
        parsed = _version(value)
        if parsed:
            candidates.append((parsed, value.strip()))
    if candidates:
        result['webview2_available'] = True
        result['runtime_version'] = max(candidates)[1]
    release = _registry_value('HKEY_LOCAL_MACHINE', r'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full', 'Release')
    result['dotnet_release'] = release if type(release) is int else 0
    result['dotnet_available'] = result['dotnet_release'] >= MIN_DOTNET_RELEASE
    result['available'] = result['webview2_available'] and result['dotnet_available']
    if result['available']:
        result['message'] = 'Microsoft Edge WebView2 Runtime e .NET Framework estão disponíveis.'
    elif not result['webview2_available']:
        result['message'] = ('O Microsoft Edge WebView2 Runtime é necessário para abrir o MusicFull Bot. '
                             'Instale o runtime Evergreen pelo site oficial da Microsoft e abra o aplicativo novamente. '
                             'O Brave usado na geração das músicas continua separado.')
    else:
        result['message'] = ('O MusicFull Bot requer .NET Framework 4.8 ou mais recente. '
                             'Instale pelo site oficial da Microsoft e abra o aplicativo novamente.')
        result['download_url'] = DOTNET_DOWNLOAD_URL
    return result


def require_webview_runtime():
    status = webview_runtime_status()
    if not status['available']:
        raise RuntimeError(status['message'] + '\n' + status['download_url'])
    return status

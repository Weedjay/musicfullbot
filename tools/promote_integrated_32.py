"""Promote the user-approved integration, retaining the production data paths."""
from pathlib import Path
import shutil

root = Path(__file__).resolve().parents[1]
trial = root / 'experiments/musicful-integrado'
backup = root / 'release-backups/3.1-before-integrated'
files = ['musicfull/desktop.py', 'musicfull/desktop_bridge.py', 'musicfull/tasks.py',
         'musicfull/embedded.py', 'musicfull/internal_browser.py',
         'musicfull/web_assets/index.html', 'musicfull/web_assets/app.js', 'musicfull/web_assets/app.css']
metadata = ['musicfull/version.py', 'requirements.txt', 'installer/build/build_setup.py',
            'installer/build/MusicFullBotSetup.spec', 'installer/build/app-version-info.txt',
            'installer/build/setup-version-info.txt', 'installer/engine/protocol.py', 'installer/engine/musicfull.iss']
for relative in files + metadata:
    source = root / relative
    saved = backup / relative
    if source.exists() and not saved.exists():
        saved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, saved)
for relative in files:
    shutil.copy2(trial / relative, root / relative)
for relative in files:
    target = root / relative
    content = target.read_text(encoding='utf-8')
    for before, after in [('MusicFull Bot — Teste Integrado', 'MusicFull Bot'),
                          ("'trial': True", "'trial': False"),
                          ('>TESTE</span>', '>INTEGRADO</span>'),
                          ('>Experimental</span>', '>Integrado</span>'),
                          ('desktop experimental', 'desktop'),
                          ('versão experimental', 'versão'),
                          ('versão de teste', 'versão'),
                          ('Os dados deste teste ficam em:', 'Seus dados ficam em:')]:
        content = content.replace(before, after)
    target.write_text(content, encoding='utf-8')
(root/'musicfull/version.py').write_text("APP_VERSION = '3.2.0'\nBUILD_ID = '2026.11.24-integrado.2'\n", encoding='utf-8')
for relative in metadata[2:]:
    target = root / relative
    content = target.read_text(encoding='utf-8').replace('3.1', '3.2').replace('(3, 1,', '(3, 2,')
    content = content.replace('user-selected external Brave/Chrome/Edge', 'embedded WebView2; optional Brave/Chrome')
    target.write_text(content, encoding='utf-8')
target = root/'requirements.txt'
target.write_text(target.read_text(encoding='utf-8').replace('playwright>=1.51', 'playwright>=1.64'), encoding='utf-8')
for name in ('test_embedded.py', 'test_internal_browser.py', 'test_trial_bridge.py'):
    shutil.copy2(trial/'tests'/name, root/'tests'/name)
print('Approved integration promoted to 3.2.0; production storage and AppId retained.')

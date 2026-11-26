# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_dynamic_libs

datas = [('assets/musicfull.png', 'assets'), ('assets/musicfull.ico', 'assets'), ('assets/premium', 'assets/premium'), ('presets.json', '.'), ('prompt_pack_2800.json', '.'), ('prompt_catalog_v2.json', '.'), ('prompt_pack_gym_comedy.json', '.'), ('musicful_selectors.json', '.')]
datas += [('musicfull/web_assets', 'musicfull/web_assets')]
binaries = []
hiddenimports = []
tmp_ret = collect_all('customtkinter')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('imageio_ffmpeg')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('playwright')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

# Keep the wheel's layout: WinForms/Core assemblies and native x64 loader.
# Include JS explicitly; older hooks-contrib versions collected only lib/.
datas += collect_data_files('webview', includes=['lib/**/*', 'js/**/*'])
binaries += collect_dynamic_libs('webview')
hiddenimports += ['webview.platforms.winforms', 'webview.platforms.edgechromium',
                  'clr', 'pythonnet', 'clr_loader', '_cffi_backend']


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'qtpy', 'cefpython3',
              'webview.platforms.qt', 'webview.platforms.cef'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

fast_build = bool(globals().get('FAST_BUILD', False))
payload = (pyz, a.scripts, []) if fast_build else (pyz, a.scripts, a.binaries, a.datas, [])
exe = EXE(
    *payload,
    exclude_binaries=fast_build,
    name='MusicFullBot',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/musicfull.ico'],
    version='installer/build/app-version-info.txt',
)
if fast_build:
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True,
                   name='MusicFullBot-Rapido')

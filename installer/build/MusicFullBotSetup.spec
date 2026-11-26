# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

root = Path(SPECPATH).resolve().parents[1]
engine = root / 'installer/build-output/setup-engine.exe'
entry = root / 'installer/setup.py'
if not engine.is_file():
    raise FileNotFoundError('Compile installer/engine/musicfull.iss before the visual setup.')
if not entry.is_file():
    raise FileNotFoundError('The visual installer entry point installer/setup.py is missing.')

# The Inno engine already contains the onedir application. Do not duplicate
# its payload or import the music-generation application into this wrapper.
datas = [(str(engine), 'engine'),
         (str(root / 'assets/musicfull.ico'), 'assets'),
         (str(root / 'assets/premium/brand_wave.png'), 'assets/premium')]
for source, destination in ((root / 'installer/assets', 'installer/assets'),
                            (root / 'installer/build-output/notices', 'licenses')):
    if source.is_dir():
        datas.append((str(source), destination))
ctk_datas, ctk_binaries, ctk_imports = collect_all('customtkinter')
datas += ctk_datas

a = Analysis([str(entry)], pathex=[str(root)], binaries=ctk_binaries, datas=datas,
             hiddenimports=ctk_imports + ['installer.ui', 'installer.art',
                                          'installer.engine.controller', 'installer.engine.protocol'],
             hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=['playwright', 'imageio_ffmpeg', 'musicfull.ui', 'musicfull.tasks'],
             noarchive=False, optimize=0)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [],
          name='MusicFullBot_Setup_3.2.3', console=False, debug=False,
          bootloader_ignore_signals=False, strip=False, upx=False,
          runtime_tmpdir=None, disable_windowed_traceback=False,
          argv_emulation=False, target_arch=None, codesign_identity=None,
          entitlements_file=None, uac_admin=False, uac_uiaccess=False,
          icon=str(root / 'assets/musicfull.ico'),
          version=str(root / 'installer/build/setup-version-info.txt'))

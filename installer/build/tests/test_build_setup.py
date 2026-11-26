"""Temporary payload/path fixtures; never install or construct the real GUI."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from installer.build import build_setup as build


class BuildFixtureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='musicfull-installer-build-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'source'
        self.payload = Path(temporary.name) / 'app'
        self.root.mkdir()
        self.payload.mkdir()

    def fixture(self):
        files = ['MusicFullBot.exe', '_internal/python312.dll', '_internal/playwright/driver/node.exe',
                 '_internal/playwright/driver/package/cli.js', '_internal/imageio_ffmpeg/binaries/ffmpeg-test.exe',
                 '_internal/_tcl_data/init.tcl', '_internal/_tk_data/tk.tcl',
                 '_internal/assets/musicfull.ico', '_internal/assets/musicfull.png']
        files += ['_internal/' + name for name in build.WEBVIEW_REQUIRED]
        files.append('_internal/webview/js/api.js')
        for name in ('index.html', 'styles.css', 'app.js', 'fonts/manrope.woff2'):
            path = self.root / build.WEB_ASSETS_RELATIVE / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'web-fixture')
            files.append('_internal/' + (build.WEB_ASSETS_RELATIVE / name).as_posix())
        for name in build.RESOURCE_FILES:
            (self.root / name).write_bytes(b'[]')
            files.append('_internal/' + name)
        for name in ('brand_wave.png', 'category_fixture.png'):
            path = self.root / 'assets/premium' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'image-fixture')
            files.append('_internal/assets/premium/' + name)
        for name in files:
            path = self.payload / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'[]' if name.endswith('.json') else
                             b'web-fixture' if '/musicfull/web_assets/' in name else
                             b'image-fixture' if '/premium/' in name else b'fixture')

    def test_payload_verifies_required_resources_and_does_not_contain_personal_data(self):
        self.fixture()
        with patch.object(build, 'ROOT', self.root), \
             patch('musicfull.visual_assets.ASSET_NAMES', {'brand_wave.png', 'category_fixture.png'}):
            audit = build.audit_payload(self.payload)
            self.assertEqual(audit['privacy']['personal_data_entries'], 0)
            self.assertEqual(audit['category_art_files_verified'], 2)
            self.assertEqual(audit['resource_root'], '_internal')
            self.assertEqual(audit['web_assets_files_verified'], 4)
            self.assertEqual(audit['webview_bridge_js_files'], 1)
            self.assertEqual(audit, build.audit_payload(self.payload))

    def test_personal_profile_history_music_and_development_payloads_are_rejected(self):
        for name in ('browser-profile/Cookies', '_internal/library.json', 'history.json',
                     'browser-profiles/chrome/profile.json', 'browser-profiles/edge/cache.bin',
                     '.venv-local/Scripts/python.exe', '.test-data/output.json', 'my-music/1.mp3',
                     '_internal/diagnostics.jsonl.1'):
            with self.subTest(name=name):
                path = self.payload / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'private-fixture')
                with self.assertRaises(build.BuildError):
                    list(build.payload_files(self.payload))
                path.unlink()
        self.assertFalse(build.private_entry('_internal/presets.json'))
        self.assertFalse(build.private_entry('_internal/playwright/driver/package/lib/cookieStore.js'))

    def test_changed_default_json_or_missing_binary_is_rejected(self):
        self.fixture()
        with patch.object(build, 'ROOT', self.root), \
             patch('musicfull.visual_assets.ASSET_NAMES', {'brand_wave.png', 'category_fixture.png'}):
            (self.payload / '_internal/presets.json').write_bytes(b'["stale"]')
            with self.assertRaisesRegex(build.BuildError, 'difere'):
                build.audit_payload(self.payload)
            (self.payload / '_internal/presets.json').write_bytes(b'[]')
            (self.payload / '_internal/playwright/driver/node.exe').unlink()
            with self.assertRaisesRegex(build.BuildError, 'node.exe'):
                build.audit_payload(self.payload)

    def test_web_assets_and_bridge_binaries_are_audited_and_fingerprinted(self):
        self.fixture()
        with patch.object(build, 'ROOT', self.root), \
             patch('musicfull.visual_assets.ASSET_NAMES', {'brand_wave.png', 'category_fixture.png'}):
            original = build.app_sources()
            source = self.root / build.WEB_ASSETS_RELATIVE / 'styles.css'
            source.write_bytes(b'changed-css')
            self.assertNotEqual(original, build.app_sources())
            with self.assertRaisesRegex(build.BuildError, 'Interface web'):
                build.audit_payload(self.payload)
            source.write_bytes(b'web-fixture')
            loader = self.payload / '_internal' / build.WEBVIEW_REQUIRED[2]
            loader.unlink()
            with self.assertRaisesRegex(build.BuildError, 'WebView2Loader'):
                build.audit_payload(self.payload)
            loader.write_bytes(b'fixture')
            (self.payload / '_internal/webview/js/api.js').unlink()
            with self.assertRaisesRegex(build.BuildError, 'webview/js'):
                build.audit_payload(self.payload)

    def test_explicit_compiler_and_commands_keep_absolute_paths_and_no_installer_run(self):
        compiler = self.root / 'Tool folder/ISCC.exe'
        compiler.parent.mkdir()
        compiler.write_bytes(b'compiler-fixture')
        self.assertEqual(build.find_iscc(compiler), compiler.resolve())
        command = build.command_engine(compiler)
        self.assertEqual(command[0], str(compiler))
        self.assertIn('/DEngineBaseName=setup-engine', command)
        self.assertIn('/DProductVersion=3.2.3', command)
        self.assertEqual(build.command_app()[0], sys.executable)
        self.assertTrue(all('/VERYSILENT' not in value for value in command))
        with self.assertRaises(build.BuildError):
            build.find_iscc(self.root / 'missing.exe')

    def test_frontend_spec_embeds_engine_once_without_app_payload(self):
        folder = self.root / 'installer/build'
        folder.mkdir(parents=True)
        (self.root / 'installer/setup.py').write_text('# fixture', encoding='utf-8')
        engine = self.root / 'installer/build-output/setup-engine.exe'
        engine.parent.mkdir(parents=True)
        engine.write_bytes(b'engine-fixture')
        captured = {}
        def analysis(*args, **kwargs):
            captured['analysis'] = kwargs
            return SimpleNamespace(pure=[], scripts=[], binaries=[], datas=kwargs['datas'])
        def executable(*args, **kwargs):
            captured['exe'] = kwargs
        namespace = {'SPECPATH': str(folder), 'Analysis': analysis, 'PYZ': lambda *args: [], 'EXE': executable}
        with patch('PyInstaller.utils.hooks.collect_all', return_value=([], [], [])):
            exec(compile((ROOT / 'installer/build/MusicFullBotSetup.spec').read_text(encoding='utf-8'),
                         'MusicFullBotSetup.spec', 'exec'), namespace)
        datas = captured['analysis']['datas']
        self.assertEqual(sum(Path(source).resolve() == engine.resolve() for source, dest in datas), 1)
        self.assertIn((str(engine.resolve()), 'engine'), datas)
        self.assertFalse(any('MusicFullBot-Rapido' in source for source, dest in datas))
        self.assertFalse(captured['exe']['console'])
        self.assertFalse(captured['exe']['uac_admin'])
        self.assertEqual(captured['exe']['name'], 'MusicFullBot_Setup_3.2.3')

    def test_version_resource_has_3_2_3_metadata_without_invented_company(self):
        from PyInstaller.utils.win32.versioninfo import load_version_info_from_text_file
        version = load_version_info_from_text_file(str(ROOT / 'installer/build/setup-version-info.txt'))
        self.assertEqual(version.ffi.fileVersionMS, (3 << 16) | 2)
        self.assertEqual(version.ffi.fileVersionLS, 3 << 16)
        self.assertEqual(version.ffi.productVersionMS, (3 << 16) | 2)
        self.assertEqual(version.ffi.productVersionLS, 3 << 16)
        text = (ROOT / 'installer/build/setup-version-info.txt').read_text(encoding='utf-8')
        self.assertNotIn('CompanyName', text)

    def test_publish_and_version_parsing_are_local_and_deterministic(self):
        path = self.root / 'report.json'
        build.publish(path, {'success': True})
        self.assertEqual(json.loads(path.read_text()), {'success': True})
        self.assertEqual(list(self.root.iterdir()), [path])
        version = self.root / 'version.py'
        version.write_text('APP_VERSION = "3.0.0"\n', encoding='utf-8')
        self.assertEqual(build.app_version(version), '3.0.0')

    def test_engine_reuse_rejects_changed_marker_icon_language_and_payload(self):
        compiler = self.root / 'compiler/ISCC.exe'
        files = {
            'installer/engine/musicfull.iss': b'; compiler fixture',
            'installer/engine/install-marker.ini': '[MusicFullBot]\r\n'.encode('utf-16'),
            'assets/musicfull.ico': b'icon-fixture',
            'compiler/ISCC.exe': b'compiler-fixture',
            'compiler/Languages/BrazilianPortuguese.isl': b'language-fixture',
        }
        for name, data in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        native = self.root / 'setup-engine.exe'
        native.write_bytes(b'compiled-fixture')
        manifest = self.root / 'engine-manifest.json'
        with patch.object(build, 'ROOT', self.root), \
             patch.object(build, 'ENGINE_SCRIPT', self.root / 'installer/engine/musicfull.iss'):
            inputs = build.current_engine_inputs(compiler, 'payload-fixture')
            self.assertIn('installer/engine/install-marker.ini', inputs['source_hashes'])
            build.publish(manifest, {'inputs': inputs, 'sha256': build.sha256(native)})
            build.assert_engine_reusable(inputs, manifest, native)
            for name in ('installer/engine/install-marker.ini', 'assets/musicfull.ico',
                         'compiler/Languages/BrazilianPortuguese.isl', 'installer/engine/musicfull.iss'):
                with self.subTest(changed=name):
                    path = self.root / name
                    path.write_bytes(files[name] + ('; changed\r\n'.encode('utf-16le') if name.endswith('.ini') else b'changed'))
                    changed = build.current_engine_inputs(compiler, 'payload-fixture')
                    with self.assertRaisesRegex(build.BuildError, '--skip-engine recusado'):
                        build.assert_engine_reusable(changed, manifest, native)
                    path.write_bytes(files[name])
            with self.assertRaisesRegex(build.BuildError, '--skip-engine recusado'):
                build.assert_engine_reusable(build.current_engine_inputs(compiler, 'another-payload'), manifest, native)
            marker = self.root / 'installer/engine/install-marker.ini'
            marker.write_bytes(b'[MusicFullBot]')
            with self.assertRaisesRegex(build.BuildError, 'UTF-16LE'):
                build.current_engine_inputs(compiler, 'payload-fixture')
            marker.unlink()
            with self.assertRaisesRegex(build.BuildError, 'ausente'):
                build.current_engine_inputs(compiler, 'payload-fixture')


class InstalledPathFixtures(unittest.TestCase):
    def test_source_and_frozen_resource_paths_ignore_cwd_without_reading_user_profile(self):
        with tempfile.TemporaryDirectory(prefix='musicfull-installer-path-test-') as directory:
            temp = Path(directory)
            cwd = temp / 'unrelated working directory'
            cwd.mkdir()
            browser = temp / 'brave.exe'
            browser.write_bytes(b'fixture-only')
            code = r'''
import json,sys
from pathlib import Path
root=Path(sys.argv[1]);mode=sys.argv[2];browser=Path(sys.argv[3]);sys.path.insert(0,str(root))
if mode=='frozen':sys._MEIPASS=str(root)
import musicfull.storage as s
from musicfull.visual_assets import ASSET_NAMES,asset_path
from musicfull.browser import find_brave,DATA
from musicfull.downloads import ffmpeg
from playwright._impl._driver import compute_driver_executable
assert s.ROOT==root and DATA==s.DATA and not s.DATA.is_relative_to(root)
assert all(asset_path(name).is_file() for name in ASSET_NAMES)
assert len(s.load_default_library())>0
assert Path(find_brave(str(browser))).resolve()==browser.resolve()
assert Path(ffmpeg()).is_absolute() and Path(ffmpeg()).is_file()
assert all(Path(value).is_absolute() and Path(value).is_file() for value in compute_driver_executable())
assert not s.DATA.exists(), 'Import-only audit must not construct Store or create the data directory.'
print(json.dumps({'success':True,'mode':mode,'resources':len(ASSET_NAMES),'data_created':False}))
'''
            environment = dict(os.environ, LOCALAPPDATA=str(temp / 'private'), PYTHONDONTWRITEBYTECODE='1')
            for mode in ('source', 'frozen'):
                with self.subTest(mode=mode):
                    process = subprocess.run([sys.executable, '-c', code, str(ROOT), mode, str(browser)],
                                             cwd=cwd, env=environment, capture_output=True, text=True,
                                             encoding='utf-8', errors='replace', timeout=30,
                                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    self.assertEqual(process.returncode, 0, process.stderr)
                    self.assertTrue(json.loads(process.stdout)['success'])


if __name__ == '__main__':
    unittest.main()

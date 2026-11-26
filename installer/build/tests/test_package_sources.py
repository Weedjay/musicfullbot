"""Source-pack fixtures only; no release ZIP, engine, profile or GUI is used."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from installer.build import package_sources as package


class SourcePackageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='musicfull-sources-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / 'source'
        self.root.mkdir()
        self.output = Path(temporary.name) / 'result.zip'
        for name in package.REQUIRED:
            self.write(name, '[MusicFullBot]\r\n'.encode('utf-16') if name.endswith('.ini') else b'public-fixture')

    def write(self, name, data=b'fixture'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_explicit_selection_excludes_private_builds_environments_and_old_releases(self):
        omitted = ('installer/build-output/setup-engine.exe', 'installer/build-output/report.json',
                   '.tools/compiler.txt', '.venv-local/pyvenv.cfg', '.test-data/result.json',
                   'musicfull/browser-profile/Cookies', 'musicfull/settings.json',
                   'tests/history.json', 'tools/credentials.json', 'tools/.env',
                   'musicfull/__pycache__/module.pyc', 'assets/original_logo.png',
                   'assets/ORIGEM.md', 'dist/old.zip', 'musicfull/my-track.mp3',
                   'musicfull/settings.ini', 'installer/engine/private-data.ini', 'tests/history.ini',
                   'musicfull/browser-profiles/chrome/private.json', 'musicfull/browser-profiles/edge/private.json')
        for name in omitted:
            self.write(name, b'PRIVATE-MUST-NOT-APPEAR')
        self.write('tests/test_public.py', b'pass\n')
        web_sources = ('musicfull/web_assets/app.js', 'musicfull/web_assets/styles.css',
                       'musicfull/web_assets/fonts/Manrope.woff2', 'musicfull/web_assets/fonts/OFL.txt',
                       'musicfull/web_assets/vendor/lucide/LICENSE')
        for name in web_sources:
            self.write(name, b'public-web-fixture')
        report = package.build_source_zip(self.root, self.output)
        with zipfile.ZipFile(self.output) as archive:
            names = archive.namelist()
            self.assertIn('tests/test_public.py', names)
            self.assertTrue(set(package.REQUIRED).issubset(names))
            self.assertTrue(set(web_sources).issubset(names))
            self.assertTrue(set(omitted).isdisjoint(names))
            self.assertFalse(any(b'PRIVATE-MUST-NOT-APPEAR' in archive.read(name) for name in names))
            manifest = json.loads(archive.read(package.MANIFEST_NAME))
            self.assertEqual(archive.read('installer/engine/install-marker.ini'),
                             '[MusicFullBot]\r\n'.encode('utf-16'))
            self.assertEqual(report['source_files'], len(manifest['files']))
            self.assertEqual(manifest['kind'], 'source-only')
            for record in manifest['files']:
                data = archive.read(record['path'])
                self.assertEqual(record['sha256'], hashlib.sha256(data).hexdigest())
        self.assertTrue(report['sources_verified_after_read'])

    def test_archive_is_deterministic(self):
        first = package.build_source_zip(self.root, self.output)
        output2 = self.output.with_name('second.zip')
        second = package.build_source_zip(self.root, output2)
        self.assertEqual(first['archive_sha256'], second['archive_sha256'])
        self.assertEqual(self.output.read_bytes(), output2.read_bytes())

    def test_missing_source_or_changed_file_does_not_replace_existing_archive(self):
        self.output.write_bytes(b'old-good-archive')
        source = self.root / 'main.py'
        source.unlink()
        with self.assertRaisesRegex(package.SourcePackageError, 'obrigatórias'):
            package.build_source_zip(self.root, self.output)
        source.write_bytes(b'fixture')
        original = package._sha256

        def changed(path):
            return 'different' if path == source else original(path)

        with patch.object(package, '_sha256', changed):
            with self.assertRaisesRegex(package.SourcePackageError, 'mudou'):
                package.build_source_zip(self.root, self.output)
        self.assertEqual(self.output.read_bytes(), b'old-good-archive')
        self.assertFalse(list(self.output.parent.glob('result.zip.*.tmp')))

    def test_links_and_report_overwriting_sources_are_rejected(self):
        path = self.root / 'tools/link.py'
        path.parent.mkdir(exist_ok=True)
        try:
            path.symlink_to(self.root / 'main.py')
        except OSError:
            # Windows accounts without Developer Mode need no link privilege
            # to exercise the same rejection through the reparse metadata.
            path.write_bytes(b'fixture')
            regular = package.Path.is_symlink
            with patch.object(package.Path, 'is_symlink', lambda candidate: candidate == path or regular(candidate)):
                with self.assertRaisesRegex(package.SourcePackageError, 'Link'):
                    package.source_files(self.root)
        else:
            with self.assertRaisesRegex(package.SourcePackageError, 'Link'):
                package.source_files(self.root)
        path.unlink()
        with patch.object(package, 'ROOT', self.root):
            with self.assertRaisesRegex(package.SourcePackageError, 'relatório'):
                package.main(['--output', str(self.output), '--report', str(self.root / 'presets.json')])
        self.assertFalse(self.output.exists())
        self.assertEqual((self.root / 'presets.json').read_bytes(), b'public-fixture')

    def test_report_can_use_excluded_build_output_without_entering_archive(self):
        report = self.root / 'installer/build-output/source-report.json'
        with patch.object(package, 'ROOT', self.root):
            self.assertEqual(package.main(['--output', str(self.output), '--report', str(report)]), 0)
        self.assertTrue(json.loads(report.read_text(encoding='utf-8'))['success'])
        with zipfile.ZipFile(self.output) as archive:
            self.assertNotIn('installer/build-output/source-report.json', archive.namelist())
        for name in ('musicfull/library.json', 'installer/browser-profile/report.json'):
            with self.subTest(name=name), self.assertRaises(package.SourcePackageError):
                package.validate_report_path(self.root, self.output, self.root / name)


if __name__ == '__main__':
    unittest.main()

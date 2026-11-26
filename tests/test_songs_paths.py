"""Destination tests use temporary paths/fake Shell APIs, never real Documents."""
import ctypes
from pathlib import Path
import runpy
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from musicfull import paths


class SongsPathsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='musicfull-songs-paths-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.documents = self.root / 'OneDrive - Estúdio' / 'Documentos'

    def fake_shell(self, name, result=0):
        buffer = ctypes.create_unicode_buffer(str(name))
        def retrieve(folder_id, flags, token, output):
            self.assertEqual(ctypes.string_at(folder_id, 16),
                             UUID('FDD39AD0-238F-46AF-ADB4-6C85480369C7').bytes_le)
            self.assertEqual(flags, 0x4000)  # DONT_VERIFY, never CREATE/default path
            self.assertIsNone(token)
            ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(buffer)
            return result
        shell = SimpleNamespace(SHGetKnownFolderPath=Mock(side_effect=retrieve))
        ole = SimpleNamespace(CoTaskMemFree=Mock())
        return shell, ole, buffer

    def test_import_does_not_resolve_or_create_directories(self):
        with patch.object(paths.ctypes, 'WinDLL', side_effect=AssertionError('native call'), create=True), \
                patch.object(Path, 'mkdir', side_effect=AssertionError('filesystem write')):
            runpy.run_path(paths.__file__)

    def test_known_folder_respects_unicode_redirection_and_frees_shell_memory(self):
        shell, ole, buffer = self.fake_shell(self.documents)
        with patch.object(paths.sys, 'platform', 'win32'), \
                patch.object(paths.ctypes, 'WinDLL', side_effect=[shell, ole], create=True), \
                patch.object(Path, 'mkdir', side_effect=AssertionError('filesystem write')):
            self.assertEqual(paths.documents_directory(), self.documents)
        ole.CoTaskMemFree.assert_called_once()
        self.assertEqual(ole.CoTaskMemFree.call_args.args[0].value, ctypes.addressof(buffer))
        self.assertEqual(shell.SHGetKnownFolderPath.restype, ctypes.c_int32)
        self.assertFalse(self.documents.exists())

    def test_native_failure_frees_allocated_memory_and_does_not_guess_documents(self):
        shell, ole, buffer = self.fake_shell(self.documents, -2147024891)
        with patch.object(paths.sys, 'platform', 'win32'), \
                patch.object(paths.ctypes, 'WinDLL', side_effect=[shell, ole], create=True):
            with self.assertRaisesRegex(OSError, '80070005'):
                paths.documents_directory()
        ole.CoTaskMemFree.assert_called_once()
        self.assertEqual(ole.CoTaskMemFree.call_args.args[0].value, ctypes.addressof(buffer))

    def test_resolving_default_is_read_only(self):
        with patch.object(paths, 'documents_directory', return_value=self.documents), \
                patch.object(Path, 'mkdir', side_effect=AssertionError('filesystem write')):
            self.assertEqual(paths.default_songs_directory(), self.documents / 'MusicFull Bot/songs')
        self.assertFalse(self.documents.exists())

    def test_saved_nonempty_destination_is_preserved_exactly_without_shell_lookup(self):
        saved = str(self.root / 'Minhas músicas' / 'subpasta')
        with patch.object(paths, 'documents_directory', side_effect=AssertionError('unneeded lookup')):
            self.assertEqual(paths.initial_songs_destination(saved), saved)

    def test_only_blank_settings_use_default(self):
        with patch.object(paths, 'documents_directory', return_value=self.documents):
            for stored in ('', '  ', None):
                with self.subTest(stored=stored):
                    self.assertEqual(paths.initial_songs_destination(stored),
                                     str(self.documents / 'MusicFull Bot/songs'))

    def test_first_use_can_create_default_and_preserves_existing_songs(self):
        with patch.object(paths, 'documents_directory', return_value=self.documents):
            default = paths.default_songs_directory()
            self.assertFalse(default.exists())
            self.assertEqual(paths.prepare_default_songs_directory(default), default)
            song = default / '1.mp3'
            song.write_bytes(b'preserve existing song')
            paths.prepare_default_songs_directory(default)
            self.assertEqual(song.read_bytes(), b'preserve existing song')

    def test_missing_custom_destination_is_not_created(self):
        custom = self.root / 'Custom' / 'Typed folder'
        with patch.object(paths, 'documents_directory', return_value=self.documents):
            self.assertEqual(paths.prepare_default_songs_directory(custom), custom)
        self.assertFalse(custom.exists())
        self.assertFalse(self.documents.exists())

    def test_existing_custom_destination_needs_no_documents_lookup(self):
        with patch.object(paths, 'documents_directory', side_effect=AssertionError('unneeded lookup')):
            self.assertEqual(paths.prepare_default_songs_directory(self.root), self.root)
            self.assertEqual(paths.destination_dialog_directory(str(self.root)), self.root)

    def test_folder_dialog_falls_back_to_existing_documents_without_creating_songs(self):
        self.documents.mkdir(parents=True)
        with patch.object(paths, 'documents_directory', return_value=self.documents):
            self.assertEqual(paths.destination_dialog_directory(''), self.documents)
            self.assertEqual(paths.destination_dialog_directory(str(self.root / 'missing')), self.documents)
        self.assertFalse((self.documents / 'MusicFull Bot').exists())


if __name__ == '__main__':
    unittest.main()

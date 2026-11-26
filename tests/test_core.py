import json
import tempfile
import threading
import unittest
import wave
import asyncio
import copy
from pathlib import Path
from musicfull.downloads import commit_numbered, validate_audio
from musicfull.storage import ROOT, validate_library
from musicfull.musicful import Musicful


class CoreTests(unittest.TestCase):
    def test_library(self):
        items = validate_library(json.loads((ROOT / 'presets.json').read_text(encoding='utf-8')))
        self.assertEqual(len(items), 29)
        self.assertEqual(sum(p['category'] == 'Lo-Fi' for p in items), 10)
        self.assertTrue(any('2026' in p['styles'] for p in items))
        self.assertFalse(any('NOTA 100' in p['styles'] for p in items))

    def test_reject_duplicates(self):
        items = json.loads((ROOT / 'presets.json').read_text(encoding='utf-8'))
        duplicate = copy.deepcopy(items[0])
        duplicate['id'] = 'another-id'
        duplicate['styles'] = '  ' + duplicate['styles'] + ',   '
        with self.assertRaises(ValueError):
            validate_library(items + [duplicate])

    def test_unvalidated_adapter_blocks_before_browser_access(self):
        # No fake successful generation: verify the safety gate without a browser.
        adapter = Musicful(None, threading.Event())
        adapter.config['validated'] = False
        with self.assertRaisesRegex(RuntimeError, 'seletores autenticados'):
            asyncio.run(adapter.check())

    def test_sequence_and_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source.wav'
            source.write_bytes(b'test audio')
            folder = root / 'output'
            for number in range(1, 11):
                self.assertEqual(commit_numbered(source, folder, '.wav').name, f'{number}.wav')
            (folder / '15.mp3').write_bytes(b'original')
            self.assertEqual(commit_numbered(source, folder, '.wav').name, '16.wav')
            self.assertEqual((folder / '15.mp3').read_bytes(), b'original')

    def test_new_run_after_thirty_files_continues_thirty_one_to_forty(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'Natal'
            folder.mkdir()
            for number in range(1, 31):
                (folder / f'{number}.mp3').write_bytes(f'original {number}'.encode())
            source = Path(directory) / 'new.mp3'
            source.write_bytes(b'new audio')
            saved = [commit_numbered(source, folder, '.mp3').name for _ in range(10)]
            self.assertEqual(saved, [f'{number}.mp3' for number in range(31, 41)])
            for number in range(1, 31):
                self.assertEqual((folder / f'{number}.mp3').read_bytes(), f'original {number}'.encode())

    def test_valid_audio_and_fake_download(self):
        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / 'audio.wav'
            with wave.open(str(audio), 'wb') as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(b'\0\0' * 16000)
            validate_audio(audio, threading.Event())
            with self.assertRaises(ValueError):
                validate_audio(audio, threading.Event(), expected_format='mp3')
            audio.write_text('<html>Login required</html>')
            with self.assertRaises(ValueError):
                validate_audio(audio, threading.Event())


if __name__ == '__main__':
    unittest.main()

import os
import re
import subprocess
from pathlib import Path


def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def validate_audio(path, stop, expected_format=None):
    """Decode the complete audio, rejecting HTML, truncated and empty streams."""
    input_format = ['-f', expected_format] if expected_format else []
    process = subprocess.Popen(
        [ffmpeg(), '-v', 'error', '-xerror', *input_format, '-i', str(path), '-map', '0:a:0',
         '-f', 'null', '-'], stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        while True:
            try:
                _, error = process.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                if stop.is_set():
                    raise InterruptedError('Interrompido durante validação.')
        if process.returncode or path.stat().st_size < 512:
            raise ValueError('Download não é um áudio válido: ' + error.decode(errors='replace')[:250])
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()


def commit_numbered(source, folder, extension):
    """Reserve the next number atomically; never overwrite another file."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    extension = extension.lower()
    if extension not in {'.mp3', '.wav', '.m4a', '.ogg', '.flac', '.aac', '.opus', '.webm'}:
        raise ValueError('Formato de áudio não reconhecido.')
    numbers = [int(p.stem) for p in folder.iterdir() if re.fullmatch(r'\d+', p.stem)]
    number = max(numbers, default=0) + 1
    while True:
        target = folder / f'{number}{extension}'
        try:
            with target.open('xb') as output, Path(source).open('rb') as input_file:
                import shutil
                shutil.copyfileobj(input_file, output)
                output.flush()
                os.fsync(output.fileno())
            return target
        except FileExistsError:
            number += 1
        except Exception:
            target.unlink(missing_ok=True)
            raise

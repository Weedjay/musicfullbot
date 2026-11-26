"""Versioned JSONL contract; a partial final line never becomes a status event."""

from dataclasses import dataclass
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys

PROTOCOL_VERSION = 1
APP_VERSION = '3.2.0'
APP_ID = '{B604FA9D-4822-4AFA-B881-858BDE571738}'
QA_APP_ID = '{C14CC9B5-86B8-4357-9CE0-E3F0610A73DC}'
APP_MUTEX = r'Local\MusicFullBot.Application'
QA_APP_MUTEX = r'Local\MusicFullBot.QA.Application'
MARKER_NAME = 'musicfull-install.ini'
OWNED_FILES_NAME = 'musicfull-owned-files.txt'


@contextmanager
def _shared_status_stream(path):
    """Share reads, writes and delete/rename while briefly reading the journal."""
    if sys.platform != 'win32':
        with Path(path).open('rb') as stream:
            yield stream
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # GENERIC_READ; FILE_SHARE_READ|WRITE|DELETE; OPEN_EXISTING; NORMAL.
    handle = kernel.CreateFileW(str(path), 0x80000000, 0x1 | 0x2 | 0x4, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    try:
        stream = os.fdopen(descriptor, 'rb')
    except BaseException:
        os.close(descriptor)
        raise
    with stream:
        yield stream


@dataclass(frozen=True)
class InstallEvent:
    schema: int
    session: str
    sequence: int
    event: str
    phase: str
    message: str
    current: int | None = None
    total: int | None = None
    percent: int | None = None
    cancelable: bool = False
    native_operation: str = ''

    @classmethod
    def from_dict(cls, value, session):
        if not isinstance(value, dict) or value.get('schema') != PROTOCOL_VERSION or value.get('session') != session:
            raise ValueError('Unknown installation event/session.')
        sequence = value.get('sequence')
        if type(sequence) is not int or sequence < 1:
            raise ValueError('Invalid event sequence.')
        fields = {}
        for key in ('event', 'phase', 'message'):
            text = value.get(key)
            if not isinstance(text, str) or len(text) > 4096:
                raise ValueError('Invalid event text.')
            fields[key] = text
        for key in ('current', 'total', 'percent'):
            number = value.get(key)
            if number is not None and (type(number) is not int or number < 0):
                raise ValueError('Invalid progress value.')
            fields[key] = number
        if fields['percent'] is not None and fields['percent'] > 100:
            raise ValueError('Invalid percentage.')
        if fields['current'] is not None and fields['total'] is not None and fields['current'] > fields['total']:
            raise ValueError('Progress exceeds total.')
        if type(value.get('cancelable')) is not bool:
            raise ValueError('Invalid cancellation state.')
        operation = value.get('native_operation', '')
        if not isinstance(operation, str) or len(operation) > 4096:
            raise ValueError('Invalid native operation.')
        return cls(PROTOCOL_VERSION, session, sequence, cancelable=value['cancelable'], native_operation=operation, **fields)


class StatusReader:
    """Tail only this run's journal, bounding malformed/untrusted input."""

    MAX_LINE_BYTES = 65536
    MAX_READ_BYTES = 1024 * 1024

    def __init__(self, path, session):
        self.path = Path(path)
        self.session = session
        self.offset = 0
        self.pending = b''
        self.sequence = 0
        self.invalid_lines = 0
        self.read_error = None
        self._discard_line = False

    def read(self):
        try:
            with _shared_status_stream(self.path) as stream:
                stream.seek(self.offset)
                data = stream.read(self.MAX_READ_BYTES)
                self.offset += len(data)
        except FileNotFoundError:
            return []
        except OSError as error:
            self.read_error = str(error)
            return []
        events = []
        for chunk in (self.pending + data).splitlines(keepends=True):
            complete = chunk.endswith(b'\n')
            if self._discard_line:
                self._discard_line = not complete
                continue
            if len(chunk) > self.MAX_LINE_BYTES:
                self.invalid_lines += 1
                self._discard_line = not complete
                continue
            if not complete:
                self.pending = chunk
                break
            self.pending = b''
            try:
                value = json.loads(chunk.decode('utf-8-sig'))
                event = InstallEvent.from_dict(value, self.session)
            except (UnicodeDecodeError, ValueError, TypeError):
                self.invalid_lines += 1
                continue
            if event.sequence > self.sequence:
                self.sequence = event.sequence
                events.append(event)
        else:
            self.pending = b''
        return events

"""User destinations. Importing or resolving a path never creates folders."""
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
from uuid import UUID


class _GUID(ctypes.Structure):
    _fields_ = [('data1', ctypes.c_uint32), ('data2', ctypes.c_uint16),
                ('data3', ctypes.c_uint16), ('data4', ctypes.c_ubyte * 8)]


_DOCUMENTS = _GUID.from_buffer_copy(UUID('FDD39AD0-238F-46AF-ADB4-6C85480369C7').bytes_le)
_DONT_VERIFY = 0x00004000


def documents_directory():
    """Resolve the current Windows Documents folder, including redirection.

    DONT_VERIFY avoids creating or probing a potentially remote folder. The
    default-path flag is deliberately absent so OneDrive/redirection is kept.
    https://learn.microsoft.com/windows/win32/api/shlobj_core/nf-shlobj_core-shgetknownfolderpath
    """
    if sys.platform != 'win32':
        raise OSError('A pasta Documentos deve ser localizada pelo Windows.')
    shell = ctypes.WinDLL('shell32', use_last_error=True)
    ole = ctypes.WinDLL('ole32', use_last_error=True)
    shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(_GUID), wintypes.DWORD,
                                         wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    shell.SHGetKnownFolderPath.restype = ctypes.c_int32
    ole.CoTaskMemFree.argtypes, ole.CoTaskMemFree.restype = [ctypes.c_void_p], None
    result_path = ctypes.c_void_p()
    try:
        result = shell.SHGetKnownFolderPath(ctypes.byref(_DOCUMENTS), _DONT_VERIFY, None,
                                            ctypes.byref(result_path))
        if result != 0 or not result_path.value:
            raise OSError(f'Não foi possível localizar a pasta Documentos (0x{result & 0xFFFFFFFF:08X}).')
        directory = Path(ctypes.wstring_at(result_path.value))
        if not directory.is_absolute():
            raise OSError('O Windows não retornou uma pasta Documentos válida.')
        return directory
    finally:
        # The API requires freeing its allocation even on a failed HRESULT.
        if result_path.value:
            ole.CoTaskMemFree(result_path)


def default_songs_directory():
    """Return Documents/MusicFull Bot/songs without touching the filesystem."""
    return documents_directory() / 'MusicFull Bot' / 'songs'


def initial_songs_destination(stored):
    """Keep an existing user choice exactly; only blank settings use default."""
    if isinstance(stored, str) and stored.strip():
        return stored
    return str(default_songs_directory())


def prepare_default_songs_directory(directory):
    """On first use without Setup, create only the default destination.

    Existing/custom destinations remain untouched; the caller validates that
    the returned path is a directory. mkdir never replaces existing content.
    """
    directory = Path(directory).expanduser()
    if not directory.is_dir() and directory == default_songs_directory():
        directory.mkdir(parents=True, exist_ok=True)
    return directory


def destination_dialog_directory(current):
    """Prefer a valid saved destination, then the default's existing ancestor."""
    if isinstance(current, str) and current.strip():
        directory = Path(current).expanduser()
        if directory.is_dir():
            return directory
    directory = default_songs_directory()
    while not directory.is_dir() and directory != directory.parent:
        directory = directory.parent
    return directory

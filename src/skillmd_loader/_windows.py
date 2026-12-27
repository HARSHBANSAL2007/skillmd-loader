"""Windows local-volume reads with pinned directories and reparse-point checks."""

import ctypes
import msvcrt
import os
import re
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from pathlib import Path

from ._filesystem import read_bytes, scan_names, validate_part
from ._models import SkillPathError

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_FILE_SHARE_READ = 0x1
_FILE_LIST_DIRECTORY = 0x1
_FILE_READ_ATTRIBUTES = 0x80
_GENERIC_READ = 0x80000000
_OPEN_EXISTING = 3
_OPEN_REPARSE_POINT = 0x00200000
_BACKUP_SEMANTICS = 0x02000000
_DIRECTORY = 0x10
_REPARSE_POINT = 0x400
_FILE_TYPE_DISK = 1
_LOCAL_DRIVE_TYPES = {2, 3, 6}  # Removable, fixed and RAM disk.


class _FileInformation(ctypes.Structure):
    _fields_ = [
        ("attributes", wintypes.DWORD),
        ("creation", wintypes.FILETIME),
        ("access", wintypes.FILETIME),
        ("write", wintypes.FILETIME),
        ("volume_serial", wintypes.DWORD),
        ("size_high", wintypes.DWORD),
        ("size_low", wintypes.DWORD),
        ("links", wintypes.DWORD),
        ("index_high", wintypes.DWORD),
        ("index_low", wintypes.DWORD),
    ]


_create_file = _kernel32.CreateFileW
_create_file.argtypes = (
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
)
_create_file.restype = wintypes.HANDLE
_get_information = _kernel32.GetFileInformationByHandle
_get_information.argtypes = (wintypes.HANDLE, ctypes.POINTER(_FileInformation))
_get_information.restype = wintypes.BOOL
_get_file_type = _kernel32.GetFileType
_get_file_type.argtypes = (wintypes.HANDLE,)
_get_file_type.restype = wintypes.DWORD
_get_drive_type = _kernel32.GetDriveTypeW
_get_drive_type.argtypes = (wintypes.LPCWSTR,)
_get_drive_type.restype = wintypes.UINT
_close_handle = _kernel32.CloseHandle
_close_handle.argtypes = (wintypes.HANDLE,)
_close_handle.restype = wintypes.BOOL


def _open(path: Path, *, directory: bool) -> tuple[int, _FileInformation]:
    handle = _create_file(
        str(path),
        _FILE_LIST_DIRECTORY | _FILE_READ_ATTRIBUTES if directory else _GENERIC_READ,
        _FILE_SHARE_READ,
        None,
        _OPEN_EXISTING,
        _OPEN_REPARSE_POINT | _BACKUP_SEMANTICS,
        None,
    )
    if handle is None or handle == _INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = _FileInformation()
        if not _get_information(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.attributes & _REPARSE_POINT:
            raise SkillPathError("Windows reparse points, including junctions, are disabled.")
        if _get_file_type(handle) != _FILE_TYPE_DISK or bool(info.attributes & _DIRECTORY) != directory:
            raise SkillPathError("Unexpected file or directory type.")
        return handle, info
    except BaseException:
        _close_handle(handle)
        raise


class _WindowsDirectory:
    def __init__(self, path: Path, volume: int) -> None:
        self._path = path
        self._volume = volume

    def names(self, *, directories: bool = False) -> list[str]:
        return scan_names(self._path, directories=directories)

    @contextmanager
    def child(self, name: str) -> Iterator["_WindowsDirectory"]:
        validate_part(name)
        with _open_directory(self._path / name) as child:
            if child._volume != self._volume:
                raise SkillPathError("Cross-volume directories inside skill roots are disabled.")
            yield child

    def read(self, name: str, limit: int) -> bytes:
        validate_part(name)
        handle, info = _open(self._path / name, directory=False)
        try:
            if info.links != 1 or info.volume_serial != self._volume:
                raise SkillPathError("Only single-link files on the same volume can be read.")
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
        except BaseException:
            _close_handle(handle)
            raise
        try:
            return read_bytes(fd, limit)
        finally:
            os.close(fd)


@contextmanager
def _open_directory(path: Path) -> Iterator[_WindowsDirectory]:
    handle, info = _open(path, directory=True)
    try:
        yield _WindowsDirectory(path, info.volume_serial)
    finally:
        _close_handle(handle)


@contextmanager
def open_windows_root(path: Path) -> Iterator[_WindowsDirectory]:
    if (
        not re.fullmatch(r"[A-Za-z]:\\", path.anchor)
        or _get_drive_type(path.anchor) not in _LOCAL_DRIVE_TYPES
    ):
        raise SkillPathError("Windows skill roots require a local drive-letter volume.")
    with ExitStack() as stack:
        directory = stack.enter_context(_open_directory(Path(path.anchor)))
        for part in path.parts[1:]:
            directory = stack.enter_context(directory.child(part))
        yield directory

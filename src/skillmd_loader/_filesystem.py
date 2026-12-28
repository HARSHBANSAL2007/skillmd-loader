"""Read bounded files relative to already-open directories."""

import errno
import os
import re
import stat
from collections.abc import Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from pathlib import Path
from typing import Protocol

from ._models import SkillLimitError, SkillPathError

_MAX_DIRECTORY_ENTRIES = 2048
_RESERVED_DEVICE = re.compile(r"^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])$", re.IGNORECASE)
_NOFOLLOW: int = getattr(os, "O_NOFOLLOW", 0)
_DIRECTORY: int = getattr(os, "O_DIRECTORY", 0)
_NONBLOCK: int = getattr(os, "O_NONBLOCK", 0)


def validate_part(part: str) -> None:
    if (
        not part
        or part in {".", ".."}
        or part.endswith((".", " "))
        or any(char in r'/\:"<>|?*' or ord(char) < 32 or ord(char) == 127 for char in part)
        or _RESERVED_DEVICE.fullmatch(part.split(".", 1)[0].rstrip(" "))
    ):
        raise SkillPathError("Invalid path component.")


def resource_parts(path: str) -> tuple[str, ...]:
    parts = tuple(path.split("/"))
    if len(parts) > 32:
        raise SkillLimitError("Resource path has too many components.")
    for part in parts:
        validate_part(part)
    return parts


def scan_names(path: int | Path, *, directories: bool) -> list[str]:
    names: list[str] = []
    with os.scandir(path) as entries:
        for count, entry in enumerate(entries, start=1):
            if count > _MAX_DIRECTORY_ENTRIES:
                raise SkillLimitError("Directory exceeds the entry limit.")
            if not directories or entry.is_symlink() or entry.is_dir(follow_symlinks=False):
                names.append(entry.name)
    return sorted(names)


def read_bytes(descriptor: int, limit: int) -> bytes:
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise SkillPathError("Only regular, single-link files can be read.")
    if info.st_size > limit:
        raise SkillLimitError("File exceeds the byte limit.")
    chunks = bytearray()
    while len(chunks) <= limit:
        chunk = os.read(descriptor, min(64 * 1024, limit - len(chunks) + 1))
        if not chunk:
            return bytes(chunks)
        chunks.extend(chunk)
    raise SkillLimitError("File exceeds the byte limit.")


class Directory(Protocol):
    def names(self, *, directories: bool = False) -> list[str]: ...
    def child(self, name: str) -> AbstractContextManager["Directory"]: ...
    def read(self, name: str, limit: int) -> bytes: ...


class _PosixDirectory:
    def __init__(self, fd: int) -> None:
        self._fd = fd
        self._device = os.fstat(fd).st_dev

    def names(self, *, directories: bool = False) -> list[str]:
        return scan_names(self._fd, directories=directories)

    @contextmanager
    def child(self, name: str) -> Iterator["_PosixDirectory"]:
        with _posix_child(name, self._fd) as child:
            if child._device != self._device:
                raise SkillPathError("Cross-device directories inside skill roots are disabled.")
            yield child

    def read(self, name: str, limit: int) -> bytes:
        validate_part(name)
        before = os.stat(name, dir_fd=self._fd, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_dev != self._device:
            raise SkillPathError("Only regular, single-link files on the same device can be read.")
        fd = os.open(name, os.O_RDONLY | _NOFOLLOW | _NONBLOCK, dir_fd=self._fd)
        try:
            after = os.fstat(fd)
            if (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino):
                raise SkillPathError("File identity changed during open.")
            return read_bytes(fd, limit)
        finally:
            os.close(fd)


@contextmanager
def _posix_child(path: str, parent: int | None) -> Iterator[_PosixDirectory]:
    if parent is not None:
        validate_part(path)
    try:
        fd = os.open(path, os.O_RDONLY | _DIRECTORY | _NOFOLLOW, dir_fd=parent)
    except OSError as exc:
        if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise SkillPathError("Directory traversal requires real directories.") from None
        raise
    try:
        yield _PosixDirectory(fd)
    finally:
        os.close(fd)


@contextmanager
def open_root(path: Path) -> Iterator[Directory]:
    if os.name == "nt":
        from ._windows import open_windows_root

        with open_windows_root(path) as root:
            yield root
        return
    if (
        os.name != "posix"
        or not (_NOFOLLOW and _DIRECTORY and _NONBLOCK)
        or os.open not in os.supports_dir_fd
        or os.scandir not in os.supports_fd
        or os.stat not in os.supports_dir_fd
        or os.stat not in os.supports_follow_symlinks
    ):
        raise SkillPathError("The platform lacks required directory-descriptor safeguards.")
    if path.anchor != "/":
        raise SkillPathError("Skill root must be an absolute local directory.")
    with ExitStack() as stack:
        directory = stack.enter_context(_posix_child(path.anchor, None))
        for part in path.parts[1:]:
            directory = stack.enter_context(_posix_child(part, directory._fd))
        yield directory

"""Hold a file open the way another Windows program does."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast


@contextmanager
def held_open_for_delete(path: Path) -> Iterator[None]:
    """Keep ``path`` open while letting others delete it (Windows only).

    The file can then be marked for deletion, but it keeps its name, and so
    keeps its directory from being removed, until this handle is closed.
    """

    import ctypes
    from ctypes import wintypes

    windows_ctypes = cast(Any, ctypes)
    kernel32 = windows_ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    generic_read = 0x80000000
    share_read_write_delete = 0x7
    open_existing = 3
    handle = kernel32.CreateFileW(
        str(path), generic_read, share_read_write_delete, None, open_existing, 0, None
    )
    if handle == ctypes.c_void_p(-1).value:
        raise windows_ctypes.WinError(windows_ctypes.get_last_error())
    try:
        yield
    finally:
        kernel32.CloseHandle(handle)

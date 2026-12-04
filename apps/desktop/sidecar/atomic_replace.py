"""Rename a finished temp file over its destination (095).

On Windows an on-access scanner can keep a file that was just read open without
delete sharing for a few milliseconds after the reader closed it. ``os.replace``
over that file then fails with winerror 5 (access denied) or 32 (sharing
violation) although nothing in this process holds it. Those two errors are
retried a bounded number of times; every other failure is raised at once, and a
denial that outlasts the attempts raises the first error. On POSIX this is a
plain ``os.replace``.
"""

from __future__ import annotations

import os
import time

_RETRY_SHARING_DENIALS = os.name == "nt"
_SHARING_DENIALS = frozenset({5, 32})
# Waits before each retry; their sum (0.31 s) caps the delay this adds.
_BACKOFF_SECONDS = (0.01, 0.02, 0.04, 0.08, 0.16)


def _is_sharing_denial(exc: PermissionError) -> bool:
    return getattr(exc, "winerror", None) in _SHARING_DENIALS


def replace_file(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
    """``os.replace(src, dst)``, retrying a brief Windows sharing denial."""
    try:
        os.replace(src, dst)
        return
    except PermissionError as exc:
        if not (_RETRY_SHARING_DENIALS and _is_sharing_denial(exc)):
            raise
        first = exc
    for delay in _BACKOFF_SECONDS:
        time.sleep(delay)
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            if not _is_sharing_denial(exc):
                raise
    raise first

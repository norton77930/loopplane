"""Paths of a file store that Windows opens at any length.

Windows refuses a path of 260 characters or more, and a new directory of 248 or
more, unless the machine and the program both allow long paths. The verbatim form
(``\\\\?\\``) has no such limit. Windows also takes it as written: ``..``, ``/``
and a trailing dot are not normalised in it. So it is made only from the full path
that Windows itself makes of a path, and it names the same file. Links are not
followed to make it, so a check that refuses a link still sees the link.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_VERBATIM = "\\\\?\\"
_VERBATIM_UNC = "\\\\?\\UNC\\"
_LONGEST_DIRECTORY = 247


def openable_path(path: Path, *, room: int = 0) -> Path:
    """``path`` in a form that can be opened, with ``room`` characters below it.

    A path that Windows opens as it is comes back unchanged, and so does every path
    on another system. The result is only for calls to the system: a store must not
    put it into a record, a reference or a message.
    """

    if os.name != "nt":
        return path
    full = os.path.abspath(path)
    if len(full.encode("utf-16-le", "surrogatepass")) // 2 + room <= _LONGEST_DIRECTORY:
        return path
    if full.startswith((_VERBATIM, "\\\\.\\")):
        return path
    if full.startswith("\\\\"):
        return Path(_VERBATIM_UNC + full[2:])
    return Path(_VERBATIM + full)


@contextmanager
def plain_error_paths() -> Iterator[None]:
    """Let no error out that names a file by its verbatim path."""

    try:
        yield
    except Exception as exc:
        seen: set[int] = set()
        pending: list[BaseException | None] = [exc]
        while pending:
            error = pending.pop()
            if error is None or id(error) in seen:
                continue
            seen.add(id(error))
            if isinstance(error, OSError):
                # Only a name that changes is set: a name set to None is printed.
                if (plain := _plain(error.filename)) is not None:
                    error.filename = plain
                if (plain := _plain(error.filename2)) is not None:
                    error.filename2 = plain
            pending += (error.__cause__, error.__context__)
        raise


def _plain(name: object) -> str | None:
    """The usual form of a verbatim path, or ``None`` for any other name."""

    if not isinstance(name, str):
        return None
    if name.startswith(_VERBATIM_UNC):
        return "\\\\" + name[len(_VERBATIM_UNC) :]
    if name.startswith(_VERBATIM) and name[5:6] == ":":
        return name[len(_VERBATIM) :]
    return None

"""Filesystem USD-ledger storage (the default backend; G22 Phase C, ADR 0010): the
running USD total per ``(principal_id, month)`` as a small JSON file under a
host-overridable base directory, the :class:`~decimal.Decimal` stored as a string
(exact; never float). ``add`` reads-sums-writes-flushes under a per-key lock.

**Single-process-honest**: the in-process lock gives NO cross-process atomicity — use
:class:`~loopplane.ledger.postgres.PostgresUsdLedger` for the multi-process story.
Implements the ``UsdLedger`` Protocol (``base.py``).
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

from anyio import to_thread

from loopplane.long_paths import openable_path, plain_error_paths

_ATTEMPTS = 6
# More room than any path has, so ``openable_path`` gives every path the same form.
_ANY_PATH = 260

# One lock for each ledger file, for all the ledgers of this process. The thread that
# writes holds it, not the task: a task that is cancelled leaves a write under way, and
# the next one must not read the total before that is done.
_LOCKS: dict[str, threading.Lock] = {}


def _lock(path: Path) -> threading.Lock:
    real = os.path.realpath(openable_path(path))
    # One key for one file, whether its path is long enough for the other form or not.
    key = os.path.normcase(openable_path(Path(real), room=_ANY_PATH))
    return _LOCKS.setdefault(key, threading.Lock())


def _ride_out[T](work: Callable[[], T]) -> T:
    """Do ``work`` again after a transient Windows sharing violation: a rename fails
    with ``PermissionError`` for a few milliseconds while a scanner, an indexer or a
    reader has the target open, and so does a read while a rename is under way."""
    for attempt in range(_ATTEMPTS - 1):
        try:
            return work()
        except PermissionError:
            time.sleep(0.01 * (attempt + 1))
    return work()


def _replace(source: Path, target: Path) -> None:
    _ride_out(lambda: os.replace(source, target))


class FileUsdLedger:
    def __init__(self, base_dir: Path) -> None:
        self._base = base_dir

    def _file(self, principal_id: str, month: str) -> Path:
        # A content hash keeps an arbitrary principal_id (an opaque claim value, not a
        # safe UUID) from traversing the filesystem.
        digest = hashlib.sha256(f"{principal_id}\x00{month}".encode()).hexdigest()
        return openable_path(self._base / f"{digest}.json")

    async def add(self, principal_id: str, month: str, usd: Decimal) -> Decimal:
        """Add ``usd`` to ``(principal_id, month)`` and flush before returning the new
        total; serialized by a per-key lock (single-process-honest). The work is done in
        a worker thread, which goes on to its end when the caller is cancelled."""
        return await to_thread.run_sync(
            self._add_sync, principal_id, month, usd, abandon_on_cancel=True
        )

    @plain_error_paths()
    def _add_sync(self, principal_id: str, month: str, usd: Decimal) -> Decimal:
        path = self._file(principal_id, month)
        with _lock(path):
            new_total = self._read(path) + usd
            path.parent.mkdir(parents=True, exist_ok=True)
            # Write beside the target, fsync, then replace: a crash mid-write leaves
            # the previous total intact instead of an empty file `_read` cannot parse.
            temp = path.with_name(f".{uuid.uuid4().hex[:8]}.tmp")
            try:
                with temp.open("x", encoding="utf-8", newline="\n") as handle:
                    json.dump(
                        {
                            "principal_id": principal_id,
                            "month": month,
                            "usd_total": str(new_total),
                        },
                        handle,
                    )
                    handle.flush()
                    os.fsync(handle.fileno())
                _replace(temp, path)
            except BaseException:
                temp.unlink(missing_ok=True)
                raise
            return new_total

    @plain_error_paths()
    def get(self, principal_id: str, month: str) -> Decimal:
        return _ride_out(lambda: self._read(self._file(principal_id, month)))

    @staticmethod
    def _read(path: Path) -> Decimal:
        if not path.is_file():
            return Decimal(0)
        return Decimal(str(json.loads(path.read_text("utf-8"))["usd_total"]))

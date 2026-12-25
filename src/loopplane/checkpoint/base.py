"""The checkpoint store boundary: a Protocol over durable, append-only session records
plus the storage-agnostic ``SessionSummary`` it lists (contracts/checkpoint-store.md;
Constitution IV). Implementations: ``FileCheckpointStore`` (the default, ``file.py``)
and ``SqliteCheckpointStore`` (``sqlite.py``). The interface is single-tenant — every
operation is keyed by ``session_id``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from loopplane.checkpoint.records import CheckpointRecord


@dataclass(frozen=True)
class SessionSummary:
    session_id: str
    label: str | None
    created_at: datetime
    last_active_at: datetime
    principal_id: str | None = None
    model: str | None = None
    starred: bool = False
    forked_from_session_id: str | None = None
    forked_from_sequence: int | None = None
    context_id: str | None = None
    context_name: str | None = None
    context_workspace_label: str | None = None
    context_status: str | None = None
    search_snippet: str | None = None


def new_session_id(records: Sequence[CheckpointRecord]) -> str:
    """The id of the one session that ``records`` describe, else ``ValueError``.

    For the stores' ``write_new_session``.
    """

    numbers = [record.sequence for record in records]
    if (
        len({record.session_id for record in records}) != 1
        or len(set(numbers)) != len(numbers)
        or numbers != sorted(numbers)
    ):
        raise ValueError("expected the records of one session with rising numbers")
    return records[0].session_id


def session_exists_error() -> ValueError:
    return ValueError("the session already has records")


class CheckpointStore(Protocol):
    """Durable, append-only session records behind a storage-agnostic seam."""

    async def append(self, record: CheckpointRecord) -> None:
        """Durably persist one record, flushed/committed before returning;
        appends for one session are serialized (FR-080, FR-084)."""
        ...

    async def write_new_session(self, records: Sequence[CheckpointRecord]) -> None:
        """Durably write all records of one new session in one step (ADR 0029 D14).

        All or none of them: an error, or the end of the process in between, leaves
        no session, also none in ``list_sessions``. Flushed/committed before
        returning, as ``append`` is. ``ValueError`` and nothing written for an empty
        list, for records of several sessions or with numbers that do not rise, and
        for a session that already has records. A fork needs this method; a host with
        a store that lacks it refuses to fork and works as before otherwise.

        The ``session-meta`` of a fork is its last record, not record 1: a store that
        reads it takes the latest one. These records do not go through ``append``, so
        a store that does more there (mirror, encrypt) has to do the same here."""
        ...

    def load(self, session_id: str) -> tuple[list[CheckpointRecord], list[str]]:
        """The session's records in append order, plus reported problems (e.g.
        skipped corrupt records, FR-083); an unknown session yields ``([], [])``."""
        ...

    def list_sessions(self) -> list[SessionSummary]:
        """Identity + recency for every session, most-recent-first; a
        missing/never-written store yields an empty list (FR-085)."""
        ...

    async def create_session_metadata(
        self,
        session_id: str,
        *,
        created_at: datetime,
        label: str | None = None,
        principal_id: str | None = None,
        model: str | None = None,
        forked_from_session_id: str | None = None,
        forked_from_sequence: int | None = None,
    ) -> None:
        """Create an empty durable session by appending its initial metadata."""
        ...

    async def update_session_metadata(
        self,
        session_id: str,
        *,
        label: str | None = None,
        model: str | None = None,
        starred: bool | None = None,
        forked_from_session_id: str | None = None,
        forked_from_sequence: int | None = None,
        context_id: str | None = None,
        context_name: str | None = None,
        context_workspace_label: str | None = None,
        context_status: str | None = None,
    ) -> None:
        """Update additive session metadata by appending a fresh meta record."""
        ...

    async def set_title(self, session_id: str, title: str) -> None:
        """Update a session's title by appending a fresh session-meta record
        (append-only); the latest title wins in ``list_sessions`` and on
        rebuild. A no-op on an unknown session (030)."""
        ...

    def delete_session(self, session_id: str) -> None:
        """Durably remove a session's records; idempotent on an unknown id (030)."""
        ...

"""The recording boundary (FR-080, FR-094): owned by the Controller, never
the loop. History appends and run terminations become checkpoint records as
they occur; each append is flushed before the producing operation completes.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import anyio

from loopplane.checkpoint.base import CheckpointStore
from loopplane.checkpoint.records import (
    AssistantMessageRecord,
    AssistantMessageRecordPayload,
    CheckpointRecord,
    ReplacementDecisionRecord,
    ReplacementDecisionRecordPayload,
    SessionMetaPayload,
    SessionMetaRecord,
    TerminationRecord,
    TerminationRecordPayload,
    ToolResultRecord,
    ToolResultRecordPayload,
    UserInputRecord,
    UserInputRecordPayload,
)
from loopplane.events.emitter import EventSink
from loopplane.events.envelope import (
    RunTerminatedEvent,
    RuntimeEvent,
    TerminationReason,
)
from loopplane.loop.history import HistoryEntry, is_tool_results_entry
from loopplane.model.content import ToolResultBlock


class SessionRecorder:
    def __init__(
        self,
        *,
        store: CheckpointStore,
        session_id: str,
        created_at: datetime,
        label: str | None = None,
        principal_id: str | None = None,
        model: str | None = None,
        forked_from_session_id: str | None = None,
        forked_from_sequence: int | None = None,
        next_sequence: int = 1,
        meta_recorded: bool = False,
        is_deleted: Callable[[], bool] = lambda: False,
    ) -> None:
        self._store = store
        self._session_id = session_id
        self._initial_meta = SessionMetaPayload(
            created_at=created_at,
            label=label,
            principal_id=principal_id,
            model=model,
            forked_from_session_id=forked_from_session_id,
            forked_from_sequence=forked_from_sequence,
        )
        self._next_sequence = next_sequence
        self._meta_recorded = meta_recorded
        self._is_deleted = is_deleted
        # Serializes session-meta writes: the initial meta (flag + append) and
        # every metadata update, so an update never reads a store that is missing
        # an in-flight meta, and never starts from another update's stale latest.
        # Turn records do not take it; they allocate sequences synchronously.
        self._meta_lock = anyio.Lock()

    async def _append(self, record: CheckpointRecord) -> None:
        # A run that is still ending must not bring a deleted session back.
        if not self._is_deleted():
            await self._store.append(record)

    def _sequence(self) -> int:
        value = self._next_sequence
        self._next_sequence += 1
        return value

    def _now(self) -> datetime:
        return datetime.now(UTC)

    def _sync_with_store(self) -> SessionMetaRecord | None:
        """The store's latest session-meta; never allocate a sequence the store
        already holds, and never re-record an initial meta it already has."""
        records, _ = self._store.load(self._session_id)
        latest: SessionMetaRecord | None = None
        for record in records:
            if isinstance(record, SessionMetaRecord):
                latest = record
        if records:
            self._next_sequence = max(
                self._next_sequence, max(record.sequence for record in records) + 1
            )
        if latest is not None:
            self._meta_recorded = True
        return latest

    async def _ensure_meta(self) -> None:
        if self._meta_recorded:
            return
        async with self._meta_lock:
            await self._ensure_meta_unlocked()

    async def _ensure_meta_unlocked(self) -> None:
        if self._meta_recorded:
            return
        self._meta_recorded = True
        await self._append(
            SessionMetaRecord(
                session_id=self._session_id,
                sequence=self._sequence(),
                recorded_at=self._now(),
                payload=self._initial_meta,
            )
        )

    async def update_metadata(
        self,
        *,
        create: bool = False,
        label: str | None = None,
        model: str | None = None,
        starred: bool | None = None,
        context_id: str | None = None,
        context_name: str | None = None,
        context_workspace_label: str | None = None,
        context_status: str | None = None,
    ) -> None:
        """Append a fresh session-meta (latest wins) using this recorder's own
        sequence allocator, so a loaded session's metadata writes never collide
        with its turn records. ``None`` keeps a field; ``create`` first records
        the initial session-meta. Without ``create``, a session with no durable
        meta yet keeps the change for its initial meta (nothing is written).
        """
        overrides = {
            key: value
            for key, value in {
                "label": label,
                "model": model,
                "starred": starred,
                "context_id": context_id,
                "context_name": context_name,
                "context_workspace_label": context_workspace_label,
                "context_status": context_status,
            }.items()
            if value is not None
        }
        async with self._meta_lock:
            latest = self._sync_with_store()
            if latest is None and create and not self._meta_recorded:
                await self._ensure_meta_unlocked()
                latest = self._sync_with_store()
            if latest is None:
                if not self._meta_recorded:
                    self._initial_meta = self._initial_meta.model_copy(update=overrides)
                return
            await self._append(
                SessionMetaRecord(
                    session_id=self._session_id,
                    sequence=self._sequence(),
                    recorded_at=self._now(),
                    payload=latest.payload.model_copy(update=overrides),
                )
            )

    async def record_entry(self, entry: HistoryEntry) -> None:
        await self._ensure_meta()
        if entry.role == "assistant":
            await self._append(
                AssistantMessageRecord(
                    session_id=self._session_id,
                    sequence=self._sequence(),
                    recorded_at=self._now(),
                    payload=AssistantMessageRecordPayload(blocks=list(entry.blocks)),
                )
            )
            return
        if is_tool_results_entry(entry):
            for block in entry.blocks:
                if not isinstance(block, ToolResultBlock):
                    continue
                await self._append(
                    ToolResultRecord(
                        session_id=self._session_id,
                        sequence=self._sequence(),
                        recorded_at=self._now(),
                        payload=ToolResultRecordPayload(block=block),
                    )
                )
            return
        await self._append(
            UserInputRecord(
                session_id=self._session_id,
                sequence=self._sequence(),
                recorded_at=self._now(),
                payload=UserInputRecordPayload(blocks=list(entry.blocks)),
            )
        )

    async def record_replacement(
        self,
        *,
        artifact_reference: str,
        replaced_call_id: str,
        preview: str,
        decided_at: datetime,
    ) -> None:
        await self._ensure_meta()
        await self._append(
            ReplacementDecisionRecord(
                session_id=self._session_id,
                sequence=self._sequence(),
                recorded_at=self._now(),
                payload=ReplacementDecisionRecordPayload(
                    artifact_reference=artifact_reference,
                    replaced_call_id=replaced_call_id,
                    preview=preview,
                    decided_at=decided_at,
                ),
            )
        )

    async def record_termination(
        self, reason: TerminationReason, turns_taken: int
    ) -> None:
        await self._ensure_meta()
        await self._append(
            TerminationRecord(
                session_id=self._session_id,
                sequence=self._sequence(),
                recorded_at=self._now(),
                payload=TerminationRecordPayload(
                    reason=reason, turns_taken=turns_taken
                ),
            )
        )


class RecordingSink:
    """Wraps the outbound sink: a run termination is recorded durably before
    the event is forwarded (append-as-you-go).
    """

    def __init__(self, inner: EventSink, recorder: SessionRecorder) -> None:
        self._inner = inner
        self._recorder = recorder

    async def __call__(self, event: RuntimeEvent) -> None:
        if isinstance(event, RunTerminatedEvent) and not event.replay:
            await self._recorder.record_termination(
                event.payload.reason, event.payload.turns_taken
            )
        await self._inner(event)

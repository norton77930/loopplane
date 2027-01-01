"""Interactive session registry for the web/API host (011).

A session keeps a Phase-2 ``host.session(...)`` open in a background task held by
the app lifespan, so submit / answer / cancel requests reach the same live
``Session`` across requests (FR-007-FR-010). The session's normalized events flow
to an unbounded SSE channel the events endpoint drains; closing the session ends
the background task and frees the (sequential) host for the next one.
"""

from __future__ import annotations

import logging
import math
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import (
    AbstractAsyncContextManager,
    asynccontextmanager,
    nullcontext,
    suppress,
)
from dataclasses import dataclass
from datetime import UTC, datetime

import anyio
from anyio.abc import TaskGroup
from anyio.streams.memory import MemoryObjectReceiveStream

from loopplane.events import RuntimeEvent, serialize_event
from loopplane.host import LoopPlaneHost, RunActiveError, Session
from loopplane.webapi import streaming
from loopplane.webapi.admission import AdmissionRejected
from loopplane.webapi.replay import EventReplayRecord, EventReplayStore

_log = logging.getLogger(__name__)

_STREAM_CLOSED = (anyio.BrokenResourceError, anyio.ClosedResourceError)


def start_contained[*Args](
    task_group: TaskGroup, work: Callable[[*Args], Awaitable[None]], *args: *Args
) -> None:
    """Start one conversation's work in the task group that all of them share. An
    error that left it would cancel every other conversation, so it ends here. The
    work answers its own caller; this only keeps the rest going."""

    async def contained() -> None:
        try:
            await work(*args)
        except Exception as exc:
            _log.warning("work of a conversation failed (%s)", type(exc).__name__)

    task_group.start_soon(contained)


@dataclass
class SessionEntry:
    """A live interactive session: its handle, its SSE event channel, the event
    that closes it, the principal id that owns it (022), and whether its model
    accepts image input (036, for the submit endpoint's degradation check)."""

    session: Session
    events: MemoryObjectReceiveStream[str]
    close: anyio.Event
    owner: str
    accepts_media: bool = False
    supports_structured_output: bool = False  # 045 — for the submit degradation check
    replay_buffer: deque[tuple[int, str]] | None = (
        None  # 058 — None = off (byte-identical)
    )
    host: LoopPlaneHost | None = None  # 077 — owning routed host for safe projections
    model: str | None = None  # catalog name in use; None = the server's own model

    @property
    def ended(self) -> bool:
        """Nothing may start here any more. An entry can outlive its conversation
        for a moment, and by then the host may belong to somebody else."""
        return self.close.is_set() or self.session.deleted


class Openings:
    """Turns for one conversation: only one request at a time opens it or writes its
    records outside a run. An opening reads the last record number and goes on from
    there, so nothing may be written in between. Whoever began may end it from another
    task, so an opening can last longer than its request."""

    def __init__(self) -> None:
        self._under_way: dict[str, anyio.Event] = {}

    async def begin(self, session_id: str) -> None:
        while (other := self._under_way.get(session_id)) is not None:
            await other.wait()
        self._under_way[session_id] = anyio.Event()

    def end(self, session_id: str) -> None:
        self._under_way.pop(session_id).set()

    @asynccontextmanager
    async def turn(self, session_id: str) -> AsyncIterator[None]:
        await self.begin(session_id)
        try:
            yield
        finally:
            self.end(session_id)


def frame_sequence(frame: str) -> int | None:
    """The event ``sequence`` parsed from an SSE frame's leading ``id:`` line, or
    ``None`` when the frame carries no id line (058 reconnect dedup helper)."""

    if not frame.startswith("id: "):
        return None
    newline = frame.find("\n")
    if newline == -1:
        return None
    try:
        return int(frame[4:newline])
    except ValueError:
        return None


async def reconnect_stream(
    buffer: deque[tuple[int, str]] | None,
    last_event_id: str | None,
    live: AsyncIterator[str],
    *,
    durable_records: Iterable[EventReplayRecord] = (),
) -> AsyncIterator[str]:
    """The session SSE stream with 058 reconnect support.

    While it is silent, comment lines go out in between (``streaming.next_frame``).

    With no buffer / no (or malformed) ``Last-Event-ID`` this is the byte-identical
    live pass-through. On a valid reconnect it delivers every frame after
    ``last_event_id`` exactly once, in sequence order: the retained buffer (frames
    after ``last_id``) is **merged** with the frames already queued in the live
    stream (drained non-blocking), keyed by sequence, and emitted in sequence
    order; then new live frames continue (deduped). Merging — rather than
    replay-then-skip against a high-water mark — is what keeps a frame that the
    bounded ring evicted but is still queued in the live stream from being lost,
    and keeps the merged backlog in order.
    """

    durable_records = tuple(durable_records)
    last_id: int | None = None
    if (buffer is not None or durable_records) and last_event_id is not None:
        try:
            last_id = int(last_event_id)
        except ValueError:
            last_id = None

    if last_id is None:
        # No buffer / no (or malformed) Last-Event-ID: byte-identical pass-through.
        with suppress(StopAsyncIteration):
            while True:
                yield await streaming.next_frame(live)
        return

    # Merge the retained buffer with the live frames already queued (both after
    # last_id), keyed by sequence so each frame is delivered once, in order. The
    # live drain is non-blocking so an idle session still replays its backlog now.
    merged: dict[int, str] = {
        seq: frame for seq, frame in list(buffer or ()) if seq > last_id
    }
    for record in durable_records:
        if record.sequence > last_id:
            merged[record.sequence] = record.frame
    if isinstance(live, MemoryObjectReceiveStream):
        while True:
            try:
                frame = live.receive_nowait()
            except (anyio.WouldBlock, anyio.EndOfStream, *_STREAM_CLOSED):
                break
            seq = frame_sequence(frame)
            if seq is not None and seq > last_id:
                merged[seq] = frame
    max_yielded = last_id
    for seq in sorted(merged):
        yield merged[seq]
        max_yielded = seq
    # Continue with new live frames, skipping any already delivered above.
    with suppress(StopAsyncIteration):
        while True:
            frame = await streaming.next_frame(live)
            seq = frame_sequence(frame)
            if seq is not None and seq <= max_yielded:
                continue
            yield frame
            if seq is not None:
                max_yielded = max(max_yielded, seq)


async def replay_store_stream(
    store: EventReplayStore,
    session_id: str,
    principal_id: str,
    last_event_id: str | None,
    *,
    limit: int,
    poll_interval_seconds: float,
    idle_polls: int | None = None,
) -> AsyncIterator[str]:
    """Replay frames from a durable store and tail until no more frames arrive, with
    comment lines while there are none."""

    try:
        last_seen = int(last_event_id) if last_event_id is not None else -1
    except ValueError:
        last_seen = -1
    idle_count = 0
    last_sent = anyio.current_time()
    while True:
        records, _problems = store.load_after(
            session_id, principal_id, last_seen, limit=limit
        )
        if records:
            idle_count = 0
            for record in records:
                yield record.frame
                last_seen = max(last_seen, record.sequence)
            last_sent = anyio.current_time()
            continue
        if idle_polls is not None:
            idle_count += 1
            if idle_count >= idle_polls:
                return
        if anyio.current_time() - last_sent >= streaming.KEEPALIVE_SECONDS:
            yield streaming.KEEPALIVE_FRAME
            last_sent = anyio.current_time()
        await anyio.sleep(poll_interval_seconds)


async def run_session(
    host: LoopPlaneHost,
    sessions: dict[str, SessionEntry],
    ready: anyio.Event,
    box: dict[str, str],
    owner: str,
    accepts_media: bool = False,
    supports_structured_output: bool = False,
    replay_buffer: int = 0,
    replay_store: EventReplayStore | None = None,
    model: str | None = None,
    bound: AbstractAsyncContextManager[object] | None = None,
    reopen: str | None = None,
    model_in_use: str | None = None,
) -> None:
    """Hold a ``host.session`` open until closed; register its handle + SSE
    channel under its owning principal. The opener is answered on every way out:
    ``ready`` is set, with ``box['error']`` naming why no session opened. An error
    that is neither "busy" nor a refused admission is raised once that is done.

    ``reopen`` is the id of an old conversation to open again instead of a new one
    (ADR 0029); the error is ``missing`` when the host did not find it. ``model`` is
    what a new one asked for, ``model_in_use`` the catalog name it got.

    When ``replay_buffer`` > 0 (058), each SSE frame carries an ``id:`` line (the
    event sequence) and is retained in a bounded per-session ring buffer for
    ``Last-Event-ID`` reconnect replay; 0 (the default) keeps the byte-identical
    ``data:``-only pass-through.
    """

    send, receive = anyio.create_memory_object_stream[str](math.inf)
    buf: deque[tuple[int, str]] | None = (
        deque(maxlen=replay_buffer) if replay_buffer > 0 else None
    )

    live: Session | None = None
    entry: SessionEntry | None = None

    async def sink(event: RuntimeEvent) -> None:
        # A gone client must never crash or hang the session (FR-006 posture).
        if buf is not None or replay_store is not None:
            frame = f"id: {event.sequence}\ndata: {serialize_event(event)}\n\n"
            if replay_store is not None:
                with suppress(Exception):
                    await replay_store.append(
                        EventReplayRecord(
                            session_id=box["sid"],
                            sequence=event.sequence,
                            principal_id=owner,
                            frame=frame,
                            recorded_at=datetime.now(UTC),
                        )
                    )
                    # Deleted while the frame was being written: the delete could
                    # not see it. (Closing ends the delivery of later events.)
                    if live is not None and live.deleted:
                        replay_store.delete_session(box["sid"])
            if buf is not None:
                buf.append((event.sequence, frame))
        else:
            frame = f"data: {serialize_event(event)}\n\n"
        with suppress(*_STREAM_CLOSED):
            await send.send(frame)

    close = anyio.Event()
    try:
        async with bound if bound is not None else nullcontext():
            opening = (
                host.session(sink, principal_id=owner, model=model)
                if reopen is None
                # Without the host's folder it would work in the server's own.
                else host.resume_session(
                    reopen, sink, principal_id=owner, working_scope=host.working_scope
                )
            )
            async with opening as session:
                box["sid"] = session.session_id
                live = session
                entry = sessions[session.session_id] = SessionEntry(
                    session,
                    receive,
                    close,
                    owner,
                    accepts_media,
                    supports_structured_output,
                    replay_buffer=buf,
                    host=host,
                    model=model_in_use,
                )
                ready.set()
                try:
                    await close.wait()
                finally:
                    # Also when a lost grant ends it, and before the host is free.
                    close.set()
    except AdmissionRejected as exc:
        box["error"] = exc.kind
    except RunActiveError:
        box["error"] = "conflict"
    except KeyError:
        if reopen is not None:
            box["error"] = "missing"
        raise
    finally:
        if not ready.is_set():
            box.setdefault("error", "internal")
            ready.set()
        # Only its own: the conversation may have been opened again.
        if entry is not None and sessions.get(box["sid"]) is entry:
            del sessions[box["sid"]]
        with suppress(*_STREAM_CLOSED):
            await send.aclose()

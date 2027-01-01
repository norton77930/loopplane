"""SSE event streaming for the web/API host (011).

Forwards a run's normalized events to a connected client as Server-Sent Events —
each frame the public ``serialize_event`` of the event (Constitution VI: a
streaming **consumer** of the recorded normalized stream, never a re-emitter).
Fail-safe: a slow, failing, or disconnecting client never crashes or hangs the
run; the run is driven on an unbounded channel so a sink send never blocks it
(FR-004-FR-006, NFR-005).
"""

from __future__ import annotations

import math
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, nullcontext, suppress

import anyio
from anyio.streams.memory import MemoryObjectReceiveStream

from loopplane.events import RuntimeEvent, serialize_event
from loopplane.host import LoopPlaneHost, PlatformFairnessRejected, Prompt
from loopplane.host.host import NO_STRUCTURED_OUTPUT
from loopplane.webapi.admission import AdmissionRejected
from loopplane.webapi.models import ErrorResponse, RunResult

_STREAM_CLOSED = (anyio.BrokenResourceError, anyio.ClosedResourceError)

# A silent stream sends a comment line this often, so that nothing between the server
# and the client takes the connection for a dead one. SSE clients ignore comments.
KEEPALIVE_SECONDS = 15.0
KEEPALIVE_FRAME = ": keepalive\n\n"


async def next_frame(frames: AsyncIterator[str]) -> str:
    """The next of ``frames``, or a comment line when none came for
    ``KEEPALIVE_SECONDS``. The comment line is made here, for this client only: it is
    no event, has no sequence and is not kept for a replay.

    A frame that comes as the wait ends is not lost: an anyio channel gives it to the
    receiver or keeps it. Any other iterator would end with the wait, so its wait has
    no limit."""
    channel = isinstance(frames, MemoryObjectReceiveStream)
    with anyio.move_on_after(KEEPALIVE_SECONDS if channel else math.inf):
        return await anext(frames)
    return KEEPALIVE_FRAME


def _frame(data_json: str, *, event: str | None = None) -> str:
    prefix = f"event: {event}\n" if event else ""
    return f"{prefix}data: {data_json}\n\n"


def refused_run_detail(exc: ValueError) -> str:
    """The public detail for a run that the host refused. A schema gets this far
    when the web was told that the model takes one and the host's model does not."""
    if str(exc) == NO_STRUCTURED_OUTPUT:
        return NO_STRUCTURED_OUTPUT
    return "permission mode unavailable"


async def run_event_stream(
    host: LoopPlaneHost,
    prompt: Prompt,
    principal_id: str | None = None,
    output_schema: dict[str, object] | None = None,
    model: str | None = None,
    permission_mode: str | None = None,
    on_session: Callable[[str], None] | None = None,
    bound: AbstractAsyncContextManager[object] | None = None,
) -> AsyncIterator[str]:
    """Drive one run and yield its normalized events as SSE frames in recorded
    order, then a final ``outcome`` frame (or an ``error`` frame on conflict).

    ``prompt`` is the assembled run input — either text, or a block sequence
    carrying image input (036)."""

    send, receive = anyio.create_memory_object_stream[str](math.inf)

    async def sink(event: RuntimeEvent) -> None:
        # A gone/slow client must never crash or hang the run (FR-006).
        with suppress(*_STREAM_CLOSED):
            await send.send(_frame(serialize_event(event)))

    async def drive() -> None:
        try:
            try:
                async with bound if bound is not None else nullcontext():
                    outcome = await host.run(
                        prompt,
                        sink,
                        principal_id=principal_id,
                        output_schema=output_schema,
                        model=model,
                        permission_mode=permission_mode,
                    )
                if on_session is not None:
                    on_session(outcome.session_id)
                final = _frame(
                    RunResult.from_outcome(outcome).model_dump_json(), event="outcome"
                )
            except ValueError as exc:
                final = _frame(
                    ErrorResponse(detail=refused_run_detail(exc)).model_dump_json(),
                    event="error",
                )
            except AdmissionRejected as exc:
                final = _frame(
                    ErrorResponse(detail=str(exc)).model_dump_json(),
                    event="error",
                )
            except PlatformFairnessRejected:
                final = _frame(
                    ErrorResponse(detail="capacity exceeded").model_dump_json(),
                    event="error",
                )
            except RuntimeError:
                final = _frame(
                    ErrorResponse(detail="a run is already active").model_dump_json(),
                    event="error",
                )
            with suppress(*_STREAM_CLOSED):
                await send.send(final)
        finally:
            await send.aclose()

    async with anyio.create_task_group() as task_group:
        task_group.start_soon(drive)
        async with receive:
            with suppress(StopAsyncIteration):
                while True:
                    yield await next_frame(receive)

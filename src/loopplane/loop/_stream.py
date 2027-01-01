"""What a model turn waits for, until it comes or the run is stopped (issue #161)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, suppress

import anyio
import anyio.lowlevel

from loopplane.gateway.gateway import _stop_on_cancel

# How long the stream may take to close when it did not come to its end.
CLOSE_SECONDS = 2.0


async def read_until_stopped[T](
    parts: AsyncIterable[T],
    cancellation: anyio.Event,
    handle: Callable[[T], Awaitable[None]],
) -> None:
    """Give each part to ``handle`` until the stream ends or ``cancellation`` is set.

    Stop ends only the wait for the next part: a part that has arrived is always
    handled to its end. The stream is closed before this returns, by the task that
    read it. What it raises arrives here unchanged, unless Stop ended the wait.
    """
    stream = aiter(parts)
    waiting = False
    arrived_late: list[T] = []
    failure: BaseException | None = None
    # One scope around the whole stream, not one for each part: a stream may keep a
    # scope of its own open between two parts, and scopes must be left in order.
    async with _stop_on_cancel(cancellation, when=lambda: waiting) as stop:
        with stop:
            try:
                while True:
                    waiting = True
                    try:
                        part = await anext(stream)
                    except StopAsyncIteration:
                        break
                    finally:
                        waiting = False
                    if stop.cancel_called:
                        # It came together with Stop. Anything awaited in here
                        # would be cut off, so it is handled below.
                        arrived_late.append(part)
                        break
                    await handle(part)
                    await anyio.lowlevel.checkpoint()
                    if cancellation.is_set():
                        break
            except BaseException as exc:
                if stop.cancel_called and isinstance(exc, asyncio.CancelledError):
                    raise  # the scope knows whether this is its own cancellation
                if not stop.cancel_called or not isinstance(exc, Exception):
                    # An error, or a cancellation from outside. Raised below: in
                    # here an error would become an ExceptionGroup.
                    failure = exc
                # Else a cleanup failed after Stop, which changes nothing.
            finally:
                # A cleanup that hangs is cancelled by this scope as well. A new
                # one here would lie inside a scope that the stream still has open.
                stop.deadline = anyio.current_time() + CLOSE_SECONDS
                await _close(stream)
    if failure is not None:
        raise failure
    for part in arrived_late:
        await handle(part)


async def with_permit[T](
    permit: AbstractAsyncContextManager[object],
    cancellation: anyio.Event,
    work: Callable[[], Awaitable[T]],
) -> T | None:
    """Do ``work`` while holding ``permit``, or return ``None`` if ``cancellation`` is
    set before it is there.

    Stop ends only the wait for the permit: ``work`` looks at ``cancellation`` itself.
    What it raises arrives here unchanged.
    """
    waiting = True
    result: T | None = None
    failure: BaseException | None = None
    # One scope around all of it: a permit may keep a scope of its own open while it
    # is held, and scopes must be left in order.
    async with _stop_on_cancel(cancellation, when=lambda: waiting) as stop:
        with stop:
            try:
                async with permit:
                    waiting = False
                    if not cancellation.is_set():
                        result = await work()
            except BaseException as exc:  # the same cases as in read_until_stopped
                if stop.cancel_called and isinstance(exc, asyncio.CancelledError):
                    raise
                if not stop.cancel_called or not isinstance(exc, Exception):
                    failure = exc
    if failure is not None:
        raise failure
    return result


async def _close(stream: object) -> None:
    aclose = getattr(stream, "aclose", None)
    if aclose is not None:
        with suppress(Exception):
            await aclose()

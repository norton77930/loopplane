"""Closing a provider's reply (issue #161)."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncGenerator
from contextlib import suppress

import anyio
import anyio.lowlevel


async def close_reply(reply: object) -> None:
    """Close the reply of a provider's client, also one that was not read to its end.

    The clients close it themselves only when they are cancelled or at the end.
    Without this the connection stays open until Python collects the object. An
    error is dropped: what was read is not worse for it.
    """
    if inspect.isasyncgen(reply):
        await _read_cancelled(reply)
    close = getattr(reply, "close", None) or getattr(reply, "aclose", None)
    if close is not None:
        with suppress(Exception):
            await close()


async def _read_cancelled(reply: AsyncGenerator[object]) -> None:
    """Go on reading ``reply`` in a cancelled scope until the cancellation reaches it.

    The client of Google wraps the HTTP reply in generators. ``aclose`` ends only the
    outer one, but a cancelled read goes through to the inner one, which then closes
    the HTTP reply.
    """
    task = asyncio.current_task()
    cancelled_before = task.cancelling() if task is not None else 0
    with anyio.CancelScope() as scope:
        scope.cancel()
        with suppress(Exception):
            async for _ in reply:
                pass  # was already there; only waiting for more is cancelled
    # A cancellation from outside that came together with that of the scope.
    if task is not None and task.cancelling() > cancelled_before:
        await anyio.lowlevel.checkpoint_if_cancelled()
        raise asyncio.CancelledError

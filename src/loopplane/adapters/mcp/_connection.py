"""One MCP server connection, held by a task of its own.

The `mcp` SDK opens a transport and a session inside cancel scopes that belong
to the task that entered them. When the transport breaks, the SDK cancels that
task, and leaving the scopes in another task, or out of order, damages it. So
one task per server enters and leaves them and does nothing else: whatever
happens to the connection ends that task only. Everybody else talks to it
through :class:`ServerConnection`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field
from typing import Any

import anyio

from loopplane.model.boundary import ToolDescriptor

# How long closing may take: the http transport sends a DELETE, websocket has a
# close handshake, and the SDK gives a stdio server about four seconds to exit
# before it ends the process. After this the task is cancelled.
_CLOSE_GRACE_SECONDS = 5.0

# How often the task looks for a transport that ended without cancelling it.
_LOST_CHECK_SECONDS = 1.0


class ConnectionLostError(Exception):
    """The connection ended before the server answered."""


@dataclass
class ConnectedServer:
    """What connecting to one server produced."""

    session: Any
    # The transport's (read, write) streams.
    streams: tuple[Any, Any]
    descriptors: list[ToolDescriptor] = field(default_factory=list)
    # qualified name -> remote name
    tools: dict[str, str] = field(default_factory=dict)
    # 059 — synthetic resource tools: qualified name -> "list" | "read"
    resource_tools: dict[str, str] = field(default_factory=dict)
    fallback_schemas: list[str] = field(default_factory=list)

    @property
    def streams_closed(self) -> bool:
        """Whether the transport ended, also when the server closed it cleanly.

        The SDK cancels nothing then. The transport closes its end of the read
        stream, and only after that the waiting calls get their error.
        """
        return any(
            stream.statistics().open_send_streams == 0 for stream in self.streams
        )


class ServerConnection:
    """The connection to one server, and the task that owns it."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._task: asyncio.Task[None] | None = None
        self._server: ConnectedServer | None = None
        self._error: Exception | None = None
        self._ready = anyio.Event()  # connected, or the task has ended
        self._close = anyio.Event()
        self._leaving = False  # the task is closing the connection, for any reason
        self._lost_before_close = False
        self._closing_limit = anyio.CancelScope()
        self._calls: set[anyio.CancelScope] = set()

    @property
    def lost(self) -> bool:
        """Whether the server was connected and the connection ended by itself."""
        if self._close.is_set():
            return self._lost_before_close
        return self._server is not None and self._ended(self._server)

    def _ended(self, server: ConnectedServer) -> bool:
        return self._leaving or self._close.is_set() or server.streams_closed

    async def open(
        self, connect: Callable[[AsyncExitStack], Awaitable[ConnectedServer]]
    ) -> ConnectedServer:
        """Run ``connect`` in the connection's own task and return its result.

        On a failure or a cancellation everything ``connect`` had entered is
        closed, and the task has ended, before this raises.
        """
        self._task = asyncio.create_task(
            self._hold(connect), name=f"mcp-connection:{self.name}"
        )
        self._task.add_done_callback(lambda _: self._ready.set())
        try:
            await self._ready.wait()
        except asyncio.CancelledError:
            await close_connections([self])
            raise
        if self._server is None:
            raise self._error or ConnectionError("connection closed")
        return self._server

    async def _hold(
        self, connect: Callable[[AsyncExitStack], Awaitable[ConnectedServer]]
    ) -> None:
        try:
            with self._closing_limit:
                async with AsyncExitStack() as stack:
                    try:
                        self._server = server = await connect(stack)
                        self._ready.set()
                        # Nothing announces such an end, and with sse the SDK
                        # leaves the calls waiting: they are released below.
                        # Not an anyio timeout: that would swallow a cancellation
                        # of this task that arrives in the same step.
                        while not self._ended(server):
                            with suppress(TimeoutError):
                                await asyncio.wait_for(
                                    self._close.wait(), _LOST_CHECK_SECONDS
                                )
                    except Exception as exc:
                        # Kept here as well: cleanup that is cut short below
                        # would replace it with a cancellation.
                        self._error = exc
                        raise
                    finally:
                        self._leaving = True
                        for call in self._calls:
                            call.cancel()
                        self._limit_closing()
        except (Exception, BaseExceptionGroup, asyncio.CancelledError) as exc:
            # Nobody awaits this task's result. A broken transport arrives as a
            # cancellation, and leaves the SDK's task groups as nested groups
            # with the cause first.
            cause: BaseException = exc
            while isinstance(cause, BaseExceptionGroup):
                cause = cause.exceptions[0]
            if isinstance(cause, Exception):
                self._error = cause

    def _limit_closing(self) -> None:
        self._closing_limit.deadline = min(
            self._closing_limit.deadline, anyio.current_time() + _CLOSE_GRACE_SECONDS
        )

    def request_close(self) -> asyncio.Task[None] | None:
        """Start closing, and return the task to wait for (None: never opened)."""
        if self._task is not None and not self._close.is_set():
            self._lost_before_close = self.lost
            self._close.set()
            if self._server is None and not self._leaving:
                # Still connecting. This interrupts only the present wait, so the
                # cleanup after it can still say goodbye to the server.
                self._task.cancel()
            self._limit_closing()
        return self._task

    async def call[T](self, request: Callable[[Any], Awaitable[T]]) -> T:
        """Run one request on the session, in the calling task.

        Raises ConnectionLostError when the connection is gone or ends meanwhile:
        the SDK does not answer a call whose transport broke.
        """
        server = self._server
        if server is None or self._ended(server):
            raise ConnectionLostError
        task = asyncio.current_task()
        assert task is not None
        cancellations = task.cancelling()
        with anyio.CancelScope() as waiting:
            self._calls.add(waiting)
            try:
                return await request(server.session)
            except Exception:
                if self._ended(server):
                    raise ConnectionLostError from None
                raise
            finally:
                self._calls.discard(waiting)
        # The scope also swallows a cancellation of the caller that arrived in
        # the same step.
        if task.cancelling() > cancellations:
            raise asyncio.CancelledError
        raise ConnectionLostError


async def close_connections(connections: Sequence[ServerConnection]) -> None:
    """Close the connections and return once their tasks have ended.

    The tasks limit the time themselves, so a cancellation of this wait is kept
    until they are done and raised then: no task outlives the caller.
    """
    tasks = [connection.request_close() for connection in connections]
    cancelled: asyncio.CancelledError | None = None
    with anyio.CancelScope(shield=True):
        while pending := [task for task in tasks if task and not task.done()]:
            try:
                await asyncio.wait(pending)
            except asyncio.CancelledError as exc:
                cancelled = exc
    if cancelled is not None:
        raise cancelled

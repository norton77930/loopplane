"""A broken or closing MCP connection stays the adapter's own affair (#147).

The MCP SDK cancels the task that opened a transport when that transport breaks.
Each scenario here runs in a task of its own, which opens the connection and then
goes on with other work, so a cancellation that reaches it fails the test instead
of the test runner. Every wait is bounded: a call that never returns fails too.
"""

from __future__ import annotations

import asyncio
import socket
import sys
import time
from collections.abc import Awaitable, Iterator
from contextlib import AsyncExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import mcp.client.sse  # noqa: F401  (the first import is slow; not in a test's wait)
import mcp.client.stdio  # noqa: F401
import mcp.client.streamable_http  # noqa: F401
import mcp.client.websocket  # noqa: F401
import pytest

from loopplane.adapters.mcp import MCPServerConfig, MCPToolAdapter, _connection
from loopplane.adapters.mcp import adapter as adapter_module
from loopplane.context import RunContext
from loopplane.errors import ErrorCategory
from loopplane.gateway.spi import AdapterOutput, ErrorOutput
from loopplane.model import TextBlock
from tests.mcp_server_helpers import (
    Behaviour,
    McpServer,
    Transport,
    closed_port,
    mcp_server,
)

pytestmark = pytest.mark.anyio

_WAIT_SECONDS = 10
_LOST = ErrorOutput(
    category=ErrorCategory.ADAPTER_FAULT, message="external server connection lost"
)
_PLAIN_SERVER = Path(__file__).resolve().parents[1] / "fixtures" / "mcp_plain_server.py"


async def _finish[T](work: Awaitable[T], what: str) -> T:
    """The result of ``work`` run as a task of its own, within the time limit."""
    task = asyncio.ensure_future(work)
    await asyncio.wait({task}, timeout=_WAIT_SECONDS)
    if not task.done():
        task.cancel()
        pytest.fail(f"{what} did not finish")
    if task.cancelled():
        pytest.fail(f"{what} was cancelled")
    return task.result()


def _config(server: McpServer, name: str = "srv") -> MCPServerConfig:
    return MCPServerConfig(name=name, transport=server.transport, url=server.url)


async def _call(
    adapter: MCPToolAdapter, name: str = "srv:echo", text: str = "hi"
) -> list[AdapterOutput]:
    context = RunContext(session_id="s", working_scope=Path("."))
    return [output async for output in adapter.invoke(name, {"text": text}, context)]


async def _other_work() -> None:
    """Awaits that a cancellation left behind in this task would end."""
    for _ in range(5):
        await asyncio.sleep(0)
    with anyio.CancelScope():
        await anyio.lowlevel.checkpoint()


def _tasks() -> set[asyncio.Task[Any]]:
    return asyncio.all_tasks()


async def _received(server: McpServer, method: str) -> None:
    assert await asyncio.to_thread(server.received, method)


async def _cancel(
    task: asyncio.Task[Any], scope: anyio.CancelScope, *, scoped: bool
) -> None:
    """Cancel waiting work, by the scope it runs in or as a task, and check that
    the cancellation, and nothing else, ended it."""
    assert not task.done()
    if scoped:
        scope.cancel()
    else:
        task.cancel()
    await asyncio.wait({task}, timeout=_WAIT_SECONDS)
    assert task.done()
    assert task.cancelled() is not scoped
    if scoped:
        task.result()  # raises what the work raised
        assert scope.cancelled_caught


_BREAKS: list[tuple[Transport, Behaviour]] = [
    ("http", "drop"),
    ("http", "500"),
    ("sse", "drop"),
    ("sse", "500"),
    ("websocket", "drop"),
    ("websocket", "close"),
]


@pytest.mark.parametrize(("transport", "how"), _BREAKS)
async def test_a_connection_that_breaks_in_a_call_fails_only_its_own_calls(
    transport: Transport, how: Behaviour
) -> None:
    async def scenario() -> None:
        before = _tasks()
        with mcp_server(transport, tools_call=how) as bad, mcp_server("http") as good:
            adapter = MCPToolAdapter([_config(bad), _config(good, "other")])
            await adapter.connect()
            assert adapter.connection_failures == {}
            assert await _finish(_call(adapter), "the tool call") == [_LOST]
            await _other_work()

            # Lost for good: later calls, resource calls too, do not wait.
            assert await _finish(_call(adapter), "a later call") == [_LOST]
            assert await _finish(
                _call(adapter, "srv:list_resources"), "a resource call"
            ) == [_LOST]
            assert bad.methods.count("tools/call") == 1
            assert adapter.lost_connections == ["srv"]
            assert adapter.connection_failures == {}

            assert await _finish(_call(adapter, "other:echo"), "the other server") == [
                TextBlock(text="echo: hi")
            ]
            await _finish(adapter.shutdown(), "shutdown")
            assert adapter.lost_connections == ["srv"]
            assert _tasks() - before == set()

    await _finish(scenario(), "the task that opened the connections")


async def test_a_server_that_becomes_unreachable_is_lost_on_the_next_call() -> None:
    async def scenario() -> None:
        with mcp_server("http") as server:
            adapter = MCPToolAdapter([_config(server)])
            await adapter.connect()
            assert await _call(adapter) == [TextBlock(text="echo: hi")]
        assert await _finish(_call(adapter), "the tool call") == [_LOST]
        await _other_work()
        await _finish(adapter.shutdown(), "shutdown")

    await _finish(scenario(), "the task that opened the connection")


async def test_an_idle_connection_the_server_closes_is_seen_without_a_call() -> None:
    async def scenario() -> None:
        with mcp_server("websocket") as server:
            adapter = MCPToolAdapter([_config(server)])
            await adapter.connect()
            assert adapter.lost_connections == []
            # A clean close: the SDK cancels nothing. The handshake is over, so
            # this side has seen it.
            await asyncio.to_thread(server.end_websockets)
            with anyio.fail_after(_WAIT_SECONDS):
                while adapter.lost_connections != ["srv"]:
                    await anyio.lowlevel.checkpoint()
            assert await _finish(_call(adapter), "the tool call") == [_LOST]
            assert "tools/call" not in server.methods
            await adapter.shutdown()

    await _finish(scenario(), "the task that opened the connection")


@pytest.mark.parametrize("transport", ["http", "websocket"])
async def test_a_server_error_answer_is_not_a_lost_connection(
    transport: Transport,
) -> None:
    with mcp_server(transport, tools_call="error") as server:
        adapter = MCPToolAdapter([_config(server)])
        await adapter.connect()
        assert await _call(adapter) == [
            ErrorOutput(
                category=ErrorCategory.ADAPTER_FAULT,
                message="external server call failed",
            )
        ]
        assert adapter.lost_connections == []
        server.on.clear()
        assert await _call(adapter) == [TextBlock(text="echo: hi")]
        await adapter.shutdown()
        # Closed on purpose, so not lost; and its tools do not hang.
        assert adapter.lost_connections == []
        assert await _finish(_call(adapter), "a call after shutdown") == [_LOST]


@pytest.mark.parametrize(
    ("transport", "on", "failure"),
    [
        ("http", None, "ConnectError: "),
        ("http", {"initialize": "500"}, "HTTPStatusError: Server error '500"),
        ("http", {"resources_list": "500"}, "HTTPStatusError: Server error '500"),
        ("http", {"resources_list": "drop"}, "RemoteProtocolError: "),
        ("websocket", None, ""),
        ("websocket", {"initialize": "drop"}, "ConnectionClosedError: "),
        ("websocket", {"resources_list": "drop"}, "ConnectionClosedError: "),
        ("websocket", {"resources_list": "close"}, "McpError: Connection closed"),
    ],
)
async def test_a_failed_connect_is_reported_and_leaves_nothing(
    transport: Transport, on: dict[str, Behaviour] | None, failure: str
) -> None:
    async def scenario() -> None:
        before = _tasks()
        with mcp_server(transport, **(on or {})) as bad, mcp_server("http") as good:
            if on is None:
                port = closed_port()
                scheme = "http" if transport == "http" else "ws"
                bad.url = f"{scheme}://127.0.0.1:{port}/"
            adapter = MCPToolAdapter([_config(bad), _config(good, "other")])
            await adapter.connect()
            await _other_work()
            assert set(adapter.connection_failures) == {"srv"}
            assert adapter.connection_failures["srv"].startswith(failure)
            assert "TaskGroup" not in adapter.connection_failures["srv"]
            assert "Cancel" not in adapter.connection_failures["srv"]
            assert {tool.name for tool in adapter.describe()} == {
                "other:echo",
                "other:list_resources",
                "other:read_resource",
            }
            assert adapter.fallback_schemas == []
            assert adapter.lost_connections == []
            assert await _call(adapter, "other:echo") == [TextBlock(text="echo: hi")]
            await adapter.shutdown()
            assert _tasks() - before == set()

    await _finish(scenario(), "the task that connected")


async def test_a_connect_timeout_is_reported_also_when_closing_is_cut_short(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(adapter_module, "_CONNECT_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(_connection, "_CLOSE_GRACE_SECONDS", 0.1)
    before = _tasks()
    with mcp_server("http", tools_list="hold", DELETE="hold") as server:
        adapter = MCPToolAdapter([_config(server)])
        await _finish(adapter.connect(), "connect")
        assert adapter.connection_failures == {"srv": "TimeoutError: "}
        assert _tasks() - before == set()


async def test_shutdown_while_connecting_opens_nothing_more() -> None:
    before = _tasks()
    with mcp_server("http", initialize="hold") as stuck, mcp_server("http") as good:
        adapter = MCPToolAdapter([_config(stuck), _config(good, "other")])
        connecting = asyncio.ensure_future(adapter.connect())
        await _received(stuck, "initialize")
        await _finish(adapter.shutdown(), "shutdown")
        await _finish(connecting, "connect")
        assert set(adapter.connection_failures) == {"srv"}
        assert good.methods == []
        assert _tasks() - before == set()


async def test_a_server_without_resources_still_connects() -> None:
    with mcp_server("http", resources_list="error") as server:
        async with MCPToolAdapter([_config(server)]) as adapter:
            assert adapter.connection_failures == {}
            assert [tool.name for tool in adapter.describe()] == ["srv:echo"]


async def test_adapters_opened_in_one_task_close_in_any_order_and_any_task() -> None:
    async def scenario() -> None:
        before = _tasks()
        with mcp_server("http") as one, mcp_server("websocket") as two:
            first, second = (MCPToolAdapter([_config(server)]) for server in (one, two))
            await first.connect()
            await second.connect()
            await first.shutdown()
            await _other_work()
            assert await _call(second) == [TextBlock(text="echo: hi")]
            await _finish(second.shutdown(), "shutdown from another task")
            await _other_work()
            assert _tasks() - before == set()

    await _finish(scenario(), "the task that opened the connections")


async def test_shutdown_can_run_twice_at_once_and_again() -> None:
    async def scenario() -> None:
        with mcp_server("http") as server:
            adapter = MCPToolAdapter([_config(server)])
            await adapter.shutdown()  # nothing opened yet
            await adapter.connect()
            await asyncio.gather(adapter.shutdown(), adapter.shutdown())
            await adapter.shutdown()
            assert server.methods.count("DELETE") == 1
            await _other_work()

    await _finish(scenario(), "the task that opened the connection")


async def test_shutdown_does_not_wait_long_for_a_server_that_ignores_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        before = _tasks()
        with mcp_server("http", DELETE="hold") as server:
            adapter = MCPToolAdapter([_config(server)])
            await adapter.connect()
            monkeypatch.setattr(_connection, "_CLOSE_GRACE_SECONDS", 0.1)
            await _finish(adapter.shutdown(), "shutdown")
            assert "DELETE" in server.methods
            assert _tasks() - before == set()

    await _finish(scenario(), "the task that opened the connection")


@pytest.mark.parametrize("scoped", [True, False])
async def test_a_cancelled_shutdown_still_closes_the_connection(
    monkeypatch: pytest.MonkeyPatch, scoped: bool
) -> None:
    # Long enough for the cancellation to arrive while shutdown still waits.
    monkeypatch.setattr(_connection, "_CLOSE_GRACE_SECONDS", 2)
    before = _tasks()
    with mcp_server("http", DELETE="hold") as server:
        adapter = MCPToolAdapter([_config(server)])
        await adapter.connect()
        scope = anyio.CancelScope()

        async def close() -> None:
            with scope:
                try:
                    await adapter.shutdown()
                finally:
                    left.append(_tasks() - before - {closing})
                await anyio.sleep_forever()

        left: list[set[asyncio.Task[Any]]] = []
        closing = asyncio.ensure_future(close())
        await _received(server, "DELETE")
        await _cancel(closing, scope, scoped=scoped)
        assert left == [set()]


@pytest.mark.parametrize("scoped", [True, False])
@pytest.mark.parametrize("transport", ["http", "websocket"])
async def test_a_cancelled_connect_leaves_no_task_behind(
    transport: Transport, scoped: bool
) -> None:
    before = _tasks()
    with (
        mcp_server(transport, initialize="hold") as stuck,
        mcp_server("http") as good,
    ):
        adapter = MCPToolAdapter([_config(good, "other"), _config(stuck)])
        scope = anyio.CancelScope()

        async def open_adapter() -> None:
            with scope:
                try:
                    async with adapter:
                        pytest.fail("connected to a server that never answers")
                finally:
                    # The first server was open already: that is closed as well.
                    left.append(_tasks() - before - {opening})

        left: list[set[asyncio.Task[Any]]] = []
        opening = asyncio.ensure_future(open_adapter())
        await _received(stuck, "initialize")
        await _cancel(opening, scope, scoped=scoped)
        assert left == [set()]


@pytest.mark.parametrize("scoped", [True, False])
@pytest.mark.parametrize("transport", ["http", "websocket"])
async def test_a_cancelled_call_leaves_the_connection_usable(
    transport: Transport, scoped: bool
) -> None:
    with mcp_server(transport, tools_call="hold") as server:
        adapter = MCPToolAdapter([_config(server)])
        await adapter.connect()
        scope = anyio.CancelScope()

        async def call() -> None:
            with scope:
                await _call(adapter)
                pytest.fail("the call returned")

        calling = asyncio.ensure_future(call())
        await _received(server, "tools/call")
        await _cancel(calling, scope, scoped=scoped)

        server.on.clear()
        assert await _finish(_call(adapter), "the next call") == [
            TextBlock(text="echo: hi")
        ]
        assert adapter.lost_connections == []
        await adapter.shutdown()


async def _fake_server(_stack: AsyncExitStack) -> _connection.ConnectedServer:
    """A connection that stays open and never answers a request."""
    stream = SimpleNamespace(statistics=lambda: SimpleNamespace(open_send_streams=1))
    return _connection.ConnectedServer(session=None, streams=(stream, stream))


# asyncio delivers two cancellations of one task in the same step as one, and an
# anyio scope that made the first swallows both. The next two tests bring that
# about without depending on time.


async def test_a_call_cancelled_as_its_connection_ends_is_cancelled() -> None:
    connection = _connection.ServerConnection("srv")
    await connection.open(_fake_server)

    async def call() -> None:
        await connection.call(lambda _session: anyio.sleep_forever())

    calling = asyncio.ensure_future(call())
    await _other_work()
    [waiting] = connection._calls  # noqa: SLF001
    waiting.cancel()  # as the connection's task does when it ends
    calling.cancel()
    await asyncio.wait({calling}, timeout=_WAIT_SECONDS)
    assert calling.cancelled()
    await _connection.close_connections([connection])


async def test_the_connection_task_ends_when_cancelled_as_its_check_is_due(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The end of ``asyncio.run`` cancels it like this, once, and then waits."""
    interval = 0.05
    monkeypatch.setattr(_connection, "_LOST_CHECK_SECONDS", interval)
    before = _tasks()
    connection = _connection.ServerConnection("srv")
    await connection.open(_fake_server)
    [owner] = _tasks() - before
    # The loop is held up until both timers are due. It then runs them in one
    # step, the task's own first, because that one was due earlier.
    asyncio.get_running_loop().call_later(2 * interval, owner.cancel)
    time.sleep(4 * interval)
    await asyncio.wait({owner}, timeout=2)
    ended = owner.done()
    await _connection.close_connections([connection])
    assert ended


@contextmanager
def _stdio_server(*args: str) -> Iterator[tuple[MCPServerConfig, socket.socket]]:
    """The configuration, and a listener the server's process connects to."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(_WAIT_SECONDS)
        port = str(listener.getsockname()[1])
        yield (
            MCPServerConfig(
                name="srv",
                transport="stdio",
                command=sys.executable,
                args=(str(_PLAIN_SERVER), port, *args),
            ),
            listener,
        )


def _wait_for_exit(process: socket.socket) -> None:
    """Return once the server process has ended (blocking)."""
    with process:
        process.settimeout(_WAIT_SECONDS)
        try:
            assert process.recv(1) == b""
        except ConnectionResetError:
            pass  # how Windows reports a process that was ended


async def test_a_stdio_server_that_exits_in_a_call_is_lost() -> None:
    async def scenario() -> None:
        before = _tasks()
        with _stdio_server() as (config, listener):
            adapter = MCPToolAdapter([config])
            await adapter.connect()
            assert adapter.connection_failures == {}
            process, _ = await asyncio.to_thread(listener.accept)
            assert await _finish(_call(adapter, "srv:exit"), "the call") == [_LOST]
            assert await _finish(_call(adapter, "srv:exit"), "a later call") == [_LOST]
            assert adapter.lost_connections == ["srv"]
            await asyncio.to_thread(_wait_for_exit, process)
            await _finish(adapter.shutdown(), "shutdown")
            assert _tasks() - before == set()

    await _finish(scenario(), "the task that opened the connection")


async def test_a_cancelled_connect_ends_the_stdio_server() -> None:
    with _stdio_server("silent") as (config, listener):
        adapter = MCPToolAdapter([config])
        opening = asyncio.ensure_future(adapter.connect())
        process, _ = await asyncio.to_thread(listener.accept)
        opening.cancel()
        await asyncio.wait({opening}, timeout=_WAIT_SECONDS)
        assert opening.cancelled()
        await asyncio.to_thread(_wait_for_exit, process)


async def test_connect_one_hands_its_failure_to_its_caller() -> None:
    adapter = MCPToolAdapter([])
    config = MCPServerConfig(name="srv", transport="stdio", command="no-such-program")
    async with AsyncExitStack() as stack:
        with pytest.raises(OSError):
            await adapter._connect_one(config, stack)  # noqa: SLF001

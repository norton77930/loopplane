"""Conversations of one host and the MCP connections they share (#147).

Every new conversation connects the principal's servers again and closes the
connections of the one before, from whatever task it runs in.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import anyio
import mcp.client.sse  # noqa: F401  (slow the first time; not in a wait)
import mcp.client.streamable_http  # noqa: F401
import mcp.client.websocket  # noqa: F401
import pytest

from loopplane.events import RuntimeEvent
from loopplane.host import (
    CapabilityManagementConfig,
    LoopPlaneHost,
    RuntimeConfig,
    StorageConfig,
)
from loopplane.model import (
    ScriptedModel,
    ScriptedTurn,
    TextIncrement,
    ToolCallRequest,
)
from tests.mcp_server_helpers import McpServer, Transport, mcp_server

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
sys.path.insert(0, str(SIDECAR))

from methods.capability import CapabilityMethods, DesktopMcpOAuth  # noqa: E402

pytestmark = pytest.mark.anyio

_TOOLS = ("srv:echo", "srv:list_resources", "srv:read_resource")


async def _in_a_task[T](work: Coroutine[Any, Any, T]) -> T:
    """The result of ``work`` run in a task of its own, within the time limit."""
    task = asyncio.create_task(work)
    await asyncio.wait({task}, timeout=20)
    if not task.done():
        task.cancel()
        pytest.fail("the task did not finish")
    if task.cancelled():
        pytest.fail("the task was cancelled")
    return task.result()


def _host(
    tmp_path: Path, *, conversations: int, oauth: DesktopMcpOAuth | None = None
) -> LoopPlaneHost:
    call = ToolCallRequest(call_id="c", tool_name="srv:echo", input={"text": "hi"})
    return LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(
                [
                    ScriptedTurn(increments=[call]),
                    ScriptedTurn(increments=[TextIncrement(text="done")]),
                ]
                * conversations,
                context_capacity=100_000,
            ),
            storage=StorageConfig(root=tmp_path / "store"),
            capability_management=CapabilityManagementConfig(
                mutations_enabled=True,
                runtime_activation_enabled=True,
                mcp_endpoint_policy=lambda *_args: True,
                mcp_authorization_handler=oauth,
                mcp_token_store=oauth,
            ),
        ),
        working_scope=tmp_path,
    )


async def _add(host: LoopPlaneHost, server: McpServer) -> None:
    saved = await host.upsert_managed_mcp(
        name="srv", transport=server.transport, url=server.url, principal_id="alice"
    )
    assert saved.ok


async def _connect(host: LoopPlaneHost, server: McpServer) -> None:
    await _add(host, server)
    assert (await host.reconnect_managed_mcp("srv", principal_id="alice")).ok


async def _conversation(host: LoopPlaneHost) -> str:
    """Run one conversation, and return how its tool call ended."""
    completed: list[Any] = []

    async def sink(event: RuntimeEvent) -> None:
        if event.type == "tool-call-completed":
            completed.append(event.payload)

    await host.run("go", sink, principal_id="alice")
    [call] = completed
    return call.outcome if call.error is None else call.error.reason


def _shown(host: LoopPlaneHost) -> tuple[str, str | None, tuple[str, ...], int]:
    [listed] = host.list_managed_mcp("alice")
    assert host.get_managed_mcp("srv", principal_id="alice") == listed
    return listed.status, listed.problem, listed.tools, listed.tool_count


@pytest.mark.parametrize("transport", ["http", "websocket"])
async def test_conversations_in_other_tasks_reconnect_a_healthy_server(
    tmp_path: Path, transport: Transport
) -> None:
    before = asyncio.all_tasks()
    with mcp_server(transport) as server:
        host = _host(tmp_path, conversations=2)

        async def app() -> None:
            """Connects, and lives on while the conversations run beside it."""
            await _connect(host, server)
            for _ in range(2):
                assert await _in_a_task(_conversation(host)) == "success"
            assert _shown(host) == ("connected", None, _TOOLS, 3)
            assert server.methods.count("initialize") == 3
            await host.aclose()

        await _in_a_task(app())
    assert asyncio.all_tasks() - before == set()


@pytest.mark.parametrize("transport", ["http", "websocket"])
async def test_a_lost_server_is_shown_and_the_next_conversation_reconnects(
    tmp_path: Path, transport: Transport
) -> None:
    lost = ("disconnected", "connection unavailable", (), 0)
    with mcp_server(transport, tools_call="drop") as server:
        host = _host(tmp_path, conversations=2)
        await _in_a_task(_connect(host, server))
        outcome = await _in_a_task(_conversation(host))
        assert outcome == "external server connection lost"
        assert _shown(host) == lost

        # Shown only: another host on the same store reads it as connected.
        assert _shown(_host(tmp_path, conversations=0)) == (
            "connected",
            None,
            _TOOLS,
            3,
        )
        server.on.clear()
        assert await _in_a_task(_conversation(host)) == "success"
        assert _shown(host) == ("connected", None, _TOOLS, 3)
        await _in_a_task(host.aclose())


async def test_a_lost_connection_does_not_hide_what_happened_since(
    tmp_path: Path,
) -> None:
    with mcp_server("http", tools_call="drop") as server:
        host = _host(tmp_path, conversations=1)
        await _in_a_task(_connect(host, server))
        await _in_a_task(_conversation(host))
        server.on["initialize"] = "500"
        failed = await _in_a_task(
            host.reconnect_managed_mcp("srv", principal_id="alice")
        )
        assert failed.ok is False
        assert _shown(host) == ("failed", "connection unavailable", (), 0)
        await _in_a_task(_add(host, server))
        assert _shown(host) == ("disconnected", None, (), 0)
        await _in_a_task(host.aclose())


async def test_the_desktop_shows_a_lost_server_as_still_signed_in(
    tmp_path: Path,
) -> None:
    """The sign-in outlives the connection; only signing out ends it."""
    oauth = DesktopMcpOAuth()
    host = _host(tmp_path, conversations=0, oauth=oauth)
    desktop = CapabilityMethods(host, principal_id="alice", mcp_oauth=oauth)

    async def shown() -> tuple[str, str]:
        view = await desktop.mcp_get({"mcp_id": "srv"})
        return view["status"], view["authorization"]["state"]

    with mcp_server("sse") as server:
        await desktop.mcp_upsert(
            {
                "mutation_id": "m1",
                "name": "srv",
                "transport": "sse",
                "url": server.url,
                "authorization": "interactive",
            }
        )
        # This server asks nobody to sign in, so connecting is all this does.
        await desktop.mcp_authorize(
            {"mcp_id": "srv", "redirect_uri": "http://127.0.0.1:1/callback"}
        )
        with anyio.fail_after(20):
            while await shown() != ("connected", "authorized"):
                await anyio.sleep(0.01)
            server.events.put(None)  # the server ends the connection
            while (await shown())[0] == "connected":
                await anyio.sleep(0.01)
        assert await shown() == ("disconnected", "authorized")

        await desktop.mcp_disconnect({"mutation_id": "m2", "mcp_id": "srv"})
        assert await shown() == ("needs_authorization", "needs_authorization")
        await host.aclose()

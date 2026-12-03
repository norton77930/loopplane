"""Desktop dispatcher request accounting: in-flight cap and completed cache."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import anyio
import pytest

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
sys.path.insert(0, str(SIDECAR))

from dispatcher import Dispatcher  # noqa: E402
from protocol import (  # noqa: E402
    PROTOCOL_MAJOR,
    PROTOCOL_MINOR,
    PROTOCOL_NAME,
    RUNTIME_EVENT_SCHEMA,
)

pytestmark = pytest.mark.anyio

IN_FLIGHT_CAP = 64


def _frame(req_id: str, method: str, params: dict[str, object] | None = None) -> str:
    return json.dumps(
        {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
    )


async def _init(d: Dispatcher) -> None:
    response = await d.handle_frame(
        _frame(
            "init",
            "initialize",
            {
                "protocol": {
                    "name": PROTOCOL_NAME,
                    "major": PROTOCOL_MAJOR,
                    "minor": PROTOCOL_MINOR,
                },
                "runtime_event_schema": RUNTIME_EVENT_SCHEMA,
                "client": {"name": "test-client", "version": "0"},
                "requested_capabilities": [],
            },
        )
    )
    assert "result" in response[0]


class Gate:
    """A ``hold`` method that blocks until released, counting every call."""

    def __init__(self) -> None:
        self.calls = 0
        self.started = 0
        self.release = anyio.Event()

    async def hold(self, params: dict[str, object]) -> dict[str, object]:
        self.calls += 1
        self.started += 1
        await self.release.wait()
        return {"echo": params.get("n")}


async def _dispatcher() -> tuple[Dispatcher, dict[str, int], Gate]:
    calls = {"ping": 0}

    async def ping(params: dict[str, object]) -> dict[str, object]:
        calls["ping"] += 1
        return {"n": params.get("n")}

    gate = Gate()
    d = Dispatcher(methods={"ping": ping, "hold": gate.hold})
    await _init(d)
    return d, calls, gate


async def _wait_started(gate: Gate, count: int) -> None:
    with anyio.fail_after(5):
        while gate.started < count:
            await anyio.sleep(0)


async def test_completed_requests_never_cause_busy() -> None:
    d, calls, _gate = await _dispatcher()

    for index in range(300):
        response = await d.handle_frame(_frame(f"ping-{index}", "ping", {"n": index}))
        assert response[0].get("result") == {"n": index}, response
    assert calls["ping"] == 300


async def test_busy_only_when_cap_requests_are_in_flight() -> None:
    d, calls, gate = await _dispatcher()
    responses: dict[str, list[dict[str, object]]] = {}

    async def send(req_id: str) -> None:
        responses[req_id] = await d.handle_frame(_frame(req_id, "hold", {"n": req_id}))

    async with anyio.create_task_group() as tasks:
        for index in range(IN_FLIGHT_CAP):
            tasks.start_soon(send, f"hold-{index}")
        await _wait_started(gate, IN_FLIGHT_CAP)

        busy = await d.handle_frame(_frame("over", "ping"))
        assert busy[0]["error"]["code"] == -32004  # type: ignore[index]
        assert busy[0]["error"]["data"]["category"] == "busy"  # type: ignore[index]
        assert calls["ping"] == 0
        gate.release.set()

    assert all("result" in r[0] for r in responses.values())
    assert gate.calls == IN_FLIGHT_CAP
    # The refused id never ran, so it may be sent again once there is room.
    retried = await d.handle_frame(_frame("over", "ping"))
    assert "result" in retried[0]
    assert calls["ping"] == 1


async def test_recent_replay_returns_cached_response_without_rerun() -> None:
    d, calls, _gate = await _dispatcher()
    for index in range(200):
        await d.handle_frame(_frame(f"ping-{index}", "ping", {"n": index}))

    replay = await d.handle_frame(_frame("ping-199", "ping", {"n": 199}))
    assert replay[0]["result"] == {"n": 199}
    changed = await d.handle_frame(_frame("ping-199", "ping", {"n": 0}))
    assert changed[0]["error"]["code"] == -32003
    assert calls["ping"] == 200


async def test_replay_of_evicted_id_never_runs_handler_again() -> None:
    d, calls, _gate = await _dispatcher()
    for index in range(500):
        await d.handle_frame(_frame(f"ping-{index}", "ping", {"n": index}))
    assert calls["ping"] == 500

    for params in ({"n": 0}, {"n": 1}, {}):
        replay = await d.handle_frame(_frame("ping-0", "ping", params))
        assert replay[0]["error"]["code"] == -32003
        assert replay[0]["error"]["data"]["category"] == "conflict"
    assert calls["ping"] == 500


async def test_initialize_response_is_never_evicted() -> None:
    d, _calls, _gate = await _dispatcher()
    for index in range(500):
        await d.handle_frame(_frame(f"ping-{index}", "ping", {"n": index}))
    assert "init" in d.state.cached_responses


async def test_duplicate_in_flight_id_waits_for_the_first_run() -> None:
    d, _calls, gate = await _dispatcher()
    responses: list[list[dict[str, object]]] = []

    async def send() -> None:
        with anyio.fail_after(5):
            responses.append(await d.handle_frame(_frame("dup", "hold", {"n": 7})))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(send)
        await _wait_started(gate, 1)
        tasks.start_soon(send)
        await anyio.sleep(0)
        await anyio.sleep(0)
        assert gate.calls == 1

        with anyio.fail_after(1):
            conflict = await d.handle_frame(_frame("dup", "hold", {"n": 8}))
        assert conflict[0]["error"]["code"] == -32003  # type: ignore[index]
        gate.release.set()

    assert gate.calls == 1
    assert [r[0]["result"] for r in responses] == [{"echo": 7}, {"echo": 7}]


async def test_cancelled_request_frees_its_slot_and_never_reruns() -> None:
    d, _calls, gate = await _dispatcher()

    async with anyio.create_task_group() as tasks:
        for index in range(IN_FLIGHT_CAP):
            tasks.start_soon(d.handle_frame, _frame(f"hold-{index}", "hold", {}))
        await _wait_started(gate, IN_FLIGHT_CAP)
        tasks.cancel_scope.cancel()

    # Every cancelled request gave its slot back.
    gate.release.set()
    for index in range(IN_FLIGHT_CAP + 1):
        response = await d.handle_frame(_frame(f"after-{index}", "hold", {"n": index}))
        assert "result" in response[0]

    # A cancelled request had started, so its id is spent.
    replay = await d.handle_frame(_frame("hold-0", "hold", {}))
    assert replay[0]["error"]["code"] == -32003
    assert gate.calls == 2 * IN_FLIGHT_CAP + 1


async def test_handler_failure_frees_its_slot() -> None:
    async def explode(_params: dict[str, object]) -> dict[str, object]:
        raise RuntimeError("boom")

    d = Dispatcher(methods={"explode": explode})
    await _init(d)
    for index in range(IN_FLIGHT_CAP * 3):
        failed = await d.handle_frame(_frame(f"x-{index}", "explode"))
        assert failed[0]["error"]["code"] == -32603

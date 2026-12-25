"""Shared helpers for web API integration tests: the app served inside the test's own
event loop, and one live channel of a conversation (074)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import anyio
import anyio.abc
import httpx
from fastapi import FastAPI


def bearer(token: str) -> dict[str, str]:
    """Return an Authorization header for web API TestClient calls."""

    return {"Authorization": f"Bearer {token}"}


@asynccontextmanager
async def serving(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """The app in the test's own event loop, its lifespan in a task of its own as
    under a real server. Ends the whole test when a request is never answered."""

    stop = anyio.Event()

    async def lifespan(*, task_status: anyio.abc.TaskStatus[None]) -> None:
        try:
            async with app.router.lifespan_context(app):
                task_status.started()
                await stop.wait()
        except Exception:
            # A server logs it and goes on answering, so the requests must show it.
            return

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    with anyio.fail_after(30):
        async with (
            anyio.create_task_group() as tasks,
            httpx.AsyncClient(transport=transport, base_url="http://app/v1") as client,
        ):
            await tasks.start(lifespan)
            try:
                yield client
            finally:
                stop.set()


class LiveChannel:
    """One live channel of a conversation, driven message by message."""

    def __init__(
        self,
        send: Callable[[dict[str, object]], Awaitable[None]],
        receive: Callable[[], Awaitable[dict[str, object]]],
    ) -> None:
        self.send = send
        self._receive = receive

    async def answer(self) -> dict[str, object]:
        """The next frame that is no event of a run."""
        while True:
            frame = await self._receive()
            if frame["type"] != "event":
                return frame

    async def approval(self) -> object:
        """The id of the next approval a run asks for."""
        while True:
            payload = (await self._receive())["payload"]
            assert isinstance(payload, dict)
            if payload.get("type") == "approval-requested":
                return payload["payload"]["request_id"]

    async def run_events(self) -> list[dict[str, object]]:
        """The event frames up to the end of the next run."""
        frames: list[dict[str, object]] = []
        while True:
            frame = await self._receive()
            if frame["type"] != "event":
                continue
            frames.append(frame)
            payload = frame["payload"]
            assert isinstance(payload, dict)
            if payload["type"] == "run-terminated":
                return frames

    async def ask(self, kind: str, **payload: object) -> dict[str, object]:
        await self.send({"type": kind, "payload": payload})
        return await self.answer()


@asynccontextmanager
async def live(
    app: FastAPI,
    client: httpx.AsyncClient,
    session_id: str,
    who: dict[str, str],
    *,
    last_sequence: int = 0,
) -> AsyncIterator[LiveChannel]:
    issued = await client.post(f"/sessions/{session_id}/live-ticket", headers=who)
    to_app, app_receives = anyio.create_memory_object_stream[dict[str, object]](50)
    app_sends, from_app = anyio.create_memory_object_stream[dict[str, object]](1000)
    path = f"/v1/sessions/{session_id}/live"
    scope = {
        "type": "websocket",
        "scheme": "ws",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": (
            f"ticket={issued.json()['ticket']}&last_sequence={last_sequence}".encode()
        ),
        "headers": [],
        "subprotocols": [],
        "client": ("test", 1),
        "server": ("app", 80),
    }

    async def connection() -> None:
        # Closed however the connection ends, so a dead one is an ``EndOfStream``.
        async with app_sends:
            try:
                await app(scope, app_receives.receive, app_sends.send)
            except Exception:
                return

    async def send(message: dict[str, object]) -> None:
        await to_app.send({"type": "websocket.receive", "text": json.dumps(message)})

    async def receive() -> dict[str, object]:
        while True:
            frame = await from_app.receive()
            if frame["type"] == "websocket.send":
                return json.loads(str(frame["text"]))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(connection)
        await to_app.send({"type": "websocket.connect"})
        channel = LiveChannel(send, receive)
        assert (await channel.answer())["type"] == "ready"
        yield channel
        await to_app.send({"type": "websocket.disconnect", "code": 1000})

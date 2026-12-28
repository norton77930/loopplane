"""Shared helpers for the tests that open an old web conversation again (ADR 0029):
one person's requests, a model that can be kept waiting, and a store that can."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import anyio
import anyio.lowlevel
import httpx

from loopplane.context import RunContext
from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig, ToolSpec
from loopplane.model import (
    Message,
    ModelIncrement,
    ModelRequest,
    OutputBlock,
    TextBlock,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    ToolDescriptor,
    TurnEnd,
)
from loopplane.webapi import (
    AdmissionGrant,
    InMemoryAdmissionStore,
    token_authenticator,
)
from tests.integration.webapi_live_helpers import bearer

ANSWERED = (200, "natural-completion")
BUSY = (409, {"detail": "a run is already active"})
FULL = (429, {"detail": "capacity exceeded"})
INTERNAL = (500, {"detail": "internal error"})
NOT_FOUND = (404, {"detail": "not found"})
STILL_ENDING = (409, {"detail": "the conversation is still ending"})


def auth() -> object:
    return token_authenticator({"tok-alice": "alice", "tok-bob": "bob"})


class TalkingModel:
    """Answers every message with its name. "slow" waits for ``release`` first, also
    after a Stop, as a provider's client does that cannot be interrupted (#161).
    "use x" calls the tool ``x``, with the JSON that may follow the name."""

    def __init__(self, name: str = "ok") -> None:
        self.name = name
        self.requests: list[tuple[Message, ...]] = []
        self.started = anyio.Event()
        self.release = anyio.Event()

    def context_capacity(self) -> int:
        return 100_000

    def supports_structured_output(self) -> bool:
        return True

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        self.requests.append(tuple(request.context))
        said = _texts(request.context[-1])
        usage = TokenUsage(input_tokens=1000, output_tokens=1000)
        if said == ["slow"]:
            yield TextIncrement(text="partial")
            self.started.set()
            with anyio.CancelScope(shield=True):
                await self.release.wait()
        if said and said[0].startswith("use "):
            call_id = f"c{len(self.requests)}"
            tool, _, given = said[0].removeprefix("use ").partition(" ")
            call_input = json.loads(given or "{}")
            yield ToolCallRequest(call_id=call_id, tool_name=tool, input=call_input)
            yield TurnEnd(stop_reason="tool-use", usage=usage)
            return
        yield TextIncrement(text=self.name)
        yield TurnEnd(stop_reason="end-turn", usage=usage)

    def last_request(self) -> list[tuple[str, list[str]]]:
        """``(role, texts)`` of each message the model got last."""
        return [(message.role, _texts(message)) for message in self.requests[-1]]


def _texts(message: Message) -> list[str]:
    return [block.text for block in message.blocks if isinstance(block, TextBlock)]


class FolderTool:
    """Reads ``note.txt`` of the folder that a run works in."""

    def __init__(self) -> None:
        self.read: list[str] = []
        self.spec = ToolSpec(
            descriptor=ToolDescriptor(
                name="note",
                description="Read the note.",
                input_schema={"type": "object", "properties": {}},
                read_only=True,
            ),
            handler=self._handle,
        )

    async def _handle(
        self, call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        note = context.working_scope / "note.txt"
        self.read.append(note.read_text("utf-8") if note.is_file() else "no note here")
        return [TextBlock(text=self.read[-1])]


def make_host(
    root: Path,
    model: TalkingModel,
    *,
    backend: str = "file",
    store: Path | None = None,
    replacement_budget: int | None = None,
    **config: Any,
) -> LoopPlaneHost:
    """A host that works in ``root`` and keeps its records in ``store``."""
    storage = store or root / "store"
    storage.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    return LoopPlaneHost(
        RuntimeConfig(
            model=model,
            storage=StorageConfig(
                root=storage,
                checkpoint_backend=backend,  # type: ignore[arg-type]
                replacement_budget_bytes=replacement_budget,
            ),
            **config,
        ),
        working_scope=root,
    )


class Person:
    """What one person asks of the web API; every answer is ``(status, body)``."""

    def __init__(self, client: httpx.AsyncClient, name: str = "alice") -> None:
        self.client = client
        self.headers = bearer(f"tok-{name}")

    async def ask(self, method: str, path: str, **options: Any) -> tuple[int, Any]:
        response = await self.client.request(
            method, path, headers=self.headers, **options
        )
        return response.status_code, response.json()

    async def new(self, model: str | None = None) -> str:
        params = {"model": model} if model else {}
        status, body = await self.ask("POST", "/sessions", params=params)
        assert status == 200, body
        return str(body["session_id"])

    async def say(
        self, session_id: str, prompt: str = "go", **body: object
    ) -> tuple[int, Any]:
        status, answer = await self.ask(
            "POST", f"/sessions/{session_id}/submit", json={"prompt": prompt, **body}
        )
        return status, answer["termination_reason"] if status == 200 else answer

    async def stop(self, session_id: str) -> None:
        assert await self.ask("POST", f"/sessions/{session_id}/cancel") == (
            200,
            {"resolved": True},
        )

    async def close(self, session_id: str) -> None:
        """Stop it, and go on when its place on the host is free again."""
        await self.stop(session_id)
        await anyio.wait_all_tasks_blocked()

    async def reopen(self, session_id: str) -> tuple[int, Any]:
        return await self.ask("POST", f"/sessions/{session_id}/open")

    async def talked(self, *prompts: str, model: str | None = None) -> str:
        """A conversation that was open, answered these messages and was stopped."""
        session_id = await self.new(model)
        for prompt in prompts or ("go",):
            assert await self.say(session_id, prompt) == ANSWERED
        await self.close(session_id)
        return session_id


def opened(session_id: str, model: str | None = None) -> tuple[int, Any]:
    return 200, {"session_id": session_id, "model": model}


async def keep(answers: list[Any], work: Awaitable[Any]) -> None:
    """Run ``work`` in a task group and keep what it answers."""
    answers.append(await work)


async def until(condition: Callable[[], object]) -> None:
    while not condition():
        await anyio.lowlevel.checkpoint()


def record_numbers(host: LoopPlaneHost, session_id: str) -> list[int]:
    """The numbers of the stored records, in the order the store holds them."""
    store = host._assembled.checkpoint_store
    assert store is not None
    records, problems = store.load(session_id)
    assert problems == []
    return [record.sequence for record in records]


class HeldAdmission(InMemoryAdmissionStore):
    """Stays in ``take`` or ``release``, whichever ``hold`` names, until ``go``."""

    def __init__(self) -> None:
        super().__init__()
        self.hold = ""
        self.reached = anyio.Event()
        self.go = anyio.Event()

    async def _pass(self, step: str) -> None:
        if self.hold == step:
            self.reached.set()
            await self.go.wait()

    async def take(
        self,
        principal_id: str,
        holder_id: str,
        *,
        in_flight_cap: int,
        outstanding_cap: int | None,
        ttl: timedelta,
    ) -> AdmissionGrant:
        await self._pass("take")
        return await super().take(
            principal_id,
            holder_id,
            in_flight_cap=in_flight_cap,
            outstanding_cap=outstanding_cap,
            ttl=ttl,
        )

    async def release(self, grant_id: str, holder_id: str) -> None:
        await self._pass("release")
        await super().release(grant_id, holder_id)

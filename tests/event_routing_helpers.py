"""Shared harness for the event-routing suites: a model that calls the tools its
prompt names, and a tool that stays in a worker thread until the test lets it go."""

from __future__ import annotations

import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from pathlib import Path

import anyio
import anyio.to_thread

from loopplane.context import RunContext
from loopplane.events import RuntimeEvent
from loopplane.host import (
    ApprovalPolicy,
    LoopPlaneHost,
    RuntimeConfig,
    StorageConfig,
    ToolSpec,
)
from loopplane.model import (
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

THREAD_OUTPUT = "output of the thread tool"
QUICK_OUTPUT = "output of the quick tool"
_USAGE = TokenUsage(input_tokens=1, output_tokens=1)


class PromptNamesTools:
    """Calls each tool the prompt names, one per turn, then ends with text.

    Stateless, so runs of several sessions can overlap on it."""

    def context_capacity(self) -> int:
        return 1_000_000

    def supports_structured_output(self) -> bool:
        return True

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        done = 0
        names: list[str] = []
        for message in reversed(request.context):
            if message.role != "user":
                continue
            if any(block.kind == "tool-result" for block in message.blocks):
                done += 1
                continue
            text = "".join(b.text for b in message.blocks if isinstance(b, TextBlock))
            names = [n for n in text.split() if n in {"thread", "quick", "guarded"}]
            break
        if done < len(names):
            yield ToolCallRequest(
                call_id=f"call-{names[done]}", tool_name=names[done], input={}
            )
            yield TurnEnd(stop_reason="tool-use", usage=_USAGE)
            return
        yield TextIncrement(text="done")
        yield TurnEnd(stop_reason="end-turn", usage=_USAGE)


class ThreadTool:
    """``thread`` blocks a worker thread, so cancelling its run cannot end it."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self._gate = threading.Event()

    def let_go(self) -> None:
        self._gate.set()

    async def handler(
        self, call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        self.started.set()
        # Bounded only so that a broken test cannot strand the thread.
        await anyio.to_thread.run_sync(self._gate.wait, 20)
        return [TextBlock(text=THREAD_OUTPUT)]


async def _quick(
    call_input: dict[str, object], context: RunContext
) -> list[OutputBlock]:
    return [TextBlock(text=QUICK_OUTPUT)]


def _descriptor(name: str) -> ToolDescriptor:
    return ToolDescriptor(
        name=name,
        description=name,
        input_schema={"type": "object", "properties": {}},
        read_only=True,
    )


@contextmanager
def thread_tool() -> Iterator[ThreadTool]:
    """A :class:`ThreadTool` whose thread is always let go, also on failure."""

    tool = ThreadTool()
    try:
        yield tool
    finally:
        tool.let_go()


def routing_host(
    tmp_path: Path,
    tool: ThreadTool,
    *,
    storage: bool = False,
) -> LoopPlaneHost:
    return LoopPlaneHost(
        RuntimeConfig(
            model=PromptNamesTools(),
            tools=(
                ToolSpec(descriptor=_descriptor("thread"), handler=tool.handler),
                ToolSpec(descriptor=_descriptor("quick"), handler=_quick),
                ToolSpec(descriptor=_descriptor("guarded"), handler=_quick),
            ),
            approval=ApprovalPolicy(ask=frozenset({"guarded"})),
            storage=StorageConfig(root=tmp_path / "store") if storage else None,
        ),
        working_scope=tmp_path,
    )


class Recorder:
    """An event consumer that keeps what it was given."""

    def __init__(self) -> None:
        self.events: list[RuntimeEvent] = []

    async def __call__(self, event: RuntimeEvent) -> None:
        self.events.append(event)

    @property
    def session_ids(self) -> set[str]:
        return {event.session_id for event in self.events}

    def types(self, session_id: str) -> list[str]:
        return [e.type for e in self.events if e.session_id == session_id]

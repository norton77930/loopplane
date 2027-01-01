"""Deterministic, public-safe helpers for the CLI host suites (feature 017,
extended for 079).

Includes an importable model builder (`tests.cli_helpers:build_fake_model`) for the
`LOOPPLANE_MODEL` provider-selection seam.
"""

from __future__ import annotations

import signal
from collections.abc import AsyncIterator
from pathlib import Path

import anyio

from loopplane.adapters.openai import OpenAIConfig, OpenAIModel
from loopplane.context import RunContext
from loopplane.events.envelope import Question
from loopplane.host import (
    ApprovalPolicy,
    LoopPlaneHost,
    RuntimeConfig,
    StorageConfig,
    ToolSpec,
)
from loopplane.model import (
    OutputBlock,
    ScriptedFailure,
    ScriptedModel,
    ScriptedOverflow,
    ScriptedTurn,
    TextBlock,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    ToolDescriptor,
    TurnEnd,
)
from tests.integration.provider_stubs import (
    OpenAIStubClient,
    StubAPIError,
    _openai_chunks,
)

_NO_INPUT_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {},
    "additionalProperties": False,
}


def scripted_host(*texts: str, store: Path | None = None) -> LoopPlaneHost:
    """A host over a scripted model with one text turn per argument."""
    model = ScriptedModel(
        script=[ScriptedTurn(increments=[TextIncrement(text=t)]) for t in texts],
        context_capacity=100_000,
    )
    storage = StorageConfig(root=store) if store is not None else None
    return LoopPlaneHost(RuntimeConfig(model=model, storage=storage))


def build_fake_model() -> ScriptedModel:
    """A model builder the provider seam imports (LOOPPLANE_MODEL=module:function)."""
    return ScriptedModel(
        script=[ScriptedTurn(increments=[TextIncrement(text="from a real builder")])],
        context_capacity=100_000,
    )


def build_raising_model() -> ScriptedModel:
    """A builder that fails with a secret-looking message, as a bad key would."""
    raise RuntimeError("missing key sk-live-0123456789abcdef")


PROVIDER_MARKER = "MARKER-provider-text-5b1e"


def _openai_model(turn: object) -> OpenAIModel:
    client = OpenAIStubClient([turn])
    return OpenAIModel(OpenAIConfig(model="gpt-stub", client=client))


def build_rejected_key_model() -> OpenAIModel:
    """The real adapter over a provider that refuses the key."""
    return _openai_model(
        StubAPIError(PROVIDER_MARKER, status_code=401, code="invalid_api_key")
    )


def build_cut_reply_model() -> OpenAIModel:
    """The real adapter over a reply cut at the output limit."""
    chunks = _openai_chunks(("text", "half a"))
    chunks[1].choices[0].finish_reason = "length"
    return _openai_model(chunks)


def build_foreign_failure_model() -> ScriptedModel:
    """A host's own model failing with an exception that names no cause."""
    return ScriptedModel(
        script=[ScriptedFailure(error=RuntimeError(PROVIDER_MARKER))],
        context_capacity=100_000,
    )


def build_overflow_model() -> ScriptedModel:
    return ScriptedModel(script=[ScriptedOverflow()], context_capacity=100_000)


def build_not_a_model() -> object:
    """A builder that returns something that is not a ModelBoundary."""
    return object()


# --- 079 helpers: approvals, questions, and interruption ---------------------

GATED_DESCRIPTOR = ToolDescriptor(
    name="gated",
    description="A tool that requires permission.",
    input_schema=_NO_INPUT_SCHEMA,
)


async def gated_handler(
    call_input: dict[str, object], context: RunContext
) -> list[OutputBlock]:
    return [TextBlock(text="the gated tool ran")]


GATED_TOOL = ToolSpec(descriptor=GATED_DESCRIPTOR, handler=gated_handler)

ASKING_DESCRIPTOR = ToolDescriptor(
    name="asking",
    description="A tool that asks the operator a question.",
    input_schema=_NO_INPUT_SCHEMA,
)


async def asking_handler(
    call_input: dict[str, object], context: RunContext
) -> list[OutputBlock]:
    broker = context.interactions
    if broker is None:
        return [TextBlock(text="no user attached")]
    answers = await broker.ask_question(
        [Question(text="which colour?", options=["teal", "amber"])]
    )
    if answers is None:
        return [TextBlock(text="unanswered")]
    return [TextBlock(text=f"you said {answers[0]}")]


ASKING_TOOL = ToolSpec(descriptor=ASKING_DESCRIPTOR, handler=asking_handler)


def _tool_turn(tool_name: str, call_id: str) -> ScriptedTurn:
    return ScriptedTurn(
        increments=[ToolCallRequest(call_id=call_id, tool_name=tool_name, input={})],
        stop_reason="tool-use",
    )


def gated_host(*, calls: int = 1, store: Path | None = None) -> LoopPlaneHost:
    """A host whose model asks to run a permission-gated tool ``calls`` times.

    Each call is followed by a closing text turn, so one submitted line drives
    exactly one approval round-trip.
    """

    script: list[ScriptedTurn] = []
    for index in range(calls):
        script.append(_tool_turn("gated", f"c{index}"))
        script.append(ScriptedTurn(increments=[TextIncrement(text="done")]))
    return LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(script=script, context_capacity=100_000),
            tools=(GATED_TOOL,),
            approval=ApprovalPolicy(ask=frozenset({"gated"})),
            storage=StorageConfig(root=store) if store is not None else None,
        )
    )


def asking_host() -> LoopPlaneHost:
    """A host whose model calls a tool that asks the operator a question."""

    return LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(
                script=[
                    _tool_turn("asking", "q1"),
                    ScriptedTurn(increments=[TextIncrement(text="thanks")]),
                ],
                context_capacity=100_000,
            ),
            tools=(ASKING_TOOL,),
        )
    )


def interrupting_host(*, then: str = "still here") -> LoopPlaneHost:
    """A host whose first turn raises ``KeyboardInterrupt`` mid-run, and whose
    next turn answers normally — the shape US3 needs."""

    return LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(
                script=[
                    ScriptedFailure(error=KeyboardInterrupt()),
                    ScriptedTurn(increments=[TextIncrement(text=then)]),
                ],
                context_capacity=100_000,
            )
        )
    )


class _SigintModel:
    """A model that presses Ctrl-C for the operator, mid-turn.

    This raises a REAL SIGINT, so the test exercises the path a terminal
    actually takes — the signal handler the conversation installs — rather than
    a `KeyboardInterrupt` injected into the turn's own frames, which is a
    different path and the one that made 079's first interrupt design look
    correct when it was not.
    """

    def __init__(self, *, then: str) -> None:
        self._fired = False
        self._then = then

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: object) -> AsyncIterator[object]:
        if not self._fired:
            self._fired = True
            signal.raise_signal(signal.SIGINT)
            # Give the handler (and the cancellation it requests) a chance to
            # be observed before this turn produces anything.
            await anyio.sleep(0)
        yield TextIncrement(text=self._then)
        yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())


def sigint_host(*, then: str = "still here") -> LoopPlaneHost:
    """A host whose first turn is interrupted by a real SIGINT."""

    return LoopPlaneHost(RuntimeConfig(model=_SigintModel(then=then)))


# --- Issue #66 helpers: turn limits and structured output --------------------


class LoopingModel:
    """A model that keeps asking for a tool, so a limit ends the run. It gives
    up after 20 turns, so that a limit that does not work fails and not hangs."""

    def __init__(self) -> None:
        self._calls = 0

    def context_capacity(self) -> int:
        return 100_000

    def supports_structured_output(self) -> bool:
        return True

    async def stream_turn(self, request: object) -> AsyncIterator[object]:
        self._calls += 1
        if self._calls > 20:
            yield TextIncrement(text="no limit stopped this run")
            yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())
            return
        yield ToolCallRequest(
            call_id=f"loop{self._calls}", tool_name="absent", input={}
        )
        yield TurnEnd(stop_reason="tool-use", usage=TokenUsage())


def build_looping_model() -> LoopingModel:
    return LoopingModel()


class StructuredModel(ScriptedModel):
    """A scripted model that says it supports structured output."""

    def supports_structured_output(self) -> bool:
        return True


def _structured(*turns: ScriptedTurn) -> StructuredModel:
    return StructuredModel(script=list(turns), context_capacity=100_000)


def _text_turn(text: str) -> ScriptedTurn:
    return ScriptedTurn(increments=[TextIncrement(text=text)])


def build_matching_model() -> StructuredModel:
    """Talks and calls a tool first, then answers with matching JSON."""
    return _structured(
        ScriptedTurn(
            increments=[
                TextIncrement(text="Let me look."),
                ToolCallRequest(call_id="m1", tool_name="absent", input={}),
            ],
            stop_reason="tool-use",
        ),
        _text_turn('{"answer": "yes"}'),
    )


def build_mismatching_model() -> StructuredModel:
    return _structured(_text_turn('{"wrong": 1}'))


def build_non_ascii_model() -> StructuredModel:
    return _structured(_text_turn('{"answer": "caf\u00e9"}'))


def build_stale_draft_model() -> StructuredModel:
    """Text that matches the schema beside a tool call, then an empty last turn."""
    return _structured(
        ScriptedTurn(
            increments=[
                TextIncrement(text='{"answer": "draft"}'),
                ToolCallRequest(call_id="d1", tool_name="absent", input={}),
            ],
            stop_reason="tool-use",
        ),
        ScriptedTurn(),
    )


def build_empty_answer_model() -> StructuredModel:
    return _structured(_text_turn(""))


class StructuredSigintModel(_SigintModel):
    def supports_structured_output(self) -> bool:
        return True


def build_sigint_model() -> StructuredSigintModel:
    """Presses Ctrl-C during its first turn."""
    return StructuredSigintModel(then='{"answer": "too late"}')

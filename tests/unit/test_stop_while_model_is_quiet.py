"""Issue #161: Stop ends a run while the model is quiet, and cuts nothing in half."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio
import anyio.lowlevel
import pytest

from loopplane.adapters.anthropic import AnthropicConfig, AnthropicModel
from loopplane.adapters.gemini import GeminiConfig, GeminiModel
from loopplane.adapters.openai import OpenAIConfig, OpenAIModel
from loopplane.controller.controller import RuntimeController
from loopplane.events import RuntimeEvent
from loopplane.fairness import PlatformFairness, PlatformFairnessPolicy
from loopplane.gateway import ToolGateway
from loopplane.gateway.gateway import _stop_on_cancel
from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig
from loopplane.loop import _stream
from loopplane.model import (
    ContextOverflowError,
    Message,
    ModelBoundary,
    ModelFailure,
    ModelIncrement,
    ModelRequest,
    ScriptedFailure,
    ScriptedModel,
    ScriptedOverflow,
    ScriptedTurn,
    TextBlock,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    TurnEnd,
)
from loopplane.webapi import create_app
from tests.integration.conftest import EventCollector
from tests.integration.webapi_live_helpers import serving
from tests.integration.webapi_reopen_helpers import ANSWERED, Person, auth, opened

pytestmark = pytest.mark.anyio

_LIMIT = 10  # seconds; only a run that never ends takes them

_HALF = TextIncrement(text="half")
_CALL = ToolCallRequest(call_id="c1", tool_name="echo", input={"text": "a"})


class _QuietModel:
    """Sends ``parts`` in its first turn and then waits for ``release``, which a
    test may never set; later turns answer at once."""

    def __init__(
        self,
        *parts: ModelIncrement,
        cleanup: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._parts = parts
        self._cleanup = cleanup
        self.turns = 0
        self.quiet = anyio.Event()
        self.release = anyio.Event()
        self.opened_in: int | None = None
        self.closed_in: int | None = None

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        self.turns += 1
        if self.turns == 1:
            self.opened_in = anyio.get_current_task().id
            try:
                # A scope that stays open between two parts, as a provider's
                # client may have one.
                with anyio.CancelScope():
                    for part in self._parts:
                        yield part
                    self.quiet.set()
                    await self.release.wait()
                    yield TextIncrement(text=" and more")
            finally:
                self.closed_in = anyio.get_current_task().id
                if self._cleanup is not None:
                    await self._cleanup()
        yield TextIncrement(text="answer")
        yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())


class _Conversation:
    def __init__(self, folder: Path, model: ModelBoundary, **options: Any) -> None:
        self.sink = options.pop("sink", None) or EventCollector()
        self.controller = RuntimeController(
            model=model, gateway=ToolGateway(), event_sink=self.sink, **options
        )
        self.id = self.controller.create_session(
            working_scope=folder, principal_id="alice"
        )

    async def say(self, text: str = "hi") -> None:
        await self.controller.drive(self.id, [TextBlock(text=text)])

    def stop(self) -> None:
        self.controller.cancel(self.id)

    async def say_and_stop(self, quiet: anyio.Event, text: str = "hi") -> None:
        """Send a message and stop it once ``quiet`` is set."""
        with anyio.fail_after(_LIMIT):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(self.say, text)
                await quiet.wait()
                self.stop()

    def said(self) -> list[tuple[str, list[str]]]:
        return [
            (entry.role, [getattr(block, "text", str(block)) for block in entry.blocks])
            for entry in self.controller.history_snapshot(self.id)
        ]

    def endings(self) -> list[tuple[str, int]]:
        return [
            (event.payload.reason, event.payload.turns_taken)
            for event in self.sink.events
            if event.type == "run-terminated"
        ]


@pytest.mark.parametrize(
    ("parts", "kept"),
    [
        ((), []),
        ((_HALF,), [("user", ["hi"]), ("assistant", ["half"])]),
        ((_HALF, _CALL), [("user", ["hi"]), ("assistant", ["half"])]),
        ((_CALL,), []),
    ],
    ids=["nothing", "text", "text and a tool call", "a tool call"],
)
async def test_stop_ends_the_run_and_the_next_message_works(
    tmp_path: Path,
    parts: tuple[ModelIncrement, ...],
    kept: list[tuple[str, list[str]]],
) -> None:
    model = _QuietModel(*parts)
    talk = _Conversation(tmp_path, model)

    await talk.say_and_stop(model.quiet)

    assert talk.endings() == [("cancelled", 0)]
    assert talk.sink.types[-1] == "run-terminated"
    assert talk.said() == kept
    # The stream was closed by the task that read it.
    assert model.closed_in is not None
    assert model.closed_in == model.opened_in

    await talk.say("again")
    assert talk.endings()[1:] == [("natural-completion", 1)]
    assert talk.said() == [*kept, ("user", ["again"]), ("assistant", ["answer"])]


async def _hangs() -> None:
    await anyio.sleep_forever()


async def _raises() -> None:
    raise ModelFailure("closing failed", cause="connection-failed")


@pytest.mark.parametrize("cleanup", [_hangs, _raises])
async def test_a_cleanup_that_hangs_or_fails_changes_nothing(
    tmp_path: Path, cleanup: Callable[[], Awaitable[None]]
) -> None:
    model = _QuietModel(_HALF, cleanup=cleanup)
    talk = _Conversation(tmp_path, model)

    await talk.say_and_stop(model.quiet)

    assert talk.endings() == [("cancelled", 0)]
    assert talk.said() == [("user", ["hi"]), ("assistant", ["half"])]


@pytest.mark.parametrize("cleanup", [_hangs, _raises])
async def test_so_does_one_after_a_part(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cleanup: Callable[[], Awaitable[None]],
) -> None:
    monkeypatch.setattr(_stream, "CLOSE_SECONDS", 0.01)

    class StoppingSink(EventCollector):
        async def __call__(self, event: RuntimeEvent) -> None:
            await super().__call__(event)
            if event.type == "assistant-output-increment":
                talk.stop()

    model = _QuietModel(_HALF, cleanup=cleanup)
    talk = _Conversation(tmp_path, model, sink=StoppingSink())
    with anyio.fail_after(_LIMIT):
        await talk.say()

    assert talk.endings() == [("cancelled", 0)]
    assert model.closed_in == model.opened_in
    assert not model.quiet.is_set()


async def test_a_part_that_has_arrived_is_not_cut_in_half(tmp_path: Path) -> None:
    writing, go = anyio.Event(), anyio.Event()

    class SlowSink(EventCollector):
        async def __call__(self, event: RuntimeEvent) -> None:
            if event.type == "assistant-output-increment":
                writing.set()
                await go.wait()
            await super().__call__(event)

    model = _QuietModel(_HALF)
    talk = _Conversation(tmp_path, model, sink=SlowSink())
    with anyio.fail_after(_LIMIT):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(talk.say)
            await writing.wait()
            talk.stop()
            await anyio.wait_all_tasks_blocked()
            assert talk.sink.types == ["user-input"]
            go.set()

    assert talk.sink.types == [
        "user-input",
        "assistant-output-increment",
        "run-terminated",
    ]
    assert talk.said() == [("user", ["hi"]), ("assistant", ["half"])]


async def test_a_part_that_arrives_together_with_stop_is_kept(tmp_path: Path) -> None:
    class YieldingSink(EventCollector):
        async def __call__(self, event: RuntimeEvent) -> None:
            await anyio.lowlevel.checkpoint()
            await super().__call__(event)

    model = _QuietModel(_HALF)
    talk = _Conversation(tmp_path, model, sink=YieldingSink())
    with anyio.fail_after(_LIMIT):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(talk.say)
            await model.quiet.wait()
            await anyio.wait_all_tasks_blocked()
            talk.stop()
            model.release.set()

    assert talk.endings() == [("cancelled", 0)]
    assert talk.sink.types.count("assistant-output-increment") == 2
    assert talk.said() == [("user", ["hi"]), ("assistant", ["half and more"])]


async def test_the_permit_is_free_again(tmp_path: Path) -> None:
    fairness = PlatformFairness(PlatformFairnessPolicy(max_outstanding_per_tenant=1))
    model = _QuietModel(_HALF)
    talk = _Conversation(tmp_path, model, platform_fairness=fairness)

    await talk.say_and_stop(model.quiet)

    with anyio.fail_after(_LIMIT):
        async with fairness.model_turn("bob"):
            pass


async def test_stop_while_it_waits_for_a_permit_holds_once_it_has_one(
    tmp_path: Path,
) -> None:
    fairness = PlatformFairness(PlatformFairnessPolicy(max_outstanding_per_tenant=1))
    model = _QuietModel()
    talk = _Conversation(tmp_path, model, platform_fairness=fairness)
    with anyio.fail_after(_LIMIT):
        async with anyio.create_task_group() as tasks:
            async with fairness.model_turn("bob"):
                tasks.start_soon(talk.say)
                await anyio.wait_all_tasks_blocked()
                talk.stop()

    assert talk.endings() == [("cancelled", 0)]
    assert talk.said() == []


@pytest.mark.parametrize(
    "error", [ModelFailure("x", cause="billing"), ContextOverflowError("x")]
)
async def test_an_error_of_the_model_arrives_as_it_was_raised(error: Exception) -> None:
    model = ScriptedModel(script=[ScriptedFailure(error)], context_capacity=1)

    async def ignore(_part: ModelIncrement) -> None: ...

    with pytest.raises(type(error)) as caught:
        await _stream.read_until_stopped(
            model.stream_turn(ModelRequest(context=[])), anyio.Event(), ignore
        )
    assert caught.value is error


@pytest.mark.parametrize("where", ["quiet", "writing"])
@pytest.mark.parametrize("how", ["task", "scope"])
async def test_a_cancellation_from_outside_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str, where: str
) -> None:
    monkeypatch.setattr(_stream, "CLOSE_SECONDS", 0.01)
    writing = anyio.Event()

    class HeldSink(EventCollector):
        async def __call__(self, event: RuntimeEvent) -> None:
            await super().__call__(event)
            if where == "writing" and event.type == "assistant-output-increment":
                writing.set()
                await anyio.sleep_forever()

    model = _QuietModel(_HALF, cleanup=_hangs if where == "writing" else None)
    talk = _Conversation(tmp_path, model, sink=HeldSink())
    reached = model.quiet if where == "quiet" else writing
    with anyio.fail_after(_LIMIT):
        if how == "task":
            run = asyncio.ensure_future(talk.say())
            await reached.wait()
            run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await run
            assert run.cancelled()
        else:
            async with anyio.create_task_group() as tasks:
                with anyio.CancelScope() as outer:
                    tasks.start_soon(_cancel_after, reached, outer)
                    await talk.say()
                assert outer.cancelled_caught

    assert talk.endings() == []
    assert model.closed_in == model.opened_in


async def test_a_task_cancelled_right_after_stop_stays_cancelled(
    tmp_path: Path,
) -> None:
    model = _QuietModel(_HALF)
    talk = _Conversation(tmp_path, model)
    with anyio.fail_after(_LIMIT):
        run = asyncio.ensure_future(talk.say())
        await model.quiet.wait()
        await anyio.wait_all_tasks_blocked()
        talk.stop()
        await asyncio.sleep(0)  # Stop has ended the wait; the run did not go on yet
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
    assert talk.endings() == []
    assert model.closed_in == model.opened_in


@pytest.mark.parametrize("work", ["model", "tool"])
@pytest.mark.parametrize("stopped", [False, True])
@pytest.mark.parametrize("moment", range(12))
async def test_a_task_cancelled_at_any_moment_stays_cancelled(
    moment: int, stopped: bool, work: str
) -> None:
    stop = anyio.Event()

    async def parts() -> AsyncIterator[ModelIncrement]:
        yield _HALF
        if stopped:
            await anyio.sleep_forever()

    async def ignore(_part: ModelIncrement) -> None: ...

    async def read() -> None:
        if work == "model":
            await _stream.read_until_stopped(parts(), stop, ignore)
        else:  # as the gateway does it for a tool call
            async with _stop_on_cancel(stop) as scope:
                with scope:
                    await parts().__anext__()
                    if stopped:
                        await anyio.sleep_forever()
        await anyio.sleep_forever()  # the run would go on

    run = asyncio.ensure_future(read())
    if stopped:
        await anyio.wait_all_tasks_blocked()
        stop.set()
    for _ in range(moment):
        await asyncio.sleep(0)
    run.cancel()
    await asyncio.wait([run], timeout=_LIMIT)
    assert run.cancelled()


async def test_an_error_while_a_part_is_handled_arrives_as_it_was_raised() -> None:
    model = _QuietModel(_HALF)
    error = ValueError("x")

    async def fail(_part: ModelIncrement) -> None:
        raise error

    with pytest.raises(ValueError) as caught:
        await _stream.read_until_stopped(
            model.stream_turn(ModelRequest(context=[])), anyio.Event(), fail
        )
    assert caught.value is error
    assert model.closed_in == model.opened_in


async def _cancel_after(reached: anyio.Event, scope: anyio.CancelScope) -> None:
    await reached.wait()
    scope.cancel()


async def test_stop_ends_the_wait_for_the_summary_model(tmp_path: Path) -> None:
    answer = ScriptedTurn(increments=[TextIncrement(text="ok")])
    model = ScriptedModel(
        script=[answer, answer, ScriptedOverflow(), answer], context_capacity=100_000
    )
    summarizer = _QuietModel(_HALF)
    talk = _Conversation(
        tmp_path,
        model,
        enable_assembly=True,
        assembly_keep_last=2,
        compaction_summarizer=summarizer,
    )
    await talk.say("one")
    await talk.say("two")

    await talk.say_and_stop(summarizer.quiet, "three")

    assert [reason for reason, _ in talk.endings()][2:] == ["cancelled"]
    assert summarizer.closed_in == summarizer.opened_in
    # The digest without a model stands and the unanswered message is gone. The model
    # was not asked once more: its fourth and last answer is still there.
    assert talk.said()[-1] == ("assistant", ["ok"])
    assert ("user", ["three"]) not in talk.said()
    await talk.say("four")
    assert talk.endings()[-1] == ("natural-completion", 1)


# --- over the web --------------------------------------------------------------


async def test_a_stopped_conversation_can_be_opened_again_at_once(
    tmp_path: Path,
) -> None:
    model = _QuietModel(_HALF)
    host = LoopPlaneHost(
        RuntimeConfig(model=model, storage=StorageConfig(root=tmp_path / "store")),
        working_scope=tmp_path,
    )
    async with serving(create_app(host, authenticator=auth())) as client:
        alice = Person(client)
        session_id = await alice.new()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(alice.say, session_id)
            await model.quiet.wait()
            await alice.stop(session_id)
            with anyio.fail_after(4):  # the route itself would wait for five
                assert await alice.reopen(session_id) == opened(session_id)
        assert await alice.say(session_id) == ANSWERED


# --- the provider's own stream -------------------------------------------------


class _ProviderStream:
    """A reply of a provider's client that never ends by itself."""

    def __init__(self, part: object) -> None:
        self._part: object | None = part
        self.closed = False

    def __aiter__(self) -> _ProviderStream:
        return self

    async def __anext__(self) -> object:
        part, self._part = self._part, None
        if part is None:
            await anyio.sleep_forever()
        return part

    async def close(self) -> None:
        self.closed = True


class _Bag:
    """An object with the given attributes; any other one is ``None``."""

    def __init__(self, **values: object) -> None:
        self.__dict__.update(values)

    def __getattr__(self, name: str) -> None:
        return None


def _provider(name: str) -> tuple[ModelBoundary, _ProviderStream]:
    if name == "anthropic":
        delta = _Bag(type="text_delta", text="half")
        stream = _ProviderStream(_Bag(type="content_block_delta", index=0, delta=delta))
    elif name == "openai":
        choice = _Bag(delta=_Bag(content="half"))
        stream = _ProviderStream(_Bag(choices=[choice]))
    else:
        content = _Bag(parts=[_Bag(text="half")])
        stream = _ProviderStream(_Bag(candidates=[_Bag(content=content)]))

    async def create(**_kwargs: object) -> _ProviderStream:
        return stream

    calls = _Bag(create=create, generate_content_stream=create)
    client = _Bag(messages=calls, chat=_Bag(completions=calls), aio=_Bag(models=calls))
    if name == "anthropic":
        return AnthropicModel(AnthropicConfig(model="m", client=client)), stream
    if name == "openai":
        return OpenAIModel(OpenAIConfig(model="m", client=client)), stream
    return GeminiModel(GeminiConfig(model="m", client=client)), stream


@pytest.mark.parametrize("when", ["after a part", "quiet"])
@pytest.mark.parametrize("name", ["anthropic", "openai", "gemini"])
async def test_an_adapter_closes_the_reply_it_reads(name: str, when: str) -> None:
    model, stream = _provider(name)
    stop = anyio.Event()
    got: list[ModelIncrement] = []

    async def keep(part: ModelIncrement) -> None:
        got.append(part)
        if when == "after a part":
            stop.set()

    request = ModelRequest(context=[Message(role="user", blocks=[TextBlock(text="x")])])
    with anyio.fail_after(_LIMIT):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(
                _stream.read_until_stopped, model.stream_turn(request), stop, keep
            )
            await anyio.wait_all_tasks_blocked()
            stop.set()

    assert got == [_HALF]
    assert stream.closed

"""US3: drive and observe a run as a host — ordered events, cancellation, the
approval round-trip, and consumer-failure isolation (spec US3; FR-004/007/014).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest

from loopplane.events.envelope import ApprovalRequestedPayload
from loopplane.host import (
    ApprovalDecision,
    ApprovalPolicy,
    LoopPlaneHost,
    RuntimeConfig,
    Session,
)
from loopplane.model import (
    ScriptedModel,
    ScriptedTurn,
    TextIncrement,
    ToolCallRequest,
)

from .conftest import (
    ECHO_TOOL,
    EventCollector,
    multi_text_model,
    text_model,
    tool_then_text_model,
)

pytestmark = pytest.mark.anyio


def _streaming_model(chunks: int = 20) -> ScriptedModel:
    return ScriptedModel(
        script=[
            ScriptedTurn(
                increments=[TextIncrement(text=f"chunk-{i}") for i in range(chunks)]
            )
        ],
        context_capacity=100_000,
    )


async def test_cancel_mid_run_ends_cancelled(tmp_path: Path) -> None:
    host = LoopPlaneHost(
        RuntimeConfig(model=_streaming_model()), working_scope=tmp_path
    )

    class Canceller(EventCollector):
        session: object | None = None

        async def __call__(self, event: object) -> None:
            await super().__call__(event)  # type: ignore[arg-type]
            if event.type == "assistant-output-increment" and self.session is not None:  # type: ignore[attr-defined]
                self.session.cancel()  # type: ignore[attr-defined]

    sink = Canceller()
    async with host.session(sink) as session:
        sink.session = session
        await session.submit("hi")
        outcome = session.outcome()

    assert outcome.termination_reason == "cancelled"
    assert sink.types[-1] == "run-terminated"


async def test_cancel_before_first_response_leaves_no_orphan(tmp_path: Path) -> None:
    host = LoopPlaneHost(
        RuntimeConfig(model=_streaming_model()), working_scope=tmp_path
    )

    class CancelOnUserInput(EventCollector):
        session: object | None = None

        async def __call__(self, event: object) -> None:
            await super().__call__(event)  # type: ignore[arg-type]
            if event.type == "user-input" and self.session is not None:  # type: ignore[attr-defined]
                self.session.cancel()  # type: ignore[attr-defined]

    sink = CancelOnUserInput()
    async with host.session(sink) as session:
        sink.session = session
        await session.submit("hi")
        outcome = session.outcome()

    assert outcome.termination_reason == "cancelled"
    assert outcome.history == ()


async def test_approval_ask_round_trips_to_host_handler(tmp_path: Path) -> None:
    host = LoopPlaneHost(
        RuntimeConfig(
            model=tool_then_text_model(),
            tools=(ECHO_TOOL,),
            approval=ApprovalPolicy(ask=frozenset({"echo"})),
        ),
        working_scope=tmp_path,
    )
    asked: list[str] = []

    async def on_approval(payload: ApprovalRequestedPayload) -> ApprovalDecision:
        asked.append(payload.tool_name)
        return ApprovalDecision(allow=True)

    sink = EventCollector()
    outcome = await host.run("echo please", sink, on_approval=on_approval)

    assert asked == ["echo"]
    assert "approval-requested" in sink.types
    assert "approval-resolved" in sink.types
    completed = next(e for e in sink.events if e.type == "tool-call-completed")
    assert completed.payload.outcome == "success"
    assert outcome.termination_reason == "natural-completion"


async def test_denied_approval_blocks_the_tool_but_run_continues(
    tmp_path: Path,
) -> None:
    host = LoopPlaneHost(
        RuntimeConfig(
            model=tool_then_text_model(),
            tools=(ECHO_TOOL,),
            approval=ApprovalPolicy(ask=frozenset({"echo"})),
        ),
        working_scope=tmp_path,
    )

    async def deny(payload: ApprovalRequestedPayload) -> ApprovalDecision:
        return ApprovalDecision(allow=False, reason="not allowed")

    sink = EventCollector()
    outcome = await host.run("echo please", sink, on_approval=deny)

    completed = next(e for e in sink.events if e.type == "tool-call-completed")
    assert completed.payload.outcome == "failure"
    assert outcome.termination_reason == "natural-completion"


async def test_consumer_failure_is_isolated(tmp_path: Path) -> None:
    host = LoopPlaneHost(RuntimeConfig(model=text_model("hi")), working_scope=tmp_path)

    async def raising(event: object) -> None:
        raise RuntimeError("boom")

    outcome = await host.run("hello", raising)

    assert outcome.termination_reason == "natural-completion"
    assert outcome.consumer_failures  # isolated and recorded, run not corrupted


async def _raises(payload: ApprovalRequestedPayload) -> ApprovalDecision:
    raise RuntimeError("handler bug")


def _answers(answer: Any) -> Any:
    async def handler(payload: ApprovalRequestedPayload) -> Any:
        return answer

    return handler


@pytest.mark.parametrize(
    "handler",
    [
        pytest.param(_raises, id="raises"),
        pytest.param(_answers(None), id="returns nothing"),
        # Python does not hold a host to the declared types: any text is true.
        pytest.param(
            _answers(ApprovalDecision(allow="no")),  # type: ignore[arg-type]
            id="allow is text",
        ),
        pytest.param(
            _answers(ApprovalDecision(allow=False, reason=404)),  # type: ignore[arg-type]
            id="reason is a number",
        ),
        pytest.param(
            _answers(ApprovalDecision(allow=True, scope="always")),  # type: ignore[arg-type]
            id="unknown scope",
        ),
    ],
)
async def test_failing_approval_handler_denies_without_crashing(
    tmp_path: Path, handler: Any
) -> None:
    host = LoopPlaneHost(
        RuntimeConfig(
            model=tool_then_text_model(),
            tools=(ECHO_TOOL,),
            approval=ApprovalPolicy(ask=frozenset({"echo"})),
        ),
        working_scope=tmp_path,
    )

    sink = EventCollector()
    with anyio.fail_after(10):  # a request nobody settles would wait for good
        outcome = await host.run("echo please", sink, on_approval=handler)

    completed = next(e for e in sink.events if e.type == "tool-call-completed")
    assert completed.payload.outcome == "failure"  # denied, not executed
    assert completed.payload.error.reason == "approval handler raised"
    assert "approval-resolved" in sink.types  # nothing is left open on a screen
    assert outcome.termination_reason == "natural-completion"  # run survived


async def test_an_answer_of_the_hosts_own_type_still_counts(tmp_path: Path) -> None:
    host = LoopPlaneHost(
        RuntimeConfig(
            model=tool_then_text_model(),
            tools=(ECHO_TOOL,),
            approval=ApprovalPolicy(ask=frozenset({"echo"})),
        ),
        working_scope=tmp_path,
    )
    sink = EventCollector()
    answer = SimpleNamespace(allow=True, scope="once", reason=None)

    await host.run("echo please", sink, on_approval=_answers(answer))

    completed = next(e for e in sink.events if e.type == "tool-call-completed")
    assert completed.payload.outcome == "success"


@pytest.mark.parametrize(
    "answer",
    [
        {"allow": "no"},
        {"allow": True, "scope": "always"},
        {"allow": False, "reason": 404},
    ],
    ids=["allow is text", "unknown scope", "reason is a number"],
)
async def test_answer_approval_refuses_what_is_not_an_answer(
    tmp_path: Path, answer: dict[str, Any]
) -> None:
    """Refused, not raised: an error raised to an event sink is isolated, and the
    request would wait for good."""
    host = LoopPlaneHost(
        RuntimeConfig(
            model=tool_then_text_model(),
            tools=(ECHO_TOOL,),
            approval=ApprovalPolicy(ask=frozenset({"echo"})),
        ),
        working_scope=tmp_path,
    )
    seen = EventCollector()
    accepted: list[bool] = []

    async def sink(event: Any) -> None:
        await seen(event)
        if event.type == "approval-requested":
            accepted.append(session.answer_approval(event.payload.request_id, **answer))

    async with host.session(sink) as session:
        with anyio.fail_after(5):
            await session.submit("echo please")
        outcome = session.outcome()

    assert accepted == [True]
    completed = next(e for e in seen.events if e.type == "tool-call-completed")
    assert completed.payload.outcome == "failure"
    assert completed.payload.error.reason == "approval handler raised"
    assert "approval-resolved" in seen.types  # nothing is left open on a screen
    assert outcome.termination_reason == "natural-completion"


async def test_concurrent_runs_on_one_host_are_rejected(tmp_path: Path) -> None:
    host = LoopPlaneHost(
        RuntimeConfig(model=multi_text_model("a", "b")), working_scope=tmp_path
    )
    started = anyio.Event()
    release = anyio.Event()

    async def slow_sink(event: object) -> None:
        if event.type == "user-input":  # type: ignore[attr-defined]
            started.set()
            await release.wait()

    async with anyio.create_task_group() as tg:
        tg.start_soon(host.run, "one", slow_sink)
        await started.wait()
        with pytest.raises(RuntimeError):
            await host.run("two", EventCollector())
        release.set()


async def test_cancel_resolves_a_pending_approval_without_hanging(
    tmp_path: Path,
) -> None:
    host = LoopPlaneHost(
        RuntimeConfig(
            model=tool_then_text_model(),
            tools=(ECHO_TOOL,),
            approval=ApprovalPolicy(ask=frozenset({"echo"})),
        ),
        working_scope=tmp_path,
    )

    class CancelOnApproval(EventCollector):
        session: object | None = None

        async def __call__(self, event: object) -> None:
            await super().__call__(event)  # type: ignore[arg-type]
            if event.type == "approval-requested" and self.session is not None:  # type: ignore[attr-defined]
                self.session.cancel()  # type: ignore[attr-defined]

    sink = CancelOnApproval()
    with anyio.fail_after(5):
        async with host.session(sink) as session:
            sink.session = session
            await session.submit("echo please")
            outcome = session.outcome()

    assert outcome.termination_reason == "cancelled"


async def test_observability_fault_does_not_crash_the_run(tmp_path: Path) -> None:
    host = LoopPlaneHost(RuntimeConfig(model=text_model("hi")), working_scope=tmp_path)

    async def failing_overlay(event: object) -> None:
        raise RuntimeError("exporter down")

    # Attach a raising telemetry overlay directly (as assembly does when
    # observability is enabled); a fault in it must not affect the run.
    host._assembled.sink.set_observability(failing_overlay)
    sink = EventCollector()

    outcome = await host.run("hello", sink)

    assert outcome.termination_reason == "natural-completion"
    assert sink.types[-1] == "run-terminated"  # host still got the full stream


async def test_session_outcome_is_a_stable_snapshot(tmp_path: Path) -> None:
    model = ScriptedModel(
        script=[
            ScriptedTurn(increments=[TextIncrement(text=f"c{i}") for i in range(20)]),
            ScriptedTurn(increments=[TextIncrement(text="later")]),
        ],
        context_capacity=100_000,
    )
    host = LoopPlaneHost(RuntimeConfig(model=model), working_scope=tmp_path)

    class Canceller(EventCollector):
        session: object | None = None

        async def __call__(self, event: object) -> None:
            await super().__call__(event)  # type: ignore[arg-type]
            if event.type == "assistant-output-increment" and self.session is not None:  # type: ignore[attr-defined]
                self.session.cancel()  # type: ignore[attr-defined]

    sink = Canceller()
    async with host.session(sink) as session:
        sink.session = session
        await session.submit("go")
        captured = session.outcome()
    assert captured.termination_reason == "cancelled"

    # A later natural run on the same host rebinds the shared sink; the retained
    # session's snapshot must not change.
    await host.run("again", EventCollector())
    assert session.outcome().termination_reason == "cancelled"


# --- asking again after a stop (issue #133) ---


def _asking_host(tmp_path: Path, *calls: tuple[str, ...]) -> LoopPlaneHost:
    """Each item is one model turn: the ids of its ``echo`` calls, or no id for text."""

    script = [
        ScriptedTurn(
            increments=[
                ToolCallRequest(call_id=i, tool_name="echo", input={"text": i})
                for i in ids
            ],
            stop_reason="tool-use",
        )
        if ids
        else ScriptedTurn(increments=[TextIncrement(text="ok")])
        for ids in calls
    ]
    return LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(script=script, context_capacity=100_000),
            tools=(ECHO_TOOL,),
            approval=ApprovalPolicy(ask=frozenset({"echo"})),
        ),
        working_scope=tmp_path,
    )


class _Reviewer(EventCollector):
    """Stops the run at the calls in ``stop_at`` and allows every other one."""

    def __init__(self, *stop_at: str) -> None:
        super().__init__()
        self.stop_at = stop_at
        self.asked: list[str] = []
        self.session: Session | None = None

    async def __call__(self, event: object) -> None:
        await super().__call__(event)  # type: ignore[arg-type]
        if event.type != "approval-requested":  # type: ignore[attr-defined]
            return
        payload = event.payload  # type: ignore[attr-defined]
        self.asked.append(payload.call_id)
        assert self.session is not None
        if payload.call_id in self.stop_at:
            self.session.cancel()
        else:
            self.session.answer_approval(payload.request_id, allow=True)


async def test_a_session_asks_again_after_a_stop(tmp_path: Path) -> None:
    host = _asking_host(tmp_path, ("c1",), ("c2",), (), ("c3",), ("c4",), ())
    reviewer = _Reviewer("c1", "c3")
    reasons = []
    with anyio.fail_after(10):
        async with host.session(reviewer) as session:
            reviewer.session = session
            for prompt in ("one", "two", "three", "four"):
                reasons.append((await session.submit(prompt)).termination_reason)

    assert reviewer.asked == ["c1", "c2", "c3", "c4"]
    done = "natural-completion"
    assert reasons == ["cancelled", done, "cancelled", done]
    outcomes = {
        e.payload.call_id: e.payload.outcome
        for e in reviewer.events
        if e.type == "tool-call-completed"
    }
    assert (outcomes["c2"], outcomes["c4"]) == ("success", "success")


async def test_a_stopped_run_asks_for_none_of_its_other_calls(tmp_path: Path) -> None:
    host = _asking_host(tmp_path, ("c1", "c2", "c3"), ("c4",), ())
    reviewer = _Reviewer("c1")
    with anyio.fail_after(10):
        async with host.session(reviewer) as session:
            reviewer.session = session
            assert (await session.submit("one")).termination_reason == "cancelled"
            assert reviewer.asked == ["c1"]
            await session.submit("two")

    assert reviewer.asked == ["c1", "c4"]


async def test_a_stop_between_runs_does_not_silence_the_run_after_the_next(
    tmp_path: Path,
) -> None:
    host = _asking_host(tmp_path, ("c1",), ())
    reviewer = _Reviewer()
    with anyio.fail_after(10):
        async with host.session(reviewer) as session:
            reviewer.session = session
            session.cancel()
            assert (await session.submit("one")).termination_reason == "cancelled"
            await session.submit("two")

    assert reviewer.asked == ["c1"]


async def test_a_closed_session_asks_nobody(tmp_path: Path) -> None:
    """A caller can keep the handle (a web socket does) and submit after the
    session closed; nobody is left to answer, so the call is denied, not held."""

    host = _asking_host(tmp_path, ("c1",), ("c2",), ())
    reviewer = _Reviewer("c1")
    with anyio.fail_after(10):
        async with host.session(reviewer) as session:
            reviewer.session = session
            await session.submit("one")
        outcome = await session.submit("two")

    assert reviewer.asked == ["c1"]
    assert outcome.termination_reason == "natural-completion"


async def test_closing_a_session_ends_a_request_still_open(tmp_path: Path) -> None:
    host = _asking_host(tmp_path, ("c1",), ())
    sink = EventCollector()
    with anyio.fail_after(10):
        async with anyio.create_task_group() as task_group:
            async with host.session(sink) as session:
                task_group.start_soon(session.submit, "one")
                while "approval-requested" not in sink.types:
                    await anyio.lowlevel.checkpoint()

    assert session.outcome().termination_reason == "natural-completion"


async def test_a_session_deleted_before_it_closes_leaves_the_host_usable(
    tmp_path: Path,
) -> None:
    host = _asking_host(tmp_path, ())
    async with host.session(EventCollector()) as session:
        host.delete_session(session.session_id)

    outcome = await host.run("hi", EventCollector())
    assert outcome.termination_reason == "natural-completion"

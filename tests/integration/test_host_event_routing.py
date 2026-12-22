"""A run's events, approval requests and outcome fields go to the session that
owns them, also when the session was released while its run was still working.

A tool that sits in a worker thread cannot be interrupted, so its run outlives
the release of its session and ends while another session holds the host."""

from __future__ import annotations

import gc
import weakref
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import anyio.to_thread
import pytest

from loopplane.events import RuntimeEvent
from loopplane.events.envelope import ApprovalRequestedPayload
from loopplane.host import ApprovalDecision, LoopPlaneHost, RunOutcome, Session
from loopplane.host.sink import RunSink
from tests.event_routing_helpers import (
    Recorder,
    ThreadTool,
    routing_host,
    thread_tool,
)

pytestmark = pytest.mark.anyio


class _Run:
    """One ``submit`` driven in the background."""

    def __init__(self) -> None:
        self.done = anyio.Event()
        self.scope = anyio.CancelScope()
        self.outcome: RunOutcome | None = None
        self.error: str | None = None

    async def drive(
        self, session: Session, prompt: str, schema: dict[str, object] | None = None
    ) -> None:
        try:
            with self.scope:
                self.outcome = await session.submit(prompt, output_schema=schema)
        except RuntimeError as exc:
            self.error = str(exc)
        finally:
            self.done.set()


@asynccontextmanager
async def _thread_run(
    session: Session,
    tool: ThreadTool,
    prompt: str = "thread",
    schema: dict[str, object] | None = None,
) -> AsyncIterator[_Run]:
    """``session`` is running and its tool is in the worker thread."""

    run = _Run()
    async with anyio.create_task_group() as task_group:
        try:
            task_group.start_soon(run.drive, session, prompt, schema)
            assert await anyio.to_thread.run_sync(tool.started.wait, 20)
            yield run
        finally:
            tool.let_go()
            session.cancel()


async def _open(
    context: AbstractAsyncContextManager[Session],
) -> Session:
    return await context.__aenter__()


def _observe(host: LoopPlaneHost, sink: object) -> None:
    host._assembled.sink.set_observability(sink)  # type: ignore[arg-type]


async def test_late_events_do_not_reach_the_next_session(tmp_path: Path) -> None:
    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        for_a, for_b = Recorder(), Recorder()
        async with host.session(for_a) as a, _thread_run(a, tool) as run:
            a.cancel()
            await a.aclose()
            at_release = list(for_a.events)
            async with host.session(for_b) as b:
                tool.let_go()
                await run.done.wait()
                outcome = await b.submit("quick")

        assert for_b.session_ids == {b.session_id}
        assert for_b.types(b.session_id)[-1] == "run-terminated"
        assert for_a.events == at_release
        assert run.outcome is not None
        assert run.outcome.session_id == a.session_id
        assert (run.outcome.termination_reason, run.outcome.turns_taken) == (
            "cancelled",
            1,
        )
        assert (outcome.termination_reason, outcome.turns_taken) == (
            "natural-completion",
            2,
        )


async def test_observability_still_receives_the_late_events(tmp_path: Path) -> None:
    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        observed = Recorder()
        _observe(host, observed)
        async with host.session(Recorder()) as a, _thread_run(a, tool) as run:
            a.cancel()
            await a.aclose()
            async with host.session(Recorder()) as b:
                before = len(observed.types(a.session_id))
                tool.let_go()
                await run.done.wait()
                await b.submit("quick")

        late = observed.types(a.session_id)[before:]
        assert "tool-call-completed" in late
        assert late[-1] == "run-terminated"
        assert observed.types(b.session_id)[-1] == "run-terminated"


async def test_next_session_outcome_keeps_its_own_fields(tmp_path: Path) -> None:
    """A's run ends after B's ended and before B's outcome is built."""

    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        async with host.session(Recorder()) as a, _thread_run(a, tool) as run:
            a.cancel()
            await a.aclose()

            async def for_b(event: RuntimeEvent) -> None:
                if event.session_id == b.session_id and event.type == "run-terminated":
                    tool.let_go()
                    await run.done.wait()

            async with host.session(for_b) as b:
                outcome = await b.submit("quick")

        assert (outcome.termination_reason, outcome.turns_taken) == (
            "natural-completion",
            2,
        )


async def test_released_session_outcome_keeps_its_own_fields(tmp_path: Path) -> None:
    """B's run ends after A's ended and before A's outcome is built."""

    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        a_ended, b_ended = anyio.Event(), anyio.Event()

        async def observed(event: RuntimeEvent) -> None:
            if event.session_id == a.session_id and event.type == "run-terminated":
                a_ended.set()
                await b_ended.wait()

        async def for_b(event: RuntimeEvent) -> None:
            raise ValueError("consumer failed")

        _observe(host, observed)
        async with host.session(Recorder()) as a, _thread_run(a, tool) as run:
            a.cancel()
            await a.aclose()
            async with host.session(for_b) as b:
                tool.let_go()
                await a_ended.wait()
                try:
                    outcome = await b.submit("quick")
                finally:
                    b_ended.set()
                await run.done.wait()

        assert outcome.termination_reason == "natural-completion"
        assert set(outcome.consumer_failures) == {"ValueError"}
        assert run.outcome is not None
        assert run.outcome.termination_reason == "cancelled"
        assert run.outcome.turns_taken == 1
        assert run.outcome.consumer_failures == ()


async def test_late_approval_request_does_not_reach_the_next_session(
    tmp_path: Path,
) -> None:
    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        a_asked = anyio.Event()
        asked_a: list[ApprovalRequestedPayload] = []
        asked_b: list[ApprovalRequestedPayload] = []

        async def observed(event: RuntimeEvent) -> None:
            if event.session_id == a.session_id and event.type == "approval-requested":
                a_asked.set()

        async def approve_a(payload: ApprovalRequestedPayload) -> ApprovalDecision:
            asked_a.append(payload)
            return ApprovalDecision(allow=True)

        async def approve_b(payload: ApprovalRequestedPayload) -> ApprovalDecision:
            asked_b.append(payload)
            return ApprovalDecision(allow=True)

        _observe(host, observed)
        for_b = Recorder()
        async with (
            host.session(Recorder(), on_approval=approve_a) as a,
            _thread_run(a, tool, "thread guarded") as run,
        ):
            await a.aclose()
            # A closed session asks nobody (#133). Put its reviewer back, so that a
            # late request exists and its routing is still what is tested here.
            host._assembled.controller.attach_reviewer(a.session_id)
            async with host.session(for_b, on_approval=approve_b) as b:
                tool.let_go()
                await a_asked.wait()
                outcome = await b.submit("guarded")
                # Nobody can answer A any more; cancelling resolves its request.
                a.cancel()
                await run.done.wait()

        own = [
            event.payload.request_id
            for event in for_b.events
            if event.type == "approval-requested" and event.session_id == b.session_id
        ]
        assert len(own) == 1
        assert [payload.request_id for payload in asked_b] == own
        assert asked_a == []
        assert outcome.termination_reason == "natural-completion"
        assert run.outcome is not None
        assert run.outcome.termination_reason == "cancelled"


async def test_late_structured_output_report_does_not_reach_the_next_session(
    tmp_path: Path,
) -> None:
    schema: dict[str, object] = {"type": "object"}
    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        observed, for_b = Recorder(), Recorder()
        _observe(host, observed)
        async with (
            host.session(Recorder()) as a,
            _thread_run(a, tool, schema=schema) as run,
        ):
            a.cancel()
            await a.aclose()
            async with host.session(for_b) as b:
                tool.let_go()
                await run.done.wait()
                await b.submit("quick", output_schema=schema)

        assert observed.types(a.session_id)[-1] == "diagnostic"
        assert for_b.types(a.session_id) == []
        assert for_b.types(b.session_id)[-1] == "diagnostic"


async def test_late_or_repeated_release_leaves_the_next_session_bound(
    tmp_path: Path,
) -> None:
    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        for_b = Recorder()
        opened_a = host.session(Recorder())
        a = await _open(opened_a)
        release_a = a._cleanup
        assert release_a is not None
        await a.aclose()

        async with host.session(for_b) as b, _thread_run(b, tool) as run:
            before = len(for_b.events)
            release_a()
            await a.aclose()
            await opened_a.__aexit__(None, None, None)

            with pytest.raises(RuntimeError, match="already active"):
                await _open(host.session(Recorder()))
            tool.let_go()
            await run.done.wait()

        assert for_b.types(b.session_id)[before:][-1] == "run-terminated"
        assert run.outcome is not None
        assert run.outcome.termination_reason == "natural-completion"
        assert run.outcome.turns_taken == 2

        # B's own release still frees the host.
        async with host.session(Recorder()) as c:
            assert (await c.submit("quick")).turns_taken == 2


@pytest.mark.parametrize("ending", ["completes", "raises", "is-cancelled"])
async def test_released_binding_is_dropped_when_its_run_is_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        drive = host._assembled.controller.drive

        async def drive_then_fail(*args: Any, **kwargs: Any) -> None:
            await drive(*args, **kwargs)
            raise RuntimeError("run failed")

        for_b = Recorder()

        async def run_released_session() -> weakref.ref[object]:
            async with host.session(Recorder()) as a, _thread_run(a, tool) as run:
                await a.aclose()
                if ending == "is-cancelled":
                    run.scope.cancel()
                tool.let_go()
                await run.done.wait()
                assert (run.outcome is not None) == (ending == "completes")
                assert run.error == ("run failed" if ending == "raises" else None)
                return weakref.ref(a._binding)

        with monkeypatch.context() as patch:
            if ending == "raises":
                patch.setattr(host._assembled.controller, "drive", drive_then_fail)
            dropped = await run_released_session()
        gc.collect()
        assert dropped() is None
        assert host._assembled.sink.current is None

        async with host.session(for_b) as b:
            assert (await b.submit("quick")).termination_reason == "natural-completion"
        assert for_b.session_ids == {b.session_id}


async def test_resuming_the_same_session_keeps_the_two_runs_apart(
    tmp_path: Path,
) -> None:
    """The session id is the same, so only the run tells whose an event is."""

    with thread_tool() as tool:
        host = routing_host(tmp_path, tool, storage=True)
        async with host.session(Recorder()) as old, _thread_run(old, tool) as run:
            old.cancel()
            await old.aclose()
            resumed_ended = anyio.Event()

            async def hold_the_end(event: RuntimeEvent) -> None:
                resumed_events.append(event)
                if event.type == "run-terminated" and not resumed_ended.is_set():
                    resumed_ended.set()
                    tool.let_go()
                    await run.done.wait()

            resumed_events: list[RuntimeEvent] = []
            async with host.resume_session(
                old.session_id, hold_the_end, working_scope=tmp_path
            ) as resumed:
                assert resumed.session_id == old.session_id
                outcome = await resumed.submit("quick")

        assert [e.type for e in resumed_events].count("run-terminated") == 1
        assert {
            e.payload.call_id for e in resumed_events if e.type == "tool-call-completed"
        } == {"call-quick"}
        assert (outcome.termination_reason, outcome.turns_taken) == (
            "natural-completion",
            2,
        )
        assert run.outcome is not None
        assert (run.outcome.termination_reason, run.outcome.turns_taken) == (
            "cancelled",
            1,
        )


async def test_overlapping_submits_of_one_session_keep_their_own_outcome(
    tmp_path: Path,
) -> None:
    """``host.resume`` on an open session lets a second submit start while the
    first still works; the consumer is shared, the outcome fields are not."""

    with thread_tool() as tool:
        host = routing_host(tmp_path, tool, storage=True)
        first_end = anyio.Event()

        async def hold_the_first_end(event: RuntimeEvent) -> None:
            if event.type == "run-terminated" and not first_end.is_set():
                first_end.set()
                tool.let_go()
                await run.done.wait()

        async with (
            host.session(hold_the_first_end) as session,
            _thread_run(session, tool, "thread quick") as run,
        ):
            await host.resume(session.session_id, working_scope=tmp_path)
            outcome = await session.submit("quick")

        assert (outcome.termination_reason, outcome.turns_taken) == (
            "natural-completion",
            2,
        )
        assert run.outcome is not None
        assert run.outcome.turns_taken == 3


async def test_overlapping_submit_returns_its_own_outcome_after_its_report(
    tmp_path: Path,
) -> None:
    """The other submit ends while this one still delivers its report."""

    with thread_tool() as tool:
        host = routing_host(tmp_path, tool, storage=True)

        async def hold_the_report(event: RuntimeEvent) -> None:
            if (
                event.type == "diagnostic"
                and event.payload.category == "structured-output"
            ):
                tool.let_go()
                await run.done.wait()

        async with (
            host.session(hold_the_report) as session,
            _thread_run(session, tool, "thread quick") as run,
        ):
            await host.resume(session.session_id, working_scope=tmp_path)
            outcome = await session.submit("quick", output_schema={"type": "object"})

        assert outcome.turns_taken == 2
        assert run.outcome is not None
        assert run.outcome.turns_taken == 3


async def test_consumer_failures_belong_to_one_submit(tmp_path: Path) -> None:
    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        failing = True

        async def consumer(event: RuntimeEvent) -> None:
            if failing:
                raise ValueError("consumer failed")

        async with host.session(consumer) as session:
            first = await session.submit("quick")
            failing = False
            second = await session.submit("quick")

        assert set(first.consumer_failures) == {"ValueError"}
        assert second.consumer_failures == ()


async def test_event_outside_a_run_goes_only_to_its_own_session(
    tmp_path: Path,
) -> None:
    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        observed, for_b = Recorder(), Recorder()
        _observe(host, observed)
        async with host.session(Recorder()) as a:
            await a.submit("quick")
        async with host.session(for_b) as b:
            controller = host._assembled.controller
            await controller.emit_diagnostic(a.session_id, "info", "test", "for a")
            assert observed.types(a.session_id)[-1] == "diagnostic"
            assert for_b.events == []
            await controller.emit_diagnostic(b.session_id, "info", "test", "for b")
            assert for_b.types(b.session_id) == ["diagnostic"]


async def test_one_shot_run_beside_a_released_session_keeps_its_own_fields(
    tmp_path: Path,
) -> None:
    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        seen: list[RuntimeEvent] = []

        async def consumer(event: RuntimeEvent) -> None:
            seen.append(event)
            if event.type == "run-terminated" and event.session_id != a.session_id:
                tool.let_go()
                await run.done.wait()

        async with host.session(Recorder()) as a, _thread_run(a, tool) as run:
            a.cancel()
            await a.aclose()
            outcome = await host.run("quick", consumer)

        assert {event.session_id for event in seen} == {outcome.session_id}
        assert outcome.session_id != a.session_id
        assert (outcome.termination_reason, outcome.turns_taken) == (
            "natural-completion",
            2,
        )
        assert run.outcome is not None
        assert (run.outcome.termination_reason, run.outcome.turns_taken) == (
            "cancelled",
            1,
        )


async def test_a_run_of_one_sink_does_not_route_events_of_another(
    tmp_path: Path,
) -> None:
    """A child host's sink works inside the parent run's context."""

    with thread_tool() as tool:
        host = routing_host(tmp_path, tool)
        for_parent, for_child = Recorder(), Recorder()
        given: list[RuntimeEvent] = []

        async def consumer(event: RuntimeEvent) -> None:
            await for_parent(event)
            if not given:
                given.append(event)
                child = RunSink()
                child.bind(event.session_id, for_child)
                await child(event)

        async with host.session(consumer) as session:
            await session.submit("quick")

        assert for_child.events == given
        assert for_parent.events.count(given[0]) == 1

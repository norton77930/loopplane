"""Unit 063: per-user-monthly USD cap enforcement (G22 Phase C; ADR 0010).

Extends 055's in-loop ``BudgetChecker`` with the optional durable monthly dimension
backed by 062's ``loopplane.ledger.UsdLedger``: the monthly cap rides the SAME
enforcement point + the SAME ``budget-exceeded`` reason, is FAIL-OPEN on a ledger
outage, and enforces on create AND resume. Offline (a ``FileUsdLedger`` + a model).
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import anyio
import pytest

from loopplane.budget import BudgetChecker, UsdBudgetCaps
from loopplane.checkpoint import FileCheckpointStore
from loopplane.context import RunContext
from loopplane.controller.controller import RuntimeController
from loopplane.events import EventSequencer, RuntimeEvent
from loopplane.events.emitter import EventEmitter
from loopplane.gateway import ToolGateway
from loopplane.ledger import FileUsdLedger
from loopplane.ledger.base import UsdLedger
from loopplane.loop import AgentLoop, SessionHistory
from loopplane.model import (
    ModelIncrement,
    ModelRequest,
    ScriptedModel,
    ScriptedTurn,
    ScriptEntry,
    TextBlock,
    TextIncrement,
    TokenUsage,
)
from loopplane.pricing import PricingRate, PricingTable

pytestmark = pytest.mark.anyio

_MODEL = "m"
_MONTH = "2026-06"


class _Collector:
    def __init__(self) -> None:
        self.events: list[RuntimeEvent] = []

    async def __call__(self, event: RuntimeEvent) -> None:
        self.events.append(event)


def _table() -> PricingTable:
    return PricingTable(
        rates={
            _MODEL: PricingRate(
                input_rate=Decimal("0.000001"), output_rate=Decimal("0.000002")
            )
        }
    )


def _ledger(tmp_path: Path) -> FileUsdLedger:
    return FileUsdLedger(tmp_path / "ledger")


def _checker(
    ledger: UsdLedger | None,
    *,
    principal_id: str | None,
    cap: Decimal | None,
    month: str = _MONTH,
) -> BudgetChecker:
    return BudgetChecker(
        caps=UsdBudgetCaps(),
        pricing=_table(),
        model_id=_MODEL,
        ledger=ledger,
        principal_id=principal_id,
        per_user_monthly_usd=cap,
        month=lambda: month,
    )


def _usage(inp: int, out: int) -> TokenUsage:
    return TokenUsage(input_tokens=inp, output_tokens=out)


async def _run(
    script: list[ScriptEntry],
    tmp_path: Path,
    *,
    budget_checker: BudgetChecker | None = None,
) -> tuple[list[RuntimeEvent], SessionHistory]:
    sink = _Collector()
    history = SessionHistory()
    loop = AgentLoop(
        model=ScriptedModel(script=script, context_capacity=100_000),
        gateway=ToolGateway(),
        emitter=EventEmitter(session_id="s", sequencer=EventSequencer(), sink=sink),
        history=history,
        budget_checker=budget_checker,
    )
    await loop.run(
        [TextBlock(text="go")], RunContext(session_id="s", working_scope=tmp_path)
    )
    return sink.events, history


def _reasons(events: list[RuntimeEvent]) -> list[str]:
    return [e.payload.reason for e in events if e.type == "run-terminated"]


# --- BudgetChecker monthly dimension (unit) ----------------------------------


async def test_record_turn_accumulates_to_the_ledger(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    checker = _checker(ledger, principal_id="alice", cap=Decimal("999"))
    await checker.record_turn(_usage(1000, 1000))  # 0.003
    await checker.record_turn(_usage(1000, 1000))  # +0.003
    assert ledger.get("alice", _MONTH) == Decimal("0.006")
    assert not checker.exceeded()
    assert not checker.ledger_unavailable


async def test_monthly_cap_crossed_is_exceeded(tmp_path: Path) -> None:
    checker = _checker(_ledger(tmp_path), principal_id="alice", cap=Decimal("0.005"))
    await checker.record_turn(_usage(1000, 1000))  # 0.003, under
    assert not checker.exceeded()
    await checker.record_turn(_usage(1000, 1000))  # 0.006, over
    assert checker.exceeded()


async def test_monthly_cap_counts_a_prior_ledger_total(tmp_path: Path) -> None:
    # A pre-seeded month total (a prior session) is counted across sessions.
    ledger = _ledger(tmp_path)
    await ledger.add("alice", _MONTH, Decimal("0.004"))
    checker = _checker(ledger, principal_id="alice", cap=Decimal("0.005"))
    await checker.record_turn(_usage(1000, 1000))  # +0.003 → 0.007, over
    assert checker.exceeded()


# --- in-loop enforcement -----------------------------------------------------


async def test_monthly_cap_terminates_budget_exceeded(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    await ledger.add("alice", _MONTH, Decimal("0.004"))  # near the cap
    checker = _checker(ledger, principal_id="alice", cap=Decimal("0.005"))
    script: list[ScriptEntry] = [
        ScriptedTurn(increments=[TextIncrement(text="spend")], usage=_usage(1000, 1000))
    ]
    events, history = await _run(script, tmp_path, budget_checker=checker)

    assert _reasons(events) == ["budget-exceeded"]
    # the crossing turn's output is retained
    texts = [
        getattr(block, "text", "")
        for entry in history.snapshot()
        if entry.role == "assistant"
        for block in entry.blocks
    ]
    assert "spend" in texts
    # the cost was durably added (0.004 + 0.003)
    assert ledger.get("alice", _MONTH) == Decimal("0.007")
    # public-safe: the principal id is never echoed in any event payload
    assert not any("alice" in repr(e.payload) for e in events)


async def test_fail_open_on_a_ledger_outage(tmp_path: Path) -> None:
    class _FailingLedger:
        async def add(self, principal_id: str, month: str, usd: Decimal) -> Decimal:
            raise RuntimeError("ledger down")

        def get(self, principal_id: str, month: str) -> Decimal:
            return Decimal(0)

    # cap 0 → any accumulated spend would cross; fail-open means nothing accumulates.
    checker = _checker(_FailingLedger(), principal_id="alice", cap=Decimal("0"))
    script: list[ScriptEntry] = [
        ScriptedTurn(increments=[TextIncrement(text="ok")], usage=_usage(1000, 1000))
    ]
    events, _ = await _run(script, tmp_path, budget_checker=checker)

    assert _reasons(events) == ["natural-completion"]  # NOT terminated (fail-open)
    diagnostics = [e for e in events if e.type == "diagnostic"]
    assert any("ledger is unavailable" in e.payload.message for e in diagnostics)
    assert checker.ledger_unavailable
    assert not any("alice" in repr(e.payload) for e in events)


async def test_monthly_posture_stays_unknown_after_an_unrecorded_turn() -> None:
    class _FlappingLedger:
        def __init__(self) -> None:
            self.fail = True
            self.total = Decimal(0)

        async def add(self, principal_id: str, month: str, usd: Decimal) -> Decimal:
            if self.fail:
                self.fail = False
                raise RuntimeError("ledger down")
            self.total += usd
            return self.total

        def get(self, principal_id: str, month: str) -> Decimal:
            return self.total

    ledger = _FlappingLedger()
    checker = _checker(ledger, principal_id="alice", cap=Decimal("1"))

    await checker.record_turn(_usage(1000, 1000))
    assert checker.guard_posture().tracking == "unavailable"
    assert checker.guard_posture().monthly_guard == "unknown"

    await checker.record_turn(_usage(1000, 1000))
    assert checker.guard_posture().tracking == "unavailable"
    assert checker.guard_posture().monthly_guard == "unknown"
    assert "alice" not in repr(checker.guard_posture())
    assert _MONTH not in repr(checker.guard_posture())


async def test_default_off_no_monthly_dim_is_byte_identical(tmp_path: Path) -> None:
    # A checker with no ledger / principal / monthly cap behaves like 055.
    checker = BudgetChecker(caps=UsdBudgetCaps(), pricing=_table(), model_id=_MODEL)
    script: list[ScriptEntry] = [
        ScriptedTurn(increments=[TextIncrement(text="hi")], usage=_usage(1000, 1000))
    ]
    events, _ = await _run(script, tmp_path, budget_checker=checker)

    assert _reasons(events) == ["natural-completion"]
    assert not any(e.type == "diagnostic" for e in events)


# --- resume enforces (the closed gap) ----------------------------------------


async def test_monthly_cap_enforces_on_resume(tmp_path: Path) -> None:
    # The real current month (the controller's default clock); seed alice near the cap.
    month = datetime.now(UTC).strftime("%Y-%m")
    ledger = FileUsdLedger(tmp_path / "ledger")
    await ledger.add("alice", month, Decimal("0.004"))

    def _ctrl(script: list[ScriptEntry], sink: _Collector) -> RuntimeController:
        return RuntimeController(
            model=ScriptedModel(script=script, context_capacity=100_000),
            gateway=ToolGateway(),
            event_sink=sink,
            checkpoint_store=FileCheckpointStore(tmp_path / "sessions"),
            pricing_table=_table(),
            model_id=_MODEL,
            per_user_monthly_usd=Decimal("0.005"),
            usd_ledger=ledger,
        )

    # Create + a benign first run (no usage → no accrual; the session persists with
    # principal_id="alice"). Then "kill the process".
    first = _ctrl([ScriptedTurn(increments=[TextIncrement(text="r1")])], _Collector())
    sid = first.create_session(
        working_scope=tmp_path, principal_id="alice", label="resumable"
    )
    await first.drive(sid, [TextBlock(text="one")])
    del first

    # Resume in a fresh controller; a crossing turn must terminate budget-exceeded —
    # which only happens if principal_id was re-threaded from the persisted records.
    sink = _Collector()
    second = _ctrl(
        [ScriptedTurn(increments=[TextIncrement(text="r2")], usage=_usage(1000, 1000))],
        sink,
    )
    await second.resume(sid)
    await second.drive(sid, [TextBlock(text="two")])  # +0.003 → 0.007 > 0.005

    assert "budget-exceeded" in _reasons(sink.events)


# --- A cap that is already used up asks no model (#41) ------------------------


class _CountingModel(ScriptedModel):
    asked = 0

    def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        self.asked += 1
        return super().stream_turn(request)


class _Ledger:
    """Totals by month; ``down`` makes a read fail."""

    def __init__(self, totals: dict[str, Decimal]) -> None:
        self.totals = totals
        self.down = False
        self.reads = 0

    async def add(self, principal_id: str, month: str, usd: Decimal) -> Decimal:
        self.totals[month] = self.totals.get(month, Decimal(0)) + usd
        return self.totals[month]

    def get(self, principal_id: str, month: str) -> Decimal:
        self.reads += 1
        if self.down:
            raise RuntimeError("ledger down")
        return self.totals.get(month, Decimal(0))


class _Conversation:
    """One loop, so one checker, for several messages."""

    def __init__(self, checker: BudgetChecker, tmp_path: Path) -> None:
        self.model = _CountingModel(
            script=[
                ScriptedTurn(
                    increments=[TextIncrement(text="ok")], usage=_usage(1000, 1000)
                )
                for _ in range(4)
            ],
            context_capacity=100_000,
        )
        self.sink = _Collector()
        self.history = SessionHistory()
        self._tmp_path = tmp_path
        self._loop = AgentLoop(
            model=self.model,
            gateway=ToolGateway(),
            emitter=EventEmitter(
                session_id="s", sequencer=EventSequencer(), sink=self.sink
            ),
            history=self.history,
            budget_checker=checker,
        )

    async def say(self, text: str) -> tuple[str, int]:
        """How the run ended, and how often the model was asked so far."""
        await self._loop.run(
            [TextBlock(text=text)],
            RunContext(session_id="s", working_scope=self._tmp_path),
        )
        return _reasons(self.sink.events)[-1], self.model.asked


async def test_a_used_up_session_cap_asks_no_model(tmp_path: Path) -> None:
    checker = BudgetChecker(
        caps=UsdBudgetCaps(per_session_usd=Decimal("0.002")),
        pricing=_table(),
        model_id=_MODEL,
    )
    chat = _Conversation(checker, tmp_path)

    assert await chat.say("one") == ("budget-exceeded", 1)  # 0.003: it crosses the cap
    assert await chat.say("two") == ("budget-exceeded", 1)
    last = [e for e in chat.sink.events if e.type == "run-terminated"][-1]
    assert last.payload.turns_taken == 0
    # The refused message stays, as with the pre-turn guard.
    assert chat.history.snapshot()[-1].blocks == (TextBlock(text="two"),)


async def test_a_message_cap_does_not_refuse_the_next_message(tmp_path: Path) -> None:
    checker = BudgetChecker(
        caps=UsdBudgetCaps(per_message_usd=Decimal("0.002")),
        pricing=_table(),
        model_id=_MODEL,
    )
    chat = _Conversation(checker, tmp_path)

    assert await chat.say("one") == ("budget-exceeded", 1)
    assert await chat.say("two") == ("budget-exceeded", 2)


async def test_a_used_up_month_asks_no_model_until_the_next_month(
    tmp_path: Path,
) -> None:
    # Used up elsewhere: this checker has recorded nothing yet.
    months = [_MONTH]
    checker = BudgetChecker(
        caps=UsdBudgetCaps(),
        pricing=_table(),
        model_id=_MODEL,
        ledger=_Ledger({_MONTH: Decimal("0.006")}),
        principal_id="alice",
        per_user_monthly_usd=Decimal("0.005"),
        month=lambda: months[-1],
    )
    chat = _Conversation(checker, tmp_path)

    assert await chat.say("one") == ("budget-exceeded", 0)
    months.append("2026-07")
    assert await chat.say("two") == ("natural-completion", 1)
    assert not any("alice" in repr(e.payload) for e in chat.sink.events)


async def test_the_total_of_last_month_ends_nothing_while_the_ledger_is_down(
    tmp_path: Path,
) -> None:
    class _Down(_Ledger):
        async def add(self, principal_id: str, month: str, usd: Decimal) -> Decimal:
            if self.down:
                raise RuntimeError("ledger down")
            return await super().add(principal_id, month, usd)

    months = [_MONTH]
    ledger = _Down({_MONTH: Decimal("0.004")})
    checker = _checker(ledger, principal_id="alice", cap=Decimal("0.005"))
    checker.month = lambda: months[-1]
    chat = _Conversation(checker, tmp_path)

    assert await chat.say("one") == ("budget-exceeded", 1)
    ledger.down = True
    # In the same month the total that is known still counts.
    assert await chat.say("two") == ("budget-exceeded", 2)
    months.append("2026-07")
    assert await chat.say("three") == ("natural-completion", 3)


async def test_a_month_that_ends_during_the_read_does_not_refuse_the_new_one() -> None:
    months = [_MONTH]

    class _EndsWithTheRead(_Ledger):
        def get(self, principal_id: str, month: str) -> Decimal:
            total = super().get(principal_id, month)
            months.append("2026-07")
            return total

    ledger = _EndsWithTheRead({_MONTH: Decimal("0.006")})
    checker = _checker(ledger, principal_id="alice", cap=Decimal("0.005"))
    checker.month = lambda: months[-1]

    assert not await checker.used_up()


async def test_an_unreadable_ledger_refuses_nobody(tmp_path: Path) -> None:
    ledger = _Ledger({_MONTH: Decimal("0.006")})
    ledger.down = True
    chat = _Conversation(
        _checker(ledger, principal_id="alice", cap=Decimal("0.005")), tmp_path
    )

    # The model is asked; the turn's own record then sees the total.
    assert await chat.say("one") == ("budget-exceeded", 1)
    messages = [e.payload.message for e in chat.sink.events if e.type == "diagnostic"]
    assert sum("ledger could not be read" in message for message in messages) == 1


async def test_a_model_without_a_price_is_not_refused(tmp_path: Path) -> None:
    ledger = _Ledger({_MONTH: Decimal("0.006")})
    checker = BudgetChecker(
        caps=UsdBudgetCaps(),
        pricing=PricingTable(rates={}),
        model_id=_MODEL,
        ledger=ledger,
        principal_id="alice",
        per_user_monthly_usd=Decimal("0.005"),
        month=lambda: _MONTH,
    )
    chat = _Conversation(checker, tmp_path)

    assert await chat.say("one") == ("natural-completion", 1)
    assert ledger.reads == 0


async def test_a_hanging_ledger_does_not_hold_the_answer_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()

    class _HangingLedger(_Ledger):
        def get(self, principal_id: str, month: str) -> Decimal:
            release.wait(30)
            return Decimal(9)

    monkeypatch.setattr("loopplane.budget._LEDGER_READ_SECONDS", 0.05)
    checker = _checker(_HangingLedger({}), principal_id="alice", cap=Decimal("0.005"))
    chat = _Conversation(checker, tmp_path)
    try:
        assert await chat.say("one") == ("natural-completion", 1)
    finally:
        release.set()
    messages = [e.payload.message for e in chat.sink.events if e.type == "diagnostic"]
    assert any("ledger could not be read" in message for message in messages)


# --- Runs at work at the same time share one month (ADR 0034) -----------------


class _LateLedger(_Ledger):
    """A write is done at once, but its answer can be held back."""

    def __init__(self) -> None:
        super().__init__({})
        self.hold: dict[Decimal, anyio.Event] = {}

    async def add(self, principal_id: str, month: str, usd: Decimal) -> Decimal:
        total = await super().add(principal_id, month, usd)
        if usd in self.hold:
            await self.hold[usd].wait()
        return total


async def test_an_older_answer_of_the_ledger_does_not_lower_the_total() -> None:
    ledger = _LateLedger()
    root = _checker(ledger, principal_id="alice", cap=Decimal("0.002"))
    child = root.for_child()
    late = ledger.hold[Decimal("0.001")] = anyio.Event()

    async with anyio.create_task_group() as group:
        group.start_soon(child.record_turn, _usage(1000, 0))
        await anyio.wait_all_tasks_blocked()
        await root.record_turn(_usage(2000, 0))
        assert root.exceeded()  # 0.001 + 0.002
        late.set()

    assert root.exceeded() and child.exceeded()


async def test_an_answer_for_the_month_before_does_not_count_for_the_new_one() -> None:
    ledger = _LateLedger()
    root = _checker(ledger, principal_id="alice", cap=Decimal("0.002"))
    months = ["2026-06"]
    root.month = lambda: months[0]
    child = root.for_child()
    late = ledger.hold[Decimal("0.005")] = anyio.Event()

    async with anyio.create_task_group() as group:
        group.start_soon(child.record_turn, _usage(5000, 0))
        await anyio.wait_all_tasks_blocked()
        months[0] = "2026-07"
        await root.record_turn(_usage(1000, 0))
        late.set()

    assert not root.exceeded()
    assert not await child.used_up()


async def test_a_new_month_starts_afresh_even_with_a_lower_total() -> None:
    ledger = _LateLedger()
    root = _checker(ledger, principal_id="alice", cap=Decimal("0.002"))
    months = ["2026-06"]
    root.month = lambda: months[0]
    child = root.for_child()
    june = ledger.hold[Decimal("0.005")] = anyio.Event()
    july = ledger.hold[Decimal("0.001")] = anyio.Event()

    async with anyio.create_task_group() as group:
        group.start_soon(child.record_turn, _usage(5000, 0))
        await anyio.wait_all_tasks_blocked()
        months[0] = "2026-07"
        group.start_soon(root.record_turn, _usage(1000, 0))
        await anyio.wait_all_tasks_blocked()
        june.set()
        await anyio.wait_all_tasks_blocked()
        assert not root.exceeded()  # nothing is known of July yet
        july.set()

    assert not root.exceeded()
    # The lower total of July was taken; the total of June was not merely ignored.
    assert (root._account.month, root._account.monthly_total) == (
        "2026-07",
        Decimal("0.001"),
    )


async def test_a_read_that_answers_late_does_not_hide_what_was_spent_since() -> None:
    reading, answer = threading.Event(), threading.Event()

    class _SlowRead(_Ledger):
        def get(self, principal_id: str, month: str) -> Decimal:
            total = super().get(principal_id, month)
            reading.set()
            assert answer.wait(30)
            return total

    root = _checker(_SlowRead({}), principal_id="alice", cap=Decimal("0.002"))
    child = root.for_child()
    refused: list[bool] = []

    async def first_check() -> None:
        refused.append(await child.used_up())

    async with anyio.create_task_group() as group:
        group.start_soon(first_check)
        await anyio.to_thread.run_sync(reading.wait, 30)
        await root.record_turn(_usage(5000, 0))
        answer.set()

    assert refused == [True]
    assert root.exceeded()


async def test_a_ledger_that_was_lowered_by_hand_is_believed() -> None:
    ledger = _Ledger({_MONTH: Decimal("0.005")})
    checker = _checker(ledger, principal_id="alice", cap=Decimal("0.002"))
    assert await checker.used_up()

    ledger.totals[_MONTH] = Decimal(0)

    assert not await checker.used_up()
    await checker.record_turn(_usage(1000, 0))
    assert not checker.exceeded()


async def test_a_failed_write_of_a_child_shows_in_the_state_of_the_conversation() -> (
    None
):
    class _DownForChild(_Ledger):
        async def add(self, principal_id: str, month: str, usd: Decimal) -> Decimal:
            if usd == Decimal("0.001"):
                raise RuntimeError("ledger down")
            return await super().add(principal_id, month, usd)

    root = _checker(_DownForChild({}), principal_id="alice", cap=Decimal(1))
    child = root.for_child()
    await child.record_turn(_usage(1000, 0))

    assert child.ledger_unavailable
    assert not root.ledger_unavailable
    assert root.guard_posture().tracking == "unavailable"

    await root.record_turn(_usage(2000, 0))
    assert child.ledger_unavailable


# --- A write that hangs, and Stop while a write is slow ------------------------


class _SlowWrites(_Ledger):
    """A write waits for ``answer``, which a test may never set."""

    def __init__(self) -> None:
        super().__init__({})
        self.writing, self.answer = anyio.Event(), anyio.Event()
        self.asked = 0

    async def add(self, principal_id: str, month: str, usd: Decimal) -> Decimal:
        self.asked += 1
        self.writing.set()
        await self.answer.wait()
        return await super().add(principal_id, month, usd)


async def test_a_write_that_hangs_does_not_hold_the_run_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("loopplane.budget._LEDGER_WRITE_SECONDS", 0.05)
    ledger = _SlowWrites()
    checker = _checker(ledger, principal_id="alice", cap=Decimal("0"))
    chat = _Conversation(checker, tmp_path)

    with anyio.fail_after(10):
        assert await chat.say("one") == ("natural-completion", 1)

    messages = [e.payload.message for e in chat.sink.events if e.type == "diagnostic"]
    assert sum("ledger is unavailable" in message for message in messages) == 1
    assert ledger.asked == 1  # its result is unknown, so it is not asked again
    assert checker.spent == checker.session_spent == Decimal("0.003")
    assert checker.guard_posture().tracking == "unavailable"


async def _say_and_stop(
    chat: _Conversation, ledger: _SlowWrites, tmp_path: Path, *, answers: bool
) -> None:
    context = RunContext(session_id="s", working_scope=tmp_path)
    with anyio.fail_after(10):
        async with anyio.create_task_group() as group:
            group.start_soon(chat._loop.run, [TextBlock(text="hi")], context)
            await ledger.writing.wait()
            context.cancellation.set()
            if answers:
                await anyio.wait_all_tasks_blocked()
                ledger.answer.set()


async def test_stop_ends_the_run_while_a_write_hangs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("loopplane.budget._LEDGER_WRITE_SECONDS", 3600)
    monkeypatch.setattr("loopplane.budget._LEDGER_SECONDS_AFTER_STOP", 0.05)
    ledger = _SlowWrites()
    checker = _checker(ledger, principal_id="alice", cap=Decimal(1))
    chat = _Conversation(checker, tmp_path)

    await _say_and_stop(chat, ledger, tmp_path, answers=False)

    assert len(_reasons(chat.sink.events)) == 1
    assert checker.ledger_unavailable
    assert checker.session_spent == Decimal("0.003")


async def test_an_answer_that_comes_soon_after_stop_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("loopplane.budget._LEDGER_SECONDS_AFTER_STOP", 3600)
    ledger = _SlowWrites()
    checker = _checker(ledger, principal_id="alice", cap=Decimal("0.002"))
    chat = _Conversation(checker, tmp_path)

    await _say_and_stop(chat, ledger, tmp_path, answers=True)

    assert not checker.ledger_unavailable
    assert checker.exceeded()


async def test_a_child_that_is_cancelled_during_a_write_leaves_its_cost_behind() -> (
    None
):
    ledger = _SlowWrites()
    root = _checker(ledger, principal_id="alice", cap=Decimal(1))
    child = root.for_child()

    with anyio.fail_after(10):
        write = asyncio.ensure_future(child.record_turn(_usage(1000, 0)))
        await ledger.writing.wait()
        write.cancel()
        with pytest.raises(asyncio.CancelledError):
            await write

    assert root.spent == root.session_spent == Decimal("0.001")
    # Whether the ledger has it is not known, and the conversation says so.
    assert child.ledger_unavailable
    assert root.guard_posture().tracking == "unavailable"


@pytest.mark.parametrize("moment", range(8))
async def test_a_task_cancelled_around_the_answer_stays_cancelled(moment: int) -> None:
    ledger = _SlowWrites()
    checker = _checker(ledger, principal_id="alice", cap=Decimal(1))
    checker.start_run(anyio.Event())

    async def record_and_go_on() -> None:
        await checker.record_turn(_usage(1000, 0))
        await anyio.sleep_forever()

    run = asyncio.ensure_future(record_and_go_on())
    await ledger.writing.wait()
    ledger.answer.set()
    for _ in range(moment):
        await asyncio.sleep(0)
    run.cancel()
    await asyncio.wait([run], timeout=10)

    assert run.cancelled()
    # The state agrees with the ledger: an answer that came is kept.
    assert checker.ledger_unavailable == (checker._account.month == "")

"""Child runs share the budget of the run that started them (ADR 0034; #41)."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import pytest

from loopplane.context import RunContext
from loopplane.fairness import PlatformFairness, PlatformFairnessPolicy
from loopplane.host import ConfigError, LoopPlaneHost, RuntimeConfig
from loopplane.host.assembly import assemble
from loopplane.model import (
    ModelIncrement,
    ModelRequest,
    TextBlock,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    ToolDescriptor,
    TurnEnd,
)
from loopplane.pricing import PricingRate, PricingTable
from loopplane.tools.scheduling import AnyioSleeper

pytestmark = pytest.mark.anyio

_CAPS = ("per_message_usd", "per_session_usd", "per_user_monthly_usd")


@dataclass
class _Turn:
    """What one answer costs, what it calls, and what it waits for first."""

    usd: int
    calls: Sequence[tuple[str, dict[str, object]]] = ()
    before: Callable[[], Awaitable[None]] | None = None


class _Model:
    """Answers each instruction from a script of its own, so that runs at work at the
    same time cannot take each other's answers. The last answer repeats."""

    def __init__(self, turns: dict[str, list[_Turn]]) -> None:
        self.turns = turns
        self.asked: Counter[str] = Counter()

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        said = [
            block.text
            for message in request.context
            if message.role == "user"
            for block in message.blocks
            if isinstance(block, TextBlock)
        ][-1]
        script = self.turns[said]
        turn = script[min(self.asked[said], len(script) - 1)]
        self.asked[said] += 1
        if turn.before is not None:
            await turn.before()
        for number, (name, arguments) in enumerate(turn.calls):
            yield ToolCallRequest(
                call_id=f"{said}-{self.asked[said]}-{number}",
                tool_name=name,
                input=arguments,
            )
        if not turn.calls:
            yield TextIncrement(text=f"{said} is done")
        yield TurnEnd(
            stop_reason="tool-use" if turn.calls else "end-turn",
            usage=TokenUsage(input_tokens=turn.usd),
        )


class _Ledger:
    def __init__(self, fails_at: int | None = None) -> None:
        self.total = Decimal(0)
        self.fails_at = fails_at
        self.added: defaultdict[int, anyio.Event] = defaultdict(anyio.Event)

    async def add(self, principal: str, _month: str, usd: Decimal) -> Decimal:
        assert principal == "person"
        self.added[int(usd)].set()
        if usd == self.fails_at:
            raise RuntimeError("down")
        self.total += usd
        return self.total

    def get(self, _principal: str, _month: str) -> Decimal:
        return self.total


class _Seen:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def __call__(self, event: Any) -> None:
        self.events.append(event)

    @property
    def ends(self) -> list[tuple[str, int]]:
        return [
            (e.payload.reason, e.payload.turns_taken)
            for e in self.events
            if e.type == "run-terminated"
        ]

    @property
    def tool_outcomes(self) -> list[str]:
        return [
            e.payload.outcome for e in self.events if e.type == "tool-call-completed"
        ]

    @property
    def budget_warnings(self) -> list[str]:
        return [
            e.payload.message
            for e in self.events
            if e.type == "diagnostic" and e.payload.category == "budget"
        ]


def _config(model: _Model, ledger: _Ledger | None = None, **over: Any) -> RuntimeConfig:
    """All three caps at 10 USD, one USD per token, and every way to start a child."""
    settings: dict[str, Any] = {
        "pricing_table": PricingTable(
            rates={"main": PricingRate(Decimal(1), Decimal(0))}
        ),
        "model_id": "main",
        "usd_ledger": ledger,
        "max_subagent_depth": 3,
        "max_background_tasks": 3,
        "max_schedules": 3,
        "max_swarm_members": 3,
        **dict.fromkeys(_CAPS, Decimal(10)),
        **over,
    }
    return RuntimeConfig(model=model, **settings)


def _host(
    tmp_path: Path, model: _Model, ledger: _Ledger | None = None, **over: Any
) -> LoopPlaneHost:
    return LoopPlaneHost(_config(model, ledger, **over), working_scope=tmp_path)


class _Conversation:
    """Messages that share their supervisors, as those of the ``Dispatcher`` do, so
    that a child run can outlive the message that started it."""

    def __init__(self, config: RuntimeConfig, tmp_path: Path) -> None:
        self.seen = _Seen()
        self._controller = (runtime := assemble(config)).controller
        self._id = self._controller.create_session(
            working_scope=tmp_path, principal_id="person"
        )
        runtime.sink.bind(self._id, self.seen)

    @asynccontextmanager
    async def open(self) -> AsyncIterator[_Conversation]:
        with anyio.fail_after(30):
            async with anyio.create_task_group() as group:
                self._tasks = self._controller.make_background_supervisor(group)
                self._schedules = self._controller.make_schedule_supervisor(group)
                yield self
                group.cancel_scope.cancel()

    async def say(self, text: str) -> None:
        await self._controller.drive(
            self._id,
            [TextBlock(text=text)],
            background_supervisor=self._tasks,
            schedule_supervisor=self._schedules,
        )

    @property
    def cost(self) -> Decimal | None:
        return self._controller.session_cost(self._id)


def _spawn(task: str) -> tuple[str, dict[str, object]]:
    return ("spawn_subagent", {"task": task})


async def _no_wait(_self: AnyioSleeper, _seconds: float) -> None:
    await anyio.lowlevel.checkpoint()


async def test_a_parent_and_its_subagents_stop_at_the_same_caps(tmp_path: Path) -> None:
    """The measurement of ADR 0034: 47 USD were spent and 2 were counted."""
    model = _Model(
        {
            "go": [_Turn(1, calls=[_spawn("part")] * 5), _Turn(1)],
            "part": [_Turn(9)],
        }
    )
    ledger = _Ledger()
    host = _host(tmp_path, model, ledger)
    seen = _Seen()

    async with host.session(seen, principal_id="person") as session:
        await session.submit("go")
        cost = host.session_cost(session.session_id)

    # The first subagent brings the total to the cap and the second one over it. The
    # others are refused before their model is asked, and so is the next turn.
    assert model.asked == {"go": 1, "part": 2}
    assert seen.ends == [("budget-exceeded", 1)]
    assert seen.tool_outcomes == ["success"] + ["failure"] * 4
    assert cost == ledger.total == Decimal(1 + 9 + 9)


@pytest.mark.parametrize("cap", _CAPS)
async def test_each_cap_alone_counts_a_child_and_a_child_of_a_child(
    tmp_path: Path, cap: str
) -> None:
    model = _Model(
        {
            "go": [_Turn(1, calls=[_spawn("part")]), _Turn(1)],
            "part": [_Turn(1, calls=[_spawn("detail")]), _Turn(1)],
            "detail": [_Turn(9)],
        }
    )
    ledger = _Ledger()
    caps: dict[str, Any] = {**dict.fromkeys(_CAPS), cap: Decimal(10)}
    host = _host(tmp_path, model, ledger, **caps)
    seen = _Seen()

    async with host.session(seen, principal_id="person") as session:
        await session.submit("go")
        cost = host.session_cost(session.session_id)

    assert model.asked == {"go": 1, "part": 1, "detail": 1}
    assert seen.ends == [("budget-exceeded", 1)]
    assert cost == Decimal(11)
    # Without a monthly cap nothing goes into the ledger.
    assert ledger.total == (11 if cap == "per_user_monthly_usd" else 0)


@pytest.mark.parametrize(
    "start",
    [
        ("task_create", {"instruction": "job"}),
        ("schedule_create", {"instruction": "job", "delay_seconds": 5}),
        ("swarm_dispatch", {"instruction": "job"}),
    ],
    ids=["background-task", "schedule", "swarm-member"],
)
async def test_a_child_that_runs_beside_its_parent_counts_too(
    tmp_path: Path, start: tuple[str, dict[str, object]], monkeypatch: Any
) -> None:
    monkeypatch.setattr(AnyioSleeper, "sleep", _no_wait)
    ledger = _Ledger()
    model = _Model(
        {
            "go": [
                _Turn(2, calls=[start]),
                _Turn(2, calls=[("task_list", {})], before=ledger.added[7].wait),
                _Turn(2),
            ],
            "job": [_Turn(7)],
        }
    )
    host = _host(tmp_path, model, ledger)
    seen = _Seen()

    with anyio.fail_after(30):
        outcome = await host.run("go", seen, principal_id="person")

    assert seen.ends == [("budget-exceeded", 2)]
    assert host.session_cost(outcome.session_id) == ledger.total == Decimal(2 + 7 + 2)


@pytest.mark.parametrize(
    "start",
    [
        ("task_create", {"instruction": "job"}),
        ("schedule_create", {"instruction": "job", "delay_seconds": 5}),
    ],
    ids=["background-task", "schedule"],
)
async def test_a_late_child_does_not_charge_the_message_that_runs_by_then(
    tmp_path: Path,
    start: tuple[str, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger = _Ledger()
    second_runs = anyio.Event()

    async def sleep(_self: AnyioSleeper, _seconds: float) -> None:
        await second_runs.wait()

    # The child of the schedule is not even built before the second message runs.
    monkeypatch.setattr(AnyioSleeper, "sleep", sleep)

    async def let_the_job_spend() -> None:
        second_runs.set()
        await ledger.added[7].wait()

    model = _Model(
        {
            "first": [_Turn(1, calls=[start]), _Turn(1)],
            "job": [_Turn(7, before=second_runs.wait)],
            "second": [
                _Turn(2, calls=[("task_list", {})], before=let_the_job_spend),
                _Turn(2),
            ],
        }
    )
    higher = {"per_session_usd": Decimal(100), "per_user_monthly_usd": Decimal(100)}

    talk = _Conversation(_config(model, ledger, **higher), tmp_path)
    async with talk.open():
        await talk.say("first")
        await talk.say("second")

    # 4 for the second message. With the 7 of the job it would be over the cap.
    assert talk.seen.ends == [("natural-completion", 2)] * 2
    assert talk.cost == ledger.total == Decimal(2 + 7 + 4)


async def test_a_schedule_that_repeats_is_refused_once_its_message_is_used_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    begin, fired_four_times = anyio.Event(), anyio.Event()
    waits = 0

    async def sleep(_self: AnyioSleeper, _seconds: float) -> None:
        nonlocal waits
        waits += 1
        await begin.wait()
        if waits > 4:
            fired_four_times.set()
            await anyio.sleep_forever()

    monkeypatch.setattr(AnyioSleeper, "sleep", sleep)
    schedule = ("schedule_create", {"instruction": "tick", "interval_seconds": 5})
    model = _Model(
        {
            "first": [_Turn(1, calls=[schedule]), _Turn(1)],
            "tick": [_Turn(5)],
            "second": [_Turn(1, calls=[("schedule_list", {})]), _Turn(1)],
        }
    )
    no_other_cap = {"per_session_usd": None, "per_user_monthly_usd": None}

    talk = _Conversation(_config(model, **no_other_cap), tmp_path)
    async with talk.open():
        await talk.say("first")
        begin.set()
        await fired_four_times.wait()
        await talk.say("second")

    # 2 for the message, then 7 and 12: the third run asks no model.
    assert model.asked["tick"] == 2
    assert talk.cost == Decimal(2 + 5 + 5 + 2)
    assert talk.seen.ends == [("natural-completion", 2)] * 2


class _WhoAmI:
    """A tool that notes the identity of the run that calls it."""

    def __init__(self) -> None:
        self.seen: list[str | None] = []

    def describe(self) -> Sequence[ToolDescriptor]:
        return [
            ToolDescriptor(
                name="who_am_i", description="Who runs this.", input_schema={}
            )
        ]

    async def invoke(
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[TextBlock]:
        self.seen.append(context.principal_id)
        yield TextBlock(text="noted")

    async def shutdown(self) -> None:
        return None


async def test_one_place_per_principal_is_enough_for_a_parent_and_its_child(
    tmp_path: Path,
) -> None:
    who = _WhoAmI()
    model = _Model(
        {
            "go": [_Turn(1, calls=[("who_am_i", {}), _spawn("part")]), _Turn(1)],
            "part": [_Turn(1, calls=[("who_am_i", {})]), _Turn(1)],
        }
    )
    ledger = _Ledger()
    host = _host(
        tmp_path,
        model,
        ledger,
        tool_adapters=(who,),
        platform_fairness=PlatformFairness(
            PlatformFairnessPolicy(max_outstanding_per_tenant=1)
        ),
    )
    seen = _Seen()

    with anyio.fail_after(30):
        outcome = await host.run("go", seen, principal_id="person")

    assert outcome.termination_reason == "natural-completion"
    assert seen.tool_outcomes == ["success", "success"]
    assert who.seen == ["person", None]
    assert ledger.total == Decimal(4)


async def test_a_ledger_that_fails_for_a_child_shows_in_the_state_only(
    tmp_path: Path,
) -> None:
    model = _Model(
        {"go": [_Turn(1, calls=[_spawn("part")]), _Turn(1)], "part": [_Turn(3)]}
    )
    ledger = _Ledger(fails_at=3)
    host = _host(tmp_path, model, ledger)
    seen = _Seen()

    async with host.session(seen, principal_id="person") as session:
        await session.submit("go")
        cost = host.session_cost(session.session_id)
        state = host.agent_controls(session.session_id).budget

    assert seen.ends == [("natural-completion", 2)]
    assert cost == Decimal(5)
    assert ledger.total == Decimal(2)
    assert seen.budget_warnings == []
    assert state.tracking == "unavailable"


async def test_without_a_cap_nothing_changes(tmp_path: Path) -> None:
    model = _Model(
        {"go": [_Turn(1, calls=[_spawn("part")]), _Turn(1)], "part": [_Turn(900)]}
    )
    ledger = _Ledger()
    host = _host(tmp_path, model, ledger, **dict.fromkeys(_CAPS))
    seen = _Seen()

    async with host.session(seen, principal_id="person") as session:
        await session.submit("go")
        assert host.session_cost(session.session_id) is None

    assert ledger.total == 0
    assert [e.type for e in seen.events] == [
        "user-input",
        "turn-completed",
        "tool-call-started",
        "tool-call-completed",
        "assistant-output-increment",
        "turn-completed",
        "run-terminated",
    ]
    assert seen.ends == [("natural-completion", 2)]


def test_a_foreign_budget_object_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="budget of the parent run"):
        LoopPlaneHost(
            RuntimeConfig(model=_Model({})),
            working_scope=tmp_path,
            subagent_budget=object(),  # type: ignore[arg-type]
        )

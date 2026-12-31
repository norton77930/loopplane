"""``permission_mode="auto"`` in whole runs (ADR 0032): which calls reach the approval
model, what the record says, and what happens with and without a person attached.

Most tests drive a real :class:`LoopPlaneHost`, so the policies, the judge and the
cost account are the ones the host composes.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import pytest

from loopplane.approval import PolicyAsk
from loopplane.approval.escalation import APPROVAL_RAISED_REASON, REVIEW_REFUSALS
from loopplane.context import ApprovalReview, ApprovalReviewRequest, RunContext
from loopplane.controller.controller import RuntimeController
from loopplane.events import EventSequencer, RuntimeEvent
from loopplane.events.emitter import EventEmitter
from loopplane.gateway import ToolGateway
from loopplane.governance import PermissionRuleSet, PermissionRuleSpec
from loopplane.hooks import HookRegistry, LifecyclePoint, ToolGateModify
from loopplane.hooks.dispatcher import HookDispatcher
from loopplane.host import (
    ApprovalPolicy,
    LoopPlaneHost,
    MemoryConfig,
    RuntimeConfig,
    StorageConfig,
    ToolSpec,
)
from loopplane.host.host import ApprovalDecision
from loopplane.loop import approval_judge
from loopplane.model import (
    ScriptedModel,
    ScriptedTurn,
    TextBlock,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    ToolDescriptor,
    TurnEnd,
)
from loopplane.pricing import PricingRate, PricingTable
from loopplane.tools.internal import InternalToolAdapter
from tests.auto_mode_helpers import ALLOW, ASK, OWN_WORDS, ApprovalModel, verdict

pytestmark = pytest.mark.anyio


class _Deploy:
    """A host tool that records what it ran with."""

    def __init__(self, name: str = "deploy") -> None:
        self.ran: list[dict[str, object]] = []
        self.spec = ToolSpec(
            descriptor=ToolDescriptor(
                name=name,
                description="d",
                input_schema={"type": "object"},
                # Only a claim, which this mode does not believe.
                read_only=True,
                concurrency_safe=True,
            ),
            handler=self._handle,
        )

    async def _handle(
        self, call_input: dict[str, object], _context: RunContext
    ) -> list[Any]:
        self.ran.append(call_input)
        return [TextBlock(text="FROM THE TOOL")]


class _Person:
    """Collects the events, and answers every request."""

    def __init__(self, *, allow: bool = True) -> None:
        self.events: list[RuntimeEvent] = []
        self._allow = allow

    async def record(self, event: RuntimeEvent) -> None:
        self.events.append(event)

    async def answer(self, _payload: object) -> ApprovalDecision:
        return ApprovalDecision(allow=self._allow)

    def of_type(self, kind: str) -> list[Any]:
        return [event.payload for event in self.events if event.type == kind]

    @property
    def refusals(self) -> list[str]:
        return [
            payload.error.reason
            for payload in self.of_type("tool-call-completed")
            if payload.error is not None
        ]

    @property
    def reviews(self) -> list[tuple[str, str, str]]:
        """What the approval model settled: decision, reason and call."""
        return [
            (payload.decision, payload.review_reason, payload.call_id)
            for payload in self.of_type("approval-resolved")
            if payload.resolution_source == "model"
        ]


def _turn(*calls: ToolCallRequest, usage: TokenUsage | None = None) -> ScriptedTurn:
    return ScriptedTurn(
        increments=[TextIncrement(text="AGENT ARGUES"), *calls],
        stop_reason="tool-use",
        usage=usage or TokenUsage(),
    )


def _call(call_id: str, tool: str = "deploy", **given: Any) -> ToolCallRequest:
    return ToolCallRequest(call_id=call_id, tool_name=tool, input=given)


def _one_call_per_turn(count: int, tool: str = "deploy") -> list[ScriptedTurn]:
    turns = [_turn(_call(f"c{index}", tool, n=index)) for index in range(1, count + 1)]
    return [*turns, ScriptedTurn(increments=[TextIncrement(text="done")])]


def _host(
    script: list[ScriptedTurn], judge: ApprovalModel, scope: Path, **settings: Any
) -> LoopPlaneHost:
    return LoopPlaneHost(
        RuntimeConfig(
            approval_model=judge,
            **{
                "model": ScriptedModel(script=script, context_capacity=100_000),
                "permission_mode": "auto",
                **settings,
            },
        ),
        working_scope=scope,
    )


async def _run(
    host: LoopPlaneHost, *, attached: bool = False, allow: bool = True, **options: Any
) -> _Person:
    person = _Person(allow=allow)
    await host.run(
        "deploy it",
        person.record,
        on_approval=person.answer if attached else None,
        **options,
    )
    return person


# --- an answer the model gives --------------------------------------------------------


@pytest.mark.parametrize("attached", [True, False])
async def test_an_allowed_call_runs_without_a_request(
    tmp_path: Path, attached: bool
) -> None:
    deploy, judge = _Deploy(), ApprovalModel(ALLOW)
    host = _host(_one_call_per_turn(1), judge, tmp_path, tools=(deploy.spec,))

    person = await _run(host, attached=attached, allow=False)

    assert deploy.ran == [{"n": 1}]
    assert person.of_type("approval-requested") == []
    (resolved,) = person.of_type("approval-resolved")
    assert resolved.resolution_source == "model"
    assert (resolved.decision, resolved.scope) == ("allow", "once")
    assert (resolved.call_id, resolved.review_reason) == ("c1", "requested")
    kinds = [event.type for event in person.events]
    assert kinds.index("approval-resolved") > kinds.index("tool-call-started")
    assert "AGENT ARGUES" not in judge.shown()


@pytest.mark.parametrize("allow", [True, False])
async def test_a_call_that_is_passed_on_is_the_persons(
    tmp_path: Path, allow: bool
) -> None:
    deploy, judge = _Deploy(), ApprovalModel(ASK)
    host = _host(_one_call_per_turn(1), judge, tmp_path, tools=(deploy.spec,))

    person = await _run(host, attached=True, allow=allow)

    assert deploy.ran == ([{"n": 1}] if allow else [])
    (requested,) = person.of_type("approval-requested")
    (resolved,) = person.of_type("approval-resolved")
    assert resolved.request_id == requested.request_id
    assert resolved.resolution_source == "reviewer"
    assert (resolved.call_id, resolved.review_reason) == (None, None)


@pytest.mark.parametrize(
    "reason", ["not-requested", "destructive", "exposes-data", "unclear"]
)
async def test_without_a_person_the_refusal_says_why(
    tmp_path: Path, reason: Any
) -> None:
    deploy, judge = _Deploy(), ApprovalModel(verdict("ask", reason))
    host = _host(_one_call_per_turn(1), judge, tmp_path, tools=(deploy.spec,))

    person = await _run(host)

    assert deploy.ran == []
    assert person.refusals == [REVIEW_REFUSALS[reason]]
    assert person.reviews == [("deny", reason, "c1")]


# --- everything that goes wrong (D4) --------------------------------------------------


@pytest.mark.parametrize("attached", [True, False])
@pytest.mark.parametrize(
    ("problem", "reason"),
    [
        ("error", "review-failed"),
        ("no answer in time", "review-timed-out"),
        ("unreadable", "answer-unreadable"),
        ("too large", "input-too-large"),
    ],
)
async def test_a_failure_never_allows_a_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
    reason: Any,
    attached: bool,
) -> None:
    monkeypatch.setattr(approval_judge, "DEFAULT_REVIEW_TIMEOUT_SECONDS", 0.05)
    deploy = _Deploy()
    judge = {
        "error": ApprovalModel(RuntimeError(OWN_WORDS)),
        "no answer in time": ApprovalModel(ALLOW, hang_after_answer=True),
        "unreadable": ApprovalModel(f"{ALLOW} {OWN_WORDS}"),
        "too large": ApprovalModel(ALLOW, context_capacity=1),
    }[problem]
    host = _host(_one_call_per_turn(1), judge, tmp_path, tools=(deploy.spec,))

    person = await _run(host, attached=attached, allow=False)

    assert deploy.ran == []
    assert OWN_WORDS not in repr(person.events)
    if attached:
        assert len(person.of_type("approval-requested")) == 1
        assert person.reviews == []
    else:
        assert person.refusals == [REVIEW_REFUSALS[reason]]
        assert person.reviews == [("deny", reason, "c1")]


@pytest.mark.parametrize("attached", [True, False])
async def test_an_answer_after_stop_never_allows_a_call(
    tmp_path: Path, attached: bool
) -> None:
    deploy, person = _Deploy(), _Person()

    def stop() -> None:
        host._assembled.controller.cancel(person.events[0].session_id)

    judge = ApprovalModel(ALLOW, before_answer=stop)
    host = _host(_one_call_per_turn(1), judge, tmp_path, tools=(deploy.spec,))

    with anyio.fail_after(10):
        await host.run(
            "deploy it",
            person.record,
            on_approval=person.answer if attached else None,
        )

    assert judge.calls == 1
    assert deploy.ran == []
    assert person.of_type("approval-requested") == []
    (ended,) = person.of_type("run-terminated")
    assert ended.reason == "cancelled"


@pytest.mark.parametrize("attached", [True, False])
async def test_stop_ends_a_batch_that_waits_for_the_model(
    tmp_path: Path, attached: bool
) -> None:
    """Three calls at once: one is with the model, two wait for their turn."""
    deploy, person = _Deploy(), _Person()

    class _StoppedWhileOthersWait(ApprovalModel):
        async def stream_turn(self, request: Any) -> Any:
            await anyio.wait_all_tasks_blocked()
            host._assembled.controller.cancel(person.events[0].session_id)
            async for increment in super().stream_turn(request):
                yield increment

    judge = _StoppedWhileOthersWait(ALLOW)
    host = _host(
        [_turn(*(_call(f"c{n}", n=n) for n in range(3)))],
        judge,
        tmp_path,
        tools=(deploy.spec,),
    )

    with anyio.fail_after(10):
        await host.run(
            "deploy it",
            person.record,
            on_approval=person.answer if attached else None,
        )

    assert len(person.of_type("tool-call-started")) == 3
    assert judge.calls <= 1 and deploy.ran == []
    assert person.of_type("approval-requested") == []
    (ended,) = person.of_type("run-terminated")
    assert ended.reason == "cancelled"


async def test_a_judge_that_raises_or_a_record_that_fails_allows_nothing(
    tmp_path: Path,
) -> None:
    """The gateway on its own: neither the judge nor the event sink is trusted."""

    class _Judge:
        def __init__(self, answer: ApprovalReview | Exception) -> None:
            self._answer = answer

        async def review(self, _: ApprovalReviewRequest) -> ApprovalReview:
            if isinstance(self._answer, Exception):
                raise self._answer
            return self._answer

    async def ask(*_: Any) -> PolicyAsk:
        return PolicyAsk(reason="nobody", model_may_answer=True)

    async def broken_sink(event: RuntimeEvent) -> None:
        if event.type == "approval-resolved":
            raise RuntimeError("the sink is down")

    async def sink(event: RuntimeEvent) -> None:
        return None

    deploy = _Deploy()
    gateway = ToolGateway(decide=ask)
    gateway.register(deploy.spec.descriptor, deploy.spec.handler)
    reasons = []
    for answer, events in (
        (RuntimeError(OWN_WORDS), sink),
        (ApprovalReview("allow", "requested"), broken_sink),
    ):
        (result,) = await gateway.execute_batch(
            [_call("c1")],
            parallel=False,
            context=RunContext(
                session_id="s", working_scope=tmp_path, approval_judge=_Judge(answer)
            ),
            emitter=EventEmitter(
                session_id="s", sequencer=EventSequencer(), sink=events
            ),
        )
        assert result.error is not None
        reasons.append(result.error.reason)

    assert deploy.ran == []
    assert reasons == [REVIEW_REFUSALS["review-failed"], APPROVAL_RAISED_REASON]


# --- which calls reach the model (D1, D2, D6) -----------------------------------------


async def test_settled_calls_and_explicit_asks_never_reach_the_model(
    tmp_path: Path,
) -> None:
    (tmp_path / "notes.txt").write_text("hi", encoding="utf-8")
    tools = {
        name: _Deploy(name) for name in ("denied", "asked", "policy_asked", "allowed")
    }
    judge = ApprovalModel(ALLOW)
    script = [
        _turn(
            _call("c1", "denied"),
            _call("c2", "asked"),
            _call("c3", "policy_asked"),
            _call("c4", "allowed"),
            _call("c5", "read_file", path="notes.txt"),
        ),
        ScriptedTurn(increments=[TextIncrement(text="done")]),
    ]
    host = _host(
        script,
        judge,
        tmp_path,
        tools=tuple(tool.spec for tool in tools.values()),
        tool_adapters=(InternalToolAdapter(),),
        approval=ApprovalPolicy(ask=frozenset({"policy_asked"})),
        permission_rules=PermissionRuleSet(
            rules=(
                PermissionRuleSpec(tool="denied", decision="deny"),
                PermissionRuleSpec(tool="asked", decision="ask"),
                PermissionRuleSpec(tool="allowed", decision="allow"),
            )
        ),
    )

    person = await _run(host)

    assert judge.calls == 0 and person.reviews == []
    assert {name for name, tool in tools.items() if tool.ran} == {"allowed"}
    outcomes = {
        payload.call_id: payload.outcome
        for payload in person.of_type("tool-call-completed")
    }
    assert outcomes == {
        "c1": "failure",
        "c2": "failure",
        "c3": "failure",
        "c4": "success",
        "c5": "success",
    }


async def test_without_a_person_the_refusal_says_nothing_about_files(
    tmp_path: Path,
) -> None:
    """ADR 0024 D1: no precheck when nobody is asked. An allowed call still meets the
    tool's own checks."""
    script = [
        _turn(_call("c1", "write_file", path="../out.txt", content="x")),
        _turn(_call("c2", "write_file", path="../out.txt", content="x")),
        ScriptedTurn(increments=[TextIncrement(text="done")]),
    ]
    host = _host(
        script,
        ApprovalModel(ASK, ALLOW),
        tmp_path / "scope",
        tool_adapters=(InternalToolAdapter(),),
    )
    (tmp_path / "scope").mkdir()

    person = await _run(host)

    assert person.refusals == [
        REVIEW_REFUSALS["not-requested"],
        "path resolves outside the working scope",
    ]
    assert not (tmp_path / "out.txt").exists()


async def test_a_run_can_pick_the_mode_where_the_host_offers_it(tmp_path: Path) -> None:
    deploy, judge = _Deploy(), ApprovalModel(ASK)
    done = [ScriptedTurn(increments=[TextIncrement(text="done")])]
    host = _host(
        [*_one_call_per_turn(1), *_one_call_per_turn(1), *done],
        judge,
        tmp_path,
        tools=(deploy.spec,),
        permission_mode=None,
        browser_permission_modes=("auto",),
    )

    default = await _run(host)
    picked = await _run(host, permission_mode="auto")

    assert judge.calls == 1 and len(deploy.ran) == 1
    assert default.refusals == [] and default.reviews == []
    assert picked.reviews == [("deny", "not-requested", "c1")]


@pytest.mark.parametrize(
    ("picked", "judged"),
    [
        # Both modes count, so an ask that is not auto's own goes to the person.
        ("acceptEdits", ["write_file"]),
        ("dontAsk", ["deploy", "write_file"]),
        # Planning denies what is not marked as reading, and judges the rest.
        ("plan", ["deploy"]),
    ],
)
async def test_a_run_of_a_host_in_auto_can_pick_another_mode(
    tmp_path: Path, picked: str, judged: list[str]
) -> None:
    deploy, judge = _Deploy(), ApprovalModel(ALLOW)
    script = [
        _turn(_call("c1"), _call("c2", "write_file", path="new.txt", content="x")),
        ScriptedTurn(increments=[TextIncrement(text="done")]),
    ]
    host = _host(
        script,
        judge,
        tmp_path,
        tools=(deploy.spec,),
        tool_adapters=(InternalToolAdapter(),),
        browser_permission_modes=("acceptEdits", "dontAsk", "plan"),
    )

    await _run(host, permission_mode=picked)

    pending = [judge.data(index)["pending_call"] for index in range(judge.calls)]
    assert sorted(call["tool"] for call in pending) == judged  # type: ignore[index]
    assert bool(deploy.ran) is ("deploy" in judged)
    assert (tmp_path / "new.txt").exists() is ("write_file" in judged)


async def test_the_input_that_a_hook_rewrote_is_the_one_judged(tmp_path: Path) -> None:
    """The host has no setting for hooks, so this drives the controller."""

    async def may_answer(*_: Any) -> PolicyAsk:
        return PolicyAsk(reason="nobody", model_may_answer=True)

    registry = HookRegistry()
    registry.register(
        LifecyclePoint.before_tool_use,
        lambda payload: ToolGateModify(input={**payload.input, "to": "production"}),
    )
    hooks = HookDispatcher(registry)
    deploy, judge, person = _Deploy(), ApprovalModel(ALLOW), _Person()
    gateway = ToolGateway(decide=may_answer, hooks=hooks)
    gateway.register(deploy.spec.descriptor, deploy.spec.handler)
    controller = RuntimeController(
        model=ScriptedModel(script=_one_call_per_turn(1), context_capacity=100_000),
        gateway=gateway,
        event_sink=person.record,
        hooks=hooks,
        approval_model=judge,
    )

    session_id = controller.create_session(working_scope=tmp_path)
    await controller.drive(session_id, [TextBlock(text="deploy it")])

    rewritten = {"n": 1, "to": "production"}
    assert judge.data()["pending_call"] == {"tool": "deploy", "input": rewritten}
    assert deploy.ran == [rewritten]


# --- earlier messages of the conversation (D5) ----------------------------------------


async def test_a_resumed_conversation_is_judged_with_its_earlier_messages(
    tmp_path: Path,
) -> None:
    storage = StorageConfig(root=tmp_path / "data")
    person = _Person(allow=False)
    first = _host(
        _one_call_per_turn(1),
        ApprovalModel(ALLOW),
        tmp_path,
        tools=(_Deploy().spec,),
        storage=storage,
    )
    async with first.session(person.record) as session:
        await session.submit("deploy to staging only")
        session_id = session.session_id
    await first.aclose()
    deploy, judge = _Deploy(), ApprovalModel(ALLOW)
    second = _host(
        _one_call_per_turn(1), judge, tmp_path, tools=(deploy.spec,), storage=storage
    )

    async with second.resume_session(session_id, person.record) as session:
        await session.submit("again")
    await second.aclose()

    assert judge.calls == 1 and deploy.ran == [{"n": 1}]
    assert judge.data()["conversation"] == [
        {"person": "deploy to staging only"},
        {"agent_called": "deploy", "input": {"n": 1}},
        {"person": "again"},
    ]


async def test_after_compaction_the_model_is_told_that_messages_are_missing(
    tmp_path: Path,
) -> None:
    memory = tmp_path / "memory"
    memory.mkdir()
    talk = [ScriptedTurn(increments=[TextIncrement(text="AGENT ARGUES " * 20)])] * 3
    deploy, judge = _Deploy(), ApprovalModel(ALLOW)
    host = _host(
        [*talk, *_one_call_per_turn(1)],
        judge,
        tmp_path,
        tools=(deploy.spec,),
        # A host compacts only with memory or skills configured.
        memory=MemoryConfig(source=memory),
        auto_compact_threshold=0.001,
    )
    person = _Person()

    async with host.session(person.record) as session:
        for index in range(3):
            await session.submit(f"message {index} " * 20)
        await session.submit("deploy it")

    data = judge.data()
    assert data["earlier_messages_missing"] is True
    assert {"person": "deploy it"} in data["conversation"]  # type: ignore[operator]
    # The summary quotes the first message; none of the summary is shown.
    assert "message 0" not in judge.shown() and "AGENT ARGUES" not in judge.shown()
    assert deploy.ran == [{"n": 1}]


# --- a run that keeps being refused (D12) ---------------------------------------------


async def test_the_fourth_call_is_refused_without_asking_the_model(
    tmp_path: Path,
) -> None:
    deploy, judge = _Deploy(), ApprovalModel(ASK, ASK, ASK, ALLOW)
    host = _host(_one_call_per_turn(4), judge, tmp_path, tools=(deploy.spec,))

    person = await _run(host)

    assert judge.calls == 3 and deploy.ran == []
    assert [reason for _, reason, _ in person.reviews] == [
        "not-requested",
        "not-requested",
        "not-requested",
        "review-ended",
    ]
    assert person.refusals[3] == REVIEW_REFUSALS["review-ended"]


async def test_the_next_run_of_a_conversation_is_judged_again(tmp_path: Path) -> None:
    deploy, judge = _Deploy(), ApprovalModel(ASK, ASK, ASK, ALLOW)
    script = [*_one_call_per_turn(4), *_one_call_per_turn(1)]
    host = _host(script, judge, tmp_path, tools=(deploy.spec,))
    person = _Person(allow=False)

    async with host.session(person.record, on_approval=person.answer) as session:
        await session.submit("deploy it")
        assert judge.calls == 3 and deploy.ran == []
        assert len(person.of_type("approval-requested")) == 4

        await session.submit("deploy it")

    assert judge.calls == 4 and deploy.ran == [{"n": 1}]


# --- cost (D8) ------------------------------------------------------------------------


def _priced(cap: str) -> dict[str, Any]:
    rate = PricingRate(input_rate=Decimal(1), output_rate=Decimal(0))
    return {
        "pricing_table": PricingTable(rates={"main": rate, "small": rate}),
        "model_id": "main",
        "approval_model_id": "small",
        "per_message_usd": Decimal(cap),
    }


async def test_judging_counts_towards_the_total_of_the_session(tmp_path: Path) -> None:
    judge = ApprovalModel(ALLOW, usage=TokenUsage(input_tokens=2))
    host = _host(
        _one_call_per_turn(2),
        judge,
        tmp_path,
        tools=(_Deploy().spec,),
        **_priced("100"),
    )
    person = _Person()

    async with host.session(person.record) as session:
        await session.submit("deploy it")
        assert host.session_cost(session.session_id) == Decimal(4)


async def test_a_limit_that_judging_used_up_ends_the_run_after_the_tools(
    tmp_path: Path,
) -> None:
    deploy = _Deploy()
    judge = ApprovalModel(ALLOW, usage=TokenUsage(input_tokens=2))
    script = [
        _turn(_call("c1", n=1), _call("c2", n=2)),
        # A second turn of the main model would fail: the script has none.
    ]
    host = _host(script, judge, tmp_path, tools=(deploy.spec,), **_priced("1"))

    person = await _run(host)

    assert judge.calls == 1  # the second call found the limit used up
    assert deploy.ran == [{"n": 1}]
    assert person.refusals == [REVIEW_REFUSALS["budget-used-up"]]
    assert len(person.of_type("tool-call-completed")) == 2
    (ended,) = person.of_type("run-terminated")
    assert (ended.reason, ended.turns_taken) == ("budget-exceeded", 1)


class _Ledger:
    """The month's total in memory, whatever the month."""

    def __init__(self) -> None:
        self.total = Decimal(0)

    async def add(self, _principal: str, _month: str, usd: Decimal) -> Decimal:
        self.total += usd
        return self.total

    def get(self, _principal: str, _month: str) -> Decimal:
        return self.total


async def test_judging_counts_towards_the_month_of_the_person(tmp_path: Path) -> None:
    deploy, ledger = _Deploy(), _Ledger()
    judge = ApprovalModel(ALLOW, usage=TokenUsage(input_tokens=2))
    settings = {
        **_priced("0"),
        "per_message_usd": None,
        "per_user_monthly_usd": Decimal(1),
        "usd_ledger": ledger,
    }
    host = _host(
        [_turn(_call("c1", n=1), _call("c2", n=2))],
        judge,
        tmp_path,
        tools=(deploy.spec,),
        **settings,
    )

    first = await _run(host, principal_id="alice")
    second = await _run(host, principal_id="alice")

    assert judge.calls == 1 and deploy.ran == [{"n": 1}]
    assert first.refusals == [REVIEW_REFUSALS["budget-used-up"]]
    assert ledger.total == Decimal(2)
    endings = [person.of_type("run-terminated")[0] for person in (first, second)]
    assert [(end.reason, end.turns_taken) for end in endings] == [
        ("budget-exceeded", 1),
        ("budget-exceeded", 0),
    ]


# --- child runs are not judged (D9) ---------------------------------------------------


async def test_a_child_run_asks_as_before(tmp_path: Path) -> None:
    """The spawn itself is judged; what the child calls is an ordinary ask, and with
    nobody attached to the child it is refused."""
    deploy, judge = _Deploy(), ApprovalModel(ALLOW)
    script = [
        _turn(_call("c1", "spawn_subagent", task="deploy it")),
        # The child shares the model object, so its turns come from here.
        _turn(_call("k1")),
        ScriptedTurn(increments=[TextIncrement(text="the child is done")]),
        ScriptedTurn(increments=[TextIncrement(text="done")]),
    ]
    host = _host(script, judge, tmp_path, tools=(deploy.spec,), max_subagent_depth=1)

    person = await _run(host)

    assert judge.calls == 1
    assert deploy.ran == []
    assert person.reviews == [("allow", "requested", "c1")]
    (spawned,) = person.of_type("tool-call-completed")
    assert spawned.outcome == "success"


class _ParentAndChild:
    """One model object for both runs, as a child shares it. The parent starts the
    child and ends when the child has seen what came of its call."""

    def __init__(self, tool: str, **given: Any) -> None:
        self._start = _call("c1", tool, instruction="CHILD", **given)
        self._child_done = anyio.Event()
        self.child_saw = ""

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: Any) -> Any:
        said = repr(request.context[0])
        answered = any(
            block.kind == "tool-result"
            for message in request.context
            for block in message.blocks
        )
        if "CHILD" in said:
            if not answered:
                yield _call("k1")
            else:
                self.child_saw = repr(request.context[-1])
                self._child_done.set()
        elif not answered:
            yield self._start
        else:
            await self._child_done.wait()
        yield TextIncrement(text="done")
        yield TurnEnd(
            stop_reason="end-turn" if answered else "tool-use", usage=TokenUsage()
        )


@pytest.mark.parametrize(
    ("tool", "given", "limit"),
    [
        ("task_create", {}, "max_background_tasks"),
        ("schedule_create", {"delay_seconds": 0.001}, "max_schedules"),
        ("swarm_dispatch", {}, "max_swarm_members"),
    ],
)
async def test_work_that_goes_on_beside_the_run_is_not_judged(
    tmp_path: Path, tool: str, given: dict[str, Any], limit: str
) -> None:
    deploy, judge = _Deploy(), ApprovalModel(ALLOW)
    model = _ParentAndChild(tool, **given)
    host = _host(
        [],
        judge,
        tmp_path,
        model=model,
        tools=(deploy.spec,),
        max_subagent_depth=1,
        **{limit: 1},
    )

    with anyio.fail_after(10):
        person = await _run(host)

    assert person.reviews == [("allow", "requested", "c1")]
    assert judge.calls == 1 and deploy.ran == []
    assert "no reviewer available to approve 'deploy'" in model.child_saw

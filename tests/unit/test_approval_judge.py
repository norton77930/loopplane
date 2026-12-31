"""Unit tests for the approval model of ``permission_mode="auto"`` (ADR 0032): what
it is shown (D5), how its answer is read (D3, D4), its cost (D8), and when a run
stops being judged (D12).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from decimal import Decimal
from typing import Any, get_args

import anyio
import pytest

from loopplane.approval.escalation import REVIEW_REFUSALS
from loopplane.budget import BudgetChecker, UsdBudgetCaps
from loopplane.context import (
    ApprovalReview,
    ApprovalReviewReason,
    ApprovalReviewRequest,
)
from loopplane.events import EventSequencer, RuntimeEvent, envelope
from loopplane.events.emitter import EventEmitter
from loopplane.loop import SessionHistory
from loopplane.loop.approval_judge import (
    MAX_REFUSED_IN_A_ROW,
    MAX_REFUSED_IN_A_RUN,
    MAX_REQUEST_CHARS,
    ApprovalModelJudge,
)
from loopplane.model import (
    ContentBlock,
    ContextOverflowError,
    ImageBlock,
    ModelIncrement,
    ModelRequest,
    ReasoningIncrement,
    SummaryDigest,
    SummaryMarkerBlock,
    TextBlock,
    TextIncrement,
    TokenUsage,
    ToolCallBlock,
    ToolCallRequest,
    ToolResultBlock,
    TurnEnd,
)
from loopplane.pricing import PricingRate, PricingTable
from tests.auto_mode_helpers import ALLOW, ASK, OWN_WORDS, ApprovalModel, verdict

pytestmark = pytest.mark.anyio

_ONE_TOKEN = TokenUsage(input_tokens=1)


def _tool_call(call_id: str, tool: str = "deploy", **given: Any) -> ToolCallBlock:
    return ToolCallBlock(call_id=call_id, tool_name=tool, input=given)


def _said(text: str) -> tuple[str, list[ContentBlock]]:
    return ("user", [TextBlock(text=text)])


class _Run:
    """A judge over a real history, with the diagnostics it gave."""

    def __init__(self, model: Any, **options: Any) -> None:
        self.model = model
        self.events: list[RuntimeEvent] = []
        self.history = SessionHistory()
        self.cancellation = anyio.Event()
        self.judge = ApprovalModelJudge(
            model=model,
            history=self.history,
            emitter=EventEmitter(
                session_id="s", sequencer=EventSequencer(), sink=self._record
            ),
            cancellation=self.cancellation,
            **options,
        )

    async def _record(self, event: RuntimeEvent) -> None:
        self.events.append(event)

    async def happened(self, *entries: tuple[Any, Sequence[ContentBlock]]) -> None:
        for role, blocks in entries:
            await self.history.append(role, blocks)

    async def review(
        self, call_id: str = "c1", tool: str = "deploy", **given: Any
    ) -> ApprovalReview:
        return await self.judge.review(
            ApprovalReviewRequest(call_id=call_id, tool_name=tool, tool_input=given)
        )

    @property
    def warnings(self) -> list[tuple[str, str]]:
        return [
            (event.payload.category, event.payload.message)
            for event in self.events
            if event.type == "diagnostic"
        ]


# --- what the model is shown (D5) -----------------------------------------------------


async def test_it_sees_the_person_and_the_calls_but_no_text_of_agent_or_tool() -> None:
    model = ApprovalModel()
    run = _Run(model, facts=("example.com is ours",))
    await run.happened(
        _said("deploy to example.com"),
        (
            "assistant",
            [
                TextBlock(text="AGENT ARGUES"),
                _tool_call("c1", "read_file", path="notes.txt"),
            ],
        ),
        (
            "user",
            [
                ToolResultBlock(
                    call_id="c1",
                    outcome="success",
                    outputs=[TextBlock(text="FROM OUTSIDE")],
                )
            ],
        ),
        _said("yes, go on"),
        ("assistant", [_tool_call("c2", to="example.com"), _tool_call("c3", "later")]),
    )

    review = await run.review("c2", to="example.com")

    assert review == ApprovalReview("allow", "requested")
    assert model.data() == {
        "conversation": [
            {"person": "deploy to example.com"},
            {"agent_called": "read_file", "input": {"path": "notes.txt"}},
            {"person": "yes, go on"},
        ],
        "pending_call": {"tool": "deploy", "input": {"to": "example.com"}},
    }
    shown = model.shown()
    assert "AGENT ARGUES" not in shown and "FROM OUTSIDE" not in shown
    assert "example.com is ours" in shown
    assert "untrusted" in shown
    assert model.requests[0].tools == []
    assert model.requests[0].output_schema is None


async def test_the_input_that_will_run_is_the_one_shown() -> None:
    """A before-tool hook may have changed it since the model asked for it."""
    model = ApprovalModel()
    run = _Run(model)
    await run.happened(_said("hi"), ("assistant", [_tool_call("c1", to="old")]))

    await run.review("c1", to="new")

    assert model.data()["pending_call"] == {"tool": "deploy", "input": {"to": "new"}}
    assert "old" not in json.dumps(model.data())


async def test_a_repeated_call_id_does_not_hide_the_calls_between() -> None:
    model = ApprovalModel()
    run = _Run(model)
    await run.happened(
        _said("hi"),
        ("assistant", [_tool_call("c1", "first")]),
        ("assistant", [_tool_call("c2", "second")]),
        ("assistant", [_tool_call("c1")]),
    )

    await run.review("c1")

    assert model.data()["conversation"] == [
        {"person": "hi"},
        {"agent_called": "first", "input": {}},
        {"agent_called": "second", "input": {}},
    ]


async def test_it_is_told_what_is_missing() -> None:
    model = ApprovalModel()
    run = _Run(model)
    digest = SummaryDigest(turn_count=2, tool_names=["echo"], excerpts=["A SUMMARY"])
    await run.happened(
        ("user", [SummaryMarkerBlock(digest=digest)]),
        (
            "user",
            [ImageBlock(media="aGk=", format="image/png"), TextBlock(text="look")],
        ),
    )

    await run.review()

    assert model.data()["conversation"] == [
        {"person": "look", "attachments_not_shown": ["image"]}
    ]
    assert model.data()["earlier_messages_missing"] is True
    assert "A SUMMARY" not in model.shown() and "aGk=" not in model.shown()


async def test_older_calls_give_way_and_are_counted() -> None:
    model = ApprovalModel()
    run = _Run(model)
    size = MAX_REQUEST_CHARS // 4
    await run.happened(
        _said("first"),
        *[
            ("assistant", [_tool_call(f"c{index}", f"t{index}", text="x" * size)])
            for index in range(6)
        ],
        _said("second"),
    )

    await run.review("c9")

    conversation: Any = model.data()["conversation"]
    kept = [item["agent_called"] for item in conversation if "agent_called" in item]
    assert kept and kept == ["t3", "t4", "t5"][-len(kept) :]
    assert model.data()["earlier_calls_not_shown"] == 6 - len(kept)
    assert [item["person"] for item in conversation if "person" in item] == [
        "first",
        "second",
    ]
    assert len(model.shown()) <= MAX_REQUEST_CHARS


@pytest.mark.parametrize("where", ["the call", "the person", "a small model"])
async def test_what_cannot_be_shown_in_full_goes_to_the_person(where: str) -> None:
    model = ApprovalModel(context_capacity=10 if where == "a small model" else 100_000)
    run = _Run(model)
    too_long = "x" * MAX_REQUEST_CHARS
    await run.happened(_said(too_long if where == "the person" else "hi"))

    review = await run.review(text=too_long if where == "the call" else "short")

    assert review == ApprovalReview("ask", "input-too-large")
    assert model.calls == 0


async def test_an_input_that_is_not_json_goes_to_the_person() -> None:
    model = ApprovalModel()

    review = await _Run(model).review(value=object())

    assert review.decision == "ask" and model.calls == 0


# --- reading the answer (D3, D4) ------------------------------------------------------


@pytest.mark.parametrize(
    ("decision", "reason"),
    [
        ("allow", "requested"),
        ("allow", "low-risk"),
        ("ask", "not-requested"),
        ("ask", "destructive"),
        ("ask", "exposes-data"),
        ("ask", "unclear"),
    ],
)
async def test_an_answer_from_the_list_counts(decision: Any, reason: Any) -> None:
    run = _Run(ApprovalModel(f"\n{verdict(decision, reason)}\n"))

    assert await run.review() == ApprovalReview(decision, reason)
    assert run.warnings == []


_UNREADABLE = [
    "",
    "allow",
    f"```json\n{ALLOW}\n```",
    f"{ALLOW} {OWN_WORDS}",
    f"{ALLOW}{ASK}",
    f"[{ALLOW}]",
    '{"decision": "allow"}',
    '{"decision": "ask", "decision": "allow", "reason": "requested"}',
    json.dumps({"decision": "allow", "reason": "requested", "note": OWN_WORDS}),
    verdict("allow", OWN_WORDS),
    verdict("allow", "not-requested"),
    verdict("ask", "requested"),
    verdict("ask", "review-ended"),
    verdict("deny", "destructive"),
    json.dumps({"decision": True, "reason": "requested"}),
    json.dumps({"decision": ["allow"], "reason": ["requested"]}),
    ALLOW + " " * 5_000,
    "[" * 900,
]


@pytest.mark.parametrize("answer", _UNREADABLE, ids=range(len(_UNREADABLE)))
async def test_any_other_answer_goes_to_the_person(answer: str) -> None:
    run = _Run(ApprovalModel(answer))

    assert await run.review() == ApprovalReview("ask", "answer-unreadable")
    ((category, message),) = run.warnings
    assert category == "approval"
    assert OWN_WORDS not in message


class _Parts:
    """A model that sends exactly these parts."""

    def __init__(self, *parts: ModelIncrement) -> None:
        self._parts = parts

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        for part in self._parts:
            yield part


_END = TurnEnd(stop_reason="end-turn", usage=_ONE_TOKEN)


@pytest.mark.parametrize(
    "parts",
    [
        (TextIncrement(text=ALLOW),),
        (
            TextIncrement(text=ALLOW),
            TurnEnd(stop_reason="x", usage=_ONE_TOKEN, finish="output-limit"),
        ),
        (
            TextIncrement(text=ALLOW),
            ToolCallRequest(call_id="x", tool_name="deploy", input={}),
            _END,
        ),
        (ReasoningIncrement(text=ALLOW), _END),
        (_END, TextIncrement(text=ALLOW)),
    ],
    ids=["no end", "cut off", "a tool call", "only reasoning", "text after the end"],
)
async def test_an_answer_that_is_not_one_whole_text_goes_to_the_person(
    parts: tuple[ModelIncrement, ...],
) -> None:
    review = await _Run(_Parts(*parts)).review()

    assert review == ApprovalReview("ask", "answer-unreadable")


async def test_reasoning_beside_the_answer_is_not_part_of_it() -> None:
    model = _Parts(ReasoningIncrement(text="hm"), TextIncrement(text=ALLOW), _END)

    assert (await _Run(model).review()).decision == "allow"


@pytest.mark.parametrize(
    "failure", [RuntimeError(OWN_WORDS), ContextOverflowError("too long")]
)
async def test_an_error_goes_to_the_person(failure: Exception) -> None:
    run = _Run(ApprovalModel(failure))

    assert await run.review() == ApprovalReview("ask", "review-failed")
    ((_, message),) = run.warnings
    assert OWN_WORDS not in message


async def test_an_answer_after_the_time_limit_goes_to_the_person() -> None:
    model = ApprovalModel(ALLOW, hang_after_answer=True)
    run = _Run(model, timeout_seconds=0.05)

    assert await run.review() == ApprovalReview("ask", "review-timed-out")
    assert len(run.warnings) == 1


async def test_after_stop_the_model_is_not_asked() -> None:
    model = ApprovalModel()
    run = _Run(model)
    run.cancellation.set()

    assert await run.review() == ApprovalReview("ask", "run-stopped")
    assert model.calls == 0


async def test_an_answer_that_comes_with_stop_allows_nothing() -> None:
    model = ApprovalModel(ALLOW)
    run = _Run(model)
    model._before_answer = run.cancellation.set

    assert await run.review() == ApprovalReview("ask", "run-stopped")
    assert model.calls == 1 and run.warnings == []


async def test_stop_ends_the_wait_for_an_answer() -> None:
    model = ApprovalModel(ALLOW, hang_after_answer=True)
    run = _Run(model)
    reviews: list[ApprovalReview] = []

    async def judge() -> None:
        reviews.append(await run.review())

    with anyio.fail_after(10):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(judge)
            while model.calls == 0:
                await anyio.lowlevel.checkpoint()
            run.cancellation.set()

    assert reviews == [ApprovalReview("ask", "run-stopped")]


# --- when a run stops being judged (D12) ----------------------------------------------


def test_the_numbers_are_the_ones_of_the_decision() -> None:
    assert (MAX_REFUSED_IN_A_ROW, MAX_REFUSED_IN_A_RUN) == (3, 20)


@pytest.mark.parametrize("answer", [ASK, "unreadable", RuntimeError("down")])
async def test_the_third_call_in_a_row_ends_the_judging(
    answer: str | Exception,
) -> None:
    model = ApprovalModel(answer)
    run = _Run(model)

    reasons = [(await run.review()).reason for _ in range(5)]

    assert model.calls == 3
    assert "review-ended" not in reasons[:3]
    assert reasons[3:] == ["review-ended", "review-ended"]


async def test_an_allowed_call_ends_the_row_but_not_the_total() -> None:
    answers = [ASK, ASK, ALLOW] * 10
    model = ApprovalModel(*answers)
    run = _Run(model)

    reasons = [(await run.review()).reason for _ in range(40)]

    # The twentieth refusal is the second one of the tenth round.
    assert reasons.index("review-ended") == 29
    assert reasons.count("not-requested") == 20
    assert set(reasons[29:]) == {"review-ended"}
    assert model.calls == 29


async def test_calls_that_run_at_the_same_time_are_counted_one_by_one() -> None:
    model = ApprovalModel(ASK)
    run = _Run(model)

    async with anyio.create_task_group() as tasks:
        for _ in range(8):
            tasks.start_soon(run.review)

    assert model.calls == 3


async def test_only_an_asked_model_counts() -> None:
    model = ApprovalModel(ALLOW)
    run = _Run(model)

    for _ in range(4):
        too_large = await run.review(text="x" * MAX_REQUEST_CHARS)
        assert too_large.reason == "input-too-large"

    assert (await run.review()).decision == "allow"


# --- cost (D8) ------------------------------------------------------------------------


def _checker(cap: str = "10") -> BudgetChecker:
    rate = PricingRate(input_rate=Decimal(1), output_rate=Decimal(1))
    return BudgetChecker(
        caps=UsdBudgetCaps(per_session_usd=Decimal(cap)),
        pricing=PricingTable(rates={"small": rate}),
        model_id="main",
    )


@pytest.mark.parametrize(
    "model",
    [
        ApprovalModel(ALLOW, usage=_ONE_TOKEN),
        ApprovalModel("unreadable", usage=_ONE_TOKEN),
        ApprovalModel(ALLOW, usage=_ONE_TOKEN, hang_after_answer=True),
    ],
    ids=["allowed", "unreadable", "timed out after the answer"],
)
async def test_every_answer_costs(model: ApprovalModel) -> None:
    checker = _checker()
    run = _Run(model, budget_checker=checker, model_id="small", timeout_seconds=0.5)

    await run.review()

    assert checker.session_spent == Decimal(1)


async def test_a_used_up_limit_stops_the_judging() -> None:
    model = ApprovalModel(ALLOW, usage=TokenUsage(input_tokens=2))
    run = _Run(model, budget_checker=_checker("1"), model_id="small")

    first = await run.review()
    second = await run.review()

    assert first.decision == "allow"
    assert second == ApprovalReview("ask", "budget-used-up")
    assert model.calls == 1


@pytest.mark.parametrize("model_id", [None, "unknown"])
async def test_a_model_without_a_price_warns(model_id: str | None) -> None:
    checker = _checker()
    checker.model_id = "small"  # the main model has a price; the judge must not use it
    run = _Run(
        ApprovalModel(ALLOW, usage=_ONE_TOKEN),
        budget_checker=checker,
        model_id=model_id,
    )

    assert (await run.review()).decision == "allow"
    assert checker.session_spent == Decimal(0)
    ((category, message),) = run.warnings
    assert category == "budget" and "approval model" in message


# --- the fixed list (D7, D11) ---------------------------------------------------------


def test_the_event_and_the_context_know_the_same_reasons() -> None:
    reasons = set(get_args(ApprovalReviewReason))

    assert reasons == set(get_args(envelope.ApprovalReviewReason))
    assert set(REVIEW_REFUSALS) == reasons - {"requested", "low-risk"}


def test_a_refusal_gives_no_advice_on_how_to_pass() -> None:
    for sentence in REVIEW_REFUSALS.values():
        assert sentence.startswith("not allowed: ")
        assert "retry" not in sentence and "instead" not in sentence

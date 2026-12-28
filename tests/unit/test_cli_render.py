"""Unit tests for the CLI event renderer (T002; FR-004, FR-009)."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from typing import get_args

import pytest

from loopplane.cli import EventRenderer
from loopplane.cli.render import _CAUSE_SENTENCES
from loopplane.events import RunEndCause
from loopplane.events.envelope import (
    AssistantOutputIncrementEvent,
    AssistantOutputIncrementPayload,
    DiagnosticEvent,
    DiagnosticPayload,
    RunTerminatedEvent,
    RunTerminatedPayload,
    ToolCallCompletedEvent,
    ToolCallCompletedPayload,
    ToolCallStartedEvent,
    ToolCallStartedPayload,
)

pytestmark = pytest.mark.anyio

_T = datetime(2026, 1, 1, tzinfo=UTC)


async def test_renders_assistant_output_and_termination() -> None:
    out = io.StringIO()
    render = EventRenderer(out)
    await render(
        AssistantOutputIncrementEvent(
            session_id="s",
            sequence=1,
            occurred_at=_T,
            payload=AssistantOutputIncrementPayload(text="hello", turn_index=0),
        )
    )
    await render(
        RunTerminatedEvent(
            session_id="s",
            sequence=2,
            occurred_at=_T,
            payload=RunTerminatedPayload(reason="natural-completion", turns_taken=1),
        )
    )
    text = out.getvalue()
    assert "hello" in text
    assert "[run natural-completion, 1 turn(s)]" in text


async def test_a_compaction_is_a_line_of_its_own() -> None:
    out = io.StringIO()
    message = "compacted earlier messages: 23 messages became 5"
    await EventRenderer(out)(
        DiagnosticEvent(
            session_id="s",
            sequence=1,
            occurred_at=_T,
            payload=DiagnosticPayload(
                severity="info", category="compaction", message=message
            ),
        )
    )
    assert out.getvalue() == f"\n[info] {message}\n"


async def test_renders_tool_metadata_not_raw_input() -> None:
    out = io.StringIO()
    render = EventRenderer(out)
    await render(
        ToolCallStartedEvent(
            session_id="s",
            sequence=1,
            occurred_at=_T,
            payload=ToolCallStartedPayload(
                call_id="c1", tool_name="echo", input={"secret": "xyz"}
            ),
        )
    )
    await render(
        ToolCallCompletedEvent(
            session_id="s",
            sequence=2,
            occurred_at=_T,
            payload=ToolCallCompletedPayload(
                call_id="c1", outcome="success", duration_seconds=0.0
            ),
        )
    )
    text = out.getvalue()
    assert "echo" in text
    assert "success" in text
    assert "xyz" not in text  # raw tool input is never rendered


# --- 079: approval and question rendering (T016) -----------------------------


async def test_renders_an_approval_request_with_only_what_is_needed() -> None:
    from loopplane.events.envelope import (
        ApprovalRequestedEvent,
        ApprovalRequestedPayload,
    )

    out = io.StringIO()
    render = EventRenderer(out)
    await render(
        ApprovalRequestedEvent(
            session_id="s",
            sequence=1,
            occurred_at=_T,
            payload=ApprovalRequestedPayload(
                request_id="r1",
                call_id="c1",
                tool_name="write_file",
                input_summary="path='notes.txt', content='draft'",
            ),
        )
    )
    text = out.getvalue()
    assert "[approve] write_file" in text
    # The runtime's summary carries raw input values; the CLI shows the tool
    # name only (issue #67, case 4), the same locally and remotely.
    assert "notes.txt" not in text
    assert "draft" not in text
    assert "y/n/a/never" in text  # the answer legend is shown
    assert "r1" not in text  # the request id is machinery, not operator detail
    assert "c1" not in text


async def test_renders_a_question_with_its_options() -> None:
    from loopplane.events.envelope import (
        Question,
        QuestionAskedEvent,
        QuestionAskedPayload,
    )

    out = io.StringIO()
    render = EventRenderer(out)
    await render(
        QuestionAskedEvent(
            session_id="s",
            sequence=1,
            occurred_at=_T,
            payload=QuestionAskedPayload(
                request_id="r2",
                questions=[Question(text="which one?", options=["left", "right"])],
            ),
        )
    )
    text = out.getvalue()
    assert "[question] which one?" in text
    assert "- left" in text and "- right" in text
    assert "r2" not in text


async def test_the_first_approval_says_what_the_answers_cover() -> None:
    from loopplane.events.envelope import (
        ApprovalRequestedEvent,
        ApprovalRequestedPayload,
    )

    out = io.StringIO()
    render = EventRenderer(out)  # one renderer is one conversation
    request = ApprovalRequestedEvent(
        session_id="s",
        sequence=1,
        occurred_at=_T,
        payload=ApprovalRequestedPayload(
            request_id="r1",
            call_id="c1",
            tool_name="read_file",
            input_summary="",
        ),
    )
    await render(request)
    await render(request)
    assert out.getvalue() == (
        "\n[approve] read_file  [y/n/a/never]\n"
        "  y = yes, n = no, a = always, never = never;"
        " a and never last until this conversation ends\n"
        "\n[approve] read_file  [y/n/a/never]\n"
    )


@pytest.mark.parametrize(
    ("options", "below"),
    [
        ([], "  (type your answer and press Enter)\n"),
        (["left", "right"], "  - left\n  - right\n"),
    ],
)
async def test_a_question_without_options_says_to_type_an_answer(
    options: list[str], below: str
) -> None:
    from loopplane.events.envelope import (
        Question,
        QuestionAskedEvent,
        QuestionAskedPayload,
    )

    out = io.StringIO()
    await EventRenderer(out)(
        QuestionAskedEvent(
            session_id="s",
            sequence=1,
            occurred_at=_T,
            payload=QuestionAskedPayload(
                request_id="r2",
                questions=[Question(text="what name?", options=options)],
            ),
        )
    )
    assert out.getvalue() == f"\n[question] what name?\n{below}"


_SENTENCES = {
    "auth-rejected": "The model provider rejected the API key. "
    "Check the key and its permissions.",
    "model-not-found": "The model provider does not know this model. "
    "Check the model name.",
    "rate-limited": "The model provider is receiving too many requests. "
    "Wait a moment, then try again.",
    "provider-unavailable": "The model provider is busy or has a problem. "
    "Wait a moment, then try again.",
    "connection-failed": "The model provider could not be reached. "
    "Check the network connection, then try again.",
    "billing": "The model provider account has no credit or quota left. "
    "Check its billing, then try again.",
    "context-too-long": "The conversation is too long for this model. "
    "Start a new conversation or send a shorter message.",
    "output-limit": "The reply was cut off at the output limit. "
    "Ask the model to continue.",
    "declined": "The model declined to answer. Try rephrasing the request.",
    "prompt-blocked": "A hook blocked this message, so the model did not see it.",
}


async def _rendered_ending(**payload: object) -> str:
    out = io.StringIO()
    await EventRenderer(out)(
        RunTerminatedEvent(
            session_id="s",
            sequence=1,
            occurred_at=_T,
            payload=RunTerminatedPayload.model_validate(payload),
        )
    )
    return out.getvalue()


def test_the_sentences_cover_the_closed_list_of_causes() -> None:
    codes = set(get_args(RunEndCause))

    assert set(_CAUSE_SENTENCES) == codes
    assert set(_SENTENCES) == codes


@pytest.mark.parametrize("cause", list(_SENTENCES))
async def test_every_cause_has_a_sentence_on_its_own_line(cause: str) -> None:
    text = await _rendered_ending(
        reason="unrecoverable-error", turns_taken=0, cause=cause
    )

    assert text == (f"\n[run unrecoverable-error, 0 turn(s)]\n{_SENTENCES[cause]}\n")


async def test_the_turn_budget_has_a_sentence_without_a_cause() -> None:
    text = await _rendered_ending(reason="turn-budget-exhausted", turns_taken=2)

    assert text == (
        "\n[run turn-budget-exhausted, 2 turn(s)]\n"
        "The run used all the turns it was allowed. "
        "Send another message to carry on.\n"
    )


@pytest.mark.parametrize("cause", [None, "a-cause-from-the-future"])
async def test_no_known_cause_prints_no_sentence(cause: str | None) -> None:
    text = await _rendered_ending(
        reason="unrecoverable-error", turns_taken=0, cause=cause
    )

    assert text == "\n[run unrecoverable-error, 0 turn(s)]\n"

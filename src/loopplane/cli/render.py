"""Render a run from the normalized event stream to a terminal (spec FR-004,
FR-009; spec 079 FR-005).

``EventRenderer`` is an ``EventSink`` that writes only public-safe metadata and
assistant text — never raw tool input/output, a secret, a private path, or an
exception. Tool I/O stays inside the runtime; the CLI shows the tool name, the
outcome and, for a failure or a cut output, a fixed phrase of its own (issue #42).

Unit 079 adds two more renderable events: a permission request and an agent
question. Both carry only what an operator needs to decide — for an approval,
the tool's name; for a question, its text and options. Neither renders raw
tool input: the runtime's ``input_summary`` quotes input values, so it is not
shown either, locally or remotely (issue #67). The renderer only *shows* these;
answering them belongs to the interactive loop (``loopplane.cli.session``),
which is the component that holds the input source and the session handle.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TextIO

from loopplane.cli.tool_outcome import (
    Refusal,
    found_nothing,
    outcome_note,
    plan_not_approved,
    was_cancelled,
)
from loopplane.commands import CommandResult
from loopplane.events.envelope import (
    ApprovalRequestedEvent,
    ApprovalResolvedEvent,
    AssistantOutputIncrementEvent,
    DiagnosticEvent,
    QuestionAskedEvent,
    RunEndCause,
    RunTerminatedEvent,
    RunTerminatedPayload,
    RuntimeEvent,
    ToolCallCompletedEvent,
    ToolCallCompletedPayload,
    ToolCallStartedEvent,
)

APPROVAL_ANSWERS = "y/n/a/never"
"""The answer legend shown with every permission request."""

_APPROVAL_HELP = (
    "  y = yes, n = no, a = always, never = never;"
    " a and never last until this conversation ends"
)
_ANSWER_HINT = "  (type your answer and press Enter)"

_CAUSE_SENTENCES: dict[RunEndCause, str] = {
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
# Where the conversation can be compacted, say so.
_TOO_LONG_WITH_COMPACT = (
    "The conversation is too long for this model. "
    "Use /compact, or start a new conversation."
)
_TURNS_USED_UP = "The run used all the turns it was allowed."
_SEND_ANOTHER = "Send another message to carry on."


def command_reply(result: CommandResult, line: str) -> str:
    """What a conversation shows for the command ``line``.

    The shared registry only says that a command is unknown. The terminal adds
    what to do next, for the local and the remote conversation alike.
    """

    if result.kind != "unknown":
        return result.text
    name = line.strip()[1:].strip().split(" ", 1)[0].lower()
    if name in ("quit", "exit"):
        return f"{result.text} (type quit to leave, /help for the commands)"
    return f"{result.text} (/help lists the commands)"


class EventRenderer:
    """An ``EventSink`` writing metadata-safe terminal output to ``out``.

    ``can_compact`` says the caller accepts ``/compact``, which an ending for a
    too-long conversation then offers. ``carry_on`` is for a caller that takes no
    further message: given the session id, it says how to go on after the turns
    ran out. ``show_text=False`` leaves out the assistant text.
    """

    def __init__(
        self,
        out: TextIO,
        *,
        can_compact: bool = False,
        carry_on: Callable[[str], str] | None = None,
        show_text: bool = True,
    ) -> None:
        self._out = out
        self._can_compact = can_compact
        self._carry_on = carry_on
        self._show_text = show_text
        self._tool_names: dict[str, str] = {}
        self._asked: dict[str, str] = {}  # request id -> call id
        self._refused: dict[str, Refusal] = {}  # by call id
        self._text_stopped = False
        self._approval_help_shown = False  # once per conversation

    def stop_text(self) -> None:
        """Show no more assistant text: the operator interrupted this turn."""
        self._text_stopped = True

    def resume_text(self) -> None:
        self._text_stopped = False

    async def __call__(self, event: RuntimeEvent) -> None:
        if isinstance(event, AssistantOutputIncrementEvent):
            if self._show_text and not self._text_stopped:
                self._out.write(event.payload.text)
        elif isinstance(event, ToolCallStartedEvent):
            self._tool_names[event.payload.call_id] = event.payload.tool_name
            self._out.write(f"\n[tool {event.payload.tool_name}]")
        elif isinstance(event, ToolCallCompletedEvent):
            self._write_outcome(event.payload)
        elif isinstance(event, ApprovalRequestedEvent):
            request = event.payload
            self._asked[request.request_id] = request.call_id
            self._out.write(f"\n[approve] {request.tool_name}  [{APPROVAL_ANSWERS}]\n")
            if not self._approval_help_shown:
                self._approval_help_shown = True
                self._out.write(f"{_APPROVAL_HELP}\n")
        elif isinstance(event, ApprovalResolvedEvent):
            self._note_refusal(event)
        elif isinstance(event, QuestionAskedEvent):
            for question in event.payload.questions:
                self._out.write(f"\n[question] {question.text}\n")
                for option in question.options:
                    self._out.write(f"  - {option}\n")
                if not question.options:
                    self._out.write(f"{_ANSWER_HINT}\n")
        elif isinstance(event, RunTerminatedEvent):
            payload = event.payload
            self._out.write(
                f"\n[run {payload.reason}, {payload.turns_taken} turn(s)]\n"
            )
            sentence = self._ending_sentence(payload, event.session_id)
            if sentence is not None:
                self._out.write(f"{sentence}\n")
        elif isinstance(event, DiagnosticEvent):
            self._out.write(f"\n[{event.payload.severity}] {event.payload.message}\n")

    def _write_outcome(self, payload: ToolCallCompletedPayload) -> None:
        tool_name = self._tool_names.pop(payload.call_id, None)
        refusal = self._refused.pop(payload.call_id, None)
        # An interrupt answers a waiting permission request with a disconnect, and
        # ends the wait for the approval model.
        if was_cancelled(payload) or (
            self._text_stopped and refusal in ("disconnect", "model")
        ):
            self._out.write(" cancelled\n")
            return
        if plan_not_approved(payload, tool_name=tool_name):
            self._out.write(" not approved, still in plan mode\n")
            return
        if found_nothing(payload, tool_name=tool_name):
            self._out.write(" nothing found\n")
            return
        note = outcome_note(payload, tool_name=tool_name, refusal=refusal)
        self._out.write(f" {payload.outcome}{f': {note}' if note else ''}\n")

    def _note_refusal(self, event: ApprovalResolvedEvent) -> None:
        call_id = self._asked.pop(event.payload.request_id, None)
        source = event.payload.resolution_source
        if source == "model":
            # The approval model settled it, so no request came before (ADR 0032 D7).
            call_id = event.payload.call_id
        if call_id is None or event.payload.decision != "deny":
            return
        if source == "reviewer" or source == "disconnect" or source == "model":
            self._refused[call_id] = source

    def _ending_sentence(
        self, payload: RunTerminatedPayload, session_id: str
    ) -> str | None:
        if payload.cause is None:
            if payload.reason == "turn-budget-exhausted":
                advice = (
                    _SEND_ANOTHER
                    if self._carry_on is None
                    else self._carry_on(session_id)
                )
                return f"{_TURNS_USED_UP} {advice}"
            return None
        if payload.cause == "context-too-long" and self._can_compact:
            return _TOO_LONG_WITH_COMPACT
        return _CAUSE_SENTENCES[payload.cause]

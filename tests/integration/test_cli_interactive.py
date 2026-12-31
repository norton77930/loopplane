"""The terminal's interactive core (079 US1, US2, US3).

One conversation across turns, permission requests and questions answered from
the terminal, and an interrupt that stops a turn without ending the conversation.
"""

from __future__ import annotations

import io
import signal
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from loopplane.cli import chat_loop, resume_loop
from loopplane.cli.prompts import PROMPT
from loopplane.cli.session import INTERRUPTED_NOTICE
from loopplane.host import ApprovalPolicy, LoopPlaneHost, RuntimeConfig
from loopplane.model import (
    ScriptedModel,
    ScriptedTurn,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    TurnEnd,
)
from loopplane.pricing import PricingTable
from loopplane.tools.internal import InternalToolAdapter
from tests.cli_helpers import (
    asking_host,
    gated_host,
    interrupting_host,
    scripted_host,
    sigint_host,
)

pytestmark = pytest.mark.anyio


# --- US1: one continuing conversation ---------------------------------------


async def test_every_turn_belongs_to_one_conversation() -> None:
    host = scripted_host("first reply", "second reply")
    out = io.StringIO()
    await chat_loop(host, ["hello", "again", "quit"], out)
    text = out.getvalue()
    assert "first reply" in text
    assert "second reply" in text
    # One conversation, not one per turn: the host recorded a single session.
    assert len(host.list_sessions()) == 1


async def test_the_second_turn_carries_the_first_turns_context() -> None:
    host = scripted_host("noted", "recalled")
    out = io.StringIO()
    await chat_loop(
        host, ["my favourite colour is teal", "what did I say", "quit"], out
    )
    session_id = host.list_sessions()[0].session_id
    roles = [entry.role for entry in host.history_snapshot(session_id)]
    # Both user turns and both assistant replies live in the same history.
    assert roles.count("user") == 2
    assert roles.count("assistant") == 2


async def test_conversation_closes_cleanly_on_end_of_input() -> None:
    host = scripted_host("only reply")
    out = io.StringIO()
    await chat_loop(host, ["hi"], out)  # the iterable ends -> EOF
    assert "only reply" in out.getvalue()
    assert len(host.list_sessions()) == 1


async def test_resume_continues_the_stored_conversation(tmp_path: Path) -> None:
    store = tmp_path / "sessions"
    host = scripted_host("first", "second", store=store)
    out = io.StringIO()
    await chat_loop(host, ["hello", "quit"], out)
    session_id = host.list_sessions()[0].session_id
    await host.aclose()

    resumed = scripted_host("continued", store=store)
    resumed_out = io.StringIO()
    await resume_loop(resumed, session_id, ["and again", "quit"], resumed_out)
    assert "continued" in resumed_out.getvalue()
    # Same conversation, not a new one.
    assert [s.session_id for s in resumed.list_sessions()] == [session_id]
    await resumed.aclose()


async def test_resume_says_which_conversation_was_opened(tmp_path: Path) -> None:
    store = tmp_path / "sessions"
    host = scripted_host("first", store=store)
    await chat_loop(host, ["hello", "quit"], io.StringIO())
    session_id = host.list_sessions()[0].session_id
    await host.set_session_title(session_id, "tidy\x1b[2J the\nnotes")
    await host.aclose()

    resumed = scripted_host("continued", store=store)
    out = io.StringIO()
    await resume_loop(resumed, session_id, ["quit"], out)
    # A title cannot move the cursor or start a line of its own.
    assert out.getvalue() == f"[resumed {session_id}: tidy [2J the notes, 2 messages]\n"
    await resumed.aclose()


async def test_resume_of_a_conversation_without_a_name(tmp_path: Path) -> None:
    store = tmp_path / "sessions"
    host = scripted_host("first", store=store)
    await chat_loop(host, ["hello", "quit"], io.StringIO())
    session_id = host.list_sessions()[0].session_id
    await host.aclose()

    resumed = scripted_host("continued", store=store)
    out = io.StringIO()
    await resume_loop(resumed, session_id, ["quit"], out)
    assert out.getvalue() == f"[resumed {session_id}, 2 messages]\n"
    await resumed.aclose()


async def test_resume_without_a_store_raises_for_the_caller_to_render() -> None:
    host = scripted_host("unused")
    out = io.StringIO()
    with pytest.raises((KeyError, RuntimeError)):
        await resume_loop(host, "no-such-session", ["hello", "quit"], out)


@pytest.mark.parametrize(
    ("line", "answer"),
    [
        ("/quit", "/quit (type quit to leave, /help for the commands)"),
        ("/EXIT", "/EXIT (type quit to leave, /help for the commands)"),
        ("/xyz", "/xyz (/help lists the commands)"),
    ],
)
async def test_an_unknown_command_says_how_to_go_on(line: str, answer: str) -> None:
    out = io.StringIO()
    await chat_loop(scripted_host("unused"), [line, "quit"], out)
    assert out.getvalue() == f"unknown command: {answer}\n"


async def test_cost_of_a_model_without_a_price_does_not_read_as_free() -> None:
    host = LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(
                script=[
                    ScriptedTurn(
                        increments=[TextIncrement(text="hi")],
                        usage=TokenUsage(input_tokens=1000, output_tokens=1000),
                    )
                ],
                context_capacity=100_000,
            ),
            model_id="no-price",
            pricing_table=PricingTable(rates={}),
            per_session_usd=Decimal("1"),
        )
    )
    out = io.StringIO()
    await chat_loop(host, ["hello", "/cost", "quit"], out)
    assert "session: unknown, this model has no price\n" in out.getvalue()


# --- US2: approvals and questions --------------------------------------------


async def test_approval_is_rendered_safely_and_answered_from_the_next_line() -> None:
    host = gated_host()
    out = io.StringIO()
    await chat_loop(host, ["do it", "y", "quit"], out)
    text = out.getvalue()
    assert "[approve] gated" in text
    assert "the gated tool ran" not in text  # raw tool output is never rendered
    # The approval prompt lands between the tool's start and its outcome, which
    # is exactly when the runtime asks for it.
    assert "[tool gated]" in text
    assert "success" in text


async def test_denying_an_approval_stops_the_tool() -> None:
    host = gated_host()
    out = io.StringIO()
    await chat_loop(host, ["do it", "n", "quit"], out)
    text = out.getvalue()
    assert "[approve] gated" in text
    assert "failure" in text  # the denied call completes as a failure


async def test_session_scope_does_not_ask_again() -> None:
    host = gated_host(calls=2)
    out = io.StringIO()
    # "a" allows for the rest of the conversation, so the second turn's call
    # needs no answer line of its own.
    await chat_loop(host, ["first", "a", "second", "quit"], out)
    assert out.getvalue().count("[approve] gated") == 1


async def test_once_scope_asks_again_on_the_next_request() -> None:
    host = gated_host(calls=2)
    out = io.StringIO()
    await chat_loop(host, ["first", "y", "second", "y", "quit"], out)
    assert out.getvalue().count("[approve] gated") == 2


async def test_unrecognized_approval_answer_denies_once() -> None:
    host = gated_host()
    out = io.StringIO()
    await chat_loop(host, ["do it", "maybe", "quit"], out)
    assert "failure" in out.getvalue()


async def test_a_question_is_answered_from_the_next_line() -> None:
    host = asking_host()
    out = io.StringIO()
    await chat_loop(host, ["ask me", "teal", "quit"], out)
    text = out.getvalue()
    assert "[question] which colour?" in text
    assert "- teal" in text  # the options are shown
    assert "thanks" in text  # the turn continued after the answer


async def test_ending_with_a_request_pending_does_not_hang() -> None:
    host = gated_host()
    out = io.StringIO()
    # Input ends while the approval is pending: the handler sees end-of-input,
    # denies, and the run terminates rather than waiting forever.
    await chat_loop(host, ["do it"], out)
    assert "[approve] gated" in out.getvalue()
    assert "[run " in out.getvalue()


# --- US3: interrupting a running turn ----------------------------------------


async def test_interrupt_stops_the_turn_and_keeps_the_conversation() -> None:
    host = interrupting_host(then="still here")
    out = io.StringIO()
    await chat_loop(host, ["long one", "hello again", "quit"], out)
    text = out.getvalue()
    assert INTERRUPTED_NOTICE.strip() in text
    assert "still here" in text  # the next line ran in the same conversation
    assert len(host.list_sessions()) == 1


async def test_interrupt_before_the_turns_work_begins_is_also_caught() -> None:
    # A KeyboardInterrupt raised on the very first model call is the pre-turn
    # case FR-011 names; the mid-stream case is covered above by the same
    # scripted failure arriving after the run has started.
    host = interrupting_host(then="recovered")
    out = io.StringIO()
    await chat_loop(host, ["first", "second", "quit"], out)
    assert INTERRUPTED_NOTICE.strip() in out.getvalue()
    assert "recovered" in out.getvalue()


async def test_interrupt_while_an_approval_is_pending_leaves_nothing_waiting() -> None:
    host = gated_host()
    out = io.StringIO()

    def lines() -> object:
        yield "do it"
        raise KeyboardInterrupt

    await chat_loop(host, lines(), out)
    text = out.getvalue()
    assert "[approve] gated" in text
    assert INTERRUPTED_NOTICE.strip() in text


# --- US4: the new commands against a real host -------------------------------


async def test_new_commands_work_against_a_real_host() -> None:
    host = scripted_host("a reply")
    out = io.StringIO()
    await chat_loop(host, ["hello", "/help", "/sessions", "/history", "quit"], out)
    text = out.getvalue()
    assert "/permission" in text  # /help listed the real registry
    assert "commands:" in text
    session_id = host.list_sessions()[0].session_id
    assert session_id in text  # /sessions found the caller's own conversation
    assert "block(s)" in text  # /history rendered shape, not content


async def test_permission_command_reads_the_real_projection() -> None:
    host = scripted_host("a reply")
    out = io.StringIO()
    await chat_loop(host, ["hello", "/permission", "quit"], out)
    text = out.getvalue()
    assert "mode: " in text
    assert "plan available: " in text


async def test_history_command_never_renders_message_content() -> None:
    host = scripted_host("the assistant said something private")
    out = io.StringIO()
    await chat_loop(host, ["a secret of mine", "/history", "quit"], out)
    # The reply is streamed (that is the conversation), but /history's own
    # output is shape only — it must not repeat the user's line back.
    history_output = out.getvalue().split("block(s)")[0]
    assert "a secret of mine" not in history_output


# --- US3 remediation: a REAL Ctrl-C, not an injected KeyboardInterrupt --------


async def test_a_real_sigint_cancels_the_turn_and_keeps_the_conversation() -> None:
    """The interrupt path a terminal actually takes.

    A real Ctrl-C under `anyio.run` reaches the await as CancelledError, so the
    old `except KeyboardInterrupt` never fired outside tests. The conversation
    now installs its own handler, which asks the runtime to cancel.
    """

    host = sigint_host(then="still here")
    out = io.StringIO()
    await chat_loop(host, ["start something", "and again", "quit"], out)
    text = out.getvalue()
    assert INTERRUPTED_NOTICE.strip() in text
    # The conversation survived: the next line ran in the same session.
    assert "still here" in text
    assert len(host.list_sessions()) == 1


async def test_the_interrupt_watch_restores_the_previous_handler() -> None:
    import signal

    before = signal.getsignal(signal.SIGINT)
    await chat_loop(scripted_host("a reply"), ["hello", "quit"], io.StringIO())
    assert signal.getsignal(signal.SIGINT) is before


async def test_an_interrupt_does_not_leak_into_the_next_turn() -> None:
    """The regression that the first design shipped: cancelling after the turn
    had already ended armed a fresh signal and killed the following turn."""

    host = sigint_host(then="second turn ran")
    out = io.StringIO()
    await chat_loop(host, ["first", "second", "third", "quit"], out)
    text = out.getvalue()
    # Exactly one turn was cancelled — the interrupted one — and the two that
    # follow both ran to completion. The old design failed here: cancelling
    # after the turn was already over armed a fresh signal, so the NEXT turn
    # came back cancelled too.
    assert text.count(INTERRUPTED_NOTICE.strip()) == 1
    assert text.count("[run cancelled") == 1
    assert text.count("[run natural-completion") == 2


# --- #88: what the terminal shows once the operator has pressed Ctrl-C --------


class _LateModel:
    """Presses Ctrl-C in its first turn, then still sends text, as a provider does."""

    def __init__(self) -> None:
        self.turns = 0

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: object) -> AsyncIterator[object]:
        self.turns += 1
        if self.turns == 1:
            yield TextIncrement(text="early")
            signal.raise_signal(signal.SIGINT)
            yield TextIncrement(text="LATE")
        yield TextIncrement(text=f"reply {self.turns}")
        yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())


async def test_no_more_of_the_reply_is_shown_after_an_interrupt() -> None:
    out = io.StringIO()
    host = LoopPlaneHost(RuntimeConfig(model=_LateModel()))
    await chat_loop(host, ["one", "two", "quit"], out)
    text = out.getvalue()
    assert "early" in text
    assert "LATE" not in text
    assert "reply 1" not in text
    # The next turn is shown again.
    assert "reply 2" in text


def _press_ctrl_c() -> None:
    """SIGINT for the main thread, from another one."""
    if sys.platform == "win32":
        signal.raise_signal(signal.SIGINT)
    else:
        ident = threading.main_thread().ident
        assert ident is not None
        signal.pthread_kill(ident, signal.SIGINT)


def _wait_for(condition: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + 8
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    return condition()


class _ToolModel:
    """One call to a tool that needs permission, then a plain reply."""

    def __init__(self, tool: str, call_input: dict[str, object]) -> None:
        self._call = ToolCallRequest(call_id="c1", tool_name=tool, input=call_input)
        self.turns = 0

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: object) -> AsyncIterator[object]:
        self.turns += 1
        if self.turns == 1:
            yield self._call
            yield TurnEnd(stop_reason="tool-use", usage=TokenUsage())
            return
        yield TextIncrement(text="second turn ran")
        yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())


@pytest.mark.parametrize(
    ("tool", "call_input", "prompt"),
    [
        ("read_file", {"path": "x.txt"}, "[approve]"),
        ("ask_user", {"questions": [{"text": "which?"}]}, "[question]"),
    ],
)
async def test_an_interrupt_at_a_waiting_request_stops_the_turn(
    tool: str, call_input: dict[str, object], prompt: str
) -> None:
    """The operator has typed nothing, so only the interrupt can end the wait. The
    line typed afterwards is the next turn, not a late answer."""

    out = io.StringIO()
    typed = threading.Event()

    def lines() -> Iterator[str]:
        yield "go"
        typed.wait(20)
        yield "again"
        yield "quit"

    stopped_by_itself: list[bool] = []
    # The read that was waiting goes on, so its prompt is shown again.
    again = INTERRUPTED_NOTICE + PROMPT

    def operator() -> None:
        # A thread that only sleeps: nothing here may wake the event loop, which
        # is idle while it waits for the operator.
        _wait_for(lambda: prompt in out.getvalue())
        time.sleep(0.3)
        _press_ctrl_c()
        stopped_by_itself.append(_wait_for(lambda: again in out.getvalue()))
        typed.set()

    allow = frozenset({"ask_user"})
    host = LoopPlaneHost(
        RuntimeConfig(
            model=_ToolModel(tool, call_input),
            tool_adapters=(InternalToolAdapter(),),
            approval=ApprovalPolicy(allow=allow, default="ask"),
        )
    )
    thread = threading.Thread(target=operator)
    thread.start()
    await chat_loop(host, lines(), out)
    thread.join()

    text = out.getvalue()
    assert stopped_by_itself == [True]
    if tool == "read_file":
        assert " cancelled\n" in text
    assert "failure: nobody was there" not in text
    assert "second turn ran" in text

"""The CLI run core over the Host Application Interface (spec 017 FR-002,
FR-003; spec 079 US1-US3).

``run_once`` is the unchanged one-shot path behind ``loopplane run``.

``chat_loop`` and ``resume_loop`` are the interactive core. Both hold ONE
conversation open over the host's interactive seam, so every turn shares a
session instead of starting a new one; both answer a permission request and an
agent question from the same line source the turns come from; and both let an
interrupt cancel the running turn while leaving the conversation open for the
next one.

All three take a host, their input, and an output stream, so the whole CLI is
exercised with a scripted model and captured streams. The REPL in ``app`` is a
thin wrapper feeding real stdin lines in.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterable
from typing import TextIO

import anyio

from loopplane.cli.prompts import (
    PROMPT,
    DetachedLines,
    LineSource,
    interrupt_watch,
    parse_approval_answer,
    question_answer,
)
from loopplane.cli.render import EventRenderer, command_reply
from loopplane.commands import CommandContext, CommandRegistry, default_registry
from loopplane.events.envelope import (
    ApprovalRequestedPayload,
    DiagnosticEvent,
    QuestionAskedEvent,
    RuntimeEvent,
)
from loopplane.host import (
    ApprovalDecision,
    LoopPlaneHost,
    RunOutcome,
    Session,
)
from loopplane.model import TextBlock, ToolCallBlock

# The host's approval-handler shape, spelled out here rather than imported: the
# alias lives on a host module that is not part of the public surface.
_OnApproval = Callable[[ApprovalRequestedPayload], Awaitable[ApprovalDecision]]

# The CLI is a single local user with no principal auth; the command surface uses a
# fixed local principal id for caller-scoped reads (065).
_CLI_PRINCIPAL = "local"

INTERRUPTED_NOTICE = "\n[interrupted]\n"
"""Shown when an interrupt stops a turn; the conversation stays open."""


_NOT_ON_STDOUT = (
    "The answer does not match the schema, so it is not on standard output:"
)
_NOT_CHECKED = (
    "The answer was not checked against the schema, so it is not on standard output:"
)
_NO_ANSWER = "No answer came, so nothing is on standard output."


def _carry_on(durable: bool) -> Callable[[str], str]:
    """How to go on after a one-shot run used up its turns."""

    def advice(session_id: str) -> str:
        if durable:
            # The folder is not repeated: no private path goes into the output.
            resume = f"loopplane --store <the same folder> resume {session_id}"
            return f"Carry on with: {resume}"
        return (
            "Run it again with a larger --max-turns, "
            "or with --store so that it can be resumed."
        )

    return advice


async def run_once(
    host: LoopPlaneHost,
    prompt: str,
    out: TextIO,
    *,
    turn_budget: int | None = None,
    durable: bool = False,
) -> RunOutcome:
    """Run one prompt and render it to ``out``; returns the run outcome.

    ``turn_budget`` limits the model turns; ``durable`` says the host stores the
    conversation, so that it can be resumed after the turns ran out."""
    renderer = EventRenderer(out, carry_on=_carry_on(durable))
    return await host.run(prompt, renderer, turn_budget=turn_budget)


def run_completed(outcome: RunOutcome) -> bool:
    """Whether the run ended by itself, with a reply that is whole (ADR 0026 D6)."""
    return outcome.termination_reason == "natural-completion" and outcome.cause is None


def _final_answer(outcome: RunOutcome) -> str:
    """The text the run ended with: that of the last history entry, when it is the
    assistant's and asks for no tool; else empty. A turn that says nothing adds no
    entry, so the text of an earlier turn is not the answer."""
    last = outcome.history[-1] if outcome.history else None
    if (
        last is None
        or last.role != "assistant"
        or any(isinstance(b, ToolCallBlock) for b in last.blocks)
    ):
        return ""
    return "".join(b.text for b in last.blocks if isinstance(b, TextBlock))


async def run_for_answer(
    host: LoopPlaneHost,
    prompt: str,
    out: TextIO,
    err: TextIO,
    *,
    output_schema: dict[str, object],
    turn_budget: int | None = None,
    durable: bool = False,
) -> bool:
    """Run one prompt for an answer that matches ``output_schema``, for a script.

    ``out`` gets the answer and nothing else, and only when the run completed and
    the host said that the answer matches; everything else goes to ``err``. Returns
    whether ``out`` got the answer. ``ValueError`` from the host, before any model
    call, when the model cannot use the schema."""

    renderer = EventRenderer(err, carry_on=_carry_on(durable), show_text=False)
    # The host's verdict on the answer; None while it has given none.
    passed: bool | None = None

    async def sink(event: RuntimeEvent) -> None:
        nonlocal passed
        if (
            isinstance(event, DiagnosticEvent)
            and event.payload.category == "structured-output"
        ):
            passed = event.payload.severity == "info"
        await renderer(event)

    outcome = await host.run(
        prompt, sink, output_schema=output_schema, turn_budget=turn_budget
    )
    answer = _final_answer(outcome)
    if not answer:
        err.write(f"{_NO_ANSWER}\n")
        return False
    if run_completed(outcome) and passed:
        try:
            out.write(f"{answer}\n")
        except UnicodeEncodeError:
            # A redirected Windows stream may not hold every character. The same
            # JSON value with escapes always fits.
            out.write(f"{json.dumps(json.loads(answer))}\n")
        return True
    if run_completed(outcome):
        err.write(f"{_NOT_CHECKED if passed is None else _NOT_ON_STDOUT}\n")
    err.write(f"{answer}\n")
    return False


class _InteractiveSink:
    """Render every event, and answer a question while the turn still waits.

    A question parks the run until it is answered, so it cannot be handled after
    ``submit`` returns — by then the run would be blocked forever. The event
    stream is the only place the terminal sees the request while the run is
    live, so the answer is given from here. Rendering stays in ``EventRenderer``;
    this only adds the answering.
    """

    def __init__(self, renderer: EventRenderer, source: DetachedLines) -> None:
        self._renderer = renderer
        self._source = source
        self.session: Session | None = None
        self._interrupted = False
        self._waiting: set[anyio.CancelScope] = set()

    def begin_turn(self) -> None:
        self._interrupted = False
        self._renderer.resume_text()

    def interrupt(self) -> None:
        """Stop the running turn, and show none of the text it still sends: a
        piece that has already arrived is handled to its end (#88)."""
        self._renderer.stop_text()
        self._interrupted = True
        for scope in self._waiting:
            scope.cancel()
        if self.session is not None:
            self.session.cancel()

    async def answer(self) -> str | None:
        """The operator's next line, or ``None`` at the end of input or when the
        turn is interrupted while it waits. The next prompt then gets that read's
        line, so nothing typed later is lost."""
        if self._interrupted:
            return None
        scope = anyio.CancelScope()
        self._waiting.add(scope)
        try:
            with scope:
                return await self._source.anext_line()
            return None
        finally:
            self._waiting.discard(scope)

    async def __call__(self, event: RuntimeEvent) -> None:
        await self._renderer(event)
        session = self.session
        if session is None or not isinstance(event, QuestionAskedEvent):
            return
        answers = [
            question_answer(await self.answer()) for _ in event.payload.questions
        ]
        session.answer_question(event.payload.request_id, answers)


def _approval_handler(sink: _InteractiveSink) -> _OnApproval:
    """An approval handler reading the operator's decision from the terminal.

    The host calls this after the consumer has already rendered the request
    (``RunSink`` forwards to the consumer first, then to the relay), so the
    operator answers something they have seen. End of input and an interrupt deny,
    which is the safe default.
    """

    async def on_approval(payload: ApprovalRequestedPayload) -> ApprovalDecision:
        answer = parse_approval_answer(await sink.answer())
        return ApprovalDecision(allow=answer.allow, scope=answer.scope)

    return on_approval


async def _converse(
    session: Session,
    sink: _InteractiveSink,
    source: DetachedLines,
    out: TextIO,
    host: LoopPlaneHost,
    registry: CommandRegistry,
) -> None:
    """Read lines and drive one open conversation until the operator leaves."""

    try:
        while True:
            line = await source.anext_line()
            if line is None:
                return
            text = line.strip()
            if not text:
                continue
            if text in ("quit", "exit"):
                return
            if registry.is_command(text):
                result = registry.dispatch(
                    text,
                    CommandContext(
                        host=host,
                        principal_id=_CLI_PRINCIPAL,
                        session_id=session.session_id,
                    ),
                )
                out.write(command_reply(result, text) + "\n")
                continue
            # The watch is installed for the TURN, not for the conversation.
            # Mid-turn, Ctrl-C means "stop this turn"; at an idle prompt it has
            # always meant "leave", and leaving that window to the runtime's own
            # handling is what keeps that true — a handler of ours covering the
            # idle window would either swallow the interrupt or arm the
            # controller's next-turn cancellation and silently discard the
            # operator's next input.
            sink.begin_turn()
            with interrupt_watch(sink.interrupt) as interrupted:
                try:
                    await session.submit(text)
                except KeyboardInterrupt:
                    # Only reachable when a KeyboardInterrupt is raised
                    # synchronously inside the turn's own frames. Note we do NOT
                    # cancel here: the turn is already over and the controller
                    # has re-armed a fresh cancellation signal, so cancelling
                    # would kill the NEXT turn instead.
                    interrupted.fired = False
                    out.write(INTERRUPTED_NOTICE)
                    continue
            if interrupted.take():
                # The watch cancelled the turn; it ended through the runtime's
                # normal cancellation path, and the conversation is still open.
                out.write(INTERRUPTED_NOTICE)
                if source.reading:
                    # The read a waiting request had started goes on as the next
                    # prompt, and it showed its own prompt long ago.
                    out.write(PROMPT)
                    out.flush()
    finally:
        # Leaving for good: cancel resolves anything still pending, and no
        # further turn will observe the signal.
        session.cancel()


async def chat_loop(
    host: LoopPlaneHost,
    lines: Iterable[str],
    out: TextIO,
    *,
    turn_budget: int | None = None,
) -> None:
    """Hold one conversation, running each input line as a turn in it.

    A leading ``/`` is intercepted as a backend command (065) and dispatched
    against the host's existing seams (never sent to the model); ordinary input
    is submitted as a turn. ``quit``/``exit`` or end of input closes the
    conversation. ``turn_budget`` limits the model turns of each message.
    """

    source = DetachedLines(LineSource(lines))
    sink = _InteractiveSink(EventRenderer(out, can_compact=True), source)
    try:
        async with host.session(
            sink, on_approval=_approval_handler(sink), turn_budget=turn_budget
        ) as session:
            sink.session = session
            await _converse(session, sink, source, out, host, default_registry())
    finally:
        source.close()


def _resumed_line(host: LoopPlaneHost, session_id: str) -> str:
    """Which conversation was opened: its id, its name and how much is in it."""

    label = next(
        (s.label for s in host.list_sessions() if s.session_id == session_id), None
    )
    # A name is stored text: it must not move the cursor or start a line.
    name = " ".join("".join(c if c.isprintable() else " " for c in label or "").split())
    count = len(host.history_snapshot(session_id))
    messages = "1 message" if count == 1 else f"{count} messages"
    return f"[resumed {session_id}{f': {name}' if name else ''}, {messages}]\n"


async def resume_loop(
    host: LoopPlaneHost,
    session_id: str,
    lines: Iterable[str],
    out: TextIO,
    *,
    turn_budget: int | None = None,
) -> None:
    """Pick a stored conversation back up and continue it interactively.

    ``turn_budget`` limits the model turns of each message; it is not stored with
    the conversation. Raises ``KeyError``/``RuntimeError`` when it cannot be
    resumed; the caller renders that as a public-safe failure.
    """

    source = DetachedLines(LineSource(lines))
    sink = _InteractiveSink(EventRenderer(out, can_compact=True), source)
    try:
        async with host.resume_session(
            session_id,
            sink,
            on_approval=_approval_handler(sink),
            turn_budget=turn_budget,
        ) as session:
            sink.session = session
            out.write(_resumed_line(host, session_id))
            out.flush()
            await _converse(session, sink, source, out, host, default_registry())
    finally:
        source.close()

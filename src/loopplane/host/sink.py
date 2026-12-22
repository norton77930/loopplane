"""The host's forwarding event sink.

One stable sink object is wired into the Runtime Controller at assembly time;
the host binds a consumer to it per run or session. It forwards every
normalized event in order (Constitution VI), captures the terminal reason for
the run's outcome, isolates a misbehaving consumer (FR-007), and — when a relay
is bound — hands approval requests to the host's approval path.

A run can outlive the release of its session (a tool in a worker thread cannot
be interrupted), so an event goes to the binding its run was started with, never
to whichever one is bound now.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

from loopplane.events import RunEndCause, RuntimeEvent
from loopplane.events.emitter import EventSink

if TYPE_CHECKING:
    from loopplane.events.envelope import ApprovalRequestedPayload

ApprovalRelay = Callable[["ApprovalRequestedPayload"], Awaitable[None]]


class RunBinding:
    """One session's consumer and approval relay, until the session is released."""

    def __init__(
        self, session_id: str, target: EventSink, relay: ApprovalRelay | None
    ) -> None:
        self.session_id = session_id
        self.target: EventSink | None = target
        self.relay = relay


class DrivenRun:
    """The outcome fields of one run (one ``submit`` or one ``host.run``).

    They belong to the run and not to its binding, because two submits of one
    session can overlap (``host.resume`` on an open session). A run that outlives
    the release of its binding still records its outcome here. Nothing else keeps
    a run, so it goes away when it is over."""

    def __init__(self, sink: RunSink, binding: RunBinding) -> None:
        self.sink = sink
        self.binding = binding
        self.terminal_reason: str | None = None
        self.turns_taken: int = 0
        self.terminal_cause: RunEndCause | None = None
        self.consumer_failures: list[str] = []


_driving: ContextVar[DrivenRun | None] = ContextVar(
    "loopplane_driven_run", default=None
)


class RunSink:
    """An :data:`~loopplane.events.emitter.EventSink` the host rebinds per run."""

    def __init__(self) -> None:
        self.current: RunBinding | None = None
        self._observability: EventSink | None = None

    def bind(
        self,
        session_id: str,
        target: EventSink,
        *,
        approval_relay: ApprovalRelay | None = None,
    ) -> RunBinding:
        self.current = RunBinding(session_id, target, approval_relay)
        return self.current

    def unbind(self) -> None:
        """Release the current binding, if there is one."""
        if self.current is not None:
            self.current.target = None
            self.current.relay = None
            self.current = None

    @contextmanager
    def driving(self, binding: RunBinding) -> Iterator[DrivenRun]:
        """One run of ``binding``'s session. What the session emits inside the
        block, also from tasks started in it, belongs to the yielded run."""
        run = DrivenRun(self, binding)
        token = _driving.set(run)
        try:
            yield run
        finally:
            _driving.reset(token)

    def _owner(self, session_id: str) -> tuple[RunBinding | None, DrivenRun | None]:
        """The binding, and the run if any, that an event of ``session_id`` belongs
        to: those of the run it is emitted in, else (emitted outside a run) the
        current binding. The id alone does not decide, because a session can be
        resumed while its old run still works. A run of another sink (a parent
        host's, around a child host's run) is ignored.
        """
        run = _driving.get()
        if (
            run is not None
            and run.sink is self
            and run.binding.session_id == session_id
        ):
            return run.binding, run
        if self.current is not None and self.current.session_id == session_id:
            return self.current, None
        return None, None

    def set_observability(self, sink: EventSink) -> None:
        """Attach the metadata-only telemetry overlay as an isolated side-branch
        (set once at assembly when observability is enabled)."""
        self._observability = sink

    async def __call__(self, event: RuntimeEvent) -> None:
        binding, run = self._owner(event.session_id)
        # Capture the outcome regardless of whether the consumer is healthy.
        if run is not None and event.type == "run-terminated":
            run.terminal_reason = event.payload.reason
            run.turns_taken = event.payload.turns_taken
            run.terminal_cause = event.payload.cause

        if binding is not None and binding.target is not None:
            try:
                await binding.target(event)
            except Exception as exc:  # FR-007: isolate a misbehaving consumer.
                if run is not None:
                    run.consumer_failures.append(type(exc).__name__)

        # Telemetry is a side-branch: a failing overlay must never affect the run
        # (the host consumer above and terminal capture already happened).
        observability = self._observability
        if observability is not None:
            try:
                await observability(event)
            except Exception:
                pass

        # The relay resolves the pending approval; the broker is still awaiting,
        # so the resolution applied here lets the run proceed (FR-014). The relay
        # self-guards (denying on a handler error), but isolate it here too so a
        # relay bug can never crash the run.
        if (
            event.type == "approval-requested"
            and binding is not None
            and binding.relay is not None
        ):
            try:
                await binding.relay(event.payload)
            except Exception as exc:
                if run is not None:
                    run.consumer_failures.append(type(exc).__name__)

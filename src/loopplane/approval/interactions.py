"""The pending-interaction registry and the human round-trips (FR-012,
FR-112, FR-115, FR-116).

One broker per session: approvals and questions share the same matching
machinery — unique request ids, exactly one resolution each, and disconnect
resolving everything pending.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

import anyio

from loopplane.context import FileChangeGrant
from loopplane.events.emitter import EventEmitter
from loopplane.events.envelope import Question

ResolutionSource = Literal["reviewer", "rule", "session-memory", "disconnect", "model"]


@dataclass(frozen=True)
class ApprovalResolution:
    decision: Literal["allow", "deny"]
    scope: Literal["once", "session"]
    reason: str | None
    source: ResolutionSource


@dataclass
class _PendingApproval:
    event: anyio.Event = field(default_factory=anyio.Event)
    resolution: ApprovalResolution | None = None
    # Whether a session-scoped yes gives the file-change grant, and whether the
    # answer to this request is what turned it on (ADR 0031 D2).
    may_grant: bool = False
    gave_grant: bool = False


@dataclass
class _PendingQuestion:
    event: anyio.Event = field(default_factory=anyio.Event)
    answers: list[str] | None = None


class InteractionBroker:
    def __init__(
        self,
        *,
        emitter: EventEmitter,
        file_change_grant: FileChangeGrant | None = None,
    ) -> None:
        self._emitter = emitter
        # The session's holder (ADR 0031); None where it cannot have a grant.
        self._file_change_grant = file_change_grant
        self._reviewer_attached = False
        self._run_stopped = False
        self._approvals: dict[str, _PendingApproval] = {}
        self._questions: dict[str, _PendingQuestion] = {}

    @property
    def reviewer_attached(self) -> bool:
        """Whether a request made now would reach someone."""
        return self._reviewer_attached and not self._run_stopped

    def attach_reviewer(self) -> None:
        self._reviewer_attached = True

    def stop_run(self) -> None:
        """The run was stopped: settle what is pending, and let nothing more be
        asked until ``end_run``, because nothing would settle it (#133).
        """
        self._run_stopped = True
        self._settle_pending()

    def end_run(self) -> None:
        """The run is over: the next one may ask again, if a reviewer is there."""
        self._run_stopped = False

    def on_disconnect(self) -> None:
        """The reviewer has gone: settle what is pending, and ask nobody until
        one is attached again. The file-change grant they gave ends with them, also
        for a run that goes on (ADR 0031 D3).
        """
        self._reviewer_attached = False
        if self._file_change_grant is not None:
            self._file_change_grant.active = False
        self._settle_pending()

    def give_up_file_change_grant(self) -> None:
        """Let go of the file-change grant, as it is: the session that replaces this
        one may keep it, so what ends here must not switch it off (ADR 0031 D3)."""
        self._file_change_grant = None

    def _settle_pending(self) -> None:
        """Resolve everything pending: approvals deny, questions cancel
        (FR-115); nothing ever hangs.
        """
        for pending in self._approvals.values():
            if pending.resolution is None:
                pending.resolution = ApprovalResolution(
                    decision="deny",
                    scope="once",
                    reason="reviewer disconnected",
                    source="disconnect",
                )
                pending.event.set()
        for question in self._questions.values():
            if not question.event.is_set():
                question.event.set()

    async def request_approval(
        self,
        *,
        call_id: str,
        tool_name: str,
        input_summary: str,
        effective_input: dict[str, object] | None = None,
        session_grant_offered: bool | None = None,
    ) -> ApprovalResolution:
        """Escalate an "ask" to the reviewer and hold until it resolves
        (FR-112). The resolution event is emitted from this side so it always
        follows its request in the stream. ``effective_input`` is the input that
        will run, given only when a hook changed it (ADR 0024 D7).
        ``session_grant_offered`` says whether a session-scoped yes gives the
        file-change grant; it counts for nothing where the session cannot have one
        (ADR 0031 D5, D8).
        """
        grant = self._file_change_grant
        if grant is None:
            session_grant_offered = None
        request_id = uuid.uuid4().hex
        pending = _PendingApproval(may_grant=session_grant_offered is True)
        self._approvals[request_id] = pending
        try:
            try:
                await self._emitter.approval_requested(
                    request_id=request_id,
                    call_id=call_id,
                    tool_name=tool_name,
                    input_summary=input_summary,
                    effective_input=effective_input,
                    session_grant_offered=session_grant_offered,
                )
                await pending.event.wait()
            finally:
                del self._approvals[request_id]
            resolution = pending.resolution
            assert resolution is not None
            await self._emitter.approval_resolved(
                request_id=request_id,
                decision=resolution.decision,
                scope=resolution.scope,
                resolution_source=resolution.source,
                file_changes_granted=None if grant is None else grant.active,
            )
        except BaseException:
            # The call is refused or its task cancelled, and nobody was told that
            # the grant is on: the answer must not leave it on.
            if grant is not None and pending.gave_grant:
                grant.active = False
            raise
        return resolution

    def resolve_approval(
        self,
        request_id: str,
        *,
        decision: Literal["allow", "deny"],
        scope: Literal["once", "session"],
        reason: str | None = None,
    ) -> bool:
        """Apply at most one resolution per request (FR-012); unknown or
        already-resolved ids are rejected. The file-change grant is written here and
        not when the waiting call goes on, so that taking it back right after the
        answer is not undone (ADR 0031 D5, D6).
        """
        pending = self._approvals.get(request_id)
        if pending is None or pending.resolution is not None:
            return False
        pending.resolution = ApprovalResolution(
            decision=decision, scope=scope, reason=reason, source="reviewer"
        )
        grant = self._file_change_grant
        if (
            grant is not None
            and pending.may_grant
            and decision == "allow"
            and scope == "session"
        ):
            pending.gave_grant = not grant.active
            grant.active = True
        pending.event.set()
        return True

    async def ask_question(self, questions: Sequence[Question]) -> list[str] | None:
        """Ask the user a non-permission question (FR-116); None means no
        user is available or the question was cancelled by disconnect.
        """
        if not self.reviewer_attached:
            return None
        request_id = uuid.uuid4().hex
        pending = _PendingQuestion()
        self._questions[request_id] = pending
        try:
            await self._emitter.question_asked(request_id, questions)
            await pending.event.wait()
        finally:
            del self._questions[request_id]
        if pending.answers is not None:
            await self._emitter.question_answered(request_id, pending.answers)
        return pending.answers

    def answer_question(self, request_id: str, answers: Sequence[str]) -> bool:
        pending = self._questions.get(request_id)
        if pending is None or pending.event.is_set():
            return False
        pending.answers = list(answers)
        pending.event.set()
        return True

"""Policy verdict types: the decide-stage interface the Gateway consumes
(FR-110, FR-023).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from loopplane.context import RunContext
from loopplane.events.emitter import EventEmitter
from loopplane.model.boundary import ToolCallRequest, ToolDescriptor


@dataclass(frozen=True)
class PolicyAllow:
    pass


@dataclass(frozen=True)
class PolicyDeny:
    reason: str


@dataclass(frozen=True)
class PolicyAsk(PolicyDeny):
    """A person must decide; the Tool Gateway asks (ADR 0024 D2, D3).

    A policy returns this instead of requesting an approval itself. It is a
    deny for any code that knows only allow and deny, so an ask nobody handles
    refuses the call. ``reason`` is the sentence for a run with no reviewer,
    ``denied_reason`` the one for a reviewer who says no without a reason of
    their own. ``remember`` lets a session-scoped answer be kept for later calls
    of the tool. ``offers_file_change_grant`` is set by a policy that knows the
    file-change grant (ADR 0031 D5): whether a session-scoped yes may give it.
    ``None``, the default, is a no from a policy that does not know it.
    ``model_may_answer`` lets the run's approval model allow the call instead of the
    person (ADR 0032 D2). Only the default of ``permission_mode="auto"`` sets it.
    """

    denied_reason: str = "denied by reviewer"
    remember: bool = False
    offers_file_change_grant: bool | None = None
    model_may_answer: bool = False


PolicyVerdict = PolicyAllow | PolicyDeny | PolicyAsk

PolicyDecider = Callable[
    [ToolCallRequest, ToolDescriptor, RunContext, EventEmitter],
    Awaitable[PolicyVerdict],
]

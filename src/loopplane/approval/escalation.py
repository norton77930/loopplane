"""Asking the reviewer: the single place an "ask" verdict becomes an answer
(FR-112, FR-113; ADR 0024 D2).

The Tool Gateway calls this once per call that a policy asked about. It owns the
reviewer check, the request, the input summary, the session approval memory, and
the mapping of the answer; the gateway only says what runs before the request.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Literal

from loopplane.approval.decisions import PolicyAllow, PolicyAsk, PolicyDeny
from loopplane.context import (
    ApprovalJudge,
    ApprovalReview,
    ApprovalReviewReason,
    ApprovalReviewRequest,
    RunContext,
)
from loopplane.events.emitter import EventEmitter
from loopplane.model.boundary import ToolCallRequest

# The refusal of a call whose approval round-trip raised. The desktop translates
# it by its exact text.
APPROVAL_RAISED_REASON = "approval handler raised"

# The refusal of a call that the approval model did not allow while nobody was there
# to ask (ADR 0032 D11). It tells the agent why, so that it can take a safer way, and
# never carries the model's own words.
REVIEW_REFUSALS: dict[ApprovalReviewReason, str] = {
    "not-requested": (
        "not allowed: this call goes further than what the person asked for, and "
        "nobody is there to approve it"
    ),
    "destructive": (
        "not allowed: this call deletes, overwrites or stops something the person "
        "did not name, and nobody is there to approve it"
    ),
    "exposes-data": (
        "not allowed: this call sends data to somewhere the person did not name, or "
        "touches credentials, permissions or security settings, and nobody is there "
        "to approve it"
    ),
    "unclear": (
        "not allowed: it is not clear that the person wants this call, and nobody is "
        "there to approve it"
    ),
    "review-failed": (
        "not allowed: the approval model failed, and nobody is there to approve this "
        "call"
    ),
    "review-timed-out": (
        "not allowed: the approval model did not answer in time, and nobody is there "
        "to approve this call"
    ),
    "answer-unreadable": (
        "not allowed: the approval model gave no usable answer, and nobody is there "
        "to approve this call"
    ),
    "input-too-large": (
        "not allowed: this call and what the person wrote are too large for the "
        "approval model, and nobody is there to approve it"
    ),
    "budget-used-up": (
        "not allowed: the cost limit is used up, and nobody is there to approve this "
        "call"
    ),
    "review-ended": (
        "not allowed: too many calls of this run were not allowed, so no more are "
        "reviewed in it, and nobody is there to approve this one"
    ),
    "run-stopped": "not allowed: the run was stopped",
}

_SUMMARY_LIMIT = 200


def _summarize_input(call: ToolCallRequest) -> str:
    summary = ", ".join(f"{key}={value!r}" for key, value in call.input.items())
    return summary[:_SUMMARY_LIMIT]


async def review_call(judge: ApprovalJudge, call: ToolCallRequest) -> ApprovalReview:
    """Put ``call`` to the run's approval model (ADR 0032 D1). A judge that raises
    allows nothing (D4). ``call`` carries a copy of the input that will run."""
    try:
        return await judge.review(
            ApprovalReviewRequest(
                call_id=call.call_id, tool_name=call.tool_name, tool_input=call.input
            )
        )
    except Exception:
        return ApprovalReview("ask", "review-failed")


async def record_review(
    emitter: EventEmitter,
    call: ToolCallRequest,
    reason: ApprovalReviewReason,
    decision: Literal["allow", "deny"],
) -> None:
    """Say that the approval model settled ``call``: it allowed it, or nobody was
    there to decide instead (ADR 0032 D7). No request came before, so the event
    names the call, and its request id is one that nobody waits for."""
    await emitter.approval_resolved(
        request_id=uuid.uuid4().hex,
        decision=decision,
        scope="once",
        resolution_source="model",
        call_id=call.call_id,
        review_reason=reason,
    )


async def resolve_ask[Refusal](
    ask: PolicyAsk,
    call: ToolCallRequest,
    context: RunContext,
    *,
    before_request: Callable[[], Awaitable[Refusal | None]],
    input_changed: bool = False,
    on_nobody_there: Callable[[], Awaitable[None]] | None = None,
) -> PolicyAllow | PolicyDeny | Refusal:
    """Put ``call`` to the reviewer and map the answer to allow or deny.

    ``call`` carries a copy of the input that will run, because its nested values
    reach host code in the request (#117). With no reviewer attached the call
    is denied with the verdict's reason and ``before_request`` does not run.
    Otherwise ``before_request`` runs first; what it returns, when not ``None``,
    is returned unchanged and nobody is asked. ``input_changed`` marks an input
    that differs from the model's, so the request carries it in full (D7).
    ``on_nobody_there`` runs when the call is denied because no reviewer is attached.
    """

    async def nobody_there() -> PolicyDeny:
        if on_nobody_there is not None:
            await on_nobody_there()
        return PolicyDeny(reason=ask.reason)

    broker = context.interactions
    if broker is None or not broker.reviewer_attached:
        return await nobody_there()
    refusal = await before_request()
    if refusal is not None:
        return refusal
    if not broker.reviewer_attached:
        # The reviewer left while ``before_request`` ran. A disconnect settles
        # only the requests already pending, so one made now would never end.
        return await nobody_there()
    resolution = await broker.request_approval(
        call_id=call.call_id,
        tool_name=call.tool_name,
        input_summary=_summarize_input(call),
        effective_input=call.input if input_changed else None,
        session_grant_offered=ask.offers_file_change_grant,
    )
    if ask.remember and resolution.scope == "session":
        context.session_approval_memory[call.tool_name] = resolution.decision
    if resolution.decision == "allow":
        return PolicyAllow()
    return PolicyDeny(reason=resolution.reason or ask.denied_reason)

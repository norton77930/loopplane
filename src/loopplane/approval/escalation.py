"""Asking the reviewer: the single place an "ask" verdict becomes an answer
(FR-112, FR-113; ADR 0024 D2).

The Tool Gateway calls this once per call that a policy asked about. It owns the
reviewer check, the request, the input summary, the session approval memory, and
the mapping of the answer; the gateway only says what runs before the request.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from loopplane.approval.decisions import PolicyAllow, PolicyAsk, PolicyDeny
from loopplane.context import RunContext
from loopplane.model.boundary import ToolCallRequest

# The refusal of a call whose approval round-trip raised. The desktop translates
# it by its exact text.
APPROVAL_RAISED_REASON = "approval handler raised"

_SUMMARY_LIMIT = 200


def _summarize_input(call: ToolCallRequest) -> str:
    summary = ", ".join(f"{key}={value!r}" for key, value in call.input.items())
    return summary[:_SUMMARY_LIMIT]


async def resolve_ask[Refusal](
    ask: PolicyAsk,
    call: ToolCallRequest,
    context: RunContext,
    *,
    before_request: Callable[[], Awaitable[Refusal | None]],
    input_changed: bool = False,
) -> PolicyAllow | PolicyDeny | Refusal:
    """Put ``call`` to the reviewer and map the answer to allow or deny.

    ``call`` carries a copy of the input that will run, because its nested values
    reach host code in the request (#117). With no reviewer attached the call
    is denied with the verdict's reason and ``before_request`` does not run.
    Otherwise ``before_request`` runs first; what it returns, when not ``None``,
    is returned unchanged and nobody is asked. ``input_changed`` marks an input
    that differs from the model's, so the request carries it in full (D7).
    """
    broker = context.interactions
    if broker is None or not broker.reviewer_attached:
        return PolicyDeny(reason=ask.reason)
    refusal = await before_request()
    if refusal is not None:
        return refusal
    if not broker.reviewer_attached:
        # The reviewer left while ``before_request`` ran. A disconnect settles
        # only the requests already pending, so one made now would never end.
        return PolicyDeny(reason=ask.reason)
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

"""Policy combinators and safe-failure governance (contracts/policies.md; FR-060,
FR-071).

``all_of`` composes deciders deny > ask > allow; safe-failure maps any raised
policy to a deny (never a silent allow).
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from loopplane.approval import PolicyAsk, PolicyDeny
from loopplane.governance.base import allow, deny

if TYPE_CHECKING:
    from loopplane.approval import PolicyDecider, PolicyVerdict
    from loopplane.context import RunContext
    from loopplane.events.emitter import EventEmitter
    from loopplane.model import ToolCallRequest, ToolDescriptor


def all_of(*policies: PolicyDecider) -> PolicyDecider:
    """Deny-wins: evaluate the policies in order and short-circuit on the first
    deny (returning its reason). A policy that asks does not stop the evaluation,
    so a later deny still wins before a person is asked; with no deny, any ask
    asks once, with the first asker's reasons, and the answer is remembered if any
    asker remembers it. It may give the file-change grant only if every asker says so
    (ADR 0031 D5), and a model may answer it only if every asker allows that (ADR 0032
    D2). All must allow to allow. An empty ``all_of()`` denies (safe by default)
    (FR-060; ADR 0024 D2, D3)."""

    async def decider(
        call: ToolCallRequest,
        descriptor: ToolDescriptor,
        context: RunContext,
        emitter: EventEmitter,
    ) -> PolicyVerdict:
        if not policies:
            return deny("all_of: no policies (deny by default)")
        ask: PolicyAsk | None = None
        for policy in policies:
            verdict = await policy(call, descriptor, context, emitter)
            if isinstance(verdict, PolicyAsk):
                if ask is None:
                    ask = verdict
                else:
                    ask = replace(
                        ask,
                        remember=ask.remember or verdict.remember,
                        # Askers that differ make it a no; None stays None.
                        offers_file_change_grant=(
                            ask.offers_file_change_grant
                            if ask.offers_file_change_grant
                            == verdict.offers_file_change_grant
                            else False
                        ),
                        model_may_answer=(
                            ask.model_may_answer and verdict.model_may_answer
                        ),
                    )
            elif isinstance(verdict, PolicyDeny):
                return verdict
        return ask if ask is not None else allow()

    return decider


def safe_failure(
    policy: PolicyDecider, *, reason: str = "policy error"
) -> PolicyDecider:
    """Wrap a decider so any raised exception maps to deny — never a silent allow
    (FR-071, NFR-005)."""

    async def decider(
        call: ToolCallRequest,
        descriptor: ToolDescriptor,
        context: RunContext,
        emitter: EventEmitter,
    ) -> PolicyVerdict:
        try:
            return await policy(call, descriptor, context, emitter)
        except Exception:  # noqa: BLE001 - fail safe: any raise becomes deny
            return deny(reason)

    return decider


def default_deny(reason: str = "denied by default") -> PolicyDecider:
    """A terminal decider that always denies (FR-071)."""

    async def decider(
        call: ToolCallRequest,
        descriptor: ToolDescriptor,
        context: RunContext,
        emitter: EventEmitter,
    ) -> PolicyVerdict:
        return deny(reason)

    return decider

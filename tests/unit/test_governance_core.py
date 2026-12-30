"""Foundational unit tests for governance (009): the verdict helpers and the
decider adapter. Host-free.
"""

from __future__ import annotations

import pytest

from loopplane.approval import PolicyAllow, PolicyAsk, PolicyDeny
from loopplane.governance import all_of, allow, as_decider, deny, path_policy
from tests.governance_helpers import call, decide, descriptor

pytestmark = pytest.mark.anyio


async def test_allow_and_deny_helpers() -> None:
    assert isinstance(allow(), PolicyAllow)
    verdict = deny("nope")
    assert isinstance(verdict, PolicyDeny)
    assert verdict.reason == "nope"


async def test_as_decider_returns_the_simple_verdict() -> None:
    policy = as_decider(
        lambda the_call, the_descriptor: (
            deny("blocked") if the_call.tool_name == "x" else allow()
        )
    )
    assert isinstance(await decide(policy, call("x"), descriptor()), PolicyDeny)
    assert isinstance(await decide(policy, call("y"), descriptor()), PolicyAllow)


async def test_as_decider_ignores_context_and_emitter() -> None:
    # decide() passes None for run context / emitter; the adapter must not touch them.
    policy = as_decider(lambda the_call, the_descriptor: allow())
    assert isinstance(await decide(policy, call("any"), descriptor()), PolicyAllow)


async def test_path_policy_root_slash_contains_children_and_blocks_escape() -> None:
    root = path_policy("/")
    assert isinstance(
        await decide(root, call("read", path="/"), descriptor()), PolicyAllow
    )
    assert isinstance(
        await decide(root, call("read", path="/etc/passwd"), descriptor()),
        PolicyAllow,
    )
    # Two leading slashes are a different POSIX path and are not under "/".
    assert isinstance(
        await decide(root, call("read", path="//etc/passwd"), descriptor()),
        PolicyDeny,
    )
    sandbox = path_policy("sandbox")
    assert isinstance(
        await decide(sandbox, call("read", path="../etc/passwd"), descriptor()),
        PolicyDeny,
    )


# --- all_of over asks (ADR 0024 D2, D3) ---------------------------------------


async def test_all_of_evaluates_past_an_ask_and_a_later_deny_wins() -> None:
    policy = all_of(
        as_decider(lambda _c, _d: PolicyAsk(reason="ask")),
        as_decider(lambda _c, _d: deny("blocked")),
    )

    assert await decide(policy, call("x"), descriptor()) == PolicyDeny("blocked")


async def test_all_of_merges_asks_into_the_first_one() -> None:
    first = PolicyAsk(reason="first", denied_reason="first said no")
    second = PolicyAsk(reason="second", denied_reason="second said no", remember=True)
    policy = all_of(
        as_decider(lambda _c, _d: allow()),
        as_decider(lambda _c, _d: first),
        as_decider(lambda _c, _d: second),
        as_decider(lambda _c, _d: allow()),
    )

    assert await decide(policy, call("x"), descriptor()) == PolicyAsk(
        reason="first", denied_reason="first said no", remember=True
    )


@pytest.mark.parametrize(
    ("says", "merged"),
    [
        ((True,), True),
        ((True, True), True),
        ((True, None), False),
        ((None, True), False),
        ((True, False), False),
        ((False, None), False),
        ((True, None, True), False),
        ((None, None), None),
    ],
)
async def test_all_of_keeps_the_file_change_grant_only_if_every_asker_offers_it(
    says: tuple[bool | None, ...], merged: bool | None
) -> None:
    """ADR 0031 D5."""
    policy = all_of(
        as_decider(lambda _c, _d: allow()),
        *(
            as_decider(
                lambda _c, _d, s=say: PolicyAsk("ask", offers_file_change_grant=s)
            )
            for say in says
        ),
    )

    verdict = await decide(policy, call("x"), descriptor())

    assert isinstance(verdict, PolicyAsk)
    assert verdict.offers_file_change_grant is merged

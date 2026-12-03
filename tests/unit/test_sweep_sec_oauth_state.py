"""Sweep S4: a non-ASCII OAuth state is compared, not crashed on — a mismatch is
the fixed authorization failure and a match is accepted."""

from __future__ import annotations

from urllib.parse import quote

import pytest

pytest.importorskip("mcp")

from loopplane.adapters.mcp import (  # noqa: E402
    AuthorizationResult,
    InMemoryMcpTokenStore,
    McpAuthorizationError,
)
from loopplane.adapters.mcp.oauth import (  # noqa: E402
    AUTHORIZATION_FAILED_MESSAGE,
    build_oauth_auth,
)

pytestmark = pytest.mark.anyio


class _Handler:
    def __init__(self, result: AuthorizationResult) -> None:
        self._result = result

    def redirect_uri(self, *, server: str) -> str:
        return "http://127.0.0.1:7842/callback"

    async def present(self, url: str, *, server: str, principal: str | None) -> None:
        return None

    async def await_result(
        self, *, server: str, principal: str | None
    ) -> AuthorizationResult:
        return self._result


async def _callback(expected: str, returned: str) -> tuple[str, str | None]:
    auth = await build_oauth_auth(
        server_url="https://host/mcp",
        server_name="srv",
        principal="alice",
        handler=_Handler(AuthorizationResult(code="abc", state=returned)),
        store=InMemoryMcpTokenStore(),
    )
    await auth.context.redirect_handler(
        f"https://idp/authorize?state={quote(expected)}"
    )
    result: tuple[str, str | None] = await auth.context.callback_handler()
    return result


@pytest.mark.parametrize(
    ("expected", "returned"),
    [
        ("expected-state", "returned-été"),
        ("été-expected", "plain-state"),
        ("été", "étè"),
        ("plain-state", "lone-\ud800-surrogate"),
    ],
)
async def test_non_ascii_state_mismatch_is_the_fixed_failure(
    expected: str, returned: str
) -> None:
    with pytest.raises(McpAuthorizationError) as caught:
        await _callback(expected, returned)
    assert str(caught.value) == AUTHORIZATION_FAILED_MESSAGE


async def test_matching_non_ascii_state_is_accepted() -> None:
    state = "狀態-été"
    assert await _callback(state, state) == ("abc", state)

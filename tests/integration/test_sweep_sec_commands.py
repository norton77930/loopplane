"""Pin of existing behaviour, not a regression test for a fixed bug: the
POST /commands ownership gate already covers every whitespace shape the
dispatcher resolves to a session-scoped command (the suspected bypass in sweep
S1 did not exist). This keeps that agreement from drifting."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from loopplane.host import LoopPlaneHost, RuntimeConfig  # noqa: E402
from loopplane.model import ScriptedModel, ScriptedTurn, TextIncrement  # noqa: E402
from loopplane.webapi import create_app, token_authenticator  # noqa: E402
from tests.webapi_helpers import make_client  # noqa: E402

ALICE = {"Authorization": "Bearer tok-alice"}
BOB = {"Authorization": "Bearer tok-bob"}

# Shapes the dispatcher resolves to a session-scoped command: whitespace other
# than a plain space around the name, with and without the leading slash.
_RESOLVING = (
    "/compact\t",
    "compact\t",
    "/compact\n",
    "compact\r",
    "\tcompact",
    "/COST\r\n",
    "cost\x0b",
    "/history\x0c",
    "/permission \targ",
)

# Shapes with whitespace inside the name token: the dispatcher does not resolve
# these to any command, so they must never reach a session-scoped handler.
_NON_RESOLVING = ("compact\nfoo", "/cost\tfoo", "/history\r\nx", "/cost\t arg")


def _app(tmp_path: Path):  # type: ignore[no-untyped-def]
    model = ScriptedModel(
        script=[ScriptedTurn(increments=[TextIncrement(text="hi")]) for _ in range(4)],
        context_capacity=100_000,
    )
    host = LoopPlaneHost(RuntimeConfig(model=model, tools=()), working_scope=tmp_path)
    return create_app(
        host,
        authenticator=token_authenticator({"tok-alice": "alice", "tok-bob": "bob"}),
    )


def test_whitespace_variants_get_the_ownership_gate(tmp_path: Path) -> None:
    with make_client(_app(tmp_path)) as client:
        sid = client.post("/v1/sessions", headers=ALICE).json()["session_id"]
        client.post(f"/v1/sessions/{sid}/submit", json={"prompt": "go"}, headers=ALICE)
        for command in _RESOLVING:
            missing = client.post(
                "/v1/commands", json={"command": command}, headers=ALICE
            )
            assert missing.status_code == 400, repr(command)
            foreign = client.post(
                "/v1/commands",
                json={"command": command, "session_id": sid},
                headers=BOB,
            )
            assert foreign.status_code == 404, repr(command)
        for command in _NON_RESOLVING:
            resp = client.post(
                "/v1/commands",
                json={"command": command, "session_id": sid},
                headers=BOB,
            )
            assert resp.status_code == 200, repr(command)
            assert resp.json()["kind"] == "unknown", repr(command)

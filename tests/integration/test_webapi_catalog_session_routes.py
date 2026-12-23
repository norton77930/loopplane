"""Per-session routes cover every model-catalog host, not just the default one.

A session opened with ``POST /v1/sessions?model=<id>`` lives on that catalog
entry's host. The list, search, cost, history and delete routes must find
it there (priced with that host's own pricing), while another principal's session
still answers 404 on every route, whichever host it lives on. In-process only;
no infinite SSE stream is read.
"""

from __future__ import annotations

import asyncio
import time
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from loopplane.host import LoopPlaneHost, RuntimeConfig, TextBlock  # noqa: E402
from loopplane.model import (  # noqa: E402
    ScriptedModel,
    ScriptedTurn,
    TextIncrement,
    TokenUsage,
)
from loopplane.pricing import PricingRate, PricingTable  # noqa: E402
from loopplane.webapi import create_app, token_authenticator  # noqa: E402
from loopplane.webapi.app import ModelHost  # noqa: E402
from tests.webapi_helpers import (  # noqa: E402
    build_test_host,
    make_client,
    multi_text_model,
)

ALICE = {"Authorization": "Bearer tok-alice"}
BOB = {"Authorization": "Bearer tok-bob"}
_MODEL_ID = "beta-model"


def _tokens() -> object:
    return token_authenticator({"tok-alice": "alice", "tok-bob": "bob"})


def _plain_host(root: Path) -> LoopPlaneHost:
    """A default host with no budget configured (its cost reads ``null``)."""

    root.mkdir(parents=True, exist_ok=True)
    return LoopPlaneHost(
        RuntimeConfig(model=multi_text_model("a", "b", "c", "d"), tools=()),
        working_scope=root,
    )


def _priced_host(root: Path) -> LoopPlaneHost:
    """A catalog host with its own pricing: 1000 in + 1000 out = 0.003 per turn."""

    root.mkdir(parents=True, exist_ok=True)
    return LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(
                script=[
                    ScriptedTurn(
                        increments=[TextIncrement(text="spent")],
                        usage=TokenUsage(input_tokens=1000, output_tokens=1000),
                    )
                    for _ in range(4)
                ],
                context_capacity=100_000,
            ),
            tools=(),
            pricing_table=PricingTable(
                rates={
                    _MODEL_ID: PricingRate(
                        input_rate=Decimal("0.000001"),
                        output_rate=Decimal("0.000002"),
                    )
                }
            ),
            model_id=_MODEL_ID,
            per_session_usd=Decimal("1000"),
        ),
        working_scope=root,
    )


def _app(tmp_path: Path):  # type: ignore[no-untyped-def]
    default = _plain_host(tmp_path / "default")
    models = {
        "alpha": ModelHost(label="Alpha", host=default),
        "beta": ModelHost(label="Beta", host=_priced_host(tmp_path / "beta")),
    }
    return create_app(default, authenticator=_tokens(), models=models)


def _open(client, headers: dict[str, str], model: str | None = None) -> str:  # type: ignore[no-untyped-def]
    params = {"model": model} if model else {}
    opened = client.post("/v1/sessions", params=params, headers=headers)
    assert opened.status_code == 200
    sid = opened.json()["session_id"]
    turn = client.post(
        f"/v1/sessions/{sid}/submit", json={"prompt": "go"}, headers=headers
    )
    assert turn.status_code == 200
    return str(sid)


def test_list_includes_sessions_on_every_catalog_host_without_duplicates(
    tmp_path: Path,
) -> None:
    with make_client(_app(tmp_path)) as client:
        # "alpha" is the default host object itself: its sessions must not be
        # listed twice.
        on_default = _open(client, ALICE)
        on_beta = _open(client, ALICE, "beta")

        listed = [
            s["session_id"] for s in client.get("/v1/sessions", headers=ALICE).json()
        ]
        assert sorted(listed) == sorted([on_default, on_beta])
        assert len(listed) == len(set(listed))

        searched = [
            s["session_id"]
            for s in client.get(
                "/v1/sessions/search", params={"q": ""}, headers=ALICE
            ).json()
        ]
        assert sorted(searched) == sorted([on_default, on_beta])

        # another principal sees none of them, on any host
        assert client.get("/v1/sessions", headers=BOB).json() == []


def test_cost_of_a_non_default_host_session_uses_that_hosts_pricing(
    tmp_path: Path,
) -> None:
    with make_client(_app(tmp_path)) as client:
        sid = _open(client, ALICE, "beta")
        resp = client.get(f"/v1/sessions/{sid}/cost", headers=ALICE)
        assert resp.status_code == 200
        assert resp.json() == {"session_id": sid, "usd_spent": "0.003000"}


def test_history_and_delete_reach_a_non_default_host_session(
    tmp_path: Path,
) -> None:
    with make_client(_app(tmp_path)) as client:
        sid = _open(client, ALICE, "beta")
        history = client.get(f"/v1/sessions/{sid}/history", headers=ALICE)
        assert history.status_code == 200
        assert [entry["role"] for entry in history.json()][:1] == ["user"]

        assert client.delete(f"/v1/sessions/{sid}", headers=ALICE).status_code == 200
        listed = [
            s["session_id"] for s in client.get("/v1/sessions", headers=ALICE).json()
        ]
        assert sid not in listed


def test_another_principals_non_default_host_session_is_404_everywhere(
    tmp_path: Path,
) -> None:
    with make_client(_app(tmp_path)) as client:
        sid = _open(client, ALICE, "beta")
        probes = [
            client.get(f"/v1/sessions/{sid}/cost", headers=BOB),
            client.get(f"/v1/sessions/{sid}/history", headers=BOB),
            client.get(f"/v1/sessions/{sid}/agent-controls", headers=BOB),
            client.get(f"/v1/sessions/{sid}/events", headers=BOB),
            client.get(f"/v1/sessions/{sid}/artifacts/ref-1", headers=BOB),
            client.patch(f"/v1/sessions/{sid}", json={"title": "x"}, headers=BOB),
            client.post(f"/v1/sessions/{sid}/star", headers=BOB),
            client.delete(f"/v1/sessions/{sid}/star", headers=BOB),
            client.post(f"/v1/sessions/{sid}/resume", headers=BOB),
            client.post(f"/v1/sessions/{sid}/cancel", headers=BOB),
            client.post(
                f"/v1/sessions/{sid}/submit", json={"prompt": "x"}, headers=BOB
            ),
            client.post(
                "/v1/commands",
                json={"command": "/cost", "session_id": sid},
                headers=BOB,
            ),
            client.delete(f"/v1/sessions/{sid}", headers=BOB),
        ]
        assert [p.status_code for p in probes] == [404] * len(probes)
        bulk = client.post(
            "/v1/sessions/bulk-delete",
            json={"session_ids": [sid], "confirm": True},
            headers=BOB,
        )
        assert bulk.status_code == 200
        assert bulk.json() == {"deleted": []}

        # the owner's session survived every probe
        listed = [
            s["session_id"] for s in client.get("/v1/sessions", headers=ALICE).json()
        ]
        assert sid in listed
        assert client.get(f"/v1/sessions/{sid}/cost", headers=ALICE).status_code == 200


def _app_and_hosts(tmp_path: Path):  # type: ignore[no-untyped-def]
    default = _plain_host(tmp_path / "default")
    beta = _priced_host(tmp_path / "beta")
    models = {
        "alpha": ModelHost(label="Alpha", host=default),
        "beta": ModelHost(label="Beta", host=beta),
    }
    app = create_app(default, authenticator=_tokens(), models=models)
    return app, default, beta


def _down(*_args: object, **_kwargs: object) -> object:
    raise OSError("down")


def _ids(response) -> list[str]:  # type: ignore[no-untyped-def]
    assert response.status_code == 200
    return [s["session_id"] for s in response.json()]


def test_a_failing_catalog_host_does_not_break_list_and_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _default, beta = _app_and_hosts(tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        sid = _open(client, ALICE)
        monkeypatch.setattr(beta, "list_sessions", _down)
        monkeypatch.setattr(beta, "search_sessions", _down)

        assert _ids(client.get("/v1/sessions", headers=ALICE)) == [sid]
        assert _ids(
            client.get("/v1/sessions/search", params={"q": ""}, headers=ALICE)
        ) == [sid]


def test_a_failing_catalog_host_is_not_found_here_for_ownership_scans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _default, beta = _app_and_hosts(tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        monkeypatch.setattr(beta, "list_sessions", _down)
        assert client.get("/v1/sessions/nope/history", headers=ALICE).status_code == 404
        assert client.delete("/v1/sessions/nope", headers=ALICE).status_code == 404


def test_the_ownership_scan_continues_past_a_failing_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, default, _beta = _app_and_hosts(tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        sid = _open(client, ALICE, "beta")
        assert (
            client.post(f"/v1/sessions/{sid}/cancel", headers=ALICE).status_code == 200
        )
        monkeypatch.setattr(default, "list_sessions", _down)
        assert (
            client.get(f"/v1/sessions/{sid}/history", headers=ALICE).status_code == 200
        )


def test_bulk_delete_survives_a_failing_host_and_still_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _default, beta = _app_and_hosts(tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        # A routed run has no live entry (cancelling a live entry after its
        # durable delete is a separate, pre-existing failure).
        run = client.post("/v1/runs", json={"prompt": "go"}, headers=ALICE)
        assert run.status_code == 200
        sid = run.json()["session_id"]
        monkeypatch.setattr(beta, "bulk_delete_sessions", _down)
        bulk = client.post(
            "/v1/sessions/bulk-delete",
            json={"session_ids": [sid, "nope"], "confirm": True},
            headers=ALICE,
        )
        assert bulk.status_code == 200
        assert bulk.json() == {"deleted": [sid]}
        assert _ids(client.get("/v1/sessions", headers=ALICE)) == []
        assert client.delete(f"/v1/sessions/{sid}", headers=ALICE).status_code == 404


def test_without_a_catalog_a_host_failure_propagates_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    default = _plain_host(tmp_path / "default")
    app = create_app(default, authenticator=_tokens())
    with TestClient(app) as client:
        monkeypatch.setattr(default, "list_sessions", _down)
        with pytest.raises(OSError, match="down"):
            client.get("/v1/sessions", headers=ALICE)
        with pytest.raises(OSError, match="down"):
            client.get("/v1/sessions/nope/history", headers=ALICE)


def test_a_deleted_routed_session_is_gone_in_catalog_mode(tmp_path: Path) -> None:
    app, _default, _beta = _app_and_hosts(tmp_path)
    with TestClient(app) as client:
        run = client.post("/v1/runs", json={"prompt": "go"}, headers=ALICE)
        assert run.status_code == 200
        sid = run.json()["session_id"]

        first = client.delete(f"/v1/sessions/{sid}", headers=ALICE)
        second = client.delete(f"/v1/sessions/{sid}", headers=ALICE)
        assert [first.status_code, second.status_code] == [200, 404]
        cost = client.post(
            "/v1/commands",
            json={"command": "/cost", "session_id": sid},
            headers=ALICE,
        )
        assert cost.status_code == 404
        assert (
            client.get(f"/v1/sessions/{sid}/history", headers=ALICE).status_code == 404
        )


def test_a_bulk_deleted_routed_session_is_gone_in_catalog_mode(
    tmp_path: Path,
) -> None:
    app, _default, _beta = _app_and_hosts(tmp_path)
    with TestClient(app) as client:
        run = client.post("/v1/runs", json={"prompt": "go"}, headers=ALICE)
        assert run.status_code == 200
        sid = run.json()["session_id"]

        bulk = client.post(
            "/v1/sessions/bulk-delete",
            json={"session_ids": [sid], "confirm": True},
            headers=ALICE,
        )
        assert bulk.json() == {"deleted": [sid]}
        assert client.delete(f"/v1/sessions/{sid}", headers=ALICE).status_code == 404
        assert client.get(f"/v1/sessions/{sid}/cost", headers=ALICE).status_code == 404


def _seed_durable(host: LoopPlaneHost, principal: str) -> str:
    """A finished session in ``host``'s store that is neither live nor routed."""

    async def _discard(_event: object) -> None:
        return None

    outcome = asyncio.run(
        host.run([TextBlock(text="go")], _discard, principal_id=principal)
    )
    return str(outcome.session_id)


def _run(client, headers: dict[str, str], model: str | None = None) -> str:  # type: ignore[no-untyped-def]
    body: dict[str, object] = {"prompt": "go"}
    if model:
        body["model"] = model
    run = client.post("/v1/runs", json=body, headers=headers)
    assert run.status_code == 200
    return str(run.json()["session_id"])


def test_a_durable_catalog_host_session_is_found_by_the_host_scan(
    tmp_path: Path,
) -> None:
    app, _default, beta = _app_and_hosts(tmp_path)
    sid = _seed_durable(beta, "alice")
    with TestClient(app) as client:
        assert sid in _ids(client.get("/v1/sessions", headers=ALICE))
        assert (
            client.get(f"/v1/sessions/{sid}/history", headers=ALICE).status_code == 200
        )
        cost = client.get(f"/v1/sessions/{sid}/cost", headers=ALICE)
        assert cost.json() == {"session_id": sid, "usd_spent": "0.003000"}

        probes = [
            client.get(f"/v1/sessions/{sid}/cost", headers=BOB),
            client.get(f"/v1/sessions/{sid}/history", headers=BOB),
            client.get(f"/v1/sessions/{sid}/agent-controls", headers=BOB),
            client.patch(f"/v1/sessions/{sid}", json={"title": "x"}, headers=BOB),
            client.post(f"/v1/sessions/{sid}/star", headers=BOB),
            client.post(
                "/v1/commands",
                json={"command": "/cost", "session_id": sid},
                headers=BOB,
            ),
            client.delete(f"/v1/sessions/{sid}", headers=BOB),
        ]
        assert [p.status_code for p in probes] == [404] * len(probes)
        assert _ids(client.get("/v1/sessions", headers=BOB)) == []

        assert client.delete(f"/v1/sessions/{sid}", headers=ALICE).status_code == 200
        assert sid not in _ids(client.get("/v1/sessions", headers=ALICE))
        assert (
            client.get(f"/v1/sessions/{sid}/history", headers=ALICE).status_code == 404
        )


def test_a_run_on_a_catalog_model_is_listed_and_priced_by_its_host(
    tmp_path: Path,
) -> None:
    app, _default, _beta = _app_and_hosts(tmp_path)
    with TestClient(app) as client:
        sid = _run(client, ALICE, "beta")
        assert _ids(client.get("/v1/sessions", headers=ALICE)) == [sid]
        cost = client.get(f"/v1/sessions/{sid}/cost", headers=ALICE)
        assert cost.json() == {"session_id": sid, "usd_spent": "0.003000"}


def test_owner_bulk_delete_spans_hosts_in_request_order_without_duplicates(
    tmp_path: Path,
) -> None:
    app, _default, _beta = _app_and_hosts(tmp_path)
    with TestClient(app) as client:
        on_beta = _run(client, ALICE, "beta")
        on_default = _run(client, ALICE)
        bulk = client.post(
            "/v1/sessions/bulk-delete",
            json={
                "session_ids": [on_beta, on_default, on_beta, "nope"],
                "confirm": True,
            },
            headers=ALICE,
        )
        assert bulk.status_code == 200
        assert bulk.json() == {"deleted": [on_beta, on_default]}
        assert _ids(client.get("/v1/sessions", headers=ALICE)) == []


def test_search_never_returns_another_principals_sessions(tmp_path: Path) -> None:
    app, _default, beta = _app_and_hosts(tmp_path)
    _seed_durable(beta, "alice")
    with TestClient(app) as client:
        _run(client, ALICE)
        assert (
            len(
                _ids(client.get("/v1/sessions/search", params={"q": ""}, headers=ALICE))
            )
            == 2
        )
        assert (
            _ids(client.get("/v1/sessions/search", params={"q": ""}, headers=BOB)) == []
        )


def _bulk_delete(client, ids: list[str], headers: dict[str, str]) -> list[str]:  # type: ignore[no-untyped-def]
    response = client.post(
        "/v1/sessions/bulk-delete",
        json={"session_ids": ids, "confirm": True},
        headers=headers,
    )
    assert response.status_code == 200
    return list(response.json()["deleted"])


def _wait_for_free_host(client, model: str | None = None) -> str:  # type: ignore[no-untyped-def]
    # The live session closes in a background task, so the host is free a moment
    # after the answer. A host that stays occupied answers 409 until the deadline.
    params = {"model": model} if model else {}
    deadline = time.monotonic() + 10
    while True:
        opened = client.post("/v1/sessions", params=params, headers=ALICE)
        if opened.status_code == 200:
            return str(opened.json()["session_id"])
        assert opened.status_code == 409
        assert time.monotonic() < deadline, f"{model or 'the host'} stayed occupied"
        time.sleep(0.02)


def test_bulk_delete_stops_live_sessions_and_frees_their_hosts(
    tmp_path: Path,
) -> None:
    # Issue #136: the live entry was stopped after the delete, so the stop raised
    # and neither host could open another session.
    with make_client(_app(tmp_path)) as client:
        live = [_open(client, ALICE), _open(client, ALICE, "beta")]

        assert _bulk_delete(client, live, ALICE) == live

        listed = client.get("/v1/sessions", headers=ALICE).json()
        assert not {item["session_id"] for item in listed} & set(live)
        for model in ("alpha", "beta"):
            _wait_for_free_host(client, model)


@pytest.mark.parametrize("storage", [False, True])
def test_bulk_delete_frees_a_single_host(tmp_path: Path, storage: bool) -> None:
    host = build_test_host(
        tmp_path, model=multi_text_model("a"), tools=(), storage=storage
    )
    with make_client(create_app(host, authenticator=_tokens())) as client:
        live = _open(client, ALICE)

        assert _bulk_delete(client, [live], ALICE) == [live]

        assert client.get("/v1/sessions", headers=ALICE).json() == []
        _wait_for_free_host(client)


def test_bulk_delete_leaves_another_owners_live_session_running(
    tmp_path: Path,
) -> None:
    with make_client(_app(tmp_path)) as client:
        live = _open(client, ALICE)

        assert _bulk_delete(client, [live], BOB) == []

        again = client.post(
            f"/v1/sessions/{live}/submit", json={"prompt": "go"}, headers=ALICE
        )
        assert again.status_code == 200
        assert again.json()["session_id"] == live
        assert again.json()["termination_reason"] == "natural-completion"


def test_bulk_delete_leaves_a_live_session_it_does_not_delete(
    tmp_path: Path,
) -> None:
    # With durable storage a session has no record before its first message, so
    # the bulk delete does not cover it and must not stop it either.
    host = build_test_host(
        tmp_path, model=multi_text_model("a"), tools=(), storage=True
    )
    with make_client(create_app(host, authenticator=_tokens())) as client:
        opened = client.post("/v1/sessions", headers=ALICE)
        live = opened.json()["session_id"]

        assert _bulk_delete(client, [live], ALICE) == []

        turn = client.post(
            f"/v1/sessions/{live}/submit", json={"prompt": "go"}, headers=ALICE
        )
        assert turn.status_code == 200


def test_deleting_a_session_its_host_already_dropped_still_frees_the_host(
    tmp_path: Path,
) -> None:
    # A second delete can arrive while the first one's live entry is closing.
    host = _plain_host(tmp_path)
    with make_client(create_app(host, authenticator=_tokens())) as client:
        live = _open(client, ALICE)
        host.delete_session(live)

        assert _bulk_delete(client, [live], ALICE) == []
        again = client.delete(f"/v1/sessions/{live}", headers=ALICE)
        assert again.status_code == 200

        _wait_for_free_host(client)

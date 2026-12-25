"""``GET /v1/sessions/{id}/messages``: the owner reads what was said (ADR 0029 D1).

In-process only; no infinite SSE stream is read.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import threading
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

import anyio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from loopplane.checkpoint.records import (  # noqa: E402
    AssistantMessageRecord,
    AssistantMessageRecordPayload,
    SessionMetaPayload,
    SessionMetaRecord,
    TerminationRecord,
    TerminationRecordPayload,
    ToolResultRecord,
    ToolResultRecordPayload,
    UserInputRecord,
    UserInputRecordPayload,
)
from loopplane.errors import ErrorCategory, NormalizedError  # noqa: E402
from loopplane.host import (  # noqa: E402
    DocumentBlock,
    ImageBlock,
    LoopPlaneHost,
    TextBlock,
)
from loopplane.host.upload_tool import make_read_upload_tool  # noqa: E402
from loopplane.model import (  # noqa: E402
    ModelIncrement,
    ModelRequest,
    TextIncrement,
    TokenUsage,
    TurnEnd,
)
from loopplane.model.content import ToolCallBlock, ToolResultBlock  # noqa: E402
from loopplane.webapi import (  # noqa: E402
    AdmissionCoordinator,
    InMemoryAdmissionStore,
    TenantHostPool,
    create_app,
    token_authenticator,
)
from loopplane.webapi.app import ModelHost  # noqa: E402
from loopplane.webapi.contract_types import (  # noqa: E402
    api_response_contract_fixtures,
    validate_api_response_fixture,
)
from loopplane.webapi.routers import interaction  # noqa: E402
from loopplane.webapi.uploads import UploadStore  # noqa: E402
from tests.webapi_helpers import (  # noqa: E402
    build_test_host,
    make_client,
    multi_text_model,
    tool_then_text_model,
)

ALICE = {"Authorization": "Bearer tok-alice"}
BOB = {"Authorization": "Bearer tok-bob"}
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9"
    "awAAAABJRU5ErkJggg=="
)


def _auth() -> object:
    return token_authenticator({"tok-alice": "alice", "tok-bob": "bob"})


def _host(root: Path) -> LoopPlaneHost:
    root.mkdir(parents=True, exist_ok=True)
    return build_test_host(
        root, model=multi_text_model(*"abcdef"), tools=(), storage=True
    )


def _app(host: LoopPlaneHost, **options: Any):  # type: ignore[no-untyped-def]
    return create_app(host, authenticator=_auth(), **options)


def _run(client, headers: dict[str, str] = ALICE, **body: object) -> str:  # type: ignore[no-untyped-def]
    run = client.post("/v1/runs", json={"prompt": "go", **body}, headers=headers)
    assert run.status_code == 200, run.text
    return str(run.json()["session_id"])


def _open(client, headers: dict[str, str], model: str | None = None) -> str:  # type: ignore[no-untyped-def]
    params = {"model": model} if model else {}
    opened = client.post("/v1/sessions", params=params, headers=headers)
    assert opened.status_code == 200, opened.text
    return str(opened.json()["session_id"])


def _say(client, session_id: str, headers: dict[str, str] = ALICE) -> None:  # type: ignore[no-untyped-def]
    said = client.post(
        f"/v1/sessions/{session_id}/submit", json={"prompt": "go"}, headers=headers
    )
    assert said.status_code == 200, said.text


def _get(client, session_id: str, headers: dict[str, str] = ALICE):  # type: ignore[no-untyped-def]
    return client.get(f"/v1/sessions/{session_id}/messages", headers=headers)


def _read(client, session_id: str) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    response = _get(client, session_id)
    assert response.status_code == 200, response.text
    return response.json()


def _said(body: dict[str, Any]) -> list[tuple[str, str]]:
    """``(role, first text)`` of each message."""
    return [
        (item["role"], item["blocks"][0]["text"])
        for item in body["items"]
        if "role" in item
    ]


ONE_ANSWER = [("user", "go"), ("assistant", "a")]


def _ends(body: dict[str, Any]) -> list[str]:
    return [item["ended"] for item in body["items"] if "ended" in item]


class _SlowToGiveUp:
    """A model that answers only when released, also after a cancel."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        self.started.set()
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(self.release.wait, 10)
        yield TextIncrement(text="late")
        yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())


def _slow_host(root: Path, model: _SlowToGiveUp) -> LoopPlaneHost:
    root.mkdir(parents=True, exist_ok=True)
    return build_test_host(root, model=model, tools=(), storage=True)  # type: ignore[arg-type]


def _entry_removed(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Set once an opened conversation has left the list of open ones."""
    removed = threading.Event()
    run = interaction.run_session

    async def watched(*args: Any, **kwargs: Any) -> None:
        await run(*args, **kwargs)
        removed.set()

    monkeypatch.setattr(interaction, "run_session", watched)
    return removed


class _HeldRelease(InMemoryAdmissionStore):
    """Keeps a closing conversation listed until ``go`` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.go = threading.Event()

    async def release(self, grant_id: str, holder_id: str) -> None:
        await anyio.to_thread.run_sync(self.go.wait, 10)
        await super().release(grant_id, holder_id)


def test_the_owner_reads_the_conversation_after_a_restart(tmp_path: Path) -> None:
    with make_client(_app(_host(tmp_path))) as client:
        session_id = _run(client)

    with make_client(_app(_host(tmp_path))) as client:
        body = _read(client, session_id)

    validate_api_response_fixture("session_messages", body)
    assert (body["open"], body["stored"]) == (False, True)
    assert _said(body) == ONE_ANSWER
    end = body["items"][-1]
    assert set(end) == {"position", "recorded_at", "ended", "turns_taken"}
    assert (end["ended"], end["turns_taken"]) == ("natural-completion", 1)
    assert [item["position"] for item in body["items"]] == sorted(
        item["position"] for item in body["items"]
    )


def test_each_item_and_block_has_the_fields_of_the_contract(tmp_path: Path) -> None:
    host = build_test_host(tmp_path, model=tool_then_text_model(), storage=True)
    with make_client(_app(host)) as client:
        body = _read(client, _run(client))

    def shapes(items: list[Any]) -> dict[str, set[str]]:
        found: dict[str, set[str]] = {}
        for item in items:
            found[item.get("role", "end")] = set(item)
            for block in item.get("blocks", []):
                found[block["kind"]] = set(block)
        return found

    fixture = api_response_contract_fixtures()["session_messages"]
    wanted = shapes(fixture["items"])  # type: ignore[arg-type]
    answered = shapes(body["items"])
    assert answered == {name: wanted[name] for name in answered}
    assert set(answered) == {
        "user",
        "assistant",
        "tool",
        "end",
        "text",
        "tool-call",
        "tool-result",
    }


def test_only_the_owner_finds_the_conversation(tmp_path: Path) -> None:
    host = _host(tmp_path)

    async def discard(_event: object) -> None:
        return None

    ownerless = asyncio.run(host.run([TextBlock(text="go")], discard)).session_id
    with make_client(_app(host)) as client:
        session_id = _run(client)
        assert _get(client, session_id).status_code == 200

        for response in (
            _get(client, session_id, BOB),
            _get(client, "nobody"),
            _get(client, ownerless),
        ):
            assert (response.status_code, response.json()) == (
                404,
                {"detail": "not found"},
            )


def test_reading_needs_no_slot(tmp_path: Path) -> None:
    with make_client(_app(_host(tmp_path))) as client:
        session_id = _run(client)
        bobs = _open(client, BOB)
        assert client.post("/v1/sessions", headers=ALICE).status_code == 409

        assert _said(_read(client, session_id)) == ONE_ANSWER

        _say(client, bobs, BOB)


def test_open_is_true_only_while_the_conversation_is_open(tmp_path: Path) -> None:
    with make_client(_app(_host(tmp_path))) as client:
        session_id = _open(client, ALICE)
        fresh = _read(client, session_id)
        assert (fresh["open"], fresh["stored"], fresh["items"]) == (True, True, [])
        _say(client, session_id)
        rest = _read(client, session_id)
        assert (rest["open"], rest["running"]) == (True, False)

        client.post(f"/v1/sessions/{session_id}/cancel", headers=ALICE)

        stopped = _read(client, session_id)
        assert stopped["open"] is False
        assert _said(stopped) == ONE_ANSWER


def test_open_is_read_before_the_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A run that ends while the records are read must not look cut off.
    host = _host(tmp_path)
    read = host.list_session_messages

    def read_and_end(session_id: str) -> object:
        items = read(session_id)
        host.delete_session(session_id)
        return items

    with make_client(_app(host)) as client:
        session_id = _open(client, ALICE)
        _say(client, session_id)
        monkeypatch.setattr(host, "list_session_messages", read_and_end)

        assert _read(client, session_id)["open"] is True


def test_running_is_read_before_the_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The same for a run the host says is under way.
    host = _host(tmp_path)
    read = host.list_session_messages
    under_way = [True]

    def read_and_end(session_id: str) -> object:
        items = read(session_id)
        under_way[0] = False
        return items

    with make_client(_app(host)) as client:
        session_id = _open(client, ALICE)
        _say(client, session_id)
        monkeypatch.setattr(host, "is_running", lambda _id: under_way[0])
        monkeypatch.setattr(host, "list_session_messages", read_and_end)

        assert _read(client, session_id)["running"] is True


def test_a_host_without_storage_says_so(tmp_path: Path) -> None:
    host = build_test_host(tmp_path, model=multi_text_model("a"), tools=())
    with make_client(_app(host)) as client:
        session_id = _open(client, ALICE)
        _say(client, session_id)

        assert _read(client, session_id) == {
            "open": True,
            "running": False,
            "stored": False,
            "items": [],
        }


def test_a_catalog_host_conversation_is_read_from_its_host(tmp_path: Path) -> None:
    def app():  # type: ignore[no-untyped-def]
        default = _host(tmp_path / "default")
        models = {
            "alpha": ModelHost(label="Alpha", host=default),
            "beta": ModelHost(label="Beta", host=_host(tmp_path / "beta")),
        }
        return _app(default, models=models)

    with make_client(app()) as client:
        session_id = _open(client, ALICE, "beta")
        _say(client, session_id)
        assert _said(_read(client, session_id)) == ONE_ANSWER
        assert _get(client, session_id, BOB).status_code == 404

    with make_client(app()) as client:
        assert _said(_read(client, session_id)) == ONE_ANSWER
        assert _get(client, session_id, BOB).status_code == 404


def test_with_a_host_pool_the_conversation_is_read(tmp_path: Path) -> None:
    pool = TenantHostPool(lambda: _host(tmp_path))
    with make_client(_app(_host(tmp_path), host_pool=pool)) as client:
        session_id = _open(client, ALICE)
        _say(client, session_id)
        running = _read(client, session_id)
        assert (running["open"], _said(running)) == (True, ONE_ANSWER)

        client.post(f"/v1/sessions/{session_id}/cancel", headers=ALICE)

        stopped = _read(client, session_id)
        assert (stopped["open"], _said(stopped)) == (False, ONE_ANSWER)


def test_a_listed_conversation_is_read_from_the_pool_host_that_holds_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    numbers = count()
    pool = TenantHostPool(lambda: _host(tmp_path / f"pool-{next(numbers)}"))
    store = _HeldRelease()
    removed = _entry_removed(monkeypatch)
    app = _app(
        _host(tmp_path / "default"),
        host_pool=pool,
        admission=AdmissionCoordinator(store),
    )
    with make_client(app) as client:
        session_id = _open(client, ALICE)
        _say(client, session_id)
        running = _read(client, session_id)
        assert (running["open"], _said(running)) == (True, ONE_ANSWER)

        client.post(f"/v1/sessions/{session_id}/cancel", headers=ALICE)

        closing = _read(client, session_id)
        assert (closing["open"], _said(closing)) == (False, ONE_ANSWER)

        store.go.set()
        assert removed.wait(10)
        # The known limit of separate stores (ADR 0029): from here on only the
        # default host is asked, which has no records.
        assert _get(client, session_id).status_code == 404


def test_a_conversation_deleted_while_it_closes_is_not_found(tmp_path: Path) -> None:
    store = _HeldRelease()
    app = _app(_host(tmp_path), admission=AdmissionCoordinator(store))
    with make_client(app) as client:
        session_id = _open(client, ALICE)
        _say(client, session_id)
        deleted = client.delete(f"/v1/sessions/{session_id}", headers=ALICE)
        assert deleted.status_code == 200

        response = _get(client, session_id)
        store.go.set()

        assert (response.status_code, response.json()) == (404, {"detail": "not found"})


def test_a_cancelled_run_that_is_still_ending_is_running(tmp_path: Path) -> None:
    model = _SlowToGiveUp()
    with (
        make_client(_app(_slow_host(tmp_path, model))) as client,
        ThreadPoolExecutor(1) as other,
    ):
        session_id = _open(client, ALICE)
        said = other.submit(_say, client, session_id)
        try:
            assert model.started.wait(10)
            busy = _read(client, session_id)
            assert (busy["open"], busy["running"]) == (True, True)

            client.post(f"/v1/sessions/{session_id}/cancel", headers=ALICE)

            ending = _read(client, session_id)
            assert (ending["open"], ending["running"], _ends(ending)) == (
                False,
                True,
                [],
            )
        finally:
            model.release.set()
        said.exception(10)

        done = _read(client, session_id)
        assert (done["running"], _ends(done)) == (False, ["cancelled"])


def test_a_run_on_a_pool_host_is_running_after_its_entry_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _SlowToGiveUp()
    removed = _entry_removed(monkeypatch)
    pool = TenantHostPool(lambda: _slow_host(tmp_path, model))
    with (
        make_client(_app(_host(tmp_path), host_pool=pool)) as client,
        ThreadPoolExecutor(1) as other,
    ):
        session_id = _open(client, ALICE)
        said = other.submit(_say, client, session_id)
        try:
            assert model.started.wait(10)
            client.post(f"/v1/sessions/{session_id}/cancel", headers=ALICE)
            assert removed.wait(10)

            ending = _read(client, session_id)
            assert (ending["open"], ending["running"], _ends(ending)) == (
                False,
                True,
                [],
            )
        finally:
            model.release.set()
        said.exception(10)

        done = _read(client, session_id)
        assert (done["running"], _ends(done)) == (False, ["cancelled"])


@pytest.mark.parametrize("catalog", [False, True])
def test_a_run_without_an_open_conversation_is_running(
    tmp_path: Path, catalog: bool
) -> None:
    model = _SlowToGiveUp()
    options: dict[str, Any] = {}
    if catalog:
        # One store for both: the default host lists the run, another one has it.
        default = _host(tmp_path)
        options["models"] = {
            "alpha": ModelHost(label="Alpha", host=default),
            "beta": ModelHost(label="Beta", host=_slow_host(tmp_path, model)),
        }
    else:
        default = _slow_host(tmp_path, model)
    body = {"model": "beta"} if catalog else {}

    with (
        make_client(_app(default, **options)) as client,
        ThreadPoolExecutor(1) as other,
    ):
        ran = other.submit(_run, client, **body)
        try:
            assert model.started.wait(10)
            listed = client.get("/v1/sessions", headers=ALICE).json()
            session_id = listed[0]["session_id"]

            busy = _read(client, session_id)
            assert (busy["open"], busy["running"], _ends(busy)) == (False, True, [])
        finally:
            model.release.set()
        ran.result(10)

        done = _read(client, session_id)
        assert (done["running"], _ends(done)) == (False, ["natural-completion"])


def test_a_run_stays_running_when_its_conversation_is_resumed(tmp_path: Path) -> None:
    model = _SlowToGiveUp()
    with (
        make_client(_app(_slow_host(tmp_path, model))) as client,
        ThreadPoolExecutor(1) as other,
    ):
        ran = other.submit(_run, client)
        try:
            assert model.started.wait(10)
            listed = client.get("/v1/sessions", headers=ALICE).json()
            session_id = listed[0]["session_id"]
            resumed = client.post(f"/v1/sessions/{session_id}/resume", headers=ALICE)
            assert resumed.status_code == 200

            assert _read(client, session_id)["running"] is True
        finally:
            model.release.set()
        ran.result(10)

        done = _read(client, session_id)
        assert (done["running"], _ends(done)) == (False, ["natural-completion"])


def test_stored_records_are_answered_in_order_and_by_their_kind(tmp_path: Path) -> None:
    handoff = json.dumps(
        {
            "type": "loopplane_upload_reference",
            "reference": "ref-1",
            "reader": "read_upload",
        },
        separators=(",", ":"),
    )
    at = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)

    def envelope(sequence: int) -> dict[str, Any]:
        return {"session_id": "stored", "sequence": sequence, "recorded_at": at}

    records = {
        1: SessionMetaRecord(
            **envelope(1),
            payload=SessionMetaPayload(created_at=at, principal_id="alice"),
        ),
        2: UserInputRecord(
            **envelope(2),
            payload=UserInputRecordPayload(
                blocks=[
                    DocumentBlock(
                        media="UEFQRVI=", format="application/pdf", name="plan.pdf"
                    ),
                    TextBlock(text=handoff),
                    TextBlock(text="read them"),
                    # What a ``user_prompt_submit`` hook adds.
                    TextBlock(text="added by a hook"),
                ]
            ),
        ),
        3: AssistantMessageRecord(
            **envelope(3),
            payload=AssistantMessageRecordPayload(
                blocks=[
                    TextBlock(text=handoff),
                    ToolCallBlock(call_id="c1", tool_name="draw", input={}),
                ]
            ),
        ),
        4: ToolResultRecord(
            **envelope(4),
            payload=ToolResultRecordPayload(
                block=ToolResultBlock(
                    call_id="c1",
                    outcome="failure",
                    outputs=[ImageBlock(media="UElDVFVSRQ==", format="image/png")],
                    error=NormalizedError(
                        category=ErrorCategory.EXECUTION, reason="it failed"
                    ),
                )
            ),
        ),
        5: TerminationRecord(
            **envelope(5),
            payload=TerminationRecordPayload(reason="cancelled", turns_taken=1),
        ),
    }
    host = _host(tmp_path)

    async def write() -> None:
        store = host._assembled.checkpoint_store
        assert store is not None
        for sequence in (1, 5, 3, 2, 4):
            await store.append(records[sequence])

    asyncio.run(write())
    with make_client(_app(host)) as client:
        items = _read(client, "stored")["items"]

    assert [item["position"] for item in items] == [2, 3, 4, 5]
    assert items[0]["blocks"] == [
        {"kind": "document", "format": "application/pdf", "name": "plan.pdf"},
        {"kind": "attached-file"},
        {"kind": "text", "text": "read them"},
        {"kind": "text", "text": "added by a hook"},
    ]
    assert items[1]["blocks"][0] == {"kind": "text", "text": handoff}
    assert items[2]["blocks"] == [
        {
            "kind": "tool-result",
            "call_id": "c1",
            "outcome": "failure",
            "outputs": [{"kind": "image", "format": "image/png"}],
            "error": {"category": "execution", "reason": "it failed"},
            "artifact_reference": None,
        }
    ]


def test_reading_is_not_subject_to_admission(tmp_path: Path) -> None:
    pool = TenantHostPool(lambda: _host(tmp_path))
    admission = AdmissionCoordinator(InMemoryAdmissionStore())
    app = _app(_host(tmp_path), host_pool=pool, admission=admission)
    with make_client(app) as client:
        session_id = _run(client)
        _open(client, ALICE)
        assert client.post("/v1/sessions", headers=ALICE).status_code == 409
        admission.begin_drain()

        assert _said(_read(client, session_id)) == ONE_ANSWER


def test_an_uploaded_file_is_named_and_typed_json_is_kept(tmp_path: Path) -> None:
    store = UploadStore(tmp_path / "uploads")
    host = build_test_host(
        tmp_path,
        model=multi_text_model("a", "b", "c"),
        tools=(make_read_upload_tool(store.read),),
        storage=True,
    )
    app = _app(host, uploads=store, default_accepts_media=True)
    with make_client(app) as client:

        def upload(name: str, content: bytes) -> dict[str, str]:
            sent = client.post(
                "/v1/uploads",
                params={"name": name},
                content=content,
                headers=ALICE,
            )
            return {"reference": sent.json()["reference"]}

        attached = [upload("shot.png", _PNG), upload("notes.txt", b"plain text")]
        with_files = _read(client, _run(client, uploads=attached))["items"][0]
        # The same JSON typed by a person is their own words.
        typed = json.dumps(
            {
                "type": "loopplane_upload_reference",
                "reference": attached[1]["reference"],
                "reader": "read_upload",
            },
            separators=(",", ":"),
        )
        as_typed = _read(client, _run(client, prompt=typed))["items"][0]
        after_a_file = _read(client, _run(client, prompt=typed, uploads=attached[1:]))[
            "items"
        ][0]

    assert with_files["blocks"] == [
        {"kind": "image", "format": "image/png"},
        {"kind": "attached-file"},
        {"kind": "text", "text": "go"},
    ]
    assert as_typed["blocks"] == [{"kind": "text", "text": typed}]
    assert after_a_file["blocks"] == [
        {"kind": "attached-file"},
        {"kind": "text", "text": typed},
    ]


@pytest.mark.parametrize("failing", ["load", "list_sessions"])
def test_a_failing_store_is_a_general_500(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failing: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    host = _host(tmp_path)
    store = host._assembled.checkpoint_store
    with TestClient(_app(host), raise_server_exceptions=False) as client:
        broken, other = _run(client), _run(client)
        work = getattr(store, failing)

        def fail(*args: object) -> object:
            if args in ((), (broken,)):
                raise OSError("private/path")
            return work(*args)

        with monkeypatch.context() as patch:
            patch.setattr(store, failing, fail)
            failed = _get(client, broken)
            assert (failed.status_code, failed.json()) == (
                500,
                {"detail": "internal error"},
            )
            if failing == "load":
                assert _get(client, other).status_code == 200

        assert _get(client, other).status_code == 200
    assert "a conversation could not be read (OSError)" in caplog.text
    assert "private/path" not in caplog.text


def test_history_stays_metadata_only(tmp_path: Path) -> None:
    with make_client(_app(_host(tmp_path))) as client:
        session_id = _run(client)
        assert _said(_read(client, session_id)) == ONE_ANSWER

        history = client.get(f"/v1/sessions/{session_id}/history", headers=ALICE)

    assert history.json() == [
        {"role": "user", "block_count": 1},
        {"role": "assistant", "block_count": 1},
    ]

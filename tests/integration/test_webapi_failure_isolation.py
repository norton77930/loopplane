"""What goes wrong in one web conversation is answered there, and every other
conversation goes on.

The app runs here in the test's own event loop, with its lifespan in a task of its
own as under a real server. ``TestClient`` would wait for good for an opener that is
never answered; here ``_serving`` ends the whole test instead.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import anyio
import anyio.abc
import httpx
import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402

from loopplane.context import RunContext  # noqa: E402
from loopplane.host import (  # noqa: E402
    ApprovalPolicy,
    LoopPlaneHost,
    PlatformFairnessRejected,
    RuntimeConfig,
    StorageConfig,
    ToolSpec,
)
from loopplane.model import (  # noqa: E402
    OutputBlock,
    ScriptedModel,
    ScriptedTurn,
    TextBlock,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    ToolDescriptor,
)
from loopplane.pricing import PricingRate, PricingTable  # noqa: E402
from loopplane.webapi import (  # noqa: E402
    AdmissionCoordinator,
    InMemoryAdmissionStore,
    TenantHostPool,
    create_app,
    token_authenticator,
)
from loopplane.webapi.admission import admission_http  # noqa: E402
from loopplane.webapi.routers import interaction  # noqa: E402
from loopplane.webapi.sessions import (  # noqa: E402
    SessionEntry,
    run_session,
    start_contained,
)
from tests.integration.webapi_live_helpers import bearer  # noqa: E402
from tests.webapi_helpers import build_test_host, multi_text_model  # noqa: E402

pytestmark = pytest.mark.anyio

ALICE = bearer("tok-alice")
BOB = bearer("tok-bob")
BUSY = (409, {"detail": "a run is already active"})
NOT_FOUND = (404, {"detail": "not found"})
INTERNAL = (500, {"detail": "internal error"})
GONE_FRAME = {"type": "error", "payload": {"detail": "not found"}}

# --- the app under test ------------------------------------------------------


@asynccontextmanager
async def _serving(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    stop = anyio.Event()

    async def lifespan(*, task_status: anyio.abc.TaskStatus[None]) -> None:
        try:
            async with app.router.lifespan_context(app):
                task_status.started()
                await stop.wait()
        except Exception:
            # A server logs it and goes on answering, so the requests must show it.
            return

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    with anyio.fail_after(30):
        async with (
            anyio.create_task_group() as tasks,
            httpx.AsyncClient(transport=transport, base_url="http://app/v1") as client,
        ):
            await tasks.start(lifespan)
            try:
                yield client
            finally:
                stop.set()


class _Live:
    """One live channel of a conversation, driven message by message."""

    def __init__(
        self,
        send: Callable[[dict[str, object]], Awaitable[None]],
        receive: Callable[[], Awaitable[dict[str, object]]],
    ) -> None:
        self.send = send
        self._receive = receive

    async def answer(self) -> dict[str, object]:
        """The next frame that is no event of a run."""
        while True:
            frame = await self._receive()
            if frame["type"] != "event":
                return frame

    async def approval(self) -> object:
        """The id of the next approval a run asks for."""
        while True:
            payload = (await self._receive())["payload"]
            assert isinstance(payload, dict)
            if payload.get("type") == "approval-requested":
                return payload["payload"]["request_id"]

    async def ask(self, kind: str, **payload: object) -> dict[str, object]:
        await self.send({"type": kind, "payload": payload})
        return await self.answer()


@asynccontextmanager
async def _live(
    app: FastAPI, client: httpx.AsyncClient, session_id: str, who: dict[str, str]
) -> AsyncIterator[_Live]:
    issued = await client.post(f"/sessions/{session_id}/live-ticket", headers=who)
    to_app, app_receives = anyio.create_memory_object_stream[dict[str, object]](50)
    app_sends, from_app = anyio.create_memory_object_stream[dict[str, object]](1000)
    path = f"/v1/sessions/{session_id}/live"
    scope = {
        "type": "websocket",
        "scheme": "ws",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": f"ticket={issued.json()['ticket']}".encode(),
        "headers": [],
        "subprotocols": [],
        "client": ("test", 1),
        "server": ("app", 80),
    }

    async def connection() -> None:
        # Closed however the connection ends, so a dead one is an ``EndOfStream``.
        async with app_sends:
            try:
                await app(scope, app_receives.receive, app_sends.send)
            except Exception:
                return

    async def send(message: dict[str, object]) -> None:
        await to_app.send({"type": "websocket.receive", "text": json.dumps(message)})

    async def receive() -> dict[str, object]:
        while True:
            frame = await from_app.receive()
            if frame["type"] == "websocket.send":
                return json.loads(str(frame["text"]))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(connection)
        await to_app.send({"type": "websocket.connect"})
        channel = _Live(send, receive)
        assert (await channel.answer())["type"] == "ready"
        yield channel
        await to_app.send({"type": "websocket.disconnect", "code": 1000})


def _auth() -> object:
    return token_authenticator({"tok-alice": "alice", "tok-bob": "bob"})


def _admission() -> AdmissionCoordinator:
    return AdmissionCoordinator(InMemoryAdmissionStore())


def _host(tmp_path: Path) -> LoopPlaneHost:
    return build_test_host(
        tmp_path, model=multi_text_model(*"abcdef"), tools=(), storage=True
    )


def _pool(tmp_path: Path) -> TenantHostPool:
    """Each person on a host of their own, so two conversations can be open."""
    return TenantHostPool(lambda: _host(tmp_path))


def _pooled_app(tmp_path: Path, pool: TenantHostPool, **options: object) -> FastAPI:
    return create_app(
        _host(tmp_path),
        host_pool=pool,
        authenticator=_auth(),
        **options,  # type: ignore[arg-type]
    )


def _answer(response: httpx.Response) -> tuple[int, object]:
    is_json = response.headers.get("content-type", "").startswith("application/json")
    return response.status_code, response.json() if is_json else response.text


async def _open(client: httpx.AsyncClient, who: dict[str, str]) -> str:
    opened = await client.post("/sessions", headers=who)
    assert opened.status_code == 200, opened.text
    return str(opened.json()["session_id"])


async def _say(
    client: httpx.AsyncClient, session_id: str, who: dict[str, str]
) -> tuple[int, object]:
    said = await client.post(
        f"/sessions/{session_id}/submit", json={"prompt": "go"}, headers=who
    )
    status, body = _answer(said)
    return status, body["termination_reason"] if status == 200 else body  # type: ignore[index]


ANSWERED = (200, "natural-completion")


class _Gate:
    """A tool that stays inside until it is let go."""

    def __init__(self, name: str = "gate") -> None:
        self.inside = anyio.Event()
        self.go = anyio.Event()
        self.folders: list[Path] = []
        self.spec = ToolSpec(
            descriptor=ToolDescriptor(
                name=name,
                description="Wait.",
                input_schema={"type": "object", "properties": {}},
                read_only=True,
            ),
            handler=self._handle,
        )

    async def _handle(
        self, call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        self.folders.append(context.working_scope)
        self.inside.set()
        await self.go.wait()
        return [TextBlock(text="done")]


def _gated_model(tool: str = "gate", *, messages: int = 1) -> ScriptedModel:
    """Every message calls the tool once and then ends."""
    usage = TokenUsage(input_tokens=1000, output_tokens=1000)
    return ScriptedModel(
        script=[
            turn
            for number in range(messages)
            for turn in (
                ScriptedTurn(
                    increments=[
                        TextIncrement(text="using a tool"),
                        ToolCallRequest(call_id=f"c{number}", tool_name=tool, input={}),
                    ],
                    stop_reason="tool-use",
                    usage=usage,
                ),
                ScriptedTurn(increments=[TextIncrement(text="done")], usage=usage),
            )
        ],
        context_capacity=100_000,
    )


# --- opening and closing -----------------------------------------------------


async def test_a_busy_host_is_a_conflict_for_the_opener_only(tmp_path: Path) -> None:
    app = create_app(_host(tmp_path), authenticator=_auth(), admission=_admission())
    async with _serving(app) as client:
        bobs = await _open(client, BOB)
        assert await _say(client, bobs, BOB) == ANSWERED

        refused = await client.post("/sessions", headers=ALICE)
        assert _answer(refused) == BUSY

        assert await _say(client, bobs, BOB) == ANSWERED
        await client.post(f"/sessions/{bobs}/cancel", headers=BOB)
        assert await _say(client, await _open(client, ALICE), ALICE) == ANSWERED


async def test_a_full_local_cap_behind_admission_is_a_conflict(tmp_path: Path) -> None:
    # A grant can expire while the work it covered is still ending, so the local
    # cap can be the one that refuses.
    pool = _pool(tmp_path)
    async with _serving(_pooled_app(tmp_path, pool, admission=_admission())) as client:
        bobs = await _open(client, BOB)
        async with pool.in_flight("alice"):
            refused = await client.post("/sessions", headers=ALICE)
        assert _answer(refused) == BUSY
        assert await _say(client, bobs, BOB) == ANSWERED
        await _open(client, ALICE)


@pytest.mark.parametrize("admitted", [False, True])
@pytest.mark.parametrize(
    "error",
    [
        # What an unavailable capability store raises is a RuntimeError too, and
        # "busy" would make the page offer to end the other conversation.
        RuntimeError("store unavailable"),
        OSError("disk"),
        KeyError("lost"),
        ExceptionGroup("two", [OSError("disk")]),
    ],
    ids=lambda error: type(error).__name__,
)
async def test_an_error_while_opening_is_a_general_500_for_the_opener_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, admitted: bool
) -> None:
    async def fail(principal_id: str | None) -> None:
        raise error

    pool = _pool(tmp_path)
    manager = pool.host_for("alice")._assembled.capability_manager
    admission = _admission() if admitted else None
    async with _serving(_pooled_app(tmp_path, pool, admission=admission)) as client:
        bobs = await _open(client, BOB)
        with monkeypatch.context() as patch:
            patch.setattr(manager, "activate_principal", fail)
            failed = await client.post("/sessions", headers=ALICE)
        assert _answer(failed) == INTERNAL

        assert await _say(client, bobs, BOB) == ANSWERED
        assert await _say(client, await _open(client, ALICE), ALICE) == ANSWERED


async def test_an_error_while_closing_stays_with_the_conversation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closing = anyio.Event()

    def fail(session_id: str) -> None:
        closing.set()
        raise OSError("disk")

    pool = _pool(tmp_path)
    controller = pool.host_for("alice")._assembled.controller
    async with _serving(_pooled_app(tmp_path, pool)) as client:
        bobs = await _open(client, BOB)
        alices = await _open(client, ALICE)
        with monkeypatch.context() as patch:
            patch.setattr(controller, "on_reviewer_disconnect", fail)
            stopped = await client.post(f"/sessions/{alices}/cancel", headers=ALICE)
            assert stopped.status_code == 200
            await closing.wait()

        assert await _say(client, bobs, BOB) == ANSWERED
        assert await _say(client, alices, ALICE) == NOT_FOUND
        assert await _say(client, await _open(client, ALICE), ALICE) == ANSWERED


class _AlicesGrantsEnd(InMemoryAdmissionStore):
    """Renews nothing for alice once ``over`` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.over = anyio.Event()
        self.released = anyio.Event()

    async def heartbeat(self, grant_id: str, holder_id: str, *, ttl: timedelta) -> bool:
        if self.over.is_set() and self._grants[grant_id].principal_id == "alice":
            return False
        return await super().heartbeat(grant_id, holder_id, ttl=ttl)

    async def release(self, grant_id: str, holder_id: str) -> None:
        await super().release(grant_id, holder_id)
        self.released.set()


async def test_a_lost_grant_ends_only_its_own_conversation(tmp_path: Path) -> None:
    store = _AlicesGrantsEnd()
    # Renewed every second; long enough not to expire on a busy machine.
    admission = AdmissionCoordinator(store, ttl_seconds=3)
    app = _pooled_app(tmp_path, _pool(tmp_path), admission=admission)
    async with _serving(app) as client:
        bobs = await _open(client, BOB)
        alices = await _open(client, ALICE)
        async with _live(app, client, alices, ALICE) as channel:
            store.over.set()
            await store.released.wait()
            store.over = anyio.Event()  # the next one lasts
            assert await channel.ask("submit", prompt="go") == GONE_FRAME

        assert await _say(client, bobs, BOB) == ANSWERED
        assert await _say(client, alices, ALICE) == NOT_FOUND
        assert await _say(client, await _open(client, ALICE), ALICE) == ANSWERED


async def test_an_opener_cancelled_before_it_was_ready_is_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opening = anyio.Event()

    async def never(principal_id: str | None) -> None:
        opening.set()
        await anyio.sleep_forever()

    host = _host(tmp_path)
    manager = host._assembled.capability_manager
    monkeypatch.setattr(manager, "activate_principal", never)
    ready, box = anyio.Event(), {}
    with anyio.fail_after(10):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(run_session, host, {}, ready, box, "alice")
            await opening.wait()
            tasks.cancel_scope.cancel()

    assert ready.is_set()
    assert admission_http(box["error"]) == (500, "internal error")


async def test_contained_work_logs_its_error_by_type_and_ends_with_the_app(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ended = anyio.Event()

    async def fail(message: str) -> None:
        raise ExceptionGroup(message, [OSError(message)])

    async def wait() -> None:
        try:
            await anyio.sleep_forever()
        finally:
            ended.set()

    async with anyio.create_task_group() as tasks:
        start_contained(tasks, fail, "secret")
        start_contained(tasks, wait)
        await anyio.wait_all_tasks_blocked()
        assert not ended.is_set()
        tasks.cancel_scope.cancel()
    assert ended.is_set()
    assert caplog.messages == ["work of a conversation failed (ExceptionGroup)"]


# --- one-off runs behind admission -------------------------------------------


@pytest.mark.parametrize("admitted", [False, True])
async def test_runs_name_the_reason_with_and_without_admission(
    tmp_path: Path, admitted: bool
) -> None:
    admission = _admission() if admitted else None
    app = create_app(_host(tmp_path), authenticator=_auth(), admission=admission)

    async def ask(**body: str) -> list[tuple[int, object]]:
        return [
            _answer(await client.post(path, headers=ALICE, json=body))
            for path in ("/runs", "/runs/events")
        ]

    def refused(status: int, detail: str) -> list[tuple[int, object]]:
        frame = f'event: error\ndata: {{"detail":"{detail}"}}\n\n'
        return [(status, {"detail": detail}), (200, frame)]

    async with _serving(app) as client:
        assert await ask(prompt="x", permission_mode="accept-edits") == refused(
            400, "permission mode unavailable"
        )
        await _open(client, BOB)
        assert await ask(prompt="x") == refused(409, "a run is already active")


# --- using a conversation over HTTP ------------------------------------------


async def test_a_second_submit_during_a_run_is_a_conflict(tmp_path: Path) -> None:
    gate = _Gate()
    host = build_test_host(tmp_path, model=_gated_model(), tools=(gate.spec,))
    first: list[tuple[int, object]] = []
    async with _serving(create_app(host, authenticator=_auth())) as client:
        session_id = await _open(client, ALICE)

        async def say() -> None:
            first.append(await _say(client, session_id, ALICE))

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(say)
            await gate.inside.wait()
            assert await _say(client, session_id, ALICE) == BUSY
            gate.go.set()
    assert first == [ANSWERED]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("submit", {"prompt": "go"}),
        ("cancel", None),
        ("approvals/x", {"allow": True}),
        ("questions/x", {"answers": ["x"]}),
    ],
)
async def test_a_deleted_conversation_is_not_found_before_its_entry_ends(
    tmp_path: Path, path: str, body: dict[str, object] | None
) -> None:
    host = _host(tmp_path)
    async with _serving(create_app(host, authenticator=_auth())) as client:
        session_id = await _open(client, ALICE)
        host.delete_session(session_id)
        asked = await client.post(
            f"/sessions/{session_id}/{path}", headers=ALICE, json=body
        )
        assert _answer(asked) == NOT_FOUND


async def test_stopping_a_deleted_conversation_still_frees_the_host(
    tmp_path: Path,
) -> None:
    host = _host(tmp_path)
    async with _serving(create_app(host, authenticator=_auth())) as client:
        session_id = await _open(client, ALICE)
        host.delete_session(session_id)
        await client.post(f"/sessions/{session_id}/cancel", headers=ALICE)
        await _open(client, BOB)


async def test_an_unexpected_error_of_a_message_stays_a_general_500(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A KeyError alone does not say that the conversation is gone.
    async def fail(*args: object, **kwargs: object) -> None:
        raise KeyError("lost")

    host = _host(tmp_path)
    async with _serving(create_app(host, authenticator=_auth())) as client:
        session_id = await _open(client, ALICE)
        with monkeypatch.context() as patch:
            patch.setattr(host._assembled.controller, "drive", fail)
            status, body = await _say(client, session_id, ALICE)
        assert (status, "lost" in str(body)) == (500, False)
        assert await _say(client, session_id, ALICE) == ANSWERED


# --- using a conversation over the live channel ------------------------------

LIVE_USES: list[tuple[str, dict[str, object]]] = [
    ("submit", {"prompt": "go"}),
    ("abort", {}),
    ("approval_decision", {"request_id": "x", "allow": True}),
    ("question_answer", {"request_id": "x", "answers": []}),
]


async def test_the_channel_of_a_deleted_conversation_answers_not_found(
    tmp_path: Path,
) -> None:
    app = _pooled_app(tmp_path, _pool(tmp_path))
    async with _serving(app) as client:
        bobs = await _open(client, BOB)
        alices = await _open(client, ALICE)
        async with _live(app, client, alices, ALICE) as channel:
            deleted = await client.delete(f"/sessions/{alices}", headers=ALICE)
            assert deleted.status_code == 200
            for kind, payload in LIVE_USES:
                assert await channel.ask(kind, **payload) == GONE_FRAME, kind

        assert await _say(client, bobs, BOB) == ANSWERED
        assert await _say(client, await _open(client, ALICE), ALICE) == ANSWERED


async def test_the_channel_of_a_conversation_deleted_on_the_host_answers_not_found(
    tmp_path: Path,
) -> None:
    # Nothing closes its entry then.
    host = _host(tmp_path)
    app = create_app(host, authenticator=_auth())
    async with _serving(app) as client:
        session_id = await _open(client, ALICE)
        async with _live(app, client, session_id, ALICE) as channel:
            host.delete_session(session_id)
            for kind, payload in LIVE_USES:
                assert await channel.ask(kind, **payload) == GONE_FRAME, kind


async def test_the_channel_of_a_stopped_conversation_runs_nothing(
    tmp_path: Path,
) -> None:
    app = create_app(_host(tmp_path), authenticator=_auth(), sse_replay_buffer=50)
    async with _serving(app) as client:
        alices = await _open(client, ALICE)
        assert await _say(client, alices, ALICE) == ANSWERED
        before = await client.get(f"/sessions/{alices}/history", headers=ALICE)
        async with _live(app, client, alices, ALICE) as channel:
            await client.post(f"/sessions/{alices}/cancel", headers=ALICE)
            bobs = await _open(client, BOB)
            for kind, payload in LIVE_USES * 2:
                assert await channel.ask(kind, **payload) == GONE_FRAME, kind
        after = await client.get(f"/sessions/{alices}/history", headers=ALICE)
        assert after.json() == before.json()
        assert await _say(client, bobs, BOB) == ANSWERED


class _ReleasesLate(InMemoryAdmissionStore):
    """Holds a release open, so a stopped conversation stays registered."""

    def __init__(self) -> None:
        super().__init__()
        self.releasing = anyio.Event()
        self.finish = anyio.Event()

    async def release(self, grant_id: str, holder_id: str) -> None:
        self.releasing.set()
        await self.finish.wait()
        await super().release(grant_id, holder_id)


class _AlicesGrantsEndLate(_AlicesGrantsEnd, _ReleasesLate):
    """The same when it was a lost grant that ended it."""


@pytest.mark.parametrize("lost", [False, True], ids=["stopped", "lost-grant"])
async def test_a_closing_conversation_runs_nothing(tmp_path: Path, lost: bool) -> None:
    # Its host is free by then, and may already belong to somebody else.
    store = _AlicesGrantsEndLate()
    admission = AdmissionCoordinator(store, ttl_seconds=3)
    host = _host(tmp_path)
    app = create_app(host, authenticator=_auth(), admission=admission)
    async with _serving(app) as client:
        session_id = await _open(client, ALICE)
        async with _live(app, client, session_id, ALICE) as channel:
            if lost:
                store.over.set()
            else:
                await client.post(f"/sessions/{session_id}/cancel", headers=ALICE)
            await store.releasing.wait()
            for kind, payload in LIVE_USES:
                assert await channel.ask(kind, **payload) == GONE_FRAME, kind
            assert await _say(client, session_id, ALICE) == NOT_FOUND
            assert not host.history_snapshot(session_id)
            store.finish.set()


async def test_a_message_overtaken_by_a_stop_runs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Checked when it arrived, stopped before its work started.
    registry: dict[str, SessionEntry] = {}
    start = interaction.start_contained

    async def capture(host: object, sessions: object, *args: object, **kw: object):
        nonlocal registry
        registry = sessions  # type: ignore[assignment]
        await run_session(host, sessions, *args, **kw)  # type: ignore[arg-type]

    def stop_first(tasks: object, work: object, *args: object) -> None:
        for entry in registry.values():
            entry.close.set()
        start(tasks, work, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(interaction, "run_session", capture)
    monkeypatch.setattr(interaction, "start_contained", stop_first)
    app = create_app(_host(tmp_path), authenticator=_auth())
    async with _serving(app) as client:
        session_id = await _open(client, ALICE)
        async with _live(app, client, session_id, ALICE) as channel:
            assert await channel.ask("submit", prompt="go") == GONE_FRAME


async def test_a_submit_during_a_run_is_named_on_the_channel(tmp_path: Path) -> None:
    gate = _Gate()
    host = build_test_host(tmp_path, model=_gated_model(), tools=(gate.spec,))
    app = create_app(host, authenticator=_auth())
    async with _serving(app) as client:
        session_id = await _open(client, ALICE)
        async with _live(app, client, session_id, ALICE) as channel:
            await channel.send({"type": "submit", "payload": {"prompt": "go"}})
            await gate.inside.wait()
            assert await channel.ask("submit", prompt="again") == {
                "type": "error",
                "payload": {"detail": "a run is already active"},
            }
            gate.go.set()
            assert await channel.ask("abort") == {
                "type": "notice",
                "payload": {"aborted": True},
            }


@pytest.mark.parametrize(
    ("error", "detail"),
    [
        (PlatformFairnessRejected("quota"), "capacity exceeded"),
        (ValueError("mode"), "permission mode unavailable"),
        (RuntimeError("secret"), "internal error"),
        (KeyError("secret"), "internal error"),
        (ExceptionGroup("secret", [OSError("disk")]), "internal error"),
    ],
    ids=lambda value: type(value).__name__,
)
async def test_a_failed_message_is_named_on_the_channel_and_stays_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, detail: str
) -> None:
    async def fail(*args: object, **kwargs: object) -> None:
        raise error

    pool = _pool(tmp_path)
    controller = pool.host_for("alice")._assembled.controller
    app = _pooled_app(tmp_path, pool)
    async with _serving(app) as client:
        bobs = await _open(client, BOB)
        alices = await _open(client, ALICE)
        async with _live(app, client, alices, ALICE) as channel:
            with monkeypatch.context() as patch:
                patch.setattr(controller, "drive", fail)
                assert await channel.ask("submit", prompt="go") == {
                    "type": "error",
                    "payload": {"detail": detail},
                }
        assert await _say(client, alices, ALICE) == ANSWERED
        assert await _say(client, bobs, BOB) == ANSWERED


# --- /resume on an open conversation -----------------------------------------


async def test_resume_during_a_run_changes_nothing(tmp_path: Path) -> None:
    gate = _Gate()
    folder = tmp_path / "work"
    folder.mkdir()
    rate = PricingRate(input_rate=Decimal("0.001"), output_rate=Decimal("0.001"))
    host = LoopPlaneHost(
        RuntimeConfig(
            model=_gated_model(messages=2),
            tools=(gate.spec,),
            storage=StorageConfig(root=tmp_path / "store"),
            pricing_table=PricingTable(rates={"m": rate}),
            model_id="m",
            per_session_usd=Decimal("1000"),
        ),
        working_scope=folder,
    )
    async with _serving(create_app(host, authenticator=_auth())) as client:
        session_id = await _open(client, ALICE)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(_say, client, session_id, ALICE)
            await gate.inside.wait()
            resumed = await client.post(f"/sessions/{session_id}/resume", headers=ALICE)
            assert _answer(resumed) == (200, {"resolved": True})
            gate.go.set()
        assert await _say(client, session_id, ALICE) == ANSWERED
        cost = await client.get(f"/sessions/{session_id}/cost", headers=ALICE)

    store = host._assembled.checkpoint_store
    assert store is not None
    records, problems = store.load(session_id)
    numbers = Counter(record.sequence for record in records)
    assert {
        "folders": gate.folders,
        "cost": Decimal(cost.json()["usd_spent"]),
        "numbers used twice": [n for n, times in numbers.items() if times > 1],
        "problems": problems,
    } == {
        "folders": [folder, folder],
        "cost": Decimal(8),  # four turns of 2000 tokens
        "numbers used twice": [],
        "problems": [],
    }


async def test_resume_keeps_a_pending_approval_answerable(tmp_path: Path) -> None:
    gate = _Gate()
    gate.go.set()
    host = build_test_host(
        tmp_path,
        model=_gated_model(),
        tools=(gate.spec,),
        approval=ApprovalPolicy(ask=frozenset({"gate"})),
        storage=True,
    )
    app = create_app(host, authenticator=_auth(), sse_replay_buffer=50)
    async with _serving(app) as client:
        session_id = await _open(client, ALICE)
        async with (
            _live(app, client, session_id, ALICE) as channel,
            anyio.create_task_group() as tasks,
        ):
            tasks.start_soon(_say, client, session_id, ALICE)
            request_id = await channel.approval()
            await client.post(f"/sessions/{session_id}/resume", headers=ALICE)
            answered = await client.post(
                f"/sessions/{session_id}/approvals/{request_id}",
                json={"allow": True},
                headers=ALICE,
            )
            assert _answer(answered) == (200, {"resolved": True})
    assert gate.inside.is_set()


async def test_resume_of_a_deleted_conversation_is_not_found(tmp_path: Path) -> None:
    # Deleted, but its entry has not ended yet.
    host = _host(tmp_path)
    async with _serving(create_app(host, authenticator=_auth())) as client:
        session_id = await _open(client, ALICE)
        assert await _say(client, session_id, ALICE) == ANSWERED
        host.delete_session(session_id)
        resumed = await client.post(f"/sessions/{session_id}/resume", headers=ALICE)
        assert _answer(resumed) == NOT_FOUND

"""Unit 071: durable replay store integration with the session stream."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

import anyio
import pytest

pytest.importorskip("fastapi")

from loopplane.cli.remote import StreamCursor, parse_frame  # noqa: E402
from loopplane.events.emitter import EventSink  # noqa: E402
from loopplane.host import LoopPlaneHost, Session  # noqa: E402
from loopplane.model import TextBlock  # noqa: E402
from loopplane.webapi import (  # noqa: E402
    EventReplayStore,
    FileEventReplayStore,
    SqliteEventReplayStore,
    create_app,
    token_authenticator,
)
from loopplane.webapi.live import (  # noqa: E402
    latest_sequence,
    replay_event_messages,
)
from loopplane.webapi.sessions import (  # noqa: E402
    SessionEntry,
    frame_sequence,
    reconnect_stream,
    replay_store_stream,
    run_session,
)
from tests.replay_helpers import file_replay_store, replay_record  # noqa: E402
from tests.webapi_helpers import (  # noqa: E402
    allow_all,
    build_test_host,
    make_client,
    multi_text_model,
)

ALICE = {"Authorization": "Bearer tok-alice"}
BOB = {"Authorization": "Bearer tok-bob"}


def _tokens() -> object:
    return token_authenticator({"tok-alice": "alice", "tok-bob": "bob"})


@pytest.mark.anyio
async def test_run_session_appends_frames_to_replay_store(tmp_path: Path) -> None:
    host = build_test_host(tmp_path, model=multi_text_model("alpha"), tools=())
    store = file_replay_store(tmp_path / "replay")
    sessions: dict = {}
    ready = anyio.Event()
    box: dict[str, str] = {}

    async with anyio.create_task_group() as tg:
        tg.start_soon(
            run_session,
            host,
            sessions,
            ready,
            box,
            "owner-1",
            False,
            False,
            0,
            store,
        )
        await ready.wait()
        entry = sessions[box["sid"]]
        await entry.session.submit([TextBlock(text="go")])
        entry.close.set()

    records, problems = store.load_after(box["sid"], "owner-1", 0, limit=100)

    assert problems == []
    assert records
    assert [record.sequence for record in records] == sorted(
        record.sequence for record in records
    )
    assert all(
        record.frame.startswith(f"id: {record.sequence}\n") for record in records
    )


def test_app_replays_stored_frames_for_owned_session(tmp_path: Path) -> None:
    host = build_test_host(
        tmp_path / "host", model=multi_text_model("seed"), storage=True, tools=()
    )
    store = file_replay_store(tmp_path / "replay")

    async def seed_session() -> str:
        outcome = await host.run(
            [TextBlock(text="seed")],
            lambda event: None,
            principal_id="anyone",
        )
        for sequence in range(1, 4):
            await store.append(
                replay_record(
                    sequence,
                    session_id=outcome.session_id,
                    principal_id="anyone",
                )
            )
        return outcome.session_id

    session_id = anyio.run(seed_session)

    with make_client(
        create_app(
            host,
            authenticator=allow_all,
            event_replay_store=store,
            event_replay_poll_interval_seconds=0,
            event_replay_idle_polls=1,
        )
    ) as client:
        response = client.get(
            f"/v1/sessions/{session_id}/events",
            headers={"Last-Event-ID": "1"},
        )

    assert response.status_code == 200
    assert response.text == "id: 2\ndata: e2\n\nid: 3\ndata: e3\n\n"


def test_app_without_replay_store_keeps_non_live_events_not_found(
    tmp_path: Path,
) -> None:
    host = build_test_host(
        tmp_path / "host", model=multi_text_model("seed"), storage=True, tools=()
    )

    async def seed_session() -> str:
        outcome = await host.run(
            [TextBlock(text="seed")],
            lambda event: None,
            principal_id="anyone",
        )
        return outcome.session_id

    session_id = anyio.run(seed_session)

    with make_client(create_app(host, authenticator=allow_all)) as client:
        response = client.get(
            f"/v1/sessions/{session_id}/events",
            headers={"Last-Event-ID": "1"},
        )

    assert response.status_code == 404


def test_replay_events_are_owner_scoped(tmp_path: Path) -> None:
    host = build_test_host(
        tmp_path / "host", model=multi_text_model("seed"), storage=True, tools=()
    )
    store = file_replay_store(tmp_path / "replay")

    with make_client(
        create_app(
            host,
            authenticator=_tokens(),
            event_replay_store=store,
            event_replay_poll_interval_seconds=0,
            event_replay_idle_polls=1,
        )
    ) as client:
        session_id = client.post(
            "/v1/runs", json={"prompt": "go"}, headers=ALICE
        ).json()["session_id"]
        anyio.run(
            store.append,
            replay_record(1, session_id=session_id, principal_id="alice"),
        )

        denied = client.get(
            f"/v1/sessions/{session_id}/events",
            headers={**BOB, "Last-Event-ID": "0"},
        )
        allowed = client.get(
            f"/v1/sessions/{session_id}/events",
            headers={**ALICE, "Last-Event-ID": "0"},
        )

    assert denied.status_code == 404
    assert denied.json() == {"detail": "not found"}
    assert "alice" not in denied.text
    assert allowed.status_code == 200
    assert allowed.text == "id: 1\ndata: e1\n\n"


def test_delete_session_removes_replay_records(tmp_path: Path) -> None:
    host = build_test_host(
        tmp_path / "host", model=multi_text_model("seed"), storage=True, tools=()
    )
    store = file_replay_store(tmp_path / "replay")

    with make_client(
        create_app(host, authenticator=_tokens(), event_replay_store=store)
    ) as client:
        session_id = client.post(
            "/v1/runs", json={"prompt": "go"}, headers=ALICE
        ).json()["session_id"]
        anyio.run(
            store.append,
            replay_record(1, session_id=session_id, principal_id="alice"),
        )

        assert (
            client.delete(f"/v1/sessions/{session_id}", headers=ALICE).status_code
            == 200
        )

    assert store.load_after(session_id, "alice", 0, limit=10) == ([], [])


# --- a resumed conversation (ADR 0029 D5) -----------------------------------
# No route opens an old conversation yet, so the web layer's own run_session gets a
# host whose next session is the old one.


class _Reopening:
    def __init__(self, host: LoopPlaneHost, session_id: str, scope: Path) -> None:
        self._host = host
        self._session_id = session_id
        self._scope = scope

    def session(
        self, sink: EventSink, *, principal_id: str, model: str | None = None
    ) -> AbstractAsyncContextManager[Session]:
        return self._host.resume_session(
            self._session_id, sink, principal_id=principal_id, working_scope=self._scope
        )


@asynccontextmanager
async def _web_session(
    host: LoopPlaneHost | _Reopening,
    *,
    ring: int = 0,
    store: EventReplayStore | None = None,
) -> AsyncIterator[SessionEntry]:
    sessions: dict[str, SessionEntry] = {}
    ready = anyio.Event()
    box: dict[str, str] = {}
    async with anyio.create_task_group() as tg:
        tg.start_soon(
            run_session, host, sessions, ready, box, "alice", False, False, ring, store
        )
        await ready.wait()
        entry = sessions[box["sid"]]
        try:
            yield entry
        finally:
            entry.close.set()


async def _send(entry: SessionEntry) -> list[str]:
    """One message; the frames that the live stream carried for it."""
    await entry.session.submit([TextBlock(text="go")])
    count = entry.events.statistics().current_buffer_used
    return [entry.events.receive_nowait() for _ in range(count)]


def _numbers(frames: list[str]) -> list[int]:
    numbers = [frame_sequence(frame) for frame in frames]
    assert None not in numbers
    return [number for number in numbers if number is not None]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "make_store",
    [
        lambda root, window: FileEventReplayStore(root, max_events_per_session=window),
        lambda root, window: SqliteEventReplayStore(
            root / "replay.sqlite3", max_events_per_session=window
        ),
    ],
    ids=["file", "sqlite"],
)
async def test_a_full_replay_store_takes_the_frames_of_a_resumed_conversation(
    tmp_path: Path, make_store: Callable[[Path, int], EventReplayStore]
) -> None:
    host = build_test_host(
        tmp_path, model=multi_text_model("one", "two", "three"), storage=True, tools=()
    )
    window = 6
    store = make_store(tmp_path / "replay", window)
    async with _web_session(host, store=store) as entry:
        first = [*await _send(entry), *await _send(entry)]
        session_id = entry.session.session_id
    last = _numbers(first)[-1]
    assert len(first) > window

    async with _web_session(_Reopening(host, session_id, tmp_path), store=store) as new:
        second = await _send(new)
    assert len(second) < window

    def stored(after: int) -> list[str]:
        records, problems = store.load_after(session_id, "alice", after, limit=100)
        assert problems == []
        return [record.frame for record in records]

    assert stored(last) == second
    assert stored(0) == [*first, *second][-window:]
    tail = replay_store_stream(
        store,
        session_id,
        "alice",
        str(last),
        limit=2,
        poll_interval_seconds=0,
        idle_polls=1,
    )
    assert [frame async for frame in tail] == second


@pytest.mark.anyio
async def test_a_client_with_its_last_number_gets_a_resumed_conversation_once(
    tmp_path: Path,
) -> None:
    host = build_test_host(
        tmp_path, model=multi_text_model("one", "two"), storage=True, tools=()
    )
    async with _web_session(host, ring=50) as entry:
        first = await _send(entry)
        session_id = entry.session.session_id
    last = _numbers(first)[-1]

    connected: list[str] = []
    async with _web_session(_Reopening(host, session_id, tmp_path), ring=50) as new:

        async def client() -> None:
            async for frame in reconnect_stream(
                new.replay_buffer, str(last), new.events
            ):
                connected.append(frame)

        async with anyio.create_task_group() as tg:
            tg.start_soon(client)
            # Reading the live stream, not the backlog, when the message comes.
            while not new.events.statistics().tasks_waiting_receive:
                await anyio.lowlevel.checkpoint()
            await new.session.submit([TextBlock(text="go")])
            new.close.set()

    assert new.replay_buffer is not None
    second = [frame for _, frame in new.replay_buffer]
    assert '"run-terminated"' in second[-1]
    assert connected == second

    came_back = reconnect_stream(new.replay_buffer, str(last), new.events)
    assert [frame async for frame in came_back] == second

    messages = replay_event_messages(new.replay_buffer, last)
    assert [message["sequence"] for message in messages] == _numbers(second)
    newest = latest_sequence(new.replay_buffer)
    assert replay_event_messages(new.replay_buffer, newest) == []

    cursor = StreamCursor(last_sequence=last)
    for frame in second:
        sequence, event = parse_frame(frame)
        assert event is not None
        assert cursor.accepts(sequence)
        cursor.advance(sequence)
        assert not cursor.accepts(sequence)

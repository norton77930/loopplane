"""``POST /v1/sessions/{id}/open``: an old conversation takes messages again
(ADR 0029 D2 to D6 and D16). Which host and model it gets is in
``test_webapi_reopen_hosts.py``.

The app runs in the test's own event loop with real hosts and stores; only the model
is scripted.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402

from loopplane.cli.remote import (  # noqa: E402
    RemoteClient,
    RemoteEndpoint,
    StreamCursor,
)
from loopplane.hooks import (  # noqa: E402
    HookDispatcher,
    HookRegistry,
    LifecyclePoint,
)
from loopplane.host import ApprovalPolicy, LoopPlaneHost, TextBlock  # noqa: E402
from loopplane.ledger import FileUsdLedger  # noqa: E402
from loopplane.pricing import PricingRate, PricingTable  # noqa: E402
from loopplane.webapi import (  # noqa: E402
    AdmissionCoordinator,
    EventReplayStore,
    FileEventReplayStore,
    InMemoryAdmissionStore,
    SqliteEventReplayStore,
    create_app,
)
from loopplane.webapi.routers import interaction  # noqa: E402
from loopplane.webapi.sessions import SessionEntry, run_session  # noqa: E402
from tests.integration.webapi_live_helpers import live, serving  # noqa: E402
from tests.integration.webapi_reopen_helpers import (  # noqa: E402
    ANSWERED,
    BUSY,
    FULL,
    INTERNAL,
    NOT_FOUND,
    STILL_ENDING,
    FolderTool,
    HeldAdmission,
    Person,
    TalkingModel,
    auth,
    keep,
    make_host,
    opened,
    record_numbers,
    until,
)
from tests.webapi_helpers import build_test_host, multi_text_model  # noqa: E402

pytestmark = pytest.mark.anyio

_backends = pytest.mark.parametrize("backend", ["file", "sqlite"])


def _app(host: LoopPlaneHost, **options: Any) -> FastAPI:
    return create_app(host, authenticator=auth(), **options)  # type: ignore[arg-type]


async def _ignore(_event: object) -> None:
    return None


# --- the conversation goes on ------------------------------------------------


@_backends
@pytest.mark.parametrize("restarted", [False, True], ids=["stopped", "restarted"])
async def test_an_old_conversation_takes_messages_again(
    tmp_path: Path, backend: str, restarted: bool
) -> None:
    model = TalkingModel()
    host = make_host(tmp_path, model, backend=backend)
    app = _app(host)
    async with serving(app) as client:
        session_id = await Person(client).talked("remember lantern")
    if restarted:
        host = make_host(tmp_path, model, backend=backend)
        app = _app(host)

    async with serving(app) as client:
        alice = Person(client)
        assert await alice.say(session_id) == NOT_FOUND
        assert await alice.reopen(session_id) == opened(session_id)
        assert await alice.say(session_id, "which word?") == ANSWERED
        _, listed = await alice.ask("GET", "/sessions")

    assert model.last_request() == [
        ("user", ["remember lantern"]),
        ("assistant", ["ok"]),
        ("user", ["which word?"]),
    ]
    assert [item["session_id"] for item in listed] == [session_id]
    numbers = record_numbers(host, session_id)
    assert numbers == list(range(1, len(numbers) + 1))


async def test_an_open_conversation_stays_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = make_host(tmp_path, TalkingModel())
    openings = _count_openings(host, monkeypatch)
    # Not even admission is asked.
    admission = AdmissionCoordinator(InMemoryAdmissionStore())
    async with serving(_app(host, admission=admission)) as client:
        alice = Person(client)
        session_id = await alice.new()
        admission.begin_drain()

        assert await alice.reopen(session_id) == opened(session_id)
        assert await Person(client, "bob").reopen(session_id) == NOT_FOUND
        assert await alice.say(session_id) == ANSWERED
    assert openings == []


def _count_openings(host: LoopPlaneHost, patch: pytest.MonkeyPatch) -> list[str]:
    """The ids of the old conversations that ``host`` is asked to open."""
    asked: list[str] = []
    resume = host.resume_session

    def counted(session_id: str, *args: Any, **options: Any) -> Any:
        asked.append(session_id)
        return resume(session_id, *args, **options)

    patch.setattr(host, "resume_session", counted)
    return asked


async def test_four_requests_at_once_open_it_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = make_host(tmp_path, TalkingModel())
    openings = _count_openings(host, monkeypatch)
    answers: list[Any] = []
    async with serving(_app(host)) as client:
        alice = Person(client)
        session_id = await alice.talked()
        async with anyio.create_task_group() as tasks:
            for _ in range(4):
                tasks.start_soon(keep, answers, alice.reopen(session_id))
        assert await alice.say(session_id) == ANSWERED
    assert answers == [opened(session_id)] * 4
    assert openings == [session_id]


async def test_only_the_owner_can_open_it(tmp_path: Path) -> None:
    host = make_host(tmp_path, TalkingModel())
    ownerless = await host.run([TextBlock(text="go")], _ignore)
    async with serving(_app(host)) as client:
        alice, bob = Person(client), Person(client, "bob")
        alices, deleted = await alice.talked(), await alice.talked()
        await alice.ask("DELETE", f"/sessions/{deleted}")
        never_used = await alice.new()
        await alice.close(never_used)

        assert await bob.reopen(alices) == NOT_FOUND
        for session_id in ("unknown", ownerless.session_id, deleted, never_used):
            assert await alice.reopen(session_id) == NOT_FOUND
        await bob.new()


async def test_a_host_that_stores_nothing_has_no_old_conversation(
    tmp_path: Path,
) -> None:
    host = build_test_host(tmp_path, model=multi_text_model("a", "b"), tools=())
    async with serving(_app(host)) as client:
        alice, bob = Person(client), Person(client, "bob")
        session_id = await alice.talked()
        # Before anything that is busy: a client would offer to end that for it.
        await bob.new()

        assert await alice.reopen(session_id) == NOT_FOUND


# --- waiting for the earlier opening -----------------------------------------


@_backends
async def test_stop_and_open_at_once_waits_for_the_run(
    tmp_path: Path, backend: str
) -> None:
    model = TalkingModel()
    host = make_host(tmp_path, model, backend=backend)
    said: list[Any] = []
    answers: list[Any] = []
    async with serving(_app(host)) as client:
        alice = Person(client)
        session_id = await alice.new()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(keep, said, alice.say(session_id, "slow"))
            await model.started.wait()
            await alice.stop(session_id)
            tasks.start_soon(keep, answers, alice.reopen(session_id))
            await anyio.wait_all_tasks_blocked()
            assert answers == []
            model.release.set()
        assert (said, answers) == ([(200, "cancelled")], [opened(session_id)])
        assert await alice.say(session_id) == ANSWERED

    numbers = record_numbers(host, session_id)
    assert numbers == list(range(1, len(numbers) + 1))


async def test_past_the_limit_it_says_so_and_a_later_request_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(interaction, "REOPEN_WAIT_SECONDS", 0.05)
    model = TalkingModel()
    answers: list[Any] = []
    async with serving(_app(make_host(tmp_path, model))) as client:
        alice, bob = Person(client), Person(client, "bob")
        session_id = await alice.new()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(alice.say, session_id, "slow")
            await model.started.wait()
            await alice.stop(session_id)
            # The time spent behind another request counts too.
            for _ in range(2):
                tasks.start_soon(keep, answers, alice.reopen(session_id))
            await until(lambda: len(answers) == 2)
            assert answers == [STILL_ENDING] * 2
            # Nothing was taken: the host is free for somebody else.
            bobs = await bob.talked()
            model.release.set()

        assert await alice.reopen(session_id) == opened(session_id)
        assert await alice.say(session_id) == ANSWERED
        await alice.close(session_id)
        assert await bob.reopen(bobs) == opened(bobs)


async def test_somebody_else_does_not_wait_for_a_conversation_that_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Longer than the test may take: whoever waits gets no answer.
    monkeypatch.setattr(interaction, "REOPEN_WAIT_SECONDS", 600)
    model = TalkingModel()
    async with serving(_app(make_host(tmp_path, model))) as client:
        alice, bob = Person(client), Person(client, "bob")
        session_id = await alice.new()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(alice.say, session_id, "slow")
            await model.started.wait()
            await alice.stop(session_id)
            assert await bob.reopen(session_id) == NOT_FOUND
            # The same once it is no longer in the list of open ones.
            await anyio.wait_all_tasks_blocked()
            assert await bob.reopen(session_id) == NOT_FOUND
            model.release.set()


async def test_the_time_behind_another_opening_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(interaction, "REOPEN_WAIT_SECONDS", 0.2)
    store = HeldAdmission()
    app = _app(
        make_host(tmp_path, TalkingModel()), admission=AdmissionCoordinator(store)
    )
    answers: list[Any] = []
    async with serving(app) as client:
        alice = Person(client)
        session_id = await alice.talked()
        store.hold = "take"
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(keep, answers, alice.reopen(session_id))
            await store.reached.wait()
            assert await alice.reopen(session_id) == STILL_ENDING
            store.go.set()
        assert answers == [opened(session_id)]


async def test_a_conversation_that_still_closes_does_not_count_as_open(
    tmp_path: Path,
) -> None:
    store = HeldAdmission()
    app = _app(
        make_host(tmp_path, TalkingModel()), admission=AdmissionCoordinator(store)
    )
    answers: list[Any] = []
    async with serving(app) as client:
        alice = Person(client)
        session_id = await alice.new()
        assert await alice.say(session_id) == ANSWERED
        store.hold = "release"
        await alice.stop(session_id)
        async with anyio.create_task_group() as tasks:
            await store.reached.wait()
            tasks.start_soon(keep, answers, alice.reopen(session_id))
            await anyio.wait_all_tasks_blocked()
            assert answers == []
            store.go.set()
        assert answers == [opened(session_id)]
        assert await alice.say(session_id) == ANSWERED
        await alice.close(session_id)
        await Person(client, "bob").new()


async def test_a_run_without_an_open_conversation_is_waited_for(
    tmp_path: Path,
) -> None:
    model = TalkingModel()
    host = make_host(tmp_path, model)
    answers: list[Any] = []
    async with serving(_app(host)) as client:
        alice = Person(client)
        async with anyio.create_task_group() as tasks:
            run = {"json": {"prompt": "slow"}}
            tasks.start_soon(lambda: alice.ask("POST", "/runs", **run))
            await model.started.wait()
            ((session_id,),) = [[item.session_id] for item in host.list_sessions()]
            tasks.start_soon(keep, answers, alice.reopen(session_id))
            await anyio.wait_all_tasks_blocked()
            assert answers == []
            model.release.set()
        assert answers == [opened(session_id)]


@pytest.mark.parametrize("in_time", [True, False])
async def test_a_delete_while_it_waits_is_not_found_and_final(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_time: bool
) -> None:
    if not in_time:
        monkeypatch.setattr(interaction, "REOPEN_WAIT_SECONDS", 0.2)
    model = TalkingModel()
    host = make_host(tmp_path, model)
    answers: list[Any] = []
    async with serving(_app(host)) as client:
        alice = Person(client)
        session_id = await alice.new()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(alice.say, session_id, "slow")
            await model.started.wait()
            await alice.stop(session_id)
            tasks.start_soon(keep, answers, alice.reopen(session_id))
            await anyio.wait_all_tasks_blocked()
            deleted = await alice.ask("DELETE", f"/sessions/{session_id}")
            assert deleted == (200, {"resolved": True})
            if in_time:
                model.release.set()
            await until(lambda: answers)
            model.release.set()
        assert answers == [NOT_FOUND]
        assert record_numbers(host, session_id) == []
        assert await alice.ask("GET", "/sessions") == (200, [])
        await Person(client, "bob").new()


async def test_an_ended_opening_removes_only_its_own_entry(tmp_path: Path) -> None:
    host = make_host(tmp_path, TalkingModel())
    sessions: dict[str, SessionEntry] = {}
    ready, box = anyio.Event(), {}
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(run_session, host, sessions, ready, box, "alice")
        await ready.wait()
        own = sessions[box["sid"]]
        later = SessionEntry(own.session, own.events, anyio.Event(), "alice")
        sessions[box["sid"]] = later
        own.close.set()
    assert sessions == {box["sid"]: later}


# --- a request that goes away ------------------------------------------------


async def test_a_request_cancelled_while_it_waits_leaves_nothing(
    tmp_path: Path,
) -> None:
    model = TalkingModel()
    async with serving(_app(make_host(tmp_path, model))) as client:
        alice = Person(client)
        session_id = await alice.new()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(alice.say, session_id, "slow")
            await model.started.wait()
            await alice.stop(session_id)
            async with anyio.create_task_group() as gone:
                for _ in range(2):  # one polls, one waits for its turn
                    gone.start_soon(alice.reopen, session_id)
                await anyio.wait_all_tasks_blocked()
                gone.cancel_scope.cancel()
            model.release.set()

        # Nothing was taken: the host is free for somebody else.
        bob = Person(client, "bob")
        bobs = await bob.new()
        await bob.close(bobs)
        assert await alice.reopen(session_id) == opened(session_id)
        assert await alice.say(session_id) == ANSWERED


async def test_a_request_cancelled_while_it_opens_leaves_an_open_conversation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = HeldAdmission()
    host = make_host(tmp_path, TalkingModel())
    openings = _count_openings(host, monkeypatch)
    answers: list[Any] = []
    app = _app(host, admission=AdmissionCoordinator(store))
    async with serving(app) as client:
        alice = Person(client)
        session_id = await alice.talked()
        store.hold = "take"
        async with anyio.create_task_group() as gone:
            gone.start_soon(alice.reopen, session_id)
            await store.reached.wait()
            gone.cancel_scope.cancel()
        async with anyio.create_task_group() as tasks:
            # The opening is still under way, so the next request waits for it.
            tasks.start_soon(keep, answers, alice.reopen(session_id))
            await anyio.wait_all_tasks_blocked()
            assert answers == []
            store.go.set()
        assert answers == [opened(session_id)]
        assert openings == [session_id]
        assert await alice.say(session_id) == ANSWERED
        await alice.close(session_id)
        await Person(client, "bob").new()


@pytest.mark.parametrize("first", ["resume", "open"])
async def test_resume_and_open_take_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    note = FolderTool()
    (tmp_path / "note.txt").write_text("from the folder", encoding="utf-8")
    host = make_host(tmp_path, TalkingModel(), tools=(note.spec,))
    inside, go = anyio.Event(), anyio.Event()
    answers: list[Any] = []
    async with serving(_app(host)) as client:
        alice = Person(client)
        session_id = await alice.talked()

        async def wait_once(principal_id: str | None) -> None:
            if not inside.is_set():
                inside.set()
                await go.wait()

        manager = host._assembled.capability_manager
        monkeypatch.setattr(manager, "activate_principal", wait_once)
        second = "open" if first == "resume" else "resume"
        async with anyio.create_task_group() as tasks:
            for step in (first, second):
                asked = alice.ask("POST", f"/sessions/{session_id}/{step}")
                tasks.start_soon(keep, answers, asked)
                await inside.wait()
                await anyio.wait_all_tasks_blocked()
            assert answers == []
            go.set()
        assert [status for status, _ in answers] == [200, 200]

        # What the opening works with was not replaced behind its back.
        assert await alice.say(session_id, "use note") == ANSWERED
    assert note.read == ["from the folder"]


# --- a failed opening --------------------------------------------------------


@dataclass
class _Trouble:
    """What a kind of failure needs to get in the way of alice's opening."""

    host: LoopPlaneHost
    admission: AdmissionCoordinator
    bob: Person
    patch: pytest.MonkeyPatch

    def store(self) -> object:
        return self.host._assembled.checkpoint_store


@asynccontextmanager
async def _busy(trouble: _Trouble) -> AsyncIterator[None]:
    bobs = await trouble.bob.new()
    yield
    assert await trouble.bob.say(bobs) == ANSWERED
    await trouble.bob.close(bobs)


@asynccontextmanager
async def _draining(trouble: _Trouble) -> AsyncIterator[None]:
    trouble.admission.begin_drain()
    yield
    trouble.admission.end_drain()


def _raises(
    target: Callable[[_Trouble], object], name: str, error: Exception, *, sync: bool
) -> Callable[[_Trouble], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def broken(trouble: _Trouble) -> AsyncIterator[None]:
        def fail(*_args: object, **_options: object) -> None:
            raise error

        async def fail_async(*_args: object, **_options: object) -> None:
            raise error

        with trouble.patch.context() as patch:
            patch.setattr(target(trouble), name, fail if sync else fail_async)
            yield

    return broken


def _manager(trouble: _Trouble) -> object:
    return trouble.host._assembled.capability_manager


def _controller(trouble: _Trouble) -> object:
    return trouble.host._assembled.controller


@pytest.mark.parametrize(
    ("trouble", "answer"),
    [
        pytest.param(_busy, BUSY, id="busy"),
        pytest.param(_draining, FULL, id="draining"),
        pytest.param(
            _raises(_Trouble.store, "load", OSError("private/path"), sync=True),
            INTERNAL,
            id="records-unreadable",
        ),
        pytest.param(
            _raises(_Trouble.store, "list_sessions", OSError("disk"), sync=True),
            INTERNAL,
            id="list-unreadable",
        ),
        pytest.param(
            # A KeyError alone does not say that the conversation is gone.
            _raises(_manager, "activate_principal", KeyError("lost"), sync=False),
            INTERNAL,
            id="lost-key",
        ),
        pytest.param(
            _raises(_manager, "activate_principal", RuntimeError("no"), sync=False),
            INTERNAL,
            id="runtime-error",
        ),
        pytest.param(
            # With the place on the host and the grant taken.
            _raises(_controller, "resume", OSError("disk"), sync=False),
            INTERNAL,
            id="loading-fails",
        ),
    ],
)
async def test_after_a_failed_opening_everybody_can_go_on(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    trouble: Callable[[_Trouble], AbstractAsyncContextManager[None]],
    answer: tuple[int, object],
) -> None:
    host = make_host(tmp_path, TalkingModel())
    admission = AdmissionCoordinator(InMemoryAdmissionStore())
    async with serving(_app(host, admission=admission)) as client:
        alice, bob = Person(client), Person(client, "bob")
        session_id = await alice.talked()
        async with trouble(_Trouble(host, admission, bob, monkeypatch)):
            assert await alice.reopen(session_id) == answer

        await bob.talked()
        assert await alice.reopen(session_id) == opened(session_id)
        assert await alice.say(session_id) == ANSWERED


async def test_a_record_that_disappears_while_it_opens_is_not_found(
    tmp_path: Path,
) -> None:
    store = HeldAdmission()
    host = make_host(tmp_path, TalkingModel())
    app = _app(host, admission=AdmissionCoordinator(store))
    answers: list[Any] = []
    async with serving(app) as client:
        alice = Person(client)
        session_id = await alice.talked()
        store.hold = "take"
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(keep, answers, alice.reopen(session_id))
            await store.reached.wait()
            await alice.ask("DELETE", f"/sessions/{session_id}")
            store.go.set()
        assert answers == [NOT_FOUND]
        assert record_numbers(host, session_id) == []
        assert await alice.say(await alice.new()) == ANSWERED


# --- what the opening works with ---------------------------------------------


async def test_a_tool_works_in_the_folder_of_the_host(tmp_path: Path) -> None:
    note = FolderTool()
    (tmp_path / "note.txt").write_text("from the folder", encoding="utf-8")
    host = make_host(tmp_path, TalkingModel(), tools=(note.spec,))
    assert Path.cwd() != tmp_path
    async with serving(_app(host)) as client:
        alice = Person(client)
        session_id = await alice.talked("use note")
        await alice.reopen(session_id)
        assert await alice.say(session_id, "use note") == ANSWERED
    assert note.read == ["from the folder"] * 2


async def test_the_cost_starts_again_and_the_month_goes_on(tmp_path: Path) -> None:
    rate = PricingRate(input_rate=Decimal("0.001"), output_rate=Decimal("0.001"))
    host = make_host(
        tmp_path,
        TalkingModel(),
        pricing_table=PricingTable(rates={"m": rate}),
        model_id="m",
        per_session_usd=Decimal(3),
        per_user_monthly_usd=Decimal(1000),
        usd_ledger=FileUsdLedger(tmp_path / "ledger"),
    )
    async with serving(_app(host)) as client:
        alice = Person(client)

        async def spent(session_id: str) -> tuple[Decimal, Decimal]:
            _, cost = await alice.ask("GET", f"/sessions/{session_id}/cost")
            _, month = await alice.ask("GET", "/cost/monthly")
            return Decimal(cost["usd_spent"]), Decimal(month["usd_spent"])

        session_id = await alice.new()
        assert await alice.say(session_id) == ANSWERED
        assert await spent(session_id) == (2, 2)
        assert await alice.say(session_id) == (200, "budget-exceeded")
        await alice.stop(session_id)

        assert await alice.reopen(session_id) == opened(session_id)
        assert await spent(session_id) == (0, 4)
        assert await alice.say(session_id) == ANSWERED
        assert await spent(session_id) == (2, 6)


async def test_an_answer_for_this_conversation_is_asked_again(tmp_path: Path) -> None:
    note = FolderTool()
    host = make_host(
        tmp_path,
        TalkingModel(),
        tools=(note.spec,),
        approval=ApprovalPolicy(ask=frozenset({"note"})),
    )
    app = _app(host, sse_replay_buffer=50)
    async with serving(app) as client:
        alice = Person(client)

        async def say_and_allow(session_id: str) -> None:
            async with (
                live(app, client, session_id, alice.headers) as channel,
                anyio.create_task_group() as tasks,
            ):
                tasks.start_soon(alice.say, session_id, "use note")
                request_id = await channel.approval()
                await alice.ask(
                    "POST",
                    f"/sessions/{session_id}/approvals/{request_id}",
                    json={"allow": True, "scope": "session"},
                )

        session_id = await alice.new()
        await say_and_allow(session_id)
        assert await alice.say(session_id, "use note") == ANSWERED
        await alice.stop(session_id)

        await alice.reopen(session_id)
        # Ends the test after its time if nobody is asked.
        await say_and_allow(session_id)
    assert len(note.read) == 3


async def test_the_session_start_hook_fires_with_the_first_message_again(
    tmp_path: Path,
) -> None:
    started: list[str] = []

    async def note(payload: Any) -> None:
        started.append(payload.session_id)

    registry = HookRegistry()
    registry.register(LifecyclePoint.session_start, note)
    host = make_host(tmp_path, TalkingModel())
    host._assembled.controller._hooks = HookDispatcher(registry)
    async with serving(_app(host)) as client:
        alice = Person(client)
        session_id = await alice.talked("one", "two")
        assert started == [session_id]
        await alice.reopen(session_id)
        assert started == [session_id]
        await alice.say(session_id)
        await alice.say(session_id)
    assert started == [session_id] * 2


# --- event numbers -----------------------------------------------------------

_WINDOW = 6  # more than one message sends, less than two


def _ring(_root: Path) -> dict[str, Any]:
    return {"sse_replay_buffer": _WINDOW}


def _file_store(root: Path) -> dict[str, Any]:
    return _stored(FileEventReplayStore(root, max_events_per_session=_WINDOW))


def _sqlite_store(root: Path) -> dict[str, Any]:
    path = root / "replay.sqlite3"
    return _stored(SqliteEventReplayStore(path, max_events_per_session=_WINDOW))


def _stored(store: EventReplayStore) -> dict[str, Any]:
    return {
        "event_replay_store": store,
        "event_replay_poll_interval_seconds": 0,
        "event_replay_idle_polls": 1,
    }


@pytest.mark.parametrize("replay", [_ring, _file_store, _sqlite_store])
async def test_the_terminal_client_reads_on_with_its_last_number(
    tmp_path: Path, replay: Callable[[Path], dict[str, Any]]
) -> None:
    replay_root = tmp_path / "replay"
    replay_root.mkdir()
    app = _app(make_host(tmp_path, TalkingModel()), **replay(replay_root))
    endpoint = RemoteEndpoint("http://app", "tok-alice")
    cursor = StreamCursor()

    async def read(session_id: str, into: list[tuple[int, str]]) -> None:
        """What the terminal shows of the stream, until the conversation is closed."""
        transport = httpx.ASGITransport(app=app)
        async with RemoteClient(endpoint, transport=transport) as terminal:
            stream = terminal.stream(session_id, cursor.last_sequence)
            async for sequence, event in stream:
                assert sequence is not None and event is not None
                if cursor.accepts(sequence):
                    into.append((sequence, event.type))
                    cursor.advance(sequence)

    async def talk(alice: Person, session_id: str, messages: int) -> list[Any]:
        shown: list[tuple[int, str]] = []
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(read, session_id, shown)
            await anyio.wait_all_tasks_blocked()
            for _ in range(messages):
                assert await alice.say(session_id) == ANSWERED
            await alice.stop(session_id)
        return shown

    async with serving(app) as client:
        alice = Person(client)
        session_id = await alice.new()
        first = await talk(alice, session_id, 2)
        assert len(first) > _WINDOW > len(first) / 2

        assert await alice.reopen(session_id) == opened(session_id)
        second = await talk(alice, session_id, 1)
        numbers = [number for number, _ in second]
        assert numbers and numbers[0] > first[-1][0]
        assert numbers == list(range(numbers[0], numbers[0] + len(numbers)))
        assert [kind for _, kind in second] == [
            kind for _, kind in first[-len(second) :]
        ]
        assert len(second) == len(first) / 2

        if "event_replay_store" in replay(replay_root):
            # The same again out of the store, for a client that was away.
            cursor.last_sequence = first[-1][0]
            again: list[tuple[int, str]] = []
            await read(session_id, again)
            assert again == second


async def test_a_live_channel_with_its_last_number_gets_the_new_answer(
    tmp_path: Path,
) -> None:
    app = _app(make_host(tmp_path, TalkingModel()), sse_replay_buffer=_WINDOW)
    async with serving(app) as client:
        alice = Person(client)
        session_id = await alice.new()
        async with live(app, client, session_id, alice.headers) as channel:
            await alice.say(session_id)
            old = await channel.run_events()
        await alice.say(session_id)
        await alice.stop(session_id)
        await alice.reopen(session_id)

        last = old[-1]["sequence"]
        assert isinstance(last, int)
        async with live(
            app, client, session_id, alice.headers, last_sequence=last
        ) as channel:
            await alice.say(session_id)
            new = await channel.run_events()
    assert len(new) == len(old)
    assert min(frame["sequence"] for frame in new) > last  # type: ignore[type-var]

"""``POST /v1/sessions/{id}/fork``: a branch of a conversation that holds what was said
so far and can be written in (ADR 0029 D11 to D14, issue #152).

Real app, hosts and stores; only the model is scripted. What exactly is copied is in
``test_fork_copies_conversation.py``.
"""

from __future__ import annotations

import errno
import json
from pathlib import Path
from typing import Any

import anyio
import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402

from loopplane.artifacts import store as artifact_store_module  # noqa: E402
from loopplane.checkpoint import FileCheckpointStore  # noqa: E402
from loopplane.checkpoint.records import serialize_record  # noqa: E402
from loopplane.host import LoopPlaneHost, RuntimeConfig  # noqa: E402
from loopplane.host.upload_tool import make_read_upload_tool  # noqa: E402
from loopplane.model import ImageBlock, TextBlock, ToolResultBlock  # noqa: E402
from loopplane.webapi import (  # noqa: E402
    AdmissionCoordinator,
    TenantHostPool,
    create_app,
)
from loopplane.webapi.app import ModelHost  # noqa: E402
from loopplane.webapi.uploads import UploadStore  # noqa: E402
from tests.integration.webapi_live_helpers import serving  # noqa: E402
from tests.integration.webapi_reopen_helpers import (  # noqa: E402
    ANSWERED,
    INTERNAL,
    NOT_FOUND,
    FolderTool,
    HeldAdmission,
    Person,
    TalkingModel,
    auth,
    keep,
    make_host,
    opened,
)

pytestmark = pytest.mark.anyio

REFUSED = (400, {"detail": "the conversation cannot be forked there"})
UNSUPPORTED = (400, {"detail": "this server cannot fork conversations"})
_BIG = "large " * 20_000  # stored as an artifact
_backends = pytest.mark.parametrize("backend", ["file", "sqlite"])


def _app(host: LoopPlaneHost, **options: Any) -> FastAPI:
    return create_app(host, authenticator=auth(), **options)  # type: ignore[arg-type]


async def _items(person: Person, session_id: str) -> list[dict[str, Any]]:
    status, body = await person.ask("GET", f"/sessions/{session_id}/messages")
    assert status == 200, body
    return list(body["items"])


async def _said(person: Person, session_id: str) -> list[str]:
    """The person's messages, in order."""
    return [
        item["blocks"][0]["text"]
        for item in await _items(person, session_id)
        if item.get("role") == "user"
    ]


async def _position(person: Person, session_id: str, text: str) -> int:
    return next(
        int(item["position"])
        for item in await _items(person, session_id)
        if item.get("role") == "user" and item["blocks"][0]["text"] == text
    )


async def _fork(
    person: Person, session_id: str, position: object, **body: object
) -> tuple[int, Any]:
    return await person.ask(
        "POST", f"/sessions/{session_id}/fork", json={"sequence": position, **body}
    )


async def _forked(
    person: Person, session_id: str, position: int, **body: object
) -> str:
    status, answer = await _fork(person, session_id, position, **body)
    assert status == 200, answer
    return str(answer["session_id"])


async def _listed(person: Person) -> dict[str, dict[str, Any]]:
    _, sessions = await person.ask("GET", "/sessions")
    return {item["session_id"]: item for item in sessions}


def _stored(host: LoopPlaneHost, session_id: str) -> list[str]:
    store = host._assembled.checkpoint_store
    assert store is not None
    return [serialize_record(record) for record in store.load(session_id)[0]]


@_backends
@pytest.mark.parametrize("restarted", [False, True], ids=["same process", "restarted"])
async def test_a_fork_holds_the_messages_and_takes_new_ones(
    tmp_path: Path, backend: str, restarted: bool
) -> None:
    prompts = ("first", "use note", "last")
    tool = FolderTool()
    (tmp_path / "note.txt").write_text(_BIG, encoding="utf-8")

    def start() -> tuple[TalkingModel, LoopPlaneHost]:
        model = TalkingModel()
        return model, make_host(tmp_path, model, backend=backend, tools=(tool.spec,))

    model, host = start()
    forks: dict[str, str] = {}
    async with serving(_app(host)) as client:
        alice = Person(client)
        source = await alice.talked(*prompts)
        records = _stored(host, source)
        for prompt in prompts:
            forks[prompt] = await _forked(
                alice, source, await _position(alice, source, prompt)
            )
        if not restarted:
            await _go_on(alice, model, forks)
    if restarted:
        model, host = start()
        async with serving(_app(host)) as client:
            await _go_on(Person(client), model, forks)
    assert _stored(host, source) == records


async def _go_on(person: Person, model: TalkingModel, forks: dict[str, str]) -> None:
    prompts = list(forks)
    for count, fork in enumerate(forks.values(), start=1):
        said = prompts[:count]
        assert await _said(person, fork) == said
        assert "ended" in (await _items(person, fork))[-1]
        assert await person.reopen(fork) == opened(fork)
        assert await person.say(fork, "after") == ANSWERED
        received = [texts for role, texts in model.last_request() if role == "user"]
        assert sum(received, []) == [*said, "after"]
        assert await _said(person, fork) == [*said, "after"]
        await person.close(fork)


async def test_the_result_file_comes_with_it(tmp_path: Path) -> None:
    (tmp_path / "note.txt").write_text(_BIG, encoding="utf-8")
    host = make_host(tmp_path, TalkingModel(), tools=(FolderTool().spec,))
    async with serving(_app(host)) as client:
        alice, bob = Person(client), Person(client, "bob")
        source = await alice.talked("use note")
        fork = await _forked(alice, source, 0)
        assert (await alice.ask("DELETE", f"/sessions/{source}"))[0] == 200

        (reference,) = [
            block["artifact_reference"]
            for item in await _items(alice, fork)
            for block in item.get("blocks", ())
            if block["kind"] == "tool-result"
        ]
        path = f"/sessions/{fork}/artifacts/{reference}"
        assert await alice.ask("GET", path) == (
            200,
            {"reference": reference, "content": _BIG},
        )
        assert await bob.ask("GET", path) == NOT_FOUND


async def test_uploads_come_with_it(tmp_path: Path) -> None:
    """The picture is in the record; a file stays with its reference (036, 028)."""
    model, uploads = TalkingModel(), UploadStore(tmp_path / "uploads")
    host = make_host(tmp_path, model, tools=(make_read_upload_tool(uploads.read),))
    app = _app(host, uploads=uploads, default_accepts_media=True)
    async with serving(app) as client:
        alice = Person(client)

        async def upload(name: str, content: bytes) -> dict[str, str]:
            _, sent = await alice.ask(
                "POST", "/uploads", params={"name": name}, content=content
            )
            return {"reference": sent["reference"]}

        attached = [
            await upload("shot.png", b"\x89PNG\r\n\x1a\nbody"),
            await upload("notes.txt", b"plain text"),
        ]
        source = await alice.new()
        assert await alice.say(source, "look", uploads=attached) == ANSWERED
        await alice.close(source)
        first = model.requests[-1][0]
        fork = await _forked(alice, source, 0)
        assert await alice.reopen(fork) == opened(fork)
        prompt = f"use read_upload {json.dumps(attached[1])}"
        assert await alice.say(fork, prompt) == ANSWERED

    assert any(isinstance(block, ImageBlock) for block in first.blocks)
    assert model.requests[-1][0] == first
    (result,) = model.requests[-1][-1].blocks
    assert isinstance(result, ToolResultBlock)
    assert result.outputs == [TextBlock(text="plain text")]


async def test_what_cannot_be_forked_is_refused_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = TalkingModel()
    host = make_host(tmp_path, model)
    async with serving(_app(host)) as client:
        alice, bob = Person(client), Person(client, "bob")
        source = await alice.new()
        assert await alice.say(source, "one") == ANSWERED
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(alice.say, source, "slow")
            await model.started.wait()
            running = await _position(alice, source, "slow")
            before = await _listed(alice)
            assert await _fork(alice, source, running) == REFUSED
            assert await _fork(alice, source, 999) == REFUSED
            assert await _fork(bob, source, 0) == NOT_FOUND
            assert await _fork(alice, "never-existed", 0) == NOT_FOUND
            assert (await _fork(alice, source, -1))[0] == 422
            assert await _listed(alice) == before
            # While it runs, what is over can be forked.
            assert await _said(alice, await _forked(alice, source, 0)) == ["one"]
            model.release.set()
        assert await _said(alice, source) == ["one", "slow"]

        before = await _listed(alice)
        monkeypatch.delattr(FileCheckpointStore, "write_new_session")
        assert await _fork(alice, source, 0) == UNSUPPORTED
        assert await _listed(alice) == before
        assert await alice.say(source, "still works") == ANSWERED


async def test_a_host_without_storage_refuses(tmp_path: Path) -> None:
    host = LoopPlaneHost(RuntimeConfig(model=TalkingModel()), working_scope=tmp_path)
    async with serving(_app(host)) as client:
        alice = Person(client)
        source = await alice.new()
        assert await alice.say(source) == ANSWERED
        assert await _fork(alice, source, 0) == UNSUPPORTED
        assert set(await _listed(alice)) == {source}


async def test_a_fork_that_fails_says_so_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "note.txt").write_text(_BIG, encoding="utf-8")
    host = make_host(tmp_path, TalkingModel(), tools=(FolderTool().spec,))

    def full(*_arguments: object) -> None:
        raise OSError(errno.ENOSPC, "no space left on C:/private")

    async with serving(_app(host)) as client:
        alice = Person(client)
        source = await alice.talked("use note")
        with monkeypatch.context() as patched:
            patched.setattr(artifact_store_module, "_copy_artifact", full)
            assert await _fork(alice, source, 0) == INTERNAL
        assert set(await _listed(alice)) == {source}
        assert await _said(alice, await _forked(alice, source, 0)) == ["use note"]


async def test_a_fork_does_not_wait_for_an_opening(tmp_path: Path) -> None:
    store = HeldAdmission()
    app = _app(
        make_host(tmp_path, TalkingModel()), admission=AdmissionCoordinator(store)
    )
    answers: list[Any] = []
    async with serving(app) as client:
        alice = Person(client)
        source = await alice.talked("one")
        store.hold = "take"
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(keep, answers, alice.reopen(source))
            await store.reached.wait()
            fork = await _forked(alice, source, 0)
            assert answers == []
            store.go.set()
        assert answers == [opened(source)]
        assert await _said(alice, fork) == ["one"]


# --- other hosts than the default one ----------------------------------------------


async def _whole_life(
    person: Person, source: str, model: str, *, title: str = "Branch"
) -> None:
    """Fork it, and do with the fork what can be done with any conversation."""
    fork = await _forked(person, source, 0, title=title)
    summary = (await _listed(person))[fork]
    assert (summary["label"], summary["model"]) == (title, model)
    assert summary["forked_from_session_id"] == source

    assert await _said(person, fork) == ["use note"]
    (reference,) = [
        block["artifact_reference"]
        for item in await _items(person, fork)
        for block in item.get("blocks", ())
        if block["kind"] == "tool-result"
    ]
    path = f"/sessions/{fork}/artifacts/{reference}"
    assert (await person.ask("GET", path))[1]["content"] == _BIG

    assert (await person.ask("POST", f"/sessions/{fork}/star"))[0] == 200
    assert (await person.ask("PATCH", f"/sessions/{fork}", json={"title": "Renamed"}))[
        0
    ] == 200
    assert await person.reopen(fork) == opened(fork, model)
    assert await person.say(fork, "after") == ANSWERED
    assert await _said(person, fork) == ["use note", "after"]
    answers = [i for i in await _items(person, fork) if i.get("role") == "assistant"]
    assert answers[-1]["blocks"][0]["text"] == model
    summary = (await _listed(person))[fork]
    assert (summary["label"], summary["starred"]) == ("Renamed", True)
    await person.close(fork)

    assert (await person.ask("DELETE", f"/sessions/{fork}"))[0] == 200
    assert fork not in await _listed(person)
    assert await person.ask("GET", f"/sessions/{fork}/messages") == NOT_FOUND
    assert await _said(person, source) == ["use note"]


def _model_host(root: Path, name: str, store: Path) -> LoopPlaneHost:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "note.txt").write_text(_BIG, encoding="utf-8")
    return make_host(
        folder, TalkingModel(name), store=store, tools=(FolderTool().spec,)
    )


@pytest.mark.parametrize("stores", ["one store", "a store each"])
@pytest.mark.parametrize("live", [False, True], ids=["ended", "open"])
async def test_a_fork_on_a_model_host(tmp_path: Path, stores: str, live: bool) -> None:
    def build(name: str) -> LoopPlaneHost:
        store = "store" if stores == "one store" else f"store-{name}"
        return _model_host(tmp_path, name, tmp_path / store)

    hosts = {name: ModelHost(name, build(name)) for name in ("a", "b")}
    async with serving(_app(build("own"), models=hosts)) as client:
        alice = Person(client)
        if live:
            source = await alice.new("b")
            assert await alice.say(source, "use note") == ANSWERED
            # Its place on the host is taken until it is closed.
            fork = await _forked(alice, source, 0)
            assert await _said(alice, fork) == ["use note"]
            await alice.close(source)
        else:
            source = await alice.talked("use note", model="b")
        await _whole_life(alice, source, "b")
        assert await _fork(alice, source, 999) == REFUSED
        assert await _fork(Person(client, "bob"), source, 0) == NOT_FOUND


@pytest.mark.parametrize("live", [False, True], ids=["ended", "open"])
async def test_a_fork_with_a_host_for_each_person(tmp_path: Path, live: bool) -> None:
    store = tmp_path / "store"
    pool = TenantHostPool(lambda model: _model_host(tmp_path, model or "own", store))
    hosts = {n: ModelHost(n, _model_host(tmp_path, n, store)) for n in ("a", "b")}
    app = _app(_model_host(tmp_path, "own", store), models=hosts, host_pool=pool)
    async with serving(app) as client:
        alice = Person(client)
        source = await alice.new("b")
        assert await alice.say(source, "use note") == ANSWERED
        if live:
            fork = await _forked(alice, source, 0)
            assert await _said(alice, fork) == ["use note"]
            assert fork in await _listed(alice)
        await alice.close(source)
        await _whole_life(alice, source, "b")

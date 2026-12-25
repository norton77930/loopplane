"""Which host and model an old conversation gets when it is opened again (ADR 0029
D7): the model it had while that is offered, else what a new conversation gets.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import anyio
import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402

from loopplane.host import (  # noqa: E402
    CapabilityManagementConfig,
    LoopPlaneHost,
)
from loopplane.webapi import TenantHostPool, create_app  # noqa: E402
from loopplane.webapi.app import ModelHost  # noqa: E402
from tests.integration.webapi_live_helpers import serving  # noqa: E402
from tests.integration.webapi_reopen_helpers import (  # noqa: E402
    ANSWERED,
    BUSY,
    FULL,
    NOT_FOUND,
    Person,
    TalkingModel,
    auth,
    keep,
    make_host,
    opened,
    record_numbers,
)

pytestmark = pytest.mark.anyio

_SCHEMA = {"output_schema": {"type": "object"}}


def _host(root: Path, name: str, store: Path | None = None) -> LoopPlaneHost:
    """A host whose model answers with ``name``."""
    management = CapabilityManagementConfig(mutations_enabled=True)
    return make_host(
        root, TalkingModel(name), store=store, capability_management=management
    )


def _offered(hosts: Mapping[str, LoopPlaneHost]) -> dict[str, ModelHost]:
    """The catalog; only "b" takes an output schema."""
    return {
        name: ModelHost(name.upper(), host, supports_structured_output=name == "b")
        for name, host in hosts.items()
    }


def _app(
    host: LoopPlaneHost, hosts: Mapping[str, LoopPlaneHost], **options: Any
) -> FastAPI:
    return create_app(
        host,
        models=_offered(hosts),
        authenticator=auth(),  # type: ignore[arg-type]
        **options,
    )


async def _set_default(person: Person, model: str) -> None:
    status, answer = await person.ask(
        "POST", "/capabilities/model-default", json={"model_id": model}
    )
    assert (status, answer["default"]["model_id"]) == (200, model)


async def _answered_by(person: Person, session_id: str) -> str:
    """The name of the model that answers in the open conversation."""
    assert await person.say(session_id) == ANSWERED
    _, messages = await person.ask("GET", f"/sessions/{session_id}/messages")
    said = [item for item in messages["items"] if item.get("role") == "assistant"]
    return str(said[-1]["blocks"][0]["text"])


@pytest.mark.parametrize("stores", ["one store", "a store each"])
async def test_it_goes_on_with_the_model_it_had(tmp_path: Path, stores: str) -> None:
    def build(name: str) -> LoopPlaneHost:
        store = tmp_path / ("store" if stores == "one store" else f"store-{name}")
        return _host(tmp_path / name, name, store)

    def start() -> tuple[FastAPI, dict[str, LoopPlaneHost]]:
        hosts = {name: build(name) for name in ("a", "b")}
        return _app(build("own"), hosts), hosts

    app, _hosts = start()
    async with serving(app) as client:
        alice = Person(client)
        with_a, with_b = await alice.talked(model="a"), await alice.talked(model="b")
        without = await alice.talked()
        for session_id, name in ((with_b, "b"), (with_a, "a"), (without, None)):
            assert await alice.reopen(session_id) == opened(session_id, name)
            assert await _answered_by(alice, session_id) == (name or "own")
            await alice.close(session_id)

    # After a restart, and with another default than when it began.
    app, hosts = start()
    async with serving(app) as client:
        alice = Person(client)
        await _set_default(alice, "a")
        assert await alice.reopen(with_b) == opened(with_b, "b")
        assert await _answered_by(alice, with_b) == "b"
        assert (await alice.say(with_b, **_SCHEMA))[0] == 200
        # Open already: the answer names the model as well.
        assert await alice.reopen(with_b) == opened(with_b, "b")
        await alice.close(with_b)
        assert await alice.reopen(with_a) == opened(with_a, "a")
        assert (await alice.say(with_a, **_SCHEMA))[0] == 400
    numbers = record_numbers(hosts["b"], with_b)
    assert numbers == list(range(1, len(numbers) + 1))


@pytest.mark.parametrize("default", [None, "a"])
async def test_a_model_no_longer_offered_gives_what_a_new_one_gets(
    tmp_path: Path, default: str | None
) -> None:
    store = tmp_path / "store"
    own = _host(tmp_path, "own", store)
    hosts = {name: _host(tmp_path / name, name, store) for name in ("a", "b")}
    async with serving(_app(own, hosts)) as client:
        session_id = await Person(client).talked(model="b")
        if default is not None:
            await _set_default(Person(client), default)

    own = _host(tmp_path, "own", store)
    hosts = {"a": _host(tmp_path / "a", "a", store)}
    async with serving(_app(own, hosts)) as client:
        alice = Person(client)
        assert await alice.reopen(session_id) == opened(session_id, default)
        assert await _answered_by(alice, session_id) == (default or "own")


@pytest.mark.parametrize("began_with", [None, "b"])
async def test_only_the_host_with_the_records_can_go_on(
    tmp_path: Path, began_with: str | None
) -> None:
    # Every host keeps its own store. The conversation asks for a model that is the
    # default now, or was called something else, and that host does not know it.
    own = _host(tmp_path / "own", "own")
    first, second = _host(tmp_path / "a", "a"), _host(tmp_path / "b", "b")
    async with serving(_app(own, {"a": first, "gone": second})) as client:
        session_id = await Person(client).talked(model=began_with and "gone")

    async with serving(_app(own, {"a": first, "b": second})) as client:
        alice = Person(client)
        await _set_default(alice, "a")
        assert await alice.reopen(session_id) == opened(session_id, began_with)
        assert await _answered_by(alice, session_id) == (began_with or "own")
        # And with what that model takes, not the default.
        status, _ = await alice.say(session_id, **_SCHEMA)
        assert status == (400 if began_with is None else 200)


# --- a host for each person --------------------------------------------------


def _pooled(
    root: Path, **options: Any
) -> tuple[FastAPI, TenantHostPool, dict[str | None, list[LoopPlaneHost]]]:
    """Every person has a host of their own for each model; all share one store."""
    built: dict[str | None, list[LoopPlaneHost]] = {}

    def build(model: str | None) -> LoopPlaneHost:
        host = _host(root, model or "own", root / "store")
        built.setdefault(model, []).append(host)
        return host

    pool = TenantHostPool(build, **options)
    hosts = {name: _host(root, name, root / "store") for name in ("a", "b")}
    app = _app(_host(root, "own", root / "store"), hosts, host_pool=pool)
    return app, pool, built


async def test_with_a_pool_it_gets_the_persons_own_host(tmp_path: Path) -> None:
    app, pool, built = _pooled(tmp_path)
    async with serving(app) as client:
        alice, bob = Person(client), Person(client, "bob")
        with_a, with_b = await alice.talked(model="a"), await alice.talked(model="b")
        bobs = await bob.talked(model="b")
        await _set_default(alice, "b")

        # Each on a host of its own, so all three are open at once.
        answers: list[Any] = []
        async with anyio.create_task_group() as tasks:
            for person, session_id in ((alice, with_a), (alice, with_b), (bob, bobs)):
                tasks.start_soon(keep, answers, person.reopen(session_id))
        assert sorted(answers, key=str) == sorted(
            [opened(with_a, "a"), opened(with_b, "b"), opened(bobs, "b")], key=str
        )
        assert await _answered_by(alice, with_a) == "a"
        assert await _answered_by(alice, with_b) == "b"
        assert await _answered_by(bob, bobs) == "b"
        assert await bob.reopen(with_a) == NOT_FOUND
        # Only one at a time on the same host.
        assert (await alice.ask("POST", "/sessions", params={"model": "a"})) == BUSY
    assert {name: len(hosts) for name, hosts in built.items()} == {"a": 1, "b": 2}
    assert len(pool.hosts_of("alice")) == 2


async def test_with_a_pool_the_run_on_the_persons_host_is_waited_for(
    tmp_path: Path,
) -> None:
    app, _pool, built = _pooled(tmp_path)
    answers: list[Any] = []
    async with serving(app) as client:
        alice = Person(client)
        session_id = await alice.new("b")
        ((host,),) = built.values()
        model = host._config.model
        assert isinstance(model, TalkingModel)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(alice.say, session_id, "slow")
            await model.started.wait()
            await alice.close(session_id)
            tasks.start_soon(keep, answers, alice.reopen(session_id))
            await anyio.wait_all_tasks_blocked()
            assert answers == []
            model.release.set()
        assert answers == [opened(session_id, "b")]
        assert await _answered_by(alice, session_id) == "b"
    numbers = record_numbers(host, session_id)
    assert numbers == list(range(1, len(numbers) + 1))


async def test_a_full_pool_refuses_and_a_later_request_works(tmp_path: Path) -> None:
    app, _pool, _built = _pooled(tmp_path)
    async with serving(app) as client:
        alices = await Person(client).talked()

    app, pool, _built = _pooled(tmp_path, max_principals=1)
    async with serving(app) as client:
        alice, bob = Person(client), Person(client, "bob")
        await bob.new()
        assert await alice.reopen(alices) == FULL
        pool._max_principals = 2
        assert await alice.reopen(alices) == opened(alices)

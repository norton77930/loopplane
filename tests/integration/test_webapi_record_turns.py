"""A route that writes records of a conversation outside a run takes turns with an
opening of that conversation (ADR 0029 D4): the opening reads the last record number
and goes on from there.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio
import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402

from loopplane.host import CapabilityManagementConfig, LoopPlaneHost  # noqa: E402
from loopplane.webapi import AdmissionCoordinator, create_app  # noqa: E402
from tests.integration.webapi_live_helpers import serving  # noqa: E402
from tests.integration.webapi_reopen_helpers import (  # noqa: E402
    ANSWERED,
    NOT_FOUND,
    HeldAdmission,
    Person,
    TalkingModel,
    auth,
    keep,
    make_host,
    opened,
    record_numbers,
)

pytestmark = pytest.mark.anyio

_changes = pytest.mark.parametrize("change", ["rename", "star", "unstar", "bind"])


def _host(root: Path, model: TalkingModel, backend: str = "file") -> LoopPlaneHost:
    management = CapabilityManagementConfig(mutations_enabled=True)
    return make_host(root, model, backend=backend, capability_management=management)


def _app(host: LoopPlaneHost, **options: Any) -> FastAPI:
    return create_app(host, authenticator=auth(), **options)  # type: ignore[arg-type]


async def _new_context(person: Person) -> str:
    context = {"name": "Docs", "description": "docs", "workspace_label": "docs"}
    status, answer = await person.ask("POST", "/capabilities/contexts", json=context)
    assert status == 200, answer
    return str(answer["context"]["id"])


async def _change(
    person: Person, change: str, session_id: str, context_id: str
) -> tuple[int, Any]:
    path = f"/sessions/{session_id}"
    if change == "rename":
        return await person.ask("PATCH", path, json={"title": "new"})
    if change == "bind":
        body = {"context_id": context_id}
        return await person.ask("POST", f"{path}/context", json=body)
    method = "POST" if change == "star" else "DELETE"
    return await person.ask(method, f"{path}/star")


class _HeldAppend:
    """The first record written from now on stays in the store until ``go``."""

    def __init__(self, host: LoopPlaneHost, patch: pytest.MonkeyPatch) -> None:
        self.reached = anyio.Event()
        self.go = anyio.Event()
        store = host._assembled.checkpoint_store
        assert store is not None
        self._append = store.append
        patch.setattr(store, "append", self._held)

    async def _held(self, record: Any) -> None:
        if not self.reached.is_set():
            self.reached.set()
            await self.go.wait()
        await self._append(record)


# After a restart nothing is loaded, and the change goes straight to the store.
@pytest.mark.parametrize("restarted", [False, True], ids=["stopped", "restarted"])
@pytest.mark.parametrize("backend", ["file", "sqlite"])
@_changes
async def test_an_opening_goes_on_after_a_change_that_is_being_written(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
    change: str,
    restarted: bool,
) -> None:
    host = _host(tmp_path, TalkingModel(), backend)
    async with serving(_app(host)) as client:
        session_id = await Person(client).talked()
    if restarted:
        host = _host(tmp_path, TalkingModel(), backend)
    changed: list[Any] = []
    reopened: list[Any] = []
    async with serving(_app(host)) as client:
        alice = Person(client)
        context_id = await _new_context(alice)
        append = _HeldAppend(host, monkeypatch)
        async with anyio.create_task_group() as tasks:
            asked = _change(alice, change, session_id, context_id)
            tasks.start_soon(keep, changed, asked)
            await append.reached.wait()
            tasks.start_soon(keep, reopened, alice.reopen(session_id))
            await anyio.wait_all_tasks_blocked()
            append.go.set()
        assert [status for status, _ in changed] == [200]
        assert reopened == [opened(session_id)]
        said = await alice.say(session_id)
        numbers = record_numbers(host, session_id)
        assert (said, numbers) == (ANSWERED, list(range(1, len(numbers) + 1)))


@_changes
async def test_a_change_behind_an_opening_looks_again(
    tmp_path: Path, change: str
) -> None:
    store = HeldAdmission()
    host = _host(tmp_path, TalkingModel())
    answers: list[Any] = []
    async with serving(_app(host, admission=AdmissionCoordinator(store))) as client:
        alice = Person(client)
        context_id = await _new_context(alice)
        session_id = await alice.talked()
        store.hold = "take"
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(alice.reopen, session_id)
            await store.reached.wait()
            asked = _change(alice, change, session_id, context_id)
            tasks.start_soon(keep, answers, asked)
            await anyio.wait_all_tasks_blocked()
            assert answers == []
            # Somebody else gets the answer at once.
            bob = Person(client, "bob")
            assert await _change(bob, change, session_id, context_id) == NOT_FOUND
            await alice.ask("DELETE", f"/sessions/{session_id}")
            store.go.set()
        assert answers == [NOT_FOUND]
        assert record_numbers(host, session_id) == []


@_changes
async def test_a_change_of_an_open_conversation_does_not_wait_for_its_run(
    tmp_path: Path, change: str
) -> None:
    model = TalkingModel()
    host = _host(tmp_path, model)
    said: list[Any] = []
    async with serving(_app(host)) as client:
        alice = Person(client)
        context_id = await _new_context(alice)
        session_id = await alice.new()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(keep, said, alice.say(session_id, "slow"))
            await model.started.wait()
            status, _ = await _change(alice, change, session_id, context_id)
            assert (status, said) == (200, [])
            model.release.set()
        assert said == [ANSWERED]
    numbers = record_numbers(host, session_id)
    assert numbers == list(range(1, len(numbers) + 1))


@pytest.mark.parametrize("cancelled", ["while it writes", "while it waits"])
@_changes
async def test_a_cancelled_change_leaves_the_turn_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str, cancelled: str
) -> None:
    host = _host(tmp_path, TalkingModel())
    async with serving(_app(host)) as client:
        alice = Person(client)
        context_id = await _new_context(alice)
        session_id = await alice.talked()
        append = _HeldAppend(host, monkeypatch)
        async with anyio.create_task_group() as others:
            if cancelled == "while it waits":
                others.start_soon(_change, alice, "rename", session_id, context_id)
                await append.reached.wait()
            async with anyio.create_task_group() as gone:
                gone.start_soon(_change, alice, change, session_id, context_id)
                await append.reached.wait()
                await anyio.wait_all_tasks_blocked()
                gone.cancel_scope.cancel()
            append.go.set()
        assert await alice.reopen(session_id) == opened(session_id)
        assert await alice.say(session_id) == ANSWERED
    numbers = record_numbers(host, session_id)
    assert numbers == list(range(1, len(numbers) + 1))

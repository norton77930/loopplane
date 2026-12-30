"""Session/project RPC methods (078 T042 subset)."""

from __future__ import annotations

import json
import os
import sys
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import anyio.lowlevel
import pytest

from loopplane.artifacts import ArtifactStore
from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig
from loopplane.host.host import ArtifactsInUseError
from loopplane.model import ScriptedModel, ScriptedTurn, TextBlock, TextIncrement
from tests.windows_file_helpers import held_open_for_delete

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
sys.path.insert(0, str(SIDECAR))

from profile import ProfileState  # noqa: E402

import methods.sessions as sessions_module  # noqa: E402
from dispatcher import Dispatcher  # noqa: E402
from methods.projects import ProjectMethods  # noqa: E402
from methods.sessions import SessionMethods  # noqa: E402
from mutation_lease import ProfileMutationLease  # noqa: E402
from projects import ProjectStore  # noqa: E402
from protocol import (  # noqa: E402
    PROTOCOL_MAJOR,
    PROTOCOL_MINOR,
    PROTOCOL_NAME,
    RUNTIME_EVENT_SCHEMA,
)

pytestmark = pytest.mark.anyio


def _host(tmp_path: Path) -> LoopPlaneHost:
    model = ScriptedModel(
        script=[ScriptedTurn(increments=[TextIncrement(text="ok")])],
        context_capacity=100_000,
    )
    return LoopPlaneHost(
        RuntimeConfig(
            model=model,
            storage=StorageConfig(
                checkpoint_backend="sqlite",
                root=tmp_path / "store",
            ),
        ),
        working_scope=tmp_path,
    )


async def _init(d: Dispatcher) -> None:
    await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "init",
                "method": "initialize",
                "params": {
                    "protocol": {
                        "name": PROTOCOL_NAME,
                        "major": PROTOCOL_MAJOR,
                        "minor": PROTOCOL_MINOR,
                    },
                    "runtime_event_schema": RUNTIME_EVENT_SCHEMA,
                    "client": {"name": "test-client", "version": "0"},
                    "requested_capabilities": [],
                },
            }
        )
    )


async def test_project_crud_via_rpc(tmp_path: Path) -> None:
    state = ProfileState.open(tmp_path / "profile")
    lease = ProfileMutationLease()
    d = Dispatcher(methods=ProjectMethods(state, lease).handlers())
    await _init(d)
    created = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-1",
                "method": "project.create",
                "params": {"mutation_id": "m1", "label": "Work"},
            }
        )
    )
    assert "result" in created[0]
    project_id = created[0]["result"]["project"]["id"]
    listed = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-2",
                "method": "project.list",
                "params": {},
            }
        )
    )
    assert len(listed[0]["result"]["projects"]) == 1
    await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-3",
                "method": "project.remove",
                "params": {"mutation_id": "m2", "project_id": project_id},
            }
        )
    )
    listed2 = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-4",
                "method": "project.list",
                "params": {},
            }
        )
    )
    assert listed2[0]["result"]["projects"] == []


async def test_session_list_and_history_give_the_stored_name(tmp_path: Path) -> None:
    from tests.integration.conftest import EventCollector

    host = _host(tmp_path)
    async with host.session(EventCollector()) as session:
        await session.submit("hello")
        sid = session.session_id
    methods = SessionMethods(host, ProfileMutationLease(), principal_id=None)

    async def names() -> list[str | None]:
        listed = await methods.list_sessions({})
        found = await methods.list_sessions({"query": "hello"})
        opened = await methods.history({"session_id": sid})
        rows = [listed["sessions"][0], found["sessions"][0], opened["summary"]]
        return [row["title"] for row in rows]

    assert await names() == [None, None, None]
    await methods.rename(
        {"mutation_id": "m1", "session_id": sid, "title": "Install steps"}
    )
    assert await names() == ["Install steps"] * 3


async def test_session_list_and_star(tmp_path: Path) -> None:
    host = _host(tmp_path)
    lease = ProfileMutationLease()
    # Create a durable session
    from tests.integration.conftest import EventCollector  # type: ignore

    sink = EventCollector()
    async with host.session(sink) as session:
        await session.submit("hello")
        sid = session.session_id
        _ = session.outcome()

    d = Dispatcher(methods=SessionMethods(host, lease, principal_id=None).handlers())
    await _init(d)
    listed = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-1",
                "method": "session.list",
                "params": {},
            }
        )
    )
    assert any(s["session_id"] == sid for s in listed[0]["result"]["sessions"])
    starred = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-2",
                "method": "session.setStarred",
                "params": {
                    "mutation_id": "m1",
                    "session_id": sid,
                    "starred": True,
                },
            }
        )
    )
    assert starred[0]["result"]["starred"] is True


async def test_profile_principal_delete_removes_legacy_none_principal_session(
    tmp_path: Path,
) -> None:
    """A legacy visible session must not report deletion while remaining durable."""

    host = _host(tmp_path)
    from tests.integration.conftest import EventCollector  # type: ignore

    sink = EventCollector()
    async with host.session(sink) as session:
        await session.submit("legacy")
        session_id = session.session_id
        _ = session.outcome()

    dispatcher = Dispatcher(
        methods=SessionMethods(
            host,
            ProfileMutationLease(),
            principal_id="profile-principal",
        ).handlers()
    )
    await _init(dispatcher)
    deleted = await dispatcher.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-1",
                "method": "session.delete",
                "params": {
                    "mutation_id": "delete-legacy",
                    "session_id": session_id,
                    "confirmation": True,
                },
            }
        )
    )
    assert deleted[0]["result"] == {"deleted": True, "session_id": session_id}

    listed = await dispatcher.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-2",
                "method": "session.list",
                "params": {},
            }
        )
    )
    assert session_id not in {
        item["session_id"] for item in listed[0]["result"]["sessions"]
    }


_FILES_IN_USE = {
    "code": -32004,
    "message": "Busy",
    "data": {
        "category": "busy",
        "retryable": True,
        "messageKey": "desktop.error.files_in_use",
        "recovery": "wait",
    },
}
_DELETE_FAILED = {
    "code": -32008,
    "message": "Unavailable",
    "data": {
        "category": "unavailable",
        "retryable": False,
        "messageKey": "desktop.error.unavailable",
    },
}


class _DeleteCase:
    """One stored conversation with a result file, in a project."""

    def __init__(self, tmp_path: Path) -> None:
        self.host = _host(tmp_path)
        self.store = tmp_path / "store"
        self.projects = ProjectStore(ProfileState.open(tmp_path / "profile"))
        self.project_id = self.projects.create(label="Work")["id"]
        self.lease = ProfileMutationLease()
        self.dispatcher = Dispatcher(
            methods=SessionMethods(
                self.host, self.lease, project_store=self.projects
            ).handlers()
        )
        self.requests = 0

    async def conversation(self) -> tuple[str, Path]:
        """Its id and its result file."""

        from tests.integration.conftest import EventCollector  # type: ignore

        async with self.host.session(EventCollector()) as session:
            await session.submit("hello")
            session_id = session.session_id
            _ = session.outcome()
        reference, _preview = await ArtifactStore(self.store).offload(
            session_id=session_id, call_id="c1", outputs=[TextBlock(text="result")]
        )
        self.projects.assign_session(self.project_id, session_id)
        return session_id, self.store / session_id / "artifacts" / f"{reference}.txt"

    async def delete(self, session_id: str) -> dict[str, Any]:
        if not self.requests:
            await _init(self.dispatcher)
        self.requests += 1
        (answer,) = await self.dispatcher.handle_frame(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": f"delete-{self.requests}",
                    "method": "session.delete",
                    "params": {
                        "mutation_id": f"m{self.requests}",
                        "session_id": session_id,
                        "confirmation": True,
                    },
                }
            )
        )
        return answer

    def listed(self, session_id: str) -> bool:
        return any(s.session_id == session_id for s in self.host.list_sessions())

    def kept(self, session_id: str) -> bool:
        """The conversation is as it was: listed, and in its project."""

        return (
            self.listed(session_id)
            and self.projects.session_project(session_id) == self.project_id
        )

    def gone(self, session_id: str) -> bool:
        return (
            not self.listed(session_id)
            and self.projects.session_project(session_id) is None
        )


def _simulated_clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Let the delete's waits pass at once; returns them."""

    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        await anyio.lowlevel.checkpoint()

    monkeypatch.setattr(
        sessions_module,
        "anyio",
        SimpleNamespace(current_time=lambda: sum(waits), sleep=sleep),
    )
    return waits


async def test_delete_waits_for_files_in_use_without_stopping_the_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _DeleteCase(tmp_path)
    session_id, _result = await case.conversation()
    delete = case.host.bulk_delete_sessions
    seen: list[bool] = []
    released = anyio.Event()

    def in_use_until_released(*args: Any, **kwargs: Any) -> list[str]:
        seen.append(case.lease.held_by("session", "m1"))
        if not released.is_set():
            raise ArtifactsInUseError("artifact deletion prepare blocked")
        return delete(*args, **kwargs)

    async def other_program() -> None:
        # Runs only while the delete lets the event loop run.
        while len(seen) < 3:
            await anyio.sleep(0)
        released.set()

    monkeypatch.setattr(case.host, "bulk_delete_sessions", in_use_until_released)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(other_program)
        answer = await case.delete(session_id)
        tasks.cancel_scope.cancel()

    assert answer["result"] == {"deleted": True, "session_id": session_id}
    assert case.gone(session_id)
    assert seen == [True] * len(seen)
    assert not case.lease.held()


async def test_delete_gives_up_after_the_limit_and_keeps_the_conversation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits = _simulated_clock(monkeypatch)
    case = _DeleteCase(tmp_path)
    session_id, _result = await case.conversation()
    attempts = 0

    def in_use(*_args: Any, **_kwargs: Any) -> list[str]:
        nonlocal attempts
        attempts += 1
        raise ArtifactsInUseError("artifact deletion prepare blocked")

    monkeypatch.setattr(case.host, "bulk_delete_sessions", in_use)
    with anyio.fail_after(10):
        answer = await case.delete(session_id)

    assert answer["error"] == _FILES_IN_USE
    assert set(waits) == {0.1}
    assert 2.8 < sum(waits) <= 3.0
    assert attempts == len(waits) + 1
    assert case.kept(session_id)
    assert not case.lease.held()


async def test_delete_fails_at_once_for_any_other_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _DeleteCase(tmp_path)
    session_id, _result = await case.conversation()
    attempts = 0

    def broken(*_args: Any, **_kwargs: Any) -> list[str]:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("artifact session layout invalid")

    monkeypatch.setattr(case.host, "bulk_delete_sessions", broken)
    answer = await case.delete(session_id)

    assert answer["error"] == _DELETE_FAILED
    assert attempts == 1
    assert case.kept(session_id)


@pytest.mark.parametrize("finishes", [True, False])
async def test_delete_succeeds_once_the_records_are_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, finishes: bool
) -> None:
    """What is left of the files is finished in the time that remains, or later."""

    waits = _simulated_clock(monkeypatch)
    case = _DeleteCase(tmp_path)
    session_id, _result = await case.conversation()
    delete = case.host.bulk_delete_sessions
    asked: list[list[str]] = []

    def in_use_after_the_records(ids: list[str], **kwargs: Any) -> list[str]:
        asked.append(list(ids))
        delete(ids, **kwargs)
        if finishes and len(asked) == 4:
            return []
        raise ArtifactsInUseError("the directory is not empty")

    monkeypatch.setattr(case.host, "bulk_delete_sessions", in_use_after_the_records)
    with anyio.fail_after(10):
        answer = await case.delete(session_id)

    assert answer["result"] == {"deleted": True, "session_id": session_id}
    assert case.gone(session_id)
    assert asked[0] == [session_id]
    assert len(asked) == len(waits) + 1
    assert len(asked) == 4 if finishes else 2.8 < sum(waits) <= 3.0
    assert all(ids == [] for ids in asked[1:])


async def test_delete_is_a_success_when_only_the_files_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _DeleteCase(tmp_path)
    session_id, _result = await case.conversation()
    delete = case.host.bulk_delete_sessions

    def broken_after_the_records(ids: list[str], **kwargs: Any) -> list[str]:
        delete(ids, **kwargs)
        raise OSError("the disk was removed")

    monkeypatch.setattr(case.host, "bulk_delete_sessions", broken_after_the_records)
    answer = await case.delete(session_id)

    assert answer["result"] == {"deleted": True, "session_id": session_id}
    assert case.gone(session_id)


async def test_delete_does_not_restore_the_project_without_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A list that cannot be read proves nothing about the conversation."""

    case = _DeleteCase(tmp_path)
    session_id, _result = await case.conversation()

    def unreadable() -> list[Any]:
        raise RuntimeError("list unavailable")

    def in_use(*_args: Any, **_kwargs: Any) -> list[str]:
        monkeypatch.setattr(case.host, "list_sessions", unreadable)
        raise ArtifactsInUseError("artifact deletion prepare blocked")

    monkeypatch.setattr(case.host, "bulk_delete_sessions", in_use)
    answer = await case.delete(session_id)

    assert answer["error"] == _DELETE_FAILED
    assert case.projects.session_project(session_id) is None


async def test_a_cancelled_delete_gives_the_project_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _DeleteCase(tmp_path)
    session_id, _result = await case.conversation()

    async with anyio.create_task_group() as tasks:

        def in_use(*_args: Any, **_kwargs: Any) -> list[str]:
            tasks.cancel_scope.cancel()
            raise ArtifactsInUseError("artifact deletion prepare blocked")

        monkeypatch.setattr(case.host, "bulk_delete_sessions", in_use)
        await case.delete(session_id)

    assert case.kept(session_id)
    assert not case.lease.held()


async def test_windows_delete_waits_until_the_result_file_is_closed(
    tmp_path: Path,
) -> None:
    if os.name != "nt":
        pytest.skip("only Windows refuses to move a directory with an open file")
    case = _DeleteCase(tmp_path)
    session_id, result = await case.conversation()
    held = result.open("rb")

    async def close_later() -> None:
        await anyio.sleep(0.5)
        held.close()

    with held:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(close_later)
            answer = await case.delete(session_id)

    assert answer["result"] == {"deleted": True, "session_id": session_id}
    assert case.gone(session_id)
    assert not (case.store / session_id).exists()
    assert not (case.store / ".d").exists()


async def test_windows_leftover_files_of_one_delete_hold_back_the_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next delete has to finish them first, and says so when it cannot."""

    if os.name != "nt":
        pytest.skip("only Windows keeps a deleted file that is still open")
    case = _DeleteCase(tmp_path)
    first, result = await case.conversation()
    second, _other = await case.conversation()

    store = case.host._assembled.artifact_store
    assert store is not None
    commit = store.commit_session_deletion

    with ExitStack() as other_program:

        def opened_before_the_removal(deletion: Any) -> None:
            monkeypatch.setattr(store, "commit_session_deletion", commit)
            other_program.enter_context(
                held_open_for_delete(deletion.staged / "artifacts" / result.name)
            )
            commit(deletion)

        monkeypatch.setattr(store, "commit_session_deletion", opened_before_the_removal)
        with monkeypatch.context() as patch:
            _simulated_clock(patch)
            answer = await case.delete(first)
        assert answer["result"] == {"deleted": True, "session_id": first}
        assert case.gone(first)
        assert (case.store / ".d").exists()

        with monkeypatch.context() as patch:
            _simulated_clock(patch)
            answer = await case.delete(second)
        assert answer["error"] == _FILES_IN_USE
        assert case.kept(second)

    answer = await case.delete(second)
    assert answer["result"] == {"deleted": True, "session_id": second}
    assert case.gone(second)
    assert not (case.store / ".d").exists()

"""Desktop Host-only interaction RPC methods (078 T026)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig
from loopplane.model import ScriptedModel, ScriptedTurn, TextIncrement

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
sys.path.insert(0, str(SIDECAR))

from profile import ProfileState  # noqa: E402

from dispatcher import Dispatcher  # noqa: E402
from interaction import InteractionLease  # noqa: E402
from methods.interaction import InteractionMethods  # noqa: E402
from mutation_lease import ProfileMutationLease  # noqa: E402
from protocol import (  # noqa: E402
    PROTOCOL_MAJOR,
    PROTOCOL_MINOR,
    PROTOCOL_NAME,
    RUNTIME_EVENT_SCHEMA,
    RpcError,
)
from workspace import WorkspaceStore  # noqa: E402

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
        __import__("json").dumps(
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


async def test_create_submit_release_round_trip(tmp_path: Path) -> None:
    import json

    host = _host(tmp_path)
    lease = InteractionLease()
    notifications: list[dict] = []
    d: Dispatcher

    async def emit_event(payload: dict) -> None:
        notifications.append(d.next_notification("runtime.event", payload))

    async def emit_outcome(payload: dict) -> None:
        notifications.append(d.next_notification("runtime.outcome", payload))

    async def emit_state(payload: dict) -> None:
        notifications.append(d.next_notification("runtime.state", payload))

    async def emit_closed(payload: dict) -> None:
        notifications.append(d.next_notification("runtime.subscriptionClosed", payload))

    lease.set_emitters(
        emit_event=emit_event,
        emit_outcome=emit_outcome,
        emit_state=emit_state,
        emit_closed=emit_closed,
    )
    methods = InteractionMethods(host, lease, working_scope=tmp_path)
    d = Dispatcher(methods=methods.handlers())
    await _init(d)

    created = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-1",
                "method": "session.createInteractive",
                "params": {"mutation_id": "m1", "pane_id": "p1"},
            }
        )
    )
    assert "result" in created[0]
    sub_id = created[0]["result"]["subscription_id"]
    session_id = created[0]["result"]["session_id"]
    assert notifications[-1]["method"] == "runtime.state"
    assert notifications[-1]["params"] == {
        "notification_seq": 1,
        "state": "opened",
    }

    submitted = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-2",
                "method": "interaction.submit",
                "params": {
                    "mutation_id": "m2",
                    "subscription_id": sub_id,
                    "prompt": "hello",
                },
            }
        )
    )
    assert submitted[0]["result"]["accepted"] is True
    assert submitted[0]["result"]["session_id"] == session_id
    assert notifications[-1]["method"] == "runtime.outcome"
    assert all(frame["method"] == "runtime.event" for frame in notifications[1:-1])
    assert [frame["params"]["notification_seq"] for frame in notifications] == list(
        range(1, len(notifications) + 1)
    )
    for frame in notifications:
        if frame["method"] == "runtime.event":
            assert isinstance(frame["params"]["event"], dict)

    released = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-3",
                "method": "session.releaseInteractive",
                "params": {"mutation_id": "m3", "subscription_id": sub_id},
            }
        )
    )
    assert released[0]["result"]["released"] is True
    assert notifications[-1]["method"] == "runtime.subscriptionClosed"
    assert notifications[-1]["params"] == {
        "notification_seq": len(notifications),
        "subscription_id": sub_id,
        "session_id": session_id,
        "reason": "released",
        "history_readable": True,
    }


async def test_shutdown_emits_draining_then_final_close(tmp_path: Path) -> None:
    host = _host(tmp_path)
    lease = InteractionLease()
    notifications: list[tuple[str, dict]] = []

    async def emit_state(payload: dict) -> None:
        notifications.append(("runtime.state", payload))

    async def emit_closed(payload: dict) -> None:
        notifications.append(("runtime.subscriptionClosed", payload))

    lease.set_emitters(emit_state=emit_state, emit_closed=emit_closed)
    methods = InteractionMethods(host, lease, working_scope=tmp_path)
    created = await methods.create_interactive({"mutation_id": "m1"})

    notifications.clear()
    await lease.shutdown()

    assert notifications == [
        ("runtime.state", {"state": "draining"}),
        (
            "runtime.subscriptionClosed",
            {
                "subscription_id": created["subscription_id"],
                "session_id": created["session_id"],
                "reason": "shutdown",
                "history_readable": True,
            },
        ),
    ]


async def test_second_create_is_busy(tmp_path: Path) -> None:
    import json

    host = _host(tmp_path)
    lease = InteractionLease()
    methods = InteractionMethods(host, lease, working_scope=tmp_path)
    d = Dispatcher(methods=methods.handlers())
    await _init(d)

    await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-1",
                "method": "session.createInteractive",
                "params": {"mutation_id": "m1"},
            }
        )
    )
    second = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-2",
                "method": "session.createInteractive",
                "params": {"mutation_id": "m2"},
            }
        )
    )
    assert second[0]["error"]["code"] == -32004
    assert second[0]["error"]["data"]["category"] == "busy"


async def test_missing_mutation_id_rejected(tmp_path: Path) -> None:
    import json

    host = _host(tmp_path)
    methods = InteractionMethods(host, InteractionLease(), working_scope=tmp_path)
    d = Dispatcher(methods=methods.handlers())
    await _init(d)
    bad = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-1",
                "method": "session.createInteractive",
                "params": {},
            }
        )
    )
    assert bad[0]["error"]["code"] == -32602


async def test_resume_after_release(tmp_path: Path) -> None:
    import json

    host = _host(tmp_path)
    lease = InteractionLease()
    methods = InteractionMethods(host, lease, working_scope=tmp_path)
    d = Dispatcher(methods=methods.handlers())
    await _init(d)

    created = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-1",
                "method": "session.createInteractive",
                "params": {"mutation_id": "m1"},
            }
        )
    )
    session_id = created[0]["result"]["session_id"]
    sub_id = created[0]["result"]["subscription_id"]
    await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-2",
                "method": "interaction.submit",
                "params": {
                    "mutation_id": "m2",
                    "subscription_id": sub_id,
                    "prompt": "first",
                },
            }
        )
    )
    await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-3",
                "method": "session.releaseInteractive",
                "params": {"mutation_id": "m3", "subscription_id": sub_id},
            }
        )
    )

    resumed = await d.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "request-4",
                "method": "session.resumeInteractive",
                "params": {
                    "mutation_id": "m4",
                    "session_id": session_id,
                },
            }
        )
    )
    assert "result" in resumed[0]
    assert resumed[0]["result"]["session_id"] == session_id
    await lease.shutdown()


async def test_cancel_after_the_run_ended_does_not_stop_the_next_run(
    tmp_path: Path,
) -> None:
    """A Cancel that arrives just after a run ended is a no-op for the next run."""

    model = ScriptedModel(
        script=[
            ScriptedTurn(increments=[TextIncrement(text="first")]),
            ScriptedTurn(increments=[TextIncrement(text="second")]),
        ],
        context_capacity=100_000,
    )
    host = LoopPlaneHost(
        RuntimeConfig(
            model=model,
            storage=StorageConfig(checkpoint_backend="sqlite", root=tmp_path / "store"),
        ),
        working_scope=tmp_path,
    )
    lease = InteractionLease()
    methods = InteractionMethods(host, lease, working_scope=tmp_path)
    created = await methods.create_interactive({"mutation_id": "m1"})
    sub_id = created["subscription_id"]
    await methods.submit(
        {"mutation_id": "m2", "subscription_id": sub_id, "prompt": "one"}
    )

    late = await methods.cancel({"mutation_id": "m3", "subscription_id": sub_id})
    follow_up = await methods.submit(
        {"mutation_id": "m4", "subscription_id": sub_id, "prompt": "two"}
    )

    assert late["cancelled"] is True
    assert follow_up["termination_reason"] == "natural-completion"
    assert follow_up["turns_taken"] == 1
    await lease.shutdown()


class _SpyHost:
    """Delegates to a real host and records how sessions are opened (095 T017)."""

    def __init__(self, host: LoopPlaneHost) -> None:
        self._host = host
        self.opens: list[tuple[str, dict]] = []

    def session(self, on_event, **kwargs):  # type: ignore[no-untyped-def]
        self.opens.append(("session", kwargs))
        return self._host.session(on_event, **kwargs)

    def resume_session(self, session_id, on_event, **kwargs):  # type: ignore[no-untyped-def]
        self.opens.append(("resume_session", kwargs))
        return self._host.resume_session(session_id, on_event, **kwargs)

    def __getattr__(self, name: str):  # type: ignore[no-untyped-def]
        return getattr(self._host, name)


async def _open_submit_release_resume(
    methods: InteractionMethods, lease: InteractionLease, extra: dict
) -> None:
    created = await methods.create_interactive({"mutation_id": "m1", **extra})
    await methods.submit(
        {
            "mutation_id": "m2",
            "subscription_id": created["subscription_id"],
            "prompt": "hello",
        }
    )
    await methods.release_interactive(
        {"mutation_id": "m3", "subscription_id": created["subscription_id"]}
    )
    await methods.resume_interactive(
        {"mutation_id": "m4", "session_id": created["session_id"], **extra}
    )
    await lease.shutdown()


async def test_open_and_resume_with_a_workspace_are_workspace_bound(
    tmp_path: Path,
) -> None:
    """095 FR-005, ADR 0023 D3: a resolved workspace binds the session's runs."""

    profile_root = tmp_path / "profile"
    store = WorkspaceStore(ProfileState.open(profile_root))
    folder = tmp_path / "ws"
    folder.mkdir()
    ref = store.bind(folder, label="Docs")
    host = _SpyHost(_host(tmp_path))
    lease = InteractionLease()
    methods = InteractionMethods(
        host,  # type: ignore[arg-type]
        lease,
        working_scope=profile_root,
        workspace_store=store,
        mutation_lease=ProfileMutationLease(),
    )

    await _open_submit_release_resume(methods, lease, {"workspace_id": ref["id"]})

    assert [name for name, _ in host.opens] == ["session", "resume_session"]
    for _, kwargs in host.opens:
        assert kwargs.get("workspace_bound") is True
        assert kwargs["working_scope"] == folder.resolve()


async def test_open_and_resume_without_a_workspace_are_not_bound(
    tmp_path: Path,
) -> None:
    """095 FR-002, ADR 0023 D3: the profile-root scope never grants tools."""

    profile_root = tmp_path / "profile"
    store = WorkspaceStore(ProfileState.open(profile_root))
    host = _SpyHost(_host(tmp_path))
    lease = InteractionLease()
    methods = InteractionMethods(
        host,  # type: ignore[arg-type]
        lease,
        working_scope=profile_root,
        workspace_store=store,
        mutation_lease=ProfileMutationLease(),
    )

    await _open_submit_release_resume(methods, lease, {})

    assert [name for name, _ in host.opens] == ["session", "resume_session"]
    for _, kwargs in host.opens:
        assert kwargs.get("workspace_bound") is False
        assert kwargs["working_scope"] == profile_root


async def test_handlers_do_not_import_controller() -> None:
    import methods.interaction as mod

    source = Path(mod.__file__).read_text(encoding="utf-8")
    assert "loopplane.controller" not in source
    assert "loopplane.gateway" not in source
    assert "ArtifactStore" not in source
    # Ensure RpcError is raiseable for boundary coverage
    with pytest.raises(RpcError):
        raise RpcError(
            code=-32004,
            message="Busy",
            category="busy",
            retryable=False,
            message_key="desktop.error.busy",
        )


# --- 095 US3: answers admitted under the running submit's lease ---


class _Events:
    """Collects runtime events and lets a test wait for one of a kind."""

    def __init__(self) -> None:
        import anyio

        self.items: list[dict] = []
        self._changed = anyio.Event()

    async def emit(self, payload: dict) -> None:
        import anyio

        self.items.append(payload["event"])
        changed, self._changed = self._changed, anyio.Event()
        changed.set()

    def of(self, kind: str) -> list[dict]:
        return [event for event in self.items if event.get("type") == kind]

    async def wait_for(self, kind: str, count: int = 1) -> str:
        """Wait for the ``count``-th event of ``kind``; return its request id."""

        while len(self.of(kind)) < count:
            await self._changed.wait()
        return self.of(kind)[count - 1]["payload"]["request_id"]


def _bound_rig(  # type: ignore[no-untyped-def]
    tmp_path: Path, *turns: object, file_change_grant: bool = False
):
    """Methods over a workspace-tools host with one bound folder."""

    from types import SimpleNamespace

    from loopplane.host.config import WorkspaceToolsConfig
    from loopplane.model import ToolCallRequest

    script = []
    for turn in turns:
        if isinstance(turn, str):
            script.append(ScriptedTurn(increments=[TextIncrement(text=turn)]))
        else:
            call_id, tool_name, call_input = turn  # type: ignore[misc]
            script.append(
                ScriptedTurn(
                    increments=[
                        ToolCallRequest(
                            call_id=call_id, tool_name=tool_name, input=call_input
                        )
                    ],
                    stop_reason="tool-use",
                )
            )
    host = LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(script=script, context_capacity=100_000),
            storage=StorageConfig(checkpoint_backend="sqlite", root=tmp_path / "store"),
            workspace_tools=WorkspaceToolsConfig(file_change_grant=file_change_grant),
        ),
        working_scope=tmp_path,
    )
    profile_root = tmp_path / "profile"
    store = WorkspaceStore(ProfileState.open(profile_root))
    folder = tmp_path / "ws"
    folder.mkdir()
    ref = store.bind(folder, label="Docs")
    events = _Events()
    lease = InteractionLease()
    mutation_lease = ProfileMutationLease()
    methods = InteractionMethods(
        host,
        lease,
        working_scope=profile_root,
        workspace_store=store,
        mutation_lease=mutation_lease,
        emit_event=events.emit,
    )
    return SimpleNamespace(
        host=host,
        methods=methods,
        lease=lease,
        mutation_lease=mutation_lease,
        events=events,
        folder=folder,
        workspace_id=ref["id"],
    )


def _write(call_id: str, name: str) -> tuple[str, str, dict]:
    return (call_id, "write_file", {"path": name, "content": call_id})


async def _busy(call: object) -> RpcError:
    with pytest.raises(RpcError) as exc:
        await call  # type: ignore[misc]
    return exc.value


async def test_an_answer_from_a_subscription_that_does_not_own_the_run_is_refused(
    tmp_path: Path,
) -> None:
    """095 FR-013: a released subscription of the same conversation cannot
    answer the run another subscription owns; the request stays pending."""

    import anyio

    rig = _bound_rig(tmp_path, "first", _write("c1", "out.txt"), "done")
    m = rig.methods
    first = await m.create_interactive(
        {"mutation_id": "m1", "workspace_id": rig.workspace_id}
    )
    await m.submit(
        {
            "mutation_id": "m2",
            "subscription_id": first["subscription_id"],
            "prompt": "a",
        }
    )
    await m.release_interactive(
        {"mutation_id": "m3", "subscription_id": first["subscription_id"]}
    )
    owner = await m.resume_interactive(
        {
            "mutation_id": "m4",
            "session_id": first["session_id"],
            "workspace_id": rig.workspace_id,
        }
    )
    done: dict = {}
    with anyio.fail_after(10):
        async with anyio.create_task_group() as tg:

            async def run() -> None:
                done["run"] = await m.submit(
                    {
                        "mutation_id": "m5",
                        "subscription_id": owner["subscription_id"],
                        "prompt": "write",
                    }
                )

            tg.start_soon(run)
            request_id = await rig.events.wait_for("approval-requested")
            refused = await _busy(
                m.answer_approval(
                    {
                        "mutation_id": "m6",
                        "subscription_id": first["subscription_id"],
                        "request_id": request_id,
                        "allow": True,
                    }
                )
            )
            assert refused.category == "busy"
            assert not (rig.folder / "out.txt").exists()
            assert "run" not in done
            accepted = await m.answer_approval(
                {
                    "mutation_id": "m7",
                    "subscription_id": owner["subscription_id"],
                    "request_id": request_id,
                    "allow": True,
                }
            )
            assert accepted["accepted"] is True
    assert done["run"]["termination_reason"] == "natural-completion"
    assert (rig.folder / "out.txt").read_text(encoding="utf-8") == "c1"
    await rig.lease.shutdown()


async def test_a_second_pane_is_refused_and_the_owning_panes_request_stays_pending(
    tmp_path: Path,
) -> None:
    """095 FR-013: a second pane on the same conversation neither opens it nor
    answers for it; the owning pane then answers its own request."""

    import anyio

    rig = _bound_rig(tmp_path, _write("c1", "out.txt"), "done")
    m = rig.methods
    owner = await m.create_interactive(
        {"mutation_id": "m1", "pane_id": "p1", "workspace_id": rig.workspace_id}
    )
    done: dict = {}
    with anyio.fail_after(10):
        async with anyio.create_task_group() as tg:

            async def run() -> None:
                done["run"] = await m.submit(
                    {
                        "mutation_id": "m2",
                        "subscription_id": owner["subscription_id"],
                        "prompt": "write",
                    }
                )

            tg.start_soon(run)
            request_id = await rig.events.wait_for("approval-requested")
            second_open = await _busy(
                m.resume_interactive(
                    {
                        "mutation_id": "m3",
                        "pane_id": "p2",
                        "session_id": owner["session_id"],
                    }
                )
            )
            assert second_open.category == "busy"
            second_answer = await _busy(
                m.answer_approval(
                    {
                        "mutation_id": "m4",
                        "subscription_id": "pane-2-subscription",
                        "request_id": request_id,
                        "allow": True,
                    }
                )
            )
            assert second_answer.category == "busy"
            assert "run" not in done
            assert not (rig.folder / "out.txt").exists()
            accepted = await m.answer_approval(
                {
                    "mutation_id": "m5",
                    "subscription_id": owner["subscription_id"],
                    "request_id": request_id,
                    "allow": False,
                }
            )
            assert accepted["accepted"] is True
    assert done["run"]["termination_reason"] == "natural-completion"
    assert not (rig.folder / "out.txt").exists()
    await rig.lease.shutdown()


async def test_unknown_and_repeated_request_ids_are_refused_with_no_effect(
    tmp_path: Path,
) -> None:
    """095 FR-013, FR-014: while the run waits, an unknown id and a repeat of an
    accepted answer are refused and change nothing; ``mutation_id`` stays
    required."""

    import anyio

    rig = _bound_rig(tmp_path, _write("c1", "one.txt"), _write("c2", "two.txt"), "done")
    m = rig.methods
    owner = await m.create_interactive(
        {"mutation_id": "m1", "workspace_id": rig.workspace_id}
    )
    sub = owner["subscription_id"]

    def answer(mutation_id: str, request_id: str, allow: bool) -> dict:
        return {
            "mutation_id": mutation_id,
            "subscription_id": sub,
            "request_id": request_id,
            "allow": allow,
        }

    done: dict = {}
    with anyio.fail_after(10):
        async with anyio.create_task_group() as tg:

            async def run() -> None:
                done["run"] = await m.submit(
                    {"mutation_id": "m2", "subscription_id": sub, "prompt": "write"}
                )

            tg.start_soon(run)
            first = await rig.events.wait_for("approval-requested")
            missing_id = await _busy(m.answer_approval(answer("", first, True)))
            assert missing_id.category == "invalid_params"
            unknown = await m.answer_approval(answer("m3", "not-a-request", True))
            assert unknown["accepted"] is False
            assert not (rig.folder / "one.txt").exists()
            assert (await m.answer_approval(answer("m4", first, True)))[
                "accepted"
            ] is True
            second = await rig.events.wait_for("approval-requested", 2)
            repeated = await m.answer_approval(answer("m5", first, False))
            assert repeated["accepted"] is False
            question = await m.answer_question(
                {
                    "mutation_id": "m6",
                    "subscription_id": sub,
                    "request_id": second,
                    "answers": ["no"],
                }
            )
            assert question["accepted"] is False  # not a question: no effect
            assert "run" not in done
            assert (await m.answer_approval(answer("m7", second, False)))[
                "accepted"
            ] is True
    assert done["run"]["termination_reason"] == "natural-completion"
    assert (rig.folder / "one.txt").read_text(encoding="utf-8") == "c1"
    assert not (rig.folder / "two.txt").exists()
    await rig.lease.shutdown()


async def test_session_scope_is_accepted_and_the_next_write_asks_again(
    tmp_path: Path,
) -> None:
    """095 FR-024, research R5: ``scope: "session"`` is accepted and remembers
    nothing; the next run's write asks again, and the first run's request id is
    stale there."""

    import anyio

    rig = _bound_rig(
        tmp_path,
        _write("c1", "one.txt"),
        "first done",
        _write("c2", "two.txt"),
        "second done",
    )
    m = rig.methods
    owner = await m.create_interactive(
        {"mutation_id": "m1", "workspace_id": rig.workspace_id}
    )
    sub = owner["subscription_id"]
    done: dict = {}
    with anyio.fail_after(10):
        async with anyio.create_task_group() as tg:

            async def run(key: str, mutation_id: str) -> None:
                done[key] = await m.submit(
                    {"mutation_id": mutation_id, "subscription_id": sub, "prompt": key}
                )

            tg.start_soon(run, "run1", "m2")
            first = await rig.events.wait_for("approval-requested")
            accepted = await m.answer_approval(
                {
                    "mutation_id": "m3",
                    "subscription_id": sub,
                    "request_id": first,
                    "allow": True,
                    "scope": "session",
                }
            )
            assert accepted["accepted"] is True
        async with anyio.create_task_group() as tg:
            tg.start_soon(run, "run2", "m4")
            second = await rig.events.wait_for("approval-requested", 2)
            assert second != first
            stale = await m.answer_approval(
                {
                    "mutation_id": "m5",
                    "subscription_id": sub,
                    "request_id": first,
                    "allow": True,
                }
            )
            assert stale["accepted"] is False
            assert "run2" not in done
            await m.answer_approval(
                {
                    "mutation_id": "m6",
                    "subscription_id": sub,
                    "request_id": second,
                    "allow": False,
                }
            )
    assert done["run1"]["termination_reason"] == "natural-completion"
    assert done["run2"]["termination_reason"] == "natural-completion"
    assert (rig.folder / "one.txt").exists()
    assert not (rig.folder / "two.txt").exists()
    await rig.lease.shutdown()


async def test_with_no_submit_in_flight_answers_behave_as_before(
    tmp_path: Path,
) -> None:
    """095 FR-024: no run in flight, so each answer takes and returns the lease
    as its own mutation and an unknown id is not accepted."""

    rig = _bound_rig(tmp_path, "idle")
    m = rig.methods
    owner = await m.create_interactive(
        {"mutation_id": "m1", "workspace_id": rig.workspace_id}
    )
    sub = owner["subscription_id"]
    approval = await m.answer_approval(
        {"mutation_id": "m2", "subscription_id": sub, "request_id": "r", "allow": True}
    )
    question = await m.answer_question(
        {"mutation_id": "m3", "subscription_id": sub, "request_id": "q", "answers": []}
    )
    assert approval == {"accepted": False, "subscription_id": sub, "request_id": "r"}
    assert question == {"accepted": False, "subscription_id": sub, "request_id": "q"}
    assert not rig.mutation_lease.held()
    rig.mutation_lease.acquire("backup", "b1")
    refused = await _busy(
        m.answer_approval(
            {
                "mutation_id": "m4",
                "subscription_id": sub,
                "request_id": "r",
                "allow": True,
            }
        )
    )
    assert refused.category == "busy"
    rig.mutation_lease.release("backup", "b1")
    await rig.lease.shutdown()


async def test_an_answer_is_busy_when_restore_holds_the_lease_during_a_submit(
    tmp_path: Path,
) -> None:
    """095 FR-017, data-model "Answer admission" condition 3. Restore cannot
    take the lease while a run holds it, so the test hands it over directly:
    the answer is refused busy and the request stays pending."""

    import anyio

    rig = _bound_rig(tmp_path, _write("c1", "out.txt"), "done")
    m = rig.methods
    owner = await m.create_interactive(
        {"mutation_id": "m1", "workspace_id": rig.workspace_id}
    )
    sub = owner["subscription_id"]
    done: dict = {}
    with anyio.fail_after(10):
        async with anyio.create_task_group() as tg:

            async def run() -> None:
                done["run"] = await m.submit(
                    {"mutation_id": "m2", "subscription_id": sub, "prompt": "write"}
                )

            tg.start_soon(run)
            request_id = await rig.events.wait_for("approval-requested")
            rig.mutation_lease.release("interaction", "m2")
            rig.mutation_lease.acquire("restore", "r1")
            for call in (
                m.answer_approval(
                    {
                        "mutation_id": "m3",
                        "subscription_id": sub,
                        "request_id": request_id,
                        "allow": True,
                    }
                ),
                m.answer_question(
                    {
                        "mutation_id": "m4",
                        "subscription_id": sub,
                        "request_id": request_id,
                        "answers": ["yes"],
                    }
                ),
            ):
                assert (await _busy(call)).category == "busy"
            assert rig.mutation_lease.held_by("restore", "r1")
            rig.mutation_lease.release("restore", "r1")
            rig.mutation_lease.acquire("interaction", "m2")
            assert "run" not in done
            assert not (rig.folder / "out.txt").exists()
            accepted = await m.answer_approval(
                {
                    "mutation_id": "m5",
                    "subscription_id": sub,
                    "request_id": request_id,
                    "allow": True,
                }
            )
            assert accepted["accepted"] is True
    assert done["run"]["termination_reason"] == "natural-completion"
    assert (rig.folder / "out.txt").exists()
    await rig.lease.shutdown()


async def test_taking_back_the_file_change_grant(tmp_path: Path) -> None:
    """ADR 0031 D6: the owner's own conversation only, with no lease taken, and any
    number of times."""

    rig = _bound_rig(tmp_path, "done")
    m = rig.methods
    owner = await m.create_interactive(
        {"mutation_id": "m1", "pane_id": "p1", "workspace_id": rig.workspace_id}
    )
    sub = owner["subscription_id"]
    taken: list[str] = []
    live = rig.lease.get(sub)
    real = live.session.revoke_file_change_grant
    live.session.revoke_file_change_grant = lambda: (taken.append(sub), real())[1]

    # Another owner of the mutation lease (a restore, a folder change) is no obstacle.
    rig.mutation_lease.acquire("someone-else")
    reply = {"subscription_id": sub, "file_changes_granted": False}
    for mutation_id in ("m2", "m3"):
        call = m.revoke_file_change_grant(
            {"mutation_id": mutation_id, "subscription_id": sub}
        )
        # It ends without ever waiting: a run cannot decide a change in between.
        with pytest.raises(StopIteration) as done:
            call.send(None)
        assert done.value.value == reply
    assert taken == [sub, sub]

    for params, category in (
        ({"mutation_id": "m4", "subscription_id": "pane-2"}, "not_found"),
        ({"mutation_id": "m5"}, "invalid_params"),
        ({"subscription_id": sub}, "invalid_params"),
    ):
        refused = await _busy(m.revoke_file_change_grant(params))
        assert refused.category == category
    assert taken == [sub, sub]
    await rig.lease.shutdown()


async def _with_the_grant(tmp_path: Path, *turns: object):  # type: ignore[no-untyped-def]
    """An open conversation that may change files without asking, and every
    notification sent since."""

    rig = _bound_rig(tmp_path, _write("c1", "a.txt"), *turns, file_change_grant=True)
    rig.asked = []
    rig.sent = []

    async def on_event(payload: dict) -> None:
        event = payload["event"]
        if event["type"] == "approval-requested":
            rig.asked.append(event["payload"]["call_id"])
            rig.lease.active.session.answer_approval(
                event["payload"]["request_id"], allow=True, scope="session"
            )

    rig.lease.set_emitters(
        emit_event=on_event,
        emit_state=lambda payload: rig.sent.append(payload["state"]),
        emit_closed=lambda payload: rig.sent.append(payload),
    )
    opened = await rig.methods.create_interactive(
        {"mutation_id": "m1", "pane_id": "p1", "workspace_id": rig.workspace_id}
    )
    rig.sub, rig.session_id = opened["subscription_id"], opened["session_id"]
    await _say(rig, rig.sub)
    assert rig.asked == ["c1"]
    rig.sent.clear()
    rig.follow_up = {
        "mutation_id": "m3",
        "session_id": rig.session_id,
        "pane_id": "p1",
        "workspace_id": rig.workspace_id,
        "continues_subscription_id": rig.sub,
    }
    return rig


async def _say(rig, sub: str) -> None:  # type: ignore[no-untyped-def]
    ran = await rig.methods.submit(
        {"mutation_id": f"say-{sub}", "subscription_id": sub, "prompt": "go"}
    )
    assert ran["termination_reason"] == "natural-completion"


async def test_a_follow_up_takes_the_place_of_the_subscription_it_continues(
    tmp_path: Path,
) -> None:
    """ADR 0031 D3: the grant goes over, and the old subscription ends as a release
    ends it."""

    rig = await _with_the_grant(tmp_path, "one", _write("c2", "b.txt"), "two")

    reply = await rig.methods.resume_interactive(rig.follow_up)

    sub = reply["subscription_id"]
    assert sub != rig.sub
    assert reply == {
        "session_id": rig.session_id,
        "subscription_id": sub,
        "pane_id": "p1",
        "replay_boundary": "attached",
        "file_changes_granted": True,
    }
    assert rig.sent == [
        {
            "subscription_id": rig.sub,
            "session_id": rig.session_id,
            "reason": "released",
            "history_readable": True,
        },
        "opened",
    ]
    gone = await _busy(
        rig.methods.release_interactive(
            {"mutation_id": "m4", "subscription_id": rig.sub}
        )
    )
    assert gone.category == "not_found"
    await _say(rig, sub)
    assert rig.asked == ["c1"]
    assert (rig.folder / "b.txt").exists()
    # Closing it ends the grant, and the profile is free again.
    await rig.methods.release_interactive({"mutation_id": "m5", "subscription_id": sub})
    plain = {**rig.follow_up, "mutation_id": "m6"}
    del plain["continues_subscription_id"]
    again = await rig.methods.resume_interactive(plain)
    # Asked for without a predecessor, the reply is what it was before.
    assert "file_changes_granted" not in again
    assert rig.lease.active.session.file_changes_granted is False
    await rig.lease.shutdown()


async def test_a_follow_up_that_may_not_continue_is_refused_and_changes_nothing(
    tmp_path: Path,
) -> None:
    import anyio

    rig = await _with_the_grant(tmp_path, "one", _write("c2", "b.txt"), "two")
    m = rig.methods

    for change, category in (
        ({"continues_subscription_id": "forged"}, "not_found"),
        ({"continues_subscription_id": ""}, "invalid_params"),
        ({"continues_subscription_id": 7}, "invalid_params"),
        ({"session_id": "another"}, "busy"),
        ({"pane_id": "p2"}, "busy"),
        ({"pane_id": None}, "busy"),
    ):
        refused = await _busy(m.resume_interactive({**rig.follow_up, **change}))
        assert (change, refused.category) == (change, category)

    # A run on it: also while its outcome is still being sent.
    live = rig.lease.active
    live.run_active = True
    assert (await _busy(m.resume_interactive(rig.follow_up))).category == (
        "invalid_state"
    )
    live.run_active = False
    m._submit_ended[rig.sub] = anyio.Event()
    assert (await _busy(m.resume_interactive(rig.follow_up))).category == (
        "invalid_state"
    )
    del m._submit_ended[rig.sub]
    # A backup or restore holds the profile.
    rig.mutation_lease.acquire("restore", "r1")
    assert (await _busy(m.resume_interactive(rig.follow_up))).category == "busy"
    rig.mutation_lease.release("restore", "r1")

    assert rig.sent == []
    assert rig.lease.active is live
    await _say(rig, rig.sub)
    assert rig.asked == ["c1"]
    assert (rig.folder / "b.txt").exists()
    await rig.lease.shutdown()


@pytest.mark.parametrize("failure", ["the folder is gone", "the host refuses"])
async def test_a_follow_up_that_fails_ends_as_a_release_and_a_failed_resume(
    tmp_path: Path, failure: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = await _with_the_grant(tmp_path, "one")
    session = rig.lease.active.session
    if failure == "the folder is gone":
        follow_up = {**rig.follow_up, "workspace_id": "unknown"}
    else:
        follow_up = rig.follow_up

        async def refuse(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("no")

        monkeypatch.setattr(session._controller, "resume", refuse)

    failed = await _busy(rig.methods.resume_interactive(follow_up))

    assert failed.category == "not_found"
    assert not session.file_changes_granted
    assert rig.lease.active is None
    assert [sent["reason"] for sent in rig.sent] == ["released"]
    monkeypatch.undo()
    # Nothing is half open: the next conversation opens at once.
    await rig.methods.create_interactive({"mutation_id": "m9"})
    await rig.lease.shutdown()


async def test_a_take_back_on_the_old_id_reaches_the_grant_wherever_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR 0031 D6: the window may still name the old subscription while, or just
    after, the follow-up takes its place."""

    rig = await _with_the_grant(tmp_path, "one")
    m = rig.methods
    manager = rig.host._assembled.capability_manager
    activate = manager.activate_principal
    replies: list[dict] = []

    async def take_back(sub: str) -> None:
        replies.append(
            await m.revoke_file_change_grant(
                {"mutation_id": f"t{len(replies)}", "subscription_id": sub}
            )
        )

    async def meanwhile(principal_id: str | None) -> None:
        assert rig.lease.active.session.file_changes_granted is True
        await take_back(rig.sub)
        await activate(principal_id)

    monkeypatch.setattr(manager, "activate_principal", meanwhile)
    second = await m.resume_interactive(rig.follow_up)
    assert second["file_changes_granted"] is False
    monkeypatch.undo()

    live = rig.lease.active.session
    controller = live._controller
    controller._sessions[rig.session_id].file_change_grant.active = True
    await take_back(rig.sub)
    assert live.file_changes_granted is False
    off = {"subscription_id": rig.sub, "file_changes_granted": False}
    assert replies == [off, off]

    # Two follow-ups back it names nothing any more, and is refused.
    third = {
        **rig.follow_up,
        "mutation_id": "m5",
        "continues_subscription_id": second["subscription_id"],
    }
    await m.resume_interactive(third)
    assert (await _busy(take_back(rig.sub))).category == "not_found"
    # Neither does one whose conversation was closed.
    await rig.lease.release(rig.lease.active.subscription_id)
    assert (await _busy(take_back(second["subscription_id"]))).category == "not_found"

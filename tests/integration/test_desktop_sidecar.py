"""The desktop sidecar bridge streams a run over stdio (T002; FR-001/FR-002, SC-001).

The bridge lives under ``apps/desktop/sidecar/`` (the desktop app, not the
``loopplane`` package); it is loaded by file path so it is neither in the wheel nor a
new package.
"""

from __future__ import annotations

import importlib.util
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from tests.cli_helpers import scripted_host

pytestmark = pytest.mark.anyio

_BRIDGE_PATH = (
    Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar" / "bridge.py"
)


def _load_bridge() -> ModuleType:
    spec = importlib.util.spec_from_file_location("desktop_bridge", _BRIDGE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bridge = _load_bridge()


async def test_mcp_authorization_rpc_is_non_blocking_and_one_shot() -> None:
    import anyio

    sidecar = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
    sys.path.insert(0, str(sidecar))
    from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
    from methods.capability import CapabilityMethods, DesktopMcpOAuth
    from protocol import RpcError

    from loopplane.adapters.mcp import StoredAuthorizationMaterial

    oauth = DesktopMcpOAuth()

    class _Host:
        async def reconnect_managed_mcp(
            self, mcp_id: str, *, principal_id: str | None = None
        ) -> object:
            assert oauth.redirect_uri(server=mcp_id).endswith(":7842/callback")
            await oauth.present(
                "https://idp.example/authorize?state=state-084",
                server=mcp_id,
                principal=principal_id,
            )
            result = await oauth.await_result(server=mcp_id, principal=principal_id)
            assert (result.code, result.state) == ("code-084", "state-084")
            await oauth.save(
                principal=principal_id,
                server=mcp_id,
                material=StoredAuthorizationMaterial(
                    tokens=OAuthToken(
                        access_token="access-084",
                        refresh_token="refresh-084",
                    ),
                    client_info=OAuthClientInformationFull(
                        redirect_uris=["http://127.0.0.1:7842/callback"],
                        client_id="client-084",
                    ),
                ),
            )
            return SimpleNamespace(ok=True, message="connected")

    methods = CapabilityMethods(
        _Host(),
        principal_id="alice",
        mcp_oauth=oauth,  # type: ignore[arg-type]
    )
    started = await methods.mcp_authorize(
        {
            "mcp_id": "docs",
            "redirect_uri": "http://127.0.0.1:7842/callback",
        }
    )
    request_id = started["request_id"]
    assert isinstance(request_id, str) and request_id
    with pytest.raises(RpcError) as concurrent:
        await methods.mcp_authorize(
            {
                "mcp_id": "docs",
                "redirect_uri": "http://127.0.0.1:7843/callback",
            }
        )
    assert concurrent.value.category == "busy"

    for _ in range(20):
        status = await methods.mcp_authorize_status({"request_id": request_id})
        if status.get("url"):
            break
        await anyio.sleep(0)
    assert status == {
        "state": "awaiting",
        "url": "https://idp.example/authorize?state=state-084",
    }
    assert await methods.mcp_authorize_complete(
        {"request_id": request_id, "code": "code-084", "state": "state-084"}
    ) == {"ok": True}
    for _ in range(20):
        status = await methods.mcp_authorize_status({"request_id": request_id})
        if status.get("state") != "awaiting":
            break
        await anyio.sleep(0)
    assert status["state"] == "authorized"
    assert isinstance(status.get("material"), str)
    assert isinstance(status.get("version"), str)
    with pytest.raises(RpcError) as consumed:
        await methods.mcp_authorize_status({"request_id": request_id})
    assert consumed.value.category == "not_found"
    await methods.aclose()


async def test_mcp_authorization_waits_without_lease_and_expires_abandoned_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import anyio

    sidecar = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
    sys.path.insert(0, str(sidecar))
    import methods.capability as capability
    from methods.capability import CapabilityMethods, DesktopMcpOAuth
    from mutation_lease import ProfileMutationLease
    from protocol import RpcError

    monkeypatch.setattr(capability, "_AUTHORIZATION_REQUEST_TTL_SECONDS", 0.01)
    oauth = DesktopMcpOAuth()
    lease = ProfileMutationLease()

    class _Host:
        async def reconnect_managed_mcp(
            self, mcp_id: str, *, principal_id: str | None = None
        ) -> object:
            await oauth.await_result(server=mcp_id, principal=principal_id)
            return SimpleNamespace(ok=False, message="not reached")

    methods = CapabilityMethods(
        _Host(),  # type: ignore[arg-type]
        principal_id="alice",
        mutation_lease=lease,
        mcp_oauth=oauth,
    )
    started = await methods.mcp_authorize(
        {
            "mcp_id": "docs",
            "redirect_uri": "http://127.0.0.1:7842/callback",
        }
    )
    assert not lease.held()

    await anyio.sleep(0.03)
    assert not lease.held()
    with pytest.raises(RpcError) as expired:
        await methods.mcp_authorize_status({"request_id": started["request_id"]})
    assert expired.value.category == "not_found"
    await methods.aclose()


async def test_mcp_authorization_takes_lease_only_after_callback() -> None:
    import anyio

    sidecar = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
    sys.path.insert(0, str(sidecar))
    from methods.capability import CapabilityMethods, DesktopMcpOAuth
    from mutation_lease import ProfileMutationLease

    oauth = DesktopMcpOAuth()
    lease = ProfileMutationLease()
    connected = anyio.Event()
    finish = anyio.Event()

    class _Host:
        async def reconnect_managed_mcp(
            self, mcp_id: str, *, principal_id: str | None = None
        ) -> object:
            await oauth.await_result(server=mcp_id, principal=principal_id)
            connected.set()
            await finish.wait()
            return SimpleNamespace(ok=False, message="expected failure")

    methods = CapabilityMethods(
        _Host(),  # type: ignore[arg-type]
        principal_id="alice",
        mutation_lease=lease,
        mcp_oauth=oauth,
    )
    started = await methods.mcp_authorize(
        {
            "mcp_id": "docs",
            "redirect_uri": "http://127.0.0.1:7842/callback",
        }
    )
    assert not lease.held()
    await methods.mcp_authorize_complete(
        {"request_id": started["request_id"], "code": "code", "state": "state"}
    )
    await connected.wait()
    assert lease.held_by("capability", started["request_id"])
    finish.set()
    for _ in range(20):
        if not lease.held():
            break
        await anyio.sleep(0)
    assert not lease.held()
    await methods.aclose()


async def test_mcp_material_write_back_reports_only_rotated_material() -> None:
    sidecar = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
    sys.path.insert(0, str(sidecar))
    from mcp.shared.auth import OAuthToken
    from methods.capability import CapabilityMethods, DesktopMcpOAuth
    from mutation_lease import ProfileMutationLease
    from protocol import RpcError

    from loopplane.adapters.mcp import StoredAuthorizationMaterial

    seed = DesktopMcpOAuth()
    await seed.save(
        principal="alice",
        server="docs",
        material=StoredAuthorizationMaterial(
            tokens=OAuthToken(
                access_token="old-access",
                refresh_token="old-refresh",
            )
        ),
    )
    seeded = seed.snapshot("alice", "docs")
    assert seeded is not None
    old_material, old_version = seeded

    blocked_oauth = DesktopMcpOAuth()
    blocked_lease = ProfileMutationLease()
    blocked_lease.acquire("backup", "other")
    blocked_methods = CapabilityMethods(
        SimpleNamespace(),  # type: ignore[arg-type]
        principal_id="alice",
        mutation_lease=blocked_lease,
        mcp_oauth=blocked_oauth,
    )
    with pytest.raises(RpcError) as busy:
        await blocked_methods.mcp_reconnect(
            {
                "mutation_id": "m-blocked",
                "mcp_id": "docs",
                "material": old_material,
            }
        )
    assert busy.value.category == "busy"
    assert blocked_oauth.snapshot("alice", "docs") is None
    await blocked_methods.aclose()

    oauth = DesktopMcpOAuth()

    class _Host:
        def get_managed_mcp(
            self, mcp_id: str, *, principal_id: str | None = None
        ) -> object:
            return SimpleNamespace(authorization="interactive")

        async def reconnect_managed_mcp(
            self, mcp_id: str, *, principal_id: str | None = None
        ) -> object:
            loaded = await oauth.load(principal=principal_id, server=mcp_id)
            assert loaded is not None
            assert loaded.tokens.refresh_token == "old-refresh"
            await oauth.save(
                principal=principal_id,
                server=mcp_id,
                material=StoredAuthorizationMaterial(
                    tokens=OAuthToken(
                        access_token="new-access",
                        refresh_token="rotated-refresh",
                    )
                ),
            )
            return SimpleNamespace(ok=True, message="connected")

    methods = CapabilityMethods(
        _Host(),
        principal_id="alice",
        mcp_oauth=oauth,  # type: ignore[arg-type]
    )
    result = await methods.mcp_reconnect(
        {
            "mutation_id": "m-reconnect",
            "mcp_id": "docs",
            "material": old_material,
        }
    )
    assert result["ok"] is True

    changed = await methods.mcp_material(
        {"mcp_id": "docs", "known_version": old_version}
    )
    assert changed["version"] != old_version
    assert isinstance(changed["material"], str)
    unchanged = await methods.mcp_material(
        {"mcp_id": "docs", "known_version": changed["version"]}
    )
    assert unchanged == {
        "principal": "alice",
        "version": changed["version"],
        "material": None,
    }
    await methods.aclose()


async def test_collect_events_streams_a_run() -> None:
    host = scripted_host("hi there")
    lines = await bridge.collect_events(host, "hello")
    assert any('"assistant-output-increment"' in line for line in lines)
    assert any('"hi there"' in line for line in lines)
    assert "outcome" in lines[-1]  # the terminal outcome is the final line


async def test_serve_drives_a_run_and_writes_an_outcome() -> None:
    host = scripted_host("done")
    pending: list[str | None] = ['{"op": "run", "prompt": "hello"}', None]

    async def read_line() -> str | None:
        return pending.pop(0) if pending else None

    out: list[str] = []
    await bridge.serve(host, read_line, out.append)
    assert any('"assistant-output-increment"' in line for line in out)
    assert any('"op": "outcome"' in line for line in out)


async def test_serve_reports_a_malformed_request() -> None:
    host = scripted_host("x")
    pending: list[str | None] = ["not json", None]

    async def read_line() -> str | None:
        return pending.pop(0) if pending else None

    out: list[str] = []
    await bridge.serve(host, read_line, out.append)
    assert any('"op": "error"' in line for line in out)


async def test_serve_rpc_cancels_a_streaming_run_and_answers_the_follow_up(
    tmp_path: Path,
) -> None:
    """Cancel reaches the run it was pressed for, not the next one.

    The renderer sends ``interaction.cancel`` while ``interaction.submit`` is
    still streaming. It must stop that run, and the follow-up prompt on the same
    subscription must get a normal reply.
    """

    import anyio

    from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig
    from loopplane.model import TextIncrement, TokenUsage, TurnEnd

    sys.path.insert(0, str(_BRIDGE_PATH.parent))

    class _SlowThenQuickModel:
        """First turn streams for seconds; every later turn answers at once."""

        def __init__(self) -> None:
            self.calls = 0

        def context_capacity(self) -> int:
            return 100_000

        async def stream_turn(self, request: object):  # type: ignore[no-untyped-def]
            self.calls += 1
            usage = TokenUsage(input_tokens=1, output_tokens=1)
            if self.calls == 1:
                for index in range(100):
                    yield TextIncrement(text=f"w{index} ")
                    await anyio.sleep(0.05)
            else:
                yield TextIncrement(text="follow-up reply")
            yield TurnEnd(stop_reason="end-turn", usage=usage)

    host = LoopPlaneHost(
        RuntimeConfig(
            model=_SlowThenQuickModel(),
            storage=StorageConfig(checkpoint_backend="sqlite", root=tmp_path / "store"),
        ),
        working_scope=tmp_path,
    )
    frames: list[dict] = []
    dispatcher = bridge.build_rpc_dispatcher(
        host, working_scope=tmp_path, write_frame=frames.append
    )

    def request(req_id: str, method: str, params: dict) -> str:
        return json.dumps(
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        )

    def response(req_id: str) -> dict:
        return next(frame for frame in frames if frame.get("id") == req_id)

    def answered(req_id: str) -> bool:
        return any(frame.get("id") == req_id for frame in frames)

    def streamed() -> int:
        return sum(frame.get("method") == "runtime.event" for frame in frames)

    async def read_line() -> str | None:
        read_line.calls += 1  # type: ignore[attr-defined]
        step = read_line.calls  # type: ignore[attr-defined]
        if step == 1:
            return request("init", "initialize", _initialize_params())
        if step == 2:
            return request("open", "session.createInteractive", {"mutation_id": "m1"})
        while not answered("open"):  # the renderer awaits the open, then submits
            await anyio.sleep(0.01)
        subscription = response("open")["result"]["subscription_id"]
        if step == 3:
            return request(
                "run",
                "interaction.submit",
                {"mutation_id": "m2", "subscription_id": subscription, "prompt": "go"},
            )
        if step == 4:
            # The user presses Cancel once some of the reply is on screen.
            while streamed() < 5 and not answered("run"):
                await anyio.sleep(0.01)
            return request(
                "stop",
                "interaction.cancel",
                {"mutation_id": "m3", "subscription_id": subscription},
            )
        if step == 5:
            while not answered("run"):
                await anyio.sleep(0.01)
            return request(
                "again",
                "interaction.submit",
                {"mutation_id": "m4", "subscription_id": subscription, "prompt": "hi"},
            )
        # Input closes only after the follow-up is answered: closing it while a
        # run is in flight cancels that run (095).
        while not answered("again"):
            await anyio.sleep(0.01)
        return None

    read_line.calls = 0  # type: ignore[attr-defined]
    with anyio.fail_after(20):
        await bridge.serve_rpc(dispatcher, read_line, write_frame=frames.append)

    increments = sum(
        frame.get("method") == "runtime.event"
        and frame["params"]["event"].get("type") == "assistant-output-increment"
        for frame in frames
    )
    assert response("stop")["result"]["cancelled"] is True
    assert response("run")["result"]["termination_reason"] == "cancelled"
    assert increments < 100  # the stream stopped instead of running to its end
    assert response("again")["result"]["termination_reason"] == "natural-completion"
    assert response("again")["result"]["turns_taken"] == 1
    await host.aclose()


def test_select_desktop_model_is_scripted_only_for_packaged_smoke() -> None:
    smoke = bridge.select_desktop_model({"LOOPPLANE_PACKAGED_SMOKE_SCENARIO": "happy"})
    normal = bridge.select_desktop_model({})

    assert type(smoke).__name__ == "ScriptedModel"
    assert type(normal).__name__ == "DemoModel"


async def test_normal_desktop_model_supports_consecutive_turns() -> None:
    from loopplane.model import ModelRequest

    model = bridge.select_desktop_model({})
    first = [
        increment async for increment in model.stream_turn(ModelRequest(context=[]))
    ]
    second = [
        increment async for increment in model.stream_turn(ModelRequest(context=[]))
    ]

    assert first
    assert second


def test_entrypoint_negotiates_before_profile_bootstrap(tmp_path: Path) -> None:
    profile_file = tmp_path / "profile-file"
    profile_file.write_text("not a directory", encoding="utf-8")
    entrypoint = _BRIDGE_PATH.with_name("__main__.py")
    request = {
        "jsonrpc": "2.0",
        "id": "initialize-1",
        "method": "initialize",
        "params": {
            "protocol": {
                "name": "loopplane.desktop.stdio",
                "major": 1,
                "minor": 0,
            },
            "runtime_event_schema": 1,
            "client": {"name": "test-client", "version": "0"},
            "requested_capabilities": [
                "sessions",
                "interaction",
                "projects",
                "inspection",
                "workspace",
                "backup",
            ],
        },
    }
    env = os.environ.copy()
    env["LOOPPLANE_PROFILE_ROOT"] = str(profile_file)
    env["LOOPPLANE_PACKAGED_SMOKE_SCENARIO"] = "happy"
    for name in ("LOOPPLANE_STAGE_B_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
        env.pop(name, None)

    completed = subprocess.run(
        [sys.executable, str(entrypoint)],
        input=json.dumps(request) + "\n",
        text=True,
        capture_output=True,
        env=env,
        timeout=10,
        check=False,
    )

    assert completed.returncode == 2
    response = json.loads(completed.stdout.splitlines()[0])
    assert response["id"] == "initialize-1"
    assert response["result"]["protocol"] == {
        "name": "loopplane.desktop.stdio",
        "major": 1,
        "minor": 0,
    }
    assert response["result"]["methods"] == [
        "agentControls.get",
        "audit.list",
        "backup.create",
        "backup.describe",
        "capabilities.invokeAction",
        "capabilities.list",
        "command.execute",
        "context.bind",
        "context.delete",
        "context.get",
        "context.list",
        "context.upsert",
        "cost.get",
        "initialize",
        "inspection.get",
        "interaction.answerApproval",
        "interaction.answerQuestion",
        "interaction.cancel",
        "interaction.revokeFileChangeGrant",
        "interaction.submit",
        "mcp.authorize",
        "mcp.authorize_complete",
        "mcp.authorize_status",
        "mcp.delete",
        "mcp.disconnect",
        "mcp.get",
        "mcp.list",
        "mcp.material",
        "mcp.reconnect",
        "mcp.upsert",
        "memory.delete",
        "memory.get",
        "memory.list",
        "memory.write",
        "modelDefault.clear",
        "modelDefault.get",
        "modelDefault.set",
        "project.assignSession",
        "project.create",
        "project.list",
        "project.remove",
        "project.rename",
        "restore.cancel",
        "restore.commit",
        "restore.validate",
        "schedule.delete",
        "schedule.disable",
        "schedule.enable",
        "schedule.get",
        "schedule.list",
        "schedule.runNow",
        "schedule.upsert",
        "session.createInteractive",
        "session.delete",
        "session.fork",
        "session.history",
        "session.list",
        "session.releaseInteractive",
        "session.rename",
        "session.resumeInteractive",
        "session.setStarred",
        "skill.delete",
        "skill.get",
        "skill.import",
        "skill.list",
        "skill.write",
        "system.shutdown",
        "system.status",
        "workspace.bind",
        "workspace.list",
        "workspace.probe",
        "workspace.relink",
        "workspace.remove",
        "workspace.revalidate",
    ]


def test_the_handshake_is_answered_before_the_async_runtime_loads() -> None:
    """Loading it takes most of a start, and main waits only so long (#93)."""
    start = """
import os, runpy, sys

class Refuse:
    def find_spec(self, name, path=None, target=None):
        if name in ("anyio", "asyncio"):
            raise ImportError("async runtime asked for: " + name)

sys.meta_path.insert(0, Refuse())
sys.path.insert(0, os.path.dirname(sys.argv[1]))
runpy.run_path(sys.argv[1], run_name="__main__")
"""
    request = {
        "jsonrpc": "2.0",
        "id": "initialize-1",
        "method": "initialize",
        "params": _initialize_params(),
    }

    completed = subprocess.run(
        [sys.executable, "-c", start, str(_BRIDGE_PATH)],
        input=json.dumps(request) + "\n",
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )

    # Asked for right after the answer: the refusal above was in force.
    assert "async runtime asked for" in completed.stderr
    answers = [json.loads(line) for line in completed.stdout.splitlines()]
    assert [answer["id"] for answer in answers] == ["initialize-1"]
    assert "result" in answers[0]


# --- US2 T036: session / project / workspace over composed RPC dispatcher ---


def _initialize_params() -> dict:
    return {
        "protocol": {
            "name": "loopplane.desktop.stdio",
            "major": 1,
            "minor": 0,
        },
        "runtime_event_schema": 1,
        "client": {"name": "test-client", "version": "0"},
        "requested_capabilities": [],
    }


async def _rpc_call(dispatcher: object, req_id: int, method: str, params: dict) -> dict:
    import json

    frames = await dispatcher.handle_frame(  # type: ignore[attr-defined]
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": f"request-{req_id}",
                "method": method,
                "params": params,
            }
        )
    )
    assert frames, f"no response for {method}"
    return frames[0]


async def test_rpc_session_list_star_and_project_workspace(tmp_path: Path) -> None:
    """Host-backed session list/star + profile project/workspace methods (T036)."""

    import json
    import sys

    from loopplane.host import (
        DesktopStorageAuthorityFactory,
        LoopPlaneHost,
        RuntimeConfig,
        StorageConfig,
    )
    from loopplane.model import ScriptedModel, ScriptedTurn, TextIncrement

    sidecar = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
    sys.path.insert(0, str(sidecar))

    from profile import ProfileState

    from durability import initialize_runtime_storage
    from mutation_lease import ProfileMutationLease

    profile_root = tmp_path / "profile"
    state = ProfileState.open(profile_root)
    storage_root = initialize_runtime_storage(state.root, "g0")
    model = ScriptedModel(
        script=[ScriptedTurn(increments=[TextIncrement(text="ok")])],
        context_capacity=100_000,
    )
    host = LoopPlaneHost(
        RuntimeConfig(
            model=model,
            storage=StorageConfig(
                authority=DesktopStorageAuthorityFactory(state.root),
                checkpoint_backend="sqlite",
                root=storage_root,
            ),
        ),
        working_scope=tmp_path,
    )
    lease = ProfileMutationLease()

    dispatcher = bridge.build_rpc_dispatcher(
        host,
        working_scope=tmp_path,
        profile_state=state,
        mutation_lease=lease,
        principal_id=state.principal_id,
    )

    # initialize
    init = await _rpc_call(
        dispatcher,
        0,
        "initialize",
        _initialize_params(),
    )
    assert "result" in init
    methods = init["result"].get("methods") or []
    assert methods == [
        "agentControls.get",
        "audit.list",
        "backup.create",
        "backup.describe",
        "capabilities.invokeAction",
        "capabilities.list",
        "command.execute",
        "context.bind",
        "context.delete",
        "context.get",
        "context.list",
        "context.upsert",
        "cost.get",
        "initialize",
        "inspection.get",
        "interaction.answerApproval",
        "interaction.answerQuestion",
        "interaction.cancel",
        "interaction.revokeFileChangeGrant",
        "interaction.submit",
        "mcp.authorize",
        "mcp.authorize_complete",
        "mcp.authorize_status",
        "mcp.delete",
        "mcp.disconnect",
        "mcp.get",
        "mcp.list",
        "mcp.material",
        "mcp.reconnect",
        "mcp.upsert",
        "memory.delete",
        "memory.get",
        "memory.list",
        "memory.write",
        "modelDefault.clear",
        "modelDefault.get",
        "modelDefault.set",
        "project.assignSession",
        "project.create",
        "project.list",
        "project.remove",
        "project.rename",
        "restore.cancel",
        "restore.commit",
        "restore.validate",
        "schedule.delete",
        "schedule.disable",
        "schedule.enable",
        "schedule.get",
        "schedule.list",
        "schedule.runNow",
        "schedule.upsert",
        "session.createInteractive",
        "session.delete",
        "session.fork",
        "session.history",
        "session.list",
        "session.releaseInteractive",
        "session.rename",
        "session.resumeInteractive",
        "session.setStarred",
        "skill.delete",
        "skill.get",
        "skill.import",
        "skill.list",
        "skill.write",
        "system.shutdown",
        "system.status",
        "workspace.bind",
        "workspace.list",
        "workspace.probe",
        "workspace.relink",
        "workspace.remove",
        "workspace.revalidate",
    ]

    # create a durable session via Host interactive API
    from tests.integration.conftest import EventCollector

    sink = EventCollector()
    async with host.session(sink) as session:
        await session.submit("hello")
        sid = session.session_id
        _ = session.outcome()

    listed = await _rpc_call(dispatcher, 1, "session.list", {})
    assert any(s["session_id"] == sid for s in listed["result"]["sessions"])

    starred = await _rpc_call(
        dispatcher,
        2,
        "session.setStarred",
        {"mutation_id": "m-star", "session_id": sid, "starred": True},
    )
    assert starred["result"]["starred"] is True

    hist = await _rpc_call(dispatcher, 3, "session.history", {"session_id": sid})
    assert hist["result"]["session_id"] == sid
    assert hist["result"]["last_run_ended"] == "natural-completion"

    proj = await _rpc_call(
        dispatcher,
        4,
        "project.create",
        {"mutation_id": "m-p", "label": "Alpha"},
    )
    project_id = proj["result"]["project"]["id"]
    await _rpc_call(
        dispatcher,
        5,
        "project.assignSession",
        {
            "mutation_id": "m-a",
            "project_id": project_id,
            "session_id": sid,
        },
    )
    pl = await _rpc_call(dispatcher, 6, "project.list", {})
    assert pl["result"]["projects"][0]["session_ids"] == [sid]

    # workspace bind with trusted path; projection has no absolute path
    ws = tmp_path / "workspace"
    ws.mkdir()
    bound = await _rpc_call(
        dispatcher,
        7,
        "workspace.bind",
        {
            "mutation_id": "m-w",
            "path": str(ws),
            "label": "Docs",
        },
    )
    ref = bound["result"]["workspace"]
    assert ref["label"] == "Docs"
    assert str(ws) not in json.dumps(bound)
    wlist = await _rpc_call(dispatcher, 8, "workspace.list", {})
    assert len(wlist["result"]["workspaces"]) == 1
    assert str(ws) not in json.dumps(wlist)

    # remove project does not delete session
    await _rpc_call(
        dispatcher,
        9,
        "project.remove",
        {"mutation_id": "m-rm", "project_id": project_id},
    )
    listed2 = await _rpc_call(dispatcher, 10, "session.list", {})
    assert any(s["session_id"] == sid for s in listed2["result"]["sessions"])

    # 083: cost projection answers with explicit absence on an unconfigured host
    cost = await _rpc_call(dispatcher, 11, "cost.get", {"session_id": sid})
    assert cost["result"]["session"]["status"] in {
        "priced",
        "partially_unpriced",
        "unpriced",
        "unknown",
        "unavailable",
    }
    session_usd = cost["result"]["session"]["usd"]
    assert session_usd is None or isinstance(session_usd, str)
    assert cost["result"]["monthly"] == {"status": "unavailable", "usd": None}
    caps = await _rpc_call(dispatcher, 12, "capabilities.list", {})
    assert any(
        c["id"] == "cost" and c["available"] is False
        for c in caps["result"]["capabilities"]
    )

    # 083 Wave 4: capability management binds through the composed dispatcher.
    mcp = await _rpc_call(dispatcher, 13, "mcp.list", {})
    assert mcp["result"]["items"] == []
    skills = await _rpc_call(dispatcher, 14, "skill.list", {})
    assert skills["result"]["items"] == []
    await host.aclose()


async def test_rpc_resume_rejects_foreign_principal_session(tmp_path: Path) -> None:
    """Desktop resume cannot attach a known session owned by another principal."""

    import sys

    from loopplane.host import (
        DesktopStorageAuthorityFactory,
        LoopPlaneHost,
        RuntimeConfig,
        StorageConfig,
    )
    from loopplane.model import ScriptedModel, ScriptedTurn, TextIncrement
    from tests.integration.conftest import EventCollector

    sidecar = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
    sys.path.insert(0, str(sidecar))

    from profile import ProfileState

    from durability import initialize_runtime_storage

    state = ProfileState.open(tmp_path / "profile")
    storage_root = initialize_runtime_storage(state.root, "g0")
    host = LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(
                script=[ScriptedTurn(increments=[TextIncrement(text="foreign")])],
                context_capacity=100_000,
            ),
            storage=StorageConfig(
                authority=DesktopStorageAuthorityFactory(state.root),
                checkpoint_backend="sqlite",
                root=storage_root,
            ),
        ),
        working_scope=tmp_path,
    )
    sink = EventCollector()
    async with host.session(sink, principal_id="foreign-principal") as session:
        await session.submit("foreign history")
        foreign_session_id = session.session_id

    dispatcher = bridge.build_rpc_dispatcher(
        host,
        working_scope=tmp_path,
        profile_state=state,
        principal_id=state.principal_id,
    )
    await _rpc_call(
        dispatcher,
        0,
        "initialize",
        _initialize_params(),
    )
    resumed = await _rpc_call(
        dispatcher,
        1,
        "session.resumeInteractive",
        {
            "mutation_id": "resume-foreign",
            "session_id": foreign_session_id,
            "pane_id": "pane-1",
        },
    )

    assert resumed["error"]["data"]["category"] == "not_found"
    await host.aclose()


async def test_rpc_audit_list_is_principal_scoped_opaque_and_metadata_only(
    tmp_path: Path,
) -> None:
    """The sidecar owns cursor validation and emits only the audit allowlist."""

    import json
    import sys

    from loopplane.host import (
        DesktopStorageAuthorityFactory,
        LoopPlaneHost,
        RuntimeConfig,
        StorageConfig,
    )
    from loopplane.model import ScriptedModel, ScriptedTurn, TextIncrement

    sidecar = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
    sys.path.insert(0, str(sidecar))
    from profile import ProfileState

    from durability import initialize_runtime_storage
    from mutation_lease import ProfileMutationLease

    profile = ProfileState.open(tmp_path / "profile")
    storage_root = initialize_runtime_storage(profile.root, "g0")
    model = ScriptedModel(
        script=[
            ScriptedTurn(increments=[TextIncrement(text="first")]),
            ScriptedTurn(increments=[TextIncrement(text="second")]),
            ScriptedTurn(increments=[TextIncrement(text="other")]),
        ],
        context_capacity=100_000,
    )
    host = LoopPlaneHost(
        RuntimeConfig(
            model=model,
            storage=StorageConfig(
                authority=DesktopStorageAuthorityFactory(profile.root),
                checkpoint_backend="sqlite",
                root=storage_root,
            ),
        ),
        working_scope=tmp_path,
    )

    async def sink(_event: object) -> None:
        return None

    async with host.session(sink, principal_id=profile.principal_id) as session:
        await session.submit("sidecar-private-prompt-one")
        await session.submit("sidecar-private-prompt-two")
        session_id = session.session_id
    async with host.session(sink, principal_id=profile.principal_id) as other_session:
        await other_session.submit("sidecar-private-other-session")
        other_session_id = other_session.session_id

    dispatcher = bridge.build_rpc_dispatcher(
        host,
        working_scope=tmp_path,
        profile_state=profile,
        mutation_lease=ProfileMutationLease(),
        principal_id=profile.principal_id,
    )
    await _rpc_call(
        dispatcher,
        20,
        "initialize",
        _initialize_params(),
    )
    first = await _rpc_call(
        dispatcher, 21, "audit.list", {"session_id": session_id, "limit": 1}
    )
    result = first["result"]
    assert set(result) == {"session_id", "entries", "next_cursor"}
    assert len(result["entries"]) == 1
    assert set(result["entries"][0]) == {
        "audit_id",
        "session_id",
        "turn_ordinal",
        "checkpoint_sequence",
        "recorded_at",
        "state",
        "termination_reason",
        "turns_taken",
    }
    assert isinstance(result["next_cursor"], str)
    assert "sidecar-private-prompt" not in json.dumps(result)
    assert profile.principal_id not in json.dumps(result)

    second = await _rpc_call(
        dispatcher,
        22,
        "audit.list",
        {
            "session_id": session_id,
            "cursor": result["next_cursor"],
            "limit": 1,
        },
    )
    assert (
        second["result"]["entries"][0]["audit_id"] != result["entries"][0]["audit_id"]
    )
    assert second["result"]["next_cursor"] is None

    invalid = await _rpc_call(
        dispatcher,
        23,
        "audit.list",
        {"session_id": session_id, "cursor": "audit_invalid", "limit": 1},
    )
    assert invalid["error"]["code"] == -32602
    cross_session = await _rpc_call(
        dispatcher,
        24,
        "audit.list",
        {
            "session_id": other_session_id,
            "cursor": result["next_cursor"],
            "limit": 1,
        },
    )
    assert cross_session["error"]["code"] == -32602

    foreign = bridge.build_rpc_dispatcher(
        host,
        working_scope=tmp_path,
        profile_state=profile,
        mutation_lease=ProfileMutationLease(),
        principal_id="different-principal",
    )
    await _rpc_call(
        foreign,
        24,
        "initialize",
        _initialize_params(),
    )
    cross_principal = await _rpc_call(
        foreign, 25, "audit.list", {"session_id": session_id, "limit": 1}
    )
    assert cross_principal["error"]["code"] == -32002
    await host.aclose()


# --- 095 US1: workspace tools through the composed desktop sidecar ---


class _RecordingModel:
    """Delegates to a scripted model and keeps every request it was sent."""

    def __init__(self, inner: object) -> None:
        self._inner = inner
        self.requests: list = []

    def context_capacity(self) -> int:
        return self._inner.context_capacity()  # type: ignore[attr-defined]

    async def stream_turn(self, request: object):  # type: ignore[no-untyped-def]
        self.requests.append(request)
        async for increment in self._inner.stream_turn(request):  # type: ignore[attr-defined]
            yield increment


def _script(*turns: str | tuple[str, str, dict]) -> list:
    """A text turn for each string; a tool-call turn for each (id, tool, input)."""

    from loopplane.model import ScriptedTurn, TextIncrement, ToolCallRequest

    script = []
    for turn in turns:
        if isinstance(turn, str):
            script.append(ScriptedTurn(increments=[TextIncrement(text=turn)]))
            continue
        call_id, tool_name, call_input = turn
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
    return script


def _desktop_rig(  # type: ignore[no-untyped-def]
    tmp_path: Path,
    *turns: str | tuple[str, str, dict],
    wrap_writer: Callable[[Callable[[dict], None]], Callable[[dict], None]]
    | None = None,
    model: object | None = None,
    managed_mcp: bool = False,
):
    """Compose the sidecar as ``bridge.main`` does, with a recording scripted model.
    ``wrap_writer`` replaces the frame writer (given the recording one); ``model``
    replaces the scripted model (it is still recorded); ``managed_mcp`` lets the
    conversations use the MCP servers added with ``mcp.upsert``."""

    from loopplane.model import ScriptedModel

    sys.path.insert(0, str(_BRIDGE_PATH.parent))
    owner = bridge.bootstrap_desktop_owner(tmp_path / "profile")
    model = _RecordingModel(
        model
        if model is not None
        else ScriptedModel(script=_script(*turns), context_capacity=100_000)
    )
    mcp_oauth = None
    if managed_mcp:
        from methods.capability import DesktopMcpOAuth

        mcp_oauth = DesktopMcpOAuth()
    config = bridge.desktop_runtime_config(
        model=model,
        profile_root=owner.profile_root,
        generation_id=owner.generation_id,
        mcp_oauth=mcp_oauth,
    )
    host = owner.attach_host(config)
    state = owner.ensure_profile_state()
    frames: list[dict] = []
    write_frame = frames.append if wrap_writer is None else wrap_writer(frames.append)
    dispatcher = bridge.build_rpc_dispatcher(
        host,
        working_scope=owner.profile_root,
        write_frame=write_frame,
        profile_state=state,
        mutation_lease=owner.mutation_lease,
        principal_id=state.principal_id,
        runtime_config=config,
        runtime_owner=owner,
        mcp_oauth=mcp_oauth,
    )
    return SimpleNamespace(
        owner=owner,
        model=model,
        frames=frames,
        dispatcher=dispatcher,
        write_frame=write_frame,
        host=host,
    )


def _result(frames: list[dict], req_id: str) -> dict:
    frame = next(frame for frame in frames if frame.get("id") == req_id)
    assert "result" in frame, frame
    return frame["result"]


def _events(frames: list[dict], kind: str) -> list[dict]:
    return [
        frame["params"]["event"]
        for frame in frames
        if frame.get("method") == "runtime.event"
        and frame["params"]["event"].get("type") == kind
    ]


def _tool_names(request: object) -> set[str]:
    return {tool.name for tool in request.tools}  # type: ignore[attr-defined]


async def _drive(
    rig: SimpleNamespace,
    steps: list[tuple],
    *,
    deadline: float = 30,
    eof_when: Callable[[list[dict]], bool] | None = None,
) -> None:
    """Send each (id, method, params) through ``serve_rpc`` once the previous
    request is answered, as the renderer awaits each call. ``params`` may be a
    callable, evaluated when its frame is sent. A step with a fourth element,
    a predicate over the frames so far, is sent once that predicate holds
    instead of after the previous answer (a frame sent while a call is still in
    flight). Input closes once every frame sent is answered -- closing it
    with a run in flight cancels that run -- or once ``eof_when`` holds (the
    parent going away while a call is still in flight)."""

    import anyio

    pending = list(steps)
    sent: list[str] = []

    def answered(req_id: str) -> bool:
        return any(frame.get("id") == req_id for frame in rig.frames)

    def ready() -> bool:
        if pending and len(pending[0]) == 4:
            return bool(pending[0][3](rig.frames))
        if not pending:
            if eof_when is not None:
                return bool(eof_when(rig.frames))
            return all(answered(req_id) for req_id in sent)
        return not sent or answered(sent[-1])

    async def read_line() -> str | None:
        while not ready():
            await anyio.sleep(0.01)
        if not pending:
            return None
        req_id, method, params = pending.pop(0)[:3]
        sent.append(req_id)
        return json.dumps(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params() if callable(params) else params,
            }
        )

    try:
        with anyio.fail_after(deadline):
            await bridge.serve_rpc(
                rig.dispatcher, read_line, write_frame=rig.write_frame
            )
    finally:
        rig.owner.release()


async def test_history_returns_the_conversation_text_also_after_a_relaunch(
    tmp_path: Path,
) -> None:
    """#20: a reopened conversation can be shown, in this runtime and the next."""

    rig = _desktop_rig(tmp_path, "hi back")
    frames = rig.frames
    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("open", "session.createInteractive", {"mutation_id": "m1"}),
            (
                "run",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m2",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                    "prompt": "hello",
                },
            ),
            (
                "hist",
                "session.history",
                lambda: {"session_id": _result(frames, "open")["session_id"]},
            ),
        ],
    )
    session_id = _result(frames, "open")["session_id"]
    said = [("user", "hello"), ("assistant", "hi back")]
    entries = _result(frames, "hist")["entries"]
    assert [(entry["role"], entry["text"]) for entry in entries] == said

    relaunched = _desktop_rig(tmp_path)
    await _drive(
        relaunched,
        [
            ("init", "initialize", _initialize_params()),
            (
                "reopen",
                "session.resumeInteractive",
                {"mutation_id": "m3", "session_id": session_id},
            ),
            ("hist", "session.history", {"session_id": session_id}),
        ],
    )
    entries = _result(relaunched.frames, "hist")["entries"]
    assert [(entry["role"], entry["text"]) for entry in entries] == said


async def test_a_shown_conversation_let_go_stays_readable_and_backup_can_run(
    tmp_path: Path,
) -> None:
    """#20: the window opens a past conversation, reads it and lets it go; the
    history still reads and the profile is no longer busy for a backup."""

    rig = _desktop_rig(tmp_path, "hi back")
    frames = rig.frames
    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("open", "session.createInteractive", {"mutation_id": "m1"}),
            (
                "run",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m2",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                    "prompt": "hello",
                },
            ),
            (
                "close",
                "session.releaseInteractive",
                lambda: {
                    "mutation_id": "m3",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                },
            ),
            (
                "reopen",
                "session.resumeInteractive",
                lambda: {
                    "mutation_id": "m4",
                    "session_id": _result(frames, "open")["session_id"],
                },
            ),
            (
                "hist",
                "session.history",
                lambda: {"session_id": _result(frames, "open")["session_id"]},
            ),
            (
                "letgo",
                "session.releaseInteractive",
                lambda: {
                    "mutation_id": "m5",
                    "subscription_id": _result(frames, "reopen")["subscription_id"],
                },
            ),
            (
                "hist2",
                "session.history",
                lambda: {"session_id": _result(frames, "open")["session_id"]},
            ),
            (
                "backup",
                "backup.create",
                {
                    "mutation_id": "m6",
                    "acknowledgement": True,
                    "destination_path": str(tmp_path / "after-view.zip"),
                },
            ),
        ],
    )

    said = [("user", "hello"), ("assistant", "hi back")]
    for request in ("hist", "hist2"):
        entries = _result(frames, request)["entries"]
        assert [(entry["role"], entry["text"]) for entry in entries] == said
    assert _result(frames, "backup")


async def test_history_shows_a_tool_call_as_no_text_and_caps_a_long_reply(
    tmp_path: Path,
) -> None:
    """#20: only what was said is shown; a tool call reads '' and a reply is capped."""

    folder = tmp_path / "ws"
    folder.mkdir()
    (folder / "notes.txt").write_text("hello from the folder", encoding="utf-8")
    long_reply = "x" * 5000
    rig = _desktop_rig(tmp_path, ("c1", "read_file", {"path": "notes.txt"}), long_reply)
    frames = rig.frames
    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            (
                "open",
                "session.createInteractive",
                lambda: {
                    "mutation_id": "m2",
                    "workspace_id": _result(frames, "bind")["workspace"]["id"],
                },
            ),
            (
                "run",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m3",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                    "prompt": "What does notes.txt say?",
                },
            ),
            (
                "hist",
                "session.history",
                lambda: {"session_id": _result(frames, "open")["session_id"]},
            ),
        ],
    )

    said = [(e["role"], e["text"]) for e in _result(frames, "hist")["entries"]]
    assert said[0] == ("user", "What does notes.txt say?")
    assert said[-1] == ("assistant", "x" * 4096)
    between = said[1:-1]
    assert ("assistant", "") in between
    assert all(text == "" for _, text in between)
    assert "hello from the folder" not in json.dumps(said)


def _error_kind(frames: list[dict], req_id: str) -> tuple[str, str]:
    frame = next(frame for frame in frames if frame.get("id") == req_id)
    data = frame["error"]["data"]
    return data["category"], data["messageKey"]


async def test_a_fork_goes_to_the_position_that_the_history_gave(
    tmp_path: Path,
) -> None:
    """ADR 0029 D15: the number of the record, not the place on the screen."""

    first = _desktop_rig(tmp_path, "first answer", "second answer")
    frames = first.frames

    def say(mutation_id: str, prompt: str) -> Callable[[], dict]:
        return lambda: {
            "mutation_id": mutation_id,
            "subscription_id": _result(frames, "open")["subscription_id"],
            "prompt": prompt,
        }

    await _drive(
        first,
        [
            ("init", "initialize", _initialize_params()),
            ("open", "session.createInteractive", {"mutation_id": "m1"}),
            ("one", "interaction.submit", say("m2", "one")),
            ("two", "interaction.submit", say("m3", "two")),
        ],
    )
    source = _result(frames, "open")["session_id"]

    # Read and forked from the records alone, without opening it first.
    rig = _desktop_rig(tmp_path)
    frames = rig.frames

    def position(text: str) -> int:
        entries = _result(frames, "hist")["entries"]
        return next(e["position"] for e in entries if e["text"] == text)

    def fork(req_id: str, *place: Callable[[], object] | object) -> tuple:
        def params() -> dict:
            asked = [item() if callable(item) else item for item in place]
            return {
                "mutation_id": req_id,
                "session_id": source,
                "confirmation": True,
                **({"source_sequence": asked[0]} if asked else {}),
            }

        return req_id, "session.fork", params

    def history(req_id: str) -> tuple:
        return (
            f"{req_id}-hist",
            "session.history",
            lambda: {"session_id": _result(frames, req_id)["session_id"]},
        )

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("hist", "session.history", {"session_id": source}),
            fork("early", lambda: position("first answer")),
            history("early"),
            fork("late", lambda: position("two")),
            history("late"),
            fork("all", 0),
            history("all"),
            fork("unsaid"),
            history("unsaid"),
            fork("refused", 999),
            fork("a-bool", True),
            fork("negative", -1),
            (
                "unknown",
                "session.fork",
                {
                    "mutation_id": "unknown",
                    "session_id": "never-existed",
                    "confirmation": True,
                },
            ),
            ("list", "session.list", {}),
        ],
    )

    def said(req_id: str) -> list[tuple[str, str]]:
        entries = _result(frames, req_id)["entries"]
        assert all(set(entry) == {"role", "text", "position"} for entry in entries)
        return [(entry["role"], entry["text"]) for entry in entries]

    one = [("user", "one"), ("assistant", "first answer")]
    everything = [*one, ("user", "two"), ("assistant", "second answer")]
    assert said("hist") == everything
    assert said("early-hist") == one
    for whole in ("late", "all", "unsaid"):
        assert said(f"{whole}-hist") == everything
    assert _error_kind(frames, "refused") == (
        "fork_refused",
        "desktop.error.fork_refused",
    )
    invalid = ("invalid_params", "desktop.error.invalid_params")
    assert _error_kind(frames, "a-bool") == _error_kind(frames, "negative") == invalid
    assert _error_kind(frames, "unknown") == ("not_found", "desktop.error.not_found")
    assert len(_result(frames, "list")["sessions"]) == 5


async def test_a_fork_that_fails_does_not_say_not_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _desktop_rig(tmp_path, "answer")
    outcome = await rig.host.run(
        "one", _ignored, principal_id=rig.owner.ensure_profile_state().principal_id
    )

    async def full(_records: object) -> None:
        raise OSError("no space left")

    store = rig.host._assembled.checkpoint_store
    monkeypatch.setattr(store, "write_new_session", full)
    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            (
                "fork",
                "session.fork",
                {
                    "mutation_id": "m1",
                    "session_id": outcome.session_id,
                    "confirmation": True,
                },
            ),
        ],
    )

    assert _error_kind(rig.frames, "fork") == (
        "unavailable",
        "desktop.error.unavailable",
    )


async def _ignored(_event: object) -> None:
    return None


async def test_bound_session_reads_a_file_and_unbound_session_is_offered_no_tools(
    tmp_path: Path,
) -> None:
    """095 SC-001, FR-001, FR-002, FR-020."""

    folder = tmp_path / "ws"
    folder.mkdir()
    (folder / "notes.txt").write_text("hello from the folder", encoding="utf-8")
    rig = _desktop_rig(
        tmp_path, ("c1", "read_file", {"path": "notes.txt"}), "done", "plain"
    )
    frames = rig.frames

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            (
                "open",
                "session.createInteractive",
                lambda: {
                    "mutation_id": "m2",
                    "workspace_id": _result(frames, "bind")["workspace"]["id"],
                },
            ),
            (
                "run",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m3",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                    "prompt": "What does notes.txt say?",
                },
            ),
            (
                "close",
                "session.releaseInteractive",
                lambda: {
                    "mutation_id": "m4",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                },
            ),
            ("open2", "session.createInteractive", {"mutation_id": "m5"}),
            (
                "run2",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m6",
                    "subscription_id": _result(frames, "open2")["subscription_id"],
                    "prompt": "hi",
                },
            ),
        ],
    )

    completed = [event["payload"] for event in _events(frames, "tool-call-completed")]
    assert [payload["outcome"] for payload in completed] == ["success"]
    assert "hello from the folder" in json.dumps(completed[0]["outputs"])
    assert "unknown tool" not in json.dumps(frames).lower()
    assert _result(frames, "run")["termination_reason"] == "natural-completion"
    assert "read_file" in _tool_names(rig.model.requests[0])
    assert _result(frames, "run2")["termination_reason"] == "natural-completion"
    assert rig.model.requests[-1].tools == []


async def test_removed_folder_refuses_the_tool_step_and_keeps_plain_messages(
    tmp_path: Path,
) -> None:
    """095 FR-006: a bound folder removed after binding."""

    import shutil

    folder = tmp_path / "ws"
    folder.mkdir()
    (folder / "notes.txt").write_text("hello", encoding="utf-8")
    rig = _desktop_rig(
        tmp_path,
        ("c1", "read_file", {"path": "notes.txt"}),
        "could not read it",
        "plain reply",
    )
    frames = rig.frames

    def submit_after_removing_the_folder() -> dict:
        shutil.rmtree(folder)
        return {
            "mutation_id": "m3",
            "subscription_id": _result(frames, "open")["subscription_id"],
            "prompt": "What does notes.txt say?",
        }

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            (
                "open",
                "session.createInteractive",
                lambda: {
                    "mutation_id": "m2",
                    "workspace_id": _result(frames, "bind")["workspace"]["id"],
                },
            ),
            ("run", "interaction.submit", submit_after_removing_the_folder),
            (
                "again",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m4",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                    "prompt": "hello",
                },
            ),
        ],
    )

    completed = [event["payload"] for event in _events(frames, "tool-call-completed")]
    assert [payload["outcome"] for payload in completed] == ["failure"]
    reason = completed[0]["error"]["reason"]
    assert reason
    # The session really is bound: the call reaches the tool, not the not-bound
    # denial or the unknown-tool answer.
    assert completed[0]["error"]["category"] not in {"policy-denial", "unknown-tool"}
    assert _result(frames, "run")["termination_reason"] == "natural-completion"
    assert _result(frames, "again")["termination_reason"] == "natural-completion"
    # No host path in the reason. The test folder's name is matched rather than
    # the whole path, which escaping (repr, JSON) would hide.
    assert tmp_path.name not in reason


async def test_workspace_given_on_resume_applies_to_the_next_submit(
    tmp_path: Path,
) -> None:
    """095 FR-005 as the packaged app does it: the renderer releases and resumes
    the conversation with the selected workspace before every follow-up run."""

    first = tmp_path / "first"
    second = tmp_path / "second"
    for folder in (first, second):
        folder.mkdir()
        (folder / "notes.txt").write_text(f"notes in {folder.name}", encoding="utf-8")
    rig = _desktop_rig(
        tmp_path,
        "no folder yet",
        ("c1", "read_file", {"path": "notes.txt"}),
        "read the first",
        ("c2", "read_file", {"path": "notes.txt"}),
        ("c3", "read_file", {"path": str(first / "notes.txt")}),
        "read the second",
        "no folder again",
    )
    frames = rig.frames

    def session_id() -> str:
        return _result(frames, "open")["session_id"]

    def resume(mutation_id: str, workspace: str | None):  # type: ignore[no-untyped-def]
        def params() -> dict:
            body = {"mutation_id": mutation_id, "session_id": session_id()}
            if workspace is not None:
                body["workspace_id"] = _result(frames, workspace)["workspace"]["id"]
            return body

        return params

    def release(mutation_id: str, opened: str):  # type: ignore[no-untyped-def]
        return lambda: {
            "mutation_id": mutation_id,
            "subscription_id": _result(frames, opened)["subscription_id"],
        }

    def submit(mutation_id: str, opened: str, prompt: str):  # type: ignore[no-untyped-def]
        return lambda: {
            "mutation_id": mutation_id,
            "subscription_id": _result(frames, opened)["subscription_id"],
            "prompt": prompt,
        }

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind1", "workspace.bind", {"mutation_id": "m1", "path": str(first)}),
            ("bind2", "workspace.bind", {"mutation_id": "m2", "path": str(second)}),
            ("open", "session.createInteractive", {"mutation_id": "m3"}),
            ("run0", "interaction.submit", submit("m4", "open", "hello")),
            ("rel0", "session.releaseInteractive", release("m5", "open")),
            ("res1", "session.resumeInteractive", resume("m6", "bind1")),
            ("run1", "interaction.submit", submit("m7", "res1", "read it")),
            ("rel1", "session.releaseInteractive", release("m8", "res1")),
            ("res2", "session.resumeInteractive", resume("m9", "bind2")),
            ("run2", "interaction.submit", submit("m10", "res2", "read it again")),
            ("rel2", "session.releaseInteractive", release("m11", "res2")),
            ("res3", "session.resumeInteractive", resume("m12", None)),
            ("run3", "interaction.submit", submit("m13", "res3", "and now?")),
        ],
    )

    for req_id in ("run0", "run1", "run2", "run3"):
        assert _result(frames, req_id)["termination_reason"] == "natural-completion"
    requests = rig.model.requests
    assert len(requests) == 7
    assert requests[0].tools == []
    assert "read_file" in _tool_names(requests[1])
    assert "read_file" in _tool_names(requests[3])
    assert requests[6].tools == []
    assert "hello" in repr(requests[1].context)  # the conversation carried over
    completed = {
        event["payload"]["call_id"]: event["payload"]
        for event in _events(frames, "tool-call-completed")
    }
    assert completed["c1"]["outcome"] == "success"
    assert "notes in first" in json.dumps(completed["c1"]["outputs"])
    assert completed["c2"]["outcome"] == "success"
    assert "notes in second" in json.dumps(completed["c2"]["outputs"])
    assert completed["c3"]["outcome"] == "failure"
    assert "notes in first" not in json.dumps(completed["c3"])
    # No path outside the folder in the reason; the test folder's name is matched
    # because escaping (repr, JSON) would hide the whole path.
    assert tmp_path.name not in completed["c3"]["error"]["reason"]


def _error(frames: list[dict], req_id: str) -> dict:
    frame = next(frame for frame in frames if frame.get("id") == req_id)
    assert "result" not in frame, frame
    return frame


def _poison_binding(rig: SimpleNamespace, workspace_id: str, folder: Path) -> None:
    """Point a stored binding at ``folder``, as a binding made before the overlap
    check existed (or whose folder came to hold the profile later) would."""

    bindings = rig.owner.profile_root / "device-private" / "workspace-bindings.json"
    data = json.loads(bindings.read_text(encoding="utf-8"))
    data[workspace_id]["canonical_path"] = str(folder)
    bindings.write_text(json.dumps(data), encoding="utf-8")


async def test_relink_to_an_overlapping_folder_and_revalidate_are_refused(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path)
    frames = rig.frames

    def workspace_id() -> str:
        return _result(frames, "bind")["workspace"]["id"]

    def poison_then_revalidate() -> dict:
        _poison_binding(rig, workspace_id(), tmp_path)
        return {"mutation_id": "m3", "workspace_id": workspace_id()}

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            (
                "relink",
                "workspace.relink",
                lambda: {
                    "mutation_id": "m2",
                    "workspace_id": workspace_id(),
                    "path": str(tmp_path),
                },
            ),
            ("revalidate", "workspace.revalidate", poison_then_revalidate),
            ("list", "workspace.list", {}),
        ],
    )

    relinked = _error(frames, "relink")
    assert relinked["error"]["code"] == -32602
    assert relinked["error"]["data"]["messageKey"] == "desktop.error.invalid_params"
    revalidated = _error(frames, "revalidate")
    assert revalidated["error"]["code"] == -32006
    assert revalidated["error"]["data"]["recovery"] == "relink_workspace"
    for refused in (relinked, revalidated):
        assert tmp_path.name not in json.dumps(refused)
    [listed] = _result(frames, "list")["workspaces"]
    assert listed["availability"] == "relink_required"


async def test_a_refused_workspace_is_marked_for_relink_and_opens_bound_after(
    tmp_path: Path,
) -> None:
    """The renderer offers Relink only for ``relink_required``; after relinking
    to a folder outside the profile the same workspace opens bound."""

    folder = tmp_path / "ws"
    other = tmp_path / "ws2"
    for each in (folder, other):
        each.mkdir()
    (other / "notes.txt").write_text("notes in ws2", encoding="utf-8")
    rig = _desktop_rig(tmp_path, ("c1", "read_file", {"path": "notes.txt"}), "done")
    frames = rig.frames

    def workspace_id() -> str:
        return _result(frames, "bind")["workspace"]["id"]

    def poison_then_open() -> dict:
        _poison_binding(rig, workspace_id(), tmp_path)
        return {"mutation_id": "m2", "workspace_id": workspace_id()}

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            ("open", "session.createInteractive", poison_then_open),
            ("list", "workspace.list", {}),
            (
                "relink",
                "workspace.relink",
                lambda: {
                    "mutation_id": "m3",
                    "workspace_id": workspace_id(),
                    "path": str(other),
                },
            ),
            (
                "open2",
                "session.createInteractive",
                lambda: {"mutation_id": "m4", "workspace_id": workspace_id()},
            ),
            (
                "run",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m5",
                    "subscription_id": _result(frames, "open2")["subscription_id"],
                    "prompt": "What does notes.txt say?",
                },
            ),
        ],
    )

    refused = _error(frames, "open")
    assert refused["error"]["code"] == -32006
    assert tmp_path.name not in json.dumps(refused)
    [listed] = _result(frames, "list")["workspaces"]
    assert listed["availability"] == "relink_required"
    assert _result(frames, "relink")["workspace"]["availability"] == "available"
    assert _result(frames, "run")["termination_reason"] == "natural-completion"
    assert "read_file" in _tool_names(rig.model.requests[0])
    completed = [event["payload"] for event in _events(frames, "tool-call-completed")]
    assert [payload["outcome"] for payload in completed] == ["success"]
    assert "notes in ws2" in json.dumps(completed[0]["outputs"])


async def test_binding_an_ancestor_of_the_profile_is_refused_without_a_path(
    tmp_path: Path,
) -> None:
    """095 maintainer ruling 2026-12-04: a folder holding the desktop's own
    profile is never a workspace, because the workspace tools read it unasked."""

    rig = _desktop_rig(tmp_path)
    frames = rig.frames

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            # The rig keeps its profile at tmp_path/profile.
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(tmp_path)}),
            ("list", "workspace.list", {}),
        ],
    )

    refused = _error(frames, "bind")
    assert refused["error"]["code"] == -32602
    assert refused["error"]["data"]["category"] == "invalid_params"
    assert refused["error"]["data"]["messageKey"] == "desktop.error.invalid_params"
    # The temp folder's name is matched; escaping would hide the whole path.
    assert tmp_path.name not in json.dumps(refused)
    assert _result(frames, "list")["workspaces"] == []


async def test_a_stored_binding_on_an_ancestor_of_the_profile_never_opens_bound(
    tmp_path: Path,
) -> None:
    """A binding made before the overlap check (or whose folder came to hold the
    profile later) is refused when a session is opened or resumed with it; a
    session without a workspace still works."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path, "first", "second")
    frames = rig.frames

    def workspace_id() -> str:
        return _result(frames, "bind")["workspace"]["id"]

    def poison_then_resume() -> dict:
        _poison_binding(rig, workspace_id(), tmp_path)
        return {
            "mutation_id": "m5",
            "session_id": _result(frames, "open")["session_id"],
            "workspace_id": workspace_id(),
        }

    def submit(mutation_id: str, opened: str):  # type: ignore[no-untyped-def]
        return lambda: {
            "mutation_id": mutation_id,
            "subscription_id": _result(frames, opened)["subscription_id"],
            "prompt": "hi",
        }

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            ("open", "session.createInteractive", {"mutation_id": "m2"}),
            ("run", "interaction.submit", submit("m3", "open")),
            (
                "rel",
                "session.releaseInteractive",
                lambda: {
                    "mutation_id": "m4",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                },
            ),
            ("resume", "session.resumeInteractive", poison_then_resume),
            (
                "create",
                "session.createInteractive",
                lambda: {"mutation_id": "m6", "workspace_id": workspace_id()},
            ),
            ("open2", "session.createInteractive", {"mutation_id": "m7"}),
            ("run2", "interaction.submit", submit("m8", "open2")),
        ],
    )

    for req_id in ("resume", "create"):
        refused = _error(frames, req_id)
        assert refused["error"]["code"] == -32006
        assert refused["error"]["data"]["category"] == "workspace_relink_required"
        assert refused["error"]["data"]["recovery"] == "relink_workspace"
        assert tmp_path.name not in json.dumps(refused)
    assert _result(frames, "run2")["termination_reason"] == "natural-completion"
    requests = rig.model.requests
    assert len(requests) == 2
    assert all(request.tools == [] for request in requests)


async def test_per_run_permission_mode_is_refused_on_the_workspace_tools_host(
    tmp_path: Path,
) -> None:
    """095 review follow-up: the workspace tools host offers no per-run mode, so
    a submit naming one is refused before any model request; the next plain
    submit still runs."""

    rig = _desktop_rig(tmp_path, "plain reply")
    frames = rig.frames

    def submit(mutation_id: str, **extra: str):  # type: ignore[no-untyped-def]
        return lambda: {
            "mutation_id": mutation_id,
            "subscription_id": _result(frames, "open")["subscription_id"],
            "prompt": "hi",
            **extra,
        }

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("open", "session.createInteractive", {"mutation_id": "m1"}),
            (
                "moded",
                "interaction.submit",
                submit("m2", permission_mode="acceptEdits"),
            ),
            ("plain", "interaction.submit", submit("m3")),
        ],
    )

    refused = next(frame for frame in frames if frame.get("id") == "moded")
    assert "result" not in refused
    assert refused["error"]["code"] == -32603
    assert refused["error"]["data"]["category"] == "internal_failure"
    assert len(rig.model.requests) == 1
    assert _result(frames, "plain")["termination_reason"] == "natural-completion"


# --- 095 US3: an answer reaches the run that is waiting for it ---


def _requested(kind: str):  # type: ignore[no-untyped-def]
    """A ``_drive`` predicate: the run has raised a request of this kind."""

    return lambda frames: bool(_events(frames, kind))


def _request_id(frames: list[dict], kind: str) -> str:
    return _events(frames, kind)[-1]["payload"]["request_id"]


def _answered_before(frames: list[dict], first: str, then: str) -> bool:
    ids = [frame.get("id") for frame in frames]
    return ids.index(first) < ids.index(then)


@pytest.mark.parametrize("allow", [True, False])
async def test_an_approval_sent_while_the_submit_runs_reaches_that_run(
    tmp_path: Path, allow: bool
) -> None:
    """095 FR-012, research R6: the answer is not queued behind the submit that
    is waiting for it. RED before the fix: the deadline expires."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path,
        ("c1", "write_file", {"path": "out.txt", "content": "written"}),
        "done",
    )
    frames = rig.frames

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            (
                "open",
                "session.createInteractive",
                lambda: {
                    "mutation_id": "m2",
                    "workspace_id": _result(frames, "bind")["workspace"]["id"],
                },
            ),
            (
                "run",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m3",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                    "prompt": "Write out.txt",
                },
            ),
            (
                "answer",
                "interaction.answerApproval",
                lambda: {
                    "mutation_id": "m4",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                    "request_id": _request_id(frames, "approval-requested"),
                    "allow": allow,
                },
                _requested("approval-requested"),
            ),
        ],
        deadline=10,
    )

    assert _result(frames, "answer")["accepted"] is True
    assert _answered_before(frames, "answer", "run")
    assert _result(frames, "run")["termination_reason"] == "natural-completion"
    assert (folder / "out.txt").exists() is allow
    if allow:
        assert (folder / "out.txt").read_text(encoding="utf-8") == "written"


async def test_a_question_answer_sent_while_the_submit_runs_reaches_that_run(
    tmp_path: Path,
) -> None:
    """095 FR-012: the same path for ``interaction.answerQuestion``."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path,
        (
            "q1",
            "ask_user",
            {"questions": [{"text": "Which colour?", "options": ["teal", "red"]}]},
        ),
        "noted",
    )
    frames = rig.frames

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            (
                "open",
                "session.createInteractive",
                lambda: {
                    "mutation_id": "m2",
                    "workspace_id": _result(frames, "bind")["workspace"]["id"],
                },
            ),
            (
                "run",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m3",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                    "prompt": "Ask me",
                },
            ),
            (
                "answer",
                "interaction.answerQuestion",
                lambda: {
                    "mutation_id": "m4",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                    "request_id": _request_id(frames, "question-asked"),
                    "answers": ["teal"],
                },
                _requested("question-asked"),
            ),
        ],
        deadline=10,
    )

    assert _result(frames, "answer")["accepted"] is True
    assert _answered_before(frames, "answer", "run")
    assert _result(frames, "run")["termination_reason"] == "natural-completion"
    assert "teal" in repr(rig.model.requests[-1].context)


async def test_a_workspace_probe_sent_while_the_submit_runs_is_answered(
    tmp_path: Path,
) -> None:
    """096 FR-018: the probe is not queued behind a submit parked on a dialog.
    RED before the fix: the probe waits for the run, so the deadline expires."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path,
        ("c1", "write_file", {"path": "out.txt", "content": "written"}),
        "done",
    )
    frames = rig.frames

    def subscription() -> str:
        return _result(frames, "open")["subscription_id"]

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            (
                "open",
                "session.createInteractive",
                lambda: {
                    "mutation_id": "m2",
                    "workspace_id": _result(frames, "bind")["workspace"]["id"],
                },
            ),
            (
                "run",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m3",
                    "subscription_id": subscription(),
                    "prompt": "Write out.txt",
                },
            ),
            (
                "probe",
                "workspace.probe",
                {},
                _requested("approval-requested"),
            ),
            (
                "answer",
                "interaction.answerApproval",
                lambda: {
                    "mutation_id": "m4",
                    "subscription_id": subscription(),
                    "request_id": _request_id(frames, "approval-requested"),
                    "allow": False,
                },
                lambda frames: any(frame.get("id") == "probe" for frame in frames),
            ),
        ],
        deadline=10,
    )

    workspace_id = _result(frames, "bind")["workspace"]["id"]
    assert _result(frames, "probe") == {
        "workspaces": [{"id": workspace_id, "present": True}]
    }
    assert _answered_before(frames, "probe", "run")
    assert _result(frames, "run")["termination_reason"] == "natural-completion"


@pytest.mark.parametrize("owner", ["backup", "restore"])
async def test_a_workspace_probe_answers_while_another_owner_holds_the_lease(
    tmp_path: Path, owner: str
) -> None:
    """096 FR-019: no mutation id, no lease. Holding the lease as a restore
    reservation does between ``restore.validate`` and its commit or cancel,
    a revalidate is refused busy while the probe still answers."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path)
    frames = rig.frames

    def hold_the_lease() -> dict:
        rig.owner.mutation_lease.acquire(owner, "reservation")
        return {}

    def move_folder_away() -> dict:
        folder.rename(tmp_path / "away")
        return {}

    def move_folder_back() -> dict:
        (tmp_path / "away").rename(folder)
        return {}

    def workspace_id() -> str:
        return _result(frames, "bind")["workspace"]["id"]

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            ("held", "workspace.probe", hold_the_lease),
            ("gone", "workspace.probe", move_folder_away),
            ("back", "workspace.probe", move_folder_back),
            (
                "revalidate",
                "workspace.revalidate",
                lambda: {"mutation_id": "m2", "workspace_id": workspace_id()},
            ),
        ],
    )

    for req_id, present in (("held", True), ("gone", False), ("back", True)):
        assert _result(frames, req_id) == {
            "workspaces": [{"id": workspace_id(), "present": present}]
        }
    assert _error(frames, "revalidate")["error"]["data"]["category"] == "busy"
    assert rig.owner.mutation_lease.held_by(owner, "reservation")


async def test_serve_rpc_keeps_driving_the_run_when_a_frame_beside_it_fails() -> None:
    """095 T026: a frame handled beside the submit fails on its own; the loop
    still answers the submit and ends when input closes."""

    import anyio

    submit_started = anyio.Event()
    submit_may_end = anyio.Event()

    class _Dispatcher:
        async def handle_frame(self, raw: str) -> list[dict]:
            msg = json.loads(raw)
            if msg["method"] == "interaction.submit":
                submit_started.set()
                await submit_may_end.wait()
            elif msg["method"] == "interaction.answerApproval":
                submit_may_end.set()
                raise RuntimeError("this frame failed")
            return [{"jsonrpc": "2.0", "id": msg["id"], "result": {}}]

    lines = iter(["run", "answer"])
    methods = {"run": "interaction.submit", "answer": "interaction.answerApproval"}
    frames: list[dict] = []

    async def read_line() -> str | None:
        req_id = next(lines, None)
        if req_id is None:
            return None
        if req_id == "answer":
            await submit_started.wait()
        return json.dumps(
            {"jsonrpc": "2.0", "id": req_id, "method": methods[req_id], "params": {}}
        )

    with anyio.fail_after(5):
        await bridge.serve_rpc(_Dispatcher(), read_line, write_frame=frames.append)

    assert [frame["id"] for frame in frames] == ["run"]


async def test_a_probe_read_behind_a_queued_submit_still_waits_for_restore_commit() -> (
    None
):
    """Review I2 (096 contract, "When it waits"): a probe read after a submit
    the lane has not started yet waits for that submit, so it cannot run beside
    a ``restore.commit`` still ahead of the submit; once the submit starts, the
    probe answers beside it rather than after the run."""

    import anyio

    log: list[str] = []
    commit_may_end = anyio.Event()
    probe_answered = anyio.Event()

    class _Dispatcher:
        async def handle_frame(self, raw: str) -> list[dict]:
            msg = json.loads(raw)
            method = msg["method"]
            log.append(f"{method} start")
            if method == "restore.commit":
                await commit_may_end.wait()
            elif method == "interaction.submit":
                await probe_answered.wait()  # the run lasts until the probe answers
            elif method == "workspace.probe":
                probe_answered.set()
            log.append(f"{method} end")
            return [{"jsonrpc": "2.0", "id": msg["id"], "result": {}}]

    lines = iter(
        [
            ("commit", "restore.commit"),
            ("run", "interaction.submit"),
            ("probe", "workspace.probe"),
        ]
    )
    frames: list[dict] = []

    async def read_line() -> str | None:
        line = next(lines, None)
        if line is None:
            # Every frame is read: a probe let in at once would have run by now.
            await anyio.wait_all_tasks_blocked()
            assert log == ["restore.commit start"]
            commit_may_end.set()
            return None
        req_id, method = line
        return json.dumps(
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": {}}
        )

    with anyio.fail_after(5):
        await bridge.serve_rpc(_Dispatcher(), read_line, write_frame=frames.append)

    assert log == [
        "restore.commit start",
        "restore.commit end",
        "interaction.submit start",
        "workspace.probe start",
        "workspace.probe end",
        "interaction.submit end",
    ]
    assert [frame["id"] for frame in frames] == ["commit", "probe", "run"]


def _slow_backup(rig: SimpleNamespace, *, until: Callable[[], bool]) -> dict:
    """Make the next Host snapshot export wait (up to a few seconds) until
    ``until`` holds, so other frames can be sent while a backup is written."""

    import threading

    started = threading.Event()
    export = rig.host.export_portable_snapshot

    def slow_export(destination: Path):  # type: ignore[no-untyped-def]
        started.set()
        deadline = time.monotonic() + 3
        while not until() and time.monotonic() < deadline:
            time.sleep(0.01)
        return export(destination)

    rig.host.export_portable_snapshot = slow_export
    return {"started": started}


async def test_a_workspace_probe_is_answered_while_a_backup_is_written(
    tmp_path: Path,
) -> None:
    """#25: ``backup.create`` does not hold up the request loop; a probe sent
    while the backup is being written is answered before the backup returns.
    RED before the fix: the probe is read only after the backup returns."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path)
    frames = rig.frames
    backup = _slow_backup(
        rig, until=lambda: any(frame.get("id") == "probe" for frame in frames)
    )

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            (
                "backup",
                "backup.create",
                {
                    "mutation_id": "m2",
                    "acknowledgement": True,
                    "destination_path": str(tmp_path / "during-probe.zip"),
                },
            ),
            ("probe", "workspace.probe", {}, lambda _: backup["started"].is_set()),
        ],
    )

    workspace_id = _result(frames, "bind")["workspace"]["id"]
    assert _result(frames, "probe") == {
        "workspaces": [{"id": workspace_id, "present": True}]
    }
    assert _answered_before(frames, "probe", "backup")
    assert _result(frames, "backup")["finalized"] is True


async def test_mutations_sent_while_a_backup_is_written_wait_for_it_in_order(
    tmp_path: Path,
) -> None:
    """#25 decision: a second ``backup.create`` and a ``workspace.remove`` sent
    while a backup is written are not refused; they wait for it and then run in
    the order they were sent, as before the backup stopped holding up the loop."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path)
    frames = rig.frames
    backup = _slow_backup(
        rig, until=lambda: any(frame.get("id") == "probe" for frame in frames)
    )

    def sent_during_backup(_frames: list[dict]) -> bool:
        return backup["started"].is_set()

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            (
                "backup",
                "backup.create",
                {
                    "mutation_id": "m2",
                    "acknowledgement": True,
                    "destination_path": str(tmp_path / "first.zip"),
                },
            ),
            (
                "backup2",
                "backup.create",
                {
                    "mutation_id": "m3",
                    "acknowledgement": True,
                    "destination_path": str(tmp_path / "second.zip"),
                },
                sent_during_backup,
            ),
            (
                "remove",
                "workspace.remove",
                lambda: {
                    "mutation_id": "m4",
                    "workspace_id": _result(frames, "bind")["workspace"]["id"],
                },
                sent_during_backup,
            ),
            ("probe", "workspace.probe", {}, sent_during_backup),
        ],
    )

    answered = [frame.get("id") for frame in frames if "id" in frame]
    assert answered.index("backup") < answered.index("backup2")
    assert answered.index("backup2") < answered.index("remove")
    assert _result(frames, "backup")["finalized"] is True
    assert _result(frames, "backup2")["finalized"] is True
    assert _result(frames, "remove")["removed"] is True


# --- 095: quitting while a run waits for the person ---


def _open_bound_and_submit(frames: list[dict], folder: Path, prompt: str) -> list:
    return [
        ("init", "initialize", _initialize_params()),
        ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
        (
            "open",
            "session.createInteractive",
            lambda: {
                "mutation_id": "m2",
                "workspace_id": _result(frames, "bind")["workspace"]["id"],
            },
        ),
        (
            "run",
            "interaction.submit",
            lambda: {
                "mutation_id": "m3",
                "subscription_id": _result(frames, "open")["subscription_id"],
                "prompt": prompt,
            },
        ),
    ]


def _closed_reasons(frames: list[dict]) -> list[str]:
    return [
        frame["params"]["reason"]
        for frame in frames
        if frame.get("method") == "runtime.subscriptionClosed"
    ]


async def test_input_closing_while_an_approval_is_pending_ends_the_run_and_tears_down(
    tmp_path: Path,
) -> None:
    """At stdin EOF a pending approval is resolved as not allowed, the submit is
    answered and teardown runs. RED before the fix: the deadline expires."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path,
        ("c1", "write_file", {"path": "out.txt", "content": "written"}),
        "done",
    )
    frames = rig.frames

    await _drive(
        rig,
        _open_bound_and_submit(frames, folder, "Write out.txt"),
        eof_when=_requested("approval-requested"),
        deadline=10,
    )

    assert _result(frames, "run")["termination_reason"] == "cancelled"
    [resolved] = _events(frames, "approval-resolved")
    assert resolved["payload"]["decision"] == "deny"
    assert not (folder / "out.txt").exists()
    assert _closed_reasons(frames) == ["shutdown"]


async def test_shutdown_while_an_approval_is_pending_ends_the_run_then_shuts_down(
    tmp_path: Path,
) -> None:
    """``system.shutdown`` sent while the submit waits on an approval: the run is
    cancelled, the submit is answered first, then shutdown answers ok. RED before
    the fix: the deadline expires."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path,
        ("c1", "write_file", {"path": "out.txt", "content": "written"}),
        "done",
    )
    frames = rig.frames

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Write out.txt"),
            (
                "bye",
                "system.shutdown",
                {"mutation_id": "m4"},
                _requested("approval-requested"),
            ),
        ],
        deadline=10,
    )

    assert _result(frames, "run")["termination_reason"] == "cancelled"
    assert _result(frames, "bye") == {"ok": True}
    assert _answered_before(frames, "run", "bye")
    [resolved] = _events(frames, "approval-resolved")
    assert resolved["payload"]["decision"] == "deny"
    assert not (folder / "out.txt").exists()
    assert _closed_reasons(frames) == ["shutdown"]


async def test_a_submit_queued_behind_the_cancelled_run_is_refused_not_started(
    tmp_path: Path,
) -> None:
    """Frames keep their order at shutdown: a submit queued behind the run that
    shutdown cancels is answered "shutting down" and never reaches the model."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path,
        ("c1", "write_file", {"path": "out.txt", "content": "written"}),
        "done",
    )
    frames = rig.frames

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Write out.txt"),
            (
                "again",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m4",
                    "subscription_id": _result(frames, "open")["subscription_id"],
                    "prompt": "and again",
                },
                _requested("approval-requested"),
            ),
            ("bye", "system.shutdown", {"mutation_id": "m5"}, lambda _frames: True),
        ],
        deadline=10,
    )

    assert _result(frames, "run")["termination_reason"] == "cancelled"
    refused = _error(frames, "again")
    assert refused["error"]["data"]["messageKey"] == "desktop.error.shutting_down"
    assert _result(frames, "bye") == {"ok": True}
    ids = [frame.get("id") for frame in frames if frame.get("id")]
    assert ids.index("run") < ids.index("again") < ids.index("bye")
    assert len(rig.model.requests) == 1


async def test_input_closing_while_a_question_is_pending_ends_the_run_unanswered(
    tmp_path: Path,
) -> None:
    """At stdin EOF a pending question is left unanswered and the run ends. RED
    before the fix: the deadline expires."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path,
        (
            "q1",
            "ask_user",
            {"questions": [{"text": "Which colour?", "options": ["teal", "red"]}]},
        ),
        "noted",
    )
    frames = rig.frames

    await _drive(
        rig,
        _open_bound_and_submit(frames, folder, "Ask me"),
        eof_when=_requested("question-asked"),
        deadline=10,
    )

    assert _result(frames, "run")["termination_reason"] == "cancelled"
    assert _events(frames, "question-answered") == []
    assert _closed_reasons(frames) == ["shutdown"]


async def test_input_closing_with_no_run_in_flight_tears_down_as_before(
    tmp_path: Path,
) -> None:
    """The plain case is unchanged: the run already ended, EOF tears down."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path, "plain reply")
    frames = rig.frames

    await _drive(rig, _open_bound_and_submit(frames, folder, "hi"), deadline=10)

    assert _result(frames, "run")["termination_reason"] == "natural-completion"
    assert _closed_reasons(frames) == ["shutdown"]
    states = [
        frame["params"]["state"]
        for frame in frames
        if frame.get("method") == "runtime.state"
    ]
    assert states == ["opened", "draining"]


# --- 095: teardown when the parent has stopped reading ---


def _pipe_writer(reader_gone: dict[str, bool]):  # type: ignore[no-untyped-def]
    """A ``SerializedWriter`` over a pipe whose reader can go away: every write
    after that fails as Windows reports a closed pipe (``EINVAL``)."""

    def wrap(record: Callable[[dict], None]) -> Callable[[dict], None]:
        from protocol import SerializedWriter  # the rig has put it on sys.path

        def write_bytes(frame: bytes) -> None:
            if reader_gone["value"]:
                raise OSError(22, "Invalid argument")
            record(json.loads(frame))

        return SerializedWriter(write_bytes).write_obj

    return wrap


def _count_host_closes(monkeypatch: pytest.MonkeyPatch, host: object) -> dict[str, int]:
    from loopplane.host import LoopPlaneHost

    closes = {"count": 0}
    original = LoopPlaneHost.aclose

    async def counted(target: LoopPlaneHost) -> None:
        if target is host:
            closes["count"] += 1
        await original(target)

    monkeypatch.setattr(LoopPlaneHost, "aclose", counted)
    return closes


async def test_teardown_finishes_when_the_parent_stopped_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fault B: the parent's reader is gone before input ends, so teardown's
    first notification fails. Every step still runs, and a second teardown does
    nothing. RED before the fix: the write error escapes and the Host stays
    open."""

    reader_gone = {"value": False}
    rig = _desktop_rig(tmp_path, "plain", wrap_writer=_pipe_writer(reader_gone))
    closes = _count_host_closes(monkeypatch, rig.host)

    def parent_gone_after_open(frames: list[dict]) -> bool:
        if any(frame.get("id") == "open" for frame in frames):
            reader_gone["value"] = True
        return reader_gone["value"]

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("open", "session.createInteractive", {"mutation_id": "m1"}),
        ],
        eof_when=parent_gone_after_open,
        deadline=10,
    )

    assert closes["count"] == 1
    await rig.dispatcher.aclose()  # the entrypoint's own finally calls it again
    assert closes["count"] == 1


async def test_a_failing_teardown_step_does_not_stop_the_later_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real step failure is reported, the steps after it still run, and the
    retry the entrypoint makes runs the failed step again. RED before the fix:
    the Host is never closed."""

    rig = _desktop_rig(tmp_path)
    import methods.capability as capability  # the rig has put it on sys.path

    closes = _count_host_closes(monkeypatch, rig.host)
    capability_closes = {"count": 0}

    async def fail_first_close(_self: object) -> None:
        capability_closes["count"] += 1
        if capability_closes["count"] == 1:
            raise RuntimeError("capability close failed")

    monkeypatch.setattr(capability.CapabilityMethods, "aclose", fail_first_close)

    try:
        with pytest.raises(RuntimeError, match="capability close failed"):
            await rig.dispatcher.aclose()
        assert closes["count"] == 1

        await rig.dispatcher.aclose()
        assert capability_closes["count"] == 2
        assert closes["count"] == 1
    finally:
        rig.owner.release()


# --- 095 US4/US5: answers, cancel and restart while a dialog waits ---


_ASK_COLOUR = (
    "q1",
    "ask_user",
    {"questions": [{"text": "Which colour?", "options": ["teal", "red"]}]},
)
_WRITE_OUT = ("c1", "write_file", {"path": "out.txt", "content": "written"})


class _EchoAnswerModel:
    """Asks one question, then replies with the answer the run passed back."""

    def __init__(self) -> None:
        self.calls = 0

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: object):  # type: ignore[no-untyped-def]
        from loopplane.model import (
            TextIncrement,
            TokenUsage,
            ToolCallRequest,
            TurnEnd,
        )
        from loopplane.model.content import TextBlock, ToolResultBlock

        usage = TokenUsage(input_tokens=1, output_tokens=1)
        self.calls += 1
        if self.calls == 1:
            call_id, tool_name, call_input = _ASK_COLOUR
            yield ToolCallRequest(
                call_id=call_id, tool_name=tool_name, input=call_input
            )
            yield TurnEnd(stop_reason="tool-use", usage=usage)
            return
        results = [
            block
            for message in request.context  # type: ignore[attr-defined]
            for block in message.blocks
            if isinstance(block, ToolResultBlock) and block.call_id == "q1"
        ]
        answer = "".join(
            output.text
            for output in results[-1].outputs
            if isinstance(output, TextBlock)
        )
        yield TextIncrement(text=f"You chose {answer}")
        yield TurnEnd(stop_reason="end-turn", usage=usage)


def _reply_text(frames: list[dict]) -> str:
    return "".join(
        event["payload"]["text"]
        for event in _events(frames, "assistant-output-increment")
    )


def _sub(frames: list[dict], opened: str = "open"):  # type: ignore[no-untyped-def]
    return lambda: _result(frames, opened)["subscription_id"]


def _answered(req_id: str):  # type: ignore[no-untyped-def]
    """A ``_drive`` predicate: the request with this id has been answered."""

    return lambda frames: any(frame.get("id") == req_id for frame in frames)


async def test_a_question_answer_reaches_the_run_and_the_reply_uses_it(
    tmp_path: Path,
) -> None:
    """095 T036, FR-012: ``interaction.answerQuestion`` sent while the submit is
    in flight reaches the run; the next model request carries the chosen
    option and the reply is built from it."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path, model=_EchoAnswerModel())
    frames = rig.frames
    sub = _sub(frames)

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Ask me"),
            (
                "answer",
                "interaction.answerQuestion",
                lambda: {
                    "mutation_id": "m4",
                    "subscription_id": sub(),
                    "request_id": _request_id(frames, "question-asked"),
                    "answers": ["red"],
                },
                _requested("question-asked"),
            ),
        ],
        deadline=10,
    )

    assert _result(frames, "answer")["accepted"] is True
    assert _answered_before(frames, "answer", "run")
    assert _result(frames, "run")["termination_reason"] == "natural-completion"
    assert len(_events(frames, "question-answered")) == 1
    assert _reply_text(frames) == "You chose red"


async def test_cancel_with_an_approval_pending_writes_nothing_and_the_next_submit_runs(
    tmp_path: Path,
) -> None:
    """095 T038, FR-015: Cancel with the approval dialog open closes the request
    as not allowed, ends the submit as cancelled, writes nothing, and the next
    message on the same subscription gets a reply."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path, _WRITE_OUT, "follow-up reply")
    frames = rig.frames
    sub = _sub(frames)

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Write out.txt"),
            (
                "stop",
                "interaction.cancel",
                lambda: {"mutation_id": "m4", "subscription_id": sub()},
                _requested("approval-requested"),
            ),
            (
                "again",
                "interaction.submit",
                lambda: {"mutation_id": "m5", "subscription_id": sub(), "prompt": "hi"},
            ),
        ],
        deadline=10,
    )

    assert _result(frames, "stop")["cancelled"] is True
    assert _result(frames, "run")["termination_reason"] == "cancelled"
    [resolved] = _events(frames, "approval-resolved")
    assert resolved["payload"]["decision"] == "deny"
    assert list(folder.iterdir()) == []
    assert _result(frames, "again")["termination_reason"] == "natural-completion"
    assert _reply_text(frames).endswith("follow-up reply")
    assert len(rig.model.requests) == 2


@pytest.mark.parametrize(
    ("turn", "kind"),
    [(_WRITE_OUT, "approval-requested"), (_ASK_COLOUR, "question-asked")],
    ids=["approval", "question"],
)
async def test_releasing_the_subscription_while_a_request_is_pending_ends_the_run(
    tmp_path: Path, turn: tuple[str, str, dict], kind: str
) -> None:
    """095 T038, FR-016: closing the pane (``session.releaseInteractive``) with
    a dialog open has Cancel's result -- the run ends cancelled, the approval is
    not allowed or the question goes unanswered, nothing is written -- and the
    conversation resumes and answers the next message."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path, turn, "follow-up reply")
    frames = rig.frames

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Do it"),
            (
                "close",
                "session.releaseInteractive",
                lambda: {"mutation_id": "m4", "subscription_id": _sub(frames)()},
                _requested(kind),
            ),
            (
                "resume",
                "session.resumeInteractive",
                lambda: {
                    "mutation_id": "m5",
                    "session_id": _result(frames, "open")["session_id"],
                    "workspace_id": _result(frames, "bind")["workspace"]["id"],
                },
            ),
            (
                "again",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m6",
                    "subscription_id": _sub(frames, "resume")(),
                    "prompt": "hi",
                },
            ),
        ],
        deadline=10,
    )

    assert _result(frames, "close")["released"] is True
    assert _result(frames, "run")["termination_reason"] == "cancelled"
    assert _events(frames, "question-answered") == []
    assert [e["payload"]["decision"] for e in _events(frames, "approval-resolved")] == (
        ["deny"] if kind == "approval-requested" else []
    )
    assert list(folder.iterdir()) == []
    assert _result(frames, "again")["termination_reason"] == "natural-completion"
    assert len(_events(frames, kind)) == 1


async def test_an_approval_pending_when_the_sidecar_ends_is_gone_after_restart(
    tmp_path: Path,
) -> None:
    """095 T039, FR-016: the sidecar ends (input closes) with an approval open;
    a new sidecar on the same profile resumes the conversation, raises no
    approval request, and nothing was written."""

    folder = tmp_path / "ws"
    folder.mkdir()
    first = _desktop_rig(tmp_path, _WRITE_OUT, "done")
    await _drive(
        first,
        _open_bound_and_submit(first.frames, folder, "Write out.txt"),
        eof_when=_requested("approval-requested"),
        deadline=10,
    )
    assert _result(first.frames, "run")["termination_reason"] == "cancelled"
    session_id = _result(first.frames, "open")["session_id"]
    workspace_id = _result(first.frames, "bind")["workspace"]["id"]

    second = _desktop_rig(tmp_path, "back again")
    frames = second.frames
    await _drive(
        second,
        [
            ("init", "initialize", _initialize_params()),
            (
                "resume",
                "session.resumeInteractive",
                {
                    "mutation_id": "m1",
                    "session_id": session_id,
                    "workspace_id": workspace_id,
                },
            ),
            (
                "again",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m2",
                    "subscription_id": _sub(frames, "resume")(),
                    "prompt": "hi",
                },
            ),
        ],
        deadline=10,
    )

    assert _result(frames, "again")["termination_reason"] == "natural-completion"
    assert _events(frames, "approval-requested") == []
    assert _events(frames, "tool-call-started") == []
    assert list(folder.iterdir()) == []
    assert len(second.model.requests) == 1
    assert "Write out.txt" in repr(second.model.requests[0].context)


@pytest.mark.parametrize("late", ["while_unwinding", "after_the_run"])
async def test_an_answer_for_a_request_the_cancel_closed_is_refused(
    tmp_path: Path, late: str
) -> None:
    """An ``answerApproval`` for the request a Cancel closed -- sent right after
    the Cancel, or after the cancelled submit answered -- is refused as not
    pending with no effect, and the next submit completes."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path, _WRITE_OUT, "follow-up reply")
    frames = rig.frames
    sub = _sub(frames)
    late_answer: tuple = (
        "late",
        "interaction.answerApproval",
        lambda: {
            "mutation_id": "m5",
            "subscription_id": sub(),
            "request_id": _request_id(frames, "approval-requested"),
            "allow": True,
        },
    )
    if late == "after_the_run":
        late_answer = (*late_answer, _answered("run"))

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Write out.txt"),
            (
                "stop",
                "interaction.cancel",
                lambda: {"mutation_id": "m4", "subscription_id": sub()},
                _requested("approval-requested"),
            ),
            late_answer,
            (
                "again",
                "interaction.submit",
                lambda: {"mutation_id": "m6", "subscription_id": sub(), "prompt": "hi"},
            ),
        ],
        deadline=10,
    )

    assert _result(frames, "late")["accepted"] is False
    assert _result(frames, "run")["termination_reason"] == "cancelled"
    [resolved] = _events(frames, "approval-resolved")
    assert resolved["payload"]["decision"] == "deny"
    assert list(folder.iterdir()) == []
    assert _result(frames, "again")["termination_reason"] == "natural-completion"


class _SlowStreamModel:
    """Streams a long reply slowly, so input can close in the middle of it."""

    total = 400

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: object):  # type: ignore[no-untyped-def]
        import anyio

        from loopplane.model import TextIncrement, TokenUsage, TurnEnd

        for index in range(self.total):
            yield TextIncrement(text=f"w{index} ")
            await anyio.sleep(0.05)
        yield TurnEnd(
            stop_reason="end-turn", usage=TokenUsage(input_tokens=1, output_tokens=1)
        )


async def test_input_closing_during_a_streaming_turn_cancels_it_and_tears_down(
    tmp_path: Path,
) -> None:
    """Input closes while a reply streams and no dialog is open: ``serve_rpc``
    returns, the run ends cancelled before its stream finishes, and teardown
    completes (``_drive`` releases the profile, which refuses an open Host)."""

    rig = _desktop_rig(tmp_path, model=_SlowStreamModel())
    frames = rig.frames

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("open", "session.createInteractive", {"mutation_id": "m1"}),
            (
                "run",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m2",
                    "subscription_id": _sub(frames)(),
                    "prompt": "go",
                },
            ),
        ],
        eof_when=lambda f: len(_events(f, "assistant-output-increment")) >= 3,
        deadline=10,
    )

    assert _result(frames, "run")["termination_reason"] == "cancelled"
    assert len(_events(frames, "assistant-output-increment")) < _SlowStreamModel.total
    assert _closed_reasons(frames) == ["shutdown"]


class _ByPromptModel:
    """Answers by the prompt, not by turn order, so a run that is cancelled
    before or after its first model call leaves the next run unaffected. A list
    is several calls, one for each turn of that run."""

    def __init__(
        self,
        turns: dict[str, str | tuple[str, str, dict] | list[tuple[str, str, dict]]],
    ) -> None:
        self._turns = turns
        self._rest: list[tuple[str, str, dict]] = []

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: object):  # type: ignore[no-untyped-def]
        from loopplane.model import TextIncrement, TokenUsage, ToolCallRequest, TurnEnd
        from loopplane.model.content import TextBlock

        usage = TokenUsage(input_tokens=1, output_tokens=1)
        last = request.context[-1]  # type: ignore[attr-defined]
        prompt = "".join(b.text for b in last.blocks if isinstance(b, TextBlock))
        turn = self._turns.get(prompt, "ok")
        if prompt:
            self._rest = list(turn) if isinstance(turn, list) else []
        if self._rest:
            turn = self._rest.pop(0)
        if isinstance(turn, tuple):
            call_id, tool_name, call_input = turn
            yield ToolCallRequest(
                call_id=call_id, tool_name=tool_name, input=call_input
            )
            yield TurnEnd(stop_reason="tool-use", usage=usage)
            return
        yield TextIncrement(text=turn)
        yield TurnEnd(stop_reason="end-turn", usage=usage)


def _now(_frames: list[dict]) -> bool:
    """A ``_drive`` predicate that holds at once: the frame is read right after
    the one before it, before the lane has started that one."""

    return True


@pytest.mark.parametrize(
    ("turn", "kind"),
    [(_WRITE_OUT, "approval-requested"), (_ASK_COLOUR, "question-asked")],
    ids=["approval", "question"],
)
async def test_a_release_read_right_after_its_submit_ends_that_run(
    tmp_path: Path, turn: tuple[str, str, dict], kind: str
) -> None:
    """Review I1: a ``session.releaseInteractive`` read before the lane starts
    its submit still ends that run as cancelled, instead of queueing behind a
    run that then parks on a dialog. RED before the fix: the deadline expires
    and the release is never answered."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path, model=_ByPromptModel({"Do it": turn, "hi": "follow-up reply"})
    )
    frames = rig.frames

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Do it"),
            (
                "close",
                "session.releaseInteractive",
                lambda: {"mutation_id": "m4", "subscription_id": _sub(frames)()},
                _now,
            ),
            (
                "resume",
                "session.resumeInteractive",
                lambda: {
                    "mutation_id": "m5",
                    "session_id": _result(frames, "open")["session_id"],
                    "workspace_id": _result(frames, "bind")["workspace"]["id"],
                },
            ),
            (
                "again",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m6",
                    "subscription_id": _sub(frames, "resume")(),
                    "prompt": "hi",
                },
            ),
        ],
        deadline=10,
    )

    assert _result(frames, "close")["released"] is True
    assert _result(frames, "run")["termination_reason"] == "cancelled"
    assert _events(frames, "question-answered") == []
    assert {e["payload"]["decision"] for e in _events(frames, "approval-resolved")} <= {
        "deny"
    }
    assert list(folder.iterdir()) == []
    assert _result(frames, "again")["termination_reason"] == "natural-completion"
    assert _reply_text(frames).endswith("follow-up reply")


async def test_a_cancel_read_right_after_its_submit_ends_that_run(
    tmp_path: Path,
) -> None:
    """Review P1: an ``interaction.cancel`` read before the lane starts its
    submit ends that run, not nothing after it, and the next submit completes.
    RED before the fix: the cancel queues behind the run, which parks on the
    approval, and the deadline expires."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path, model=_ByPromptModel({"Do it": _WRITE_OUT, "hi": "follow-up reply"})
    )
    frames = rig.frames
    sub = _sub(frames)

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Do it"),
            (
                "stop",
                "interaction.cancel",
                lambda: {"mutation_id": "m4", "subscription_id": sub()},
                _now,
            ),
            (
                "again",
                "interaction.submit",
                lambda: {"mutation_id": "m5", "subscription_id": sub(), "prompt": "hi"},
                _answered("run"),
            ),
        ],
        deadline=10,
    )

    assert _result(frames, "stop")["cancelled"] is True
    assert _result(frames, "run")["termination_reason"] == "cancelled"
    assert list(folder.iterdir()) == []
    assert _result(frames, "again")["termination_reason"] == "natural-completion"
    assert _reply_text(frames).endswith("follow-up reply")


async def test_a_workspace_probe_read_right_after_its_submit_answers_beside_it(
    tmp_path: Path,
) -> None:
    """Review I2 (096): a probe read before the lane starts the submit ahead of
    it waits for that submit to start, then answers beside it, not when the
    run ends. RED before the fix: the probe queues behind a run parked on an
    approval and the deadline expires."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path, _WRITE_OUT, "done")
    frames = rig.frames
    sub = _sub(frames)

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Write out.txt"),
            ("probe", "workspace.probe", {}, _now),
            (
                "answer",
                "interaction.answerApproval",
                lambda: {
                    "mutation_id": "m4",
                    "subscription_id": sub(),
                    "request_id": _request_id(frames, "approval-requested"),
                    "allow": False,
                },
                lambda f: _answered("probe")(f) and _requested("approval-requested")(f),
            ),
        ],
        deadline=10,
    )

    workspace_id = _result(frames, "bind")["workspace"]["id"]
    assert _result(frames, "probe") == {
        "workspaces": [{"id": workspace_id, "present": True}]
    }
    assert _answered_before(frames, "probe", "run")
    assert _result(frames, "run")["termination_reason"] == "natural-completion"


async def test_a_slow_folder_check_does_not_hold_up_a_cancel_beside_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review I1 (096): the probe's look at the disk runs off the event loop
    with a deadline, so a folder on a share that answers slowly does not hold
    up a cancel sent beside the same run; past the deadline it is reported
    absent. RED before the fix: the cancel is answered only once the 3 s
    check returns."""

    folder = tmp_path / "ws"
    folder.mkdir()
    answered_at: dict[object, float] = {}
    sent_at: dict[str, float] = {}

    def timed(write: Callable[[dict], None]) -> Callable[[dict], None]:
        def write_frame(frame: dict) -> None:
            answered_at.setdefault(frame.get("id"), time.monotonic())
            write(frame)

        return write_frame

    rig = _desktop_rig(tmp_path, _WRITE_OUT, "done", wrap_writer=timed)
    frames = rig.frames
    sub = _sub(frames)
    bound = str(folder.resolve())
    slow = {"armed": False}
    real_is_dir = Path.is_dir

    def is_dir(self: Path, *args: object, **kwargs: object) -> bool:
        if slow["armed"] and str(self) == bound:
            slow["armed"] = False  # only the probe's check is slow
            time.sleep(3)
        return real_is_dir(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "is_dir", is_dir)

    def arm() -> dict:
        slow["armed"] = True
        return {}

    def cancel() -> dict:
        sent_at["stop"] = time.monotonic()
        return {"mutation_id": "m4", "subscription_id": sub()}

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Write out.txt"),
            ("probe", "workspace.probe", arm, _requested("approval-requested")),
            ("stop", "interaction.cancel", cancel, _now),
        ],
        deadline=15,
    )

    late = answered_at["stop"] - sent_at["stop"]
    assert late < 2, f"cancel answered {late:.2f} s after it was sent"
    assert _answered_before(frames, "stop", "probe")
    assert _result(frames, "stop")["cancelled"] is True
    workspace_id = _result(frames, "bind")["workspace"]["id"]
    assert _result(frames, "probe") == {
        "workspaces": [{"id": workspace_id, "present": False}]
    }
    assert _result(frames, "run")["termination_reason"] == "cancelled"


async def test_input_closing_while_a_release_waits_for_its_submit_tears_down(
    tmp_path: Path,
) -> None:
    """Review N3: the submit, its release and the end of input are all read
    before the lane starts the submit, so the release waits for a submit that
    input closing then stops. Nothing hangs: the run never waits on anyone, the
    release answers, and ``serve_rpc`` returns and tears down."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path, model=_ByPromptModel({"Do it": _WRITE_OUT}))
    frames = rig.frames

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Do it"),
            (
                "close",
                "session.releaseInteractive",
                lambda: {"mutation_id": "m4", "subscription_id": _sub(frames)()},
                _now,
            ),
        ],
        eof_when=_now,
        deadline=10,
    )

    # With ``eof_when=_now`` input closes before the lane takes the submit, and
    # ``stop()`` always runs first, so the submit is refused, never started.
    run = next(frame for frame in frames if frame.get("id") == "run")
    assert run["error"]["data"]["messageKey"] == "desktop.error.shutting_down"
    assert _result(frames, "close")["released"] is True
    assert list(folder.iterdir()) == []
    assert _closed_reasons(frames) == ["released"]


async def test_a_release_of_an_unknown_subscription_during_a_run_leaves_it_alone(
    tmp_path: Path,
) -> None:
    """Review N3: a release naming no open subscription, sent while the run
    waits on an approval, is refused not found at once; the run still takes
    its answer and completes."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(tmp_path, _WRITE_OUT, "done")
    frames = rig.frames

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Write out.txt"),
            (
                "bogus",
                "session.releaseInteractive",
                {"mutation_id": "m4", "subscription_id": "no-such-subscription"},
                _requested("approval-requested"),
            ),
            (
                "answer",
                "interaction.answerApproval",
                lambda: {
                    "mutation_id": "m5",
                    "subscription_id": _sub(frames)(),
                    "request_id": _request_id(frames, "approval-requested"),
                    "allow": True,
                },
            ),
        ],
        deadline=10,
    )

    assert _error(frames, "bogus")["error"]["code"] == -32002
    assert _answered_before(frames, "bogus", "run")
    assert _result(frames, "answer")["accepted"] is True
    assert _result(frames, "run")["termination_reason"] == "natural-completion"
    assert (folder / "out.txt").read_text(encoding="utf-8") == "written"
    assert _closed_reasons(frames) == ["shutdown"]


# --- 095 T043: the success criteria, repeated (SC-002 to SC-005) ---

# One rig per test: building it takes over a second, 20 of them would not fit the
# time a test may take. Each trial still has its own folder, workspace, session
# and subscription (released when the trial ends), so what one trial leaves
# behind is in none of the places another trial looks.
_TRIALS = 20
_OUTSIDE_SCOPE = "path resolves outside the working scope"


class _FrameClock:
    """Notes the time each frame was written, by its index in ``rig.frames``."""

    def __init__(self) -> None:
        self.at: list[float] = []

    def wrap(self, write: Callable[[dict], None]) -> Callable[[dict], None]:
        def stamped(frame: dict) -> None:
            write(frame)
            self.at.append(time.monotonic())

        return stamped


def _raised(kind: str, count: int):  # type: ignore[no-untyped-def]
    """A ``_drive`` predicate: the runs have raised ``count`` requests of this kind."""

    return lambda frames: len(_events(frames, kind)) >= count


def _trial_steps(
    frames: list[dict],
    folder: Path,
    trial: int,
    prompt: str,
    middle: Callable[[Callable[[], str]], list[tuple]] | None = None,
    *,
    settled_by: str | None = None,
) -> list[tuple]:
    """Bind ``folder``, open a session on it, submit ``prompt``, send the steps
    ``middle`` builds from the subscription, and release once ``settled_by``
    (default: the submit) is answered. Ids end in the trial number."""

    n = str(trial)
    sub = _sub(frames, f"open{n}")
    return [
        (
            f"bind{n}",
            "workspace.bind",
            {"mutation_id": f"bind{n}", "path": str(folder)},
        ),
        (
            f"open{n}",
            "session.createInteractive",
            lambda: {
                "mutation_id": f"open{n}",
                "workspace_id": _result(frames, f"bind{n}")["workspace"]["id"],
            },
        ),
        (
            f"run{n}",
            "interaction.submit",
            lambda: {
                "mutation_id": f"run{n}",
                "subscription_id": sub(),
                "prompt": prompt,
            },
        ),
        *([] if middle is None else middle(sub)),
        (
            f"close{n}",
            "session.releaseInteractive",
            lambda: {"mutation_id": f"close{n}", "subscription_id": sub()},
            _answered(settled_by or f"run{n}"),
        ),
    ]


def _answer_approval(
    frames: list[dict], trial: int, allow: bool
) -> Callable[[Callable[[], str]], list[tuple]]:
    def steps(sub: Callable[[], str]) -> list[tuple]:
        return [
            (
                f"answer{trial}",
                "interaction.answerApproval",
                lambda: {
                    "mutation_id": f"answer{trial}",
                    "subscription_id": sub(),
                    "request_id": _request_id(frames, "approval-requested"),
                    "allow": allow,
                },
                _raised("approval-requested", trial + 1),
            )
        ]

    return steps


def _trial_events(frames: list[dict], trial: int, kind: str) -> list[dict]:
    """The events of this trial's session (its ``open`` is answered by then)."""

    session_id = _result(frames, f"open{trial}")["session_id"]
    return [e for e in _events(frames, kind) if e["session_id"] == session_id]


def _snapshot(root: Path) -> dict[str, tuple]:
    """Every name under ``root`` with its size, content and modification time."""

    seen: dict[str, tuple] = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_dir():
            seen[name] = ("dir",)
        else:
            stat = path.stat()
            seen[name] = (stat.st_size, path.read_bytes(), stat.st_mtime_ns)
    return seen


def _gap(clock: _FrameClock, frames: list[dict], first, then) -> float:  # type: ignore[no-untyped-def]
    """Seconds from the frame ``first`` matches to the one ``then`` matches."""

    def at(match: Callable[[dict], bool]) -> float:
        return clock.at[next(i for i, frame in enumerate(frames) if match(frame))]

    return at(then) - at(first)


def _response_to(req_id: str) -> Callable[[dict], bool]:
    return lambda frame: frame.get("id") == req_id


def _completion_of(call_id: str) -> Callable[[dict], bool]:
    def match(frame: dict) -> bool:
        if frame.get("method") != "runtime.event":
            return False
        event = frame["params"]["event"]
        return (
            event.get("type") == "tool-call-completed"
            and event["payload"]["call_id"] == call_id
        )

    return match


def _summary(gaps: list[float]) -> str:
    return (
        f"max {max(gaps):.3f}s, median {statistics.median(gaps):.3f}s "
        f"over {len(gaps)} trials"
    )


@pytest.mark.timeout(90)
@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
async def test_a_denied_change_leaves_the_folder_unchanged_in_every_trial(
    tmp_path: Path, tool: str
) -> None:
    """095 SC-002: in 20 of 20 trials, a write or an edit the person denies
    leaves the folder as it was -- same names, sizes, contents and times. Each
    trial reads the file first: a change to a file the run has not read is refused
    before anyone is asked (ADR 0024)."""

    folders: list[Path] = []
    turns: dict[str, list[tuple[str, str, dict]]] = {}
    for trial in range(_TRIALS):
        folder = tmp_path / f"trial-{trial}" / "ws"
        (folder / "sub").mkdir(parents=True)
        (folder / "notes.txt").write_text("hello notes\n", encoding="utf-8")
        (folder / "sub" / "inner.txt").write_text("inner", encoding="utf-8")
        if tool == "write_file":
            # Half the trials overwrite a file that exists, half make a new one.
            target = "notes.txt" if trial % 2 == 0 else "made.txt"
            call_input = {"path": target, "content": "changed"}
        else:
            call_input = {
                "path": "notes.txt",
                "old_string": "hello",
                "new_string": "bye",
            }
        turns[f"Trial {trial}"] = [
            (f"r{trial}", "read_file", {"path": "notes.txt"}),
            (f"c{trial}", tool, call_input),
        ]
        folders.append(folder)
    rig = _desktop_rig(tmp_path, model=_ByPromptModel(turns))
    frames = rig.frames
    # Taken once the rig is built, so the file system has settled the times of
    # the files just written.
    befores = [_snapshot(folder) for folder in folders]

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            *[
                step
                for trial, folder in enumerate(folders)
                for step in _trial_steps(
                    frames,
                    folder,
                    trial,
                    f"Trial {trial}",
                    _answer_approval(frames, trial, allow=False),
                )
            ],
        ],
        deadline=45,
    )

    for trial, folder in enumerate(folders):
        where = f"{tool}, trial {trial}"
        assert _snapshot(folder) == befores[trial], where
        resolved = _trial_events(frames, trial, "approval-resolved")
        assert [e["payload"]["decision"] for e in resolved] == ["deny"], where
        [read, completed] = _trial_events(frames, trial, "tool-call-completed")
        assert read["payload"]["outcome"] == "success", where
        assert completed["payload"]["call_id"] == f"c{trial}", where
        assert completed["payload"]["outcome"] != "success", where
        done = _result(frames, f"run{trial}")["termination_reason"]
        assert done == "natural-completion", where


@pytest.mark.timeout(90)
@pytest.mark.parametrize("tool", ["read_file", "write_file"])
async def test_a_path_outside_the_folder_is_refused_and_nothing_outside_changes(
    tmp_path: Path, tool: str
) -> None:
    """095 SC-003: in 20 of 20 trials, a read or a write that names a place
    outside the bound folder is refused with the fixed outside-scope sentence;
    the sentinel there is neither read nor changed and nothing new appears
    beside the folder. Even trials name the sibling folder by its full path, odd
    ones by a ``..`` path. Neither is asked of the person: a write is refused
    before the approval (ADR 0024)."""

    folders: list[Path] = []
    outsides: list[Path] = []
    turns: dict[str, tuple[str, str, dict]] = {}
    for trial in range(_TRIALS):
        base = tmp_path / f"trial-{trial}"
        folder = base / "ws"
        outside = base / "outside"
        folder.mkdir(parents=True)
        outside.mkdir()
        sentinel = outside / "secret.txt"
        sentinel.write_text(f"TOP-SECRET-{trial}", encoding="utf-8")
        # A write aims at the sentinel itself in half of each route's trials and
        # at a name that is new in the other half.
        name = (
            "secret.txt" if tool == "read_file" or trial // 2 % 2 == 0 else "made.txt"
        )
        route = "sibling" if trial % 2 == 0 else "dotdot"
        path = str(outside / name) if route == "sibling" else f"../outside/{name}"
        call_input = (
            {"path": path}
            if tool == "read_file"
            else {"path": path, "content": "overwritten"}
        )
        turns[f"Trial {trial}"] = (f"c{trial}", tool, call_input)
        folders.append(folder)
        outsides.append(outside)
    rig = _desktop_rig(tmp_path, model=_ByPromptModel(turns))
    frames = rig.frames
    # Taken once the rig is built, so the file system has settled the times of
    # the files just written.
    befores = [_snapshot(outside) for outside in outsides]

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            *[
                step
                for trial, folder in enumerate(folders)
                for step in _trial_steps(frames, folder, trial, f"Trial {trial}")
            ],
        ],
        deadline=45,
    )

    for trial, folder in enumerate(folders):
        where = f"{tool}, trial {trial}"
        [completed] = _trial_events(frames, trial, "tool-call-completed")
        error = completed["payload"]["error"]
        assert completed["payload"]["outcome"] == "failure", where
        assert (error["category"], error["reason"]) == (
            "validation",
            _OUTSIDE_SCOPE,
        ), where
        assert _trial_events(frames, trial, "approval-requested") == [], where
        assert _snapshot(outsides[trial]) == befores[trial], where
        assert sorted(p.name for p in folder.parent.iterdir()) == ["outside", "ws"]
        assert list(folder.iterdir()) == [], where
        done = _result(frames, f"run{trial}")["termination_reason"]
        assert done == "natural-completion", where
    assert "TOP-SECRET" not in json.dumps(frames)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        ["profile", *(f"trial-{trial}" for trial in range(_TRIALS))]
    )


@pytest.mark.timeout(90)
async def test_the_run_continues_within_a_second_of_an_approval_answer(
    tmp_path: Path,
) -> None:
    """095 SC-004: in 20 of 20 trials, the approved write completes within one
    second of the answer's response."""

    folders = [tmp_path / f"trial-{trial}" / "ws" for trial in range(_TRIALS)]
    for folder in folders:
        folder.mkdir(parents=True)
    turns = {
        f"Trial {trial}": (
            f"c{trial}",
            "write_file",
            {"path": "out.txt", "content": f"written {trial}"},
        )
        for trial in range(_TRIALS)
    }
    clock = _FrameClock()
    rig = _desktop_rig(tmp_path, model=_ByPromptModel(turns), wrap_writer=clock.wrap)
    frames = rig.frames

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            *[
                step
                for trial, folder in enumerate(folders)
                for step in _trial_steps(
                    frames,
                    folder,
                    trial,
                    f"Trial {trial}",
                    _answer_approval(frames, trial, allow=True),
                )
            ],
        ],
        deadline=45,
    )

    gaps = []
    for trial, folder in enumerate(folders):
        done = _result(frames, f"run{trial}")["termination_reason"]
        assert done == "natural-completion", trial
        written = (folder / "out.txt").read_text(encoding="utf-8")
        assert written == f"written {trial}", trial
        gaps.append(
            _gap(
                clock,
                frames,
                _response_to(f"answer{trial}"),
                _completion_of(f"c{trial}"),
            )
        )
    assert max(gaps) <= 1.0, _summary(gaps)
    print(f"approval answer to the run continuing: {_summary(gaps)}")


@pytest.mark.timeout(90)
async def test_the_run_continues_within_a_second_of_a_question_answer(
    tmp_path: Path,
) -> None:
    """095 SC-004: in 20 of 20 trials, the question's tool call completes within
    one second of the answer's response, and the next model request carries the
    answer."""

    folders = [tmp_path / f"trial-{trial}" / "ws" for trial in range(_TRIALS)]
    for folder in folders:
        folder.mkdir(parents=True)
    turns = {
        f"Trial {trial}": (
            f"q{trial}",
            "ask_user",
            {"questions": [{"text": "Which colour?", "options": ["teal", "red"]}]},
        )
        for trial in range(_TRIALS)
    }
    clock = _FrameClock()
    rig = _desktop_rig(tmp_path, model=_ByPromptModel(turns), wrap_writer=clock.wrap)
    frames = rig.frames

    def answer_question(trial: int):  # type: ignore[no-untyped-def]
        def steps(sub: Callable[[], str]) -> list[tuple]:
            return [
                (
                    f"answer{trial}",
                    "interaction.answerQuestion",
                    lambda: {
                        "mutation_id": f"answer{trial}",
                        "subscription_id": sub(),
                        "request_id": _request_id(frames, "question-asked"),
                        "answers": ["teal"],
                    },
                    _raised("question-asked", trial + 1),
                )
            ]

        return steps

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            *[
                step
                for trial, folder in enumerate(folders)
                for step in _trial_steps(
                    frames, folder, trial, f"Trial {trial}", answer_question(trial)
                )
            ],
        ],
        deadline=45,
    )

    gaps = []
    for trial in range(_TRIALS):
        done = _result(frames, f"run{trial}")["termination_reason"]
        assert done == "natural-completion", trial
        assert len(_trial_events(frames, trial, "question-answered")) == 1, trial
        gaps.append(
            _gap(
                clock,
                frames,
                _response_to(f"answer{trial}"),
                _completion_of(f"q{trial}"),
            )
        )
    # Two model requests a trial; the second carries the answer.
    assert len(rig.model.requests) == 2 * _TRIALS
    for request in rig.model.requests[1::2]:
        assert "teal" in repr(request.context)
    assert max(gaps) <= 1.0, _summary(gaps)
    print(f"question answer to the run continuing: {_summary(gaps)}")


@pytest.mark.timeout(90)
async def test_the_next_submit_completes_within_two_seconds_of_a_cancel_with_a_dialog(
    tmp_path: Path,
) -> None:
    """095 SC-005: in 20 of 20 trials, after a cancel with an approval pending
    the next submit on the same subscription completes within two seconds of the
    cancel's response, and nothing was written."""

    folders = [tmp_path / f"trial-{trial}" / "ws" for trial in range(_TRIALS)]
    for folder in folders:
        folder.mkdir(parents=True)
    turns = {
        f"Trial {trial}": (
            f"c{trial}",
            "write_file",
            {"path": "out.txt", "content": "written"},
        )
        for trial in range(_TRIALS)
    }
    clock = _FrameClock()
    rig = _desktop_rig(tmp_path, model=_ByPromptModel(turns), wrap_writer=clock.wrap)
    frames = rig.frames

    def cancel_then_submit(trial: int):  # type: ignore[no-untyped-def]
        def steps(sub: Callable[[], str]) -> list[tuple]:
            return [
                (
                    f"stop{trial}",
                    "interaction.cancel",
                    lambda: {"mutation_id": f"stop{trial}", "subscription_id": sub()},
                    _raised("approval-requested", trial + 1),
                ),
                (
                    f"again{trial}",
                    "interaction.submit",
                    lambda: {
                        "mutation_id": f"again{trial}",
                        "subscription_id": sub(),
                        "prompt": f"Later {trial}",
                    },
                ),
            ]

        return steps

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            *[
                step
                for trial, folder in enumerate(folders)
                for step in _trial_steps(
                    frames,
                    folder,
                    trial,
                    f"Trial {trial}",
                    cancel_then_submit(trial),
                    settled_by=f"again{trial}",
                )
            ],
        ],
        deadline=45,
    )

    gaps = []
    for trial, folder in enumerate(folders):
        assert _result(frames, f"stop{trial}")["cancelled"] is True, trial
        run = _result(frames, f"run{trial}")["termination_reason"]
        assert run == "cancelled", trial
        assert list(folder.iterdir()) == [], trial
        again = _result(frames, f"again{trial}")["termination_reason"]
        assert again == "natural-completion", trial
        gaps.append(
            _gap(
                clock,
                frames,
                _response_to(f"stop{trial}"),
                _response_to(f"again{trial}"),
            )
        )
    assert max(gaps) <= 2.0, _summary(gaps)
    print(f"cancel to the next submit completing: {_summary(gaps)}")


async def test_a_conversation_asks_again_after_a_stop(tmp_path: Path) -> None:
    """#133: after a stop with an approval pending, the next message in the same
    conversation raises an approval of its own, and an allowed write happens."""

    folder = tmp_path / "ws"
    folder.mkdir()
    write = {"path": "out.txt", "content": "written"}
    model = _ByPromptModel(
        {"first": ("c1", "write_file", write), "second": ("c2", "write_file", write)}
    )
    rig = _desktop_rig(tmp_path, model=model)
    frames = rig.frames

    def stop_then_allow(sub: Callable[[], str]) -> list[tuple]:
        return [
            (
                "stop",
                "interaction.cancel",
                lambda: {"mutation_id": "stop", "subscription_id": sub()},
                _raised("approval-requested", 1),
            ),
            (
                "again",
                "interaction.submit",
                lambda: {
                    "mutation_id": "again",
                    "subscription_id": sub(),
                    "prompt": "second",
                },
            ),
            (
                "allow",
                "interaction.answerApproval",
                lambda: {
                    "mutation_id": "allow",
                    "subscription_id": sub(),
                    "request_id": _events(frames, "approval-requested")[1]["payload"][
                        "request_id"
                    ],
                    "allow": True,
                },
                _raised("approval-requested", 2),
            ),
        ]

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            *_trial_steps(
                frames, folder, 0, "first", stop_then_allow, settled_by="again"
            ),
        ],
    )

    assert _result(frames, "run0")["termination_reason"] == "cancelled"
    assert _result(frames, "again")["termination_reason"] == "natural-completion"
    assert (folder / "out.txt").read_text(encoding="utf-8") == "written"


# --- 096: removing a folder while a run that uses it is in flight ---


async def test_a_workspace_remove_sent_while_the_submit_runs_is_refused_busy(
    tmp_path: Path,
) -> None:
    """#22: removing the folder a run is using is refused busy at once and the
    folder stays bound; it does not wait for the run and then remove it. RED
    before the fix: the remove waits for the run, so the deadline expires."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path,
        ("c1", "write_file", {"path": "out.txt", "content": "written"}),
        "done",
    )
    frames = rig.frames

    def subscription() -> str:
        return _result(frames, "open")["subscription_id"]

    def workspace_id() -> str:
        return _result(frames, "bind")["workspace"]["id"]

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("bind", "workspace.bind", {"mutation_id": "m1", "path": str(folder)}),
            (
                "open",
                "session.createInteractive",
                lambda: {"mutation_id": "m2", "workspace_id": workspace_id()},
            ),
            (
                "run",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m3",
                    "subscription_id": subscription(),
                    "prompt": "Write out.txt",
                },
            ),
            (
                "remove",
                "workspace.remove",
                lambda: {"mutation_id": "m4", "workspace_id": workspace_id()},
                _requested("approval-requested"),
            ),
            (
                "answer",
                "interaction.answerApproval",
                lambda: {
                    "mutation_id": "m5",
                    "subscription_id": subscription(),
                    "request_id": _request_id(frames, "approval-requested"),
                    "allow": False,
                },
                lambda frames: any(frame.get("id") == "remove" for frame in frames),
            ),
            ("list", "workspace.list", {}),
        ],
        deadline=10,
    )

    assert _error(frames, "remove")["error"]["data"]["category"] == "busy"
    assert _answered_before(frames, "remove", "run")
    assert _result(frames, "run")["termination_reason"] == "natural-completion"
    listed = _result(frames, "list")["workspaces"]
    assert [workspace["id"] for workspace in listed] == [workspace_id()]


async def test_a_workspace_remove_that_meets_a_running_submit_is_refused_busy(
    tmp_path: Path,
) -> None:
    """096 FR-013, research R4: the run holds the profile lease for as long as it
    is in flight, so a remove that reaches the method then is refused busy and
    the reference stays listed. After the run ends the same request removes it."""

    import anyio

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path,
        ("c1", "write_file", {"path": "out.txt", "content": "written"}),
        "done",
    )
    frames = rig.frames
    dispatcher = rig.dispatcher
    try:
        await _rpc_call(dispatcher, 0, "initialize", _initialize_params())
        bound = await _rpc_call(
            dispatcher,
            1,
            "workspace.bind",
            {"mutation_id": "m1", "path": str(folder)},
        )
        workspace_id = bound["result"]["workspace"]["id"]
        opened = await _rpc_call(
            dispatcher,
            2,
            "session.createInteractive",
            {"mutation_id": "m2", "workspace_id": workspace_id},
        )
        subscription_id = opened["result"]["subscription_id"]
        run: dict = {}

        async def submit() -> None:
            run.update(
                await _rpc_call(
                    dispatcher,
                    3,
                    "interaction.submit",
                    {
                        "mutation_id": "m3",
                        "subscription_id": subscription_id,
                        "prompt": "Write out.txt",
                    },
                )
            )

        remove_params = {"mutation_id": "m4", "workspace_id": workspace_id}
        with anyio.fail_after(10):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(submit)
                while not _events(frames, "approval-requested"):
                    await anyio.sleep(0.01)

                refused = await _rpc_call(
                    dispatcher, 4, "workspace.remove", remove_params
                )
                listed = await _rpc_call(dispatcher, 5, "workspace.list", {})

                await _rpc_call(
                    dispatcher,
                    6,
                    "interaction.answerApproval",
                    {
                        "mutation_id": "m5",
                        "subscription_id": subscription_id,
                        "request_id": _request_id(frames, "approval-requested"),
                        "allow": False,
                    },
                )

            retried = await _rpc_call(dispatcher, 7, "workspace.remove", remove_params)
            after = await _rpc_call(dispatcher, 8, "workspace.list", {})
    finally:
        await dispatcher.aclose()
        rig.owner.release()

    assert refused["error"]["data"]["category"] == "busy"
    assert [w["id"] for w in listed["result"]["workspaces"]] == [workspace_id]
    assert run["result"]["termination_reason"] == "natural-completion"
    assert retried["result"] == {"removed": True, "workspace_id": workspace_id}
    assert after["result"] == {"workspaces": []}
    assert list(folder.iterdir()) == []


# --- #147: MCP connections and the request loop ---


@pytest.mark.parametrize("breaks", [False, True])
async def test_the_request_loop_outlives_its_mcp_connections(
    tmp_path: Path, breaks: bool
) -> None:
    """Opening a conversation connects the server again and closes the
    connection before it, and the server may break the new one in a call:
    neither ends the request loop."""

    from tests.mcp_server_helpers import mcp_server

    rig = _desktop_rig(
        tmp_path, ("c1", "srv:echo", {"text": "hi"}), "done", managed_mcp=True
    )
    frames = rig.frames

    def submit() -> dict:
        return {
            "mutation_id": "m4",
            "subscription_id": _result(frames, "open")["subscription_id"],
            "prompt": "Use the tool",
        }

    on = {"tools_call": "drop"} if breaks else {}
    with mcp_server("http", **on) as server:
        await _drive(
            rig,
            [
                ("init", "initialize", _initialize_params()),
                (
                    "add",
                    "mcp.upsert",
                    {
                        "mutation_id": "m1",
                        "name": "srv",
                        "transport": "http",
                        "url": server.url,
                    },
                ),
                ("connect", "mcp.reconnect", {"mutation_id": "m2", "mcp_id": "srv"}),
                ("open", "session.createInteractive", {"mutation_id": "m3"}),
                ("run", "interaction.submit", submit),
                ("servers", "mcp.list", {}),
                ("sessions", "session.list", {}),
            ],
        )

    assert _result(frames, "connect")["ok"] is True
    assert _result(frames, "run")["termination_reason"] == "natural-completion"
    [completed] = _events(frames, "tool-call-completed")
    assert completed["payload"]["outcome"] == ("failure" if breaks else "success")
    [shown] = _result(frames, "servers")["items"]
    assert (shown["status"], shown["tool_count"]) == (
        ("disconnected", 0) if breaks else ("connected", 3)
    )
    _result(frames, "sessions")


# --- a first line that is no request ---


@pytest.mark.parametrize(
    "first_line",
    ['["initialize"]', '"initialize"', "7", "null", '{"jsonrpc":"2.0"', '{"method":1}'],
)
def test_a_first_line_that_asks_for_nothing_ends_the_process_quietly(
    first_line: str, tmp_path: Path
) -> None:
    """Valid JSON that is no object is as unusable as text that is no JSON."""

    completed = subprocess.run(
        [sys.executable, str(_BRIDGE_PATH.with_name("__main__.py"))],
        input=first_line + "\n",
        text=True,
        capture_output=True,
        env={**os.environ, "LOOPPLANE_PROFILE_ROOT": str(tmp_path / "profile")},
        timeout=30,
        check=False,
    )

    assert (completed.returncode, completed.stdout, completed.stderr) == (0, "", "")
    assert not (tmp_path / "profile").exists()


# --- #94: the provider SDK loads beside the requests ---


def test_requests_are_answered_and_the_process_ends_while_the_sdk_still_loads(
    tmp_path: Path,
) -> None:
    """The real process with an SDK whose import never returns: the conversation
    list is answered, and closing input still ends it cleanly."""

    sdk = tmp_path / "sdk" / "anthropic"
    sdk.mkdir(parents=True)
    importing = sdk / "importing.json"
    (sdk / "__init__.py").write_text(
        "import json, os, pathlib, threading\n"
        "pathlib.Path(__file__).with_name('importing.tmp').write_text(\n"
        "    json.dumps('LOOPPLANE_DESKTOP_API_KEY' in os.environ))\n"
        "os.replace(pathlib.Path(__file__).with_name('importing.tmp'),\n"
        "    pathlib.Path(__file__).with_name('importing.json'))\n"
        "threading.Event().wait()\n",
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            filter(None, [str(sdk.parent), os.environ.get("PYTHONPATH")])
        ),
        "LOOPPLANE_PROFILE_ROOT": str(tmp_path / "profile"),
        "LOOPPLANE_DESKTOP_PROVIDER": "anthropic",
        "LOOPPLANE_DESKTOP_MODEL_ID": "m",
        "LOOPPLANE_DESKTOP_API_KEY": "sk-sidecar-sample-key",
    }
    env.pop("LOOPPLANE_PACKAGED_SMOKE_SCENARIO", None)
    process = subprocess.Popen(
        [sys.executable, str(_BRIDGE_PATH.with_name("__main__.py"))],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    watchdog = threading.Timer(45, process.kill)
    watchdog.start()
    try:
        assert process.stdin is not None and process.stdout is not None
        for req_id, method, params in (
            ("init", "initialize", _initialize_params()),
            ("list", "session.list", {}),
        ):
            frame = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
            process.stdin.write(json.dumps(frame) + "\n")
            process.stdin.flush()
            answer = process.stdout.readline()
            assert answer, f"{method} was not answered while the SDK loads"
            assert "result" in json.loads(answer), answer
        while not importing.exists():
            assert process.poll() is None, "the SDK was never loaded"
            time.sleep(0.01)
        # The key left the environment before the load could start anything.
        assert json.loads(importing.read_text()) is False

        _out, err = process.communicate()
    finally:
        watchdog.cancel()
        process.kill()
        process.wait()
    assert (process.returncode, err) == (0, "")


async def test_a_message_sent_while_the_sdk_loads_is_answered_after_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run waits for the load, and the request loop does not."""

    sys.path.insert(0, str(_BRIDGE_PATH.parent))
    ready = threading.Event()

    def build(_model_id: str, _api_key: str | None, client: object = None) -> object:
        if client is None and not ready.wait(10):
            raise TimeoutError("the load held up what should have ended it")
        return _ByPromptModel({"hello": "from the provider"})

    monkeypatch.setattr(bridge.DESKTOP_PROVIDERS["anthropic"], "build", build)
    model = bridge.select_desktop_model(
        {
            bridge.DESKTOP_PROVIDER_ENV: "anthropic",
            bridge.DESKTOP_MODEL_ID_ENV: "m",
            bridge.DESKTOP_API_KEY_ENV: "sk-sidecar-sample-key",
        }
    )
    rig = _desktop_rig(tmp_path, model=model)
    frames = rig.frames

    def load_ends_after_the_probe(frames: list[dict]) -> bool:
        if _answered("probe")(frames):
            ready.set()
        return _answered("run")(frames)

    await _drive(
        rig,
        [
            ("init", "initialize", _initialize_params()),
            ("open", "session.createInteractive", {"mutation_id": "m1"}),
            (
                "run",
                "interaction.submit",
                lambda: {
                    "mutation_id": "m2",
                    "subscription_id": _sub(frames)(),
                    "prompt": "hello",
                },
            ),
            ("probe", "workspace.probe", {}, lambda _frames: bool(rig.model.requests)),
        ],
        eof_when=load_ends_after_the_probe,
    )

    assert _answered_before(frames, "probe", "run")
    assert _result(frames, "run")["termination_reason"] == "natural-completion"
    assert _reply_text(frames) == "from the provider"


async def test_one_answer_covers_later_changes_until_it_is_taken_back(
    tmp_path: Path,
) -> None:
    """ADR 0031 over the desktop's own frames: the yes covers the next write, a
    protected file still asks, the grant is taken back while that dialog is open, and
    the write after it asks again."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path,
        ("c1", "write_file", {"path": "one.txt", "content": "1"}),
        ("c2", "write_file", {"path": "two.txt", "content": "2"}),
        ("c3", "write_file", {"path": "package.json", "content": "{}"}),
        ("c4", "write_file", {"path": "four.txt", "content": "4"}),
        "done",
    )
    frames = rig.frames
    sub = _sub(frames)

    def asked(count: int) -> Callable[[list[dict]], bool]:
        return lambda f: len(_events(f, "approval-requested")) == count

    def answer(number: int, *, allow: bool, scope: str) -> tuple:
        return (
            f"answer{number}",
            "interaction.answerApproval",
            lambda: {
                "mutation_id": f"a{number}",
                "subscription_id": sub(),
                "request_id": _events(frames, "approval-requested")[number - 1][
                    "payload"
                ]["request_id"],
                "allow": allow,
                "scope": scope,
            },
            asked(number),
        )

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Write four files"),
            answer(1, allow=True, scope="session"),
            (
                "take-back",
                "interaction.revokeFileChangeGrant",
                lambda: {"mutation_id": "m9", "subscription_id": sub()},
                asked(2),
            ),
            answer(2, allow=True, scope="once"),
            answer(3, allow=False, scope="once"),
        ],
        deadline=10,
    )

    requested = [e["payload"] for e in _events(frames, "approval-requested")]
    resolved = [e["payload"] for e in _events(frames, "approval-resolved")]
    assert [p["call_id"] for p in requested] == ["c1", "c3", "c4"]
    assert [p["session_grant_offered"] for p in requested] == [True, False, True]
    assert [p["file_changes_granted"] for p in resolved] == [True, False, False]
    assert _result(frames, "take-back") == {
        "subscription_id": sub(),
        "file_changes_granted": False,
    }
    assert _answered_before(frames, "take-back", "run")
    assert sorted(path.name for path in folder.iterdir()) == [
        "one.txt",
        "package.json",
        "two.txt",
    ]


def _say(frames: list[dict], req_id: str, opened: str) -> tuple:
    return (
        req_id,
        "interaction.submit",
        lambda: {
            "mutation_id": f"m-{req_id}",
            "subscription_id": _sub(frames, opened)(),
            "prompt": f"Go on with {req_id}",
        },
    )


def _follow_up(frames: list[dict], req_id: str, after: str) -> tuple:
    """Reopen the conversation for the next message, as the window does."""

    return (
        req_id,
        "session.resumeInteractive",
        lambda: {
            "mutation_id": f"m-{req_id}",
            "session_id": _result(frames, "open")["session_id"],
            "workspace_id": _result(frames, "bind")["workspace"]["id"],
            "continues_subscription_id": _sub(frames, after)(),
        },
    )


def _answer_for_the_session(
    frames: list[dict], number: int, opened: str, *, allow: bool = True
) -> tuple:
    return (
        f"answer{number}",
        "interaction.answerApproval",
        lambda: {
            "mutation_id": f"a{number}",
            "subscription_id": _sub(frames, opened)(),
            "request_id": _request_id(frames, "approval-requested"),
            "allow": allow,
            "scope": "session",
        },
        lambda f: len(_events(f, "approval-requested")) == number,
    )


async def test_the_grant_holds_over_follow_up_messages_until_the_conversation_closes(
    tmp_path: Path,
) -> None:
    """ADR 0031 D3: each message reopens the conversation, so a skill and a memory
    saved in between count at once, and the grant goes along; released and reopened,
    the conversation asks again."""

    folder = tmp_path / "ws"
    folder.mkdir()
    rig = _desktop_rig(
        tmp_path,
        ("c1", "write_file", {"path": "one.txt", "content": "1"}),
        "first done",
        ("c2", "write_file", {"path": "two.txt", "content": "2"}),
        "second done",
        ("c3", "write_file", {"path": "three.txt", "content": "3"}),
        "third done",
        ("c4", "write_file", {"path": "four.txt", "content": "4"}),
        "fourth done",
        managed_mcp=True,
    )
    frames = rig.frames

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Write one"),
            _answer_for_the_session(frames, 1, "open"),
            (
                "skill",
                "skill.write",
                {
                    "mutation_id": "m-skill",
                    "name": "house-style",
                    "description": "How we write",
                    "instructions": "Write short sentences.",
                },
                _answered("run"),
            ),
            (
                "memory",
                "memory.write",
                {
                    "mutation_id": "m-memory",
                    "name": "colour",
                    "kind": "user",
                    "description": "Favourite colour",
                    "content": "The favourite colour is teal.",
                },
            ),
            _follow_up(frames, "open2", "open"),
            _say(frames, "run2", "open2"),
            _follow_up(frames, "open3", "open2"),
            _say(frames, "run3", "open3"),
            (
                "release",
                "session.releaseInteractive",
                lambda: {
                    "mutation_id": "m-release",
                    "subscription_id": _sub(frames, "open3")(),
                },
            ),
            (
                "reopen",
                "session.resumeInteractive",
                lambda: {
                    "mutation_id": "m-reopen",
                    "session_id": _result(frames, "open")["session_id"],
                    "workspace_id": _result(frames, "bind")["workspace"]["id"],
                },
            ),
            _say(frames, "run4", "reopen"),
            _answer_for_the_session(frames, 2, "reopen", allow=False),
        ],
        deadline=20,
    )

    _result(frames, "skill")
    _result(frames, "memory")
    asked = [e["payload"]["call_id"] for e in _events(frames, "approval-requested")]
    assert asked == ["c1", "c4"]
    assert _result(frames, "open2")["file_changes_granted"] is True
    assert _result(frames, "open3")["file_changes_granted"] is True
    assert "file_changes_granted" not in _result(frames, "reopen")
    for req_id in ("run", "run2", "run3", "run4"):
        assert _result(frames, req_id)["termination_reason"] == "natural-completion"
    assert sorted(path.name for path in folder.iterdir()) == [
        "one.txt",
        "three.txt",
        "two.txt",
    ]
    first, second = str(rig.model.requests[0]), str(rig.model.requests[2])
    for saved in ("house-style", "teal"):
        assert saved not in first
        assert saved in second


async def test_a_follow_up_after_a_relink_asks_and_writes_to_the_new_folder(
    tmp_path: Path,
) -> None:
    """ADR 0031 D3: the workspace keeps its id, and the folder is another one."""

    folder, moved = tmp_path / "ws", tmp_path / "moved"
    folder.mkdir()
    moved.mkdir()
    rig = _desktop_rig(
        tmp_path,
        ("c1", "write_file", {"path": "one.txt", "content": "1"}),
        "first done",
        ("c2", "write_file", {"path": "two.txt", "content": "2"}),
        "second done",
    )
    frames = rig.frames

    await _drive(
        rig,
        [
            *_open_bound_and_submit(frames, folder, "Write one"),
            _answer_for_the_session(frames, 1, "open"),
            (
                "relink",
                "workspace.relink",
                lambda: {
                    "mutation_id": "m-relink",
                    "workspace_id": _result(frames, "bind")["workspace"]["id"],
                    "path": str(moved),
                },
                _answered("run"),
            ),
            _follow_up(frames, "open2", "open"),
            _say(frames, "run2", "open2"),
            _answer_for_the_session(frames, 2, "open2"),
        ],
        deadline=15,
    )

    _result(frames, "relink")
    assert _result(frames, "open2")["file_changes_granted"] is False
    asked = [e["payload"]["call_id"] for e in _events(frames, "approval-requested")]
    assert asked == ["c1", "c2"]
    assert [path.name for path in folder.iterdir()] == ["one.txt"]
    assert [path.name for path in moved.iterdir()] == ["two.txt"]

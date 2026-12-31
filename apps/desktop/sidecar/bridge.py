"""Desktop stdio sidecar entry (feature 019 + 078 T024/T025/T026).

Legacy ``{op: run}`` helpers remain for integration tests. The launchable
``main`` path negotiates JSON-RPC V1 before expensive runtime composition, then
acquires the Profile Ownership Lock and bootstraps generation via
``validate_active_generation`` before constructing Host-backed methods.
"""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from profile import ProfileState

    from runtime import DesktopRuntimeOwner

    from loopplane.events import RuntimeEvent
    from loopplane.host import LoopPlaneHost, RuntimeConfig

ReadLine = Callable[[], Awaitable[str | None]]
WriteLine = Callable[[str], None]
WriteFrame = Callable[[dict[str, Any]], None]


async def collect_events(host: LoopPlaneHost, prompt: str) -> list[str]:
    """Drive one run; return the serialized event lines plus an outcome line.

    The testable core: each normalized event becomes one ``serialize_event`` line,
    and the run's terminal outcome is the final line.
    """
    from loopplane.events import serialize_event

    lines: list[str] = []

    async def sink(event: RuntimeEvent) -> None:
        lines.append(serialize_event(event))

    outcome = await host.run(prompt, sink)
    lines.append(
        json.dumps(
            {
                "op": "outcome",
                "reason": outcome.termination_reason,
                "turns": outcome.turns_taken,
            }
        )
    )
    return lines


async def serve(
    host: LoopPlaneHost, read_line: ReadLine, write_line: WriteLine
) -> None:
    """Legacy NDJSON ``{op: run}`` loop (tests/smoke). Prefer ``serve_rpc``."""

    while True:
        line = await read_line()
        if line is None:
            break
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except (ValueError, TypeError):
            write_line(json.dumps({"op": "error", "detail": "malformed request"}))
            continue
        if request.get("op") == "run":
            await _run(host, str(request.get("prompt", "")), write_line)


async def _run(host: LoopPlaneHost, prompt: str, write_line: WriteLine) -> None:
    from loopplane.events import serialize_event

    async def sink(event: RuntimeEvent) -> None:
        write_line(serialize_event(event))

    try:
        outcome = await host.run(prompt, sink)
    except RuntimeError:
        write_line(json.dumps({"op": "error", "detail": "a run is already active"}))
        return
    write_line(
        json.dumps(
            {
                "op": "outcome",
                "reason": outcome.termination_reason,
                "turns": outcome.turns_taken,
            }
        )
    )


def _frame_route(raw: bytes | bytearray | str) -> tuple[str | None, str | None]:
    """The request's method and ``params.subscription_id`` for routing only;
    the dispatcher validates."""

    try:
        msg = json.loads(raw)
    except (TypeError, ValueError):
        return None, None
    if not isinstance(msg, dict):
        return None, None
    method = msg.get("method")
    params = msg.get("params")
    target = params.get("subscription_id") if isinstance(params, dict) else None
    return (
        method if isinstance(method, str) else None,
        target if isinstance(target, str) else None,
    )


# Requests answered beside a running ``interaction.submit`` instead of in order
# behind it (see ``serve_rpc``). Those in ``_OF_THE_RUN`` belong to the run in
# flight; the methods decide whether the frame is for that run. A cancel or
# release is routed by its subscription, and an answer cannot be sent before its
# run has asked. Every other one here is for no run, so it also waits for a
# submit that has been read and not yet started. ``workspace.probe`` is here
# for a different reason, which any later read added here must meet as well: it
# never touches the Host or a session, it reads only files that are replaced
# whole (``os.replace``) and reads them before its first await, and it answers
# within a bounded time (its disk check has a deadline) -- so running it beside
# the run cannot change or stall the run (096). ``workspace.remove`` is here so
# it is refused rather than queued (#22): the run holds the profile mutation
# lease until its submit returns, and the method checks that lease with no
# await before it, so beside a run it is answered busy and the folder stays
# bound. Any later mutation added here must refuse on that lease the same way.
_OF_THE_RUN = frozenset(
    {
        "interaction.cancel",
        "interaction.answerApproval",
        "interaction.answerQuestion",
        "session.releaseInteractive",
    }
)
_BESIDE_SUBMIT = _OF_THE_RUN | {"workspace.probe", "workspace.remove"}

# Requests answered beside a running ``backup.create`` (#25). The backup writes
# its archive off the event loop, so frames are still read while it runs; every
# other frame -- a second backup, a restore, any other mutation -- waits for it
# in order. ``workspace.probe`` meets the rule written for it above and reads
# nothing the backup writes.
_BESIDE_BACKUP = frozenset({"workspace.probe"})

# Requests answered as soon as they are read, whatever runs or is queued ahead of
# them (ADR 0031 D6). ``interaction.revokeFileChangeGrant`` makes the conversation
# ask again before it changes a file. In order, it would wait until the run has
# changed everything it wanted to; behind a submit that has been read and not yet
# started, the run could change a file first. It belongs to no run, so it is not in
# ``_OF_THE_RUN``. It may skip the line because it only takes a permission away,
# takes no lease, touches memory only (no Host storage, no file), and checks the
# owner and clears the grant with no await in between. Any later request added here
# must meet all of that.
_AT_ONCE = frozenset({"interaction.revokeFileChangeGrant"})


class _ReadSubmit:
    """An ``interaction.submit`` the reader has read and not yet seen answered.

    A plain class: this module is loaded by file path, where a module-level
    dataclass cannot resolve its own module.
    """

    __slots__ = ("started", "subscription_id")

    def __init__(self, subscription_id: str | None, started: Any) -> None:
        self.subscription_id = subscription_id
        self.started = started  # anyio.Event, set when the in-order lane starts it


async def serve_rpc(
    dispatcher: object,
    read_line: ReadLine,
    write_line: WriteLine | None = None,
    *,
    write_frame: WriteFrame | None = None,
) -> None:
    """JSON-RPC V1 loop over an injected dispatcher (no Host construction here)."""

    if (write_line is None) == (write_frame is None):
        raise ValueError("exactly one RPC writer is required")

    def emit(frame: dict[str, Any]) -> None:
        if write_frame is not None:
            write_frame(frame)
            return
        assert write_line is not None
        write_line(json.dumps(frame, separators=(",", ":")))

    import math

    import anyio
    from anyio.abc import ObjectReceiveStream

    handle_frame = dispatcher.handle_frame  # type: ignore[attr-defined]
    # Frames are answered one at a time in arrival order, except that a cancel
    # or an answer for the run being driven cannot wait behind that run:
    # ``interaction.submit`` only returns when the run ends, so a queued cancel
    # would land on the idle session afterwards and stop the next run instead,
    # and a queued approval or question answer would never reach the run that
    # waits for it (095, ADR 0023 D6). Closing the pane is the same: a queued
    # ``session.releaseInteractive`` would wait on a run parked on a dialog
    # nobody can answer any more, so it runs beside the submit, cancels that
    # run and waits for it to end (FR-016). The methods themselves decide
    # whether the frame belongs to the run in flight; one that does not is
    # refused as it would be in order. The window's ``workspace.probe`` poll
    # must not wait for the run either (096); ``_BESIDE_SUBMIT`` lists them all.
    submit_running = False
    # A cancel or release is routed when it is read, which can be before the
    # lane has started the submit it is for: the lane may still be busy with an
    # earlier frame, or ``read_line`` may return the next line without
    # yielding. So the reader records every submit it reads, in read order,
    # and a cancel or release for a subscription with a submit read and not yet
    # answered goes beside it once the lane starts that submit. Starting it
    # registers the run with no await in between (dispatcher to
    # ``InteractionMethods.submit`` up to ``run_active``), so the frame finds
    # the run in flight, or the submit already refused (095 FR-015, FR-016).
    # A ``workspace.probe`` read in that window waits the same way, for the
    # oldest submit read and not yet started, then answers beside it (096).
    # It is not admitted at once: the lane may still be inside, or have queued,
    # an earlier ``restore.commit``, which a probe must wait for, and the
    # submit can only start once that has returned. A ``workspace.remove`` read
    # in that window waits for that submit too, so it meets the run's lease and
    # is refused busy rather than removing the folder after the run (#22).
    # While the lane is inside a ``backup.create`` a probe answers beside it at
    # once (#25): the backup writes off the event loop, so frames keep being
    # read, and ``_BESIDE_BACKUP`` lists what may run beside it.
    # A request in ``_AT_ONCE`` skips all of this: it waits for no submit, backup or
    # restore, and is answered as soon as it is read (ADR 0031 D6).
    stops_run = frozenset({"interaction.cancel", "session.releaseInteractive"})
    waits_for_submit = _BESIDE_SUBMIT - _OF_THE_RUN
    backup_running = False
    read_submits: deque[_ReadSubmit] = deque()
    running_submit: _ReadSubmit | None = None

    def submit_for(subscription_id: str | None) -> _ReadSubmit | None:
        if subscription_id is None:
            return None
        if (
            running_submit is not None
            and running_submit.subscription_id == subscription_id
        ):
            return running_submit
        return next(
            (s for s in read_submits if s.subscription_id == subscription_id), None
        )

    # The connection closing -- input ends, or a ``system.shutdown`` frame
    # arrives -- must not wait on a person who has gone: the submit in flight
    # may be parked on an approval or question with no deadline, and every
    # later frame, ``system.shutdown`` included, queues behind it. So the reader
    # stops the run as soon as it sees either, and the frames keep their order:
    # the cancelled submit answers, frames queued behind it are answered in turn
    # (a queued submit is refused rather than started), then ``system.shutdown``
    # or the teardown at input end runs (095).
    stop_runs = getattr(dispatcher, "stop_runs", None)

    def stop() -> None:
        if callable(stop_runs):
            stop_runs()

    async def answer(raw: bytes | bytearray | str) -> None:
        for msg in await handle_frame(raw):
            emit(msg)

    async def answer_beside(
        raw: bytes | bytearray | str, after: _ReadSubmit | None = None
    ) -> None:
        # A failure here is this frame's alone; it must not end the loop that
        # is still driving the run.
        try:
            if after is not None:
                await after.started.wait()
            await answer(raw)
        except Exception as exc:
            import sys

            sys.stderr.write(f"sidecar request failed: {type(exc).__name__}\n")

    async def answer_in_order(
        frames: ObjectReceiveStream[bytes | bytearray | str],
    ) -> None:
        nonlocal submit_running, running_submit, backup_running
        async with frames:
            async for raw in frames:
                method = _frame_route(raw)[0]
                submit_running = method == "interaction.submit"
                backup_running = method == "backup.create"
                if submit_running:
                    running_submit = read_submits.popleft()
                    running_submit.started.set()
                try:
                    await answer(raw)
                finally:
                    submit_running = False
                    backup_running = False
                    running_submit = None

    try:
        send, receive = anyio.create_memory_object_stream[bytes | bytearray | str](
            math.inf
        )
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(answer_in_order, receive)
            async with send:
                while True:
                    line = await read_line()
                    if line is None:
                        stop()
                        break
                    raw = line if isinstance(line, (bytes, bytearray)) else line
                    if isinstance(raw, str) and not raw.strip():
                        continue
                    method, target = _frame_route(raw)
                    if method == "system.shutdown":
                        stop()
                    if method in _AT_ONCE:
                        tasks.start_soon(answer_beside, raw)
                        continue
                    if method == "interaction.submit":
                        read_submits.append(_ReadSubmit(target, anyio.Event()))
                    elif method in stops_run and (pending := submit_for(target)):
                        tasks.start_soon(answer_beside, raw, pending)
                        continue
                    elif backup_running and method in _BESIDE_BACKUP:
                        tasks.start_soon(answer_beside, raw)
                        continue
                    elif (
                        method in waits_for_submit
                        and not submit_running
                        and read_submits
                    ):
                        tasks.start_soon(answer_beside, raw, read_submits[0])
                        continue
                    if submit_running and method in _BESIDE_SUBMIT:
                        tasks.start_soon(answer_beside, raw)
                        continue
                    await send.send(raw)
    finally:
        teardown = getattr(dispatcher, "aclose", None)
        if callable(teardown):
            result = teardown()
            if result is not None:
                await result


def _failure_name(exc: BaseException) -> str:
    """Exception type names only: messages can carry paths or secrets."""

    if isinstance(exc, BaseExceptionGroup):
        names = dict.fromkeys(_failure_name(inner) for inner in exc.exceptions)
        return ",".join(names)
    return type(exc).__name__


async def serve_desktop_connection(
    dispatcher: object,
    read_line: ReadLine,
    *,
    write_frame: WriteFrame,
    release: Callable[[], None],
) -> list[tuple[str, str]]:
    """Serve one connection, tear down, then release the profile (095).

    Each stage runs whatever the one before it did: a connection that ends on
    a write error (the parent stopped reading) still tears down, and a teardown
    that fails still reaches ``release``, which keeps its own rule of refusing
    while a Host is open. Teardown is called again here even though
    ``serve_rpc`` already ran it: a finished teardown makes that a no-op, and a
    failed one gets its retry. Failures come back as ``(stage, type names)``.
    """

    failures: list[tuple[str, str]] = []
    try:
        await serve_rpc(dispatcher, read_line, write_frame=write_frame)
    except Exception as exc:
        failures.append(("connection", _failure_name(exc)))
    finally:
        try:
            await dispatcher.aclose()  # type: ignore[attr-defined]
        except Exception as exc:
            failures.append(("teardown", _failure_name(exc)))
        finally:
            try:
                release()
            except Exception as exc:
                failures.append(("release", _failure_name(exc)))
    return failures


def bootstrap_desktop_owner(profile_root: Path) -> DesktopRuntimeOwner:
    """Acquire and adjudicate restore authority before any Host composition."""

    from runtime import DesktopRuntimeOwner

    owner = DesktopRuntimeOwner(profile_root=profile_root)
    owner.acquire()
    try:
        owner.bootstrap_generation()
    except Exception:
        owner.release()
        raise
    return owner


def desktop_runtime_config(
    *,
    model: Any,
    profile_root: Path,
    generation_id: str,
    mcp_oauth: Any | None = None,
) -> RuntimeConfig:
    """Compose Desktop's required SQLite storage below one active generation id."""

    from loopplane.host import (
        CapabilityManagementConfig,
        DesktopStorageAuthorityFactory,
        RuntimeConfig,
        StorageConfig,
    )
    from loopplane.host.config import WorkspaceToolsConfig

    try:
        from .durability import initialize_runtime_storage
    except ImportError:  # pragma: no cover
        from durability import initialize_runtime_storage

    storage_root = initialize_runtime_storage(profile_root, generation_id)

    def desktop_endpoint_policy(_principal: str, transport: str, endpoint: str) -> bool:
        parsed = urlsplit(endpoint)
        secure_scheme = {
            "http": "https",
            "sse": "https",
            "websocket": "wss",
        }.get(transport)
        if parsed.scheme == secure_scheme:
            return True
        insecure_scheme = {
            "http": "http",
            "sse": "http",
            "websocket": "ws",
        }.get(transport)
        return parsed.scheme == insecure_scheme and parsed.hostname in {
            "127.0.0.1",
            "::1",
        }

    return RuntimeConfig(
        model=model,
        storage=StorageConfig(
            authority=DesktopStorageAuthorityFactory(profile_root),
            checkpoint_backend="sqlite",
            root=storage_root,
        ),
        capability_management=(
            CapabilityManagementConfig(
                mutations_enabled=True,
                runtime_activation_enabled=True,
                mcp_endpoint_policy=desktop_endpoint_policy,
                mcp_authorization_handler=mcp_oauth,
                mcp_token_store=mcp_oauth,
            )
            if mcp_oauth is not None
            else None
        ),
        # 095 (ADR 0023 D1, D3): the fixed file tools, offered only to runs whose
        # session the interaction methods opened with a resolved workspace.
        # A person may let one conversation change files without asking each time
        # (ADR 0031 D8); only this host turns that on.
        workspace_tools=WorkspaceToolsConfig(file_change_grant=True),
    )


def build_rpc_dispatcher(
    host: LoopPlaneHost,
    *,
    working_scope: Path | None = None,
    write_line: WriteLine | None = None,
    write_frame: WriteFrame | None = None,
    on_shutdown: Callable[[], Awaitable[None] | None] | None = None,
    profile_state: ProfileState | None = None,
    mutation_lease: object | None = None,
    principal_id: str | None = None,
    runtime_config: RuntimeConfig | None = None,
    runtime_owner: DesktopRuntimeOwner | None = None,
    configured_model_id: str | None = None,
    mcp_oauth: object | None = None,
) -> object:
    """Compose dispatcher + Host-only methods after bootstrap."""

    from dispatcher import Dispatcher
    from interaction import InteractionLease
    from methods.audit import AuditMethods
    from methods.backup import BackupMethods
    from methods.capability import CapabilityMethods, DesktopMcpOAuth
    from methods.command import CommandMethods
    from methods.cost import CostMethods
    from methods.governance import GovernanceMethods
    from methods.inspection import InspectionMethods
    from methods.interaction import InteractionMethods
    from methods.projects import ProjectMethods
    from methods.sessions import SessionMethods
    from methods.workspace import WorkspaceMethods
    from mutation_lease import ProfileMutationLease
    from restore import RestoreManager
    from runtime import RuntimeHostHandover

    lease = InteractionLease()
    mut_lease = (
        mutation_lease
        if isinstance(mutation_lease, ProfileMutationLease)
        else ProfileMutationLease()
    )
    notifications: list[dict] = []
    shutting_down = {"value": False}
    tearing_down = {"value": False}
    dispatcher: Dispatcher | None = None

    async def emit_notification(method: str, payload: dict) -> None:
        if shutting_down["value"]:
            return
        if dispatcher is None:
            raise RuntimeError("dispatcher notification before composition")
        frame = dispatcher.next_notification(method, payload)
        try:
            if write_frame is not None:
                write_frame(frame)
                return
            if write_line is not None:
                write_line(json.dumps(frame, separators=(",", ":")))
                return
        except Exception:
            # During teardown the parent may already have stopped reading (it
            # quits once stdout ends or the process exits). A notice nobody can
            # read must not stop the Host closing or the profile being released,
            # so it is dropped, and so is every later one (095).
            if not tearing_down["value"]:
                raise
            shutting_down["value"] = True
            return
        notifications.append(frame)

    async def emit_event(payload: dict) -> None:
        await emit_notification("runtime.event", payload)

    async def emit_outcome(payload: dict) -> None:
        await emit_notification("runtime.outcome", payload)

    async def emit_state(payload: dict) -> None:
        await emit_notification("runtime.state", payload)

    async def emit_closed(payload: dict) -> None:
        await emit_notification("runtime.subscriptionClosed", payload)

    workspace_store = None
    project_store = None
    host_for_methods: object = host
    handover: RuntimeHostHandover | None = None
    if profile_state is not None:
        if runtime_owner is not None and runtime_owner.host is not host:
            raise RuntimeError("runtime owner Host does not match dispatcher Host")
        from projects import ProjectStore
        from workspace import WorkspaceStore

        workspace_store = WorkspaceStore(profile_state)  # type: ignore[arg-type]
        project_store = ProjectStore(profile_state)  # type: ignore[arg-type]
        handover = RuntimeHostHandover(
            host,
            profile_root=profile_state.root,  # type: ignore[attr-defined]
            config=runtime_config,
            host_changed=(
                runtime_owner.adopt_handover_host if runtime_owner is not None else None
            ),
        )
        host_for_methods = handover

    follow_profile_principal = profile_state is not None and (
        principal_id is None or principal_id == profile_state.principal_id
    )

    def current_principal() -> str | None:
        if follow_profile_principal and profile_state is not None:
            return profile_state.principal_id
        return principal_id

    methods = InteractionMethods(
        host_for_methods,  # type: ignore[arg-type]
        lease,
        working_scope=working_scope,
        emit_event=emit_event,
        emit_outcome=emit_outcome,
        emit_state=emit_state,
        emit_closed=emit_closed,
        workspace_store=workspace_store,
        mutation_lease=mut_lease,
        principal_id=principal_id,
        principal_provider=current_principal,
    )
    handlers = methods.handlers()
    backup_methods: BackupMethods | None = None
    handlers.update(
        SessionMethods(
            host_for_methods,  # type: ignore[arg-type]
            mut_lease,
            principal_id=principal_id,
            principal_provider=current_principal,
            project_store=project_store,
        ).handlers()
    )
    handlers.update(
        InspectionMethods(
            host_for_methods,  # type: ignore[arg-type]
            principal_id=principal_id,
            principal_provider=current_principal,
            mutation_lease=mut_lease,
            configured_model_id=configured_model_id,
        ).handlers()
    )
    handlers.update(
        CostMethods(
            host_for_methods,  # type: ignore[arg-type]
            principal_id=principal_id,
            principal_provider=current_principal,
        ).handlers()
    )
    capability_methods = CapabilityMethods(
        host_for_methods,  # type: ignore[arg-type]
        principal_id=principal_id,
        principal_provider=current_principal,
        mutation_lease=mut_lease,
        mcp_oauth=mcp_oauth if isinstance(mcp_oauth, DesktopMcpOAuth) else None,
    )
    handlers.update(capability_methods.handlers())
    handlers.update(
        GovernanceMethods(
            host_for_methods,  # type: ignore[arg-type]
            principal_id=principal_id,
            principal_provider=current_principal,
            mutation_lease=mut_lease,
            configured_model_id=configured_model_id,
        ).handlers()
    )
    handlers.update(
        CommandMethods(
            host_for_methods,  # type: ignore[arg-type]
            principal_id=principal_id,
            principal_provider=current_principal,
            mutation_lease=mut_lease,
            configured_model_id=configured_model_id,
        ).handlers()
    )
    handlers.update(
        AuditMethods(
            host_for_methods,  # type: ignore[arg-type]
            principal_id=principal_id,
            principal_provider=current_principal,
        ).handlers()
    )
    if profile_state is not None:
        # Backup/restore uses the existing Desktop-only Host snapshot facade.
        # This direct dispatcher composition is also used by integration tests.
        host.enable_desktop_portable_snapshot()
        handlers.update(ProjectMethods(profile_state, mut_lease).handlers())  # type: ignore[arg-type]
        handlers.update(WorkspaceMethods(profile_state, mut_lease).handlers())  # type: ignore[arg-type]
        backup_methods = BackupMethods(
            host_for_methods,  # type: ignore[arg-type]
            profile_state,  # type: ignore[arg-type]
            mut_lease,
            interaction_lease=lease,
            restore_manager=RestoreManager(profile_state.root),  # type: ignore[attr-defined]
            candidate_ready=handover.candidate_ready if handover is not None else None,
            close_previous=handover.close_previous if handover is not None else None,
            install_candidate=handover.install_candidate
            if handover is not None
            else None,
            commit_candidate=handover.commit_candidate
            if handover is not None
            else None,
            rollback_candidate=handover.rollback_candidate
            if handover is not None
            else None,
            lock_dispatch=handover.lock_dispatch if handover is not None else None,
            unlock_dispatch_after_rollback=(
                handover.unlock_dispatch_after_rollback
                if handover is not None
                else None
            ),
        )
        handlers.update(backup_methods.handlers())

    torn_down = {"value": False}

    async def teardown() -> None:
        # Every step is attempted even when an earlier one fails, so one fault
        # cannot leave the Host open and the profile held until the process is
        # killed; the first failure is raised afterwards. Teardown counts as
        # done only once every step succeeded: a later call (the entrypoint's
        # own ``finally``) retries, and each step is safe to repeat -- the
        # handover closes only the Hosts it has not closed yet (095).
        if torn_down["value"]:
            return
        tearing_down["value"] = True
        failures: list[Exception] = []

        async def step(action: Callable[[], Awaitable[None] | None]) -> None:
            try:
                result = action()
                if result is not None:
                    await result
            except Exception as exc:
                failures.append(exc)

        await step(methods.stop_for_shutdown)
        await step(lease.shutdown)
        await step(capability_methods.aclose)
        shutting_down["value"] = True
        if backup_methods is not None:
            await step(backup_methods.shutdown)
        if handover is not None:
            await step(handover.aclose)
        elif on_shutdown is not None:
            await step(on_shutdown)
        if failures:
            raise failures[0]
        torn_down["value"] = True

    async def system_shutdown(_params: dict) -> dict:
        # Bounded teardown only: it starts no durable work.
        await teardown()
        return {"ok": True}

    handlers["system.shutdown"] = system_shutdown

    dispatcher = Dispatcher(
        methods=handlers,
        capabilities={
            "sessions": "available",
            "interaction": "available",
            "inspection": "available",
            "backup": "available" if profile_state is not None else "unavailable",
            "projects": "available" if profile_state is not None else "unavailable",
            "workspace": "available" if profile_state is not None else "unavailable",
        },
    )
    dispatcher.aclose = teardown
    dispatcher.stop_runs = methods.stop_for_shutdown
    return dispatcher


_DESKTOP_METHOD_NAMES = (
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
    "workspace.bind",
    "workspace.list",
    "workspace.probe",
    "workspace.relink",
    "workspace.remove",
    "workspace.revalidate",
)
_DESKTOP_CAPABILITIES = {
    "sessions": "available",
    "interaction": "available",
    "inspection": "available",
    "backup": "available",
    "projects": "available",
    "workspace": "available",
}


async def _runtime_not_ready(_params: dict[str, Any]) -> dict[str, Any]:
    raise RuntimeError("runtime not ready")


def build_initialize_dispatcher() -> object:
    """Validate and answer initialize before expensive Host composition."""

    from dispatcher import Dispatcher

    return Dispatcher(
        methods={name: _runtime_not_ready for name in _DESKTOP_METHOD_NAMES},
        capabilities=dict(_DESKTOP_CAPABILITIES),
    )


_SMOKE_RESPONSES = {
    "happy": "loopplane-packaged-smoke-ok",
    "missing-sidecar": "runtime missing",
    "corrupt-sidecar": "runtime corrupt",
    "incompatible-sidecar": "runtime incompatible",
}


DESKTOP_PROVIDER_ENV = "LOOPPLANE_DESKTOP_PROVIDER"
DESKTOP_MODEL_ID_ENV = "LOOPPLANE_DESKTOP_MODEL_ID"
DESKTOP_API_KEY_ENV = "LOOPPLANE_DESKTOP_API_KEY"

_UNCONFIGURED_DEMO_TEXT = "LoopPlane demo model: no provider is configured."
_UNUSABLE_DEMO_TEXT = (
    "LoopPlane demo model: the configured provider could not be started. "
    "Check the provider, model id, and key in Settings."
)


# Each builder imports its adapter statically, inside the function. The import
# statement is what `tests/contract/test_desktop_boundary.py` scans (it walks the
# whole AST, not only module scope), so the edge is visible to the audit — see
# ADR 0016 D5, which widened `RUNTIME_ALLOWED_PREFIXES` to admit
# `loopplane.adapters` for model construction. Keeping the imports inside the
# functions also keeps them off the module-load path: `main()` answers
# `initialize` from a lightweight dispatcher before composing anything
# expensive, and a cold packaged start has a fixed handshake deadline.
#
# Without a ``client`` the adapter imports its SDK to make one, which is slow
# (#94). With one it imports nothing more; see ``_NO_CLIENT``.


def _build_anthropic(model_id: str, api_key: str | None, client: Any = None) -> Any:
    from loopplane.adapters.anthropic import AnthropicConfig, AnthropicModel

    return AnthropicModel(
        AnthropicConfig(model=model_id, api_key=api_key, client=client)
    )


def _load_openai_chat() -> None:
    """Import what the OpenAI SDK leaves until the first message.

    Its client imports the chat part, hundreds of modules, when it is first used:
    that would be on the event loop, which would stop for as long (#94).
    """

    with suppress(ImportError):
        import openai.resources.chat  # noqa: F401


def _build_openai(model_id: str, api_key: str | None, client: Any = None) -> Any:
    from loopplane.adapters.openai import OpenAIConfig, OpenAIModel

    if client is None:
        _load_openai_chat()
    return OpenAIModel(OpenAIConfig(model=model_id, api_key=api_key, client=client))


def _build_gemini(model_id: str, api_key: str | None, client: Any = None) -> Any:
    from loopplane.adapters.gemini import GeminiConfig, GeminiModel

    return GeminiModel(GeminiConfig(model=model_id, api_key=api_key, client=client))


def _build_openrouter(model_id: str, api_key: str | None, client: Any = None) -> Any:
    from loopplane.adapters.openai_compat import openrouter_model

    if client is None:
        _load_openai_chat()
    return openrouter_model(model_id, api_key=api_key, client=client)


def _build_ollama(model_id: str, _api_key: str | None, client: Any = None) -> Any:
    from loopplane.adapters.openai_compat import ollama_model

    if client is None:
        _load_openai_chat()
    return ollama_model(model_id, client=client)


class DesktopProvider:
    """One provider the in-app setting can select.

    A plain class, not a dataclass: ``tests/integration/test_desktop_sidecar.py``
    loads this module through ``spec_from_file_location`` without registering it
    in ``sys.modules``, and ``dataclasses`` resolves ``cls.__module__`` there.
    """

    __slots__ = ("build", "requires_key")

    def __init__(self, build: Callable[..., Any], requires_key: bool) -> None:
        self.build = build
        self.requires_key = requires_key


DESKTOP_PROVIDERS: Mapping[str, DesktopProvider] = {
    "anthropic": DesktopProvider(build=_build_anthropic, requires_key=True),
    "openai": DesktopProvider(build=_build_openai, requires_key=True),
    "gemini": DesktopProvider(build=_build_gemini, requires_key=True),
    "openrouter": DesktopProvider(build=_build_openrouter, requires_key=True),
    "ollama": DesktopProvider(build=_build_ollama, requires_key=False),
}


# Stands for the client of an adapter that is only asked about its settings, so
# that building it loads no SDK. It cannot send anything.
_NO_CLIENT = object()


def build_desktop_provider_model(
    provider: str | None,
    model_id: str | None,
    api_key: str | None,
    *,
    client: Any = None,
) -> Any:
    """Build the adapter for an in-app provider setting, or ``None``.

    Every failure — unknown provider, blank field, missing adapter package, a
    constructor that raises — returns ``None`` so the caller can degrade to the
    demo model. Nothing is logged and nothing is re-raised: the inputs include a
    credential, and no operator is watching this process.
    """

    from loopplane.model import ModelBoundary

    spec = DESKTOP_PROVIDERS.get((provider or "").strip())
    if spec is None:
        return None
    model_id = (model_id or "").strip()
    if not model_id:
        return None
    api_key = (api_key or "").strip() or None
    if spec.requires_key and api_key is None:
        return None

    try:
        model = spec.build(model_id, api_key, client)
    except Exception:
        return None
    return model if isinstance(model, ModelBoundary) else None


def select_desktop_model(env: Mapping[str, str]) -> Any:
    """Use a bounded scripted model only for an accepted packaged-smoke scenario.

    An in-app provider setting gives a ``LoadingModel`` that is not started: its
    SDK loads once ``main`` starts it (#94).
    """

    smoke_scenario = env.get("LOOPPLANE_PACKAGED_SMOKE_SCENARIO")
    if smoke_scenario is None:
        import importlib

        from loopplane.model import ModelBoundary, TextIncrement, TokenUsage, TurnEnd

        class DemoModel:
            def __init__(self, text: str = _UNCONFIGURED_DEMO_TEXT) -> None:
                self._text = text

            def context_capacity(self) -> int:
                return 1_000_000

            async def stream_turn(self, _request: Any) -> Any:
                yield TextIncrement(text=self._text)
                yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())

        # An in-app provider setting outranks the operator-only builder
        # reference; the packaged smoke scenario above outranks both.
        provider = env.get(DESKTOP_PROVIDER_ENV)
        if (provider or "").strip():
            from provider_model import LoadingModel

            unusable_provider = DemoModel(_UNUSABLE_DEMO_TEXT)
            build = partial(
                build_desktop_provider_model,
                provider,
                env.get(DESKTOP_MODEL_ID_ENV),
                env.get(DESKTOP_API_KEY_ENV),
            )
            stand_in = build(client=_NO_CLIENT)
            if stand_in is None:
                return unusable_provider
            return LoadingModel(
                stand_in=stand_in, build=build, unusable=unusable_provider
            )

        reference = (env.get("LOOPPLANE_MODEL") or "").strip()
        if ":" not in reference:
            return DemoModel()
        # The window counts a `module:function` value as a provider from the
        # environment (#56), so a reference that cannot be built must not answer
        # as if nothing were configured. Say which value failed; never what the
        # builder raised, which may carry a credential.
        unusable = DemoModel(
            "LoopPlane demo model: LOOPPLANE_MODEL="
            f"{reference!r} could not be used to build a model, so this is a "
            "placeholder reply. Set it to an importable 'module:function' builder "
            "that returns a model, or unset it."
        )
        module_name, _, attr = reference.partition(":")
        try:
            builder = getattr(importlib.import_module(module_name), attr)
            model = builder()
        except Exception:
            return unusable
        return model if isinstance(model, ModelBoundary) else unusable
    if smoke_scenario not in _SMOKE_RESPONSES:
        raise ValueError("sidecar_smoke_scenario_invalid")

    from loopplane.model import ScriptedModel, ScriptedTurn, TextIncrement

    return ScriptedModel(
        script=[
            ScriptedTurn(
                increments=[TextIncrement(text=_SMOKE_RESPONSES[smoke_scenario])]
            )
        ],
        context_capacity=100_000,
    )


def _answer_without_event_loop(
    call: Coroutine[Any, Any, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Finish a call that never waits, as the handshake, without an event loop."""
    try:
        call.send(None)
    except StopIteration as done:
        return cast("list[dict[str, Any]]", done.value)
    call.close()
    raise RuntimeError("the call waited")


def main() -> None:  # pragma: no cover - real stdio entry (manual smoke)
    import os
    import sys

    init_line = sys.stdin.readline()
    if not init_line:
        return

    try:
        init_request = json.loads(init_line)
    except (TypeError, ValueError):
        return

    if not isinstance(init_request, dict) or init_request.get("method") != "initialize":
        return

    init_dispatcher = build_initialize_dispatcher()
    init_responses = _answer_without_event_loop(
        init_dispatcher.handle_frame(init_line)  # type: ignore[attr-defined]
    )
    if not init_responses:
        return

    sys.stdout.write(json.dumps(init_responses[0], separators=(",", ":")) + "\n")
    sys.stdout.flush()
    if "result" not in init_responses[0]:
        return

    # Not before the answer: on a busy machine this import takes longer than all of
    # the above, and main gives up on a runtime that does not answer in time (#93).
    import anyio

    try:
        model = select_desktop_model(os.environ)
    except ValueError:
        sys.stderr.write("sidecar smoke configuration failed\n")
        sys.exit(2)
    # The model has its own copy of the credential and never reads the environment
    # again, so drop it here: anything this process later spawns — a shell tool, a
    # git worktree command — would otherwise inherit the key. No thread that loads
    # an SDK runs yet either.
    os.environ.pop(DESKTOP_API_KEY_ENV, None)

    profile = Path(
        os.environ.get("LOOPPLANE_PROFILE_ROOT")
        or (Path.home() / ".loopplane" / "desktop-profile")
    )

    try:
        owner = bootstrap_desktop_owner(profile)
    except Exception as exc:
        # Fail closed before Host: public-safe one-line error then exit.
        sys.stderr.write(f"sidecar bootstrap failed: {type(exc).__name__}\n")
        sys.exit(2)

    try:
        from .methods.capability import DesktopMcpOAuth
    except ImportError:  # pragma: no cover - script-path load
        from methods.capability import DesktopMcpOAuth

    mcp_oauth = DesktopMcpOAuth()
    config = desktop_runtime_config(
        model=model,
        profile_root=profile,
        generation_id=owner.generation_id,
        mcp_oauth=mcp_oauth,
    )
    host = owner.attach_host(config)
    profile_state = owner.ensure_profile_state()

    async def read_line() -> str | None:
        return await anyio.to_thread.run_sync(sys.stdin.readline) or None

    parent_gone = {"value": False}

    def write_bytes(frame: bytes) -> None:
        try:
            sys.stdout.buffer.write(frame)
            sys.stdout.buffer.flush()
        except OSError:
            # The parent stopped reading (Windows reports EINVAL, POSIX EPIPE).
            # Point stdout at the null device so the interpreter's exit flush of
            # what is still buffered cannot fail too (exit status 120).
            parent_gone["value"] = True
            try:
                null = os.open(os.devnull, os.O_WRONLY)
                try:
                    os.dup2(null, sys.stdout.fileno())
                finally:
                    os.close(null)
            except (OSError, ValueError):
                pass
            raise

    try:
        from .protocol import SerializedWriter
    except ImportError:  # pragma: no cover - script-path load
        from protocol import SerializedWriter

    writer = SerializedWriter(write_bytes)

    dispatcher = build_rpc_dispatcher(
        host,
        working_scope=profile,
        write_frame=writer.write_obj,
        profile_state=profile_state,
        mutation_lease=owner.mutation_lease,
        principal_id=profile_state.principal_id,
        runtime_config=config,
        runtime_owner=owner,
        configured_model_id=(
            (os.environ.get(DESKTOP_MODEL_ID_ENV) or "").strip() or None
        ),
        mcp_oauth=mcp_oauth,
    )
    dispatcher.state.initialized = True  # type: ignore[attr-defined]

    async def _run_rpc() -> list[tuple[str, str]]:
        # Release profile ownership only after every retained Host closes;
        # ``owner.release`` itself refuses while one is still open.
        return await serve_desktop_connection(
            dispatcher,
            read_line,
            write_frame=writer.write_obj,
            release=owner.release,
        )

    # Started last, so that composing the Host does not compete with the import,
    # and a start that failed above leaves no thread behind.
    from provider_model import LoadingModel

    if isinstance(model, LoadingModel):
        model.start()
    failures = anyio.run(_run_rpc)
    if parent_gone["value"]:
        # A parent that stopped reading ends the connection the way closing
        # stdin does; only a teardown or release failure is a real fault.
        failures = [failure for failure in failures if failure[0] != "connection"]
    if failures:
        for stage, names in failures:
            sys.stderr.write(f"sidecar {stage} failed: {names}\n")
        sys.exit(1)


if __name__ == "__main__":  # pragma: no cover
    main()

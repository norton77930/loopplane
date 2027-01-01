"""The Tool Gateway: the single chokepoint for tool resolution, validation,
authorization, execution, normalization, and size management
(contracts/tool-gateway.md; FR-020–FR-026).

Every call passes the same stages in order: resolve, validate, before-tool
hook, decide, execute under a time limit, normalize, size-manage. A policy that
asks adds, at the end of decide, the reviewer check, the tool's precheck, and the
approval; from decide on, every stage sees the input that will run (ADR 0024 D1).
Failure at any stage produces an error-marked Tool Result; no stage failure ends
the run.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from functools import partial
from typing import Any, NamedTuple

import anyio
import anyio.lowlevel

from loopplane.approval.decisions import (
    PolicyAllow,
    PolicyAsk,
    PolicyDecider,
    PolicyDeny,
    PolicyVerdict,
)
from loopplane.approval.escalation import (
    APPROVAL_RAISED_REASON,
    REVIEW_REFUSALS,
    record_review,
    resolve_ask,
    review_call,
)
from loopplane.context import RunContext, RunService
from loopplane.errors import ErrorCategory, NormalizedError
from loopplane.events.emitter import EventEmitter
from loopplane.events.envelope import ToolDeniedBy
from loopplane.gateway.sizing import measure_outputs, reduce_outputs
from loopplane.gateway.spi import AdapterOutput, ErrorOutput, ToolAdapter, ToolPrecheck
from loopplane.gateway.validation import validate_input
from loopplane.hooks.decisions import ToolGateDeny, ToolGateModify
from loopplane.hooks.dispatcher import HookDispatcher
from loopplane.hooks.points import (
    AfterToolFailurePayload,
    AfterToolUsePayload,
    BeforeToolUsePayload,
    FileChangedPayload,
    LifecyclePoint,
)
from loopplane.model.boundary import ToolCallRequest, ToolDescriptor
from loopplane.model.content import OutputBlock, TextBlock, ToolResultBlock

ToolHandler = Callable[
    [dict[str, object], RunContext], Awaitable[Sequence[OutputBlock]]
]

ArtifactHandoff = Callable[
    [ToolCallRequest, list[OutputBlock], RunContext],
    Awaitable[tuple[str, str]],
]
"""Persists oversized outputs in full; returns (stable reference, preview)."""

DEFAULT_CALL_TIMEOUT_SECONDS = 60.0
DEFAULT_OUTPUT_LIMIT_BYTES = 64 * 1024  # research A3

# 095 (ADR 0023 D3): the denial for a workspace-bound-only tool on a run with no
# explicitly bound workspace folder. One fixed sentence that names no path.
WORKSPACE_NOT_BOUND_REASON = (
    "This tool needs a workspace folder bound to the conversation."
)

# The refusal of a call whose arguments did not arrive whole. One fixed sentence
# that quotes none of them.
_INCOMPLETE_INPUT_REASON = (
    "the tool arguments arrived incomplete, so the tool was not run; "
    "send the call again with complete, shorter arguments"
)

# #68 / #53: the result of a call the run's cancel stopped, or kept from
# starting. It carries no output of the tool, so nothing the stopped work
# produced reaches the next turn.
CALL_CANCELLED_REASON = "cancelled before the tool finished"
_CANCELLED = NormalizedError(
    category=ErrorCategory.EXECUTION, reason=CALL_CANCELLED_REASON
)


class _EndedCall(NamedTuple):
    """How one call ended. ``denied_by`` goes to the event only: the result goes to
    the model and the checkpoint, which stay as they are."""

    result: ToolResultBlock
    duration_seconds: float
    denied_by: ToolDeniedBy | None = None


def _copy_input(value: Any) -> Any:
    """A copy of a tool input that shares no dict or list with the original.

    The input crosses to host code (hooks, event sinks, approval handlers) and
    then waits for a person, so what was shown must not change under the call that
    runs (ADR 0024 D1, D7).
    """
    if isinstance(value, dict):
        return {key: _copy_input(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy_input(item) for item in value]
    return value


def _normalized(output: ErrorOutput) -> NormalizedError:
    return NormalizedError(category=output.category, reason=output.message)


@asynccontextmanager
async def _stop_on_cancel(
    cancellation: anyio.Event, when: Callable[[], bool] = lambda: True
) -> AsyncIterator[anyio.CancelScope]:
    """A cancel scope that is cancelled once the run's cancellation is set, so
    the work inside it stops instead of running to its end. ``when`` is asked at
    that moment; if it says no, the work goes on and looks at the event itself."""
    task = asyncio.current_task()
    assert task is not None
    cancelled_before = task.cancelling()
    stop = anyio.CancelScope()

    async def watch() -> None:
        await cancellation.wait()
        if when():
            stop.cancel()

    async with anyio.create_task_group() as watcher:
        watcher.start_soon(watch)
        try:
            yield stop
        finally:
            watcher.cancel_scope.cancel()
    # Someone else may have cancelled this task just when a scope above did. asyncio
    # makes one cancellation of the two, and the scope takes it for its own.
    await anyio.lowlevel.checkpoint_if_cancelled()
    if task.cancelling() > cancelled_before:
        raise asyncio.CancelledError


async def allow_all(
    call: ToolCallRequest,
    descriptor: ToolDescriptor,
    context: RunContext,
    emitter: EventEmitter,
) -> PolicyVerdict:
    """The default policy seam: every call is allowed (plan D1)."""
    return PolicyAllow()


class _HandlerAdapter:
    """Wraps a plain async handler as a single-tool adapter."""

    def __init__(self, descriptor: ToolDescriptor, handler: ToolHandler) -> None:
        self._descriptor = descriptor
        self._handler = handler

    def describe(self) -> Sequence[ToolDescriptor]:
        return [self._descriptor]

    async def invoke(
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        for block in await self._handler(call_input, context):
            yield block

    async def shutdown(self) -> None:
        return None


class _ManagedAdapterEntry:
    __slots__ = (
        "adapter",
        "closed",
        "leases",
        "retired",
        "shutdown_started",
        "tools",
    )

    def __init__(self, adapter: ToolAdapter) -> None:
        self.adapter = adapter
        self.closed = anyio.Event()
        self.leases = 0
        self.retired = False
        self.shutdown_started = False
        self.tools: dict[str, _RegisteredTool] = {}


class _RegisteredTool:
    __slots__ = (
        "adapter",
        "descriptor",
        "managed",
        "needs_service",
        "workspace_bound_only",
    )

    def __init__(
        self,
        descriptor: ToolDescriptor,
        adapter: ToolAdapter,
        *,
        managed: _ManagedAdapterEntry | None = None,
        workspace_bound_only: bool = False,
        needs_service: RunService | None = None,
    ) -> None:
        self.descriptor = descriptor
        self.adapter = adapter
        self.managed = managed
        # 095 (ADR 0023 D3/D8): offered only to runs with a bound workspace.
        self.workspace_bound_only = workspace_bound_only
        # Offered only to runs that have this service.
        self.needs_service = needs_service


class ToolGateway:
    def __init__(
        self,
        *,
        decide: PolicyDecider | None = None,
        call_timeout_seconds: float = DEFAULT_CALL_TIMEOUT_SECONDS,
        output_limit_bytes: int = DEFAULT_OUTPUT_LIMIT_BYTES,
        artifact_handoff: ArtifactHandoff | None = None,
        hooks: HookDispatcher | None = None,
    ) -> None:
        # The per-call time limit is always enforced; pass a large value for
        # an effectively unbounded call rather than disabling it outright.
        self._registry: dict[str, _RegisteredTool] = {}
        self._scoped_adapters: dict[tuple[str, str], _ManagedAdapterEntry] = {}
        self._scoped_registry: dict[str, dict[str, _RegisteredTool]] = {}
        self._decide: PolicyDecider = decide if decide is not None else allow_all
        self._call_timeout_seconds = call_timeout_seconds
        self._output_limit_bytes = output_limit_bytes
        self._artifact_handoff = artifact_handoff
        # Optional lifecycle hooks (feature 015). Absent by default: when None,
        # every stage below runs its existing path with no added work (FR-011).
        self._hooks = hooks

    def register(self, descriptor: ToolDescriptor, handler: ToolHandler) -> None:
        self._add(descriptor, _HandlerAdapter(descriptor, handler))

    def register_adapter(
        self,
        adapter: ToolAdapter,
        *,
        workspace_bound_only: bool = False,
        needs_service: RunService | None = None,
    ) -> None:
        """Register every tool the adapter describes.

        ``workspace_bound_only`` (095; ADR 0023 D3/D8) marks each of those
        tools: ``descriptors_for(workspace_bound=False)`` leaves them out, and a
        call on a run whose ``RunContext.workspace_bound`` is false is denied
        before the decider. Omitted, the tools are unmarked, as before.

        ``needs_service`` names the run service the tools cannot work without:
        ``descriptors_for`` leaves them out of a run that has none. A call that
        comes anyway is refused by the tool itself.
        """
        for descriptor in adapter.describe():
            self._add(
                descriptor,
                adapter,
                workspace_bound_only=workspace_bound_only,
                needs_service=needs_service,
            )

    def _add(
        self,
        descriptor: ToolDescriptor,
        adapter: ToolAdapter,
        *,
        workspace_bound_only: bool = False,
        needs_service: RunService | None = None,
    ) -> None:
        if descriptor.name in self._registry:
            raise ValueError(f"tool already registered: {descriptor.name}")
        if any(
            descriptor.name in registry for registry in self._scoped_registry.values()
        ):
            raise ValueError(
                f"tool already registered in a scoped registry: {descriptor.name}"
            )
        self._registry[descriptor.name] = _RegisteredTool(
            descriptor,
            adapter,
            workspace_bound_only=workspace_bound_only,
            needs_service=needs_service,
        )

    def descriptors(self, principal_id: str | None = None) -> list[ToolDescriptor]:
        descriptors = [tool.descriptor for tool in self._registry.values()]
        if principal_id is not None:
            descriptors.extend(
                tool.descriptor
                for tool in self._scoped_registry.get(principal_id, {}).values()
            )
        return descriptors

    def descriptors_for(
        self,
        principal_id: str | None = None,
        *,
        workspace_bound: bool,
        missing_services: Collection[RunService] = (),
    ) -> list[ToolDescriptor]:
        """The tools offered to one run (095; ADR 0023 D8).

        Lists ``self.descriptors(principal_id)``, so a subclass override of
        ``descriptors`` is honoured. When ``workspace_bound`` is false, tools
        registered with ``workspace_bound_only=True`` are left out, and so are
        the tools whose ``needs_service`` is in ``missing_services``; the order of
        the rest is unchanged.
        """
        return [
            descriptor
            for descriptor in self.descriptors(principal_id)
            if self._is_offered(descriptor.name, workspace_bound, missing_services)
        ]

    def _is_offered(
        self,
        tool_name: str,
        workspace_bound: bool,
        missing_services: Collection[RunService],
    ) -> bool:
        # Scoped tools cannot be marked, and a scoped name never shadows a
        # shared one (both registration paths refuse the collision).
        tool = self._registry.get(tool_name)
        if tool is None:
            return True
        if tool.workspace_bound_only and not workspace_bound:
            return False
        return tool.needs_service not in missing_services

    def is_concurrency_safe(
        self, tool_name: str, principal_id: str | None = None
    ) -> bool:
        tool = self._find_tool(tool_name, principal_id)
        if tool is None:
            return False
        return tool.descriptor.concurrency_safe

    async def replace_scoped_adapter(
        self,
        principal_id: str,
        adapter_id: str,
        adapter: ToolAdapter,
    ) -> None:
        if not principal_id or not adapter_id:
            raise ValueError("principal_id and adapter_id are required")
        descriptors = tuple(adapter.describe())
        names = [descriptor.name for descriptor in descriptors]
        if len(names) != len(set(names)):
            raise ValueError("scoped adapter exposes duplicate tool names")

        key = (principal_id, adapter_id)
        previous = self._scoped_adapters.get(key)
        if previous is not None and previous.adapter is adapter:
            return
        owner_registry = self._scoped_registry.setdefault(principal_id, {})
        for name in names:
            if name in self._registry:
                raise ValueError(f"tool conflicts with shared registry: {name}")
            existing = owner_registry.get(name)
            if existing is not None and existing.managed is not previous:
                raise ValueError(f"tool already registered for principal: {name}")

        candidate = _ManagedAdapterEntry(adapter)
        for descriptor in descriptors:
            candidate.tools[descriptor.name] = _RegisteredTool(
                descriptor, adapter, managed=candidate
            )

        if previous is not None:
            for name, registered in previous.tools.items():
                if owner_registry.get(name) is registered:
                    owner_registry.pop(name)
        owner_registry.update(candidate.tools)
        self._scoped_adapters[key] = candidate

        if previous is not None and self._retire(previous):
            await self._shutdown_entry(previous)

    async def remove_scoped_adapter(self, principal_id: str, adapter_id: str) -> None:
        entry = self._scoped_adapters.pop((principal_id, adapter_id), None)
        if entry is None:
            return
        owner_registry = self._scoped_registry.get(principal_id)
        if owner_registry is not None:
            for name, registered in entry.tools.items():
                if owner_registry.get(name) is registered:
                    owner_registry.pop(name)
            if not owner_registry:
                self._scoped_registry.pop(principal_id, None)
        if self._retire(entry):
            await self._shutdown_entry(entry)

    async def shutdown_scoped_adapters(self) -> None:
        entries = list(self._scoped_adapters.values())
        self._scoped_adapters.clear()
        self._scoped_registry.clear()
        immediate = [entry for entry in entries if self._retire(entry)]
        for entry in immediate:
            await self._shutdown_entry(entry)
        for entry in entries:
            await entry.closed.wait()

    def _find_tool(
        self, tool_name: str, principal_id: str | None
    ) -> _RegisteredTool | None:
        shared = self._registry.get(tool_name)
        if shared is not None:
            return shared
        if principal_id is None:
            return None
        return self._scoped_registry.get(principal_id, {}).get(tool_name)

    def _resolve_and_lease(
        self, tool_name: str, principal_id: str | None
    ) -> _RegisteredTool | None:
        tool = self._find_tool(tool_name, principal_id)
        if tool is not None and tool.managed is not None:
            tool.managed.leases += 1
        return tool

    @staticmethod
    def _retire(entry: _ManagedAdapterEntry) -> bool:
        entry.retired = True
        if entry.leases == 0 and not entry.shutdown_started:
            entry.shutdown_started = True
            return True
        return False

    async def _release_entry(self, entry: _ManagedAdapterEntry) -> None:
        entry.leases -= 1
        if entry.leases < 0:
            raise RuntimeError("managed adapter lease underflow")
        if entry.retired and entry.leases == 0 and not entry.shutdown_started:
            entry.shutdown_started = True
            await self._shutdown_entry(entry)

    @staticmethod
    async def _shutdown_entry(entry: _ManagedAdapterEntry) -> None:
        try:
            with anyio.CancelScope(shield=True):
                await entry.adapter.shutdown()
        except Exception:
            pass
        finally:
            entry.closed.set()

    async def execute_batch(
        self,
        calls: Sequence[ToolCallRequest],
        *,
        parallel: bool,
        context: RunContext,
        emitter: EventEmitter,
    ) -> list[ToolResultBlock]:
        """Execute one partition of a turn's calls.

        Emitted events keep the calls' original request order regardless of
        completion timing (FR-005): a parallel batch emits every
        `tool-call-started` in request order, executes concurrently, then
        emits every `tool-call-completed` in request order.
        """
        if not calls:
            return []
        if parallel and len(calls) > 1:
            return await self._execute_parallel(calls, context, emitter)
        return await self._execute_sequential(calls, context, emitter)

    async def _execute_sequential(
        self,
        calls: Sequence[ToolCallRequest],
        context: RunContext,
        emitter: EventEmitter,
    ) -> list[ToolResultBlock]:
        results: list[ToolResultBlock] = []
        for call in calls:
            await self._emit_started(emitter, call)
            ended = await self._run_one(call, context, emitter)
            await self._emit_completed(emitter, ended)
            results.append(ended.result)
        return results

    async def _execute_parallel(
        self,
        calls: Sequence[ToolCallRequest],
        context: RunContext,
        emitter: EventEmitter,
    ) -> list[ToolResultBlock]:
        for call in calls:
            await self._emit_started(emitter, call)

        outcomes: dict[str, _EndedCall] = {}

        async def run_into(call: ToolCallRequest) -> None:
            outcomes[call.call_id] = await self._run_one(call, context, emitter)

        async with anyio.create_task_group() as task_group:
            for call in calls:
                task_group.start_soon(run_into, call)

        results: list[ToolResultBlock] = []
        for call in calls:
            ended = outcomes[call.call_id]
            await self._emit_completed(emitter, ended)
            results.append(ended.result)
        return results

    async def _run_one(
        self, call: ToolCallRequest, context: RunContext, emitter: EventEmitter
    ) -> _EndedCall:
        started = anyio.current_time()

        # Stage 1: resolve (FR-021). Scoped resolution and the lease increment
        # are one non-yielding operation, so replacement cannot close the
        # selected adapter before this call releases it.
        tool = self._resolve_and_lease(call.tool_name, context.principal_id)
        if tool is None:
            return _EndedCall(
                self._failure(
                    call,
                    NormalizedError(
                        category=ErrorCategory.UNKNOWN_TOOL,
                        reason=f"unknown tool: {call.tool_name}",
                    ),
                ),
                anyio.current_time() - started,
            )

        managed = tool.managed
        try:
            return await self._run_registered(call, context, emitter, tool, started)
        finally:
            if managed is not None:
                await self._release_entry(managed)

    async def _run_registered(
        self,
        call: ToolCallRequest,
        context: RunContext,
        emitter: EventEmitter,
        tool: _RegisteredTool,
        started: float,
    ) -> _EndedCall:
        def elapsed() -> float:
            return anyio.current_time() - started

        # Stage 2: validate before any execution (FR-022). Arguments that did not
        # arrive whole are refused first: their empty input can pass the schema.
        problem = (
            _INCOMPLETE_INPUT_REASON
            if call.input_incomplete
            else validate_input(tool.descriptor.input_schema, call.input)
        )
        if problem is not None:
            return _EndedCall(
                self._failure(
                    call,
                    NormalizedError(category=ErrorCategory.VALIDATION, reason=problem),
                ),
                elapsed(),
            )

        # Stage 3: a workspace-bound-only tool on an unbound run is refused (095;
        # ADR 0023 D3), before any hook, policy, or approval request. Unmarked
        # tools skip this.
        if tool.workspace_bound_only and not context.workspace_bound:
            return _EndedCall(
                self._failure(
                    call,
                    NormalizedError(
                        category=ErrorCategory.POLICY_DENIAL,
                        reason=WORKSPACE_NOT_BOUND_REASON,
                    ),
                ),
                elapsed(),
            )

        # Stage 4: before-tool hooks (feature 015; ADR 0024 D1). They run before
        # the policy, so a hook that rewrites the input cannot carry the call past
        # a rule or a person: ``call`` is replaced here, and every later stage sees
        # the input that will run. A modified input is validated again.
        input_changed = False
        if self._hooks is not None:
            decision = await self._hooks.decide_tool(
                BeforeToolUsePayload(
                    session_id=context.session_id,
                    call_id=call.call_id,
                    tool_name=call.tool_name,
                    input=_copy_input(call.input),
                )
            )
            if isinstance(decision, ToolGateDeny):
                return _EndedCall(
                    self._failure(
                        call,
                        NormalizedError(
                            category=ErrorCategory.POLICY_DENIAL, reason=decision.reason
                        ),
                    ),
                    elapsed(),
                    denied_by="hook",
                )
            if isinstance(decision, ToolGateModify):
                effective_input = _copy_input(decision.input)
                problem = validate_input(tool.descriptor.input_schema, effective_input)
                if problem is not None:
                    return _EndedCall(
                        self._failure(
                            call,
                            NormalizedError(
                                category=ErrorCategory.VALIDATION, reason=problem
                            ),
                        ),
                        elapsed(),
                    )
                input_changed = effective_input != call.input
                call = call.model_copy(update={"input": effective_input})

        # Stage 5: decide (FR-023; contracts/approval.md). A policy that asks does
        # not ask by itself: the reviewer check, the tool's precheck, and the
        # request follow here, in that order (ADR 0024 D1, D2).
        verdict = await self._decide(call, tool.descriptor, context, emitter)
        asked = isinstance(verdict, PolicyAsk)
        if isinstance(verdict, PolicyAsk):
            answer = await self._ask(
                verdict, tool, call, context, emitter, input_changed=input_changed
            )
            if isinstance(answer, NormalizedError):
                return _EndedCall(
                    await self._tool_failure(call, context, answer), elapsed()
                )
            verdict = answer
        if isinstance(verdict, PolicyDeny):
            return _EndedCall(
                self._failure(
                    call,
                    NormalizedError(
                        category=ErrorCategory.POLICY_DENIAL, reason=verdict.reason
                    ),
                ),
                elapsed(),
                denied_by=None if asked else "policy",
            )

        # Stages 6–8: execute under the per-call time limit; normalize every
        # failure (FR-024, FR-025).
        outputs: list[OutputBlock] = []

        async def execute() -> NormalizedError | None:
            async for output in tool.adapter.invoke(
                call.tool_name, dict(call.input), context
            ):
                if isinstance(output, ErrorOutput):
                    return _normalized(output)
                outputs.append(output)
            return None

        error = await self._run_limited(execute, call, context, emitter)
        if error is not None:
            if error is _CANCELLED:
                outputs = []
            return _EndedCall(
                await self._tool_failure(call, context, error, outputs), elapsed()
            )

        # Stage 9: size-manage (FR-026). With artifact storage attached the
        # full output is preserved and the result carries preview + reference
        # (FR-090, FR-091); otherwise reduction is bounded truncation.
        artifact_reference: str | None = None
        if measure_outputs(outputs) > self._output_limit_bytes:
            if self._artifact_handoff is not None:
                artifact_reference, preview = await self._artifact_handoff(
                    call, outputs, context
                )
                outputs = [TextBlock(text=preview)]
            else:
                outputs = reduce_outputs(outputs, self._output_limit_bytes)
        result = ToolResultBlock(
            call_id=call.call_id,
            outcome="success",
            outputs=outputs,
            artifact_reference=artifact_reference,
        )
        if self._hooks is not None:
            await self._hooks.fire(
                LifecyclePoint.after_tool_use,
                AfterToolUsePayload(
                    session_id=context.session_id,
                    call_id=call.call_id,
                    tool_name=call.tool_name,
                    duration_seconds=elapsed(),
                ),
            )
            # file-changed: a successful non-read-only tool that names a path
            # (FR-013). Read-only tools and tools without a path never fire it.
            if not tool.descriptor.read_only:
                changed = call.input.get("path") or call.input.get("file_path")
                if isinstance(changed, str) and changed:
                    await self._hooks.fire(
                        LifecyclePoint.file_changed,
                        FileChangedPayload(
                            session_id=context.session_id,
                            call_id=call.call_id,
                            tool_name=call.tool_name,
                            path=changed,
                        ),
                    )
        return _EndedCall(result, elapsed())

    async def _ask(
        self,
        ask: PolicyAsk,
        tool: _RegisteredTool,
        call: ToolCallRequest,
        context: RunContext,
        emitter: EventEmitter,
        *,
        input_changed: bool,
    ) -> PolicyAllow | PolicyDeny | NormalizedError:
        """The approval round-trip for ``call``. It crosses host code (the broker,
        the event sink), so it gets a copy of the input, and an exception in it
        refuses this one call (#117).

        An ask that allows it goes to the run's approval model first (ADR 0032 D1),
        which can only say that the call may run. The tool's precheck is not part of
        that: it belongs to asking a person, and its refusal would tell the agent
        about files (ADR 0024 D1). An allowed call meets the same checks when it
        runs."""
        try:
            on_nobody_there = None
            judge = context.approval_judge
            if ask.model_may_answer and judge is not None:
                review = await review_call(
                    judge, call.model_copy(update={"input": _copy_input(call.input)})
                )
                if review.decision == "allow":
                    await record_review(emitter, call, review.reason, "allow")
                    return PolicyAllow()
                ask = replace(ask, reason=REVIEW_REFUSALS[review.reason])
                on_nobody_there = partial(
                    record_review, emitter, call, review.reason, "deny"
                )
            return await resolve_ask(
                ask,
                call.model_copy(update={"input": _copy_input(call.input)}),
                context,
                before_request=partial(self._precheck, tool, call, context, emitter),
                input_changed=input_changed,
                on_nobody_there=on_nobody_there,
            )
        except Exception:
            # The event sink may be what raised, so telling must not raise again.
            with suppress(Exception):
                await emitter.diagnostic(
                    "warning",
                    "gateway",
                    f"the approval request for {call.tool_name} raised an error",
                )
            return PolicyDeny(reason=APPROVAL_RAISED_REASON)

    async def _precheck(
        self,
        tool: _RegisteredTool,
        call: ToolCallRequest,
        context: RunContext,
        emitter: EventEmitter,
    ) -> NormalizedError | None:
        """The adapter's own checks, asked before a person is (ADR 0024 D4). It
        runs under the same limits as execution, with a time limit of its own, and
        a refusal, an exception or a timeout means the same as one there."""
        adapter = tool.adapter
        if not isinstance(adapter, ToolPrecheck):
            return None

        async def check() -> NormalizedError | None:
            refusal = await adapter.precheck(
                call.tool_name, _copy_input(call.input), context
            )
            return None if refusal is None else _normalized(refusal)

        return await self._run_limited(check, call, context, emitter)

    async def _run_limited(
        self,
        work: Callable[[], Awaitable[NormalizedError | None]],
        call: ToolCallRequest,
        context: RunContext,
        emitter: EventEmitter,
    ) -> NormalizedError | None:
        """Run adapter code under the per-call time limit and normalize how it
        ends; ``None`` means it succeeded. The run's cancel stops it (#68): work
        it reaches before the start never starts, and work it reaches midway is
        cancelled — both return ``_CANCELLED``, so the caller drops the outputs.
        """
        error: NormalizedError | None = None
        timed_out = False
        stopped = context.cancellation.is_set()
        try:
            if not stopped:
                async with _stop_on_cancel(context.cancellation) as stop:
                    with stop:
                        with anyio.move_on_after(self._call_timeout_seconds) as scope:
                            error = await work()
                        timed_out = scope.cancelled_caught
                stopped = stop.cancelled_caught
        except Exception:
            error = NormalizedError(
                category=ErrorCategory.EXECUTION,
                reason=f"tool execution failed: {call.tool_name}",
            )
            await emitter.diagnostic(
                "warning", "gateway", f"{call.tool_name} raised an internal error"
            )
        if stopped:
            return _CANCELLED
        if timed_out:
            error = NormalizedError(
                category=ErrorCategory.TIMEOUT,
                reason=(
                    f"{call.tool_name} exceeded its "
                    f"{self._call_timeout_seconds}s execution time limit"
                ),
            )
            await emitter.diagnostic(
                "warning", "gateway", f"{call.tool_name} exceeded its time limit"
            )
        return error

    async def _tool_failure(
        self,
        call: ToolCallRequest,
        context: RunContext,
        error: NormalizedError,
        outputs: Sequence[OutputBlock] = (),
    ) -> ToolResultBlock:
        """The result of a tool that failed, in its precheck or its execution;
        ``after_tool_failure`` fires. A refusal by a policy, a hook or a person is
        not a tool failure and uses ``_failure`` directly."""
        if self._hooks is not None:
            await self._hooks.fire(
                LifecyclePoint.after_tool_failure,
                AfterToolFailurePayload(
                    session_id=context.session_id,
                    call_id=call.call_id,
                    tool_name=call.tool_name,
                    error_category=error.category.value,
                    reason=error.reason,
                ),
            )
        return self._failure(call, error, outputs)

    @staticmethod
    def _failure(
        call: ToolCallRequest,
        error: NormalizedError,
        outputs: Sequence[OutputBlock] = (),
    ) -> ToolResultBlock:
        return ToolResultBlock(
            call_id=call.call_id, outcome="failure", outputs=list(outputs), error=error
        )

    @staticmethod
    async def _emit_started(emitter: EventEmitter, call: ToolCallRequest) -> None:
        await emitter.tool_call_started(
            call.call_id, call.tool_name, _copy_input(call.input)
        )

    @staticmethod
    async def _emit_completed(emitter: EventEmitter, ended: _EndedCall) -> None:
        result = ended.result
        await emitter.tool_call_completed(
            call_id=result.call_id,
            outcome=result.outcome,
            outputs=result.outputs,
            duration_seconds=ended.duration_seconds,
            error=result.error,
            artifact_reference=result.artifact_reference,
            denied_by=ended.denied_by,
        )

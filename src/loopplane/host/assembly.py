"""The Reference Runner: maps a :class:`RuntimeConfig` onto wired Phase-1
components (spec FR-020–FR-024).

This is the single assembly path. ``LoopPlaneHost`` and the example runner both
go through :func:`assemble`, so smoke tests exercise the real embedding path and
there is never a second, divergent wiring (FR-024). It composes Phase-1
components only through their declared interfaces and re-implements none of them
(FR-060).
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any

from loopplane.approval import (
    HumanApproval,
    PermissionRule,
    PolicyAllow,
    PolicyAsk,
    PolicyDeny,
    PolicyVerdict,
)
from loopplane.artifacts import ArtifactStore, make_artifact_handoff
from loopplane.budget import BudgetChecker
from loopplane.checkpoint import (
    CheckpointStore,
    FileCheckpointStore,
    SqliteCheckpointStore,
)
from loopplane.context import SubagentFanout
from loopplane.controller.controller import RuntimeController
from loopplane.errors import ErrorCategory
from loopplane.events import RuntimeEvent
from loopplane.gateway import (
    AdapterOutput,
    ErrorOutput,
    PolicyDecider,
    ToolAdapter,
    ToolGateway,
    ToolPrecheck,
)
from loopplane.governance import (
    PermissionRuleSet,
    all_of,
    auto_mode_policy,
    network_policy,
    per_run_permission_mode_policy,
    permission_mode_ruleset,
    plan_mode_policy,
    rule_dsl_policy,
    safe_failure,
)
from loopplane.governance.rule_dsl import wide_allow_rules
from loopplane.host.agent_controls import selectable_browser_modes
from loopplane.host.capability_manager import CapabilityManager
from loopplane.host.capability_store import CapabilitySettingsStore
from loopplane.host.config import (
    _FILES_THAT_ALWAYS_ASK,
    _WORKSPACE_TOOL_NAMES,
    _WORKSPACE_TOOL_RULES,
    ConfigError,
    RuntimeConfig,
    approval_effects,
    collect_tool_names,
    offers_auto_mode,
    validate_config,
)
from loopplane.host.sink import RunSink
from loopplane.host.storage_authority import StorageAuthorityLease
from loopplane.memory import MemoryStore
from loopplane.model import ToolCallRequest, ToolDescriptor
from loopplane.observability import maybe_attach
from loopplane.skills import SkillToolAdapter, load_skills, skill_profiles
from loopplane.skills.loader import LoadedSkill

if TYPE_CHECKING:
    from loopplane.context import RunContext, SubagentBudget, SwarmSupervisor
    from loopplane.events.emitter import EventEmitter
    from loopplane.host.host import LoopPlaneHost
    from loopplane.tools.messaging import MemberHostFactory
    from loopplane.tools.subagent import ChildHostFactory


_log = logging.getLogger(__name__)


async def _noop_sink(event: RuntimeEvent) -> None:
    """A do-nothing inner sink for the observability overlay: the overlay records
    telemetry and forwards here, while real delivery happens through RunSink."""
    return None


@dataclass
class AssembledRuntime:
    """The wired runtime the facade owns: the controller plus the host-side
    handles it needs (the rebindable sink, stores for inspection)."""

    controller: RuntimeController
    sink: RunSink
    artifact_store: ArtifactStore | None
    checkpoint_store: CheckpointStore | None
    skill_problems: tuple[str, ...]
    # Read-only refs retained for inspection (027); already built below; additive.
    gateway: ToolGateway
    skills: Mapping[str, LoadedSkill]
    memory_store: MemoryStore | None
    capability_manager: CapabilityManager
    storage_lease: StorageAuthorityLease | None


def assemble(
    config: RuntimeConfig,
    *,
    subagent_depth: int = 0,
    subagent_fanout: object | None = None,
    subagent_budget: object | None = None,
) -> AssembledRuntime:
    """Validate and wire a runtime from a configuration (FR-020, FR-005).

    ``subagent_depth`` (spec 043) is this runtime's recursion depth, stamped onto each
    run's ``RunContext`` by the controller; ``0`` for a top-level host. A child host
    built to run a spawned subagent is assembled at ``parent + 1`` so its own
    ``spawn_subagent`` is capped one level deeper. Default ``0`` → unchanged.
    ``subagent_fanout`` is a parent run's counter when this host is a child.
    A root passes ``None``; ``drive`` creates that run's counter.
    ``subagent_budget`` is the budget of the message that starts this child host
    (ADR 0034), and ``None`` for a root.
    """

    validate_config(config)
    if subagent_depth == 0:
        _warn_about_auto_mode(config)
    storage_lease: StorageAuthorityLease | None = None
    try:
        if config.storage is not None and config.storage.authority is not None:
            storage_lease = config.storage.authority.acquire(config.storage.root)
            storage_lease.validate()
        return _assemble_validated(
            config,
            subagent_depth=subagent_depth,
            storage_lease=storage_lease,
            subagent_fanout=subagent_fanout,
            subagent_budget=subagent_budget,
        )
    except BaseException:
        if storage_lease is not None:
            storage_lease.close()
        raise


def _assemble_validated(
    config: RuntimeConfig,
    *,
    subagent_depth: int,
    storage_lease: StorageAuthorityLease | None,
    subagent_fanout: object | None = None,
    subagent_budget: object | None = None,
) -> AssembledRuntime:
    # Durable backends — both or neither, wired together (FR-002).
    artifact_store: ArtifactStore | None = None
    checkpoint_store: CheckpointStore | None = None
    artifact_handoff = None
    output_limit_bytes: int | None = None
    replacement_budget_bytes: int | None = None
    if config.storage is not None:
        storage_root = (
            storage_lease.root if storage_lease is not None else config.storage.root
        )
        validate_storage = storage_lease.validate if storage_lease is not None else None
        artifact_store = ArtifactStore(
            storage_root,
            validate_root=validate_storage,
        )
        if config.storage.checkpoint_backend == "sqlite":
            # A storage authority means one process and a host that is closed at the
            # end, which one kept connection needs (ADR 0027). Nobody closes a child
            # host, so it opens the file for each operation beside its parent.
            checkpoint_store = SqliteCheckpointStore(
                storage_root / "checkpoints.sqlite3",
                validate_root=validate_storage,
                keep_open=storage_lease is not None and subagent_depth == 0,
            )
        else:
            checkpoint_store = FileCheckpointStore(storage_root)
        artifact_handoff = make_artifact_handoff(artifact_store)
        output_limit_bytes = config.storage.artifact_threshold_bytes
        replacement_budget_bytes = config.storage.replacement_budget_bytes

    # Optional skills (off by default; FR-012).
    skills_map = None
    skill_problems: tuple[str, ...] = ()
    skill_adapter: SkillToolAdapter | None = None
    if config.skills is not None:
        skills_map, problems = load_skills(list(config.skills.sources))
        skill_problems = tuple(str(problem) for problem in problems)
        skill_adapter = SkillToolAdapter(skills_map)

    memory_store = (
        MemoryStore(config.memory.source) if config.memory is not None else None
    )

    # All tool names must be known before the gateway is built so the policy
    # decider can be constructed with its rules (the gateway takes ``decide`` at
    # construction).
    tool_names = collect_tool_names(config)
    if skill_adapter is not None:
        tool_names.extend(descriptor.name for descriptor in skill_adapter.describe())
    # 066: resolve a named permission mode into the effective plan-mode flag for the
    # controller (None mode → the host's own plan_mode, byte-identical). _build_decider
    # resolves the effective rule set + plan mode itself from the same helper.
    _, effective_plan_mode = _resolve_permission_mode(config)
    # Opt-in workspace tools (spec 095; ADR 0023 D1): registered below, and built here
    # because the rules ask it where a path leads (ADR 0031 D4). Lazy import, like the
    # tool adapters below.
    workspace_adapter: ToolAdapter | None = None
    path_below_scope: PathBelowScope | None = None
    if config.workspace_tools is not None:
        from loopplane.tools.internal import InternalToolAdapter

        internal_tools = InternalToolAdapter()
        workspace_adapter = internal_tools
        path_below_scope = internal_tools.path_below_scope
    decide = _build_decider(
        config, tool_names, skills_map, path_below_scope=path_below_scope
    )

    gateway_kwargs: dict[str, Any] = {}
    if decide is not None:
        gateway_kwargs["decide"] = decide
    if artifact_handoff is not None:
        gateway_kwargs["artifact_handoff"] = artifact_handoff
    if output_limit_bytes is not None:
        gateway_kwargs["output_limit_bytes"] = output_limit_bytes
    gateway = ToolGateway(**gateway_kwargs)
    for spec in config.tools:
        gateway.register(spec.descriptor, spec.handler)
    for adapter in config.tool_adapters:
        gateway.register_adapter(adapter)
    if skill_adapter is not None:
        gateway.register_adapter(skill_adapter)
    # Opt-in model-driven subagent spawning (spec 043): register the spawn tool only
    # when a non-zero recursion cap is configured (cap 0 → no tool, byte-identical to
    # today). The child host is built lazily, at parent depth + 1, from this config.
    # Imported lazily here (not at module scope) to avoid an import cycle:
    # engineering → host → assembly → tools.subagent → engineering.
    shared = _shared_fanout(subagent_fanout)
    if config.max_subagent_depth >= 1:
        from loopplane.tools.subagent import SpawnSubagentAdapter

        gateway.register_adapter(
            SpawnSubagentAdapter(
                build_child_host=_make_child_host_builder(config),
                max_subagent_depth=config.max_subagent_depth,
            )
        )
    # Opt-in background tasks (spec 048; ADR 0002): register the five background-task
    # tools only when a non-zero count cap is set (0 → no tools, byte-identical). The
    # supervisor is built per-run by the scope owner (Dispatcher / host.run) from the
    # controller; the tools read it via RunContext.background_tasks. Lazy import.
    if config.max_background_tasks >= 1:
        from loopplane.tools.background import BackgroundTasksAdapter

        gateway.register_adapter(
            BackgroundTasksAdapter(max_subagent_depth=config.max_subagent_depth),
            needs_service="background_tasks",
        )
    # Opt-in agent scheduling (spec 049): register the four scheduling tools only when a
    # non-zero count cap is set (0 → no tools, byte-identical). The supervisor is built
    # per-run by the scope owner; the tools read it via RunContext.schedules.
    if config.max_schedules >= 1:
        from loopplane.tools.scheduling import SchedulingToolsAdapter

        gateway.register_adapter(
            SchedulingToolsAdapter(max_subagent_depth=config.max_subagent_depth),
            needs_service="schedules",
        )
    # Opt-in agent messaging & swarm (spec 050; ADR 0003): register the five swarm tools
    # only when a non-zero team-size cap is set (0 → no tools, byte-identical). The
    # supervisor is built per-run by the scope owner; the tools read it via
    # RunContext.swarm. Messages are a separate in-run registry (NOT events).
    if config.max_swarm_members >= 1:
        from loopplane.tools.messaging import SwarmToolsAdapter

        gateway.register_adapter(
            SwarmToolsAdapter(max_subagent_depth=config.max_subagent_depth),
            needs_service="swarm",
        )
    # Opt-in worktree isolation (spec 051): register the three worktree tools only when
    # a non-zero cap is set (0 → no tools, byte-identical). The manager is built per-run
    # by the scope owner; the tools read it via RunContext.worktrees.
    if config.max_worktrees >= 1:
        from loopplane.tools.worktree import WorktreeToolsAdapter

        gateway.register_adapter(WorktreeToolsAdapter(), needs_service="worktrees")
    # The workspace tools (spec 095; ADR 0023 D1–D3): the built-in adapter narrowed
    # to the fixed set and marked, so only a run with a bound folder is offered them
    # and the gateway denies them on any other run.
    if workspace_adapter is not None:
        gateway.register_adapter(
            _AllowlistedAdapter(workspace_adapter, _WORKSPACE_TOOL_NAMES),
            workspace_bound_only=True,
        )

    capability_store = (
        CapabilitySettingsStore(
            storage_lease.root if storage_lease is not None else config.storage.root,
            validate_root=(
                storage_lease.validate if storage_lease is not None else None
            ),
        )
        if config.storage is not None
        else None
    )
    capability_manager = CapabilityManager(
        config=config.capability_management,
        store=capability_store,
        gateway=gateway,
        shared_memory=memory_store,
        shared_skills=skills_map,
    )

    sink = RunSink()
    if config.observability:
        # The overlay observes events as an isolated side-branch inside RunSink's
        # guard, so a telemetry fault can never crash a run.
        sink.set_observability(maybe_attach(_noop_sink))

    controller_kwargs: dict[str, Any] = {}
    if checkpoint_store is not None:
        controller_kwargs["checkpoint_store"] = checkpoint_store
    if artifact_store is not None:
        controller_kwargs["artifact_store"] = artifact_store
    if replacement_budget_bytes is not None:
        controller_kwargs["replacement_budget_bytes"] = replacement_budget_bytes
    if memory_store is not None:
        controller_kwargs["memory_store"] = memory_store
    if skills_map:
        controller_kwargs["skills"] = skills_map
    if (
        config.capability_management is not None
        and config.capability_management.runtime_activation_enabled
    ):
        controller_kwargs["scoped_memory_provider"] = capability_manager.memory_provider
        controller_kwargs["scoped_skills_provider"] = capability_manager.skills_provider
    if config.auto_compact_threshold is not None:
        controller_kwargs["auto_compact_threshold"] = config.auto_compact_threshold
    if config.compaction_summarizer is not None:
        controller_kwargs["compaction_summarizer"] = config.compaction_summarizer
        controller_kwargs["compaction_summarizer_id"] = config.compaction_summarizer_id
    if config.max_background_tasks >= 1:
        from loopplane.tools.background import make_supervisor_factory

        controller_kwargs["background_supervisor_factory"] = make_supervisor_factory(
            _make_child_host_builder(config),
            config.max_background_tasks,
        )
        controller_kwargs["max_background_tasks"] = config.max_background_tasks
    if config.max_schedules >= 1:
        from loopplane.tools.scheduling import make_schedule_supervisor_factory

        controller_kwargs["schedule_supervisor_factory"] = (
            make_schedule_supervisor_factory(
                _make_child_host_builder(config),
                config.max_schedules,
            )
        )
        controller_kwargs["max_schedules"] = config.max_schedules
    if config.max_swarm_members >= 1:
        from loopplane.tools.messaging import make_swarm_supervisor_factory

        controller_kwargs["swarm_supervisor_factory"] = make_swarm_supervisor_factory(
            _make_member_host_builder(config),
            config.max_swarm_members,
            config.max_swarm_messages,
        )
        controller_kwargs["max_swarm_members"] = config.max_swarm_members
    if config.max_worktrees >= 1:
        from loopplane.tools.worktree import make_worktree_manager_factory

        controller_kwargs["worktree_manager_factory"] = make_worktree_manager_factory(
            config.max_worktrees
        )
        controller_kwargs["max_worktrees"] = config.max_worktrees
    # USD budget caps (spec 055; ADR 0005): forward the host-supplied pricing table +
    # model-id + the per-message/per-session USD caps. The controller builds a
    # BudgetChecker only when caps + a pricing table + a model-id are present; else off.
    if config.pricing_table is not None:
        controller_kwargs["pricing_table"] = config.pricing_table
    if config.model_id is not None:
        controller_kwargs["model_id"] = config.model_id
    if config.per_message_usd is not None:
        controller_kwargs["per_message_usd"] = config.per_message_usd
    if config.per_session_usd is not None:
        controller_kwargs["per_session_usd"] = config.per_session_usd
    if config.pre_turn_max_output_tokens is not None:
        controller_kwargs["pre_turn_max_output_tokens"] = (
            config.pre_turn_max_output_tokens
        )
    # Per-user-monthly USD cap (spec 063; ADR 0010): forward the host-supplied durable
    # ledger + the monthly cap; the controller builds the monthly dimension only when
    # both (+ pricing + model-id) are present, else off (byte-identical).
    if config.usd_ledger is not None:
        controller_kwargs["usd_ledger"] = config.usd_ledger
    if config.per_user_monthly_usd is not None:
        controller_kwargs["per_user_monthly_usd"] = config.per_user_monthly_usd
    if config.platform_fairness is not None:
        controller_kwargs["platform_fairness"] = config.platform_fairness
    if config.workspace_tools is not None:
        controller_kwargs["file_change_grant"] = (
            config.workspace_tools.file_change_grant
        )

    if config.approval_model is not None:
        controller_kwargs["approval_model"] = config.approval_model
        controller_kwargs["approval_model_id"] = config.approval_model_id
        controller_kwargs["approval_facts"] = config.approval_facts

    controller = RuntimeController(
        model=config.model,
        gateway=gateway,
        event_sink=sink,
        plan_mode=effective_plan_mode,
        subagent_depth=subagent_depth,
        max_subagent_fanout=config.max_subagent_fanout,
        shared_fanout=shared,
        shared_budget=_shared_budget(subagent_budget),
        **controller_kwargs,
    )
    return AssembledRuntime(
        controller=controller,
        sink=sink,
        artifact_store=artifact_store,
        checkpoint_store=checkpoint_store,
        skill_problems=skill_problems,
        gateway=gateway,
        skills=skills_map or {},
        memory_store=memory_store,
        capability_manager=capability_manager,
        storage_lease=storage_lease,
    )


def _resolve_permission_mode(
    config: RuntimeConfig,
) -> tuple[PermissionRuleSet | None, bool]:
    """Resolve a named permission mode (spec 066) into the effective
    ``(permission_rules, plan_mode)`` fed to the decider + the controller.

    ``permission_mode is None`` returns the host's own ``permission_rules`` +
    ``plan_mode`` unchanged (byte-identical). ``plan`` forces plan mode on; the other
    modes derive a preset ``PermissionRuleSet`` from the 039 DSL (``auto`` and
    ``dontAsk`` fold in any explicit rules; ``acceptEdits``/``bypassPermissions`` are
    standalone — the combination is rejected by ``validate_config``). No new
    decider/stage.
    """

    mode = config.permission_mode
    if mode is None:
        return config.permission_rules, config.plan_mode
    if mode == "plan":
        return config.permission_rules, True
    return permission_mode_ruleset(mode, config.permission_rules), config.plan_mode


def _warn_about_auto_mode(config: RuntimeConfig) -> None:
    """Name the settings that keep too much from the approval model: each allow rule
    that is too wide (ADR 0032 D13), and an approval policy that asks by default.
    They still hold."""

    if not offers_auto_mode(config):
        return
    if config.approval is not None and config.approval.default == "ask":
        _log.warning(
            "ApprovalPolicy(default='ask') sends every tool that it does not name to "
            "the person, so the approval model is never asked about them"
        )
    if config.permission_rules is None:
        return
    for rule in wide_allow_rules(config.permission_rules):
        _log.warning(
            "permission rule %r allows more than the approval model gets to see: "
            "it covers every tool, or every input of a tool that runs commands",
            rule.model_dump(exclude_none=True),
        )


# The built-in file tools that only read, and the ones that only talk to the person or
# keep the run's own notes. Web tools read too, but reach the network.
_UNJUDGED_INTERNAL_TOOLS: frozenset[str] = frozenset(
    {
        "read_file",
        "search_files",
        "glob_files",
        "grep",
        "ask_user",
        "exit_plan_mode",
        "todo_write",
    }
)


def _unjudged_tools(
    config: RuntimeConfig, skills_map: Mapping[str, LoadedSkill] | None
) -> frozenset[str]:
    """The runtime's own tools that ``permission_mode="auto"`` runs without judging
    (ADR 0032 D6): only names that the runtime's own adapters supply here. A host
    tool is judged whatever it is called and whatever it says about itself."""

    from loopplane.tools.internal import InternalToolAdapter

    names: set[str] = set()
    for adapter in config.tool_adapters:
        supplier = _supplier(adapter)
        # A subclass is a host's tool under the runtime's names.
        if type(supplier) is InternalToolAdapter:
            names.update(
                descriptor.name
                for descriptor in adapter.describe()
                if descriptor.name in _UNJUDGED_INTERNAL_TOOLS
            )
    # Reading what this run itself started. Assembly registers these.
    if config.max_background_tasks >= 1:
        names |= {"task_get", "task_list", "task_output"}
    if config.max_schedules >= 1:
        names |= {"schedule_get", "schedule_list"}
    if config.max_swarm_members >= 1:
        names |= {"swarm_get", "swarm_list", "message_inbox"}
    if config.max_worktrees >= 1:
        names.add("worktree_list")
    # A skill returns the text loaded when the host was built.
    names.update(f"skill:{name}" for name in skills_map or ())
    return frozenset(names)


def _unless_the_run_picked_auto(rules: PolicyDecider) -> PolicyDecider:
    """The host's own posture. In a run that picked ``auto`` only its denials count:
    the decider of that mode applies the same rules, and another default."""

    async def decider(
        call: ToolCallRequest,
        descriptor: ToolDescriptor,
        context: RunContext,
        emitter: EventEmitter,
    ) -> PolicyVerdict:
        verdict = await rules(call, descriptor, context, emitter)
        # An ask is a kind of deny, and it is the default that ``auto`` replaces.
        denied = isinstance(verdict, PolicyDeny) and not isinstance(verdict, PolicyAsk)
        if context.permission_mode == "auto" and not denied:
            return PolicyAllow()
        return verdict

    return decider


def _build_decider(
    config: RuntimeConfig,
    tool_names: list[str],
    skills_map: Mapping[str, LoadedSkill] | None,
    *,
    path_below_scope: PathBelowScope | None = None,
) -> PolicyDecider | None:
    """Translate the approval policy, the skill profiles, and the network-egress
    setting into a Phase-1 decider; ``None`` leaves the gateway's allow-all default
    (test posture).

    The network gate reuses the existing decide-stage combinators (spec 034): when
    egress is disabled it must be present to deny a network-flagged tool by default,
    so the composed decider is ``safe_failure(all_of(<approval?>, network_policy))``
    — deny-wins + fail-closed. The plan-mode gate (spec 038) adds one more decider
    when ``config.plan_mode`` is on; it reads the per-run ``RunContext.plan_mode``
    holder at decide time, so it is a no-op for any run whose holder is absent/inactive
    (installing it never changes a non-plan-mode run's verdicts). The permission-rule
    DSL (spec 039) adds one more decider when the effective rule set is not an empty
    allow-all — a non-empty set, or an empty set whose default is ``deny`` or ``ask``.
    It allows/denies/asks each call by those rules (deny-wins, and the gateway puts an
    ``ask`` to the reviewer once no decider has denied; ADR 0024). An unset set and an
    empty allow set do not. Set ``workspace_tools`` (095) adds the fixed workspace rules
    the same way. The ``None`` fast-path is preserved only when there is no
    approval/skills *and* egress is enabled *and* plan mode is off *and* no such
    permission rules, so an existing non-network run's allow-all posture is unchanged.
    """

    # 066: a named permission_mode resolves to the effective rule set + plan-mode flag
    # (None mode → the host's own permission_rules + plan_mode, byte-identical).
    permission_rules, plan_mode = _resolve_permission_mode(config)
    approval_needed = config.approval is not None or bool(skills_map)
    # When egress is off the gate must be installed so network tools deny by default;
    # when on, the policy is a no-op allow and only matters if approval is also wired.
    network_gate_needed = not config.allow_network
    browser_modes = tuple(option.id for option in selectable_browser_modes(config))
    # Dynamic plan entry needs the already-existing plan policy installed even when
    # the static host plan_mode remains off. The policy itself is a no-op for all
    # contexts without an active PlanModeState.
    plan_mode_needed = plan_mode or "plan" in browser_modes
    auto_policy = (
        auto_mode_policy(
            config.permission_rules,
            runtime_tools=_unjudged_tools(config, skills_map),
        )
        if offers_auto_mode(config)
        else None
    )
    # Empty + allow (and an unset set) stay allow-all. Empty + deny/ask still
    # applies that default to every unmatched call.
    rules_needed = permission_rules is not None and (
        bool(permission_rules.rules) or permission_rules.default != "allow"
    )
    browser_mode_needed = bool(browser_modes)
    workspace_rules_needed = config.workspace_tools is not None
    if (
        not approval_needed
        and not network_gate_needed
        and not plan_mode_needed
        and not rules_needed
        and not browser_mode_needed
        and not workspace_rules_needed
    ):
        return None

    deciders: list[PolicyDecider] = []
    if approval_needed:
        rules = [
            PermissionRule(matcher=name, effect=effect, scope="session-local")
            for name, effect in approval_effects(config, tool_names)
            if effect is not None
        ]
        if workspace_rules_needed:
            # 095 (ADR 0023 D5): the fixed workspace rules below decide these tools.
            # The boundary passes them, so it neither adds a second request nor
            # writes or relies on the session approval memory for them.
            rules.extend(
                PermissionRule(matcher=name, effect="allow", scope="session-local")
                for name in sorted(_WORKSPACE_TOOL_NAMES)
            )
        profiles = skill_profiles(skills_map) if skills_map else None
        deciders.append(HumanApproval(rules=rules, skill_profiles=profiles))
    deciders.append(network_policy(allow_network=config.allow_network))
    if plan_mode_needed:
        # The context-reading form: it denies non-read-only (non-allowlisted) tools
        # only while the per-run holder is active (set by the controller when the run
        # starts in plan mode and cleared by exit_plan_mode on approval).
        deciders.append(plan_mode_policy())
    if rules_needed:
        # The declarative permission rules (spec 039): allow/deny/ask each call by the
        # host's rules; the gateway puts an `ask` to the per-run RunContext's reviewer.
        # Regexes are compiled here, so a malformed rule fails the build (fail-closed).
        assert permission_rules is not None
        if config.permission_mode == "auto":
            assert auto_policy is not None
            deciders.append(auto_policy)
        elif "auto" in browser_modes:
            deciders.append(
                _unless_the_run_picked_auto(rule_dsl_policy(permission_rules))
            )
        else:
            deciders.append(rule_dsl_policy(permission_rules))
    if browser_mode_needed:
        # 077: a context-reading overlay for one accepted browser selection. It uses
        # the same decide stage and is composed below, so no selected mode can rescue
        # an explicit/safety deny from any existing decider.
        deciders.append(per_run_permission_mode_policy(browser_modes, auto=auto_policy))
    if workspace_rules_needed:
        # 095 (ADR 0023 D5): the fixed workspace rules through the same 039 rule
        # policy. Its `ask` leaves the session approval memory alone.
        workspace_rules = rule_dsl_policy(_WORKSPACE_TOOL_RULES)
        assert config.workspace_tools is not None
        if config.workspace_tools.file_change_grant:
            assert path_below_scope is not None
            workspace_rules = _with_file_change_grant(workspace_rules, path_below_scope)
        deciders.append(workspace_rules)

    # Deny-wins composition (all_of) wrapped fail-closed (safe_failure); a single
    # decider composes the same way, so this is uniform whether or not approval is
    # wired.
    return safe_failure(all_of(*deciders))


# Where a file tool would go for a path, relative to the run's folder; ``None`` when it
# cannot be told. The adapter's own check, handed over as a function (ADR 0031 D4).
type PathBelowScope = Callable[[str, RunContext], Path | None]


def _with_file_change_grant(
    rules: PolicyDecider, path_below_scope: PathBelowScope
) -> PolicyDecider:
    """The workspace rules, with the conversation's file-change grant read at the
    decide stage (ADR 0031 D5). It only turns their ask into an allow, and never for
    a file that asks every time; every other verdict stays."""

    async def decider(
        call: ToolCallRequest,
        descriptor: ToolDescriptor,
        context: RunContext,
        emitter: EventEmitter,
    ) -> PolicyVerdict:
        verdict = await rules(call, descriptor, context, emitter)
        grant = context.file_change_grant
        if grant is None or not isinstance(verdict, PolicyAsk):
            return verdict
        if _always_asks(path_below_scope, call.input.get("path"), context):
            return dataclasses.replace(verdict, offers_file_change_grant=False)
        if grant.active:
            return PolicyAllow()
        return dataclasses.replace(verdict, offers_file_change_grant=True)

    return decider


def _always_asks(
    path_below_scope: PathBelowScope, given: object, context: RunContext
) -> bool:
    """Whether a change of this file asks also with the grant on (ADR 0031 D4): it
    may run by itself, or it cannot be told which file it is."""

    if not isinstance(given, str):
        return True
    below = path_below_scope(given, context)
    if below is None:
        return True
    # Split as Windows does, on every system: it knows both separators and the drive.
    as_given = PureWindowsPath(given)
    given_parts = as_given.parts[1:] if as_given.anchor else as_given.parts
    return (
        any(
            _is_stored_under_another_name(part) for part in (*given_parts, *below.parts)
        )
        or any(part.startswith(".") for part in below.parts)
        or below.name.casefold() in _FILES_THAT_ALWAYS_ASK
    )


def _is_stored_under_another_name(part: str) -> bool:
    """Windows drops a dot or a space at the end of a name, and what follows a colon
    names a stream of the file. A new file keeps such a name through
    ``Path.resolve()`` (``package.json.``) and is then written as the real one."""

    return part != ".." and (part.endswith((".", " ")) or ":" in part)


def _shared_fanout(incoming: object | None) -> SubagentFanout | None:
    """Reuse a parent counter. ``None`` counts nothing. Anything else fails closed."""

    if incoming is None:
        return None
    if isinstance(incoming, SubagentFanout):
        return incoming
    raise ConfigError("max_subagent_fanout counter is not usable")


def _shared_budget(incoming: object | None) -> BudgetChecker | None:
    """The budget of the parent run. ``None`` means no USD cap is set there. Anything
    else fails closed."""

    if incoming is None or isinstance(incoming, BudgetChecker):
        return incoming
    raise ConfigError("the budget of the parent run is not usable")


def _make_child_host_builder(parent_config: RuntimeConfig) -> ChildHostFactory:
    """Build the closure the spawn tool uses to create a fresh child host (spec 043).

    The child host is a full ``LoopPlaneHost`` assembled from the parent configuration
    (same model + tools + storage), at ``subagent_depth = depth`` (parent + 1), with an
    optional ``allowed_tools`` restriction. Returning a fresh host per spawn means each
    child run is isolated and starts its own session — no cross-run state leakage.
    ``fanout`` is the counter captured when the child was admitted (spec 090), and
    ``budget`` the budget of its message (ADR 0034). This builder creates neither.
    """

    def build_child_host(
        depth: int,
        allowed_tools: tuple[str, ...] | None,
        working_scope: Path,
        fanout: SubagentFanout | None,
        budget: SubagentBudget | None = None,
    ) -> LoopPlaneHost:
        # Imported here (not at module scope) to break the
        # engineering → host → assembly import cycle.
        from loopplane.host.host import LoopPlaneHost

        child_config = _restrict_config(parent_config, allowed_tools)
        return LoopPlaneHost(
            child_config,
            working_scope=working_scope,
            subagent_depth=depth,
            subagent_fanout=fanout,
            subagent_budget=budget,
        )

    return build_child_host


def _make_member_host_builder(parent_config: RuntimeConfig) -> MemberHostFactory:
    """Build the closure the swarm supervisor uses to create a member's child host.

    Like :func:`_make_child_host_builder`, but bakes the SHARED supervisor + the
    member id into the child host, so the member's run uses the same in-run message
    registry and resolves "self" (ADR 0003). The supervisor passes itself + the id.
    ``fanout`` is the spawn counter captured when the member was dispatched
    (spec 090), and ``budget`` the budget of its message (ADR 0034). This builder
    creates neither.
    """

    def build_member_host(
        supervisor: SwarmSupervisor,
        member_id: str,
        depth: int,
        allowed_tools: tuple[str, ...] | None,
        working_scope: Path,
        fanout: SubagentFanout | None,
        budget: SubagentBudget | None = None,
    ) -> LoopPlaneHost:
        from loopplane.host.host import LoopPlaneHost

        child_config = _restrict_config(parent_config, allowed_tools)
        return LoopPlaneHost(
            child_config,
            working_scope=working_scope,
            subagent_depth=depth,
            swarm_supervisor=supervisor,
            swarm_member_id=member_id,
            subagent_fanout=fanout,
            subagent_budget=budget,
        )

    return build_member_host


class _AllowlistedAdapter:
    """A multi-tool adapter narrowed to the names in an allowlist.

    ``describe`` returns that intersection. ``invoke`` refuses any other name
    before forwarding, so a non-allowlisted tool cannot run, and ``precheck``
    passes the inner adapter's own one through behind the same allowlist (ADR 0024
    D4). The gateway is the caller of this adapter.
    """

    def __init__(self, adapter: ToolAdapter, allowed: frozenset[str]) -> None:
        self._adapter = adapter
        self._allowed = allowed
        # Bound here so a refused name never reaches the inner adapter. The
        # gateway calls ``invoke`` on this wrapper.
        self._forward: Callable[
            [str, dict[str, object], RunContext],
            AsyncIterator[AdapterOutput],
        ] = adapter.invoke
        self._forward_precheck: (
            Callable[
                [str, dict[str, object], RunContext],
                Awaitable[ErrorOutput | None],
            ]
            | None
        ) = adapter.precheck if isinstance(adapter, ToolPrecheck) else None

    def describe(self) -> Sequence[ToolDescriptor]:
        return tuple(
            descriptor
            for descriptor in self._adapter.describe()
            if descriptor.name in self._allowed
        )

    def invoke(
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        if name not in self._allowed:
            return self._refuse(name)
        return self._forward(name, call_input, context)

    async def precheck(
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> ErrorOutput | None:
        if name not in self._allowed:
            return self._refusal(name)
        if self._forward_precheck is None:
            return None
        return await self._forward_precheck(name, call_input, context)

    async def _refuse(self, name: str) -> AsyncIterator[AdapterOutput]:
        yield self._refusal(name)

    @staticmethod
    def _refusal(name: str) -> ErrorOutput:
        return ErrorOutput(
            category=ErrorCategory.POLICY_DENIAL,
            message=f"tool {name!r} is outside the child allowlist",
        )

    async def shutdown(self) -> None:
        await self._adapter.shutdown()


def _supplier(adapter: ToolAdapter) -> ToolAdapter:
    """The adapter that runs the tools, below every allowlist around it. A child of
    a child narrows an adapter that is narrowed already."""

    while type(adapter) is _AllowlistedAdapter:
        adapter = adapter._adapter
    return adapter


def _restrict_adapters(
    adapters: tuple[ToolAdapter, ...], allowed: set[str]
) -> tuple[ToolAdapter, ...]:
    """Keep each adapter's allowlisted tools; drop an adapter with none."""

    restricted: list[ToolAdapter] = []
    for adapter in adapters:
        names = {descriptor.name for descriptor in adapter.describe()}
        kept = names & allowed
        if not kept:
            continue
        if kept == names:
            restricted.append(adapter)
        else:
            restricted.append(_AllowlistedAdapter(adapter, frozenset(kept)))
    return tuple(restricted)


def _restrict_config(
    config: RuntimeConfig, allowed_tools: tuple[str, ...] | None
) -> RuntimeConfig:
    """A child ``RuntimeConfig`` restricted to ``allowed_tools`` (FR-040).

    When ``allowed_tools`` is ``None`` the child inherits the parent's tools unchanged
    (still subject to the depth cap on its own ``spawn_subagent``). Otherwise the
    child's tool set is the intersection of the parent's tools and the allowlist:
    host-declared ``ToolSpec`` tools are filtered by name, and a multi-tool
    ``ToolAdapter`` is narrowed to the tools it advertises that are allowlisted (a
    filtering wrapper; invoking a name outside the allowlist cannot run). An adapter
    with no allowlisted tool is dropped. The Tool Gateway stays the single owner of
    tool dispatch (Constitution V). ``spawn_subagent`` is granted to the child only
    when the allowlist names it (and then the depth cap still applies).
    """

    if allowed_tools is None:
        return config
    allowed = set(allowed_tools)
    tools = tuple(spec for spec in config.tools if spec.descriptor.name in allowed)
    adapters = _restrict_adapters(config.tool_adapters, allowed)
    # The spawn tool is auto-registered by ``assemble`` from ``max_subagent_depth``;
    # drop it for the child unless explicitly allowlisted.
    max_depth = config.max_subagent_depth if "spawn_subagent" in allowed else 0
    return dataclasses.replace(
        config, tools=tools, tool_adapters=adapters, max_subagent_depth=max_depth
    )

"""Runtime Configuration: the declarative, public-safe composition contract a
host hands to ``LoopPlaneHost`` (spec FR-010–FR-015).

The configuration is a programmatic object, also constructible from a plain
mapping via :meth:`RuntimeConfig.from_mapping`; no configuration-file format is
in scope this phase. It carries **no secrets** — credentials live in the
host-supplied model object or the host environment, never here (FR-013).
"""

from __future__ import annotations

import importlib.util
import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from loopplane.approval import RuleEffect
from loopplane.fairness import PlatformFairnessGate
from loopplane.gateway import ToolAdapter, ToolHandler
from loopplane.governance import (
    PERMISSION_MODES,
    PermissionRuleSet,
    PermissionRuleSpec,
)
from loopplane.host.capabilities import (
    AllowedWorkspaceContextProvider,
    ManagedMcpAuthorizationHandler,
    ManagedMcpEndpointPolicy,
    ManagedMcpTokenStore,
    ManagedScheduleRunner,
)
from loopplane.host.storage_authority import StorageAuthorityFactory
from loopplane.ledger import UsdLedger
from loopplane.model import ModelBoundary, ToolDescriptor
from loopplane.pricing import PricingTable

ApprovalDefault = Literal["allow", "ask", "deny"]
CheckpointBackend = Literal["file", "sqlite"]


class ConfigError(ValueError):
    """Raised at assembly when a :class:`RuntimeConfig` is invalid, incomplete,
    or internally inconsistent (FR-005).

    The message is field-level and public-safe; it never carries a secret or a
    private path (FR-013).
    """


@dataclass(frozen=True)
class ToolSpec:
    """A single internal tool: its descriptor plus the handler the Tool Gateway
    invokes (FR-022)."""

    descriptor: ToolDescriptor
    handler: ToolHandler


@dataclass(frozen=True)
class ApprovalPolicy:
    """Allow / deny / ask selection per tool, delegated to the Phase-1 Human
    Approval boundary (FR-014). ``default`` decides tools named in none of the
    sets; an ``ask`` tool escalates to the host approval handler (or denies when
    no handler is supplied)."""

    allow: frozenset[str] = frozenset()
    deny: frozenset[str] = frozenset()
    ask: frozenset[str] = frozenset()
    default: ApprovalDefault = "allow"


@dataclass(frozen=True)
class StorageConfig:
    """Durable checkpoint + artifact backends under one host-chosen base
    directory (host-overridable; FR-002). Both are wired together — the host
    never connects the artifact handoff by hand.

    With an ``authority`` the SQLite backend keeps one connection open (ADR 0027):
    use the storage from one process and the host from one thread, and always call
    ``aclose()``. After a power failure the newest messages can be missing. Child
    hosts (spawned agents) open the file for each operation."""

    root: Path
    artifact_threshold_bytes: int | None = None
    replacement_budget_bytes: int | None = None
    checkpoint_backend: CheckpointBackend = "file"
    authority: StorageAuthorityFactory | None = None


@dataclass(frozen=True)
class MemoryConfig:
    """A directory of durable memory entries (optional; off by default)."""

    source: Path


@dataclass(frozen=True)
class SkillsConfig:
    """Directories of declarative skill packages (optional; off by default)."""

    sources: tuple[Path, ...]


@dataclass(frozen=True)
class CapabilityManagementConfig:
    """Host-owned gates and collaborators for durable capability settings."""

    mutations_enabled: bool = False
    runtime_activation_enabled: bool = False
    mcp_endpoint_policy: ManagedMcpEndpointPolicy | None = None
    schedule_runner: ManagedScheduleRunner | None = None
    allowed_context_provider: AllowedWorkspaceContextProvider | None = None
    # 084 — the host's half of an interactive MCP authorization (ADR 0019 D1/D2).
    # Collaborators, like the policy and runner above; not RuntimeConfig knobs, so
    # the credential path never passes through the run configuration. Both absent
    # means this deployment cannot authorize interactively — the fail-closed
    # default, which is what a headless or CI process should be.
    mcp_authorization_handler: ManagedMcpAuthorizationHandler | None = None
    mcp_token_store: ManagedMcpTokenStore | None = None


@dataclass(frozen=True)
class WorkspaceToolsConfig:
    """Opt-in file tools for runs with a bound workspace folder (095; ADR 0023).

    Declarative: the tool set and its permission rules are fixed by host assembly
    (D2, D5), so nothing here can select a tool. ``file_change_grant`` (ADR 0031 D8)
    makes it possible that a person lets one conversation write and edit without
    asking each time; it gives nothing by itself. Off, every change asks.
    """

    file_change_grant: bool = False


# 095 (ADR 0023 D2, D5): the fixed workspace tool set and the decision for each.
# The single definition: assembly's adapter allow-list and validation's name check
# are derived from it. Reads and questions are allowed, write and edit ask on every
# call. The rules decide only these seven: the default ``allow`` is neutral under
# the deny-wins composition, so every other tool keeps the decision the host's
# other deciders give it (maintainer ruling, 2026-12-04). Data only: no tool module
# is imported here.
_WORKSPACE_TOOL_RULES = PermissionRuleSet(
    rules=(
        PermissionRuleSpec(tool="read_file", decision="allow"),
        PermissionRuleSpec(tool="glob_files", decision="allow"),
        PermissionRuleSpec(tool="search_files", decision="allow"),
        PermissionRuleSpec(tool="grep", decision="allow"),
        PermissionRuleSpec(tool="write_file", decision="ask"),
        PermissionRuleSpec(tool="edit_file", decision="ask"),
        PermissionRuleSpec(tool="ask_user", decision="allow"),
    ),
    default="allow",
)
_WORKSPACE_TOOL_NAMES = frozenset(rule.tool for rule in _WORKSPACE_TOOL_RULES.rules)
# ADR 0031 D4: files that tools run by themselves, casefolded. With the file-change
# grant on they still ask, like everything in a folder or file whose name starts with
# a dot.
_FILES_THAT_ALWAYS_ASK = frozenset(
    {"package.json", "jenkinsfile", "azure-pipelines.yml"}
)


@dataclass(frozen=True)
class RuntimeConfig:
    """The minimal declarative composition of a run (FR-010).

    Only ``model`` is required. Every optional subsystem defaults to off, so an
    otherwise-empty config behaves exactly like the bare Phase-1 loop (FR-012).
    """

    model: ModelBoundary
    tools: tuple[ToolSpec, ...] = ()
    tool_adapters: tuple[ToolAdapter, ...] = ()
    approval: ApprovalPolicy | None = None
    storage: StorageConfig | None = None
    memory: MemoryConfig | None = None
    skills: SkillsConfig | None = None
    capability_management: CapabilityManagementConfig | None = None
    observability: bool = False
    # Opt-in network egress (spec 034): off by default, so a network-flagged tool
    # is denied at the Gateway's decide stage unless the host turns this on. Carries
    # no secret — a search provider's credential lives in the host-supplied provider.
    allow_network: bool = False
    # Opt-in plan mode (spec 038): off by default. When on, a run starts in plan mode
    # — the agent may only use read-only tools (plus ask_user / exit_plan_mode) until a
    # human approves a submitted plan, enforced at the Gateway's decide stage. Carries
    # no secret. Default off → existing runs are unchanged.
    plan_mode: bool = False
    # Opt-in declarative permission rules (spec 039): None by default. When supplied, a
    # rule_dsl_policy is composed into the Gateway's decide stage to allow/deny/ask each
    # call by the host's declarative rules (deny-wins, fail-closed). Carries no secret —
    # a rule is only a tool name + patterns + a decision. Default None → existing runs
    # are unchanged (no DSL policy installed).
    permission_rules: PermissionRuleSet | None = None
    # Opt-in named permission mode (spec 066; gap G10): None by default. When set to a
    # known mode (acceptEdits / auto / bypassPermissions / dontAsk / plan) the assembler
    # derives a preset PermissionRuleSet from the EXISTING 039 DSL (or sets plan mode)
    # and feeds it through the SAME rule_dsl_policy decider — a convenience over
    # hand-authored rules; no new decider/stage. None → no preset, byte-identical. A
    # bare string; carries no secret. acceptEdits/bypassPermissions are mutually
    # exclusive with permission_rules (validated); auto/dontAsk/plan may combine with
    # them.
    permission_mode: str | None = None
    # The approval model of permission_mode="auto" (ADR 0032): None by default. In that
    # mode, selected here or offered in browser_permission_modes, this model may allow a
    # call that no rule covers; whatever it does not allow goes to the person. The mode
    # and the model need each other (validated). It receives the person's messages and
    # the inputs of tool calls. An object collaborator like `model`; its credential
    # lives in the host-supplied object, never here.
    approval_model: ModelBoundary | None = None
    # Its id in `pricing_table`, so that judging counts towards the USD caps (D8).
    approval_model_id: str | None = None
    # Plain facts the host adds to its instructions, such as "example.com is ours"
    # (D5). Sent to the approval model's provider, so no secrets.
    approval_facts: tuple[str, ...] = ()
    # Browser-selectable per-run permission modes (spec 077). This is a distinct
    # host-owned allow-list: it is empty by default, so browser callers retain the
    # existing behavior unless an embedding host explicitly exposes a mode.
    browser_permission_modes: tuple[str, ...] = ()
    # Opt-in proactive auto-compaction threshold (spec 041): None by default. When a
    # fraction f in (0, 1] is supplied, the prompt assembler compacts history (the
    # existing mechanical digest) before a turn once the estimated assembled-context
    # size reaches f * model.context_capacity() — a safety margin before the model's
    # limit. None reuses the existing full-capacity proactive check, so the default-off
    # path is byte-identical to today. Carries no secret (a plain fraction). The
    # reactive ContextOverflowError compact-and-retry-once backstop is unchanged.
    auto_compact_threshold: float | None = None
    # Opt-in cheap-model compaction summarizer (spec 042): None by default. When a
    # host supplies a (typically cheap) summarizer ModelBoundary, compaction asks it
    # to summarize the dropped conversation span and stores the model summary in the
    # existing SummaryMarkerBlock (before the mechanical excerpts, which stay with
    # turn_count / tool_names). It is a FAIL-SAFE overlay: any summarizer failure
    # (exception, timeout, empty output) falls back to the mechanical digest and
    # never breaks a run. None → the mechanical digest, byte-identical to today.
    # An object collaborator like `model`; carries no secret (a summarizer's
    # credential lives in the host-supplied model object, never here).
    compaction_summarizer: ModelBoundary | None = None
    # Its id in `pricing_table`, so that summaries count towards the USD caps. Without
    # it (or without a price for it) they do not count, and the run warns.
    compaction_summarizer_id: str | None = None
    # Opt-in model-driven subagent spawning (spec 043): the hard recursion-depth cap.
    # Off by default (`0` → NO `spawn_subagent` tool is registered, so a run is
    # byte-identical to today). When a host sets it >= 1, a `spawn_subagent` gateway
    # tool is registered that runs ONE bounded child agent through the existing Phase-3
    # run_loop and returns its final text; the tool DENIES a spawn (a normalized error,
    # no child run) once a run's `RunContext.subagent_depth` reaches this cap, so
    # subagents cannot nest without bound (a child runs at parent depth + 1). A value of
    # `1` enables exactly one level. Carries no secret (a bare integer).
    max_subagent_depth: int = 0
    # Opt-in per-root-run spawn count (spec 090). ``None`` counts nothing, so a
    # host that only sets ``max_subagent_depth`` is unchanged. A non-negative
    # integer is how many ``spawn_subagent`` children one root run may start,
    # including descendants. The next root run starts another count. ``0``
    # denies every spawn. Not a checkpoint field.
    max_subagent_fanout: int | None = None
    # Opt-in background tasks (spec 048; ADR 0002): the per-run count cap. Off by
    # default (`0` → NO background-task tools registered, byte-identical). When a host
    # sets it >= 1 (with `max_subagent_depth` >= 1 — the 043 depth cap a background
    # child run is subject to), the five background-task tools are registered and a run
    # may have up to this many concurrent tasks. A bare integer; carries no secret.
    max_background_tasks: int = 0
    # Opt-in agent scheduling (spec 049): the per-run schedule count cap. Off by default
    # (`0` → NO scheduling tools registered, byte-identical). When a host sets it >= 1
    # (with `max_subagent_depth` >= 1, the depth cap a scheduled child obeys), the four
    # scheduling tools are registered and a run may have up to this many active
    # schedules. A bare integer; carries no secret.
    max_schedules: int = 0
    # Opt-in agent-to-agent messaging & swarm (spec 050; ADR 0003): the per-run team
    # cap. Off by default (`0` → NO swarm tools registered, byte-identical). When a
    # host sets it >= 1 (with `max_subagent_depth` >= 1), the five swarm tools are
    # registered and a run may dispatch up to this many members. A bare integer.
    max_swarm_members: int = 0
    # The per-run message cap for spec 050 (the total in-run agent-to-agent messages). A
    # bare integer; carries no secret.
    max_swarm_messages: int = 0
    # Opt-in worktree isolation (spec 051): the per-run managed-worktree cap. Off by
    # default (`0` → NO worktree tools registered, byte-identical). When a host sets it
    # >= 1, the three worktree tools are registered and a run may create up to this many
    # isolated git worktrees under a managed area of the working scope. A bare integer;
    # carries no secret.
    max_worktrees: int = 0
    # Opt-in USD budget caps (spec 055; G22 Phase B; ADR 0005): per-message +
    # per-session USD caps enforced INSIDE the Agent Loop turn cycle (TokenUsage). All
    # None (default) → no cost accounting, no enforcement, byte-identical. Enforcement
    # also requires `pricing_table` + `model_id` (the host supplies both; the model
    # boundary exposes no model id). When a cap is crossed the run terminates with a new
    # `budget-exceeded` TerminationReason (additive, no SCHEMA_VERSION bump). Decimal
    # money; carries no secret.
    per_message_usd: Decimal | None = None
    per_session_usd: Decimal | None = None
    # The host-supplied 053 pricing table + model-id used to price token usage for the
    # caps above. Both None by default → the caps are inert (no enforcement).
    pricing_table: PricingTable | None = None
    model_id: str | None = None
    # Opt-in per-user-monthly USD cap (spec 063; G22 Phase C; ADR 0010): a host-supplied
    # durable `usd_ledger` + the monthly cap. Both None (default) → no monthly
    # enforcement, byte-identical. Also requires `pricing_table` + `model_id` (the cost
    # source). Reuses the `budget-exceeded` reason (no SCHEMA_VERSION bump). Decimal
    # money; the ledger/DSN carries no secret in this config object.
    per_user_monthly_usd: Decimal | None = None
    usd_ledger: UsdLedger | None = None
    # Opt-in pre-turn predictive cost guard (spec 068; ADR 0014): None by
    # default. When set, this host-owned max-output token estimate is combined
    # with assembled request-token estimation before the model call. It does not
    # alter provider generation limits. A bare non-negative integer; carries no
    # secret.
    pre_turn_max_output_tokens: int | None = None
    # Opt-in in-process platform fairness (spec 072; ADR 0013): None by default.
    # The host-supplied collaborator gates tenant admission and model-turn starts.
    # It carries no secret; tenant ids are existing opaque principal ids.
    platform_fairness: PlatformFairnessGate | None = None
    # Opt-in workspace tools (spec 095; ADR 0023): None by default → no tool is
    # registered and no rule installed, byte-identical. When set, assembly registers
    # the fixed workspace tool set, offered only to runs whose session was opened
    # with an explicitly bound folder, under fixed permission rules.
    workspace_tools: WorkspaceToolsConfig | None = None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> RuntimeConfig:
        """Build a config from a plain mapping (FR-011).

        Object-typed collaborators (``model``, tool handlers, adapters) pass
        through as objects; scalar/structured selections (storage root,
        approval sets, flags) are coerced. No file is read — the mapping is
        already in memory.
        """

        if "model" not in data or data["model"] is None:
            raise ConfigError("configuration mapping must provide a 'model'")
        return cls(
            model=data["model"],
            tools=tuple(_coerce_tool(item) for item in data.get("tools", ())),
            tool_adapters=tuple(data.get("tool_adapters", ())),
            approval=_coerce_approval(data.get("approval")),
            storage=_coerce_storage(data.get("storage")),
            memory=_coerce_memory(data.get("memory")),
            skills=_coerce_skills(data.get("skills")),
            capability_management=_coerce_capability_management(
                data.get("capability_management")
            ),
            observability=bool(data.get("observability", False)),
            allow_network=bool(data.get("allow_network", False)),
            plan_mode=bool(data.get("plan_mode", False)),
            permission_rules=_coerce_permission_rules(data.get("permission_rules")),
            permission_mode=data.get("permission_mode"),
            approval_model=data.get("approval_model"),
            approval_model_id=data.get("approval_model_id"),
            approval_facts=_coerce_facts(data.get("approval_facts", ())),
            browser_permission_modes=tuple(data.get("browser_permission_modes", ())),
            auto_compact_threshold=_coerce_threshold(
                data.get("auto_compact_threshold")
            ),
            compaction_summarizer=data.get("compaction_summarizer"),
            compaction_summarizer_id=data.get("compaction_summarizer_id"),
            max_subagent_depth=int(data.get("max_subagent_depth", 0)),
            max_subagent_fanout=_coerce_optional_non_negative_int(
                data.get("max_subagent_fanout"),
                field="max_subagent_fanout",
            ),
            max_background_tasks=int(data.get("max_background_tasks", 0)),
            max_schedules=int(data.get("max_schedules", 0)),
            max_swarm_members=int(data.get("max_swarm_members", 0)),
            max_swarm_messages=int(data.get("max_swarm_messages", 0)),
            max_worktrees=int(data.get("max_worktrees", 0)),
            per_message_usd=_coerce_usd(data.get("per_message_usd")),
            per_session_usd=_coerce_usd(data.get("per_session_usd")),
            pricing_table=data.get("pricing_table"),
            model_id=data.get("model_id"),
            per_user_monthly_usd=_coerce_usd(data.get("per_user_monthly_usd")),
            usd_ledger=data.get("usd_ledger"),
            pre_turn_max_output_tokens=_coerce_optional_non_negative_int(
                data.get("pre_turn_max_output_tokens"),
                field="pre_turn_max_output_tokens",
            ),
            platform_fairness=data.get("platform_fairness"),
            workspace_tools=_coerce_workspace_tools(data.get("workspace_tools")),
        )


def _coerce_workspace_tools(value: Any) -> WorkspaceToolsConfig | None:
    """``None`` stays unset; an instance passes through; a mapping turns the tools
    on and may hold ``file_change_grant`` (ADR 0031 D8), a bool. Anything else is
    refused: the setting carries no selection of tools."""

    if value is None or isinstance(value, WorkspaceToolsConfig):
        return value
    if not isinstance(value, Mapping) or set(value) - {"file_change_grant"}:
        raise ConfigError(
            "workspace_tools takes a mapping that is empty or holds only "
            "file_change_grant"
        )
    config = WorkspaceToolsConfig(**value)
    _require_grant_flag(config)
    return config


def _require_grant_flag(config: WorkspaceToolsConfig) -> None:
    # Nothing holds a caller to the declared type, and any text ("no" as well) would
    # count as a yes.
    if not isinstance(config.file_change_grant, bool):
        raise ConfigError("workspace_tools.file_change_grant must be True or False")


def _coerce_usd(value: Any) -> Decimal | None:
    if value is None or isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _coerce_optional_non_negative_int(value: Any, *, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConfigError(f"{field} must be a non-negative integer")
    return value


def _coerce_tool(item: Any) -> ToolSpec:
    if isinstance(item, ToolSpec):
        return item
    descriptor, handler = item
    return ToolSpec(descriptor=descriptor, handler=handler)


def _coerce_approval(value: Any) -> ApprovalPolicy | None:
    if value is None or isinstance(value, ApprovalPolicy):
        return value
    return ApprovalPolicy(
        allow=frozenset(value.get("allow", ())),
        deny=frozenset(value.get("deny", ())),
        ask=frozenset(value.get("ask", ())),
        default=value.get("default", "allow"),
    )


def _coerce_storage(value: Any) -> StorageConfig | None:
    if value is None or isinstance(value, StorageConfig):
        return value
    if isinstance(value, str | Path):
        return StorageConfig(root=Path(value))
    return StorageConfig(
        root=Path(value["root"]),
        artifact_threshold_bytes=value.get("artifact_threshold_bytes"),
        replacement_budget_bytes=value.get("replacement_budget_bytes"),
        checkpoint_backend=value.get("checkpoint_backend", "file"),
        authority=value.get("authority"),
    )


def _coerce_memory(value: Any) -> MemoryConfig | None:
    if value is None or isinstance(value, MemoryConfig):
        return value
    if isinstance(value, str | Path):
        return MemoryConfig(source=Path(value))
    return MemoryConfig(source=Path(value["source"]))


def _coerce_skills(value: Any) -> SkillsConfig | None:
    if value is None or isinstance(value, SkillsConfig):
        return value
    sources = value["sources"] if isinstance(value, Mapping) else value
    return SkillsConfig(sources=tuple(Path(p) for p in sources))


def _coerce_capability_management(
    value: Any,
) -> CapabilityManagementConfig | None:
    if value is None or isinstance(value, CapabilityManagementConfig):
        return value
    if not isinstance(value, Mapping):
        raise ConfigError("capability_management must be a mapping")
    return CapabilityManagementConfig(
        mutations_enabled=bool(value.get("mutations_enabled", False)),
        runtime_activation_enabled=bool(value.get("runtime_activation_enabled", False)),
        mcp_endpoint_policy=value.get("mcp_endpoint_policy"),
        schedule_runner=value.get("schedule_runner"),
        allowed_context_provider=value.get("allowed_context_provider"),
        # 084 — these must pass through like the collaborators above. Dropping them
        # here fails *closed* (every interactive server reports needs_authorization),
        # which is safe but silent: a host that supplied a handler would see it
        # discarded with no signal, and would have no way to tell that apart from a
        # server genuinely awaiting a person.
        mcp_authorization_handler=value.get("mcp_authorization_handler"),
        mcp_token_store=value.get("mcp_token_store"),
    )


def _coerce_permission_rules(value: Any) -> PermissionRuleSet | None:
    """Coerce the declarative permission rules (spec 039): a ``PermissionRuleSet``
    passes through; a mapping ``{"rules": [{tool, match?, decision}, ...], "default":
    ...}`` is built into one; ``None`` stays ``None`` (no DSL policy)."""

    if value is None or isinstance(value, PermissionRuleSet):
        return value
    rules = tuple(
        rule if isinstance(rule, PermissionRuleSpec) else PermissionRuleSpec(**rule)
        for rule in value.get("rules", ())
    )
    return PermissionRuleSet(rules=rules, default=value.get("default", "allow"))


def _coerce_facts(value: Any) -> tuple[str, ...]:
    # A bare string would silently become one fact per letter.
    if isinstance(value, str):
        raise ConfigError("approval_facts must be a list of sentences")
    return tuple(value)


def _coerce_threshold(value: Any) -> float | None:
    """Coerce the auto-compaction threshold (spec 041): ``None`` stays ``None``;
    anything else becomes a ``float`` (range-checked later by ``validate_config``)."""

    if value is None:
        return None
    return float(value)


def _otel_available() -> bool:
    return importlib.util.find_spec("opentelemetry") is not None


def _observability_active() -> bool:
    """Whether the metadata-only overlay would actually attach — the same gate
    ``loopplane.observability.maybe_attach`` uses (the exporter endpoint env var
    plus the ``otel`` extra). Validating against this avoids accepting an
    ``observability=True`` that would silently produce no telemetry."""

    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return False
    return _otel_available()


def collect_tool_names(config: RuntimeConfig) -> list[str]:
    """Every tool name a config will register, before the gateway is built."""

    names: list[str] = [spec.descriptor.name for spec in config.tools]
    for adapter in config.tool_adapters:
        names.extend(descriptor.name for descriptor in adapter.describe())
    return names


def validate_config(config: RuntimeConfig) -> None:
    """Fail fast on an invalid, incomplete, or inconsistent config (FR-005).

    Raises :class:`ConfigError` before any runtime component is built. The
    skill-adapter tool names are not known here; duplicate detection covers the
    host-declared tools and adapters (skill names are validated by the loader).
    """

    if config.model is None:
        raise ConfigError("a model provider is required")
    if config.storage is not None and config.storage.authority is not None:
        if config.storage.checkpoint_backend != "sqlite":
            raise ConfigError(
                "storage authority requires the sqlite checkpoint backend"
            )
        if not callable(getattr(config.storage.authority, "acquire", None)):
            raise ConfigError("storage authority must provide acquire()")
    if config.platform_fairness is not None:
        for name in ("admit", "model_turn"):
            if not callable(getattr(config.platform_fairness, name, None)):
                raise ConfigError(
                    "platform_fairness must provide admit() and model_turn()"
                )

    capability_management = config.capability_management
    if capability_management is not None:
        endpoint_policy = capability_management.mcp_endpoint_policy
        if endpoint_policy is not None and not callable(endpoint_policy):
            raise ConfigError(
                "capability_management.mcp_endpoint_policy must be callable"
            )
        schedule_runner = capability_management.schedule_runner
        if schedule_runner is not None and not callable(
            getattr(schedule_runner, "run_now", None)
        ):
            raise ConfigError(
                "capability_management.schedule_runner must provide run_now()"
            )
        allowed_context_provider = capability_management.allowed_context_provider
        if allowed_context_provider is not None and not callable(
            allowed_context_provider
        ):
            raise ConfigError(
                "capability_management.allowed_context_provider must be callable"
            )
        # 084 — shape-check the two authorization seams like their siblings. A
        # malformed handler would otherwise surface as "needs authorization" on
        # every interactive server, which reads as a user problem rather than a
        # configuration one.
        authorization_handler = capability_management.mcp_authorization_handler
        if authorization_handler is not None and not all(
            callable(getattr(authorization_handler, name, None))
            for name in ("redirect_uri", "present", "await_result")
        ):
            raise ConfigError(
                "capability_management.mcp_authorization_handler must provide "
                "redirect_uri(), present() and await_result()"
            )
        token_store = capability_management.mcp_token_store
        if token_store is not None and not all(
            callable(getattr(token_store, name, None))
            for name in ("load", "save", "discard")
        ):
            raise ConfigError(
                "capability_management.mcp_token_store must provide "
                "load(), save() and discard()"
            )

    names = collect_tool_names(config)
    seen: set[str] = set()
    duplicates: set[str] = set()
    for name in names:
        if name in seen:
            duplicates.add(name)
        seen.add(name)
    if duplicates:
        raise ConfigError(f"duplicate tool names: {sorted(duplicates)}")

    if config.approval is not None:
        referenced = config.approval.allow | config.approval.deny | config.approval.ask
        unknown = referenced - set(names)
        if unknown:
            raise ConfigError(
                f"approval policy references unregistered tools: {sorted(unknown)}"
            )

    if config.observability and not _observability_active():
        raise ConfigError(
            "observability is enabled but the telemetry overlay would not "
            "activate: install the 'otel' extra and set "
            "OTEL_EXPORTER_OTLP_ENDPOINT"
        )

    threshold = config.auto_compact_threshold
    if threshold is not None and not (math.isfinite(threshold) and 0 < threshold <= 1):
        raise ConfigError("auto_compact_threshold must be a number in (0, 1]")

    if config.max_subagent_depth < 0:
        raise ConfigError("max_subagent_depth must be a non-negative integer")

    fanout = config.max_subagent_fanout
    if fanout is not None and (
        isinstance(fanout, bool) or not isinstance(fanout, int) or fanout < 0
    ):
        raise ConfigError("max_subagent_fanout must be a non-negative integer")

    if config.max_background_tasks < 0:
        raise ConfigError("max_background_tasks must be a non-negative integer")

    if config.max_schedules < 0:
        raise ConfigError("max_schedules must be a non-negative integer")

    if config.max_swarm_members < 0:
        raise ConfigError("max_swarm_members must be a non-negative integer")

    if config.max_swarm_messages < 0:
        raise ConfigError("max_swarm_messages must be a non-negative integer")

    if config.max_worktrees < 0:
        raise ConfigError("max_worktrees must be a non-negative integer")

    if config.permission_mode is not None:
        if config.permission_mode not in PERMISSION_MODES:
            raise ConfigError(
                f"unknown permission_mode {config.permission_mode!r}; "
                f"expected one of {list(PERMISSION_MODES)}"
            )
        # acceptEdits / bypassPermissions are standalone presets — combining them with
        # hand-authored permission_rules is ambiguous; dontAsk/plan may combine.
        if (
            config.permission_mode in ("acceptEdits", "bypassPermissions")
            and config.permission_rules is not None
        ):
            raise ConfigError(
                f"permission_mode {config.permission_mode!r} cannot be combined with "
                "permission_rules; set one or the other"
            )

    if config.workspace_tools is not None:
        _validate_workspace_tools(config)

    _validate_approval_model(config)

    if (
        config.compaction_summarizer_id is not None
        and config.compaction_summarizer is None
    ):
        raise ConfigError("compaction_summarizer_id needs a compaction_summarizer")

    for _label, _cap in (
        ("per_message_usd", config.per_message_usd),
        ("per_session_usd", config.per_session_usd),
        ("per_user_monthly_usd", config.per_user_monthly_usd),
    ):
        if _cap is not None and _cap < 0:
            raise ConfigError(f"{_label} must be a non-negative USD amount")

    _coerce_optional_non_negative_int(
        config.pre_turn_max_output_tokens,
        field="pre_turn_max_output_tokens",
    )


def offers_auto_mode(config: RuntimeConfig) -> bool:
    """Whether a run of this host can be in ``permission_mode="auto"``."""

    return config.permission_mode == "auto" or (
        "auto" in config.browser_permission_modes and browser_modes_are_valid(config)
    )


def browser_modes_are_valid(config: RuntimeConfig) -> bool:
    """Whether browsers may pick from ``browser_permission_modes``. One duplicate,
    unknown or bypassing entry makes the whole selection unavailable (spec 077)."""

    modes = config.browser_permission_modes
    return len(set(modes)) == len(modes) and all(
        mode in PERMISSION_MODES and mode != "bypassPermissions" for mode in modes
    )


def _validate_approval_model(config: RuntimeConfig) -> None:
    """ADR 0032 D6: the mode and the model need each other."""

    if config.approval_model is None:
        if "auto" in (config.permission_mode, *config.browser_permission_modes):
            raise ConfigError("permission mode 'auto' needs an approval_model")
        if config.approval_model_id is not None or config.approval_facts:
            raise ConfigError(
                "approval_model_id and approval_facts need an approval_model"
            )
    elif not offers_auto_mode(config):
        raise ConfigError(
            "approval_model needs permission_mode 'auto', or 'auto' in "
            "browser_permission_modes without a duplicate, unknown or bypassing entry"
        )
    if not isinstance(config.approval_facts, tuple) or not all(
        isinstance(fact, str) and fact.strip() for fact in config.approval_facts
    ):
        raise ConfigError("approval_facts must be a tuple of non-empty sentences")


def _validate_workspace_tools(config: RuntimeConfig) -> None:
    """095 (ADR 0023 D5): the workspace tool rules are fixed. Host rules, a named
    or per-run permission mode, or plan mode would compete with them or leave
    write and edit unusable; a child host would inherit the setting with no
    settled rule set; and a host tool may not take one of the seven names. Each
    refusal is a fixed sentence naming only config fields and tool names."""

    if not isinstance(config.workspace_tools, WorkspaceToolsConfig):
        raise ConfigError("workspace_tools must be a WorkspaceToolsConfig or None")
    _require_grant_flag(config.workspace_tools)
    if config.permission_rules is not None:
        raise ConfigError(
            "workspace_tools cannot be combined with permission_rules; "
            "its permission rules are fixed"
        )
    # Every named mode is refused: acceptEdits and bypassPermissions relax the
    # fixed rules, plan leaves write and edit unusable (exit_plan_mode is not in
    # the set), dontAsk would be inert next to them, and auto would let a model
    # answer in place of the person. Only the default passes.
    if config.permission_mode is not None:
        raise ConfigError("workspace_tools cannot be combined with permission_mode")
    if config.plan_mode:
        raise ConfigError("workspace_tools cannot be combined with plan_mode")
    if config.browser_permission_modes:
        raise ConfigError(
            "workspace_tools cannot be combined with browser_permission_modes"
        )
    for label, cap in (
        ("max_subagent_depth", config.max_subagent_depth),
        ("max_background_tasks", config.max_background_tasks),
        ("max_schedules", config.max_schedules),
        ("max_swarm_members", config.max_swarm_members),
    ):
        if cap > 0:
            raise ConfigError(
                f"workspace_tools cannot be combined with {label} above zero"
            )
    clashes = sorted(set(collect_tool_names(config)) & _WORKSPACE_TOOL_NAMES)
    if clashes:
        raise ConfigError(
            f"workspace_tools registers {clashes} itself; remove them from "
            "tools and tool_adapters"
        )


def approval_effects(
    config: RuntimeConfig, tool_names: Sequence[str]
) -> list[tuple[str, RuleEffect | None]]:
    """Resolve each registered tool to allow / deny / ask (``None`` = ask).

    Used by the Reference Runner to translate an :class:`ApprovalPolicy` into
    Phase-1 permission rules; ``None`` means "no rule" so the Human Approval
    boundary escalates that tool to the reviewer.
    """

    policy = config.approval or ApprovalPolicy()
    effects: list[tuple[str, RuleEffect | None]] = []
    for name in tool_names:
        effect: RuleEffect | None
        if name in policy.deny:
            effect = "deny"
        elif name in policy.ask:
            effect = None
        elif name in policy.allow:
            effect = "allow"
        elif policy.default == "deny":
            effect = "deny"
        elif policy.default == "ask":
            effect = None
        else:
            effect = "allow"
        effects.append((name, effect))
    return effects

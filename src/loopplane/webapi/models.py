"""Public-safe request/response models for the web/API host (011).

Run results and history are metadata-only: history is projected to
``{role, block_count}`` — never the raw ``ContentBlock`` text or tool I/O (FR-016,
NFR-006). Some answers do carry content, to the owner only: artifacts, search
snippets and ``SessionMessagesView`` (ADR 0029 D1), which leaves out media bytes
and provider signatures.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from loopplane.host import (
    MessageDocument,
    MessageImage,
    MessageText,
    MessageToolCall,
    MessageToolResult,
    RunOutcome,
    SessionMessage,
    SessionRunEnd,
)
from loopplane.host.agent_controls import (
    AcceptedRunPosture,
    AgentControlProjection,
)
from loopplane.host.capabilities import (
    CapabilityAction,
    CapabilityOperationResult,
    CapabilityScope,
    CapabilitySettingsStatus,
    ManagedMcpConfiguration,
    ManagedMemoryDetail,
    ManagedMemoryEntry,
    ManagedSchedule,
    ManagedSkill,
    ManagedSkillDetail,
    ModelDefault,
    SessionContextBinding,
    WorkspaceContext,
)
from loopplane.host.inspect import (
    McpServerInfo,
    MemoryEntryInfo,
    SkillInfo,
    ToolInfo,
)
from loopplane.webapi.multimodal import is_upload_handoff


class _SummaryLike(Protocol):
    """The public-safe shape read from a host ``SessionSummary`` — declared
    structurally so the layer reads it without importing a runtime-internal
    module (boundary discipline)."""

    @property
    def session_id(self) -> str: ...

    @property
    def label(self) -> str | None: ...

    @property
    def created_at(self) -> datetime: ...

    @property
    def last_active_at(self) -> datetime: ...


# --- requests ----------------------------------------------------------------


class _CapabilityMutationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScheduleWriteRequest(_CapabilityMutationRequest):
    name: str = Field(min_length=1)
    description: str = ""
    trigger: str = Field(min_length=1)
    instruction: str = ""
    enabled: bool = True

    @field_validator("name", "trigger")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("value must not be blank")
        return trimmed


class ModelDefaultWriteRequest(_CapabilityMutationRequest):
    model_id: str = Field(min_length=1)

    @field_validator("model_id")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("model_id must not be blank")
        return trimmed


class UploadRef(BaseModel):
    """A reference to an uploaded file a turn carries (036). Each is resolved
    through the per-principal ``UploadStore`` (028); an image upload is assembled
    into an ``ImageBlock`` on the user message, a non-image stays
    ``read_upload``-readable."""

    reference: str = Field(min_length=1)


class RunRequest(BaseModel):
    prompt: str = Field(min_length=1)
    model: str | None = (
        None  # 028 — optional model id; routed to the chosen host (one per run)
    )
    uploads: list[
        UploadRef
    ] = []  # 036 — optional upload refs; image uploads become leading ImageBlocks
    # 045 — optional JSON schema constraining the response (structured output);
    # rejected upfront if the selected model does not support it.
    output_schema: dict[str, object] | None = None
    # 077: optional, host-validated, one-run metadata. Omission preserves the
    # pre-existing request exactly; validation/rejection happens at the host seam.
    permission_mode: str | None = None


class RenameRequest(BaseModel):
    """A session rename (030): a non-blank title (trimmed)."""

    title: str = Field(min_length=1)

    @field_validator("title")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("title must not be blank")
        return trimmed


class ForkSessionRequest(BaseModel):
    sequence: int = Field(ge=0)
    title: str | None = None
    model: str | None = None

    @field_validator("title")
    @classmethod
    def _trim_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None


class BulkDeleteRequest(BaseModel):
    session_ids: list[str] = Field(min_length=1)
    confirm: bool

    @field_validator("confirm")
    @classmethod
    def _confirmed(cls, value: bool) -> bool:
        if not value:
            raise ValueError("confirm must be true")
        return value


class SessionAnswer(BaseModel):
    allow: bool
    scope: Literal["once", "session"] = "once"
    reason: str | None = None


class QuestionAnswer(BaseModel):
    answers: list[str]


class LiveTicketView(BaseModel):
    ticket: str
    session_id: str
    expires_at: datetime
    issued_at: datetime
    capabilities: list[str]


class LiveClientMessage(BaseModel):
    type: Literal["submit", "abort", "approval_decision", "question_answer", "ack"]
    client_message_id: str | None = None
    sequence: int | None = None
    payload: dict[str, object] = Field(default_factory=dict)


# --- responses (metadata-only) -----------------------------------------------


class HistoryEntryView(BaseModel):
    """A history entry projected to metadata only — a role and a block count,
    never the block content (FR-016)."""

    role: str
    block_count: int


class MessageTextView(BaseModel):
    kind: Literal["text"] = "text"
    text: str


class MessageImageView(BaseModel):
    kind: Literal["image"] = "image"
    format: str


class MessageDocumentView(BaseModel):
    kind: Literal["document"] = "document"
    format: str
    name: str | None


class AttachedFileView(BaseModel):
    """A file the person sent along that is not an image. The stored message names
    it only by a reference for the model, which is left out."""

    kind: Literal["attached-file"] = "attached-file"


class MessageToolCallView(BaseModel):
    kind: Literal["tool-call"] = "tool-call"
    call_id: str
    tool_name: str
    input: dict[str, object]


class MessageToolErrorView(BaseModel):
    category: str
    reason: str


class MessageToolResultView(BaseModel):
    kind: Literal["tool-result"] = "tool-result"
    call_id: str
    outcome: Literal["success", "failure"]
    outputs: list[MessageTextView | MessageImageView]
    error: MessageToolErrorView | None
    artifact_reference: str | None


MessageBlockView = (
    MessageTextView
    | MessageImageView
    | MessageDocumentView
    | AttachedFileView
    | MessageToolCallView
    | MessageToolResultView
)


def _output_view(
    output: MessageText | MessageImage,
) -> MessageTextView | MessageImageView:
    if isinstance(output, MessageText):
        return MessageTextView(text=output.text)
    return MessageImageView(format=output.format)


def _block_view(
    block: MessageText
    | MessageImage
    | MessageDocument
    | MessageToolCall
    | MessageToolResult,
) -> MessageBlockView:
    if isinstance(block, MessageDocument):
        return MessageDocumentView(format=block.format, name=block.name)
    if isinstance(block, MessageToolCall):
        return MessageToolCallView(
            call_id=block.call_id, tool_name=block.tool_name, input=block.input
        )
    if isinstance(block, MessageToolResult):
        error = block.error
        return MessageToolResultView(
            call_id=block.call_id,
            outcome=block.outcome,
            outputs=[_output_view(output) for output in block.outputs],
            error=(
                None
                if error is None
                else MessageToolErrorView(category=error.category, reason=error.reason)
            ),
            artifact_reference=block.artifact_reference,
        )
    return _output_view(block)


class SessionMessageView(BaseModel):
    position: int
    recorded_at: datetime
    role: Literal["user", "assistant", "tool"]
    blocks: list[MessageBlockView]

    @classmethod
    def from_message(cls, message: SessionMessage) -> SessionMessageView:
        blocks = [_block_view(block) for block in message.blocks]
        if message.role == "user":
            # The person's words come after the references, so the last block is
            # never read as one. The limit: a ``user_prompt_submit`` hook adds its
            # text after the words, so there typed text that is exactly such a
            # reference is named as a file.
            blocks[:-1] = [
                AttachedFileView()
                if isinstance(block, MessageTextView) and is_upload_handoff(block.text)
                else block
                for block in blocks[:-1]
            ]
        return cls(
            position=message.position,
            recorded_at=message.recorded_at,
            role=message.role,
            blocks=blocks,
        )


class SessionRunEndView(BaseModel):
    position: int
    recorded_at: datetime
    ended: str
    turns_taken: int

    @classmethod
    def from_end(cls, end: SessionRunEnd) -> SessionRunEndView:
        return cls(
            position=end.position,
            recorded_at=end.recorded_at,
            ended=end.termination_reason,
            turns_taken=end.turns_taken,
        )


class SessionMessagesView(BaseModel):
    """What was said in one conversation, for its owner (ADR 0029 D1)."""

    open: bool
    running: bool
    stored: bool
    items: list[SessionMessageView | SessionRunEndView]

    @classmethod
    def of(
        cls,
        items: tuple[SessionMessage | SessionRunEnd, ...] | None,
        *,
        is_open: bool,
        running: bool,
    ) -> SessionMessagesView:
        return cls(
            open=is_open,
            running=running,
            stored=items is not None,
            items=[
                SessionMessageView.from_message(item)
                if isinstance(item, SessionMessage)
                else SessionRunEndView.from_end(item)
                for item in items or ()
            ],
        )


class SessionCostView(BaseModel):
    """A session's accumulated USD (064 cost surfacing). ``usd_spent`` is the exact
    Decimal string-encoded, or ``None`` ("not tracked") when no budget is configured."""

    session_id: str
    usd_spent: str | None

    @classmethod
    def of(cls, session_id: str, spent: Decimal | None) -> SessionCostView:
        return cls(
            session_id=session_id, usd_spent=None if spent is None else str(spent)
        )


class MonthlyCostView(BaseModel):
    """A principal's current-month accumulated USD (064). ``usd_spent`` is the exact
    Decimal string-encoded, or ``None`` ("not tracked") when no ledger is configured."""

    principal_id: str
    month: str
    usd_spent: str | None

    @classmethod
    def of(
        cls, principal_id: str, month: str, spent: Decimal | None
    ) -> MonthlyCostView:
        return cls(
            principal_id=principal_id,
            month=month,
            usd_spent=None if spent is None else str(spent),
        )


class PermissionModeOptionView(BaseModel):
    id: str
    kind: Literal["standard", "plan"]
    summary: str


class AcceptedRunPostureView(BaseModel):
    mode: str
    state: Literal["active", "settled"]
    plan_active: bool


class PermissionPostureView(BaseModel):
    default_mode: str | None
    selectable_modes: list[PermissionModeOptionView]
    selection_scope: Literal["run"]
    rules_configured: bool
    rule_default: Literal["allow", "ask", "deny"] | None
    rule_decisions: list[Literal["allow", "ask", "deny"]]
    plan_entry_available: bool
    plan_exit_requires_approval: bool
    active_run: AcceptedRunPostureView | None
    last_accepted_run: AcceptedRunPostureView | None


class BudgetGuardPostureView(BaseModel):
    tracking: Literal["available", "unavailable", "unknown"]
    pricing: Literal["priced", "partially_unpriced", "unpriced", "unknown"]
    message_guard: Literal["enabled", "disabled", "unknown"]
    session_guard: Literal["disabled", "within", "near", "exceeded", "unknown"]
    monthly_guard: Literal["disabled", "within", "near", "exceeded", "unknown"]
    pre_turn_guard: Literal["enabled", "disabled", "unknown"]


def _accepted_run_posture_data(
    value: AcceptedRunPosture | None,
) -> dict[str, object] | None:
    if value is None:
        return None
    return {
        "mode": value.mode,
        "state": value.state,
        "plan_active": value.plan_active,
    }


class AgentControlProjectionView(BaseModel):
    """Public-safe owner-scoped 077 response; contains no raw policy/config data."""

    session_id: str
    permission: PermissionPostureView
    budget: BudgetGuardPostureView
    actions: list[str]

    @classmethod
    def from_projection(
        cls, projection: AgentControlProjection
    ) -> AgentControlProjectionView:
        return cls.model_validate(
            {
                "session_id": projection.session_id,
                "permission": {
                    "default_mode": projection.permission.default_mode,
                    "selectable_modes": [
                        {"id": item.id, "kind": item.kind, "summary": item.summary}
                        for item in projection.permission.selectable_modes
                    ],
                    "selection_scope": projection.permission.selection_scope,
                    "rules_configured": projection.permission.rules_configured,
                    "rule_default": projection.permission.rule_default,
                    "rule_decisions": list(projection.permission.rule_decisions),
                    "plan_entry_available": projection.permission.plan_entry_available,
                    "plan_exit_requires_approval": (
                        projection.permission.plan_exit_requires_approval
                    ),
                    "active_run": _accepted_run_posture_data(
                        projection.permission.active_run
                    ),
                    "last_accepted_run": _accepted_run_posture_data(
                        projection.permission.last_accepted_run
                    ),
                },
                "budget": {
                    "tracking": projection.budget.tracking,
                    "pricing": projection.budget.pricing,
                    "message_guard": projection.budget.message_guard,
                    "session_guard": projection.budget.session_guard,
                    "monthly_guard": projection.budget.monthly_guard,
                    "pre_turn_guard": projection.budget.pre_turn_guard,
                },
                "actions": list(projection.actions),
            }
        )


class RunResult(BaseModel):
    session_id: str
    termination_reason: str
    turns_taken: int
    history: list[HistoryEntryView]
    consumer_failures: list[str]

    @classmethod
    def from_outcome(cls, outcome: RunOutcome) -> RunResult:
        return cls(
            session_id=outcome.session_id,
            termination_reason=outcome.termination_reason,
            turns_taken=outcome.turns_taken,
            history=[
                HistoryEntryView(role=entry.role, block_count=len(entry.blocks))
                for entry in outcome.history
            ],
            consumer_failures=list(outcome.consumer_failures),
        )


class SessionSummaryView(BaseModel):
    session_id: str
    label: str | None
    last_active_at: datetime
    created_at: datetime
    model: str | None = None
    starred: bool = False
    forked_from_session_id: str | None = None
    forked_from_sequence: int | None = None
    context_id: str | None = None
    context_name: str | None = None
    context_workspace_label: str | None = None
    context_status: str | None = None
    search_snippet: str | None = None

    @classmethod
    def from_summary(cls, summary: _SummaryLike) -> SessionSummaryView:
        return cls(
            session_id=summary.session_id,
            label=summary.label,
            last_active_at=summary.last_active_at,
            created_at=summary.created_at,
            model=getattr(summary, "model", None),
            starred=getattr(summary, "starred", False),
            forked_from_session_id=getattr(summary, "forked_from_session_id", None),
            forked_from_sequence=getattr(summary, "forked_from_sequence", None),
            context_id=getattr(summary, "context_id", None),
            context_name=getattr(summary, "context_name", None),
            context_workspace_label=getattr(summary, "context_workspace_label", None),
            context_status=getattr(summary, "context_status", None),
            search_snippet=getattr(summary, "search_snippet", None),
        )


class OpenedSession(BaseModel):
    session_id: str


class ReopenedSession(BaseModel):
    """An old conversation that takes messages again (ADR 0029 D2). ``model`` is the
    catalog name in use, which can differ from the one it had; ``None`` is the
    server's own model, which has no name there."""

    session_id: str
    model: str | None


class BulkDeleteResult(BaseModel):
    deleted: list[str]


class Resolved(BaseModel):
    resolved: bool


class ArtifactContent(BaseModel):
    reference: str
    content: str


class ErrorResponse(BaseModel):
    """The one public-safe error envelope: a fixed ``detail`` string, never a
    stack trace, internal name, path, secret, or the supplied credential."""

    detail: str


# --- 027: read-only inspection views (metadata-only) -------------------------


class SkillView(BaseModel):
    name: str
    description: str
    autonomous: bool
    approval_required: bool
    source: str

    @classmethod
    def from_info(cls, info: SkillInfo) -> SkillView:
        return cls(
            name=info.name,
            description=info.description,
            autonomous=info.autonomous,
            approval_required=info.approval_required,
            source=info.source,
        )


class SkillsResponse(BaseModel):
    skills: list[SkillView]
    problems: list[str]


class ToolView(BaseModel):
    name: str
    description: str
    read_only: bool
    source: str

    @classmethod
    def from_info(cls, info: ToolInfo) -> ToolView:
        return cls(
            name=info.name,
            description=info.description,
            read_only=info.read_only,
            source=info.source,
        )


class McpServerView(BaseModel):
    name: str
    tools: list[str]

    @classmethod
    def from_info(cls, info: McpServerInfo) -> McpServerView:
        return cls(name=info.name, tools=list(info.tools))


class MemoryEntryView(BaseModel):
    type: str
    name: str
    description: str
    snippet: str

    @classmethod
    def from_info(cls, info: MemoryEntryInfo) -> MemoryEntryView:
        return cls(
            type=info.type,
            name=info.name,
            description=info.description,
            snippet=info.snippet,
        )


# --- 075: capability management views ----------------------------------------


class ManagedMemoryView(BaseModel):
    id: str
    name: str
    kind: str
    description: str
    snippet: str
    status: str
    updated_at: datetime | None = None
    scope: CapabilityScope
    actions: list[CapabilityAction]
    problem: str | None = None

    @classmethod
    def from_entry(cls, entry: ManagedMemoryEntry) -> ManagedMemoryView:
        return cls(**entry.__dict__)


class ManagedSkillView(BaseModel):
    id: str
    name: str
    description: str
    source: str
    status: str
    problem: str | None = None
    updated_at: datetime | None = None
    scope: CapabilityScope
    actions: list[CapabilityAction]

    @classmethod
    def from_skill(cls, skill: ManagedSkill) -> ManagedSkillView:
        return cls(**skill.__dict__)


class ManagedMcpConfigurationView(BaseModel):
    id: str
    name: str
    status: str
    tool_count: int
    transport: Literal["http", "sse", "websocket"] | None = None
    url: str | None = None
    tools: list[str]
    problem: str | None = None
    updated_at: datetime | None = None
    scope: CapabilityScope
    actions: list[CapabilityAction]

    @classmethod
    def from_config(
        cls, config: ManagedMcpConfiguration
    ) -> ManagedMcpConfigurationView:
        return cls(
            id=config.id,
            name=config.name,
            status=config.status,
            tool_count=config.tool_count,
            transport=config.transport,
            url=config.url,
            tools=list(config.tools),
            problem=config.problem,
            updated_at=config.updated_at,
            scope=config.scope,
            actions=list(config.actions),
        )


class WorkspaceContextView(BaseModel):
    id: str
    name: str
    description: str
    workspace_label: str
    status: str
    updated_at: datetime | None = None
    scope: CapabilityScope
    actions: list[CapabilityAction]
    problem: str | None = None

    @classmethod
    def from_context(cls, context: WorkspaceContext) -> WorkspaceContextView:
        return cls(
            id=context.id,
            name=context.name,
            description=context.description,
            workspace_label=context.workspace_label,
            status=context.status,
            updated_at=context.updated_at,
            scope=context.scope,
            actions=list(context.actions),
            problem=context.problem,
        )


class ManagedScheduleView(BaseModel):
    id: str
    name: str
    description: str
    trigger: str
    enabled: bool
    instruction: str
    status: str
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    problem: str | None = None
    updated_at: datetime | None = None
    scope: CapabilityScope
    actions: list[CapabilityAction]

    @classmethod
    def from_schedule(cls, schedule: ManagedSchedule) -> ManagedScheduleView:
        return cls(
            id=schedule.id,
            name=schedule.name,
            description=schedule.description,
            trigger=schedule.trigger,
            enabled=schedule.enabled,
            instruction=schedule.instruction,
            status=schedule.status,
            next_run_at=schedule.next_run_at,
            last_run_at=schedule.last_run_at,
            problem=schedule.problem,
            updated_at=schedule.updated_at,
            scope=schedule.scope,
            actions=list(schedule.actions),
        )


class ModelDefaultView(BaseModel):
    model_id: str | None
    label: str | None
    status: str
    updated_at: datetime | None = None
    scope: CapabilityScope
    actions: list[CapabilityAction]
    problem: str | None = None

    @classmethod
    def from_default(cls, default: ModelDefault) -> ModelDefaultView:
        return cls(**default.__dict__)


class CapabilitySettingsStatusView(BaseModel):
    storage_available: bool
    mutations_enabled: bool
    runtime_activation_enabled: bool
    mcp_endpoint_policy_available: bool
    schedule_runner_available: bool

    @classmethod
    def from_status(
        cls, status: CapabilitySettingsStatus
    ) -> CapabilitySettingsStatusView:
        return cls(**status.__dict__)


class CapabilityOperationResultView(BaseModel):
    ok: bool
    resource_id: str | None
    status: str
    message: str

    @classmethod
    def from_result(
        cls, result: CapabilityOperationResult
    ) -> CapabilityOperationResultView:
        return cls(**result.__dict__)


class ManagedMemoryDetailView(ManagedMemoryView):
    content: str

    @classmethod
    def from_detail(cls, entry: ManagedMemoryDetail) -> ManagedMemoryDetailView:
        return cls(**entry.__dict__)


class ManagedSkillDetailView(ManagedSkillView):
    instructions: str

    @classmethod
    def from_detail(cls, skill: ManagedSkillDetail) -> ManagedSkillDetailView:
        return cls(**skill.__dict__)


class MemoryMutationResponse(BaseModel):
    result: CapabilityOperationResultView
    entry: ManagedMemoryView | None = None


class SkillMutationResponse(BaseModel):
    result: CapabilityOperationResultView
    skill: ManagedSkillView | None = None


class ScheduleMutationResponse(BaseModel):
    result: CapabilityOperationResultView
    schedule: ManagedScheduleView | None = None


class ModelDefaultMutationResponse(BaseModel):
    result: CapabilityOperationResultView
    default: ModelDefaultView


class MemoryWriteRequest(_CapabilityMutationRequest):
    name: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    description: str = ""
    content: str

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("name must not be blank")
        return trimmed


class SkillWriteRequest(_CapabilityMutationRequest):
    name: str = Field(min_length=1)
    description: str = ""
    instructions: str = Field(min_length=1)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("name must not be blank")
        return trimmed


class SkillImportRequest(_CapabilityMutationRequest):
    definition: dict[str, object]


class McpConfigurationWriteRequest(_CapabilityMutationRequest):
    name: str = Field(min_length=1)
    transport: Literal["http", "sse", "stdio", "websocket"]
    url: str | None = None
    command: str | None = None
    args: list[str] = []

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("name must not be blank")
        return trimmed


class McpMutationResponse(BaseModel):
    result: CapabilityOperationResultView
    config: ManagedMcpConfigurationView | None = None


class WorkspaceContextWriteRequest(_CapabilityMutationRequest):
    name: str = Field(min_length=1)
    description: str = ""
    workspace_label: str = Field(min_length=1)

    @field_validator("name", "workspace_label")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("value must not be blank")
        return trimmed


class WorkspaceContextMutationResponse(BaseModel):
    result: CapabilityOperationResultView
    context: WorkspaceContextView | None = None


class SessionContextBindRequest(_CapabilityMutationRequest):
    context_id: str = Field(min_length=1)


class SessionContextView(BaseModel):
    session_id: str
    context_id: str
    name: str
    workspace_label: str
    status: str

    @classmethod
    def from_binding(cls, binding: SessionContextBinding) -> SessionContextView:
        return cls(
            session_id=binding.session_id,
            context_id=binding.context_id,
            name=binding.name,
            workspace_label=binding.workspace_label,
            status=binding.status,
        )


# --- 028: model catalog + uploads (metadata-only) ----------------------------


class ModelInfo(BaseModel):
    """An available model the host offers — metadata only, never an api key."""

    id: str
    label: str
    accepts_media: bool = False  # 036 — whether the model accepts image input
    # 045 — whether the model supports native structured output
    supports_structured_output: bool = False


class UploadResult(BaseModel):
    reference: str
    name: str


# --- 065: backend-semantic slash commands ------------------------------------


class CommandRequest(BaseModel):
    """A backend command to run (065): a leading-``/`` command line + an optional
    session to scope session commands (``/cost``, ``/compact``)."""

    command: str
    session_id: str | None = None


class CommandResultView(BaseModel):
    """A normalized, public-safe command result (065)."""

    kind: str
    text: str

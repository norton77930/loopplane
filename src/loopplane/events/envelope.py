"""The event envelope and the closed vocabulary (contracts/runtime-events.md;
FR-060–FR-062).

The only language the Agent Loop speaks to the outside world. One
vocabulary-wide schema version; evolution within a version is additive only
(research A4; FR-065).
"""

from __future__ import annotations

from typing import Annotated, Final, Literal, get_args

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from loopplane.errors import NormalizedError
from loopplane.model.boundary import ModelFailureCause, TokenUsage, TurnFinish
from loopplane.model.content import ContentBlock, OutputBlock

SCHEMA_VERSION: Final[int] = 1

RUNTIME_EVENT_TYPES: Final[tuple[str, ...]] = (
    "user-input",
    "assistant-output-increment",
    "assistant-reasoning-increment",
    "turn-completed",
    "tool-call-started",
    "tool-call-completed",
    "approval-requested",
    "approval-resolved",
    "question-asked",
    "question-answered",
    "replay-started",
    "replay-completed",
    "diagnostic",
    "run-terminated",
)


class _EventModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class _Envelope(_EventModel):
    schema_version: int = SCHEMA_VERSION
    session_id: str
    sequence: int
    occurred_at: AwareDatetime
    replay: bool = False


class UserInputPayload(_EventModel):
    blocks: list[ContentBlock]


class UserInputEvent(_Envelope):
    type: Literal["user-input"] = "user-input"
    payload: UserInputPayload


class AssistantOutputIncrementPayload(_EventModel):
    text: str
    turn_index: int


class AssistantOutputIncrementEvent(_Envelope):
    type: Literal["assistant-output-increment"] = "assistant-output-increment"
    payload: AssistantOutputIncrementPayload


class AssistantReasoningIncrementPayload(_EventModel):
    text: str
    turn_index: int


class AssistantReasoningIncrementEvent(_Envelope):
    type: Literal["assistant-reasoning-increment"] = "assistant-reasoning-increment"
    payload: AssistantReasoningIncrementPayload


class TurnCompletedPayload(_EventModel):
    turn_index: int
    stop_reason: str
    usage: TokenUsage


class TurnCompletedEvent(_Envelope):
    type: Literal["turn-completed"] = "turn-completed"
    payload: TurnCompletedPayload


class ToolCallStartedPayload(_EventModel):
    call_id: str
    tool_name: str
    input: dict[str, object]


class ToolCallStartedEvent(_Envelope):
    type: Literal["tool-call-started"] = "tool-call-started"
    payload: ToolCallStartedPayload


ToolDeniedBy = Literal["hook", "policy"]
"""What refused a call before it ran (ADR 0035): a before-tool hook, or the decide
stage without asking anyone. ``policy`` covers a permission rule, plan mode, network
access, a host's own policy, and a refusal remembered from earlier in the session.
"""


class ToolCallCompletedPayload(_EventModel):
    call_id: str
    outcome: Literal["success", "failure"]
    outputs: list[OutputBlock] = []
    artifact_reference: str | None = None
    error: NormalizedError | None = None
    duration_seconds: float
    # Set only with a ``policy-denial`` error. Null when something else refused the
    # call (an answer to an ask, a missing folder, a tool's own cap), in a replayed
    # event, and in one stored before the field existed.
    denied_by: ToolDeniedBy | None = None

    @field_validator("denied_by", mode="before")
    @classmethod
    def _known_refuser(cls, value: object) -> object:
        # As with ``cause`` on run-terminated: a value this version does not know
        # loads as none, so a newer writer's result is still read.
        return value if value in get_args(ToolDeniedBy) else None


class ToolCallCompletedEvent(_Envelope):
    type: Literal["tool-call-completed"] = "tool-call-completed"
    payload: ToolCallCompletedPayload


class ApprovalRequestedPayload(_EventModel):
    request_id: str
    call_id: str
    tool_name: str
    input_summary: str
    # The input that will run, set only when a before-tool hook changed the one on
    # tool-call-started (ADR 0024 D7); input_summary is built from the same input.
    effective_input: dict[str, object] | None = None
    # Only for a file change that a conversation may let through without asking (ADR
    # 0031 D7): whether a session-scoped yes gives that; false for a file that asks
    # every time.
    session_grant_offered: bool | None = None


class ApprovalRequestedEvent(_Envelope):
    type: Literal["approval-requested"] = "approval-requested"
    payload: ApprovalRequestedPayload


# Why the approval model allowed a call, or why it did not (ADR 0032 D7). The same
# list as ``loopplane.context.ApprovalReviewReason``.
ApprovalReviewReason = Literal[
    "requested",
    "low-risk",
    "not-requested",
    "destructive",
    "exposes-data",
    "unclear",
    "review-failed",
    "review-timed-out",
    "answer-unreadable",
    "input-too-large",
    "budget-used-up",
    "review-ended",
    "run-stopped",
]


class ApprovalResolvedPayload(_EventModel):
    request_id: str
    decision: Literal["allow", "deny"]
    scope: Literal["once", "session"]
    resolution_source: Literal[
        "reviewer", "rule", "session-memory", "disconnect", "model"
    ]
    # Whether file changes go through without asking after this answer (ADR 0031 D7);
    # null where the conversation cannot have that.
    file_changes_granted: bool | None = None
    # Set only for the source ``model`` (ADR 0032 D7), which has no
    # approval-requested event to tell the call: the call, and a reason from the
    # fixed list, never the model's own words.
    call_id: str | None = None
    review_reason: ApprovalReviewReason | None = None


class ApprovalResolvedEvent(_Envelope):
    type: Literal["approval-resolved"] = "approval-resolved"
    payload: ApprovalResolvedPayload


class Question(_EventModel):
    text: str
    options: list[str] = []


class QuestionAskedPayload(_EventModel):
    request_id: str
    questions: list[Question]


class QuestionAskedEvent(_Envelope):
    type: Literal["question-asked"] = "question-asked"
    payload: QuestionAskedPayload


class QuestionAnsweredPayload(_EventModel):
    request_id: str
    answers: list[str]


class QuestionAnsweredEvent(_Envelope):
    type: Literal["question-answered"] = "question-answered"
    payload: QuestionAnsweredPayload


class ReplayStartedPayload(_EventModel):
    count: int


class ReplayStartedEvent(_Envelope):
    type: Literal["replay-started"] = "replay-started"
    payload: ReplayStartedPayload


class ReplayCompletedPayload(_EventModel):
    count: int


class ReplayCompletedEvent(_Envelope):
    type: Literal["replay-completed"] = "replay-completed"
    payload: ReplayCompletedPayload


class DiagnosticPayload(_EventModel):
    severity: Literal["info", "warning", "error"]
    category: str
    message: str


class DiagnosticEvent(_Envelope):
    type: Literal["diagnostic"] = "diagnostic"
    payload: DiagnosticPayload


TerminationReason = Literal[
    "natural-completion",
    "turn-budget-exhausted",
    "cancelled",
    "unrecoverable-error",
    "budget-exceeded",
]


RunEndCause = Literal[ModelFailureCause, TurnFinish, "prompt-blocked"]
"""Why a run ended, when its reason does not say it (ADR 0026 D1). A closed list
of codes; never provider text.
"""


class RunTerminatedPayload(_EventModel):
    reason: TerminationReason
    turns_taken: int
    # Why the run ended, when the reason does not say it (ADR 0026 D1).
    cause: RunEndCause | None = None

    @field_validator("cause", mode="before")
    @classmethod
    def _known_cause(cls, value: object) -> object:
        # A code this version does not know loads as no cause, so a newer
        # writer's ending is still read; nothing but a listed code is carried.
        return value if value in get_args(RunEndCause) else None


class RunTerminatedEvent(_Envelope):
    type: Literal["run-terminated"] = "run-terminated"
    payload: RunTerminatedPayload


RuntimeEvent = Annotated[
    UserInputEvent
    | AssistantOutputIncrementEvent
    | AssistantReasoningIncrementEvent
    | TurnCompletedEvent
    | ToolCallStartedEvent
    | ToolCallCompletedEvent
    | ApprovalRequestedEvent
    | ApprovalResolvedEvent
    | QuestionAskedEvent
    | QuestionAnsweredEvent
    | ReplayStartedEvent
    | ReplayCompletedEvent
    | DiagnosticEvent
    | RunTerminatedEvent,
    Field(discriminator="type"),
]

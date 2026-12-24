"""What a stored conversation says, projected from its records (ADR 0029 D1).

The records are the source because no store keeps every event of a conversation.
The views are the host's own, like the turn audit: no stored record, no media
bytes and no provider signature can be reached from them.
"""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from loopplane.checkpoint.records import (
    AssistantMessageRecord,
    CheckpointRecord,
    TerminationRecord,
    ToolResultRecord,
    UserInputRecord,
)
from loopplane.model.content import (
    ContentBlock,
    DocumentBlock,
    ImageBlock,
    TextBlock,
    ToolCallBlock,
    ToolResultBlock,
)

MessageRole = Literal["user", "assistant", "tool"]


@dataclass(frozen=True, slots=True)
class MessageText:
    """A piece of text."""

    text: str
    kind: Literal["text"] = "text"


@dataclass(frozen=True, slots=True)
class MessageImage:
    """A picture, named by its format only."""

    format: str
    kind: Literal["image"] = "image"


@dataclass(frozen=True, slots=True)
class MessageDocument:
    """A document, named by its format and name only."""

    format: str
    name: str | None
    kind: Literal["document"] = "document"


@dataclass(frozen=True, slots=True)
class MessageToolCall:
    """A tool the model asked for, with a copy of what it asked."""

    call_id: str
    tool_name: str
    input: dict[str, object]
    kind: Literal["tool-call"] = "tool-call"


@dataclass(frozen=True, slots=True)
class MessageToolError:
    """Why a tool call failed, in its public-safe form."""

    category: str
    reason: str


@dataclass(frozen=True, slots=True)
class MessageToolResult:
    """What a tool call gave back; a large result is named by its artifact."""

    call_id: str
    outcome: Literal["success", "failure"]
    outputs: tuple[MessageText | MessageImage, ...]
    error: MessageToolError | None
    artifact_reference: str | None
    kind: Literal["tool-result"] = "tool-result"


MessageBlock = (
    MessageText | MessageImage | MessageDocument | MessageToolCall | MessageToolResult
)


@dataclass(frozen=True, slots=True)
class SessionMessage:
    """One stored message; ``position`` is the number of its record."""

    position: int
    recorded_at: datetime
    role: MessageRole
    blocks: tuple[MessageBlock, ...]


@dataclass(frozen=True, slots=True)
class SessionRunEnd:
    """How one run ended; ``position`` is the number of its record."""

    position: int
    recorded_at: datetime
    termination_reason: str
    turns_taken: int


def checkpoint_records_to_session_messages(
    records: Sequence[CheckpointRecord],
) -> tuple[SessionMessage | SessionRunEnd, ...]:
    """Return every message and run end of the records, in record order.

    Records that are neither (the session's own entry, replacement decisions)
    give no item.
    """

    items: list[SessionMessage | SessionRunEnd] = []
    for record in sorted(records, key=lambda item: item.sequence):
        if isinstance(record, UserInputRecord):
            items.append(_message(record, "user", record.payload.blocks))
        elif isinstance(record, AssistantMessageRecord):
            items.append(_message(record, "assistant", record.payload.blocks))
        elif isinstance(record, ToolResultRecord):
            items.append(_message(record, "tool", [record.payload.block]))
        elif isinstance(record, TerminationRecord):
            items.append(
                SessionRunEnd(
                    position=record.sequence,
                    recorded_at=record.recorded_at,
                    termination_reason=record.payload.reason,
                    turns_taken=record.payload.turns_taken,
                )
            )
    return tuple(items)


def _message(
    record: UserInputRecord | AssistantMessageRecord | ToolResultRecord,
    role: MessageRole,
    blocks: Sequence[ContentBlock],
) -> SessionMessage:
    views = (_block_view(block) for block in blocks)
    return SessionMessage(
        position=record.sequence,
        recorded_at=record.recorded_at,
        role=role,
        blocks=tuple(view for view in views if view is not None),
    )


def _block_view(block: ContentBlock) -> MessageBlock | None:
    # Built field by field, so a field added to a stored block stays out until
    # someone decides it may be read. Other kinds are left out.
    if isinstance(block, TextBlock):
        return MessageText(block.text)
    if isinstance(block, ImageBlock):
        return MessageImage(block.format)
    if isinstance(block, DocumentBlock):
        return MessageDocument(block.format, block.name)
    if isinstance(block, ToolCallBlock):
        return MessageToolCall(block.call_id, block.tool_name, deepcopy(block.input))
    if isinstance(block, ToolResultBlock):
        return _tool_result_view(block)
    return None


def _tool_result_view(block: ToolResultBlock) -> MessageToolResult:
    error = block.error
    return MessageToolResult(
        call_id=block.call_id,
        outcome=block.outcome,
        outputs=tuple(
            MessageText(output.text)
            if isinstance(output, TextBlock)
            else MessageImage(output.format)
            for output in block.outputs
        ),
        error=(
            None
            if error is None
            else MessageToolError(str(error.category), error.reason)
        ),
        artifact_reference=block.artifact_reference,
    )

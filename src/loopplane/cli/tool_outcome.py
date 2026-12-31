"""What a finished tool call says in the terminal beside its outcome (issue #42).

Every phrase is the CLI's own. A tool's error text can quote a path, a command's
output or a server's message, so it is only compared with the runtime's fixed
refusals here and never printed. Text that is not recognized gets the phrase of
its error category.
"""

from __future__ import annotations

import re
from typing import Literal

from loopplane.events.envelope import ToolCallCompletedPayload
from loopplane.model import TextBlock

type Refusal = Literal["reviewer", "disconnect", "model"]
"""Who did not let a call run, from ``approval-resolved``."""

_BY_REFUSAL: dict[str, str] = {
    "reviewer": "permission was not given",
    "disconnect": "nobody was there to allow it",
    "model": "the approval model did not allow it, and nobody was there to ask",
}

_BY_CATEGORY: dict[str, str] = {
    "unknown-tool": "there is no such tool",
    "validation": "the tool did not accept the input",
    "policy-denial": "a rule or a hook did not allow it",
    "timeout": "it took too long and was stopped",
    "execution": "the tool reported an error",
    "adapter-fault": "the tool's server or connection failed",
}

# The runtime's own fixed refusals. ``tests/integration/test_cli_tool_outcome.py``
# drives the real tools, so a reworded refusal shows up there.
_BY_REASON: dict[str, str] = {
    "path resolves outside the working scope": "the path is outside the working folder",
    "no reviewer available": "it needs permission, and nobody was there to give it",
    "This tool needs a workspace folder bound to the conversation.": (
        "it needs a folder bound to the conversation"
    ),
}
_CANCELLED = "cancelled before the tool finished"
_BY_REASON_START: dict[str, str] = {
    "stale write rejected: ": "the file was not read first, or changed since",
    "stale edit rejected: ": "the file was not read first, or changed since",
    "the tool arguments arrived incomplete": "the model's request was cut off",
}

# ``exit_plan_mode`` ends well either way: the model asked and got its answer.
_PLAN_NOT_APPROVED = "plan not approved; remaining in plan mode"

_EXIT_CODE = re.compile(r"command failed with exit code (-?[0-9]{1,10}): ")
_CUT = re.compile(
    r"\[output truncated: ([0-9]{1,15}) bytes exceeded "
    r"the ([0-9]{1,15})-byte result limit\]"
)
_FETCH_CUT = "\n\n[web_fetch response truncated]"

_SEARCH_TOOLS = ("web_search", "grep", "search_files", "glob_files")
_NOTHING_FOUND = re.compile(
    r"no (?:results for|matches for|files match)(?: (['\"]).*\1)?"
)


def was_cancelled(payload: ToolCallCompletedPayload) -> bool:
    """Whether a cancel stopped the call: it did not fail, it was not let finish."""

    return (
        payload.outcome == "failure"
        and payload.error is not None
        and payload.error.reason == _CANCELLED
    )


def plan_not_approved(
    payload: ToolCallCompletedPayload, *, tool_name: str | None
) -> bool:
    """Whether the person turned the submitted plan down (issue #55)."""

    if tool_name != "exit_plan_mode" or payload.outcome != "success":
        return False
    last = payload.outputs[-1] if payload.outputs else None
    return isinstance(last, TextBlock) and last.text == _PLAN_NOT_APPROVED


def found_nothing(payload: ToolCallCompletedPayload, *, tool_name: str | None) -> bool:
    """Whether a search ran well and found nothing (issue #42)."""

    if tool_name not in _SEARCH_TOOLS or payload.outcome != "success":
        return False
    only = payload.outputs[0] if len(payload.outputs) == 1 else None
    return isinstance(only, TextBlock) and bool(_NOTHING_FOUND.fullmatch(only.text))


def outcome_note(
    payload: ToolCallCompletedPayload,
    *,
    tool_name: str | None,
    refusal: Refusal | None,
) -> str | None:
    """Why the call failed, or that its output was cut; ``None`` when a success
    needs no note."""

    if payload.outcome == "failure":
        return _failure_note(payload, tool_name, refusal)
    if payload.artifact_reference is not None:
        return "output shortened for the model, the full output is stored"
    last = payload.outputs[-1] if payload.outputs else None
    if not isinstance(last, TextBlock):
        return None
    cut = _CUT.fullmatch(last.text)
    if cut is not None:
        total, limit = (int(number) for number in cut.groups())
        return f"output cut, the model got {limit:,} of {total:,} bytes"
    if tool_name == "web_fetch" and last.text.endswith(_FETCH_CUT):
        return "output cut, the page is longer than the limit"
    return None


def _failure_note(
    payload: ToolCallCompletedPayload,
    tool_name: str | None,
    refusal: Refusal | None,
) -> str | None:
    if refusal is not None:
        return _BY_REFUSAL[refusal]
    error = payload.error
    if error is None:
        return None
    if tool_name == "run_command":
        code = _EXIT_CODE.match(error.reason)
        if code is not None:
            return f"exit code {code.group(1)}"
    known = _BY_REASON.get(error.reason)
    if known is not None:
        return known
    for start, note in _BY_REASON_START.items():
        if error.reason.startswith(start):
            return note
    if error.reason == f"{tool_name} was denied earlier in this session":
        return "permission was refused earlier in this session"
    return _BY_CATEGORY.get(error.category)

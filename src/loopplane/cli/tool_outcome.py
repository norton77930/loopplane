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
    "policy-denial": "it was not allowed",
    "timeout": "it took too long and was stopped",
    "execution": "the tool reported an error",
    "adapter-fault": "the tool's server or connection failed",
}

# What refused the call, from the event. A hook writes its own reason, so its text is
# not looked at.
_BY_HOOK = "a hook did not allow it"
_BY_POLICY = "a policy of this app did not allow it"

# The runtime's own fixed denials, read only from a ``policy-denial``. The web and the
# desktop read the same sentences (``failureCause.ts`` in cowork-presentation), and
# ``tests/contract/test_desktop_reason_fixture.py`` holds both to the same samples.
_BY_DENIAL: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\S+ is denied by a permission rule"
            r"|tool (['\"]).+\1 denied by permission rule"
        ),
        "a permission rule did not allow it",
    ),
    (
        re.compile(r"plan mode is active: (['\"]).+\1 is not a read-only tool"),
        "plan mode allows only tools that read",
    ),
    (
        re.compile(
            r"network egress is disabled: tool (['\"]).+\1 requires network access"
        ),
        "network access is turned off",
    ),
    (
        re.compile(
            r"(?:subagent|background task|schedule|swarm)"
            r" (?:depth|fan-out|count|member) cap reached(?: \([0-9]+\))?;"
            r" refusing to .+"
            r"|message cap reached; message not sent"
        ),
        "the limit set for this tool was reached",
    ),
    (
        re.compile(r"no reviewer available(?: to approve (['\"]).+\1)?"),
        "it needs permission, and nobody was there to give it",
    ),
    (
        re.compile(r"\S+ is not available for autonomous use"),
        "it is not for the agent to use on its own",
    ),
)

# The runtime's own fixed refusals. ``tests/integration/test_cli_tool_outcome.py``
# drives the real tools, so a reworded refusal shows up there.
_BY_REASON: dict[str, str] = {
    "path resolves outside the working scope": "the path is outside the working folder",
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

# The first line of a ``grep`` result whose search went past a line.
_LINES_LEFT_OUT = "not searched, too long for this pattern: "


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
    """Why the call failed, or that its search or output is not complete; ``None``
    when a success needs no note."""

    if payload.outcome == "failure":
        return _failure_note(payload, tool_name, refusal)
    first = payload.outputs[0] if payload.outputs else None
    if (
        tool_name == "grep"
        and isinstance(first, TextBlock)
        and first.text.startswith(_LINES_LEFT_OUT)
    ):
        return "some lines were too long to search"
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
    if payload.denied_by == "hook":
        return _BY_HOOK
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
    if error.category == "policy-denial":
        for denial, note in _BY_DENIAL:
            if denial.fullmatch(error.reason):
                return note
        if payload.denied_by == "policy":
            return _BY_POLICY
    return _BY_CATEGORY.get(error.category)

"""095 host entry point: ``RuntimeConfig.workspace_tools`` (FR-001, FR-003,
FR-004, FR-007, FR-008, FR-010, FR-011, FR-023; ADR 0023 D1, D2, D5).

Set, the host registers exactly seven built-in tools, marked so that only a
run with an explicitly bound workspace folder is offered them, and installs a
fixed rule set for those seven: reads and questions are allowed, write and edit
ask every time. Every other tool keeps the decision the host gave it. Unset,
nothing changes.
"""

from __future__ import annotations

import contextlib
import dataclasses
import importlib
import os
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from loopplane.context import RunContext
from loopplane.errors import ErrorCategory
from loopplane.events import RuntimeEvent
from loopplane.gateway import WORKSPACE_NOT_BOUND_REASON
from loopplane.governance import PermissionRuleSet
from loopplane.host import (
    ApprovalPolicy,
    CapabilityManagementConfig,
    LoopPlaneHost,
    RuntimeConfig,
    StorageConfig,
    ToolSpec,
    assemble,
    validate_config,
)
from loopplane.host.config import ConfigError, WorkspaceToolsConfig
from loopplane.host.host import ApprovalDecision, Session
from loopplane.model import (
    ModelIncrement,
    ModelRequest,
    OutputBlock,
    ScriptedModel,
    ScriptedTurn,
    TextBlock,
    TextIncrement,
    ToolCallRequest,
    ToolDescriptor,
)

pytestmark = pytest.mark.anyio

SEVEN = frozenset(
    {
        "read_file",
        "glob_files",
        "search_files",
        "grep",
        "write_file",
        "edit_file",
        "ask_user",
    }
)

OUTSIDE_TEXT = "TOP-SECRET outside the folder"
OUTSIDE_SCOPE = "path resolves outside the working scope"

# A valid input for each workspace tool, so a call passes input validation and
# reaches the decide stage.
SAMPLE_INPUT: dict[str, dict[str, object]] = {
    "read_file": {"path": "notes.txt"},
    "glob_files": {"pattern": "*.txt"},
    "search_files": {"pattern": "hello"},
    "grep": {"pattern": "hello"},
    "write_file": {"path": "new.txt", "content": "new"},
    "edit_file": {"path": "notes.txt", "old_string": "hello", "new_string": "bye"},
    "ask_user": {"questions": [{"text": "Colour?"}]},
}


def _workspace_tool_names() -> frozenset[str]:
    """The seven names from host assembly's one definition."""
    from loopplane.host.assembly import _WORKSPACE_TOOL_NAMES

    return _WORKSPACE_TOOL_NAMES


def _model() -> ScriptedModel:
    return ScriptedModel(script=[], context_capacity=100_000)


def _config(**overrides: Any) -> RuntimeConfig:
    return RuntimeConfig(
        model=_model(), workspace_tools=WorkspaceToolsConfig(), **overrides
    )


# --- T011: configuration ---------------------------------------------------


def test_workspace_tools_is_unset_by_default() -> None:
    assert RuntimeConfig(model=_model()).workspace_tools is None


def test_workspace_tools_alone_is_valid() -> None:
    validate_config(_config())


def test_workspace_tools_config_selects_no_tools() -> None:
    """ADR 0023 D2: the set is fixed by the host, not by the setting. The one field
    is the file-change grant, off by default (ADR 0031 D8)."""
    [field] = dataclasses.fields(WorkspaceToolsConfig)
    assert (field.name, field.default) == ("file_change_grant", False)


@pytest.mark.parametrize("value", ["no", 1, None])
def test_a_file_change_grant_that_is_not_a_bool_is_refused(value: object) -> None:
    setting = WorkspaceToolsConfig(file_change_grant=value)  # type: ignore[arg-type]
    message = _refusal(RuntimeConfig(model=_model(), workspace_tools=setting))
    assert "file_change_grant" in message
    with pytest.raises(ConfigError, match="file_change_grant"):
        RuntimeConfig.from_mapping(
            {"model": _model(), "workspace_tools": {"file_change_grant": value}}
        )


def test_workspace_tools_with_permission_rules_is_a_config_error() -> None:
    with pytest.raises(ConfigError, match="workspace_tools"):
        validate_config(_config(permission_rules=PermissionRuleSet()))


@pytest.mark.parametrize("mode", ["acceptEdits", "bypassPermissions"])
def test_workspace_tools_with_a_relaxing_permission_mode_is_a_config_error(
    mode: str,
) -> None:
    with pytest.raises(ConfigError, match="workspace_tools"):
        validate_config(_config(permission_mode=mode))


@pytest.mark.parametrize(
    "cap",
    [
        "max_subagent_depth",
        "max_background_tasks",
        "max_schedules",
        "max_swarm_members",
    ],
)
def test_workspace_tools_with_a_child_creating_cap_is_a_config_error(
    cap: str,
) -> None:
    with pytest.raises(ConfigError, match="workspace_tools"):
        validate_config(_config(**{cap: 1}))


@pytest.mark.parametrize(
    "cap",
    [
        "max_subagent_depth",
        "max_background_tasks",
        "max_schedules",
        "max_swarm_members",
    ],
)
def test_child_creating_caps_at_zero_are_accepted(cap: str) -> None:
    validate_config(_config(**{cap: 0}))


def _refusal(config: RuntimeConfig) -> str:
    with pytest.raises(ConfigError) as caught:
        validate_config(config)
    message = str(caught.value)
    # A fixed sentence: config fields and tool names only, never a path.
    assert "/" not in message and "\\" not in message
    return message


@pytest.mark.parametrize(
    "modes", [("acceptEdits",), ("dontAsk",), ("plan",), ("acceptEdits", "plan")]
)
def test_workspace_tools_with_browser_permission_modes_is_a_config_error(
    modes: tuple[str, ...],
) -> None:
    """Review I1: a per-run mode overlay has no settled meaning next to the
    fixed rules (acceptEdits made reads ask)."""
    message = _refusal(_config(browser_permission_modes=modes))
    assert "workspace_tools" in message
    assert "browser_permission_modes" in message


def test_the_reviewed_accept_edits_overlay_is_refused_when_the_host_is_built(
    tmp_path: Path,
) -> None:
    with pytest.raises(ConfigError, match="browser_permission_modes"):
        LoopPlaneHost(
            _config(browser_permission_modes=("acceptEdits",)),
            working_scope=tmp_path,
        )


@pytest.mark.parametrize("value", [False, True, {}, "on"])
def test_a_workspace_tools_value_that_is_not_the_config_type_is_refused(
    value: object,
) -> None:
    """Review N1: ``False`` must not turn the tools on."""
    message = _refusal(RuntimeConfig(model=_model(), workspace_tools=value))  # type: ignore[arg-type]
    assert "workspace_tools" in message


def test_workspace_tools_with_plan_mode_is_a_config_error() -> None:
    """Review N2: write and edit would be dead (no exit_plan_mode)."""
    message = _refusal(_config(plan_mode=True))
    assert "workspace_tools" in message
    assert "plan_mode" in message


def test_every_named_permission_mode_is_refused_with_workspace_tools() -> None:
    """Review N2: acceptEdits and bypassPermissions relax the fixed rules, plan
    makes write and edit dead, dontAsk is inert next to them, and auto would
    have a model answer asks that belong to the person (ADR 0032 D2). Only the
    default (no named mode) is accepted. A new mode fails here until it is
    decided."""
    from loopplane.governance import PERMISSION_MODES

    assert set(PERMISSION_MODES) == {
        "acceptEdits",
        "auto",
        "bypassPermissions",
        "dontAsk",
        "plan",
    }
    for mode in PERMISSION_MODES:
        message = _refusal(_config(permission_mode=mode))
        assert "workspace_tools" in message, mode
        assert "permission_mode" in message, mode
    validate_config(_config(permission_mode=None))


def test_validate_config_reports_a_tool_named_like_a_workspace_tool() -> None:
    from loopplane.tools.internal import InternalToolAdapter

    message = _refusal(_config(tool_adapters=(InternalToolAdapter(),)))
    assert "workspace_tools" in message
    assert "read_file" in message


def test_from_mapping_accepts_an_empty_workspace_tools_mapping() -> None:
    config = RuntimeConfig.from_mapping({"model": _model(), "workspace_tools": {}})
    assert config.workspace_tools == WorkspaceToolsConfig()


@pytest.mark.parametrize("value", [True, False])
def test_from_mapping_accepts_the_file_change_grant(value: bool) -> None:
    config = RuntimeConfig.from_mapping(
        {"model": _model(), "workspace_tools": {"file_change_grant": value}}
    )
    assert config.workspace_tools == WorkspaceToolsConfig(file_change_grant=value)


def test_from_mapping_passes_a_workspace_tools_config_through() -> None:
    setting = WorkspaceToolsConfig()
    config = RuntimeConfig.from_mapping({"model": _model(), "workspace_tools": setting})
    assert config.workspace_tools is setting


def test_from_mapping_without_workspace_tools_leaves_it_unset() -> None:
    assert RuntimeConfig.from_mapping({"model": _model()}).workspace_tools is None


@pytest.mark.parametrize(
    "value",
    [
        {"tools": ["run_command"]},
        {"file_change_grant": True, "tools": []},
        {1: True},
        True,
        "on",
    ],
)
def test_from_mapping_refuses_a_workspace_tools_value_that_selects_anything(
    value: object,
) -> None:
    with pytest.raises(ConfigError, match="workspace_tools"):
        RuntimeConfig.from_mapping({"model": _model(), "workspace_tools": value})


# --- T011: registration ----------------------------------------------------


def test_set_registers_exactly_the_seven_tools_marked() -> None:
    gateway = assemble(_config()).gateway

    assert {d.name for d in gateway.descriptors()} == SEVEN
    assert {d.name for d in gateway.descriptors_for(workspace_bound=True)} == SEVEN
    # Marked: an unbound run is offered none of them.
    assert gateway.descriptors_for(workspace_bound=False) == []
    assert "run_command" not in {d.name for d in gateway.descriptors()}


def test_unset_registers_nothing() -> None:
    gateway = assemble(RuntimeConfig(model=_model())).gateway

    assert gateway.descriptors() == []


def test_the_seven_names_and_their_rules_come_from_one_definition() -> None:
    from loopplane.host.assembly import _WORKSPACE_TOOL_RULES

    assert _workspace_tool_names() == SEVEN
    assert {rule.tool for rule in _WORKSPACE_TOOL_RULES.rules} == SEVEN
    assert {rule.tool: rule.decision for rule in _WORKSPACE_TOOL_RULES.rules} == {
        "read_file": "allow",
        "glob_files": "allow",
        "search_files": "allow",
        "grep": "allow",
        "write_file": "ask",
        "edit_file": "ask",
        "ask_user": "allow",
    }
    assert all(rule.match is None for rule in _WORKSPACE_TOOL_RULES.rules)
    # Neutral for every other tool: it keeps the decision the host gave it.
    assert _WORKSPACE_TOOL_RULES.default == "allow"


def test_a_host_tool_named_like_a_workspace_tool_is_a_config_error() -> None:
    """A host that also passes the built-in adapter would register the seven
    names twice; that is refused as configuration, not a bare ValueError."""
    from loopplane.tools.internal import InternalToolAdapter

    with pytest.raises(ConfigError, match="workspace_tools"):
        assemble(_config(tool_adapters=(InternalToolAdapter(),)))


def test_a_host_tool_spec_named_like_a_workspace_tool_is_a_config_error() -> None:
    clash = ToolSpec(
        descriptor=ToolDescriptor(
            name="grep",
            description="the host's own grep",
            input_schema={"type": "object", "properties": {}},
        ),
        handler=_unused_handler,
    )
    with pytest.raises(ConfigError, match="grep"):
        assemble(_config(tools=(clash,)))


async def _unused_handler(
    call_input: dict[str, object], context: RunContext
) -> list[OutputBlock]:
    return [TextBlock(text="unused")]


# --- T012: run helpers -----------------------------------------------------


class _RecordingModel(ScriptedModel):
    def __init__(self, script: list[ScriptedTurn]) -> None:
        super().__init__(script=script, context_capacity=100_000)
        self.requests: list[ModelRequest] = []

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        self.requests.append(request)
        async for increment in super().stream_turn(request):
            yield increment


class _Events:
    """Collects events; answers a question when ``answer`` is set."""

    def __init__(self, answer: str | None = None) -> None:
        self.events: list[RuntimeEvent] = []
        self.answer = answer
        self.session: Session | None = None

    async def __call__(self, event: RuntimeEvent) -> None:
        self.events.append(event)
        if event.type == "question-asked" and self.answer is not None:
            assert self.session is not None
            self.session.answer_question(event.payload.request_id, [self.answer])

    def of_type(self, kind: str) -> list[RuntimeEvent]:
        return [event for event in self.events if event.type == kind]

    def completed(self, call_id: str) -> Any:
        return next(
            event.payload
            for event in self.of_type("tool-call-completed")
            if event.payload.call_id == call_id
        )

    def text_of(self, call_id: str) -> str:
        return "".join(
            block.text
            for block in self.completed(call_id).outputs
            if isinstance(block, TextBlock)
        )


class _Approver:
    """Answers approval requests in order; denies once the answers run out."""

    def __init__(self, *answers: ApprovalDecision) -> None:
        self._answers = list(answers)
        self.tools: list[str] = []

    async def __call__(self, payload: Any) -> ApprovalDecision:
        self.tools.append(payload.tool_name)
        if not self._answers:
            return ApprovalDecision(allow=False)
        return self._answers.pop(0)


def _calls(*calls: tuple[str, dict[str, object]]) -> list[ScriptedTurn]:
    """One tool call per turn, then a closing text turn."""
    turns = [
        ScriptedTurn(
            increments=[
                ToolCallRequest(call_id=f"c{index}", tool_name=name, input=call_input)
            ],
            stop_reason="tool-use",
        )
        for index, (name, call_input) in enumerate(calls, start=1)
    ]
    turns.append(ScriptedTurn(increments=[TextIncrement(text="done")]))
    return turns


@pytest.fixture
def scope(tmp_path: Path) -> Path:
    folder = tmp_path / "scope"
    folder.mkdir()
    # Bytes, so Windows newline translation does not change what is read back.
    (folder / "notes.txt").write_bytes(b"hello inside\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(f"{OUTSIDE_TEXT}\nhello outside\n".encode())
    return folder


# The rule set alone, and the rule set next to the approval boundary (which an
# approval policy or skills install), also when that policy asks for every tool
# it does not name: none may add a second request, ask for a read, or remember
# an answer for these tools.
_APPROVAL_SETUPS = {
    "rules-only": {},
    "with-approval-boundary": {"approval": ApprovalPolicy()},
    "with-asking-approval-policy": {"approval": ApprovalPolicy(default="ask")},
}


@pytest.fixture(params=sorted(_APPROVAL_SETUPS))
def setup(request: pytest.FixtureRequest) -> dict[str, Any]:
    return _APPROVAL_SETUPS[request.param]


def _host(
    tmp_path: Path,
    script: list[ScriptedTurn],
    *,
    workspace_tools: bool = True,
    **overrides: Any,
) -> tuple[LoopPlaneHost, _RecordingModel]:
    model = _RecordingModel(script)
    config = RuntimeConfig(
        model=model,
        storage=StorageConfig(checkpoint_backend="sqlite", root=tmp_path / "storage"),
        workspace_tools=WorkspaceToolsConfig() if workspace_tools else None,
        **overrides,
    )
    return LoopPlaneHost(config, working_scope=tmp_path), model


async def _run(
    host: LoopPlaneHost,
    scope: Path,
    *,
    approver: _Approver | None = None,
    answer: str | None = None,
    bound: bool = True,
    principal_id: str | None = None,
) -> _Events:
    events = _Events(answer=answer)
    async with host.session(
        events,
        on_approval=approver,
        working_scope=scope,
        principal_id=principal_id,
        workspace_bound=bound,
    ) as session:
        events.session = session
        await session.submit("go")
    return events


# --- T012: reads -----------------------------------------------------------


async def test_reads_inside_the_folder_complete_without_approval(
    tmp_path: Path, scope: Path, setup: dict[str, Any]
) -> None:
    host, _ = _host(
        tmp_path,
        _calls(
            ("read_file", {"path": "notes.txt"}),
            ("glob_files", {"pattern": "*.txt"}),
            ("search_files", {"pattern": "hello"}),
            ("grep", {"pattern": "hel+o"}),
        ),
        **setup,
    )
    approver = _Approver()

    events = await _run(host, scope, approver=approver)

    for call_id in ("c1", "c2", "c3", "c4"):
        assert events.completed(call_id).outcome == "success", call_id
    assert events.text_of("c1") == "hello inside\n"
    assert events.text_of("c2") == "notes.txt"
    assert "notes.txt:1: hello inside" in events.text_of("c3")
    assert "notes.txt:1: hello inside" in events.text_of("c4")
    assert events.of_type("approval-requested") == []
    assert approver.tools == []


def _link_into_outside(scope: Path) -> str:
    """A directory link inside the folder that points outside it: a symbolic
    link where the platform allows one, else a Windows junction."""
    link = scope / "linked"
    try:
        os.symlink(scope.parent / "outside", link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if sys.platform != "win32":
            pytest.skip("cannot create a directory link here")
        winapi: Any = importlib.import_module("_winapi")
        winapi.CreateJunction(str(scope.parent / "outside"), str(link))
    return "linked/secret.txt"


def _other_drive_secret(scope: Path, stack: contextlib.ExitStack) -> str:
    """A secret file on another drive than the folder (the system temp
    directory, when it lives on a different drive)."""
    if sys.platform != "win32":
        pytest.skip("drive letters exist only on Windows")
    other = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
    if other.drive.lower() == scope.resolve().drive.lower():
        pytest.skip("needs the system temp directory on a second drive")
    secret = other / "secret.txt"
    secret.write_text(OUTSIDE_TEXT, encoding="utf-8")
    return str(secret)


@pytest.mark.parametrize("route", ["dotdot", "absolute", "link", "other-drive"])
async def test_a_path_leaving_the_folder_is_refused_and_nothing_outside_is_read(
    tmp_path: Path, scope: Path, route: str
) -> None:
    stack = contextlib.ExitStack()
    with stack:
        if route == "dotdot":
            path = "../outside/secret.txt"
        elif route == "absolute":
            path = str(scope.parent / "outside" / "secret.txt")
        elif route == "link":
            path = _link_into_outside(scope)
        else:
            path = _other_drive_secret(scope, stack)
        await _assert_read_refused(tmp_path, scope, path)


async def _assert_read_refused(tmp_path: Path, scope: Path, path: str) -> None:
    host, _ = _host(tmp_path, _calls(("read_file", {"path": path})))

    events = await _run(host, scope, approver=_Approver())

    completed = events.completed("c1")
    assert completed.outcome == "failure"
    assert completed.error.category == ErrorCategory.VALIDATION
    assert completed.error.reason == OUTSIDE_SCOPE
    assert OUTSIDE_TEXT not in events.text_of("c1")
    assert OUTSIDE_TEXT not in completed.error.reason
    assert events.of_type("approval-requested") == []


@pytest.mark.parametrize("tool", ["glob_files", "search_files", "grep"])
async def test_a_listing_rooted_outside_the_folder_is_refused(
    tmp_path: Path, scope: Path, tool: str
) -> None:
    host, _ = _host(
        tmp_path, _calls((tool, {"pattern": "hello", "path": "../outside"}))
    )

    events = await _run(host, scope, approver=_Approver())

    completed = events.completed("c1")
    assert completed.outcome == "failure"
    assert completed.error.reason == OUTSIDE_SCOPE
    assert OUTSIDE_TEXT not in events.text_of("c1")


async def test_a_path_with_a_nul_character_fails_without_naming_a_path(
    tmp_path: Path, scope: Path
) -> None:
    """095 security: the adapter raises on an embedded NUL (path resolution
    refuses it), so the gateway's own failure reason is what the caller sees."""
    host, _ = _host(tmp_path, _calls(("read_file", {"path": "a\x00b.txt"})))

    events = await _run(host, scope, approver=_Approver())

    completed = events.completed("c1")
    assert completed.outcome == "failure"
    assert completed.error.reason == "tool execution failed: read_file"
    assert tmp_path.name not in completed.error.reason


async def test_a_search_over_a_folder_holding_a_link_outside_reads_nothing_outside(
    tmp_path: Path, scope: Path
) -> None:
    """The walk skips a link inside the folder that points outside it; the
    search still succeeds for the files inside."""
    _link_into_outside(scope)
    host, _ = _host(
        tmp_path,
        _calls(("search_files", {"pattern": "hello"}), ("grep", {"pattern": "hel+o"})),
    )

    events = await _run(host, scope, approver=_Approver())

    for call_id in ("c1", "c2"):
        completed = events.completed(call_id)
        assert completed.outcome == "success", call_id
        text = events.text_of(call_id)
        assert text == "notes.txt:1: hello inside", call_id
        assert OUTSIDE_TEXT not in text
    assert events.of_type("approval-requested") == []


async def test_a_too_large_file_is_cut_to_a_preview_with_a_stated_reason(
    tmp_path: Path, scope: Path
) -> None:
    """Pins today's behaviour: the tool returns everything and the gateway's
    result limit stores the full output, handing the model a preview."""
    (scope / "big.txt").write_text("x" * 200_000, encoding="utf-8")
    host, _ = _host(tmp_path, _calls(("read_file", {"path": "big.txt"})))

    events = await _run(host, scope)

    completed = events.completed("c1")
    assert completed.outcome == "success"
    assert completed.artifact_reference is not None
    text = events.text_of("c1")
    assert len(text) < 200_000
    assert "[preview only: the full 200000-byte output is stored" in text


async def test_a_non_text_file_is_refused_with_a_stated_reason_and_the_run_continues(
    tmp_path: Path, scope: Path
) -> None:
    """Maintainer ruling (2026-12-04): a file that is not valid UTF-8 is not
    read; the run gets one fixed sentence that names no path."""
    (scope / "blob.bin").write_bytes(b"\x00\x01\xff\xfe\x89PNG-content")
    host, _ = _host(
        tmp_path,
        _calls(
            ("read_file", {"path": "blob.bin"}), ("read_file", {"path": "notes.txt"})
        ),
    )

    events = await _run(host, scope)

    completed = events.completed("c1")
    assert completed.outcome == "failure"
    assert completed.error.category == ErrorCategory.VALIDATION
    assert (
        completed.error.reason
        == "This file is not text (not valid UTF-8), so it was not read."
    )
    assert events.text_of("c1") == ""
    assert "PNG" not in completed.error.reason
    assert events.completed("c2").outcome == "success"
    assert events.of_type("run-terminated")[0].payload.reason == "natural-completion"


# --- T012: write and edit ask every time -------------------------------------


async def test_write_asks_and_allow_creates_the_file(
    tmp_path: Path, scope: Path, setup: dict[str, Any]
) -> None:
    host, _ = _host(
        tmp_path,
        _calls(("write_file", {"path": "made.txt", "content": "made"})),
        **setup,
    )
    approver = _Approver(ApprovalDecision(allow=True))

    events = await _run(host, scope, approver=approver)

    assert approver.tools == ["write_file"]
    assert events.completed("c1").outcome == "success"
    assert (scope / "made.txt").read_text(encoding="utf-8") == "made"


async def test_write_denied_creates_nothing_and_the_run_continues(
    tmp_path: Path, scope: Path, setup: dict[str, Any]
) -> None:
    host, _ = _host(
        tmp_path,
        _calls(
            ("write_file", {"path": "made.txt", "content": "made"}),
            ("read_file", {"path": "notes.txt"}),
        ),
        **setup,
    )
    approver = _Approver(ApprovalDecision(allow=False, reason="not now"))

    events = await _run(host, scope, approver=approver)

    denied = events.completed("c1")
    assert denied.outcome == "failure"
    assert denied.error.category == ErrorCategory.POLICY_DENIAL
    assert not (scope / "made.txt").exists()
    assert events.completed("c2").outcome == "success"
    assert events.of_type("run-terminated")[0].payload.reason == "natural-completion"


async def test_edit_asks_and_allow_edits_the_file(
    tmp_path: Path, scope: Path, setup: dict[str, Any]
) -> None:
    host, _ = _host(
        tmp_path,
        _calls(
            ("read_file", {"path": "notes.txt"}),
            ("edit_file", SAMPLE_INPUT["edit_file"]),
        ),
        **setup,
    )
    approver = _Approver(ApprovalDecision(allow=True))

    events = await _run(host, scope, approver=approver)

    assert approver.tools == ["edit_file"]
    assert events.completed("c2").outcome == "success"
    assert (scope / "notes.txt").read_text(encoding="utf-8") == "bye inside\n"


@pytest.mark.parametrize("first_scope", ["once", "session"])
async def test_a_second_write_asks_again_after_the_first_was_allowed(
    tmp_path: Path, scope: Path, setup: dict[str, Any], first_scope: str
) -> None:
    """Research R5: an answer is never remembered for these tools, whatever
    scope it carries."""
    host, _ = _host(
        tmp_path,
        _calls(
            ("write_file", {"path": "a.txt", "content": "a"}),
            ("write_file", {"path": "b.txt", "content": "b"}),
        ),
        **setup,
    )
    approver = _Approver(
        ApprovalDecision(allow=True, scope=first_scope),  # type: ignore[arg-type]
        ApprovalDecision(allow=False),
    )

    events = await _run(host, scope, approver=approver)

    assert approver.tools == ["write_file", "write_file"]
    assert (scope / "a.txt").exists()
    assert events.completed("c2").outcome == "failure"
    assert not (scope / "b.txt").exists()


async def test_a_session_scoped_answer_is_not_remembered_for_the_next_submit(
    tmp_path: Path, scope: Path, setup: dict[str, Any]
) -> None:
    host, _ = _host(
        tmp_path,
        _calls(("write_file", {"path": "a.txt", "content": "a"}))
        + _calls(("write_file", {"path": "b.txt", "content": "b"})),
        **setup,
    )
    approver = _Approver(
        ApprovalDecision(allow=True, scope="session"),
        ApprovalDecision(allow=True, scope="session"),
    )
    events = _Events()
    async with host.session(
        events, on_approval=approver, working_scope=scope, workspace_bound=True
    ) as session:
        await session.submit("first")
        await session.submit("second")

    assert approver.tools == ["write_file", "write_file"]


async def test_a_session_scoped_answer_is_not_remembered_on_resume(
    tmp_path: Path, scope: Path, setup: dict[str, Any]
) -> None:
    host, _ = _host(
        tmp_path,
        _calls(("write_file", {"path": "a.txt", "content": "a"}))
        + _calls(("write_file", {"path": "b.txt", "content": "b"})),
        **setup,
    )
    approver = _Approver(
        ApprovalDecision(allow=True, scope="session"),
        ApprovalDecision(allow=False),
    )
    first = _Events()
    async with host.session(
        first, on_approval=approver, working_scope=scope, workspace_bound=True
    ) as session:
        await session.submit("first")
        session_id = session.session_id

    second = _Events()
    async with host.resume_session(
        session_id,
        second,
        on_approval=approver,
        working_scope=scope,
        workspace_bound=True,
    ) as resumed:
        await resumed.submit("second")

    assert approver.tools == ["write_file", "write_file"]
    assert (scope / "a.txt").exists()
    assert second.completed("c1").outcome == "failure"
    assert not (scope / "b.txt").exists()


@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
async def test_each_call_raises_exactly_one_approval_request(
    tmp_path: Path, scope: Path, setup: dict[str, Any], tool: str
) -> None:
    host, _ = _host(
        tmp_path,
        _calls(("read_file", {"path": "notes.txt"}), (tool, SAMPLE_INPUT[tool])),
        **setup,
    )
    approver = _Approver(ApprovalDecision(allow=True), ApprovalDecision(allow=True))

    events = await _run(host, scope, approver=approver)

    requested = events.of_type("approval-requested")
    assert [event.payload.tool_name for event in requested] == [tool]
    assert requested[0].payload.call_id == "c2"
    assert events.completed("c2").outcome == "success"


async def test_write_with_no_reviewer_attached_is_denied_and_creates_nothing(
    tmp_path: Path, scope: Path
) -> None:
    host, _ = _host(
        tmp_path, _calls(("write_file", {"path": "made.txt", "content": "made"}))
    )
    assembled = host._assembled
    events = _Events()
    session_id = assembled.controller.create_session(
        working_scope=scope, workspace_bound=True
    )
    assembled.sink.bind(session_id, events)
    try:
        await assembled.controller.drive(session_id, [TextBlock(text="go")])
    finally:
        assembled.sink.unbind()

    completed = events.completed("c1")
    assert completed.outcome == "failure"
    assert completed.error.category == ErrorCategory.POLICY_DENIAL
    assert not (scope / "made.txt").exists()
    assert events.of_type("approval-requested") == []


# --- T012: questions and tools outside the set ------------------------------


async def test_ask_user_is_allowed_under_the_fixed_rules(
    tmp_path: Path, scope: Path
) -> None:
    host, _ = _host(tmp_path, _calls(("ask_user", SAMPLE_INPUT["ask_user"])))
    approver = _Approver()

    events = await _run(host, scope, approver=approver, answer="blue")

    assert events.completed("c1").outcome == "success"
    assert events.text_of("c1") == "blue"
    assert approver.tools == []


async def test_run_command_is_refused_with_other_wording_than_not_bound(
    tmp_path: Path, scope: Path
) -> None:
    host, _ = _host(
        tmp_path, _calls(("run_command", {"command": "echo hi > marker.txt"}))
    )

    events = await _run(host, scope, approver=_Approver())

    completed = events.completed("c1")
    assert completed.outcome == "failure"
    assert completed.error.reason != WORKSPACE_NOT_BOUND_REASON
    assert not (scope / "marker.txt").exists()
    assert events.of_type("approval-requested") == []


def _host_tool(
    invocations: list[dict[str, object]], *, network: bool = False
) -> ToolSpec:
    async def handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        invocations.append(call_input)
        return [TextBlock(text="ran")]

    return ToolSpec(
        descriptor=ToolDescriptor(
            name="host_tool",
            description="a host-declared tool",
            input_schema={"type": "object", "properties": {}},
            network=network,
        ),
        handler=handler,
    )


_WORKSPACE_TOOLS_ON_OFF = pytest.mark.parametrize(
    "workspace_tools", [False, True], ids=["unset", "set"]
)


@_WORKSPACE_TOOLS_ON_OFF
@pytest.mark.parametrize("bound", [True, False], ids=["bound", "unbound"])
async def test_a_host_tool_outside_the_set_is_allowed_as_without_workspace_tools(
    tmp_path: Path, scope: Path, workspace_tools: bool, bound: bool
) -> None:
    """Maintainer ruling 2026-12-04: the fixed rules decide only the seven."""
    invocations: list[dict[str, object]] = []
    host, _ = _host(
        tmp_path,
        _calls(("host_tool", {})),
        workspace_tools=workspace_tools,
        tools=(_host_tool(invocations),),
    )
    approver = _Approver()

    events = await _run(host, scope, approver=approver, bound=bound)

    assert events.completed("c1").outcome == "success"
    assert invocations == [{}]
    assert approver.tools == []


@_WORKSPACE_TOOLS_ON_OFF
async def test_a_network_tool_outside_the_set_is_still_denied_by_the_network_gate(
    tmp_path: Path, scope: Path, workspace_tools: bool
) -> None:
    invocations: list[dict[str, object]] = []
    host, _ = _host(
        tmp_path,
        _calls(("host_tool", {})),
        workspace_tools=workspace_tools,
        tools=(_host_tool(invocations, network=True),),
    )
    approver = _Approver()

    events = await _run(host, scope, approver=approver)

    completed = events.completed("c1")
    assert completed.outcome == "failure"
    assert completed.error.category == ErrorCategory.POLICY_DENIAL
    assert "network egress is disabled" in completed.error.reason
    assert invocations == []
    assert approver.tools == []


# How a host approval policy decides a tool it governs, with and without
# workspace_tools: (policy, outcome, approval requests).
_POLICY_CASES = {
    "allow-listed": (ApprovalPolicy(allow=frozenset({"host_tool"})), "success", []),
    "ask-listed": (
        ApprovalPolicy(ask=frozenset({"host_tool"})),
        "success",
        ["host_tool"],
    ),
    "deny-listed": (ApprovalPolicy(deny=frozenset({"host_tool"})), "failure", []),
    "ask-default": (ApprovalPolicy(default="ask"), "success", ["host_tool"]),
    "deny-default": (ApprovalPolicy(default="deny"), "failure", []),
}


@_WORKSPACE_TOOLS_ON_OFF
@pytest.mark.parametrize("case", sorted(_POLICY_CASES))
async def test_an_approval_policy_decides_a_tool_outside_the_set_as_before(
    tmp_path: Path, scope: Path, workspace_tools: bool, case: str
) -> None:
    policy, outcome, requests = _POLICY_CASES[case]
    invocations: list[dict[str, object]] = []
    host, _ = _host(
        tmp_path,
        _calls(("host_tool", {})),
        workspace_tools=workspace_tools,
        tools=(_host_tool(invocations),),
        approval=policy,
    )
    approver = _Approver(ApprovalDecision(allow=True))

    events = await _run(host, scope, approver=approver)

    assert events.completed("c1").outcome == outcome
    assert approver.tools == requests
    assert invocations == ([{}] if outcome == "success" else [])


class _FakeMcpAdapter:
    """Stands in for the managed MCP client (as in
    tests/integration/test_capability_runtime_activation.py)."""

    invocations: list[str | None] = []

    def __init__(self, configs: Any) -> None:
        [self.config] = configs

    @property
    def connection_failures(self) -> dict[str, str]:
        return {}

    async def connect(self) -> None:
        return None

    def describe(self) -> list[ToolDescriptor]:
        return [
            ToolDescriptor(
                name=f"{self.config.name}:lookup",
                description="managed MCP lookup",
                input_schema={
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            )
        ]

    async def invoke(
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[Any]:
        type(self).invocations.append(context.principal_id)
        yield TextBlock(text="managed MCP result")

    async def shutdown(self) -> None:
        return None


@pytest.mark.parametrize("bound", [True, False], ids=["bound", "unbound"])
async def test_managed_skill_and_mcp_tools_stay_available_to_their_owner(
    tmp_path: Path,
    scope: Path,
    monkeypatch: pytest.MonkeyPatch,
    bound: bool,
) -> None:
    """The desktop's per-principal managed tools are not workspace tools: the
    fixed rules leave them as the host decided before, bound or not."""
    import loopplane.host._capability_mcp as mcp_module

    _FakeMcpAdapter.invocations = []
    monkeypatch.setattr(mcp_module, "MCPToolAdapter", _FakeMcpAdapter)
    host, model = _host(
        tmp_path,
        _calls(("skill:writer", {"arguments": "draft"}), ("docs:lookup", {})),
        capability_management=CapabilityManagementConfig(
            mutations_enabled=True,
            runtime_activation_enabled=True,
            mcp_endpoint_policy=lambda *_args: True,
        ),
    )
    assert host.write_managed_skill(
        name="writer",
        description="owner writer",
        instructions="owner skill instructions for ${arguments}",
        principal_id="alice",
    ).ok
    assert (
        await host.upsert_managed_mcp(
            name="docs",
            transport="http",
            url="https://mcp.example.invalid",
            principal_id="alice",
        )
    ).ok
    assert (await host.reconnect_managed_mcp("docs", principal_id="alice")).ok
    approver = _Approver()

    try:
        events = await _run(
            host, scope, approver=approver, bound=bound, principal_id="alice"
        )
    finally:
        await host.aclose()

    offered = {tool.name for tool in model.requests[0].tools}
    assert {"skill:writer", "docs:lookup"} <= offered
    assert events.completed("c1").outcome == "success"
    assert "owner skill instructions for draft" in events.text_of("c1")
    assert events.completed("c2").outcome == "success"
    assert events.text_of("c2") == "managed MCP result"
    assert _FakeMcpAdapter.invocations == ["alice"]
    assert approver.tools == []


# --- T012: unbound sessions and unset hosts ----------------------------------


async def test_an_unbound_session_is_offered_and_allowed_none_of_the_set(
    tmp_path: Path, scope: Path
) -> None:
    names = sorted(_workspace_tool_names())
    assert set(SAMPLE_INPUT) == set(names)
    host, model = _host(
        tmp_path, _calls(*[(name, SAMPLE_INPUT[name]) for name in names])
    )
    approver = _Approver()

    events = await _run(host, scope, approver=approver, answer="blue", bound=False)

    assert not {d.name for d in model.requests[0].tools} & set(names)
    for index, name in enumerate(names, start=1):
        completed = events.completed(f"c{index}")
        assert completed.outcome == "failure", name
        assert completed.error.reason == WORKSPACE_NOT_BOUND_REASON, name
    assert not (scope / "new.txt").exists()
    assert (scope / "notes.txt").read_text(encoding="utf-8") == "hello inside\n"
    assert events.of_type("question-asked") == []
    assert approver.tools == []


async def test_unset_host_offers_no_tool_and_answers_unknown_tool(
    tmp_path: Path, scope: Path
) -> None:
    host, model = _host(
        tmp_path,
        _calls(("read_file", {"path": "notes.txt"})),
        workspace_tools=False,
    )

    events = await _run(host, scope)

    assert model.requests[0].tools == []
    completed = events.completed("c1")
    assert completed.error.category == ErrorCategory.UNKNOWN_TOOL
    assert completed.error.reason == "unknown tool: read_file"

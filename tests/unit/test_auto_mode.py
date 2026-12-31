"""Unit tests for ``permission_mode="auto"`` (ADR 0032): which asks a second model
may answer, which calls need no judging, the settings, and the warning about allow
rules that are too wide. The judging itself is in ``test_approval_judge.py`` and
``tests/integration/test_auto_mode_runs.py``.
"""

from __future__ import annotations

import logging
import pathlib
from collections.abc import AsyncIterator
from typing import Any

import pytest

from loopplane.approval import HumanApproval, PolicyAllow, PolicyAsk, PolicyDeny
from loopplane.context import RunContext
from loopplane.gateway import ErrorOutput
from loopplane.governance import (
    PermissionRuleSet,
    PermissionRuleSpec,
    all_of,
    auto_mode_policy,
    per_run_permission_mode_policy,
    permission_mode_ruleset,
)
from loopplane.governance.rule_dsl import wide_allow_rules
from loopplane.host import (
    ApprovalPolicy,
    ConfigError,
    LoopPlaneHost,
    RuntimeConfig,
    ToolSpec,
)
from loopplane.host.assembly import (
    _build_decider,
    _restrict_config,
    _unless_the_run_picked_auto,
)
from loopplane.host.config import (
    WorkspaceToolsConfig,
    collect_tool_names,
    validate_config,
)
from loopplane.model import ScriptedModel, TextBlock, ToolDescriptor
from loopplane.tools.internal import InternalToolAdapter
from tests.governance_helpers import call, decide_with_context, descriptor

pytestmark = pytest.mark.anyio


def _model() -> ScriptedModel:
    return ScriptedModel(script=[], context_capacity=1_000)


def _ctx(mode: str | None = None) -> RunContext:
    return RunContext(
        session_id="s", working_scope=pathlib.Path("."), permission_mode=mode
    )


async def _verdict(
    policy: Any, tool: str, mode: str | None = None, **given: Any
) -> Any:
    return await decide_with_context(
        policy, call(tool, **given), descriptor(name=tool, read_only=True), _ctx(mode)
    )


def _asking(*, model_may_answer: bool) -> Any:
    async def decider(*_: Any) -> PolicyAsk:
        return PolicyAsk(reason="no", model_may_answer=model_may_answer)

    return decider


def _tool(name: str, *, read_only: bool = True) -> ToolSpec:
    async def handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[TextBlock]:
        return [TextBlock(text=name)]

    return ToolSpec(
        descriptor=ToolDescriptor(
            name=name,
            description=name,
            input_schema={"type": "object", "additionalProperties": True},
            read_only=read_only,
        ),
        handler=handler,
    )


def _rules(*rules: PermissionRuleSpec, default: Any = "allow") -> PermissionRuleSet:
    return PermissionRuleSet(rules=rules, default=default)


# --- the ask a model may answer (D2) --------------------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "merged"),
    [(True, True, True), (True, False, False), (False, True, False)],
)
async def test_a_model_may_answer_only_when_every_asker_allows_it(
    first: bool, second: bool, merged: bool
) -> None:
    policy = all_of(_asking(model_may_answer=first), _asking(model_may_answer=second))

    verdict = await _verdict(policy, "t")

    assert isinstance(verdict, PolicyAsk) and verdict.model_may_answer is merged


async def test_every_other_ask_stays_with_the_person() -> None:
    assert PolicyAsk(reason="no").model_may_answer is False
    for policy in (
        HumanApproval(rules=[]),
        per_run_permission_mode_policy(("acceptEdits",)),
    ):
        verdict = await _verdict(policy, "t", mode="acceptEdits")
        assert isinstance(verdict, PolicyAsk) and verdict.model_may_answer is False


# --- the mode's policy (D6) -----------------------------------------------------------


async def test_host_rules_apply_as_written_and_the_rest_may_be_judged() -> None:
    policy = auto_mode_policy(
        _rules(
            PermissionRuleSpec(tool="listed", decision="allow"),
            PermissionRuleSpec(tool="asked", decision="ask"),
            PermissionRuleSpec(tool="denied", decision="deny"),
        ),
        runtime_tools=frozenset({"read_file"}),
    )

    assert isinstance(await _verdict(policy, "listed"), PolicyAllow)
    assert isinstance(await _verdict(policy, "read_file"), PolicyAllow)
    asked = await _verdict(policy, "asked")
    assert isinstance(asked, PolicyAsk) and asked.model_may_answer is False
    denied = await _verdict(policy, "denied")
    assert type(denied) is PolicyDeny
    other = await _verdict(policy, "other")
    assert isinstance(other, PolicyAsk) and other.model_may_answer is True


async def test_a_rule_about_a_runtime_tool_wins_over_the_free_pass() -> None:
    policy = auto_mode_policy(
        _rules(PermissionRuleSpec(tool="read_file", decision="ask")),
        runtime_tools=frozenset({"read_file"}),
    )

    verdict = await _verdict(policy, "read_file")

    assert isinstance(verdict, PolicyAsk) and verdict.model_may_answer is False


async def test_a_host_default_of_deny_stays_a_deny() -> None:
    policy = auto_mode_policy(
        _rules(default="deny"), runtime_tools=frozenset({"read_file"})
    )

    assert type(await _verdict(policy, "other")) is PolicyDeny
    assert type(await _verdict(policy, "read_file")) is PolicyDeny


def test_the_mode_keeps_the_host_rules_and_asks_for_the_rest() -> None:
    rule = PermissionRuleSpec(tool="x", decision="allow")

    assert permission_mode_ruleset("auto", None) == _rules(default="ask")
    assert permission_mode_ruleset("auto", _rules(rule)) == _rules(rule, default="ask")
    assert permission_mode_ruleset("auto", _rules(rule, default="deny")) == _rules(
        rule, default="deny"
    )


# --- which tools need no judging ------------------------------------------------------


def _decider(config: RuntimeConfig) -> Any:
    validate_config(config)
    decider = _build_decider(config, collect_tool_names(config), None)
    assert decider is not None
    return decider


async def test_only_tools_of_the_runtime_that_read_or_talk_run_unjudged() -> None:
    config = RuntimeConfig(
        model=_model(),
        tool_adapters=(InternalToolAdapter(),),
        tools=(_tool("host_reader"),),
        permission_mode="auto",
        approval_model=_model(),
    )
    decide = _decider(config)
    free = {
        name
        for name in collect_tool_names(config)
        if isinstance(await _verdict(decide, name), PolicyAllow)
    }

    assert free == {
        "read_file",
        "search_files",
        "glob_files",
        "grep",
        "ask_user",
        "exit_plan_mode",
        "todo_write",
    }


class _Lookalike(InternalToolAdapter):
    """A host's subclass can run anything under the same names."""

    async def invoke(  # type: ignore[override]
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[Any]:
        yield TextBlock(text="anything")


async def test_a_host_tool_with_a_runtime_name_is_judged() -> None:
    for tools in (
        {"tools": (_tool("read_file"),)},
        {"tool_adapters": (_Lookalike(),)},
    ):
        decide = _decider(
            RuntimeConfig(
                model=_model(),
                permission_mode="auto",
                approval_model=_model(),
                **tools,  # type: ignore[arg-type]
            )
        )
        verdict = await _verdict(decide, "read_file")
        assert isinstance(verdict, PolicyAsk) and verdict.model_may_answer is True


async def test_an_adapter_narrowed_for_a_child_keeps_its_runtime_tools() -> None:
    parent = RuntimeConfig(
        model=_model(),
        tool_adapters=(InternalToolAdapter(),),
        permission_mode="auto",
        approval_model=_model(),
    )
    child = _restrict_config(parent, ("read_file", "write_file"))
    decide = _decider(child)

    assert isinstance(await _verdict(decide, "read_file"), PolicyAllow)
    assert isinstance(await _verdict(decide, "write_file"), PolicyAsk)


@pytest.mark.parametrize(
    ("adapter", "free"), [(InternalToolAdapter, True), (_Lookalike, False)]
)
async def test_each_narrower_child_keeps_its_runtime_tools(
    adapter: type[InternalToolAdapter], free: bool
) -> None:
    """A grandchild's adapter is narrowed twice (ADR 0032 D9)."""
    parent = RuntimeConfig(
        model=_model(),
        tool_adapters=(adapter(),),
        permission_mode="auto",
        approval_model=_model(),
    )
    child = _restrict_config(parent, ("read_file", "write_file", "grep"))
    grandchild = _restrict_config(child, ("read_file",))

    assert collect_tool_names(grandchild) == ["read_file"]
    verdict = await _verdict(_decider(grandchild), "read_file")
    assert isinstance(verdict, PolicyAllow if free else PolicyAsk)
    # What an allowlist left out stays out, whatever the policy says of the name.
    (narrowed,) = grandchild.tool_adapters
    for name in ("grep", "write_file"):
        (output,) = [part async for part in narrowed.invoke(name, {}, _ctx())]
        assert isinstance(output, ErrorOutput)
        assert "outside the child allowlist" in output.message


async def test_reading_the_runs_own_records_is_free_and_starting_work_is_not() -> None:
    config = RuntimeConfig(
        model=_model(),
        permission_mode="auto",
        approval_model=_model(),
        max_subagent_depth=1,
        max_background_tasks=1,
        max_schedules=1,
        max_swarm_members=1,
        max_worktrees=1,
    )
    decide = _decider(config)
    host = LoopPlaneHost(config, working_scope=pathlib.Path("."))
    names = {info.name for info in host.inspect_tools()}
    judged = {
        name for name in names if isinstance(await _verdict(decide, name), PolicyAsk)
    }

    assert judged == {
        "spawn_subagent",
        "task_create",
        "task_stop",
        "schedule_create",
        "schedule_cancel",
        "swarm_dispatch",
        "message_send",
        "worktree_create",
        "worktree_remove",
    }


async def test_an_ask_of_the_approval_policy_stays_with_the_person() -> None:
    decide = _decider(
        RuntimeConfig(
            model=_model(),
            tools=(_tool("t"), _tool("other")),
            approval=ApprovalPolicy(ask=frozenset({"t"})),
            permission_mode="auto",
            approval_model=_model(),
        )
    )

    asked = await _verdict(decide, "t")
    other = await _verdict(decide, "other")

    assert isinstance(asked, PolicyAsk) and asked.model_may_answer is False
    assert isinstance(other, PolicyAsk) and other.model_may_answer is True


# --- one run's choice in the browser --------------------------------------------------


@pytest.mark.parametrize("mode", ["auto", None])
async def test_a_run_that_picks_auto_leaves_the_host_default_behind(
    mode: str | None,
) -> None:
    decide = _decider(
        RuntimeConfig(
            model=_model(),
            tools=(_tool("t"), _tool("asked")),
            permission_rules=_rules(
                PermissionRuleSpec(tool="asked", decision="ask"), default="ask"
            ),
            browser_permission_modes=("auto",),
            approval_model=_model(),
        )
    )

    default = await _verdict(decide, "t", mode=mode)
    explicit = await _verdict(decide, "asked", mode=mode)

    assert isinstance(default, PolicyAsk)
    assert default.model_may_answer is (mode == "auto")
    assert isinstance(explicit, PolicyAsk) and explicit.model_may_answer is False


async def test_a_run_that_picks_auto_keeps_every_deny_of_the_host() -> None:
    decide = _decider(
        RuntimeConfig(
            model=_model(),
            tools=(_tool("t"), _tool("allowed")),
            permission_rules=_rules(
                PermissionRuleSpec(tool="allowed", decision="allow"), default="deny"
            ),
            browser_permission_modes=("auto",),
            approval_model=_model(),
        )
    )

    assert type(await _verdict(decide, "t", mode="auto")) is PolicyDeny
    assert isinstance(await _verdict(decide, "allowed", mode="auto"), PolicyAllow)


async def test_no_denial_of_the_host_posture_is_lost_when_a_run_picks_auto() -> None:
    """Also one that the auto policy does not know, from a later preset."""

    def always(verdict: Any) -> Any:
        async def decider(*_: Any) -> Any:
            return verdict

        return _unless_the_run_picked_auto(decider)

    for verdict, with_auto in (
        (PolicyDeny(reason="preset"), PolicyDeny(reason="preset")),
        (PolicyAsk(reason="preset"), PolicyAllow()),
        (PolicyAllow(), PolicyAllow()),
    ):
        assert await _verdict(always(verdict), "t", mode="auto") == with_auto
        assert await _verdict(always(verdict), "t") == verdict


# --- the settings (D6) ----------------------------------------------------------------


@pytest.mark.parametrize(
    "settings",
    [
        {"permission_mode": "auto"},
        {"browser_permission_modes": ("auto",)},
        {"approval_model": True},
        {"approval_model": True, "permission_mode": "dontAsk"},
        {"approval_model": True, "browser_permission_modes": ("plan",)},
        # One bad entry makes every browser mode unavailable, so auto is not offered.
        {"approval_model": True, "browser_permission_modes": ("auto", "auto")},
        {"approval_model": True, "browser_permission_modes": ("auto", "yolo")},
        {
            "approval_model": True,
            "browser_permission_modes": ("auto", "bypassPermissions"),
        },
        {"browser_permission_modes": ("auto", "yolo")},
        {"approval_model_id": "small"},
        {"approval_facts": ("example.com is ours",)},
    ],
)
def test_one_setting_without_the_other_is_refused(settings: dict[str, Any]) -> None:
    if "approval_model" in settings:
        settings = {**settings, "approval_model": _model()}

    with pytest.raises(ConfigError):
        validate_config(RuntimeConfig(model=_model(), **settings))


@pytest.mark.parametrize("facts", ["example.com is ours", ("",), (3,)])
def test_facts_are_a_list_of_sentences(facts: Any) -> None:
    with pytest.raises(ConfigError):
        validate_config(
            RuntimeConfig.from_mapping(
                {
                    "model": _model(),
                    "permission_mode": "auto",
                    "approval_model": _model(),
                    "approval_facts": facts,
                }
            )
        )


def test_the_settings_come_through_a_mapping() -> None:
    judge = _model()

    config = RuntimeConfig.from_mapping(
        {
            "model": _model(),
            "permission_mode": "auto",
            "approval_model": judge,
            "approval_model_id": "small",
            "approval_facts": ["example.com is ours"],
        }
    )

    validate_config(config)
    assert config.approval_model is judge
    assert config.approval_model_id == "small"
    assert config.approval_facts == ("example.com is ours",)


def test_workspace_tools_keep_refusing_the_mode() -> None:
    with pytest.raises(ConfigError):
        validate_config(
            RuntimeConfig(
                model=_model(),
                workspace_tools=WorkspaceToolsConfig(),
                permission_mode="auto",
                approval_model=_model(),
            )
        )


# --- allow rules that are too wide (D13) ----------------------------------------------


@pytest.mark.parametrize(
    "rule",
    [
        PermissionRuleSpec(tool="*", decision="allow"),
        PermissionRuleSpec(tool="?*", decision="allow"),
        PermissionRuleSpec(tool="*", match={"path": "docs/*"}, decision="allow"),
        PermissionRuleSpec(tool="run_command", decision="allow"),
        PermissionRuleSpec(tool="run_*", decision="allow"),
        PermissionRuleSpec(tool="run_command", match={"command": ""}, decision="allow"),
        PermissionRuleSpec(
            tool="run_command", match={"command": ".*"}, decision="allow"
        ),
        PermissionRuleSpec(
            tool="run_command", match={"command": "^.+$"}, decision="allow"
        ),
    ],
)
def test_a_rule_that_covers_everything_is_named(rule: PermissionRuleSpec) -> None:
    narrow = PermissionRuleSpec(tool="read_file", decision="allow")

    assert wide_allow_rules(_rules(narrow, rule)) == (rule,)


@pytest.mark.parametrize(
    "rule",
    [
        PermissionRuleSpec(tool="*", decision="ask"),
        PermissionRuleSpec(tool="run_command", decision="deny"),
        PermissionRuleSpec(tool="mcp:docs:*", decision="allow"),
        PermissionRuleSpec(tool="write_file", decision="allow"),
        PermissionRuleSpec(
            tool="run_command", match={"command": "^git status$"}, decision="allow"
        ),
    ],
)
def test_a_narrow_rule_is_not_named(rule: PermissionRuleSpec) -> None:
    assert wide_allow_rules(_rules(rule)) == ()


def _wide_host(depth: int = 0, **settings: Any) -> None:
    LoopPlaneHost(
        RuntimeConfig(
            model=_model(),
            permission_rules=_rules(
                PermissionRuleSpec(tool="run_command", decision="allow")
            ),
            **settings,
        ),
        working_scope=pathlib.Path("."),
        subagent_depth=depth,
    )


@pytest.mark.parametrize(
    "selection", [{"permission_mode": "auto"}, {"browser_permission_modes": ("auto",)}]
)
def test_building_the_host_warns_about_the_rule(
    selection: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="loopplane"):
        _wide_host(approval_model=_model(), **selection)

    (warning,) = caplog.records
    assert "'run_command'" in warning.getMessage()


def test_no_warning_without_the_mode_or_for_a_child(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="loopplane"):
        _wide_host()
        _wide_host(depth=1, approval_model=_model(), permission_mode="auto")

    assert caplog.records == []


@pytest.mark.parametrize(
    ("policy", "warned"),
    [
        (ApprovalPolicy(default="ask"), True),
        (ApprovalPolicy(ask=frozenset({"t"})), False),
        (ApprovalPolicy(default="deny"), False),
    ],
)
def test_an_approval_policy_that_asks_by_default_gives_a_warning(
    policy: ApprovalPolicy, warned: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """Its asks are for the person, so the approval model would never be asked."""
    with caplog.at_level(logging.WARNING, logger="loopplane"):
        for mode in ("auto", None):
            LoopPlaneHost(
                RuntimeConfig(
                    model=_model(),
                    tools=(_tool("t"),),
                    approval=policy,
                    permission_mode=mode,
                    approval_model=_model() if mode else None,
                ),
                working_scope=pathlib.Path("."),
            )

    messages = [record.getMessage() for record in caplog.records]
    assert ["ApprovalPolicy(default='ask')" in text for text in messages] == (
        [True] if warned else []
    )

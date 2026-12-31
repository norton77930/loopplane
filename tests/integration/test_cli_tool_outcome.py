"""The terminal says why a tool failed and when its output was cut (issue #42).

The real tools and policies run here, so a refusal the runtime rewords is noticed.
"""

from __future__ import annotations

import io
import signal
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import get_args

import anyio
import pytest

from loopplane.cli import chat_loop, run_once
from loopplane.cli.tool_outcome import (
    _BY_CATEGORY,
    _BY_REASON,
    _BY_REASON_START,
    _BY_REFUSAL,
    _CANCELLED,
    _FETCH_CUT,
    outcome_note,
    plan_not_approved,
)
from loopplane.errors import ErrorCategory
from loopplane.events.envelope import (
    ApprovalResolvedPayload,
    ToolCallCompletedPayload,
)
from loopplane.gateway.gateway import (
    _INCOMPLETE_INPUT_REASON,
    CALL_CANCELLED_REASON,
    WORKSPACE_NOT_BOUND_REASON,
)
from loopplane.gateway.spi import AdapterOutput
from loopplane.host import ApprovalPolicy, LoopPlaneHost, RuntimeConfig
from loopplane.model import ScriptedModel, ScriptedTurn, TextIncrement, ToolCallRequest
from loopplane.model.content import TextBlock
from loopplane.tools.internal import InternalToolAdapter
from loopplane.tools.web import (
    _FETCH_TRUNCATION_MARKER,
    SearchResult,
    WebToolAdapter,
)
from tests.auto_mode_helpers import ALLOW, ASK, ApprovalModel
from tests.cli_helpers import gated_host

pytestmark = pytest.mark.anyio

MARKER = "MARKER-tool-text-77aa"


def _host(*calls: tuple[str, dict[str, object]], **config: object) -> LoopPlaneHost:
    script = [
        ScriptedTurn(
            increments=[
                ToolCallRequest(call_id=f"c{number}", tool_name=name, input=tool_input)
            ],
            stop_reason="tool-use",
        )
        for number, (name, tool_input) in enumerate(calls)
    ]
    script.append(ScriptedTurn(increments=[TextIncrement(text="done")]))
    return LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(script=script, context_capacity=1_000_000),
            **{"tool_adapters": (InternalToolAdapter(),), **config},  # type: ignore[arg-type]
        )
    )


async def _lines(host: LoopPlaneHost) -> list[str]:
    out = io.StringIO()
    await run_once(host, "go", out)
    assert MARKER not in out.getvalue()
    return [line for line in out.getvalue().splitlines() if line.startswith("[tool ")]


@pytest.fixture(autouse=True)
def _working_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


async def test_a_path_outside_the_folder() -> None:
    assert await _lines(_host(("read_file", {"path": f"../{MARKER}"}))) == [
        "[tool read_file] failure: the path is outside the working folder"
    ]


async def test_a_stale_write_and_a_stale_edit(tmp_path: Path) -> None:
    (tmp_path / f"{MARKER}.txt").write_text("old", encoding="utf-8")
    path = f"{MARKER}.txt"
    edit = {"path": path, "old_string": "old", "new_string": "new"}
    note = "failure: the file was not read first, or changed since"
    assert await _lines(
        _host(("write_file", {"path": path, "content": "x"}), ("edit_file", edit))
    ) == [f"[tool write_file] {note}", f"[tool edit_file] {note}"]


async def test_a_command_that_fails_shows_its_exit_code_not_its_output() -> None:
    command = (
        f'"{sys.executable}" -c "import sys; '
        f"sys.stderr.write('{MARKER}'); sys.exit(3)\""
    )
    assert await _lines(_host(("run_command", {"command": command}))) == [
        "[tool run_command] failure: exit code 3"
    ]


async def test_a_missing_file_gets_the_general_words() -> None:
    assert await _lines(_host(("read_file", {"path": MARKER}))) == [
        "[tool read_file] failure: the tool reported an error"
    ]


async def test_an_unknown_tool_and_bad_input() -> None:
    assert await _lines(_host(("nope", {}), ("read_file", {MARKER: 1}))) == [
        "[tool nope] failure: there is no such tool",
        "[tool read_file] failure: the tool did not accept the input",
    ]


class _Search:
    def __init__(self, *results: SearchResult) -> None:
        self._results = results

    async def search(self, query: str, *, limit: int) -> tuple[SearchResult, ...]:
        return self._results


@pytest.mark.parametrize("query", [MARKER, f"it's {MARKER}", f"{MARKER}\n\"'"])
async def test_a_web_search_without_results_is_not_a_success(query: str) -> None:
    async def lines(*results: SearchResult) -> list[str]:
        adapter = WebToolAdapter(search_provider=_Search(*results))
        call = ("web_search", {"query": query})
        return await _lines(_host(call, tool_adapters=(adapter,), allow_network=True))

    assert await lines() == ["[tool web_search] nothing found"]
    hit = SearchResult(title="no results for 'x'", url="https://example.com")
    assert await lines(hit) == ["[tool web_search] success"]


async def test_a_file_search_that_finds_nothing_says_so(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("text", encoding="utf-8")
    assert await _lines(
        _host(
            ("grep", {"pattern": MARKER}),
            ("search_files", {"pattern": MARKER}),
            ("glob_files", {"pattern": f"*.{MARKER}"}),
            ("grep", {"pattern": "text"}),
        )
    ) == [
        "[tool grep] nothing found",
        "[tool search_files] nothing found",
        "[tool glob_files] nothing found",
        "[tool grep] success",
    ]


async def test_an_output_over_the_limit_says_it_was_cut(tmp_path: Path) -> None:
    (tmp_path / "big.txt").write_text("a" * 70_000, encoding="utf-8")
    (tmp_path / "small.txt").write_text("a", encoding="utf-8")
    lines = await _lines(
        _host(("read_file", {"path": "big.txt"}), ("read_file", {"path": "small.txt"}))
    )
    assert lines[0].startswith(
        "[tool read_file] success: output cut, the model got 65,536 of 70,"
    )
    assert lines[1] == "[tool read_file] success"


async def test_a_permission_the_person_refuses() -> None:
    out = io.StringIO()
    await chat_loop(gated_host(), ["go", "n", "quit"], out)
    assert "failure: permission was not given\n" in out.getvalue()


async def test_a_permission_rule_is_not_blamed_on_the_person() -> None:
    policy = ApprovalPolicy(deny=frozenset({"read_file"}))
    assert await _lines(_host(("read_file", {"path": "a"}), approval=policy)) == [
        "[tool read_file] failure: a rule or a hook did not allow it"
    ]


async def test_nobody_there_to_ask() -> None:
    policy = ApprovalPolicy(ask=frozenset({"read_file"}))
    lines = await _lines(_host(("read_file", {"path": "a"}), approval=policy))
    assert lines == [
        "[tool read_file] failure: it needs permission, and nobody was there to give it"
    ]


async def test_a_permission_refused_for_the_session() -> None:
    out = io.StringIO()
    policy = ApprovalPolicy(ask=frozenset({"read_file"}))
    call = ("read_file", {"path": "a"})
    await chat_loop(_host(call, call, approval=policy), ["go", "never", "quit"], out)
    assert "failure: permission was not given\n" in out.getvalue()
    later = "[tool read_file] failure: permission was refused earlier in this session\n"
    assert later in out.getvalue()


def _judged(*answers: str, **config: object) -> LoopPlaneHost:
    calls = [("run_command", {"command": f"echo {MARKER}"})] * len(answers)
    return _host(
        *calls,
        permission_mode="auto",
        approval_model=ApprovalModel(*answers),
        **config,
    )


async def test_a_call_the_approval_model_did_not_allow() -> None:
    assert await _lines(_judged(ASK, ALLOW)) == [
        "[tool run_command] failure: the approval model did not allow it, and nobody "
        "was there to ask",
        "[tool run_command] success",
    ]


async def test_a_call_the_approval_model_passes_on_asks_the_person() -> None:
    out = io.StringIO()
    await chat_loop(_judged(ASK, ALLOW), ["go", "n", "quit"], out)
    assert out.getvalue().count("[approve] run_command") == 1
    assert "failure: permission was not given\n" in out.getvalue()
    assert "[tool run_command] success\n" in out.getvalue()


def test_an_output_stored_in_full_says_so() -> None:
    payload = ToolCallCompletedPayload(
        call_id="c",
        outcome="success",
        artifact_reference="ref",
        duration_seconds=0.0,
    )
    note = outcome_note(payload, tool_name="read_file", refusal=None)
    assert note == "output shortened for the model, the full output is stored"


def test_the_fixed_texts_match_the_runtime() -> None:
    assert WORKSPACE_NOT_BOUND_REASON in _BY_REASON
    assert _CANCELLED == CALL_CANCELLED_REASON
    assert any(map(_INCOMPLETE_INPUT_REASON.startswith, _BY_REASON_START))
    assert _FETCH_CUT == _FETCH_TRUNCATION_MARKER


def test_every_category_and_refusal_has_words() -> None:
    assert set(_BY_CATEGORY) == {category.value for category in ErrorCategory}
    sources = get_args(
        ApprovalResolvedPayload.model_fields["resolution_source"].annotation
    )
    assert set(_BY_REFUSAL) <= set(sources)


async def test_a_tool_stopped_by_an_interrupt_did_not_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow(
        self: object, tool: str, call_input: object, context: object
    ) -> AsyncIterator[AdapterOutput]:
        signal.raise_signal(signal.SIGINT)
        await anyio.sleep(20)
        yield TextBlock(text="never")

    monkeypatch.setattr(InternalToolAdapter, "invoke", slow)
    out = io.StringIO()
    policy = ApprovalPolicy(default="allow")
    host = _host(("read_file", {"path": "a"}), approval=policy)
    with anyio.fail_after(10):
        await chat_loop(host, ["go", "quit"], out)
    assert "[tool read_file] cancelled\n" in out.getvalue()
    assert "failure" not in out.getvalue()


@pytest.mark.parametrize(
    ("answer", "ending"),
    [
        ("approve", "success"),
        ("reject", "not approved, still in plan mode"),
    ],
)
async def test_a_plan_that_was_not_approved_is_not_a_success(
    answer: str, ending: str
) -> None:
    out = io.StringIO()
    host = _host(("exit_plan_mode", {"plan": MARKER}), plan_mode=True)
    await chat_loop(host, ["go", answer, "quit"], out)
    # The question shows the plan and its options between the two parts.
    assert out.getvalue().count(f" {ending}\n") == 1
    assert (" success\n" in out.getvalue()) is (answer == "approve")


async def test_only_the_plan_tool_can_be_not_approved() -> None:
    text = TextBlock(text="plan not approved; remaining in plan mode")
    payload = ToolCallCompletedPayload(
        call_id="c", outcome="success", outputs=[text], duration_seconds=0.0
    )
    assert plan_not_approved(payload, tool_name="exit_plan_mode")
    assert not plan_not_approved(payload, tool_name="read_file")

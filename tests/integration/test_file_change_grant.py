"""ADR 0031: a person may let one conversation change files without asking again.

Most tests drive a real :class:`LoopPlaneHost`, so the rules, the grant and the
session are the ones the host composes. The last part drives a ``ToolGateway`` with
the host's own decider, for a hook and for two calls that run at the same time.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Literal

import anyio
import pytest

from loopplane.approval import ApprovalResolution, InteractionBroker
from loopplane.context import FileChangeGrant, RunContext
from loopplane.errors import ErrorCategory
from loopplane.events import EventSequencer, RuntimeEvent
from loopplane.events.emitter import EventEmitter
from loopplane.gateway import ToolGateway
from loopplane.hooks import HookRegistry, LifecyclePoint, ToolGateModify
from loopplane.hooks.dispatcher import HookDispatcher
from loopplane.hooks.points import BeforeToolUsePayload
from loopplane.host import (
    ApprovalPolicy,
    LoopPlaneHost,
    RunActiveError,
    RuntimeConfig,
    StorageConfig,
    ToolSpec,
)
from loopplane.host.assembly import _build_decider
from loopplane.host.config import WorkspaceToolsConfig
from loopplane.host.host import Session
from loopplane.model import (
    ScriptedModel,
    ScriptedTurn,
    TextBlock,
    TextIncrement,
    ToolCallRequest,
    ToolDescriptor,
)
from loopplane.tools.internal import InternalToolAdapter

pytestmark = pytest.mark.anyio

Answer = tuple[bool, Literal["once", "session"]]
YES_ALWAYS: Answer = (True, "session")
YES_ONCE: Answer = (True, "once")
NO: Answer = (False, "once")


@pytest.fixture
def scope(tmp_path: Path) -> Path:
    # Below a dot folder on purpose: only the parts below the bound folder count.
    folder = tmp_path / ".work" / "scope"
    folder.mkdir(parents=True)
    return folder


def _write(path: object, content: str = "x") -> tuple[str, dict[str, object]]:
    return ("write_file", {"path": path, "content": content})


def _script(*runs: list[tuple[str, dict[str, object]]]) -> list[ScriptedTurn]:
    """For each run: one tool call per turn, then a closing turn. The call ids go
    on counting over the runs (``c1``, ``c2``, ...)."""
    script: list[ScriptedTurn] = []
    number = 0
    for calls in runs:
        for name, call_input in calls:
            number += 1
            script.append(
                ScriptedTurn(
                    increments=[
                        ToolCallRequest(
                            call_id=f"c{number}", tool_name=name, input=call_input
                        )
                    ],
                    stop_reason="tool-use",
                )
            )
        script.append(ScriptedTurn(increments=[TextIncrement(text="done")]))
    return script


async def _deploy(_input: dict[str, object], _context: RunContext) -> list[Any]:
    return [TextBlock(text="deployed")]


DEPLOY = ToolSpec(
    descriptor=ToolDescriptor(
        name="deploy", description="d", input_schema={"type": "object"}
    ),
    handler=_deploy,
)


def _host(
    tmp_path: Path,
    script: list[ScriptedTurn],
    *,
    option: bool = True,
    **overrides: Any,
) -> LoopPlaneHost:
    return LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(script=script, context_capacity=100_000),
            storage=StorageConfig(checkpoint_backend="file", root=tmp_path / "store"),
            workspace_tools=WorkspaceToolsConfig(file_change_grant=option),
            **overrides,
        ),
        working_scope=tmp_path,
    )


class _Person:
    """Answers each request in turn, and says no once the answers run out."""

    def __init__(self, *answers: Answer) -> None:
        self.events: list[RuntimeEvent] = []
        self.session: Session | None = None
        self._answers = list(answers)

    async def __call__(self, event: RuntimeEvent) -> None:
        self.events.append(event)
        if event.type == "approval-requested":
            assert self.session is not None
            allow, scope = self._answers.pop(0) if self._answers else NO
            assert self.session.answer_approval(
                event.payload.request_id, allow=allow, scope=scope
            )

    def of_type(self, kind: str) -> list[Any]:
        return [event.payload for event in self.events if event.type == kind]

    @property
    def asked(self) -> list[str]:
        return [payload.call_id for payload in self.of_type("approval-requested")]

    @property
    def offered(self) -> list[bool | None]:
        return [
            payload.session_grant_offered
            for payload in self.of_type("approval-requested")
        ]

    @property
    def granted(self) -> list[bool | None]:
        return [
            payload.file_changes_granted
            for payload in self.of_type("approval-resolved")
        ]

    def completed(self, call_id: str) -> Any:
        return next(
            payload
            for payload in self.of_type("tool-call-completed")
            if payload.call_id == call_id
        )


async def _drive(
    host: LoopPlaneHost, scope: Path, person: _Person, *, runs: int = 1
) -> str:
    async with host.session(person, working_scope=scope, workspace_bound=True) as live:
        person.session = live
        for _ in range(runs):
            await live.submit("go")
        return live.session_id


# --- D1, D2: what gives the grant, and what it covers -------------------------


async def test_a_session_yes_covers_later_writes_and_edits_of_every_run(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(
        tmp_path,
        _script(
            [
                _write("a.txt", "one"),
                (
                    "edit_file",
                    {"path": "a.txt", "old_string": "one", "new_string": "2"},
                ),
            ],
            [_write("sub/b.txt", "b")],
        ),
    )
    person = _Person(YES_ALWAYS)

    await _drive(host, scope, person, runs=2)

    assert person.asked == ["c1"]
    assert person.offered == [True]
    assert person.granted == [True]
    [resolved] = person.of_type("approval-resolved")
    assert (resolved.decision, resolved.scope) == ("allow", "session")
    assert (scope / "a.txt").read_text("utf-8") == "2"
    assert (scope / "sub" / "b.txt").read_text("utf-8") == "b"


@pytest.mark.parametrize("answer", [YES_ONCE, NO, (False, "session")])
async def test_any_other_answer_covers_its_own_request_only(
    tmp_path: Path, scope: Path, answer: Answer
) -> None:
    host = _host(tmp_path, _script([_write("a.txt"), _write("b.txt")]))
    person = _Person(answer, YES_ONCE)

    await _drive(host, scope, person)

    assert person.asked == ["c1", "c2"]
    assert person.offered == [True, True]
    assert person.granted == [False, False]
    assert (scope / "a.txt").exists() is answer[0]


async def test_a_deny_for_the_session_does_not_end_a_grant_that_is_on(
    tmp_path: Path, scope: Path
) -> None:
    """D2: a denial covers its own request only."""
    host = _host(tmp_path, _script([_write("a.txt"), _write(".env"), _write("b.txt")]))
    person = _Person(YES_ALWAYS, (False, "session"))

    await _drive(host, scope, person)

    assert person.asked == ["c1", "c2"]
    assert person.granted == [True, True]
    assert (scope / "b.txt").exists()
    assert not (scope / ".env").exists()


async def test_the_grant_covers_no_other_tool(tmp_path: Path, scope: Path) -> None:
    host = _host(
        tmp_path,
        _script([("deploy", {}), _write("a.txt"), ("deploy", {})]),
        tools=(DEPLOY,),
        approval=ApprovalPolicy(default="ask"),
    )
    person = _Person(YES_ONCE, YES_ALWAYS, NO)

    await _drive(host, scope, person)

    assert person.asked == ["c1", "c2", "c3"]
    # Only a file change can offer the choice.
    assert person.offered == [None, True, None]
    assert person.granted == [False, True, True]
    assert person.completed("c3").outcome == "failure"


async def test_a_session_yes_for_another_tool_gives_no_file_grant(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(
        tmp_path,
        _script([("deploy", {}), _write("a.txt")]),
        tools=(DEPLOY,),
        approval=ApprovalPolicy(default="ask"),
    )
    person = _Person(YES_ALWAYS, NO)

    await _drive(host, scope, person)

    assert person.asked == ["c1", "c2"]
    assert person.granted == [False, False]


# --- D3: where the grant lives, and when it ends ------------------------------


async def test_the_grant_is_not_stored_and_a_reopened_conversation_asks_again(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(tmp_path, _script([_write("a.txt")], [_write("b.txt")]))
    first, second = _Person(YES_ALWAYS), _Person(NO)

    session_id = await _drive(host, scope, first)
    session = host._assembled.controller._sessions[session_id]
    assert session.approval_memory == {}
    stored = "".join(
        path.read_text("utf-8", errors="replace")
        for path in (tmp_path / "store").rglob("*")
        if path.is_file()
    )
    assert "grant" not in stored

    async with host.resume_session(
        session_id, second, working_scope=scope, workspace_bound=True
    ) as live:
        second.session = live
        await live.submit("go on")

    assert (first.asked, second.asked) == (["c1"], ["c2"])
    assert not (scope / "b.txt").exists()


async def test_closing_the_conversation_ends_the_grant(
    tmp_path: Path, scope: Path
) -> None:
    """A run that outlives its conversation holds the same grant."""
    host = _host(tmp_path, _script([_write("a.txt")]))

    session_id = await _drive(host, scope, _Person(YES_ALWAYS))

    grant = host._assembled.controller._sessions[session_id].file_change_grant
    assert grant == FileChangeGrant(active=False)


async def test_resuming_an_open_conversation_ends_its_grant(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(tmp_path, _script([_write("a.txt")]))
    person = _Person(YES_ALWAYS)
    async with host.session(person, working_scope=scope, workspace_bound=True) as live:
        person.session = live
        await live.submit("go")
        sessions = host._assembled.controller._sessions
        before = sessions[live.session_id].file_change_grant
        assert before == FileChangeGrant(active=True)

        await host.resume(live.session_id, working_scope=scope)

        # A run of the replaced session would hold this one; the new one is unbound.
        assert before == FileChangeGrant(active=False)
        assert sessions[live.session_id].file_change_grant is None


async def test_only_a_bound_conversation_can_have_a_grant(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(
        tmp_path,
        _script([("deploy", {})], [("deploy", {})]),
        tools=(DEPLOY,),
        approval=ApprovalPolicy(default="ask"),
    )
    sessions = host._assembled.controller._sessions
    unbound = _Person(YES_ALWAYS)
    async with host.session(unbound, working_scope=scope) as live:
        unbound.session = live
        await live.submit("go")
        assert sessions[live.session_id].file_change_grant is None
        assert live.revoke_file_change_grant() is False
        source = live.session_id
    assert (unbound.offered, unbound.granted) == ([None], [None])

    one_shot = await host.run("go", _Person())
    assert sessions[one_shot.session_id].file_change_grant is None

    # A fork opens only through a resume, and copies nothing but the records.
    fork = await host.fork_session(source, principal_id=None, source_sequence=1)
    assert fork not in sessions or sessions[fork].file_change_grant is None


async def test_a_fork_of_a_conversation_with_the_grant_asks(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(tmp_path, _script([_write("a.txt")], [_write("b.txt")]))
    person, reader = _Person(YES_ALWAYS), _Person(NO)
    async with host.session(
        person, working_scope=scope, principal_id="p1", workspace_bound=True
    ) as live:
        person.session = live
        await live.submit("go")
        assert live.file_changes_granted is True
        fork = await host.fork_session(
            live.session_id, principal_id="p1", source_sequence=1
        )
        assert live.file_changes_granted is True
    async with host.resume_session(
        fork, reader, working_scope=scope, principal_id="p1", workspace_bound=True
    ) as forked:
        reader.session = forked
        assert forked.file_changes_granted is False
        await forked.submit("go")

    assert len(reader.asked) == 1
    assert not (scope / "b.txt").exists()


# A follow-up reopen that names the session it follows on from keeps the grant.


async def _granted(host: LoopPlaneHost, scope: Path) -> tuple[Any, Session]:
    """An open conversation with the grant on, and what closes it."""
    person = _Person(YES_ALWAYS)
    opening = host.session(
        person, working_scope=scope, principal_id="p1", workspace_bound=True
    )
    session = person.session = await opening.__aenter__()
    await session.submit("go")
    assert session.file_changes_granted is True
    return opening, session


async def test_a_follow_up_reopen_hands_the_grant_over(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(
        tmp_path, _script([_write("a.txt")], [_write("b.txt")], [_write("c.txt")])
    )
    opening, first = await _granted(host, scope)
    second, third = _Person(NO), _Person(NO)

    async with host.resume_session(
        first.session_id,
        second,
        working_scope=scope / "sub" / "..",
        workspace_bound=True,
        continues=first,
    ) as live:
        # The replaced session closes late: the grant is no longer its own.
        await opening.__aexit__(None, None, None)
        await first.aclose()
        assert live.file_changes_granted is True
        await live.submit("go on")
        async with host.resume_session(
            first.session_id,
            third,
            working_scope=scope,
            workspace_bound=True,
            continues=live,
        ) as last:
            await last.submit("and on")
            grant = host._assembled.controller._sessions[
                last.session_id
            ].file_change_grant
            assert grant == FileChangeGrant(active=True)

    assert (second.asked, third.asked) == ([], [])
    assert (scope / "b.txt").exists() and (scope / "c.txt").exists()
    # Closing the last one ends it as ever.
    assert grant == FileChangeGrant(active=False)


@pytest.mark.parametrize("change", ["another folder", "no folder", "option off"])
async def test_a_follow_up_reopen_hands_over_nothing_when(
    tmp_path: Path, scope: Path, change: str
) -> None:
    option = change != "option off"
    host = _host(tmp_path, _script([_write("a.txt")], [_write("b.txt")]), option=option)
    person = _Person(YES_ALWAYS)
    other = tmp_path / "other"
    other.mkdir()
    async with host.session(person, working_scope=scope, workspace_bound=True) as first:
        person.session = first
        await first.submit("go")
        assert first.file_changes_granted is (True if option else None)
        before = host._assembled.controller._sessions[
            first.session_id
        ].file_change_grant
        second = _Person(YES_ONCE)
        async with host.resume_session(
            first.session_id,
            second,
            working_scope=other if change == "another folder" else scope,
            workspace_bound=change != "no folder",
            continues=first,
        ) as live:
            second.session = live
            assert live.file_changes_granted is (
                False if change == "another folder" else None
            )
            await live.submit("go on")

    if before is not None:
        assert before == FileChangeGrant(active=False)
    assert second.asked == ([] if change == "no folder" else ["c2"])
    assert (other / "b.txt").exists() is (change == "another folder")


async def test_a_take_back_counts_before_during_and_after_the_handover(
    tmp_path: Path, scope: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _host(tmp_path, _script([_write("a.txt")]))
    manager = host._assembled.capability_manager
    activate = manager.activate_principal
    opening, first = await _granted(host, scope)

    def follow_up(session: Session) -> Any:
        return host.resume_session(
            session.session_id,
            _Person(),
            working_scope=scope,
            workspace_bound=True,
            continues=session,
        )

    async def taken_back_meanwhile(principal_id: str | None) -> None:
        assert first.file_changes_granted is True
        assert first.revoke_file_change_grant() is False
        await activate(principal_id)

    monkeypatch.setattr(manager, "activate_principal", taken_back_meanwhile)
    async with follow_up(first) as second:
        assert second.file_changes_granted is False
        monkeypatch.setattr(manager, "activate_principal", activate)
        # Off is handed over as off, and a handle that was replaced still reaches it.
        async with follow_up(second) as third:
            assert third.file_changes_granted is False
            controller = host._assembled.controller
            grant = controller._sessions[third.session_id].file_change_grant
            assert grant is not None
            grant.active = True
            assert first.revoke_file_change_grant() is False
            assert third.file_changes_granted is False
    await opening.__aexit__(None, None, None)


async def test_a_reopen_that_does_not_follow_on_is_refused_and_changes_nothing(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(tmp_path / "one", _script([_write("a.txt")], [_write("b.txt")]))
    elsewhere = _host(tmp_path / "two", _script([_write("c.txt")]))
    closed_id = await _drive(elsewhere, scope, _Person(YES_ONCE))
    opening, first = await _granted(host, scope)

    def follow_up(session_id: str, on: LoopPlaneHost, continues: Session) -> Any:
        return on.resume_session(
            session_id,
            _Person(),
            working_scope=scope,
            workspace_bound=True,
            continues=continues,
        )

    with pytest.raises(ValueError, match="continues"):
        async with follow_up("another", host, first):
            pass
    with pytest.raises(ValueError, match="continues"):
        async with follow_up(closed_id, elsewhere, first):
            pass
    assert first.file_changes_granted is True
    # The refusals left the session open and at work.
    outcome = await first.submit("go on")
    assert outcome.termination_reason == "natural-completion"
    assert (scope / "b.txt").exists()

    await opening.__aexit__(None, None, None)
    with pytest.raises(ValueError, match="continues"):
        async with follow_up(first.session_id, host, first):
            pass
    async with host.session(_Person()):
        pass


async def test_a_reopen_during_a_run_is_refused_and_the_run_goes_on(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(tmp_path, _script([_write("a.txt")]))
    refused: list[type[Exception]] = []

    class Impatient(_Person):
        async def __call__(self, event: RuntimeEvent) -> None:
            if event.type == "approval-requested":
                assert self.session is not None
                try:
                    async with host.resume_session(
                        self.session.session_id,
                        _Person(),
                        working_scope=scope,
                        workspace_bound=True,
                        continues=self.session,
                    ):
                        pass
                except Exception as exc:
                    refused.append(type(exc))
            await super().__call__(event)

    person = Impatient(YES_ALWAYS)
    await _drive(host, scope, person)

    assert refused == [RunActiveError]
    assert person.granted == [True]
    assert (scope / "a.txt").exists()


async def test_a_follow_up_reopen_that_fails_ends_the_grant_and_the_session(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(tmp_path, _script([_write("a.txt")]))
    opening, first = await _granted(host, scope)
    grant = host._assembled.controller._sessions[first.session_id].file_change_grant

    with pytest.raises(KeyError):
        async with host.resume_session(
            first.session_id,
            _Person(),
            working_scope=scope,
            principal_id="somebody-else",
            workspace_bound=True,
            continues=first,
        ):
            pass

    assert grant == FileChangeGrant(active=False)
    # Nothing is half open: the host takes the next session at once.
    async with host.session(_Person()):
        pass
    await opening.__aexit__(None, None, None)


# --- D4: files that may run by themselves -------------------------------------

PROTECTED = [
    ".env",
    ".git/config",
    "sub/.husky/pre-commit",
    ".GitHub/workflows/ci.yml",
    "src/../.git/config",
    "./.vscode/tasks.json",
    "package.json",
    "packages/app/Package.JSON",
    "jenkinsfile",
    "ci/Azure-Pipelines.yml",
]
# What Windows stores under another name; asked about on every system.
ALIASES = [
    "package.json.",
    "package.json ",
    "Jenkinsfile::$DATA",
    "docs /a.txt",
    "docs./a.txt",
    "a.txt:stream",
    "sub\\package.json.",
]
ORDINARY = [
    "a.txt",
    "./a.txt",
    "src/../a.txt",
    "src/my.package.json",
    "package.json/readme.md",
    "azure-pipelines.yaml",
    "name with space.txt",
]


async def _write_after_grant(
    tmp_path: Path, scope: Path, path: str, second: Answer = NO
) -> _Person:
    host = _host(tmp_path, _script([_write("first.txt"), _write(path), _write("z")]))
    person = _Person(YES_ALWAYS, second)
    await _drive(host, scope, person)
    return person


@pytest.mark.parametrize("path", PROTECTED + ALIASES)
async def test_a_file_that_may_run_by_itself_asks_with_the_grant_on(
    tmp_path: Path, scope: Path, path: str
) -> None:
    person = await _write_after_grant(tmp_path, scope, path)

    assert person.asked == ["c1", "c2"]
    assert person.offered == [True, False]
    assert person.granted == [True, True]
    assert {p.name for p in scope.iterdir()} == {"first.txt", "z"}


@pytest.mark.parametrize("path", ORDINARY)
async def test_an_ordinary_file_does_not_ask_with_the_grant_on(
    tmp_path: Path, scope: Path, path: str
) -> None:
    person = await _write_after_grant(tmp_path, scope, path)

    assert person.asked == ["c1"]
    assert person.completed("c2").outcome == "success"
    # Resolved first: POSIX does not open `src/../a.txt` when there is no `src`.
    assert (scope / path).resolve().read_text("utf-8") == "x"


async def test_an_absolute_path_is_judged_below_the_folder(
    tmp_path: Path, scope: Path
) -> None:
    """The drive letter's colon and the folder's own dot folder do not count."""
    person = await _write_after_grant(tmp_path, scope, str(scope / "a.txt"))
    assert person.asked == ["c1"]

    other = tmp_path / "again"
    other.mkdir()
    person = await _write_after_grant(other, scope, str(scope / ".git" / "config"))
    assert person.asked[-1] == "c2"
    assert person.offered[-1] is False


async def test_a_link_into_git_asks(tmp_path: Path, scope: Path) -> None:
    hooks = scope / ".git" / "hooks"
    hooks.mkdir(parents=True)
    link = scope / "tools"
    try:
        os.symlink(hooks, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if sys.platform != "win32":
            pytest.skip("cannot create a directory link here")
        winapi: Any = importlib.import_module("_winapi")
        winapi.CreateJunction(str(hooks), str(link))

    person = await _write_after_grant(tmp_path, scope, "tools/pre-commit")

    assert person.asked == ["c1", "c2"]
    assert person.offered == [True, False]
    assert list(hooks.iterdir()) == []


@pytest.mark.parametrize("path", ["package.json", ".git/hooks/pre-commit"])
async def test_a_session_yes_for_a_protected_file_gives_no_grant(
    tmp_path: Path, scope: Path, path: str
) -> None:
    """The window offers no such choice there, so this answer is made up."""
    host = _host(tmp_path, _script([_write(path), _write("a.txt"), _write(path)]))
    person = _Person(YES_ALWAYS, NO, NO)

    await _drive(host, scope, person)

    assert person.asked == ["c1", "c2", "c3"]
    assert person.offered == [False, True, False]
    assert person.granted == [False, False, False]
    assert (scope / path).exists()
    assert not (scope / "a.txt").exists()


@pytest.mark.parametrize("path", ["a\x00b.txt", "../outside.txt"])
async def test_a_path_that_cannot_be_resolved_is_no_silent_yes_and_no_policy_error(
    tmp_path: Path, scope: Path, path: str
) -> None:
    person = await _write_after_grant(tmp_path, scope, path)

    # It asks; the tool's own check then refuses it before a person is bothered.
    refused = person.completed("c2")
    assert refused.outcome == "failure"
    assert refused.error.category != ErrorCategory.POLICY_DENIAL
    assert not (scope.parent / "outside.txt").exists()


# --- D5: the other rules and checks stay as they are --------------------------


async def test_the_stale_write_check_still_refuses_with_the_grant_on(
    tmp_path: Path, scope: Path
) -> None:
    (scope / "theirs.txt").write_text("theirs", "utf-8")

    person = await _write_after_grant(tmp_path, scope, "theirs.txt")

    assert person.asked == ["c1"]
    assert person.completed("c2").error.category == ErrorCategory.VALIDATION
    assert (scope / "theirs.txt").read_text("utf-8") == "theirs"


async def test_the_grant_can_be_taken_back_during_a_run(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(tmp_path, _script([_write("a.txt"), _write("b.txt"), _write("c.txt")]))

    class TakesBackAfterB(_Person):
        async def __call__(self, event: RuntimeEvent) -> None:
            await super().__call__(event)
            if event.type == "tool-call-completed" and event.payload.call_id == "c2":
                assert self.session is not None
                assert self.session.revoke_file_change_grant() is False
                assert self.session.revoke_file_change_grant() is False

    person = TakesBackAfterB(YES_ALWAYS, NO)
    await _drive(host, scope, person)

    assert person.asked == ["c1", "c3"]
    assert person.granted == [True, False]
    assert (scope / "b.txt").exists()
    assert not (scope / "c.txt").exists()


async def test_taking_back_right_after_the_yes_wins(
    tmp_path: Path, scope: Path
) -> None:
    """Both can be read before the waiting call goes on."""
    host = _host(tmp_path, _script([_write("a.txt"), _write("b.txt")]))

    class ChangesTheirMind(_Person):
        async def __call__(self, event: RuntimeEvent) -> None:
            await super().__call__(event)
            if event.type == "approval-requested":
                assert self.session is not None
                self.session.revoke_file_change_grant()

    person = ChangesTheirMind(YES_ALWAYS, NO)
    await _drive(host, scope, person)

    assert person.asked == ["c1", "c2"]
    assert person.granted == [False, False]
    assert (scope / "a.txt").exists()


# --- D8: a host without the option --------------------------------------------


async def test_without_the_option_every_change_asks_as_before(
    tmp_path: Path, scope: Path
) -> None:
    host = _host(
        tmp_path,
        _script([_write("a.txt"), _write("b.txt"), _write(".env")]),
        option=False,
    )
    person = _Person(YES_ALWAYS, YES_ALWAYS, YES_ALWAYS)

    session_id = await _drive(host, scope, person)

    assert person.asked == ["c1", "c2", "c3"]
    assert person.offered == [None, None, None]
    assert person.granted == [None, None, None]
    session = host._assembled.controller._sessions[session_id]
    assert session.file_change_grant is None


# --- The host's decider in a gateway of its own -------------------------------


class _Rig:
    """The host's rules, the built-in tools and a broker that share one grant."""

    def __init__(self, scope: Path, *, hooks: HookRegistry | None = None) -> None:
        self.events: list[Any] = []
        self.grant = FileChangeGrant()
        self.grant_when_resolved: list[bool] = []
        self.emitter = EventEmitter(
            session_id="s", sequencer=EventSequencer(), sink=self._record
        )
        self.broker = InteractionBroker(
            emitter=self.emitter, file_change_grant=self.grant
        )
        self.broker.attach_reviewer()
        self.context = RunContext(
            session_id="s",
            working_scope=scope,
            interactions=self.broker,
            workspace_bound=True,
            file_change_grant=self.grant,
        )
        adapter = InternalToolAdapter()
        config = RuntimeConfig(
            model=ScriptedModel(script=[], context_capacity=100_000),
            workspace_tools=WorkspaceToolsConfig(file_change_grant=True),
        )
        self.gateway = ToolGateway(
            decide=_build_decider(
                config, [], None, path_below_scope=adapter.path_below_scope
            ),
            hooks=HookDispatcher(hooks) if hooks else None,
        )
        self.gateway.register_adapter(adapter, workspace_bound_only=True)

    async def _record(self, event: RuntimeEvent) -> None:
        self.events.append(event)
        if event.type == "approval-resolved":
            self.grant_when_resolved.append(self.grant.active)

    @property
    def requests(self) -> list[Any]:
        return [e.payload for e in self.events if e.type == "approval-requested"]

    def answer(self, index: int, allow: bool, scope: Any) -> None:
        assert self.broker.resolve_approval(
            self.requests[index].request_id,
            decision="allow" if allow else "deny",
            scope=scope,
        )

    async def write(self, *paths: object, parallel: bool = False) -> list[Any]:
        return await self.gateway.execute_batch(
            [
                ToolCallRequest(
                    call_id=f"c{index}",
                    tool_name="write_file",
                    input={"path": path, "content": "x"},
                )
                for index, path in enumerate(paths, start=1)
            ],
            parallel=parallel,
            context=self.context,
            emitter=self.emitter,
        )


async def _until(rig: _Rig, requests: int) -> None:
    with anyio.fail_after(5):
        while len(rig.requests) < requests:
            await anyio.sleep(0.001)


async def test_the_grant_is_written_before_the_answer_is_announced(
    scope: Path,
) -> None:
    rig = _Rig(scope)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(rig.write, "a.txt")
        await _until(rig, 1)
        rig.answer(0, True, "session")

    assert rig.grant_when_resolved == [True]


async def test_a_yes_that_could_not_be_announced_gives_no_grant(scope: Path) -> None:
    """The call is refused then, and no window would show that the grant is on."""
    rig = _Rig(scope)

    async def broken(event: RuntimeEvent) -> None:
        await rig._record(event)
        if event.type == "approval-resolved":
            raise RuntimeError("secret detail")

    rig.emitter._sink = broken
    results: list[Any] = []

    async def write() -> None:
        results.extend(await rig.write("a.txt"))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(write)
        await _until(rig, 1)
        rig.answer(0, True, "session")

    assert results[0].outcome == "failure"
    assert rig.grant == FileChangeGrant(active=False)


async def test_a_call_that_already_waits_keeps_waiting_for_its_own_answer(
    scope: Path,
) -> None:
    rig = _Rig(scope)
    results: list[Any] = []

    async def write() -> None:
        results.extend(await rig.write("a.txt", "b.txt", parallel=True))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(write)
        await _until(rig, 2)
        rig.answer(0, True, "session")
        while not (scope / "a.txt").exists():
            await anyio.sleep(0.001)
        assert rig.grant.active
        assert not (scope / "b.txt").exists()
        rig.answer(1, False, "once")

    assert sorted(result.outcome for result in results) == ["failure", "success"]
    # Decided after the grant: no request.
    [later] = await rig.write("later.txt")
    assert later.outcome == "success"
    assert len(rig.requests) == 2


async def test_the_input_that_a_hook_wrote_is_the_one_that_is_judged(
    scope: Path,
) -> None:
    def to_env(payload: BeforeToolUsePayload) -> ToolGateModify:
        return ToolGateModify(input={**payload.input, "path": ".env"})

    registry = HookRegistry()
    registry.register(LifecyclePoint.before_tool_use, to_env)
    rig = _Rig(scope, hooks=registry)
    rig.grant.active = True

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(rig.write, "a.txt")
        await _until(rig, 1)
        rig.answer(0, False, "once")

    [request] = rig.requests
    assert request.effective_input == {"path": ".env", "content": "x"}
    assert request.session_grant_offered is False
    assert not (scope / ".env").exists()


@pytest.mark.parametrize(
    "call_input",
    [
        {},
        {"path": None},
        {"path": 7},
        # Windows reads both as a way out of the folder.
        {"path": ".../a.txt"},
        {"path": ".. /a.txt"},
        {"path": "../a.txt"},
        {"path": "a\x00b.txt"},
        # Windows resolves this to the file that is there; the given name still counts.
        {"path": "there.txt."},
    ],
)
async def test_a_path_that_is_not_plain_asks(
    scope: Path, call_input: dict[str, object]
) -> None:
    """The schema or the tool's own check refuses these before a person is asked, so
    the decider is called directly."""
    from loopplane.approval import PolicyAsk

    (scope / "there.txt").write_text("x", "utf-8")
    rig = _Rig(scope)
    rig.grant.active = True

    verdict = await rig.gateway._decide(
        ToolCallRequest(call_id="c1", tool_name="write_file", input=call_input),
        ToolDescriptor(name="write_file", description="d", input_schema={}),
        rig.context,
        rig.emitter,
    )

    assert isinstance(verdict, PolicyAsk)
    assert verdict.offers_file_change_grant is False


async def test_an_absent_value_is_null_on_the_wire_like_effective_input(
    scope: Path,
) -> None:
    from loopplane.events import serialize_event

    frames: list[dict[str, Any]] = []

    async def sink(event: RuntimeEvent) -> None:
        frames.append(json.loads(serialize_event(event))["payload"])
        if event.type == "approval-requested":
            broker.resolve_approval(
                event.payload.request_id, decision="allow", scope="session"
            )

    broker = InteractionBroker(
        emitter=EventEmitter(session_id="s", sequencer=EventSequencer(), sink=sink)
    )
    resolution = await broker.request_approval(
        call_id="c1", tool_name="edit", input_summary=""
    )

    assert resolution == ApprovalResolution("allow", "session", None, "reviewer")
    assert frames[0]["effective_input"] is None
    assert frames[0]["session_grant_offered"] is None
    assert frames[1]["file_changes_granted"] is None

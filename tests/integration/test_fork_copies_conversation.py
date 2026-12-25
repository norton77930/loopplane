"""A fork holds the earlier messages and stands alone (ADR 0029 D11 to D14).

Real host and stores; only the model is scripted. The web and desktop sides are in
``test_webapi_fork.py`` and ``test_desktop_sidecar.py``.
"""

from __future__ import annotations

import errno
import subprocess
import sys
import textwrap
from datetime import UTC, datetime, timedelta
from pathlib import Path

import anyio
import pytest

from loopplane.artifacts import store as artifact_store_module
from loopplane.checkpoint import (
    AssistantMessageRecord,
    CheckpointRecord,
    FileCheckpointStore,
    ReplacementDecisionRecord,
    SessionMetaRecord,
    TerminationRecord,
    ToolResultRecord,
    UserInputRecord,
)
from loopplane.host import (
    ForkRefusedError,
    ForkUnsupportedError,
    LoopPlaneHost,
    RuntimeConfig,
    SessionMessage,
)
from loopplane.model.content import ImageBlock, TextBlock, ToolCallBlock
from tests.integration.webapi_reopen_helpers import (
    FolderTool,
    TalkingModel,
    make_host,
)

pytestmark = pytest.mark.anyio

_BIG = "large " * 20_000  # stored as an artifact
_HALF = "half " * 12_000  # two of these are over the budget below
_REPOSITORY = Path(__file__).parents[2]


@pytest.fixture(params=["file", "sqlite"])
def backend(request: pytest.FixtureRequest) -> str:
    return str(request.param)


async def _discard(_event: object) -> None:
    return None


def _host(
    root: Path, backend: str, model: TalkingModel | None = None, **config: object
) -> LoopPlaneHost:
    return make_host(
        root,
        model or TalkingModel(),
        backend=backend,
        replacement_budget=100_000,
        tools=(FolderTool().spec,),
        **config,
    )


async def _talk(
    host: LoopPlaneHost, root: Path, *prompts: str, session_id: str | None = None
) -> str:
    """Say the prompts in one conversation. "use note" reads the note, which a prompt
    before a colon writes: "large: use note"."""

    opened = (
        host.session(_discard, principal_id="alice")
        if session_id is None
        else host.resume_session(session_id, _discard, working_scope=root)
    )
    async with opened as session:
        for prompt in prompts:
            size, _, rest = prompt.rpartition(": ")
            if size:
                note = {"large": _BIG, "half": _HALF}[size]
                (root / "note.txt").write_text(note, encoding="utf-8")
            await session.submit(rest)
        return session.session_id


def _records(host: LoopPlaneHost, session_id: str) -> list[CheckpointRecord]:
    store = host._assembled.checkpoint_store
    assert store is not None
    records, problems = store.load(session_id)
    assert problems == []
    return records


def _said(host: LoopPlaneHost, session_id: str) -> list[str]:
    """The person's messages and the endings, in order."""
    said: list[str] = []
    for item in host.list_session_messages(session_id) or ():
        if not isinstance(item, SessionMessage):
            said.append(item.termination_reason)
        elif item.role == "user":
            said.append(item.blocks[0].text)  # type: ignore[union-attr]
    return said


def _position(host: LoopPlaneHost, session_id: str, text: str) -> int:
    return next(
        item.position
        for item in host.list_session_messages(session_id) or ()
        if isinstance(item, SessionMessage)
        and any(getattr(block, "text", None) == text for block in item.blocks)
    )


async def _fork(host: LoopPlaneHost, source: str, position: int, **new: str) -> str:
    return await host.fork_session(
        source, principal_id="alice", source_sequence=position, **new
    )


def _sessions(host: LoopPlaneHost) -> set[str]:
    return {summary.session_id for summary in host.list_sessions()}


def _files(root: Path) -> dict[str, bytes]:
    """Everything on the disk but the SQLite database, which both share."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and "sqlite3" not in path.name
    }


async def test_a_fork_copies_the_records_and_the_files_of_whole_runs(
    tmp_path: Path, backend: str
) -> None:
    host = _host(tmp_path, backend)
    source = await _talk(
        host,
        tmp_path,
        "one",
        "large: use note",
        "half: use note",
        "half: use note",
        "large: use note",
    )
    await host.set_session_title(source, "The source")
    before = _records(host, source)
    files = _files(tmp_path / "store" / source)
    fourth = [r for r in before if isinstance(r, UserInputRecord)][3]
    end = next(
        i
        for i, record in enumerate(before)
        if i > before.index(fourth) and isinstance(record, TerminationRecord)
    )
    copied = [r for r in before[: end + 1] if not isinstance(r, SessionMetaRecord)]

    fork = await _fork(host, source, fourth.sequence)

    records = _records(host, fork)
    assert [record.sequence for record in records] == [*range(1, len(records) + 1)]
    *messages, own = records
    assert [
        record.model_copy(update={"session_id": source, "sequence": old.sequence})
        for record, old in zip(messages, copied, strict=True)
    ] == copied
    assert {record.session_id for record in records} == {fork}

    assert isinstance(own, SessionMetaRecord)
    assert own.payload.principal_id == "alice"
    assert own.payload.label == "The source"
    assert own.payload.forked_from_session_id == source
    assert own.payload.forked_from_sequence == fourth.sequence
    (summary,) = [s for s in host.list_sessions() if s.session_id == fork]
    assert summary.forked_from_sequence == fourth.sequence

    # The large result and the replaced one, but not the one of the fifth run.
    results = [r for r in messages if isinstance(r, ToolResultRecord)]
    decisions = [r for r in messages if isinstance(r, ReplacementDecisionRecord)]
    references = {
        *(r.payload.block.artifact_reference for r in results),
        *(r.payload.artifact_reference for r in decisions),
    } - {None}
    assert len(references) == 2
    assert len(decisions) == 1
    artifacts = host._assembled.artifact_store
    assert artifacts is not None
    for reference in references:
        assert reference is not None
        original = artifacts.metadata(source, reference)
        copy = artifacts.metadata(fork, reference)
        assert original is not None
        assert copy is not None
        assert copy.session_id == fork
        assert (copy.call_id, copy.size) == (original.call_id, original.size)
        content = host.retrieve_artifact(fork, reference)
        assert content == host.retrieve_artifact(source, reference)
        assert content in (_BIG, _HALF)
    fork_files = _files(tmp_path / "store" / fork)
    assert len([name for name in fork_files if name.startswith("artifacts/")]) == 4

    # The source is untouched, and the two live apart.
    assert _records(host, source) == before
    assert _files(tmp_path / "store" / source) == files
    host.delete_session(source)
    assert _records(host, fork) == records
    assert _files(tmp_path / "store" / fork) == fork_files
    again = await _fork(host, fork, 0)
    host.delete_session(fork)
    assert (
        _said(host, again)
        == ["one", "natural-completion"]
        + [
            "use note",
            "natural-completion",
        ]
        * 3
    )
    reference = next(iter(references))
    assert host.retrieve_artifact(again, str(reference)) in (_BIG, _HALF)


async def test_the_model_gets_the_copied_messages(tmp_path: Path, backend: str) -> None:
    """At once in the same process, and after a restart from the records alone."""

    host = _host(tmp_path, backend)
    source = await _talk(host, tmp_path, "one", "half: use note", "three")
    fork = await _fork(host, source, _position(host, source, "use note"))
    expected = [
        ("user", ["one"]),
        ("assistant", ["ok"]),
        ("user", ["use note"]),
        ("assistant", []),
        ("user", []),
        ("assistant", ["ok"]),
        ("user", ["after"]),
    ]
    assert [entry.role for entry in host.history_snapshot(fork)] == [
        role for role, _ in expected[:-1]
    ]

    model = TalkingModel()
    restarted = _host(tmp_path, backend, model)
    await _talk(restarted, tmp_path, "after", session_id=fork)

    assert model.last_request() == expected
    assert _said(restarted, fork)[-2:] == ["after", "natural-completion"]
    assert _said(restarted, source)[-2:] == ["three", "natural-completion"]


async def test_everything_finished_and_a_position_that_is_refused(
    tmp_path: Path, backend: str
) -> None:
    host = _host(tmp_path, backend)
    source = await _talk(host, tmp_path, "one", "two")
    await host.set_session_starred(source, True)
    records = _records(host, source)
    star = records[-1].sequence

    assert _said(host, await _fork(host, source, 0)) == _said(host, source)
    assert _said(host, await _fork(host, source, star)) == _said(host, source)
    empty = await _fork(host, source, records[0].sequence)
    assert [r.record_kind for r in _records(host, empty)] == ["session-meta"]
    assert host.history_snapshot(empty) == ()

    before = _sessions(host), _files(tmp_path)
    with pytest.raises(ForkRefusedError):
        await _fork(host, source, star + 1)
    for who, conversation in (("bob", source), ("alice", "never-existed")):
        with pytest.raises(KeyError):
            await host.fork_session(conversation, principal_id=who, source_sequence=0)
    assert (_sessions(host), _files(tmp_path)) == before


async def test_a_fork_while_the_last_run_goes(tmp_path: Path, backend: str) -> None:
    model = TalkingModel()
    host = _host(tmp_path, backend, model)
    source = await _talk(host, tmp_path, "one")
    async with (
        host.resume_session(source, _discard, working_scope=tmp_path) as session,
        anyio.create_task_group() as group,
    ):
        group.start_soon(session.submit, "slow")
        await model.started.wait()
        records = _records(host, source)
        sessions = _sessions(host)
        running = _position(host, source, "slow")

        with pytest.raises(ForkRefusedError):
            await _fork(host, source, running)
        assert _sessions(host) == sessions

        for position in (0, _position(host, source, "one")):
            fork = await _fork(host, source, position)
            assert _said(host, fork) == ["one", "natural-completion"]
        assert _records(host, source) == records
        model.release.set()

    assert _said(host, source)[-2:] == ["slow", "natural-completion"]
    fork = await _fork(host, source, running)
    assert _said(host, fork) == _said(host, source)


async def _written_by_hand(
    host: LoopPlaneHost, session_id: str, records: list[tuple[type, dict[str, object]]]
) -> None:
    store = host._assembled.checkpoint_store
    assert store is not None
    start = datetime(2026, 12, 1, tzinfo=UTC)
    for number, (kind, payload) in enumerate(records, start=1):
        await store.append(
            kind(
                session_id=session_id,
                sequence=number,
                recorded_at=start + timedelta(seconds=number),
                payload=payload,
            )
        )


_ENTRY = (
    SessionMetaRecord,
    {"created_at": datetime(2026, 12, 1, tzinfo=UTC), "principal_id": "alice"},
)


def _message(text: str) -> tuple[type, dict[str, object]]:
    return UserInputRecord, {"blocks": [TextBlock(text=text)]}


_CALL = (
    AssistantMessageRecord,
    {"blocks": [ToolCallBlock(call_id="c1", tool_name="note", input={})]},
)
_ANSWER = (AssistantMessageRecord, {"blocks": [TextBlock(text="yes")]})
_END = (TerminationRecord, {"reason": "natural-completion", "turns_taken": 1})


async def test_runs_that_a_killed_server_left(tmp_path: Path, backend: str) -> None:
    host = _host(tmp_path, backend)
    await _written_by_hand(
        host,
        "s1",
        [
            _ENTRY,
            _message("killed"),
            _CALL,
            _message("later"),
            _ANSWER,
            _END,
            _message("killed again"),
        ],
    )

    middle = await _fork(host, "s1", 3)
    assert _said(host, middle) == ["killed"]
    # The call without a result is repaired in the history, as after a restart.
    assert [entry.role for entry in host.history_snapshot(middle)] == [
        "user",
        "assistant",
        "user",
    ]
    everything = await _fork(host, "s1", 0)
    assert _said(host, everything) == ["killed", "later", "natural-completion"]
    with pytest.raises(ForkRefusedError):
        await _fork(host, "s1", 7)


async def test_pictures_come_with_the_copy(tmp_path: Path, backend: str) -> None:
    host = _host(tmp_path, backend)
    picture = ImageBlock(format="png", media="iVBORw0KGgo=")
    await _written_by_hand(
        host,
        "s1",
        [_ENTRY, (UserInputRecord, {"blocks": [picture]}), _ANSWER, _END],
    )

    fork = await _fork(host, "s1", 2)
    host.delete_session("s1")

    record = _records(host, fork)[0]
    assert isinstance(record, UserInputRecord)
    assert record.payload.blocks == [picture]


async def test_a_corrupt_line_costs_the_copy_no_more_than_the_source(
    tmp_path: Path,
) -> None:
    events: list[object] = []

    async def keep(event: object) -> None:
        events.append(event)

    host = _host(tmp_path, "file")
    source = await _talk(host, tmp_path, "one", "two", "three")
    lines = (tmp_path / "store" / source / "records.jsonl").read_text("utf-8")
    kept = lines.splitlines()
    lost = next(i for i, line in enumerate(kept) if '"two"' in line)
    kept[lost] = "{not a record"
    (tmp_path / "store" / source / "records.jsonl").write_text(
        "\n".join(kept) + "\n", encoding="utf-8", newline="\n"
    )

    first = await _fork(host, source, _position(host, source, "one"))
    assert _said(host, first) == ["one", "natural-completion"]
    everything = await _fork(host, source, 0)
    assert _said(host, everything) == [
        "one",
        "natural-completion",
        "natural-completion",
        "three",
        "natural-completion",
    ]
    assert _said(host, everything) == _said(host, source)
    # The copy itself is sound.
    _records(host, everything)


@pytest.mark.parametrize("reason", ["no storage", "a store without the method"])
async def test_a_host_that_cannot_store_a_fork_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    if reason == "no storage":
        host = LoopPlaneHost(
            RuntimeConfig(model=TalkingModel()), working_scope=tmp_path
        )
    else:
        monkeypatch.delattr(FileCheckpointStore, "write_new_session")
        host = _host(tmp_path, "file")
    source = await _talk(host, tmp_path, "one")

    with pytest.raises(ForkUnsupportedError):
        await _fork(host, source, 0)

    assert _sessions(host) == {source}


async def test_the_search_finds_a_fork_by_its_copied_text(
    tmp_path: Path, backend: str
) -> None:
    host = _host(tmp_path, backend)
    source = await _talk(host, tmp_path, "about herons", "about geese")
    fork = await _fork(host, source, _position(host, source, "about herons"))

    # In the process that made it, and from the records alone.
    for searched in (host, _host(tmp_path, backend)):
        found = {
            text: {item.session_id for item in searched.search_sessions(text, "alice")}
            for text in ("herons", "geese")
        }
        assert found == {"herons": {source, fork}, "geese": {source}}


async def test_the_audit_of_a_fork_has_only_its_own_turns(
    tmp_path: Path, backend: str
) -> None:
    host = _host(tmp_path, backend)
    source = await _talk(host, tmp_path, "one", "two")
    audit = host.list_turn_audit(source)
    assert [entry.turn_ordinal for entry in audit] == [1, 2]

    fork = await _fork(host, source, 0)
    assert host.list_turn_audit(fork) == ()

    await _talk(host, tmp_path, "mine", session_id=fork)
    (own,) = host.list_turn_audit(fork)
    assert (own.turn_ordinal, own.state) == (1, "completed")
    assert host.list_turn_audit(source) == audit


# --- Faults ----------------------------------------------------------------------


async def test_an_error_while_files_are_copied_leaves_no_fork(
    tmp_path: Path, backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _host(tmp_path, backend)
    source = await _talk(host, tmp_path, "large: use note", "large: use note")
    before = _sessions(host), _files(tmp_path)
    copy = artifact_store_module._copy_artifact
    copied: list[str] = []

    def failing(source: Path, target: Path, reference: str, session_id: str) -> None:
        if copied:
            raise OSError(errno.ENOSPC, "no space left")
        copy(source, target, reference, session_id)
        copied.append(session_id)

    monkeypatch.setattr(artifact_store_module, "_copy_artifact", failing)

    with pytest.raises(OSError, match="no space left"):
        await _fork(host, source, 0)

    assert copied
    assert (_sessions(host), _files(tmp_path)) == before
    with pytest.raises(KeyError):
        host.history_snapshot(copied[0])


async def test_a_cancellation_while_files_are_copied_leaves_no_fork(
    tmp_path: Path, backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _host(tmp_path, backend)
    source = await _talk(host, tmp_path, "large: use note", "large: use note")
    before = _sessions(host), _files(tmp_path)
    copy = artifact_store_module._copy_artifact
    copied: list[str] = []

    with anyio.CancelScope() as request:

        def cancelled_after_one(
            source_folder: Path, target: Path, reference: str, session_id: str
        ) -> None:
            copy(source_folder, target, reference, session_id)
            copied.append(session_id)
            anyio.from_thread.run_sync(request.cancel)

        monkeypatch.setattr(
            artifact_store_module, "_copy_artifact", cancelled_after_one
        )
        await _fork(host, source, 0)

    assert request.cancelled_caught
    assert len(copied) == 1
    assert (_sessions(host), _files(tmp_path)) == before


@pytest.mark.parametrize("deleted", ["source", "fork"])
async def test_a_deletion_while_files_are_copied_leaves_no_half_fork(
    tmp_path: Path, backend: str, monkeypatch: pytest.MonkeyPatch, deleted: str
) -> None:
    host = _host(tmp_path, backend)
    source = await _talk(host, tmp_path, "large: use note", "large: use note")
    copy = artifact_store_module._copy_artifact
    reached = anyio.Event()
    forks: list[str] = []

    def delete_between(
        source_folder: Path, target: Path, reference: str, session_id: str
    ) -> None:
        if not forks:
            forks.append(session_id)
            anyio.from_thread.run_sync(
                host.delete_session, source if deleted == "source" else session_id
            )
            anyio.from_thread.run_sync(reached.set)
        copy(source_folder, target, reference, session_id)

    monkeypatch.setattr(artifact_store_module, "_copy_artifact", delete_between)

    with pytest.raises(KeyError):
        await _fork(host, source, 0)

    assert reached.is_set()
    assert _sessions(host) == (set() if deleted == "source" else {source})
    assert _files(tmp_path / "store" / forks[0]) == {}


_KILLED_BEFORE_THE_FILES = """
    import os, sys
    from pathlib import Path

    import anyio

    from loopplane.artifacts import store
    from tests.integration.webapi_reopen_helpers import TalkingModel, make_host

    store._copy_artifact = lambda *_: os._exit(17)
    root, backend, source = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    host = make_host(root, TalkingModel(), backend=backend)


    async def fork():
        await host.fork_session(source, principal_id="alice", source_sequence=0)


    anyio.run(fork)
"""


async def test_a_process_that_ends_before_the_files_leaves_a_fork_to_delete(
    tmp_path: Path, backend: str
) -> None:
    host = _host(tmp_path, backend)
    source = await _talk(host, tmp_path, "large: use note")
    script = textwrap.dedent(_KILLED_BEFORE_THE_FILES)
    ended = await anyio.to_thread.run_sync(
        lambda: subprocess.run(
            [sys.executable, "-c", script, str(tmp_path), backend, source],
            cwd=_REPOSITORY,
            capture_output=True,
            timeout=60,
            check=False,
        )
    )
    assert ended.returncode == 17, ended.stderr

    restarted = _host(tmp_path, backend)
    (fork,) = _sessions(restarted) - {source}
    assert _said(restarted, fork) == ["use note", "natural-completion"]
    result = next(
        record
        for record in _records(restarted, fork)
        if isinstance(record, ToolResultRecord)
    )
    reference = result.payload.block.artifact_reference
    assert reference is not None
    assert restarted.retrieve_artifact(fork, reference) is None

    restarted.delete_session(fork)
    assert _sessions(restarted) == {source}
    assert restarted.retrieve_artifact(source, reference) == _BIG


async def test_two_forks_at_once_are_two_whole_conversations(
    tmp_path: Path, backend: str
) -> None:
    host = _host(tmp_path, backend)
    source = await _talk(host, tmp_path, "large: use note", "two")
    async with anyio.create_task_group() as group:
        for title in ("a", "b"):
            group.start_soon(lambda name=title: _fork(host, source, 0, title=name))

    forks = [s for s in host.list_sessions() if s.session_id != source]
    assert sorted(str(summary.label) for summary in forks) == ["a", "b"]
    for summary in forks:
        assert _said(host, summary.session_id) == _said(host, source)

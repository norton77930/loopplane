"""Which records a fork copies (ADR 0029 D11): whole runs, up to the end of the one
that holds the chosen record."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from loopplane.checkpoint import (
    AssistantMessageRecord,
    CheckpointRecord,
    ReplacementDecisionRecord,
    SessionMetaRecord,
    TerminationRecord,
    ToolResultRecord,
    UserInputRecord,
)
from loopplane.checkpoint.fork import records_to_fork
from loopplane.model.content import TextBlock, ToolCallBlock, ToolResultBlock

_T0 = datetime(2026, 12, 26, tzinfo=UTC)


def _record(kind: str, sequence: int) -> CheckpointRecord:
    common = {"session_id": "s1", "sequence": sequence, "recorded_at": _T0}
    if kind == "m":
        return SessionMetaRecord(**common, payload={"created_at": _T0})
    if kind == "u":
        return UserInputRecord(**common, payload={"blocks": [TextBlock(text="hi")]})
    if kind == "a":
        return AssistantMessageRecord(
            **common, payload={"blocks": [TextBlock(text="yes")]}
        )
    if kind == "c":
        call = ToolCallBlock(call_id="c1", tool_name="note", input={})
        return AssistantMessageRecord(**common, payload={"blocks": [call]})
    if kind == "r":
        result = ToolResultBlock(call_id="c1", outcome="success", outputs=[])
        return ToolResultRecord(**common, payload={"block": result})
    if kind == "d":
        return ReplacementDecisionRecord(
            **common,
            payload={
                "artifact_reference": "0" * 32,
                "replaced_call_id": "c1",
                "preview": "",
                "decided_at": _T0,
            },
        )
    return TerminationRecord(
        **common, payload={"reason": "natural-completion", "turns_taken": 1}
    )


def _copied(records: list[CheckpointRecord], position: int) -> list[int] | None:
    copied = records_to_fork(records, position)
    return None if copied is None else [record.sequence for record in copied]


# One letter per record, numbered from 1: m the conversation's own entry (also a
# rename or a star), u the person's message, a an answer, c a tool call, r its result,
# d a replacement decision, t how the run ended.
@pytest.mark.parametrize(
    ("kinds", "position", "expected"),
    [
        # Every record of a run gives the whole run, and nothing after it.
        ("muatuat", 2, [2, 3, 4]),
        ("muatuat", 3, [2, 3, 4]),
        ("muatuat", 4, [2, 3, 4]),
        ("muatuat", 5, [2, 3, 4, 5, 6, 7]),
        ("mucrdatuat", 4, [2, 3, 4, 5, 6, 7]),
        ("mucrdatuat", 5, [2, 3, 4, 5, 6, 7]),
        # 0 is everything finished.
        ("muatuat", 0, [2, 3, 4, 5, 6, 7]),
        ("muatu", 0, [2, 3, 4]),
        ("m", 0, []),
        ("", 0, []),
        # The number of an own entry is everything finished before it.
        ("muatuat", 1, []),
        ("muatmuat", 5, [2, 3, 4]),
        ("mumat", 3, []),
        ("mumat", 4, [2, 4, 5]),
        # A fork has its entry after the copy.
        ("uatmuat", 4, [1, 2, 3]),
        ("uatmuat", 0, [1, 2, 3, 5, 6, 7]),
        # A run that a killed server left is over when a later message follows.
        ("mucuat", 2, [2, 3]),
        ("mucuat", 0, [2, 3, 4, 5, 6]),
        ("mucmuat", 4, [2, 3]),
        # The last run without an ending is not over.
        ("muatuc", 5, None),
        ("muatuc", 6, None),
        ("muatuc", 0, [2, 3, 4]),
        ("muatum", 6, [2, 3, 4]),
        # A number that names nothing.
        ("muat", 5, None),
        ("muat", -1, None),
        ("", 1, None),
        # A prompt that a hook blocked leaves an ending without a message. It belongs
        # to no other run.
        ("muattuat", 3, [2, 3, 4]),
        ("muattuat", 5, [2, 3, 4, 5]),
        ("mt", 2, [2]),
        # An earlier run that was still ending wrote its own ending into the next one:
        # the answer after it still belongs to the message.
        ("mucutat", 4, [2, 3, 4, 5, 6, 7]),
        ("mucutcrat", 4, [2, 3, 4, 5, 6, 7, 8, 9]),
        ("mucuta", 4, None),
    ],
)
def test_a_fork_copies_whole_runs(
    kinds: str, position: int, expected: list[int] | None
) -> None:
    records = [_record(kind, number) for number, kind in enumerate(kinds, start=1)]

    assert _copied(records, position) == expected


def test_an_answer_whose_message_was_lost_is_not_copied_with_the_run_before() -> None:
    """A corrupt line leaves a gap in the numbers."""

    numbered = [("m", 1), ("u", 2), ("a", 3), ("t", 4), ("a", 6), ("t", 7)]
    records = [_record(kind, number) for kind, number in numbered]

    assert _copied(records, 3) == [2, 3, 4]
    assert _copied(records, 6) == [2, 3, 4, 6, 7]
    assert _copied(records, 5) is None


def test_a_rename_after_the_lost_message_does_not_hide_the_gap() -> None:
    numbered = [("m", 1), ("u", 2), ("a", 3), ("t", 4), ("m", 6), ("a", 7), ("t", 8)]
    records = [_record(kind, number) for kind, number in numbered]

    assert _copied(records, 3) == [2, 3, 4]
    assert _copied(records, 6) == [2, 3, 4]
    assert _copied(records, 7) == [2, 3, 4, 7, 8]


@pytest.mark.parametrize(
    "numbered",
    ["m1 u2 c3 u4 c5 t4 r6 a7 t8", "m1 u2 c3 u4 c5 r6 r4 t5 a7 t8"],
    ids=["its ending", "its result and ending"],
)
def test_a_late_ending_with_a_lower_number_does_not_cut_the_next_run(
    numbered: str,
) -> None:
    """An earlier run that is still ending counts on with its own numbers, below
    those of the next run. What follows its ending is no gap."""

    records = [_record(item[0], int(item[1:])) for item in numbered.split()]
    whole = [record.sequence for record in records[1:]]

    assert _copied(records, 4) == whole
    assert _copied(records, 8) == whole
    assert _copied(records, 0) == whole


def test_a_number_that_two_records_have_copies_both() -> None:
    """The file store of 0.6.0 could repeat a number when two runs overlapped."""

    numbered = [("m", 1), ("u", 2), ("a", 3), ("u", 4), ("a", 4), ("a", 5), ("t", 6)]
    records = [_record(kind, number) for kind, number in numbered]

    assert _copied(records, 4) == [2, 3, 4, 4, 5, 6]
    assert _copied(records, 3) == [2, 3]

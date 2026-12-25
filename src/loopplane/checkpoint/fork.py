"""Which records of a conversation a fork copies (ADR 0029 D11)."""

from __future__ import annotations

from collections.abc import Sequence

from loopplane.checkpoint.records import (
    CheckpointRecord,
    SessionMetaRecord,
    TerminationRecord,
    UserInputRecord,
)


def records_to_fork(
    records: Sequence[CheckpointRecord], position: int
) -> list[CheckpointRecord] | None:
    """The records to copy for a fork at ``position``, or ``None`` when it is refused.

    ``0`` is everything finished. The number of a ``session-meta`` record is everything
    finished before it. Any other number is everything up to the end of the run that
    holds the record. Refused are a number that names nothing and a run that is not
    over. No ``session-meta`` is ever among the records.
    """

    # Places in the list and not numbers: old file stores can repeat a number.
    runs: list[list[int]] = []
    highest = 0
    gap = False
    for place, record in enumerate(records):
        gap = gap or record.sequence > highest + 1
        highest = max(highest, record.sequence)
        if isinstance(record, SessionMetaRecord):
            continue
        if not runs or _starts_a_run(record, records[runs[-1][-1]], gap):
            runs.append([])
        runs[-1].append(place)
        gap = False
    # A later message follows every run but the last, so only that one can go on.
    if runs and not isinstance(records[runs[-1][-1]], TerminationRecord):
        unfinished = runs.pop()
    else:
        unfinished = []

    if position == 0:
        end = len(records)
    else:
        chosen = [p for p, record in enumerate(records) if record.sequence == position]
        if not chosen or chosen[-1] in unfinished:
            return None
        end = chosen[-1]
        if not isinstance(records[end], SessionMetaRecord):
            end = next(run[-1] for run in runs if run[-1] >= end)
    return [records[place] for run in runs if run[-1] <= end for place in run]


def _starts_a_run(
    record: CheckpointRecord, previous: CheckpointRecord, gap: bool
) -> bool:
    """Whether ``record`` begins a run; ``previous`` is the last one of the run before
    it, and ``gap`` tells that a number is missing between the two.

    Without a message two things do. A second ending in a row: a hook blocked a
    prompt, which leaves only an ending. And, after an ending, a gap in the numbers:
    the message is a corrupt line. Anything else after an ending stays with its run.
    One run writes nothing after its ending, but an earlier run that was still ending
    may have written its own in between, and a tool call must not lose its result.
    That ending can have a lower number than what stands before it, so a gap is
    counted from the highest number and not from the last one. An own entry of the
    conversation can stand behind the gap: a rename while the run went on.
    """

    if isinstance(record, UserInputRecord):
        return True
    return isinstance(previous, TerminationRecord) and (
        isinstance(record, TerminationRecord) or gap
    )

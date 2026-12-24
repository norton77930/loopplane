"""Per-session event sequence allocation: monotonic, and gap-free while the
conversation stays open (contracts/runtime-events.md envelope; FR-060; ADR 0029 D5).
"""

from __future__ import annotations

# Far above what an opening sends for each record it stores. Every run stores at least
# one, its input or its end. What is sent outside a run (warnings on resume, the replay
# of ``attach``, dispatcher diagnostics) is little; a source of many would break this.
EVENTS_PER_RECORD = 1_000_000


def resumed_start(next_record_sequence: int) -> int:
    """The first event number of a conversation that is resumed when its next record
    is ``next_record_sequence``."""
    return next_record_sequence * EVENTS_PER_RECORD


class EventSequencer:
    """Numbers the events of one conversation, without a gap while it stays open. A
    resumed conversation starts at a higher number (:func:`resumed_start`), so a client
    can keep the last number it saw. That needs no stored counter: the store only adds
    records, so the next record number is higher after every opening that stored one.
    """

    def __init__(self, start: int = 1) -> None:
        self._next = start

    def next_sequence(self) -> int:
        value = self._next
        self._next += 1
        return value

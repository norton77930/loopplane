"""How the desktop history says that the last run ended (#81)."""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from loopplane.host import MessageText, SessionMessage, SessionRunEnd

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
sys.path.insert(0, str(SIDECAR))

from methods.sessions import _last_run_ended  # noqa: E402

_AT = datetime(2026, 1, 2, tzinfo=UTC)


def _said(position: int) -> SessionMessage:
    return SessionMessage(
        position=position,
        recorded_at=_AT,
        role="user",
        blocks=(MessageText(text="go"),),
    )


def _end(position: int, reason: str = "unrecoverable-error") -> SessionRunEnd:
    return SessionRunEnd(
        position=position, recorded_at=_AT, termination_reason=reason, turns_taken=0
    )


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ((_said(1), _end(2)), "unrecoverable-error"),
        ((_said(1), _end(2), _said(3), _end(4, "cancelled")), "cancelled"),
        ((), None),
        # Cut off: nobody recorded an end.
        ((_said(1), _end(2), _said(3)), None),
        # The last end belongs to a prompt that a rule blocked before it was recorded.
        ((_said(1), _end(2, "natural-completion"), _end(3)), None),
    ],
)
def test_last_run_ended(
    items: tuple[SessionMessage | SessionRunEnd, ...], expected: str | None
) -> None:
    assert _last_run_ended(items) == expected

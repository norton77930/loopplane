"""The sidecar entrypoint ends one connection: serve, tear down, release (095).

``serve_desktop_connection`` is what ``bridge.main`` runs. Whatever fails on
the way -- the parent stops reading, a teardown step keeps failing -- the
profile release is still reached, and each failure comes back as an exception
type name only, which is all ``main`` may write to stderr.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
sys.path.insert(0, str(SIDECAR))

from bridge import serve_desktop_connection  # noqa: E402

pytestmark = pytest.mark.anyio


class _Dispatcher:
    def __init__(self, *, teardown_error: Exception | None = None) -> None:
        self.teardown_error = teardown_error
        self.teardowns = 0

    async def handle_frame(self, raw: str) -> list[dict]:
        return [{"jsonrpc": "2.0", "id": json.loads(raw)["id"], "result": {}}]

    async def aclose(self) -> None:
        self.teardowns += 1
        if self.teardown_error is not None:
            raise self.teardown_error


def _reader(*frames: str):  # type: ignore[no-untyped-def]
    pending = list(frames)

    async def read_line() -> str | None:
        return pending.pop(0) if pending else None

    return read_line


async def test_a_clean_close_tears_down_and_releases_with_no_failures() -> None:
    dispatcher = _Dispatcher()
    released: list[bool] = []

    failures = await serve_desktop_connection(
        dispatcher,
        _reader(),
        write_frame=lambda _frame: None,
        release=lambda: released.append(True),
    )

    assert failures == []
    assert released == [True]
    assert dispatcher.teardowns >= 1


async def test_release_is_reached_when_teardown_keeps_failing() -> None:
    dispatcher = _Dispatcher(
        teardown_error=OSError("C:/private/profile/handle is still open")
    )
    released: list[bool] = []

    failures = await serve_desktop_connection(
        dispatcher,
        _reader(),
        write_frame=lambda _frame: None,
        release=lambda: released.append(True),
    )

    assert released == [True]
    # ``serve_rpc`` tears down on its way out and the retry fails again; each is
    # reported by type name, never by its text.
    assert failures == [("connection", "OSError"), ("teardown", "OSError")]
    assert dispatcher.teardowns == 2


async def test_a_dead_writer_and_a_refused_release_are_both_reported() -> None:
    dispatcher = _Dispatcher()

    def dead_writer(_frame: dict) -> None:
        raise OSError(22, "Invalid argument")

    def refuse() -> None:
        raise RuntimeError("runtime Host must be closed before ownership release")

    failures = await serve_desktop_connection(
        dispatcher,
        _reader(json.dumps({"jsonrpc": "2.0", "id": "a", "method": "m", "params": {}})),
        write_frame=dead_writer,
        release=refuse,
    )

    assert failures == [("connection", "OSError"), ("release", "RuntimeError")]
    assert dispatcher.teardowns >= 1

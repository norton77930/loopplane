"""Over the API: a session's stream carries only the events of that session,
also when the run of the session before it is still working.

The live SSE response never ends, so the frames are read from a replay store,
which is given exactly the frames the session's stream is given."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from loopplane.webapi import (  # noqa: E402
    EventReplayRecord,
    create_app,
    token_authenticator,
)
from tests.event_routing_helpers import (  # noqa: E402
    THREAD_OUTPUT,
    routing_host,
    thread_tool,
)
from tests.webapi_helpers import make_client  # noqa: E402

ALICE = {"Authorization": "Bearer tok-alice"}
BOB = {"Authorization": "Bearer tok-bob"}


class _FrameLog:
    """An ``EventReplayStore`` that keeps every frame in the order it was given
    (the shipped stores keep one frame per sequence number)."""

    def __init__(self) -> None:
        self.records: list[EventReplayRecord] = []

    async def append(self, record: EventReplayRecord) -> None:
        self.records.append(record)

    def load_after(
        self, session_id: str, principal_id: str, sequence: int, *, limit: int
    ) -> tuple[list[EventReplayRecord], list[str]]:
        return [], []

    def delete_session(self, session_id: str) -> None:
        return None


def _open_when_free(client: TestClient, headers: dict[str, str]) -> str:
    """Closing a session finishes just after its cancel request is answered."""

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        opened = client.post("/v1/sessions", headers=headers)
        if opened.status_code == 200:
            return str(opened.json()["session_id"])
        assert opened.status_code == 409
    raise AssertionError("the host never became free")


@pytest.mark.parametrize(
    "second",
    [BOB, ALICE],
    ids=["two-principals", "same-principal-twice"],
)
def test_late_events_stay_out_of_the_next_sessions_stream(
    tmp_path: Path, second: dict[str, str]
) -> None:
    log = _FrameLog()
    with thread_tool() as tool:
        app = create_app(
            routing_host(tmp_path, tool),
            authenticator=token_authenticator({"tok-alice": "alice", "tok-bob": "bob"}),
            event_replay_store=log,
        )

        def submit(session_id: str, prompt: str, headers: dict[str, str]) -> Any:
            return client.post(
                f"/v1/sessions/{session_id}/submit",
                headers=headers,
                json={"prompt": prompt},
            )

        with make_client(app) as client, ThreadPoolExecutor(1) as pool:
            try:
                a = _open_when_free(client, ALICE)
                pending = pool.submit(submit, a, "thread", ALICE)
                assert tool.started.wait(20)
                cancelled = client.post(f"/v1/sessions/{a}/cancel", headers=ALICE)
                assert cancelled.status_code == 200
                b = _open_when_free(client, second)
                tool.let_go()
                of_a = pending.result(20)
                of_b = submit(b, "quick", second)
            finally:
                tool.let_go()
            client.post(f"/v1/sessions/{b}/cancel", headers=second)

    stream_of_b = [record.frame for record in log.records if record.session_id == b]
    frames = [json.loads(frame.partition("data: ")[2]) for frame in stream_of_b]
    assert {frame["session_id"] for frame in frames} == {b}
    assert frames[-1]["type"] == "run-terminated"
    assert THREAD_OUTPUT not in "".join(stream_of_b)

    assert of_a.status_code == 200
    assert of_a.json()["session_id"] == a
    assert of_a.json()["termination_reason"] == "cancelled"
    assert of_a.json()["turns_taken"] == 1
    assert of_b.status_code == 200
    assert of_b.json()["termination_reason"] == "natural-completion"
    assert of_b.json()["turns_taken"] == 2

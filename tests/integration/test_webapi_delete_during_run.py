"""Deleting a session while one of its messages is still running (#138)."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anyio
import pytest

pytest.importorskip("fastapi")

from loopplane.context import RunContext  # noqa: E402
from loopplane.host import LoopPlaneHost, ToolSpec  # noqa: E402
from loopplane.model import OutputBlock, TextBlock  # noqa: E402
from loopplane.webapi import create_app, token_authenticator  # noqa: E402
from loopplane.webapi.pool import TenantHostPool  # noqa: E402
from loopplane.webapi.replay import (  # noqa: E402
    EventReplayRecord,
    FileEventReplayStore,
)
from tests.integration.webapi_live_helpers import bearer  # noqa: E402
from tests.webapi_helpers import (  # noqa: E402
    ECHO_DESCRIPTOR,
    build_test_host,
    make_client,
)

ALICE = bearer("tok-alice")


@pytest.mark.parametrize("pooled", [False, True])
@pytest.mark.parametrize("way", ["single", "bulk", "stop-then-single"])
def test_the_running_message_ends_normally_and_nothing_is_kept(
    tmp_path: Path, way: str, pooled: bool
) -> None:
    started = threading.Event()

    async def slow(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        started.set()
        await anyio.sleep(30)
        return [TextBlock(text="too late")]

    def build() -> LoopPlaneHost:
        return build_test_host(
            tmp_path,
            tools=(ToolSpec(descriptor=ECHO_DESCRIPTOR, handler=slow),),
            storage=True,
        )

    replay = tmp_path / "replay"
    app = create_app(
        build(),
        # With a pool the run is on another host than the one that lists it.
        host_pool=TenantHostPool(build) if pooled else None,
        authenticator=token_authenticator({"tok-alice": "alice"}),
        event_replay_store=FileEventReplayStore(replay, max_events_per_session=100),
    )
    with make_client(app) as client, ThreadPoolExecutor(1) as pool:
        sid = client.post("/v1/sessions", headers=ALICE).json()["session_id"]
        running = pool.submit(
            client.post,
            f"/v1/sessions/{sid}/submit",
            json={"prompt": "go"},
            headers=ALICE,
        )
        assert started.wait(10)

        if way == "bulk":
            deleted = client.post(
                "/v1/sessions/bulk-delete",
                json={"session_ids": [sid], "confirm": True},
                headers=ALICE,
            )
        else:
            if way == "stop-then-single":
                client.post(f"/v1/sessions/{sid}/cancel", headers=ALICE)
            deleted = client.delete(f"/v1/sessions/{sid}", headers=ALICE)
        assert deleted.status_code == 200

        answer = running.result(timeout=10)
        assert answer.status_code == 200
        assert answer.json()["termination_reason"] == "cancelled"

    left = [path for path in tmp_path.rglob("*") if sid in str(path)]
    assert left == []


class _SlowReplayStore(FileEventReplayStore):
    """Holds one frame's write open until the test lets it finish, as a store
    that writes on another thread can."""

    def __init__(self, base_dir: Path) -> None:
        super().__init__(base_dir, max_events_per_session=100)
        self.writing = threading.Event()
        self.finish = threading.Event()
        self.wrote_late = False

    async def append(self, record: EventReplayRecord) -> None:
        late = "tool-call-started" in record.frame
        if late:
            self.writing.set()
            while not self.finish.is_set():
                await anyio.sleep(0.01)
        await super().append(record)
        self.wrote_late = self.wrote_late or late


def test_a_replay_frame_written_during_the_delete_is_erased(tmp_path: Path) -> None:
    replay = _SlowReplayStore(tmp_path / "replay")
    app = create_app(
        build_test_host(tmp_path, storage=True),
        authenticator=token_authenticator({"tok-alice": "alice"}),
        event_replay_store=replay,
    )
    with make_client(app) as client, ThreadPoolExecutor(1) as pool:
        sid = client.post("/v1/sessions", headers=ALICE).json()["session_id"]
        running = pool.submit(
            client.post,
            f"/v1/sessions/{sid}/submit",
            json={"prompt": "go"},
            headers=ALICE,
        )
        try:
            assert replay.writing.wait(10)
            deleted = client.delete(f"/v1/sessions/{sid}", headers=ALICE)
            assert deleted.status_code == 200
        finally:
            replay.finish.set()
        assert running.result(timeout=10).status_code == 200

    assert replay.wrote_late
    assert [path for path in tmp_path.rglob("*") if sid in str(path)] == []

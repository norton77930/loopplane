"""Session metadata routes write through the host that owns the session, so a
rename/star of a session on a catalog-model host never collides with that
host's own turn records in the shared checkpoint store."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from loopplane.checkpoint import FileCheckpointStore  # noqa: E402
from loopplane.checkpoint.base import CheckpointStore  # noqa: E402
from loopplane.checkpoint.sqlite import SqliteCheckpointStore  # noqa: E402
from loopplane.host import (  # noqa: E402
    CapabilityManagementConfig,
    LoopPlaneHost,
    RuntimeConfig,
    StorageConfig,
)
from loopplane.model import ScriptedModel, ScriptedTurn, TextIncrement  # noqa: E402
from loopplane.webapi import create_app  # noqa: E402
from loopplane.webapi.app import ModelHost  # noqa: E402
from tests.webapi_helpers import allow_all, make_client  # noqa: E402


def _host(root: Path, backend: str, *, manage: bool = False) -> LoopPlaneHost:
    root.mkdir(parents=True, exist_ok=True)
    script = [ScriptedTurn(increments=[TextIncrement(text="ok")]) for _ in range(4)]
    return LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(script=script, context_capacity=100_000),
            tools=(),
            storage=StorageConfig(root=root, checkpoint_backend=backend),  # type: ignore[arg-type]
            capability_management=(
                CapabilityManagementConfig(mutations_enabled=True) if manage else None
            ),
        ),
        working_scope=root,
    )


def _store(root: Path, backend: str) -> CheckpointStore:
    if backend == "sqlite":
        return SqliteCheckpointStore(root / "checkpoints.sqlite3")
    return FileCheckpointStore(root)


@pytest.mark.parametrize("backend", ["file", "sqlite"])
def test_metadata_routes_on_a_catalog_model_session_keep_sequences_unique(
    tmp_path: Path, backend: str
) -> None:
    shared = tmp_path / "store"
    default = _host(shared, backend)
    models = {
        "alpha": ModelHost(label="Alpha", host=default),
        "beta": ModelHost(label="Beta", host=_host(shared, backend)),
    }
    app = create_app(default, authenticator=allow_all, models=models)
    with make_client(app) as client:
        opened = client.post("/v1/sessions", params={"model": "beta"})
        assert opened.status_code == 200
        sid = opened.json()["session_id"]
        first = client.post(f"/v1/sessions/{sid}/submit", json={"prompt": "one"})
        assert first.status_code == 200

        assert (
            client.patch(f"/v1/sessions/{sid}", json={"title": "Renamed"}).status_code
            == 200
        )
        assert client.post(f"/v1/sessions/{sid}/star").status_code == 200

        second = client.post(f"/v1/sessions/{sid}/submit", json={"prompt": "two"})
        assert second.status_code == 200

    records, problems = _store(shared, backend).load(sid)
    assert problems == []
    sequences = [record.sequence for record in records]
    assert len(sequences) == len(set(sequences)), sequences
    assert sequences == sorted(sequences), sequences
    [summary] = [s for s in default.list_sessions() if s.session_id == sid]
    assert summary.label == "Renamed"
    assert summary.starred is True


@pytest.mark.parametrize("backend", ["file", "sqlite"])
def test_context_binding_keeps_the_default_host_as_the_context_authority(
    tmp_path: Path, backend: str
) -> None:
    """The context catalog and its bind policy belong to the default host (the
    one every /capabilities/contexts route uses), also for a session that runs
    on another catalog host."""
    shared = tmp_path / "s"
    default = _host(shared, backend, manage=True)
    models = {
        "alpha": ModelHost(label="Alpha", host=default),
        "beta": ModelHost(label="Beta", host=_host(shared, backend)),
    }
    app = create_app(default, authenticator=allow_all, models=models)
    with make_client(app) as client:
        created = client.post(
            "/v1/capabilities/contexts",
            json={"name": "Docs", "description": "d", "workspace_label": "w"},
        )
        assert created.status_code == 200
        context_id = created.json()["context"]["id"]
        sid = client.post("/v1/sessions", params={"model": "beta"}).json()["session_id"]
        turn = client.post(f"/v1/sessions/{sid}/submit", json={"prompt": "one"})
        assert turn.status_code == 200

        bound = client.post(
            f"/v1/sessions/{sid}/context", json={"context_id": context_id}
        )
        assert bound.status_code == 200
        assert bound.json()["context_id"] == context_id

    [summary] = [s for s in default.list_sessions() if s.session_id == sid]
    assert summary.context_id == context_id

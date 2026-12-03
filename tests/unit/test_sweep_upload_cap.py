"""POST /v1/uploads rejects an oversize body as soon as the accumulated size passes
the store limit, instead of buffering the whole upload first; the response is the
same 413 (plus the top-level ``max_bytes`` limit) and a within-limit upload is
stored unchanged.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")

from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig  # noqa: E402
from loopplane.model import ScriptedModel, ScriptedTurn, TextIncrement  # noqa: E402
from loopplane.webapi import create_app  # noqa: E402
from loopplane.webapi.uploads import (  # noqa: E402
    StoredUpload,
    UploadStore,
    UploadTooLarge,
)
from tests.webapi_helpers import allow_all  # noqa: E402

pytestmark = pytest.mark.anyio

_CHUNK = b"x" * 4
_LIMIT = 4


def _app(tmp_path: Path, store: UploadStore):  # noqa: ANN202 - test helper
    root = tmp_path / "store"
    root.mkdir(parents=True, exist_ok=True)
    host = LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(
                script=[ScriptedTurn(increments=[TextIncrement(text="ok")])],
                context_capacity=100_000,
            ),
            tools=(),
            storage=StorageConfig(root=root),
        ),
        working_scope=root,
    )
    return create_app(host, authenticator=allow_all, uploads=store)


async def _post(app: object, chunks: AsyncIterator[bytes]) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/v1/uploads", content=chunks)


async def test_oversize_upload_stops_reading_early_with_the_same_413(
    tmp_path: Path,
) -> None:
    store = UploadStore(tmp_path / "uploads", max_bytes=_LIMIT)
    consumed = 0

    async def body() -> AsyncIterator[bytes]:
        nonlocal consumed
        for _ in range(100):
            consumed += 1
            yield _CHUNK

    response = await _post(_app(tmp_path, store), body())

    assert response.status_code == 413
    assert response.json() == {"detail": "upload too large", "max_bytes": _LIMIT}
    # The limit is crossed by the second 4-byte chunk; never read on past that.
    assert consumed * len(_CHUNK) <= _LIMIT + len(_CHUNK)
    assert not [p for p in (tmp_path / "uploads").iterdir()]


async def test_store_level_rejection_carries_the_same_413_body(tmp_path: Path) -> None:
    # The streaming check normally fires first, so force the store's own check: a
    # store that reports a roomy limit but refuses to save.
    class _RefusingStore(UploadStore):
        def save(self, owner: str, name: str, data: bytes) -> StoredUpload:
            raise UploadTooLarge("upload exceeds the size limit")

    store = _RefusingStore(tmp_path / "uploads", max_bytes=1000)

    async def body() -> AsyncIterator[bytes]:
        yield b"ab"

    response = await _post(_app(tmp_path, store), body())

    assert response.status_code == 413
    assert response.json() == {"detail": "upload too large", "max_bytes": 1000}


async def test_upload_at_the_limit_is_stored_unchanged(tmp_path: Path) -> None:
    store = UploadStore(tmp_path / "uploads", max_bytes=_LIMIT)

    async def body() -> AsyncIterator[bytes]:
        yield b"ab"
        yield b"cd"

    response = await _post(_app(tmp_path, store), body())

    assert response.status_code == 200
    assert store.read(response.json()["reference"]) == b"abcd"


def test_upload_store_exposes_its_limit(tmp_path: Path) -> None:
    assert UploadStore(tmp_path / "u", max_bytes=7).max_bytes == 7

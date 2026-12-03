"""web_fetch reports a transport timeout as "timed out", whichever timeout type the
transport raises: the builtin ``TimeoutError`` or the optional extra's
``httpx.TimeoutException`` (which does not subclass the builtin).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from loopplane.context import RunContext
from loopplane.gateway.spi import ErrorOutput
from loopplane.tools import WebToolAdapter

pytestmark = pytest.mark.anyio


async def _fetch_error(tmp_path: Path, error: Exception) -> ErrorOutput:
    async def fetcher(url: str) -> tuple[int, str]:
        raise error

    adapter = WebToolAdapter(fetcher=fetcher)
    context = RunContext(session_id="s1", working_scope=tmp_path)
    outputs = [
        output
        async for output in adapter.invoke(
            "web_fetch", {"url": "https://example.com/slow"}, context
        )
    ]
    (output,) = outputs
    assert isinstance(output, ErrorOutput)
    return output


async def test_builtin_timeout_is_reported_as_timed_out(tmp_path: Path) -> None:
    output = await _fetch_error(tmp_path, TimeoutError("slow"))
    assert "timed out fetching" in output.message


async def test_httpx_timeout_is_reported_as_timed_out(tmp_path: Path) -> None:
    httpx = pytest.importorskip("httpx")
    output = await _fetch_error(tmp_path, httpx.ReadTimeout("slow"))
    assert "timed out fetching" in output.message
    assert "could not reach" not in output.message


async def test_other_transport_faults_still_say_could_not_reach(
    tmp_path: Path,
) -> None:
    output = await _fetch_error(tmp_path, OSError("refused"))
    assert "could not reach" in output.message

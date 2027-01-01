"""A pattern given to ``grep`` cannot hold up the host for long."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

# ``re`` holds the interpreter while it backtracks, so no timer in the same
# process can stop it. Each search runs in a process of its own.
_PROGRAM = """
import sys, time
from pathlib import Path
import anyio
from loopplane.context import RunContext
from loopplane.tools import InternalToolAdapter

async def main():
    root = Path(sys.argv[2])
    context = RunContext(session_id="s", working_scope=root)
    gaps = []

    async def tick():
        last = time.monotonic()
        while True:
            await anyio.sleep(0.01)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(tick)
        await anyio.sleep(0.05)
        start = time.monotonic()
        call = {"pattern": sys.argv[1]}
        async for output in InternalToolAdapter().invoke("grep", call, context):
            print(type(output).__name__)
        took = time.monotonic() - start
        await anyio.sleep(0.05)
        tasks.cancel_scope.cancel()
    print(took)
    print(max(gaps))

anyio.run(main)
"""


@pytest.mark.parametrize(
    "pattern",
    [r"(a+)+$", r"(a|aa)+$", r"(.*a){20}$", r"a*a*a*a*a*a*b", r"(\w+\s?)*$"],
)
def test_a_catastrophic_pattern_ends_soon(tmp_path: Path, pattern: str) -> None:
    line = "a" * 20_000 + "!"
    (tmp_path / "long.txt").write_text(f"{line}\n" * 100, encoding="utf-8")

    done = subprocess.run(
        [sys.executable, "-c", _PROGRAM, pattern, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=50,  # a cold start alone can take half of this
        check=True,
    )

    kind, took, longest_gap = done.stdout.split()
    assert kind == "TextBlock"
    assert float(took) < 10
    assert float(longest_gap) < 1

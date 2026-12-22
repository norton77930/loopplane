"""ADR 0026 D1, D7: the web and desktop apps know the runtime's causes.

The shared presentation package is TypeScript and cannot import the runtime, and
it drops a cause it does not list. So this reads its list as text and compares it
with ``RunEndCause``: a code added on one side alone turns this red.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

from loopplane.events import RunEndCause

CHAT_TS = (
    Path(__file__).resolve().parents[2]
    / "packages"
    / "cowork-presentation"
    / "src"
    / "state"
    / "chat.ts"
)


def test_the_presentation_list_is_the_runtime_list() -> None:
    source = CHAT_TS.read_text(encoding="utf-8")
    declared = re.search(r"RUN_END_CAUSES = \[(.*?)\] as const;", source, re.DOTALL)
    assert declared is not None, "RUN_END_CAUSES was not found in chat.ts"
    entries = re.findall(r'"([^"]*)"', declared.group(1))

    assert sorted(entries) == sorted(get_args(RunEndCause))

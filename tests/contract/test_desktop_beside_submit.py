"""Which desktop requests are answered beside a running submit (095, 096).

Every other request waits, in order, for the run to end. Adding one here lets
it run on the sidecar's event loop while a run is in flight, so the list is
pinned: a change has to be made on purpose, against the rule written beside
``_BESIDE_SUBMIT`` in ``bridge.py``.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import anyio
import pytest

_BRIDGE_PATH = (
    Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar" / "bridge.py"
)


def _load_bridge() -> ModuleType:
    spec = importlib.util.spec_from_file_location("desktop_bridge", _BRIDGE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_requests_answered_beside_a_running_submit_are_exactly_these() -> None:
    bridge = _load_bridge()

    assert (
        frozenset(
            {
                "interaction.cancel",
                "interaction.answerApproval",
                "interaction.answerQuestion",
                "session.releaseInteractive",
                "workspace.probe",
                "workspace.remove",
            }
        )
        == bridge._BESIDE_SUBMIT
    )
    assert bridge._BESIDE_SUBMIT <= set(bridge._DESKTOP_METHOD_NAMES)


def test_requests_answered_beside_a_running_backup_are_exactly_these() -> None:
    """#25: every other request waits, in order, for ``backup.create``."""

    bridge = _load_bridge()

    assert frozenset({"workspace.probe"}) == bridge._BESIDE_BACKUP
    assert bridge._BESIDE_BACKUP <= set(bridge._DESKTOP_METHOD_NAMES)


def test_a_read_added_to_beside_submit_alone_does_not_queue_behind_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#24: a frame read just before its submit starts is routed too, so
    ``_BESIDE_SUBMIT`` is the only list a request of no run is added to."""

    bridge = _load_bridge()
    monkeypatch.setattr(
        bridge, "_BESIDE_SUBMIT", bridge._BESIDE_SUBMIT | {"later.read"}
    )
    answered: list[str] = []

    async def main() -> None:
        read_answered = anyio.Event()

        class Dispatcher:
            async def handle_frame(self, raw: str) -> list[dict[str, object]]:
                method = json.loads(raw)["method"]
                if method == "interaction.submit":
                    # The run ends only once the read has been answered beside
                    # it; the limit is what lets a queued read fail the test.
                    with anyio.move_on_after(5):
                        await read_answered.wait()
                answered.append(method)
                if method == "later.read":
                    read_answered.set()
                return []

        lines = iter(
            [json.dumps({"method": m}) for m in ("interaction.submit", "later.read")]
        )

        async def read_line() -> str | None:  # never yields: the lane lags behind
            return next(lines, None)

        await bridge.serve_rpc(Dispatcher(), read_line, write_frame=lambda _: None)

    anyio.run(main)

    assert answered == ["later.read", "interaction.submit"]

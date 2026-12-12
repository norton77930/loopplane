"""Which desktop requests are answered beside a running submit (095, 096).

Every other request waits, in order, for the run to end. Adding one here lets
it run on the sidecar's event loop while a run is in flight, so the list is
pinned: a change has to be made on purpose, against the rule written beside
``_BESIDE_SUBMIT`` in ``bridge.py``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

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

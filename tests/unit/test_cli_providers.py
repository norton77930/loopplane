"""Unit tests for CLI provider selection (T003; FR-005, FR-006)."""

from __future__ import annotations

import io
import subprocess
import sys

import pytest

from loopplane.cli import dispatch
from loopplane.cli.providers import DemoModel, ModelConfigurationError, select_model
from loopplane.model import ModelBoundary, ScriptedModel


def test_no_env_selects_the_demo_model() -> None:
    model = select_model({})
    assert isinstance(model, DemoModel)
    assert isinstance(model, ModelBoundary)


def test_env_builder_is_imported_and_used() -> None:
    model = select_model({"LOOPPLANE_MODEL": "tests.cli_helpers:build_fake_model"})
    assert isinstance(model, ScriptedModel)


def test_a_reference_that_cannot_be_built_is_an_error_not_the_demo() -> None:
    for reference in (
        "no.such.module:thing",
        "no-colon-here",
        "tests.cli_helpers:build_raising_model",
        "tests.cli_helpers:build_not_a_model",
    ):
        with pytest.raises(ModelConfigurationError) as raised:
            select_model({"LOOPPLANE_MODEL": reference})
        assert reference in str(raised.value)
        assert "sk-live" not in str(raised.value)


def test_a_blank_reference_is_the_same_as_none() -> None:
    assert isinstance(select_model({"LOOPPLANE_MODEL": ""}), DemoModel)
    assert isinstance(select_model({"LOOPPLANE_MODEL": "  "}), DemoModel)


# --- 079 remediation: the idle-prompt Ctrl-C window --------------------------


def test_dispatch_turns_an_idle_ctrl_c_into_a_clean_exit() -> None:
    """The interactive loop installs its interrupt handler only while a turn is
    running, so Ctrl-C at an idle prompt reaches the runtime's own handling and
    surfaces here. It must end the way this command always has — a newline and a
    clean exit — not a traceback.

    (That the runtime raises KeyboardInterrupt out of `anyio.run` rather than
    delivering it to the await is itself pinned by
    `tests/unit/test_cli_prompts.py::test_a_real_ctrl_c_does_not_reach_an_await_as_keyboardinterrupt`.)
    """

    import io as _io

    from loopplane.cli import app as cli_app

    def boom(*args: object, **kwargs: object) -> int:
        raise KeyboardInterrupt

    original = cli_app.anyio.run
    cli_app.anyio.run = boom  # type: ignore[assignment]
    try:
        out = _io.StringIO()
        code = cli_app.dispatch(["chat"], out)
    finally:
        cli_app.anyio.run = original  # type: ignore[assignment]

    assert code == 0
    assert out.getvalue() == "\n"


def test_dispatch_reports_an_interrupted_run_to_the_script(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#88: `run` stopped by Ctrl-C must not look like a finished answer."""

    def boom(*args: object, **kwargs: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr("loopplane.cli.app.anyio.run", boom)
    out = io.StringIO()
    assert dispatch(["run", "hi"], out) == 130
    assert out.getvalue() == "\n[interrupted]\n"


_IDLE_INTERRUPT = """
import signal, threading
from loopplane.cli import main
import sys
sys.argv = ["loopplane", "chat"]
threading.Timer(1.0, signal.raise_signal, (signal.SIGINT,)).start()
main()
"""


def test_ctrl_c_at_an_idle_prompt_ends_the_process() -> None:
    """#88: the read of the next line cannot be interrupted, and the process used to
    wait for it. Stdin stays open here, as a terminal's does."""

    child = subprocess.Popen(
        [sys.executable, "-c", _IDLE_INTERRUPT],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.wait(timeout=40) == 0
        assert child.stdout is not None and child.stderr is not None
        assert child.stdout.read() == "> \n"
        assert child.stderr.read() == ""
    finally:
        child.kill()
        child.communicate()

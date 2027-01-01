"""Unit tests for CLI provider selection (T003; FR-005, FR-006)."""

from __future__ import annotations

import io
import signal
import subprocess
import sys

import pytest

from loopplane.cli import dispatch, main
from loopplane.cli.app import _stdin_lines
from loopplane.cli.prompts import interrupt_watch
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


class _BrokenOutput(io.StringIO):
    def flush(self) -> None:
        raise BrokenPipeError


def test_output_that_cannot_be_flushed_does_not_change_the_exit_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A read still waits on the terminal, so the normal shutdown must not run."""

    class Left(BaseException):
        pass

    def leave(code: int) -> None:
        raise Left(code)

    flushed: list[str] = []
    errors = io.StringIO()
    monkeypatch.setattr(errors, "flush", lambda: flushed.append("stderr"))
    monkeypatch.setattr("loopplane.cli.dispatch", lambda _argv: 3)
    monkeypatch.setattr("loopplane.cli.input_abandoned", lambda: True)
    monkeypatch.setattr("loopplane.cli.os._exit", leave)
    monkeypatch.setattr("sys.stdout", _BrokenOutput())
    monkeypatch.setattr("sys.stderr", errors)

    with pytest.raises(Left) as left:
        main()

    assert left.value.args == (3,)
    assert flushed == ["stderr"]


_IDLE_INTERRUPT = """
import signal, sys, threading
from loopplane.cli import main

def press():
    if sys.platform == "win32":
        signal.raise_signal(signal.SIGINT)
    else:
        signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)

write = sys.stdout.write
def watched(text):
    if text == "> ":
        threading.Timer(0.3, press).start()
    return write(text)

sys.stdout.write = watched
sys.argv = ["loopplane", "chat"]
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


class _ConsoleStdin:
    def isatty(self) -> bool:
        return True


@pytest.mark.parametrize("taken_by_a_turn", [True, False])
def test_a_console_read_broken_by_ctrl_c_ends_the_input_only_when_idle(
    monkeypatch: pytest.MonkeyPatch, taken_by_a_turn: bool
) -> None:
    """On a Windows console the Ctrl-C key also breaks the read that is waiting, and
    ``input()`` says the input has ended (#88 review)."""

    reads = iter(["broken", "typed later"])

    def read() -> str:
        line = next(reads)
        if line == "broken":
            if taken_by_a_turn:
                with interrupt_watch(lambda: None):
                    signal.raise_signal(signal.SIGINT)
            raise EOFError
        return line

    monkeypatch.setattr("builtins.input", read)
    monkeypatch.setattr("loopplane.cli.prompts.sys.platform", "win32")
    monkeypatch.setattr("loopplane.cli.prompts.sys.stdin", _ConsoleStdin())
    out = io.StringIO()
    lines = _stdin_lines(out)
    assert next(lines, None) == ("typed later" if taken_by_a_turn else None)

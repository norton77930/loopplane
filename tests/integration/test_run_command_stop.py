"""A stopped ``run_command`` ends what the command started (#96).

The process trees here are real. Every child ends by itself after at most
``_KID_SECONDS``, so a failing test leaves nothing behind for long.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import anyio
import pytest
from anyio.abc import Process

from loopplane.context import RunContext
from loopplane.events import EventSequencer, RuntimeEvent
from loopplane.events.emitter import EventEmitter
from loopplane.gateway import ToolGateway
from loopplane.model import ToolCallRequest, ToolResultBlock
from loopplane.tools import InternalToolAdapter, execution
from loopplane.tools.execution import (
    CommandExecutor,
    CommandResult,
    HostCommandExecutor,
    LocalJailCommandExecutor,
    ResourceLimits,
)

pytestmark = pytest.mark.anyio

_WINDOWS = sys.platform == "win32"
_KID_SECONDS = 18
# Far above what a stop takes, far below the life of a child nobody stopped.
_PROMPT_SECONDS = 9

windows_only = pytest.mark.skipif(not _WINDOWS, reason="Windows job objects")
posix_only = pytest.mark.skipif(_WINDOWS, reason="POSIX process tree")

# Adds one byte to a file every 0.1 s.
_KID = f"""\
import time
for _ in range({_KID_SECONDS * 10}):
    with open("beats", "ab") as beats:
        beats.write(b".")
    time.sleep(0.1)
"""

# Starts the kid with the pipes it got itself, and waits for it.
_PARENT = """\
import subprocess, sys
subprocess.run([sys.executable, "kid.py"])
"""


# Beats like the kid, and says so when nobody holds the other end of its output pipe.
_HOLDER = f"""\
import os, time
for _ in range({_KID_SECONDS * 10}):
    with open("beats", "ab") as beats:
        beats.write(b".")
    try:
        os.write(1, b".")
    except OSError:
        open("pipe-closed", "w").close()
    time.sleep(0.1)
"""


@pytest.fixture(autouse=True)
def patient_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stop that only returns because it gave up waiting is too slow here."""
    monkeypatch.setattr(execution, "_STOP_WAIT_SECONDS", 20)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "kid.py").write_text(_KID, encoding="utf-8")
    (tmp_path / "parent.py").write_text(_PARENT, encoding="utf-8")
    (tmp_path / "holder.py").write_text(_HOLDER, encoding="utf-8")
    return tmp_path


def _python(script: str) -> str:
    return f'"{sys.executable}" {script}'


def _beats(folder: Path) -> int:
    try:
        return (folder / "beats").stat().st_size
    except FileNotFoundError:
        return 0


async def _until_beats(folder: Path, more_than: int = 0) -> None:
    with anyio.fail_after(30):
        while _beats(folder) <= more_than:
            await anyio.sleep(0.05)


async def _assert_no_more_beats(folder: Path) -> None:
    before = _beats(folder)
    await anyio.sleep(1)
    assert _beats(folder) == before


async def _stop_once_beating(
    command: str, folder: Path, executor: CommandExecutor | None = None
) -> float:
    """Run ``command``, stop it once the kid beats; how long the stop took."""
    scope = anyio.CancelScope()

    async def run() -> None:
        with scope:
            await (executor or HostCommandExecutor()).run(command, cwd=folder)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(run)
        await _until_beats(folder)
        started = time.monotonic()
        scope.cancel()
    assert scope.cancelled_caught
    return time.monotonic() - started


async def test_stop_ends_the_child_processes(folder: Path) -> None:
    took = await _stop_once_beating(_python("parent.py"), folder)

    assert took < _PROMPT_SECONDS
    await _assert_no_more_beats(folder)


@posix_only
@pytest.mark.skipif(shutil.which("timeout") is None, reason="needs GNU timeout")
async def test_stop_ends_a_child_in_another_process_group(folder: Path) -> None:
    # GNU timeout moves itself and its child to a process group of their own.
    took = await _stop_once_beating(f"timeout 60 {_python('kid.py')}; true", folder)

    assert took < _PROMPT_SECONDS
    await _assert_no_more_beats(folder)


@posix_only
async def test_the_command_stays_in_the_session_of_the_host(folder: Path) -> None:
    # Closing the terminal or Ctrl+C then reaches the command as well as the host.
    (folder / "where.py").write_text(
        "import os\nprint(os.getsid(0), os.getpgrp())\n", encoding="utf-8"
    )

    result = await HostCommandExecutor().run(_python("where.py"), cwd=folder)

    assert result.stdout.decode().split() == [str(os.getsid(0)), str(os.getpgrp())]


@posix_only
async def test_stop_without_proc_asks_ps(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(execution, "_PROC", folder / "missing")

    took = await _stop_once_beating(f"{_python('parent.py')}; true", folder)

    assert took < _PROMPT_SECONDS
    await _assert_no_more_beats(folder)


@posix_only
async def test_stop_reads_a_process_name_with_parentheses(folder: Path) -> None:
    (folder / "a) (b").symlink_to("/bin/sh")

    took = await _stop_once_beating(
        f"'./a) (b' -c '{_python('kid.py')}; true'; true", folder
    )

    assert took < _PROMPT_SECONDS
    await _assert_no_more_beats(folder)


@windows_only
async def test_stop_ends_a_child_whose_shell_has_already_ended(folder: Path) -> None:
    # The shell is gone, but the call still waits: the kid holds its output pipes.
    took = await _stop_once_beating(f"start /b cmd /c {_python('kid.py')}", folder)

    assert took < _PROMPT_SECONDS
    await _assert_no_more_beats(folder)


_HOLD = _python("holder.py")


@pytest.mark.parametrize(
    "command",
    [_python("leaver.py")]
    if _WINDOWS
    else [
        pytest.param(f"{_HOLD} &", id="shell-ended"),
        pytest.param(f"({_HOLD} &); sleep {_KID_SECONDS}", id="double-fork"),
    ],
)
async def test_stop_gives_up_on_a_process_that_left_the_tree(
    folder: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    # It lives on and still holds the pipes: the call returns and closes our ends.
    monkeypatch.setattr(execution, "_STOP_WAIT_SECONDS", 1)
    (folder / "leaver.py").write_text(
        "import subprocess, sys\n"
        "breakaway = 0x01000000\n"
        "subprocess.run([sys.executable, 'holder.py'], creationflags=breakaway)\n",
        encoding="utf-8",
    )

    took = await _stop_once_beating(command, folder)

    assert took < _PROMPT_SECONDS
    await _until_beats(folder, more_than=_beats(folder) + 3)
    with anyio.fail_after(10):
        while not (folder / "pipe-closed").exists():
            await anyio.sleep(0.05)


async def test_stop_while_output_is_being_read(folder: Path) -> None:
    (folder / "chatty.py").write_text(
        "import os, subprocess, sys, threading\n"
        "def flood(pipe):\n"
        "    while True:\n"
        "        os.write(pipe, b'x' * 65536)\n"
        "for pipe in (1, 2):\n"
        "    threading.Thread(target=flood, args=(pipe,), daemon=True).start()\n"
        "subprocess.run([sys.executable, 'kid.py'])\n"
        "os._exit(0)\n",
        encoding="utf-8",
    )

    took = await _stop_once_beating(_python("chatty.py"), folder)

    assert took < _PROMPT_SECONDS
    await _assert_no_more_beats(folder)


async def test_stop_after_the_command_has_ended(folder: Path) -> None:
    scope = anyio.CancelScope()

    async def run() -> None:
        with scope:
            await HostCommandExecutor().run("echo done> ended", cwd=folder)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(run)
        with anyio.fail_after(30):
            while not (folder / "ended").exists():
                await anyio.sleep(0.01)
        # Blocks the event loop on purpose: the shell ends, the executor cannot see it.
        time.sleep(1)  # noqa: ASYNC251
        started = time.monotonic()
        scope.cancel()

    assert time.monotonic() - started < _PROMPT_SECONDS


async def test_stop_before_the_start_runs_nothing(folder: Path) -> None:
    with anyio.CancelScope() as scope:
        scope.cancel()
        await HostCommandExecutor().run("echo ran> ran", cwd=folder)

    assert scope.cancelled_caught
    await anyio.sleep(0.5)
    assert not (folder / "ran").exists()


# --- the local jail -----------------------------------------------------------


def _jail(wall_seconds: int) -> LocalJailCommandExecutor:
    # The process limit counts all processes of the user, not only the jailed ones.
    return LocalJailCommandExecutor(
        limits=ResourceLimits(wall_seconds=wall_seconds, max_processes=4096)
    )


@posix_only
async def test_stop_ends_what_runs_in_the_jail(folder: Path) -> None:
    took = await _stop_once_beating(
        f"{_python('parent.py')}; true", folder, _jail(_KID_SECONDS)
    )

    assert took < _PROMPT_SECONDS
    await _assert_no_more_beats(folder)


@posix_only
@pytest.mark.parametrize("ending", ["; true", " &"], ids=["shell-waits", "shell-ended"])
async def test_the_jail_time_limit_ends_the_child_processes(
    folder: Path, ending: str
) -> None:
    result = await _jail(5).run(f"{_python('parent.py')}{ending}", cwd=folder)

    assert result.returncode == 124
    assert result.stderr.endswith(b"[command timed out and was terminated]")
    assert _beats(folder) > 0
    await _assert_no_more_beats(folder)


# --- through the Gateway ------------------------------------------------------


async def _call_run_command(
    gateway: ToolGateway, command: str, context: RunContext
) -> ToolResultBlock:
    async def sink(_event: RuntimeEvent) -> None:
        return None

    (result,) = await gateway.execute_batch(
        [
            ToolCallRequest(
                call_id="c", tool_name="run_command", input={"command": command}
            )
        ],
        parallel=False,
        context=context,
        emitter=EventEmitter(session_id="s", sequencer=EventSequencer(), sink=sink),
    )
    return result


async def test_the_time_limit_ends_the_child_processes(folder: Path) -> None:
    gateway = ToolGateway(call_timeout_seconds=4)
    gateway.register_adapter(InternalToolAdapter())
    context = RunContext(session_id="s", working_scope=folder)

    started = time.monotonic()
    result = await _call_run_command(gateway, _python("parent.py"), context)

    assert time.monotonic() - started < 4 + _PROMPT_SECONDS
    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.category == "timeout"
    assert result.error.reason == "run_command exceeded its 4s execution time limit"
    await _assert_no_more_beats(folder)


async def test_a_cancelled_run_ends_the_child_processes(folder: Path) -> None:
    gateway = ToolGateway(call_timeout_seconds=60)
    gateway.register_adapter(InternalToolAdapter())
    context = RunContext(session_id="s", working_scope=folder)
    results: list[ToolResultBlock] = []

    async def call() -> None:
        results.append(await _call_run_command(gateway, _python("parent.py"), context))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(call)
        await _until_beats(folder)
        started = time.monotonic()
        context.cancellation.set()

    assert time.monotonic() - started < _PROMPT_SECONDS
    assert results[0].outcome == "failure"
    assert results[0].error is not None
    assert results[0].error.reason == "cancelled before the tool finished"
    await _assert_no_more_beats(folder)


# --- a command nobody stops ---------------------------------------------------


@pytest.mark.parametrize("code", [0, 3])
async def test_a_normal_end_gives_what_the_shell_gave(folder: Path, code: int) -> None:
    (folder / "talk.py").write_text(
        "import sys\n"
        "sys.stdout.buffer.write(b'out \\xff\\r\\n')\n"
        "sys.stderr.buffer.write(b'err \\xfe\\n')\n"
        f"sys.exit({code})\n",
        encoding="utf-8",
    )

    result = await HostCommandExecutor().run(_python("talk.py"), cwd=folder)

    assert result == CommandResult(code, b"out \xff\r\n", b"err \xfe\n")


async def test_large_output_on_both_pipes(folder: Path) -> None:
    size = 3 * 1024 * 1024
    (folder / "large.py").write_text(
        "import sys\n"
        f"sys.stdout.buffer.write(b'o' * {size})\n"
        "sys.stdout.flush()\n"
        f"sys.stderr.buffer.write(b'e' * {size})\n",
        encoding="utf-8",
    )

    result = await HostCommandExecutor().run(_python("large.py"), cwd=folder)

    assert result == CommandResult(0, b"o" * size, b"e" * size)


async def test_a_spawn_failure_is_an_oserror(folder: Path) -> None:
    with pytest.raises(OSError):
        await HostCommandExecutor().run("echo x", cwd=folder / "missing")


async def test_a_background_process_outlives_a_normal_end(folder: Path) -> None:
    (folder / "server.py").write_text(
        "import subprocess, sys\n"
        "no = subprocess.DEVNULL\n"
        "subprocess.Popen(\n"
        "    [sys.executable, 'kid.py'], stdin=no, stdout=no, stderr=no\n"
        ")\n"
        "print('started')\n",
        encoding="utf-8",
    )

    result = await HostCommandExecutor().run(_python("server.py"), cwd=folder)

    assert result.returncode == 0
    assert result.stdout.strip() == b"started"
    await _until_beats(folder, more_than=_beats(folder) + 3)


# --- a Windows call that fails ------------------------------------------------


@windows_only
@pytest.mark.parametrize("broken", ["OpenProcess", "NtResumeProcess"])
async def test_a_shell_that_cannot_be_resumed_is_ended(
    folder: Path, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    shells: list[Process] = []
    open_process = anyio.open_process

    async def remember(*args: Any, **kwargs: Any) -> Process:
        shells.append(await open_process(*args, **kwargs))
        return shells[-1]

    monkeypatch.setattr(anyio, "open_process", remember)
    if broken == "OpenProcess":
        monkeypatch.setattr(execution._kernel32, broken, lambda *_args: None)  # noqa: SLF001
    else:
        monkeypatch.setattr(execution._ntdll, broken, lambda _handle: -1)  # noqa: SLF001

    with pytest.raises(OSError):
        await HostCommandExecutor().run("echo ran> ran", cwd=folder)

    assert shells[0].returncode is not None
    assert not (folder / "ran").exists()


@windows_only
async def test_a_command_without_a_job_still_runs(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        execution._kernel32,  # noqa: SLF001
        "AssignProcessToJobObject",
        lambda *_args: 0,
    )

    result = await HostCommandExecutor().run("echo ran", cwd=folder)

    assert result == CommandResult(0, b"ran\r\n", b"")

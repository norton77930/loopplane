"""Sandboxed run_command execution tests (spec 052; ADR 0004). Offline.

The seam + the default host executor + the Windows ConfigError are tested here; the real
POSIX jail (rlimit termination + env-scrub) is skipif(not POSIX)-gated for POSIX/WSL CI
(this box is Windows)."""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest

from loopplane.context import RunContext
from loopplane.gateway.spi import AdapterOutput, ErrorOutput
from loopplane.model.content import TextBlock
from loopplane.tools.execution import (
    CommandResult,
    HostCommandExecutor,
    LocalJailCommandExecutor,
    ResourceLimits,
    UnsupportedPlatformError,
)
from loopplane.tools.internal import InternalToolAdapter

pytestmark = pytest.mark.anyio

_POSIX = os.name == "posix"


def _ctx(tmp_path: Path) -> RunContext:
    return RunContext(session_id="s", working_scope=tmp_path)


async def _invoke(
    adapter: InternalToolAdapter,
    name: str,
    call_input: dict[str, object],
    ctx: RunContext,
) -> list[AdapterOutput]:
    return [output async for output in adapter.invoke(name, call_input, ctx)]


class _FakeExecutor:
    """A canned executor: records the call, returns a fixed result (or raises)."""

    def __init__(
        self, result: CommandResult | None = None, *, raise_oserror: bool = False
    ) -> None:
        self.calls: list[tuple[str, Path]] = []
        self._result = result or CommandResult(0, b"", b"")
        self._raise = raise_oserror

    async def run(self, command: str, *, cwd: Path) -> CommandResult:
        self.calls.append((command, cwd))
        if self._raise:
            raise OSError("spawn failed")
        return self._result


# --- US2: default + seam ------------------------------------------------------


def test_default_executor_is_host() -> None:
    assert isinstance(InternalToolAdapter()._executor, HostCommandExecutor)  # noqa: SLF001


async def test_default_run_command_executes_real_command(tmp_path: Path) -> None:
    # The default (the unconfined host shell) runs a real benign command.
    adapter = InternalToolAdapter()
    outputs = await _invoke(
        adapter, "run_command", {"command": "echo sandbox-ok"}, _ctx(tmp_path)
    )
    text = "".join(o.text for o in outputs if isinstance(o, TextBlock))
    assert "sandbox-ok" in text


async def test_seam_honored_with_fake(tmp_path: Path) -> None:
    fake = _FakeExecutor(CommandResult(0, b"from-fake\n", b""))
    adapter = InternalToolAdapter(command_executor=fake)
    (out,) = await _invoke(adapter, "run_command", {"command": "x"}, _ctx(tmp_path))
    assert isinstance(out, TextBlock) and "from-fake" in out.text
    assert fake.calls and fake.calls[0][0] == "x"


async def test_fake_nonzero_exit_surfaces_error(tmp_path: Path) -> None:
    fake = _FakeExecutor(CommandResult(1, b"", b"boom"))
    adapter = InternalToolAdapter(command_executor=fake)
    outputs = await _invoke(adapter, "run_command", {"command": "x"}, _ctx(tmp_path))
    errors = [o for o in outputs if isinstance(o, ErrorOutput)]
    assert errors and "exit code 1" in errors[0].message and "boom" in errors[0].message


async def test_contained_oserror(tmp_path: Path) -> None:
    adapter = InternalToolAdapter(command_executor=_FakeExecutor(raise_oserror=True))
    (out,) = await _invoke(adapter, "run_command", {"command": "x"}, _ctx(tmp_path))
    assert isinstance(out, ErrorOutput) and "cannot run command" in out.message


# --- US3: honest cross-platform jail ------------------------------------------


@pytest.mark.skipif(os.name == "posix", reason="Windows-only: jail unsupported here")
def test_local_jail_raises_on_windows() -> None:
    with pytest.raises(UnsupportedPlatformError):
        LocalJailCommandExecutor()


async def test_local_jail_does_not_run_when_limits_cannot_be_applied(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Where the jail is unsupported (Windows), requesting it is a configuration
    # error and runs nothing. On POSIX construction succeeds; the check below matters.
    from loopplane.host.config import ConfigError

    if not _POSIX:
        with pytest.raises(ConfigError):
            LocalJailCommandExecutor()

    probed = {"n": 0}
    ran: list[str] = []

    def failing_setrlimit(_which: int, _limits: tuple[int, int]) -> None:
        probed["n"] += 1
        raise OSError("rlimit refused")

    monkeypatch.setattr(
        "loopplane.tools.execution.resource",
        SimpleNamespace(
            setrlimit=failing_setrlimit,
            RLIMIT_CPU=0,
            RLIMIT_AS=1,
            RLIMIT_FSIZE=2,
            RLIMIT_NPROC=3,
        ),
    )
    monkeypatch.setattr("loopplane.tools.execution._POSIX", True)

    def fake_popen(*args: object, **kwargs: object) -> _FakeShell:
        preexec = kwargs.get("preexec_fn")
        if callable(preexec):
            preexec()
        ran.append(str(args[0]) if args else "")
        return _FakeShell()

    monkeypatch.setattr("loopplane.tools.execution.subprocess.Popen", fake_popen)
    jail = LocalJailCommandExecutor()
    try:
        await jail.run("echo should-not-run", cwd=tmp_path)
    except OSError:
        pass
    assert probed["n"] >= 1
    assert ran == []


class _FakeShell:
    """A jailed shell whose child holds the output pipes: only the end of the whole
    process group lets the reading end. It runs on every platform."""

    pid = 4321

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        self.returncode: int | None = None
        self.reading = threading.Event()
        self.group_ended = threading.Event()
        self.time_limit_passed = False

    def __enter__(self) -> _FakeShell:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.wait()

    def communicate(
        self, _input: object = None, timeout: float | None = None
    ) -> tuple[bytes, bytes]:
        self.reading.set()
        if timeout is not None and not self.group_ended.wait(timeout):
            self.time_limit_passed = True
            raise subprocess.TimeoutExpired("x", timeout, b"part", b"err")
        self.returncode = -9
        return b"", b""

    def kill(self) -> None:
        """Ends the shell only."""

    def wait(self, timeout: float | None = None) -> int:
        self.returncode = -9
        return -9


@pytest.fixture
def jailed(monkeypatch: pytest.MonkeyPatch) -> tuple[_FakeShell, list[int]]:
    """A fake jailed shell, and the process groups that were killed."""
    shell = _FakeShell()
    killed: list[int] = []

    def killpg(group: int, _number: int) -> None:
        killed.append(group)
        shell.group_ended.set()

    monkeypatch.setattr("loopplane.tools.execution._POSIX", True)
    monkeypatch.setattr(
        "loopplane.tools.execution.subprocess.Popen", lambda *_a, **_k: shell
    )
    monkeypatch.setattr(os, "killpg", killpg, raising=False)
    return shell, killed


async def test_local_jail_stop_ends_the_process_group(
    tmp_path: Path, jailed: tuple[_FakeShell, list[int]]
) -> None:
    shell, killed = jailed
    jail = LocalJailCommandExecutor(limits=ResourceLimits(wall_seconds=3))
    scope = anyio.CancelScope()

    async def run() -> None:
        with scope:
            await jail.run("sleep 30; true", cwd=tmp_path)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(run)
        with anyio.fail_after(30):
            while not shell.reading.is_set():
                await anyio.sleep(0.01)
        scope.cancel()

    assert scope.cancelled_caught
    assert killed == [shell.pid]
    assert not shell.time_limit_passed


async def test_local_jail_time_limit_ends_the_process_group(
    tmp_path: Path, jailed: tuple[_FakeShell, list[int]]
) -> None:
    shell, killed = jailed
    jail = LocalJailCommandExecutor(limits=ResourceLimits(wall_seconds=0))

    result = await jail.run("sleep 30; true", cwd=tmp_path)

    assert killed == [shell.pid]
    assert result == CommandResult(
        124, b"part", b"err\n[command timed out and was terminated]"
    )


@pytest.mark.skipif(not _POSIX, reason="POSIX local jail")
def test_local_jail_scrubs_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("SECRET_TOKEN", "do-not-leak")
    jail = LocalJailCommandExecutor(env_allowlist=("PATH",))
    scrubbed = jail._scrubbed_env()  # noqa: SLF001
    assert scrubbed == {"PATH": "/usr/bin"}
    assert "SECRET_TOKEN" not in scrubbed


@pytest.mark.skipif(not _POSIX, reason="POSIX local jail")
async def test_local_jail_runs_normal_command(tmp_path: Path) -> None:
    jail = LocalJailCommandExecutor()
    result = await jail.run("echo jailed", cwd=tmp_path)
    assert result.returncode == 0 and b"jailed" in result.stdout


@pytest.mark.skipif(not _POSIX, reason="POSIX local jail")
async def test_local_jail_contains_over_limit_command(tmp_path: Path) -> None:
    # A tiny file-size rlimit: writing a large file is terminated (SIGXFSZ) -> non-zero,
    # contained (no hang, no raise-through).
    jail = LocalJailCommandExecutor(
        limits=ResourceLimits(file_size_bytes=1024),
    )
    result = await jail.run("head -c 5000000 /dev/zero > big.bin", cwd=tmp_path)
    assert result.returncode != 0  # terminated / failed, never a hang


@pytest.mark.skipif(not _POSIX, reason="POSIX local jail")
async def test_local_jail_wall_clock_timeout(tmp_path: Path) -> None:
    # A sleeping command is NOT bounded by RLIMIT_CPU; the wall-clock timeout terminates
    # it -> a contained non-zero result, never a hang past the Gateway's call timeout.
    jail = LocalJailCommandExecutor(limits=ResourceLimits(wall_seconds=1))
    result = await jail.run("sleep 30", cwd=tmp_path)
    assert result.returncode != 0
    assert b"timed out" in result.stderr

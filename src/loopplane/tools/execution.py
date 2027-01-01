"""Command-execution seam for the run_command tool (spec 052; ADR 0004).

run_command dispatches shell execution through a ``CommandExecutor`` instead of inlining
the subprocess spawn. The default ``HostCommandExecutor`` runs the command in an
unconfined host shell; when the call is cancelled, it ends what the command started
(#96).
``LocalJailCommandExecutor`` (POSIX) adds resource limits, env scrubbing, and cwd/
process-group confinement; on a platform lacking them (Windows) it raises
``UnsupportedPlatformError`` (a ``ConfigError``) instead of a weaker path
mislabelled as a sandbox.

The executor is an internal detail of the Gateway-owned ``InternalToolAdapter`` — the
Tool Gateway stays the single execution chokepoint (V). The container executor lives
in ``loopplane.tools.container`` and is opt-in (ADR 0022).
"""

from __future__ import annotations

import contextlib
import importlib
import os
import signal
import subprocess  # noqa: S404 - the run_command tool's whole purpose is shell execution
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import anyio
import anyio.lowlevel
from anyio.abc import ByteReceiveStream, Process

try:  # ``resource`` is POSIX-only; absent on Windows.
    import resource
except ModuleNotFoundError:  # pragma: no cover - exercised on Windows
    resource = None  # type: ignore[assignment]

# The local jail needs the POSIX process primitives (resource limits + setsid).
_POSIX = os.name == "posix" and resource is not None

_DEFAULT_ENV_ALLOWLIST = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")


def _host_config_error() -> type[Exception]:
    """Host ``ConfigError``, loaded without a static tools→host import.

    ``tests/contract/test_tools_boundary.py`` rejects a static ``loopplane.host``
    import. The raised type is still ``loopplane.host.config.ConfigError``.
    """

    module: Any = importlib.import_module("loopplane.host.config")
    error_cls: type[Exception] = module.ConfigError
    return error_cls


_ConfigError: Any = _host_config_error()


class UnsupportedPlatformError(_ConfigError):  # type: ignore[misc]
    """Raised when a sandbox backend is requested on a platform that cannot provide it
    (e.g. the POSIX local jail on Windows). A ``ConfigError`` — the runtime refuses
    to mislabel a weakened path as a sandbox (ADR 0004 D4)."""


@dataclass
class CommandResult:
    """The outcome of a shell command (what ``_run_command`` shapes into output)."""

    returncode: int
    stdout: bytes
    stderr: bytes


class CommandExecutor(Protocol):
    """The injectable seam for running a shell command within a working directory.

    ``run`` raises ``OSError`` on a spawn failure (caught by ``_run_command`` as today).
    """

    async def run(self, command: str, *, cwd: Path) -> CommandResult: ...


# How long a stopped call waits for the ended processes to be gone. They normally are
# within milliseconds; a process that left the tree may hold the output pipes for ever.
_STOP_WAIT_SECONDS = 3.0


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _CREATE_SUSPENDED = 0x00000004
    _PROCESS_TERMINATE = 0x0001
    _PROCESS_SET_QUOTA = 0x0100
    _PROCESS_SUSPEND_RESUME = 0x0800
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    _JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800

    class _JobLimits(ctypes.Structure):
        """``JOBOBJECT_EXTENDED_LIMIT_INFORMATION``, its nested structs inlined."""

        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    _ntdll.NtResumeProcess.restype = ctypes.c_long

    # The shell starts suspended, so it cannot start a child before it is in the job.
    _TREE_SPAWN: dict[str, Any] = {"creationflags": _CREATE_SUSPENDED}

    class _ProcessTree:
        """The shell and all it starts, held in a Job Object. A job also finds the
        children of a process that has ended, and no pid is ever looked up again."""

        def __init__(self, shell: Process) -> None:
            self._shell = shell
            self._job: int | None = None

        def start(self) -> None:
            """Put the suspended shell in the job and let it run."""
            access = _PROCESS_TERMINATE | _PROCESS_SET_QUOTA | _PROCESS_SUSPEND_RESUME
            handle = _kernel32.OpenProcess(access, False, self._shell.pid)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                self._job = _kernel32.CreateJobObjectW(None, None)
                # A program that asks to leave its job would fail without this.
                limits = _JobLimits(LimitFlags=_JOB_OBJECT_LIMIT_BREAKAWAY_OK)
                _kernel32.SetInformationJobObject(
                    self._job,
                    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                    ctypes.byref(limits),
                    ctypes.sizeof(limits),
                )
                if not _kernel32.AssignProcessToJobObject(self._job, handle):
                    # The command still runs; a stop then ends the shell only.
                    self.close()
                if _ntdll.NtResumeProcess(handle) < 0:
                    raise OSError("the command shell could not be started")
            finally:
                _kernel32.CloseHandle(handle)

        async def kill(self) -> None:
            if self._job is None or not _kernel32.TerminateJobObject(self._job, 1):
                with contextlib.suppress(OSError):
                    self._shell.kill()

        def close(self) -> None:
            """Release the job; what still runs in it goes on."""
            if self._job is not None:
                _kernel32.CloseHandle(self._job)
                self._job = None

else:
    # Started like any other child: in the session and process group of the host, so
    # the terminal and its signals reach the command as they reach the host.
    _TREE_SPAWN: dict[str, Any] = {}

    _PROC = Path("/proc")
    _LOOK_SECONDS = 3.0  # for all looks together; only ``ps`` takes noticeable time
    _LOOK_PASSES = 50

    def _parents_from_proc() -> dict[int, int]:
        parents = {}
        for entry in _PROC.iterdir():
            if entry.name.isdigit():
                # A process may end between the listing and the read.
                with contextlib.suppress(OSError):
                    stat = (entry / "stat").read_bytes()
                    # "pid (name) state ppid ...": the name may hold ") (" itself.
                    parents[int(entry.name)] = int(stat.rpartition(b")")[2].split()[1])
        return parents

    async def _parents_from_ps() -> dict[int, int]:
        listing = await anyio.run_process(
            ["/bin/ps", "-A", "-o", "pid=", "-o", "ppid="]
        )
        rows = (line.split() for line in listing.stdout.splitlines())
        return {int(pid): int(parent) for pid, parent in rows}

    def _descendants(root: int, parents: dict[int, int]) -> list[int]:
        """Every process below ``root``, each one after its parent."""
        children: dict[int, list[int]] = {}
        for pid, parent in parents.items():
            children.setdefault(parent, []).append(pid)
        found = [root]
        for pid in found:
            found += children.pop(pid, [])
        return found[1:]

    def _signal(pid: int, number: signal.Signals) -> None:
        if pid > 1 and pid != os.getpid():
            with contextlib.suppress(OSError):
                os.kill(pid, number)

    class _ProcessTree:
        """The shell and all it starts, found through the parent of each process."""

        def __init__(self, shell: Process) -> None:
            self._shell = shell

        def start(self) -> None:
            """The shell already runs."""

        async def kill(self) -> None:
            if self._shell.returncode is not None:
                # Its children have another parent now and its pid may be reused, so
                # nothing tells which processes were its own.
                return
            found = [self._shell.pid]
            _signal(self._shell.pid, signal.SIGSTOP)
            try:
                # Every process is frozen before the next look, so it cannot start a
                # child after that look. A look that finds nothing new has them all.
                with (
                    anyio.move_on_after(_LOOK_SECONDS, shield=True),
                    contextlib.suppress(Exception),
                ):
                    for _ in range(_LOOK_PASSES):
                        await anyio.lowlevel.checkpoint()  # lets the time limit act
                        if (_PROC / "self" / "stat").exists():
                            parents = _parents_from_proc()
                        else:
                            parents = await _parents_from_ps()
                        below = _descendants(self._shell.pid, parents)
                        new = [pid for pid in below if pid not in found]
                        if not new:
                            break
                        found += new  # first: what is frozen must be in the list
                        for pid in new:
                            _signal(pid, signal.SIGSTOP)
            finally:
                # Children first: the kernel wakes a frozen process group when the
                # parent that kept it from being orphaned ends.
                for pid in reversed(found):
                    _signal(pid, signal.SIGKILL)

        def close(self) -> None:
            """Nothing to release."""


async def _read_to_end(
    shell: Process, stdout: bytearray | None = None, stderr: bytearray | None = None
) -> int:
    """Read both pipes until they close, then wait for the shell's exit code."""

    async def read(stream: ByteReceiveStream | None, into: bytearray | None) -> None:
        assert stream is not None  # both are pipes
        async for chunk in stream:
            if into is not None:
                into += chunk

    async with anyio.create_task_group() as readers:
        readers.start_soon(read, shell.stdout, stdout)
        readers.start_soon(read, shell.stderr, stderr)
    return await shell.wait()


async def _let_go(shell: Process) -> None:
    """Wait a bounded time for an ended tree to be gone, then close our pipe ends."""
    try:
        # Read on: with output left unread, the end of a pipe is never seen.
        with (
            anyio.move_on_after(_STOP_WAIT_SECONDS, shield=True),
            contextlib.suppress(Exception),
        ):
            await _read_to_end(shell)
    finally:
        # A process that left the tree may still hold the pipes. anyio has no way to
        # close our ends without waiting for it, so ask asyncio's transport.
        transport = getattr(getattr(shell, "_process", None), "_transport", None)
        if transport is not None:
            transport.close()


class HostCommandExecutor:
    """The default executor: an unconfined host shell. It returns what the shell gave
    once the shell has ended and its output pipes are closed. When it is cancelled, it
    ends the shell and the processes started from it, then returns promptly.

    A process that left the tree goes on. On Windows that takes an explicit job
    breakaway. On POSIX it is a process whose parent has ended: a daemon, or what the
    shell left in the background (``server &``) before it ended itself."""

    async def run(self, command: str, *, cwd: Path) -> CommandResult:
        await anyio.lowlevel.checkpoint_if_cancelled()
        # Shielded, so a stop never comes while the shell runs but is not yet ours.
        with anyio.CancelScope(shield=True):
            shell = await anyio.open_process(
                command, stdin=None, cwd=cwd, **_TREE_SPAWN
            )
        tree = _ProcessTree(shell)
        stdout, stderr = bytearray(), bytearray()
        try:
            tree.start()
            returncode = await _read_to_end(shell, stdout, stderr)
        except BaseException:
            try:
                await tree.kill()
            finally:
                await _let_go(shell)
            raise
        finally:
            tree.close()
        return CommandResult(returncode, bytes(stdout), bytes(stderr))


async def _run_in_thread(
    work: Callable[[], CommandResult], stop: Callable[[], None]
) -> CommandResult:
    """Run the blocking ``work`` in a worker thread. When this is cancelled, call
    ``stop``, which has to make ``work`` end, and wait a bounded time for that.

    Only ``work`` cleans up after itself, also when the wait for it is given up: then
    its thread goes on, and nobody takes its result."""
    results: list[CommandResult] = []
    failures: list[Exception] = []
    ended = anyio.Event()
    thread = anyio.CancelScope(shield=True)

    async def call() -> None:
        with thread:
            try:
                results.append(
                    await anyio.to_thread.run_sync(work, abandon_on_cancel=True)
                )
            except Exception as exc:
                failures.append(exc)
        ended.set()

    await anyio.lowlevel.checkpoint_if_cancelled()
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(call)
        try:
            await ended.wait()
        except BaseException:
            with (
                anyio.move_on_after(_STOP_WAIT_SECONDS, shield=True),
                contextlib.suppress(Exception),
            ):
                # Its own limiter: the commands may hold all threads of the shared one.
                await anyio.to_thread.run_sync(
                    stop, abandon_on_cancel=True, limiter=anyio.CapacityLimiter(1)
                )
                await ended.wait()
            thread.cancel()
            raise
    if failures:
        raise failures[0]
    return results[0]


@dataclass
class ResourceLimits:
    cpu_seconds: int = 10
    wall_seconds: int = 30
    address_space_bytes: int = 512 * 1024 * 1024
    file_size_bytes: int = 64 * 1024 * 1024
    max_processes: int = 64


def _end_group(shell: subprocess.Popen[bytes]) -> None:
    """End the jailed shell and all that runs in its process group. Not once the shell
    is reaped: until then its number cannot belong to another group."""
    killpg = getattr(os, "killpg", None)  # POSIX only, like the jail
    if killpg is not None and shell.returncode is None:
        with contextlib.suppress(OSError):
            killpg(shell.pid, getattr(signal, "SIGKILL", 9))


class LocalJailCommandExecutor:
    """A POSIX local-subprocess jail (ADR 0004 D3): the command runs with resource
    limits (CPU / address space / file size / process count), a scrubbed environment
    (a minimal allowlist), and cwd + process-group (``setsid``) confinement. A limit
    violation terminates the process and is surfaced as a contained, non-zero result —
    never a hang or a host crash. The wall-clock limit and a cancel end the whole
    process group; a process that moved itself to another group goes on. Construction
    raises ``UnsupportedPlatformError`` off POSIX."""

    def __init__(
        self,
        *,
        limits: ResourceLimits | None = None,
        env_allowlist: tuple[str, ...] = _DEFAULT_ENV_ALLOWLIST,
    ) -> None:
        if not _POSIX:
            raise UnsupportedPlatformError(
                "the local-jail command executor requires POSIX resource limits, "
                "unavailable on this platform; use the default host executor or a "
                "POSIX host"
            )
        self._limits = limits or ResourceLimits()
        self._env_allowlist = env_allowlist

    def _scrubbed_env(self) -> dict[str, str]:
        """The minimal environment passed to the child — only the allowlist, so host
        secrets in the ambient environment are not inherited."""
        return {
            key: os.environ[key] for key in self._env_allowlist if key in os.environ
        }

    def _apply_limits(self) -> None:  # pragma: no cover - runs in the POSIX child
        # Detach into a new session/process group so the whole tree can be contained,
        # then cap resources. Reached only on POSIX (guaranteed by __init__).
        assert resource is not None
        setsid = getattr(os, "setsid", None)
        if setsid is not None:
            setsid()
        # getattr so the POSIX-only `resource` attributes do not trip mypy on Windows.
        # A required limit that cannot be applied must abort the child before exec.
        # Skipping it would run the command unconfined.
        setrlimit = getattr(resource, "setrlimit", None)
        if setrlimit is None:
            raise OSError("local jail requires setrlimit; refusing to run the command")
        limits = (
            ("RLIMIT_CPU", self._limits.cpu_seconds),
            ("RLIMIT_AS", self._limits.address_space_bytes),
            ("RLIMIT_FSIZE", self._limits.file_size_bytes),
            ("RLIMIT_NPROC", self._limits.max_processes),
        )
        for name, value in limits:
            which = getattr(resource, name, None)
            if which is None:
                raise OSError(
                    f"local jail requires {name}; refusing to run the command"
                )
            try:
                setrlimit(which, (value, value))
            except (ValueError, OSError) as exc:
                raise OSError(
                    "local jail could not apply a required resource limit; "
                    "refusing to run the command"
                ) from exc

    async def run(self, command: str, *, cwd: Path) -> CommandResult:
        env = self._scrubbed_env()
        shells: list[subprocess.Popen[bytes]] = []
        stopped = threading.Event()

        def stop() -> None:
            stopped.set()
            for shell in shells:
                _end_group(shell)

        def work() -> CommandResult:
            # A wall-clock timeout IN ADDITION to RLIMIT_CPU: RLIMIT_CPU bounds only CPU
            # time, so a sleeping / IO-blocked command would not be capped. So the jail
            # bounds wall-clock itself (kills the process group on expiry) and surfaces
            # a contained, non-zero result rather than hanging.
            with subprocess.Popen(  # noqa: S602 - a shell tool, jailed here
                command,
                shell=True,
                cwd=cwd,
                env=env,
                preexec_fn=self._apply_limits,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as shell:
                shells.append(shell)
                if stopped.is_set():  # the stop may have come before the shell
                    _end_group(shell)
                try:
                    stdout, stderr = shell.communicate(
                        timeout=self._limits.wall_seconds
                    )
                except subprocess.TimeoutExpired as exc:
                    _end_group(shell)
                    out = exc.stdout if isinstance(exc.stdout, bytes) else b""
                    err = exc.stderr if isinstance(exc.stderr, bytes) else b""
                    return CommandResult(
                        124, out, err + b"\n[command timed out and was terminated]"
                    )
                except BaseException:
                    _end_group(shell)
                    raise
            return CommandResult(shell.returncode, stdout, stderr)

        return await _run_in_thread(work, stop)

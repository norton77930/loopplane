"""The Internal Tool Adapter and the baseline tool set (FR-030–FR-034):
file reading, file writing with the stale-write guard, content search,
command execution, and asking the user a question — each reachable only
through the Gateway.
"""

from __future__ import annotations

import fnmatch
import hashlib
import heapq
import json
import os
import re
import time
from collections.abc import AsyncIterator, Callable, Generator, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath, PureWindowsPath

import anyio

from loopplane.context import RunContext
from loopplane.errors import ErrorCategory
from loopplane.events.envelope import Question
from loopplane.gateway.spi import AdapterOutput, ErrorOutput
from loopplane.line_patterns import (
    LineTooLargeError,
    UnsupportedPatternError,
    compile_pattern,
)
from loopplane.memory.store import MemoryEntry, MemoryStore
from loopplane.model.boundary import ToolDescriptor
from loopplane.model.content import TextBlock
from loopplane.tools.execution import CommandExecutor, HostCommandExecutor

_SEARCH_MATCH_LIMIT = 100
# How long grep reads the lines of one file before it lets other tasks run.
_SECONDS_BETWEEN_YIELDS = 0.05
# How many of the lines that ``grep`` could not search it names.
_LINES_NAMED = 5

# read_file and edit_file refuse bytes that are not UTF-8 text; the sentence
# names no path (maintainer ruling, 2026-12-04).
_NOT_TEXT = "This file is not text (not valid UTF-8), so it was not read."

# A refused path is not repeated: an absolute or `..` input names host folders.
# Messages repeat `{raw}` only after the scope check passed, so it names a path
# inside the scope; an absolute in-scope input is repeated as given (accepted:
# the contract forbids naming a path outside the scope).
_OUTSIDE_SCOPE = "path resolves outside the working scope"


def _is_showable_pattern(pattern: str) -> bool:
    """Whether a glob pattern may be repeated in a message.

    Decided from the text alone, the same on every platform and without looking
    at the filesystem: a pattern that could name a place outside the scope (a
    ``..`` part or a ``:`` in any part, split on both ``/`` and ``\\``; a leading
    separator or ``~``; a drive, root or anchor) is never repeated.
    """
    if pattern.startswith(("/", "\\", "~")):
        return False
    if any(part == ".." or ":" in part for part in re.split(r"[\\/]", pattern)):
        return False
    return not any(
        pure.drive or pure.root or pure.anchor
        for pure in (PurePath(pattern), PureWindowsPath(pattern))
    )


def _shown_pattern(pattern: str) -> str:
    """The pattern as a message repeats it, or nothing when it may not."""
    return f" {pattern!r}" if _is_showable_pattern(pattern) else ""


def _os_error_reason(exc: OSError, fallback: str) -> str:
    """A fixed reason for ``exc`` that names no path and carries no OS text.

    Decided by the exception class (which Python picks from the errno), never by
    the message: ``str(exc)`` holds the absolute path and localized OS wording.
    """
    if isinstance(exc, FileNotFoundError):
        return "no such file or directory"
    if isinstance(exc, IsADirectoryError):
        return "it is a directory"
    if isinstance(exc, NotADirectoryError):
        return "a part of the path is not a directory"
    if isinstance(exc, PermissionError):
        return "permission denied"
    if isinstance(exc, FileExistsError):
        return "a file already exists there"
    return fallback


_MAX_TODO_ITEMS = 100

_TODO_STATUSES = ("pending", "in_progress", "completed")

_DESCRIPTORS = [
    ToolDescriptor(
        name="read_file",
        description="Read a text file and return its content.",
        input_schema={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
        concurrency_safe=True,
        read_only=True,
    ),
    ToolDescriptor(
        name="write_file",
        description=(
            "Write or overwrite a text file. Overwriting an existing file "
            "requires that it was read in this session and has not changed "
            "since that read; creating a new file is exempt."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    ),
    ToolDescriptor(
        name="edit_file",
        description=(
            "Replace a uniquely-occurring substring in an existing text file. "
            "The file must have been read in this session and be unchanged "
            "since that read; old_string must occur exactly once and must "
            "differ from new_string."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_string": {"type": "string"},
                "new_string": {"type": "string"},
            },
            "required": ["path", "old_string", "new_string"],
            "additionalProperties": False,
        },
    ),
    ToolDescriptor(
        name="search_files",
        description=(
            "Search files under a directory for lines containing a substring."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "path": {"type": "string"},
            },
            "required": ["pattern"],
            "additionalProperties": False,
        },
        concurrency_safe=True,
        read_only=True,
    ),
    ToolDescriptor(
        name="glob_files",
        description=(
            "List files under the working scope whose path matches a glob "
            "pattern (for example '**/*.py'); returns scope-relative paths."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "path": {"type": "string"},
            },
            "required": ["pattern"],
            "additionalProperties": False,
        },
        concurrency_safe=True,
        read_only=True,
    ),
    ToolDescriptor(
        name="grep",
        description=(
            "Search file contents by regular expression within the working "
            "scope; look-around and back-references are not supported. "
            "output_mode is one of 'content' (matching lines), "
            "'files_with_matches' (matching paths), or 'count' (number of "
            "matching lines per file); it defaults to 'content'."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "path": {"type": "string"},
                "output_mode": {
                    "type": "string",
                    "enum": ["content", "files_with_matches", "count"],
                },
            },
            "required": ["pattern"],
            "additionalProperties": False,
        },
        concurrency_safe=True,
        read_only=True,
    ),
    ToolDescriptor(
        name="run_command",
        description="Run a shell command inside the working scope.",
        input_schema={
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
            "additionalProperties": False,
        },
    ),
    ToolDescriptor(
        name="ask_user",
        description="Ask the user one or more structured questions.",
        input_schema={
            "type": "object",
            "properties": {
                "questions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string"},
                            "options": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                        "required": ["text"],
                        "additionalProperties": False,
                    },
                    "minItems": 1,
                }
            },
            "required": ["questions"],
            "additionalProperties": False,
        },
    ),
    ToolDescriptor(
        name="exit_plan_mode",
        description=(
            "Submit a proposed plan for the user to approve before executing. "
            "Use this only after read-only investigation: pass the plan as text; "
            "on approval the agent leaves plan mode and may use all tools, on "
            "rejection it stays in plan mode."
        ),
        input_schema={
            "type": "object",
            "properties": {"plan": {"type": "string"}},
            "required": ["plan"],
            "additionalProperties": False,
        },
        # Not read-only: it mutates run state (clears plan mode on approval) and
        # requests a human decision. The plan-mode policy allowlists it by name so it
        # stays callable while planning (spec 038).
    ),
    ToolDescriptor(
        name="todo_write",
        description=(
            "Record the agent's task list for this run. Replaces the current "
            "list with the provided items; each item has a short 'content' and "
            "a 'status' of 'pending', 'in_progress', or 'completed'. Submit an "
            "empty list to clear it."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "todos": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "content": {"type": "string"},
                            "status": {
                                "type": "string",
                                "enum": ["pending", "in_progress", "completed"],
                            },
                        },
                        "required": ["content", "status"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["todos"],
            "additionalProperties": False,
        },
        # Not read-only: it mutates per-run state (the session's todo list).
    ),
    ToolDescriptor(
        name="notebook_edit",
        description=(
            "Edit a Jupyter notebook (.ipynb) cell within the working scope: "
            "replace a cell's source, insert a new code/markdown cell, or delete a "
            "cell, selected by index (mode is 'replace', 'insert', or 'delete'). The "
            "notebook must have been read in this session and be unchanged since."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "mode": {
                    "type": "string",
                    "enum": ["replace", "insert", "delete"],
                },
                "index": {"type": "integer", "minimum": 0},
                "source": {"type": "string"},
                "cell_type": {"type": "string", "enum": ["code", "markdown"]},
            },
            "required": ["path", "mode", "index"],
            "additionalProperties": False,
        },
        # Not read-only: it mutates the notebook file.
    ),
]


_MEMORY_WRITE_DESCRIPTOR = ToolDescriptor(
    name="memory_write",
    description="Create or update a durable memory entry.",
    input_schema={
        "type": "object",
        "properties": {
            "type": {"type": "string"},
            "name": {"type": "string"},
            "description": {"type": "string"},
            "body": {"type": "string"},
        },
        "required": ["name", "description", "body"],
        "additionalProperties": False,
    },
)


_UNDO_FILE_DESCRIPTOR = ToolDescriptor(
    name="undo_file",
    description=(
        "Undo the most recent change this run made to a file (write_file / "
        "edit_file / notebook_edit), restoring its previous content. Pass the same "
        "'path'; call again to walk back further. Reports when nothing is left to undo."
    ),
    input_schema={
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
        "additionalProperties": False,
    },
)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _PathOutsideScopeError(ValueError):
    """The requested path resolves outside the run's working scope."""


_CASE_SENSITIVE_PATHS = os.path.normcase("Aa") == "Aa"


def _is_wildcard(part: str) -> bool:
    return any(char in part for char in "*?[")


# Where a walk stands in a glob pattern: the set of pattern positions the
# path walked so far can have reached (a non-deterministic matcher's states),
# so matching never backtracks.
_GlobState = frozenset[int]


class _GlobPattern:
    """A relative glob with ``Path.glob``'s rules (``**`` = any number of
    directories, consecutive ``**`` mean one; case-insensitive where the
    platform's paths are), matched one path part at a time so the walk itself
    stays confined to the scope.

    ``prefix`` is the leading run of literal directory parts (``..`` included),
    where the walk starts; ``parts`` is the rest, matched below that start.
    ``names_directories`` marks a pattern that can match only directories.
    """

    def __init__(self, pattern: str) -> None:
        if not pattern:
            raise ValueError("Unacceptable pattern: the pattern is empty")
        pure = PurePath(pattern)
        if pure.drive or pure.root:
            raise NotImplementedError("Non-relative patterns are unsupported")
        parts: list[str] = []
        for part in pure.parts:
            if part not in ("**", "..") and "**" in part:
                raise ValueError(
                    "Invalid pattern: '**' can only be an entire path component"
                )
            if not (part == "**" and parts and parts[-1] == "**"):
                parts.append(part)
        literal = 0
        while literal < len(parts) - 1 and not (
            parts[literal] == "**" or _is_wildcard(parts[literal])
        ):
            literal += 1
        self.prefix = tuple(parts[:literal])
        self.parts = tuple(parts[literal:])
        # A trailing ".." after a literal prefix is matched as a name and so
        # matches nothing, as in Path.glob; after a wildcard it would leave the
        # directory the walk reached, so it is refused.
        if ".." in self.parts[1:]:
            raise ValueError("Invalid pattern: '..' cannot follow a wildcard")
        self.names_directories = (
            not parts or parts[-1] == "**" or pattern.endswith(("/", os.sep))
        )
        flags = re.NOFLAG if _CASE_SENSITIVE_PATHS else re.IGNORECASE
        self._regex = {
            index: re.compile(fnmatch.translate(part), flags)
            for index, part in enumerate(self.parts)
            if part != "**"
        }
        self.start = self._closure({0})

    def _closure(self, positions: set[int]) -> _GlobState:
        # A "**" may match no directory at all, so standing before one also
        # means standing after it.
        reached = set(positions)
        for index in sorted(positions):
            while index < len(self.parts) and self.parts[index] == "**":
                index += 1
                reached.add(index)
        return frozenset(reached)

    def step(self, state: _GlobState, name: str) -> _GlobState:
        """The state after one more path part named ``name``."""
        reached: set[int] = set()
        for index in state:
            if index >= len(self.parts):
                continue
            if self.parts[index] == "**":
                reached.add(index)
            elif self._regex[index].match(name) is not None:
                reached.add(index + 1)
        return self._closure(reached)

    def accepts(self, state: _GlobState) -> bool:
        """Whether a file whose path ends in this state matches."""
        return len(self.parts) in state

    def may_descend(self, state: _GlobState) -> bool:
        """Whether a file below a directory in this state could match."""
        return any(index < len(self.parts) for index in state)


def _glob_start(base: Path, prefix: Sequence[str], scope: Path) -> Path | None:
    """The resolved directory a glob's literal ``prefix`` names under ``base``,
    or None when it names none inside ``scope``.

    As in ``Path.glob``, every part but ``..`` must be an existing directory
    (so ``nosuch/..`` names nothing) and a drive part (``C:``) is a name that
    nothing has. Unlike ``Path.glob``, no part — ``..`` included — may lead
    outside ``scope``, even if a later part comes back in (``../<scope>/``,
    ``linked/../``): that raises ``_PathOutsideScopeError`` at the first such
    part, before anything outside is probed, so the answer does not depend on
    what exists outside. A missing part does not end that check: the refusal is
    given before the person is asked, so ``nosuch/../../x`` and ``sub/../../x``
    must get the same one, and so must ``nosuch/../linked`` and ``sub/../linked``.
    A prefix may name a link inside the scope; the walk then starts where it leads.
    ``..`` after a link is what the platform makes of it: the link's own folder on
    Windows, the folder above the link's target elsewhere.

    Nothing can cancel this check, so no step looks up more than one name below a
    path that is already resolved, and no step is looked up twice.
    """
    # The resolved folders the prefix went through; ``..`` goes back on Windows.
    trail: list[tuple[Path, bool]] = [(base, True)]
    looked_up: dict[tuple[Path, str], tuple[Path, bool]] = {}
    any_missing = False
    # Levels below a missing path: nothing exists there, so they are only counted.
    below_missing = 0
    try:
        for part in prefix:
            if PurePath(part).drive or PurePath(part).root:
                return None
            current, exists = trail[-1]
            if not exists and (part != ".." or below_missing):
                below_missing += -1 if part == ".." else 1
                continue
            if part == ".." and os.name == "nt" and len(trail) > 1:
                trail.pop()
                continue
            step = (current, part)
            if step not in looked_up:
                found = (current / part).resolve()
                if not found.is_relative_to(scope):
                    raise _PathOutsideScopeError(_OUTSIDE_SCOPE)
                looked_up[step] = (found, found.is_dir())
            if part == "..":
                trail = [looked_up[step]]
            else:
                trail.append(looked_up[step])
            any_missing = any_missing or not trail[-1][1]
    except (OSError, RuntimeError):
        return None
    return None if any_missing else trail[-1][0]


async def _yield_to_cancel() -> None:
    """Let the event loop run between the files of a tree walk (#68).

    The walk itself never awaits, so without this a long search holds the
    loop until it ends: the run's cancel cannot be delivered, and the walk runs
    to its end after the person stopped it.
    """
    await anyio.lowlevel.checkpoint()


# How many entries of one directory are listed or put in order between two pauses.
_LISTING_STEP = 256


def _sorted_entries(directory: Path) -> Generator[None, None, list[Path]]:
    """``sorted(directory.iterdir())``, pausing every ``_LISTING_STEP`` entries so a
    huge directory does not hold up a cancel (#96); empty when it cannot be listed."""
    parts: list[list[Path]] = [[]]
    try:
        with os.scandir(directory) as found:
            for entry in found:
                if len(parts[-1]) >= _LISTING_STEP:
                    parts[-1].sort()
                    yield
                    parts.append([])
                parts[-1].append(directory / entry.name)
    except OSError:
        return []
    parts[-1].sort()
    entries: list[Path] = []
    for path in heapq.merge(*parts):
        entries.append(path)
        if len(entries) % _LISTING_STEP == 0:
            yield
    return entries


def _walk_scope(
    root: Path, scope: Path, glob: _GlobPattern | None = None
) -> Iterator[tuple[Path, Path] | None]:
    """Yield once per entry visited under ``root``: ``(path, resolved)`` for a
    file that lies inside ``scope`` (and matches ``glob``, when given), else
    ``None`` (a directory, a rejected or out-of-scope entry), in sorted path
    order; ``root`` and ``scope`` are resolved.

    The ``None`` visits exist so a caller can yield to the event loop per
    entry (#68): a walk that finds nothing still reaches the caller each step.
    Listing a large directory yields ``None`` in between as well.

    The walk enters only real child directories — a child whose resolved path
    is its parent's resolved path joined with its name. A directory link
    (symbolic link or junction), wherever it points, is never descended into,
    so each real directory is listed at most once, by its real path, no cycle
    can form, and the work is linear in the real directories. A link named
    explicitly is still searched: the caller resolves the ``path`` argument (or
    a glob's literal prefix) to the walk's ``root``.

    A file link that resolves inside ``scope`` is read and yielded once (the
    first path in sorted order that reaches its target); any entry resolving
    outside ``scope`` is skipped silently: never read, listed or reported.
    """
    no_glob: _GlobState = frozenset()
    yielded: set[Path] = set()
    stack: list[tuple[Path, _GlobState]] = []

    def enter(directory: Path, state: _GlobState) -> Generator[None, None, None]:
        entries = yield from _sorted_entries(directory)
        stack.extend((entry, state) for entry in reversed(entries))

    def visit(
        path: Path, parent_state: _GlobState
    ) -> Generator[None, None, tuple[Path, Path] | None]:
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError):
            return None
        if not resolved.is_relative_to(scope):
            return None
        state = glob.step(parent_state, path.name) if glob is not None else no_glob
        if resolved.is_dir():
            # ``path`` is built from a resolved directory, so it equals its own
            # resolved form exactly when it is a real child, not a link.
            if resolved == path and (glob is None or glob.may_descend(state)):
                yield from enter(resolved, state)
        elif (
            resolved.is_file()
            and resolved not in yielded
            and (glob is None or glob.accepts(state))
        ):
            yielded.add(resolved)
            return path, resolved
        return None

    yield from enter(root, glob.start if glob is not None else no_glob)
    while stack:
        yield (yield from visit(*stack.pop()))


@dataclass(frozen=True)
class _PlannedWrite:
    """A write that passed every check the tool makes; nothing is written yet."""

    target: Path
    # (session_id, resolved path): the key of the read record and the snapshots.
    key: tuple[str, str]
    # The bytes it replaces; None for a new file.
    prior: bytes | None
    encoded: bytes
    summary: str


@dataclass(frozen=True)
class _PlannedGlob:
    """A glob whose path and pattern stay inside the scope; nothing is listed yet."""

    base: Path
    glob: _GlobPattern
    # Where the walk starts; None when the pattern's literal prefix names nothing.
    start: Path | None


class InternalToolAdapter:
    def __init__(
        self,
        *,
        memory_store: MemoryStore | None = None,
        max_file_snapshots: int = 0,
        command_executor: CommandExecutor | None = None,
    ) -> None:
        # (session_id, resolved path) -> content digest at the last read.
        self._reads: dict[tuple[str, str], str] = {}
        self._memory = memory_store
        # The run_command execution seam (spec 052; ADR 0004): None -> the host executor
        # (the unconfined host shell; a stop ends what the command started); a
        # LocalJailCommandExecutor or DockerCommandExecutor sandboxes it.
        # Caller-injected like memory_store
        # (InternalToolAdapter is passed via RuntimeConfig.tool_adapters).
        self._executor = command_executor or HostCommandExecutor()
        # (session_id) -> the session's current todo list (spec 044).
        self._todos: dict[str, list[dict[str, str]]] = {}
        # File-edit undo (spec 054): a bounded, run-scoped, insertion-ordered log of
        # ((session_id, resolved path), prior raw bytes) snapshots taken before a
        # mutating tool overwrites an existing file. 0 (default) = off, byte-identical
        # (no snapshot side-effect, undo_file not registered); the oldest snapshot is
        # dropped once the cap is exceeded (the memory guard). Caller-injected like
        # memory_store (InternalToolAdapter is passed via RuntimeConfig.tool_adapters).
        self._max_file_snapshots = max_file_snapshots
        self._snapshots: list[tuple[tuple[str, str], bytes]] = []

    def describe(self) -> Sequence[ToolDescriptor]:
        descriptors = list(_DESCRIPTORS)
        if self._memory is not None:
            descriptors.append(_MEMORY_WRITE_DESCRIPTOR)
        if self._max_file_snapshots > 0:
            descriptors.append(_UNDO_FILE_DESCRIPTOR)
        return descriptors

    async def invoke(
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        handlers = {
            "read_file": self._read_file,
            "write_file": self._write_file,
            "edit_file": self._edit_file,
            "search_files": self._search_files,
            "glob_files": self._glob_files,
            "grep": self._grep,
            "run_command": self._run_command,
            "ask_user": self._ask_user,
            "exit_plan_mode": self._exit_plan_mode,
            "memory_write": self._memory_write,
            "todo_write": self._todo_write,
            "notebook_edit": self._notebook_edit,
            "undo_file": self._undo_file,
        }
        async for output in handlers[name](call_input, context):
            yield output

    async def precheck(
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> ErrorOutput | None:
        """Whether ``invoke`` would refuse this call before doing anything (ADR 0024
        D4, D5): every check of a tool that writes, and the scope of the tools that
        read or undo (for a glob, of its pattern too). Each is the function
        ``invoke`` itself calls, and none changes anything. ``None`` means no
        objection, or no check for the tool.
        """
        checks: dict[
            str,
            Callable[
                [dict[str, object], RunContext],
                Path | _PlannedWrite | _PlannedGlob | ErrorOutput,
            ],
        ] = {
            "write_file": self._plan_write,
            "edit_file": self._plan_edit,
            "notebook_edit": self._plan_notebook_edit,
            "read_file": self._check_scope,
            "search_files": self._check_scope,
            "glob_files": self._plan_glob,
            "grep": self._check_scope,
            "undo_file": self._check_scope,
        }
        check = checks.get(name)
        if check is None:
            return None
        outcome = check(call_input, context)
        return outcome if isinstance(outcome, ErrorOutput) else None

    async def shutdown(self) -> None:
        self._reads.clear()

    def _resolve(self, context: RunContext, raw: str) -> Path:
        """Resolve a tool-supplied path, confined to the run's working scope.

        Relative paths are joined to the scope; absolute paths and `..`
        escapes that land outside the scope are rejected, so the baseline
        file tools cannot read or write arbitrary locations on the host.
        """
        scope = context.working_scope.resolve()
        candidate = Path(raw)
        target = (candidate if candidate.is_absolute() else scope / candidate).resolve()
        if not target.is_relative_to(scope):
            raise _PathOutsideScopeError(_OUTSIDE_SCOPE)
        return target

    def path_below_scope(self, raw: str, context: RunContext) -> Path | None:
        """Where the file tools would go for ``raw``, relative to the run's working
        scope; ``None`` when that is outside it or cannot be resolved. For a host's
        own rules about paths (ADR 0031 D4): it never raises and changes nothing."""
        try:
            target = self._resolve(context, raw)
            return target.relative_to(context.working_scope.resolve())
        except (_PathOutsideScopeError, OSError, RuntimeError, ValueError):
            return None

    def _check_scope(
        self, call_input: dict[str, object], context: RunContext
    ) -> Path | ErrorOutput:
        """The resolved ``path`` input (the working scope itself when the tool lets
        it be left out), or the refusal when it lands outside the scope."""
        try:
            return self._resolve(context, str(call_input.get("path", ".")))
        except _PathOutsideScopeError as exc:
            return ErrorOutput(category=ErrorCategory.VALIDATION, message=str(exc))

    def _snapshot(self, key: tuple[str, str], prior: bytes) -> None:
        """Record a file's prior bytes before a mutating overwrite (spec 054). A no-op
        when undo is disabled (cap 0), so the mutating tools stay byte-identical;
        bounded — the oldest snapshot is dropped once the per-run cap is exceeded."""
        if self._max_file_snapshots <= 0:
            return
        self._snapshots.append((key, prior))
        while len(self._snapshots) > self._max_file_snapshots:
            self._snapshots.pop(0)

    async def _read_file(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        raw = str(call_input["path"])
        target = self._check_scope(call_input, context)
        if isinstance(target, ErrorOutput):
            yield target
            return
        try:
            data = target.read_bytes()
        except OSError as exc:
            reason = _os_error_reason(exc, "the file could not be read")
            yield ErrorOutput(message=f"cannot read {raw}: {reason}")
            return
        # Recorded even when the content is refused below: the stale-write
        # guard stops blind or stale overwrites, and a model told this file is
        # not text that then replaces it is neither.
        self._reads[(context.session_id, str(target))] = _digest(data)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            yield ErrorOutput(category=ErrorCategory.VALIDATION, message=_NOT_TEXT)
            return
        yield TextBlock(text=text)

    async def _write_file(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        plan = self._plan_write(call_input, context)
        if isinstance(plan, ErrorOutput):
            yield plan
            return
        try:
            plan.target.parent.mkdir(parents=True, exist_ok=True)
            # Bytes, not write_text: no newline translation on any platform.
            plan.target.write_bytes(plan.encoded)
        except OSError as exc:
            reason = _os_error_reason(exc, "the file could not be written")
            yield ErrorOutput(message=f"cannot write {call_input['path']}: {reason}")
            return
        if plan.prior is not None:
            # Snapshot the overwritten file's prior bytes for undo (spec 054).
            self._snapshot(plan.key, plan.prior)
        self._reads[plan.key] = _digest(plan.encoded)
        yield TextBlock(text=plan.summary)

    def _plan_write(
        self, call_input: dict[str, object], context: RunContext
    ) -> _PlannedWrite | ErrorOutput:
        """Every check ``write_file`` makes before it writes."""
        raw = str(call_input["path"])
        content = str(call_input["content"])
        target = self._check_scope(call_input, context)
        if isinstance(target, ErrorOutput):
            return target
        key = (context.session_id, str(target))
        prior_bytes: bytes | None = None
        if target.exists():
            # The stale-write guard (FR-034); new-file creation is exempt.
            recorded = self._reads.get(key)
            if recorded is None:
                return ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message=(
                        f"stale write rejected: {raw} exists but was not "
                        f"read in this session"
                    ),
                )
            try:
                prior_bytes = target.read_bytes()
            except OSError as exc:
                reason = _os_error_reason(exc, "the file could not be read")
                return ErrorOutput(message=f"cannot write {raw}: {reason}")
            if _digest(prior_bytes) != recorded:
                return ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message=(
                        f"stale write rejected: {raw} changed since it was "
                        f"last read in this session"
                    ),
                )
        return _PlannedWrite(
            target=target,
            key=key,
            prior=prior_bytes,
            encoded=content.encode("utf-8"),
            summary=f"wrote {len(content)} characters to {raw}",
        )

    async def _edit_file(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        """Replace a uniquely-occurring substring in an existing file, gated by
        the same stale-write guard as `_write_file` (FR-002, FR-003): the file
        must have been read this session and be unchanged since.
        """
        plan = self._plan_edit(call_input, context)
        if isinstance(plan, ErrorOutput):
            yield plan
            return
        try:
            # Bytes, not write_text: no newline translation on any platform.
            plan.target.write_bytes(plan.encoded)
        except OSError as exc:
            reason = _os_error_reason(exc, "the file could not be written")
            yield ErrorOutput(message=f"cannot edit {call_input['path']}: {reason}")
            return
        assert plan.prior is not None
        self._snapshot(plan.key, plan.prior)  # prior bytes, for undo (spec 054)
        self._reads[plan.key] = _digest(plan.encoded)
        yield TextBlock(text=plan.summary)

    def _plan_edit(
        self, call_input: dict[str, object], context: RunContext
    ) -> _PlannedWrite | ErrorOutput:
        """Every check ``edit_file`` makes before it writes."""
        raw = str(call_input["path"])
        old_string = str(call_input["old_string"])
        new_string = str(call_input["new_string"])
        if old_string == new_string:
            return ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=(
                    "old_string and new_string are identical; no change requested"
                ),
            )
        target = self._check_scope(call_input, context)
        if isinstance(target, ErrorOutput):
            return target
        try:
            data = target.read_bytes()
        except OSError as exc:
            reason = _os_error_reason(exc, "the file could not be read")
            return ErrorOutput(message=f"cannot edit {raw}: {reason}")
        key = (context.session_id, str(target))
        recorded = self._reads.get(key)
        if recorded is None:
            return ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=(
                    f"stale edit rejected: {raw} exists but was not read in "
                    f"this session"
                ),
            )
        if _digest(data) != recorded:
            return ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=(
                    f"stale edit rejected: {raw} changed since it was last "
                    f"read in this session"
                ),
            )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            # Decoding with replacement and writing back would corrupt the file.
            return ErrorOutput(category=ErrorCategory.VALIDATION, message=_NOT_TEXT)
        occurrences = text.count(old_string)
        if occurrences == 0:
            return ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=f"old_string not found in {raw}",
            )
        if occurrences > 1:
            return ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=(
                    f"old_string is not unique in {raw} ({occurrences} "
                    f"occurrences); add surrounding context to disambiguate"
                ),
            )
        return _PlannedWrite(
            target=target,
            key=key,
            prior=data,
            encoded=text.replace(old_string, new_string, 1).encode("utf-8"),
            summary=f"edited {raw}: replaced 1 occurrence",
        )

    async def _search_files(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        pattern = str(call_input["pattern"])
        raw = str(call_input.get("path", "."))
        root = self._check_scope(call_input, context)
        if isinstance(root, ErrorOutput):
            yield root
            return
        if not root.is_dir():
            yield ErrorOutput(message=f"not a directory: {raw}")
            return
        scope = context.working_scope.resolve()
        matches: list[str] = []
        for hit in _walk_scope(root, scope):
            await _yield_to_cancel()
            if hit is None:
                continue
            path, resolved = hit
            if len(matches) >= _SEARCH_MATCH_LIMIT:
                break
            try:
                text = resolved.read_text("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            relative = path.relative_to(root).as_posix()
            for line_number, line in enumerate(text.splitlines(), start=1):
                if pattern in line:
                    matches.append(f"{relative}:{line_number}: {line.strip()}")
                    if len(matches) >= _SEARCH_MATCH_LIMIT:
                        break
        if matches:
            yield TextBlock(text="\n".join(matches))
        else:
            yield TextBlock(text=f"no matches for {pattern!r}")

    def _plan_glob(
        self, call_input: dict[str, object], context: RunContext
    ) -> _PlannedGlob | ErrorOutput:
        """Where a glob looks, or why its ``path`` or ``pattern`` is refused. A
        refusal says nothing about what the folder holds: the person may not have
        allowed the search yet."""
        pattern = str(call_input["pattern"])
        base = self._check_scope(call_input, context)
        if isinstance(base, ErrorOutput):
            return base
        outside = ErrorOutput(category=ErrorCategory.VALIDATION, message=_OUTSIDE_SCOPE)
        try:
            glob = _GlobPattern(pattern)
        except NotImplementedError:
            # An absolute, drive-rooted or root-anchored pattern names a host
            # path; like a refused `path`, it is not repeated.
            return outside
        except ValueError as exc:
            return ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=f"invalid glob pattern{_shown_pattern(pattern)}: {exc}",
            )
        try:
            # Checked for directory-only patterns too, so a prefix that leaves
            # the scope is refused rather than repeated in "no files match".
            start = _glob_start(base, glob.prefix, context.working_scope.resolve())
        except _PathOutsideScopeError:
            return outside
        return _PlannedGlob(base=base, glob=glob, start=start)

    async def _glob_files(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        planned = self._plan_glob(call_input, context)
        if isinstance(planned, ErrorOutput):
            yield planned
            return
        if not planned.base.is_dir():
            raw = str(call_input.get("path", "."))
            yield ErrorOutput(message=f"not a directory: {raw}")
            return
        scope = context.working_scope.resolve()
        glob = planned.glob
        start = None if glob.names_directories else planned.start
        matches: list[str] = []
        if start is not None:
            for hit in _walk_scope(start, scope, glob):
                await _yield_to_cancel()
                if hit is None:
                    continue
                resolved = hit[1]
                matches.append(resolved.relative_to(scope).as_posix())
                if len(matches) >= _SEARCH_MATCH_LIMIT:
                    break
        if matches:
            yield TextBlock(text="\n".join(matches))
        else:
            shown = _shown_pattern(str(call_input["pattern"]))
            yield TextBlock(text=f"no files match{shown}")

    async def _grep(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        raw_pattern = str(call_input["pattern"])
        raw = str(call_input.get("path", "."))
        mode = str(call_input.get("output_mode", "content"))
        if mode not in ("content", "files_with_matches", "count"):
            yield ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=(
                    f"invalid output_mode {mode!r}; expected content, "
                    f"files_with_matches, or count"
                ),
            )
            return
        try:
            regex = compile_pattern(raw_pattern)
        except UnsupportedPatternError as exc:
            yield ErrorOutput(category=ErrorCategory.VALIDATION, message=str(exc))
            return
        except re.error as exc:
            yield ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=f"invalid regular expression {raw_pattern!r}: {exc}",
            )
            return
        root = self._check_scope(call_input, context)
        if isinstance(root, ErrorOutput):
            yield root
            return
        if not root.is_dir():
            yield ErrorOutput(message=f"not a directory: {raw}")
            return
        scope = context.working_scope.resolve()
        content_lines: list[str] = []
        file_matches: list[str] = []
        counts: list[str] = []
        capped = False
        # Lines too long for the pattern: the result says that they were left
        # out, so that it does not pass for "no match" in them.
        left_out: list[str] = []
        left_out_count = 0
        for hit in _walk_scope(root, scope):
            await _yield_to_cancel()
            yielded = time.monotonic()
            if hit is None:
                continue
            resolved = hit[1]
            try:
                text = resolved.read_text("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            relative = resolved.relative_to(scope).as_posix()
            per_file = 0
            for line_number, line in enumerate(text.splitlines(), start=1):
                if time.monotonic() - yielded >= _SECONDS_BETWEEN_YIELDS:
                    await _yield_to_cancel()
                    yielded = time.monotonic()
                try:
                    found = regex.matches(line)
                except LineTooLargeError:
                    left_out_count += 1
                    if len(left_out) < _LINES_NAMED:
                        left_out.append(f"{relative}:{line_number}")
                    continue
                if found:
                    per_file += 1
                    if mode == "content":
                        content_lines.append(
                            f"{relative}:{line_number}: {line.strip()}"
                        )
                        if len(content_lines) >= _SEARCH_MATCH_LIMIT:
                            capped = True
                            break
            if per_file:
                if mode == "files_with_matches":
                    file_matches.append(relative)
                elif mode == "count":
                    counts.append(f"{relative}: {per_file}")
            if capped or (
                mode != "content"
                and max(len(file_matches), len(counts)) >= _SEARCH_MATCH_LIMIT
            ):
                break
        if mode == "files_with_matches":
            results, empty = file_matches, f"no files match {raw_pattern!r}"
        elif mode == "count":
            results, empty = counts, f"no matches for {raw_pattern!r}"
        else:
            results, empty = content_lines, f"no matches for {raw_pattern!r}"
        text = "\n".join(results) if results else empty
        if left_out:
            note = f"not searched, too long for this pattern: {', '.join(left_out)}"
            if left_out_count > len(left_out):
                note += f" and {left_out_count - len(left_out)} more"
            # First, because a result over the size limit keeps only its beginning.
            text = f"{note}\n{text}"
        yield TextBlock(text=text)

    async def _run_command(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        command = str(call_input["command"])
        try:
            result = await self._executor.run(command, cwd=context.working_scope)
        except OSError as exc:
            # A spawn failure's text names the working folder (the cwd).
            reason = _os_error_reason(exc, "the command could not be started")
            yield ErrorOutput(message=f"cannot run command: {reason}")
            return
        stdout = result.stdout.decode("utf-8", errors="replace")
        stderr = result.stderr.decode("utf-8", errors="replace")
        if stdout.strip():
            yield TextBlock(text=stdout)
        if result.returncode != 0:
            yield ErrorOutput(
                message=(
                    f"command failed with exit code {result.returncode}: "
                    f"{stderr.strip() or '(no stderr)'}"
                )
            )

    async def _memory_write(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        """The agent-writable memory path (FR-074): there is no privileged
        write — every update traverses the full Gateway pipeline.
        """
        if self._memory is None:
            yield ErrorOutput(message="memory is not enabled for this runtime")
            return
        entry = MemoryEntry(
            type=str(call_input.get("type", "reference")),
            name=str(call_input["name"]),
            description=str(call_input["description"]),
            body=str(call_input["body"]),
        )
        self._memory.write(entry)
        yield TextBlock(text=f"memory entry {entry.name!r} saved")

    async def _ask_user(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        broker = context.interactions
        if broker is None:
            yield ErrorOutput(message="no user is available to answer questions")
            return
        raw_questions = call_input["questions"]
        assert isinstance(raw_questions, list)
        questions = [Question.model_validate(item) for item in raw_questions]
        answers = await broker.ask_question(questions)
        if answers is None:
            yield ErrorOutput(
                message="the question was not answered (no user attached or cancelled)"
            )
            return
        yield TextBlock(text="\n".join(answers))

    async def _exit_plan_mode(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        """Submit a plan for a human approve/reject decision (spec 038, FR-005-FR-007).

        Reuses the existing human round-trip (``context.interactions.ask_question`` —
        the same broker ``ask_user`` uses), so it inherits the no-reviewer / disconnect
        semantics and emits the existing question/answer events (no new approval path,
        no event-schema change). On approve it clears the per-run plan-mode holder so
        subsequent non-read-only tools are allowed; on reject or no human it leaves
        plan mode active and returns a clear normalized outcome.
        """
        plan = str(call_input["plan"])
        broker = context.interactions
        if broker is None:
            yield ErrorOutput(message="no user is available to approve the plan")
            return
        question = Question(
            text=f"Approve this plan?\n\n{plan}", options=["approve", "reject"]
        )
        answers = await broker.ask_question([question])
        if answers is None:
            # No reviewer attached, or the question was cancelled (e.g. disconnect):
            # stay in plan mode, mirroring ask_user's no-user outcome.
            yield ErrorOutput(message="no user is available to approve the plan")
            return
        if answers and answers[0].strip().lower() == "approve":
            if context.plan_mode is not None:
                context.plan_mode.active = False
            yield TextBlock(text="plan approved; proceeding to execute")
            return
        yield TextBlock(text="plan not approved; remaining in plan mode")

    async def _todo_write(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        """Record the run's todo list (spec 044). Set-the-whole-list: each call
        replaces the session's list with the validated submission; an empty list
        clears it. Validation is side-effect-free — on any invalid input the prior
        list is left unchanged. The list is per-session state, mirroring
        ``self._reads``; it touches neither the event schema nor the content model.
        """
        raw = call_input["todos"]
        if not isinstance(raw, list):
            yield ErrorOutput(
                category=ErrorCategory.VALIDATION, message="todos must be a list"
            )
            return
        if len(raw) > _MAX_TODO_ITEMS:
            yield ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=(
                    f"too many todos: {len(raw)} exceeds the maximum of "
                    f"{_MAX_TODO_ITEMS}"
                ),
            )
            return
        validated: list[dict[str, str]] = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                yield ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message=f"todo {index} must be an object",
                )
                return
            content = item.get("content")
            status = item.get("status")
            if not isinstance(content, str) or not content.strip():
                yield ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message=f"todo {index} requires a non-empty 'content' string",
                )
                return
            if not isinstance(status, str) or status not in _TODO_STATUSES:
                yield ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message=(
                        f"todo {index} has invalid status {status!r}; expected "
                        f"one of {', '.join(_TODO_STATUSES)}"
                    ),
                )
                return
            validated.append({"content": content, "status": status})
        self._todos[context.session_id] = validated
        if not validated:
            yield TextBlock(text="todo list cleared")
            return
        lines = [f"[{item['status']}] {item['content']}" for item in validated]
        yield TextBlock(text=f"Recorded {len(validated)} todos:\n" + "\n".join(lines))

    async def _notebook_edit(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        """Edit a single Jupyter (.ipynb) cell (spec 046). Confined to the working
        scope (``_resolve``) and gated by the same stale-write guard as ``edit_file``
        (the notebook must have been read this session and be unchanged). The parsed
        document is round-tripped so all non-targeted cells / outputs / metadata and the
        top-level ``nbformat`` are preserved; any failure leaves the file unchanged.
        """
        plan = self._plan_notebook_edit(call_input, context)
        if isinstance(plan, ErrorOutput):
            yield plan
            return
        try:
            # Bytes, not write_text: no newline translation on any platform.
            plan.target.write_bytes(plan.encoded)
        except OSError as exc:
            reason = _os_error_reason(exc, "the file could not be written")
            yield ErrorOutput(message=f"cannot write {call_input['path']}: {reason}")
            return
        assert plan.prior is not None
        self._snapshot(plan.key, plan.prior)  # prior bytes, for undo (spec 054)
        self._reads[plan.key] = _digest(plan.encoded)
        yield TextBlock(text=plan.summary)

    def _plan_notebook_edit(
        self, call_input: dict[str, object], context: RunContext
    ) -> _PlannedWrite | ErrorOutput:
        """Every check ``notebook_edit`` makes before it writes; the edited
        document lives only in memory."""
        raw = str(call_input["path"])
        mode = str(call_input["mode"])
        index_value = call_input["index"]
        if not isinstance(index_value, int) or isinstance(index_value, bool):
            return ErrorOutput(
                category=ErrorCategory.VALIDATION, message="index must be an integer"
            )
        index: int = index_value
        if index < 0:
            return ErrorOutput(
                category=ErrorCategory.VALIDATION, message="index must be non-negative"
            )
        target = self._check_scope(call_input, context)
        if isinstance(target, ErrorOutput):
            return target
        try:
            data = target.read_bytes()
        except OSError as exc:
            reason = _os_error_reason(exc, "the file could not be read")
            return ErrorOutput(message=f"cannot edit {raw}: {reason}")
        key = (context.session_id, str(target))
        recorded = self._reads.get(key)
        if recorded is None:
            return ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=(
                    f"stale edit rejected: {raw} exists but was not read in "
                    f"this session"
                ),
            )
        if _digest(data) != recorded:
            return ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=(
                    f"stale edit rejected: {raw} changed since it was last "
                    f"read in this session"
                ),
            )
        try:
            document = json.loads(data.decode("utf-8", errors="replace"))
        except ValueError as exc:
            return ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=f"{raw} is not valid JSON: {exc}",
            )
        if not isinstance(document, dict) or not isinstance(
            document.get("cells"), list
        ):
            return ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=f"{raw} is not a valid notebook (no 'cells' list)",
            )
        cells = document["cells"]
        last = len(cells) - 1
        if mode == "delete":
            if not 0 <= index < len(cells):
                return ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message=f"cell index {index} out of range (0..{last})",
                )
            del cells[index]
            summary = f"deleted cell {index}"
        elif mode == "replace":
            source = call_input.get("source")
            if not 0 <= index < len(cells):
                return ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message=f"cell index {index} out of range (0..{last})",
                )
            if not isinstance(source, str):
                return ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message="replace requires a 'source' string",
                )
            cell = cells[index]
            if not isinstance(cell, dict):
                return ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message=f"cell {index} is not an object",
                )
            cell["source"] = source
            summary = f"replaced cell {index}"
        elif mode == "insert":
            source = call_input.get("source")
            cell_type = call_input.get("cell_type")
            if not 0 <= index <= len(cells):
                return ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message=f"insert index {index} out of range (0..{len(cells)})",
                )
            if not isinstance(source, str):
                return ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message="insert requires a 'source' string",
                )
            if cell_type not in ("code", "markdown"):
                return ErrorOutput(
                    category=ErrorCategory.VALIDATION,
                    message="insert requires a 'cell_type' of 'code' or 'markdown'",
                )
            new_cell: dict[str, object] = {
                "cell_type": cell_type,
                "source": source,
                "metadata": {},
            }
            if cell_type == "code":
                new_cell["outputs"] = []
                new_cell["execution_count"] = None
            cells.insert(index, new_cell)
            summary = f"inserted {cell_type} cell at {index}"
        else:
            return ErrorOutput(
                category=ErrorCategory.VALIDATION,
                message=f"invalid mode {mode!r}; expected replace, insert, or delete",
            )
        serialized = json.dumps(document, indent=1, ensure_ascii=False) + "\n"
        return _PlannedWrite(
            target=target,
            key=key,
            prior=data,
            encoded=serialized.encode("utf-8"),
            summary=f"{summary} in {raw}",
        )

    async def _undo_file(
        self, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        """Restore a file to its most recent pre-edit snapshot (spec 054), within the
        working scope; re-syncs the stale-write guard so a later edit is accepted."""
        raw = str(call_input["path"])
        target = self._check_scope(call_input, context)
        if isinstance(target, ErrorOutput):
            yield target
            return
        key = (context.session_id, str(target))
        prior: bytes | None = None
        for position in range(len(self._snapshots) - 1, -1, -1):
            if self._snapshots[position][0] == key:
                prior = self._snapshots.pop(position)[1]
                break
        if prior is None:
            yield TextBlock(text=f"nothing to undo for {raw}")
            return
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(prior)
        except OSError as exc:
            reason = _os_error_reason(exc, "the file could not be written")
            yield ErrorOutput(message=f"cannot undo {raw}: {reason}")
            return
        self._reads[key] = _digest(prior)
        yield TextBlock(text=f"reverted {raw} to its previous version")

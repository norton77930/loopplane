"""Device-private Workspace Bindings + safe Reference projections (078 T040)."""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path, PurePath
from typing import Any

try:
    from .atomic_replace import replace_file
    from .mutation_lease import MutationLeaseBusy, ProfileMutationLease
    from .profile import ProfileState
except ImportError:  # pragma: no cover
    from profile import ProfileState  # type: ignore[no-redef]

    from atomic_replace import replace_file  # type: ignore[no-redef]
    from mutation_lease import (  # type: ignore[no-redef]
        MutationLeaseBusy,
        ProfileMutationLease,
    )


class WorkspaceStore:
    def __init__(self, state: ProfileState) -> None:
        self._state = state
        self._bindings_path = state.root / "device-private" / "workspace-bindings.json"
        self._presence = _PresenceChecks()

    def list(self) -> list[dict[str, Any]]:
        data = self._state.load_portable()
        refs = data.get("workspace_references")
        if not isinstance(refs, list):
            return []
        return [_safe_ref(r) for r in refs if isinstance(r, dict)]

    async def probe(self) -> list[dict[str, Any]]:
        """Whether each reference's folder is there now, in list order (096).

        Reads only and takes no lease: nothing is written, not even the
        availability ``revalidate`` would store. Carries no path or label.
        Both files and the profile id are read before the first await, so the
        answer is consistent without a lease; only the directory tests wait,
        off the event loop and each within a deadline (``_PresenceChecks``).
        """

        targets = self._probe_targets()
        present = await self._presence.present([path for _, path in targets])
        return [
            {"id": workspace_id, "present": is_there}
            for (workspace_id, _), is_there in zip(targets, present, strict=True)
        ]

    def _probe_targets(self) -> list[tuple[str, str | None]]:
        """Each reference's id with the path to test, or ``None`` when the
        reference alone already says the folder is not usable."""

        data = _read_object(self._state.portable_path())
        refs = data.get("workspace_references")
        if not isinstance(refs, list):
            return []
        bindings = _read_object(self._bindings_path)
        return [
            (str(r.get("id", "")), self._bound_path(r, bindings))
            for r in refs
            if isinstance(r, dict)
        ]

    def _bound_path(self, ref: dict[str, Any], bindings: dict[str, Any]) -> str | None:
        # The same order as ``resolve_path``: relink first, ignoring any binding.
        if ref.get("availability") == "relink_required":
            return None
        entry = bindings.get(str(ref.get("id", "")))
        if not isinstance(entry, dict):
            return None
        if entry.get("profile_id") not in (None, self._state.profile_id):
            return None
        path = entry.get("canonical_path")
        if not isinstance(path, str) or not path:
            return None
        return path

    def bind(self, path: Path, *, label: str = "Workspace") -> dict[str, Any]:
        resolved = _validate_directory(path)
        _refuse_profile_overlap(resolved, self._state.root)
        workspace_id = str(uuid.uuid4())
        ref = {
            "id": workspace_id,
            "label": label.strip() or "Workspace",
            "availability": "available",
            "actions": ["open", "relink", "remove"],
        }
        data = self._state.load_portable()
        refs = list(data.get("workspace_references") or [])
        refs.append(ref)
        data["workspace_references"] = refs
        self._state.save_portable(data)
        bindings = self._load_bindings()
        bindings[workspace_id] = {
            "canonical_path": str(resolved),
            "validated_at": time.time(),
            "profile_id": self._state.profile_id,
        }
        self._save_bindings(bindings)
        return _safe_ref(ref)

    def relink(self, workspace_id: str, path: Path) -> dict[str, Any]:
        resolved = _validate_directory(path)
        _refuse_profile_overlap(resolved, self._state.root)
        data = self._state.load_portable()
        refs = list(data.get("workspace_references") or [])
        found = None
        for r in refs:
            if r.get("id") == workspace_id:
                r["availability"] = "available"
                found = r
                break
        if found is None:
            raise KeyError("workspace not found")
        data["workspace_references"] = refs
        self._state.save_portable(data)
        bindings = self._load_bindings()
        bindings[workspace_id] = {
            "canonical_path": str(resolved),
            "validated_at": time.time(),
            "profile_id": self._state.profile_id,
        }
        self._save_bindings(bindings)
        return _safe_ref(found)

    def remove(self, workspace_id: str) -> None:
        data = self._state.load_portable()
        refs = [
            r
            for r in (data.get("workspace_references") or [])
            if r.get("id") != workspace_id
        ]
        data["workspace_references"] = refs
        self._state.save_portable(data)
        bindings = self._load_bindings()
        bindings.pop(workspace_id, None)
        self._save_bindings(bindings)

    def mark_relink_required(self, workspace_id: str) -> None:
        data = self._state.load_portable()
        refs = list(data.get("workspace_references") or [])
        for r in refs:
            if r.get("id") == workspace_id:
                r["availability"] = "relink_required"
        data["workspace_references"] = refs
        self._state.save_portable(data)

    def resolve_path(self, workspace_id: str) -> Path:
        """Resolve binding only when reference is not relink_required."""

        ref = self._ref(workspace_id)
        if ref.get("availability") == "relink_required":
            err = LookupError("workspace relink required")
            err.public_code = "workspace_relink_required"  # type: ignore[attr-defined]
            raise err
        bindings = self._load_bindings()
        entry = bindings.get(workspace_id)
        if not entry:
            raise LookupError("workspace binding missing")
        # Stale identical-ID after restore: profile_id mismatch ignores binding.
        if entry.get("profile_id") not in (None, self._state.profile_id):
            raise LookupError("stale workspace binding")
        path = Path(str(entry["canonical_path"]))
        if not path.is_dir():
            raise LookupError("workspace path unavailable")
        resolved = path.resolve()
        # Re-checked at every use: a binding stored before this check, a link
        # retargeted since binding, or a moved profile can each make the folder
        # overlap the profile now. Relinking to another folder is the remedy.
        if _overlaps_profile(resolved, self._state.root):
            raise WorkspaceOverlapsProfile("workspace relink required: overlap")
        return resolved

    def revalidate(
        self,
        workspace_id: str,
        *,
        lease: ProfileMutationLease | None = None,
        lease_owner: str = "workspace.revalidate",
        mutation_identity: str | None = None,
    ) -> dict[str, Any]:
        if lease is not None:
            try:
                lease.require_free_or_owner(lease_owner, mutation_identity)
                lease.acquire(lease_owner, mutation_identity)
            except MutationLeaseBusy:
                raise
            except RuntimeError:
                raise
        try:
            # Hard denial when relink_required — ignore stale binding.
            ref = self._ref(workspace_id)
            if ref.get("availability") == "relink_required":
                err = LookupError("workspace relink required")
                err.public_code = "workspace_relink_required"  # type: ignore[attr-defined]
                raise err
            try:
                path = self.resolve_path(workspace_id)
            except WorkspaceOverlapsProfile:
                # Persist the refusal so the list stops offering the folder and
                # offers Relink. Callers hold the mutation lease here; a bare
                # resolve_path stays read-only.
                self.mark_relink_required(workspace_id)
                raise
            _validate_directory(path)
            bindings = self._load_bindings()
            entry = bindings.get(workspace_id) or {}
            entry["validated_at"] = time.time()
            entry["canonical_path"] = str(path.resolve())
            entry["profile_id"] = self._state.profile_id
            bindings[workspace_id] = entry
            self._save_bindings(bindings)
            data = self._state.load_portable()
            refs = list(data.get("workspace_references") or [])
            for r in refs:
                if r.get("id") == workspace_id:
                    r["availability"] = "available"
            data["workspace_references"] = refs
            self._state.save_portable(data)
            return self._ref(workspace_id)
        finally:
            if lease is not None and lease.held_by(
                lease_owner, mutation_identity or lease_owner
            ):
                lease.release(lease_owner, mutation_identity)

    def _ref(self, workspace_id: str) -> dict[str, Any]:
        for r in self.list():
            if r.get("id") == workspace_id:
                return r
        # list returns safe copies; re-read portable for full.
        data = self._state.load_portable()
        for r in data.get("workspace_references") or []:
            if isinstance(r, dict) and r.get("id") == workspace_id:
                return _safe_ref(r)
        raise KeyError("workspace not found")

    def _load_bindings(self) -> dict[str, Any]:
        path = self._bindings_path
        if not path.is_file():
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}

    def _save_bindings(self, bindings: dict[str, Any]) -> None:
        path = self._bindings_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with tmp.open("x", encoding="utf-8") as destination:
                destination.write(json.dumps(bindings, indent=2) + "\n")
            replace_file(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


# Windows can deny a reader for a moment while ``os.replace`` puts a new file
# over the one it opens (winerror 5 or 32). The rename itself is atomic, so a
# retry reads the old or the new whole file. Waits before each retry; their sum
# (0.31 s) caps the delay this adds to one read.
#
# The wait is a ``time.sleep`` on the event loop: nothing else there runs
# meanwhile, a run included, for up to 0.62 s over a probe's two reads. It stays
# on the loop because a probe reads both files before its first await, which is
# what lets it answer beside a submit without a lease.
_SHARING_DENIALS = frozenset({5, 32})
_READ_BACKOFF_SECONDS = (0.01, 0.02, 0.04, 0.08, 0.16)


def _read_object(path: Path) -> dict[str, Any]:
    """A JSON object file read whole, or ``{}`` when it does not exist."""

    for delay in (*_READ_BACKOFF_SECONDS, None):
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return {}
        except PermissionError as exc:
            if delay is None or getattr(exc, "winerror", None) not in _SHARING_DENIALS:
                raise
            time.sleep(delay)
            continue
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    raise AssertionError("unreachable")  # pragma: no cover


# ``workspace.probe`` tests each bound folder in a thread of its own, because a
# folder on an offline network share can take many seconds to answer, and the
# probe is answered beside a running submit on the sidecar's only event loop.
#
# The threads are started by hand, not through ``anyio.to_thread``. A call there
# can be left at a deadline only by abandoning it, and its worker threads are not
# daemons, so one stuck on a dead network path would keep the process from
# exiting. While a call is waited for it also holds one of the places in the
# limiter that ``to_thread`` calls share by default; an abandoned one gives its
# place back, so the limiter would not bound the stuck threads either.
#
# Deadline: a test that has not returned within 1 s counts as absent. The window
# must show the result within 2 s of coming to the front (096 FR-019); 1 s
# leaves room for the two file reads (up to 0.62 s of retries) and the round
# trip through Electron. A local folder answers in well under a millisecond.
_PRESENCE_DEADLINE_SECONDS = 1.0
# How often a waiting probe looks at its tests. Polling, rather than having the
# thread wake the event loop, keeps the thread free of any event-loop API.
_PRESENCE_POLL_SECONDS = 0.01
# A test that never returns keeps its thread until the process ends. There is at
# most one test per path at a time, and once this many are past the deadline and
# still running, no new test starts: a path with none running is reported absent
# until one of them returns. So stuck threads number at most this many plus one
# per path the probes test (in practice, one per bound folder). The count is one
# store's own. It bounds the process only because one store probes, the one
# ``WorkspaceMethods`` holds; the store the interaction methods use never does.
_MAX_OVERDUE_CHECKS = 16


def _is_directory(path: str) -> bool:
    try:
        return Path(path).is_dir()
    except (OSError, ValueError):
        return False


class _PresenceCheck:
    """One directory test running in its own daemon thread."""

    __slots__ = ("done", "present", "started_at")

    def __init__(self, path: str) -> None:
        self.started_at = time.monotonic()
        self.present = False
        self.done = threading.Event()  # set after ``present`` is written
        threading.Thread(
            target=self._run, args=(path,), name="workspace-probe", daemon=True
        ).start()

    def _run(self, path: str) -> None:
        try:
            self.present = _is_directory(path)
        finally:
            self.done.set()

    def overdue(self, now: float) -> bool:
        return now - self.started_at >= _PRESENCE_DEADLINE_SECONDS


class _PresenceChecks:
    """Directory tests for overlapping probes, shared per path.

    A probe that arrives while a test of the same path is still running waits
    for that test (for what is left of its deadline) instead of starting
    another; a test that has finished is never reused by a later probe.
    """

    def __init__(self) -> None:
        self._running: dict[str, _PresenceCheck] = {}

    async def present(self, paths: list[str | None]) -> list[bool]:
        import anyio

        self._running = {
            path: check
            for path, check in self._running.items()
            if not check.done.is_set()
        }
        checks = [self._check(path) if path else None for path in paths]
        while any(
            check is not None
            and not check.done.is_set()
            and not check.overdue(time.monotonic())
            for check in checks
        ):
            await anyio.sleep(_PRESENCE_POLL_SECONDS)
        return [
            check is not None and check.done.is_set() and check.present
            for check in checks
        ]

    def _check(self, path: str) -> _PresenceCheck | None:
        check = self._running.get(path)
        if check is not None and not check.done.is_set():
            return check
        now = time.monotonic()
        overdue = sum(
            not c.done.is_set() and c.overdue(now) for c in self._running.values()
        )
        if overdue >= _MAX_OVERDUE_CHECKS:
            return None
        check = self._running[path] = _PresenceCheck(path)
        return check


def _safe_ref(ref: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(ref.get("id", "")),
        "label": str(ref.get("label", "Workspace")),
        "availability": str(ref.get("availability", "unavailable")),
        "actions": list(ref.get("actions") or ["open", "relink", "remove"]),
    }


def _validate_directory(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise ValueError("not a directory")
    return resolved


class WorkspaceOverlapsProfile(LookupError):
    """Use-time refusal: the bound folder overlaps the profile; relink it."""

    public_code = "workspace_relink_required"


def _resolve(path: Path) -> Path:
    return path.resolve()


def _stat(path: Path) -> os.stat_result:
    return os.stat(path)


_SEP = "\\"
_LONG_PREFIX = _SEP * 2 + "?" + _SEP  # Windows long-path prefix
_LONG_UNC_PREFIX = _LONG_PREFIX + "UNC" + _SEP


def _lexical(path: Path) -> PurePath:
    """``path`` without a Windows long-path prefix, for comparing names."""

    text = str(path)
    if os.name == "nt":
        if text[: len(_LONG_UNC_PREFIX)].upper() == _LONG_UNC_PREFIX:
            text = _SEP * 2 + text[len(_LONG_UNC_PREFIX) :]
        elif text.startswith(_LONG_PREFIX) and text[5:6] == ":":
            text = text[len(_LONG_PREFIX) :]
    return PurePath(text)


def _lexically_related(a: Path, b: Path) -> bool:
    """Whole-component comparison; on Windows pathlib folds case and slashes."""

    left, right = _lexical(a), _lexical(b)
    return left.is_relative_to(right) or right.is_relative_to(left)


def _same_directory(a: os.stat_result, b: os.stat_result) -> bool:
    # A file system without stable file ids reports 0, which proves nothing.
    return a.st_ino != 0 and os.path.samestat(a, b)


def _ancestor_stats(path: Path) -> list[os.stat_result]:
    stats = []
    for parent in path.parents:
        try:
            stats.append(_stat(parent))
        except OSError:  # an unreadable level cannot be compared; skip it
            continue
    return stats


def _overlaps_profile(candidate: Path, profile_root: Path) -> bool:
    """True when ``candidate`` is the profile root, contains it, or lies in it.

    Both paths are resolved (links and junctions followed), then compared two
    ways; either match counts:

    - by name, whole components (``_lexically_related``);
    - by file identity (device and file id): the candidate against the profile
      root and each of its ancestors, and the profile root against each ancestor
      of the candidate. This catches a second name for the same directory that
      ``resolve()`` keeps as written: a ``\\\\?\\Volume{...}`` or administrative
      share spelling, a mapped drive, a bind mount or macOS firmlink, a
      case-variant on a case-insensitive POSIX volume.

    A candidate or profile root that cannot be resolved or examined counts as
    overlapping: the check fails closed.

    Residual: a name whose server reports a different device or file id for the
    same directory (some SMB loopback or network shares), or a second name for
    a folder inside the profile reached through a mount whose own ancestors are
    not the profile's, is not recognised.
    """

    try:
        folder = _resolve(candidate)
        profile = _resolve(profile_root)
        folder_id = _stat(folder)
        profile_id = _stat(profile)
    except (OSError, RuntimeError, ValueError):
        return True
    if _lexically_related(folder, profile):
        return True
    if _same_directory(folder_id, profile_id):
        return True
    if any(_same_directory(folder_id, s) for s in _ancestor_stats(profile)):
        return True
    return any(_same_directory(profile_id, s) for s in _ancestor_stats(folder))


def _refuse_profile_overlap(resolved: Path, profile_root: Path) -> None:
    """Bind/relink refusal; the message names no path."""

    if _overlaps_profile(resolved, profile_root):
        raise ValueError("workspace overlaps the profile")

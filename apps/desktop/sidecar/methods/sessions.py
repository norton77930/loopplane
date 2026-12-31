"""Host-backed non-interactive session RPC methods (078 T042)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any

import anyio

from loopplane.host import (
    ForkRefusedError,
    LoopPlaneHost,
    MessageText,
    SessionMessage,
    SessionRunEnd,
)
from loopplane.host.host import ArtifactsInUseError

try:
    from ..mutation_lease import MutationLeaseBusy, ProfileMutationLease
    from ..projects import ProjectStore
    from ..protocol import RpcError
except ImportError:  # pragma: no cover
    from mutation_lease import (  # type: ignore[no-redef]
        MutationLeaseBusy,
        ProfileMutationLease,
    )
    from projects import ProjectStore  # type: ignore[no-redef]
    from protocol import RpcError  # type: ignore[no-redef]

MethodHandler = Callable[[dict[str, Any]], Awaitable[Any]]

# How long a delete waits for another program (such as a virus or content
# scanner) to close the conversation's result files, and how often it looks. The
# app ends a sidecar that has not shut down within 5 s; this wait fits in that.
_IN_USE_WAIT_SECONDS = 3.0
_IN_USE_RETRY_SECONDS = 0.1


def _last_run_ended(
    items: tuple[SessionMessage | SessionRunEnd, ...],
) -> str | None:
    """The recorded reason of the last run, when the conversation ends with it (#81).

    ``None`` when nothing was said, or when the last run has no recorded end. A run
    end that follows another one belongs to a prompt that was never recorded.
    """

    if len(items) < 2 or not isinstance(items[-2], SessionMessage):
        return None
    last = items[-1]
    return last.termination_reason if isinstance(last, SessionRunEnd) else None


def _entry_text(message: SessionMessage) -> str:
    """What was said in one message: its text blocks, bounded (#20).

    A message with no text (a tool call, or the tool results sent back) reads
    as empty.
    """

    text = "\n\n".join(
        block.text
        for block in message.blocks
        if isinstance(block, MessageText) and block.text
    )
    return text[:4096]


_BUSY = RpcError(
    code=-32004,
    message="Busy",
    category="busy",
    retryable=False,
    message_key="desktop.error.busy",
)
_NOT_FOUND = RpcError(
    code=-32002,
    message="Not found",
    category="not_found",
    retryable=False,
    message_key="desktop.error.not_found",
)
_INVALID = RpcError(
    code=-32602,
    message="Invalid params",
    category="invalid_params",
    retryable=False,
    message_key="desktop.error.invalid_params",
)
_FILES_IN_USE = RpcError(
    code=-32004,
    message="Busy",
    category="busy",
    retryable=True,
    message_key="desktop.error.files_in_use",
    recovery="wait",
)
_UNAVAILABLE = RpcError(
    code=-32008,
    message="Unavailable",
    category="unavailable",
    retryable=False,
    message_key="desktop.error.unavailable",
)
_FORK_REFUSED = RpcError(
    code=-32013,
    message="Fork refused",
    category="fork_refused",
    retryable=False,
    message_key="desktop.error.fork_refused",
)


class SessionMethods:
    def __init__(
        self,
        host: LoopPlaneHost,
        lease: ProfileMutationLease,
        *,
        principal_id: str | None = None,
        principal_provider: Callable[[], str | None] | None = None,
        project_store: ProjectStore | None = None,
    ) -> None:
        self._host = host
        self._lease = lease
        self._principal_id = principal_id
        self._principal_provider = principal_provider
        self._project_store = project_store

    def _principal(self) -> str | None:
        if self._principal_provider is not None:
            return self._principal_provider()
        return self._principal_id

    def _owned_session_principal(self, session_id: str) -> tuple[bool, str | None]:
        principal_id = self._principal()
        for summary in self._host.list_sessions():
            if summary.session_id == session_id and (
                principal_id is None or summary.principal_id in (None, principal_id)
            ):
                return True, summary.principal_id
        return False, None

    def _is_listed(self, session_id: str) -> bool:
        return any(s.session_id == session_id for s in self._host.list_sessions())

    def _is_owned_session(self, session_id: str) -> bool:
        return self._owned_session_principal(session_id)[0]

    def handlers(self) -> dict[str, MethodHandler]:
        return {
            "session.list": self.list_sessions,
            "session.history": self.history,
            "session.rename": self.rename,
            "session.setStarred": self.set_starred,
            "session.delete": self.delete,
            "session.fork": self.fork,
        }

    async def list_sessions(self, params: dict[str, Any]) -> dict[str, Any]:
        principal_id = self._principal()
        query = params.get("query")
        if isinstance(query, str) and query.strip():
            summaries = self._host.search_sessions(query, principal_id)
        else:
            summaries = self._host.list_sessions()
        if principal_id is not None:
            summaries = [
                s
                for s in summaries
                if getattr(s, "principal_id", None) in (None, principal_id)
            ]
        return {
            "sessions": [
                {
                    "session_id": s.session_id,
                    "title": s.label,
                    "starred": bool(getattr(s, "starred", False)),
                    "principal_id": getattr(s, "principal_id", None),
                }
                for s in summaries
            ]
        }

    async def history(self, params: dict[str, Any]) -> dict[str, Any]:
        session_id = params.get("session_id")
        if not isinstance(session_id, str):
            raise _INVALID
        listed = await self.list_sessions({})
        summary = next(
            (s for s in listed["sessions"] if s["session_id"] == session_id),
            None,
        )
        if summary is None:
            raise _NOT_FOUND
        try:
            stored = self._host.list_session_messages(session_id)
        except Exception as exc:
            raise _UNAVAILABLE from exc
        if stored is None:
            raise _UNAVAILABLE
        # ``position`` is what ``session.fork`` takes as ``source_sequence``.
        entries = [
            {
                "role": item.role,
                "text": _entry_text(item),
                "position": item.position,
            }
            for item in stored
            if isinstance(item, SessionMessage)
        ]
        return {
            "session_id": session_id,
            "entries": entries,
            "last_run_ended": _last_run_ended(stored),
            "summary": summary,
        }

    async def rename(self, params: dict[str, Any]) -> dict[str, Any]:
        mutation_id = _require_mutation(params)
        session_id = params.get("session_id")
        title = params.get("title")
        if not isinstance(session_id, str) or not isinstance(title, str):
            raise _INVALID
        try:
            self._lease.require_free_or_owner("session", mutation_id)
            self._lease.acquire("session", mutation_id)
        except MutationLeaseBusy as exc:
            raise _BUSY from exc
        try:
            if not self._is_owned_session(session_id):
                raise _NOT_FOUND
            try:
                await self._host.set_session_title(session_id, title)
            except Exception as exc:
                raise _NOT_FOUND from exc
        finally:
            self._lease.release("session", mutation_id)
        return {"session_id": session_id, "title": title}

    async def set_starred(self, params: dict[str, Any]) -> dict[str, Any]:
        mutation_id = _require_mutation(params)
        session_id = params.get("session_id")
        starred = params.get("starred")
        if not isinstance(session_id, str) or not isinstance(starred, bool):
            raise _INVALID
        try:
            self._lease.require_free_or_owner("session", mutation_id)
            self._lease.acquire("session", mutation_id)
        except MutationLeaseBusy as exc:
            raise _BUSY from exc
        try:
            if not self._is_owned_session(session_id):
                raise _NOT_FOUND
            try:
                await self._host.set_session_starred(session_id, starred)
            except Exception as exc:
                raise _NOT_FOUND from exc
        finally:
            self._lease.release("session", mutation_id)
        return {"session_id": session_id, "starred": starred}

    async def delete(self, params: dict[str, Any]) -> dict[str, Any]:
        mutation_id = _require_mutation(params)
        session_id = params.get("session_id")
        if not isinstance(session_id, str):
            raise _INVALID
        # Explicit confirmation token required by contract.
        if not params.get("confirmation"):
            raise _INVALID
        try:
            self._lease.require_free_or_owner("session", mutation_id)
            self._lease.acquire("session", mutation_id)
        except MutationLeaseBusy as exc:
            raise _BUSY from exc
        try:
            owned, session_principal = self._owned_session_principal(session_id)
            if not owned:
                raise _NOT_FOUND
            project_id = (
                self._project_store.session_project(session_id)
                if self._project_store is not None
                else None
            )
            if self._project_store is not None and project_id is not None:
                self._project_store.assign_session(None, session_id)
            try:
                await self._delete_from_host(session_id, session_principal)
            except BaseException:
                # Taken out first because a project must never name a deleted
                # conversation. For the same reason it goes back only when the
                # list proves that the conversation still exists.
                if self._project_store is not None and project_id is not None:
                    with suppress(Exception):
                        if self._is_listed(session_id):
                            self._project_store.assign_session(project_id, session_id)
                raise
        finally:
            self._lease.release("session", mutation_id)
        return {"deleted": True, "session_id": session_id}

    async def _delete_from_host(
        self, session_id: str, principal_id: str | None
    ) -> None:
        """Delete the conversation, waiting a limited time for files in use.

        After every failed attempt the list says what is true. Once the records
        are gone the conversation is deleted: the time that remains goes into
        erasing its files, and what is still left the Host keeps and finishes
        before the next delete or when it closes.
        """

        deadline = anyio.current_time() + _IN_USE_WAIT_SECONDS
        to_delete = [session_id]
        while True:
            failure: Exception | None = None
            try:
                # With nothing to delete this only finishes an earlier erasure.
                deleted = self._host.bulk_delete_sessions(
                    to_delete, principal_id=principal_id
                )
                if not to_delete or session_id in deleted:
                    return
            except Exception as exc:
                failure = exc
            try:
                if to_delete and not self._is_listed(session_id):
                    to_delete = []
            except Exception as exc:
                raise _UNAVAILABLE from exc
            in_use = isinstance(failure, ArtifactsInUseError)
            if in_use and anyio.current_time() + _IN_USE_RETRY_SECONDS <= deadline:
                await anyio.sleep(_IN_USE_RETRY_SECONDS)
                continue
            if not to_delete:
                return
            raise (_FILES_IN_USE if in_use else _UNAVAILABLE) from failure

    async def fork(self, params: dict[str, Any]) -> dict[str, Any]:
        mutation_id = _require_mutation(params)
        session_id = params.get("session_id")
        if not isinstance(session_id, str):
            raise _INVALID
        if not params.get("confirmation"):
            raise _INVALID
        source_sequence = params.get("source_sequence", 0)
        # ``bool`` is an ``int`` in Python, but not a position.
        if (
            not isinstance(source_sequence, int)
            or isinstance(source_sequence, bool)
            or source_sequence < 0
        ):
            raise _INVALID
        try:
            self._lease.require_free_or_owner("session", mutation_id)
            self._lease.acquire("session", mutation_id)
        except MutationLeaseBusy as exc:
            raise _BUSY from exc
        try:
            if not self._is_owned_session(session_id):
                raise _NOT_FOUND
            try:
                new_id = await self._host.fork_session(
                    session_id,
                    principal_id=self._principal(),
                    source_sequence=source_sequence,
                    title=params.get("title")
                    if isinstance(params.get("title"), str)
                    else None,
                )
            except KeyError as exc:
                raise _NOT_FOUND from exc
            except ForkRefusedError as exc:
                raise _FORK_REFUSED from exc
            except Exception as exc:
                raise _UNAVAILABLE from exc
        finally:
            self._lease.release("session", mutation_id)
        session_out = (
            new_id if isinstance(new_id, str) else getattr(new_id, "session_id", None)
        )
        return {
            "session_id": session_out,
            "source_session_id": session_id,
        }


def _require_mutation(params: dict[str, Any]) -> str:
    mid = params.get("mutation_id")
    if not isinstance(mid, str) or not mid.strip():
        raise _INVALID
    return mid

"""Sessions routes for the WebAPI app factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from typing import Protocol, TypeVar

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
)

from loopplane.host import ForkRefusedError, ForkUnsupportedError, LoopPlaneHost
from loopplane.webapi.auth import (
    Principal,
)
from loopplane.webapi.models import (
    BulkDeleteRequest,
    BulkDeleteResult,
    ForkSessionRequest,
    HistoryEntryView,
    OpenedSession,
    RenameRequest,
    Resolved,
    SessionContextBindRequest,
    SessionContextView,
    SessionMessagesView,
    SessionSummaryView,
)
from loopplane.webapi.routers.context import RouterState

_log = logging.getLogger(__name__)


class _Mergeable(Protocol):
    """What merging per-host session lists reads, declared structurally so the
    layer does not import a runtime-internal summary type."""

    @property
    def session_id(self) -> str: ...

    @property
    def last_active_at(self) -> datetime: ...


_Summary = TypeVar("_Summary", bound=_Mergeable)


def build_router(state: RouterState) -> APIRouter:
    router = APIRouter(prefix=state.api_prefix)
    host = state.host
    require = state.require
    sessions = state.sessions
    session_hosts = state.session_hosts
    event_replay_store = state.event_replay_store
    host_pool = state.host_pool
    _owned_or_404 = state.owned_or_404
    # The host that holds the session (live entry, then routed run, else the
    # host whose durable store lists it). Metadata writes go through it so they
    # share the owning controller's record sequence; ownership is still decided
    # by _owned_or_404.
    _owning_host = state.agent_control_host_or_404
    # The host that holds an owned session for reads and deletes: the default
    # host when no catalog is configured, else the catalog host that holds it.
    _session_host_or_404 = state.session_host_or_404
    store_hosts = state.session_store_hosts

    def _across_hosts(
        read: Callable[[LoopPlaneHost], list[_Summary]],
    ) -> list[_Summary]:
        # One host (no catalog): its list exactly as before. Several: merge them,
        # keep the first summary per session id, newest activity first (the
        # ordering every checkpoint store and the controller already use). A
        # host whose read fails is skipped so it cannot hide the others.
        if len(store_hosts) == 1:
            return read(store_hosts[0])
        merged: dict[str, _Summary] = {}
        for store_host in store_hosts:
            try:
                summaries = read(store_host)
            except Exception as exc:
                _log.warning(
                    "session listing skipped a failing host (%s)", type(exc).__name__
                )
                continue
            for summary in summaries:
                merged.setdefault(summary.session_id, summary)
        return sorted(merged.values(), key=lambda s: s.last_active_at, reverse=True)

    def _forget_route(session_id: str, principal: Principal) -> None:
        # A deleted session must stop resolving as owned through the routed-run
        # record that ``/runs`` keeps for catalog hosts.
        routed = session_hosts.get(session_id)
        if routed is not None and routed[0] == principal.id:
            del session_hosts[session_id]

    def _stop_live(session_id: str, principal: Principal) -> None:
        # Always before the delete: a deleted session cannot be cancelled, and
        # an entry that is never closed keeps its host occupied. If the delete
        # then fails, the session is kept but no longer live.
        entry = sessions.get(session_id)
        if entry is not None and entry.owner == principal.id:
            # Another delete may have removed the session while this entry is
            # still closing.
            with suppress(KeyError):
                entry.session.cancel()
            entry.close.set()

    def _delete_on_pool(session_id: str, principal: Principal) -> None:
        # With a host pool the session runs on one of the caller's own hosts, not
        # on the one that lists it. Only that host can keep a run that is still
        # ending from writing the deleted session again.
        if host_pool is None:
            return
        for pooled in host_pool.hosts_of(principal.id):
            try:
                pooled.delete_session(session_id)
            except Exception as exc:
                _log.warning(
                    "a pooled host could not delete a session (%s)",
                    type(exc).__name__,
                )

    @asynccontextmanager
    async def _turn_to_write(
        session_id: str, principal: Principal
    ) -> AsyncIterator[LoopPlaneHost]:
        # For a route that writes records outside a run: not while an opening reads
        # them. Yields the host that holds the session.
        def owning_host() -> LoopPlaneHost:
            _owned_or_404(session_id, principal)
            return _owning_host(session_id, principal)

        # Nobody else waits, and what this found may be gone after the wait.
        owning_host()
        async with state.openings.turn(session_id):
            yield owning_host()

    # --- US4: inspection (read-only, metadata-only) -------------------------

    @router.get("/sessions")
    async def list_sessions(
        principal: Principal = Depends(require),
    ) -> list[SessionSummaryView]:
        return [
            SessionSummaryView.from_summary(summary)
            for summary in _across_hosts(lambda h: h.list_sessions())
            if summary.principal_id == principal.id
        ]

    @router.get("/sessions/search")
    async def search_sessions(
        q: str, principal: Principal = Depends(require)
    ) -> list[SessionSummaryView]:
        return [
            SessionSummaryView.from_summary(summary)
            for summary in _across_hosts(lambda h: h.search_sessions(q, principal.id))
        ]

    @router.post("/sessions/bulk-delete")
    async def bulk_delete_sessions(
        body: BulkDeleteRequest, principal: Principal = Depends(require)
    ) -> BulkDeleteResult:
        # Stop only what the delete covers: a live session with no durable record
        # yet is not listed, so it is not deleted and stays live.
        listed = {
            summary.session_id
            for summary in _across_hosts(lambda h: h.list_sessions())
            if summary.principal_id == principal.id
        }
        for session_id in listed.intersection(body.session_ids):
            _stop_live(session_id, principal)
        if len(store_hosts) == 1:
            deleted = host.bulk_delete_sessions(
                body.session_ids, principal_id=principal.id
            )
        else:
            # Each host deletes only the caller's own sessions it holds.
            removed: set[str] = set()
            for store_host in store_hosts:
                remaining = [sid for sid in body.session_ids if sid not in removed]
                if remaining:
                    try:
                        removed.update(
                            store_host.bulk_delete_sessions(
                                remaining, principal_id=principal.id
                            )
                        )
                    except Exception as exc:
                        _log.warning(
                            "bulk delete skipped a failing host (%s)",
                            type(exc).__name__,
                        )
            deleted = [sid for sid in dict.fromkeys(body.session_ids) if sid in removed]
        for session_id in deleted:
            _delete_on_pool(session_id, principal)
            if len(store_hosts) > 1:
                _forget_route(session_id, principal)
            if event_replay_store is not None:
                with suppress(Exception):
                    event_replay_store.delete_session(session_id)
        return BulkDeleteResult(deleted=deleted)

    @router.post("/sessions/{session_id}/star")
    async def star_session(
        session_id: str, principal: Principal = Depends(require)
    ) -> Resolved:
        async with _turn_to_write(session_id, principal) as owning_host:
            await owning_host.set_session_starred(session_id, True)
        return Resolved(resolved=True)

    @router.delete("/sessions/{session_id}/star")
    async def unstar_session(
        session_id: str, principal: Principal = Depends(require)
    ) -> Resolved:
        async with _turn_to_write(session_id, principal) as owning_host:
            await owning_host.set_session_starred(session_id, False)
        return Resolved(resolved=True)

    @router.post("/sessions/{session_id}/context")
    async def bind_session_context(
        session_id: str,
        body: SessionContextBindRequest,
        principal: Principal = Depends(require),
    ) -> SessionContextView:
        async with _turn_to_write(session_id, principal):
            try:
                binding = await host.bind_session_context(
                    session_id, body.context_id, principal_id=principal.id
                )
            except KeyError:
                raise HTTPException(status_code=404, detail="not found") from None
        return SessionContextView.from_binding(binding)

    @router.post("/sessions/{session_id}/fork")
    async def fork_session(
        session_id: str,
        body: ForkSessionRequest,
        principal: Principal = Depends(require),
    ) -> OpenedSession:
        # Only reads the source, so it does not wait for an opening. The fork goes
        # beside it, on a host where it is found again.
        try:
            source_host = state.durable_host_or_404(session_id, principal)
            fork_id = await source_host.fork_session(
                session_id,
                principal_id=principal.id,
                source_sequence=body.sequence,
                title=body.title,
                model=body.model,
            )
        except HTTPException:
            raise
        except KeyError:
            raise HTTPException(status_code=404, detail="not found") from None
        except ForkUnsupportedError:
            raise HTTPException(
                status_code=400, detail="this server cannot fork conversations"
            ) from None
        except ForkRefusedError:
            raise HTTPException(
                status_code=400, detail="the conversation cannot be forked there"
            ) from None
        except Exception as exc:
            _log.warning("a conversation could not be forked (%s)", type(exc).__name__)
            raise HTTPException(status_code=500, detail="internal error") from None
        return OpenedSession(session_id=fork_id)

    @router.patch("/sessions/{session_id}")
    async def rename_session(
        session_id: str,
        body: RenameRequest,
        principal: Principal = Depends(require),
    ) -> Resolved:
        # Rename a session the caller owns (030); non-owner / unknown -> 404.
        async with _turn_to_write(session_id, principal) as owning_host:
            try:
                await owning_host.set_session_title(session_id, body.title)
            except (KeyError, RuntimeError):
                raise HTTPException(status_code=404, detail="not found") from None
        return Resolved(resolved=True)

    @router.delete("/sessions/{session_id}")
    async def delete_session(
        session_id: str, principal: Principal = Depends(require)
    ) -> Resolved:
        # Delete a session the caller owns (030): cancel a live entry first, then
        # remove the durable records. Non-owner / unknown -> 404.
        owning_host = _session_host_or_404(session_id, principal)
        _stop_live(session_id, principal)
        owning_host.delete_session(session_id)
        _delete_on_pool(session_id, principal)
        if len(store_hosts) > 1:
            _forget_route(session_id, principal)
        if event_replay_store is not None:
            with suppress(Exception):
                event_replay_store.delete_session(session_id)
        return Resolved(resolved=True)

    @router.get("/sessions/{session_id}/history")
    async def session_history(
        session_id: str, principal: Principal = Depends(require)
    ) -> list[HistoryEntryView]:
        owning_host = _session_host_or_404(session_id, principal)
        try:
            entries = owning_host.history_snapshot(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="not found") from None
        return [
            HistoryEntryView(role=entry.role, block_count=len(entry.blocks))
            for entry in entries
        ]

    @router.get("/sessions/{session_id}/messages")
    async def session_messages(
        session_id: str, principal: Principal = Depends(require)
    ) -> SessionMessagesView:
        # Only reads the records: nothing is opened, resumed or admitted, so it
        # works while the run slot is taken.
        try:
            owning_host = _session_host_or_404(session_id, principal)
            entry = sessions.get(session_id)
            holders = [owning_host]
            if entry is not None:
                # Deleted while its entry is still closing.
                if entry.session.deleted:
                    raise HTTPException(status_code=404, detail="not found")
                # A pool host can keep a store of its own.
                owning_host = entry.host or owning_host
                holders.append(owning_host)
            # Both before the records: a run that ends in between must not look
            # cut off.
            is_open = entry is not None and not entry.ended
            running = state.is_running(session_id, principal.id, holders)
            items = owning_host.list_session_messages(session_id)
            return SessionMessagesView.of(items, is_open=is_open, running=running)
        except HTTPException:
            raise
        except Exception as exc:
            _log.warning("a conversation could not be read (%s)", type(exc).__name__)
            raise HTTPException(status_code=500, detail="internal error") from None

    return router

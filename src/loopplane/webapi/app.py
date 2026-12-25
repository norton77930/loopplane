"""``create_app``: the WebAPI composition root.

The factory owns application lifespan, shared route state, and the helper closures that
preserve host selection, ownership, upload, and output-schema semantics.  Domain route
handlers are mounted from :mod:`loopplane.webapi.routers` in their original order.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

import anyio
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from loopplane.commands import default_registry
from loopplane.host import ContentBlock, LoopPlaneHost, TextBlock
from loopplane.host.host import output_schema_request_error
from loopplane.webapi.admission import AdmissionCoordinator
from loopplane.webapi.auth import (
    DENY_ALL,
    Authenticator,
    Principal,
    make_auth_dependency,
)
from loopplane.webapi.live import LiveTicketStore
from loopplane.webapi.models import ErrorResponse, RunRequest
from loopplane.webapi.multimodal import (
    MediaNotAccepted,
    MediaTooLarge,
    UnknownUpload,
    UploadHandoffRejected,
    assemble_blocks,
)
from loopplane.webapi.pool import TenantHostPool
from loopplane.webapi.replay import EventReplayStore
from loopplane.webapi.routers.capabilities import build_router as capabilities_router
from loopplane.webapi.routers.context import ModelHost, RouterState
from loopplane.webapi.routers.cost import build_router as cost_router
from loopplane.webapi.routers.inspection import build_router as inspection_router
from loopplane.webapi.routers.interaction import build_router as interaction_router
from loopplane.webapi.routers.misc import build_router as misc_router
from loopplane.webapi.routers.model_files import build_router as model_files_router
from loopplane.webapi.routers.sessions import build_router as sessions_router
from loopplane.webapi.sessions import Openings, SessionEntry
from loopplane.webapi.uploads import UploadStore

_log = logging.getLogger(__name__)


def create_app(
    host: LoopPlaneHost,
    *,
    authenticator: Authenticator | None = None,
    api_prefix: str = "/v1",
    models: Mapping[str, ModelHost] | None = None,
    uploads: UploadStore | None = None,
    default_accepts_media: bool = False,
    default_supports_structured_output: bool = False,
    max_image_bytes: int = 5 * 1024 * 1024,
    sse_replay_buffer: int = 0,
    event_replay_store: EventReplayStore | None = None,
    event_replay_limit: int = 1000,
    event_replay_poll_interval_seconds: float = 0.25,
    event_replay_idle_polls: int | None = None,
    host_pool: TenantHostPool | None = None,
    admission: AdmissionCoordinator | None = None,
) -> FastAPI:
    """Build the WebAPI host over ``host`` behind the auth boundary.

    Every helper here remains singly owned by the factory and is passed by reference to
    all routers through one immutable :class:`RouterState` instance.
    """

    auth = authenticator or DENY_ALL
    require = make_auth_dependency(auth)
    sessions: dict[str, SessionEntry] = {}
    session_hosts: dict[str, tuple[str, LoopPlaneHost]] = {}
    live_tickets = LiveTicketStore()
    catalog = dict(models or {})
    command_registry = default_registry()

    def _select(model: str | None) -> tuple[LoopPlaneHost, bool, bool]:
        if not model:
            return host, default_accepts_media, default_supports_structured_output
        entry = catalog.get(model)
        if entry is None:
            raise HTTPException(status_code=400, detail="unknown model")
        return entry.host, entry.accepts_media, entry.supports_structured_output

    def _effective_model(model: str | None, principal: Principal) -> str | None:
        # What was asked for, else the person's default, else None: the host's own.
        resolve_default = getattr(host, "model_default", None)
        if model is None and callable(resolve_default):
            available = {model_id: entry.label for model_id, entry in catalog.items()}
            default = resolve_default(
                principal.id,
                available_models=available,
            )
            if default.status == "available":
                chosen_default: str | None = default.model_id
                return chosen_default
        return model

    def _resolve(
        model: str | None, principal: Principal
    ) -> tuple[LoopPlaneHost, bool, bool]:
        effective_model = _effective_model(model, principal)
        chosen, accepts_media, supports_so = _select(effective_model)
        if host_pool is not None:
            try:
                chosen = host_pool.host_for(principal.id, effective_model)
            except RuntimeError as exc:
                raise HTTPException(
                    status_code=429, detail="capacity exceeded"
                ) from exc
        return chosen, accepts_media, supports_so

    def _read_upload_available(selected: LoopPlaneHost) -> bool:
        if not hasattr(selected, "inspect_tools"):
            return False
        return any(tool.name == "read_upload" for tool in selected.inspect_tools())

    def _build_blocks(
        body: RunRequest,
        owner: str,
        accepts_media: bool,
        read_upload_available: bool,
    ) -> list[ContentBlock]:
        if not body.uploads:
            return [TextBlock(text=body.prompt)]
        if uploads is None:
            raise HTTPException(status_code=400, detail="uploads not configured")
        try:
            return assemble_blocks(
                body.prompt,
                [ref.reference for ref in body.uploads],
                uploads,
                owner,
                accepts_media=accepts_media,
                accepts_read_upload=read_upload_available,
                max_image_bytes=max_image_bytes,
            )
        except MediaTooLarge as exc:
            raise HTTPException(status_code=413, detail="image too large") from exc
        except UploadHandoffRejected as exc:
            raise HTTPException(
                status_code=400, detail="upload handoff unavailable"
            ) from exc
        except (UnknownUpload, MediaNotAccepted) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _check_output_schema(
        output_schema: dict[str, object] | None, supports: bool
    ) -> None:
        detail = output_schema_request_error(output_schema, supports=supports)
        if detail is not None:
            raise HTTPException(status_code=400, detail=detail)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with anyio.create_task_group() as task_group:
            app.state.session_tg = task_group
            try:
                yield
            finally:
                task_group.cancel_scope.cancel()

    app = FastAPI(lifespan=lifespan)

    async def on_validation_error(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=ErrorResponse(detail="invalid request").model_dump(),
        )

    app.add_exception_handler(RequestValidationError, on_validation_error)

    def _require(session_id: str, principal: Principal) -> SessionEntry:
        entry = sessions.get(session_id)
        if entry is None or entry.owner != principal.id:
            raise HTTPException(status_code=404, detail="not found")
        return entry

    # Every distinct host a session can live on: the default host, then each
    # catalog host once (an entry may reuse the default host object). With no
    # catalog this is just ``[host]``, so every lookup below is unchanged.
    session_store_hosts: list[LoopPlaneHost] = [host]
    for catalog_entry in catalog.values():
        if not any(catalog_entry.host is known for known in session_store_hosts):
            session_store_hosts.append(catalog_entry.host)

    def _stored(
        session_id: str, principal: Principal
    ) -> tuple[LoopPlaneHost, str | None]:
        # The host whose store lists the session, and the model in the records.
        for candidate in session_store_hosts:
            if len(session_store_hosts) == 1:
                summaries = candidate.list_sessions()
            else:
                # Several hosts: one that fails is "not found here" so it cannot
                # break the lookup for sessions that live elsewhere.
                try:
                    summaries = candidate.list_sessions()
                except Exception as exc:
                    _log.warning(
                        "session lookup skipped a failing host (%s)",
                        type(exc).__name__,
                    )
                    continue
            for summary in summaries:
                if summary.session_id == session_id:
                    if summary.principal_id != principal.id:
                        raise HTTPException(status_code=404, detail="not found")
                    return candidate, summary.model
        raise HTTPException(status_code=404, detail="not found")

    def _durable_host_of(session_id: str, principal: Principal) -> LoopPlaneHost:
        return _stored(session_id, principal)[0]

    def _stored_or_404(session_id: str, principal: Principal) -> None:
        holder, _model = _stored(session_id, principal)
        # A host without a store lists what it has in memory. It says so for any
        # id, and an unknown one loads nothing.
        if holder.list_session_messages("no-such-session") is None:
            raise HTTPException(status_code=404, detail="not found")

    def _reopen_on(
        session_id: str, principal: Principal
    ) -> tuple[LoopPlaneHost, bool, bool, str | None]:
        # As for a new conversation with the model in the records (ADR 0029 D7), or
        # without one if it is no longer offered.
        holder, stored = _stored(session_id, principal)
        name = _effective_model(stored if stored in catalog else None, principal)
        chosen, accepts_media, supports_so = _resolve(name, principal)
        if (
            host_pool is not None
            or chosen is holder
            or any(s.session_id == session_id for s in chosen.list_sessions())
        ):
            return chosen, accepts_media, supports_so, name
        # The chosen host keeps its records elsewhere: only the one that has the
        # conversation can go on with it.
        if holder is host:
            name = None
        else:
            name = next(n for n, entry in catalog.items() if entry.host is holder)
        return holder, *_select(name)[1:], name

    def _owned_or_404(session_id: str, principal: Principal) -> None:
        entry = sessions.get(session_id)
        if entry is not None:
            if entry.owner != principal.id:
                raise HTTPException(status_code=404, detail="not found")
            return
        _durable_host_of(session_id, principal)

    def _agent_control_host_or_404(
        session_id: str, principal: Principal
    ) -> LoopPlaneHost:
        entry = sessions.get(session_id)
        if entry is not None:
            if entry.owner != principal.id:
                raise HTTPException(status_code=404, detail="not found")
            return entry.host or host
        routed = session_hosts.get(session_id)
        if routed is not None:
            owner, owning_host = routed
            if owner != principal.id:
                raise HTTPException(status_code=404, detail="not found")
            return owning_host
        return _durable_host_of(session_id, principal)

    def _session_host_or_404(session_id: str, principal: Principal) -> LoopPlaneHost:
        # The host that holds an owned session, for routes that read or delete it.
        # Without a catalog every session is the default host's (as before);
        # with one, resolve it like agent-controls: live entry, routed run, then
        # the catalog host whose store lists it.
        if len(session_store_hosts) == 1:
            _owned_or_404(session_id, principal)
            return host
        return _agent_control_host_or_404(session_id, principal)

    state = RouterState(
        api_prefix=api_prefix,
        host=host,
        require=require,
        sessions=sessions,
        openings=Openings(),
        session_hosts=session_hosts,
        live_tickets=live_tickets,
        catalog=catalog,
        command_registry=command_registry,
        uploads=uploads,
        max_image_bytes=max_image_bytes,
        sse_replay_buffer=sse_replay_buffer,
        event_replay_store=event_replay_store,
        event_replay_limit=event_replay_limit,
        event_replay_poll_interval_seconds=event_replay_poll_interval_seconds,
        event_replay_idle_polls=event_replay_idle_polls,
        host_pool=host_pool,
        admission=admission,
        select=_select,
        effective_model=_effective_model,
        resolve=_resolve,
        reopen_on=_reopen_on,
        read_upload_available=_read_upload_available,
        build_blocks=_build_blocks,
        check_output_schema=_check_output_schema,
        require_session=_require,
        owned_or_404=_owned_or_404,
        stored_or_404=_stored_or_404,
        agent_control_host_or_404=_agent_control_host_or_404,
        session_host_or_404=_session_host_or_404,
        durable_host_or_404=_durable_host_of,
        session_store_hosts=tuple(session_store_hosts),
    )

    app.include_router(interaction_router(state, app))
    app.include_router(sessions_router(state))
    app.include_router(cost_router(state))
    app.include_router(misc_router(state))
    app.include_router(inspection_router(state))
    app.include_router(capabilities_router(state))
    app.include_router(model_files_router(state))
    return app

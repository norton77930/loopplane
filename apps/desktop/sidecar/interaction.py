"""Desktop Interaction Lease and live Host Session subscriptions (078 T025/T026).

Holds at most one profile-wide interactive Host ``Session`` context. All
submit/cancel/answer traffic goes through that Host-only handle — never through
controller/gateway internals.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loopplane.events import RuntimeEvent, serialize_event
from loopplane.host import LoopPlaneHost, Session

EventEmitter = Callable[[dict[str, Any]], Awaitable[None] | None]


@dataclass
class LiveSubscription:
    """One lease-owning interactive open bound to a Host Session context."""

    subscription_id: str
    session_id: str
    pane_id: str | None
    session: Session
    stack: AsyncExitStack
    run_active: bool = False
    released: bool = False
    # The subscription this one took the place of, which its window may still name.
    follows: str | None = None


@dataclass
class InteractionLease:
    """Profile-wide exclusive interactive open (second open is busy)."""

    _owner: LiveSubscription | None = None
    _emit_event: EventEmitter | None = None
    _emit_outcome: EventEmitter | None = None
    _emit_state: EventEmitter | None = None
    _emit_closed: EventEmitter | None = None
    _pending: dict[str, LiveSubscription] = field(default_factory=dict)

    def set_emitters(
        self,
        *,
        emit_event: EventEmitter | None = None,
        emit_outcome: EventEmitter | None = None,
        emit_state: EventEmitter | None = None,
        emit_closed: EventEmitter | None = None,
    ) -> None:
        self._emit_event = emit_event
        self._emit_outcome = emit_outcome
        self._emit_state = emit_state
        self._emit_closed = emit_closed

    async def _emit(
        self, emitter: EventEmitter | None, payload: dict[str, Any]
    ) -> None:
        if emitter is None:
            return
        result = emitter(payload)
        if result is not None:
            await result

    async def emit_outcome(self, payload: dict[str, Any]) -> None:
        await self._emit(self._emit_outcome, payload)

    async def emit_state(self, state: str) -> None:
        await self._emit(self._emit_state, {"state": state})

    @property
    def active(self) -> LiveSubscription | None:
        return self._owner

    def get(self, subscription_id: str) -> LiveSubscription | None:
        sub = self._pending.get(subscription_id)
        if sub is None or sub.released:
            return None
        return sub

    def _reject_if_held(self) -> None:
        owner = self._owner
        if owner is not None and not owner.released:
            raise InteractionBusy(
                "interactive lease held",
                owner_pane_id=owner.pane_id,
                owner_session_id=owner.session_id,
            )

    def require_owner(self, subscription_id: str) -> LiveSubscription:
        """Only the lease-owning subscription may submit/cancel/answer."""

        sub = self.get(subscription_id)
        if sub is None:
            raise KeyError("subscription not found")
        if self._owner is not sub:
            raise InteractionBusy(
                "subscription is not the interactive lease owner",
                owner_pane_id=self._owner.pane_id if self._owner else None,
                owner_session_id=self._owner.session_id if self._owner else None,
            )
        return sub

    async def create_interactive(
        self,
        host: LoopPlaneHost,
        *,
        pane_id: str | None = None,
        working_scope: Path | None = None,
        principal_id: str | None = None,
        workspace_bound: bool = False,
    ) -> LiveSubscription:
        # Second acquisition fails before Host/model work when lease held.
        self._reject_if_held()

        subscription_id = str(uuid.uuid4())
        holder: dict[str, LiveSubscription] = {}
        stack = AsyncExitStack()
        await stack.__aenter__()

        async def on_event(event: RuntimeEvent) -> None:
            if self._emit_event is None:
                return
            live = holder.get("sub")
            if live is None:
                return
            payload = {
                "subscription_id": live.subscription_id,
                "session_id": live.session_id,
                "event": json.loads(serialize_event(event)),
            }
            result = self._emit_event(payload)
            if result is not None:
                await result

        try:
            session_cm = host.session(
                on_event,
                working_scope=working_scope,
                principal_id=principal_id,
                workspace_bound=workspace_bound,
            )
            session = await stack.enter_async_context(session_cm)
        except BaseException:
            await stack.__aexit__(None, None, None)
            raise

        sub = LiveSubscription(
            subscription_id=subscription_id,
            session_id=session.session_id,
            pane_id=pane_id,
            session=session,
            stack=stack,
        )
        holder["sub"] = sub
        self._owner = sub
        self._pending[sub.subscription_id] = sub
        await self.emit_state("opened")
        return sub

    async def resume_interactive(
        self,
        host: LoopPlaneHost,
        session_id: str,
        *,
        pane_id: str | None = None,
        working_scope: Path | None = None,
        principal_id: str | None = None,
        workspace_bound: bool = False,
        continues: LiveSubscription | None = None,
    ) -> LiveSubscription:
        """Open a stored conversation. ``continues`` is the owner that this one
        follows on from: it keeps the lease until the new one takes its place, so a
        take-back meanwhile reaches the grant (ADR 0031 D6), and then ends as
        :meth:`release` ends it. The caller releases it if this fails."""

        if continues is None:
            self._reject_if_held()

        subscription_id = str(uuid.uuid4())
        holder: dict[str, LiveSubscription] = {}
        stack = AsyncExitStack()
        await stack.__aenter__()

        async def on_event(event: RuntimeEvent) -> None:
            if self._emit_event is None:
                return
            live = holder.get("sub")
            if live is None:
                return
            payload = {
                "subscription_id": live.subscription_id,
                "session_id": live.session_id,
                "event": json.loads(serialize_event(event)),
            }
            result = self._emit_event(payload)
            if result is not None:
                await result

        try:
            session_cm = host.resume_session(
                session_id,
                on_event,
                working_scope=working_scope,
                principal_id=principal_id,
                workspace_bound=workspace_bound,
                continues=None if continues is None else continues.session,
            )
            session = await stack.enter_async_context(session_cm)
            if continues is not None:
                await self._end(continues)
        except BaseException:
            await stack.__aexit__(None, None, None)
            raise

        sub = LiveSubscription(
            subscription_id=subscription_id,
            session_id=session.session_id,
            pane_id=pane_id,
            session=session,
            stack=stack,
            follows=None if continues is None else continues.subscription_id,
        )
        holder["sub"] = sub
        self._owner = sub
        self._pending[sub.subscription_id] = sub
        if continues is not None:
            await self._emit_ended(continues, "released")
        await self.emit_state("opened")
        return sub

    async def release(self, subscription_id: str, *, reason: str = "released") -> bool:
        sub = self._pending.get(subscription_id)
        if sub is None:
            return False
        if sub.released:
            return True
        await self._end(sub)
        await self._emit_ended(sub, reason)
        return True

    async def _end(self, sub: LiveSubscription) -> None:
        """Close its Host session and give up the lease."""

        await sub.session.aclose()
        await sub.stack.__aexit__(None, None, None)
        sub.released = True
        if self._owner is sub:
            self._owner = None
        self._pending.pop(sub.subscription_id, None)

    async def _emit_ended(self, sub: LiveSubscription, reason: str) -> None:
        await self._emit(
            self._emit_closed,
            {
                "subscription_id": sub.subscription_id,
                "session_id": sub.session_id,
                "reason": reason,
                "history_readable": True,
            },
        )

    async def shutdown(self) -> None:
        """Release every interactive Host context; no new durable work after."""

        await self.emit_state("draining")
        ids = list(self._pending.keys())
        for sid in ids:
            await self.release(sid, reason="shutdown")
        self._owner = None
        self._emit_event = None
        self._emit_outcome = None
        self._emit_state = None
        self._emit_closed = None


class InteractionBusy(RuntimeError):
    """Second interactive open while lease is held."""

    public_code = "busy"

    def __init__(
        self,
        message: str = "interactive lease held",
        *,
        owner_pane_id: str | None = None,
        owner_session_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.owner_pane_id = owner_pane_id
        self.owner_session_id = owner_session_id

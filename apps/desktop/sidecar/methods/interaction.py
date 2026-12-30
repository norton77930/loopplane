"""Host-only interactive session RPC methods (078 T026).

Dispatches solely through ``LoopPlaneHost`` / ``Session`` facades held by
``InteractionLease``. Never imports controller, gateway, or store modules.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

import anyio

from loopplane.host import LoopPlaneHost

try:
    from ..interaction import InteractionBusy, InteractionLease, LiveSubscription
    from ..mutation_lease import MutationLeaseBusy, ProfileMutationLease
    from ..protocol import RpcError
    from ..workspace import WorkspaceStore
except ImportError:  # pragma: no cover - script-path load
    from interaction import (  # type: ignore[no-redef]
        InteractionBusy,
        InteractionLease,
        LiveSubscription,
    )
    from mutation_lease import (  # type: ignore[no-redef]
        MutationLeaseBusy,
        ProfileMutationLease,
    )
    from protocol import RpcError  # type: ignore[no-redef]
    from workspace import WorkspaceStore  # type: ignore[no-redef]

MethodHandler = Callable[[dict[str, Any]], Awaitable[Any]]


def _busy_error(
    *,
    owner_pane_id: str | None = None,
    owner_session_id: str | None = None,
) -> RpcError:
    extra: dict[str, Any] = {}
    if owner_pane_id is not None:
        extra["owner_pane_id"] = owner_pane_id
    if owner_session_id is not None:
        extra["owner_session_id"] = owner_session_id
    return RpcError(
        code=-32004,
        message="Busy",
        category="busy",
        retryable=False,
        message_key="desktop.error.busy",
        data=extra or None,
    )


_BUSY = _busy_error()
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
_STATE = RpcError(
    code=-32005,
    message="Invalid state",
    category="invalid_state",
    retryable=False,
    message_key="desktop.error.invalid_state",
)
_SHUTTING_DOWN = RpcError(
    code=-32005,
    message="Shutting down",
    category="invalid_state",
    retryable=False,
    message_key="desktop.error.shutting_down",
)
_RELINK = RpcError(
    code=-32006,
    message="Workspace relink required",
    category="workspace_relink_required",
    retryable=False,
    message_key="desktop.error.workspace_relink_required",
    recovery="relink_workspace",
)


def _require_mutation_id(params: Mapping[str, Any]) -> str:
    mid = params.get("mutation_id")
    if not isinstance(mid, str) or not mid.strip():
        raise _INVALID
    return mid


def _require_str(params: Mapping[str, Any], key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str) or not value.strip():
        raise _INVALID
    return value


class InteractionMethods:
    """Registerable handlers for session/interaction JSON-RPC methods."""

    def __init__(
        self,
        host: LoopPlaneHost,
        lease: InteractionLease,
        *,
        working_scope: Path | None = None,
        emit_event: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        emit_outcome: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        emit_state: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        emit_closed: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        workspace_store: WorkspaceStore | None = None,
        mutation_lease: ProfileMutationLease | None = None,
        principal_id: str | None = None,
        principal_provider: Callable[[], str | None] | None = None,
    ) -> None:
        self._host = host
        self._lease = lease
        self._working_scope = working_scope
        self._workspace_store = workspace_store
        self._mutation_lease = mutation_lease
        self._principal_id = principal_id
        self._principal_provider = principal_provider
        # The mutation id each in-flight submit holds the profile lease under,
        # by subscription. Answers for that run are admitted under it (095).
        self._submit_mutations: dict[str, str] = {}
        # Set once that submit has fully returned, so a release can wait for
        # the run it cancelled before it closes the Host session (095).
        self._submit_ended: dict[str, anyio.Event] = {}
        self._stopping = False
        if any(
            emitter is not None
            for emitter in (emit_event, emit_outcome, emit_state, emit_closed)
        ):
            self._lease.set_emitters(
                emit_event=emit_event,
                emit_outcome=emit_outcome,
                emit_state=emit_state,
                emit_closed=emit_closed,
            )

    def _acquire_mutation(self, mutation_id: str) -> None:
        if self._mutation_lease is None:
            return
        try:
            self._mutation_lease.require_free_or_owner("interaction", mutation_id)
            self._mutation_lease.acquire("interaction", mutation_id)
        except MutationLeaseBusy as exc:
            raise _BUSY from exc

    def _release_mutation(self, mutation_id: str) -> None:
        if self._mutation_lease is not None:
            self._mutation_lease.release("interaction", mutation_id)

    def _running_submit(self, subscription_id: str) -> LiveSubscription | None:
        """The subscription when an answer may run under its submit's lease.

        ``data-model.md`` "Answer admission" (095, ADR 0023 D6): the
        subscription owns the interaction lease, its run is active, and the
        profile mutation lease is held by that run's submit -- not by backup or
        restore. Otherwise ``None``, and the answer takes the lease as its own
        mutation as before, which refuses busy or invalid state.
        """

        mutation_id = self._submit_mutations.get(subscription_id)
        if mutation_id is None:
            return None
        try:
            sub = self._lease.require_owner(subscription_id)
        except (KeyError, InteractionBusy):
            return None
        if not sub.run_active:
            return None
        if self._mutation_lease is not None and not self._mutation_lease.held_by(
            "interaction", mutation_id
        ):
            return None
        return sub

    def _answer(
        self,
        subscription_id: str,
        mutation_id: str,
        deliver: Callable[[LiveSubscription], bool],
    ) -> bool:
        """Deliver an answer; the broker refuses an id that is not pending."""

        sub = self._running_submit(subscription_id)
        if sub is not None:
            return deliver(sub)
        self._acquire_mutation(mutation_id)
        try:
            try:
                sub = self._lease.require_owner(subscription_id)
            except KeyError as exc:
                raise _NOT_FOUND from exc
            except InteractionBusy as exc:
                raise _busy_error(
                    owner_pane_id=getattr(exc, "owner_pane_id", None),
                    owner_session_id=getattr(exc, "owner_session_id", None),
                ) from exc
            return deliver(sub)
        finally:
            self._release_mutation(mutation_id)

    def _principal(self, params: Mapping[str, Any]) -> str | None:
        if self._principal_provider is not None:
            return self._principal_provider()
        if self._principal_id is not None:
            return self._principal_id
        value = params.get("principal_id")
        return value if isinstance(value, str) else None

    def _resolve_scope(
        self, params: Mapping[str, Any], mutation_id: str
    ) -> tuple[Path | None, bool]:
        """Validate workspace immediately before create/resume (078 T046).

        Returns a trusted directory path for Host working_scope, or the
        configured default when no workspace_id is supplied, and whether a
        workspace was resolved. Only a resolved workspace binds the session's
        runs to the workspace tools; the default scope never does (095, ADR
        0023 D3).
        """

        workspace_id = params.get("workspace_id")
        if workspace_id is None:
            return self._working_scope, False
        if not isinstance(workspace_id, str) or not workspace_id.strip():
            raise _INVALID
        if self._workspace_store is None:
            raise _INVALID
        try:
            # Prefer lease-gated revalidate when a mutation lease is wired.
            if self._mutation_lease is not None:
                self._workspace_store.revalidate(
                    workspace_id,
                    lease=self._mutation_lease,
                    lease_owner="interaction",
                    mutation_identity=mutation_id,
                )
            path = self._workspace_store.resolve_path(workspace_id)
        except MutationLeaseBusy as exc:
            raise _BUSY from exc
        except LookupError as exc:
            code = getattr(exc, "public_code", "")
            if code == "workspace_relink_required" or "relink" in str(exc).lower():
                raise _RELINK from exc
            raise _NOT_FOUND from exc
        except KeyError as exc:
            raise _NOT_FOUND from exc
        return path, True

    def handlers(self) -> dict[str, MethodHandler]:
        return {
            "session.createInteractive": self.create_interactive,
            "session.resumeInteractive": self.resume_interactive,
            "session.releaseInteractive": self.release_interactive,
            "interaction.submit": self.submit,
            "interaction.cancel": self.cancel,
            "interaction.revokeFileChangeGrant": self.revoke_file_change_grant,
            "interaction.answerApproval": self.answer_approval,
            "interaction.answerQuestion": self.answer_question,
        }

    async def create_interactive(self, params: dict[str, Any]) -> dict[str, Any]:
        mutation_id = _require_mutation_id(params)
        pane_id = params.get("pane_id")
        if pane_id is not None and not isinstance(pane_id, str):
            raise _INVALID
        self._acquire_mutation(mutation_id)
        try:
            scope, bound = self._resolve_scope(params, mutation_id)
            try:
                sub = await self._lease.create_interactive(
                    self._host,
                    pane_id=pane_id if isinstance(pane_id, str) else None,
                    working_scope=scope,
                    principal_id=self._principal(params),
                    workspace_bound=bound,
                )
            except InteractionBusy as exc:
                raise _busy_error(
                    owner_pane_id=getattr(exc, "owner_pane_id", None),
                    owner_session_id=getattr(exc, "owner_session_id", None),
                ) from exc
            return {
                "session_id": sub.session_id,
                "subscription_id": sub.subscription_id,
                "pane_id": sub.pane_id,
            }
        finally:
            self._release_mutation(mutation_id)

    def _followed(
        self, params: Mapping[str, Any], session_id: str, pane_id: str | None
    ) -> LiveSubscription:
        """The open subscription that a resume follows on from (ADR 0031 D3). Raises,
        and leaves it as it is, unless the same pane has it open for the same
        conversation and no run is under way on it."""

        subscription_id = _require_str(params, "continues_subscription_id")
        try:
            sub = self._lease.require_owner(subscription_id)
        except KeyError as exc:
            raise _NOT_FOUND from exc
        except InteractionBusy as exc:
            raise _busy_error(
                owner_pane_id=getattr(exc, "owner_pane_id", None),
                owner_session_id=getattr(exc, "owner_session_id", None),
            ) from exc
        if sub.session_id != session_id or sub.pane_id != pane_id:
            raise _busy_error(
                owner_pane_id=sub.pane_id, owner_session_id=sub.session_id
            )
        if sub.run_active or subscription_id in self._submit_ended:
            raise _STATE
        return sub

    async def resume_interactive(self, params: dict[str, Any]) -> dict[str, Any]:
        mutation_id = _require_mutation_id(params)
        session_id = _require_str(params, "session_id")
        pane_id = params.get("pane_id")
        if pane_id is not None and not isinstance(pane_id, str):
            raise _INVALID
        previous: LiveSubscription | None = None
        self._acquire_mutation(mutation_id)
        try:
            if params.get("continues_subscription_id") is not None:
                previous = self._followed(params, session_id, pane_id)
            scope, bound = self._resolve_scope(params, mutation_id)
            try:
                sub = await self._lease.resume_interactive(
                    self._host,
                    session_id,
                    pane_id=pane_id if isinstance(pane_id, str) else None,
                    working_scope=scope,
                    principal_id=self._principal(params),
                    workspace_bound=bound,
                    continues=previous,
                )
            except InteractionBusy as exc:
                raise _busy_error(
                    owner_pane_id=getattr(exc, "owner_pane_id", None),
                    owner_session_id=getattr(exc, "owner_session_id", None),
                ) from exc
            except RpcError:
                raise
            except Exception as exc:
                # Unknown session / resume fault: public-safe not_found, no traceback.
                raise _NOT_FOUND from exc
            reply = {
                "session_id": sub.session_id,
                "subscription_id": sub.subscription_id,
                "pane_id": sub.pane_id,
                "replay_boundary": "attached",
            }
            granted = sub.session.file_changes_granted
            if previous is not None and granted is not None:
                reply["file_changes_granted"] = granted
            return reply
        except BaseException:
            # As a release and then a failed resume: nothing stays open.
            if previous is not None:
                await self._lease.release(previous.subscription_id)
            raise
        finally:
            self._release_mutation(mutation_id)

    async def release_interactive(self, params: dict[str, Any]) -> dict[str, Any]:
        _require_mutation_id(params)
        subscription_id = _require_str(params, "subscription_id")
        # Closing the pane while its run is in flight -- it may wait on an
        # approval or a question with no deadline -- ends that run as
        # ``interaction.cancel`` does, and the Host session closes only after
        # its submit has returned (095 FR-016).
        ended = self._submit_ended.get(subscription_id)
        if ended is not None:
            sub = self._lease.get(subscription_id)
            if sub is not None and sub.run_active:
                sub.session.cancel()
            await ended.wait()
        ok = await self._lease.release(subscription_id)
        if not ok:
            raise _NOT_FOUND
        return {"released": True, "subscription_id": subscription_id}

    async def submit(self, params: dict[str, Any]) -> dict[str, Any]:
        mutation_id = _require_mutation_id(params)
        subscription_id = _require_str(params, "subscription_id")
        prompt = params.get("prompt")
        if not isinstance(prompt, str):
            raise _INVALID
        ended: anyio.Event | None = None
        self._acquire_mutation(mutation_id)
        try:
            try:
                sub = self._lease.require_owner(subscription_id)
            except KeyError as exc:
                raise _NOT_FOUND from exc
            except InteractionBusy as exc:
                raise _busy_error(
                    owner_pane_id=getattr(exc, "owner_pane_id", None),
                    owner_session_id=getattr(exc, "owner_session_id", None),
                ) from exc
            if self._stopping:
                raise _SHUTTING_DOWN
            if sub.run_active:
                raise _STATE
            sub.run_active = True
            self._submit_mutations[subscription_id] = mutation_id
            ended = self._submit_ended[subscription_id] = anyio.Event()
            try:
                outcome = await sub.session.submit(
                    prompt,
                    output_schema=params.get("output_schema")
                    if isinstance(params.get("output_schema"), dict)
                    else None,
                    permission_mode=params.get("permission_mode")
                    if isinstance(params.get("permission_mode"), str)
                    else None,
                )
            finally:
                self._submit_mutations.pop(subscription_id, None)
                sub.run_active = False

            payload = {
                "subscription_id": subscription_id,
                "session_id": sub.session_id,
                "reason": outcome.termination_reason,
                "turns": outcome.turns_taken,
            }
            await self._lease.emit_outcome(payload)
            return {
                "accepted": True,
                "subscription_id": subscription_id,
                "session_id": sub.session_id,
                "termination_reason": outcome.termination_reason,
                "turns_taken": outcome.turns_taken,
            }
        finally:
            try:
                self._release_mutation(mutation_id)
            finally:
                # Even when the release fails, so no release waits forever.
                if ended is not None:
                    self._submit_ended.pop(subscription_id, None)
                    ended.set()

    def stop_for_shutdown(self) -> None:
        """End the run in flight because the connection is closing (095).

        Cancels it exactly as ``interaction.cancel`` does -- a pending approval
        resolves as not allowed and a pending question goes unanswered, so the
        submit returns -- and refuses every submit from now on, so a submit
        still queued behind it cannot start a run that would wait for a person
        who has gone. Synchronous and idempotent: the reader loop calls it at
        input end or on a ``system.shutdown`` frame, and teardown calls it again.
        """

        self._stopping = True
        for subscription_id in list(self._submit_mutations):
            sub = self._lease.get(subscription_id)
            if sub is not None and sub.run_active:
                sub.session.cancel()

    async def cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        _require_mutation_id(params)
        subscription_id = _require_str(params, "subscription_id")
        try:
            sub = self._lease.require_owner(subscription_id)
        except KeyError as exc:
            raise _NOT_FOUND from exc
        except InteractionBusy as exc:
            raise _busy_error(
                owner_pane_id=getattr(exc, "owner_pane_id", None),
                owner_session_id=getattr(exc, "owner_session_id", None),
            ) from exc
        # Host cancellation is one-shot and stays armed until a run consumes
        # it, so a Cancel that lands after its run ended would stop the next one.
        if sub.run_active:
            sub.session.cancel()
        return {
            "cancelled": True,
            "subscription_id": subscription_id,
            "session_id": sub.session_id,
        }

    async def revoke_file_change_grant(self, params: dict[str, Any]) -> dict[str, Any]:
        """Make the conversation ask again before it changes a file (ADR 0031 D6).

        Takes no lease, because it is answered beside whatever holds one, and has no
        await: a run cannot decide a change between the owner check and the clearing.
        A follow-up may have taken the subscription's place while this was sent: the
        grant went with it, so it is taken back there.
        """

        _require_mutation_id(params)
        subscription_id = _require_str(params, "subscription_id")
        owner = self._lease.active
        try:
            sub = (
                owner
                if owner is not None and owner.follows == subscription_id
                else self._lease.require_owner(subscription_id)
            )
        except KeyError as exc:
            raise _NOT_FOUND from exc
        except InteractionBusy as exc:
            raise _busy_error(
                owner_pane_id=getattr(exc, "owner_pane_id", None),
                owner_session_id=getattr(exc, "owner_session_id", None),
            ) from exc
        return {
            "subscription_id": subscription_id,
            "file_changes_granted": sub.session.revoke_file_change_grant(),
        }

    async def answer_approval(self, params: dict[str, Any]) -> dict[str, Any]:
        mutation_id = _require_mutation_id(params)
        subscription_id = _require_str(params, "subscription_id")
        request_id = _require_str(params, "request_id")
        allow = params.get("allow")
        if not isinstance(allow, bool):
            raise _INVALID

        def deliver(sub: LiveSubscription) -> bool:
            scope = params.get("scope", "once")
            if scope not in ("once", "session"):
                raise _INVALID
            return sub.session.answer_approval(
                request_id,
                allow=allow,
                scope=scope,  # type: ignore[arg-type]
                reason=params.get("reason")
                if isinstance(params.get("reason"), str)
                else None,
            )

        accepted = self._answer(subscription_id, mutation_id, deliver)
        return {
            "accepted": accepted,
            "subscription_id": subscription_id,
            "request_id": request_id,
        }

    async def answer_question(self, params: dict[str, Any]) -> dict[str, Any]:
        mutation_id = _require_mutation_id(params)
        subscription_id = _require_str(params, "subscription_id")
        request_id = _require_str(params, "request_id")
        answers = params.get("answers")
        if not isinstance(answers, list) or not all(
            isinstance(a, str) for a in answers
        ):
            raise _INVALID
        accepted = self._answer(
            subscription_id,
            mutation_id,
            lambda sub: sub.session.answer_question(request_id, answers),
        )
        return {
            "accepted": accepted,
            "subscription_id": subscription_id,
            "request_id": request_id,
        }

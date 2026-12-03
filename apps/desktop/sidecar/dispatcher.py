"""Pure JSON-RPC dispatcher for Desktop V1 (078 T024).

Zero Host/store/profile construction. Method providers are injected.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import anyio

try:
    from .protocol import (
        INTERNAL_FAILURE,
        INVALID_PARAMS,
        INVALID_REQUEST,
        METHOD_NOT_FOUND,
        PARSE_ERROR,
        PROTOCOL_MAJOR,
        PROTOCOL_MINOR,
        PROTOCOL_NAME,
        RUNTIME_EVENT_SCHEMA,
        SERVER_NAME,
        SERVER_VERSION,
        RpcError,
        decode_frame,
        make_error,
        make_notification,
        make_result,
    )
except ImportError:  # pragma: no cover - script-path load
    from protocol import (  # type: ignore[no-redef]
        INTERNAL_FAILURE,
        INVALID_PARAMS,
        INVALID_REQUEST,
        METHOD_NOT_FOUND,
        PARSE_ERROR,
        PROTOCOL_MAJOR,
        PROTOCOL_MINOR,
        PROTOCOL_NAME,
        RUNTIME_EVENT_SCHEMA,
        SERVER_NAME,
        SERVER_VERSION,
        RpcError,
        decode_frame,
        make_error,
        make_notification,
        make_result,
    )

MethodHandler = Callable[[dict[str, Any]], Awaitable[Any]]
RequestId = str
RequestIdentity = tuple[str, str]
# Completed non-initialize responses kept for exact replay; the oldest is
# evicted first. Same size the cache had when it was (wrongly) the busy limit,
# so worst-case memory does not grow.
MAX_CACHED_REQUESTS = 64
_REQUEST_FIELDS = frozenset({"jsonrpc", "id", "method", "params"})

REQUESTED_CAPABILITIES = (
    "sessions",
    "interaction",
    "projects",
    "inspection",
    "workspace",
    "backup",
)
NOTIFICATIONS = (
    "runtime.event",
    "runtime.outcome",
    "runtime.state",
    "runtime.subscriptionClosed",
)
LIMITS = {
    "control_frame_bytes": 1_048_576,
    "runtime_event_frame_bytes": 8_388_608,
    "prompt_bytes": 65_536,
    "pending_requests": 64,
    "subscriptions": 8,
}
MAX_PENDING_REQUESTS = LIMITS["pending_requests"]

_CONFLICT = RpcError(
    code=-32003,
    message="Conflict",
    category="conflict",
    retryable=False,
    message_key="desktop.error.conflict",
)
_BUSY = RpcError(
    code=-32004,
    message="Busy",
    category="busy",
    retryable=False,
    message_key="desktop.error.busy",
)


@dataclass(frozen=True, slots=True)
class CachedResponse:
    identity: RequestIdentity
    response: dict[str, Any]


@dataclass(slots=True)
class InFlightRequest:
    """A request whose handler has started and not yet produced a response."""

    identity: RequestIdentity
    # Created lazily by the first duplicate that has to wait for this run.
    done: anyio.Event | None = None


@dataclass
class DispatcherState:
    initialized: bool = False
    shutdown: bool = False
    notification_seq: int = 0
    # Insertion-ordered: the first non-initialize entry is the oldest.
    cached_responses: dict[RequestId, CachedResponse] = field(default_factory=dict)
    in_flight: dict[RequestId, InFlightRequest] = field(default_factory=dict)
    # 64-bit digests of ids that ran but whose response is no longer cached
    # (evicted, or the run was cancelled). Kept for the process lifetime so an
    # id never runs twice; a digest collision only refuses a fresh id.
    spent_ids: set[int] = field(default_factory=set)


class Dispatcher:
    """Initialize / request dispatch / notification sequencing (non-executable)."""

    def __init__(
        self,
        *,
        methods: dict[str, MethodHandler] | None = None,
        capabilities: dict[str, Any] | None = None,
    ) -> None:
        self._methods = methods or {}
        self._capabilities = capabilities or {
            capability: "unavailable" for capability in REQUESTED_CAPABILITIES
        }
        self.state = DispatcherState()

    def register(self, name: str, handler: MethodHandler) -> None:
        self._methods[name] = handler

    async def handle_frame(self, line: bytes | str) -> list[dict[str, Any]]:
        """Return one terminal response for one exact client request frame."""

        try:
            msg = decode_frame(line)
        except Exception:
            return [make_error(None, PARSE_ERROR)]

        req_id = self._safe_error_id(msg.get("id"))
        if (
            set(msg) != _REQUEST_FIELDS
            or msg.get("jsonrpc") != "2.0"
            or not self._valid_request_id(msg.get("id"))
            or not isinstance(msg.get("method"), str)
            or not msg["method"]
        ):
            return [make_error(req_id, INVALID_REQUEST)]

        method = msg["method"]
        req_id = msg["id"]
        params = msg["params"]
        if not isinstance(params, dict):
            return [make_error(req_id, INVALID_PARAMS)]

        identity = self._request_identity(method, params)
        if method == "initialize" and self.state.initialized:
            return [await self._initialize(req_id, params)]

        replay = self._replay(req_id, identity)
        if replay is not None:
            return [replay]

        running = self.state.in_flight.get(req_id)
        if running is not None:
            # Same id while its first run is still going: never start a second
            # run. A matching request shares the first run's terminal response.
            if running.identity != identity:
                return [make_error(req_id, _CONFLICT)]
            if running.done is None:
                import anyio

                running.done = anyio.Event()
            await running.done.wait()
            return [self._replay(req_id, identity) or make_error(req_id, _CONFLICT)]

        in_flight_requests = sum(
            pending.identity[0] != "initialize"
            for pending in self.state.in_flight.values()
        )
        if method != "initialize" and in_flight_requests >= MAX_PENDING_REQUESTS:
            return [make_error(req_id, _BUSY)]

        entry = InFlightRequest(identity)
        self.state.in_flight[req_id] = entry
        try:
            response = await self._execute(req_id, method, params)
            return [self._cache(req_id, identity, response)]
        finally:
            # Runs on success, handler failure and cancellation alike, so the
            # in-flight count always comes back down and a started id is spent.
            del self.state.in_flight[req_id]
            if req_id not in self.state.cached_responses:
                self.state.spent_ids.add(self._id_digest(req_id))
            if entry.done is not None:
                entry.done.set()

    def _replay(
        self, req_id: RequestId, identity: RequestIdentity
    ) -> dict[str, Any] | None:
        """Answer an id that already ran, or ``None`` when it never ran."""

        cached = self.state.cached_responses.get(req_id)
        if cached is not None:
            if cached.identity == identity:
                return cached.response
            return make_error(req_id, _CONFLICT)
        if self._id_digest(req_id) in self.state.spent_ids:
            # The terminal response is gone; running it again could repeat a
            # side effect, so the reused id is refused as a conflict.
            return make_error(req_id, _CONFLICT)
        return None

    async def _execute(
        self, req_id: RequestId, method: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        if self.state.shutdown:
            return make_error(
                req_id,
                RpcError(
                    code=-32005,
                    message="Shutting down",
                    category="invalid_state",
                    retryable=False,
                    message_key="desktop.error.shutting_down",
                ),
            )

        if method == "initialize":
            return await self._initialize(req_id, params)

        if method == "system.status":
            if not self.state.initialized:
                return self._not_initialized(req_id)
            return make_result(
                req_id,
                {
                    "ready": not self.state.shutdown,
                    "initialized": self.state.initialized,
                    "shutdown": self.state.shutdown,
                },
            )

        if not self.state.initialized:
            return self._not_initialized(req_id)

        if method == "system.shutdown":
            handler = self._methods.get(method)
            if handler is not None:
                response = await self._invoke(handler, req_id, params)
            else:
                response = make_result(req_id, {"ok": True})
            if "result" in response:
                self.state.shutdown = True
            return response

        handler = self._methods.get(method)
        if handler is None:
            return make_error(req_id, METHOD_NOT_FOUND)
        return await self._invoke(handler, req_id, params)

    @staticmethod
    def _valid_request_id(value: Any) -> bool:
        return (
            isinstance(value, str) and bool(value) and len(value.encode("utf-8")) <= 128
        )

    @classmethod
    def _safe_error_id(cls, value: Any) -> RequestId | None:
        return value if cls._valid_request_id(value) else None

    @staticmethod
    def _request_identity(method: str, params: dict[str, Any]) -> RequestIdentity:
        canonical_params = json.dumps(
            params,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return method, canonical_params

    def _cache(
        self,
        req_id: RequestId,
        identity: RequestIdentity,
        response: dict[str, Any],
    ) -> dict[str, Any]:
        cache = self.state.cached_responses
        cache[req_id] = CachedResponse(identity, response)
        completed = [
            key for key, kept in cache.items() if kept.identity[0] != "initialize"
        ]
        for key in completed[: max(0, len(completed) - MAX_CACHED_REQUESTS)]:
            del cache[key]
            self.state.spent_ids.add(self._id_digest(key))
        return response

    @staticmethod
    def _id_digest(req_id: RequestId) -> int:
        digest = hashlib.blake2b(req_id.encode("utf-8"), digest_size=8).digest()
        return int.from_bytes(digest, "big")

    @staticmethod
    async def _invoke(
        handler: MethodHandler,
        req_id: RequestId,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            return make_result(req_id, await handler(params))
        except RpcError as err:
            return make_error(req_id, err)
        except Exception:
            return make_error(req_id, INTERNAL_FAILURE)

    @staticmethod
    def _not_initialized(req_id: RequestId) -> dict[str, Any]:
        return make_error(
            req_id,
            RpcError(
                code=-32005,
                message="Not initialized",
                category="invalid_state",
                retryable=False,
                message_key="desktop.error.not_initialized",
            ),
        )

    async def _initialize(
        self, req_id: RequestId, params: dict[str, Any]
    ) -> dict[str, Any]:
        if self.state.initialized:
            return make_error(
                req_id,
                RpcError(
                    code=-32005,
                    message="Already initialized",
                    category="invalid_state",
                    retryable=False,
                    message_key="desktop.error.already_initialized",
                ),
            )

        client_proto = params.get("protocol")
        client = params.get("client")
        requested = params.get("requested_capabilities")
        if (
            not isinstance(client_proto, dict)
            or client_proto.get("name") != PROTOCOL_NAME
            or client_proto.get("major") != PROTOCOL_MAJOR
            or not isinstance(client_proto.get("minor"), int)
            or client_proto["minor"] > PROTOCOL_MINOR
            or params.get("runtime_event_schema") != RUNTIME_EVENT_SCHEMA
            or not isinstance(client, dict)
            or not isinstance(client.get("name"), str)
            or not isinstance(client.get("version"), str)
            or not isinstance(requested, list)
            or any(
                not isinstance(capability, str)
                or capability not in REQUESTED_CAPABILITIES
                for capability in requested
            )
            or len(set(requested)) != len(requested)
        ):
            return make_error(
                req_id,
                RpcError(
                    code=-32001,
                    message="Incompatible protocol",
                    category="incompatible_protocol",
                    retryable=False,
                    recovery="contact_support",
                    message_key="desktop.error.incompatible_runtime",
                ),
            )

        methods = sorted(
            set(self._methods.keys())
            | {"initialize", "system.shutdown", "system.status"}
        )
        self.state.initialized = True
        return make_result(
            req_id,
            {
                "protocol": {
                    "name": PROTOCOL_NAME,
                    "major": PROTOCOL_MAJOR,
                    "minor": PROTOCOL_MINOR,
                },
                "runtime_event_schema": RUNTIME_EVENT_SCHEMA,
                "server": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "methods": methods,
                "notifications": list(NOTIFICATIONS),
                "capabilities": {
                    capability: self._capabilities.get(capability, "unavailable")
                    for capability in REQUESTED_CAPABILITIES
                },
                "limits": dict(LIMITS),
            },
        )

    def next_notification(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.state.notification_seq += 1
        payload = dict(params)
        payload["notification_seq"] = self.state.notification_seq
        return make_notification(method, payload)

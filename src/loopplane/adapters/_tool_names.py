"""Provider-safe tool names, shared by the model adapters (issues #39, #102)."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from typing import Any

from loopplane.model.boundary import Message, ToolDescriptor
from loopplane.model.content import SummaryMarkerBlock, ToolCallBlock

_UNSAFE_CHARS = re.compile(r"[^a-zA-Z0-9_-]")
_HASH_LEN = 8


class ToolNameMap:
    """Reversible, collision-free map between internal and provider-safe tool names.

    The loop, events and approvals keep the internal name (an MCP tool is
    ``<server>:<tool>``); a provider accepts only ``^[a-zA-Z0-9_-]+$`` up to
    ``max_length`` characters, so the adapter sends the safe form and maps the name of
    a returned call back. A name that is already safe is sent unchanged; any
    other name becomes its sanitized form plus a short hash of the original, so names
    that sanitize alike stay distinct. The result does not depend on
    request order (only, in the vanishing case of a hash clash, on the sorted set of
    names), so it is stable across turns.
    """

    def __init__(self, names: Iterable[str] = (), *, max_length: int = 128) -> None:
        self._max_length = max_length
        unique = sorted(set(names))
        self._to_safe: dict[str, str] = {}
        self._to_internal: dict[str, str] = {}
        for name in unique:
            if name and len(name) <= max_length and not _UNSAFE_CHARS.search(name):
                self._assign(name, name)
        for name in unique:
            if name not in self._to_safe:
                self._assign(name, self._free_name(name))

    def _assign(self, name: str, safe: str) -> None:
        self._to_safe[name] = safe
        self._to_internal[safe] = name

    def _free_name(self, name: str) -> str:
        base = _UNSAFE_CHARS.sub("_", name)[: self._max_length - _HASH_LEN - 1]
        salt = 0
        while True:
            seed = name if salt == 0 else f"{name}\0{salt}"
            digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:_HASH_LEN]
            candidate = f"{base}_{digest}"
            if candidate not in self._to_internal:
                return candidate
            salt += 1

    def to_provider(self, name: str) -> str:
        """The name to send; an unlisted name is passed through unchanged."""
        return self._to_safe.get(name, name)

    def to_internal(self, name: str) -> str:
        """The internal name for a name the provider returned (unknown: unchanged)."""
        return self._to_internal.get(name, name)

    def input_to_provider(self, value: Any) -> Any:
        """Rewrite string values equal to an internal name that was renamed."""
        return _rewrite(value, self._renamed_to_safe)

    def input_to_internal(self, value: Any) -> Any:
        """Reverse :meth:`input_to_provider` on a decoded call input.

        Tools such as ``spawn_subagent`` take tool names as input (``allowed_tools``);
        the model repeats the wire name it saw, but the runtime matches internal names.
        Only whole string values equal to a GENERATED wire name are rewritten, so
        ordinary text and names that were already valid are never touched.
        """
        return _rewrite(value, self._renamed_to_internal)

    @property
    def _renamed_to_safe(self) -> dict[str, str]:
        return {n: w for n, w in self._to_safe.items() if n != w}

    @property
    def _renamed_to_internal(self) -> dict[str, str]:
        return {w: n for w, n in self._to_internal.items() if n != w}

    @classmethod
    def for_request(
        cls,
        tools: Iterable[ToolDescriptor],
        context: Iterable[Message],
        *,
        max_length: int = 128,
    ) -> ToolNameMap:
        """Cover the listed tools plus every tool name already in the history."""
        names = [tool.name for tool in tools]
        for message in context:
            for block in message.blocks:
                if isinstance(block, ToolCallBlock):
                    names.append(block.tool_name)
                elif isinstance(block, SummaryMarkerBlock):
                    names.extend(block.digest.tool_names)
        return cls(names, max_length=max_length)


def _rewrite(value: Any, table: dict[str, str]) -> Any:
    if not table:
        return value
    if isinstance(value, str):
        return table.get(value, value)
    if isinstance(value, list):
        return [_rewrite(item, table) for item in value]
    if isinstance(value, dict):
        return {key: _rewrite(item, table) for key, item in value.items()}
    return value

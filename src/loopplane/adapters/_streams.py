"""Closing a provider's reply (issue #161)."""

from __future__ import annotations

from contextlib import suppress


async def close_reply(reply: object) -> None:
    """Close the reply of a provider's client, also one that was not read to its end.

    The clients close it themselves only when they are cancelled or at the end.
    Without this the connection stays open until Python collects the object. An
    error is dropped: what was read is not worse for it.
    """
    close = getattr(reply, "close", None) or getattr(reply, "aclose", None)
    if close is not None:
        with suppress(Exception):
            await close()

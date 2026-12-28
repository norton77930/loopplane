"""The model of an in-app provider setting, with its SDK loaded in the background.

Importing a provider's SDK takes from seconds to half a minute (#94). The
adapter that needs it is built in one daemon thread; until then the sidecar
serves requests, and only a message waits.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from concurrent.futures import Future
from contextlib import aclosing
from typing import Any

from loopplane.model import accepts_media, supports_structured_output


class LoadingModel:
    """A ``ModelBoundary`` that answers for an adapter still being built.

    ``stand_in`` is the same adapter without its SDK. What a model says about
    itself comes from its settings, so ``stand_in`` answers that until ``build``
    returns. ``build`` runs once; when it raises or returns ``None``,
    ``unusable`` takes over for good.
    """

    def __init__(
        self, *, stand_in: Any, build: Callable[[], Any], unusable: Any
    ) -> None:
        self._model = stand_in
        self._build: Callable[[], Any] | None = build
        self._unusable = unusable
        self._loaded: Future[Any] = Future()

    def start(self) -> None:
        """Begin the load. Later calls do nothing. Call it on one thread only."""

        build, self._build = self._build, None
        if build is None:
            return
        # Marked as running, so a message that stops waiting cannot cancel the
        # load for the others.
        self._loaded.set_running_or_notify_cancel()
        # A daemon, because the process must not wait for it to exit.
        # ``anyio.to_thread`` and executors use threads that are waited for.
        threading.Thread(
            target=self._load, args=(build,), name="provider-sdk-load", daemon=True
        ).start()

    def _load(self, build: Callable[[], Any]) -> None:
        try:
            model = build()
        except BaseException:  # noqa: BLE001
            # Nobody may be waiting, and what was raised can hold the key: it is
            # neither logged nor raised, and no message may wait forever.
            model = None
        self._model = self._unusable if model is None else model
        self._loaded.set_result(self._model)

    def context_capacity(self) -> int:
        return int(self._model.context_capacity())

    def accepts_media(self) -> bool:
        return accepts_media(self._model)

    def supports_structured_output(self) -> bool:
        return supports_structured_output(self._model)

    async def stream_turn(self, request: Any) -> AsyncIterator[Any]:
        self.start()
        # Waits on the event loop, so cancelling this task ends the wait at once
        # and leaves the load alone.
        model = await asyncio.wrap_future(self._loaded)
        async with aclosing(model.stream_turn(request)) as stream:
            async for increment in stream:
                yield increment

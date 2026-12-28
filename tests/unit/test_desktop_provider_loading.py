"""The desktop loads the provider SDK in the background (#94).

``select_desktop_model`` answers at once for an in-app provider setting. The
adapter with its SDK is built once, in a daemon thread; a message sent before
that waits for it on the event loop. The slow SDK is a builder that waits for a
``threading.Event``, so nothing here depends on how long an import takes.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest

from loopplane.model import (
    ModelRequest,
    TextIncrement,
    TokenUsage,
    TurnEnd,
    accepts_media,
    supports_structured_output,
)

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
sys.path.insert(0, str(SIDECAR))

import bridge  # noqa: E402

pytestmark = pytest.mark.anyio

FAKE_KEY = "sk-loading-sample-key-91c3"
REQUEST = ModelRequest(context=[])


class _Adapter:
    """A built adapter: other static answers than any fallback gives."""

    def __init__(self) -> None:
        self.closed = threading.Event()

    def context_capacity(self) -> int:
        return 4321

    def accepts_media(self) -> bool:
        return True

    def supports_structured_output(self) -> bool:
        return True

    async def stream_turn(self, _request: Any) -> AsyncIterator[Any]:
        try:
            yield TextIncrement(text="from the adapter")
            yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())
        finally:
            self.closed.set()


class _SlowSdk:
    """A provider whose client takes until ``ready`` is set to build."""

    def __init__(self, make: Callable[[str | None], Any]) -> None:
        self._make = make
        self.started = threading.Event()
        self.ready = threading.Event()
        self.threads: list[threading.Thread] = []

    def build(self, _model_id: str, api_key: str | None, client: Any = None) -> Any:
        if client is not None:
            return _Adapter()  # the client is given, so there is no SDK to load
        self.threads.append(threading.current_thread())
        self.started.set()
        if not self.ready.wait(10):
            raise TimeoutError("the load held up what should have ended it")
        return self._make(api_key)


def _select(
    monkeypatch: pytest.MonkeyPatch, make: Callable[[str | None], Any]
) -> tuple[Any, _SlowSdk]:
    sdk = _SlowSdk(make)
    monkeypatch.setattr(bridge.DESKTOP_PROVIDERS["anthropic"], "build", sdk.build)
    model = bridge.select_desktop_model(
        {
            bridge.DESKTOP_PROVIDER_ENV: "anthropic",
            bridge.DESKTOP_MODEL_ID_ENV: "m",
            bridge.DESKTOP_API_KEY_ENV: FAKE_KEY,
        }
    )
    return model, sdk


async def _reply(model: Any) -> str:
    parts = [part async for part in model.stream_turn(REQUEST)]
    assert isinstance(parts[-1], TurnEnd)
    return "".join(part.text for part in parts if isinstance(part, TextIncrement))


def _static_answers(model: Any) -> tuple[int, bool, bool]:
    return (
        model.context_capacity(),
        accepts_media(model),
        supports_structured_output(model),
    )


async def test_messages_wait_for_one_background_load_while_the_loop_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keys: list[str | None] = []

    def make(api_key: str | None) -> Any:
        keys.append(api_key)
        return _Adapter()

    model, sdk = _select(monkeypatch, make)
    assert sdk.threads == [], "selecting the provider must not load its SDK"

    model.start()
    model.start()
    replies: list[str] = []

    async def message() -> None:
        replies.append(await _reply(model))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(message)
        tasks.start_soon(message)
        while not sdk.started.is_set():
            await anyio.sleep(0.001)
        # The loop still runs, and both messages wait.
        await anyio.wait_all_tasks_blocked()
        assert replies == []
        sdk.ready.set()

    assert replies == ["from the adapter"] * 2
    assert await _reply(model) == "from the adapter"
    assert keys == [FAKE_KEY]
    [thread] = sdk.threads
    # Not the event loop's thread, and none that the process waits for at exit.
    assert thread is not threading.current_thread()
    assert thread.daemon


async def test_stop_during_the_wait_ends_it_and_the_next_message_still_works(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model, sdk = _select(monkeypatch, lambda _key: _Adapter())
    model.start()

    waiting = asyncio.create_task(_reply(model))
    await anyio.wait_all_tasks_blocked()
    waiting.cancel()
    with anyio.fail_after(2), pytest.raises(asyncio.CancelledError):
        await waiting
    assert not sdk.ready.is_set(), "the wait ended before the load did"

    sdk.ready.set()
    assert await _reply(model) == "from the adapter"
    assert len(sdk.threads) == 1


async def test_a_stream_closed_early_closes_the_adapters_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _Adapter()
    model, sdk = _select(monkeypatch, lambda _key: adapter)
    sdk.ready.set()

    stream = model.stream_turn(REQUEST)
    await anext(stream)
    await stream.aclose()

    assert adapter.closed.is_set()


def _raise(error: type[BaseException]) -> Callable[[str | None], Any]:
    def make(api_key: str | None) -> Any:
        raise error(f"boom: {api_key}")

    return make


@pytest.mark.parametrize(
    "make",
    [_raise(ImportError), _raise(SystemExit), lambda _key: object()],
    ids=["raises", "exits", "not-a-model"],
)
async def test_a_failed_build_answers_as_it_did_before(
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    make: Callable[[str | None], Any],
) -> None:
    model, sdk = _select(monkeypatch, make)
    model.start()
    sdk.ready.set()

    assert await _reply(model) == bridge._UNUSABLE_DEMO_TEXT
    assert await _reply(model) == bridge._UNUSABLE_DEMO_TEXT
    # The placeholder model's own answers, not those of the adapter it replaces.
    assert _static_answers(model) == _static_answers(bridge.select_desktop_model({}))
    assert len(sdk.threads) == 1
    out, err = capfd.readouterr()
    assert (out, err) == ("", "")
    assert FAKE_KEY not in repr(model)


@pytest.mark.parametrize("provider", sorted(bridge.DESKTOP_PROVIDERS))
def test_the_static_answers_are_the_adapters_own_before_and_after_the_load(
    provider: str,
) -> None:
    """Read from the settings, so they need no SDK and do not change with it."""

    model = bridge.select_desktop_model(
        {
            bridge.DESKTOP_PROVIDER_ENV: provider,
            bridge.DESKTOP_MODEL_ID_ENV: "m",
            bridge.DESKTOP_API_KEY_ENV: FAKE_KEY,
        }
    )
    while_loading = _static_answers(model)

    adapter = bridge.build_desktop_provider_model(provider, "m", FAKE_KEY)
    assert while_loading == _static_answers(adapter)
    model.start()
    model._loaded.result(timeout=50)  # noqa: SLF001 - no message to a real provider
    assert _static_answers(model) == while_loading


@pytest.fixture
def openai_stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """An ``openai`` package that, like the real one, imports its chat part late."""

    def loaded() -> list[str]:
        return [name for name in sys.modules if name.split(".")[0] == "openai"]

    for name in loaded():
        monkeypatch.delitem(sys.modules, name)
    chat = tmp_path / "openai" / "resources" / "chat.py"
    chat.parent.mkdir(parents=True)
    chat.write_text("", encoding="utf-8")
    (tmp_path / "openai" / "__init__.py").write_text(
        "class AsyncOpenAI:\n    def __init__(self, **_settings): pass\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(tmp_path)
    yield
    for name in loaded():
        del sys.modules[name]


@pytest.mark.usefixtures("openai_stand_in")
@pytest.mark.parametrize("provider", ["ollama", "openai", "openrouter"])
def test_the_load_includes_what_openai_imports_on_first_use(provider: str) -> None:
    """Otherwise the first message imports it on the event loop, which stops."""

    build = bridge.build_desktop_provider_model
    assert build(provider, "m", FAKE_KEY, client=object()) is not None
    assert "openai" not in sys.modules, "asking about the settings needs no SDK"

    assert build(provider, "m", FAKE_KEY) is not None
    assert "openai.resources.chat" in sys.modules

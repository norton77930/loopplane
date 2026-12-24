"""A failure while a run or session is being set up must leave the host
reusable: not stuck "active" and with its sink unbound."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from loopplane.events import RuntimeEvent
from loopplane.host import LoopPlaneHost, RunActiveError, RuntimeConfig
from loopplane.model import ModelRequest, ScriptedModel, ScriptedTurn, TextIncrement

pytestmark = pytest.mark.anyio


async def _discard(_event: RuntimeEvent) -> None:
    return None


def _host(tmp_path: Path) -> LoopPlaneHost:
    script = [ScriptedTurn(increments=[TextIncrement(text="ok")]) for _ in range(4)]
    return LoopPlaneHost(
        RuntimeConfig(model=ScriptedModel(script=script, context_capacity=100_000)),
        working_scope=tmp_path,
    )


def _boom(*_args: Any, **_kwargs: Any) -> Any:
    raise RuntimeError("setup failed")


def _fail_controller(name: str) -> Callable[[LoopPlaneHost, pytest.MonkeyPatch], None]:
    def install(host: LoopPlaneHost, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(host._assembled.controller, name, _boom)

    return install


def _fail_after_bind(host: LoopPlaneHost, monkeypatch: pytest.MonkeyPatch) -> None:
    original = host._bind

    def bind_then_fail(*args: Any, **kwargs: Any) -> None:
        original(*args, **kwargs)
        raise RuntimeError("setup failed")

    monkeypatch.setattr(host, "_bind", bind_then_fail)


@pytest.mark.parametrize(
    "install",
    [
        _fail_controller("create_session"),
        _fail_after_bind,
        _fail_controller("make_worktree_manager"),
    ],
    ids=["create_session", "bind", "make_worktree_manager"],
)
async def test_run_setup_failure_leaves_host_reusable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    install: Callable[[LoopPlaneHost, pytest.MonkeyPatch], None],
) -> None:
    host = _host(tmp_path)
    with monkeypatch.context() as patch:
        install(host, patch)
        with pytest.raises(RuntimeError, match="setup failed"):
            await host.run("hi", _discard)
        assert host._assembled.sink.current is None

    outcome = await host.run("hi", _discard)
    assert outcome.termination_reason == "natural-completion"


@pytest.mark.parametrize(
    "install",
    [
        _fail_controller("create_session"),
        _fail_controller("attach_reviewer"),
        _fail_after_bind,
    ],
    ids=["create_session", "attach_reviewer", "bind"],
)
async def test_session_setup_failure_leaves_host_reusable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    install: Callable[[LoopPlaneHost, pytest.MonkeyPatch], None],
) -> None:
    host = _host(tmp_path)
    with monkeypatch.context() as patch:
        install(host, patch)
        with pytest.raises(RuntimeError, match="setup failed"):
            async with host.session(_discard):
                pass
        assert host._assembled.sink.current is None

    async with host.session(_discard) as session:
        assert session is not None


async def test_a_busy_host_says_so_with_its_own_error(tmp_path: Path) -> None:
    host = _host(tmp_path)
    async with host.session(_discard):
        with pytest.raises(RunActiveError, match="already active on this host"):
            await host.run("hi", _discard)
        for opening in (
            host.session(_discard),
            host.resume_session("any", _discard),
        ):
            with pytest.raises(RunActiveError, match="already active on this host"):
                async with opening:
                    pass
    # Callers that catch the RuntimeError of before keep working.
    assert issubclass(RunActiveError, RuntimeError)


async def test_a_second_message_during_a_run_says_so_with_the_same_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _host(tmp_path)
    async with host.session(_discard) as session:
        refused: list[BaseException] = []
        stream_turn = ScriptedModel.stream_turn

        def submit_again(self: ScriptedModel, request: ModelRequest) -> Any:
            async def stream() -> Any:
                with pytest.raises(RunActiveError, match="already active for") as again:
                    await session.submit("again")
                refused.append(again.value)
                async for increment in stream_turn(self, request):
                    yield increment

            return stream()

        monkeypatch.setattr(ScriptedModel, "stream_turn", submit_again)
        outcome = await session.submit("hi")
    assert len(refused) == 1
    assert outcome.termination_reason == "natural-completion"

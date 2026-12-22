"""A tool call whose arguments did not arrive complete never runs.

A real provider adapter over a stub client drives a real :class:`LoopPlaneHost`,
so the loop and the gateway are the ones the host composes.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from loopplane.adapters.anthropic import AnthropicConfig, AnthropicModel
from loopplane.adapters.openai import OpenAIConfig, OpenAIModel
from loopplane.context import RunContext
from loopplane.errors import ErrorCategory
from loopplane.events import RuntimeEvent
from loopplane.gateway import ToolGateway
from loopplane.hooks import HookRegistry, LifecyclePoint, ToolGateAllow
from loopplane.hooks.dispatcher import HookDispatcher
from loopplane.host import ApprovalPolicy, LoopPlaneHost, RuntimeConfig, ToolSpec
from loopplane.host.host import ApprovalDecision
from loopplane.model import ModelBoundary, TextBlock, ToolDescriptor
from tests.integration.provider_stubs import AnthropicStubClient, OpenAIStubClient

pytestmark = pytest.mark.anyio

ns = SimpleNamespace


def _anthropic(raw: str, *, cut: bool) -> tuple[ModelBoundary, Any]:
    call_turn = [
        ns(type="message_start", message=ns(usage=ns())),
        ns(
            type="content_block_start",
            index=0,
            content_block=ns(type="tool_use", id="c1", name="purge"),
        ),
        ns(
            type="content_block_delta",
            index=0,
            delta=ns(type="input_json_delta", partial_json=raw),
        ),
        ns(type="content_block_stop", index=0),
        ns(
            type="message_delta",
            delta=ns(stop_reason="max_tokens" if cut else "tool_use"),
            usage=ns(output_tokens=1),
        ),
        ns(type="message_stop"),
    ]
    client = AnthropicStubClient([call_turn, [ns(type="message_stop")]])
    model = AnthropicModel(AnthropicConfig(model="claude-stub", client=client))
    return model, client


def _openai(raw: str, *, cut: bool) -> tuple[ModelBoundary, Any]:
    call = ns(index=0, id="c1", function=ns(name="purge", arguments=raw))
    call_turn = [
        ns(
            usage=None,
            choices=[
                ns(
                    delta=ns(content=None, tool_calls=[call]),
                    finish_reason="length" if cut else "tool_calls",
                )
            ],
        )
    ]
    client = OpenAIStubClient([call_turn, []])
    model = OpenAIModel(OpenAIConfig(model="gpt-stub", client=client))
    return model, client


_PROVIDERS = {"anthropic": _anthropic, "openai": _openai}


class _Run:
    def __init__(self) -> None:
        self.events: list[RuntimeEvent] = []
        self.ran: list[dict[str, object]] = []
        self.hooked: list[object] = []
        self.asked: list[object] = []


async def _drive(model: ModelBoundary, monkeypatch: pytest.MonkeyPatch) -> _Run:
    run = _Run()

    async def handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[TextBlock]:
        run.ran.append(call_input)
        return [TextBlock(text="purged")]

    def hook(payload: object) -> ToolGateAllow:
        run.hooked.append(payload)
        return ToolGateAllow()

    async def approve(payload: object) -> ApprovalDecision:
        run.asked.append(payload)
        return ApprovalDecision(allow=True)

    async def record(event: RuntimeEvent) -> None:
        run.events.append(event)

    # The host configuration takes no hook registry, so give one to the gateway
    # it composes.
    registry = HookRegistry()
    registry.register(LifecyclePoint.before_tool_use, hook)

    def hooked_gateway(*args: Any, **kwargs: Any) -> ToolGateway:
        kwargs["hooks"] = HookDispatcher(registry)
        return ToolGateway(*args, **kwargs)

    monkeypatch.setattr("loopplane.host.assembly.ToolGateway", hooked_gateway)
    host = LoopPlaneHost(
        RuntimeConfig(
            model=model,
            tools=(
                ToolSpec(
                    descriptor=ToolDescriptor(
                        name="purge",
                        description="purge entries",
                        input_schema={
                            "type": "object",
                            "properties": {"limit": {"type": "integer"}},
                        },
                    ),
                    handler=handler,
                ),
            ),
            approval=ApprovalPolicy(default="ask"),
        )
    )
    await host.run("go", record, on_approval=approve)
    return run


def _completed(run: _Run) -> Any:
    [payload] = [e.payload for e in run.events if e.type == "tool-call-completed"]
    return payload


@pytest.mark.parametrize("raw", ['{"limit": 1', ""], ids=["cut-json", "no-text"])
@pytest.mark.parametrize("provider", sorted(_PROVIDERS))
async def test_a_cut_call_is_refused_and_the_run_goes_on(
    provider: str, raw: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    model, client = _PROVIDERS[provider](raw, cut=True)

    run = await _drive(model, monkeypatch)

    assert run.ran == []
    assert run.hooked == []
    assert run.asked == []
    completed = _completed(run)
    assert completed.outcome == "failure"
    assert completed.error.category == ErrorCategory.VALIDATION
    assert completed.error.reason == (
        "the tool arguments arrived incomplete, so the tool was not run; "
        "send the call again with complete, shorter arguments"
    )
    assert len(client.calls) == 2  # the model got the result and took another turn
    assert run.events[-1].type == "run-terminated"


@pytest.mark.parametrize("provider", sorted(_PROVIDERS))
async def test_a_call_with_no_arguments_still_runs(
    provider: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    model, _client = _PROVIDERS[provider]("", cut=False)

    run = await _drive(model, monkeypatch)

    assert run.ran == [{}]
    assert len(run.hooked) == 1
    assert len(run.asked) == 1
    assert _completed(run).outcome == "success"

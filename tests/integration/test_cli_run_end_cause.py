"""ADR 0026 D6, D7: the CLI says why a run ended, and ``loopplane run`` reports a
failed or incomplete run in its exit code.
"""

from __future__ import annotations

import io

import pytest

from loopplane.cli import chat_loop, dispatch
from loopplane.host import LoopPlaneHost, RuntimeConfig
from loopplane.model import ScriptedModel, ScriptedOverflow
from tests.cli_helpers import PROVIDER_MARKER


@pytest.mark.parametrize(
    ("builder", "code", "sentence"),
    [
        (
            "build_rejected_key_model",
            1,
            "The model provider rejected the API key. "
            "Check the key and its permissions.",
        ),
        (
            "build_cut_reply_model",
            1,
            "The reply was cut off at the output limit. Ask the model to continue.",
        ),
        ("build_fake_model", 0, None),
        ("build_foreign_failure_model", 1, None),
    ],
)
def test_run_exit_code_and_cause_sentence(
    monkeypatch: pytest.MonkeyPatch, builder: str, code: int, sentence: str | None
) -> None:
    monkeypatch.setenv("LOOPPLANE_MODEL", f"tests.cli_helpers:{builder}")
    out = io.StringIO()

    assert dispatch(["run", "hello"], out) == code

    text = out.getvalue()
    assert PROVIDER_MARKER not in text
    after = text.rsplit("turn(s)]\n", 1)[1]
    assert after == ("" if sentence is None else f"{sentence}\n")


def test_run_without_compact_does_not_offer_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOOPPLANE_MODEL", "tests.cli_helpers:build_overflow_model")
    out = io.StringIO()

    assert dispatch(["run", "hello"], out) == 1

    assert (
        "The conversation is too long for this model. "
        "Start a new conversation or send a shorter message.\n"
    ) in out.getvalue()
    assert "/compact" not in out.getvalue()


@pytest.mark.anyio
async def test_chat_offers_compact_for_a_too_long_conversation() -> None:
    model = ScriptedModel(script=[ScriptedOverflow()], context_capacity=100_000)
    out = io.StringIO()

    await chat_loop(LoopPlaneHost(RuntimeConfig(model=model)), ["hi"], out)

    assert (
        "The conversation is too long for this model. "
        "Use /compact, or start a new conversation.\n"
    ) in out.getvalue()

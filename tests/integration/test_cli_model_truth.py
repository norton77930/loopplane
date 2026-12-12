"""A model that was asked for but cannot be built must not become the demo (#54).

With ``LOOPPLANE_MODEL`` set the person believes they are talking to their provider;
answering with the canned demo model and exiting 0 would let them go on believing it.
"""

from __future__ import annotations

import io

import pytest

from loopplane.cli import dispatch
from loopplane.cli.providers import DEMO_RESPONSE

# The six ways a reference cannot be built, each with the id the person typed.
UNBUILDABLE = [
    "claude-sonnet-5",  # a model id, not a module:function reference
    ":build",  # no module
    "no.such.module:thing",  # the module cannot be imported
    "tests.cli_helpers:no_such_builder",  # the module has no such attribute
    "tests.cli_helpers:build_raising_model",  # the builder itself fails
    "tests.cli_helpers:build_not_a_model",  # the builder returns a non-model
]


@pytest.mark.parametrize("reference", UNBUILDABLE)
@pytest.mark.parametrize("command", [["run", "hi"], ["sessions"]])
def test_an_unbuildable_model_stops_the_cli(
    monkeypatch: pytest.MonkeyPatch, reference: str, command: list[str]
) -> None:
    monkeypatch.setenv("LOOPPLANE_MODEL", reference)
    out = io.StringIO()

    code = dispatch(command, out)

    text = out.getvalue()
    assert code != 0
    assert DEMO_RESPONSE not in text  # the canned answer never stands in
    assert "[run " not in text  # no turn ran
    assert reference in text  # names the id that could not be built
    assert "LOOPPLANE_MODEL" in text  # names what to fix
    assert "sk-live" not in text  # the builder's own error text never leaks


def test_a_blank_model_setting_still_means_no_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOOPPLANE_MODEL", "   ")
    out = io.StringIO()

    assert dispatch(["run", "hi"], out) == 0
    assert "demo model" in out.getvalue().lower()

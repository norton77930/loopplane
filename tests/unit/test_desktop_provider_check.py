"""The sidecar says whether it can load what each provider needs (078).

The packaged smoke uses a scripted model, so only this check notices a package
that lacks a provider SDK. No key and no network.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
sys.path.insert(0, str(SIDECAR))

import bridge  # noqa: E402
import provider_check  # noqa: E402

# Importing the three real SDKs takes over half a minute on some machines, too close
# to the suite's per-test limit, which ends the whole run.
pytestmark = pytest.mark.timeout(180)

PROVIDERS = ["anthropic", "openai", "gemini", "openrouter", "ollama"]
ALL_LOADED = {"loaded": PROVIDERS, "failed": {}}


def _check(capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, Any]]:
    code = provider_check.run_provider_check()
    out = capsys.readouterr().out
    assert len(out.splitlines()) == 1, out
    return code, json.loads(out)


def test_every_provider_loads_with_the_installed_sdks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert list(bridge.DESKTOP_PROVIDERS) == PROVIDERS
    assert _check(capsys) == (0, ALL_LOADED)


@pytest.mark.parametrize(
    ("blocked", "failing"),
    [
        ("anthropic", ["anthropic"]),
        ("google", ["gemini"]),
        ("openai", ["openai", "openrouter", "ollama"]),
        # Imported only when the client's chat part is first used.
        ("openai.resources.chat", ["openai", "openrouter", "ollama"]),
    ],
)
def test_a_provider_whose_sdk_cannot_be_imported_is_named_as_failed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    blocked: str,
    failing: list[str],
) -> None:
    monkeypatch.setitem(sys.modules, blocked, None)

    assert _check(capsys) == (
        1,
        {
            "loaded": [name for name in PROVIDERS if name not in failing],
            "failed": dict.fromkeys(failing, "ModuleNotFoundError"),
        },
    )


def test_only_the_type_of_an_error_is_reported_and_never_the_key(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    keys: list[str] = []

    def build(_model_id: str, api_key: str, _client: Any = None) -> Any:
        keys.append(api_key)
        raise RuntimeError(f"boom: {api_key}")

    monkeypatch.setattr(bridge.DESKTOP_PROVIDERS["anthropic"], "build", build)

    code = provider_check.run_provider_check()

    out, err = capsys.readouterr()
    assert code == 1
    assert json.loads(out)["failed"] == {"anthropic": "RuntimeError"}
    assert keys and keys[0] not in out + err
    assert "boom" not in out + err


def test_the_check_opens_no_connection(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    attempts: list[object] = []

    def refuse(*args: object, **_kwargs: object) -> None:
        attempts.append(args)
        raise OSError("no network in this test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)

    assert _check(capsys) == (0, ALL_LOADED)
    assert attempts == []


def test_the_sidecar_entry_point_answers_the_check_argument() -> None:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("LOOPPLANE_PACKAGED_SMOKE_SCENARIO", None)

    completed = subprocess.run(
        [sys.executable, str(SIDECAR / "__main__.py"), "--check-provider-sdks"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=150,
        env=env,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    [line] = completed.stdout.splitlines()
    assert json.loads(line) == ALL_LOADED

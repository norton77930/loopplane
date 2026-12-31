"""Contract tests for deterministic web-facing type artifacts."""

from __future__ import annotations

from pathlib import Path

import pytest

from loopplane.webapi.contract_types import (
    api_response_contract_fixtures,
    capability_contract_fixtures,
    contract_type_artifacts,
    session_event_contract_fixtures,
    typescript_type_artifact,
    validate_api_response_fixture,
    validate_capability_contract_fixture,
    validate_contract_artifact,
    validate_session_event_fixture,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_contract_type_artifacts_are_deterministic_and_public_safe() -> None:
    artifacts = contract_type_artifacts()

    assert artifacts == contract_type_artifacts()
    assert artifacts["version"] == "077-web-agent-controls"
    assert "sk-" not in repr(artifacts)
    assert "ghp_" not in repr(artifacts)


def test_contract_validation_catches_missing_api_field() -> None:
    artifacts = contract_type_artifacts()
    drifted = {
        **artifacts,
        "session_summary_fields": artifacts["session_summary_fields"] - {"session_id"},
    }

    with pytest.raises(ValueError, match="session_id"):
        validate_contract_artifact(drifted)


def test_contract_validation_catches_missing_event_type() -> None:
    artifacts = contract_type_artifacts()
    drifted = {
        **artifacts,
        "event_types": artifacts["event_types"] - {"run-terminated"},
    }

    with pytest.raises(ValueError, match="run-terminated"):
        validate_contract_artifact(drifted)


def test_api_response_fixture_validation_catches_missing_required_field() -> None:
    fixtures = api_response_contract_fixtures()
    drifted = dict(fixtures["session_summary"])
    drifted.pop("session_id")

    with pytest.raises(ValueError, match="session_summary.*session_id"):
        validate_api_response_fixture("session_summary", drifted)


def test_session_event_fixture_validation_catches_payload_drift() -> None:
    fixtures = session_event_contract_fixtures()
    drifted = {
        **fixtures["run_terminated"],
        "payload": {"reason": "natural-completion"},
    }

    with pytest.raises(ValueError, match="run_terminated.*turns_taken"):
        validate_session_event_fixture("run_terminated", drifted)


def test_capability_fixtures_are_backend_owned_and_validated() -> None:
    fixtures = capability_contract_fixtures()

    assert set(fixtures) == {
        "memory",
        "skill",
        "mcp",
        "context",
        "schedule",
        "model_default",
        "result",
        "settings",
    }
    for name, fixture in fixtures.items():
        validate_capability_contract_fixture(name, fixture)
    assert fixtures["memory"]["kind"] == "user"
    assert fixtures["mcp"]["status"] == "disconnected"
    assert fixtures["schedule"]["enabled"] is True
    assert fixtures["schedule"]["instruction"] == "refresh documentation notes"
    assert fixtures["model_default"]["model_id"] == "model-a"
    assert fixtures["settings"] == {
        "storage_available": True,
        "mutations_enabled": True,
        "runtime_activation_enabled": True,
        "mcp_endpoint_policy_available": True,
        "schedule_runner_available": True,
    }
    for name in ("memory", "skill", "mcp", "context", "schedule", "model_default"):
        assert {"scope", "actions", "problem", "updated_at"} <= set(fixtures[name])


def test_capability_fixture_validation_catches_missing_required_field() -> None:
    fixtures = capability_contract_fixtures()
    drifted = dict(fixtures["schedule"])
    drifted.pop("enabled")

    with pytest.raises(ValueError, match="schedule.*enabled"):
        validate_capability_contract_fixture("schedule", drifted)


def test_generated_types_match_backend_owned_artifact() -> None:
    generated = REPO_ROOT / "apps" / "web" / "src" / "api" / "generated.ts"

    assert generated.read_text(encoding="utf-8") == typescript_type_artifact()


def test_the_approval_payload_carries_the_input_a_hook_changed() -> None:
    """ADR 0024 D7: additive and nullable, like ``artifact_reference``."""
    payload = session_event_contract_fixtures()["approval_requested"]["payload"]

    assert isinstance(payload, dict)
    assert payload["effective_input"] is None
    assert (
        "effective_input?: Record<string, unknown> | null;"
        in typescript_type_artifact()
    )


def test_the_approval_events_carry_the_file_change_grant() -> None:
    """ADR 0031 D7: additive and nullable on both events."""
    fixtures = session_event_contract_fixtures()
    for name, field in (
        ("approval_requested", "session_grant_offered"),
        ("approval_resolved", "file_changes_granted"),
    ):
        payload = fixtures[name]["payload"]
        assert isinstance(payload, dict)
        assert payload[field] is None
        assert f"{field}?: boolean | null;" in typescript_type_artifact()
        validate_session_event_fixture(name, fixtures[name])


def test_the_resolution_says_what_the_approval_model_did() -> None:
    """ADR 0032 D7: a new source, and two additive nullable fields."""
    payload = session_event_contract_fixtures()["approval_resolved"]["payload"]
    artifact = typescript_type_artifact()

    assert isinstance(payload, dict)
    for field in ("call_id", "review_reason"):
        assert payload[field] is None
        assert f"  {field}?: string | null;" in artifact
    assert '"session-memory" | "disconnect" | "model";' in artifact


def test_the_ending_carries_a_nullable_cause() -> None:
    """ADR 0026 D1: additive and nullable; the field set names it."""
    payload = session_event_contract_fixtures()["run_terminated"]["payload"]

    assert isinstance(payload, dict)
    assert "cause" in payload
    assert payload["cause"] is None
    assert "cause?: string | null;" in typescript_type_artifact()


def test_the_usage_carries_the_cache_writes() -> None:
    """ADR 0033 D1: additive; a stored event from before it has no such field."""
    payload = session_event_contract_fixtures()["turn_completed"]["payload"]

    assert isinstance(payload, dict)
    usage = payload["usage"]
    assert isinstance(usage, dict)
    assert usage["cache_write_tokens"] == 0
    assert "cache_write_tokens?: number;" in typescript_type_artifact()

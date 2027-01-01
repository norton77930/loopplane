"""Boundary and cross-cutting contract tests for the web/API host (011;
NFR-001-NFR-003, NFR-006, SC-003/006).

The layer is a thin transport over the public Host Application Interface: it
composes only ``loopplane.host`` + ``loopplane.events`` (plus the FastAPI/Starlette
transport), executes no tool, never re-emits the live event bus, keeps response
bodies metadata-only, and defaults to deny.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from loopplane.webapi.models import (  # noqa: E402
    ErrorResponse,
    HistoryEntryView,
    RunResult,
    SessionSummaryView,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
WEBAPI_DIR = REPO_ROOT / "src" / "loopplane" / "webapi"

ALLOWED_PREFIXES = (
    "loopplane.events",
    "loopplane.host",
    "loopplane.webapi",
    # 065: the backend slash-command surface — a host UX layer over existing host
    # seams (not a runtime internal; it never reaches the controller/gateway/loop).
    "loopplane.commands",
    # #34: the path helper of the file stores; it imports only the standard library.
    "loopplane.long_paths",
)
# Runtime-internal / re-emit surfaces this layer must never reach.
PROHIBITED_TOKENS = (
    "RuntimeController",
    "ToolGateway",
    "Dispatcher",
    "run_loop",
    "EventEmitter",
    ".emit(",
    "loopplane.controller",
    "loopplane.gateway",
    "loopplane.dispatcher",
    "loopplane.loop",
)


def _modules() -> list[Path]:
    """Scan the package recursively so every mounted domain router is guarded."""
    return sorted(WEBAPI_DIR.rglob("*.py"))


def _label(path: Path) -> str:
    return path.relative_to(WEBAPI_DIR).as_posix()


def _parsed(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def test_webapi_imports_only_host_and_event_surfaces() -> None:
    violations: list[str] = []
    for path in _modules():
        for node in ast.walk(_parsed(path)):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            for module in modules:
                if module.startswith("loopplane") and not any(
                    module == prefix or module.startswith(prefix + ".")
                    for prefix in ALLOWED_PREFIXES
                ):
                    violations.append(f"{_label(path)}: imports {module}")
    assert not violations, "Boundary violations:\n" + "\n".join(violations)


def test_webapi_references_no_runtime_internal_or_bus() -> None:
    violations: list[str] = []
    for path in _modules():
        text = path.read_text(encoding="utf-8")
        for token in PROHIBITED_TOKENS:
            if token in text:
                violations.append(f"{_label(path)}: references {token!r}")
    assert not violations, "Runtime-internal / re-emit references:\n" + "\n".join(
        violations
    )


def _uses_of_the_shared_task_group(tree: ast.Module) -> list[int]:
    """Lines that could start work in the app's shared task group without
    ``start_contained``. An error that leaves such work ends every open
    conversation, so the group may only be stored, or handed to that helper."""

    handed_over = {
        id(node.args[0])
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "start_contained"
        and node.args
    }
    # The names the group has where it is made.
    names = {
        ast.unparse(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Attribute) and target.attr == "session_tg"
            for target in node.targets
        )
    }
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            read = node.attr == "session_tg" and isinstance(node.ctx, ast.Load)
            starts = node.attr in ("start", "start_soon")
            if (read and id(node) not in handed_over) or (
                starts and ast.unparse(node.value) in names
            ):
                lines.append(node.lineno)
        elif isinstance(node, ast.Constant) and node.value == "session_tg":
            lines.append(node.lineno)
    return lines


def test_work_in_the_shared_task_group_is_contained() -> None:
    violations = [
        f"{_label(path)}:{line}"
        for path in _modules()
        for line in _uses_of_the_shared_task_group(_parsed(path))
    ]
    assert not violations, "Started around start_contained:\n" + "\n".join(violations)


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("app.state.session_tg.start_soon(work)", True),
        ("await app.state.session_tg.start(work)", True),
        ("group = app.state.session_tg", True),
        ("helper(app.state.session_tg, work)", True),
        ("getattr(app.state, 'session_tg').start_soon(work)", True),
        ("app.state.session_tg = group\ngroup.start_soon(work)", True),
        ("app.state.session_tg = group", False),
        ("start_contained(app.state.session_tg, work)", False),
        ("other.start_soon(work)", False),
    ],
)
def test_the_shared_task_group_check_finds_a_planted_use(
    source: str, found: bool
) -> None:
    assert bool(_uses_of_the_shared_task_group(ast.parse(source))) is found


def test_webapi_response_models_are_metadata_only() -> None:
    # Response projections carry only ids / counts / public-safe reasons — never
    # a content block or tool I/O (FR-016, NFR-006, SC-003).
    assert set(HistoryEntryView.model_fields) == {"role", "block_count"}
    assert set(RunResult.model_fields) == {
        "session_id",
        "termination_reason",
        "turns_taken",
        "history",
        "consumer_failures",
    }
    assert set(SessionSummaryView.model_fields) == {
        "session_id",
        "label",
        "last_active_at",
        "created_at",
        "model",
        "starred",
        "forked_from_session_id",
        "forked_from_sequence",
        "context_id",
        "context_name",
        "context_workspace_label",
        "context_status",
        "search_snippet",
    }
    assert set(ErrorResponse.model_fields) == {"detail"}


def test_webapi_defaults_to_deny() -> None:
    # An app built with no authenticator denies a representative request.
    import tempfile

    from loopplane.webapi import create_app
    from tests.webapi_helpers import build_test_host, make_client, multi_text_model

    with tempfile.TemporaryDirectory() as tmp:
        host = build_test_host(Path(tmp), model=multi_text_model("a"), tools=())
        client = make_client(create_app(host))
        assert client.post("/v1/runs", json={"prompt": "x"}).status_code == 401

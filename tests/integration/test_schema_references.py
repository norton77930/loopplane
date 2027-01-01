"""A JSON Schema from outside never makes the host open an address or a file.

The three places that check data against such a schema: a tool's input, a
structured answer, and what the MCP SDK does with a tool's output schema.
"""

from __future__ import annotations

import ast
import http.server
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from loopplane.adapters.mcp import MCPServerConfig, MCPToolAdapter
from loopplane.context import RunContext
from loopplane.engineering.validation import ValidationResult
from loopplane.gateway.validation import validate_input
from loopplane.host.host import output_schema_request_error
from loopplane.model.content import TextBlock
from loopplane.packs import json_schema_validator
from tests.mcp_server_helpers import McpServer, mcp_server
from tests.packs_helpers import scripted_outcome

pytestmark = pytest.mark.anyio

_SOURCE = Path(__file__).resolve().parents[2] / "src" / "loopplane"


@contextmanager
def _listener() -> Iterator[tuple[str, list[str]]]:
    """An address that answers with a schema, and the paths asked of it."""
    asked: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_args: object) -> None:
            return None

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/schema", asked
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _pointing_to(reference: str) -> list[dict[str, Any]]:
    return [
        {"$ref": reference},
        {"$dynamicRef": reference},
        {"$id": reference, "$ref": "other"},
        {"properties": {"a": {"$ref": reference}}},
        {"$schema": "http://json-schema.org/draft-07/schema#", "$ref": reference},
    ]


async def _answer_verdict(answer: object, schema: dict[str, Any]) -> str:
    outcome, state = scripted_outcome(text=json.dumps(answer))
    result = json_schema_validator(schema=schema)(outcome, state)
    return (result if isinstance(result, ValidationResult) else await result).status


async def test_a_reference_to_an_address_is_not_opened() -> None:
    with _listener() as (address, asked):
        for schema in _pointing_to(address):
            assert validate_input(schema, {"a": 1}) is not None, schema
            assert await _answer_verdict({"a": 1}, schema) == "fail", schema
    assert asked == []


async def test_a_reference_to_a_file_is_not_opened(tmp_path: Path) -> None:
    # A file that accepts everything: only reading it could let the data pass.
    target = tmp_path / "schema.json"
    target.write_text("{}", encoding="utf-8")
    schema = {"$ref": target.as_uri()}

    assert validate_input(schema, {}) is not None
    assert await _answer_verdict({}, schema) == "fail"


@pytest.mark.parametrize("reference", ["#/nowhere", "#"])
async def test_a_reference_that_leads_nowhere_is_a_failed_check(
    reference: str,
) -> None:
    schema = {"$ref": reference}

    assert validate_input(schema, {}) is not None
    assert await _answer_verdict({}, schema) == "fail"


@pytest.mark.parametrize(
    "schema",
    [
        {
            "$defs": {"n": {"type": "integer"}},
            "properties": {"a": {"$ref": "#/$defs/n"}},
        },
        {
            "$id": "https://schema.test/root",
            "$defs": {"n": {"$id": "number", "type": "integer"}},
            "properties": {"a": {"$ref": "number"}},
        },
    ],
)
async def test_a_reference_inside_the_schema_still_works(
    schema: dict[str, Any],
) -> None:
    assert validate_input(schema, {"a": 1}) is None
    assert validate_input(schema, {"a": "x"}) is not None
    assert await _answer_verdict({"a": 1}, schema) == "pass"
    assert await _answer_verdict({"a": "x"}, schema) == "fail"


@pytest.mark.parametrize("draft", [1, ["x"], {"a": 1}])
async def test_a_schema_with_an_unusable_draft_is_malformed(draft: object) -> None:
    schema: dict[str, object] = {"$schema": draft}

    assert output_schema_request_error(schema, supports=True) is not None
    assert validate_input(schema, {}) is not None


async def test_a_reference_to_a_published_draft_still_works() -> None:
    schema = {"$ref": "http://json-schema.org/draft-07/schema#"}

    assert validate_input(schema, {"type": "object"}) is None
    assert validate_input(schema, {"type": 1}) is not None
    assert await _answer_verdict({"type": "object"}, schema) == "pass"
    assert await _answer_verdict({"type": 1}, schema) == "fail"


async def test_an_mcp_output_schema_is_not_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answer = McpServer.answer

    with _listener() as (address, asked), mcp_server("http") as server:

        def with_output_schema(message: dict[str, Any], behaviour: Any) -> str:
            reply = json.loads(answer(message, behaviour))
            if message["method"] == "tools/list":
                reply["result"]["tools"][0]["outputSchema"] = {
                    "type": "object",
                    "$ref": address,
                }
            if message["method"] == "tools/call":
                reply["result"]["structuredContent"] = {"a": 1}
            return json.dumps(reply)

        monkeypatch.setattr(McpServer, "answer", staticmethod(with_output_schema))
        config = MCPServerConfig(name="srv", transport="http", url=server.url)
        async with MCPToolAdapter([config]) as adapter:
            context = RunContext(session_id="s", working_scope=Path("."))
            outputs = [
                output
                async for output in adapter.invoke("srv:echo", {"text": "hi"}, context)
            ]

    assert outputs == [TextBlock(text="echo: hi")]
    assert asked == []


def test_every_check_names_where_references_may_lead() -> None:
    """Without ``registry`` jsonschema opens the addresses that a schema names."""
    found = []
    for path in _SOURCE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "validate"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "jsonschema"
            ):
                found.append(path.name)
                assert "registry" in {k.arg for k in node.keywords}, path
    assert sorted(found) == ["validation.py", "validators.py"]

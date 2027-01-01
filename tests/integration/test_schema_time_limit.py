"""A JSON Schema from outside cannot hold up the host for long."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from contextlib import suppress
from typing import Any

import pytest

from loopplane import schema_check
from loopplane.engineering.validation import ValidationResult
from loopplane.gateway.validation import validate_input
from loopplane.host.host import PATTERN_UNSUPPORTED, output_schema_request_error
from loopplane.packs import json_schema_validator
from tests.packs_helpers import scripted_outcome

_DRAFT_4 = "http://json-schema.org/draft-04/schema#"
_DRAFT_7 = "http://json-schema.org/draft-07/schema#"
_DRAFT_2019 = "https://json-schema.org/draft/2019-09/schema"
_DRAFT_2020 = "https://json-schema.org/draft/2020-12/schema"
_BACKTRACKS = "^(a+)+$"
_LONG = "a" * 40 + "!"


def _doubling(
    keyword: str, levels: int = 40, last: object = True, **root: Any
) -> dict[str, Any]:
    """Each level refers twice to the next: 2**levels steps."""
    steps: dict[str, Any] = {
        f"d{i}": {keyword: [{"$ref": f"#/$defs/d{i + 1}"}] * 2} for i in range(levels)
    }
    return {
        **root,
        "$defs": {**steps, f"d{levels}": last},
        "allOf": [{"$ref": "#/$defs/d0"}],
    }


def _own_draft_inside() -> dict[str, Any]:
    """A part that names its own draft must not lose the limits."""
    schema = _doubling("allOf")
    schema["$defs"]["d0"]["$schema"] = _DRAFT_7
    return schema


def _doubling_dependents() -> dict[str, Any]:
    steps: dict[str, Any] = {
        f"d{i}": {
            "dependentSchemas": {
                name: {"$ref": f"#/$defs/d{i + 1}"} for name in ("a", "b")
            }
        }
        for i in range(40)
    }
    return {
        "$defs": {**steps, "d40": {}},
        "$ref": "#/$defs/d0",
        "unevaluatedProperties": False,
    }


_OBJECTS = [{"a": i} for i in range(20_000)]
_NAMES = {f"k{i}": 1 for i in range(20_000)}

_SLOW: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "pattern": ({"properties": {"q": {"pattern": _BACKTRACKS}}}, {"q": _LONG}),
    "pattern-properties": ({"patternProperties": {_BACKTRACKS: {}}}, {_LONG: 1}),
    "additional-properties": (
        {"patternProperties": {_BACKTRACKS: {}}, "additionalProperties": False},
        {_LONG: 1},
    ),
    "unevaluated-properties": (
        {"patternProperties": {_BACKTRACKS: {}}, "unevaluatedProperties": False},
        {_LONG: 1},
    ),
    "unevaluated-properties-2019": (
        {
            "$schema": _DRAFT_2019,
            "patternProperties": {_BACKTRACKS: {}},
            "unevaluatedProperties": False,
        },
        {_LONG: 1},
    ),
    "references-all-of": (_doubling("allOf"), {}),
    "references-any-of": (_doubling("anyOf", last={"required": ["x"]}), {}),
    "references-draft-7": (_doubling("allOf", **{"$schema": _DRAFT_7}), {}),
    "references-own-draft-inside": (_own_draft_inside(), {}),
    "references-dependents": (_doubling_dependents(), {"a": 1, "b": 1}),
    "unique-items": (
        {"properties": {"q": {"uniqueItems": True}}},
        {"q": _OBJECTS},
    ),
    "unique-items-same-hash": (
        {"properties": {"q": {"uniqueItems": True}}},
        {"q": [i * (2**61 - 1) for i in range(1, 30_000)]},
    ),
    "enum": (
        {"properties": {"q": {"items": {"enum": list(range(20_000))}}}},
        {"q": [19_999] * 5_000},
    ),
    "many-names": (
        {"allOf": [{"additionalProperties": True}], "unevaluatedProperties": False},
        _NAMES,
    ),
    "many-items": (
        {"properties": {"q": {"allOf": [{"items": True}], "unevaluatedItems": False}}},
        {"q": [1] * 40_000},
    ),
    "slow-for-the-new-engine": (
        {"properties": {"q": {"pattern": "^[01]*1[01]{9000}2"}}},
        {"q": "01" * 500_000},
    ),
    "spaces-in-a-count": (
        {"properties": {"q": {"pattern": "^[01]*1[01]{ 9000 }2"}}},
        {"q": "01" * 200_000},
    ),
    "verbose-pattern": (
        {"properties": {"q": {"pattern": "(?x)^[01]*1[01]{9 0 0 0 }2"}}},
        {"q": "01" * 200_000},
    ),
    "written-out": (
        {"properties": {"q": {"pattern": "^.*1" + "." * 1_900 + "2"}}},
        {"q": "01" * 500_000},
    ),
    "many-pattern-properties": (
        {"default": [{"patternProperties": {}} for _ in range(30_000)]},
        {},
    ),
    "pattern-of-spaces": (
        {"properties": {"q": {"pattern": "[{" + " " * 4_000 + "]"}}},
        {"q": "a"},
    ),
    "long-pattern": (
        {"properties": {"q": {"pattern": r"(?i)" + r"\pL" * 100_000}}},
        {"q": "a"},
    ),
    "schema-itself": ({"$schema": _DRAFT_4, "enum": _OBJECTS}, {}),
}

# A check that never ends cannot be stopped from inside Python: ``re`` holds the
# interpreter. So they run in a process of their own, with a shorter limit.
_PROGRAM = """
import json, sys, time
from loopplane import schema_check
from loopplane.gateway.validation import validate_input
from loopplane.host.host import output_schema_request_error
from loopplane.packs import json_schema_validator
from tests.packs_helpers import scripted_outcome
schema_check.CHECK_SECONDS = 0.1
validate_input({}, {})
for name, (schema, data) in json.load(sys.stdin).items():
    outcome, state = scripted_outcome(text=json.dumps(data))
    took = []
    for work in (
        lambda: validate_input(schema, data),
        lambda: json_schema_validator(schema=schema)(outcome, state),
        lambda: output_schema_request_error(schema, supports=True),
    ):
        start = time.thread_time()
        work()
        took.append(time.thread_time() - start)
    print(json.dumps([name, max(took)]), flush=True)
"""


def test_a_slow_schema_ends_soon() -> None:
    # After a timeout the message shows the last case that did end.
    done = subprocess.run(
        [sys.executable, "-c", _PROGRAM],
        input=json.dumps(_SLOW),
        capture_output=True,
        text=True,
        timeout=50,
        check=True,
    )
    took = dict(json.loads(line) for line in done.stdout.splitlines())
    assert took.keys() == _SLOW.keys()
    assert {name: s for name, s in took.items() if s > 2} == {}


def _verdict(schema: dict[str, Any], answer: object) -> ValidationResult:
    outcome, state = scripted_outcome(text=json.dumps(answer))
    result = json_schema_validator(schema=schema)(outcome, state)
    assert isinstance(result, ValidationResult)
    return result


@pytest.mark.parametrize(
    ("schema", "data"),
    [
        (
            {"allOf": [{"additionalProperties": True}], "unevaluatedProperties": False},
            {f"k{i}": 1 for i in range(35_000)},
        ),
        (
            {"allOf": [{"items": True}], "unevaluatedItems": False},
            [1] * 30_000,
        ),
    ],
    ids=["names", "items"],
)
def test_one_long_keyword_ends_soon(schema: dict[str, Any], data: object) -> None:
    """jsonschema searches a list for every name or item, in a single call."""
    start = time.thread_time()
    with suppress(schema_check.SchemaUnusableError):
        schema_check.check_data(data, schema)
    assert time.thread_time() - start < 2.5


def test_the_limit_is_the_reason_given(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(schema_check, "CHECK_SECONDS", 0.1)
    schema = _doubling("allOf")

    problem = validate_input(schema, {})
    assert problem is not None and "takes too long" in problem
    result = _verdict(schema, {})
    assert result.status == "fail" and "takes too long" in str(result.reason)


def test_a_large_honest_answer_still_passes() -> None:
    row = {"type": "object", "additionalProperties": False, "required": ["a", "b"]}
    row["properties"] = {
        "a": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
        "b": {"enum": ["x", "y"]},
    }
    schema = {"type": "array", "uniqueItems": False, "items": row}

    start = time.thread_time()
    assert _verdict(schema, [{"a": "2027-01-01", "b": "x"}] * 2_000).status == "pass"
    assert time.thread_time() - start < 1
    assert _verdict(schema, [{"a": "2027-01-1", "b": "x"}]).status == "fail"


@pytest.mark.parametrize("draft", [_DRAFT_4, _DRAFT_7, _DRAFT_2019, _DRAFT_2020])
def test_rules_keep_their_meaning(draft: str) -> None:
    def ok(rule: dict[str, Any], value: object) -> bool:
        return validate_input({"$schema": draft, **rule}, {"q": value}) is None

    def prop(rule: dict[str, Any]) -> dict[str, Any]:
        return {"properties": {"q": rule}}

    assert ok(prop({"pattern": "b"}), "abc")
    assert not ok(prop({"pattern": "^b"}), "abc")
    assert ok(prop({"pattern": "^b"}), 5)
    unique = prop({"uniqueItems": True})
    assert ok(unique, [1, True, "1", [1], [True], {"a": 1}, {"a": True}, 0, False])
    for twice in ([1, 1.0], [{"a": 1, "b": 2}, {"b": 2, "a": 1.0}], [[1], [1]]):
        assert not ok(unique, twice)
    assert ok(prop({"uniqueItems": False}), [1, 1])
    closed = prop(
        {
            "properties": {"a": {}},
            "patternProperties": {"^x-": {"type": "integer"}},
            "additionalProperties": False,
        }
    )
    assert ok(closed, {"a": 1, "x-b": 2})
    assert not ok(closed, {"x-b": "2"})
    assert not ok(closed, {"b": 2})
    others = prop(
        {"patternProperties": {"^x-": {}}, "additionalProperties": {"type": "string"}}
    )
    assert ok(others, {"x-b": 1, "b": "2"})
    assert not ok(others, {"b": 2})


@pytest.mark.parametrize("draft", [_DRAFT_2019, _DRAFT_2020])
def test_unevaluated_rules_keep_their_meaning(draft: str) -> None:
    def ok(rule: dict[str, Any], value: object) -> bool:
        schema = {"$schema": draft, "properties": {"q": rule}}
        return validate_input(schema, {"q": value}) is None

    names = {"allOf": [{"properties": {"a": {}}}], "unevaluatedProperties": False}
    assert ok(names, {"a": 1})
    assert not ok(names, {"a": 1, "b": 1})
    items = {"allOf": [{"items": {"type": "integer"}}], "unevaluatedItems": False}
    assert ok(items, [1, 2])
    assert not ok({"unevaluatedItems": False}, [1])


@pytest.mark.parametrize("pattern", ["^(?!x).*$", r"^(a)\1$", "("])
def test_an_unsupported_pattern(pattern: str) -> None:
    schema = {"properties": {"q": {"type": "string", "pattern": pattern}}}

    assert output_schema_request_error(schema, supports=True) == PATTERN_UNSUPPORTED
    assert "not supported" in str(_verdict(schema, {"q": "aa"}).reason)
    # The tool checks its own input, so only that one rule is skipped.
    assert validate_input(schema, {"q": "aa"}) is None
    assert validate_input(schema, {"q": 1}) is not None


@pytest.mark.parametrize(
    "rule",
    [
        {"items": {"pattern": "(?!x)"}},
        {"patternProperties": {"(?!x)": {}}},
    ],
)
def test_an_older_draft_names_the_pattern_too(rule: dict[str, Any]) -> None:
    schema = {"$schema": _DRAFT_4, **rule}

    assert output_schema_request_error(schema, supports=True) == PATTERN_UNSUPPORTED


def test_unevaluated_items_do_not_concern_an_object() -> None:
    schema = {
        "unevaluatedItems": False,
        "patternProperties": {"^x": {"type": "integer"}},
    }

    assert _verdict(schema, {"x": 1}).status == "pass"
    assert _verdict(schema, {"x": "1"}).status == "fail"


def test_keywords_beside_a_reference_are_ignored_in_draft_7() -> None:
    schema = {
        "$schema": _DRAFT_7,
        "definitions": {"t": {"type": "string"}},
        "properties": {"q": {"$ref": "#/definitions/t", "maxLength": 1}},
    }

    assert validate_input(schema, {"q": "abc"}) is None


@pytest.mark.parametrize(
    "extra",
    [
        {"unevaluatedProperties": {}, "patternProperties": {"^x": {}}},
        {"oneOf": [{"required": ["n"]}, {"required": ["m"]}]},
    ],
)
def test_other_rules_still_count_beside_a_skipped_one(extra: dict[str, Any]) -> None:
    schema = {
        "properties": {"n": {"type": "integer"}, "q": {"pattern": "^(?!x)"}},
        "not": {"required": ["z"]},
        **extra,
    }

    assert validate_input(schema, {"n": 1, "q": "a"}) is None
    assert validate_input(schema, {"n": "text", "q": "a"}) is not None


def test_an_if_beside_unevaluated_names_refuses_no_input() -> None:
    rule = {
        "if": {"properties": {"a": {"pattern": "^(?!x)"}}},
        "else": {"properties": {"a": {}, "b": {}}},
        "unevaluatedProperties": False,
    }

    value = {"a": "x", "b": 1}
    assert validate_input({"properties": {"q": rule}}, {"q": value}) is None


def test_many_records_with_many_patterns() -> None:
    row = {f"f{i}": {"pattern": f"^[a-z]{{1,{i + 1}}}$"} for i in range(50)}
    schema = {"items": {"properties": row}}

    answer = [{name: "a" for name in row}] * 100
    assert _verdict(schema, answer).status == "pass"


def test_ordinary_patterns_work_on_long_text() -> None:
    def ok(pattern: str, text: str) -> bool:
        schema = {"properties": {"q": {"pattern": pattern}}}
        return validate_input(schema, {"q": text}) is None

    assert ok("^[A-Za-z0-9+/=]*$", "QUJD" * 250_000)
    assert ok(r"^[\s\S]{1,10000}$", "a" * 10_000)
    assert ok(r"^(\d{4}-\d{2}-\d{2}[,]?){1,100}$", "2027-01-01," * 100)


def test_patterns_with_unevaluated_names_are_refused_before_the_run() -> None:
    schema = {"patternProperties": {"^x": {}}, "unevaluatedProperties": False}

    assert output_schema_request_error(schema, supports=True) == PATTERN_UNSUPPORTED
    assert _verdict(schema, {"x": 1}).status == "fail"


@pytest.mark.parametrize(
    "rule",
    [
        {"not": {"pattern": "^(?!x)"}},
        {"pattern": "^(?!y)", "not": {"pattern": "^(?!x)"}},
        {"patternProperties": {"^(?!x)": {"type": "integer"}}},
        {"patternProperties": {"^(?!x)": {}}, "additionalProperties": False},
        {"patternProperties": {"^(?!x)": {}}, "unevaluatedProperties": False},
    ],
)
def test_an_unsupported_pattern_refuses_no_input(rule: dict[str, Any]) -> None:
    value = "x" if "not" in rule else {"xa": "text"}
    if rule.get("additionalProperties") is False:
        value = {"a": "text"}

    assert validate_input({"properties": {"q": rule}}, {"q": value}) is None

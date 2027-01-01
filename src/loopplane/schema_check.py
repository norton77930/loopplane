"""Checks against a JSON Schema from outside, in a limited time.

An MCP server or the caller of a run writes the schema, and the check runs on the
event loop. jsonschema alone lets a small schema take hours: a chain of references
that doubles at every step, or a pattern that Python's ``re`` backtracks over. So
every check here ends after ``CHECK_SECONDS`` of work, patterns run on the engine
of Pydantic, whose time does not explode, and a reference may lead only to a place
in the schema or to a published JSON Schema draft.

No other module may use jsonschema.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any

import jsonschema
from jsonschema.validators import SPECIFICATIONS
from pydantic import StringConstraints, TypeAdapter, ValidationError
from pydantic_core import SchemaError as PatternError

# Processor time of this thread, so a busy machine does not refuse a good schema.
CHECK_SECONDS = 1.0

# The most work for one pattern on one text: the size of the pattern with its
# counted repeats, times the length of the text. It is about a second or two.
_MATCH_WORK = 2_000_000_000


class SchemaMismatchError(Exception):
    """The data does not match the schema."""


class SchemaInvalidError(Exception):
    """The schema is not a valid JSON Schema."""


class SchemaUnusableError(Exception):
    """The schema cannot be used for a check; the text says why."""


class PatternUnsupportedError(SchemaUnusableError):
    """The schema uses patterns in a way that the engine cannot serve."""


_TOO_MUCH_WORK = "checking against the schema takes too long"
# What an application may show; the reason is the same wherever it comes up.
PATTERN_UNSUPPORTED = (
    "the schema uses patterns in a way that is not supported "
    "(no look-around or back-references, and no patternProperties together with "
    "unevaluatedProperties)"
)


@dataclass
class _Check:
    """One check while it runs."""

    schema: object
    deadline: float
    # What a pattern that cannot be read counts as; ``None`` ends the check.
    unreadable_matches: bool | None = None
    met_unreadable: bool = False
    _has_pattern_properties: bool | None = None

    def go_on(self) -> None:
        if time.thread_time() > self.deadline:
            raise SchemaUnusableError(_TOO_MUCH_WORK)

    def unreadable(self) -> bool:
        if self.unreadable_matches is None:
            raise PatternUnsupportedError(PATTERN_UNSUPPORTED)
        self.met_unreadable = True
        return self.unreadable_matches

    def has_pattern_properties(self) -> bool:
        if self._has_pattern_properties is None:
            self._has_pattern_properties = _names(self.schema, "patternProperties")
        return self._has_pattern_properties


_current: ContextVar[_Check] = ContextVar("schema_check")


def _names(schema: object, keyword: str) -> bool:
    waiting = [schema]
    while waiting:
        part = waiting.pop()
        if isinstance(part, dict):
            if keyword in part:
                return True
            waiting.extend(part.values())
        elif isinstance(part, list):
            waiting.extend(part)
    return False


@lru_cache(maxsize=256)
def _engine(pattern: str) -> TypeAdapter[str] | None:
    """``pattern`` ready for use, or ``None`` when the engine cannot read it."""
    try:
        return TypeAdapter(Annotated[str, StringConstraints(pattern=pattern)])
    except PatternError:
        return None


_COUNT = re.compile(r"\{(\d+)(?:,(\d*))?\}")
# A count that repeats something already repeated, or a group: the counts multiply.
_COUNT_OF_MANY = re.compile(r"[)}?*+\s]\{")


@lru_cache(maxsize=256)
def _pattern_size(pattern: str) -> int:
    counts = [max(int(a), int(b or 0), 1) for a, b in _COUNT.findall(pattern)]
    size = len(pattern)
    if _COUNT_OF_MANY.search(pattern):
        for count in counts:
            size *= count
        return size
    return size * max(counts, default=1)


def _found(pattern: str, text: str) -> bool:
    check = _current.get()
    check.go_on()
    engine = _engine(pattern)
    if engine is None:
        return check.unreadable()
    if _pattern_size(pattern) * len(text) > _MATCH_WORK:
        raise SchemaUnusableError(_TOO_MUCH_WORK)
    try:
        engine.validate_python(text)
    except ValidationError:
        return False
    return True


def _pattern(
    validator: Any, pattern: str, instance: object, _schema: object
) -> Iterator[jsonschema.ValidationError]:
    if isinstance(instance, str) and not _found(pattern, instance):
        yield jsonschema.ValidationError(f"{instance!r} does not match {pattern!r}")


def _pattern_properties(
    validator: Any, patterns: dict[str, Any], instance: object, _schema: object
) -> Iterator[jsonschema.ValidationError]:
    if not isinstance(instance, dict):
        return
    for pattern, subschema in patterns.items():
        for name, value in instance.items():
            if _found(pattern, name):
                yield from validator.descend(
                    value, subschema, path=name, schema_path=pattern
                )


_Keyword = Callable[[Any, Any, Any, Any], Iterable[jsonschema.ValidationError] | None]


def _additional_properties(original: _Keyword) -> _Keyword:
    """The names that a pattern covers become declared names, so that jsonschema
    has no pattern to run."""

    def check(validator: Any, value: Any, instance: Any, schema: Any) -> Any:
        patterns = schema.get("patternProperties")
        if patterns and isinstance(instance, dict):
            covered = {
                name: True
                for name in instance
                if any(_found(pattern, name) for pattern in patterns)
            }
            schema = {"properties": {**schema.get("properties", {}), **covered}}
        return original(validator, value, instance, schema)

    return check


def _identity(value: object) -> object:
    """Equal for two values that are equal in JSON: 1 is 1.0, but not true."""
    if isinstance(value, dict):
        return dict, frozenset((name, _identity(v)) for name, v in value.items())
    if isinstance(value, list):
        return list, tuple(_identity(v) for v in value)
    if isinstance(value, bool):
        return bool, value
    return value


def _unique_items(
    _validator: Any, unique: object, instance: object, _schema: object
) -> Iterator[jsonschema.ValidationError]:
    if not unique or not isinstance(instance, list):
        return
    check = _current.get()
    seen = set()
    for item in instance:
        check.go_on()
        identity = _identity(item)
        if identity in seen:
            yield jsonschema.ValidationError(f"{instance!r} has non-unique elements")
            return
        seen.add(identity)


class _WatchedDict(dict[str, Any]):
    def __iter__(self) -> Iterator[str]:
        for name in super().__iter__():
            _current.get().go_on()
            yield name


class _WatchedList(list[Any]):
    def __iter__(self) -> Iterator[Any]:
        for item in super().__iter__():
            _current.get().go_on()
            yield item


def _unevaluated(original: _Keyword) -> _Keyword:
    """jsonschema searches a list for every item, inside one call."""

    def check(validator: Any, value: Any, instance: Any, schema: Any) -> Any:
        if isinstance(instance, dict):
            if _current.get().has_pattern_properties():
                # jsonschema would run the patterns itself, and with ``re``.
                _current.get().unreadable()
                return None
            instance = _WatchedDict(instance)
        elif isinstance(instance, list):
            instance = _WatchedList(instance)
        return original(validator, value, instance, schema)

    return check


def _timed(original: _Keyword) -> _Keyword:
    def check(validator: Any, value: Any, instance: Any, schema: Any) -> Any:
        _current.get().go_on()
        return original(validator, value, instance, schema)

    return check


_BOUNDED: dict[Any, Any] = {}


def _bounded(draft: Any) -> Any:
    """The validator class of a JSON Schema draft, with the limits added."""
    if draft in _BOUNDED:
        return _BOUNDED[draft]
    keywords = dict(draft.VALIDATORS)
    own: dict[str, _Keyword] = {
        "pattern": _pattern,
        "patternProperties": _pattern_properties,
        "uniqueItems": _unique_items,
    }
    keywords.update({name: own[name] for name in own if name in keywords})
    for name, wrap in (
        ("additionalProperties", _additional_properties),
        ("unevaluatedItems", _unevaluated),
        ("unevaluatedProperties", _unevaluated),
    ):
        if name in keywords:
            keywords[name] = wrap(keywords[name])
    bounded = jsonschema.validators.extend(
        draft, {name: _timed(check) for name, check in keywords.items()}
    )

    def evolve(self: Any, **changes: Any) -> Any:
        # jsonschema's own takes a part with a "$schema" back to the class
        # without the limits.
        _current.get().go_on()
        schema = changes.setdefault("schema", self.schema)
        target = jsonschema.validators.validator_for(schema, default=type(self))
        if target is not type(self):
            target = _bounded(target)
        for field in type(self).__attrs_attrs__:
            if field.init:
                changes.setdefault(field.alias, getattr(self, field.name))
        return target(**changes)

    bounded.evolve = evolve
    _BOUNDED[draft] = bounded
    return bounded


def _readable(pattern: object) -> bool:
    return not isinstance(pattern, str) or _engine(pattern) is not None


_READABLE_PATTERNS = jsonschema.FormatChecker(formats=())
_READABLE_PATTERNS.checks("regex")(_readable)


def _validator_for(schema: object, *, patterns_must_be_readable: bool) -> Any:
    """A validator for ``schema``, once the schema itself is found valid."""
    draft = jsonschema.validators.validator_for(
        schema, default=jsonschema.validators.Draft202012Validator
    )
    of_schemas = _bounded(
        jsonschema.validators.validator_for(draft.META_SCHEMA, default=draft)
    )(
        draft.META_SCHEMA,
        registry=SPECIFICATIONS,
        format_checker=_READABLE_PATTERNS if patterns_must_be_readable else None,
    )
    for error in of_schemas.iter_errors(schema):
        if error.validator == "format":
            raise PatternUnsupportedError(PATTERN_UNSUPPORTED)
        raise SchemaInvalidError(error.message)
    if (
        patterns_must_be_readable
        and _names(schema, "unevaluatedProperties")
        and _current.get().has_pattern_properties()
    ):
        raise PatternUnsupportedError(PATTERN_UNSUPPORTED)
    return _bounded(draft)(schema, registry=SPECIFICATIONS)


def _run(check: _Check, work: Callable[[], str | None]) -> str | None:
    token = _current.set(check)
    try:
        return work()
    except (SchemaInvalidError, SchemaUnusableError):
        raise
    except Exception as exc:
        # Most often a reference that leads nowhere, or in a circle.
        raise SchemaUnusableError("the schema cannot be used") from exc
    finally:
        _current.reset(token)


def check_schema(schema: object) -> None:
    """Raise unless ``schema`` is a valid JSON Schema with readable patterns."""

    def work() -> None:
        _validator_for(schema, patterns_must_be_readable=True)

    _run(_Check(schema, time.thread_time() + CHECK_SECONDS), work)


def check_data(
    data: object, schema: object, *, allow_unsupported_patterns: bool = False
) -> None:
    """Raise ``SchemaMismatchError`` unless ``data`` matches ``schema``, and
    another error of this module when the schema cannot tell.

    ``allow_unsupported_patterns`` is for a schema whose owner checks the data
    again. Data is then refused only if it fails both when such a pattern counts
    as a match and when it does not.
    """
    deadline = time.thread_time() + CHECK_SECONDS

    def work() -> str | None:
        validator = _validator_for(
            schema, patterns_must_be_readable=not allow_unsupported_patterns
        )
        error = jsonschema.exceptions.best_match(validator.iter_errors(data))
        return None if error is None else str(error.message)

    first = _Check(schema, deadline, True if allow_unsupported_patterns else None)
    problem = _run(first, work)
    if problem is not None and first.met_unreadable:
        problem = _run(_Check(schema, deadline, False), work)
    if problem is not None:
        raise SchemaMismatchError(problem)

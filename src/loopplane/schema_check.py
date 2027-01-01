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
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Annotated, Any

import jsonschema
from jsonschema.validators import SPECIFICATIONS
from pydantic import StringConstraints, TypeAdapter, ValidationError
from pydantic_core import SchemaError as PatternError

# Processor time of this thread, so a busy machine does not refuse a good schema.
CHECK_SECONDS = 1.0

# The most work for one pattern on one text: the size of the pattern with its
# counted repeats, times the bytes of the text. It is a few seconds at most.
_MATCH_WORK = 150_000_000

# Reading a pattern takes time and memory too, up to 0.3 s for one this long.
_LONGEST_PATTERN = 4096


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
    "(no look-around or back-references, at most 4096 characters, and no "
    "patternProperties together with unevaluatedProperties)"
)


@dataclass
class _Check:
    """One check while it runs."""

    schema: object
    deadline: float
    # Whether a pattern that cannot be read is skipped or ends the check.
    skip_unreadable: bool = False
    # Inside a rule where a part that matches can make the whole fail.
    turned_round: int = 0
    # A rule was skipped there, so a failure may come from skipping it.
    unsure: bool = False
    _known: dict[str, bool] = field(default_factory=dict)

    def go_on(self) -> None:
        if time.thread_time() > self.deadline:
            raise SchemaUnusableError(_TOO_MUCH_WORK)

    def skip(self) -> None:
        """Leave out a rule whose pattern cannot be read."""
        if not self.skip_unreadable:
            raise PatternUnsupportedError(PATTERN_UNSUPPORTED)
        if self.turned_round:
            self.unsure = True

    def names(self, keyword: str) -> bool:
        """Whether the schema has ``keyword`` anywhere."""
        if keyword not in self._known:
            self._known[keyword] = any(True for _ in _values(self.schema, keyword))
        return self._known[keyword]


_current: ContextVar[_Check] = ContextVar("schema_check")


def _values(schema: object, keyword: str) -> Iterator[object]:
    """What stands under ``keyword``, anywhere in the schema."""
    waiting = [schema]
    while waiting:
        part = waiting.pop()
        if isinstance(part, dict):
            if keyword in part:
                yield part[keyword]
            waiting.extend(part.values())
        elif isinstance(part, list):
            waiting.extend(part)


# In this mode a pattern may have spaces and comments, also inside a count.
_VERBOSE = re.compile(r"(?<!\\)(?:\\\\)*\(\?[A-Za-z]*x")


# One engine can take megabytes, so only a few are kept.
@lru_cache(maxsize=64)
def _engine(pattern: str) -> TypeAdapter[str] | None:
    """``pattern`` ready for use, or ``None`` when it is not supported."""
    if len(pattern) > _LONGEST_PATTERN or _VERBOSE.search(pattern):
        return None
    try:
        return TypeAdapter(Annotated[str, StringConstraints(pattern=pattern)])
    except PatternError:
        return None


# The engine allows spaces here.
_COUNT = re.compile(r"(.?)\{\s*(?:([0-9]+)\s*)?(?:,\s*(?:([0-9]+)\s*)?)?\}", re.DOTALL)


@lru_cache(maxsize=256)
def _pattern_size(pattern: str) -> int:
    """At least how many places of the pattern can be active at once."""
    size, times = len(pattern), 1
    for before, least, most in _COUNT.findall(pattern):
        count = max(int(least or 0), int(most or 0), 1)
        if before and before not in ")}?*+" and not before.isspace():
            size += count
        else:
            # It repeats a group, or something that is repeated already.
            times *= count
    return size * times


def _found(pattern: str, text: str) -> bool:
    check = _current.get()
    check.go_on()
    engine = _engine(pattern)
    if engine is None:
        check.skip()
        return True
    if _pattern_size(pattern) * len(text.encode(errors="replace")) > _MATCH_WORK:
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
        _current.get().go_on()
        if _engine(pattern) is None:
            _current.get().skip()
            continue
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


def _unevaluated_items(original: _Keyword) -> _Keyword:
    """jsonschema searches a list for every item, inside one call."""

    def check(validator: Any, value: Any, instance: Any, schema: Any) -> Any:
        if isinstance(instance, list):
            instance = _WatchedList(instance)
        return original(validator, value, instance, schema)

    return check


def _unevaluated_properties(original: _Keyword) -> _Keyword:
    def check(validator: Any, value: Any, instance: Any, schema: Any) -> Any:
        if isinstance(instance, dict):
            if _current.get().names("patternProperties"):
                # jsonschema would run the patterns itself, and with ``re``.
                _current.get().skip()
                return None
            instance = _WatchedDict(instance)
        return original(validator, value, instance, schema)

    return check


def _turning_round(name: str, original: _Keyword) -> _Keyword:
    def check(validator: Any, value: Any, instance: Any, schema: Any) -> Any:
        if name == "contains" and "maxContains" not in schema:
            return original(validator, value, instance, schema)
        current = _current.get()
        current.turned_round += 1
        try:
            return list(original(validator, value, instance, schema) or ())
        finally:
            current.turned_round -= 1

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
    # To find what is evaluated, jsonschema also asks whether an "if" matches.
    for name in (
        *("not", "if", "oneOf", "contains", "disallow"),
        *("unevaluatedItems", "unevaluatedProperties"),
    ):
        if name in keywords:
            keywords[name] = _turning_round(name, keywords[name])
    for name, wrap in (
        ("additionalProperties", _additional_properties),
        ("unevaluatedItems", _unevaluated_items),
        ("unevaluatedProperties", _unevaluated_properties),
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
        for attribute in type(self).__attrs_attrs__:
            if attribute.init:
                changes.setdefault(attribute.alias, getattr(self, attribute.name))
        return target(**changes)

    bounded.evolve = evolve
    _BOUNDED[draft] = bounded
    return bounded


def _readable(pattern: object) -> bool:
    return not isinstance(pattern, str) or _engine(pattern) is not None


_READABLE_PATTERNS = jsonschema.FormatChecker(formats=())
_READABLE_PATTERNS.checks("regex")(_readable)


def _is_about_a_pattern(error: jsonschema.ValidationError) -> bool:
    return error.validator == "format" or any(
        _is_about_a_pattern(inner) for inner in error.context or ()
    )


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
        if _is_about_a_pattern(error):
            raise PatternUnsupportedError(PATTERN_UNSUPPORTED)
        raise SchemaInvalidError(error.message)
    if patterns_must_be_readable:
        for patterns in _values(schema, "patternProperties"):
            _current.get().go_on()
            # Older drafts do not ask that these are patterns.
            for pattern in patterns if isinstance(patterns, dict) else ():
                _current.get().go_on()
                if not _readable(pattern):
                    raise PatternUnsupportedError(PATTERN_UNSUPPORTED)
            if _current.get().names("unevaluatedProperties"):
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
    again: a rule with such a pattern is skipped. Where leaving it out could be
    what makes the data fail, the data passes.
    """

    def work() -> str | None:
        validator = _validator_for(
            schema, patterns_must_be_readable=not allow_unsupported_patterns
        )
        error = jsonschema.exceptions.best_match(validator.iter_errors(data))
        return None if error is None else str(error.message)

    check = _Check(
        schema, time.thread_time() + CHECK_SECONDS, allow_unsupported_patterns
    )
    problem = _run(check, work)
    if problem is not None and not check.unsure:
        raise SchemaMismatchError(problem)

"""Regular expressions from outside, matched in a limited time.

The search runs on the event loop, and Python's ``re`` can take hours to
backtrack over one short line. So patterns run on the engine of Pydantic (Rust
``regex``), whose time grows with the size of the pattern times the length of the
text and no faster.

The engine refuses some common patterns and reads others differently, so it never
sees a pattern as written: ``compile_pattern`` reads it with Python's own parser
and writes every part in the engine's syntax. A part that is not known here is
refused, so nothing changes its meaning without a word.

``schema_check`` uses the same engine. It takes a pattern as written, and counts
its size from the text against a limit of its own.

Where ``matches`` can still differ from ``re.search``:

* Without the ASCII flag, ``\\b`` and ``\\B`` take the engine's word characters,
  which also have combining marks, joiners and connectors other than ``_``, and
  lack some numbers, for example ``²``.
* The engine's Unicode tables are newer, so ``\\w`` and ``\\d`` also take
  characters that Python does not know yet.
* ``$`` uses up the final newline, so nothing after a ``$`` can match it. A line
  of a file has none.
* Where a pattern starts with ``(?a:``, ``re.search`` can pick its start places
  by the flags outside the group and miss a match that ``re.match`` finds. The
  same holds the other way round, for ``(?u:`` under a global ``(?a)``.
  ``matches`` follows the group.
"""

from __future__ import annotations

import _sre  # type: ignore[import-not-found]
import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from re import _casefix, _constants, _parser  # type: ignore[attr-defined]
from typing import Annotated, Any

from pydantic import StringConstraints, TypeAdapter

# Reading a pattern takes time and memory too, up to 0.3 s for one this long.
LONGEST_PATTERN = 4096

# The most work for grep on one line: the cost of the pattern times the bytes of
# the line. About a second at the measured worst.
GREP_WORK = 60_000_000

# The cost of a place in a pattern for each byte of a line. A character or a set
# within ASCII costs 1. The weights are measured against the slowest of those: a
# set that reaches beyond ASCII (Unicode ``\w``, ``\d``, ``\s``, a negated set,
# ``.``) was up to 2.3 times slower, a Unicode ``\b`` up to 5 times.
_WIDE_SET = 3
_BOUNDARY = 5
# The largest cost of a whole pattern. It bounds the time to build its engine.
LARGEST_COST = 20_000

# The limit for a schema, which counts the size of a pattern from its text.
MATCH_WORK = 150_000_000

# Sets of characters grow when written for the engine, and finding the other
# cases of a wide range takes time. This bounds both.
_ROOM_FOR_SETS = 500_000


def build_engine(pattern: str) -> TypeAdapter[str] | None:
    """``pattern``, in the engine's own syntax, ready for use; ``None`` when the
    engine does not take it."""
    try:
        return TypeAdapter(Annotated[str, StringConstraints(pattern=pattern)])
    except Exception:  # Pydantic does not export the class it raises here.
        return None


# One engine can take megabytes, so only a few are kept. A schema asks for the
# same pattern at every value.
engine = lru_cache(maxsize=64)(build_engine)


def search(ready: TypeAdapter[str], text: str) -> bool:
    """Whether the pattern of ``ready`` is found in ``text``."""
    # Asking this way raises nothing for a miss, which is most lines of a search.
    return ready.validator.isinstance_python(text)


# The engine allows spaces here.
_COUNT = re.compile(r"(.?)\{\s*(?:([0-9]+)\s*)?(?:,\s*(?:([0-9]+)\s*)?)?\}", re.DOTALL)


@lru_cache(maxsize=256)
def pattern_size(pattern: str) -> int:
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


UNSUPPORTED = (
    "the pattern is not supported: no look-around, back-references, "
    "conditionals, possessive repeats or atomic groups, at most "
    f"{LONGEST_PATTERN} characters, and not too large or deeply nested"
)


class UnsupportedPatternError(Exception):
    """The pattern is more than this search can do."""


class LineTooLargeError(Exception):
    """A line is too long for this pattern to be matched in it."""


@dataclass(frozen=True)
class LinePattern:
    """A compiled pattern."""

    _engine: TypeAdapter[str]
    # For an empty line, where ``\B`` does not mean what the engine says.
    _on_empty: TypeAdapter[str]
    # What the pattern can cost for each byte of a line.
    _cost: int

    def matches(self, line: str) -> bool:
        """Whether ``re.search`` would find the pattern in ``line``. Raise
        ``LineTooLargeError`` when that would take too long."""
        if self._cost * len(line.encode(errors="replace")) > GREP_WORK:
            raise LineTooLargeError
        ready = self._engine if line else self._on_empty
        return search(ready, line)


def compile_pattern(pattern: str) -> LinePattern:
    """Raise ``re.error`` for a pattern that is not valid, and
    ``UnsupportedPatternError`` for one that this search cannot serve. A line
    can still be too long for the pattern that this returns."""
    if len(pattern) > LONGEST_PATTERN:
        raise UnsupportedPatternError(UNSUPPORTED)
    try:
        tree = _parser.parse(pattern)
        flags = tree.state.flags
        if flags & ~_KNOWN_FLAGS:
            raise UnsupportedPatternError(UNSUPPORTED)
        # Not kept: a search compiles its pattern once, and an engine is large.
        written, cost = _Writer().sequence(tree, flags)
        if cost > LARGEST_COST:
            raise UnsupportedPatternError(UNSUPPORTED)
        ready = on_empty = build_engine(written)
        if r"\B" in pattern:
            on_empty = build_engine(_Writer(empty_line=True).sequence(tree, flags)[0])
    except (RecursionError, OverflowError, MemoryError) as exc:
        raise UnsupportedPatternError(UNSUPPORTED) from exc
    except ValueError as exc:  # flags that do not go together
        raise re.error(str(exc)) from exc
    if ready is None or on_empty is None:
        raise UnsupportedPatternError(UNSUPPORTED)
    return LinePattern(ready, on_empty, cost)


_KNOWN_FLAGS = (
    re.IGNORECASE | re.MULTILINE | re.DOTALL | re.VERBOSE | re.ASCII | re.UNICODE
)
_TYPE_FLAGS = re.ASCII | re.UNICODE
# Python 3.14 changed this.
_EMPTY_HAS_NON_BOUNDARY = re.search(r"\B", "") is not None

_ANY = r"[\x{0}-\x{10ffff}]"
_NOTHING = r"[^\x{0}-\x{10ffff}]"

# What ``str.isspace`` takes. The engine's ``\s`` leaves out 0x1c to 0x1f.
_SPACES = (
    r"\x{9}-\x{d}\x{1c}-\x{20}\x{85}\x{a0}\x{1680}\x{2000}-\x{200a}"
    r"\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}"
)
_UNICODE_SETS = (r"\p{Nd}", _SPACES, r"\p{L}\p{N}_")
_ASCII_SETS = (r"0-9", r"\x{9}-\x{d}\x{20}", r"0-9A-Za-z_")
# The set in the tuples above, and whether it is turned round.
_CATEGORIES = {
    _constants.CATEGORY_DIGIT: (0, False),
    _constants.CATEGORY_NOT_DIGIT: (0, True),
    _constants.CATEGORY_SPACE: (1, False),
    _constants.CATEGORY_NOT_SPACE: (1, True),
    _constants.CATEGORY_WORD: (2, False),
    _constants.CATEGORY_NOT_WORD: (2, True),
}


def _code(code: int) -> str:
    return f"\\x{{{code:x}}}"


def _ranges(spans: Iterable[tuple[int, int]]) -> str:
    """The inside of a set for these code points."""
    merged: list[list[int]] = []
    for low, high in sorted(spans):
        if merged and low <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])
    written = []
    for low, high in merged:
        # A line of text holds no surrogate, and the engine takes none.
        for first, last in ((low, min(high, 0xD7FF)), (max(low, 0xE000), high)):
            if first == last:
                written.append(_code(first))
            elif first < last:
                written.append(f"{_code(first)}-{_code(last)}")
    return "".join(written)


@lru_cache(maxsize=2)
def _cases(ascii_only: bool) -> tuple[list[int], dict[int, set[int]]]:
    """The characters that have a case, in order, and for each the characters
    that ``re`` takes for the same one when it ignores case."""
    if ascii_only:
        iscased, lower, last = _sre.ascii_iscased, _sre.ascii_tolower, 0x80
    else:
        # No character beyond this has a case.
        iscased, lower, last = _sre.unicode_iscased, _sre.unicode_tolower, 0x20000
    # Only the characters that change when lowered.
    lowered: dict[int, list[int]] = {}
    for code in range(last):
        if lower(code) != code:
            lowered.setdefault(lower(code), []).append(code)
    cased = [code for code in range(last) if iscased(code)]
    same: dict[int, set[int]] = {}
    for code in cased:
        small = lower(code)
        others = () if ascii_only else _casefix._EXTRA_CASES.get(small, ())
        same[code] = {
            c for one in (small, *others) for c in (one, *lowered.get(one, ()))
        }
    return cased, same


class _Writer:
    """Writes a parsed pattern in the engine's syntax, and tells what it costs."""

    def __init__(self, *, empty_line: bool = False) -> None:
        self.empty_line = empty_line
        self.room = _ROOM_FOR_SETS

    def use(self, room: int) -> None:
        self.room -= room
        if self.room < 0:
            raise UnsupportedPatternError(UNSUPPORTED)

    def other_cases(self, low: int, high: int, ascii_only: bool) -> set[int]:
        """The characters outside a range that differ from one in it only by case."""
        cased, same = _cases(ascii_only)
        within = cased[bisect_left(cased, low) : bisect_right(cased, high)]
        self.use(len(within))
        return {c for code in within for c in same[code] if not low <= c <= high}

    def sequence(self, items: Any, flags: int) -> tuple[str, int]:
        """The items one after the other. They cost at least 1, even when empty."""
        written, cost = [], 0
        for op, value in items:
            text, its = self.node(op, value, flags)
            written.append(text)
            cost += its
        return "".join(written), max(cost, 1)

    def node(self, op: Any, value: Any, flags: int) -> tuple[str, int]:
        if op is _constants.IN:
            return self.characters(value, flags)
        if op is _constants.LITERAL:
            return self.characters([(op, value)], flags)
        if op is _constants.NOT_LITERAL:
            items = [(_constants.NEGATE, None), (_constants.LITERAL, value)]
            return self.characters(items, flags)
        if op is _constants.ANY:
            return _ANY if flags & re.DOTALL else r"[^\x{a}]", _WIDE_SET
        if op is _constants.BRANCH:
            parts = [self.sequence(part, flags) for part in value[1]]
            written = "|".join(text for text, _ in parts)
            return f"(?:{written})", sum(cost for _, cost in parts)
        if op is _constants.SUBPATTERN:
            _group, added, removed, inner = value
            if added & _TYPE_FLAGS:
                flags &= ~_TYPE_FLAGS
            written, cost = self.sequence(inner, (flags | added) & ~removed)
            return f"(?:{written})", cost
        if op is _constants.MAX_REPEAT or op is _constants.MIN_REPEAT:
            least, most, inner = value
            open_ended = most == _constants.MAXREPEAT
            upper = "" if open_ended else most
            lazy = "?" if op is _constants.MIN_REPEAT else ""
            written, cost = self.sequence(inner, flags)
            # A repeat is a place too, once for each time: the engine steps through
            # it even when what it repeats is next to nothing. A time that may be
            # left out is one more, and so is the loop of one with no upper count.
            if open_ended:
                cost = (cost + 2) * max(least, 1)
            else:
                cost = max((cost + 1) * most + (most - least), 1)
            return f"(?:{written}){{{least},{upper}}}{lazy}", cost
        if op is _constants.AT:
            return self.anchor(value, flags)
        raise UnsupportedPatternError(UNSUPPORTED)

    def characters(self, items: Any, flags: int) -> tuple[str, int]:
        """One character out of a set."""
        ascii_only = bool(flags & re.ASCII)
        negated = False
        spans: list[tuple[int, int]] = []
        sets: list[str] = []
        turned_any = False
        for op, value in items:
            if op is _constants.NEGATE:
                negated = True
            elif op is _constants.LITERAL:
                spans.append((value, value))
            elif op is _constants.RANGE:
                spans.append(value)
            elif op is _constants.CATEGORY and value in _CATEGORIES:
                which, turned = _CATEGORIES[value]
                inside = (_ASCII_SETS if ascii_only else _UNICODE_SETS)[which]
                sets.append(f"[^{inside}]" if turned else inside)
                turned_any = turned_any or turned
            else:
                raise UnsupportedPatternError(UNSUPPORTED)
        # Read before the other cases are added: those of ASCII letters beyond
        # ASCII (the long s, the Kelvin sign) cost no more than the letters.
        wide = (
            negated
            or turned_any
            or (bool(sets) and not ascii_only)
            or any(high >= 0x80 for _, high in spans)
        )
        if flags & re.IGNORECASE:
            # The categories hold both cases of a character or neither.
            others: set[int] = set()
            for low, high in spans:
                others |= self.other_cases(low, high, ascii_only)
            spans += [(code, code) for code in others]
        inside = _ranges(spans) + "".join(sets)
        if not inside:
            return (_ANY, _WIDE_SET) if negated else (_NOTHING, 1)
        written = f"[^{inside}]" if negated else f"[{inside}]"
        self.use(len(written))
        return written, _WIDE_SET if wide else 1

    def anchor(self, where: Any, flags: int) -> tuple[str, int]:
        boundary = where in (_constants.AT_BOUNDARY, _constants.AT_NON_BOUNDARY)
        cost = _BOUNDARY if boundary and not flags & re.ASCII else 1
        return self.place(where, flags), cost

    def place(self, where: Any, flags: int) -> str:
        if where is _constants.AT_BEGINNING:
            return "(?m:^)" if flags & re.MULTILINE else r"\A"
        if where is _constants.AT_END:
            return "(?m:$)" if flags & re.MULTILINE else r"(?:\x{a}?\z)"
        if where is _constants.AT_BEGINNING_STRING:
            return r"\A"
        if where is _constants.AT_END_STRING:
            return r"\z"
        if where is _constants.AT_BOUNDARY:
            return r"(?-u:\b)" if flags & re.ASCII else r"\b"
        if where is _constants.AT_NON_BOUNDARY:
            if self.empty_line and not _EMPTY_HAS_NON_BOUNDARY:
                return _NOTHING
            return r"(?-u:\B)" if flags & re.ASCII else r"\B"
        raise UnsupportedPatternError(UNSUPPORTED)

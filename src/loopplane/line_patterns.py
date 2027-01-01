"""Regular expressions from outside, matched in a limited time.

The search runs on the event loop, and Python's ``re`` can take hours to
backtrack over one short line. So patterns run on the engine of Pydantic (Rust
``regex``), whose time grows with the size of the pattern times the length of the
text and no faster.

The engine refuses some common patterns and reads others differently, so it never
sees a pattern as written: ``compile_pattern`` reads it with Python's own parser
and writes every part in the engine's syntax. A part that is not known here is
refused, so nothing changes its meaning without a word.

``schema_check`` uses the same engine and limits.

Where ``matches`` can still differ from ``re.search``:

* Without the ASCII flag, ``\\b`` and ``\\B`` take the engine's word characters,
  which also have combining marks, joiners and connectors other than ``_``, and
  lack some numbers, for example ``²``.
* The engine's Unicode tables are newer, so ``\\w`` and ``\\d`` also take
  characters that Python does not know yet.
* ``$`` uses up the final newline, so nothing after a ``$`` can match it. A line
  of a file has none.
* Where a pattern starts with ``(?a:``, ``re.search`` can pick its start places
  by the flags outside the group and miss a match that ``re.match`` finds.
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

# The most work for one pattern on one text: the size of the pattern with its
# counted repeats, times the bytes of the text. It is a few seconds at most.
MATCH_WORK = 150_000_000

# Sets of characters grow when written for the engine, and finding the other
# cases of a wide range takes time. This bounds both.
_ROOM_FOR_SETS = 500_000


# One engine can take megabytes, so only a few are kept.
@lru_cache(maxsize=64)
def engine(pattern: str) -> TypeAdapter[str] | None:
    """``pattern``, in the engine's own syntax, ready for use; ``None`` when the
    engine does not take it."""
    try:
        return TypeAdapter(Annotated[str, StringConstraints(pattern=pattern)])
    except Exception:  # Pydantic does not export the class it raises here.
        return None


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
TOO_LARGE = "the pattern is too large for a line"


class UnsupportedPatternError(Exception):
    """The pattern, or a line for it, is more than this search can do."""


@dataclass(frozen=True)
class LinePattern:
    """A compiled pattern."""

    _engine: TypeAdapter[str]
    # For an empty line, where ``\B`` does not mean what the engine says.
    _on_empty: TypeAdapter[str]
    _size: int

    def matches(self, line: str) -> bool:
        """Whether ``re.search`` would find the pattern in ``line``."""
        if self._size * len(line.encode(errors="replace")) > MATCH_WORK:
            raise UnsupportedPatternError(TOO_LARGE)
        return search(self._engine if line else self._on_empty, line)


def compile_pattern(pattern: str) -> LinePattern:
    """Raise ``re.error`` for a pattern that is not valid, and
    ``UnsupportedPatternError`` for one that this search cannot serve."""
    if len(pattern) > LONGEST_PATTERN:
        raise UnsupportedPatternError(UNSUPPORTED)
    try:
        tree = _parser.parse(pattern)
        flags = tree.state.flags
        if flags & ~_KNOWN_FLAGS:
            raise UnsupportedPatternError(UNSUPPORTED)
        ready = engine(_Writer().sequence(tree, flags))
        on_empty = ready
        if r"\B" in pattern:
            on_empty = engine(_Writer(empty_line=True).sequence(tree, flags))
    except (RecursionError, OverflowError, MemoryError) as exc:
        raise UnsupportedPatternError(UNSUPPORTED) from exc
    except ValueError as exc:  # flags that do not go together
        raise re.error(str(exc)) from exc
    if ready is None or on_empty is None:
        raise UnsupportedPatternError(UNSUPPORTED)
    return LinePattern(ready, on_empty, pattern_size(pattern))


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
    """Writes a parsed pattern in the engine's syntax."""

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

    def sequence(self, items: Any, flags: int) -> str:
        return "".join(self.node(op, value, flags) for op, value in items)

    def node(self, op: Any, value: Any, flags: int) -> str:
        if op is _constants.IN:
            return self.characters(value, flags)
        if op is _constants.LITERAL:
            return self.characters([(op, value)], flags)
        if op is _constants.NOT_LITERAL:
            items = [(_constants.NEGATE, None), (_constants.LITERAL, value)]
            return self.characters(items, flags)
        if op is _constants.ANY:
            return _ANY if flags & re.DOTALL else r"[^\x{a}]"
        if op is _constants.BRANCH:
            return f"(?:{'|'.join(self.sequence(part, flags) for part in value[1])})"
        if op is _constants.SUBPATTERN:
            _group, added, removed, inner = value
            if added & _TYPE_FLAGS:
                flags &= ~_TYPE_FLAGS
            return f"(?:{self.sequence(inner, (flags | added) & ~removed)})"
        if op is _constants.MAX_REPEAT or op is _constants.MIN_REPEAT:
            least, most, inner = value
            upper = "" if most == _constants.MAXREPEAT else most
            lazy = "?" if op is _constants.MIN_REPEAT else ""
            return f"(?:{self.sequence(inner, flags)}){{{least},{upper}}}{lazy}"
        if op is _constants.AT:
            return self.anchor(value, flags)
        raise UnsupportedPatternError(UNSUPPORTED)

    def characters(self, items: Any, flags: int) -> str:
        """One character out of a set."""
        ascii_only = bool(flags & re.ASCII)
        negated = False
        spans: list[tuple[int, int]] = []
        sets: list[str] = []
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
            else:
                raise UnsupportedPatternError(UNSUPPORTED)
        if flags & re.IGNORECASE:
            # The categories hold both cases of a character or neither.
            others: set[int] = set()
            for low, high in spans:
                others |= self.other_cases(low, high, ascii_only)
            spans += [(code, code) for code in others]
        inside = _ranges(spans) + "".join(sets)
        if not inside:
            return _ANY if negated else _NOTHING
        written = f"[^{inside}]" if negated else f"[{inside}]"
        self.use(len(written))
        return written

    def anchor(self, where: Any, flags: int) -> str:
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

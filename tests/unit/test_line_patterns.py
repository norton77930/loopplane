"""``grep`` patterns run on another engine; they must keep Python's meaning."""

from __future__ import annotations

import random
import re
import time
from pathlib import Path
from typing import Any

import anyio
import pytest

import loopplane.tools.internal as internal_tools
from loopplane.artifacts import ArtifactStore
from loopplane.context import RunContext
from loopplane.gateway.sizing import reduce_outputs
from loopplane.gateway.spi import AdapterOutput, ErrorOutput
from loopplane.line_patterns import (
    LineTooLargeError,
    UnsupportedPatternError,
    compile_pattern,
)
from loopplane.model.content import TextBlock
from loopplane.tools import InternalToolAdapter

_PATTERNS = [
    # Code searches that the engine refuses or reads differently as written.
    *[r"foo\(\) {", r'{"a"', "x{}", "a{,3}b", "[[]", r"end\Z", "{", "}", "a{"],
    *["a{1", "a{1,", "a{x}", "[a&&b]", "[+--]", "[a-z--x]", "[a~~b]", "[&&]", "a--b"],
    *[r"[\[\]]", "[]a]", "[^]a]", "[a-]", r"[^\n]"],
    # Code points and escapes.
    *[r"\x41", r"\101", r"\N{EM DASH}", "é", "中", "😀", "[中-龥]", r"\t"],
    *["\\ud800", "[\\ud800-\\udfff]", r"[^\ud800]", "[\x00-\uffff]", "[^\x00-\x7f]"],
    # Categories.
    *[r"\w+", r"\d+", r"\s", r"\W", r"\D", r"\S", r"[\W\d]", r"[^\s\w]"],
    # Flags.
    *["(?i)straße", "(?i)istanbul", "(?i)k", "(?i)s", "(?i)µ", "(?i)σ", "(?i)ß"],
    *["(?i)ẞ", "(?i)[ẞ1]", "(?i)[a-z]+", "(?i)[^a-z]", "(?i)[^k]", "(?i)abc"],
    *["(?i:a)b", "(?i)a(?-i:b)c", r"(?a)\w+", r"(?ai)k", r"(?a)\d\s", r"(?a:\w)\w"],
    *["(?s)a.b", "a.b", "(?m)^b$", "(?m:b$)", "^b$", "a$", "$", "^", "^$"],
    "(?x) a \\  b # comment\n c {2}",
    # Boundaries.
    *[r"\bfoo\b", r"\Bfoo\B", r"\B", r"\b", r"(?a)\bfoo\b", r"(?a)\B", r"(?a)é\b"],
    # Ordinary searches.
    *[r"def \w+\(self", r"^\s*(class|def)\s", "TODO|FIXME", "a+?b*?c??"],
    *["(?:ab){2,3}", "(?P<n>a)b", r"\.py$", "(|a)b", "a|", "(?#c)a"],
    *[r"->\s*None:", r"import\s+(\w+)", r"[A-Z][a-z0-9_]*\.[a-z]+\(\)"],
]

_LINES = [
    *["", " ", "foo() {", '{"a": 1}', "x{}", "b", "aaab", "[", "]", "\\", "end"],
    *["end\n", "a", "&", "-", "~", "a--b", "{", "}", "a{1", "a{x}", "ABC", "AbC"],
    *["aBc", "café é", "中文 字", "😀", "STRASSE straße", "İstanbul", "ISTANBUL"],
    *["ıstanbul", "\u212a", "ſ", "μ Μ µ", "ς Σ σ", "ẞ", "ß", "Foo foo_bar"],
    *["foofoo", "a foo b", "a\nb", "a\nb\nc", "b\n", "ab\n\n", "\x1c", "\x85"],
    *["\u2028", "\t\x0b\x0c", "١٢٣ ٤", "a1_ ", "abab abababab", "def run(self):"],
    *["    class A:", "# TODO: x", "main.py", "x = Foo.bar()", "-> None:"],
    *["import os", "abcc", "a b cc", "\x00", "\U0010ffff", "—"],
]


def _differences(pattern: str, lines: list[str]) -> list[tuple[str, str]]:
    ours, theirs = compile_pattern(pattern), re.compile(pattern)
    return [
        (pattern, line)
        for line in lines
        if ours.matches(line) != bool(theirs.search(line))
    ]


@pytest.mark.filterwarnings("ignore::FutureWarning")
def test_matches_what_re_finds() -> None:
    assert [d for p in _PATTERNS for d in _differences(p, _LINES)] == []


_ALPHABET = "aAbBkK\u212asSſiİıµμσς1٣_ \t\x1c.-&~[]{}()^$é中ẞß😀"


def _item(rng: random.Random) -> str:
    kind = rng.randrange(5)
    if kind == 0:
        return rng.choice([r"\d", r"\w", r"\s", r"\D", r"\W", r"\S"])
    if kind == 1:
        low, high = sorted(rng.choices(_ALPHABET, k=2))
        return f"{re.escape(low)}-{re.escape(high)}"
    return re.escape(rng.choice(_ALPHABET))


def _atom(rng: random.Random, depth: int) -> str:
    kind = rng.randrange(10 if depth < 2 else 5)
    if kind == 0:
        return "."
    if kind == 1:
        negate = rng.choice(["", "^"])
        return f"[{negate}{''.join(_item(rng) for _ in range(rng.randint(1, 3)))}]"
    if kind == 2:
        return rng.choice([r"\d", r"\w", r"\s", r"\D", r"\W", r"\S"])
    if kind < 5:
        return re.escape(rng.choice(_ALPHABET))
    opening = rng.choice(["(?:", "(", "(?i:", "(?-i:", "(?s:", "(?m:", "(?a:"])
    parts = [_sequence(rng, depth + 1) for _ in range(rng.randint(1, 3))]
    return f"{opening}{'|'.join(parts)})"


def _sequence(rng: random.Random, depth: int) -> str:
    written = []
    for _ in range(rng.randint(0, 3)):
        if rng.random() < 0.15:
            written.append(rng.choice(["^", "$", r"\b", r"\B", r"\A", r"\Z"]))
            continue
        repeat = ""
        if rng.random() < 0.3:
            repeat = rng.choice(["*", "+", "?", "{2}", "{1,3}", "{,2}", "{2,}"])
            repeat += rng.choice(["", "?"])
        written.append(_atom(rng, depth) + repeat)
    return "".join(written)


def test_matches_what_re_finds_for_random_patterns() -> None:
    rng = random.Random(20270101)
    differences: list[tuple[str, str]] = []
    for _ in range(3_000):
        flags = rng.choice(["", "", "(?i)", "(?a)", "(?s)", "(?m)", "(?ai)", "(?im)"])
        pattern = flags + _sequence(rng, 0)
        # Nothing after a ``$`` can match a final newline: a line has none.
        alphabet = _ALPHABET + ("" if "$" in pattern else "\n\n\n")
        lines = ["".join(rng.choices(alphabet, k=rng.randint(0, 6))) for _ in range(12)]
        differences += _differences(pattern, ["", *lines])
    assert differences[:10] == []


def test_a_flag_for_one_group_holds_where_search_loses_it() -> None:
    # ``re.search`` picks the start by the flags outside the group.
    assert re.match(r"(?a:\W)", "μ")
    assert compile_pattern(r"(?a:\W)").matches("μ")
    assert re.match(r"(?a)(?u:\w)", "é")
    assert compile_pattern(r"(?a)(?u:\w)").matches("é")


@pytest.mark.parametrize("flags", ["", "(?i)", "(?a)", "(?ai)"])
def test_sets_hold_the_same_characters(flags: str) -> None:
    """Every character there is, but those that Python does not know yet."""
    every = [chr(c) for c in range(0x110000) if not 0xD800 <= c < 0xE000]
    known = [c for c in every if c.isprintable() or c.isspace()]
    parts = [r"\d", r"\w", r"\s", "[a-z]", "[^a-z]", "[À-ſ]", "[Ͱ-ӿ]", "ǅ"]
    # Letters and categories in one set, and cased letters beyond U+FFFF.
    parts += [r"[k\d]", r"[^s\W]", r"[é\s]"]
    parts += [r"[\U00010400\U00010401]", r"[^\U00010428]"]
    for part in parts:
        assert _differences(flags + rf"\A{part}\Z", known) == [], part


@pytest.mark.parametrize(
    "pattern",
    [
        *["a(?=b)", "a(?!b)", "(?<=a)b", "(?<!a)b"],
        *[r"(a)\1", "(?P<n>a)(?P=n)", "(a)?(?(1)b|c)"],
        *["a*+", "a++", "a{2}+", "(?>a)"],
        "a" * 4097,
        "[" * 100_000,
        # Too deep for Python's parser, and for the engine.
        "(" * 2_000 + ")" * 2_000,
        "(?:" * 600 + "a" + ")*" * 600,
        "(" * 260 + "a" + ")" * 260,
        # Too large.
        "a{99999999999}",
        "(?:(?:a{1000}){1000}){1000}",
        "(?i)" + "[\x00-\U0010ffff]" * 800,
        r"\w" * 2_000,
        # Each repeat adds states that the engine steps through on every byte.
        "(?:" + "(?:" * 60 + "a?" + ")?" * 60 + "){500}" + r"\b\B",
        ".{0,10000}",
    ],
    ids=lambda pattern: pattern[:24],
)
def test_an_unsupported_pattern_is_refused_soon(pattern: str) -> None:
    start = time.thread_time()
    with pytest.raises(UnsupportedPatternError):
        compile_pattern(pattern)
    assert time.thread_time() - start < 2


@pytest.mark.parametrize("pattern", ["(", "a{2,1}", "(?L)a", "(?a)(?u)a", r"\q"])
def test_an_invalid_pattern(pattern: str) -> None:
    with pytest.raises(re.error):
        compile_pattern(pattern)


def test_a_line_that_is_too_much_work() -> None:
    pattern = compile_pattern("a" * 1_000)

    assert not pattern.matches("b" * 60_000)
    with pytest.raises(LineTooLargeError):
        pattern.matches("é" * 31_000)


# Random text of two letters makes an engine remember where every ``a`` was.
_AB = "".join(random.Random(1).choices("ab", k=95_000))
_A_OR_CJK = "".join(random.Random(2).choices("a中", k=90_000))


# Thirty repeats, one inside another: almost nothing but repeats.
def _nested(part: str, repeat: str) -> str:
    return "(?:" + "(?:" * 30 + part + f"){repeat}" * 30 + "){250}" + r"\b\B"


@pytest.mark.parametrize(
    "pattern, piece, longest",
    [
        # Each line holds what its pattern needs, so the engine cannot skip it.
        (r"\w{100}", "中" * 99 + "。", 150_000),
        (r"[ab]*a[ab]{20}c", re.sub(".{19}", r"\g<0>c", _AB), 1_333_333),
        (r"a(?s:.){18}c", re.sub(".{18}", r"中\g<0>c", _A_OR_CJK), 810_810),
        (r"\b\w+\b!", "中é中é中。 !", 3_750_000),
        (_nested("a?", "?"), "é" + "a" * 3_000, 3_747),
        (_nested("[a-z]", "*"), "é" + "a" * 3_000, 3_868),
    ],
    ids=[
        "word-set",
        "two-letters",
        "any",
        "boundary",
        "nested-optional",
        "nested-loop",
    ],
)
def test_the_longest_line_for_a_pattern_is_matched_soon(
    pattern: str, piece: str, longest: int
) -> None:
    regex = compile_pattern(pattern)
    line = piece * (longest // len(piece.encode()))
    line += " " * (longest - len(line.encode()))

    started = time.thread_time()
    assert not regex.matches(line)
    assert time.thread_time() - started < 5
    with pytest.raises(LineTooLargeError):
        regex.matches(line + " ")


@pytest.mark.parametrize("pattern", ["function_name_here_x", "(?i)password_is_secret"])
def test_a_short_ascii_pattern_takes_a_minified_line(pattern: str) -> None:
    assert not compile_pattern(pattern).matches("var a=1;" * 375_000)


def test_an_escaped_brace_is_no_repeat() -> None:
    assert not compile_pattern(r"\{100000}").matches("a" * 100_000)


@pytest.mark.parametrize("pattern", ["(?:){1000}", "(?:|){1000}"])
def test_a_repeat_of_nothing_still_costs(pattern: str) -> None:
    with pytest.raises(LineTooLargeError):
        compile_pattern(pattern).matches("b" * 40_000)


# --- grep ---------------------------------------------------------------------


async def _grep(root: Path, pattern: str, **more: object) -> list[AdapterOutput]:
    context = RunContext(session_id="session-1", working_scope=root)
    call: dict[str, object] = {"pattern": pattern, **more}
    return [o async for o in InternalToolAdapter().invoke("grep", call, context)]


@pytest.mark.anyio
async def test_grep_says_what_is_not_supported(tmp_path: Path) -> None:
    (error,) = await _grep(tmp_path, "a(?=b)")

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    for word in ("look-around", "back-references", "possessive", "atomic", "4096"):
        assert word in error.message


async def _grep_text(root: Path, pattern: str, **more: object) -> str:
    (block,) = await _grep(root, pattern, **more)
    assert isinstance(block, TextBlock)
    return block.text


# ``a{1000}`` costs 2,000 a byte, so a line over 30,000 bytes is too long for it.
_LONG = "a" * 70_000
_HIT = "a" * 1_000
_LEFT_OUT = "not searched, too long for this pattern: "


@pytest.mark.anyio
@pytest.mark.parametrize(
    "mode, found",
    [
        ("content", f"b.txt:1: {_HIT}"),
        ("files_with_matches", "b.txt"),
        ("count", "b.txt: 1"),
    ],
)
async def test_grep_goes_on_past_a_line_too_long(
    tmp_path: Path, mode: str, found: str
) -> None:
    (tmp_path / "a.txt").write_text(_LONG, encoding="utf-8")
    (tmp_path / "b.txt").write_text(_HIT, encoding="utf-8")

    text = await _grep_text(tmp_path, "a{1000}", output_mode=mode)

    assert text == f"{_LEFT_OUT}a.txt:1\n{found}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "mode, empty",
    [
        ("content", "no matches for 'a{1000}'"),
        ("files_with_matches", "no files match 'a{1000}'"),
        ("count", "no matches for 'a{1000}'"),
    ],
)
async def test_grep_with_no_match_still_says_what_it_left_out(
    tmp_path: Path, mode: str, empty: str
) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "big.txt").write_text(_LONG, encoding="utf-8")

    text = await _grep_text(tmp_path, "a{1000}", output_mode=mode)

    assert text == f"{_LEFT_OUT}sub/big.txt:1\n{empty}"


@pytest.mark.anyio
async def test_grep_finds_a_later_line_of_the_same_file(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text(f"{_LONG}\n{_HIT}\n", encoding="utf-8")

    text = await _grep_text(tmp_path, "a{1000}")

    assert text == f"{_LEFT_OUT}a.txt:1\na.txt:2: {_HIT}"


@pytest.mark.anyio
@pytest.mark.parametrize("lines, rest", [(5, ""), (7, " and 2 more")])
async def test_grep_names_five_lines_left_out_and_counts_the_rest(
    tmp_path: Path, lines: int, rest: str
) -> None:
    (tmp_path / "a.txt").write_text(f"{_LONG}\n" * lines, encoding="utf-8")

    text = await _grep_text(tmp_path, "a{1000}")

    places = ", ".join(f"a.txt:{number}" for number in range(1, 6))
    assert text == f"{_LEFT_OUT}{places}{rest}\nno matches for 'a{{1000}}'"


@pytest.mark.anyio
async def test_grep_stopped_at_its_limit_says_what_it_left_out(tmp_path: Path) -> None:
    body = f"{_LONG}\n" + f"{_HIT}\n" * 100 + f"{_LONG}\n"
    (tmp_path / "a.txt").write_text(body, encoding="utf-8")

    lines = (await _grep_text(tmp_path, "a{1000}")).split("\n")

    assert len(lines) == 101
    assert lines[0] == f"{_LEFT_OUT}a.txt:1"
    assert lines[-1] == f"a.txt:101: {_HIT}"


@pytest.mark.anyio
async def test_the_note_stays_when_a_result_is_cut_for_size(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text(f"{_LONG}\n" + f"{_HIT}\n" * 99, encoding="utf-8")
    (block,) = await _grep(tmp_path, "a{1000}")
    assert isinstance(block, TextBlock)

    # Both ways of shortening a large result keep its beginning.
    cut = reduce_outputs([block], 64 * 1024)[0]
    _, preview = await ArtifactStore(tmp_path / "artifacts").offload(
        session_id="session-1", call_id="call-1", outputs=[block]
    )

    assert isinstance(cut, TextBlock)
    assert len(cut.text) < len(block.text)
    assert cut.text.startswith(f"{_LEFT_OUT}a.txt:1\n")
    assert preview.startswith(f"{_LEFT_OUT}a.txt:1\n")


@pytest.mark.anyio
async def test_a_cancel_arrives_in_the_middle_of_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "many.txt").write_text("x\n" * 5_000, encoding="utf-8")
    read: list[str] = []

    class Slow:
        def matches(self, line: str) -> bool:
            time.sleep(0.001)
            read.append(line)
            return False

    def slow(_pattern: str) -> Any:
        return Slow()

    monkeypatch.setattr(internal_tools, "compile_pattern", slow)
    outputs: list[AdapterOutput] = []

    with anyio.move_on_after(0.2) as scope:
        outputs = await _grep(tmp_path, "x")

    assert scope.cancelled_caught
    assert outputs == []
    assert 0 < len(read) < 2_000


@pytest.mark.anyio
async def test_grep_keeps_its_results_format(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x = 1\n  def f() {\n", encoding="utf-8")

    (block,) = await _grep(tmp_path, r"f\(\) {")

    assert isinstance(block, TextBlock)
    assert block.text == "a.py:2: def f() {"

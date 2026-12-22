"""The directory walks of ``search_files``, ``grep`` and ``glob_files`` stay
inside the working scope (095 T012: "a path that leaves the scope through a
link is refused and nothing outside is read").

A link (symbolic link or Windows junction) inside the scope that points
outside it is skipped silently: never read, listed, descended into or named,
and the rest of the search still succeeds. A link that points somewhere
inside the scope is followed; every file is reported once, every directory is
listed once per walk, and a link cycle ends.
"""

from __future__ import annotations

import collections.abc
import importlib
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from loopplane.context import RunContext
from loopplane.gateway.spi import AdapterOutput, ErrorOutput
from loopplane.model.content import TextBlock
from loopplane.tools import InternalToolAdapter

pytestmark = pytest.mark.anyio

OUTSIDE_TEXT = "TOP-SECRET outside the scope"

TOOLS = ["search_files", "grep", "glob_files"]

# One input per tool that matches the inside file and, without the guard, the
# outside one too.
INPUTS: dict[str, dict[str, object]] = {
    "search_files": {"pattern": "hello"},
    "grep": {"pattern": "hel+o"},
    "glob_files": {"pattern": "**/*.txt"},
}

# A junction is a link on every Windows account; a directory symbolic link
# needs Developer Mode or the symlink privilege there. Python 3.12's ``rglob``
# never recursed through directory symbolic links, only through junctions, so
# the junction kind is the one that shows a walk following a link.
LINK_KINDS = ["junction", "symlink"] if sys.platform == "win32" else ["symlink"]

# A walk that lists more directories than this has stopped being linear in the
# size of the test trees; the spy fails it at once instead of letting it run
# for minutes.
_LISTING_LIMIT = 200

Linker = collections.abc.Callable[[Path, Path], None]


async def _outputs(
    tool: str, call_input: dict[str, object], scope: Path
) -> list[AdapterOutput]:
    adapter = InternalToolAdapter()
    context = RunContext(session_id="session-1", working_scope=scope)
    return [output async for output in adapter.invoke(tool, call_input, context)]


async def _text(tool: str, call_input: dict[str, object], scope: Path) -> str:
    outputs = await _outputs(tool, call_input, scope)
    assert not any(isinstance(output, ErrorOutput) for output in outputs), outputs
    return "".join(output.text for output in outputs if isinstance(output, TextBlock))


def _junction(link: Path, target: Path) -> None:
    winapi: Any = importlib.import_module("_winapi")
    winapi.CreateJunction(str(target), str(link))


@pytest.fixture(params=LINK_KINDS)
def make_link(request: pytest.FixtureRequest) -> Linker:
    """Makes a directory link of the parametrized kind."""
    kind = request.param

    def make(link: Path, target: Path) -> None:
        if kind == "junction":
            _junction(link, target)
            return
        try:
            os.symlink(target, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip(
                "this platform or account cannot create a directory symbolic "
                "link (Windows needs Developer Mode or the symlink privilege)"
            )

    return make


@pytest.fixture
def listings(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Records every directory listed (resolved); fails past the limit."""
    listed: list[Path] = []

    def spy(real: Any) -> Any:
        def wrapped(path: Any = ".") -> Any:
            try:
                listed.append(Path(path).resolve())
            except (OSError, RuntimeError):
                listed.append(Path(path))
            if len(listed) > _LISTING_LIMIT:
                raise AssertionError(
                    f"the walk listed more than {_LISTING_LIMIT} directories"
                )
            return real(path)

        return wrapped

    monkeypatch.setattr(os, "scandir", spy(os.scandir))
    monkeypatch.setattr(os, "listdir", spy(os.listdir))
    return listed


@pytest.fixture
def scope(tmp_path: Path) -> Path:
    folder = tmp_path / "scope"
    folder.mkdir()
    (folder / "notes.txt").write_bytes(b"hello inside\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(f"{OUTSIDE_TEXT}\nhello outside\n".encode())
    return folder


def _assert_nothing_outside(text: str) -> None:
    assert OUTSIDE_TEXT not in text
    assert "hello outside" not in text
    assert "secret" not in text
    assert "outside" not in text


def _assert_outside_never_listed(scope: Path, listed: list[Path]) -> None:
    outside = (scope.parent / "outside").resolve()
    assert not [path for path in listed if path.is_relative_to(outside)]


# --- links pointing outside ------------------------------------------------------


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_directory_link_pointing_outside_is_skipped(
    scope: Path, tool: str, make_link: Linker
) -> None:
    make_link(scope / "linked", scope.parent / "outside")

    text = await _text(tool, INPUTS[tool], scope)

    _assert_nothing_outside(text)
    assert "notes.txt" in text


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_directory_link_pointing_outside_is_never_listed(
    scope: Path, tool: str, make_link: Linker, listings: list[Path]
) -> None:
    """The walk does not descend into it: no directory listing touches it."""
    make_link(scope / "linked", scope.parent / "outside")

    await _text(tool, INPUTS[tool], scope)

    assert listings, "the walk listed no directory at all"
    _assert_outside_never_listed(scope, listings)


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_file_link_pointing_outside_is_skipped(scope: Path, tool: str) -> None:
    try:
        os.symlink(scope.parent / "outside" / "secret.txt", scope / "secret.txt")
    except (OSError, NotImplementedError):
        pytest.skip(
            "this platform or account cannot create a file symbolic link "
            "(Windows needs Developer Mode or the symlink privilege; a "
            "junction cannot point to a file)"
        )

    text = await _text(tool, INPUTS[tool], scope)

    _assert_nothing_outside(text)
    assert "notes.txt" in text


OUTSIDE_SCOPE = "path resolves outside the working scope"


@pytest.mark.parametrize(
    "pattern",
    [
        "linked/*.txt",
        "linked/secret.txt",
        "../outside/*.txt",
        # The answer must not depend on what exists outside, not even when
        # the pattern comes back in.
        "linked/../*.txt",
    ],
)
async def test_glob_files_with_a_prefix_through_an_outside_link_is_refused(
    scope: Path, pattern: str, make_link: Linker, listings: list[Path]
) -> None:
    make_link(scope / "linked", scope.parent / "outside")

    (error,) = await _outputs("glob_files", {"pattern": pattern}, scope)

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert error.message == OUTSIDE_SCOPE
    # Refused before anyone is asked, with nothing listed at all (#118).
    _assert_outside_never_listed(scope, listings)
    listings.clear()
    context = RunContext(session_id="session-1", working_scope=scope)
    adapter = InternalToolAdapter()
    refused = await adapter.precheck(
        "glob_files",
        {"pattern": pattern},
        context,
    )
    assert refused == error
    assert listings == []


async def test_a_glob_refusal_does_not_say_whether_another_folder_exists(
    scope: Path, make_link: Linker
) -> None:
    """The refusal comes before the person is asked, so it may not depend on whether
    a folder named earlier in the pattern exists (#118 review)."""
    (scope / "sub").mkdir(exist_ok=True)
    make_link(scope / "linked", scope.parent / "outside")
    (scope / "deep" / "a" / "b").mkdir(parents=True)
    make_link(scope / "far", scope / "deep" / "a" / "b")
    context = RunContext(session_id="session-1", working_scope=scope)
    adapter = InternalToolAdapter()
    for rest in ("linked/*", "far/../../../*", "far/../../../../*", "../*", "*"):
        answers = [
            await adapter.precheck("glob_files", {"pattern": first + rest}, context)
            for first in ("sub/../", "nosuch/../", "nosuch/deeper/../../")
        ]
        assert answers[0] == answers[1] == answers[2], rest
    call = {"pattern": "nosuch/../linked/*"}
    assert isinstance(await adapter.precheck("glob_files", call, context), ErrorOutput)


async def test_two_dots_after_a_link_mean_what_the_platform_makes_of_them(
    scope: Path, make_link: Linker
) -> None:
    _docs_and_alias(scope, make_link)
    (scope / "work" / "beside.md").write_bytes(b"")
    (scope / "above.md").write_bytes(b"")
    found = await _text("glob_files", {"pattern": "work/alias/../*.md"}, scope)
    assert found == ("work/beside.md" if os.name == "nt" else "above.md")


@pytest.mark.parametrize("unit", ["a/", "sub/../", "a/../", "loop/"])
async def test_a_long_glob_prefix_is_checked_quickly(
    scope: Path, monkeypatch: pytest.MonkeyPatch, make_link: Linker, unit: str
) -> None:
    """The check runs before the person is asked and cannot be cancelled, so a long
    prefix must not make the paths it looks up grow (#118 review)."""
    (scope / "sub").mkdir(exist_ok=True)
    make_link(scope / "loop", scope)
    looked_up: list[int] = []
    resolve = Path.resolve

    def spy(self: Path, strict: bool = False) -> Path:
        looked_up.append(len(self.parts))
        return resolve(self, strict)

    monkeypatch.setattr(Path, "resolve", spy)
    context = RunContext(session_id="session-1", working_scope=scope)
    adapter = InternalToolAdapter()
    call = {"pattern": unit * 500 + "*"}
    assert await adapter.precheck("glob_files", call, context) is None
    assert max(looked_up) <= len(scope.parts) + 2
    assert len(looked_up) < 20


async def test_glob_files_with_a_wildcard_does_not_follow_an_outside_link(
    scope: Path, make_link: Linker, listings: list[Path]
) -> None:
    make_link(scope / "linked", scope.parent / "outside")

    text = await _text("glob_files", {"pattern": "*/secret.txt"}, scope)

    assert text == "no files match '*/secret.txt'"
    _assert_outside_never_listed(scope, listings)


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("nosuch/../../elsewhere-q2z/*", OUTSIDE_SCOPE),
        ("notes.txt/../../elsewhere-q2z/*", OUTSIDE_SCOPE),
        # Split so the public-safety scan does not read it as a home path.
        ("./C:/Use" + "rs/Public/elsewhere-q2z/*", "no files match"),
        (
            "a**b/C:/elsewhere-q2z/x",
            "invalid glob pattern: Invalid pattern: '**' can only be an entire "
            "path component",
        ),
        ("..", "no files match"),
        ("../", "no files match"),
        (
            r"nosuch\..\..\elsewhere-q2z\*",
            OUTSIDE_SCOPE if sys.platform == "win32" else "no files match",
        ),
        ("~/elsewhere-q2z/*", "no files match"),
    ],
)
async def test_a_glob_pattern_that_could_name_an_outside_place_is_not_repeated(
    tmp_path: Path, pattern: str, expected: str
) -> None:
    """095 security: whether a pattern is repeated is decided from its text
    alone; the answer depends only on what exists inside the scope."""
    scope = tmp_path / "scope"
    scope.mkdir()
    (scope / "notes.txt").write_bytes(b"hello inside\n")
    (tmp_path / "elsewhere-q2z").mkdir()

    outputs = await _outputs("glob_files", {"pattern": pattern}, scope)

    (output,) = outputs
    message = output.message if isinstance(output, ErrorOutput) else output.text
    assert message == expected
    assert "elsewhere-q2z" not in message


async def test_glob_files_through_a_dangling_link_pointing_outside_is_refused(
    tmp_path: Path, make_link: Linker
) -> None:
    scope = tmp_path / "scope"
    scope.mkdir()
    gone = tmp_path / "elsewhere-q2z"
    gone.mkdir()
    make_link(scope / "dangling", gone)
    gone.rmdir()

    (error,) = await _outputs("glob_files", {"pattern": "dangling/*.txt"}, scope)

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert error.message == OUTSIDE_SCOPE
    assert "elsewhere-q2z" not in error.message


def _leaving_pattern(form: str, elsewhere: Path) -> str:
    if form == "absolute":
        return f"{elsewhere.as_posix()}/*"
    if form == "root-anchored":
        return f"/{elsewhere.name}/*"
    if form == "drive-relative":
        if sys.platform != "win32":
            pytest.skip("drive letters exist only on Windows")
        return f"{elsewhere.drive}{elsewhere.name}/*"
    if form == "dotdot":
        return f"../{elsewhere.name}/*"
    if form == "dotdot-directories":
        return f"../{elsewhere.name}/"
    assert form == "dotdot-back-in"
    return "../scope/*"


@pytest.mark.parametrize("outside_exists", [True, False])
@pytest.mark.parametrize(
    "form",
    [
        "absolute",
        "root-anchored",
        "drive-relative",
        "dotdot",
        "dotdot-directories",
        "dotdot-back-in",
    ],
)
async def test_a_glob_pattern_leaving_the_scope_is_refused_without_repeating_it(
    tmp_path: Path, form: str, outside_exists: bool
) -> None:
    """095 security: the refusal names no path and is the same whether or not
    the outside folder exists."""
    scope = tmp_path / "scope"
    scope.mkdir()
    (scope / "notes.txt").write_bytes(b"hello inside\n")
    elsewhere = tmp_path / "elsewhere-q2z"
    if outside_exists:
        elsewhere.mkdir()
        (elsewhere / "x.txt").write_bytes(b"")

    (error,) = await _outputs(
        "glob_files", {"pattern": _leaving_pattern(form, elsewhere)}, scope
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert error.message == OUTSIDE_SCOPE
    assert "elsewhere-q2z" not in error.message
    assert tmp_path.name not in error.message


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_link_pointing_outside_given_as_the_path_is_refused(
    scope: Path, tool: str, make_link: Linker
) -> None:
    make_link(scope / "linked", scope.parent / "outside")

    (error,) = await _outputs(tool, {**INPUTS[tool], "path": "linked"}, scope)

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert error.message == OUTSIDE_SCOPE
    assert OUTSIDE_TEXT not in error.message


# --- links pointing inside, cycles, broken entries ---------------------------------
#
# A walk enters only real child directories: a directory link is never
# descended into by a wildcard or "**", wherever it points. A link named
# explicitly — as the path argument or as a glob's literal prefix — is the
# starting point and still works.


def _docs_and_alias(scope: Path, make_link: Linker) -> None:
    (scope / "docs").mkdir()
    (scope / "docs" / "real.txt").write_bytes(b"hello real\n")
    (scope / "work").mkdir()
    make_link(scope / "work" / "alias", scope / "docs")


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_directory_link_pointing_inside_is_not_descended(
    scope: Path, tool: str, make_link: Linker, listings: list[Path]
) -> None:
    _docs_and_alias(scope, make_link)

    whole = await _text(tool, INPUTS[tool], scope)
    whole_listed = list(listings)
    from_work = await _text(tool, {**INPUTS[tool], "path": "work"}, scope)

    # Reported once, under its real path; never through the link.
    lines = [line for line in whole.splitlines() if "real.txt" in line]
    assert [line.split(":")[0] for line in lines] == ["docs/real.txt"], whole
    assert "alias" not in whole
    assert sorted(whole_listed) == sorted(
        [scope.resolve(), (scope / "docs").resolve(), (scope / "work").resolve()]
    )
    # From "work", the link is the only way to the file: it is not taken.
    assert "real.txt" not in from_work
    assert listings[len(whole_listed) :] == [(scope / "work").resolve()]


# The name each tool reports for a file under an explicitly named inside
# link: grep and glob_files report the real scope-relative path;
# search_files reports the path under the folder it searched.
_UNDER_ALIAS = {
    "search_files": "real.txt:1: hello real",
    "grep": "docs/real.txt:1: hello real",
    "glob_files": "docs/real.txt",
}


@pytest.mark.parametrize("tool", TOOLS)
async def test_an_explicitly_named_inside_link_is_searched(
    scope: Path, tool: str, make_link: Linker
) -> None:
    _docs_and_alias(scope, make_link)

    text = await _text(tool, {**INPUTS[tool], "path": "work/alias"}, scope)

    assert text == _UNDER_ALIAS[tool]


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_working_scope_given_as_a_link_is_searched_at_its_target(
    tmp_path: Path, tool: str, make_link: Linker
) -> None:
    """The scope itself may be a link (a junction or symlink to the real
    folder): the walk starts at its target and finds real subdirectories."""
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    (real / "sub" / "inner.txt").write_bytes(b"hello inner\n")
    linked_scope = tmp_path / "linked_scope"
    make_link(linked_scope, real)

    text = await _text(tool, INPUTS[tool], linked_scope)

    assert "sub/inner.txt" in text


async def test_glob_files_with_an_inside_link_as_its_literal_prefix(
    scope: Path, make_link: Linker
) -> None:
    _docs_and_alias(scope, make_link)

    text = await _text("glob_files", {"pattern": "work/alias/*.txt"}, scope)

    assert text == "docs/real.txt"


@pytest.mark.parametrize("tool", TOOLS)
async def test_links_forming_a_cycle_are_not_entered(
    scope: Path, tool: str, make_link: Linker, listings: list[Path]
) -> None:
    (scope / "sub").mkdir()
    (scope / "sub" / "deep.txt").write_bytes(b"hello deep\n")
    make_link(scope / "sub" / "to_top", scope)
    make_link(scope / "sub" / "to_self", scope / "sub")

    text = await _text(tool, INPUTS[tool], scope)

    assert len([line for line in text.splitlines() if "notes.txt" in line]) == 1, text
    assert len([line for line in text.splitlines() if "deep.txt" in line]) == 1, text
    assert sorted(listings) == sorted([scope.resolve(), (scope / "sub").resolve()])


@pytest.mark.parametrize("size", [7, 50])
@pytest.mark.parametrize("tool", TOOLS)
async def test_cross_linked_directories_are_listed_once_and_all_files_found(
    scope: Path, tool: str, size: int, make_link: Linker, listings: list[Path]
) -> None:
    """A pnpm/yarn-workspace shape: every package links to every other. Each
    real directory is listed once, by its real path, and every file is found
    however many links lead to it."""
    names = [f"d{index:02}" for index in range(size)]
    for name in names:
        (scope / name).mkdir()
        (scope / name / "f.txt").write_bytes(b"hello f\n")
    for name in names:
        for other in names:
            if other != name:
                make_link(scope / name / f"to_{other}", scope / other)

    text = await _text(tool, INPUTS[tool], scope)

    assert len(listings) == size + 1, len(listings)
    reported = [line.split(":")[0] for line in text.splitlines() if "f.txt" in line]
    assert reported == [f"{name}/f.txt" for name in names], text


async def test_glob_work_stays_linear_when_links_lead_back_up(
    scope: Path, make_link: Linker, listings: list[Path]
) -> None:
    """Links back to the top must not multiply a glob's work per pattern
    state (``**/a/*/*/.../x.txt`` with ``a/up`` and ``b/up`` -> the top)."""
    for name in ("a", "b"):
        (scope / name).mkdir()
        make_link(scope / name / "up", scope)
    pattern = "**/a/" + "*/" * 21 + "x.txt"

    text = await _text("glob_files", {"pattern": pattern}, scope)

    assert text == f"no files match {pattern!r}"
    assert len(listings) <= 3, listings


def _looping_link(link: Path) -> None:
    """A link that points to itself, so resolving it fails."""
    if sys.platform == "win32":
        # _winapi.CreateJunction refuses a target that does not exist yet.
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(link)],
            check=True,
            capture_output=True,
        )
    else:
        os.symlink(link.name, link)


@pytest.mark.parametrize("tool", TOOLS)
async def test_dangling_and_looping_links_are_skipped(
    scope: Path, tool: str, make_link: Linker
) -> None:
    gone = scope / "gone"
    gone.mkdir()
    make_link(scope / "dangling", gone)
    gone.rmdir()
    _looping_link(scope / "loop")

    text = await _text(tool, INPUTS[tool], scope)

    assert "notes.txt" in text
    assert "dangling" not in text
    assert "loop" not in text


@pytest.fixture
def unlistable(scope: Path) -> collections.abc.Iterator[Path]:
    """A directory inside the scope that cannot be listed."""
    locked = scope / "locked"
    locked.mkdir()
    (locked / "hidden.txt").write_bytes(b"hello hidden\n")
    if sys.platform == "win32":
        everyone_list = ["icacls", str(locked), "/deny", "*S-1-1-0:(RD)"]
        if subprocess.run(everyone_list, capture_output=True).returncode != 0:
            pytest.skip("cannot deny listing a directory here")
        yield locked
        subprocess.run(
            ["icacls", str(locked), "/remove:d", "*S-1-1-0"], capture_output=True
        )
    else:
        locked.chmod(0)
        if os.access(locked, os.R_OK):
            locked.chmod(stat.S_IRWXU)
            pytest.skip("this account can list any directory")
        yield locked
        locked.chmod(stat.S_IRWXU)


@pytest.mark.parametrize("tool", TOOLS)
async def test_an_unlistable_directory_is_skipped(
    scope: Path, unlistable: Path, tool: str
) -> None:
    text = await _text(tool, INPUTS[tool], scope)

    assert "notes.txt" in text
    assert "hidden" not in text


# --- result formats for ordinary files ---------------------------------------------


async def test_search_files_reports_paths_under_the_searched_folder(
    scope: Path,
) -> None:
    """Pins the result format for ordinary files."""
    (scope / "sub").mkdir()
    (scope / "sub" / "a.txt").write_bytes(b"x\nhello sub\n")

    text = await _text("search_files", {"pattern": "hello", "path": "sub"}, scope)

    assert text == "a.txt:2: hello sub"


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("*.txt", "notes.txt"),
        ("**/*.txt", "notes.txt\nsub/a.txt\nsub/deeper/b.txt"),
        ("**/**/*.txt", "notes.txt\nsub/a.txt\nsub/deeper/b.txt"),
        ("sub/*.txt", "sub/a.txt"),
        ("sub/**/*.txt", "sub/a.txt\nsub/deeper/b.txt"),
        ("*/*.txt", "sub/a.txt"),
        ("NOTES.TXT" if sys.platform == "win32" else "notes.txt", "notes.txt"),
        ("sub/../*.txt", "notes.txt"),
        ("**", "no files match '**'"),
        ("sub/", "no files match 'sub/'"),
        # A pattern holding ".." is never repeated in the answer.
        ("..", "no files match"),
        ("sub/..", "no files match"),
        ("nosuch/../*.txt", "no files match"),
        ("notes.txt/../*.txt", "no files match"),
        ("sub/**/deeper/*.txt", "sub/deeper/b.txt"),
        ("**/deeper/*.txt", "sub/deeper/b.txt"),
        ("**/sub/**/b.txt", "sub/deeper/b.txt"),
        # Leaving the scope and coming back in (``../scope/*.txt``), where
        # Path.glob matched, is refused: see the leaving-the-scope test above.
    ],
)
async def test_glob_files_matches_like_path_glob(
    scope: Path, pattern: str, expected: str
) -> None:
    """Pins glob_files' results for ordinary files to what ``Path.glob`` gave."""
    (scope / "sub" / "deeper").mkdir(parents=True)
    (scope / "sub" / "a.txt").write_bytes(b"")
    (scope / "sub" / "deeper" / "b.txt").write_bytes(b"")
    (scope / "sub" / "c.py").write_bytes(b"")

    assert await _text("glob_files", {"pattern": pattern}, scope) == expected


@pytest.mark.skipif(
    sys.platform != "win32", reason="drive letters exist only on Windows"
)
async def test_glob_files_with_a_drive_part_mid_pattern_matches_nothing(
    scope: Path,
) -> None:
    """``Path.glob`` matched a ``D:`` part as a name, which nothing has."""
    (scope / "sub").mkdir()
    (scope / "sub" / "a.txt").write_bytes(b"")
    pattern = f"sub/{scope.resolve().drive}/*.txt"

    text = await _text("glob_files", {"pattern": pattern}, scope)

    # A drive part is never repeated in the answer.
    assert text == "no files match"


async def test_glob_files_with_a_literal_prefix_through_a_looping_link(
    scope: Path,
) -> None:
    _looping_link(scope / "loop")

    text = await _text("glob_files", {"pattern": "loop/*.txt"}, scope)

    assert text == "no files match 'loop/*.txt'"


async def test_glob_files_with_many_consecutive_double_stars_stays_cheap(
    scope: Path,
) -> None:
    """Consecutive ``**`` parts mean the same as one, as in ``Path.glob``."""
    levels = [f"l{level}" for level in range(10)]
    deep = scope.joinpath(*levels)
    deep.mkdir(parents=True)
    (deep / "x.txt").write_bytes(b"")
    # A file that does not match makes a backtracking matcher try every way of
    # spreading the path over the ``**`` parts.
    (deep / "y.txt").write_bytes(b"")
    pattern = "/".join(["**"] * 30) + "/x.txt"

    text = await _text("glob_files", {"pattern": pattern}, scope)

    assert text == "/".join(levels) + "/x.txt"


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("", "invalid glob pattern '': Unacceptable pattern: the pattern is empty"),
        ("/abs/*.txt", OUTSIDE_SCOPE),
        (
            "a**b/*.txt",
            "invalid glob pattern 'a**b/*.txt': Invalid pattern: '**' can only "
            "be an entire path component",
        ),
        # A pattern with ".." may name a place outside: it is not repeated.
        (
            "*/../elsewhere-q2z/*",
            "invalid glob pattern: Invalid pattern: '..' cannot follow a wildcard",
        ),
    ],
)
async def test_glob_files_rejects_invalid_patterns(
    scope: Path, pattern: str, expected: str
) -> None:
    (error,) = await _outputs("glob_files", {"pattern": pattern}, scope)

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert error.message == expected

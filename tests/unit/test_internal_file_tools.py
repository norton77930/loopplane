"""Unit tests for the file-tool-parity additions to the Internal Tool Adapter
(spec 033): edit_file, glob_files, and grep. All deterministic and offline.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

import loopplane.tools.internal as internal_tools
from loopplane.context import RunContext
from loopplane.events import EventSequencer
from loopplane.events.emitter import EventEmitter
from loopplane.gateway import ToolGateway
from loopplane.gateway.spi import AdapterOutput, ErrorOutput
from loopplane.model import ToolCallRequest
from loopplane.model.content import TextBlock
from loopplane.tools import InternalToolAdapter

pytestmark = pytest.mark.anyio


def _context(tmp_path: Path) -> RunContext:
    return RunContext(session_id="session-1", working_scope=tmp_path)


async def _invoke(
    adapter: InternalToolAdapter,
    name: str,
    call_input: dict[str, object],
    context: RunContext,
) -> list[AdapterOutput]:
    return [output async for output in adapter.invoke(name, call_input, context)]


# --- read_file refuses content that is not text (095 maintainer ruling) -------

NOT_TEXT = "This file is not text (not valid UTF-8), so it was not read."


async def test_read_file_refuses_a_file_that_is_not_utf8(tmp_path: Path) -> None:
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\xff\xfe\x89PNG")
    adapter = InternalToolAdapter()

    outputs = await _invoke(
        adapter, "read_file", {"path": "blob.bin"}, _context(tmp_path)
    )

    (error,) = outputs
    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert error.message == NOT_TEXT


@pytest.mark.parametrize(
    "data",
    [
        b"plain ascii\nsecond line\n",
        "multi-byte: café 中文 ✓\n".encode(),
        b"\xef\xbb\xbfstarts with a byte order mark\n",
        b"",
        ("x" * 200_000 + "é").encode(),
    ],
    ids=["ascii", "multi-byte", "bom", "empty", "large"],
)
async def test_read_file_returns_valid_utf8_unchanged(
    tmp_path: Path, data: bytes
) -> None:
    (tmp_path / "doc.txt").write_bytes(data)
    adapter = InternalToolAdapter()

    outputs = await _invoke(
        adapter, "read_file", {"path": "doc.txt"}, _context(tmp_path)
    )

    (block,) = outputs
    assert isinstance(block, TextBlock)
    assert block.text == data.decode("utf-8")


async def test_edit_file_on_a_non_utf8_file_leaves_its_bytes_unchanged(
    tmp_path: Path,
) -> None:
    original = b"caf\xe9 in latin-1\n"  # not valid UTF-8
    target = tmp_path / "doc.txt"
    target.write_bytes(original)
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(adapter, "read_file", {"path": "doc.txt"}, context)
    (error,) = await _invoke(
        adapter,
        "edit_file",
        {"path": "doc.txt", "old_string": "latin", "new_string": "LATIN"},
        context,
    )

    assert isinstance(error, ErrorOutput)
    assert target.read_bytes() == original


async def test_edit_file_after_a_refused_read_refuses_with_the_sentence(
    tmp_path: Path,
) -> None:
    """The refused read is recorded, so the edit passes the stale-read check
    and its own guard refuses: decoding with replacement and writing back
    would corrupt the file."""
    original = b"caf\xe9 in latin-1\n"
    target = tmp_path / "doc.txt"
    target.write_bytes(original)
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(adapter, "read_file", {"path": "doc.txt"}, context)
    (error,) = await _invoke(
        adapter,
        "edit_file",
        {"path": "doc.txt", "old_string": "latin", "new_string": "LATIN"},
        context,
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert error.message == NOT_TEXT
    assert target.read_bytes() == original


async def test_write_file_may_replace_a_binary_file_after_a_refused_read(
    tmp_path: Path,
) -> None:
    """The refused read is recorded with the bytes' digest: a model told the
    file is not text that then replaces it is neither blind nor stale."""
    target = tmp_path / "blob.bin"
    target.write_bytes(b"\x00\x01\xff\xfe\x89PNG")
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(adapter, "read_file", {"path": "blob.bin"}, context)
    outputs = await _invoke(
        adapter, "write_file", {"path": "blob.bin", "content": "now text"}, context
    )

    assert not any(isinstance(output, ErrorOutput) for output in outputs), outputs
    assert target.read_bytes() == b"now text"


async def test_write_file_after_a_refused_read_is_stale_once_the_file_changes(
    tmp_path: Path,
) -> None:
    target = tmp_path / "blob.bin"
    target.write_bytes(b"\x00\x01\xff\xfe\x89PNG")
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(adapter, "read_file", {"path": "blob.bin"}, context)
    target.write_bytes(b"\x00\x01\xff\xfe\x89PNG changed")
    (error,) = await _invoke(
        adapter, "write_file", {"path": "blob.bin", "content": "x"}, context
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert "changed since" in error.message
    assert target.read_bytes() == b"\x00\x01\xff\xfe\x89PNG changed"


async def test_write_file_over_a_binary_file_never_read_is_refused(
    tmp_path: Path,
) -> None:
    target = tmp_path / "blob.bin"
    target.write_bytes(b"\x00\x01\xff\xfe\x89PNG")
    adapter = InternalToolAdapter()

    (error,) = await _invoke(
        adapter,
        "write_file",
        {"path": "blob.bin", "content": "x"},
        _context(tmp_path),
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert "was not read" in error.message
    assert target.read_bytes() == b"\x00\x01\xff\xfe\x89PNG"


# --- writes put exactly the computed text's UTF-8 bytes on disk ----------------
#
# No newline translation on any platform (Path.write_text turned "\n" into
# "\r\n" on Windows), and the recorded digest is of the bytes on disk.


async def _read_then_edit(
    tmp_path: Path, data: bytes, *edits: tuple[str, str]
) -> tuple[list[list[AdapterOutput]], bytes]:
    target = tmp_path / "doc.txt"
    target.write_bytes(data)
    adapter = InternalToolAdapter()
    context = _context(tmp_path)
    await _invoke(adapter, "read_file", {"path": "doc.txt"}, context)
    results = [
        await _invoke(
            adapter,
            "edit_file",
            {"path": "doc.txt", "old_string": old, "new_string": new},
            context,
        )
        for old, new in edits
    ]
    return results, target.read_bytes()


def _all_succeeded(results: list[list[AdapterOutput]]) -> bool:
    return all(
        not isinstance(output, ErrorOutput) for outputs in results for output in outputs
    )


async def test_edit_file_keeps_crlf_line_endings(tmp_path: Path) -> None:
    results, data = await _read_then_edit(tmp_path, b"a\r\nb\r\n", ("a", "A"))

    assert _all_succeeded(results), results
    assert data == b"A\r\nb\r\n"


async def test_a_second_edit_of_a_crlf_file_without_a_re_read_succeeds(
    tmp_path: Path,
) -> None:
    results, data = await _read_then_edit(
        tmp_path, b"a\r\nb\r\n", ("a", "A"), ("b", "B")
    )

    assert _all_succeeded(results), results
    assert data == b"A\r\nB\r\n"


async def test_edit_file_keeps_an_lf_file_lf(tmp_path: Path) -> None:
    results, data = await _read_then_edit(tmp_path, b"a\nb\n", ("a", "A"))

    assert _all_succeeded(results), results
    assert data == b"A\nb\n"


async def test_edit_file_keeps_mixed_line_endings_outside_the_replaced_span(
    tmp_path: Path,
) -> None:
    results, data = await _read_then_edit(
        tmp_path, b"one\r\ntwo\nthree\rfour\r\n", ("two", "TWO")
    )

    assert _all_succeeded(results), results
    assert data == b"one\r\nTWO\nthree\rfour\r\n"


async def test_edit_file_writes_a_new_string_newline_as_given(tmp_path: Path) -> None:
    results, data = await _read_then_edit(tmp_path, b"a\r\nb\r\n", ("a", "a1\na2"))

    assert _all_succeeded(results), results
    assert data == b"a1\na2\r\nb\r\n"


async def test_edit_file_keeps_a_bom_and_a_missing_final_newline(
    tmp_path: Path,
) -> None:
    results, data = await _read_then_edit(tmp_path, b"\xef\xbb\xbfa\r\nb", ("b", "B"))

    assert _all_succeeded(results), results
    assert data == b"\xef\xbb\xbfa\r\nB"


@pytest.mark.parametrize(
    ("content", "expected"),
    [("x\ny\n", b"x\ny\n"), ("x\r\ny", b"x\r\ny"), ("café\n", b"caf\xc3\xa9\n")],
    ids=["lf", "crlf", "multi-byte"],
)
async def test_write_file_writes_the_content_newlines(
    tmp_path: Path, content: str, expected: bytes
) -> None:
    adapter = InternalToolAdapter()

    outputs = await _invoke(
        adapter,
        "write_file",
        {"path": "new.txt", "content": content},
        _context(tmp_path),
    )

    assert not any(isinstance(output, ErrorOutput) for output in outputs), outputs
    assert (tmp_path / "new.txt").read_bytes() == expected


async def test_write_file_then_edit_file_without_a_read(tmp_path: Path) -> None:
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(
        adapter, "write_file", {"path": "new.txt", "content": "x\ny\n"}, context
    )
    outputs = await _invoke(
        adapter,
        "edit_file",
        {"path": "new.txt", "old_string": "y", "new_string": "Y"},
        context,
    )

    assert not any(isinstance(output, ErrorOutput) for output in outputs), outputs
    assert (tmp_path / "new.txt").read_bytes() == b"x\nY\n"


async def test_two_notebook_edits_without_a_re_read_keep_lf(tmp_path: Path) -> None:
    notebook = {
        "cells": [{"cell_type": "code", "source": "a", "metadata": {}, "outputs": []}],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    target = tmp_path / "nb.ipynb"
    target.write_bytes(json.dumps(notebook, indent=1).encode("utf-8") + b"\n")
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(adapter, "read_file", {"path": "nb.ipynb"}, context)
    results = [
        await _invoke(
            adapter,
            "notebook_edit",
            {"path": "nb.ipynb", "mode": "replace", "index": 0, "source": source},
            context,
        )
        for source in ("b", "c")
    ]

    assert _all_succeeded(results), results
    data = target.read_bytes()
    assert b"\r" not in data
    assert json.loads(data)["cells"][0]["source"] == "c"


# --- edit_file (US1) ----------------------------------------------------------


async def test_edit_file_replaces_unique_occurrence_after_read(tmp_path: Path) -> None:
    (tmp_path / "doc.txt").write_text("alpha beta gamma", encoding="utf-8")
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(adapter, "read_file", {"path": "doc.txt"}, context)
    outputs = await _invoke(
        adapter,
        "edit_file",
        {"path": "doc.txt", "old_string": "beta", "new_string": "BETA"},
        context,
    )

    assert all(not isinstance(output, ErrorOutput) for output in outputs)
    assert (tmp_path / "doc.txt").read_text("utf-8") == "alpha BETA gamma"


async def test_edit_file_refreshes_digest_for_a_second_edit(tmp_path: Path) -> None:
    (tmp_path / "doc.txt").write_text("one two three", encoding="utf-8")
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(adapter, "read_file", {"path": "doc.txt"}, context)
    await _invoke(
        adapter,
        "edit_file",
        {"path": "doc.txt", "old_string": "one", "new_string": "ONE"},
        context,
    )
    # A second edit without an intervening read must still succeed because the
    # first edit refreshed the recorded digest.
    outputs = await _invoke(
        adapter,
        "edit_file",
        {"path": "doc.txt", "old_string": "three", "new_string": "THREE"},
        context,
    )

    assert all(not isinstance(output, ErrorOutput) for output in outputs)
    assert (tmp_path / "doc.txt").read_text("utf-8") == "ONE two THREE"


async def test_edit_file_without_a_read_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "doc.txt").write_text("original", encoding="utf-8")
    adapter = InternalToolAdapter()

    (error,) = await _invoke(
        adapter,
        "edit_file",
        {"path": "doc.txt", "old_string": "original", "new_string": "changed"},
        _context(tmp_path),
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert (tmp_path / "doc.txt").read_text("utf-8") == "original"


async def test_edit_file_after_external_change_is_rejected(tmp_path: Path) -> None:
    target = tmp_path / "doc.txt"
    target.write_text("v1 content", encoding="utf-8")
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(adapter, "read_file", {"path": "doc.txt"}, context)
    target.write_text("v1 content changed", encoding="utf-8")
    (error,) = await _invoke(
        adapter,
        "edit_file",
        {"path": "doc.txt", "old_string": "content", "new_string": "CONTENT"},
        context,
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert "changed since" in error.message


async def test_edit_file_missing_old_string_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "doc.txt").write_text("hello world", encoding="utf-8")
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(adapter, "read_file", {"path": "doc.txt"}, context)
    (error,) = await _invoke(
        adapter,
        "edit_file",
        {"path": "doc.txt", "old_string": "absent", "new_string": "x"},
        context,
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert (tmp_path / "doc.txt").read_text("utf-8") == "hello world"


async def test_edit_file_non_unique_old_string_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "doc.txt").write_text("foo\nfoo\n", encoding="utf-8")
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(adapter, "read_file", {"path": "doc.txt"}, context)
    (error,) = await _invoke(
        adapter,
        "edit_file",
        {"path": "doc.txt", "old_string": "foo", "new_string": "bar"},
        context,
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"
    assert (tmp_path / "doc.txt").read_text("utf-8") == "foo\nfoo\n"


async def test_edit_file_identical_strings_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "doc.txt").write_text("keep me", encoding="utf-8")
    adapter = InternalToolAdapter()
    context = _context(tmp_path)

    await _invoke(adapter, "read_file", {"path": "doc.txt"}, context)
    (error,) = await _invoke(
        adapter,
        "edit_file",
        {"path": "doc.txt", "old_string": "keep", "new_string": "keep"},
        context,
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"


async def test_edit_file_path_escape_is_rejected(tmp_path: Path) -> None:
    adapter = InternalToolAdapter()
    (error,) = await _invoke(
        adapter,
        "edit_file",
        {"path": "../outside.txt", "old_string": "a", "new_string": "b"},
        _context(tmp_path),
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"


async def test_edit_file_nonexistent_file_is_an_error(tmp_path: Path) -> None:
    adapter = InternalToolAdapter()
    (error,) = await _invoke(
        adapter,
        "edit_file",
        {"path": "ghost.txt", "old_string": "a", "new_string": "b"},
        _context(tmp_path),
    )

    assert isinstance(error, ErrorOutput)


# --- glob_files (US2) ---------------------------------------------------------


async def test_glob_files_returns_matching_relative_paths(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("", encoding="utf-8")
    (tmp_path / "c.txt").write_text("", encoding="utf-8")
    adapter = InternalToolAdapter()

    (block,) = await _invoke(
        adapter, "glob_files", {"pattern": "**/*.py"}, _context(tmp_path)
    )

    assert isinstance(block, TextBlock)
    assert "a.py" in block.text
    assert "sub/b.py" in block.text
    assert "c.txt" not in block.text


async def test_glob_files_excludes_directories(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    adapter = InternalToolAdapter()

    (block,) = await _invoke(
        adapter, "glob_files", {"pattern": "*"}, _context(tmp_path)
    )

    assert isinstance(block, TextBlock)
    assert "a.txt" in block.text
    # "sub" is a directory and must not be listed.
    assert not any(line.strip() == "sub" for line in block.text.splitlines())


async def test_glob_files_no_match_is_not_an_error(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("", encoding="utf-8")
    adapter = InternalToolAdapter()

    (block,) = await _invoke(
        adapter, "glob_files", {"pattern": "**/*.rs"}, _context(tmp_path)
    )

    assert isinstance(block, TextBlock)
    assert not isinstance(block, ErrorOutput)


async def test_glob_files_path_escape_is_rejected(tmp_path: Path) -> None:
    adapter = InternalToolAdapter()
    (error,) = await _invoke(
        adapter,
        "glob_files",
        {"pattern": "*", "path": ".."},
        _context(tmp_path),
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"


# --- grep (US3) ---------------------------------------------------------------


async def test_grep_content_mode_returns_lines(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("alpha NEEDLE here\nbeta", encoding="utf-8")
    adapter = InternalToolAdapter()

    (block,) = await _invoke(adapter, "grep", {"pattern": "N.+LE"}, _context(tmp_path))

    assert isinstance(block, TextBlock)
    assert "a.txt:1" in block.text
    assert "NEEDLE" in block.text


async def test_grep_defaults_to_content_mode(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("match here", encoding="utf-8")
    adapter = InternalToolAdapter()

    (block,) = await _invoke(adapter, "grep", {"pattern": "match"}, _context(tmp_path))

    assert isinstance(block, TextBlock)
    assert "a.txt:1" in block.text


async def test_grep_files_with_matches_mode(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("needle", encoding="utf-8")
    (tmp_path / "b.txt").write_text("needle needle", encoding="utf-8")
    (tmp_path / "c.txt").write_text("nothing", encoding="utf-8")
    adapter = InternalToolAdapter()

    (block,) = await _invoke(
        adapter,
        "grep",
        {"pattern": "needle", "output_mode": "files_with_matches"},
        _context(tmp_path),
    )

    assert isinstance(block, TextBlock)
    assert "a.txt" in block.text
    assert "b.txt" in block.text
    assert "c.txt" not in block.text
    # No line numbers in files_with_matches mode.
    assert ":1:" not in block.text


async def test_grep_count_mode(tmp_path: Path) -> None:
    # count = number of matching lines per file (ripgrep -c convention), so two
    # matching lines yield 2 even though only one keyword appears per line.
    (tmp_path / "b.txt").write_text("needle\nneedle\n", encoding="utf-8")
    adapter = InternalToolAdapter()

    (block,) = await _invoke(
        adapter,
        "grep",
        {"pattern": "needle", "output_mode": "count"},
        _context(tmp_path),
    )

    assert isinstance(block, TextBlock)
    assert "b.txt: 2" in block.text


async def test_grep_invalid_regex_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    adapter = InternalToolAdapter()

    (error,) = await _invoke(
        adapter, "grep", {"pattern": "([unterminated"}, _context(tmp_path)
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"


async def test_grep_invalid_output_mode_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    adapter = InternalToolAdapter()

    (error,) = await _invoke(
        adapter,
        "grep",
        {"pattern": "x", "output_mode": "bogus"},
        _context(tmp_path),
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"


async def test_grep_path_escape_is_rejected(tmp_path: Path) -> None:
    adapter = InternalToolAdapter()
    (error,) = await _invoke(
        adapter,
        "grep",
        {"pattern": "x", "path": "../.."},
        _context(tmp_path),
    )

    assert isinstance(error, ErrorOutput)
    assert error.category == "validation"


async def test_grep_no_match_is_not_an_error(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("alpha", encoding="utf-8")
    adapter = InternalToolAdapter()

    (block,) = await _invoke(adapter, "grep", {"pattern": "zzz"}, _context(tmp_path))

    assert isinstance(block, TextBlock)
    assert not isinstance(block, ErrorOutput)


# --- error messages carry no host path or OS text (095, security) -------------

# A distinctive scope folder name: matched as a short fragment, because escaping
# (repr, JSON) can hide a whole path while the name still shows.
_SCOPE_NAME = "wsroot-k7q"
OUTSIDE_SCOPE = "path resolves outside the working scope"


def _scope(tmp_path: Path) -> Path:
    scope = tmp_path / _SCOPE_NAME
    scope.mkdir()
    return scope


def _only_error(outputs: list[AdapterOutput]) -> ErrorOutput:
    (error,) = outputs
    assert isinstance(error, ErrorOutput)
    return error


def _assert_no_host_path(message: str, scope: Path) -> None:
    assert str(scope) not in message
    assert _SCOPE_NAME not in message
    assert scope.parent.name not in message


async def test_reading_a_missing_file_names_a_fixed_reason(tmp_path: Path) -> None:
    scope = _scope(tmp_path)
    error = _only_error(
        await _invoke(
            InternalToolAdapter(), "read_file", {"path": "missing.txt"}, _context(scope)
        )
    )

    assert error.message == "cannot read missing.txt: no such file or directory"
    _assert_no_host_path(error.message, scope)


@pytest.mark.parametrize("tool", ["read_file", "write_file", "undo_file"])
@pytest.mark.parametrize("form", ["absolute", "dotdot"])
async def test_a_path_outside_the_scope_is_refused_without_repeating_it(
    tmp_path: Path, tool: str, form: str
) -> None:
    scope = _scope(tmp_path)
    outside = tmp_path / "elsewhere-q2z.txt"
    raw = str(outside) if form == "absolute" else "../elsewhere-q2z.txt"
    call_input: dict[str, object] = {"path": raw, "content": "x"}

    error = _only_error(
        await _invoke(
            InternalToolAdapter(max_file_snapshots=2),
            tool,
            call_input,
            _context(scope),
        )
    )

    assert error.category == "validation"
    assert error.message == OUTSIDE_SCOPE
    assert "elsewhere-q2z" not in error.message
    _assert_no_host_path(error.message, scope)


async def test_a_write_whose_parent_is_a_file_names_a_fixed_reason(
    tmp_path: Path,
) -> None:
    scope = _scope(tmp_path)
    (scope / "sub").write_text("a file where a folder is expected", encoding="utf-8")

    error = _only_error(
        await _invoke(
            InternalToolAdapter(),
            "write_file",
            {"path": "sub/new.txt", "content": "x"},
            _context(scope),
        )
    )

    assert error.message == "cannot write sub/new.txt: a file already exists there"
    _assert_no_host_path(error.message, scope)


async def test_a_write_over_a_read_file_now_a_folder_names_a_fixed_reason(
    tmp_path: Path,
) -> None:
    scope = _scope(tmp_path)
    (scope / "f.txt").write_text("v1", encoding="utf-8")
    adapter = InternalToolAdapter()
    context = _context(scope)
    await _invoke(adapter, "read_file", {"path": "f.txt"}, context)
    (scope / "f.txt").unlink()
    (scope / "f.txt").mkdir()

    error = _only_error(
        await _invoke(
            adapter, "write_file", {"path": "f.txt", "content": "v2"}, context
        )
    )

    # Windows reports reading a folder as access denied; POSIX as a directory.
    assert error.message in {
        "cannot write f.txt: permission denied",
        "cannot write f.txt: it is a directory",
    }
    _assert_no_host_path(error.message, scope)


async def test_an_edit_after_the_parent_was_removed_names_a_fixed_reason(
    tmp_path: Path,
) -> None:
    import shutil

    scope = _scope(tmp_path)
    (scope / "sub").mkdir()
    (scope / "sub" / "f.txt").write_text("alpha", encoding="utf-8")
    adapter = InternalToolAdapter()
    context = _context(scope)
    await _invoke(adapter, "read_file", {"path": "sub/f.txt"}, context)
    shutil.rmtree(scope / "sub")

    error = _only_error(
        await _invoke(
            adapter,
            "edit_file",
            {"path": "sub/f.txt", "old_string": "alpha", "new_string": "beta"},
            context,
        )
    )

    assert error.message == "cannot edit sub/f.txt: no such file or directory"
    _assert_no_host_path(error.message, scope)


_RUNS_AS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
_skip_as_root = pytest.mark.skipif(_RUNS_AS_ROOT, reason="root writes read-only files")


@_skip_as_root
async def test_an_edit_of_a_read_only_file_names_a_fixed_reason(
    tmp_path: Path,
) -> None:
    import stat

    scope = _scope(tmp_path)
    target = scope / "f.txt"
    target.write_text("alpha", encoding="utf-8")
    adapter = InternalToolAdapter()
    context = _context(scope)
    await _invoke(adapter, "read_file", {"path": "f.txt"}, context)
    os.chmod(target, stat.S_IREAD)
    try:
        error = _only_error(
            await _invoke(
                adapter,
                "edit_file",
                {"path": "f.txt", "old_string": "alpha", "new_string": "beta"},
                context,
            )
        )
    finally:
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)

    assert error.message == "cannot edit f.txt: permission denied"
    _assert_no_host_path(error.message, scope)


async def test_editing_a_missing_notebook_names_a_fixed_reason(tmp_path: Path) -> None:
    scope = _scope(tmp_path)
    error = _only_error(
        await _invoke(
            InternalToolAdapter(),
            "notebook_edit",
            {"path": "nb.ipynb", "mode": "delete", "index": 0},
            _context(scope),
        )
    )

    assert error.message == "cannot edit nb.ipynb: no such file or directory"
    _assert_no_host_path(error.message, scope)


@_skip_as_root
async def test_writing_a_read_only_notebook_names_a_fixed_reason(
    tmp_path: Path,
) -> None:
    import stat

    scope = _scope(tmp_path)
    target = scope / "nb.ipynb"
    notebook = {"cells": [{"cell_type": "code", "source": "a", "metadata": {}}]}
    target.write_text(json.dumps(notebook), encoding="utf-8")
    adapter = InternalToolAdapter()
    context = _context(scope)
    await _invoke(adapter, "read_file", {"path": "nb.ipynb"}, context)
    os.chmod(target, stat.S_IREAD)
    try:
        error = _only_error(
            await _invoke(
                adapter,
                "notebook_edit",
                {"path": "nb.ipynb", "mode": "replace", "index": 0, "source": "b"},
                context,
            )
        )
    finally:
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)

    assert error.message == "cannot write nb.ipynb: permission denied"
    _assert_no_host_path(error.message, scope)


class _FailingExecutor:
    """A command executor whose spawn fails the way a vanished folder does."""

    def __init__(self, cwd_text: str) -> None:
        self._cwd_text = cwd_text

    async def run(self, command: str, *, cwd: Path) -> object:
        raise FileNotFoundError(2, "No such file or directory", self._cwd_text)


async def test_a_command_that_cannot_start_names_a_fixed_reason(
    tmp_path: Path,
) -> None:
    scope = _scope(tmp_path)
    adapter = InternalToolAdapter(command_executor=_FailingExecutor(str(scope)))

    error = _only_error(
        await _invoke(adapter, "run_command", {"command": "ls"}, _context(scope))
    )

    assert error.message == "cannot run command: no such file or directory"
    _assert_no_host_path(error.message, scope)


def _io_error(path: object) -> OSError:
    """An OSError no reason names, carrying a path in its text."""
    import errno

    return OSError(errno.EIO, "Input/output error", str(path))


async def test_an_unclassified_read_error_names_the_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scope = _scope(tmp_path)
    (scope / "f.txt").write_bytes(b"alpha")

    def failing_read(self: Path) -> bytes:
        raise _io_error(self)

    monkeypatch.setattr(Path, "read_bytes", failing_read)
    error = _only_error(
        await _invoke(
            InternalToolAdapter(), "read_file", {"path": "f.txt"}, _context(scope)
        )
    )

    assert error.message == "cannot read f.txt: the file could not be read"
    _assert_no_host_path(error.message, scope)


async def test_an_unclassified_write_error_names_the_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scope = _scope(tmp_path)

    def failing_write(self: Path, data: bytes) -> int:
        raise _io_error(self)

    monkeypatch.setattr(Path, "write_bytes", failing_write)
    error = _only_error(
        await _invoke(
            InternalToolAdapter(),
            "write_file",
            {"path": "new.txt", "content": "x"},
            _context(scope),
        )
    )

    assert error.message == "cannot write new.txt: the file could not be written"
    _assert_no_host_path(error.message, scope)


_EDIT = {"path": "f.txt", "old_string": "alpha", "new_string": "beta"}
_NOTEBOOK_EDIT = {"path": "nb.ipynb", "mode": "replace", "index": 0, "source": "b"}

# site: (method that fails, preparation, tool, input, expected message)
_FALLBACK_SITES: dict[str, tuple[str, str, str, dict[str, object], str]] = {
    "write_file prior read": (
        "read_bytes",
        "read",
        "write_file",
        {"path": "f.txt", "content": "beta"},
        "cannot write f.txt: the file could not be read",
    ),
    "edit_file read": (
        "read_bytes",
        "none",
        "edit_file",
        _EDIT,
        "cannot edit f.txt: the file could not be read",
    ),
    "edit_file write": (
        "write_bytes",
        "read",
        "edit_file",
        _EDIT,
        "cannot edit f.txt: the file could not be written",
    ),
    "notebook_edit read": (
        "read_bytes",
        "none",
        "notebook_edit",
        _NOTEBOOK_EDIT,
        "cannot edit nb.ipynb: the file could not be read",
    ),
    "notebook_edit write": (
        "write_bytes",
        "read",
        "notebook_edit",
        _NOTEBOOK_EDIT,
        "cannot write nb.ipynb: the file could not be written",
    ),
    "undo_file": (
        "write_bytes",
        "snapshot",
        "undo_file",
        {"path": "f.txt"},
        "cannot undo f.txt: the file could not be written",
    ),
}


@pytest.mark.parametrize("site", sorted(_FALLBACK_SITES))
async def test_an_unclassified_error_at_each_file_site_names_the_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, site: str
) -> None:
    method, preparation, tool, call_input, expected = _FALLBACK_SITES[site]
    scope = _scope(tmp_path)
    (scope / "f.txt").write_bytes(b"alpha")
    notebook = {"cells": [{"cell_type": "code", "source": "a", "metadata": {}}]}
    (scope / "nb.ipynb").write_text(json.dumps(notebook), encoding="utf-8")
    adapter = InternalToolAdapter(max_file_snapshots=2)
    context = _context(scope)
    path = str(call_input["path"])
    if preparation in ("read", "snapshot"):
        await _invoke(adapter, "read_file", {"path": path}, context)
    if preparation == "snapshot":
        await _invoke(adapter, "write_file", {"path": path, "content": "v2"}, context)

    def failing(self: Path, *args: object) -> object:
        raise _io_error(self)

    monkeypatch.setattr(Path, method, failing)
    error = _only_error(await _invoke(adapter, tool, call_input, context))

    assert error.message == expected
    _assert_no_host_path(error.message, scope)


class _UnclassifiedFailingExecutor:
    def __init__(self, cwd_text: str) -> None:
        self._cwd_text = cwd_text

    async def run(self, command: str, *, cwd: Path) -> object:
        raise _io_error(self._cwd_text)


async def test_an_unclassified_command_start_error_names_the_fallback(
    tmp_path: Path,
) -> None:
    scope = _scope(tmp_path)
    executor = _UnclassifiedFailingExecutor(str(scope))
    adapter = InternalToolAdapter(command_executor=executor)

    error = _only_error(
        await _invoke(adapter, "run_command", {"command": "ls"}, _context(scope))
    )

    assert error.message == "cannot run command: the command could not be started"
    _assert_no_host_path(error.message, scope)


async def test_a_path_with_a_lone_surrogate_names_no_host_path(
    tmp_path: Path,
) -> None:
    """The message repeats the in-scope input and names nothing of the host."""
    scope = _scope(tmp_path)
    error = _only_error(
        await _invoke(
            InternalToolAdapter(),
            "read_file",
            {"path": "a\udc80b.txt"},
            _context(scope),
        )
    )

    assert error.message == "cannot read a\udc80b.txt: no such file or directory"
    _assert_no_host_path(error.message, scope)


# --- a cancel reaches a tree walk that is still going (#68) --------------------


@pytest.mark.parametrize(
    ("tool", "call_input"),
    [
        ("grep", {"pattern": "needle"}),
        ("search_files", {"pattern": "needle"}),
        ("glob_files", {"pattern": "**/*.txt"}),
    ],
)
async def test_a_tree_walk_stops_when_the_run_is_cancelled_mid_walk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    call_input: dict[str, object],
) -> None:
    # Nothing matches the content patterns, so a walk nobody stops reads all
    # 200 files; the glob matches each one but stops at its match limit.
    for index in range(200):
        (tmp_path / f"f{index:03}.txt").write_text("hay", encoding="utf-8")
    context = _context(tmp_path)
    real_walk = internal_tools._walk_scope
    walked: list[object] = []

    def walk_then_cancel(
        *args: Any, **kwargs: Any
    ) -> Iterator[tuple[Path, Path] | None]:
        for item in real_walk(*args, **kwargs):
            walked.append(item)
            if len(walked) == 5:
                context.cancellation.set()  # Stop pressed while the walk goes on
            yield item

    monkeypatch.setattr(internal_tools, "_walk_scope", walk_then_cancel)
    gateway = ToolGateway()
    gateway.register_adapter(InternalToolAdapter())

    (result,) = await gateway.execute_batch(
        [ToolCallRequest(call_id="c1", tool_name=tool, input=call_input)],
        parallel=False,
        context=context,
        emitter=EventEmitter(
            session_id="session-1", sequencer=EventSequencer(), sink=_discard
        ),
    )

    assert len(walked) < 20, f"{tool} kept walking the tree after the cancel"
    assert result.outcome == "failure"
    assert result.outputs == []
    assert result.error is not None
    assert "cancelled" in result.error.reason


async def _discard(event: object) -> None:
    return None


async def test_glob_walk_with_no_match_stops_on_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A glob that matches nothing yields no file, so only a yield per visited
    # entry lets the cancel reach it.
    for index in range(200):
        (tmp_path / f"f{index:03}.txt").write_text("hay", encoding="utf-8")
    context = _context(tmp_path)
    seen: list[int] = []
    real = internal_tools._GlobPattern.accepts

    def accepts(self: Any, state: Any) -> bool:
        seen.append(1)
        if len(seen) == 5:
            context.cancellation.set()
        return real(self, state)  # type: ignore[no-any-return]

    monkeypatch.setattr(internal_tools._GlobPattern, "accepts", accepts)
    gateway = ToolGateway()
    gateway.register_adapter(InternalToolAdapter())

    (result,) = await gateway.execute_batch(
        [
            ToolCallRequest(
                call_id="c1", tool_name="glob_files", input={"pattern": "**/*.md"}
            )
        ],
        parallel=False,
        context=context,
        emitter=EventEmitter(
            session_id="session-1", sequencer=EventSequencer(), sink=_discard
        ),
    )

    assert len(seen) < 20
    assert result.outcome == "failure"


async def test_listing_one_huge_directory_stops_on_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No entry has been visited yet: the cancel comes while the directory is listed.
    for index in range(100):
        (tmp_path / f"f{index:03}.txt").write_text("hay", encoding="utf-8")
    context = _context(tmp_path)
    listed: list[str] = []
    real_scandir = os.scandir

    @contextmanager
    def scandir(path: Path) -> Iterator[Iterator[os.DirEntry[str]]]:
        def entries() -> Iterator[os.DirEntry[str]]:
            for entry in found:
                listed.append(entry.name)
                if len(listed) == 15:
                    context.cancellation.set()
                yield entry

        with real_scandir(path) as found:
            yield entries()

    monkeypatch.setattr(internal_tools, "_LISTING_STEP", 10, raising=False)
    monkeypatch.setattr(os, "scandir", scandir)
    gateway = ToolGateway()
    gateway.register_adapter(InternalToolAdapter())

    (result,) = await gateway.execute_batch(
        [
            ToolCallRequest(
                call_id="c1", tool_name="search_files", input={"pattern": "needle"}
            )
        ],
        parallel=False,
        context=context,
        emitter=EventEmitter(
            session_id="session-1", sequencer=EventSequencer(), sink=_discard
        ),
    )

    assert 15 <= len(listed) < 50
    assert result.outcome == "failure"


@pytest.mark.parametrize("step", [1, 4, 1000])
def test_listing_in_steps_keeps_the_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: int
) -> None:
    monkeypatch.setattr(internal_tools, "_LISTING_STEP", step, raising=False)
    (tmp_path / "m").mkdir()
    for name in ("b", "B2", "a10", "a9", "é", "z.txt", "m/2", "m/1", "m/3", "_", "~"):
        (tmp_path / name).write_text("", encoding="utf-8")

    walked = [hit[0] for hit in internal_tools._walk_scope(tmp_path, tmp_path) if hit]

    assert walked == sorted(path for path in tmp_path.rglob("*") if path.is_file())


# --- the precheck gives the refusal invoke would give (ADR 0024 D4, D5) -------

_NOTEBOOK = '{"cells": [{"cell_type": "code", "source": "a"}]}'


@pytest.mark.parametrize(
    ("tool", "call_input"),
    [
        ("write_file", {"path": "../x.txt", "content": "x"}),
        ("write_file", {"path": "unread.txt", "content": "x"}),
        ("write_file", {"path": "changed.txt", "content": "x"}),
        ("edit_file", {"path": "../x.txt", "old_string": "a", "new_string": "b"}),
        ("edit_file", {"path": "read.txt", "old_string": "a", "new_string": "a"}),
        ("edit_file", {"path": "none.txt", "old_string": "a", "new_string": "b"}),
        ("edit_file", {"path": "unread.txt", "old_string": "a", "new_string": "b"}),
        ("edit_file", {"path": "changed.txt", "old_string": "a", "new_string": "b"}),
        ("edit_file", {"path": "read.txt", "old_string": "z", "new_string": "b"}),
        ("edit_file", {"path": "read.txt", "old_string": "a", "new_string": "b"}),
        ("notebook_edit", {"path": "../n.ipynb", "mode": "delete", "index": 0}),
        ("notebook_edit", {"path": "changed.txt", "mode": "delete", "index": 0}),
        ("notebook_edit", {"path": "read.txt", "mode": "delete", "index": 0}),
        ("notebook_edit", {"path": "n.ipynb", "mode": "delete", "index": 9}),
        ("notebook_edit", {"path": "n.ipynb", "mode": "insert", "index": 0}),
        ("read_file", {"path": "../x.txt"}),
        ("search_files", {"path": "..", "pattern": "x"}),
        ("glob_files", {"path": "..", "pattern": "*"}),
        ("glob_files", {"pattern": "../*"}),
        ("glob_files", {"pattern": "../scope/*"}),
        ("glob_files", {"pattern": "nosuch/../../*"}),
        ("glob_files", {"pattern": "/etc/*"}),
        ("glob_files", {"pattern": "C:/x/*" if os.name == "nt" else "//x/*"}),
        ("glob_files", {"pattern": "a**b/*"}),
        ("grep", {"path": "..", "pattern": "x"}),
    ],
)
async def test_the_precheck_refuses_with_the_words_of_invoke(
    tmp_path: Path, tool: str, call_input: dict[str, object]
) -> None:
    scope = tmp_path / "scope"
    scope.mkdir()
    for name in ("read.txt", "unread.txt", "changed.txt"):
        (scope / name).write_text("a a", "utf-8")
    (scope / "n.ipynb").write_text(_NOTEBOOK, "utf-8")
    adapter = InternalToolAdapter()
    context = _context(scope)
    for name in ("read.txt", "changed.txt", "n.ipynb"):
        await _invoke(adapter, "read_file", {"path": name}, context)
    (scope / "changed.txt").write_text("someone else", "utf-8")
    before = {path.name: path.read_bytes() for path in scope.iterdir()}

    refused = await adapter.precheck(tool, call_input, context)

    assert isinstance(refused, ErrorOutput)
    assert await _invoke(adapter, tool, call_input, context) == [refused]
    assert {path.name: path.read_bytes() for path in scope.iterdir()} == before


@pytest.mark.parametrize(
    ("tool", "call_input"),
    [
        ("write_file", {"path": "new/deep.txt", "content": "x"}),
        ("write_file", {"path": "f.txt", "content": "x"}),
        ("edit_file", {"path": "f.txt", "old_string": "a", "new_string": "b"}),
        (
            "notebook_edit",
            {"path": "n.ipynb", "mode": "replace", "index": 0, "source": "b"},
        ),
        ("grep", {"pattern": "x"}),
        ("glob_files", {"pattern": "**/*.txt"}),
        ("glob_files", {"pattern": "nosuch/../*.txt"}),
        # Not said before the person answers: what the folder holds.
        ("glob_files", {"path": "nosuch", "pattern": "*"}),
        ("run_command", {"command": "exit 1"}),
    ],
)
async def test_a_precheck_that_passes_changes_nothing(
    tmp_path: Path, tool: str, call_input: dict[str, object]
) -> None:
    (tmp_path / "f.txt").write_text("a", "utf-8")
    (tmp_path / "n.ipynb").write_text(_NOTEBOOK, "utf-8")
    adapter = InternalToolAdapter()
    context = _context(tmp_path)
    for name in ("f.txt", "n.ipynb"):
        await _invoke(adapter, "read_file", {"path": name}, context)
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}

    assert await adapter.precheck(tool, call_input, context) is None

    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before

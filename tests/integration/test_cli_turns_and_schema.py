"""Issue #66: ``--max-turns`` on ``run``, ``chat`` and ``resume``, and
``--output-schema`` on ``run``.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from loopplane.cli import dispatch

_LIMIT_LINE = "[run turn-budget-exhausted, 1 turn(s)]\n"
_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}


def _model(monkeypatch: pytest.MonkeyPatch, builder: str) -> None:
    monkeypatch.setenv("LOOPPLANE_MODEL", f"tests.cli_helpers:{builder}")


def _typed(monkeypatch: pytest.MonkeyPatch, *lines: str) -> None:
    source = iter(lines)

    def read(*args: object) -> str:
        try:
            return next(source)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", read)


def _schema_file(tmp_path: Path, content: bytes | None = None) -> str:
    path = tmp_path / "schema.json"
    path.write_bytes(json.dumps(_SCHEMA).encode() if content is None else content)
    return str(path)


def test_run_stops_at_max_turns_and_says_how_to_continue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _model(monkeypatch, "build_looping_model")
    out = io.StringIO()

    assert dispatch(["run", "--max-turns", "1", "go"], out) == 1

    assert out.getvalue().endswith(
        f"{_LIMIT_LINE}The run used all the turns it was allowed. "
        "Run it again with a larger --max-turns, "
        "or with --store so that it can be resumed.\n"
    )


def test_chat_and_resume_limit_each_message(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _model(monkeypatch, "build_looping_model")
    store = str(tmp_path / "store")

    out = io.StringIO()
    assert dispatch(["--store", store, "run", "--max-turns", "1", "go"], out) == 1
    line = out.getvalue().rsplit(_LIMIT_LINE, 1)[1]
    assert line.startswith(
        "The run used all the turns it was allowed. "
        "Carry on with: loopplane --store <the same folder> resume "
    )
    session_id = line.split()[-1]

    _typed(monkeypatch, "two", "three")
    out = io.StringIO()
    assert (
        dispatch(["--store", store, "resume", "--max-turns", "1", session_id], out) == 0
    )
    assert out.getvalue().count(_LIMIT_LINE) == 2
    assert out.getvalue().count("Send another message to carry on.\n") == 2

    _typed(monkeypatch, "one", "two")
    out = io.StringIO()
    assert dispatch(["chat", "--max-turns", "1"], out) == 0
    assert out.getvalue().count(_LIMIT_LINE) == 2


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "--max-turns", "0", "go"],
        ["run", "--max-turns", "-1", "go"],
        ["chat", "--max-turns", "1.5"],
        ["resume", "--max-turns", "many", "some-id"],
        ["remote", "--max-turns", "1"],
        ["chat", "--output-schema", "schema.json"],
    ],
)
def test_bad_or_misplaced_options_are_argparse_errors(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        dispatch(argv, io.StringIO())

    assert stopped.value.code == 2
    assert argv[1] in capsys.readouterr().err


def test_a_matching_answer_is_all_that_stdout_gets(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _model(monkeypatch, "build_matching_model")
    out, err = io.StringIO(), io.StringIO()
    # A byte order mark, as Windows PowerShell writes one, is accepted.
    schema = _schema_file(tmp_path, b"\xef\xbb\xbf" + json.dumps(_SCHEMA).encode())

    code = dispatch(["run", "--output-schema", schema, "go"], out, err=err)

    assert code == 0
    assert out.getvalue() == '{"answer": "yes"}\n'
    assert "[tool absent]" in err.getvalue()
    assert "[run natural-completion, 2 turn(s)]" in err.getvalue()
    assert "Let me look." not in err.getvalue()


def test_a_mismatching_answer_goes_to_stderr_and_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _model(monkeypatch, "build_mismatching_model")
    out, err = io.StringIO(), io.StringIO()

    code = dispatch(
        ["run", "--output-schema", _schema_file(tmp_path), "go"], out, err=err
    )

    assert code == 1
    assert out.getvalue() == ""
    assert "[error] structured output validation fail\n" in err.getvalue()
    assert err.getvalue().endswith(
        "The answer does not match the schema, so it is not on standard output:\n"
        '{"wrong": 1}\n'
    )


def test_a_turn_limit_leaves_stdout_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _model(monkeypatch, "build_looping_model")
    out, err = io.StringIO(), io.StringIO()
    argv = ["run", "--max-turns", "1", "--output-schema", _schema_file(tmp_path), "go"]

    assert dispatch(argv, out, err=err) == 1

    assert out.getvalue() == ""
    assert _LIMIT_LINE in err.getvalue()


def test_an_answer_the_console_cannot_encode_is_escaped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _model(monkeypatch, "build_non_ascii_model")
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="ascii", newline="")

    code = dispatch(
        ["run", "--output-schema", _schema_file(tmp_path), "go"], out, err=io.StringIO()
    )
    out.flush()

    assert code == 0
    assert json.loads(raw.getvalue()) == {"answer": "caf\u00e9"}


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"\xff\xfeMARKER", "it is not UTF-8 text"),
        (b"{MARKER", "it is not JSON"),
        (b'["MARKER"]', "it is not a JSON object"),
        (b'{"type": "MARKER"}', "it is not a valid JSON Schema"),
        (b'{"$schema": 5, "title": "MARKER"}', "it is not a valid JSON Schema"),
        (None, "the file could not be read"),
    ],
)
def test_an_unusable_schema_file_is_one_line_and_nothing_runs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    content: bytes | None,
    reason: str,
) -> None:
    _model(monkeypatch, "build_matching_model")
    out, err = io.StringIO(), io.StringIO()
    # ``None``: a directory stands for a file that cannot be read.
    path = str(tmp_path) if content is None else _schema_file(tmp_path, content)

    code = dispatch(["run", "--output-schema", path, "go"], out, err=err)

    assert code == 2
    assert out.getvalue() == ""
    assert err.getvalue() == f"cannot use --output-schema: {reason}\n"


def test_a_model_without_structured_output_is_one_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _model(monkeypatch, "build_fake_model")
    out, err = io.StringIO(), io.StringIO()

    code = dispatch(
        ["run", "--output-schema", _schema_file(tmp_path), "go"], out, err=err
    )

    assert code == 2
    assert out.getvalue() == ""
    assert err.getvalue() == (
        "cannot use --output-schema: model does not support structured output\n"
    )

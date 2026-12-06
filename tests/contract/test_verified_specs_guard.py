"""Retro-edit guard contract: a change must not rewrite the spec directory of a
unit the base ref's board lists as Verified, except by ticking task boxes.

Written against ``scripts/check_verified_specs_untouched.py``, loaded by path
(``scripts/`` is not an importable package). Every scenario builds a throwaway
git repository in ``tmp_path``: a base commit on ``main`` with a board and two
specs, then a ``change`` branch holding the edit under test.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "check_verified_specs_untouched.py"

BOARD = (
    "| Unit | Spec | Status |\n"
    "| --- | --- | --- |\n"
    "| **001-closed** | `specs/001-closed` | **Verified** | done |\n"
    "| **002-open** | `specs/002-open` | **Implemented** | wip |\n"
)
TASKS = "# Tasks\n\n- [ ] T001 first\n- [ ] T002 second\n- [x] T003 third\n"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_verified_specs_untouched", SCRIPT
    )
    assert spec is not None and spec.loader is not None, SCRIPT
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


guard = _load_script()


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=guard-test",
            "-c",
            "user.email=guard-test@example.invalid",
            "-c",
            "core.autocrlf=false",
            *args,
        ],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _write(repo: Path, relative: str, text: str) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


@pytest.fixture(scope="module")
def base_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The base commit, built once: git is slow enough on some hosts to matter."""

    root = tmp_path_factory.mktemp("base") / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _write(root, "docs/loopplane-agent-board.md", BOARD)
    for unit in ("001-closed", "002-open"):
        _write(root, f"specs/{unit}/spec.md", "# Spec\n")
        _write(root, f"specs/{unit}/tasks.md", TASKS)
    _write(root, "src/app.py", "x = 1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "checkout", "-q", "-b", "change")
    return root


@pytest.fixture
def repo(base_repo: Path, tmp_path: Path) -> Path:
    """A fresh copy of the base repository, checked out on the ``change`` branch."""

    root = tmp_path / "repo"
    shutil.copytree(base_repo, root)
    return root


def _run(repo: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = guard.main(["--base", "main", "--repo-root", str(repo)])
    return code, capsys.readouterr().err


def test_an_edited_verified_spec_fails(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "specs/001-closed/spec.md", "# Spec\nrewritten\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "retro-edit")
    code, err = _run(repo, capsys)
    assert code == 1
    assert "specs/001-closed/spec.md" in err
    assert "001-closed" in err


def test_a_new_file_in_a_verified_spec_fails(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "specs/001-closed/notes.md", "late addition\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "add")
    code, err = _run(repo, capsys)
    assert code == 1
    assert "specs/001-closed/notes.md" in err


def test_a_changed_non_verified_spec_passes(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "specs/002-open/spec.md", "# Spec\nstill moving\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "edit open spec")
    code, err = _run(repo, capsys)
    assert code == 0, err


def test_a_tick_only_tasks_change_on_a_verified_spec_passes(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ticked = TASKS.replace("- [ ] T001", "- [x] T001").replace(
        "- [ ] T002", "- [X] T002"
    )
    _write(repo, "specs/001-closed/tasks.md", ticked)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tick")
    code, err = _run(repo, capsys)
    assert code == 0, err


@pytest.mark.parametrize(
    "edited",
    [
        TASKS.replace("T001 first", "T001 reworded").replace(
            "- [ ] T001", "- [x] T001"
        ),
        TASKS.replace("- [x] T003", "- [ ] T003"),
        TASKS + "- [ ] T004 added\n",
    ],
    ids=["ticked-and-reworded", "unticked", "task-added"],
)
def test_a_tasks_change_beyond_ticking_fails(
    repo: Path, capsys: pytest.CaptureFixture[str], edited: str
) -> None:
    _write(repo, "specs/001-closed/tasks.md", edited)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tasks")
    code, err = _run(repo, capsys)
    assert code == 1
    assert "specs/001-closed/tasks.md" in err


def test_an_unrelated_change_passes(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "src/app.py", "x = 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "code")
    code, err = _run(repo, capsys)
    assert code == 0, err


def test_the_board_on_the_branch_cannot_exempt_its_own_edit(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        repo,
        "docs/loopplane-agent-board.md",
        BOARD.replace("**Verified**", "**Draft**"),
    )
    _write(repo, "specs/001-closed/spec.md", "# Spec\nrewritten\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "downgrade then edit")
    code, err = _run(repo, capsys)
    assert code == 1
    assert "specs/001-closed/spec.md" in err


def test_the_diff_starts_at_the_merge_base(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Verified spec edited on main after the branch forked is not this change's."""

    _write(repo, "src/app.py", "x = 3\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "branch work")
    _git(repo, "checkout", "-q", "main")
    _write(repo, "specs/001-closed/spec.md", "# Spec\nedited on main\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "main moves on")
    _git(repo, "checkout", "-q", "change")
    code, err = _run(repo, capsys)
    assert code == 0, err


def test_an_unknown_base_ref_is_an_error_not_a_pass(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = guard.main(["--base", "no-such-ref", "--repo-root", str(repo)])
    assert code == 2
    assert "[error]" in capsys.readouterr().err


def test_tick_detection_accepts_only_unchecked_to_checked() -> None:
    assert guard.is_tick_only_change("- [ ] a\n", "- [x] a\n")
    assert guard.is_tick_only_change("  - [ ] a\n", "  - [X] a\n")
    assert not guard.is_tick_only_change("- [x] a\n", "- [ ] a\n")
    assert not guard.is_tick_only_change("- [ ] a\n", "- [x] b\n")
    assert not guard.is_tick_only_change("- [ ] a\n", "- [x] a\n- [ ] b\n")
    assert not guard.is_tick_only_change("text\n", "text changed\n")


def test_verified_units_reads_only_verified_rows() -> None:
    assert guard.verified_units(BOARD) == {"001-closed"}

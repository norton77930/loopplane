"""CI quality-gate contract (014): the workflow runs the canonical gates plus an
offline distribution build, and references no secret (FR-030/FR-031; SC-003).
Reads the committed workflow only.
"""

from __future__ import annotations

import re

import pytest

from conftest import parse_shard, shard_of
from tests.release_helpers import REPO_ROOT

CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
DESKTOP_WORKFLOW = CI_WORKFLOW.with_name("desktop.yml")

CANONICAL_GATES = (
    "ruff format --check",
    "ruff check",
    "mypy",
    "pytest",
    "uv build",
)


def test_ci_runs_the_canonical_gates_and_build() -> None:
    text = CI_WORKFLOW.read_text(encoding="utf-8")
    missing = [gate for gate in CANONICAL_GATES if gate not in text]
    assert not missing, f"CI workflow is missing gates: {missing}"


def test_ci_references_no_secret() -> None:
    text = CI_WORKFLOW.read_text(encoding="utf-8")
    assert "secrets." not in text, "CI workflow must reference no secret"


def test_the_groups_of_test_files_leave_nothing_out() -> None:
    for size in (1, 3, 4, 11):
        files = {f"tests/test_{number}.py" for number in range(size)}
        groups = [shard_of(files, number, 4) for number in range(1, 5)]
        assert set().union(*groups) == files
        assert sum(map(len, groups)) == size


@pytest.mark.parametrize("text", ["0/4", "5/4", "1/0", "4", "a/4", "1/", ""])
def test_a_wrong_group_is_refused_and_runs_nothing(text: str) -> None:
    with pytest.raises(pytest.UsageError):
        parse_shard(text)


def test_ci_runs_every_group() -> None:
    text = CI_WORKFLOW.read_text(encoding="utf-8")
    listed = re.findall(r"^\s+shard: \[(.+)\]$", text, re.MULTILINE)
    counts = re.findall(r"pytest --shard \$\{\{ matrix\.shard \}\}/(\d+)$", text, re.M)
    assert len(listed) == len(counts) == 1
    groups = [int(number) for number in listed[0].split(",")]
    assert groups == list(range(1, int(counts[0]) + 1))


def test_the_desktop_workflow_runs_every_part() -> None:
    text = DESKTOP_WORKFLOW.read_text(encoding="utf-8")
    parts = re.search(r"^\s+part: \[(.+)\]$", text, re.MULTILINE)
    assert parts is not None
    used = set(re.findall(r"if: matrix\.part == '(\w+)'", text))
    assert set(parts.group(1).split(", ")) == used

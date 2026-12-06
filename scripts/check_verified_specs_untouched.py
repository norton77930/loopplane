#!/usr/bin/env python
"""Fail when a change retro-edits a Verified unit's spec directory.

A unit marked ``Verified`` on ``docs/loopplane-agent-board.md`` is closed: its
``specs/<unit>/`` directory records what was built and checked, so a later change
must not rewrite it. This script lists the files changed between the merge-base
of a base ref and ``HEAD`` and exits non-zero, naming each changed file under a
Verified unit's directory.

"Verified" is read from the base ref's copy of the board, so a change cannot
declare its own exemption by editing the board. One edit is allowed: a
``tasks.md`` change that only ticks boxes (``- [ ]`` to ``- [x]``), which is how a
finished task is recorded.

Standard library only and offline: it runs in a CI checkout before the project is
installed. Exit codes: 0 clean, 1 retro-edit found, 2 the check could not run.

Usage:

    python scripts/check_verified_specs_untouched.py
    python scripts/check_verified_specs_untouched.py --base origin/main
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

BOARD_FILE = "docs/loopplane-agent-board.md"
VERIFIED_ROW_PATTERN = re.compile(
    r"^\|\s+\*\*(?P<unit>\d{3}-[a-z0-9-]+)\*\*.*\|\s+\*\*Verified\*\*\s+\|",
    re.MULTILINE,
)
SPEC_PATH_PATTERN = re.compile(r"^specs/(?P<unit>\d{3}-[a-z0-9-]+)/(?P<rest>.+)$")
UNTICKED = re.compile(r"^(?P<head>\s*[-*] )\[ \](?P<tail>.*)$")
TICKED = re.compile(r"^(?P<head>\s*[-*] )\[[xX]\](?P<tail>.*)$")


class CheckError(Exception):
    """The check could not run (bad ref, not a repository, no board)."""


def verified_units(board_text: str) -> set[str]:
    """Units whose board row carries the ``Verified`` status."""

    return {match.group("unit") for match in VERIFIED_ROW_PATTERN.finditer(board_text)}


def is_tick_only_change(old: str, new: str) -> bool:
    """True when ``new`` differs from ``old`` only by ticking ``[ ]`` to ``[x]``."""

    old_lines = old.splitlines()
    new_lines = new.splitlines()
    if len(old_lines) != len(new_lines):
        return False
    for before, after in zip(old_lines, new_lines, strict=True):
        if before == after:
            continue
        unticked = UNTICKED.match(before)
        ticked = TICKED.match(after)
        if not (
            unticked
            and ticked
            and unticked.group("head") == ticked.group("head")
            and unticked.group("tail") == ticked.group("tail")
        ):
            return False
    return True


def _git(repo: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=repo,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except OSError as exc:
        raise CheckError(f"cannot run git: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit {result.returncode}"
        raise CheckError(f"git {' '.join(args)} failed: {detail}")
    return result.stdout


def _show(repo: Path, ref: str, path: str) -> str | None:
    """The text of ``path`` at ``ref``, or None when the file does not exist there."""

    try:
        return _git(repo, "show", f"{ref}:{path}")
    except CheckError:
        return None


def retro_edits(repo: Path, base: str) -> list[str]:
    """One message per changed file under a Verified unit's spec directory."""

    merge_base = _git(repo, "merge-base", base, "HEAD").strip()
    board = _show(repo, base, BOARD_FILE)
    if board is None:
        raise CheckError(f"{BOARD_FILE} does not exist at {base}")
    verified = verified_units(board)

    changed = _git(
        repo, "diff", "--name-only", "--no-renames", "-z", merge_base, "HEAD"
    ).split("\0")
    violations: list[str] = []
    for path in sorted(name for name in changed if name):
        match = SPEC_PATH_PATTERN.match(path)
        if match is None or match.group("unit") not in verified:
            continue
        if match.group("rest") == "tasks.md":
            old = _show(repo, merge_base, path)
            new = _show(repo, "HEAD", path)
            if old is not None and new is not None and is_tick_only_change(old, new):
                continue
        violations.append(f"{path} (unit {match.group('unit')} is Verified on {base})")
    return violations


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_verified_specs_untouched.py",
        description="Fail when a change edits the spec directory of a Verified unit "
        "(tick-only tasks.md changes are allowed).",
    )
    parser.add_argument(
        "--base",
        default="origin/main",
        help="base ref to compare against (default: origin/main)",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="repository to inspect (default: this script's repository)",
    )
    args = parser.parse_args(argv)
    repo = args.repo_root or Path(__file__).resolve().parents[1]

    try:
        violations = retro_edits(repo, args.base)
    except CheckError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2

    for violation in violations:
        print(f"[fail] {violation}", file=sys.stderr)
    if violations:
        print(
            f"FAIL: {len(violations)} file(s) of Verified units changed; Verified "
            "specs are closed (only ticking tasks.md boxes is allowed).",
            file=sys.stderr,
        )
        return 1
    print(f"PASS: no Verified spec changed relative to {args.base}", file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())

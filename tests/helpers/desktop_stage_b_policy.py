"""Pure policy oracle for the desktop delivery gate (ADR 0030).

``scripts/verify-desktop-stage-b.ps1`` must behave the same way. The contract
tests load this module as the oracle and exercise the script via ``-SelfTest``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

ALLOWED_AUTHOR_ASSOCIATIONS: Final[frozenset[str]] = frozenset(
    {"OWNER", "MEMBER", "COLLABORATOR"}
)

# Taken from the approved commit; each must be a plain 100644 file.
DEPENDENCY_PATHS: Final[tuple[str, ...]] = (
    "package.json",
    "package-lock.json",
    "apps/web/package.json",
    "apps/desktop/package.json",
    "packages/cowork-presentation/package.json",
    "pyproject.toml",
    "uv.lock",
    "apps/desktop/sidecar/pyinstaller-build-windows-py312.txt",
)

FORBIDDEN_APP_LOCKS: Final[tuple[str, ...]] = (
    "apps/web/package-lock.json",
    "apps/desktop/package-lock.json",
)

TOKEN_ENV_NAMES: Final[tuple[str, ...]] = (
    "LOOPPLANE_STAGE_B_GITHUB_TOKEN",
    "GH_TOKEN",
    "GITHUB_TOKEN",
)

REQUIRED_VERIFIER_TOKEN_ENV: Final[str] = "LOOPPLANE_STAGE_B_GITHUB_TOKEN"
C2_SELF_APPROVAL_ENV: Final[str] = "LOOPPLANE_DESKTOP_ALLOW_SELF_APPROVAL"

DESKTOP_PACKAGED_EXTRAS: Final[frozenset[str]] = frozenset(
    {"anthropic", "gemini", "mcp", "net", "oauth", "openai"}
)

REQUIRED_LOCATOR_KEYS: Final[tuple[str, ...]] = (
    "owner",
    "repository",
    "pull_number",
    "expected_approver",
    "delivery_review_id",
    "delivery_commit_sha",
)


@dataclass(frozen=True, slots=True)
class TreeEntry:
    """One recursive-tree inventory row (path, git mode, type, blob/tree sha)."""

    path: str
    mode: str
    entry_type: str  # "blob" | "tree" | "commit"
    sha: str


def c2_self_approval_enabled(raw: str | None) -> bool:
    """Solo self-approval only when the repository variable is exactly ``true``."""

    return raw == "true"


def reviewer_login_allowed(
    *,
    review_login: str,
    expected_approver: str,
    pr_author_login: str,
    allow_self_approval_raw: str | None,
) -> bool:
    """Expected-approver equality plus C2 dual-control / solo rule."""

    if review_login != expected_approver:
        return False
    if review_login.casefold() == pr_author_login.casefold():
        return c2_self_approval_enabled(allow_self_approval_raw)
    return True


def author_association_allowed(association: str) -> bool:
    return association in ALLOWED_AUTHOR_ASSOCIATIONS


def review_actor_allowed(*, user_type: str, author_association: str) -> bool:
    return user_type == "User" and author_association_allowed(author_association)


def dependency_files_accepted(tree: Mapping[str, TreeEntry]) -> bool:
    """Every dependency file is a plain file and no app has a lock of its own."""

    if any(path in tree for path in FORBIDDEN_APP_LOCKS):
        return False
    return all(
        path in tree and tree[path].entry_type == "blob" and tree[path].mode == "100644"
        for path in DEPENDENCY_PATHS
    )


def forbidden_child_token_env_names() -> tuple[str, ...]:
    """Token names that package/freeze/smoke descendants must not inherit."""

    return TOKEN_ENV_NAMES

"""Desktop delivery gate contract (unit 078, ADR 0030).

Pure policy oracles live in ``tests/helpers/desktop_stage_b_policy.py``.
PowerShell entrypoint cases use ``-SelfTest <case>``: they call the functions of
the live run with made-up GitHub answers, without network and without a token.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.helpers.desktop_stage_b_policy import (
    C2_SELF_APPROVAL_ENV,
    DEPENDENCY_PATHS,
    DESKTOP_PACKAGED_EXTRAS,
    FORBIDDEN_APP_LOCKS,
    REQUIRED_LOCATOR_KEYS,
    REQUIRED_VERIFIER_TOKEN_ENV,
    TOKEN_ENV_NAMES,
    TreeEntry,
    author_association_allowed,
    c2_self_approval_enabled,
    dependency_files_accepted,
    forbidden_child_token_env_names,
    review_actor_allowed,
    reviewer_login_allowed,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
VERIFIER_PS1 = REPO_ROOT / "scripts" / "verify-desktop-stage-b.ps1"
PACKAGE_WRAPPER_PS1 = REPO_ROOT / "scripts" / "build-desktop-package.ps1"
SIDECAR_WRAPPER_PS1 = REPO_ROOT / "scripts" / "build-desktop-sidecar.ps1"
WEB_WORKFLOW_YML = REPO_ROOT / ".github" / "workflows" / "web.yml"
DESKTOP_WORKFLOW_YML = REPO_ROOT / ".github" / "workflows" / "desktop.yml"

# A gate is a native executable: its failure is reported through an exit code,
# not a terminating PowerShell error.
_NATIVE_GATE = re.compile(r"^\s*(uv|npm|node|python)\s")

# Cases the verifier's -SelfTest harness must implement.
SELFTEST_CASES: tuple[str, ...] = (
    "delivery-locators-required",
    "reject-missing-token",
    "reject-empty-token",
    "reject-ambient-gh-token-fallback",
    "reject-ambient-github-token-fallback",
    "accept-one-approval",
    "reject-comment-as-authority",
    "reject-pending-review",
    "reject-dismissed-review",
    "reject-review-without-submission-time",
    "reject-stale-commit-id",
    "reject-empty-commit-id",
    "reject-bot-reviewer",
    "reject-non-collaborator-association",
    "reject-expected-approver-mismatch",
    "reject-self-approval-when-c2-off",
    "allow-self-approval-when-c2-true",
    "reject-truncated-tree",
    "accept-dependency-files-of-approved-tree",
    "reject-missing-dependency-file",
    "reject-dependency-file-that-is-not-plain",
    "reject-app-lock-file",
    "delivery-child-env-must-scrub-tokens",
    "delivery-cat-file-binds-git-blob",
    "delivery-entries-remain-flat",
    "delivery-descriptor-names-one-approval",
    "delivery-descriptor-rejects-missing-approval",
    "delivery-materializes-reviewed-snapshots",
    "delivery-rejects-preexisting-materialization-root",
    "delivery-rejects-linked-materialization-entry",
    "delivery-reassert-rejects-mutated-input",
)

PACKAGE_WRAPPER_SELFTEST_CASES: tuple[str, ...] = (
    "reject-missing-descriptor",
    "reject-old-descriptor-schema",
    "reject-descriptor-without-approval",
    "reject-future-descriptor",
    "reject-stage-b-token",
    "reject-gh-token",
    "reject-github-token",
    "descriptor-snapshots-only",
    "checkout-source-lock-sentinels-uncalled",
    "child-env-must-scrub-tokens",
    "delegates-only-sidecar-wrapper",
)

SIDECAR_WRAPPER_SELFTEST_CASES: tuple[str, ...] = (
    "reject-missing-descriptor",
    "reject-old-descriptor-schema",
    "reject-descriptor-without-approval",
    "reject-future-descriptor",
    "reject-stage-b-token",
    "reject-gh-token",
    "reject-github-token",
    "descriptor-snapshots-only",
    "checkout-source-sentinel-uncalled",
    "path-global-bare-pyinstaller-sentinels-uncalled",
    "child-env-must-scrub-tokens",
)


# ---------------------------------------------------------------------------
# Pure policy oracle (documents the contract)
# ---------------------------------------------------------------------------


def test_policy_needs_one_review_only() -> None:
    assert [key for key in REQUIRED_LOCATOR_KEYS if "review" in key] == [
        "delivery_review_id"
    ]
    assert "delivery_commit_sha" in REQUIRED_LOCATOR_KEYS


def test_policy_c2_self_approval_exact_true_only() -> None:
    assert c2_self_approval_enabled("true") is True
    assert c2_self_approval_enabled("True") is False
    assert c2_self_approval_enabled("1") is False
    assert c2_self_approval_enabled("") is False
    assert c2_self_approval_enabled(None) is False


def test_policy_reviewer_login_dual_control_and_c2() -> None:
    assert reviewer_login_allowed(
        review_login="alice",
        expected_approver="alice",
        pr_author_login="bob",
        allow_self_approval_raw=None,
    )
    assert not reviewer_login_allowed(
        review_login="bob",
        expected_approver="bob",
        pr_author_login="bob",
        allow_self_approval_raw=None,
    )
    assert reviewer_login_allowed(
        review_login="bob",
        expected_approver="bob",
        pr_author_login="bob",
        allow_self_approval_raw="true",
    )
    assert not reviewer_login_allowed(
        review_login="carol",
        expected_approver="alice",
        pr_author_login="bob",
        allow_self_approval_raw="true",
    )


def test_policy_actor_and_association() -> None:
    assert review_actor_allowed(user_type="User", author_association="COLLABORATOR")
    assert review_actor_allowed(user_type="User", author_association="OWNER")
    assert not review_actor_allowed(user_type="Bot", author_association="COLLABORATOR")
    assert not review_actor_allowed(user_type="User", author_association="CONTRIBUTOR")
    assert not author_association_allowed("NONE")


def _approved_tree() -> dict[str, TreeEntry]:
    return {path: TreeEntry(path, "100644", "blob", "sha") for path in DEPENDENCY_PATHS}


def test_policy_dependency_files_of_the_approved_tree() -> None:
    assert len(DEPENDENCY_PATHS) == 8
    assert dependency_files_accepted(_approved_tree())

    for path in DEPENDENCY_PATHS:
        missing = _approved_tree()
        del missing[path]
        assert not dependency_files_accepted(missing)
        for mode, entry_type in (
            ("100755", "blob"),
            ("120000", "blob"),
            ("160000", "commit"),
        ):
            not_plain = _approved_tree()
            not_plain[path] = TreeEntry(path, mode, entry_type, "sha")
            assert not dependency_files_accepted(not_plain)

    for path in FORBIDDEN_APP_LOCKS:
        with_app_lock = _approved_tree()
        with_app_lock[path] = TreeEntry(path, "100644", "blob", "sha")
        assert not dependency_files_accepted(with_app_lock)


def test_policy_extras_and_names_are_frozen() -> None:
    assert DESKTOP_PACKAGED_EXTRAS == {
        "anthropic",
        "gemini",
        "mcp",
        "net",
        "oauth",
        "openai",
    }
    assert REQUIRED_VERIFIER_TOKEN_ENV == "LOOPPLANE_STAGE_B_GITHUB_TOKEN"
    assert set(forbidden_child_token_env_names()) == set(TOKEN_ENV_NAMES)
    assert C2_SELF_APPROVAL_ENV == "LOOPPLANE_DESKTOP_ALLOW_SELF_APPROVAL"


# ---------------------------------------------------------------------------
# Verifier entrypoint
# ---------------------------------------------------------------------------


def test_verifier_script_exists_at_canonical_path() -> None:
    assert VERIFIER_PS1.is_file(), "missing scripts/verify-desktop-stage-b.ps1"


def test_fresh_checkout_test_and_web_workflows_use_tracked_authorities() -> None:
    """T088 CI must not depend on ignored directories or deleted app-local locks."""

    pytest_bootstrap = (REPO_ROOT / "conftest.py").read_text(encoding="utf-8")
    assert 'Path("tmp").mkdir(exist_ok=True)' in pytest_bootstrap

    web_workflow = WEB_WORKFLOW_YML.read_text(encoding="utf-8")
    assert "cache-dependency-path: package-lock.json" in web_workflow
    assert "apps/web/package-lock.json" not in web_workflow
    assert web_workflow.count('- "package.json"') == 2
    assert web_workflow.count('- "package-lock.json"') == 2
    assert "npm run typecheck -w @loopplane/web" in web_workflow
    assert "npm test -w @loopplane/web" in web_workflow
    assert "npm run build -w @loopplane/web" in web_workflow


def _powershell_run_blocks(workflow: str) -> list[tuple[str, list[str]]]:
    """Return ``(step name, run-block lines)`` for every PowerShell step."""

    blocks: list[tuple[str, list[str]]] = []
    lines = workflow.splitlines()
    index = 0
    while index < len(lines):
        match = re.match(r"^(\s+)- name: (.+)$", lines[index])
        if match is None:
            index += 1
            continue
        indent, name = match.group(1), match.group(2).strip()
        step: list[str] = []
        index += 1
        while index < len(lines):
            line = lines[index]
            if line.strip() and not line.startswith(indent + " "):
                break
            step.append(line)
            index += 1
        if not any(re.match(r"^\s*shell: powershell\s*$", line) for line in step):
            continue
        run_at = next(
            (
                position
                for position, line in enumerate(step)
                if re.match(r"^\s*run: \|\s*$", line)
            ),
            None,
        )
        if run_at is None:
            continue
        run_indent = len(step[run_at]) - len(step[run_at].lstrip())
        body: list[str] = []
        for line in step[run_at + 1 :]:
            if line.strip() and (len(line) - len(line.lstrip())) <= run_indent:
                break
            body.append(line)
        blocks.append((name, body))
    return blocks


def test_powershell_delivery_steps_cannot_swallow_a_failed_gate() -> None:
    """No gate in a PowerShell step may fail without failing the step.

    ``shell: powershell`` reports only the *last* command's exit code, so a
    multi-command step turns every earlier gate into a no-op: a failing
    ``uv run pytest`` or ``npm test`` still leaves the step green. This asserts
    the property rather than any particular guard, so it stays true whichever
    mechanism enforces it: a bare native gate is allowed only where its own exit
    code is already the step's.
    """

    workflow = DESKTOP_WORKFLOW_YML.read_text(encoding="utf-8")
    blocks = _powershell_run_blocks(workflow)
    assert blocks, "no PowerShell steps found — the parser or the workflow moved"

    unguarded: list[str] = []
    for name, body in blocks:
        commands = [
            line for line in body if line.strip() and not line.strip().startswith("#")
        ]
        for position, line in enumerate(commands):
            if _NATIVE_GATE.match(line) and position != len(commands) - 1:
                unguarded.append(f"{name}: {line.strip()}")
    assert not unguarded, (
        "these gates run before the last command of their step, so a non-zero "
        "exit is discarded and the step still reports success: " + "; ".join(unguarded)
    )


def test_powershell_gate_guard_actually_inspects_the_exit_code() -> None:
    """Whatever wraps the gates must fail on a non-zero exit, not merely run.

    Without this, the guard above could be satisfied by a wrapper that swallows
    the exit code just as silently as the bare sequence it replaced.
    """

    workflow = DESKTOP_WORKFLOW_YML.read_text(encoding="utf-8")
    guarded = [
        (name, body)
        for name, body in _powershell_run_blocks(workflow)
        if any("Assert-Gate" in line for line in body)
    ]
    assert guarded, "no step delegates its gates to a guard"

    start = workflow.find("function Assert-Gate")
    assert start != -1, "Assert-Gate is used but never defined"
    # The definition ends where the first call site begins, which keeps this
    # independent of whether the guard is written on one line or several.
    end = workflow.find("Assert-Gate '", start)
    assert end > start, "Assert-Gate is defined but never called"
    body = workflow[start:end]
    assert "$LASTEXITCODE" in body, "Assert-Gate ignores the gate's exit code"
    assert "throw" in body, "Assert-Gate never fails the step"


def _run_selftest(
    case: str, *, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    # Scrub ambient GitHub tokens so cases control the credential seam.
    for name in TOKEN_ENV_NAMES:
        env.pop(name, None)
    if extra_env:
        env.update(extra_env)
    # Prefer pwsh, fall back to Windows PowerShell.
    shell = "pwsh" if sys.platform != "win32" else "powershell"
    cmd = [
        shell,
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(VERIFIER_PS1),
        "-SelfTest",
        case,
    ]
    return subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
        timeout=120,
    )


def _assert_no_secret_leak(result: subprocess.CompletedProcess[str]) -> None:
    blob = (result.stdout or "") + (result.stderr or "")
    # Never echo a bearer token or raw authorization header.
    assert not re.search(r"(?i)authorization\s*:\s*bearer\s+\S+", blob)
    assert "ghs_" not in blob
    assert "github_pat_" not in blob
    # Synthetic tokens used only inside SelfTest must not be echoed either.
    assert "TEST_STAGE_B_TOKEN_VALUE_DO_NOT_LEAK" not in blob


@pytest.mark.parametrize("case", SELFTEST_CASES)
def test_verifier_selftest_case(case: str) -> None:
    result = _run_selftest(case)
    _assert_no_secret_leak(result)
    assert result.returncode == 0, (
        f"SelfTest {case!r} expected success, got {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


@pytest.mark.parametrize(
    "script",
    [PACKAGE_WRAPPER_PS1, SIDECAR_WRAPPER_PS1],
    ids=["package", "sidecar"],
)
def test_build_wrapper_exists_at_canonical_path(script: Path) -> None:
    assert script.is_file(), f"missing canonical delivery wrapper: {script.as_posix()}"


def _run_wrapper_selftest(
    script: Path,
    case: str,
    *,
    cwd: Path,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    if not script.is_file():
        pytest.fail(f"T082 missing {script.as_posix()}; cannot run {case!r}")
    env = os.environ.copy()
    for name in TOKEN_ENV_NAMES:
        env.pop(name, None)
    if extra_env:
        env.update(extra_env)
    shell = "pwsh" if sys.platform != "win32" else "powershell"
    return subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(script),
            "-SelfTest",
            case,
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )


@pytest.mark.parametrize(
    "script,case",
    [
        *((PACKAGE_WRAPPER_PS1, case) for case in PACKAGE_WRAPPER_SELFTEST_CASES),
        *((SIDECAR_WRAPPER_PS1, case) for case in SIDECAR_WRAPPER_SELFTEST_CASES),
    ],
    ids=lambda value: value.stem if isinstance(value, Path) else value,
)
def test_build_wrapper_delivery_boundary_selftest(
    script: Path,
    case: str,
    tmp_path: Path,
) -> None:
    """Sentinel cases run from outside the checkout and must fail closed safely."""

    result = _run_wrapper_selftest(script, case, cwd=tmp_path)
    _assert_no_secret_leak(result)
    assert result.returncode == 0, (
        f"SelfTest {case!r} for {script.name} failed with {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


@pytest.mark.parametrize(
    "script",
    [PACKAGE_WRAPPER_PS1, SIDECAR_WRAPPER_PS1],
    ids=["package", "sidecar"],
)
@pytest.mark.parametrize("token_name", TOKEN_ENV_NAMES)
def test_build_wrapper_rejects_forbidden_token_before_descriptor_access(
    script: Path,
    token_name: str,
    tmp_path: Path,
) -> None:
    """A credential-bearing wrapper process stops before reading mutable inputs."""

    if not script.is_file():
        pytest.fail(f"T082 missing {script.as_posix()}")
    missing_descriptor = tmp_path / "must-not-be-read.json"
    env = os.environ.copy()
    for name in TOKEN_ENV_NAMES:
        env.pop(name, None)
    env[token_name] = "TEST_STAGE_B_TOKEN_VALUE_DO_NOT_LEAK"
    shell = "pwsh" if sys.platform != "win32" else "powershell"
    result = subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(script),
            "-DescriptorPath",
            str(missing_descriptor),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )
    _assert_no_secret_leak(result)
    assert result.returncode != 0
    assert "credential_environment_forbidden" in (
        (result.stdout or "") + (result.stderr or "")
    )


@pytest.mark.parametrize("mode", ["delivery", "bootstrap", "final"])
def test_verifier_live_invocation_without_token_fails_closed(mode: str) -> None:
    """``delivery`` stops at the missing token; the two old modes do not exist."""

    env = os.environ.copy()
    for name in TOKEN_ENV_NAMES:
        env.pop(name, None)
    shell = "pwsh" if sys.platform != "win32" else "powershell"
    result = subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(VERIFIER_PS1),
            "-Mode",
            mode,
            "-Owner",
            "norton77930",
            "-Repository",
            "loopplane",
            "-PullNumber",
            "3",
            "-ExpectedApprover",
            "norton777930",
            "-DeliveryReviewId",
            "1",
            "-DeliveryCommitSha",
            "a" * 40,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )
    _assert_no_secret_leak(result)
    assert result.returncode != 0
    assert ("FAIL missing_token" in result.stderr) is (mode == "delivery")


def test_verifier_does_not_accept_gh_token_as_credential_seam() -> None:
    """Only LOOPPLANE_STAGE_B_GITHUB_TOKEN is accepted — GH_TOKEN alone is not."""

    result = _run_selftest(
        "reject-ambient-gh-token-fallback",
        extra_env={"GH_TOKEN": "TEST_STAGE_B_TOKEN_VALUE_DO_NOT_LEAK"},
    )
    _assert_no_secret_leak(result)
    assert result.returncode == 0

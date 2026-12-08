"""Agent-facing text consistency contract.

Prose that tells agents which unit is active, which paths exist and what the
public README may say is checked here instead of being re-read by hand. Each
check is a pure function over a root path or text, called on the real tree by a
thin test and on a seeded violation by a negative self-test, so a check that
silently matches nothing cannot pass.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

SPECKIT_BLOCK = re.compile(r"<!-- SPECKIT START -->.*?<!-- SPECKIT END -->", re.DOTALL)
UNIT = r"\d{3}-[a-z0-9-]+"
BLOCK_PLAN = re.compile(rf"specs/(?P<unit>{UNIT})/plan\.md")
BOARD_ACTIVE_UNIT = re.compile(
    rf"^\|\s*Active unit\s*\|\s*\*\*(?P<unit>{UNIT})\*\*", re.MULTILINE
)
BOARD_ACTIVE_DIR = re.compile(
    rf"^\|\s*Active feature directory\s*\|\s*`specs/(?P<unit>{UNIT})`",
    re.MULTILINE,
)

# Documents whose backticked repository paths must resolve.
PATH_CHECKED_DOCUMENTS = (
    "AGENTS.md",
    "CLAUDE.md",
    ".specify/memory/constitution.md",
)
KNOWN_TOP_LEVEL = frozenset(
    {
        "src",
        "tests",
        "docs",
        "specs",
        "scripts",
        "apps",
        "packages",
        "examples",
        ".specify",
        ".claude",
        ".agents",
        ".github",
    }
)
# `openspec/` is deliberately untracked, so a mention of it is not a dangling path.
UNTRACKED_BY_DESIGN = ("openspec",)

_FENCE = re.compile(r"^```.*?^```", re.DOTALL | re.MULTILINE)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_LINE_SUFFIX = re.compile(r":\d+(?:-\d+)?$")

# How CHANGELOG.md and the board write units: `specs/NNN-slug`, `**NNN**`,
# `**NNN-NNN**`, `unit(s) NNN`, and the bare slug `NNN-name`. Version numbers
# (`0.5.0`), ports (`8080`) and years (`2026`) have no three-digit word
# boundary followed by these shapes, so they do not fire.
README_UNIT_PATTERNS = (
    re.compile(r"specs/\d{3}-"),
    re.compile(r"\bunits?\s+\d{3}\b", re.IGNORECASE),
    re.compile(r"\*\*\d{3}(?:[–-]\d{3})?\*\*"),
    re.compile(r"\b\d{3}-[a-z][a-z0-9-]*"),
)


# --- 1. active-unit pointers agree --------------------------------------------


def speckit_block(text: str) -> str | None:
    """The SPECKIT START..END block, markers included, or None when absent."""

    match = SPECKIT_BLOCK.search(text)
    return match.group(0) if match else None


def _read(root: Path, relative: str) -> str:
    path = root / relative
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def active_unit_pointers(root: Path) -> dict[str, str | None]:
    """Every place that names the active unit, mapped to the unit it names."""

    pointers: dict[str, str | None] = {}

    feature_text = _read(root, ".specify/feature.json")
    feature_dir = (
        json.loads(feature_text).get("feature_directory", "") if feature_text else ""
    )
    feature = re.fullmatch(rf"specs/({UNIT})/?", feature_dir)
    pointers[".specify/feature.json"] = feature.group(1) if feature else None

    board = _read(root, "docs/loopplane-agent-board.md")
    unit_row = BOARD_ACTIVE_UNIT.search(board)
    dir_row = BOARD_ACTIVE_DIR.search(board)
    pointers["board 'Active unit'"] = unit_row.group("unit") if unit_row else None
    pointers["board 'Active feature directory'"] = (
        dir_row.group("unit") if dir_row else None
    )

    for name in ("AGENTS.md", "CLAUDE.md"):
        block = speckit_block(_read(root, name))
        plan = BLOCK_PLAN.search(block) if block else None
        pointers[f"{name} SPECKIT block"] = plan.group("unit") if plan else None
    return pointers


def active_unit_disagreements(root: Path) -> list[str]:
    """Pointers that are missing, or that name a different unit than the rest.

    feature.json and the two board rows must always agree. The two SPECKIT blocks
    must agree with each other, and with feature.json too once the unit has a
    plan.md: `specify` moves feature.json before `plan` rewrites the blocks.
    """

    pointers = active_unit_pointers(root)
    problems = [
        f"{name}: no active unit found"
        for name, unit in pointers.items()
        if unit is None
    ]
    blocks = {name: unit for name, unit in pointers.items() if "SPECKIT" in name}
    others = {name: unit for name, unit in pointers.items() if name not in blocks}
    feature = pointers[".specify/feature.json"]
    plan = root / "specs" / feature / "plan.md" if feature else None
    unplanned = plan is not None and not plan.is_file()
    groups = (others, blocks) if unplanned else (pointers,)
    for group in groups:
        if len({unit for unit in group.values() if unit is not None}) > 1:
            problems.append(f"active unit pointers disagree: {pointers}")
            break
    return problems


def test_active_unit_pointers_agree() -> None:
    problems = active_unit_disagreements(REPO_ROOT)
    assert not problems, "\n".join(problems)


def _write_unit_tree(
    root: Path, *, feature: str, board: str, agents: str, claude: str
) -> None:
    (root / ".specify").mkdir(parents=True)
    (root / ".specify" / "feature.json").write_text(
        json.dumps({"feature_directory": f"specs/{feature}"}), encoding="utf-8"
    )
    (root / "docs").mkdir()
    (root / "docs" / "loopplane-agent-board.md").write_text(
        f"| Active unit | **{board}** - Verified. |\n"
        f"| Active feature directory | `specs/{board}`, from feature.json. |\n",
        encoding="utf-8",
    )
    for name, unit in (("AGENTS.md", agents), ("CLAUDE.md", claude)):
        (root / name).write_text(_block(unit) + "\n# Title\n", encoding="utf-8")


def _block(unit: str) -> str:
    return (
        "<!-- SPECKIT START -->\n"
        "For additional context, read the current plan\n"
        f"at specs/{unit}/plan.md\n"
        "<!-- SPECKIT END -->\n"
    )


def test_agreeing_pointers_pass_the_unit_check(tmp_path: Path) -> None:
    unit = "095-desktop-workspace-tools"
    _write_unit_tree(tmp_path, feature=unit, board=unit, agents=unit, claude=unit)
    assert active_unit_disagreements(tmp_path) == []


def test_a_stale_speckit_pointer_is_reported(tmp_path: Path) -> None:
    unit = "095-desktop-workspace-tools"
    _write_unit_tree(
        tmp_path,
        feature=unit,
        board=unit,
        agents=unit,
        claude="090-subagent-fanout-cap",
    )
    problems = active_unit_disagreements(tmp_path)
    assert len(problems) == 1 and "disagree" in problems[0]


PREVIOUS_UNIT = "095-desktop-workspace-tools"
NEW_UNIT = "096-desktop-tools-polish"


def _add_plan(root: Path, unit: str) -> None:
    (root / "specs" / unit).mkdir(parents=True)
    (root / "specs" / unit / "plan.md").write_text("# Plan\n", encoding="utf-8")


def test_speckit_blocks_may_lag_a_unit_that_has_no_plan_yet(tmp_path: Path) -> None:
    # Between `specify` and `plan`, feature.json and the board name the new unit
    # while the SPECKIT blocks, which `plan` rewrites, still name the previous one.
    _write_unit_tree(
        tmp_path,
        feature=NEW_UNIT,
        board=NEW_UNIT,
        agents=PREVIOUS_UNIT,
        claude=PREVIOUS_UNIT,
    )
    assert active_unit_disagreements(tmp_path) == []


def test_speckit_blocks_lagging_a_planned_unit_are_reported(tmp_path: Path) -> None:
    _write_unit_tree(
        tmp_path,
        feature=NEW_UNIT,
        board=NEW_UNIT,
        agents=PREVIOUS_UNIT,
        claude=PREVIOUS_UNIT,
    )
    _add_plan(tmp_path, NEW_UNIT)
    problems = active_unit_disagreements(tmp_path)
    assert len(problems) == 1 and "disagree" in problems[0]


def test_lagging_speckit_blocks_must_still_agree_with_each_other(
    tmp_path: Path,
) -> None:
    _write_unit_tree(
        tmp_path,
        feature=NEW_UNIT,
        board=NEW_UNIT,
        agents=PREVIOUS_UNIT,
        claude="090-subagent-fanout-cap",
    )
    problems = active_unit_disagreements(tmp_path)
    assert len(problems) == 1 and "disagree" in problems[0]


def test_a_board_that_disagrees_with_feature_is_reported_without_a_plan(
    tmp_path: Path,
) -> None:
    _write_unit_tree(
        tmp_path,
        feature=NEW_UNIT,
        board=PREVIOUS_UNIT,
        agents=PREVIOUS_UNIT,
        claude=PREVIOUS_UNIT,
    )
    problems = active_unit_disagreements(tmp_path)
    assert len(problems) == 1 and "disagree" in problems[0]


def test_a_missing_pointer_is_reported(tmp_path: Path) -> None:
    unit = "095-desktop-workspace-tools"
    _write_unit_tree(tmp_path, feature=unit, board=unit, agents=unit, claude=unit)
    (tmp_path / "CLAUDE.md").write_text("# no block here\n", encoding="utf-8")
    assert active_unit_disagreements(tmp_path) == [
        "CLAUDE.md SPECKIT block: no active unit found"
    ]


# --- 2. CLAUDE.md block mirrors AGENTS.md block ---------------------------------


def speckit_block_mismatch(agents_text: str, claude_text: str) -> str | None:
    """A description of how the two blocks differ, or None when byte-identical."""

    agents = speckit_block(agents_text)
    claude = speckit_block(claude_text)
    if agents is None or claude is None:
        return "a SPECKIT block is missing from AGENTS.md or CLAUDE.md"
    if agents != claude:
        return f"CLAUDE.md block differs from AGENTS.md block:\n{claude!r}\n{agents!r}"
    return None


def test_claude_speckit_block_is_identical_to_agents_block() -> None:
    mismatch = speckit_block_mismatch(
        _read(REPO_ROOT, "AGENTS.md"), _read(REPO_ROOT, "CLAUDE.md")
    )
    assert mismatch is None, mismatch


def test_identical_blocks_pass_the_mirror_check() -> None:
    text = _block("095-x") + "\nrest\n"
    assert speckit_block_mismatch(text, text + "different tail\n") is None


def test_a_differing_block_is_reported_by_the_mirror_check() -> None:
    assert speckit_block_mismatch(_block("095-x"), _block("090-y")) is not None
    assert speckit_block_mismatch(
        _block("095-x"), _block("095-x").replace("\n", "\r\n")
    )
    assert speckit_block_mismatch("no block", _block("095-x")) is not None


# --- 3. backticked repository paths exist ---------------------------------------


def tracked_top_level(root: Path) -> set[str]:
    """First path segments of everything git tracks, so root files count."""

    listing = subprocess.run(
        ["git", "ls-files"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout
    return {line.split("/", 1)[0] for line in listing.splitlines() if line}


def candidate_path(token: str, top_levels: set[str] | frozenset[str]) -> str | None:
    """The repository path a backticked token names, or None when it is not one."""

    if any(mark in token for mark in "<*{ ") or "/" not in token:
        return None
    path = token.split("§", 1)[0]
    path = _LINE_SUFFIX.sub("", path).rstrip("/")
    first = path.split("/", 1)[0]
    if first in UNTRACKED_BY_DESIGN or first not in top_levels:
        return None
    return path or None


def dangling_paths(
    root: Path, documents: tuple[str, ...], top_levels: set[str]
) -> list[str]:
    """`document: path` for every backticked path that does not exist under root."""

    dangling: list[str] = []
    for document in documents:
        text = _FENCE.sub("", _read(root, document))
        for token in _INLINE_CODE.findall(text):
            path = candidate_path(token.strip(), top_levels)
            if path is not None and not (root / path).exists():
                dangling.append(f"{document}: {path}")
    return dangling


def test_backticked_paths_in_agent_documents_exist() -> None:
    top_levels = KNOWN_TOP_LEVEL | tracked_top_level(REPO_ROOT)
    for document in PATH_CHECKED_DOCUMENTS:
        assert (REPO_ROOT / document).is_file(), f"{document} is not a file"
    dangling = dangling_paths(REPO_ROOT, PATH_CHECKED_DOCUMENTS, top_levels)
    assert not dangling, "backticked paths that do not exist:\n" + "\n".join(dangling)


def test_a_dangling_backticked_path_is_reported(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "real.md").write_text("x", encoding="utf-8")
    (tmp_path / "NOTES.md").write_text(
        "See `docs/real.md` and `docs/real.md:12`, `docs/real.md` §E, `docs/`.\n"
        "Gone: `docs/gone.md`, `src/missing/` and `docs/gone2.md:3-9`.\n"
        "Skipped: `docs/<unit>/x`, `docs/*.md`, `docs/{a,b}`, `docs/a b`,\n"
        "`README.md`, `openspec/` and `openspec/changes/x`.\n"
        "```\n`docs/in-a-fence.md`\n```\n",
        encoding="utf-8",
    )
    assert dangling_paths(tmp_path, ("NOTES.md",), set(KNOWN_TOP_LEVEL)) == [
        "NOTES.md: docs/gone.md",
        "NOTES.md: src/missing",
        "NOTES.md: docs/gone2.md",
    ]


def test_a_root_file_tracked_by_git_counts_as_a_path_root() -> None:
    assert candidate_path("pyproject.toml/x", {"pyproject.toml"}) == "pyproject.toml/x"
    assert candidate_path("pyproject.toml/x", set()) is None


# --- 4. openspec/ is not tracked -----------------------------------------------


def tracked_openspec_files(root: Path) -> list[str]:
    """Files under openspec/ that git tracks (there must be none)."""

    result = subprocess.run(
        ["git", "ls-files", "openspec"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return [line for line in result.stdout.splitlines() if line]


def test_openspec_is_not_tracked() -> None:
    tracked = tracked_openspec_files(REPO_ROOT)
    assert not tracked, "openspec/ must stay untracked:\n" + "\n".join(tracked)


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def test_a_tracked_openspec_file_is_reported(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / "openspec").mkdir()
    (tmp_path / "openspec" / "spec.md").write_text("x", encoding="utf-8")
    (tmp_path / "other.md").write_text("x", encoding="utf-8")
    assert tracked_openspec_files(tmp_path) == []  # present but untracked
    _git(tmp_path, "add", "openspec/spec.md", "other.md")
    assert tracked_openspec_files(tmp_path) == ["openspec/spec.md"]


# --- 5. README carries no unit references --------------------------------------


def readme_unit_references(text: str) -> list[str]:
    """Every match of a unit-reference shape in the (unfenced) README text."""

    unfenced = _FENCE.sub("", text)
    return [
        match.group(0)
        for pattern in README_UNIT_PATTERNS
        for match in pattern.finditer(unfenced)
    ]


def test_readme_has_no_unit_references() -> None:
    found = readme_unit_references(_read(REPO_ROOT, "README.md"))
    assert not found, (
        f"README.md names units (the board and CHANGELOG own that): {found}"
    )


def test_unit_references_in_readme_text_are_reported() -> None:
    assert readme_unit_references("See specs/095-desktop and unit 095.") == [
        "specs/095-",
        "unit 095",
        "095-desktop",
    ]
    assert readme_unit_references("Units 084–090 and **091–094**, **090**.") == [
        "Units 084",
        "**091–094**",
        "**090**",
    ]


def test_versions_ports_and_years_are_not_unit_references() -> None:
    text = "Version 0.5.0 on port 8080 since 2026, ADR 0023, 100% and 3.12-slim."
    assert readme_unit_references(text) == []


# --- 6. board unit rows match the table header ----------------------------------

_UNPAIRED_PIPE = re.compile(r"(?<!\\)\|")
_BOARD_UNIT_ROW = re.compile(r"^\| \*\*(?P<unit>\d{3}-[^*]*)\*\*")


def _cell_count(line: str) -> int:
    """Cells in a table row: pipes not preceded by a backslash, outer pipes dropped."""

    return len(_UNPAIRED_PIPE.split(line.strip()[1:-1]))


def board_row_shape_problems(board_text: str) -> list[str]:
    """`<unit>: <n> cells, header has <m>` for each unit row off the header's width."""

    header = next(
        (line for line in board_text.splitlines() if line.startswith("| Unit |")), None
    )
    if header is None:
        return ["no table header starting with '| Unit |'"]
    expected = _cell_count(header)
    problems: list[str] = []
    for line in board_text.splitlines():
        row = _BOARD_UNIT_ROW.match(line)
        if row and _cell_count(line) != expected:
            problems.append(
                f"{row.group('unit')}: {_cell_count(line)} cells, header has {expected}"
            )
    return problems


def test_board_unit_rows_match_the_header() -> None:
    problems = board_row_shape_problems(
        _read(REPO_ROOT, "docs/loopplane-agent-board.md")
    )
    assert not problems, "board rows with the wrong number of cells:\n" + "\n".join(
        problems
    )


def test_a_board_row_with_the_wrong_cell_count_is_reported() -> None:
    board = (
        "| Unit | Feature Directory | Status |\n"
        "| ---- | ----------------- | ------ |\n"
        "| **001-good** | `specs/001-good` | **Verified** |\n"
        "| **002-short** | `specs/002-short` |\n"
        "| **003-extra** | `specs/003-extra` | **Verified** | a | b |\n"
        "| **004-escaped** | `specs/004-escaped` | `a \\| b` |\n"
    )
    assert board_row_shape_problems(board) == [
        "002-short: 2 cells, header has 3",
        "003-extra: 5 cells, header has 3",
    ]
    assert board_row_shape_problems("| **001-x** | y |\n") == [
        "no table header starting with '| Unit |'"
    ]

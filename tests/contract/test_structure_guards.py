"""Structural guards for four architecture rules that used to be prose only.

1. The root package re-exports nothing: ``src/loopplane/__init__.py`` binds only
   ``__version__``.
2. Third-party imports follow G4 (TARGET_ARCHITECTURE_BOUNDARIES.md §0, §1, §3,
   §8, §10): at module level only the base dependencies are imported, apart from
   the two package-level patterns the document sanctions; the core runtime
   packages of §1 import no provider or infrastructure library in any scope,
   apart from the one lazy psycopg import §1 names.
3. ``RuntimeConfig`` defaults are off (G5; RISK_REGISTER.md R5): every field
   defaults to None, False, 0 or an empty literal, or is pinned in
   ``DEFAULT_EXCEPTIONS`` below.
4. Only ``permission_mode="auto"`` lets a model answer an ask (ADR 0032 D2;
   §6): ``governance/modes.py`` alone sets ``model_may_answer``, and
   ``governance/combine.py`` alone carries it over when asks combine.

Each guard is a pure function over source text or a source tree; the checks
read source with ``ast`` and never import an optional extra.
"""

from __future__ import annotations

import ast
import dataclasses
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src" / "loopplane"
CONFIG_PATH = SRC_ROOT / "host" / "config.py"

# --- Guard 1: no re-exports from the root package -----------------------------


def root_init_violations(source: str) -> list[str]:
    """Report every module-level statement except the docstring, ``from
    __future__`` imports and the ``__version__`` binding."""
    violations: list[str] = []
    for index, node in enumerate(ast.parse(source).body):
        if (
            index == 0
            and isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            continue
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            continue
        if isinstance(node, ast.Assign) and [
            getattr(target, "id", None) for target in node.targets
        ] == ["__version__"]:
            continue
        if (
            isinstance(node, ast.AnnAssign)
            and getattr(node.target, "id", None) == "__version__"
        ):
            continue
        violations.append(
            f"__init__.py:{node.lineno}: {type(node).__name__} "
            "(the root package binds only __version__)"
        )
    return violations


def test_root_package_binds_only_version() -> None:
    source = (SRC_ROOT / "__init__.py").read_text(encoding="utf-8")
    assert root_init_violations(source) == []


def test_root_guard_rejects_a_seeded_reexport() -> None:
    source = (
        '"""Doc."""\n'
        "from __future__ import annotations\n"
        "from loopplane.host import LoopPlaneHost\n"
        '__version__ = "0.0.0"\n'
        "__all__ = ['LoopPlaneHost']\n"
        "def helper():\n    pass\n"
    )
    assert root_init_violations(source) == [
        "__init__.py:3: ImportFrom (the root package binds only __version__)",
        "__init__.py:5: Assign (the root package binds only __version__)",
        "__init__.py:6: FunctionDef (the root package binds only __version__)",
    ]


# --- Guard 2: third-party imports ---------------------------------------------

# Base dependencies (G4); test_packaging.py pins them in
# test_runtime_dependencies_are_unchanged.
BASE_DEPS = frozenset({"anyio", "pydantic", "jsonschema"})

# Module-level runtime imports beyond the base, by package (G4 ③: only webapi).
PACKAGE_RUNTIME_ALLOW: dict[str, frozenset[str]] = {
    "webapi": frozenset({"fastapi", "starlette"}),
}

# Module-level runtime imports beyond the base, by file (G4 ④: observability's
# overlay, which observability/__init__.py imports only behind the env gate and
# try/except ImportError).
FILE_RUNTIME_ALLOW: dict[str, frozenset[str]] = {
    "observability/overlay.py": frozenset({"opentelemetry"}),
}

# TARGET_ARCHITECTURE_BOUNDARIES.md §1: the provider-neutral core.
CORE_ENTRIES = frozenset(
    {
        "loop",
        "model",
        "gateway",
        "events",
        "context",
        "errors",
        "hooks",
        "approval",
        "budget",
        "artifacts",
        "checkpoint",
        "memory",
        "controller",
        "fairness",
        "line_patterns",
    }
)

# Provider and infrastructure libraries the core must not import in any scope.
PROVIDER_INFRA_LIBS = frozenset(
    {
        "anthropic",
        "openai",
        "google",
        "mcp",
        "docker",
        "requests",
        "httpx",
        "psycopg",
        "fastapi",
        "starlette",
        "uvicorn",
        "jwt",
        "opentelemetry",
    }
)

# §1 "Optional-dependency rules": the core's only lazy (function-scoped) import.
CORE_LAZY_ALLOW: dict[str, frozenset[str]] = {
    "checkpoint/postgres.py": frozenset({"psycopg"}),
}


def _is_type_checking_test(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "TYPE_CHECKING") or (
        isinstance(node, ast.Attribute) and node.attr == "TYPE_CHECKING"
    )


def _collect_absolute_imports(
    node: ast.AST, *, collected: list[tuple[str, int, str]], scope: str = "runtime"
) -> None:
    """Collect (top-level module, line, scope) like test_import_matrix.py does:
    ``if TYPE_CHECKING:`` bodies are "type-checking", function bodies are
    "function-scoped", everything else (try bodies included) is "runtime"."""
    if isinstance(node, ast.Import):
        collected.extend(
            (alias.name.split(".")[0], node.lineno, scope) for alias in node.names
        )
        return
    if isinstance(node, ast.ImportFrom):
        if node.level == 0 and node.module:
            collected.append((node.module.split(".")[0], node.lineno, scope))
        return
    if isinstance(node, ast.If) and _is_type_checking_test(node.test):
        for child in node.body:
            _collect_absolute_imports(child, collected=collected, scope="type-checking")
        for child in node.orelse:
            _collect_absolute_imports(child, collected=collected, scope=scope)
        return
    child_scope = (
        "function-scoped"
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and scope == "runtime"
        else scope
    )
    for child in ast.iter_child_nodes(node):
        _collect_absolute_imports(child, collected=collected, scope=child_scope)


def _is_third_party(top: str) -> bool:
    return top not in {"loopplane", "__future__"} and (
        top not in sys.stdlib_module_names
    )


def third_party_violations(source_root: Path) -> list[str]:
    """Return G4 diagnostics for every ``*.py`` under ``source_root``."""
    violations: list[str] = []
    for path in sorted(source_root.rglob("*.py")):
        relative = path.relative_to(source_root).as_posix()
        entry = relative.split("/")[0].removesuffix(".py")
        imports: list[tuple[str, int, str]] = []
        _collect_absolute_imports(
            ast.parse(path.read_text(encoding="utf-8")), collected=imports
        )
        for top, lineno, scope in imports:
            if not _is_third_party(top):
                continue
            if scope == "runtime":
                allowed = (
                    BASE_DEPS
                    | PACKAGE_RUNTIME_ALLOW.get(entry, frozenset())
                    | FILE_RUNTIME_ALLOW.get(relative, frozenset())
                )
                if top not in allowed:
                    violations.append(
                        f"{relative}:{lineno}: scope=runtime; import={top}; "
                        "rule=G4 module-level imports are base deps only"
                    )
                    continue
            if (
                entry in CORE_ENTRIES
                and top in PROVIDER_INFRA_LIBS
                and not (
                    scope == "function-scoped"
                    and top in CORE_LAZY_ALLOW.get(relative, frozenset())
                )
            ):
                violations.append(
                    f"{relative}:{lineno}: scope={scope}; import={top}; "
                    "rule=§1 core imports no provider or infrastructure library"
                )
    return violations


def test_third_party_imports_follow_g4_on_the_real_tree() -> None:
    assert third_party_violations(SRC_ROOT) == []


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_third_party_guard_rejects_seeded_violations(tmp_path: Path) -> None:
    root = tmp_path / "loopplane"
    _write(root, "loop/__init__.py", "import os\nimport anyio\nimport httpx\n")
    _write(
        root,
        "gateway/x.py",
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    from mcp import ClientSession\n"
        "def f():\n    import openai\n",
    )
    _write(root, "checkpoint/sqlite.py", "def f():\n    import psycopg\n")
    _write(root, "adapters/openai/config.py", "from openai import OpenAI\n")
    _write(root, "host/x.py", "import fastapi\n")
    _write(root, "observability/__init__.py", "import opentelemetry\n")
    assert third_party_violations(root) == [
        "adapters/openai/config.py:1: scope=runtime; import=openai; "
        "rule=G4 module-level imports are base deps only",
        "checkpoint/sqlite.py:2: scope=function-scoped; import=psycopg; "
        "rule=§1 core imports no provider or infrastructure library",
        "gateway/x.py:3: scope=type-checking; import=mcp; "
        "rule=§1 core imports no provider or infrastructure library",
        "gateway/x.py:5: scope=function-scoped; import=openai; "
        "rule=§1 core imports no provider or infrastructure library",
        "host/x.py:1: scope=runtime; import=fastapi; "
        "rule=G4 module-level imports are base deps only",
        "loop/__init__.py:3: scope=runtime; import=httpx; "
        "rule=G4 module-level imports are base deps only",
        "observability/__init__.py:1: scope=runtime; import=opentelemetry; "
        "rule=G4 module-level imports are base deps only",
    ]


def test_third_party_guard_accepts_the_sanctioned_patterns(tmp_path: Path) -> None:
    root = tmp_path / "loopplane"
    _write(root, "checkpoint/postgres.py", "def f():\n    import psycopg\n")
    _write(root, "webapi/app.py", "import fastapi\nfrom starlette import x\n")
    _write(root, "observability/overlay.py", "from opentelemetry import trace\n")
    _write(
        root,
        "adapters/mcp/oauth.py",
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    import httpx\n"
        "def f():\n    import mcp.client.auth\n",
    )
    assert third_party_violations(root) == []


# --- Guard 3: RuntimeConfig defaults are off ----------------------------------

REQUIRED = object()  # marker: the field has no default and must be passed

# Fields whose default is not "off", with the pinned current value. Changing one
# of these, or adding a field to this table, is a default-value change: a human
# approval gate (a default value is on the stop-and-ask list in AGENTS.md).
DEFAULT_EXCEPTIONS: dict[str, object] = {
    "model": REQUIRED,
}

_OFF_VALUES: tuple[object, ...] = (None, False, 0, 0.0, "", (), [], {})


def _is_off(value: object) -> bool:
    return any(type(value) is type(off) and value == off for off in _OFF_VALUES)


def _runtime_config_fields(source: str) -> list[tuple[str, ast.AnnAssign]]:
    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef) and node.name == "RuntimeConfig":
            return [
                (item.target.id, item)
                for item in node.body
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
            ]
    raise AssertionError("class RuntimeConfig not found")


def runtime_config_default_violations(source: str) -> list[str]:
    """Report RuntimeConfig fields whose default is not off and not pinned."""
    violations: list[str] = []
    seen: set[str] = set()
    for name, item in _runtime_config_fields(source):
        seen.add(name)
        if item.value is None:
            current: object = REQUIRED
            shown = "<required>"
        else:
            try:
                current = ast.literal_eval(item.value)
            except ValueError:
                violations.append(
                    f"config.py:{item.lineno}: {name}: default "
                    f"{ast.unparse(item.value)} is not a literal off value"
                )
                continue
            shown = repr(current)
        if name in DEFAULT_EXCEPTIONS:
            pinned = DEFAULT_EXCEPTIONS[name]
            if current is not pinned and (
                type(current) is not type(pinned) or current != pinned
            ):
                violations.append(
                    f"config.py:{item.lineno}: {name}: default {shown} differs "
                    "from the pinned exception"
                )
            continue
        if current is REQUIRED or not _is_off(current):
            violations.append(
                f"config.py:{item.lineno}: {name}: default {shown} is not off"
            )
    for name in sorted(DEFAULT_EXCEPTIONS.keys() - seen):
        violations.append(f"config.py: {name}: stale entry in DEFAULT_EXCEPTIONS")
    return violations


def test_runtime_config_defaults_are_off() -> None:
    source = CONFIG_PATH.read_text(encoding="utf-8")
    assert runtime_config_default_violations(source) == []


def test_defaults_guard_reads_every_runtime_config_field() -> None:
    # The AST reader must see exactly the dataclass's fields, so a field added
    # some other way (a base class, a decorator) cannot slip past it.
    from loopplane.host.config import RuntimeConfig

    source = CONFIG_PATH.read_text(encoding="utf-8")
    ast_names = [name for name, _ in _runtime_config_fields(source)]
    assert ast_names == [field.name for field in dataclasses.fields(RuntimeConfig)]


def test_defaults_guard_rejects_seeded_violations() -> None:
    source = (
        "class RuntimeConfig:\n"
        "    model: object = None\n"
        "    shiny: bool = True\n"
        "    cap: int = 3\n"
        "    other: object = field(default_factory=list)\n"
        "    needed: str\n"
        "    quiet: int | None = None\n"
    )
    assert runtime_config_default_violations(source) == [
        "config.py:2: model: default None differs from the pinned exception",
        "config.py:3: shiny: default True is not off",
        "config.py:4: cap: default 3 is not off",
        "config.py:5: other: default field(default_factory=list) "
        "is not a literal off value",
        "config.py:6: needed: default <required> is not off",
    ]


def test_defaults_guard_rejects_a_stale_exception() -> None:
    source = "class RuntimeConfig:\n    quiet: int | None = None\n"
    assert runtime_config_default_violations(source) == [
        "config.py: model: stale entry in DEFAULT_EXCEPTIONS"
    ]


# --- Guard 4: who may let a model answer an ask --------------------------------


def model_may_answer_setters(source_root: Path) -> list[tuple[str, str]]:
    """Every place that gives ``model_may_answer`` a value other than ``False``: a
    keyword, a key of a dict, or an assignment. The field's own default is none."""
    name, found = "model_may_answer", []
    for path in sorted(source_root.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            values: list[ast.expr | None] = []
            if isinstance(node, ast.keyword) and node.arg == name:
                values = [node.value]
            elif isinstance(node, ast.Dict):
                values = [
                    value
                    for key, value in zip(node.keys, node.values, strict=True)
                    if isinstance(key, ast.Constant) and key.value == name
                ]
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
                if any(
                    name in (getattr(t, "attr", ""), getattr(t, "id", ""))
                    for t in targets
                ):
                    values = [node.value]
            found += [
                (path.relative_to(source_root).as_posix(), ast.unparse(value))
                for value in values
                if value is not None
                and not (isinstance(value, ast.Constant) and value.value is False)
            ]
    return found


def test_only_the_auto_mode_lets_a_model_answer() -> None:
    assert model_may_answer_setters(SRC_ROOT) == [
        (
            "governance/combine.py",
            "ask.model_may_answer and verdict.model_may_answer",
        ),
        ("governance/modes.py", "True"),
    ]


def test_the_model_may_answer_guard_sees_every_way_to_set_it(tmp_path: Path) -> None:
    (tmp_path / "seeded.py").write_text(
        "PolicyAsk(reason='x', model_may_answer=True)\n"
        "ask.model_may_answer = yes\n"
        "replace(ask, **{'model_may_answer': 1})\n"
        "PolicyAsk(reason='x', model_may_answer=False)\n"
        "class PolicyAsk:\n    model_may_answer: bool = False\n",
        encoding="utf-8",
    )

    found = model_may_answer_setters(tmp_path)
    assert sorted(value for _, value in found) == ["1", "True", "yes"]

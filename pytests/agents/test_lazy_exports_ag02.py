"""Wave 2A Group A (AG-02) tests for PEP 562 lazy `stackhand.agents` package exports."""

from __future__ import annotations

import ast
import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

import stackhand.agents as agents_pkg

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_INIT = REPO_ROOT / "stackhand" / "agents" / "__init__.py"

HEAVY_AGENT_SUBMODULES: tuple[str, ...] = (
    "stackhand.agents.acceptance",
    "stackhand.agents.add_graph",
    "stackhand.agents.work_graph",
    "stackhand.agents.local_agent",
    "stackhand.agents.executor",
    "stackhand.agents.runtime",
    "stackhand.agents.observability",
    "stackhand.agents.dispatch",
    "stackhand.agents.prompts",
    "stackhand.agents.feedback",
    "stackhand.agents.schema_validation",
)


def _run_python_json(code: str) -> tuple[dict[str, object], str]:
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Subprocess failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return json.loads(proc.stdout), proc.stderr


def test_ag02_exports_table_type_checking_and_all_parity() -> None:
    """`_EXPORTS`, `__all__`, and `if TYPE_CHECKING:` stubs stay in exact 1-to-1 sync."""
    source = AGENTS_INIT.read_text(encoding="utf-8")
    tree = ast.parse(source)

    # Zero eager relative submodule imports at module top level.
    eager_relative = [
        node.module
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.level >= 1
    ]
    assert eager_relative == []

    # Parse `if TYPE_CHECKING:` block.
    tc_map: dict[str, tuple[str, str]] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "TYPE_CHECKING"
        ):
            for stmt in node.body:
                if isinstance(stmt, ast.ImportFrom) and stmt.level == 1 and stmt.module:
                    for alias in stmt.names:
                        export_name = alias.asname or alias.name
                        assert export_name not in tc_map, f"Duplicate TYPE_CHECKING import: {export_name}"
                        tc_map[export_name] = (f".{stmt.module}", alias.name)

    exports: dict[str, tuple[str, str]] = agents_pkg._EXPORTS
    all_names = agents_pkg.__all__

    assert len(all_names) == len(set(all_names)), "__all__ contains duplicates"
    assert len(exports) == len(all_names) == 351
    assert set(exports) == set(all_names)
    assert exports == tc_map


def test_ag02_every_exported_symbol_resolves_identically_and_dir_and_unknown_attr() -> None:
    """Every symbol in `__all__` resolves identically to its source submodule; `__dir__` & unknown attrs work."""
    exports: dict[str, tuple[str, str]] = agents_pkg._EXPORTS

    for name in agents_pkg.__all__:
        rel_mod, attr_name = exports[name]
        mod = importlib.import_module(rel_mod, agents_pkg.__name__)
        expected = getattr(mod, attr_name)
        actual = getattr(agents_pkg, name)
        assert actual is expected, f"Lazy export {name!r} diverged from {rel_mod}.{attr_name}"

    pkg_dir = dir(agents_pkg)
    assert pkg_dir == sorted(set(pkg_dir))
    assert set(agents_pkg.__all__).issubset(set(pkg_dir))

    missing_name = "_nonexistent_ag02_symbol"
    assert not hasattr(agents_pkg, missing_name)
    with pytest.raises(AttributeError, match=f"has no attribute {missing_name!r}"):
        getattr(agents_pkg, missing_name)


def test_ag02_cold_import_stackhand_agents_loads_zero_heavy_deps() -> None:
    """Fresh `import stackhand.agents` loads zero submodules and zero heavy third-party/sibling packages."""
    payload, stderr = _run_python_json(
        """
import json, sys
import stackhand.agents
forbidden = [
    "langgraph",
    "asyncssh",
    "sqlalchemy",
    "opentelemetry",
    "langchain_core",
    "stackhand.app",
    "stackhand.handles",
    "stackhand.inference",
]
bad_deps = [m for m in forbidden if m in sys.modules]
loaded_agent_submods = sorted(m for m in sys.modules if m.startswith("stackhand.agents."))
print(json.dumps({"bad_deps": bad_deps, "loaded_agent_submods": loaded_agent_submods}))
"""
    )
    assert payload["bad_deps"] == []
    assert payload["loaded_agent_submods"] == []
    assert "CryptographyDeprecationWarning" not in stderr


def test_ag02_cold_import_pure_serialization_export_is_surgically_lazy() -> None:
    """`from stackhand.agents import count_words` loads only `serialization`, zero heavy deps."""
    payload, stderr = _run_python_json(
        """
import json, sys
import stackhand.agents as pkg
from stackhand.agents import count_words

assert count_words("один два три") == 3
assert "count_words" in pkg.__dict__
loaded_agent_submods = sorted(m for m in sys.modules if m.startswith("stackhand.agents."))
forbidden = [
    "langgraph",
    "asyncssh",
    "sqlalchemy",
    "opentelemetry",
    "langchain_core",
    "stackhand.app",
    "stackhand.handles",
    "stackhand.inference",
]
bad_deps = [m for m in forbidden if m in sys.modules]
print(json.dumps({"bad_deps": bad_deps, "loaded_agent_submods": loaded_agent_submods}))
"""
    )
    assert payload["bad_deps"] == []
    assert payload["loaded_agent_submods"] == ["stackhand.agents.serialization"]
    assert "CryptographyDeprecationWarning" not in stderr


def test_ag02_cold_import_agents_types_breaks_heavy_graph_and_ssh_pull() -> None:
    """`from stackhand.agents.types import CloseReason, GraphMode, WaitKind` never pulls heavy modules."""
    payload, stderr = _run_python_json(
        """
import json, sys
from stackhand.agents.types import CloseReason, GraphMode, WaitKind

assert CloseReason is not None and GraphMode is not None and WaitKind is not None
bad = [
    m
    for m in (
        "langgraph",
        "asyncssh",
        "sqlalchemy",
        "stackhand.app",
        "stackhand.handles",
        "stackhand.agents.acceptance",
        "stackhand.agents.add_graph",
        "stackhand.agents.work_graph",
    )
    if m in sys.modules
]
loaded_agent_submods = sorted(m for m in sys.modules if m.startswith("stackhand.agents."))
print(json.dumps({"bad": bad, "loaded_agent_submods": loaded_agent_submods}))
"""
    )
    assert payload["bad"] == []
    assert payload["loaded_agent_submods"] == ["stackhand.agents.types"]
    assert "CryptographyDeprecationWarning" not in stderr


def test_ag02_cold_import_app_schemas_never_triggers_heavy_agent_submodules() -> None:
    """Importing `stackhand.app.schemas` no longer pulls heavy `stackhand.agents` modules (cycle broken)."""
    heavy_json = json.dumps(list(HEAVY_AGENT_SUBMODULES))
    payload, _stderr = _run_python_json(
        f"""
import json, sys
import stackhand.app.schemas

heavy = {heavy_json}
loaded_heavy = [m for m in heavy if m in sys.modules]
print(json.dumps({{"loaded_heavy": loaded_heavy}}))
"""
    )
    assert payload["loaded_heavy"] == []


def test_ag02_fresh_interpreter_lazy_from_import_and_cache() -> None:
    """`from stackhand.agents import ...` works across lightweight & heavy exports in a fresh interpreter."""
    payload, _stderr = _run_python_json(
        """
import json
import stackhand.agents as pkg
from stackhand.agents import (
    AddConsentPayload,
    WorkGraphState,
    build_work_graph,
    load_orchestrator_prompt,
)

cached = all(
    name in pkg.__dict__
    for name in ("AddConsentPayload", "WorkGraphState", "build_work_graph", "load_orchestrator_prompt")
)
print(json.dumps({
    "cached": cached,
    "prompt_role": load_orchestrator_prompt().role,
    "callable_build": callable(build_work_graph),
    "classes_ok": AddConsentPayload.__name__ == "AddConsentPayload" and WorkGraphState.__name__ == "WorkGraphState",
}))
"""
    )
    assert payload == {
        "cached": True,
        "prompt_role": "orchestrator",
        "callable_build": True,
        "classes_ok": True,
    }

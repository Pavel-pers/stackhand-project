"""Repository-wide architectural DAG, lazy-import, link-integrity, and hygiene gates."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
STACKHAND_ROOT = REPO_ROOT / "stackhand"
DESIGN_DOC_PATH = REPO_ROOT / "docs" / "design_doc.md"
TOPOLOGY_PATH = REPO_ROOT / "infra" / "topology.json"

CORE_INFERENCE_MODULES = frozenset(
    {
        "client",
        "codec",
        "context",
        "profiles",
        "renderer",
        "tokenizer",
        "turn",
        "types",
        "gpu_sampler",
        "scripted",
        "calibration",
    }
)


def _iter_py_files(base: Path) -> list[Path]:
    return sorted(p for p in base.rglob("*.py") if "__pycache__" not in p.parts)


def _module_name_for_path(path: Path) -> str:
    rel = path.relative_to(REPO_ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _extract_imported_modules(path: Path, *, include_type_checking: bool = False) -> set[str]:
    """Extract all imported module names from a Python source file."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    current_mod = _module_name_for_path(path)
    is_pkg = path.name == "__init__.py"
    pkg_parts = current_mod.split(".") if is_pkg else current_mod.split(".")[:-1]
    found: set[str] = set()

    def _visit_block(stmts: list[ast.stmt]) -> None:
        for stmt in stmts:
            if not include_type_checking and isinstance(stmt, ast.If):
                test = stmt.test
                if (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
                    isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
                ):
                    _visit_block(stmt.orelse)
                    continue
            for node in ast.walk(stmt):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        found.add(alias.name)
                elif isinstance(node, ast.ImportFrom):
                    if node.level > 0:
                        up = node.level - 1
                        base = pkg_parts[: len(pkg_parts) - up] if up > 0 else list(pkg_parts)
                        if node.module:
                            found.add(".".join([*base, node.module]))
                        else:
                            for alias in node.names:
                                found.add(".".join([*base, alias.name]))
                    elif node.module:
                        found.add(node.module)

    _visit_block(tree.body)
    return found


def _extract_top_level_imports(path: Path) -> set[str]:
    """Extract ONLY top-level runtime imports (excluding TYPE_CHECKING and function/class bodies)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    current_mod = _module_name_for_path(path)
    is_pkg = path.name == "__init__.py"
    pkg_parts = current_mod.split(".") if is_pkg else current_mod.split(".")[:-1]
    found: set[str] = set()

    def _scan_stmt(stmt: ast.stmt) -> None:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if isinstance(stmt, ast.If):
            test = stmt.test
            if (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
                isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
            ):
                for s in stmt.orelse:
                    _scan_stmt(s)
                return
            for s in stmt.body + stmt.orelse:
                _scan_stmt(s)
            return
        if isinstance(stmt, ast.Try):
            for s in stmt.body + stmt.orelse + stmt.finalbody:
                _scan_stmt(s)
            for handler in stmt.handlers:
                for s in handler.body:
                    _scan_stmt(s)
            return
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                found.add(alias.name)
        elif isinstance(stmt, ast.ImportFrom):
            if stmt.level > 0:
                up = stmt.level - 1
                base = pkg_parts[: len(pkg_parts) - up] if up > 0 else list(pkg_parts)
                if stmt.module:
                    found.add(".".join([*base, node_mod := stmt.module]))
                    del node_mod
                else:
                    for alias in stmt.names:
                        found.add(".".join([*base, alias.name]))
            elif stmt.module:
                found.add(stmt.module)

    for top_stmt in tree.body:
        _scan_stmt(top_stmt)
    return found


def _tarjan_sccs(graph: dict[str, set[str]]) -> list[list[str]]:
    index_counter = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    sccs: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for nxt in sorted(graph.get(node, ())):
            if nxt not in graph:
                continue
            if nxt not in indices:
                strongconnect(nxt)
                lowlink[node] = min(lowlink[node], lowlink[nxt])
            elif nxt in on_stack:
                lowlink[node] = min(lowlink[node], indices[nxt])

        if lowlink[node] == indices[node]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == node:
                    break
            sccs.append(sorted(comp))

    for node in sorted(graph):
        if node not in indices:
            strongconnect(node)
    return sccs


def test_zero_stackhand_to_pytests_dependencies() -> None:
    """No runtime module in stackhand/** may import pytests or reference pytests/ asset paths."""
    violations: list[str] = []
    for py_file in _iter_py_files(STACKHAND_ROOT):
        imports = _extract_imported_modules(py_file, include_type_checking=True)
        for mod in sorted(imports):
            if mod == "pytests" or mod.startswith("pytests."):
                violations.append(f"{py_file.relative_to(REPO_ROOT)} imports {mod}")
        text = py_file.read_text(encoding="utf-8")
        if re.search(r"""["']pytests/""", text):
            violations.append(f"{py_file.relative_to(REPO_ROOT)} embeds pytests/ filesystem path")
    assert violations == [], f"stackhand -> pytests violations: {violations}"


def test_handles_has_zero_upward_imports() -> None:
    """Layer 1 stackhand/handles/** must never import app, eval, agents, inference, or sandbox."""
    forbidden = ("stackhand.app", "stackhand.eval", "stackhand.agents", "stackhand.inference", "stackhand.sandbox")
    violations: list[str] = []
    for py_file in _iter_py_files(STACKHAND_ROOT / "handles"):
        for mod in sorted(_extract_imported_modules(py_file, include_type_checking=True)):
            if any(mod == pref or mod.startswith(f"{pref}.") for pref in forbidden):
                violations.append(f"{py_file.relative_to(REPO_ROOT)} -> {mod}")
    assert violations == [], f"Upward imports in stackhand/handles: {violations}"


def test_core_inference_and_analysis_have_zero_upward_imports() -> None:
    """Layer 0 core inference & analysis modules must never import agents, app, handles, eval, or sandbox."""
    forbidden = ("stackhand.agents", "stackhand.app", "stackhand.handles", "stackhand.eval", "stackhand.sandbox")
    targets: list[Path] = [
        STACKHAND_ROOT / "inference" / f"{name}.py" for name in sorted(CORE_INFERENCE_MODULES)
    ]
    targets.append(STACKHAND_ROOT / "inference" / "baseline.py")
    targets.extend(_iter_py_files(STACKHAND_ROOT / "inference" / "analysis"))

    violations: list[str] = []
    for py_file in targets:
        assert py_file.is_file(), f"Missing expected module: {py_file}"
        for mod in sorted(_extract_imported_modules(py_file, include_type_checking=False)):
            if any(mod == pref or mod.startswith(f"{pref}.") for pref in forbidden):
                violations.append(f"{py_file.relative_to(REPO_ROOT)} -> {mod}")
    assert violations == [], f"Upward imports in core inference/analysis: {violations}"


def test_sandbox_never_imports_app_production() -> None:
    """stackhand/sandbox/** must not pull in the stackhand.app.production composition root."""
    violations: list[str] = []
    for py_file in _iter_py_files(STACKHAND_ROOT / "sandbox"):
        for mod in sorted(_extract_imported_modules(py_file, include_type_checking=True)):
            if mod == "stackhand.app.production" or mod.startswith("stackhand.app.production."):
                violations.append(f"{py_file.relative_to(REPO_ROOT)} -> {mod}")
    assert violations == [], f"sandbox -> app.production violations: {violations}"


def test_zero_top_level_module_cycles_in_stackhand() -> None:
    """Every direct top-level import edge and cross-package import edge in stackhand/** must be acyclic."""
    all_files = _iter_py_files(STACKHAND_ROOT)
    mod_to_file = {_module_name_for_path(p): p for p in all_files}
    direct_graph: dict[str, set[str]] = {mod: set() for mod in mod_to_file}
    cross_pkg_graph: dict[str, set[str]] = {mod: set() for mod in mod_to_file}

    for mod, py_file in mod_to_file.items():
        top_imports = _extract_top_level_imports(py_file)
        for imp in top_imports:
            if imp in direct_graph and imp != mod:
                direct_graph[mod].add(imp)
                cross_pkg_graph[mod].add(imp)
                # Importing a module inside ANOTHER package implicitly executes that target package's __init__.py.
                imp_parts = imp.split(".")
                for depth in range(2, len(imp_parts)):
                    target_pkg = ".".join(imp_parts[:depth])
                    if target_pkg in cross_pkg_graph and not mod.startswith(f"{target_pkg}."):
                        cross_pkg_graph[mod].add(target_pkg)

    direct_cycles = [scc for scc in _tarjan_sccs(direct_graph) if len(scc) > 1]
    assert direct_cycles == [], f"Direct top-level import cycles in stackhand/: {direct_cycles}"

    cross_cycles = [scc for scc in _tarjan_sccs(cross_pkg_graph) if len(scc) > 1]
    assert cross_cycles == [], f"Cross-package top-level import cycles in stackhand/: {cross_cycles}"


def test_cold_lazy_package_imports_are_lightweight_and_warning_free() -> None:
    """Importing top-level stackhand subpackages or app.config must stay lazy and warning-free."""
    probe_code = """
import sys
heavy = ("langgraph", "asyncssh", "sqlalchemy", "fastapi", "opentelemetry")
for pkg in (
    "stackhand.agents",
    "stackhand.app",
    "stackhand.eval",
    "stackhand.handles",
    "stackhand.inference",
    "stackhand.observability",
    "stackhand.sandbox",
    "stackhand.app.config",
):
    __import__(pkg)
leaked = [m for m in heavy if m in sys.modules]
assert not leaked, f"Heavy modules eagerly loaded: {leaked}"
"""
    proc = subprocess.run(
        [sys.executable, "-W", "error", "-c", probe_code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Cold import probe failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"


def test_design_doc_code_and_artifact_links_resolve_on_disk() -> None:
    """Every relative markdown link in docs/design_doc.md to runs/, models/, or stackhand/ must exist."""
    text = DESIGN_DOC_PATH.read_text(encoding="utf-8")
    link_re = re.compile(r"\]\(([^)#\s]+)(?:#[^)\s]*)?\)")
    missing: list[str] = []
    checked = 0
    for raw_target in link_re.findall(text):
        if raw_target.startswith(("http://", "https://", "mailto:")):
            continue
        resolved = (DESIGN_DOC_PATH.parent / raw_target).resolve()
        try:
            rel = resolved.relative_to(REPO_ROOT)
        except ValueError:
            continue
        if rel.parts and rel.parts[0] in {"runs", "models", "stackhand"}:
            checked += 1
            if not resolved.exists():
                missing.append(f"{raw_target} -> {rel}")
    assert checked >= 10, f"Expected >=10 verified artifact/code links in design_doc.md, got {checked}"
    assert missing == [], f"Broken links in docs/design_doc.md: {missing}"


def test_topology_template_uses_sanitized_rfc5737_ips_and_neutral_key() -> None:
    """Committed infra/topology.json must use neutral key path and zero real cloud public IPs."""
    doc = json.loads(TOPOLOGY_PATH.read_text(encoding="utf-8"))
    assert "agy-key" not in str(doc.get("ssh_admin_key_local", ""))
    public_ips: list[str] = []
    gpu = doc.get("gpu_host")
    if isinstance(gpu, dict) and isinstance(gpu.get("public_ip"), str):
        public_ips.append(gpu["public_ip"])
    vps = doc.get("vps_hosts")
    if isinstance(vps, dict):
        for entry in vps.values():
            if isinstance(entry, dict) and isinstance(entry.get("public_ip"), str):
                public_ips.append(entry["public_ip"])
    assert len(public_ips) == 8
    for ip in public_ips:
        assert ip.startswith("198.51.100."), f"Expected RFC 5737 TEST-NET-2 IP in infra/topology.json, got {ip}"

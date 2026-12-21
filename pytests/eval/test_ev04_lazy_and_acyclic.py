"""Regression tests for Wave 2B EV-04 (PEP 562 lazy ``stackhand.eval`` + acyclic import graph) and HN-01/03/11."""

from __future__ import annotations

import ast
import inspect
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pytest

import stackhand.eval as eval_pkg
from stackhand.eval import (
    _bundle_export,
    _cycle_shared,
    baseline_cycle,
    baseline_executors,
    chains_runner,
    replay,
    runner,
    strict_replay,
)
from stackhand.eval.fixtures import H07_LIVE_SAMPLES_PATH

REPO_ROOT = Path(__file__).resolve().parents[2]
EVAL_PKG_DIR = REPO_ROOT / "stackhand" / "eval"

_HEAVY_PREFIXES = (
    "httpx",
    "asyncssh",
    "langgraph",
    "sqlalchemy",
    "fastapi",
    "opentelemetry",
)


def test_cold_import_stackhand_eval_loads_zero_submodules_and_zero_heavy_deps() -> None:
    """Fresh-interpreter ``import stackhand.eval`` loads 0 submodules and 0 heavy deps."""
    probe_code = (
        "import json, sys, time\n"
        "t0 = time.perf_counter()\n"
        "import stackhand.eval\n"
        "dt_ms = (time.perf_counter() - t0) * 1000.0\n"
        "submods = sorted(m for m in sys.modules if m.startswith('stackhand.eval.'))\n"
        f"heavy_prefixes = {_HEAVY_PREFIXES!r}\n"
        "heavy = sorted(m for m in sys.modules if any(m == h or m.startswith(h + '.') for h in heavy_prefixes))\n"
        "print(json.dumps({'dt_ms': dt_ms, 'submods': submods, 'heavy': heavy}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout.strip())
    assert payload["submods"] == [], f"Unexpected eval submodules loaded on cold import: {payload['submods']}"
    assert payload["heavy"] == [], f"Unexpected heavy deps loaded on cold import: {payload['heavy']}"


def test_pep562_lazy_exports_complete_and_unknown_raises() -> None:
    """All ``__all__`` exports match ``_LAZY_EXPORTS``, appear in ``dir()``, and resolve cleanly."""
    all_set = set(eval_pkg.__all__)
    assert len(eval_pkg.__all__) == len(all_set)
    assert set(eval_pkg._LAZY_EXPORTS.keys()) == all_set

    dir_set = set(dir(eval_pkg))
    assert all_set.issubset(dir_set)

    for symbol in eval_pkg.__all__:
        _ = getattr(eval_pkg, symbol)

    missing_name = "_definitely_not_exported_ev04"
    with pytest.raises(AttributeError):
        _ = getattr(eval_pkg, missing_name)

    # h05_probe and acceptance_h15 remain submodule-only (not in __all__)
    assert "h05_probe" not in all_set
    assert "acceptance_h15" not in all_set


def test_eval_package_has_zero_internal_import_cycles_top_and_local() -> None:
    """AST import graph across ``stackhand/eval/*.py`` (top-level AND function-local) has ZERO cycles."""
    py_files = sorted(EVAL_PKG_DIR.glob("*.py"))
    all_edges: dict[str, set[str]] = defaultdict(set)

    for py_file in py_files:
        mod = py_file.stem
        if mod == "__init__":
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))

        def _visit(node: ast.AST, in_type_checking: bool = False, _mod: str = mod) -> None:
            if isinstance(node, ast.If):
                is_tc = (isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING") or (
                    isinstance(node.test, ast.Attribute) and node.test.attr == "TYPE_CHECKING"
                )
                for body_stmt in node.body:
                    _visit(body_stmt, in_type_checking or is_tc, _mod)
                for else_stmt in node.orelse:
                    _visit(else_stmt, in_type_checking, _mod)
                return
            if not in_type_checking:
                if isinstance(node, ast.ImportFrom):
                    target: str | None = None
                    if node.level == 1 and node.module:
                        target = node.module.split(".")[0]
                    elif node.level == 0 and node.module and node.module.startswith("stackhand.eval."):
                        target = node.module.split(".")[2]
                    if target and target != _mod and target != "__init__" and (EVAL_PKG_DIR / f"{target}.py").exists():
                        all_edges[_mod].add(target)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("stackhand.eval."):
                            target = alias.name.split(".")[2]
                            if target != _mod and target != "__init__" and (EVAL_PKG_DIR / f"{target}.py").exists():
                                all_edges[_mod].add(target)
            for child_node in ast.iter_child_nodes(node):
                _visit(child_node, in_type_checking, _mod)

        _visit(tree)

    nodes = sorted(p.stem for p in py_files if p.stem != "__init__")
    index_counter = [0]
    stack: list[str] = []
    lowlink: dict[str, int] = {}
    index: dict[str, int] = {}
    on_stack: set[str] = set()
    cycles: list[list[str]] = []

    def _strongconnect(v: str) -> None:
        index[v] = lowlink[v] = index_counter[0]
        index_counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(all_edges[v]):
            if w not in index:
                _strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], index[w])
        if lowlink[v] == index[v]:
            scc: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                scc.append(w)
                if w == v:
                    break
            if len(scc) > 1:
                cycles.append(sorted(scc))

    for node_name in nodes:
        if node_name not in index:
            _strongconnect(node_name)

    assert cycles == [], f"Circular import cycles detected in stackhand/eval: {cycles}"


def test_extracted_leaf_reexport_identities_preserved() -> None:
    """Every extracted symbol preserves exact object identity across all re-exporting modules."""
    # Cycle 1: _cycle_shared <-> baseline_cycle / baseline_executors
    assert baseline_cycle._FORBIDDEN_PUBLIC_IP_MAP_CACHE is _cycle_shared._FORBIDDEN_PUBLIC_IP_MAP_CACHE
    assert baseline_cycle.load_forbidden_public_ip_map is _cycle_shared.load_forbidden_public_ip_map
    assert baseline_executors.load_forbidden_public_ip_map is _cycle_shared.load_forbidden_public_ip_map
    assert baseline_cycle.scrub_public_ips is _cycle_shared.scrub_public_ips
    assert baseline_executors.scrub_public_ips is _cycle_shared.scrub_public_ips
    assert baseline_cycle.assert_no_public_ips_or_secrets is _cycle_shared.assert_no_public_ips_or_secrets
    assert baseline_executors.assert_no_public_ips_or_secrets is _cycle_shared.assert_no_public_ips_or_secrets
    assert baseline_cycle.is_readonly_concurrent_item is _cycle_shared.is_readonly_concurrent_item
    assert baseline_executors.is_readonly_concurrent_item is _cycle_shared.is_readonly_concurrent_item
    assert baseline_cycle.discover_hardware_gpu_sampler is _cycle_shared.discover_hardware_gpu_sampler
    assert (
        baseline_cycle.create_turn_runner_with_optional_gpu_sampler
        is _cycle_shared.create_turn_runner_with_optional_gpu_sampler
    )
    assert baseline_cycle.build_node_isolate_executor is baseline_executors.build_node_isolate_executor

    # Cycle 2: _bundle_export <-> runner / strict_replay / replay
    assert runner.read_dispatch_validations_from_journal is _bundle_export.read_dispatch_validations_from_journal
    assert strict_replay.read_dispatch_validations_from_journal is _bundle_export.read_dispatch_validations_from_journal
    assert (
        strict_replay.export_strict_v2_replay_bundle_from_journal
        is _bundle_export.export_strict_v2_replay_bundle_from_journal
    )
    assert (
        replay.export_strict_v2_replay_bundle_from_journal
        is _bundle_export.export_strict_v2_replay_bundle_from_journal
    )
    assert strict_replay.StrictBundleExportResult is _bundle_export.StrictBundleExportResult
    assert replay.StrictBundleExportResult is _bundle_export.StrictBundleExportResult


def test_zero_pytests_asset_paths_in_stackhand_eval() -> None:
    """``stackhand/eval/`` has ZERO references to ``pytests/`` and uses ``H07_LIVE_SAMPLES_PATH``."""
    sig = inspect.signature(chains_runner.run_new_handles_verification)
    assert sig.parameters["h07_samples_path"].default == H07_LIVE_SAMPLES_PATH
    assert H07_LIVE_SAMPLES_PATH.is_file()

    offenders: list[str] = []
    for py_file in sorted(EVAL_PKG_DIR.rglob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        if "pytests/" in text or "from pytests" in text or "import pytests" in text:
            offenders.append(str(py_file.relative_to(REPO_ROOT)))
    assert offenders == [], f"Found stackhand/eval -> pytests dependencies in: {offenders}"

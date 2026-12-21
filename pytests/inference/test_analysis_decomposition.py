"""Wave 3 Group I (IN-02) decomposition & import-isolation contract tests.

Verifies that:
- ``stackhand.inference.analysis`` keeps a lightweight ``__init__.py`` (zero eager submodule imports).
- ``stackhand.inference.baseline`` remains a complete compatibility facade re-exporting all public
  symbols plus the 5 promoted public helpers and legacy private aliases.
- ``stackhand.inference.stand.o06_reconciliation`` (and its internal section/markdown helpers)
  imports only clean public helpers from ``stackhand.inference.analysis`` (zero private imports from
  ``baseline``/``analysis``) and remains isolated from ``app``/``agents``/``handles``/``o02``/``i11``/``stand_check``.
- Both CLI entrypoints (``python -m stackhand.inference.baseline --help`` and
  ``python -m stackhand.inference.stand.o06_reconciliation --help``) exit 0 cleanly.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import stackhand.inference.analysis.adr008_report as adr008_mod
import stackhand.inference.analysis.cli as cli_mod
import stackhand.inference.analysis.comparison as comparison_mod
import stackhand.inference.analysis.events as events_mod
import stackhand.inference.analysis.gpu_cost as gpu_cost_mod
import stackhand.inference.analysis.latency as latency_mod
import stackhand.inference.analysis.schedule as schedule_mod
import stackhand.inference.baseline as baseline_mod

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_analysis_package_init_is_lightweight_with_zero_eager_submodules() -> None:
    """Importing ``stackhand.inference.analysis`` must not eagerly import submodules or heavy deps."""
    script = (
        "import sys\n"
        "import stackhand.inference.analysis\n"
        "eager = [m for m in sys.modules if m.startswith('stackhand.inference.analysis.')]\n"
        "assert not eager, f'Eager analysis submodules imported: {eager}'\n"
        "forbidden = [\n"
        "    m for m in sys.modules\n"
        "    if m.startswith(('httpx', 'sqlalchemy', 'langgraph', 'asyncssh', 'stackhand.app', 'stackhand.agents'))\n"
        "]\n"
        "assert not forbidden, f'Heavy deps pulled by analysis.__init__: {forbidden}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=30.0,
    )
    assert proc.returncode == 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}"


def test_baseline_and_analysis_submodules_cold_import_isolation() -> None:
    """Importing ``baseline`` + all ``analysis`` modules pulls zero app/agents/handles/httpx/etc."""
    script = (
        "import sys\n"
        "import stackhand.inference.baseline\n"
        "import stackhand.inference.analysis.events\n"
        "import stackhand.inference.analysis.latency\n"
        "import stackhand.inference.analysis.gpu_cost\n"
        "import stackhand.inference.analysis.schedule\n"
        "import stackhand.inference.analysis.comparison\n"
        "import stackhand.inference.analysis.adr008_report\n"
        "import stackhand.inference.analysis.cli\n"
        "forbidden = [\n"
        "    m for m in sys.modules\n"
        "    if m.startswith(('stackhand.app', 'stackhand.agents', 'stackhand.handles',\n"
        "                     'stackhand.inference.stand.o02_t09_live',\n"
        "                     'stackhand.inference.stand.i11_runner',\n"
        "                     'stackhand.inference.stand.stand_check',\n"
        "                     'httpx', 'sqlalchemy', 'langgraph', 'asyncssh'))\n"
        "]\n"
        "assert not forbidden, f'Forbidden imports pulled: {forbidden}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=30.0,
    )
    assert proc.returncode == 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}"


def test_analysis_submodule_exports_and_promoted_public_helpers() -> None:
    """Every analysis submodule exports its canonical API and the 5 promoted helpers are public."""
    expected_by_module = {
        events_mod: (
            "BaselineEvent",
            "load_journal_events",
            "extract_events_from_records",
            "physical_attempt_key",
            "is_pending_judge_record",
            "aggregate_statuses_mandatory",
        ),
        latency_mod: (
            "compute_percentile",
            "compute_baseline_latency",
            "BaselineLatencyReport",
        ),
        gpu_cost_mod: (
            "DEFAULT_GPU_HOURLY_RATE_USD",
            "compute_gpu_cost",
            "summarize_cycle_gpu_costs",
        ),
        schedule_mod: (
            "extract_manifest_repeat_schedule",
            "validate_series_integrity",
            "validate_strict_manifest_schedule_and_params",
        ),
        comparison_mod: (
            "load_eval_cycle",
            "analyze_eval_cycle",
            "recompute_single_cycle_metrics",
            "compare_eval_cycles",
            "evaluate_adr008_decision",
            "render_baseline_table_markdown",
            "render_adr008_markdown",
        ),
        adr008_mod: (
            "build_i12_adr008_analysis",
            "render_i12_adr008_markdown",
            "write_i12_adr008_artifacts",
        ),
        cli_mod: ("main",),
    }
    for mod, symbols in expected_by_module.items():
        for name in symbols:
            assert hasattr(mod, name), f"Missing {name!r} on {mod.__name__}"
            assert getattr(baseline_mod, name) is getattr(mod, name)
            assert name in baseline_mod.__all__

    # Verify backwards-compatible private aliases remain bound to the promoted public functions.
    for pub_name in (
        "aggregate_statuses_mandatory",
        "extract_events_from_records",
        "is_pending_judge_record",
        "physical_attempt_key",
        "recompute_single_cycle_metrics",
    ):
        assert getattr(baseline_mod, f"_{pub_name}") is getattr(baseline_mod, pub_name)


def test_o06_reconciliation_uses_only_public_analysis_imports() -> None:
    """``o06_reconciliation`` and its helpers never import private helpers from ``baseline``/``analysis``."""
    o06_files = (
        REPO_ROOT / "stackhand" / "inference" / "stand" / "o06_reconciliation.py",
        REPO_ROOT / "stackhand" / "inference" / "stand" / "_o06_sections.py",
        REPO_ROOT / "stackhand" / "inference" / "stand" / "_o06_markdown.py",
    )
    for file_path in o06_files:
        tree = ast.parse(file_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if "inference.analysis" in node.module:
                    assert not any(part.startswith("_") for part in node.module.split(".")), (
                        f"{file_path.name} imports private analysis module {node.module!r}"
                    )
                    private_names = [a.name for a in node.names if a.name.startswith("_")]
                    assert not private_names, (
                        f"{file_path.name} imports private names {private_names} from {node.module!r}"
                    )
                if "inference.baseline" in node.module:
                    private_names = [a.name for a in node.names if a.name.startswith("_")]
                    assert not private_names, (
                        f"{file_path.name} imports private names {private_names} from {node.module!r}"
                    )


def test_baseline_and_o06_cli_help_exit_zero() -> None:
    """Both module CLIs exit 0 cleanly with ``--help``."""
    for mod_name in (
        "stackhand.inference.baseline",
        "stackhand.inference.stand.o06_reconciliation",
    ):
        proc = subprocess.run(
            [sys.executable, "-m", mod_name, "--help"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
            timeout=30.0,
        )
        assert proc.returncode == 0, f"{mod_name} --help failed:\n{proc.stderr}"
        assert "usage:" in proc.stdout.lower()

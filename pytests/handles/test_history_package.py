"""Unit tests for HN-04: ``stackhand/handles/history/`` package decomposition & facade invariants."""

from __future__ import annotations

import ast
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from stackhand import handles
from stackhand.handles import history as hist_pkg
from stackhand.handles._context import HostRuntimeContext
from stackhand.handles.catalog import LoadProfileArgs, WebErrorsArgs, Window, Window24hArgs
from stackhand.handles.history import (
    _common as hist_common,
)
from stackhand.handles.history import (
    docker as hist_docker,
)
from stackhand.handles.history import (
    host_events as hist_events,
)
from stackhand.handles.history import (
    host_metrics as hist_metrics,
)
from stackhand.handles.history import (
    reader as hist_reader,
)
from stackhand.handles.history import (
    web as hist_web,
)

HANDLES_DIR = Path(handles.__file__).resolve().parent
HISTORY_DIR = HANDLES_DIR / "history"


def test_hn04_history_package_layout_and_exports() -> None:
    """Flat history.py is replaced by cohesive package stackhand/handles/history/ with 100% export parity."""
    assert not (HANDLES_DIR / "history.py").exists()
    assert HISTORY_DIR.is_dir()

    expected_files = {
        "__init__.py",
        "_common.py",
        "reader.py",
        "host_metrics.py",
        "host_events.py",
        "web.py",
        "docker.py",
    }
    assert {p.name for p in HISTORY_DIR.glob("*.py")} == expected_files

    expected_exports = {
        "LoadedSource",
        "SourceParseIssue",
        "load_source_observations",
        "host_load_peaks",
        "host_load_profile",
        "host_volumes_usage",
        "host_dir_sizes",
        "host_process_top",
        "host_service_events",
        "host_auth_events",
        "host_sched_jobs",
        "host_backup_files",
        "host_log_errors",
        "web_errors",
        "web_probes",
        "docker_container_events",
        "docker_container_resources",
    }
    assert set(hist_pkg.__all__) == expected_exports
    for name in expected_exports:
        assert getattr(handles, name) is getattr(hist_pkg, name)

    # Submodule ownership identity checks
    assert hist_pkg.load_source_observations is hist_reader.load_source_observations
    assert hist_pkg.LoadedSource is hist_reader.LoadedSource
    assert hist_pkg.SourceParseIssue is hist_reader.SourceParseIssue
    assert hist_pkg.host_load_peaks is hist_metrics.host_load_peaks
    assert hist_pkg.host_load_profile is hist_metrics.host_load_profile
    assert hist_pkg.host_volumes_usage is hist_metrics.host_volumes_usage
    assert hist_pkg.host_dir_sizes is hist_metrics.host_dir_sizes
    assert hist_pkg.host_process_top is hist_metrics.host_process_top
    assert hist_pkg.host_service_events is hist_events.host_service_events
    assert hist_pkg.host_auth_events is hist_events.host_auth_events
    assert hist_pkg.host_sched_jobs is hist_events.host_sched_jobs
    assert hist_pkg.host_backup_files is hist_events.host_backup_files
    assert hist_pkg.host_log_errors is hist_events.host_log_errors
    assert hist_pkg.web_errors is hist_web.web_errors
    assert hist_pkg.web_probes is hist_web.web_probes
    assert hist_pkg.docker_container_events is hist_docker.docker_container_events
    assert hist_pkg.docker_container_resources is hist_docker.docker_container_resources

    # _common leaf stays free of sibling imports and exposes key shared helpers
    common_tree = ast.parse((HISTORY_DIR / "_common.py").read_text(encoding="utf-8"))
    for node in ast.walk(common_tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            raise AssertionError(f"history/_common.py must not import sibling {node.module}")
    assert hist_common._p95_linear is hist_common.p95_linear
    assert hist_common._resolve_grouping_tz is hist_common.resolve_grouping_tz
    assert hist_common._attach_history_meta is hist_common.attach_history_meta


def test_hn04_handles_ast_dag_and_encapsulation() -> None:
    """Every module under stackhand/handles/** has ZERO upper-layer imports and ZERO cross-module private imports."""
    forbidden = (
        "stackhand.app",
        "stackhand.eval",
        "stackhand.agents",
        "stackhand.inference",
        "stackhand.sandbox",
    )
    for py_path in sorted(HANDLES_DIR.rglob("*.py")):
        source = py_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    for bad in forbidden:
                        assert not (alias.name == bad or alias.name.startswith(bad + ".")), (
                            f"{py_path.relative_to(HANDLES_DIR)}:{node.lineno} imports forbidden {alias.name}"
                        )
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    for bad in forbidden:
                        assert not (node.module == bad or node.module.startswith(bad + ".")), (
                            f"{py_path.relative_to(HANDLES_DIR)}:{node.lineno} imports forbidden {node.module}"
                        )
                if node.level >= 1:
                    priv = [alias.name for alias in node.names if alias.name.startswith("_")]
                    assert not priv, (
                        f"{py_path.relative_to(HANDLES_DIR)}:{node.lineno} imports private {priv} from .{node.module}"
                    )
        if py_path.name != "ssh.py":
            assert "_conn.run" not in source, f"{py_path.relative_to(HANDLES_DIR)} touches _conn.run"


async def test_hn04_history_load_source_observations_monkeypatch_compat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Monkeypatching ``stackhand.handles.history.load_source_observations`` intercepts all 4 domain submodules."""
    seen_sources: list[str] = []

    async def _fake_loader(
        session: Any,
        src: str,
        context: HostRuntimeContext,
        **kwargs: Any,
    ) -> hist_pkg.LoadedSource:
        _ = (session, context, kwargs)
        seen_sources.append(src)
        return hist_pkg.LoadedSource(
            src=src,
            exists=True,
            files_read=(),
            observations=(),
            record_files=(),
            parse_issues=(),
            read_warnings=(),
            earliest_available_ts=None,
        )

    class _DummyReader:
        @asynccontextmanager
        async def open_session(self, timeout_s: float = 30.0) -> Any:
            _ = timeout_s
            yield object()

    win = Window(start="2026-10-27T08:00:00Z", end="2026-10-27T12:00:00Z")
    ctx = HostRuntimeContext()

    # 1. Patch facade attribute on stackhand.handles.history
    monkeypatch.setattr(hist_pkg, "load_source_observations", _fake_loader)
    await hist_pkg.host_load_profile(LoadProfileArgs(resource="cpu", step="hour", window=win), _DummyReader(), ctx)  # type: ignore[arg-type]
    await hist_pkg.host_service_events(Window24hArgs(window=win), _DummyReader(), ctx)  # type: ignore[arg-type]
    await hist_pkg.web_errors(WebErrorsArgs(window=win), _DummyReader(), ctx)  # type: ignore[arg-type]
    await hist_pkg.docker_container_events(Window24hArgs(window=win), _DummyReader(), ctx)  # type: ignore[arg-type]
    assert seen_sources == ["cpu", "services", "web_errors", "container_events"]

    # 2. Restoring facade and patching reader.load_source_observations directly also intercepts calls
    monkeypatch.undo()
    seen_sources.clear()
    monkeypatch.setattr(hist_reader, "load_source_observations", _fake_loader)
    await hist_pkg.host_load_profile(LoadProfileArgs(resource="mem", step="hour", window=win), _DummyReader(), ctx)  # type: ignore[arg-type]
    assert seen_sources == ["mem"]

"""Focused regression tests for Wave 3 Group U refactoring (config decoupling, BK-04, BK-05, BK-09)."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from stackhand.app import (
    _operator_schemas,
    api,
    journal,
    metrics,
    operator_api,
)
from stackhand.app._journal import models as journal_models
from stackhand.app._journal import store as journal_store_mod
from stackhand.app.db import Base, create_schema, create_sqlite_engine

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_config_import_does_not_load_sqlalchemy_or_journal() -> None:
    """Task 1: importing stackhand.app.config must not pull sqlalchemy or stackhand.app.journal."""
    probe = (
        "import sys; "
        "import stackhand.app.config; "
        "assert 'sqlalchemy' not in sys.modules, 'sqlalchemy loaded by stackhand.app.config'; "
        "assert 'stackhand.app.journal' not in sys.modules, 'journal loaded by stackhand.app.config'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr


def test_bk05_promoted_public_helpers_and_aliases() -> None:
    """BK-05: 9 metrics helpers + canonical_json are public with exact _-prefixed aliases."""
    promoted_metrics = (
        "classify_tool_name",
        "coerce_binary_flag",
        "extract_measured_gpu_seconds",
        "extract_ttft_ns",
        "extract_usage_counts",
        "infer_task_path",
        "is_non_neg_int",
        "normalize_raw_event",
        "resolve_event_utc",
    )
    for name in promoted_metrics:
        pub = getattr(metrics, name)
        priv = getattr(metrics, f"_{name}")
        assert pub is priv
        assert name in metrics.__all__

    assert journal.canonical_json is journal._canonical_json
    assert "canonical_json" in journal.__all__
    assert journal.canonical_json({"b": 2, "a": 1}) == '{"a":1,"b":2}'

    # Verify operator_api.py, _operator_projection.py, and metrics.py import public names (no `_` cross-imports).
    for rel_path in (
        "stackhand/app/operator_api.py",
        "stackhand/app/_operator_projection.py",
        "stackhand/app/metrics.py",
    ):
        tree = ast.parse((REPO_ROOT / rel_path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module in (
                "stackhand.app.metrics",
                "stackhand.app.journal",
            ):
                for alias in node.names:
                    assert not alias.name.startswith("_"), (
                        f"{rel_path} must not import private helper {alias.name!r} from {node.module}"
                    )


def test_bk04_journal_facade_orm_registration_and_utc_monkeypatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BK-04: facade re-exports all ORM models on Base.metadata and preserves utc_now_iso monkeypatching."""
    assert journal.JournalStore is journal_store_mod.JournalStore
    for row_cls_name in (
        "JournalEventRow",
        "RequestRecordRow",
        "RequestWaitRow",
        "ModelDispatchValidationRow",
        "FeedbackRecordRow",
    ):
        facade_cls = getattr(journal, row_cls_name)
        internal_cls = getattr(journal_models, row_cls_name)
        assert facade_cls is internal_cls
        assert facade_cls.__tablename__ in Base.metadata.tables

    engine = create_sqlite_engine("sqlite://")
    try:
        create_schema(engine)
        monkeypatch.setattr("stackhand.app.journal.utc_now_iso", lambda: "2026-12-21T12:34:56.000000Z")
        store = journal.JournalStore(engine, env="client")
        pos = store.open_session("s-wave3-utc", mode="work")
        assert pos.observed_at_utc == "2026-12-21T12:34:56.000000Z"
    finally:
        engine.dispose()


def test_bk09_operator_models_reexported_and_api_facade_symbols() -> None:
    """BK-09: operator_api re-exports all 33 Pydantic models with canonical __module__; api facade intact."""
    assert len(_operator_schemas.ALL_OPERATOR_RESPONSE_MODELS) == 33
    for model_cls in _operator_schemas.ALL_OPERATOR_RESPONSE_MODELS:
        name = model_cls.__name__
        assert getattr(operator_api, name) is model_cls
        assert model_cls.__module__ == "stackhand.app.operator_api"
        assert name in operator_api.__all__

    for sym in ("create_app", "AppServices", "ResettableBudgetRegistry", "format_sse_event"):
        assert hasattr(api, sym)
        assert sym in api.__all__

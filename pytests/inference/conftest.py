"""Shared pytest fixtures and canonical repo path helpers for ``pytests/inference``."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import pytest

from stackhand.inference.context import ContextBudgetGate
from stackhand.inference.profiles import QWEN38_27B_PROFILE, default_repo_root

if TYPE_CHECKING:
    from stackhand.app.journal import JournalStore

REPO_ROOT: Path = default_repo_root()
STAND_REPORTS_DIR: Path = REPO_ROOT / "models" / "inference" / "stand_reports"
TESTS_DIR: Path = REPO_ROOT / "tests"
PROMPTS_DIR: Path = REPO_ROOT / "docs" / "canon" / "prompts"


@pytest.fixture(scope="session")
def inference_repo_root() -> Path:
    """Canonical repository root containing ``models/inference/``."""
    return REPO_ROOT


@pytest.fixture(scope="session")
def stand_reports_dir(inference_repo_root: Path) -> Path:
    """Path to persisted inference stand report artifacts."""
    return inference_repo_root / "models" / "inference" / "stand_reports"


@pytest.fixture(scope="session")
def qwen38_gate(inference_repo_root: Path) -> ContextBudgetGate:
    """Shared verified Qwen3.8-27B GGUF ``ContextBudgetGate`` loaded once per session."""
    return ContextBudgetGate(QWEN38_27B_PROFILE, repo_root=inference_repo_root)


@pytest.fixture
def make_sqlite_journal_store(
    tmp_path: Path,
) -> Iterator[Callable[..., JournalStore]]:
    """Factory creating isolated SQLite-backed ``JournalStore`` instances with automatic cleanup."""
    from stackhand.app.db import create_schema, create_sqlite_engine
    from stackhand.app.journal import JournalStore

    engines: list[object] = []

    def _create(
        filename: str = "journal.sqlite",
        *,
        env: Literal["client", "eval"] = "eval",
        series_id: str | None = None,
    ) -> JournalStore:
        engine = create_sqlite_engine(f"sqlite:///{tmp_path / filename}")
        create_schema(engine)
        engines.append(engine)
        if series_id is not None:
            return JournalStore(engine, env=env, series_id=series_id)
        return JournalStore(engine, env=env)

    try:
        yield _create
    finally:
        for engine in engines:
            dispose = getattr(engine, "dispose", None)
            if callable(dispose):
                dispose()


@pytest.fixture
def sqlite_journal_store(
    make_sqlite_journal_store: Callable[..., JournalStore],
) -> JournalStore:
    """Isolated function-scoped SQLite ``JournalStore`` (``env='eval'``) with automatic cleanup."""
    return make_sqlite_journal_store("journal.sqlite", env="eval")

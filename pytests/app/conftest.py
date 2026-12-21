"""Pytest configuration and shared fixtures/re-exports for Group U (`pytests/app/`, BK-11)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import Engine

from pytests.app._test_helpers import (
    DEFAULT_TEST_SSH_KEY,
    create_test_engine,
    make_async_client,
    make_test_manifest,
    seed_test_server,
    wait_for_session_state,
)
from stackhand.app.api import create_app
from stackhand.app.journal import JournalStore
from stackhand.app.replay import ManifestIdentity
from stackhand.app.servers import ServerRepository


@pytest.fixture
def test_engine(tmp_path: Path) -> Iterator[Engine]:
    """Provide a file-backed SQLite engine with schema initialized and auto-disposed on teardown."""
    engine = create_test_engine(tmp_path / "test_app.sqlite")
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def memory_engine() -> Iterator[Engine]:
    """Provide an in-memory SQLite engine with schema initialized and auto-disposed on teardown."""
    engine = create_test_engine()
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def server_repo(test_engine: Engine) -> ServerRepository:
    """Provide a ``ServerRepository`` bound to ``test_engine``."""
    return ServerRepository(test_engine)


@pytest.fixture
def journal_store(test_engine: Engine) -> JournalStore:
    """Provide a client-mode ``JournalStore`` bound to ``test_engine``."""
    return JournalStore(test_engine, env="client")


@pytest.fixture
def eval_journal_store(test_engine: Engine) -> JournalStore:
    """Provide an eval-mode ``JournalStore`` bound to ``test_engine``."""
    return JournalStore(test_engine, env="eval")


@pytest_asyncio.fixture
async def app_instance(
    test_engine: Engine,
    server_repo: ServerRepository,
    journal_store: JournalStore,
) -> AsyncIterator[FastAPI]:
    """Provide a FastAPI app wired to ``test_engine`` with clean session-manager teardown."""
    app = create_app(
        engine=test_engine,
        server_repo=server_repo,
        journal=journal_store,
    )
    try:
        yield app
    finally:
        await app.state.services.session_manager.shutdown()


@pytest_asyncio.fixture
async def async_client(app_instance: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """Provide an ``httpx.AsyncClient`` wired to ``app_instance`` via ``ASGITransport``."""
    async with make_async_client(app_instance) as client:
        yield client


@pytest.fixture
def test_manifest() -> ManifestIdentity:
    """Provide a valid pinned ``ManifestIdentity`` for replay and metrics tests."""
    return make_test_manifest()


__all__ = [
    "DEFAULT_TEST_SSH_KEY",
    "app_instance",
    "async_client",
    "create_test_engine",
    "eval_journal_store",
    "journal_store",
    "make_async_client",
    "make_test_manifest",
    "memory_engine",
    "seed_test_server",
    "server_repo",
    "test_engine",
    "test_manifest",
    "wait_for_session_state",
]

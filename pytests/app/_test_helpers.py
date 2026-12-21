"""Centralized test helpers for Group U (`pytests/app/`, BK-11).

Provides typed, reusable primitives replacing duplicated boilerplate across the
``pytests/app/`` suite:
- ``create_test_engine``: hardened SQLite engine (in-memory or file-backed) with schema init
- ``seed_test_server``: commits a realistic server record via ``ServerRepository``
- ``make_async_client``: ``httpx.AsyncClient`` wired to a FastAPI app via ``ASGITransport``
- ``wait_for_session_state``: async polling helper for ``GET /sessions/{session_id}``
- ``make_test_manifest``: canonical pinned ``ManifestIdentity`` builder for replay/metrics tests
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal

import httpx
from sqlalchemy import Engine

from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore
from stackhand.app.replay import BuildIdentity, ManifestIdentity
from stackhand.app.servers import ServerRepository

DEFAULT_TEST_SSH_KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    "TEST-STACKHAND-APP-KEY\n"
    "-----END OPENSSH PRIVATE KEY-----"
)


def create_test_engine(
    db_path: Path | str | None = None,
    *,
    init_schema: bool = True,
    busy_timeout_ms: int = 5000,
    echo: bool = False,
) -> Engine:
    """Create a hardened SQLite test engine (in-memory by default or file-backed).

    Parameters
    ----------
    db_path:
        ``None`` for in-memory ``sqlite://``, a full ``sqlite:...`` URL string, or a
        filesystem ``Path`` / path string converted to ``sqlite:///...``.
    init_schema:
        When True (default), runs ``create_schema(engine)`` before returning.
    busy_timeout_ms:
        SQLite ``PRAGMA busy_timeout`` value in milliseconds.
    echo:
        SQLAlchemy SQL echo flag.
    """
    if db_path is None:
        db_url = "sqlite://"
    elif isinstance(db_path, str) and db_path.startswith("sqlite:"):
        db_url = db_path
    else:
        db_url = f"sqlite:///{Path(db_path)}"

    engine = create_sqlite_engine(db_url, busy_timeout_ms=busy_timeout_ms, echo=echo)
    if init_schema:
        create_schema(engine)
    return engine


def seed_test_server(
    repo: ServerRepository,
    *,
    server_id: str,
    ip: str = "192.0.2.10",
    conn_ip: str | None = None,
    server_name: str = "Тестовый сервер",
    conn_user: str = "stackhand",
    ssh_key: str = DEFAULT_TEST_SSH_KEY,
    operation_id: str | None = None,
    session_id: str | None = None,
    card_revision: int = 1,
    manifest_version: str = "v0.4-min",
    short_desc: str | None = None,
    full_desc: str | None = None,
    tags: Sequence[str] = ("host",),
    tags_short_desc: Mapping[str, str] | None = None,
    tags_full_desc: Mapping[str, str] | None = None,
    inspected_on: date | None = None,
    install_spec: Mapping[str, Any] | None = None,
    ready_verified: bool = True,
) -> str:
    """Stage an install intent and commit a server record in ``ServerRepository``."""
    resolved_ip = conn_ip if conn_ip is not None else ip
    op_id = operation_id or f"op-seed-{server_id}"
    sess_id = session_id or f"sess-seed-{server_id}"
    chosen_tags = list(tags)
    chosen_short = (
        dict(tags_short_desc)
        if tags_short_desc is not None
        else {tag: f"Краткое описание {tag}" for tag in chosen_tags}
    )
    chosen_full = (
        dict(tags_full_desc)
        if tags_full_desc is not None
        else {tag: f"Полное описание {tag}" for tag in chosen_tags}
    )
    intent = repo.create_install_intent(
        operation_id=op_id,
        session_id=sess_id,
        card_revision=card_revision,
        manifest_version=manifest_version,
        conn_ip=resolved_ip,
        conn_user=conn_user,
        ssh_key=ssh_key,
        server_name=server_name,
        short_desc=short_desc if short_desc is not None else f"Сервер {server_name}",
        full_desc=full_desc if full_desc is not None else f"Полное описание {server_name}.",
        tags=chosen_tags,
        tags_short_desc=chosen_short,
        tags_full_desc=chosen_full,
        inspected_on=inspected_on if inspected_on is not None else date(2026, 12, 10),
        server_id=server_id,
        install_spec=install_spec,
    )
    repo.commit_server_from_intent(
        intent.operation_id,
        intent.server_id,
        ready_verified=ready_verified,
    )
    return intent.server_id


def make_async_client(
    app: Any,
    *,
    base_url: str = "http://testserver",
    **client_kwargs: Any,
) -> httpx.AsyncClient:
    """Build an ``httpx.AsyncClient`` wired to a FastAPI/ASGI app via ``ASGITransport``."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=base_url,
        **client_kwargs,
    )


async def wait_for_session_state(
    client: httpx.AsyncClient,
    session_id: str,
    predicate: Callable[[dict[str, Any]], bool],
    *,
    timeout_s: float = 10.0,
    poll_interval_s: float = 0.02,
    journal: JournalStore | None = None,
    fail_on_internal_error: bool = False,
) -> dict[str, Any]:
    """Poll ``GET /sessions/{session_id}`` until ``predicate(snapshot)`` returns True."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    last: dict[str, Any] = {}
    while loop.time() < deadline:
        resp = await client.get(f"/sessions/{session_id}")
        assert resp.status_code == 200, resp.text
        last = dict(resp.json())
        if predicate(last):
            return last
        if (
            fail_on_internal_error
            and isinstance(last.get("closed"), dict)
            and last["closed"].get("reason") == "internal_error"
        ):
            err_events = (
                [
                    ev.payload
                    for ev in journal.list_events(
                        scope_kind="session",
                        scope_id=session_id,
                        kind="system.error",
                    )
                ]
                if journal is not None
                else []
            )
            raise AssertionError(
                f"Session {session_id!r} failed with internal_error: "
                f"errors={err_events!r}; snapshot={last!r}"
            )
        await asyncio.sleep(poll_interval_s)
    raise AssertionError(
        f"Timed out waiting for session {session_id!r} state after {timeout_s:.2f}s; last={last!r}"
    )


def make_test_manifest(
    *,
    run_id: str = "eval-test-001",
    test_id: str = "main/e2e/info/01-disk-usage",
    test_hash: str = "a" * 64,
    variant: str = "default",
    repeat: int = 1,
    tact: int | None = None,
    seed: int | None = 4201,
    scenario_code: str | None = None,
    portion: str | None = None,
    mode: Literal["node-isolate", "e2e", "system", "chain"] | None = "e2e",
    ollama_version: str = "0.40.21",
    model_name: str = "stackhand-qwen38-27b:q8",
    model_digest: str = "sha256:aaaa1111",
    modelfile_hash: str = "b" * 64,
    prompt_hashes: Mapping[str, str] | None = None,
    local_prompt_hash: str | None = None,
    dataset_version: str = "0.5",
    dataset_hash: str = "e" * 64,
) -> ManifestIdentity:
    """Build a valid pinned ``ManifestIdentity`` for Group U replay and metrics tests."""
    resolved_prompt_hashes = (
        dict(prompt_hashes)
        if prompt_hashes is not None
        else {
            "orchestrator": "1" * 64,
            "local": local_prompt_hash or ("2" * 64),
            "inspector": "3" * 64,
            "curator": "4" * 64,
        }
    )
    if prompt_hashes is not None and local_prompt_hash is not None:
        resolved_prompt_hashes["local"] = local_prompt_hash

    return ManifestIdentity(
        run_id=run_id,
        test_id=test_id,
        test_hash=test_hash,
        variant=variant,
        repeat=repeat,
        tact=tact,
        seed=seed,
        scenario_code=scenario_code,
        portion=portion,
        mode=mode,
        build=BuildIdentity(
            ollama_version=ollama_version,
            model_name=model_name,
            model_digest=model_digest,
            modelfile_hash=modelfile_hash,
            prompt_hashes=resolved_prompt_hashes,
            dataset_version=dataset_version,
            dataset_hash=dataset_hash,
        ),
    )


__all__ = [
    "DEFAULT_TEST_SSH_KEY",
    "create_test_engine",
    "make_async_client",
    "make_test_manifest",
    "seed_test_server",
    "wait_for_session_state",
]

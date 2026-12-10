"""Acceptance tests for Group U U-P2 server API checks (U-P2-T01..T05, U-P2-T14)."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from stackhand.app.api import create_app
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    AddScriptConfig,
    InstallReceipt,
    LangGraphSessionRunner,
    PreflightCheckResult,
    ServerRemovalResult,
    WorkScriptStep,
    build_scripted_add_graph,
    build_scripted_work_graph,
)
from stackhand.app.journal import JournalStore
from stackhand.app.servers import InstallIntent, ServerRepository, TransportCredentials


def _seed_server(
    repo: ServerRepository,
    *,
    operation_id: str,
    session_id: str,
    server_id: str,
    server_name: str,
    conn_ip: str,
    conn_user: str = "stackhand",
    ssh_key: str = "-----BEGIN OPENSSH PRIVATE KEY-----\nTEST-KEY\n-----END OPENSSH PRIVATE KEY-----",
    short_desc: str = "Сервер приложения",
    full_desc: str = "Полное описание сервера для локального агента.",
    tags: list[str] | None = None,
    tags_short_desc: dict[str, str] | None = None,
    tags_full_desc: dict[str, str] | None = None,
) -> str:
    chosen_tags = tags if tags is not None else ["host"]
    chosen_short = (
        tags_short_desc
        if tags_short_desc is not None
        else {t: f"Краткое описание {t}" for t in chosen_tags}
    )
    chosen_full = (
        tags_full_desc
        if tags_full_desc is not None
        else {t: f"Полное описание {t}" for t in chosen_tags}
    )
    intent = repo.create_install_intent(
        operation_id=operation_id,
        session_id=session_id,
        card_revision=1,
        manifest_version="v0.4-min",
        conn_ip=conn_ip,
        conn_user=conn_user,
        ssh_key=ssh_key,
        server_name=server_name,
        short_desc=short_desc,
        full_desc=full_desc,
        tags=chosen_tags,
        tags_short_desc=chosen_short,
        tags_full_desc=chosen_full,
        inspected_on=date(2026, 12, 10),
        server_id=server_id,
    )
    repo.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)
    return intent.server_id


def _make_async_client(app: Any) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


# ---------------------------------------------------------------------------
# U-P2-T01
# ---------------------------------------------------------------------------


async def test_u_p2_t01_openapi_and_server_reads_strict_no_leaks(tmp_path: Path) -> None:
    """U-P2-T01: Empty DB -> [], then same-name servers with canary closed fields & unsupported:*."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't01.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    app = create_app(engine=engine, server_repo=repo)

    # Verify OpenAPI schema contracts for list and detail responses.
    spec = app.openapi()
    schemas = spec["components"]["schemas"]
    assert set(schemas["ServerListItem"]["required"]) == {"server_id", "server_name", "ip"}
    assert schemas["ServerListItem"]["additionalProperties"] is False
    assert set(schemas["ServerDetailResponse"]["required"]) == {
        "server_name",
        "ip",
        "short_desc",
        "tags",
        "tags_short_desc",
    }
    assert schemas["ServerDetailResponse"]["additionalProperties"] is False

    async with _make_async_client(app) as client:
        # Empty DB returns [].
        empty_res = await client.get("/servers")
        assert empty_res.status_code == 200
        assert empty_res.json() == []
        assert empty_res.headers["content-type"].startswith("application/json")
        assert empty_res.headers["cache-control"] == "no-store"

        # Seed two same-name servers with distinct canary markers in closed fields & unsupported:*.
        canaries = [
            "CANARY_USER_ALPHA",
            "CANARY_SSH_KEY_ALPHA",
            "CANARY_FULL_DESC_ALPHA",
            "CANARY_TAG_FULL_ALPHA",
            "CANARY_USER_BETA",
            "CANARY_SSH_KEY_BETA",
            "CANARY_FULL_DESC_BETA",
            "CANARY_TAG_FULL_BETA",
        ]
        sid_a = _seed_server(
            repo,
            operation_id="op-t01-a",
            session_id="sess-t01-a",
            server_id="srv-t01-a",
            server_name="Бухгалтерия",
            conn_ip="192.0.2.14",
            conn_user="CANARY_USER_ALPHA",
            ssh_key="-----BEGIN OPENSSH PRIVATE KEY-----\nCANARY_SSH_KEY_ALPHA\n-----END OPENSSH PRIVATE KEY-----",
            short_desc="Основной сервер бухгалтерии",
            full_desc="Подробности: CANARY_FULL_DESC_ALPHA",
            tags=["host", "unsupported:db"],
            tags_short_desc={
                "host": "Linux-сервер бухгалтерии",
                "unsupported:db": "На сервере установлена PostgreSQL.",
            },
            tags_full_desc={
                "host": "CANARY_TAG_FULL_ALPHA host",
                "unsupported:db": "CANARY_TAG_FULL_ALPHA db",
            },
        )
        sid_b = _seed_server(
            repo,
            operation_id="op-t01-b",
            session_id="sess-t01-b",
            server_id="srv-t01-b",
            server_name="Бухгалтерия",
            conn_ip="192.0.2.15",
            conn_user="CANARY_USER_BETA",
            ssh_key="-----BEGIN OPENSSH PRIVATE KEY-----\nCANARY_SSH_KEY_BETA\n-----END OPENSSH PRIVATE KEY-----",
            short_desc="Резервный сервер бухгалтерии",
            full_desc="Подробности: CANARY_FULL_DESC_BETA",
            tags=["host", "web", "unsupported:1c"],
            tags_short_desc={
                "host": "Резервный Linux-хост",
                "web": "Веб-сервер nginx",
                "unsupported:1c": "Обнаружена платформа 1С.",
            },
            tags_full_desc={
                "host": "CANARY_TAG_FULL_BETA host",
                "web": "CANARY_TAG_FULL_BETA web",
                "unsupported:1c": "CANARY_TAG_FULL_BETA 1c",
            },
        )

        list_res = await client.get("/servers")
        assert list_res.status_code == 200
        rows = list_res.json()
        assert len(rows) == 2
        for row in rows:
            assert set(row.keys()) == {"server_id", "server_name", "ip"}
            assert all(isinstance(v, str) and v for v in row.values())
        assert {r["server_id"]: r["ip"] for r in rows} == {
            sid_a: "192.0.2.14",
            sid_b: "192.0.2.15",
        }
        for canary in canaries:
            assert canary not in list_res.text

        detail_a = await client.get(f"/servers/{sid_a}")
        assert detail_a.status_code == 200
        body_a = detail_a.json()
        assert set(body_a.keys()) == {
            "server_name",
            "ip",
            "short_desc",
            "tags",
            "tags_short_desc",
        }
        assert body_a["server_name"] == "Бухгалтерия"
        assert body_a["ip"] == "192.0.2.14"
        assert body_a["short_desc"] == "Основной сервер бухгалтерии"
        assert body_a["tags"] == ["host", "unsupported:db"]
        assert set(body_a["tags_short_desc"].keys()) == set(body_a["tags"])
        assert all(v is not None for v in body_a.values())
        for canary in canaries:
            assert canary not in detail_a.text

        detail_b = await client.get(f"/servers/{sid_b}")
        assert detail_b.status_code == 200
        body_b = detail_b.json()
        assert set(body_b.keys()) == {
            "server_name",
            "ip",
            "short_desc",
            "tags",
            "tags_short_desc",
        }
        assert body_b["ip"] == "192.0.2.15"
        assert body_b["short_desc"] == "Резервный сервер бухгалтерии"
        assert body_b["tags"] == ["host", "web", "unsupported:1c"]
        assert set(body_b["tags_short_desc"].keys()) == set(body_b["tags"])
        for canary in canaries:
            assert canary not in detail_b.text

    engine.dispose()


# ---------------------------------------------------------------------------
# U-P2-T02
# ---------------------------------------------------------------------------


async def test_u_p2_t02_independent_connection_isolation_commit_rollback_delete_readd(
    tmp_path: Path,
) -> None:
    """U-P2-T02: Read from independent connection before commit, after rollback, commit, delete, re-add."""
    db_url = f"sqlite:///{tmp_path / 't02.sqlite'}"
    writer_engine = create_sqlite_engine(db_url)
    reader_engine = create_sqlite_engine(db_url)
    create_schema(writer_engine)
    writer_repo = ServerRepository(writer_engine)
    reader_repo = ServerRepository(reader_engine)
    app = create_app(engine=reader_engine, server_repo=reader_repo)

    intent1 = writer_repo.create_install_intent(
        operation_id="op-t02-1",
        session_id="sess-t02-1",
        card_revision=1,
        manifest_version="v0.4-min",
        conn_ip="192.0.2.21",
        conn_user="ops",
        ssh_key="-----BEGIN OPENSSH PRIVATE KEY-----\nKEY-1\n-----END OPENSSH PRIVATE KEY-----",
        server_name="Портал",
        short_desc="Первый осмотр портала",
        full_desc="Полное описание первого осмотра.",
        tags=["host"],
        tags_short_desc={"host": "Первый хост"},
        tags_full_desc={"host": "Полное описание хоста 1"},
        inspected_on=date(2026, 12, 10),
        server_id="srv-t02-first",
    )

    async with _make_async_client(app) as client:
        # 1. Stage commit in an uncommitted writer transaction -> invisible to independent reader!
        with writer_engine.connect() as write_conn:
            trans = write_conn.begin()
            try:
                with Session(bind=write_conn, expire_on_commit=False) as write_sess:
                    writer_repo.commit_server_from_intent_in_session(
                        write_sess,
                        intent1.operation_id,
                        intent1.server_id,
                        ready_verified=True,
                    )
                    # Before commit:
                    res_list = await client.get("/servers")
                    assert res_list.status_code == 200
                    assert res_list.json() == []

                    res_detail = await client.get(f"/servers/{intent1.server_id}")
                    assert res_detail.status_code == 404
                    assert res_detail.json() == {"code": "server_not_found"}
            finally:
                trans.rollback()

        # 2. After rollback: still absent and 404.
        assert (await client.get("/servers")).json() == []
        res_after_rb = await client.get(f"/servers/{intent1.server_id}")
        assert res_after_rb.status_code == 404
        assert res_after_rb.json() == {"code": "server_not_found"}

        # 3. After durable commit: single row visible in list and 200 on detail.
        writer_repo.commit_server_from_intent(
            intent1.operation_id,
            intent1.server_id,
            ready_verified=True,
        )
        list_after_commit = await client.get("/servers")
        assert list_after_commit.status_code == 200
        assert list_after_commit.json() == [
            {
                "server_id": "srv-t02-first",
                "server_name": "Портал",
                "ip": "192.0.2.21",
            }
        ]
        detail_after_commit = await client.get(f"/servers/{intent1.server_id}")
        assert detail_after_commit.status_code == 200
        assert detail_after_commit.json()["short_desc"] == "Первый осмотр портала"

        # 4. After delete: absent from list, 404 on old ID.
        del_res = await client.delete(f"/servers/{intent1.server_id}")
        assert del_res.status_code == 200
        assert (await client.get("/servers")).json() == []
        res_after_del = await client.get(f"/servers/{intent1.server_id}")
        assert res_after_del.status_code == 404
        assert res_after_del.json() == {"code": "server_not_found"}

        # 5. Re-add same IP under a new server_id: old ID stays 404, new ID returns 200!
        sid_second = _seed_server(
            writer_repo,
            operation_id="op-t02-2",
            session_id="sess-t02-2",
            server_id="srv-t02-second",
            server_name="Портал Новый",
            conn_ip="192.0.2.21",
            short_desc="Второй осмотр портала",
            tags=["host", "web"],
            tags_short_desc={"host": "Второй хост", "web": "Обновлённый nginx"},
        )
        res_old_after_readd = await client.get(f"/servers/{intent1.server_id}")
        assert res_old_after_readd.status_code == 404
        assert res_old_after_readd.json() == {"code": "server_not_found"}

        res_new = await client.get(f"/servers/{sid_second}")
        assert res_new.status_code == 200
        assert res_new.json() == {
            "server_name": "Портал Новый",
            "ip": "192.0.2.21",
            "short_desc": "Второй осмотр портала",
            "tags": ["host", "web"],
            "tags_short_desc": {"host": "Второй хост", "web": "Обновлённый nginx"},
        }

    writer_engine.dispose()
    reader_engine.dispose()


# ---------------------------------------------------------------------------
# U-P2-T03
# ---------------------------------------------------------------------------


async def test_u_p2_t03_corruption_and_db_outage_500_headers_and_four_openapi_schemas(
    tmp_path: Path,
) -> None:
    """U-P2-T03: Corrupt tags_short_desc, break SQLite, verify 500 body, headers, and 4 OpenAPI schemas."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't03.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    app = create_app(engine=engine, server_repo=repo)

    # Verify OpenAPI declares all 4 strict server read schemas with required fields and no extra/null.
    schemas = app.openapi()["components"]["schemas"]
    for name, expected_req in (
        ("ServerListItem", {"server_id", "server_name", "ip"}),
        (
            "ServerDetailResponse",
            {"server_name", "ip", "short_desc", "tags", "tags_short_desc"},
        ),
        ("ServerNotFoundErrorResponse", {"code"}),
        ("ServerReadErrorResponse", {"code"}),
    ):
        assert name in schemas
        assert set(schemas[name]["required"]) == expected_req
        assert schemas[name]["additionalProperties"] is False
        for prop_schema in schemas[name]["properties"].values():
            assert "null" not in str(prop_schema)

    assert schemas["ServerNotFoundErrorResponse"]["properties"]["code"]["const"] == "server_not_found"
    assert schemas["ServerReadErrorResponse"]["properties"]["code"]["const"] == "server_read_failed"

    sid = _seed_server(
        repo,
        operation_id="op-t03",
        session_id="sess-t03",
        server_id="srv-t03",
        server_name="Архив",
        conn_ip="192.0.2.30",
        tags=["host", "web"],
        tags_short_desc={"host": "Хост архива", "web": "Веб-интерфейс"},
    )

    async with _make_async_client(app) as client:
        # 200 headers
        ok_list = await client.get("/servers")
        assert ok_list.status_code == 200
        assert ok_list.headers["content-type"].startswith("application/json")
        assert ok_list.headers["cache-control"] == "no-store"

        ok_detail = await client.get(f"/servers/{sid}")
        assert ok_detail.status_code == 200
        assert ok_detail.headers["content-type"].startswith("application/json")
        assert ok_detail.headers["cache-control"] == "no-store"

        # 404 headers
        missing = await client.get("/servers/does-not-exist")
        assert missing.status_code == 404
        assert missing.json() == {"code": "server_not_found"}
        assert missing.headers["content-type"].startswith("application/json")
        assert missing.headers["cache-control"] == "no-store"

        # Corrupt tags_short_desc directly in SQLite (missing required 'web' key).
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE servers SET tags_short_desc = :bad WHERE server_id = :sid"),
                {"bad": '{"host": "Только один ключ"}', "sid": sid},
            )

        corrupt_res = await client.get(f"/servers/{sid}")
        assert corrupt_res.status_code == 500
        assert corrupt_res.json() == {"code": "server_read_failed"}
        assert corrupt_res.headers["content-type"].startswith("application/json")
        assert corrupt_res.headers["cache-control"] == "no-store"

        # Break SQLite by dropping the servers table -> both GETs MUST return 500 server_read_failed.
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE servers"))

        down_list = await client.get("/servers")
        assert down_list.status_code == 500
        assert down_list.json() == {"code": "server_read_failed"}
        assert down_list.headers["content-type"].startswith("application/json")
        assert down_list.headers["cache-control"] == "no-store"

        down_detail = await client.get(f"/servers/{sid}")
        assert down_detail.status_code == 500
        assert down_detail.json() == {"code": "server_read_failed"}
        assert down_detail.headers["content-type"].startswith("application/json")
        assert down_detail.headers["cache-control"] == "no-store"

    engine.dispose()


# ---------------------------------------------------------------------------
# U-P2-T04
# ---------------------------------------------------------------------------


class _BarrierInstaller:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.call_count = 0

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.call_count += 1
        self.started.set()
        await self.release.wait()
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            applied=("install",),
        )

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        _ = (intent, credentials)
        return ("cleaned", ())


class _CountingPreflightChecker:
    def __init__(self) -> None:
        self.call_count = 0

    async def check(
        self,
        credentials: TransportCredentials,
        *,
        description: str,
    ) -> PreflightCheckResult:
        _ = (credentials, description)
        self.call_count += 1
        return PreflightCheckResult(ok=True, applicable_profiles=("host",))


async def test_u_p2_t04_server_reads_have_zero_side_effects_across_all_session_states(
    tmp_path: Path,
) -> None:
    """U-P2-T04: GET /servers & /servers/{id} during idle, question, card, and paused install."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't04.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    sid_existing = _seed_server(
        repo,
        operation_id="op-t04-seed",
        session_id="sess-t04-seed",
        server_id="srv-t04-existing",
        server_name="Монитор",
        conn_ip="192.0.2.40",
        short_desc="Сервер мониторинга",
    )

    installer = _BarrierInstaller()
    checker = _CountingPreflightChecker()
    work_graph = build_scripted_work_graph(
        steps=(
            WorkScriptStep(
                action="question",
                status_text="Уточняю параметры…",
                text="Какой сервер проверить?",
                options=("Монитор",),
            ),
            WorkScriptStep(
                action="reply_wait_prompt",
                text="Проверка выполнена.",
            ),
        )
    )
    add_graph = build_scripted_add_graph(
        AddScriptConfig(
            server_name="Веб-узел",
            short_desc="Новый веб-сервер",
            tags=("host", "web"),
            tags_short_desc={"host": "Хост Linux", "web": "Веб-сервер"},
            tags_full_desc={"host": "Полный хост", "web": "Полный веб"},
        )
    )
    runner = LangGraphSessionRunner(work_graph=work_graph, add_graph=add_graph)
    app = create_app(
        engine=engine,
        server_repo=repo,
        runner=runner,
        preflight_checker=checker,
        installer=installer,
    )

    async def verify_reads_unchanged(client: httpx.AsyncClient, active_sid: str | None) -> None:
        reg_before = (await client.get("/sessions")).json()
        snap_before = (await client.get(f"/sessions/{active_sid}")).json() if active_sid else None
        stats_before = runner.get_thread_stats(active_sid) if active_sid else None
        starts_before = stats_before.starts if stats_before else 0
        resumes_before = stats_before.resumes if stats_before else 0
        preflights_before = checker.call_count
        installs_before = installer.call_count

        r_list = await client.get("/servers")
        assert r_list.status_code == 200
        assert any(row["server_id"] == sid_existing for row in r_list.json())

        r_det = await client.get(f"/servers/{sid_existing}")
        assert r_det.status_code == 200
        assert r_det.json()["server_name"] == "Монитор"

        r_miss = await client.get("/servers/nonexistent-t04")
        assert r_miss.status_code == 404
        assert r_miss.json() == {"code": "server_not_found"}

        reg_after = (await client.get("/sessions")).json()
        assert reg_after == reg_before
        if active_sid:
            snap_after = (await client.get(f"/sessions/{active_sid}")).json()
            assert snap_after == snap_before
            stats_after = runner.get_thread_stats(active_sid)
            assert stats_after.starts == starts_before
            assert stats_after.resumes == resumes_before
        assert checker.call_count == preflights_before
        assert installer.call_count == installs_before

    async with _make_async_client(app) as client:
        # State 1: No session at all.
        await verify_reads_unchanged(client, None)
        assert (await client.get("/sessions")).json() == {"active_session_id": None, "sessions": []}

        # State 2: Open `question` wait in a `work` session.
        c_work = (
            await client.post("/sessions", json={"mode": "work", "command_id": "cmd-t04-work"})
        ).json()
        work_sid = c_work["session_id"]
        work_snap0 = (await client.get(f"/sessions/{work_sid}")).json()
        await client.post(
            f"/sessions/{work_sid}/input",
            json={
                "command_id": "cmd-t04-prompt",
                "input": {
                    "kind": "prompt",
                    "wait_id": work_snap0["pending"]["id"],
                    "text": "Проверь нагрузку",
                },
            },
        )
        await app.state.services.session_manager.wait_for_background_step(work_sid)
        q_snap = (await client.get(f"/sessions/{work_sid}")).json()
        assert q_snap["pending"]["kind"] == "question"
        await verify_reads_unchanged(client, work_sid)

        # State 3: Open `card` wait in an `add` session.
        pre = (
            await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "192.0.2.41",
                    "conn-user": "admin",
                    "conn-ssh-key": "-----BEGIN OPENSSH PRIVATE KEY-----\nKEY-T04\n-----END OPENSSH PRIVATE KEY-----",
                    "description": "Новый веб-сервер",
                },
            )
        ).json()
        c_add = (
            await client.post(
                "/sessions",
                json={
                    "mode": "add",
                    "command_id": "cmd-t04-add",
                    "admission_id": pre["admission_id"],
                    "replace_session_id": work_sid,
                },
            )
        ).json()
        add_sid = c_add["session_id"]
        await app.state.services.session_manager.wait_for_background_step(add_sid)
        card_snap = (await client.get(f"/sessions/{add_sid}")).json()
        assert card_snap["pending"]["kind"] == "card"
        await verify_reads_unchanged(client, add_sid)

        # State 4: During protected installation paused at installer barrier.
        conf_res = await client.post(
            f"/sessions/{add_sid}/input",
            json={
                "command_id": "cmd-t04-confirm",
                "input": {"kind": "confirm", "wait_id": card_snap["pending"]["id"]},
            },
        )
        assert conf_res.status_code == 200
        await asyncio.wait_for(installer.started.wait(), timeout=3.0)

        inst_snap = (await client.get(f"/sessions/{add_sid}")).json()
        assert inst_snap["pending"] is None
        assert inst_snap["can_stop"] is False
        assert inst_snap["current_status"]["can_stop"] is False
        await verify_reads_unchanged(client, add_sid)

        # Release install and let session conclude cleanly.
        installer.release.set()
        await app.state.services.session_manager.wait_for_background_step(add_sid)
        done_snap = (await client.get(f"/sessions/{add_sid}")).json()
        assert done_snap["closed"] == {"kind": "closed", "reason": "added"}

    await app.state.services.session_manager.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P2-T05
# ---------------------------------------------------------------------------


class _ScriptedPreflightChecker:
    def __init__(self, *, allow: bool, message: str | None = None) -> None:
        self.allow = allow
        self.message = message
        self.calls: list[tuple[str, str]] = []

    async def check(
        self,
        credentials: TransportCredentials,
        *,
        description: str,
    ) -> PreflightCheckResult:
        self.calls.append((credentials.ip, credentials.user))
        _ = description
        if self.allow:
            return PreflightCheckResult(ok=True, applicable_profiles=("host", "web"))
        return PreflightCheckResult(
            ok=False,
            code="permission_denied",
            message=self.message,
        )


async def test_u_p2_t05_preflight_duplicate_invalid_denied_and_success_without_key_leak(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """U-P2-T05: Duplicate IP (409), invalid form & key type (422), denied access (422), success (200)."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't05.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine)
    _seed_server(
        repo,
        operation_id="op-t05-existing",
        session_id="sess-t05-existing",
        server_id="srv-t05-existing",
        server_name="База",
        conn_ip="192.0.2.50",
    )

    canary_token = "CANARY-SSH-SECRET-9911223344"
    canary_pem = f"-----BEGIN OPENSSH PRIVATE KEY-----\n{canary_token}\n-----END OPENSSH PRIVATE KEY-----"
    checker = _ScriptedPreflightChecker(
        allow=False,
        # Intentionally try to leak raw key inside checker failure message to test scrubbing!
        message=f"Недостаточно прав sudo (raw={canary_pem})",
    )
    runner = LangGraphSessionRunner()
    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=runner,
        preflight_checker=checker,
    )

    caplog.set_level(logging.DEBUG)

    async with _make_async_client(app) as client:
        # Open an active work session to confirm preflight NEVER disrupts it.
        work = (
            await client.post("/sessions", json={"mode": "work", "command_id": "cmd-t05-work"})
        ).json()
        work_sid = work["session_id"]

        # 1. Duplicate canonical IP -> 409 (even with different user).
        r_dup = await client.post(
            "/servers/preflight",
            json={
                "conn-ip": "192.0.2.50",
                "conn-user": "other-user",
                "conn-ssh-key": canary_pem,
                "description": "Повторный IP",
            },
        )
        assert r_dup.status_code == 409
        assert r_dup.json()["code"] == "duplicate_ip"
        assert canary_token not in r_dup.text

        # 2a. Invalid IP alongside canary SSH key -> 422 without leaking key.
        r_bad_ip = await client.post(
            "/servers/preflight",
            json={
                "conn-ip": "not-an-ip",
                "conn-user": "admin",
                "conn-ssh-key": canary_pem,
                "description": "Описание",
            },
        )
        assert r_bad_ip.status_code == 422
        assert canary_token not in r_bad_ip.text
        assert "BEGIN OPENSSH" not in r_bad_ip.text

        # 2b. Invalid type for conn-ssh-key (dict containing canary!) -> 422 without echoing input!
        r_bad_key_type = await client.post(
            "/servers/preflight",
            json={
                "conn-ip": "192.0.2.51",
                "conn-user": "admin",
                "conn-ssh-key": {"value": canary_token},
                "description": "Описание",
            },
        )
        assert r_bad_key_type.status_code == 422
        assert canary_token not in r_bad_key_type.text

        # 2c. Extra unknown field with canary key -> 422 without leaking key.
        r_extra = await client.post(
            "/servers/preflight",
            json={
                "conn-ip": "192.0.2.51",
                "conn-user": "admin",
                "conn-ssh-key": canary_pem,
                "description": "Описание",
                "unexpected": "x",
            },
        )
        assert r_extra.status_code == 422
        assert canary_token not in r_extra.text

        # 2d. Malformed JSON containing canary key -> 422 without leaking raw JSON or key!
        r_malformed = await client.post(
            "/servers/preflight",
            content=f'{{"conn-ssh-key": "{canary_token}"'.encode(),
            headers={"Content-Type": "application/json"},
        )
        assert r_malformed.status_code == 422
        assert canary_token not in r_malformed.text

        # 3. Access / rights check failure -> 422 without leaking key in HTTP body or logs/journal.
        r_denied = await client.post(
            "/servers/preflight",
            json={
                "conn-ip": "192.0.2.51",
                "conn-user": "admin",
                "conn-ssh-key": canary_pem,
                "description": "Веб-сервер без sudo",
            },
        )
        assert r_denied.status_code == 422
        assert r_denied.json()["code"] == "preflight_failed"
        assert canary_token not in r_denied.text
        assert "BEGIN OPENSSH" not in r_denied.text

        # 4. Success -> 200 with one-time admission_id.
        checker.allow = True
        r_ok = await client.post(
            "/servers/preflight",
            json={
                "conn-ip": "2001:0db8:0000:0000::0051",
                "conn-user": "ops",
                "conn-ssh-key": canary_pem,
                "description": "Новый сервер приложений",
            },
        )
        assert r_ok.status_code == 200
        ok_body = r_ok.json()
        assert set(ok_body.keys()) == {"admission_id", "operation_id", "ip", "user"}
        assert ok_body["ip"] == "2001:db8::51"
        assert ok_body["user"] == "ops"
        assert canary_token not in r_ok.text
        assert await app.state.services.session_manager.is_admission_available(
            ok_body["admission_id"]
        )

        # Verify active work chat stayed untouched and zero graph/model calls happened.
        reg = (await client.get("/sessions")).json()
        assert reg["active_session_id"] == work_sid
        assert runner.get_thread_stats(work_sid).starts == 0

    # Verify zero canary in captured logs or any SQLite journal_events row, and check operation add.steps.
    assert canary_token not in caplog.text
    with engine.connect() as conn:
        all_payloads = [row[0] for row in conn.execute(text("SELECT payload FROM journal_events")).all()]
        op_steps = conn.execute(
            text(
                "SELECT scope_kind, payload FROM journal_events "
                "WHERE kind = 'add.step' ORDER BY rowid ASC"
            )
        ).all()
    assert all_payloads
    for payload_text in all_payloads:
        assert canary_token not in payload_text
        assert "BEGIN OPENSSH" not in payload_text
    assert [row[0] for row in op_steps] == ["operation", "operation", "operation"]
    assert [json.loads(row[1])["outcome"] for row in op_steps] == [
        "rejected",
        "failed",
        "passed",
    ]

    await app.state.services.session_manager.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P2-T14
# ---------------------------------------------------------------------------


class _ResidualServerRemover:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def remove(
        self,
        *,
        server_id: str,
        operation_id: str,
        manifest_version: str,
        credentials: TransportCredentials,
        tags: tuple[str, ...],
    ) -> ServerRemovalResult:
        _ = (operation_id, manifest_version, credentials, tags)
        self.calls.append(server_id)
        return ServerRemovalResult(
            host_reachable=False,
            cleanup_outcome="host_unreachable",
            residual=("telegraf.service", "/etc/telegraf/telegraf.d/stackhand.conf"),
            warning=None,  # Verify API synthesizes explicit residual/unreachable warning!
        )


async def test_u_p2_t14_delete_residual_warning_and_stale_id_after_readd(tmp_path: Path) -> None:
    """U-P2-T14: DELETE reports residual warning, removes row; delayed DELETE on old ID -> 404."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't14.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine)
    remover = _ResidualServerRemover()
    runner = LangGraphSessionRunner()
    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=runner,
        server_remover=remover,
    )

    old_id = _seed_server(
        repo,
        operation_id="op-t14-old",
        session_id="sess-t14-old",
        server_id="srv-t14-old",
        server_name="Почта",
        conn_ip="192.0.2.140",
        short_desc="Почтовый сервер v1",
    )

    async with _make_async_client(app) as client:
        del_res = await client.delete(f"/servers/{old_id}")
        assert del_res.status_code == 200
        del_body = del_res.json()
        assert del_body["server_id"] == old_id
        assert del_body["server_name"] == "Почта"
        assert del_body["ip"] == "192.0.2.140"
        assert del_body["host_reachable"] is False
        assert del_body["cleanup_outcome"] == "host_unreachable"
        assert del_body["residual"] == [
            "telegraf.service",
            "/etc/telegraf/telegraf.d/stackhand.conf",
        ]
        assert isinstance(del_body["warning"], str) and len(del_body["warning"]) > 0
        assert remover.calls == [old_id]
        assert (await client.get("/servers")).json() == []

        # Re-add the exact same IP under a new server_id with new description.
        new_id = _seed_server(
            repo,
            operation_id="op-t14-new",
            session_id="sess-t14-new",
            server_id="srv-t14-new",
            server_name="Почта",
            conn_ip="192.0.2.140",
            short_desc="Почтовый сервер v2",
        )

        # Delayed DELETE targeting the old server_id MUST return 404 and leave new_id intact!
        stale_del = await client.delete(f"/servers/{old_id}")
        assert stale_del.status_code == 404
        assert stale_del.json() == {"code": "server_not_found"}
        assert remover.calls == [old_id]  # Remover NOT called for stale ID!

        # New record at the same IP remains untouched.
        surviving = await client.get(f"/servers/{new_id}")
        assert surviving.status_code == 200
        assert surviving.json()["short_desc"] == "Почтовый сервер v2"
        assert len((await client.get("/servers")).json()) == 1

    # Verify server.deleted event persisted in journal and zero graph/model runs occurred.
    with engine.connect() as conn:
        deleted_events = conn.execute(
            text("SELECT payload FROM journal_events WHERE kind = 'server.deleted'")
        ).all()
    assert len(deleted_events) == 1
    assert old_id in deleted_events[0][0]
    assert "telegraf.service" in deleted_events[0][0]

    await app.state.services.session_manager.shutdown()
    engine.dispose()

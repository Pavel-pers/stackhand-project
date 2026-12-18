"""Phase U-P6 Acceptance Tests for U10: Server Deletion, Re-Add & Context Isolation (U-P6-T02..T06)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from pytests.agents.helpers_a03 import get_real_qwen38_gate
from pytests.agents.helpers_a04 import (
    configure_host_now_resources,
    make_fixed_host_context,
    make_fixture_connection_factory,
    make_i06_client,
)
from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    WorkGraphDeps,
    build_work_graph,
)
from stackhand.app.api import create_app
from stackhand.app.config import close_logger_handlers, configure_json_file_logger
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    AddScriptConfig,
    InstallReceipt,
    LangGraphSessionRunner,
    ServerRemovalResult,
    build_scripted_add_graph,
)
from stackhand.app.install import (
    DEFAULT_UNINSTALL_TIMEOUT_S,
    InstallCommitCoordinator,
    build_default_manifest_spec,
)
from stackhand.app.journal import JournalStorageError, JournalStore
from stackhand.app.removal import UNREACHABLE_DELETE_WARNING, ServerDeletionService
from stackhand.app.servers import (
    InstallIntent,
    ServerRepository,
    TransportCredentials,
)
from stackhand.inference import TurnRunner, make_scripted_tool_reply


def _make_async_client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


def _seed_server(
    repo: ServerRepository,
    *,
    operation_id: str,
    session_id: str,
    server_id: str,
    server_name: str,
    conn_ip: str,
    conn_user: str = "stackhand",
    ssh_key: str = "-----BEGIN OPENSSH PRIVATE KEY-----\nDEFAULT-KEY\n-----END OPENSSH PRIVATE KEY-----",
    short_desc: str = "Сервер приложения",
    full_desc: str = "Полное описание сервера.",
    tags: list[str] | None = None,
    tags_short_desc: dict[str, str] | None = None,
    tags_full_desc: dict[str, str] | None = None,
    manifest_version: str = "v0.4-min",
) -> str:
    chosen_tags = tags if tags is not None else ["host"]
    chosen_short = (
        tags_short_desc
        if tags_short_desc is not None
        else {t: f"Кратко {t}" for t in chosen_tags}
    )
    chosen_full = (
        tags_full_desc
        if tags_full_desc is not None
        else {t: f"Подробно {t}" for t in chosen_tags}
    )
    intent = repo.create_install_intent(
        operation_id=operation_id,
        session_id=session_id,
        card_revision=1,
        manifest_version=manifest_version,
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


class _RecordingRemover:
    """Configurable H14 ServerRemover double with optional concurrency barrier & sleep."""

    def __init__(
        self,
        *,
        result: ServerRemovalResult | None = None,
        delay_s: float = 0.0,
        raise_exc: Exception | None = None,
        on_entered: asyncio.Event | None = None,
        release_barrier: asyncio.Event | None = None,
    ) -> None:
        self.result = result or ServerRemovalResult(
            host_reachable=True,
            cleanup_outcome="cleaned",
            residual=(),
            warning=None,
        )
        self.delay_s = delay_s
        self.raise_exc = raise_exc
        self.on_entered = on_entered
        self.release_barrier = release_barrier
        self.calls: list[dict[str, Any]] = []

    async def remove(
        self,
        *,
        server_id: str,
        operation_id: str,
        manifest_version: str,
        credentials: TransportCredentials,
        tags: tuple[str, ...],
    ) -> ServerRemovalResult:
        self.calls.append(
            {
                "server_id": server_id,
                "operation_id": operation_id,
                "manifest_version": manifest_version,
                "ip": credentials.ip,
                "user": credentials.user,
                "ssh_key": credentials.get_ssh_key(),
                "tags": tuple(tags),
            }
        )
        if self.on_entered is not None:
            self.on_entered.set()
        if self.release_barrier is not None:
            await self.release_barrier.wait()
        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.result


class _TrackingInstaller:
    """Installer double tracking both installs and compensation calls for U-P6-T06."""

    def __init__(self) -> None:
        self.installs: list[tuple[str, str, str]] = []
        self.compensations: list[tuple[str, str]] = []

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.installs.append((intent.operation_id, intent.server_id, intent.ip))
        spec = build_default_manifest_spec(intent.manifest_version, intent.tags)
        records = tuple(
            {
                "profile": src.profile,
                "src": src.src,
                "kind": src.kind,
                "v": src.v,
                "observed": intent.created_at,
                "new_write": True,
            }
            for src in spec.required_sources
        )
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            records=records,
            applied=("install_packages", "write_config", "start_service", "verify_ready"),
            residual=(),
        )

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        _ = credentials
        self.compensations.append((intent.operation_id, intent.server_id))
        return ("cleaned", ())


# ---------------------------------------------------------------------------
# U-P6-T02: Delete during active question wait + concurrent double-DELETE guard
# ---------------------------------------------------------------------------


async def test_u_p6_t02_clean_delete_during_active_question_and_concurrent_dedupe(
    tmp_path: Path,
) -> None:
    """U-P6-T02: Two concurrent DELETEs during active question wait -> 1 uninstall, 0 LLM calls, wait intact."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't02.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    key_1_marker = "CANARY-KEY-T02-ALPHA"
    key_2_marker = "CANARY-KEY-T02-BETA"
    sid_1 = _seed_server(
        repo,
        operation_id="op-t02-1",
        session_id="sess-seed-1",
        server_id="srv-t02-alpha",
        server_name="Бухгалтерия",
        conn_ip="10.0.1.10",
        ssh_key=f"-----BEGIN OPENSSH PRIVATE KEY-----\n{key_1_marker}\n-----END OPENSSH PRIVATE KEY-----",
        short_desc="Основной сервер бухгалтерии",
        tags=["host", "web", "unsupported:1c"],
        tags_short_desc={
            "host": "Linux-хост",
            "web": "Веб-сервер nginx",
            "unsupported:1c": "Платформа 1С",
        },
        tags_full_desc={
            "host": "Ubuntu 22.04",
            "web": "nginx 1.24",
            "unsupported:1c": "1С 8.3",
        },
        manifest_version="v0.4-min-2026.12",
    )
    sid_2 = _seed_server(
        repo,
        operation_id="op-t02-2",
        session_id="sess-seed-2",
        server_id="srv-t02-beta",
        server_name="Бухгалтерия",
        conn_ip="10.0.1.20",
        ssh_key=f"-----BEGIN OPENSSH PRIVATE KEY-----\n{key_2_marker}\n-----END OPENSSH PRIVATE KEY-----",
        short_desc="Резервный сервер бухгалтерии",
        tags=["host"],
    )

    # Real A-03/A-04 work graph paused at an open `question` wait.
    scripted_client = make_i06_client(
        [
            make_scripted_tool_reply(
                "ask-user",
                {"question": "Уточните сервер бухгалтерии: 10.0.1.10 или 10.0.1.20?"},
                thinking="Нужно уточнить, какой именно сервер нужен инженеру.",
            ),
            make_scripted_tool_reply(
                "answer-user",
                {"text": "Принято, используем резервный сервер Бухгалтерия (10.0.1.20)."},
                thinking="Отвечаю по выбору инженера.",
            ),
        ],
        fixture_ref="u-p6-t02",
    )
    turn_runner = TurnRunner(scripted_client, get_real_qwen38_gate())
    work_deps = WorkGraphDeps(
        turn_runner=turn_runner,
        server_repo=repo,
        journal=journal,
    )
    runner = LangGraphSessionRunner(work_graph=build_work_graph(work_deps))

    entered = asyncio.Event()
    release = asyncio.Event()
    remover = _RecordingRemover(on_entered=entered, release_barrier=release)
    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=runner,
        remover=remover,
    )
    assert isinstance(app.state.services.deletion, ServerDeletionService)
    assert app.state.services.deletion.uninstall_timeout_s == DEFAULT_UNINSTALL_TIMEOUT_S

    async with _make_async_client(app) as client:
        # 1. Start an active work chat and drive it to an open `question` wait.
        c_res = await client.post("/sessions", json={"mode": "work", "command_id": "cmd-t02-open"})
        assert c_res.status_code == 200
        work_sid = c_res.json()["session_id"]
        snap0 = (await client.get(f"/sessions/{work_sid}")).json()
        p_res = await client.post(
            f"/sessions/{work_sid}/input",
            json={
                "command_id": "cmd-t02-prompt",
                "input": {
                    "kind": "prompt",
                    "wait_id": snap0["pending"]["id"],
                    "text": "Проверь сервер бухгалтерии",
                },
            },
        )
        assert p_res.status_code == 200
        await app.state.services.session_manager.wait_for_background_step(work_sid)
        q_snap = (await client.get(f"/sessions/{work_sid}")).json()
        assert q_snap["pending"]["kind"] == "question"
        open_wait_id = q_snap["pending"]["id"]
        model_calls_before_delete = len(scripted_client.snapshots)
        assert model_calls_before_delete == 1

        # 2. Fire TWO concurrent DELETE requests for sid_1 (simulating rapid double-click / retry).
        task1 = asyncio.create_task(client.delete(f"/servers/{sid_1}"))
        await asyncio.wait_for(entered.wait(), timeout=3.0)
        task2 = asyncio.create_task(client.delete(f"/servers/{sid_1}"))
        await asyncio.sleep(0.05)  # Allow task2 to queue behind per-server lock.
        release.set()

        r1, r2 = await asyncio.gather(task1, task2)
        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses == [200, 404]

        ok_res = r1 if r1.status_code == 200 else r2
        miss_res = r1 if r1.status_code == 404 else r2
        assert miss_res.json() == {"code": "server_not_found"}

        body = ok_res.json()
        assert body == {
            "server_id": sid_1,
            "server_name": "Бухгалтерия",
            "ip": "10.0.1.10",
            "host_reachable": True,
            "cleanup_outcome": "cleaned",
            "residual": [],
            "warning": None,
        }

        # Strictly ONE remover call with exact manifest & supported tags ONLY (no unsupported:1c)!
        assert len(remover.calls) == 1
        assert remover.calls[0]["server_id"] == sid_1
        assert remover.calls[0]["operation_id"] == "op-t02-1"
        assert remover.calls[0]["manifest_version"] == "v0.4-min-2026.12"
        assert remover.calls[0]["ip"] == "10.0.1.10"
        assert key_1_marker in remover.calls[0]["ssh_key"]
        assert remover.calls[0]["tags"] == ("host", "web")

        # ZERO model calls during delete, active chat & wait_id completely preserved!
        assert len(scripted_client.snapshots) == model_calls_before_delete
        reg = (await client.get("/sessions")).json()
        assert reg["active_session_id"] == work_sid
        q_snap_after = (await client.get(f"/sessions/{work_sid}")).json()
        assert q_snap_after["pending"] == {"id": open_wait_id, "kind": "question"}

        # Neighbor with same name (10.0.1.20) is completely intact!
        list_rows = (await client.get("/servers")).json()
        assert list_rows == [
            {"server_id": sid_2, "server_name": "Бухгалтерия", "ip": "10.0.1.20"}
        ]
        neighbor_det = await client.get(f"/servers/{sid_2}")
        assert neighbor_det.status_code == 200
        assert neighbor_det.json()["ip"] == "10.0.1.20"

        # Active chat can still resume cleanly using the preserved wait_id!
        rep_res = await client.post(
            f"/sessions/{work_sid}/input",
            json={
                "command_id": "cmd-t02-reply",
                "input": {
                    "kind": "reply",
                    "wait_id": open_wait_id,
                    "text": "Резервный 10.0.1.20",
                },
            },
        )
        assert rep_res.status_code == 200
        await app.state.services.session_manager.wait_for_background_step(work_sid)
        final_snap = (await client.get(f"/sessions/{work_sid}")).json()
        assert any(
            ev["data"]["kind"] == "message"
            and ev["data"]["speaker"] == "assistant"
            and "10.0.1.20" in ev["data"]["text"]
            for ev in final_snap["events"]
        )

    scripted_client.assert_complete()

    # Verify `server.deleted` recorded in operation scope with ZERO SSH keys!
    with engine.connect() as conn:
        del_rows = conn.execute(
            text(
                "SELECT scope_kind, scope_id, server_id, payload "
                "FROM journal_events WHERE kind = 'server.deleted'"
            )
        ).all()
    assert len(del_rows) == 1
    scope_kind, scope_id, ev_server_id, payload_raw = del_rows[0]
    assert scope_kind == "operation"
    assert scope_id.startswith("del-")
    assert ev_server_id == sid_1
    payload = json.loads(payload_raw)
    assert payload["server_id"] == sid_1
    assert payload["server_name"] == "Бухгалтерия"
    assert payload["ip"] == "10.0.1.10"
    assert payload["install_operation_id"] == "op-t02-1"
    assert payload["manifest_version"] == "v0.4-min-2026.12"
    assert payload["host_reachable"] is True
    assert payload["cleanup_outcome"] == "cleaned"
    assert payload["residual"] == []
    assert payload["warning"] is None
    assert key_1_marker not in payload_raw
    assert key_2_marker not in payload_raw

    await app.state.services.session_manager.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T03: Unreachable host, RD-005 timeout fallback & journal DB-error JSON log
# ---------------------------------------------------------------------------


async def test_u_p6_t03_unreachable_timeout_exception_scrub_and_fallback_log(
    tmp_path: Path,
) -> None:
    """U-P6-T03: Unreachable host, RD-005 timeout, exception scrubbing & JSON fallback log."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't03.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)

    log_path = tmp_path / "app-fallback.jsonl"
    fallback_logger = configure_json_file_logger(log_path, logger_name="stackhand.test.u_p6_t03")
    journal = JournalStore(engine, env="client", fallback_logger=fallback_logger)

    try:
        key_unreachable = "CANARY-SSH-UNREACHABLE-771"
        sid_unreach = _seed_server(
            repo,
            operation_id="op-t03-unreach",
            session_id="sess-t03-1",
            server_id="srv-t03-unreach",
            server_name="web-01",
            conn_ip="10.0.1.31",
            ssh_key=f"-----BEGIN OPENSSH PRIVATE KEY-----\n{key_unreachable}\n-----END OPENSSH PRIVATE KEY-----",
            tags=["host", "web"],
        )

        # (a) Explicit unreachable host -> row deleted, Russian warning, journal records unreachable.
        unreach_remover = _RecordingRemover(
            result=ServerRemovalResult(
                host_reachable=False,
                cleanup_outcome="host_unreachable",
                residual=(),
                warning=None,
            )
        )
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            remover=unreach_remover,
        )
        async with _make_async_client(app) as client:
            res = await client.delete(f"/servers/{sid_unreach}")
            assert res.status_code == 200
            body = res.json()
            assert body["server_id"] == sid_unreach
            assert body["host_reachable"] is False
            assert body["cleanup_outcome"] == "host_unreachable"
            assert body["residual"] == []
            assert body["warning"] == UNREACHABLE_DELETE_WARNING
            assert "логгеры остались" in body["warning"]
            assert key_unreachable not in res.text
            assert (await client.get("/servers")).json() == []

        # (b) RD-005 timeout guard: hanging remover exceeds uninstall_timeout_s -> unreachable warning + row deleted.
        sid_timeout = _seed_server(
            repo,
            operation_id="op-t03-timeout",
            session_id="sess-t03-2",
            server_id="srv-t03-timeout",
            server_name="slow-01",
            conn_ip="10.0.1.32",
            tags=["host"],
        )
        slow_remover = _RecordingRemover(delay_s=5.0)
        app_timeout = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            remover=slow_remover,
            uninstall_timeout_s=0.05,
        )
        assert app_timeout.state.services.deletion.uninstall_timeout_s == pytest.approx(0.05)
        async with _make_async_client(app_timeout) as client:
            t_res = await client.delete(f"/servers/{sid_timeout}")
            assert t_res.status_code == 200
            t_body = t_res.json()
            assert t_body["host_reachable"] is False
            assert t_body["cleanup_outcome"] == "host_unreachable"
            assert t_body["warning"] == UNREACHABLE_DELETE_WARNING
            assert (await client.get("/servers")).json() == []

        # (c) Remover exception leaking secret + failing journal write -> scrubbed JSON fallback log, row deleted!
        key_secret = "CANARY-SSH-SECRET-FALLBACK-998"
        sid_fb = _seed_server(
            repo,
            operation_id="op-t03-fb",
            session_id="sess-t03-3",
            server_id="srv-t03-fb",
            server_name="fb-01",
            conn_ip="10.0.1.33",
            ssh_key=f"-----BEGIN OPENSSH PRIVATE KEY-----\n{key_secret}\n-----END OPENSSH PRIVATE KEY-----",
            tags=["host"],
        )

        class _FailingJournalStore(JournalStore):
            def record_server_deleted(self, *args: Any, **kwargs: Any) -> Any:
                raise JournalStorageError("simulated journal write failure")

        failing_journal = _FailingJournalStore(
            engine,
            env="client",
            fallback_logger=fallback_logger,
        )
        crashing_remover = _RecordingRemover(
            raise_exc=RuntimeError(f"SSH connect error with leaked key {key_secret}")
        )
        svc = ServerDeletionService(
            servers=repo,
            journal=failing_journal,
            remover=crashing_remover,
        )
        outcome = await svc.delete_server(sid_fb)
        assert outcome.server_id == sid_fb
        assert outcome.host_reachable is False
        assert outcome.cleanup_outcome == "host_unreachable"
        assert outcome.journal_persisted is False
        assert outcome.logged_to_fallback is True
        assert outcome.warning == UNREACHABLE_DELETE_WARNING
        assert key_secret not in (outcome.warning or "")
        assert repo.list_servers_public() == []

        log_text = log_path.read_text(encoding="utf-8")
        assert key_secret not in log_text
        assert "BEGIN OPENSSH" not in log_text
        lines = [json.loads(line) for line in log_text.strip().splitlines() if line.strip()]
        assert len(lines) == 1
        assert lines[0]["event"] == "server.deleted.fallback"
        assert lines[0]["scope_kind"] == "operation"
        assert lines[0]["scope_id"] == outcome.delete_operation_id
        assert lines[0]["outcome"] == "host_unreachable"
        assert lines[0]["reason_code"] == "storage_unavailable"
        assert lines[0]["fallback"] is True
        assert "seq" not in lines[0]
        assert "ip" not in lines[0]
        assert "warning" not in lines[0]

        await app.state.services.session_manager.shutdown()
        await app_timeout.state.services.session_manager.shutdown()
    finally:
        close_logger_handlers(fallback_logger)
        engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T04: Partial cleanup of the ONLY server in the list
# ---------------------------------------------------------------------------


async def test_u_p6_t04_partial_cleanup_only_server_records_exact_residual(
    tmp_path: Path,
) -> None:
    """U-P6-T04: Deleting the only server with partial cleanup -> residual warning, journal, empty list."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't04.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    sid_only = _seed_server(
        repo,
        operation_id="op-t04-only",
        session_id="sess-t04-only",
        server_id="srv-t04-only",
        server_name="web-only",
        conn_ip="10.0.1.40",
        tags=["host", "web"],
    )
    residual_paths = (
        "/etc/telegraf/telegraf.d/stackhand-web.conf",
        "/var/log/stackhand/web-access.log",
    )
    remover = _RecordingRemover(
        result=ServerRemovalResult(
            host_reachable=True,
            cleanup_outcome="partial",
            residual=residual_paths,
            warning=None,
        )
    )
    app = create_app(engine=engine, server_repo=repo, journal=journal, remover=remover)

    async with _make_async_client(app) as client:
        res = await client.delete(f"/servers/{sid_only}")
        assert res.status_code == 200
        body = res.json()
        assert body["server_id"] == sid_only
        assert body["host_reachable"] is True
        assert body["cleanup_outcome"] == "partial"
        assert body["residual"] == list(residual_paths)
        assert isinstance(body["warning"], str)
        for path in residual_paths:
            assert path in body["warning"]

        assert (await client.get("/servers")).json() == []
        miss = await client.get(f"/servers/{sid_only}")
        assert miss.status_code == 404
        assert miss.json() == {"code": "server_not_found"}

    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT payload FROM journal_events WHERE kind = 'server.deleted'")
        ).all()
    assert len(rows) == 1
    payload = json.loads(rows[0][0])
    assert payload["cleanup_outcome"] == "partial"
    assert payload["host_reachable"] is True
    assert payload["residual"] == list(residual_paths)
    for path in residual_paths:
        assert path in payload["warning"]

    await app.state.services.session_manager.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T05: SQLite, GETs, Archive & Orchestrator Projection after every delete mode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "removal_result"),
    [
        (
            "clean",
            ServerRemovalResult(host_reachable=True, cleanup_outcome="cleaned", residual=()),
        ),
        (
            "unreachable",
            ServerRemovalResult(
                host_reachable=False,
                cleanup_outcome="host_unreachable",
                residual=(),
            ),
        ),
        (
            "partial",
            ServerRemovalResult(
                host_reachable=True,
                cleanup_outcome="partial",
                residual=("/etc/telegraf/telegraf.d/stackhand-host.conf",),
            ),
        ),
    ],
)
async def test_u_p6_t05_post_delete_sqlite_gets_archive_and_projection_parity(
    tmp_path: Path,
    mode: str,
    removal_result: ServerRemovalResult,
) -> None:
    """U-P6-T05: Verify SQLite, both GETs (exact 404 parity), archive, and projections after every delete."""
    db_url = f"sqlite:///{tmp_path / f't05_{mode}.sqlite'}"
    engine = create_sqlite_engine(db_url)
    observer_engine = create_sqlite_engine(db_url)
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    sid_del = _seed_server(
        repo,
        operation_id=f"op-t05-{mode}",
        session_id=f"sess-seed-{mode}",
        server_id=f"srv-t05-{mode}",
        server_name="Удаляемый",
        conn_ip="10.0.1.51",
        short_desc="Будет удалён",
        tags=["host", "web"],
    )
    sid_keep = _seed_server(
        repo,
        operation_id="op-t05-keep",
        session_id="sess-seed-keep",
        server_id="srv-t05-keep",
        server_name="Сосед",
        conn_ip="10.0.1.52",
        short_desc="Остаётся в списке",
        tags=["host"],
    )

    # Create a historical closed work chat referencing the server BEFORE deleting it.
    hist_sid = f"sess-hist-{mode}"
    journal.open_session(hist_sid, mode="work")
    journal.record_message(hist_sid, speaker="user", text="Проверь сервер Удаляемый (10.0.1.51)")
    journal.record_message(
        hist_sid,
        speaker="assistant",
        text="По данным журнала нагрузки, на сервере Удаляемый пиков не было.",
        role="orchestrator",
    )
    journal.close_session(hist_sid, reason="stopped")
    archive_before = journal.get_session_archive(hist_sid)

    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        remover=_RecordingRemover(result=removal_result),
    )

    async with _make_async_client(app) as client:
        del_res = await client.delete(f"/servers/{sid_del}")
        assert del_res.status_code == 200

        # 1. Both GET endpoints: deleted ID absent from list and identical 404 to unknown ID!
        list_res = await client.get("/servers")
        assert list_res.status_code == 200
        assert list_res.json() == [{"server_id": sid_keep, "server_name": "Сосед", "ip": "10.0.1.52"}]

        old_get = await client.get(f"/servers/{sid_del}")
        unknown_get = await client.get("/servers/definitely-never-existed")
        assert old_get.status_code == 404
        assert unknown_get.status_code == 404
        assert old_get.json() == unknown_get.json() == {"code": "server_not_found"}
        assert old_get.headers["cache-control"] == "no-store"
        assert unknown_get.headers["cache-control"] == "no-store"

        # 2. Old chat archive completely unchanged via both API and JournalStore!
        archive_after = journal.get_session_archive(hist_sid)
        assert archive_after == archive_before
        hist_snap = await client.get(f"/sessions/{hist_sid}")
        assert hist_snap.status_code == 200
        assert hist_snap.json()["closed"] == {"kind": "closed", "reason": "stopped"}
        assert any(
            ev["data"]["kind"] == "message" and "Удаляемый" in ev["data"]["text"]
            for ev in hist_snap.json()["events"]
        )

    # 3. Independent SQLite connection confirms deletion & permanent retirement!
    with observer_engine.connect() as conn:
        ids_in_servers = [r[0] for r in conn.execute(text("SELECT server_id FROM servers")).all()]
        assert ids_in_servers == [sid_keep]
        retired = conn.execute(
            text("SELECT retired_at FROM allocated_server_ids WHERE server_id = :sid"),
            {"sid": sid_del},
        ).scalar_one()
        assert retired is not None

    # 4. Orchestrator & curator projections exclude deleted server!
    orch_proj = repo.list_orchestrator_projections()
    assert [p["ip"] for p in orch_proj] == ["10.0.1.52"]
    assert all(p["server-name"] != "Удаляемый" for p in orch_proj)
    cur_proj = repo.build_curator_projection(
        {
            "full-desc": "Осмотр нового хоста",
            "tags": ["host"],
            "tags-full-desc": {"host": "Linux host"},
        }
    )
    assert [p["server-name"] for p in cur_proj["others"]] == ["Сосед"]

    await app.state.services.session_manager.shutdown()
    observer_engine.dispose()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T06: Re-add same IP after T02 (clean) & T03 (unreachable), stale DELETE &
# delayed compensate_install protection, and ZERO OLD-ACC-9 markers in A contexts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("delete_mode", "removal_result"),
    [
        (
            "after_t02_clean",
            ServerRemovalResult(host_reachable=True, cleanup_outcome="cleaned", residual=()),
        ),
        (
            "after_t03_unreachable",
            ServerRemovalResult(
                host_reachable=False,
                cleanup_outcome="host_unreachable",
                residual=(),
            ),
        ),
    ],
)
async def test_u_p6_t06_readd_same_ip_immune_to_stale_delete_and_compensation_and_zero_old_markers(
    tmp_path: Path,
    delete_mode: str,
    removal_result: ServerRemovalResult,
) -> None:
    """U-P6-T06: Re-add same IP -> new ID, stale DELETE & compensate no-op, zero OLD-ACC-9 in A inputs."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / f't06_{delete_mode}.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    try:
        async with FixtureHost(allowed_user="stackhand") as fixture_host:
            configure_host_now_resources(
                fixture_host,
                cpu_busy_ticks=15,
                cpu_total_ticks=100,
                top_process="new-worker",
            )
            host_key_pem = fixture_host.user_key.export_private_key().decode("utf-8")

            # Seed target server with OLD-ACC-9 markers AND same-name neighbor that MUST survive untouched!
            old_op = f"op-t06-old-{delete_mode}"
            old_id = _seed_server(
                repo,
                operation_id=old_op,
                session_id=f"sess-t06-old-{delete_mode}",
                server_id=f"srv-t06-old-{delete_mode}",
                server_name="Бухгалтерия",
                conn_ip="10.0.1.60",
                conn_user="stackhand",
                ssh_key=host_key_pem,
                short_desc="Старый сервер OLD-ACC-9 бухгалтерии",
                full_desc="Полное старое описание OLD-ACC-9 каталоги /old-acc-9.",
                tags=["host", "web"],
                tags_short_desc={
                    "host": "Старый хост OLD-ACC-9",
                    "web": "Старый nginx OLD-ACC-9",
                },
                tags_full_desc={
                    "host": "Старый Ubuntu OLD-ACC-9",
                    "web": "Старый сайт old-acc-9.local",
                },
            )
            neighbor_id = _seed_server(
                repo,
                operation_id=f"op-t06-neighbor-{delete_mode}",
                session_id=f"sess-t06-neighbor-{delete_mode}",
                server_id=f"srv-t06-neighbor-{delete_mode}",
                server_name="Бухгалтерия",
                conn_ip="10.0.1.61",
                conn_user="stackhand",
                ssh_key=host_key_pem,
                short_desc="Соседний сервер бухгалтерии",
                full_desc="Соседний сервер не должен пострадать.",
                tags=["host"],
            )

            # Configure REAL A-03/A-04 work graph + scripted add graph using real U09 InstallCommitCoordinator!
            scripted_client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "Бухгалтерия",
                            "prompt": "IP 10.0.1.60\nПроверь текущую нагрузку CPU на сервере.",
                        },
                        thinking="Выбираю обновлённый сервер 10.0.1.60.",
                    ),
                    make_scripted_tool_reply(
                        "host.now_resources",
                        {},
                        thinking="Читаю текущее состояние ресурсов через host.now_resources.",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {"text": "CPU 15%, ведущий процесс new-worker (NEW-ACC-9)."},
                        thinking="Возвращаю факт по новому осмотру.",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "По разовой проверке ресурсов на 10.0.1.60: CPU 15%, "
                                "основная нагрузка от new-worker."
                            )
                        },
                        thinking="Передаю итог инженеру.",
                    ),
                ],
                fixture_ref=f"u-p6-t06-{delete_mode}",
            )
            turn_runner = TurnRunner(scripted_client, get_real_qwen38_gate())
            work_deps = WorkGraphDeps(
                turn_runner=turn_runner,
                server_repo=repo,
                journal=journal,
                connection_factory=make_fixture_connection_factory({"10.0.1.60": fixture_host}),
                host_runtime_context_factory=make_fixed_host_context(
                    datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
                ),
            )
            add_graph = build_scripted_add_graph(
                AddScriptConfig(
                    server_name="Бухгалтерия",
                    short_desc="Обновлённый сервер NEW-ACC-9 Docker",
                    full_desc="Полное новое описание NEW-ACC-9 контейнеры Docker.",
                    tags=("host", "docker", "unsupported:1c"),
                    tags_short_desc={
                        "host": "Новый хост NEW-ACC-9",
                        "docker": "Контейнеры NEW-ACC-9",
                        "unsupported:1c": "1С NEW-ACC-9 не обслуживается",
                    },
                    tags_full_desc={
                        "host": "Новый Ubuntu 22.04 NEW-ACC-9",
                        "docker": "Docker Engine 26 NEW-ACC-9",
                        "unsupported:1c": "1С NEW-ACC-9 вне обслуживания",
                    },
                    use_u09_coordinator=True,
                )
            )
            runner = LangGraphSessionRunner(
                work_graph=build_work_graph(work_deps),
                add_graph=add_graph,
            )
            remover = _RecordingRemover(result=removal_result)
            installer = _TrackingInstaller()
            app = create_app(
                engine=engine,
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
                remover=remover,
            )

            async with _make_async_client(app) as client:
                # 1. Delete old server (clean or unreachable).
                del_res = await client.delete(f"/servers/{old_id}")
                assert del_res.status_code == 200
                assert len(remover.calls) == 1

                # 2. Re-add the exact same canonical IP 10.0.1.60 through full form -> card -> confirm -> commit!
                pre_res = await client.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": "10.0.1.60",
                        "conn-user": "stackhand",
                        "conn-ssh-key": host_key_pem,
                        "description": "Новый сервер NEW-ACC-9 после переустановки",
                    },
                )
                assert pre_res.status_code == 200
                admission_id = pre_res.json()["admission_id"]

                add_open = await client.post(
                    "/sessions",
                    json={
                        "mode": "add",
                        "command_id": f"cmd-t06-add-{delete_mode}",
                        "admission_id": admission_id,
                    },
                )
                assert add_open.status_code == 200
                add_sid = add_open.json()["session_id"]
                await app.state.services.session_manager.wait_for_background_step(add_sid)

                card_snap = (await client.get(f"/sessions/{add_sid}")).json()
                assert card_snap["pending"]["kind"] == "card"
                card_events = [
                    ev["data"] for ev in card_snap["events"] if ev["data"]["kind"] == "card"
                ]
                assert len(card_events) == 1
                assert "NEW-ACC-9" in json.dumps(card_events[0], ensure_ascii=False)
                assert "OLD-ACC-9" not in json.dumps(card_events[0], ensure_ascii=False)

                conf = await client.post(
                    f"/sessions/{add_sid}/input",
                    json={
                        "command_id": f"cmd-t06-confirm-{delete_mode}",
                        "input": {"kind": "confirm", "wait_id": card_snap["pending"]["id"]},
                    },
                )
                assert conf.status_code == 200
                await app.state.services.session_manager.wait_for_background_step(add_sid)
                done_add = (await client.get(f"/sessions/{add_sid}")).json()
                assert done_add["closed"] == {"kind": "closed", "reason": "added"}
                assert len(installer.installs) == 1

                # Locate the new server_id and verify single row at 10.0.1.60 + intact neighbor!
                listed = (await client.get("/servers")).json()
                assert len(listed) == 2
                by_ip = {row["ip"]: row["server_id"] for row in listed}
                assert set(by_ip.keys()) == {"10.0.1.60", "10.0.1.61"}
                new_id = by_ip["10.0.1.60"]
                assert new_id != old_id
                assert by_ip["10.0.1.61"] == neighbor_id

                # 3a. Deliver DELAYED DELETE targeting old_id -> 404, 0 remover calls, new_id untouched!
                stale_del = await client.delete(f"/servers/{old_id}")
                assert stale_del.status_code == 404
                assert stale_del.json() == {"code": "server_not_found"}
                assert len(remover.calls) == 1  # Still only the original delete!

                # 3b. Deliver DELAYED compensation targeting (old_op, old_id) -> REFUSED, 0 compensate calls!
                coordinator = InstallCommitCoordinator(
                    servers=repo,
                    journal=journal,
                    installer=installer,
                )
                comp_res = await coordinator.compensate_install(
                    operation_id=old_op,
                    server_id=old_id,
                )
                assert comp_res is None
                assert installer.compensations == []

                # 4. Verify GET old_id -> 404; GET new_id -> 200 with ALL 5 NEW fields & neighbor intact!
                old_get = await client.get(f"/servers/{old_id}")
                assert old_get.status_code == 404
                assert old_get.json() == {"code": "server_not_found"}

                new_get = await client.get(f"/servers/{new_id}")
                assert new_get.status_code == 200
                new_body = new_get.json()
                assert new_body == {
                    "server_name": "Бухгалтерия",
                    "ip": "10.0.1.60",
                    "short_desc": "Обновлённый сервер NEW-ACC-9 Docker",
                    "tags": ["host", "docker", "unsupported:1c"],
                    "tags_short_desc": {
                        "host": "Новый хост NEW-ACC-9",
                        "docker": "Контейнеры NEW-ACC-9",
                        "unsupported:1c": "1С NEW-ACC-9 не обслуживается",
                    },
                }
                neighbor_get = await client.get(f"/servers/{neighbor_id}")
                assert neighbor_get.status_code == 200
                assert neighbor_get.json()["ip"] == "10.0.1.61"

                # 5. Verify curator `others` projection has NEW-ACC-9 and ZERO OLD-ACC-9!
                curator_others = repo.build_curator_projection(
                    {
                        "full-desc": "Осмотр следующего сервера",
                        "tags": ["host"],
                        "tags-full-desc": {"host": "Linux host"},
                    }
                )["others"]
                curator_others_json = json.dumps(curator_others, ensure_ascii=False)
                assert "NEW-ACC-9" in curator_others_json
                assert "OLD-ACC-9" not in curator_others_json

                # 6. Run a REAL work chat (A-03/A-04 + local_agent + FixtureHost) and inspect actual ModelInputs!
                w_open = await client.post(
                    "/sessions",
                    json={"mode": "work", "command_id": f"cmd-t06-work-{delete_mode}"},
                )
                work_sid = w_open.json()["session_id"]
                w_snap0 = (await client.get(f"/sessions/{work_sid}")).json()
                await client.post(
                    f"/sessions/{work_sid}/input",
                    json={
                        "command_id": f"cmd-t06-prompt-{delete_mode}",
                        "input": {
                            "kind": "prompt",
                            "wait_id": w_snap0["pending"]["id"],
                            "text": "Что грузит Бухгалтерия (10.0.1.60) прямо сейчас?",
                        },
                    },
                )
                await app.state.services.session_manager.wait_for_background_step(work_sid)
                w_snap = (await client.get(f"/sessions/{work_sid}")).json()
                assert any(
                    ev["data"]["kind"] == "message"
                    and ev["data"]["speaker"] == "assistant"
                    and "new-worker" in ev["data"]["text"]
                    for ev in w_snap["events"]
                )

            scripted_client.assert_complete()
            # Inspect EVERY physical HTTP ModelInput sent to orchestrator & local_agent:
            all_bodies = [
                snap.prepared.body.decode("utf-8", errors="replace")
                for snap in scripted_client.snapshots
            ]
            assert len(all_bodies) == 4
            # Orchestrator prompt (#0) sees NEW-ACC-9 & neighbor, ZERO OLD-ACC-9!
            assert "NEW-ACC-9" in all_bodies[0]
            assert "10.0.1.61" in all_bodies[0]
            # Local agent prompt (#1) sees full_desc/tags_full_desc with NEW-ACC-9, ZERO OLD-ACC-9!
            assert "Docker Engine 26 NEW-ACC-9" in all_bodies[1]
            for body_text in all_bodies:
                assert "OLD-ACC-9" not in body_text
                assert "old-acc-9" not in body_text
                assert host_key_pem not in body_text

            await app.state.services.session_manager.shutdown()
    finally:
        engine.dispose()

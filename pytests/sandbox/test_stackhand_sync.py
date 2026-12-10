"""S-P2-T09, S-P2-T10: Step-0 quiesce/protected_install/race & Step-2 eval/client/offline SQLite sync."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from stackhand.app.api import create_app
from stackhand.app.db import create_schema, create_sqlite_engine, open_independent_session
from stackhand.app.graph_adapter import (
    AddScriptConfig,
    InstallReceipt,
    LangGraphSessionRunner,
    build_scripted_add_graph,
    build_scripted_work_graph,
)
from stackhand.app.journal import JournalStore
from stackhand.app.servers import InstallIntent, ServerRepository, TransportCredentials
from stackhand.sandbox.api import create_sandbox_app
from stackhand.sandbox.engine import LiveApplyBackend
from stackhand.sandbox.jobs import ApplyConflictError
from stackhand.sandbox.models import ApplyStepEvent
from stackhand.sandbox.presets import build_stand_defaults
from stackhand.sandbox.remote_mutator import RemoteExecResult
from stackhand.sandbox.stackhand_sync import (
    StackhandClientModeError,
    StackhandSyncClient,
)

_CANARY_KEY_BODY = "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAAU0FOREJPWC1TUDItQ0FOQVJZLTk4NzY1NA=="
_CANARY_PEM = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    f"{_CANARY_KEY_BODY}\n"
    "-----END OPENSSH PRIVATE KEY-----\n"
)

_SIX_TABLES: tuple[str, ...] = (
    "feedback_records",
    "model_dispatch_validations",
    "journal_events",
    "servers",
    "install_intents",
    "allocated_server_ids",
)


class _TrackingSSHRunner:
    """In-memory RemoteCommandRunner double recording exact order & count of SSH executions."""

    def __init__(self, *, event_log: list[str] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._event_log = event_log

    async def run_root_python(
        self,
        *,
        host_name: str,
        ip: str,
        script_source: str,
        timeout_s: float = 60.0,
    ) -> RemoteExecResult:
        del script_source, timeout_s
        self.calls.append({"host_name": host_name, "ip": ip})
        if self._event_log is not None:
            self._event_log.append(f"ssh:{host_name}")
        return RemoteExecResult(exit_status=0, stdout='{"ok": true}', stderr="")


class _GatedInstaller:
    """ToolkitInstaller double that pauses inside protected install phase until released."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def install(
        self,
        credentials: TransportCredentials,
        intent: InstallIntent,
    ) -> InstallReceipt:
        del credentials, intent
        self.entered.set()
        await self.release.wait()
        return InstallReceipt(ok=True, ready=True, detail="installed")

    def clear_runtime_state(self) -> None:
        pass


def _write_canary_key(tmp_path: Path) -> Path:
    key_path = tmp_path / "evalbot_ed25519"
    key_path.write_text(_CANARY_PEM, encoding="utf-8")
    return key_path


def _populate_all_six_tables(db_path: Path) -> None:
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        create_schema(engine)
        repo = ServerRepository(engine)
        journal = JournalStore(engine, env="eval")

        intent = repo.create_install_intent(
            operation_id="op-old-1",
            session_id="sess-old-add",
            card_revision=1,
            manifest_version="1",
            conn_ip="192.0.2.50",
            conn_user="ops",
            ssh_key=_CANARY_PEM,
            server_name="Старый Сервер",
            short_desc="Сервер до сброса",
            full_desc="Полное описание старого сервера.",
            tags=["host"],
            tags_short_desc={"host": "Linux хост"},
            tags_full_desc={"host": "Полное описание старого хоста."},
            inspected_on=date(2026, 12, 1),
            server_id="srv-old-1",
        )
        repo.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)

        sid = "sess-old-work"
        journal.open_session(sid, mode="work")
        journal.record_model_started(
            sid,
            role="orchestrator",
            turn_id="t1",
            model_call_id="mc1",
            attempt_no=1,
            model_input={"messages": []},
            sent_http_json={"model": "test"},
            input_tokens=10,
        )
        fin = journal.record_model_finished(
            sid,
            role="orchestrator",
            turn_id="t1",
            model_call_id="mc1",
            attempt_no=1,
            status="ok",
            elapsed_ns=1000,
            expected_tool=False,
            input_tokens=10,
            eval_count=5,
        )
        journal.record_dispatch_validation(
            scope_kind="session",
            scope_id=sid,
            model_call_id="mc1",
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=False,
            linked_event_id=fin.event_id,
        )
        msg_id, _ = journal.record_message(sid, speaker="assistant", text="Готово.", role="orchestrator")
        journal.record_feedback(sid, command_id="fb-1", message_id=msg_id, rating="up")
        journal.close_session(sid, reason="answer_limit")
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_step0_protected_install_aborts_409_zero_ssh(tmp_path: Path) -> None:
    """S-P2-T09: when real Stackhand (:8000) is in protected_install=True, Step-0 aborts 409 with 0 SSH."""
    installer = _GatedInstaller()
    add_graph = build_scripted_add_graph(
        AddScriptConfig(
            server_name="Новый Хост",
            short_desc="Тестовый сервер для проверки защищённой фазы",
            full_desc="Полное описание тестового сервера.",
            tags=("host",),
            tags_short_desc={"host": "Linux хост"},
            tags_full_desc={"host": "Ubuntu 22.04 тестовый хост."},
        )
    )
    stackhand_app = create_app(
        env="eval",
        runner=LangGraphSessionRunner(add_graph=add_graph),
        installer=installer,
    )
    sh_transport = httpx.ASGITransport(app=stackhand_app)

    async with httpx.AsyncClient(transport=sh_transport, base_url="http://127.0.0.1:8000") as sh_client:
        # Drive real add-server session into protected installation phase.
        pre = await sh_client.post(
            "/servers/preflight",
            json={
                "conn-ip": "198.51.100.77",
                "conn-user": "eval-seed",
                "conn-ssh-key": _CANARY_PEM,
                "description": "Тестовый сервер",
            },
        )
        assert pre.status_code == 200
        admission_id = pre.json()["admission_id"]

        created = await sh_client.post(
            "/sessions",
            json={"mode": "add", "command_id": "cmd-add-1", "admission_id": admission_id},
        )
        assert created.status_code == 200
        sid = created.json()["session_id"]

        # Wait for confirmation card wait, then confirm -> enters protected install!
        card_wait_id: str | None = None
        for _ in range(50):
            snap = (await sh_client.get(f"/sessions/{sid}")).json()
            if snap["pending"] is not None and snap["pending"]["kind"] == "card":
                card_wait_id = snap["pending"]["id"]
                break
            await asyncio.sleep(0.02)
        assert card_wait_id is not None

        confirm = await sh_client.post(
            f"/sessions/{sid}/input",
            json={"command_id": "cmd-confirm-1", "input": {"kind": "confirm", "wait_id": card_wait_id}},
        )
        assert confirm.status_code == 200
        await asyncio.wait_for(installer.entered.wait(), timeout=3.0)

        # Verify real /internal/sandbox/status reports protected_install=True!
        st = (await sh_client.get("/internal/sandbox/status")).json()
        assert st["protected_install"] is True

        # Now run Sandbox POST /api/apply against this live protected Stackhand app!
        ssh_runner = _TrackingSSHRunner()
        backend = LiveApplyBackend(
            stackhand_url="http://127.0.0.1:8000",
            evalbot_key_path=_write_canary_key(tmp_path),
            runner=ssh_runner,
            http_client=sh_client,
        )
        sandbox_app = create_sandbox_app(backend=backend)
        sb_transport = httpx.ASGITransport(app=sandbox_app)
        async with httpx.AsyncClient(transport=sb_transport, base_url="http://sandbox.test") as sb_client:
            resp = await sb_client.post("/api/apply", json=build_stand_defaults("M").model_dump(mode="json"))
            assert resp.status_code == 409
            assert resp.json()["code"] == "apply_conflict"
        assert len(ssh_runner.calls) == 0  # Strictly 0 SSH calls!

        # Clean up gated install task cleanly.
        installer.release.set()
        for _ in range(50):
            st_after = (await sh_client.get("/internal/sandbox/status")).json()
            if not st_after["protected_install"]:
                break
            await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_step0_stops_active_session_before_ssh(tmp_path: Path) -> None:
    """S-P2-T09: active non-protected work session is stopped via POST /sessions/{id}/input BEFORE SSH."""
    stackhand_app = create_app(
        env="eval",
        runner=LangGraphSessionRunner(work_graph=build_scripted_work_graph(())),
    )
    sh_transport = httpx.ASGITransport(app=stackhand_app)
    event_order: list[str] = []

    class _OrderLoggingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path.endswith("/input"):
                event_order.append("stop_session")
            elif request.method == "POST" and request.url.path == "/internal/sandbox/reset":
                event_order.append("reset")
            return await sh_transport.handle_async_request(request)

    wrapped = _OrderLoggingTransport()
    async with httpx.AsyncClient(transport=wrapped, base_url="http://127.0.0.1:8000") as sh_client:
        created = await sh_client.post("/sessions", json={"mode": "work", "command_id": "cmd-w-1"})
        assert created.status_code == 200
        sid = created.json()["session_id"]

        st_before = (await sh_client.get("/internal/sandbox/status")).json()
        assert st_before["active_session_id"] == sid
        assert st_before["protected_install"] is False

        ssh_runner = _TrackingSSHRunner(event_log=event_order)
        backend = LiveApplyBackend(
            stackhand_url="http://127.0.0.1:8000",
            evalbot_key_path=_write_canary_key(tmp_path),
            runner=ssh_runner,
            http_client=sh_client,
        )
        events: list[ApplyStepEvent] = []

        async def _emit(ev: ApplyStepEvent) -> None:
            events.append(ev)

        res = await backend.apply(build_stand_defaults("M"), job_id="job-stop-test", emit=_emit)
        assert res.succeeded is True
        assert len(ssh_runner.calls) == 4
        # Verify stop_session strictly preceded every SSH call, and reset ran after all SSH calls!
        assert event_order[0] == "stop_session"
        first_ssh_idx = next(i for i, item in enumerate(event_order) if item.startswith("ssh:"))
        reset_idx = event_order.index("reset")
        assert 0 < first_ssh_idx < reset_idx


@pytest.mark.asyncio
async def test_step0_stop_race_protected_phase_vs_session_closed(tmp_path: Path) -> None:
    """S-P2-T09: race on stop -> 409 protected_phase aborts (0 SSH); 409 session_closed proceeds cleanly."""
    key_path = _write_canary_key(tmp_path)

    # Case A: 409 protected_phase during stop -> abort with ApplyConflictError & 0 SSH!
    def _handler_protected(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/sandbox/status":
            return httpx.Response(
                200,
                json={"env": "eval", "active_session_id": "sess-race-1", "protected_install": False, "server_count": 1},
            )
        if request.url.path == "/sessions/sess-race-1/input":
            return httpx.Response(
                409,
                json={"code": "protected_phase", "message": "Остановка недоступна во время защищённой фазы."},
            )
        return httpx.Response(404)

    ssh_a = _TrackingSSHRunner()
    backend_a = LiveApplyBackend(
        stackhand_url="http://127.0.0.1:8000",
        evalbot_key_path=key_path,
        runner=ssh_a,
        transport=httpx.MockTransport(_handler_protected),
    )
    with pytest.raises(ApplyConflictError):
        await backend_a.apply(build_stand_defaults("M"), job_id="j-race-a", emit=lambda _e: asyncio.sleep(0))
    assert len(ssh_a.calls) == 0

    # Case B: 409 session_closed during stop -> safely proceed to SSH & reset!
    def _handler_closed(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/sandbox/status":
            return httpx.Response(
                200,
                json={"env": "eval", "active_session_id": "sess-race-2", "protected_install": False, "server_count": 1},
            )
        if request.url.path == "/sessions/sess-race-2/input":
            return httpx.Response(
                409,
                json={"code": "session_closed", "message": "Сессия уже завершена."},
            )
        if request.url.path == "/internal/sandbox/reset":
            return httpx.Response(
                200,
                json={"ok": True, "env": "eval", "cleared_tables": 6, "server_count": 4, "server_ids": ["s1", "s2", "s3", "s4"]},
            )
        return httpx.Response(404)

    ssh_b = _TrackingSSHRunner()
    backend_b = LiveApplyBackend(
        stackhand_url="http://127.0.0.1:8000",
        evalbot_key_path=key_path,
        runner=ssh_b,
        transport=httpx.MockTransport(_handler_closed),
    )
    res_b = await backend_b.apply(
        build_stand_defaults("M"),
        job_id="j-race-b",
        emit=lambda _e: asyncio.sleep(0),
    )
    assert res_b.succeeded is True
    assert len(ssh_b.calls) == 4


@pytest.mark.asyncio
async def test_step2_eval_reset_real_app_and_zero_secret_leaks(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """S-P2-T10: eval reset wipes old servers/sessions, seeds ONLY authorized=True with real PEM, 0 key leaks."""
    db_path = tmp_path / "eval_live.sqlite3"
    _populate_all_six_tables(db_path)
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        stackhand_app = create_app(env="eval", engine=engine)
        sh_transport = httpx.ASGITransport(app=stackhand_app)
        key_path = _write_canary_key(tmp_path)

        # Configure Stand M with 3 authorized servers + 1 unauthorized server (gw-01).
        desired = build_stand_defaults("M")
        for srv in desired.servers:
            if srv.host_name == "gw-01":
                srv.authorized_in_stackhand = False

        ssh_runner = _TrackingSSHRunner()
        async with httpx.AsyncClient(transport=sh_transport, base_url="http://127.0.0.1:8000") as sh_client:
            backend = LiveApplyBackend(
                stackhand_url="http://127.0.0.1:8000",
                evalbot_key_path=key_path,
                runner=ssh_runner,
                http_client=sh_client,
            )
            sandbox_app = create_sandbox_app(backend=backend)
            sb_transport = httpx.ASGITransport(app=sandbox_app)

            with caplog.at_level(logging.DEBUG):
                async with httpx.AsyncClient(transport=sb_transport, base_url="http://sandbox.test") as sb_client:
                    r_apply = await sb_client.post("/api/apply", json=desired.model_dump(mode="json"))
                    assert r_apply.status_code == 202
                    job_id = r_apply.json()["job_id"]
                    final_job = await sandbox_app.state.sandbox_services.job_manager.wait_for_job(job_id, timeout_s=5.0)
                    assert final_job.status == "completed"
                    assert final_job.applied_vps_count == 4
                    assert final_job.authorized_count == 3
                    assert final_job.unauthorized_count == 1

                    r_job = await sb_client.get(f"/api/jobs/{job_id}")
                    r_state = await sb_client.get("/api/state")
                    r_sse = await sb_client.get(f"/api/jobs/{job_id}/events")

            # Verify Stackhand forgot old server & old session and ONLY holds the 3 authorized servers!
            r_servers = await sh_client.get("/servers")
            assert r_servers.status_code == 200
            server_items = r_servers.json()
            assert {item["server_name"] for item in server_items} == {"web-01", "srv-1c", "acc-01"}

            r_sessions = await sh_client.get("/sessions")
            assert r_sessions.status_code == 200
            assert r_sessions.json()["sessions"] == []
            assert r_sessions.json()["active_session_id"] is None

            # Verify stored PEM in SQLite matches real evalbot_ed25519!
            repo = ServerRepository(engine)
            for item in server_items:
                creds = repo.get_transport_credentials(item["server_id"])
                assert creds.user == "evalbot"
                assert creds.get_ssh_key() == _CANARY_PEM

        # Zero secret leaks in any response, SSE frame, or logs!
        all_blobs = f"{r_apply.text}\n{r_job.text}\n{r_state.text}\n{r_sse.text}\n{r_servers.text}\n{caplog.text}"
        assert "BEGIN OPENSSH PRIVATE KEY" not in all_blobs
        assert _CANARY_KEY_BODY not in all_blobs
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_step2_client_mode_explicit_error_no_sqlite_fallback(tmp_path: Path) -> None:
    """S-P2-T10: live Stackhand --env client MUST fail explicitly with diagnostic & NEVER touch SQLite."""
    db_path = tmp_path / "client_protected.sqlite3"
    _populate_all_six_tables(db_path)
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        client_app = create_app(env="client", engine=engine)
        client_transport = httpx.ASGITransport(app=client_app)
        key_path = _write_canary_key(tmp_path)

        sync = StackhandSyncClient(
            stackhand_url="http://127.0.0.1:8000",
            stackhand_db=db_path,
            evalbot_key_path=key_path,
            transport=client_transport,
        )

        # Step-0 refuses live client mode before any SSH!
        with pytest.raises(StackhandClientModeError, match="--env eval"):
            await sync.quiesce_stackhand_before_apply()

        # Step-2 ALSO refuses live client mode and MUST NOT silently fall back to SQLite!
        desired = build_stand_defaults("M")
        with pytest.raises(StackhandClientModeError, match="--env eval"):
            await sync.sync_stackhand_servers(desired.servers, apply_started_at=datetime.now(UTC))

        # Verify POST /api/apply returns 409 stackhand_client_mode with 0 SSH calls!
        ssh_runner = _TrackingSSHRunner()
        backend = LiveApplyBackend(
            stackhand_url="http://127.0.0.1:8000",
            stackhand_db=db_path,
            evalbot_key_path=key_path,
            runner=ssh_runner,
            transport=client_transport,
        )
        sandbox_app = create_sandbox_app(backend=backend)
        sb_transport = httpx.ASGITransport(app=sandbox_app)
        async with httpx.AsyncClient(transport=sb_transport, base_url="http://sandbox.test") as sb_client:
            resp = await sb_client.post("/api/apply", json=desired.model_dump(mode="json"))
            assert resp.status_code == 409
            assert resp.json()["code"] == "stackhand_client_mode"
            assert "--env eval" in resp.json()["message"]
        assert len(ssh_runner.calls) == 0

        # Pre-existing client SQLite database MUST be 100% untouched!
        repo = ServerRepository(engine)
        existing = repo.list_servers_public()
        assert len(existing) == 1
        assert existing[0]["server_id"] == "srv-old-1"
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_step2_offline_sqlite_six_table_atomic_fallback(tmp_path: Path) -> None:
    """S-P2-T10: when :8000 is genuinely offline, Step-2 atomically wipes all 6 SQLite tables & seeds authorized."""
    db_path = tmp_path / "offline_stand.sqlite3"
    _populate_all_six_tables(db_path)
    key_path = _write_canary_key(tmp_path)

    def _offline_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"Connection refused: {request.url}")

    sync = StackhandSyncClient(
        stackhand_url="http://127.0.0.1:8000",
        stackhand_db=db_path,
        evalbot_key_path=key_path,
        transport=httpx.MockTransport(_offline_handler),
    )

    q = await sync.quiesce_stackhand_before_apply()
    assert q.mode == "offline"

    desired = build_stand_defaults("M")
    for srv in desired.servers:
        if srv.host_name in ("acc-01", "gw-01"):
            srv.authorized_in_stackhand = False

    outcome = await sync.sync_stackhand_servers(
        desired.servers,
        apply_started_at=datetime(2026, 12, 10, 14, 0, 0, tzinfo=UTC),
    )
    assert outcome.mode == "offline_sqlite"
    assert outcome.cleared_tables == 6
    assert outcome.server_count == 2
    assert len(outcome.server_ids) == 2

    # Inspect durable SQLite via an independent engine.
    check_engine = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        with open_independent_session(check_engine) as db:
            counts = {
                tbl: int(db.execute(text(f"SELECT COUNT(*) FROM {tbl}")).scalar_one())
                for tbl in _SIX_TABLES
            }
        assert counts["feedback_records"] == 0
        assert counts["model_dispatch_validations"] == 0
        assert counts["journal_events"] == 0
        assert counts["servers"] == 2
        assert counts["install_intents"] == 2
        assert counts["allocated_server_ids"] == 2

        repo = ServerRepository(check_engine)
        listed = repo.list_servers_public()
        assert {row["server_name"] for row in listed} == {"web-01", "srv-1c"}
        assert not repo.is_server_id_retired("srv-old-1")
        for row in listed:
            creds = repo.get_transport_credentials(row["server_id"])
            assert creds.get_ssh_key() == _CANARY_PEM
    finally:
        check_engine.dispose()

"""Phase U-P10 acceptance tests: Eval-only internal sandbox status & atomic reset endpoints.

Covers:
- INV-U10-01: `--env client` physically does NOT register `/internal/sandbox/status` or
  `/internal/sandbox/reset` (`404`), `GET /servers` returns `200`, and `frontend/openapi.json`
  stays 100% byte-identical in BOTH `client` and `eval` environments.
- INV-U10-02: `GET /internal/sandbox/status` reflects idle, active non-protected session,
  and active protected install (`protected_install=True`, matching `409 protected_phase`).
- INV-U10-03: `POST /internal/sandbox/reset` atomically wipes ALL 6 SQLite tables in FK-safe
  order inside a single `immediate_transaction` (never unlinking the WAL file), allows reusing
  previously retired `server_id`s in eval, seeds servers with shared or per-server `ssh_key`
  and UTC-normalized `inspected_at`, supports empty Stand `I` (`servers=[]`, no `ssh_key`),
  and makes seeded servers readable via `GET /servers`, `GET /servers/{id}`, and
  `ServerRepository.get_transport_credentials(...)`.
- INV-U10-04: Public-only reset across all 4 in-memory caches (`SessionManager`,
  `LangGraphSessionRunner` rebinding compiled graphs to a clean `InMemorySaver`,
  real `SystemToolkitInstaller.clear_runtime_state()`, real `SessionBudgetRegistry.clear()`).
- INV-U10-05: Protected install guard (`409 protected_phase`) touches 0 SQLite tables, 0 caches,
  and leaves the running installation undisturbed to finish and commit normally.
- INV-U10-06: Active non-protected session cancellation + clean SSE subscriber termination
  completing BEFORE SQLite wipe so zero stale rows are written post-wipe.
- INV-U10-07: Strict pre-validation (`422`) before any mutation AND full atomic SQLite rollback
  when a failure is injected mid-transaction during seeding.
- INV-U10-08: Secret hygiene across `200`, `409`, `422` (top-level `ssh_key`, nested
  `servers[0].ssh_key`, sibling-field validation error, invalid JSON), `500`, SQLite journal,
  and JSON file logs (`hide_parameters=True`, zero PEM headers or raw key body lines).
- INV-U10-09: End-to-end production wiring via `create_production_app(env="eval", ...)` and
  `create_production_app(env="client", ...)`.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

import stackhand.app as app_pkg
from stackhand.agents.runtime import SessionBudgetRegistry
from stackhand.app.api import AppServices, ResettableBudgetRegistry, create_app
from stackhand.app.config import (
    build_client_config,
    build_stand_config,
    close_logger_handlers,
    configure_json_file_logger,
)
from stackhand.app.db import (
    create_schema,
    create_sqlite_engine,
    open_independent_session,
)
from stackhand.app.graph_adapter import (
    AddScriptConfig,
    InstallReceipt,
    LangGraphSessionRunner,
    WorkScriptStep,
    build_scripted_add_graph,
    build_scripted_work_graph,
)
from stackhand.app.install import RightsRecheckResult
from stackhand.app.journal import (
    JournalEventRow,
    JournalStore,
)
from stackhand.app.production import create_production_app
from stackhand.app.schemas import (
    SandboxResetRequest,
    SandboxResetResponse,
    SandboxResetServerInput,
    SandboxStatusResponse,
)
from stackhand.app.servers import (
    InstallIntent,
    ServerRepository,
    ServerRow,
    TransportCredentials,
)
from stackhand.app.sessions import SessionManager
from stackhand.handles.lifecycle import SystemToolkitInstaller, ToolkitCatalogRegistry
from stackhand.handles.profiles import ToolkitManifest
from stackhand.handles.ssh import Connection, DirEntry

_REPO_ROOT = Path(__file__).resolve().parents[2]
_OPENAPI_PATH = _REPO_ROOT / "frontend" / "openapi.json"

_TOP_BODY_1 = "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW"
_TOP_BODY_2 = "QyNTUxOQAAACBTopLevelCanaryLineTwo9876543210ABCDEFGHijklmnop"
_TOP_BODY_3 = "AAAAC3NzaC1lZDI1NTE5AAAAITopLevelCanaryLineThree1234567890XYZ"
_TOP_SSH_KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    f"{_TOP_BODY_1}\n"
    f"{_TOP_BODY_2}\n"
    f"{_TOP_BODY_3}\n"
    "-----END OPENSSH PRIVATE KEY-----"
)

_OVR_BODY_1 = "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW"
_OVR_BODY_2 = "QyNTUxOQAAACBOverrideCanaryLineTwo555556666677777ABCDEFGHijk"
_OVR_BODY_3 = "AAAAC3NzaC1lZDI1NTE5AAAAIOverrideCanaryLineThree4444433333XYZ"
_OVERRIDE_SSH_KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    f"{_OVR_BODY_1}\n"
    f"{_OVR_BODY_2}\n"
    f"{_OVR_BODY_3}\n"
    "-----END OPENSSH PRIVATE KEY-----"
)

_ALL_CANARY_FRAGMENTS: tuple[str, ...] = (
    "BEGIN OPENSSH PRIVATE KEY",
    "END OPENSSH PRIVATE KEY",
    _TOP_BODY_1,
    _TOP_BODY_2,
    _TOP_BODY_3,
    _OVR_BODY_2,
    _OVR_BODY_3,
)

_ALL_SIX_TABLES: tuple[str, ...] = (
    "feedback_records",
    "model_dispatch_validations",
    "journal_events",
    "servers",
    "install_intents",
    "allocated_server_ids",
)


def _assert_no_secret_fragments(blob: str) -> None:
    for frag in _ALL_CANARY_FRAGMENTS:
        assert frag not in blob, f"Secret fragment leaked: {frag!r}"


def _table_counts(engine: Engine) -> dict[str, int]:
    with open_independent_session(engine) as db:
        return {
            table: int(db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in _ALL_SIX_TABLES
        }


def _valid_server_payload(
    *,
    server_id: str | None = "srv-web-01",
    server_name: str = "Веб Портал",
    ip: str = "192.0.2.10",
    ssh_user: str = "evalbot",
    ssh_key: str | None = None,
    short_desc: str = "Фронтенд сервер с nginx и базовым мониторингом хоста",
    full_desc: str = "Полное описание веб-сервера на Ubuntu Linux с установленным nginx.",
    tags: list[str] | None = None,
    tags_short_desc: dict[str, str] | None = None,
    tags_full_desc: dict[str, str] | None = None,
    manifest_version: str = "1",
    operation_id: str | None = None,
    inspected_at: str | None = None,
) -> dict[str, Any]:
    resolved_tags = tags if tags is not None else ["host", "web"]
    resolved_short = (
        tags_short_desc
        if tags_short_desc is not None
        else {"host": "Базовый мониторинг Linux", "web": "Веб-сервер nginx"}
    )
    resolved_full = (
        tags_full_desc
        if tags_full_desc is not None
        else {
            "host": "Ubuntu 24.04 x86_64, systemd, CPU/RAM/диски.",
            "web": "nginx обслуживает HTTPS трафик на 80/443.",
        }
    )
    payload: dict[str, Any] = {
        "server_name": server_name,
        "ip": ip,
        "ssh_user": ssh_user,
        "short_desc": short_desc,
        "full_desc": full_desc,
        "tags": resolved_tags,
        "tags_short_desc": resolved_short,
        "tags_full_desc": resolved_full,
        "manifest_version": manifest_version,
    }
    if server_id is not None:
        payload["server_id"] = server_id
    if ssh_key is not None:
        payload["ssh_key"] = ssh_key
    if operation_id is not None:
        payload["operation_id"] = operation_id
    if inspected_at is not None:
        payload["inspected_at"] = inspected_at
    return payload


def _seed_all_six_tables(engine: Engine, repo: ServerRepository, journal: JournalStore) -> dict[str, str]:
    """Populate ALL 6 SQLite tables with realistic rows including a retired server_id."""
    # 1. Active server
    active_intent = repo.create_install_intent(
        operation_id="op-pre-active",
        session_id="sess-pre-add-1",
        card_revision=1,
        manifest_version="1",
        conn_ip="192.0.2.50",
        conn_user="ops",
        ssh_key=_TOP_SSH_KEY,
        server_name="Старый Сервер",
        short_desc="Действующий сервер до сброса",
        full_desc="Подробное описание сервера до сброса.",
        tags=["host"],
        tags_short_desc={"host": "Linux-хост"},
        tags_full_desc={"host": "Полное описание хоста."},
        inspected_on=date(2026, 12, 1),
        server_id="srv-pre-active",
    )
    repo.commit_server_from_intent(active_intent.operation_id, active_intent.server_id, ready_verified=True)

    # 2. Retired (deleted) server_id in allocated_server_ids
    retired_intent = repo.create_install_intent(
        operation_id="op-pre-retired",
        session_id="sess-pre-add-2",
        card_revision=1,
        manifest_version="1",
        conn_ip="192.0.2.51",
        conn_user="ops",
        ssh_key=_TOP_SSH_KEY,
        server_name="Удалённый Сервер",
        short_desc="Сервер, удалённый до сброса",
        full_desc="Подробное описание удалённого сервера.",
        tags=["host"],
        tags_short_desc={"host": "Linux-хост"},
        tags_full_desc={"host": "Полное описание удалённого хоста."},
        inspected_on=date(2026, 12, 1),
        server_id="srv-retired-web",
    )
    repo.commit_server_from_intent(retired_intent.operation_id, retired_intent.server_id, ready_verified=True)
    repo.delete_server("srv-retired-web")
    assert repo.is_server_id_retired("srv-retired-web")

    # 3. Journal events + model_dispatch_validations + feedback_records
    sid = "sess-pre-work-1"
    journal.open_session(sid, mode="work")
    journal.record_model_started(
        sid,
        role="orchestrator",
        turn_id="turn-pre-1",
        model_call_id="mc-pre-1",
        attempt_no=1,
        model_input={"messages": [{"role": "user", "content": "status"}]},
        sent_http_json={"model": "stackhand-qwen38-27b:q8"},
        input_tokens=100,
    )
    fin_pos = journal.record_model_finished(
        sid,
        role="orchestrator",
        turn_id="turn-pre-1",
        model_call_id="mc-pre-1",
        attempt_no=1,
        status="ok",
        elapsed_ns=120_000_000,
        expected_tool=True,
        input_tokens=100,
        eval_count=20,
    )
    journal.record_dispatch_validation(
        scope_kind="session",
        scope_id=sid,
        model_call_id="mc-pre-1",
        format_valid=True,
        fmt_json=True,
        fmt_schema=True,
        executed=True,
        linked_event_id=fin_pos.event_id,
    )
    msg_id, _ = journal.record_message(
        sid,
        speaker="assistant",
        text="Диагностика завершена успешно.",
        role="orchestrator",
    )
    journal.record_feedback(
        sid,
        command_id="fb-pre-1",
        message_id=msg_id,
        rating="up",
        comment="Отличный ответ",
    )
    journal.close_session(sid, reason="answer_limit")

    counts = _table_counts(engine)
    for table, cnt in counts.items():
        assert cnt >= 1, f"Expected pre-reset table {table} to be populated, got {cnt}"
    return {"active_server_id": "srv-pre-active", "retired_server_id": "srv-retired-web", "session_id": sid}


# ---------------------------------------------------------------------------
# Deterministic Zero-SSH Helpers for Driving REAL SystemToolkitInstaller
# ---------------------------------------------------------------------------


class _AllowRightsRechecker:
    async def recheck(
        self,
        credentials: TransportCredentials,
        tags: Sequence[str],
    ) -> RightsRecheckResult:
        _ = (credentials, tags)
        return RightsRecheckResult(ok=True, detail="ok")


def _jsonl_line(obj: Mapping[str, Any]) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _build_host_ready_files(manifest: ToolkitManifest) -> dict[str, bytes]:
    v = manifest.toolkit_version
    ts_s = int(datetime.now(UTC).timestamp())
    log_dir = manifest.log_dir.rstrip("/")
    out: dict[str, bytes] = {}
    if "cpu" in manifest.active_sources:
        out[f"{log_dir}/cpu.jsonl"] = _jsonl_line(
            {
                "name": "cpu",
                "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": v},
                "fields": {"usage_active": 15.0, "usage_idle": 85.0, "usage_user": 10.0, "usage_system": 5.0},
                "timestamp": ts_s,
            }
        )
    if "mem" in manifest.active_sources:
        out[f"{log_dir}/mem.jsonl"] = _jsonl_line(
            {
                "name": "mem",
                "tags": {"kind": "metric", "src": "mem", "v": v},
                "fields": {
                    "total": 8_589_934_592,
                    "used": 2_147_483_648,
                    "available": 6_442_450_944,
                    "free": 4_294_967_296,
                    "used_percent": 25.0,
                    "available_percent": 75.0,
                },
                "timestamp": ts_s,
            }
        )
    if "diskio" in manifest.active_sources:
        out[f"{log_dir}/diskio.jsonl"] = _jsonl_line(
            {
                "name": "diskio",
                "tags": {"name": "vda", "kind": "metric", "src": "diskio", "v": v},
                "fields": {"io_time": 100, "weighted_io_time": 100, "read_bytes": 4096, "write_bytes": 4096, "reads": 1, "writes": 1},
                "timestamp": ts_s,
            }
        )
    if "process" in manifest.active_sources:
        out[f"{log_dir}/process.jsonl"] = _jsonl_line(
            {
                "name": "procstat",
                "tags": {"process_name": "systemd", "kind": "metric", "src": "process", "v": v},
                "fields": {"pid": 1, "created_at": ts_s - 3600, "cpu_usage": 0.5, "memory_rss": 16_000_000, "disk_read_bytes": 0, "disk_write_bytes": 0},
                "timestamp": ts_s,
            }
        )
    if "volumes" in manifest.active_sources:
        out[f"{log_dir}/volumes.jsonl"] = _jsonl_line(
            {
                "name": "disk",
                "tags": {"device": "vda1", "path": "/", "kind": "metric", "src": "volumes", "v": v},
                "fields": {"total": 100_000_000_000, "used": 40_000_000_000, "free": 60_000_000_000, "used_percent": 40.0},
                "timestamp": ts_s,
            }
        )
    if "dirs" in manifest.active_sources:
        out[f"{log_dir}/dirs.jsonl"] = _jsonl_line(
            {
                "name": "dirs",
                "tags": {"dir": "/var/log", "path": "/var/log", "kind": "metric", "src": "dirs", "v": v},
                "fields": {"count": 5, "incomplete": False, "size_bytes": 1_048_576},
                "timestamp": ts_s,
            }
        )
    if "jobs" in manifest.active_sources:
        out[f"{log_dir}/jobs.jsonl"] = _jsonl_line(
            {
                "name": "jobs",
                "tags": {"kind": "snapshot", "src": "jobs", "v": v},
                "fields": {"jobs_count": 0, "jobs_json": "[]", "snapshot_complete": True},
                "timestamp": ts_s,
            }
        )
    for ev_src in ("services", "auth", "log_errors", "job_runs"):
        if ev_src in manifest.active_sources:
            out[f"{log_dir}/{ev_src}.jsonl"] = _jsonl_line(
                {
                    "name": "coverage",
                    "tags": {"kind": "event", "src": ev_src, "v": v},
                    "fields": {
                        "record_class": "coverage",
                        "state": "open",
                        "from": ts_s,
                        "through": ts_s,
                        "position": f"journald:cur-{ts_s}",
                    },
                    "timestamp": ts_s,
                }
            )
    return out


class _InMemoryInstallerExecutor:
    """In-process PrivilegedScriptExecutor populating valid Telegraf ready files for SystemToolkitInstaller."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = files

    async def run(
        self,
        connection: Connection,
        request: Mapping[str, Any],
        *,
        timeout_s: float,
    ) -> dict[str, Any]:
        _ = (connection, timeout_s)
        cmd = request.get("command")
        if cmd == "install":
            manifest = ToolkitManifest.from_dict(request["manifest"])
            now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            self._files.update(_build_host_ready_files(manifest))
            return {
                "outcome": "started",
                "applied": ["write_manifest", "write_config", "start_service"],
                "residual": [],
                "pre_install_boundaries": {},
                "boundary_captured_at": now_iso,
                "telegraf_version": manifest.telegraf_version,
            }
        return {"ok": True, "outcome": "ready", "applied": ["apply_steady_config"], "residual": []}


class _InMemorySftpSession:
    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = files

    async def list_dir(self, path: str) -> list[DirEntry]:
        prefix = path.rstrip("/") + "/"
        now_dt = datetime.now(UTC)
        entries: list[DirEntry] = []
        for full, data in sorted(self._files.items()):
            if full.startswith(prefix):
                rest = full[len(prefix) :]
                if "/" not in rest:
                    entries.append(
                        DirEntry(
                            name=rest,
                            path=full,
                            kind="file",
                            size_bytes=len(data),
                            mtime=now_dt,
                            mode=0o644,
                        )
                    )
        return entries

    async def read_file(self, path: str) -> bytes:
        return self._files[path]


class _InMemorySftpReader:
    """Minimal HostReader subset used by SystemToolkitInstaller SFTP readiness polling."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = files

    @asynccontextmanager
    async def open_session(self, *, timeout_s: float = 30.0) -> AsyncIterator[_InMemorySftpSession]:
        _ = timeout_s
        yield _InMemorySftpSession(self._files)


def _build_local_real_system_installer() -> SystemToolkitInstaller:
    """Build a real H-P6 ``SystemToolkitInstaller`` backed by zero-SSH in-memory hooks."""
    files: dict[str, bytes] = {}
    executor = _InMemoryInstallerExecutor(files)
    return SystemToolkitInstaller(
        catalog=ToolkitCatalogRegistry(active_version="1"),
        rights_rechecker=_AllowRightsRechecker(),
        connection_resolver=lambda creds: Connection(
            host=creds.ip,
            user=creds.user,
            private_key=creds.get_ssh_key(),
            known_hosts="/dev/null",
            port=22,
        ),
        script_executor=executor,
        reader_factory=lambda _conn, _retry: _InMemorySftpReader(files),  # type: ignore[arg-type,return-value]
        poll_interval_s=0.0,
        retry_delay_s=0.0,
    )


class _BlockingToolkitInstaller:
    """ToolkitInstaller pausing inside `install()` behind an asyncio.Event barrier."""

    def __init__(self, *, entered: asyncio.Event, release: asyncio.Event) -> None:
        self._entered = entered
        self._release = release
        self.clear_calls = 0

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self._entered.set()
        await self._release.wait()
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            records=(
                {
                    "profile": "host",
                    "src": "cpu",
                    "kind": "periodic",
                    "v": intent.manifest_version,
                    "observed": intent.created_at,
                    "new_write": True,
                },
            ),
            applied=("write_config", "start_service", "verify_ready"),
            residual=(),
        )

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        _ = (intent, credentials)
        return ("cleaned", ())

    def clear_runtime_state(self) -> None:
        self.clear_calls += 1


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


async def test_u10_client_mode_does_not_register_internal_routes_and_zero_openapi_drift(
    tmp_path: Path,
) -> None:
    """INV-U10-01: `--env client` physically omits internal sandbox routes (404) & zero OpenAPI drift."""
    assert app_pkg.SandboxStatusResponse is SandboxStatusResponse
    assert app_pkg.SandboxResetRequest is SandboxResetRequest
    assert app_pkg.SandboxResetServerInput is SandboxResetServerInput
    assert app_pkg.SandboxResetResponse is SandboxResetResponse
    assert app_pkg.ResettableBudgetRegistry is ResettableBudgetRegistry

    db_path = tmp_path / "client_u10.sqlite"
    client_cfg = build_client_config(db_url=f"sqlite:///{db_path}")
    client_app = create_app(config=client_cfg)

    route_paths = {getattr(route, "path", None) for route in client_app.routes}
    assert "/internal/sandbox/status" not in route_paths
    assert "/internal/sandbox/reset" not in route_paths

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=client_app),
        base_url="http://testserver",
    ) as client:
        res_servers = await client.get("/servers")
        assert res_servers.status_code == 200
        assert res_servers.json() == []

        res_status = await client.get("/internal/sandbox/status")
        assert res_status.status_code == 404

        res_reset = await client.post("/internal/sandbox/reset", json={"servers": []})
        assert res_reset.status_code == 404

    await client_app.state.services.session_manager.shutdown()
    client_app.state.services.engine.dispose()

    # Also verify `create_app(env="client")` and `create_app(env="eval")` BOTH have ZERO OpenAPI drift!
    committed_openapi = json.loads(_OPENAPI_PATH.read_text(encoding="utf-8"))
    app_client_default = create_app(env="client")
    app_eval_default = create_app(env="eval")
    try:
        assert app_client_default.openapi() == committed_openapi
        assert app_eval_default.openapi() == committed_openapi
        assert "/internal/sandbox/status" not in app_eval_default.openapi()["paths"]
        assert "/internal/sandbox/reset" not in app_eval_default.openapi()["paths"]
        assert "SandboxResetRequest" not in app_eval_default.openapi()["components"]["schemas"]
        assert "SandboxStatusResponse" not in app_eval_default.openapi()["components"]["schemas"]
    finally:
        await app_client_default.state.services.session_manager.shutdown()
        await app_eval_default.state.services.session_manager.shutdown()
        app_client_default.state.services.engine.dispose()
        app_eval_default.state.services.engine.dispose()


async def test_u10_sandbox_status_reflects_idle_active_and_protected_install(tmp_path: Path) -> None:
    """INV-U10-02: `GET /internal/sandbox/status` accurately tracks idle, active, and protected_install."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'status_u10.sqlite'}")
    create_schema(engine)

    entered_install = asyncio.Event()
    release_install = asyncio.Event()
    blocking_installer = _BlockingToolkitInstaller(entered=entered_install, release=release_install)
    runner = LangGraphSessionRunner(
        add_graph=build_scripted_add_graph(
            AddScriptConfig(server_name="Статус Хост", manifest_version="1")
        ),
    )

    app = create_app(
        engine=engine,
        env="eval",
        runner=runner,
        installer=blocking_installer,
    )
    services: AppServices = app.state.services

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1. Idle state (0 servers, no active session)
            r0 = await client.get("/internal/sandbox/status")
            assert r0.status_code == 200
            assert r0.headers["cache-control"] == "no-store"
            assert r0.json() == {
                "env": "eval",
                "active_session_id": None,
                "protected_install": False,
                "server_count": 0,
            }

            # 2. Active non-protected work session
            r_work = await client.post(
                "/sessions",
                json={"mode": "work", "command_id": "cmd-status-work-1"},
            )
            assert r_work.status_code == 200
            work_sid = r_work.json()["session_id"]

            r1 = await client.get("/internal/sandbox/status")
            assert r1.status_code == 200
            assert r1.json() == {
                "env": "eval",
                "active_session_id": work_sid,
                "protected_install": False,
                "server_count": 0,
            }

            # 3. Replace with add session -> wait for confirmation card (still NOT protected)
            r_pre = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "192.0.2.77",
                    "conn-user": "evalbot",
                    "conn-ssh-key": _TOP_SSH_KEY,
                    "description": "Статус тест сервер",
                },
            )
            assert r_pre.status_code == 200
            adm_id = r_pre.json()["admission_id"]

            r_add = await client.post(
                "/sessions",
                json={
                    "mode": "add",
                    "command_id": "cmd-status-add-1",
                    "admission_id": adm_id,
                    "replace_session_id": work_sid,
                },
            )
            assert r_add.status_code == 200
            add_sid = r_add.json()["session_id"]
            await services.session_manager.wait_for_background_step(add_sid)

            snap_card = (await client.get(f"/sessions/{add_sid}")).json()
            assert snap_card["pending"]["kind"] == "card"
            card_wait_id = snap_card["pending"]["id"]

            r2 = await client.get("/internal/sandbox/status")
            assert r2.status_code == 200
            assert r2.json() == {
                "env": "eval",
                "active_session_id": add_sid,
                "protected_install": False,
                "server_count": 0,
            }

            # 4. Confirm card -> enters protected install phase (`can_stop == False`)
            r_confirm = await client.post(
                f"/sessions/{add_sid}/input",
                json={
                    "command_id": "cmd-status-confirm-1",
                    "input": {"kind": "confirm", "wait_id": card_wait_id},
                },
            )
            assert r_confirm.status_code == 200
            await asyncio.wait_for(entered_install.wait(), timeout=3.0)

            r3 = await client.get("/internal/sandbox/status")
            assert r3.status_code == 200
            assert r3.json() == {
                "env": "eval",
                "active_session_id": add_sid,
                "protected_install": True,
                "server_count": 0,
            }

            # Exact condition parity with POST /sessions/{sid}/input stop -> 409 protected_phase
            r_stop = await client.post(
                f"/sessions/{add_sid}/input",
                json={"command_id": "cmd-status-stop-1", "input": {"kind": "stop"}},
            )
            assert r_stop.status_code == 409
            assert r_stop.json()["code"] == "protected_phase"

            # 5. Release installer -> finishes and commits server; status returns idle with server_count=1
            release_install.set()
            await services.session_manager.wait_for_background_step(add_sid)

            r4 = await client.get("/internal/sandbox/status")
            assert r4.status_code == 200
            assert r4.json() == {
                "env": "eval",
                "active_session_id": None,
                "protected_install": False,
                "server_count": 1,
            }
    finally:
        release_install.set()
        await services.session_manager.shutdown()
        engine.dispose()


async def test_u10_reset_wipes_all_six_tables_clears_all_four_caches_and_seeds_servers(
    tmp_path: Path,
) -> None:
    """INV-U10-03 & INV-U10-04: Atomic 6-table wipe (same WAL file), 4 public cache resets, full seeding."""
    db_file = tmp_path / "reset_full_u10.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval")

    # Populate ALL 6 SQLite tables before reset
    seeded_meta = _seed_all_six_tables(engine, repo, journal)
    inode_before = os.stat(db_file).st_ino

    # Populate ALL 4 in-memory components via PUBLIC APIs only
    runner = LangGraphSessionRunner()
    old_checkpointer = runner.checkpointer
    installer = _build_local_real_system_installer()
    budget_registry = SessionBudgetRegistry()

    # Populate real SystemToolkitInstaller via a real `install()` call
    pre_intent = repo.get_install_intent("op-pre-active")
    pre_creds = repo.get_transport_credentials(seeded_meta["active_server_id"])
    install_receipt = await installer.install(intent=pre_intent, credentials=pre_creds)
    assert install_receipt.outcome == "ready"
    assert installer.total_install_starts == 1
    assert installer.get_instance_metadata(pre_intent.server_id) is not None
    assert installer.get_operation_metadata(pre_intent.operation_id, pre_intent.server_id) is not None
    # Verify cached receipt prevents a second install start before reset
    install_receipt_2 = await installer.install(intent=pre_intent, credentials=pre_creds)
    assert install_receipt_2 == install_receipt
    assert installer.total_install_starts == 1

    # Populate real SessionBudgetRegistry via public API
    old_budget = budget_registry.get_or_create("sess-old-budget", "work", initial_used=17)
    assert old_budget.used == 17
    assert len(budget_registry.all_budgets()) == 1

    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=runner,
        toolkit_installer=installer,
        budget_registry=budget_registry,
        env="eval",
    )
    services: AppServices = app.state.services

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Populate SessionManager + LangGraphSessionRunner via a live work session + admission
            r_pre = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "192.0.2.88",
                    "conn-user": "evalbot",
                    "conn-ssh-key": _TOP_SSH_KEY,
                    "description": "Pending admission before reset",
                },
            )
            assert r_pre.status_code == 200
            old_admission_id = r_pre.json()["admission_id"]
            assert await services.session_manager.is_admission_available(old_admission_id)

            r_sess = await client.post(
                "/sessions",
                json={"mode": "work", "command_id": "cmd-reusable-after-reset"},
            )
            assert r_sess.status_code == 200
            old_sid = r_sess.json()["session_id"]

            snap_init = (await client.get(f"/sessions/{old_sid}")).json()
            r_prompt = await client.post(
                f"/sessions/{old_sid}/input",
                json={
                    "command_id": "cmd-old-prompt",
                    "input": {
                        "kind": "prompt",
                        "wait_id": snap_init["pending"]["id"],
                        "text": "Проверь нагрузку серверов",
                    },
                },
            )
            assert r_prompt.status_code == 200
            await services.session_manager.wait_for_background_step(old_sid)
            assert runner.get_thread_stats(old_sid).starts == 1

            # Execute POST /internal/sandbox/reset:
            # - Server 1: shared top-level ssh_key, REUSES previously retired `srv-retired-web`,
            #   explicit operation_id, manifest_version="2", non-UTC inspected_at (-03:00 -> UTC next day!)
            # - Server 2: per-server override ssh_key, non-canonical IPv6 -> canonicalized, default ssh_user
            reset_payload = {
                "ssh_key": _TOP_SSH_KEY,
                "servers": [
                    _valid_server_payload(
                        server_id="srv-retired-web",
                        server_name="Веб Один",
                        ip="192.0.2.10",
                        ssh_user="evalbot",
                        manifest_version="2",
                        operation_id="op-seed-web-01",
                        inspected_at="2026-12-09T23:30:00-03:00",
                    ),
                    _valid_server_payload(
                        server_id=None,
                        server_name="База Данных",
                        ip="2001:0db8:0000:0000::0002",
                        ssh_key=_OVERRIDE_SSH_KEY,
                        short_desc="Узел баз данных с базовым мониторингом",
                        full_desc="Полное описание узла баз данных на Linux.",
                        tags=["host", "unsupported:db"],
                        tags_short_desc={
                            "host": "Базовый мониторинг Linux",
                            "unsupported:db": "PostgreSQL не поддерживается",
                        },
                        tags_full_desc={
                            "host": "Ubuntu 24.04 x86_64, systemd.",
                            "unsupported:db": "PostgreSQL 16 на порту 5432.",
                        },
                    ),
                ],
            }
            res = await client.post("/internal/sandbox/reset", json=reset_payload)
            assert res.status_code == 200
            assert res.headers["cache-control"] == "no-store"
            body = res.json()
            assert body["ok"] is True
            assert body["env"] == "eval"
            assert body["cleared_tables"] == 8
            assert body["server_count"] == 2
            assert len(body["server_ids"]) == 2
            assert body["server_ids"][0] == "srv-retired-web"
            srv2_id = body["server_ids"][1]
            assert srv2_id.startswith("srv-")

            # Verify WAL SQLite file was NEVER unlinked or replaced!
            assert os.stat(db_file).st_ino == inode_before

            # Verify ALL 6 SQLite tables directly via an independent DB connection!
            counts_after = _table_counts(engine)
            assert counts_after == {
                "feedback_records": 0,
                "model_dispatch_validations": 0,
                "journal_events": 0,
                "servers": 2,
                "install_intents": 2,
                "allocated_server_ids": 2,
            }
            with open_independent_session(engine) as db:
                ev_count = int(db.execute(text("SELECT COUNT(*) FROM ev")).scalar_one())
                assert ev_count == 0
                retired_row = db.execute(
                    text("SELECT retired_at FROM allocated_server_ids WHERE server_id = 'srv-retired-web'")
                ).first()
                assert retired_row is not None
                assert retired_row[0] is None
                srv1_created_at = db.execute(
                    select(ServerRow.created_at, ServerRow.inspected_on).where(
                        ServerRow.server_id == "srv-retired-web"
                    )
                ).one()
                assert srv1_created_at.created_at == "2026-12-10T02:30:00.000000Z"
                assert srv1_created_at.inspected_on == date(2026, 12, 10)

            # Verify ALL 4 in-memory caches were cleared via public methods!
            # 1) SessionManager
            assert services.session_manager.active_session_id is None
            assert not await services.session_manager.is_admission_available(old_admission_id)
            assert (await client.get("/sessions")).json() == {
                "active_session_id": None,
                "sessions": [],
            }
            # 2) LangGraphSessionRunner (fresh InMemorySaver + cleared stats + recompiled apps)
            assert runner.checkpointer is not old_checkpointer
            assert runner.get_thread_stats(old_sid).starts == 0
            # 3) Real SystemToolkitInstaller.clear_runtime_state()
            assert installer.total_install_starts == 0
            assert installer.install_starts_for(pre_intent.operation_id, pre_intent.server_id) == 0
            assert installer.get_instance_metadata(pre_intent.server_id) is None
            assert installer.get_operation_metadata(pre_intent.operation_id, pre_intent.server_id) is None
            # Re-running install proves cached receipts were genuinely cleared!
            reinstall_receipt = await installer.install(intent=pre_intent, credentials=pre_creds)
            assert reinstall_receipt.outcome == "ready"
            assert installer.total_install_starts == 1
            # 4) Real SessionBudgetRegistry.clear()
            assert budget_registry.get("sess-old-budget") is None
            assert budget_registry.all_budgets() == {}

            # Verify seeded servers are readable via GET /servers, GET /servers/{id}, and transport creds!
            r_list = await client.get("/servers")
            assert r_list.status_code == 200
            listed = r_list.json()
            assert {item["server_id"] for item in listed} == {"srv-retired-web", srv2_id}

            r_det1 = await client.get("/servers/srv-retired-web")
            assert r_det1.status_code == 200
            assert r_det1.json() == {
                "server_name": "Веб Один",
                "ip": "192.0.2.10",
                "short_desc": "Фронтенд сервер с nginx и базовым мониторингом хоста",
                "tags": ["host", "web"],
                "tags_short_desc": {
                    "host": "Базовый мониторинг Linux",
                    "web": "Веб-сервер nginx",
                },
            }

            r_det2 = await client.get(f"/servers/{srv2_id}")
            assert r_det2.status_code == 200
            assert r_det2.json()["ip"] == "2001:db8::2"
            assert r_det2.json()["server_name"] == "База Данных"

            creds1 = repo.get_transport_credentials("srv-retired-web")
            assert creds1.ip == "192.0.2.10"
            assert creds1.user == "evalbot"
            assert creds1.operation_id == "op-seed-web-01"
            assert creds1.get_ssh_key() == _TOP_SSH_KEY

            creds2 = repo.get_transport_credentials(srv2_id)
            assert creds2.ip == "2001:db8::2"
            assert creds2.user == "evalbot"
            assert creds2.get_ssh_key() == _OVERRIDE_SSH_KEY

            meta1 = repo.get_server_lifecycle_meta("srv-retired-web")
            assert meta1.manifest_version == "2"
            assert meta1.operation_id == "op-seed-web-01"
            assert meta1.inspected_on == date(2026, 12, 10)

            # Old create command_id can now start a brand-new work session cleanly on the clean checkpointer!
            r_new_sess = await client.post(
                "/sessions",
                json={"mode": "work", "command_id": "cmd-reusable-after-reset"},
            )
            assert r_new_sess.status_code == 200
            new_sid = r_new_sess.json()["session_id"]
            assert new_sid != old_sid
    finally:
        await services.session_manager.shutdown()
        engine.dispose()


async def test_u10_reset_empty_stand_i_without_ssh_key_clears_all_tables_to_zero(
    tmp_path: Path,
) -> None:
    """INV-U10-03 (Stand I): `POST /internal/sandbox/reset` with `servers=[]` requires NO `ssh_key`."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'stand_i_u10.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval")
    _seed_all_six_tables(engine, repo, journal)

    app = create_app(engine=engine, server_repo=repo, journal=journal, env="eval")
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            res = await client.post("/internal/sandbox/reset", json={"servers": []})
            assert res.status_code == 200
            assert res.json() == {
                "ok": True,
                "env": "eval",
                "cleared_tables": 8,
                "server_count": 0,
                "server_ids": [],
            }
            assert _table_counts(engine) == {t: 0 for t in _ALL_SIX_TABLES}

            # Also verify empty `{}` payload works cleanly
            res_empty = await client.post("/internal/sandbox/reset", json={})
            assert res_empty.status_code == 200
            assert res_empty.json()["server_count"] == 0

            st = (await client.get("/internal/sandbox/status")).json()
            assert st == {
                "env": "eval",
                "active_session_id": None,
                "protected_install": False,
                "server_count": 0,
            }
    finally:
        await app.state.services.session_manager.shutdown()
        engine.dispose()


async def test_u10_runner_reset_rebinds_compiled_graphs_to_fresh_checkpointer(tmp_path: Path) -> None:
    """INV-U10-04: `LangGraphSessionRunner.reset_runtime_state()` rebinds compiled graphs to new InMemorySaver."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'runner_reset_u10.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval")
    runner = LangGraphSessionRunner()
    mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

    try:
        # Start a work session and run step 1 so checkpoint state is persisted in InMemorySaver
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            session_manager=mgr,
            env="eval",
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            r_sess = await client.post("/sessions", json={"mode": "work", "command_id": "cmd-r-1"})
            sid = r_sess.json()["session_id"]
            wait_id = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]
            await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "cmd-r-prompt-1",
                    "input": {"kind": "prompt", "wait_id": wait_id, "text": "Первый запрос"},
                },
            )
            await mgr.wait_for_background_step(sid)

            old_cp = runner.checkpointer
            assert old_cp.get_tuple({"configurable": {"thread_id": sid}}) is not None
            assert runner.get_thread_stats(sid).starts == 1

            # Reset via endpoint
            r_reset = await client.post("/internal/sandbox/reset", json={"servers": []})
            assert r_reset.status_code == 200

            new_cp = runner.checkpointer
            assert new_cp is not old_cp
            assert new_cp.get_tuple({"configurable": {"thread_id": sid}}) is None
            assert runner.get_thread_stats(sid).starts == 0

            # Start a brand-new session and confirm its checkpoints land in the NEW checkpointer (not old_cp!)
            r_sess2 = await client.post("/sessions", json={"mode": "work", "command_id": "cmd-r-2"})
            sid2 = r_sess2.json()["session_id"]
            wait_id2 = (await client.get(f"/sessions/{sid2}")).json()["pending"]["id"]
            await client.post(
                f"/sessions/{sid2}/input",
                json={
                    "command_id": "cmd-r-prompt-2",
                    "input": {"kind": "prompt", "wait_id": wait_id2, "text": "Второй запрос"},
                },
            )
            await mgr.wait_for_background_step(sid2)

            assert new_cp.get_tuple({"configurable": {"thread_id": sid2}}) is not None
            assert old_cp.get_tuple({"configurable": {"thread_id": sid2}}) is None
    finally:
        await mgr.shutdown()
        engine.dispose()


async def test_u10_protected_install_guard_returns_409_and_mutates_nothing(tmp_path: Path) -> None:
    """INV-U10-05: During `protected_install=True`, reset returns 409 and mutates 0 tables / 0 caches."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'protected_u10.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval")
    _seed_all_six_tables(engine, repo, journal)

    entered_install = asyncio.Event()
    release_install = asyncio.Event()
    blocking_installer = _BlockingToolkitInstaller(entered=entered_install, release=release_install)
    budget_registry = SessionBudgetRegistry()
    budget_registry.get_or_create("sess-guard-budget", "add", initial_used=11)
    runner = LangGraphSessionRunner(
        add_graph=build_scripted_add_graph(
            AddScriptConfig(server_name="Защищённый Хост", manifest_version="1")
        ),
    )

    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=runner,
        toolkit_installer=blocking_installer,
        budget_registry=budget_registry,
        env="eval",
    )
    services: AppServices = app.state.services

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            r_pre = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "192.0.2.99",
                    "conn-user": "evalbot",
                    "conn-ssh-key": _TOP_SSH_KEY,
                    "description": "Сервер в защищённой фазе",
                },
            )
            assert r_pre.status_code == 200
            adm_id = r_pre.json()["admission_id"]

            r_add = await client.post(
                "/sessions",
                json={"mode": "add", "command_id": "cmd-prot-add", "admission_id": adm_id},
            )
            assert r_add.status_code == 200
            add_sid = r_add.json()["session_id"]
            await services.session_manager.wait_for_background_step(add_sid)

            card_wait_id = (await client.get(f"/sessions/{add_sid}")).json()["pending"]["id"]
            r_confirm = await client.post(
                f"/sessions/{add_sid}/input",
                json={
                    "command_id": "cmd-prot-confirm",
                    "input": {"kind": "confirm", "wait_id": card_wait_id},
                },
            )
            assert r_confirm.status_code == 200
            await asyncio.wait_for(entered_install.wait(), timeout=3.0)

            counts_before = _table_counts(engine)
            cp_before = runner.checkpointer

            # Attempt reset during protected install -> MUST return 409 protected_phase!
            r_reset = await client.post(
                "/internal/sandbox/reset",
                json={
                    "ssh_key": _TOP_SSH_KEY,
                    "servers": [_valid_server_payload(server_id="srv-should-not-seed", ip="192.0.2.150")],
                },
            )
            assert r_reset.status_code == 409
            assert r_reset.json()["code"] == "protected_phase"
            _assert_no_secret_fragments(r_reset.text)

            # Verify ZERO mutations across SQLite and all 4 caches!
            assert _table_counts(engine) == counts_before
            assert services.session_manager.active_session_id == add_sid
            assert services.session_manager.is_protected_install is True
            assert runner.checkpointer is cp_before
            assert blocking_installer.clear_calls == 0
            assert budget_registry.get("sess-guard-budget") is not None

            # Verify the protected installation finishes and commits undisturbed!
            release_install.set()
            await services.session_manager.wait_for_background_step(add_sid)
            snap_done = (await client.get(f"/sessions/{add_sid}")).json()
            assert snap_done["closed"] == {"kind": "closed", "reason": "added"}
            servers = (await client.get("/servers")).json()
            assert any(s["ip"] == "192.0.2.99" for s in servers)
    finally:
        release_install.set()
        await services.session_manager.shutdown()
        engine.dispose()


async def test_u10_reset_cancels_active_non_protected_task_and_closes_sse_cleanly(
    tmp_path: Path,
) -> None:
    """INV-U10-06: Active non-protected task is cancelled and SSE queues terminate BEFORE DB wipe."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'cancel_sse_u10.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval")

    step_entered = asyncio.Event()
    step_barrier = asyncio.Event()
    runner = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            steps=[
                WorkScriptStep(
                    action="reply_wait_prompt",
                    status_text="Выполняю диагностику…",
                    text="Никогда не должно записаться после сброса.",
                    on_entered=step_entered,
                    wait_before_emit=step_barrier,
                )
            ]
        )
    )

    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=runner,
        env="eval",
        sse_keepalive_seconds=5.0,
    )
    services: AppServices = app.state.services

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            r_sess = await client.post("/sessions", json={"mode": "work", "command_id": "cmd-sse-1"})
            sid = r_sess.json()["session_id"]
            wait_id = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]

            # Subscribe an SSE queue directly AND open a streaming HTTP SSE client concurrently
            _, sub_queue = await services.session_manager.subscribe_events(sid, after_cursor=0)
            assert sub_queue is not None

            stream_done = asyncio.Event()
            stream_chunks: list[str] = []

            async def _consume_http_sse() -> None:
                async with client.stream("GET", f"/sessions/{sid}/events") as resp:
                    assert resp.status_code == 200
                    async for chunk in resp.aiter_text():
                        stream_chunks.append(chunk)
                stream_done.set()

            sse_task = asyncio.create_task(_consume_http_sse())

            # Launch the background graph task and wait until it is actively paused inside the graph
            r_prompt = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "cmd-sse-prompt",
                    "input": {"kind": "prompt", "wait_id": wait_id, "text": "Запусти долгий шаг"},
                },
            )
            assert r_prompt.status_code == 200
            await asyncio.wait_for(step_entered.wait(), timeout=3.0)

            # Call POST /internal/sandbox/reset while task is running & SSE subscribers are open
            r_reset = await client.post(
                "/internal/sandbox/reset",
                json={
                    "ssh_key": _TOP_SSH_KEY,
                    "servers": [_valid_server_payload(server_id="srv-fresh-1", ip="192.0.2.111")],
                },
            )
            assert r_reset.status_code == 200
            assert r_reset.json()["server_ids"] == ["srv-fresh-1"]

            # Direct SSE queue MUST receive terminal `None` sentinel immediately (no hang!)
            sentinels: list[Any] = []
            for _ in range(10):
                item = await asyncio.wait_for(sub_queue.get(), timeout=2.0)
                sentinels.append(item)
                if item is None:
                    break
            assert sentinels[-1] is None

            # HTTP SSE stream MUST terminate cleanly!
            await asyncio.wait_for(stream_done.wait(), timeout=3.0)
            await sse_task

            # Release the old barrier and yield to loop to prove ZERO stale writes occur post-wipe!
            step_barrier.set()
            await asyncio.sleep(0.05)

            assert _table_counts(engine) == {
                "feedback_records": 0,
                "model_dispatch_validations": 0,
                "journal_events": 0,
                "servers": 1,
                "install_intents": 1,
                "allocated_server_ids": 1,
            }
            st = (await client.get("/internal/sandbox/status")).json()
            assert st == {
                "env": "eval",
                "active_session_id": None,
                "protected_install": False,
                "server_count": 1,
            }
    finally:
        step_barrier.set()
        await services.session_manager.shutdown()
        engine.dispose()


@pytest.mark.parametrize(
    "bad_payload",
    [
        pytest.param(
            {"servers": [_valid_server_payload()]},
            id="missing_ssh_key_for_non_empty_servers",
        ),
        pytest.param(
            {"ssh_key": "   ", "servers": []},
            id="blank_top_level_ssh_key",
        ),
        pytest.param(
            {"ssh_key": _TOP_SSH_KEY, "servers": [_valid_server_payload(ssh_key="   ")]},
            id="blank_per_server_ssh_key",
        ),
        pytest.param(
            {
                "ssh_key": _TOP_SSH_KEY,
                "servers": [_valid_server_payload(server_name="Один Два Три Четыре Пять")],
            },
            id="server_name_five_words",
        ),
        pytest.param(
            {
                "ssh_key": _TOP_SSH_KEY,
                "servers": [_valid_server_payload(short_desc=" ".join(["слово"] * 50))],
            },
            id="short_desc_50_words",
        ),
        pytest.param(
            {"ssh_key": _TOP_SSH_KEY, "servers": [_valid_server_payload(full_desc="   ")]},
            id="blank_full_desc",
        ),
        pytest.param(
            {
                "ssh_key": _TOP_SSH_KEY,
                "servers": [
                    _valid_server_payload(
                        tags=["web"],
                        tags_short_desc={"web": "Веб-сервер"},
                        tags_full_desc={"web": "Полное описание"},
                    )
                ],
            },
            id="missing_host_tag",
        ),
        pytest.param(
            {
                "ssh_key": _TOP_SSH_KEY,
                "servers": [
                    _valid_server_payload(
                        tags=["host", "web"],
                        tags_short_desc={"host": "Только хост"},
                    )
                ],
            },
            id="tags_short_desc_keys_mismatch",
        ),
        pytest.param(
            {
                "ssh_key": _TOP_SSH_KEY,
                "servers": [
                    _valid_server_payload(
                        tags=["host"],
                        tags_short_desc={"host": " ".join(["слово"] * 31)},
                        tags_full_desc={"host": "Описание хоста"},
                    )
                ],
            },
            id="tags_short_desc_over_30_words",
        ),
        pytest.param(
            {
                "ssh_key": _TOP_SSH_KEY,
                "servers": [
                    _valid_server_payload(
                        tags=["host"],
                        tags_short_desc={"host": "Хост"},
                        tags_full_desc={"host": "   "},
                    )
                ],
            },
            id="tags_full_desc_blank",
        ),
        pytest.param(
            {"ssh_key": _TOP_SSH_KEY, "servers": [_valid_server_payload(ip="not-an-ip")]},
            id="invalid_ip",
        ),
        pytest.param(
            {"ssh_key": _TOP_SSH_KEY, "servers": [_valid_server_payload(ip="fe80::1%eth0")]},
            id="ipv6_zone_id_rejected",
        ),
        pytest.param(
            {
                "ssh_key": _TOP_SSH_KEY,
                "servers": [
                    _valid_server_payload(server_id="srv-a", ip="192.0.2.10"),
                    _valid_server_payload(server_id="srv-b", ip="192.0.2.10"),
                ],
            },
            id="duplicate_ipv4",
        ),
        pytest.param(
            {
                "ssh_key": _TOP_SSH_KEY,
                "servers": [
                    _valid_server_payload(server_id="srv-a", ip="2001:0db8::0001"),
                    _valid_server_payload(server_id="srv-b", ip="2001:db8::1"),
                ],
            },
            id="duplicate_canonical_ipv6",
        ),
        pytest.param(
            {
                "ssh_key": _TOP_SSH_KEY,
                "servers": [
                    _valid_server_payload(server_id="srv-dup", ip="192.0.2.10"),
                    _valid_server_payload(server_id="srv-dup", ip="192.0.2.11"),
                ],
            },
            id="duplicate_explicit_server_id",
        ),
        pytest.param(
            {
                "ssh_key": _TOP_SSH_KEY,
                "servers": [
                    _valid_server_payload(server_id="srv-a", ip="192.0.2.10", operation_id="op-dup"),
                    _valid_server_payload(server_id="srv-b", ip="192.0.2.11", operation_id="op-dup"),
                ],
            },
            id="duplicate_explicit_operation_id",
        ),
        pytest.param(
            {"ssh_key": _TOP_SSH_KEY, "servers": [_valid_server_payload(server_id="bad/id")]},
            id="invalid_server_id_slash",
        ),
    ],
)
async def test_u10_validation_errors_reject_422_before_any_mutation(
    tmp_path: Path,
    bad_payload: dict[str, Any],
) -> None:
    """INV-U10-07 (Part 1): Every invalid U01/key payload returns 422 BEFORE mutating sessions/caches/DB."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'val_u10.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval")
    _seed_all_six_tables(engine, repo, journal)
    budget_registry = SessionBudgetRegistry()
    budget_registry.get_or_create("sess-val-budget", "work", initial_used=5)

    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        budget_registry=budget_registry,
        env="eval",
    )
    services: AppServices = app.state.services

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            r_sess = await client.post("/sessions", json={"mode": "work", "command_id": "cmd-val-active"})
            assert r_sess.status_code == 200
            active_sid = r_sess.json()["session_id"]

            counts_before = _table_counts(engine)
            res = await client.post("/internal/sandbox/reset", json=bad_payload)
            assert res.status_code == 422
            assert res.json()["code"] == "validation_error"
            _assert_no_secret_fragments(res.text)

            # ZERO mutations: active session still open, budget intact, ALL 6 SQLite tables unchanged!
            assert services.session_manager.active_session_id == active_sid
            assert budget_registry.get("sess-val-budget") is not None
            assert _table_counts(engine) == counts_before
    finally:
        await services.session_manager.shutdown()
        engine.dispose()


async def test_u10_atomic_transaction_rollback_on_mid_seed_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INV-U10-07 (Part 2): Mid-seed SQLite error rolls back the entire 6-table delete + partial seed."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'rollback_u10.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval")
    _seed_all_six_tables(engine, repo, journal)
    counts_before = _table_counts(engine)

    real_commit = repo.commit_server_from_intent_in_session
    call_count = 0

    def _failing_on_second_server(*args: Any, **kwargs: Any) -> Any:
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise OperationalError(
                "INSERT INTO servers ...",
                {},
                RuntimeError(f"simulated disk full with secret {_TOP_BODY_2}"),
            )
        return real_commit(*args, **kwargs)

    monkeypatch.setattr(repo, "commit_server_from_intent_in_session", _failing_on_second_server)

    log_path = tmp_path / "rollback.jsonl"
    logger = configure_json_file_logger(log_path, logger_name="stackhand.test.u10.rollback")
    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        env="eval",
        app_logger=logger,
    )

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            res = await client.post(
                "/internal/sandbox/reset",
                json={
                    "ssh_key": _TOP_SSH_KEY,
                    "servers": [
                        _valid_server_payload(server_id="srv-ok-1", ip="192.0.2.10"),
                        _valid_server_payload(server_id="srv-fail-2", ip="192.0.2.11"),
                    ],
                },
            )
            assert res.status_code == 500
            assert res.json()["code"] == "storage_unavailable"
            _assert_no_secret_fragments(res.text)

        # Independent DB connection confirms ALL 6 tables rolled back to exact pre-reset state!
        assert _table_counts(engine) == counts_before
        assert repo.get_server_public("srv-pre-active")["ip"] == "192.0.2.50"
        assert repo.is_server_id_retired("srv-retired-web")

        # JSON log recorded failure WITHOUT leaking raw key material!
        log_text = log_path.read_text(encoding="utf-8")
        assert "sandbox.reset.failed" in log_text
        _assert_no_secret_fragments(log_text)
    finally:
        await app.state.services.session_manager.shutdown()
        close_logger_handlers(logger)
        engine.dispose()


async def test_u10_secret_hygiene_across_200_409_422_500_journal_and_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INV-U10-08: Zero PEM headers or raw key body lines in 200/409/422/500 responses, journal, or logs."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'secrets_u10.sqlite'}")
    create_schema(engine)
    assert engine.hide_parameters is True

    log_path = tmp_path / "u10-secret-hygiene.jsonl"
    logger = configure_json_file_logger(log_path, logger_name="stackhand.test.u10.secrets")
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval", fallback_logger=logger)

    entered_install = asyncio.Event()
    release_install = asyncio.Event()
    blocking_installer = _BlockingToolkitInstaller(entered=entered_install, release=release_install)
    runner = LangGraphSessionRunner(
        add_graph=build_scripted_add_graph(AddScriptConfig(server_name="Секрет Хост")),
    )

    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=runner,
        toolkit_installer=blocking_installer,
        env="eval",
        app_logger=logger,
    )
    services: AppServices = app.state.services

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1. 422 on top-level ssh_key validation error (wrong type)
            r_422_top = await client.post(
                "/internal/sandbox/reset",
                json={"ssh_key": {"nested": _TOP_SSH_KEY}, "servers": []},
            )
            assert r_422_top.status_code == 422
            _assert_no_secret_fragments(r_422_top.text)
            assert any(err["loc"] == ["body", "ssh_key"] for err in r_422_top.json()["errors"])

            # 2. 422 on nested servers[0].ssh_key validation error (blank / wrong type)
            r_422_nested = await client.post(
                "/internal/sandbox/reset",
                json={
                    "ssh_key": _TOP_SSH_KEY,
                    "servers": [_valid_server_payload(ssh_key={"bad": _OVERRIDE_SSH_KEY})],  # type: ignore[arg-type]
                },
            )
            assert r_422_nested.status_code == 422
            _assert_no_secret_fragments(r_422_nested.text)
            assert any(
                err["loc"] == ["body", "servers", "0", "ssh_key"]
                for err in r_422_nested.json()["errors"]
            )

            # 3. 422 on sibling field while valid PEM keys are in BOTH top-level & servers[0]
            r_422_sibling = await client.post(
                "/internal/sandbox/reset",
                json={
                    "ssh_key": _TOP_SSH_KEY,
                    "servers": [
                        _valid_server_payload(
                            server_name="Слишком Много Слов В Имени",
                            ssh_key=_OVERRIDE_SSH_KEY,
                        )
                    ],
                },
            )
            assert r_422_sibling.status_code == 422
            _assert_no_secret_fragments(r_422_sibling.text)

            # 4. 422 on malformed JSON embedding raw PEM + canary body lines
            malformed = f'{{"ssh_key": "{_TOP_BODY_2}", "servers": [BROKEN'
            r_422_json = await client.post(
                "/internal/sandbox/reset",
                content=malformed.encode("utf-8"),
                headers={"content-type": "application/json"},
            )
            assert r_422_json.status_code == 422
            _assert_no_secret_fragments(r_422_json.text)

            # 5. 200 OK response
            r_200 = await client.post(
                "/internal/sandbox/reset",
                json={
                    "ssh_key": _TOP_SSH_KEY,
                    "servers": [
                        _valid_server_payload(server_id="srv-sec-1", ip="192.0.2.10"),
                        _valid_server_payload(
                            server_id="srv-sec-2",
                            ip="192.0.2.11",
                            ssh_key=_OVERRIDE_SSH_KEY,
                        ),
                    ],
                },
            )
            assert r_200.status_code == 200
            _assert_no_secret_fragments(r_200.text)

            # 6. 409 protected_phase response with raw keys in request
            r_pre = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "192.0.2.201",
                    "conn-user": "evalbot",
                    "conn-ssh-key": _TOP_SSH_KEY,
                    "description": "Секретный тест",
                },
            )
            adm_id = r_pre.json()["admission_id"]
            r_add = await client.post(
                "/sessions",
                json={"mode": "add", "command_id": "cmd-sec-add", "admission_id": adm_id},
            )
            add_sid = r_add.json()["session_id"]
            await services.session_manager.wait_for_background_step(add_sid)
            wait_id = (await client.get(f"/sessions/{add_sid}")).json()["pending"]["id"]
            await client.post(
                f"/sessions/{add_sid}/input",
                json={"command_id": "cmd-sec-confirm", "input": {"kind": "confirm", "wait_id": wait_id}},
            )
            await asyncio.wait_for(entered_install.wait(), timeout=3.0)

            r_409 = await client.post(
                "/internal/sandbox/reset",
                json={
                    "ssh_key": _TOP_SSH_KEY,
                    "servers": [_valid_server_payload(ssh_key=_OVERRIDE_SSH_KEY)],
                },
            )
            assert r_409.status_code == 409
            assert r_409.json()["code"] == "protected_phase"
            _assert_no_secret_fragments(r_409.text)

            release_install.set()
            await services.session_manager.wait_for_background_step(add_sid)

            # 7. 500 error whose underlying exception message contains raw canary lines
            def _leaking_seed_error(*_args: Any, **_kwargs: Any) -> Any:
                raise RuntimeError(f"fatal leak {_TOP_BODY_2} and {_OVR_BODY_3}")

            monkeypatch.setattr(repo, "create_install_intent_in_session", _leaking_seed_error)
            r_500 = await client.post(
                "/internal/sandbox/reset",
                json={
                    "ssh_key": _TOP_SSH_KEY,
                    "servers": [_valid_server_payload(ssh_key=_OVERRIDE_SSH_KEY)],
                },
            )
            assert r_500.status_code == 500
            _assert_no_secret_fragments(r_500.text)

        # Verify ZERO secrets in SQLite journal_events AND JSON log file!
        with Session(engine) as db:
            journal_payloads = "\n".join(row.payload for row in db.scalars(select(JournalEventRow)).all())
        _assert_no_secret_fragments(journal_payloads)

        log_text = log_path.read_text(encoding="utf-8")
        assert "sandbox.reset" in log_text
        assert "sandbox.reset.failed" in log_text
        _assert_no_secret_fragments(log_text)
    finally:
        release_install.set()
        await services.session_manager.shutdown()
        close_logger_handlers(logger)
        engine.dispose()


async def test_u10_production_wiring_eval_and_client_end_to_end(tmp_path: Path) -> None:
    """INV-U10-09: `create_production_app(env='eval'|'client')` wires all 4 real subsystems end-to-end."""
    # 1. Production client app: routes physically absent (404), GET /servers -> 200
    client_engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'prod_client_u10.sqlite'}")
    create_schema(client_engine)
    client_app = create_production_app(env="client", engine=client_engine)
    try:
        client_services: AppServices = client_app.state.services
        assert isinstance(client_services.toolkit_installer, SystemToolkitInstaller)
        assert isinstance(client_services.budget_registry, SessionBudgetRegistry)
        assert isinstance(client_services.session_manager, SessionManager)
        assert isinstance(client_services.session_manager.runner, LangGraphSessionRunner)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=client_app),
            base_url="http://testserver",
        ) as client:
            assert (await client.get("/servers")).status_code == 200
            assert (await client.get("/internal/sandbox/status")).status_code == 404
            assert (await client.post("/internal/sandbox/reset", json={})).status_code == 404
    finally:
        await client_app.state.services.session_manager.shutdown()
        client_engine.dispose()

    # 2. Production eval app: ALL 4 real subsystems wired & cleared on POST /internal/sandbox/reset
    eval_db = tmp_path / "prod_eval_u10.sqlite"
    eval_engine = create_sqlite_engine(f"sqlite:///{eval_db}")
    create_schema(eval_engine)
    files: dict[str, bytes] = {}
    eval_app = create_production_app(
        config=build_stand_config(db_url=f"sqlite:///{eval_db}", tracing_enabled=False),
        engine=eval_engine,
        rights_rechecker=_AllowRightsRechecker(),
        connection_resolver=lambda creds: Connection(
            host=creds.ip,
            user=creds.user,
            private_key=creds.get_ssh_key(),
            known_hosts="/dev/null",
            port=22,
        ),
        script_executor=_InMemoryInstallerExecutor(files),
        reader_factory=lambda _conn, _retry: _InMemorySftpReader(files),  # type: ignore[arg-type,return-value]
        poll_interval_s=0.0,
        ssh_retry_delay_s=0.0,
    )
    bundle = eval_app.state.production
    eval_services: AppServices = eval_app.state.services
    try:
        # Confirm exact object wiring across ProductionServicesBundle and AppServices
        assert isinstance(bundle.toolkit_installer, SystemToolkitInstaller)
        assert isinstance(bundle.budget_registry, SessionBudgetRegistry)
        assert eval_services.toolkit_installer is bundle.toolkit_installer
        assert eval_services.budget_registry is bundle.budget_registry
        assert eval_services.session_manager is bundle.session_manager
        assert eval_services.session_manager.runner is bundle.runner

        # Also confirm shorthand `create_production_app(env="eval", engine=...)` sets env="eval"
        shorthand_engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'prod_eval_short.sqlite'}")
        create_schema(shorthand_engine)
        shorthand_app = create_production_app(env="eval", engine=shorthand_engine)
        try:
            assert shorthand_app.state.production.config.env == "eval"
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=shorthand_app),
                base_url="http://testserver",
            ) as short_client:
                r_short = await short_client.get("/internal/sandbox/status")
                assert r_short.status_code == 200
                assert r_short.json()["env"] == "eval"
        finally:
            await shorthand_app.state.services.session_manager.shutdown()
            shorthand_engine.dispose()

        # Populate all 4 real production subsystems + SQLite
        _seed_all_six_tables(eval_engine, bundle.server_repo, bundle.journal)
        pre_intent = bundle.server_repo.get_install_intent("op-pre-active")
        pre_creds = bundle.server_repo.get_transport_credentials("srv-pre-active")
        receipt = await bundle.toolkit_installer.install(intent=pre_intent, credentials=pre_creds)
        assert receipt.outcome == "ready"
        assert bundle.toolkit_installer.total_install_starts == 1
        assert bundle.toolkit_installer.get_instance_metadata("srv-pre-active") is not None

        bundle.budget_registry.get_or_create("sess-prod-1", "work", initial_used=25)
        assert len(bundle.budget_registry.all_budgets()) == 1
        old_cp = bundle.runner.checkpointer

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=eval_app),
            base_url="http://testserver",
        ) as client:
            r_sess = await client.post("/sessions", json={"mode": "work", "command_id": "cmd-prod-w1"})
            assert r_sess.status_code == 200
            active_sid = r_sess.json()["session_id"]

            st_before = (await client.get("/internal/sandbox/status")).json()
            assert st_before == {
                "env": "eval",
                "active_session_id": active_sid,
                "protected_install": False,
                "server_count": 1,
            }

            r_reset = await client.post(
                "/internal/sandbox/reset",
                json={
                    "ssh_key": _TOP_SSH_KEY,
                    "servers": [
                        _valid_server_payload(
                            server_id="srv-prod-eval-1",
                            server_name="Стенд Веб",
                            ip="192.0.2.210",
                        )
                    ],
                },
            )
            assert r_reset.status_code == 200
            assert r_reset.json() == {
                "ok": True,
                "env": "eval",
                "cleared_tables": 8,
                "server_count": 1,
                "server_ids": ["srv-prod-eval-1"],
            }

            # All 4 real production caches cleared!
            assert bundle.session_manager.active_session_id is None
            assert bundle.runner.checkpointer is not old_cp
            assert bundle.toolkit_installer.total_install_starts == 0
            assert bundle.toolkit_installer.get_instance_metadata("srv-pre-active") is None
            assert bundle.budget_registry.all_budgets() == {}

            # Seeded server readable through public REST + transport credentials
            r_det = await client.get("/servers/srv-prod-eval-1")
            assert r_det.status_code == 200
            assert r_det.json()["server_name"] == "Стенд Веб"
            assert bundle.server_repo.get_transport_credentials("srv-prod-eval-1").get_ssh_key() == _TOP_SSH_KEY

            st_after = (await client.get("/internal/sandbox/status")).json()
            assert st_after == {
                "env": "eval",
                "active_session_id": None,
                "protected_install": False,
                "server_count": 1,
            }
    finally:
        await eval_services.session_manager.shutdown()
        eval_engine.dispose()


async def test_u10_per_server_ssh_key_defaults_and_static_dir_mount(tmp_path: Path) -> None:
    """Per-server ssh_key works without top-level ssh_key; defaults apply; StaticFiles never shadows routes."""
    static_dir = tmp_path / "dist"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<!doctype html><title>Stackhand</title>", encoding="utf-8")

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'defaults_u10.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    app = create_app(engine=engine, server_repo=repo, env="eval", static_dir=static_dir)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # SPA index still served at /
            r_spa = await client.get("/")
            assert r_spa.status_code == 200
            assert "Stackhand" in r_spa.text

            # Internal eval routes MUST NOT be shadowed by StaticFiles("/")
            r_st = await client.get("/internal/sandbox/status")
            assert r_st.status_code == 200
            assert r_st.json()["env"] == "eval"

            # Omit top-level ssh_key, ssh_user, manifest_version, inspected_at, server_id, operation_id
            minimal_server = {
                "server_name": "Дефолт Узел",
                "ip": "192.0.2.222",
                "ssh_key": _OVERRIDE_SSH_KEY,
                "short_desc": "Узел с параметрами по умолчанию",
                "full_desc": "Подробное описание узла с параметрами по умолчанию.",
                "tags": ["host"],
                "tags_short_desc": {"host": "Базовый мониторинг Linux"},
                "tags_full_desc": {"host": "Ubuntu Linux хост."},
            }
            r_reset = await client.post("/internal/sandbox/reset", json={"servers": [minimal_server]})
            assert r_reset.status_code == 200
            sid = r_reset.json()["server_ids"][0]

            creds = repo.get_transport_credentials(sid)
            assert creds.user == "evalbot"
            assert creds.get_ssh_key() == _OVERRIDE_SSH_KEY
            meta = repo.get_server_lifecycle_meta(sid)
            assert meta.manifest_version == "1"
            with open_independent_session(engine) as db:
                created_at = db.execute(
                    select(ServerRow.created_at).where(ServerRow.server_id == sid)
                ).scalar_one()
            assert created_at.endswith("Z")
            assert len(created_at) == 27  # YYYY-MM-DDTHH:MM:SS.ffffffZ
    finally:
        await app.state.services.session_manager.shutdown()
        engine.dispose()


async def test_u10_reset_guard_serializes_concurrent_session_start(tmp_path: Path) -> None:
    """While `reset_guard()` holds the reset gate, concurrent `POST /sessions` receives 409."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'guard_race_u10.sqlite'}")
    create_schema(engine)
    app = create_app(engine=engine, env="eval")
    services: AppServices = app.state.services

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            async with services.session_manager.reset_guard():
                r_conflict = await client.post(
                    "/sessions",
                    json={"mode": "work", "command_id": "cmd-during-reset"},
                )
                assert r_conflict.status_code == 409
                assert r_conflict.json()["code"] == "sandbox_reset_in_progress"

            # Once reset_guard releases, session creation succeeds cleanly
            r_ok = await client.post(
                "/sessions",
                json={"mode": "work", "command_id": "cmd-after-reset"},
            )
            assert r_ok.status_code == 200
    finally:
        await services.session_manager.shutdown()
        engine.dispose()


def test_u10_api_uses_only_public_reset_methods() -> None:
    """Confirm `stackhand/app/api.py` and `_routers/sandbox.py` never touch private `_` caches of Groups H or A."""
    api_source = (_REPO_ROOT / "stackhand" / "app" / "api.py").read_text(encoding="utf-8")
    sandbox_source = (
        _REPO_ROOT / "stackhand" / "app" / "_routers" / "sandbox.py"
    ).read_text(encoding="utf-8")
    combined_source = f"{api_source}\n{sandbox_source}"
    for forbidden_private_attr in (
        "_op_locks",
        "_confirmed_receipts",
        "_metadata_by_server",
        "_metadata_by_op",
        "_install_start_counts",
        "_budgets",
    ):
        assert forbidden_private_attr not in combined_source
    assert "reset_runtime_state" in sandbox_source
    assert "clear_runtime_state" in sandbox_source
    assert ".clear()" in sandbox_source

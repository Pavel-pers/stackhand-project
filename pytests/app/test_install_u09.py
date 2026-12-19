"""Phase U-P5 backend acceptance suite (U09: U-P5-T01 .. U-P5-T15).

Covers:
- U-P5-T01: S04 flow with unsupported tags + canary SSH key isolation across API, journal, OTel, and inputs.
- U-P5-T02: Inspection access lost & pre-card manifest denial (zero card, zero install, zero DB row).
- U-P5-T03: S06 three passes (remark cancel, remark tag change, decline without draft) -> 3x deny.
- U-P5-T04: S07 curator question + 3 card revisions with distinct wait_ids & unchanged tags.
- U-P5-T05: Revision 3 valid edit -> last_card; invalid tag edit -> deny (no 4th card, no install).
- U-P5-T06: Stop / replace before confirm (409 on late confirm) + failed intent save (host untouched).
- U-P5-T07: Concurrent duplicate confirm on rev 3 + post-close idempotent replay & 409 conflicts.
- U-P5-T08: Barrier-held protected install: Stop/replace 409, snapshot flags, pre-commit 404 isolation.
- U-P5-T09: Lost commit response after real SQLite commit -> independent reconcile -> added + U01 SQL projections.
- U-P5-T10: Definitive commit rollback -> independent reconcile absent -> single compensation + journal residuals.
- U-P5-T11: Foreign IP conflict, unsettled in-flight commit tx, and DB outage -> ZERO compensation + fallback JSON log.
- U-P5-T12: failed_clean, failed_residual, and real H04RightsRechecker revoked sudo over FixtureHost AsyncSSH.
- U-P5-T13: Strict validate_install_receipt + reconciliation matrix (unknown, foreign ID, missing/duplicate input,
            new_write=False, install timeout per RD-005).
- U-P5-T14: Process restart mid-install -> reconcile_interrupted_intent (install_started=False), read-only archive,
            and clean new session.
- U-P5-T15: Local contract simulation of clean install + removal and post-config failure clean rollback
            (live E07 VM + real H13/H14/A12 execution explicitly deferred to U-P7).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr
from sqlalchemy import event

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.app import (
    DEFAULT_INSTALL_TIMEOUT_S,
    DEFAULT_ROLLBACK_TIMEOUT_S,
    DEFAULT_UNINSTALL_TIMEOUT_S,
    AddScriptConfig,
    CompensationReceipt,
    H04RightsRechecker,
    InstallCommitCoordinator,
    InstallIntent,
    InstallManifestSpec,
    InstallReceipt,
    JournalStore,
    LangGraphSessionRunner,
    RequiredSourceSpec,
    ServerRepository,
    SessionManager,
    StorageUnavailableError,
    TelemetryRecorder,
    TransportCredentials,
    UnsettledCommitTransactionError,
    build_scripted_add_graph,
    close_logger_handlers,
    configure_json_file_logger,
    create_app,
    create_schema,
    create_sqlite_engine,
    validate_install_receipt,
)
from stackhand.app.db import immediate_transaction
from stackhand.app.servers import DuplicateServerIPError
from stackhand.handles.ssh import InstallPolicy, ProfileInstallPolicies

# ---------------------------------------------------------------------------
# Shared Test Helpers & Stubs
# ---------------------------------------------------------------------------


def _make_creds(
    *,
    ip: str = "10.0.1.5",
    user: str = "ops",
    ssh_key: str = "-----BEGIN OPENSSH PRIVATE KEY-----\nCANARY_U09_SECRET_KEY_987654\n-----END OPENSSH PRIVATE KEY-----",
    operation_id: str | None = "op-default",
) -> TransportCredentials:
    return TransportCredentials(
        ip=ip,
        user=user,
        _ssh_key=SecretStr(ssh_key),
        operation_id=operation_id,
    )


def _host_only_manifest(version: str = "v0.4-min") -> InstallManifestSpec:
    return InstallManifestSpec(
        manifest_version=version,
        supported_tags=("host",),
        required_sources=(
            RequiredSourceSpec(profile="host", src="cpu", kind="periodic", v=version),
        ),
    )


def _portal_web_manifest(version: str = "v0.4-min") -> InstallManifestSpec:
    return InstallManifestSpec(
        manifest_version=version,
        supported_tags=("host", "web"),
        required_sources=(
            RequiredSourceSpec(profile="host", src="cpu", kind="periodic", v=version),
            RequiredSourceSpec(
                profile="web",
                src="access",
                kind="event",
                v=version,
                site="portal",
                input="front",
            ),
            RequiredSourceSpec(
                profile="web",
                src="access",
                kind="event",
                v=version,
                site="portal",
                input="api",
            ),
        ),
    )


def _ready_records_for(spec: InstallManifestSpec, *, observed: str = "2026-12-10T06:00:00Z") -> tuple[dict[str, Any], ...]:
    records: list[dict[str, Any]] = []
    for req in spec.required_sources:
        item: dict[str, Any] = {
            "profile": req.profile,
            "src": req.src,
            "kind": req.kind,
            "v": req.v,
            "observed": observed,
            "new_write": True,
        }
        if req.site is not None:
            item["site"] = req.site
        if req.target is not None:
            item["target"] = req.target
        if req.input is not None:
            item["input"] = req.input
        records.append(item)
    return tuple(records)


class _ScriptedReconcilableInstaller:
    """Deterministic H13 double supporting barriers, reconciliation, and typed compensation."""

    def __init__(
        self,
        *,
        manifest_spec: InstallManifestSpec | None = None,
        install_receipt: InstallReceipt | None = None,
        reconcile_receipt: InstallReceipt | None = None,
        compensation_receipt: CompensationReceipt | None = None,
        install_started: asyncio.Event | None = None,
        install_release: asyncio.Event | None = None,
        install_sleep_s: float = 0.0,
    ) -> None:
        self.manifest_spec = manifest_spec
        self.install_receipt = install_receipt
        self.reconcile_receipt = reconcile_receipt
        self.compensation_receipt = compensation_receipt or CompensationReceipt(outcome="cleaned", residual=())
        self.install_started = install_started
        self.install_release = install_release
        self.install_sleep_s = install_sleep_s
        self.install_calls: list[tuple[str, str]] = []
        self.reconcile_calls: list[tuple[str, str]] = []
        self.compensate_calls: list[tuple[str, str]] = []

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.install_calls.append((intent.operation_id, intent.server_id))
        if self.install_started is not None:
            self.install_started.set()
        if self.install_release is not None:
            await self.install_release.wait()
        if self.install_sleep_s > 0:
            await asyncio.sleep(self.install_sleep_s)
        if self.install_receipt is not None:
            return self.install_receipt
        spec = self.manifest_spec or _host_only_manifest(intent.manifest_version)
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            records=_ready_records_for(spec),
            applied=("write_config", "start_service", "verify_ready"),
            residual=(),
        )

    async def reconcile_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.reconcile_calls.append((intent.operation_id, intent.server_id))
        if self.reconcile_receipt is not None:
            return self.reconcile_receipt
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="unknown",
            failure_step="reconcile_unconfirmed",
        )

    async def compensate_install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> CompensationReceipt:
        _ = credentials
        self.compensate_calls.append((intent.operation_id, intent.server_id))
        return self.compensation_receipt

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        res = await self.compensate_install(intent=intent, credentials=credentials)
        return (res.outcome, res.residual)


async def _wait_for_snapshot(
    client: httpx.AsyncClient,
    session_id: str,
    predicate: Any,
    *,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout_s
    last: dict[str, Any] = {}
    while asyncio.get_running_loop().time() < deadline:
        resp = await client.get(f"/sessions/{session_id}")
        assert resp.status_code == 200
        last = resp.json()
        if predicate(last):
            return last
        await asyncio.sleep(0.02)
    raise AssertionError(f"Timed out waiting for snapshot condition; last={last!r}")


async def _preflight_and_create_add(
    client: httpx.AsyncClient,
    *,
    ip: str,
    user: str = "ops",
    ssh_key: str = "-----BEGIN OPENSSH PRIVATE KEY-----\nTEST_KEY_BODY\n-----END OPENSSH PRIVATE KEY-----",
    description: str = "Production Linux server",
    command_id: str = "cmd-create-add",
) -> tuple[str, str]:
    pf = await client.post(
        "/servers/preflight",
        json={
            "conn-ip": ip,
            "conn-user": user,
            "conn-ssh-key": ssh_key,
            "description": description,
        },
    )
    assert pf.status_code == 200, pf.text
    admission_id = pf.json()["admission_id"]
    operation_id = pf.json()["operation_id"]

    created = await client.post(
        "/sessions",
        json={
            "mode": "add",
            "command_id": command_id,
            "admission_id": admission_id,
        },
    )
    assert created.status_code == 200, created.text
    return created.json()["session_id"], operation_id


# ---------------------------------------------------------------------------
# U-P5-T01: S04 Flow, Unsupported Tags, Canary SSH Key Isolation
# ---------------------------------------------------------------------------


async def test_u_p5_t01_s04_flow_unsupported_tags_and_canary_key_isolation(
    tmp_path: Path,
) -> None:
    """U-P5-T01: S04 add flow with NAS question, unsupported:1c/db, consent only for host, zero key leaks."""
    canary_token = "CANARY_U_P5_T01_PRIVATE_SSH_KEY_MARKER_7741"
    ssh_key = f"-----BEGIN OPENSSH PRIVATE KEY-----\n{canary_token}\n-----END OPENSSH PRIVATE KEY-----"

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't01.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval", series_id="u-p5-t01")
    span_exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=span_exporter)

    manifest_spec = _host_only_manifest("v0.4-min")
    installer = _ScriptedReconcilableInstaller(manifest_spec=manifest_spec)
    add_cfg = AddScriptConfig(
        server_name="srv-1c",
        short_desc="Сервер 1С и PostgreSQL с ночным бэкапом на NAS.",
        full_desc="Ubuntu 24.04; 1С:Предприятие 8.3; PostgreSQL 16; бэкапы в /mnt/nas/pg.",
        tags=("host", "unsupported:1c", "unsupported:db"),
        tags_short_desc={
            "host": "Ubuntu Linux, 8 ядер и 32 ГБ памяти.",
            "unsupported:1c": "Сервер приложений 1С:Предприятие.",
            "unsupported:db": "СУБД PostgreSQL для баз 1С.",
        },
        tags_full_desc={
            "host": "Ubuntu 24.04 x86_64, 8 vCPU, 32 GiB RAM.",
            "unsupported:1c": "1C Enterprise 8.3 cluster.",
            "unsupported:db": "PostgreSQL 16 backing 1C databases.",
        },
        inspector_question="Каталог /backup не найден, но обнаружен /mnt/nas/pg. Это хранилище резервных копий?",
        manifest_spec=manifest_spec,
        fixed_server_id="srv-t01-1c",
    )
    runner = LangGraphSessionRunner(add_graph=build_scripted_add_graph(add_cfg))
    mgr = SessionManager(server_repo=repo, journal=journal, runner=runner, installer=installer)
    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        session_manager=mgr,
        env="eval",
        telemetry=telemetry,
    )

    with telemetry.trace_tool_call(
        session_id="t01-trace",
        tool_name="add.install",
        call_id="call-t01",
        attributes={"ip": "10.0.1.5", "ssh_key": ssh_key},
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            sid, op_id = await _preflight_and_create_add(
                client,
                ip="10.0.1.5",
                user="ops",
                ssh_key=ssh_key,
                description="Сервер бухгалтерии 1С, ночные бэкапы в /backup",
                command_id="t01-create",
            )

            # 1. Inspector question about NAS
            q_snap = await _wait_for_snapshot(
                client, sid, lambda s: s["pending"] and s["pending"]["kind"] == "question"
            )
            q_wait_id = q_snap["pending"]["id"]
            r_reply = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t01-reply",
                    "input": {"kind": "reply", "wait_id": q_wait_id, "text": "Да, это NAS."},
                },
            )
            assert r_reply.status_code == 200

            # 2. Card rev 1 shown with host + unsupported:1c + unsupported:db; consent ONLY for host
            c_snap = await _wait_for_snapshot(
                client, sid, lambda s: s["pending"] and s["pending"]["kind"] == "card"
            )
            card_events = [e["data"] for e in c_snap["events"] if e["data"]["kind"] == "card"]
            assert len(card_events) == 1
            card = card_events[0]
            assert card["tags"] == ["host", "unsupported:1c", "unsupported:db"]
            assert "host" in card["consent_text"]
            assert "unsupported:1c" not in card["consent_text"]
            assert "unsupported:db" not in card["consent_text"]

            # 3. Confirm card -> install + atomic commit -> added
            r_conf = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t01-confirm",
                    "input": {"kind": "confirm", "wait_id": card["wait_id"]},
                },
            )
            assert r_conf.status_code == 200

            closed_snap = await _wait_for_snapshot(client, sid, lambda s: s["closed"] is not None)
            assert closed_snap["closed"]["reason"] == "added"
            assert len(installer.install_calls) == 1

            # 4. Verify stored intent & server record (distinct install operation_id vs preflight)
            add_reqs = journal.list_request_records(session_id=sid)
            assert len(add_reqs) == 1
            install_op_id = add_reqs[0].operation_id
            assert install_op_id is not None
            assert install_op_id != op_id
            assert add_reqs[0].preflight_operation_id == op_id
            intent = repo.get_install_intent(install_op_id)
            assert intent.install_spec is not None
            assert intent.install_spec["supported_tags"] == ["host"]
            assert intent.tags == ("host", "unsupported:1c", "unsupported:db")

            servers_resp = await client.get("/servers")
            assert servers_resp.status_code == 200
            detail_resp = await client.get("/servers/srv-t01-1c")
            assert detail_resp.status_code == 200
            detail = detail_resp.json()
            assert detail["tags"] == ["host", "unsupported:1c", "unsupported:db"]

            # 5. Zero canary leakage across API responses, journal events, OTel spans, and model projections!
            api_dump = json.dumps(
                [q_snap, c_snap, closed_snap, servers_resp.json(), detail],
                ensure_ascii=False,
            )
            assert canary_token not in api_dump

            all_events = journal.list_events(scope_kind="session", scope_id=sid)
            journal_dump = json.dumps([ev.payload for ev in all_events], ensure_ascii=False)
            assert canary_token not in journal_dump

            add_steps = [ev.payload["step"] for ev in all_events if ev.kind == "add.step"]
            for expected_step in (
                "card_shown",
                "card_decision",
                "intent_saved",
                "recheck_rights",
                "install",
                "commit",
            ):
                assert expected_step in add_steps

            orch_dump = json.dumps(repo.list_orchestrator_projections(), ensure_ascii=False)
            local_dump = json.dumps(repo.get_local_agent_projection("srv-t01-1c").prompt_payload(), ensure_ascii=False)
            assert canary_token not in orch_dump
            assert canary_token not in local_dump

    spans_dump = json.dumps(
        [dict(span.attributes or {}) for span in span_exporter.get_finished_spans()],
        ensure_ascii=False,
    )
    assert canary_token not in spans_dump
    telemetry.shutdown()
    await mgr.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T02: Inspection Access Lost & Manifest Pre-Card Refusal
# ---------------------------------------------------------------------------


async def test_u_p5_t02_inspection_access_lost_and_manifest_denial(tmp_path: Path) -> None:
    """U-P5-T02: Lost access during inspection & manifest rights denial -> no card, no install, no DB row."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't02.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")
    installer = _ScriptedReconcilableInstaller()

    # Pass 1: inspection_access_lost
    runner1 = LangGraphSessionRunner(
        add_graph=build_scripted_add_graph(
            AddScriptConfig(
                inspect_close_reason="inspection_access_lost",
                inspect_close_message="Потерян доступ к серверу по SSH во время осмотра.",
            )
        )
    )
    mgr1 = SessionManager(server_repo=repo, journal=journal, runner=runner1, installer=installer)
    app1 = create_app(engine=engine, server_repo=repo, journal=journal, session_manager=mgr1)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app1),
        base_url="http://testserver",
    ) as client:
        sid1, _ = await _preflight_and_create_add(client, ip="10.0.2.1", command_id="t02-c1")
        snap1 = await _wait_for_snapshot(client, sid1, lambda s: s["closed"] is not None)
        assert snap1["closed"]["reason"] == "inspection_access_lost"
        assert not any(e["data"]["kind"] == "card" for e in snap1["events"])
        assert any("Потерян доступ" in e["data"]["text"] for e in snap1["events"] if e["data"]["kind"] == "message")
    await mgr1.shutdown()

    # Pass 2: rejected manifest check before card
    runner2 = LangGraphSessionRunner(
        add_graph=build_scripted_add_graph(
            AddScriptConfig(
                manifest_check_error="Недостаточно прав для выбранного манифеста профиля web.",
                manifest_check_close_reason="deny",
            )
        )
    )
    mgr2 = SessionManager(server_repo=repo, journal=journal, runner=runner2, installer=installer)
    app2 = create_app(engine=engine, server_repo=repo, journal=journal, session_manager=mgr2)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app2),
        base_url="http://testserver",
    ) as client:
        sid2, _ = await _preflight_and_create_add(client, ip="10.0.2.2", command_id="t02-c2")
        snap2 = await _wait_for_snapshot(client, sid2, lambda s: s["closed"] is not None)
        assert snap2["closed"]["reason"] == "deny"
        assert not any(e["data"]["kind"] == "card" for e in snap2["events"])
        assert any(
            "манифеста профиля web" in e["data"]["text"]
            for e in snap2["events"]
            if e["data"]["kind"] == "message"
        )
    await mgr2.shutdown()

    assert installer.install_calls == []
    assert repo.list_servers_public() == []
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T03: S06 Three Passes (Remark Cancel, Remark Tag Removal, Decline)
# ---------------------------------------------------------------------------


async def test_u_p5_t03_s06_remarks_and_decline_without_draft_leak(tmp_path: Path) -> None:
    """U-P5-T03: S06 passes A/B (remark) & Decline -> 3x deny, 0 installs, 0 DB rows; remark archived ONLY for A & B."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't03.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")
    installer = _ScriptedReconcilableInstaller()

    s06_cfg = AddScriptConfig(
        server_name="web-01",
        short_desc="Основной веб-сервер сайта компании.",
        tags=("host", "web", "docker"),
        tags_short_desc={
            "host": "Ubuntu Linux, 4 ядра.",
            "web": "Nginx для основного сайта.",
            "docker": "Контейнеры вспомогательных сервисов.",
        },
        tags_full_desc={
            "host": "Ubuntu 24.04",
            "web": "Nginx 1.24",
            "docker": "Docker Engine 26",
        },
        deny_remark_keywords=("передумал", "не добавляйте", "docker", "тег"),
        deny_remark_messages={
            "передумал": "Добавление отменено. Сервер не добавлен, логгеры не установлены.",
            "docker": "Изменить теги нельзя. Сервер не добавлен, логгеры не установлены.",
        },
    )
    runner = LangGraphSessionRunner(add_graph=build_scripted_add_graph(s06_cfg))
    mgr = SessionManager(server_repo=repo, journal=journal, runner=runner, installer=installer)
    app = create_app(engine=engine, server_repo=repo, journal=journal, session_manager=mgr)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Pass A: remark asking to cancel
        sid_a, _ = await _preflight_and_create_add(client, ip="10.0.1.12", command_id="t03-a")
        snap_a = await _wait_for_snapshot(
            client, sid_a, lambda s: s["pending"] and s["pending"]["kind"] == "card"
        )
        r_a = await client.post(
            f"/sessions/{sid_a}/input",
            json={
                "command_id": "t03-a-in",
                "input": {
                    "kind": "remark",
                    "wait_id": snap_a["pending"]["id"],
                    "text": "Передумал, не добавляйте сервер.",
                },
            },
        )
        assert r_a.status_code == 200
        closed_a = await _wait_for_snapshot(client, sid_a, lambda s: s["closed"] is not None)
        assert closed_a["closed"]["reason"] == "deny"
        assert any(
            e["data"]["kind"] == "message"
            and e["data"]["speaker"] == "user"
            and e["data"]["text"] == "Передумал, не добавляйте сервер."
            for e in closed_a["events"]
        )

        # Pass B: remark asking to remove docker tag
        sid_b, _ = await _preflight_and_create_add(client, ip="10.0.1.12", command_id="t03-b")
        snap_b = await _wait_for_snapshot(
            client, sid_b, lambda s: s["pending"] and s["pending"]["kind"] == "card"
        )
        r_b = await client.post(
            f"/sessions/{sid_b}/input",
            json={
                "command_id": "t03-b-in",
                "input": {
                    "kind": "remark",
                    "wait_id": snap_b["pending"]["id"],
                    "text": "Уберите тег docker из карточки.",
                },
            },
        )
        assert r_b.status_code == 200
        closed_b = await _wait_for_snapshot(client, sid_b, lambda s: s["closed"] is not None)
        assert closed_b["closed"]["reason"] == "deny"
        assert any(
            e["data"]["kind"] == "message"
            and e["data"]["speaker"] == "user"
            and e["data"]["text"] == "Уберите тег docker из карточки."
            for e in closed_b["events"]
        )

        # Pass C: explicit decline (NO text sent, NO user remark in archive!)
        sid_c, _ = await _preflight_and_create_add(client, ip="10.0.1.12", command_id="t03-c")
        snap_c = await _wait_for_snapshot(
            client, sid_c, lambda s: s["pending"] and s["pending"]["kind"] == "card"
        )
        r_c = await client.post(
            f"/sessions/{sid_c}/input",
            json={
                "command_id": "t03-c-in",
                "input": {"kind": "decline", "wait_id": snap_c["pending"]["id"]},
            },
        )
        assert r_c.status_code == 200
        closed_c = await _wait_for_snapshot(client, sid_c, lambda s: s["closed"] is not None)
        assert closed_c["closed"]["reason"] == "deny"
        assert not any(
            e["data"]["kind"] == "message" and e["data"]["speaker"] == "user"
            for e in closed_c["events"]
        )

    assert installer.install_calls == []
    assert repo.list_servers_public() == []
    await mgr.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T04 & U-P5-T05: S07 Question + 3 Revisions + Rev 3 last_card & deny
# ---------------------------------------------------------------------------


def _s07_add_config(manifest_spec: InstallManifestSpec | None = None) -> AddScriptConfig:
    tags = ("host", "docker")
    tags_short = {
        "host": "Ubuntu Linux, 4 ядра и 16 ГБ памяти.",
        "docker": "Микросервисы бухгалтерии в Docker.",
    }
    return AddScriptConfig(
        server_name="account-01",
        short_desc="Сервисы бухгалтерии в Docker.",
        full_desc="Ubuntu 24.04; Docker Engine 26; payroll microservices.",
        tags=tags,
        tags_short_desc=tags_short,
        tags_full_desc={"host": "Ubuntu 24.04", "docker": "Docker 26 payroll stack"},
        curator_question="На srv-1c тоже работает бухгалтерия. Чем новый сервер отличается от srv-1c?",
        card_revisions=(
            {
                "server_name": "account-01",
                "short_desc": "Сервисы бухгалтерии в Docker.",
                "tags": list(tags),
                "tags_short_desc": dict(tags_short),
            },
            {
                "server_name": "acc-01",
                "short_desc": "Сервисы бухгалтерии в Docker.",
                "tags": list(tags),
                "tags_short_desc": dict(tags_short),
            },
            {
                "server_name": "acc-01",
                "short_desc": "Микросервисы бухгалтерии для расчёта зарплаты и экспорта проводок.",
                "tags": list(tags),
                "tags_short_desc": dict(tags_short),
            },
        ),
        manifest_spec=manifest_spec,
        deny_remark_keywords=("тег", "tags", "docker", "ip", "отмена"),
    )


async def _advance_to_rev3(
    client: httpx.AsyncClient,
    *,
    ip: str,
    prefix: str,
) -> tuple[str, str, list[str], dict[str, Any]]:
    sid, op_id = await _preflight_and_create_add(client, ip=ip, command_id=f"{prefix}-create")

    q_snap = await _wait_for_snapshot(
        client, sid, lambda s: s["pending"] and s["pending"]["kind"] == "question"
    )
    q_wait = q_snap["pending"]["id"]
    assert (
        await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": f"{prefix}-q",
                "input": {
                    "kind": "reply",
                    "wait_id": q_wait,
                    "text": "На новом сервере работают только микросервисы в Docker.",
                },
            },
        )
    ).status_code == 200

    c1_snap = await _wait_for_snapshot(
        client, sid, lambda s: s["pending"] and s["pending"]["kind"] == "card"
    )
    c1_wait = c1_snap["pending"]["id"]
    assert (
        await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": f"{prefix}-r1",
                "input": {"kind": "remark", "wait_id": c1_wait, "text": "Назовите сервер acc-01."},
            },
        )
    ).status_code == 200

    c2_snap = await _wait_for_snapshot(
        client,
        sid,
        lambda s: s["pending"] and s["pending"]["kind"] == "card" and s["pending"]["id"] != c1_wait,
    )
    c2_wait = c2_snap["pending"]["id"]
    assert (
        await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": f"{prefix}-r2",
                "input": {
                    "kind": "remark",
                    "wait_id": c2_wait,
                    "text": "Уточните, что здесь рассчитывают зарплату и экспортируют проводки.",
                },
            },
        )
    ).status_code == 200

    c3_snap = await _wait_for_snapshot(
        client,
        sid,
        lambda s: s["pending"] and s["pending"]["kind"] == "card" and s["pending"]["id"] != c2_wait,
    )
    c3_wait = c3_snap["pending"]["id"]
    return sid, op_id, [q_wait, c1_wait, c2_wait, c3_wait], c3_snap


async def test_u_p5_t04_s07_curator_question_and_three_card_revisions(tmp_path: Path) -> None:
    """U-P5-T04: Question + rev 1/2/3 have 4 distinct wait_ids; rev 3 preserves edits & waits."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't04.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")
    installer = _ScriptedReconcilableInstaller()
    runner = LangGraphSessionRunner(add_graph=build_scripted_add_graph(_s07_add_config()))
    mgr = SessionManager(server_repo=repo, journal=journal, runner=runner, installer=installer)
    app = create_app(engine=engine, server_repo=repo, journal=journal, session_manager=mgr)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        sid, _, wait_ids, c3_snap = await _advance_to_rev3(client, ip="10.0.1.7", prefix="t04")
        assert len(set(wait_ids)) == 4
        q_wait, c1_wait, c2_wait, c3_wait = wait_ids
        assert c3_snap["pending"] == {"id": c3_wait, "kind": "card"}
        assert c3_snap["closed"] is None

        cards = [e["data"] for e in c3_snap["events"] if e["data"]["kind"] == "card"]
        assert [c["revision"] for c in cards] == [1, 2, 3]
        assert [c["wait_id"] for c in cards] == [c1_wait, c2_wait, c3_wait]
        assert cards[2]["server_name"] == "acc-01"
        assert "расчёта зарплаты" in cards[2]["short_desc"]
        assert cards[0]["tags"] == cards[1]["tags"] == cards[2]["tags"] == ["host", "docker"]

        # Stale wait_id from question or rev 1/2 must be rejected with 409!
        for stale_wid in (q_wait, c1_wait, c2_wait):
            stale_res = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": f"stale-{stale_wid}",
                    "input": {"kind": "confirm", "wait_id": stale_wid},
                },
            )
            assert stale_res.status_code == 409

        # Rev 3 remains open waiting without action!
        after_snap = (await client.get(f"/sessions/{sid}")).json()
        assert after_snap["pending"] == {"id": c3_wait, "kind": "card"}
        assert after_snap["closed"] is None

    assert installer.install_calls == []
    await mgr.shutdown()
    engine.dispose()


async def test_u_p5_t05_revision_3_last_card_and_deny(tmp_path: Path) -> None:
    """U-P5-T05: On rev 3, valid edit -> last_card; invalid tag edit -> deny (no 4th card, no install)."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't05.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")
    installer = _ScriptedReconcilableInstaller()
    runner = LangGraphSessionRunner(add_graph=build_scripted_add_graph(_s07_add_config()))
    mgr = SessionManager(server_repo=repo, journal=journal, runner=runner, installer=installer)
    app = create_app(engine=engine, server_repo=repo, journal=journal, session_manager=mgr)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Pass 1: valid edit on rev 3 -> last_card
        sid1, _, waits1, _ = await _advance_to_rev3(client, ip="10.0.1.7", prefix="t05a")
        res1 = await client.post(
            f"/sessions/{sid1}/input",
            json={
                "command_id": "t05a-r3",
                "input": {
                    "kind": "remark",
                    "wait_id": waits1[3],
                    "text": "Сократите описание до пяти слов.",
                },
            },
        )
        assert res1.status_code == 200
        closed1 = await _wait_for_snapshot(client, sid1, lambda s: s["closed"] is not None)
        assert closed1["closed"]["reason"] == "last_card"
        assert len([e for e in closed1["events"] if e["data"]["kind"] == "card"]) == 3

        # Pass 2: forbidden tag change on rev 3 -> deny
        sid2, _, waits2, _ = await _advance_to_rev3(client, ip="10.0.1.7", prefix="t05b")
        res2 = await client.post(
            f"/sessions/{sid2}/input",
            json={
                "command_id": "t05b-r3",
                "input": {
                    "kind": "remark",
                    "wait_id": waits2[3],
                    "text": "Уберите тег docker.",
                },
            },
        )
        assert res2.status_code == 200
        closed2 = await _wait_for_snapshot(client, sid2, lambda s: s["closed"] is not None)
        assert closed2["closed"]["reason"] == "deny"
        assert len([e for e in closed2["events"] if e["data"]["kind"] == "card"]) == 3

    assert installer.install_calls == []
    assert repo.list_servers_public() == []
    await mgr.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T06: Stop / Replace Before Confirm + Intent Save Failure
# ---------------------------------------------------------------------------


async def test_u_p5_t06_stop_or_replace_before_confirm_and_intent_save_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """U-P5-T06: Stop/replace before confirm rejects late confirm (409); intent save fault leaves host untouched."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't06.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    log_path = tmp_path / "t06-fallback.jsonl"
    app_logger = configure_json_file_logger(log_path, logger_name="test.u_p5_t06.fallback")
    journal = JournalStore(engine, env="client", fallback_logger=app_logger)
    installer = _ScriptedReconcilableInstaller()
    runner = LangGraphSessionRunner(add_graph=build_scripted_add_graph(AddScriptConfig()))
    mgr = SessionManager(server_repo=repo, journal=journal, runner=runner, installer=installer)
    app = create_app(engine=engine, server_repo=repo, journal=journal, session_manager=mgr)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Subcase A: Stop accepted before confirm
            sid_a, _ = await _preflight_and_create_add(client, ip="10.0.6.1", command_id="t06-ca")
            snap_a = await _wait_for_snapshot(
                client, sid_a, lambda s: s["pending"] and s["pending"]["kind"] == "card"
            )
            wid_a = snap_a["pending"]["id"]
            assert (
                await client.post(
                    f"/sessions/{sid_a}/input",
                    json={"command_id": "t06-stop", "input": {"kind": "stop"}},
                )
            ).status_code == 200
            late_a = await client.post(
                f"/sessions/{sid_a}/input",
                json={"command_id": "t06-late-confirm-a", "input": {"kind": "confirm", "wait_id": wid_a}},
            )
            assert late_a.status_code == 409
            assert (await client.get(f"/sessions/{sid_a}")).json()["closed"]["reason"] == "stopped"

            # Subcase B: Replacement accepted before confirm
            sid_b, _ = await _preflight_and_create_add(client, ip="10.0.6.2", command_id="t06-cb")
            snap_b = await _wait_for_snapshot(
                client, sid_b, lambda s: s["pending"] and s["pending"]["kind"] == "card"
            )
            wid_b = snap_b["pending"]["id"]
            rep = await client.post(
                "/sessions",
                json={"mode": "work", "command_id": "t06-replace", "replace_session_id": sid_b},
            )
            assert rep.status_code == 200
            late_b = await client.post(
                f"/sessions/{sid_b}/input",
                json={"command_id": "t06-late-confirm-b", "input": {"kind": "confirm", "wait_id": wid_b}},
            )
            assert late_b.status_code == 409
            assert (await client.get(f"/sessions/{sid_b}")).json()["closed"]["reason"] == "new_chat"

        assert installer.install_calls == []
        assert repo.list_servers_public() == []

        # Subcase C: Intent save fails -> internal_error, host untouched, ZERO installer/rechecker calls!
        recheck_called = False

        class _CountingRechecker:
            async def recheck(
                self, credentials: TransportCredentials, supported_tags: Sequence[str]
            ) -> Any:
                nonlocal recheck_called
                _ = (credentials, supported_tags)
                recheck_called = True
                raise AssertionError("Rights rechecker must not be called when intent save fails")

        def _fail_create_intent(*_args: Any, **_kwargs: Any) -> Any:
            raise StorageUnavailableError("simulated disk full during intent write")

        monkeypatch.setattr(repo, "create_install_intent", _fail_create_intent)
        coord = InstallCommitCoordinator(
            servers=repo,
            journal=journal,
            installer=installer,
            rights_rechecker=_CountingRechecker(),
        )
        outcome = await coord.execute_confirmed_install(
            operation_id="op-t06-fail-intent",
            session_id="sess-t06-fail-intent",
            card_revision=1,
            manifest_spec=_host_only_manifest(),
            credentials=_make_creds(ip="10.0.6.3", operation_id="op-t06-fail-intent"),
            server_name="srv-fail",
            short_desc="Сервер со сбоем сохранения намерения",
            full_desc="Ubuntu 24.04",
            tags=("host",),
            tags_short_desc={"host": "Linux host"},
            tags_full_desc={"host": "Ubuntu 24.04"},
            inspected_on=date(2026, 12, 10),
        )
        assert outcome.close_reason == "internal_error"
        assert outcome.host_touched is False
        assert outcome.server_committed is False
        assert outcome.failure_step == "intent_saved"
        assert recheck_called is False
        assert installer.install_calls == []
        assert repo.list_servers_public() == []
    finally:
        await mgr.shutdown()
        close_logger_handlers(app_logger)
        engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T07: Concurrent Duplicate Confirm on Rev 3 + Post-Close Idempotency
# ---------------------------------------------------------------------------


async def test_u_p5_t07_concurrent_duplicate_confirm_and_post_close_idempotency(
    tmp_path: Path,
) -> None:
    """U-P5-T07: Concurrent duplicate confirm on rev 3 + post-close replay -> identical receipts, 1 install."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't07.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    spec = InstallManifestSpec(
        manifest_version="v0.4-min",
        supported_tags=("host", "docker"),
        required_sources=(
            RequiredSourceSpec(profile="host", src="cpu", kind="periodic", v="v0.4-min"),
            RequiredSourceSpec(profile="docker", src="containers", kind="periodic", v="v0.4-min"),
        ),
    )
    started = asyncio.Event()
    release = asyncio.Event()
    installer = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        install_started=started,
        install_release=release,
    )
    runner = LangGraphSessionRunner(add_graph=build_scripted_add_graph(_s07_add_config(manifest_spec=spec)))
    mgr = SessionManager(server_repo=repo, journal=journal, runner=runner, installer=installer)
    app = create_app(engine=engine, server_repo=repo, journal=journal, session_manager=mgr)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        sid, _, waits, _ = await _advance_to_rev3(client, ip="10.0.1.7", prefix="t07")
        rev3_wait = waits[3]
        resumes_before = runner.get_thread_stats(sid).resumes

        confirm_body = {
            "command_id": "t07-confirm-rev3",
            "input": {"kind": "confirm", "wait_id": rev3_wait},
        }
        r1, r2 = await asyncio.gather(
            client.post(f"/sessions/{sid}/input", json=confirm_body),
            client.post(f"/sessions/{sid}/input", json=confirm_body),
        )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json() == r2.json()

        await asyncio.wait_for(started.wait(), timeout=3.0)
        release.set()

        closed = await _wait_for_snapshot(client, sid, lambda s: s["closed"] is not None)
        assert closed["closed"]["reason"] == "added"
        assert runner.get_thread_stats(sid).resumes == resumes_before + 1
        assert len(installer.install_calls) == 1
        assert len(repo.list_servers_public()) == 1

        # Exact replay AFTER close in the same process returns the exact same receipt!
        r3 = await client.post(f"/sessions/{sid}/input", json=confirm_body)
        assert r3.status_code == 200
        assert r3.json() == r1.json()
        assert len(installer.install_calls) == 1

        # Same command_id with modified payload -> 409
        r_mod = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "t07-confirm-rev3",
                "input": {"kind": "decline", "wait_id": rev3_wait},
            },
        )
        assert r_mod.status_code == 409

        # New command_id targeting old rev-3 wait_id -> 409
        r_new_old = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "t07-fresh-cmd-old-wait",
                "input": {"kind": "confirm", "wait_id": rev3_wait},
            },
        )
        assert r_new_old.status_code == 409

    await mgr.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T08: Protected Install Barrier, 409 Guards & Pre-Commit Isolation
# ---------------------------------------------------------------------------


async def test_u_p5_t08_protected_install_barrier_409_and_precommit_isolation(
    tmp_path: Path,
) -> None:
    """U-P5-T08: Held installer -> Stop/replace 409, protected snapshot flags, pre-commit 404."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't08.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    future_id = "srv-future-t08"
    spec = _host_only_manifest()
    started = asyncio.Event()
    release = asyncio.Event()
    installer = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        install_started=started,
        install_release=release,
    )
    add_cfg = AddScriptConfig(
        server_name="srv-t08",
        short_desc="Тестовый сервер барьера установки",
        tags=("host",),
        tags_short_desc={"host": "Linux host"},
        tags_full_desc={"host": "Ubuntu 24.04"},
        manifest_spec=spec,
        fixed_server_id=future_id,
    )
    runner = LangGraphSessionRunner(add_graph=build_scripted_add_graph(add_cfg))
    mgr = SessionManager(server_repo=repo, journal=journal, runner=runner, installer=installer)
    app = create_app(engine=engine, server_repo=repo, journal=journal, session_manager=mgr)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        sid, _ = await _preflight_and_create_add(client, ip="10.0.8.1", command_id="t08-create")
        card_snap = await _wait_for_snapshot(
            client, sid, lambda s: s["pending"] and s["pending"]["kind"] == "card"
        )

        # Confirm -> enters protected install immediately
        r_conf = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "t08-confirm",
                "input": {"kind": "confirm", "wait_id": card_snap["pending"]["id"]},
            },
        )
        assert r_conf.status_code == 200
        await asyncio.wait_for(started.wait(), timeout=3.0)

        # Snapshot during protected install
        snap = (await client.get(f"/sessions/{sid}")).json()
        assert snap["mode"] == "add"
        assert snap["pending"] is None
        assert snap["closed"] is None
        assert snap["can_stop"] is False
        assert snap["current_status"] is not None
        assert snap["current_status"]["can_stop"] is False

        # Stop & replacement MUST both return 409!
        stop_res = await client.post(
            f"/sessions/{sid}/input",
            json={"command_id": "t08-stop", "input": {"kind": "stop"}},
        )
        assert stop_res.status_code == 409

        rep_res = await client.post(
            "/sessions",
            json={"mode": "work", "command_id": "t08-replace", "replace_session_id": sid},
        )
        assert rep_res.status_code == 409

        # Server reads remain non-blocking, and before commit future server is absent (404)!
        list_res = await client.get("/servers")
        assert list_res.status_code == 200
        assert list_res.json() == []

        detail_404 = await client.get(f"/servers/{future_id}")
        assert detail_404.status_code == 404
        assert detail_404.json() == {"code": "server_not_found"}

        # Release installer -> finishes cleanly with added & committed row
        release.set()
        done_snap = await _wait_for_snapshot(client, sid, lambda s: s["closed"] is not None)
        assert done_snap["closed"]["reason"] == "added"

        list_after = await client.get("/servers")
        assert list_after.status_code == 200
        assert [s["server_id"] for s in list_after.json()] == [future_id]
        detail_200 = await client.get(f"/servers/{future_id}")
        assert detail_200.status_code == 200
        assert detail_200.json()["server_name"] == "srv-t08"

    await mgr.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T09: Lost Commit Response on Committed Row + U01 Projections & SQL Check
# ---------------------------------------------------------------------------


async def test_u_p5_t09_lost_commit_response_reconciles_owned_row_and_u01_projections(
    tmp_path: Path,
) -> None:
    """U-P5-T09: Lost response after actual SQLite commit -> independent reconcile -> added, 0 comp, U01 SQL check."""
    db_path = tmp_path / "t09.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    spec = _host_only_manifest()
    installer = _ScriptedReconcilableInstaller(manifest_spec=spec)

    # Simulate commit succeeding durably in SQLite, then losing the response back to caller!
    def _commit_then_drop_response(servers: ServerRepository, intent: InstallIntent) -> Any:
        servers.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)
        raise StorageUnavailableError("Lost commit confirmation after durable SQLite commit.")

    coord = InstallCommitCoordinator(
        servers=repo,
        journal=journal,
        installer=installer,
        commit_hook=_commit_then_drop_response,
    )
    canary_key = "-----BEGIN OPENSSH PRIVATE KEY-----\nT09_SECRET_KEY_MARKER\n-----END OPENSSH PRIVATE KEY-----"
    outcome = await coord.execute_confirmed_install(
        operation_id="op-t09",
        session_id="sess-t09",
        card_revision=3,
        manifest_spec=spec,
        credentials=_make_creds(ip="10.0.9.10", user="deploy", ssh_key=canary_key, operation_id="op-t09"),
        server_name="acc-01",
        short_desc="Микросервисы бухгалтерии для расчёта зарплаты.",
        full_desc="Полное описание acc-01 для локального агента.",
        tags=("host", "unsupported:db"),
        tags_short_desc={"host": "Linux host", "unsupported:db": "PostgreSQL 16"},
        tags_full_desc={"host": "Full host details", "unsupported:db": "Full PG16 details"},
        inspected_on=date(2026, 12, 10),
        server_id="srv-t09",
    )

    assert outcome.close_reason == "added"
    assert outcome.server_committed is True
    assert outcome.compensated is False
    assert outcome.needs_reconciliation is False
    assert installer.compensate_calls == []
    assert len(installer.install_calls) == 1

    # Verify SQL column-level projections (ssh_key MUST NEVER appear in non-transport SELECTs!)
    executed_sql: list[str] = []

    def _capture_sql(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        executed_sql.append(statement)

    event.listen(engine, "before_cursor_execute", _capture_sql)
    try:
        orch = repo.list_orchestrator_projections()
        assert len(orch) == 1
        assert set(orch[0].keys()) == {
            "server-name",
            "ip",
            "user",
            "tags",
            "short-desc",
            "tags-short-desc",
        }
        assert orch[0]["server-name"] == "acc-01"
        assert orch[0]["short-desc"] == "Микросервисы бухгалтерии для расчёта зарплаты."

        local_proj = repo.get_local_agent_projection("srv-t09")
        assert local_proj.prompt_payload() == {
            "full-desc": "Полное описание acc-01 для локального агента.",
            "tags-full-desc": {"host": "Full host details", "unsupported:db": "Full PG16 details"},
        }

        app = create_app(engine=engine, server_repo=repo, journal=journal)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.get("/servers/srv-t09")
            assert resp.status_code == 200
            body = resp.json()
            assert set(body.keys()) == {"server_name", "ip", "short_desc", "tags", "tags_short_desc"}
            assert "T09_SECRET_KEY_MARKER" not in json.dumps(body)
            assert "Полное описание" not in json.dumps(body)
            assert "deploy" not in json.dumps(body)
    finally:
        event.remove(engine, "before_cursor_execute", _capture_sql)

    assert executed_sql
    assert all("ssh_key" not in sql.lower() for sql in executed_sql)
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T10: Definitive Commit Rollback -> Proven Absent -> Single Compensation
# ---------------------------------------------------------------------------


async def test_u_p5_t10_commit_rollback_reconciles_absent_and_compensates_once(
    tmp_path: Path,
) -> None:
    """U-P5-T10: Rolled-back commit -> independent reconcile proves absent -> compensate ONCE + journal residuals."""
    db_path = tmp_path / "t10.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    spec = _host_only_manifest()

    def _rolled_back_commit(servers: ServerRepository, intent: InstallIntent) -> Any:
        # Stage inside a transaction and explicitly roll it back before raising StorageUnavailableError.
        try:
            with immediate_transaction(servers.engine) as session:
                servers.commit_server_from_intent_in_session(
                    session, intent.operation_id, intent.server_id, ready_verified=True
                )
                raise RuntimeError("forced rollback before commit")
        except RuntimeError as exc:
            raise StorageUnavailableError("SQLite transaction rolled back.") from exc

    # Run 1: Clean compensation
    installer_clean = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        compensation_receipt=CompensationReceipt(outcome="cleaned", residual=()),
    )
    coord1 = InstallCommitCoordinator(
        servers=repo,
        journal=journal,
        installer=installer_clean,
        commit_hook=_rolled_back_commit,
    )
    out1 = await coord1.execute_confirmed_install(
        operation_id="op-t10-clean",
        session_id="sess-t10-clean",
        card_revision=1,
        manifest_spec=spec,
        credentials=_make_creds(ip="10.0.10.1", operation_id="op-t10-clean"),
        server_name="srv-t10a",
        short_desc="Сервер проверки отката",
        full_desc="Ubuntu 24.04",
        tags=("host",),
        tags_short_desc={"host": "Linux host"},
        tags_full_desc={"host": "Ubuntu 24.04"},
        inspected_on=date(2026, 12, 10),
        server_id="srv-t10-a",
    )
    assert out1.close_reason == "internal_error"
    assert out1.server_committed is False
    assert out1.compensated is True
    assert out1.compensation_outcome == "cleaned"
    assert out1.residual == ()
    assert out1.needs_reconciliation is False
    assert installer_clean.compensate_calls == [("op-t10-clean", "srv-t10-a")]
    assert repo.list_servers_public() == []

    # Run 2: Partial compensation with residuals logged in journal
    installer_partial = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        compensation_receipt=CompensationReceipt(
            outcome="partial",
            residual=("/etc/telegraf/telegraf.d/stackhand-op-t10-partial.conf",),
            detail="Failed to unlink leftover drop-in",
        ),
    )
    coord2 = InstallCommitCoordinator(
        servers=repo,
        journal=journal,
        installer=installer_partial,
        commit_hook=_rolled_back_commit,
    )
    out2 = await coord2.execute_confirmed_install(
        operation_id="op-t10-partial",
        session_id="sess-t10-partial",
        card_revision=1,
        manifest_spec=spec,
        credentials=_make_creds(ip="10.0.10.2", operation_id="op-t10-partial"),
        server_name="srv-t10b",
        short_desc="Сервер проверки частичного отката",
        full_desc="Ubuntu 24.04",
        tags=("host",),
        tags_short_desc={"host": "Linux host"},
        tags_full_desc={"host": "Ubuntu 24.04"},
        inspected_on=date(2026, 12, 10),
        server_id="srv-t10-b",
    )
    assert out2.close_reason == "internal_error"
    assert out2.compensated is True
    assert out2.compensation_outcome == "partial"
    assert out2.residual == ("/etc/telegraf/telegraf.d/stackhand-op-t10-partial.conf",)
    assert out2.needs_reconciliation is True
    assert installer_partial.compensate_calls == [("op-t10-partial", "srv-t10-b")]
    assert repo.list_servers_public() == []

    comp_events = [
        ev.payload
        for ev in journal.list_events(scope_kind="session", scope_id="sess-t10-partial", kind="add.step")
        if ev.payload.get("step") == "commit_compensate"
    ]
    assert len(comp_events) == 1
    assert comp_events[0]["outcome"] == "partial"
    assert comp_events[0]["residual"] == ["/etc/telegraf/telegraf.d/stackhand-op-t10-partial.conf"]
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T11: Foreign IP Conflict, Unsettled Tx, DB Outage -> ZERO Compensation
# ---------------------------------------------------------------------------


async def test_u_p5_t11_foreign_ip_unsettled_tx_and_db_outage_never_compensate(
    tmp_path: Path,
) -> None:
    """U-P5-T11: Foreign row at same IP, unsettled commit tx, and DB outage -> ZERO compensation & needs_reconciliation."""
    db_path = tmp_path / "t11.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    repo = ServerRepository(engine)
    fallback_log = tmp_path / "t11-fallback.jsonl"
    app_logger = configure_json_file_logger(fallback_log, logger_name="test.u_p5_t11.fallback")
    journal = JournalStore(engine, env="client", fallback_logger=app_logger)
    spec = _host_only_manifest()

    try:
        # Case (a): Foreign operation already commits a server at the SAME canonical IP 10.0.11.1
        # right before our commit runs -> foreign_conflict -> foreign row untouched, ZERO compensation!
        def _race_foreign_commit(servers: ServerRepository, intent: InstallIntent) -> Any:
            foreign = servers.create_install_intent(
                operation_id="op-foreign-winner",
                session_id="sess-foreign-winner",
                card_revision=1,
                manifest_version="v0.4-min",
                conn_ip=intent.ip,
                conn_user="other",
                ssh_key="-----BEGIN OPENSSH PRIVATE KEY-----\nFOREIGN_KEY\n-----END OPENSSH PRIVATE KEY-----",
                server_name="foreign-srv",
                short_desc="Чужой сервер по тому же IP",
                full_desc="Foreign server",
                tags=("host",),
                tags_short_desc={"host": "Linux host"},
                tags_full_desc={"host": "Linux"},
                inspected_on=date(2026, 12, 10),
                server_id="srv-foreign-winner",
            )
            servers.commit_server_from_intent(foreign.operation_id, foreign.server_id, ready_verified=True)
            raise DuplicateServerIPError(intent.ip)

        installer_a = _ScriptedReconcilableInstaller(manifest_spec=spec)
        coord_a = InstallCommitCoordinator(
            servers=repo,
            journal=journal,
            installer=installer_a,
            commit_hook=_race_foreign_commit,
        )
        out_a = await coord_a.execute_confirmed_install(
            operation_id="op-t11-ours-a",
            session_id="sess-t11-a",
            card_revision=1,
            manifest_spec=spec,
            credentials=_make_creds(ip="10.0.11.1", operation_id="op-t11-ours-a"),
            server_name="ours-srv",
            short_desc="Наш сервер",
            full_desc="Our server",
            tags=("host",),
            tags_short_desc={"host": "Linux host"},
            tags_full_desc={"host": "Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t11-ours-a",
        )
        assert out_a.close_reason == "internal_error"
        assert out_a.server_committed is False
        assert out_a.compensated is False
        assert out_a.needs_reconciliation is True
        assert installer_a.compensate_calls == []
        # Foreign row remains completely untouched!
        foreign_pub = repo.get_server_public("srv-foreign-winner")
        assert foreign_pub["server_name"] == "foreign-srv"

        # Case (b): Unsettled/in-flight commit transaction -> ZERO compensation, needs_reconciliation=True!
        def _unsettled_tx(_servers: ServerRepository, _intent: InstallIntent) -> Any:
            raise UnsettledCommitTransactionError("SQLite commit transaction is still unsettled.")

        installer_b = _ScriptedReconcilableInstaller(manifest_spec=spec)
        coord_b = InstallCommitCoordinator(
            servers=repo,
            journal=journal,
            installer=installer_b,
            commit_hook=_unsettled_tx,
        )
        out_b = await coord_b.execute_confirmed_install(
            operation_id="op-t11-ours-b",
            session_id="sess-t11-b",
            card_revision=1,
            manifest_spec=spec,
            credentials=_make_creds(ip="10.0.11.2", operation_id="op-t11-ours-b"),
            server_name="ours-b",
            short_desc="Сервер незавершённой транзакции",
            full_desc="Our server B",
            tags=("host",),
            tags_short_desc={"host": "Linux host"},
            tags_full_desc={"host": "Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t11-ours-b",
        )
        assert out_b.close_reason == "internal_error"
        assert out_b.compensated is False
        assert out_b.needs_reconciliation is True
        assert installer_b.compensate_calls == []
        err_b = journal.list_events(scope_kind="session", scope_id="sess-t11-b", kind="system.error")
        assert len(err_b) >= 1
        assert err_b[-1].payload["needs_reconciliation"] is True
        assert err_b[-1].payload["context"]["commit_tx_finished"] is False

        # Case (c): SQLite unavailable during commit + reconciliation -> ZERO compensation, JSON fallback log!
        outage_db = tmp_path / "t11_outage.sqlite"
        outage_engine = create_sqlite_engine(f"sqlite:///{outage_db}")
        create_schema(outage_engine)
        outage_repo = ServerRepository(outage_engine)
        outage_journal = JournalStore(outage_engine, env="client", fallback_logger=app_logger)
        canary_outage = "CANARY_T11_OUTAGE_KEY_4419"

        def _break_db_on_commit(servers: ServerRepository, _intent: InstallIntent) -> Any:
            servers.engine.dispose()
            # Corrupt/remove SQLite files and replace path with a directory so new connections fail!
            for suffix in ("", "-wal", "-shm"):
                p = Path(f"{outage_db}{suffix}")
                if p.exists():
                    p.unlink()
            outage_db.mkdir()
            raise StorageUnavailableError("SQLite storage became unreachable during commit.")

        installer_c = _ScriptedReconcilableInstaller(manifest_spec=spec)
        coord_c = InstallCommitCoordinator(
            servers=outage_repo,
            journal=outage_journal,
            installer=installer_c,
            commit_hook=_break_db_on_commit,
        )
        out_c = await coord_c.execute_confirmed_install(
            operation_id="op-t11-outage",
            session_id="sess-t11-c",
            card_revision=1,
            manifest_spec=spec,
            credentials=_make_creds(
                ip="10.0.11.3",
                ssh_key=f"-----BEGIN OPENSSH PRIVATE KEY-----\n{canary_outage}\n-----END OPENSSH PRIVATE KEY-----",
                operation_id="op-t11-outage",
            ),
            server_name="ours-c",
            short_desc="Сервер при отказе SQLite",
            full_desc="Our server C",
            tags=("host",),
            tags_short_desc={"host": "Linux host"},
            tags_full_desc={"host": "Linux"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t11-ours-c",
        )
        assert out_c.close_reason == "internal_error"
        assert out_c.compensated is False
        assert out_c.needs_reconciliation is True
        assert installer_c.compensate_calls == []

        log_text = fallback_log.read_text(encoding="utf-8")
        log_entries = [json.loads(line) for line in log_text.splitlines() if line.strip()]
        assert log_entries
        assert any(
            entry.get("event") == "system.error.fallback"
            and entry.get("needs_reconciliation") is True
            and entry.get("reason_code") == "storage_unavailable"
            and entry.get("fallback") is True
            and "seq" not in entry
            and "detail" not in entry
            and "context" not in entry
            for entry in log_entries
        )
        assert canary_outage not in log_text
        outage_engine.dispose()
    finally:
        close_logger_handlers(app_logger)
        engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T12: failed_clean, failed_residual & Real H04RightsRechecker via AsyncSSH
# ---------------------------------------------------------------------------


async def test_u_p5_t12_failed_clean_failed_residual_and_h04_revoked_rights(
    tmp_path: Path,
) -> None:
    """U-P5-T12: failed_clean, failed_residual, and real H04RightsRechecker revoked sudo -> install_failed."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't12.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")
    spec = _host_only_manifest()

    # Subcase A: failed_clean
    inst_clean = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        install_receipt=InstallReceipt(
            operation_id="op-t12-clean",
            server_id="srv-t12-clean",
            outcome="failed_clean",
            applied=("prepare_dir", "write_config"),
            residual=(),
            failure_step="validate_config",
        ),
    )
    out_clean = await InstallCommitCoordinator(
        servers=repo, journal=journal, installer=inst_clean
    ).execute_confirmed_install(
        operation_id="op-t12-clean",
        session_id="sess-t12-clean",
        card_revision=1,
        manifest_spec=spec,
        credentials=_make_creds(ip="10.0.12.1", operation_id="op-t12-clean"),
        server_name="srv-clean",
        short_desc="Сбой с чистым откатом",
        full_desc="Ubuntu 24.04",
        tags=("host",),
        tags_short_desc={"host": "Linux host"},
        tags_full_desc={"host": "Ubuntu 24.04"},
        inspected_on=date(2026, 12, 10),
        server_id="srv-t12-clean",
    )
    assert out_clean.close_reason == "install_failed"
    assert out_clean.server_committed is False
    assert out_clean.residual == ()
    assert out_clean.failure_step == "validate_config"

    # Subcase B: failed_residual
    inst_res = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        install_receipt=InstallReceipt(
            operation_id="op-t12-res",
            server_id="srv-t12-res",
            outcome="failed_residual",
            applied=("write_config", "start_service"),
            residual=("/etc/telegraf/telegraf.d/stackhand.conf",),
            failure_step="verify_ready",
        ),
    )
    out_res = await InstallCommitCoordinator(
        servers=repo, journal=journal, installer=inst_res
    ).execute_confirmed_install(
        operation_id="op-t12-res",
        session_id="sess-t12-res",
        card_revision=1,
        manifest_spec=spec,
        credentials=_make_creds(ip="10.0.12.2", operation_id="op-t12-res"),
        server_name="srv-res",
        short_desc="Сбой с остатками",
        full_desc="Ubuntu 24.04",
        tags=("host",),
        tags_short_desc={"host": "Linux host"},
        tags_full_desc={"host": "Ubuntu 24.04"},
        inspected_on=date(2026, 12, 10),
        server_id="srv-t12-res",
    )
    assert out_res.close_reason == "install_failed"
    assert out_res.server_committed is False
    assert out_res.residual == ("/etc/telegraf/telegraf.d/stackhand.conf",)
    assert "остались компоненты" in out_res.user_message
    assert "/etc/telegraf/telegraf.d/stackhand.conf" in out_res.user_message

    res_steps = [
        ev.payload
        for ev in journal.list_events(scope_kind="session", scope_id="sess-t12-res", kind="add.step")
        if ev.payload.get("step") == "install" and ev.payload.get("outcome") == "failed_residual"
    ]
    assert len(res_steps) == 1
    assert res_steps[0]["failure_step"] == "verify_ready"
    assert res_steps[0]["applied"] == ["write_config", "start_service"]
    assert res_steps[0]["residual"] == ["/etc/telegraf/telegraf.d/stackhand.conf"]

    # Subcase C: Real H04RightsRechecker over FixtureHost AsyncSSH when sudo right is revoked!
    async with FixtureHost(allowed_user="ops") as ssh_host:
        ssh_host.exact_commands["/usr/bin/id -u"] = (0, "1000\n", "")
        ssh_host.exact_commands[
            "/usr/bin/sudo -k -n -l -u root -- /usr/local/libexec/stackhand-h05-probe apply host"
        ] = (1, "", "sudo: a password is required\n")

        known_hosts_path = ssh_host.known_hosts_path
        raw_key = ssh_host.user_key.export_private_key().decode("utf-8")
        key_line = next(
            ln.strip() for ln in raw_key.splitlines() if ln.strip() and not ln.startswith("-----")
        )

        rechecker = H04RightsRechecker(
            known_hosts=known_hosts_path,
            policies=ProfileInstallPolicies(
                host=InstallPolicy(
                    steps=(("/usr/local/libexec/stackhand-h05-probe", "apply", "host"),),
                    run_as="root",
                )
            ),
            port=ssh_host.port,
            retry_delay_s=0.0,
        )
        inst_never = _ScriptedReconcilableInstaller(manifest_spec=spec)
        out_revoked = await InstallCommitCoordinator(
            servers=repo,
            journal=journal,
            installer=inst_never,
            rights_rechecker=rechecker,
        ).execute_confirmed_install(
            operation_id="op-t12-revoked",
            session_id="sess-t12-revoked",
            card_revision=1,
            manifest_spec=spec,
            credentials=_make_creds(
                ip="127.0.0.1",
                user="ops",
                ssh_key=raw_key,
                operation_id="op-t12-revoked",
            ),
            server_name="srv-revoked",
            short_desc="Отозваны права sudo",
            full_desc="Ubuntu 24.04",
            tags=("host",),
            tags_short_desc={"host": "Linux host"},
            tags_full_desc={"host": "Ubuntu 24.04"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t12-revoked",
        )
        assert out_revoked.close_reason == "install_failed"
        assert out_revoked.failure_step == "recheck_rights"
        assert out_revoked.host_touched is False
        assert out_revoked.server_committed is False
        assert inst_never.install_calls == []
        assert key_line not in out_revoked.user_message

    assert repo.list_servers_public() == []
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T13: Strict Receipt Validation & Reconciliation Matrix (+ RD-005 Timeouts)
# ---------------------------------------------------------------------------


async def test_u_p5_t13_receipt_validation_and_reconciliation_matrix(tmp_path: Path) -> None:
    """U-P5-T13: Strict receipt validation (foreign ID, missing web/api input, new_write=False, timeout) & reconciliation."""
    # Verify RD-005 authoritative timeouts
    assert DEFAULT_INSTALL_TIMEOUT_S == 120.0
    assert DEFAULT_ROLLBACK_TIMEOUT_S == 60.0
    assert DEFAULT_UNINSTALL_TIMEOUT_S == 60.0

    spec = _portal_web_manifest("v0.4-min")
    op_id = "op-t13"
    srv_id = "srv-t13"

    # 1. Foreign server_id / operation_id rejected
    foreign_res = validate_install_receipt(
        InstallReceipt(
            operation_id=op_id,
            server_id="srv-OTHER",
            outcome="ready",
            records=_ready_records_for(spec),
        ),
        expected_operation_id=op_id,
        expected_server_id=srv_id,
        manifest_spec=spec,
    )
    assert foreign_res.valid is False
    assert foreign_res.effective_outcome == "unknown"
    assert foreign_res.needs_reconciliation is True

    # 2. Missing mandatory web source (only host present) rejected
    only_host_res = validate_install_receipt(
        InstallReceipt(
            operation_id=op_id,
            server_id=srv_id,
            outcome="ready",
            records=(
                {
                    "profile": "host",
                    "src": "cpu",
                    "kind": "periodic",
                    "v": "v0.4-min",
                    "observed": "2026-12-10T06:00:00Z",
                    "new_write": True,
                },
            ),
        ),
        expected_operation_id=op_id,
        expected_server_id=srv_id,
        manifest_spec=spec,
    )
    assert only_host_res.valid is False
    assert only_host_res.effective_outcome == "unknown"
    assert len(only_host_res.missing_sources) == 2

    # 3. Duplicate input="front" cannot satisfy input="api" on site="portal"!
    dup_front_res = validate_install_receipt(
        InstallReceipt(
            operation_id=op_id,
            server_id=srv_id,
            outcome="ready",
            records=(
                {
                    "profile": "host",
                    "src": "cpu",
                    "kind": "periodic",
                    "v": "v0.4-min",
                    "observed": "2026-12-10T06:00:00Z",
                    "new_write": True,
                },
                {
                    "profile": "web",
                    "src": "access",
                    "kind": "event",
                    "v": "v0.4-min",
                    "site": "portal",
                    "input": "front",
                    "observed": "2026-12-10T06:00:01Z",
                    "new_write": True,
                },
                {
                    "profile": "web",
                    "src": "access",
                    "kind": "event",
                    "v": "v0.4-min",
                    "site": "portal",
                    "input": "front",
                    "observed": "2026-12-10T06:00:02Z",
                    "new_write": True,
                },
            ),
        ),
        expected_operation_id=op_id,
        expected_server_id=srv_id,
        manifest_spec=spec,
    )
    assert dup_front_res.valid is False
    assert dup_front_res.effective_outcome == "unknown"
    assert any("input=api" in item for item in dup_front_res.missing_sources)

    # 4. new_write=False (old logger evidence) rejected; non-bool new_write=1 rejected; naive observed rejected
    old_write_records = list(_ready_records_for(spec))
    old_write_records[2] = {**old_write_records[2], "new_write": False}
    assert (
        validate_install_receipt(
            InstallReceipt(operation_id=op_id, server_id=srv_id, outcome="ready", records=tuple(old_write_records)),
            expected_operation_id=op_id,
            expected_server_id=srv_id,
            manifest_spec=spec,
        ).valid
        is False
    )

    naive_records = list(_ready_records_for(spec))
    naive_records[0] = {**naive_records[0], "observed": "2026-12-10T06:00:00"}
    assert (
        validate_install_receipt(
            InstallReceipt(operation_id=op_id, server_id=srv_id, outcome="ready", records=tuple(naive_records)),
            expected_operation_id=op_id,
            expected_server_id=srv_id,
            manifest_spec=spec,
        ).valid
        is False
    )

    # 5. Ready with failure_step or non-empty residual rejected
    assert (
        validate_install_receipt(
            InstallReceipt(
                operation_id=op_id,
                server_id=srv_id,
                outcome="ready",
                records=_ready_records_for(spec),
                failure_step="unexpected_step",
            ),
            expected_operation_id=op_id,
            expected_server_id=srv_id,
            manifest_spec=spec,
        ).valid
        is False
    )

    # 6. Coordinator reconciliation matrix on unknown / incomplete / timed-out receipts
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't13.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    async def _run_case(
        case_id: str,
        ip: str,
        installer: _ScriptedReconcilableInstaller,
        *,
        install_timeout_s: float = DEFAULT_INSTALL_TIMEOUT_S,
    ) -> Any:
        coord = InstallCommitCoordinator(
            servers=repo,
            journal=journal,
            installer=installer,
            install_timeout_s=install_timeout_s,
        )
        return await coord.execute_confirmed_install(
            operation_id=f"op-{case_id}",
            session_id=f"sess-{case_id}",
            card_revision=1,
            manifest_spec=spec,
            credentials=_make_creds(ip=ip, operation_id=f"op-{case_id}"),
            server_name=f"srv-{case_id}",
            short_desc="Веб-сервер портала",
            full_desc="Ubuntu 24.04 + nginx portal",
            tags=("host", "web"),
            tags_short_desc={"host": "Linux host", "web": "Portal nginx"},
            tags_full_desc={"host": "Ubuntu", "web": "Portal"},
            inspected_on=date(2026, 12, 10),
            server_id=f"srv-{case_id}",
        )

    # (a) unknown -> reconcile confirms valid ready -> 1 commit + added (1 install call only!)
    inst_rec_ready = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        install_receipt=InstallReceipt(
            operation_id="op-rec-ready",
            server_id="srv-rec-ready",
            outcome="unknown",
            failure_step="verify_timeout",
        ),
        reconcile_receipt=InstallReceipt(
            operation_id="op-rec-ready",
            server_id="srv-rec-ready",
            outcome="ready",
            records=_ready_records_for(spec),
            applied=("write_config", "start_service", "verify_ready"),
        ),
    )
    res_ready = await _run_case("rec-ready", "10.0.13.1", inst_rec_ready)
    assert res_ready.close_reason == "added"
    assert res_ready.server_committed is True
    assert len(inst_rec_ready.install_calls) == 1
    assert len(inst_rec_ready.reconcile_calls) == 1
    assert inst_rec_ready.compensate_calls == []

    # (b) incomplete receipt -> reconcile confirms failed_clean -> install_failed, 0 commit
    inst_rec_fail = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        install_receipt=InstallReceipt(
            operation_id="op-rec-fail",
            server_id="srv-rec-fail",
            outcome="ready",
            records=(),  # incomplete!
        ),
        reconcile_receipt=InstallReceipt(
            operation_id="op-rec-fail",
            server_id="srv-rec-fail",
            outcome="failed_clean",
            failure_step="verify_ready",
            residual=(),
        ),
    )
    res_fail = await _run_case("rec-fail", "10.0.13.2", inst_rec_fail)
    assert res_fail.close_reason == "install_failed"
    assert res_fail.server_committed is False
    assert len(inst_rec_fail.install_calls) == 1
    assert len(inst_rec_fail.reconcile_calls) == 1
    assert inst_rec_fail.compensate_calls == []

    # (c) foreign receipt + reconcile stays unknown -> internal_error + needs_reconciliation, 0 commit, 0 auto-clean
    inst_rec_uncertain = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        install_receipt=InstallReceipt(
            operation_id="op-WRONG",
            server_id="srv-WRONG",
            outcome="ready",
            records=_ready_records_for(spec),
        ),
        reconcile_receipt=InstallReceipt(
            operation_id="op-rec-uncertain",
            server_id="srv-rec-uncertain",
            outcome="unknown",
            failure_step="host_unreachable",
        ),
    )
    res_uncertain = await _run_case("rec-uncertain", "10.0.13.3", inst_rec_uncertain)
    assert res_uncertain.close_reason == "internal_error"
    assert res_uncertain.server_committed is False
    assert res_uncertain.needs_reconciliation is True
    assert inst_rec_uncertain.compensate_calls == []

    # (d) install timeout -> downgraded to unknown -> reconciles without retrying install or auto-cleaning!
    inst_timeout = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        install_sleep_s=0.3,
        reconcile_receipt=InstallReceipt(
            operation_id="op-rec-timeout",
            server_id="srv-rec-timeout",
            outcome="unknown",
            failure_step="install_timeout",
        ),
    )
    res_timeout = await _run_case(
        "rec-timeout", "10.0.13.4", inst_timeout, install_timeout_s=0.04
    )
    assert res_timeout.close_reason == "internal_error"
    assert res_timeout.needs_reconciliation is True
    assert len(inst_timeout.install_calls) == 1
    assert len(inst_timeout.reconcile_calls) == 1
    assert inst_timeout.compensate_calls == []

    # Only the confirmed-ready server was committed!
    assert [s["server_id"] for s in repo.list_servers_public()] == ["srv-rec-ready"]
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P5-T14: Process Restart Mid-Install -> Post-Restart Reconciliation & Archive
# ---------------------------------------------------------------------------


async def test_u_p5_t14_process_restart_reconciliation_and_archive_recovery(
    tmp_path: Path,
) -> None:
    """U-P5-T14: Process crash mid-install -> post-restart reconcile without new install, read-only archive."""
    db_path = tmp_path / "t14.sqlite"
    spec = _host_only_manifest()
    started = asyncio.Event()
    never_release = asyncio.Event()

    # --- Process 1: Start add session, confirm card, persist intent, crash mid-install ---
    engine1 = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine1)
    repo1 = ServerRepository(engine1)
    journal1 = JournalStore(engine1, env="client")
    installer1 = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        install_started=started,
        install_release=never_release,
    )
    add_cfg = AddScriptConfig(
        server_name="srv-t14",
        short_desc="Сервер прерванной установки",
        tags=("host",),
        tags_short_desc={"host": "Linux host"},
        tags_full_desc={"host": "Ubuntu 24.04"},
        manifest_spec=spec,
        fixed_server_id="srv-t14-id",
    )
    runner1 = LangGraphSessionRunner(add_graph=build_scripted_add_graph(add_cfg))
    mgr1 = SessionManager(server_repo=repo1, journal=journal1, runner=runner1, installer=installer1)
    app1 = create_app(engine=engine1, server_repo=repo1, journal=journal1, session_manager=mgr1)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app1),
        base_url="http://testserver",
    ) as client1:
        old_sid, op_id = await _preflight_and_create_add(client1, ip="10.0.14.1", command_id="t14-create")
        card_snap = await _wait_for_snapshot(
            client1, old_sid, lambda s: s["pending"] and s["pending"]["kind"] == "card"
        )
        assert (
            await client1.post(
                f"/sessions/{old_sid}/input",
                json={
                    "command_id": "t14-confirm",
                    "input": {"kind": "confirm", "wait_id": card_snap["pending"]["id"]},
                },
            )
        ).status_code == 200
        await asyncio.wait_for(started.wait(), timeout=3.0)

    # Simulate abrupt process exit mid-install (cancels task without fabricating session.closed!)
    await mgr1.shutdown()
    engine1.dispose()

    # --- Process 2: Brand-new app/manager over the SAME file-backed SQLite DB ---
    engine2 = create_sqlite_engine(f"sqlite:///{db_path}")
    repo2 = ServerRepository(engine2)
    journal2 = JournalStore(engine2, env="client")
    add_reqs = journal2.list_request_records(session_id=old_sid)
    assert len(add_reqs) == 1
    install_op_id = add_reqs[0].operation_id
    assert install_op_id is not None
    assert install_op_id != op_id
    assert add_reqs[0].preflight_operation_id == op_id
    installer2 = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        reconcile_receipt=InstallReceipt(
            operation_id=install_op_id,
            server_id="srv-t14-id",
            outcome="ready",
            records=_ready_records_for(spec),
            applied=("write_config", "start_service", "verify_ready"),
        ),
    )
    coord2 = InstallCommitCoordinator(servers=repo2, journal=journal2, installer=installer2)

    # Reconcile interrupted intent by BOTH operation_id and server_id with ZERO new install!
    rec_outcome = await coord2.reconcile_interrupted_intent(install_op_id)
    assert rec_outcome.operation_id == install_op_id
    assert rec_outcome.server_id == "srv-t14-id"
    assert rec_outcome.install_started is False
    assert rec_outcome.resolved_outcome == "added"
    assert rec_outcome.needs_reconciliation is False
    assert installer2.install_calls == []
    assert installer2.reconcile_calls == [(install_op_id, "srv-t14-id")]

    mgr2 = SessionManager(server_repo=repo2, journal=journal2, installer=installer2)
    app2 = create_app(engine=engine2, server_repo=repo2, journal=journal2, session_manager=mgr2)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app2),
        base_url="http://testserver",
    ) as client2:
        # Registry shows no active session; old session is archive-only
        reg = (await client2.get("/sessions")).json()
        assert reg["active_session_id"] is None
        assert any(s["session_id"] == old_sid for s in reg["sessions"])

        # Archive snapshot is read-only with closed=null, saved card preserved, NO status events!
        archive = (await client2.get(f"/sessions/{old_sid}")).json()
        assert archive["closed"] is None
        assert archive["pending"] is None
        assert archive["can_stop"] is False
        assert archive["current_status"] is None
        assert any(e["data"]["kind"] == "card" for e in archive["events"])
        assert not any(e["data"]["kind"] == "status" for e in archive["events"])

        # Input to archived session is rejected (409), never restarts install
        rej = await client2.post(
            f"/sessions/{old_sid}/input",
            json={"command_id": "t14-stale-after-restart", "input": {"kind": "stop"}},
        )
        assert rej.status_code == 409
        assert installer2.install_calls == []

        # Opening a fresh work chat starts cleanly!
        new_chat = await client2.post(
            "/sessions",
            json={"mode": "work", "command_id": "t14-new-work"},
        )
        assert new_chat.status_code == 200
        assert new_chat.json()["session_id"] != old_sid

    await mgr2.shutdown()
    engine2.dispose()


# ---------------------------------------------------------------------------
# U-P5-T15: Local Contract Simulation (Real E07 VM + H13/H14/A12 Deferred to U-P7)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "include_web", "expected_reason"),
    [
        ("web/apache", True, "added"),
        ("web/nginx", True, "added"),
        ("web/apache", False, "internal_error"),
        ("unknown", False, "internal_error"),
    ],
)
async def test_confirmed_install_matches_toolkit_profiles(
    tmp_path: Path, tag: str, include_web: bool, expected_reason: str
) -> None:
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'profiles.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval", series_id="toolkit-profiles")
    spec = _portal_web_manifest() if include_web else _host_only_manifest()
    installer = _ScriptedReconcilableInstaller(manifest_spec=spec)
    tags = ("host", tag)
    descriptions = {tag: tag for tag in tags}
    outcome = await InstallCommitCoordinator(
        servers=repo, journal=journal, installer=installer
    ).execute_confirmed_install(
        operation_id="op-profiles",
        session_id="sess-profiles",
        card_revision=1,
        manifest_spec=spec,
        credentials=_make_creds(ip="10.0.15.1", operation_id="op-profiles"),
        server_name="toolkit-test",
        short_desc="Toolkit test",
        full_desc="Toolkit profile test",
        tags=tags,
        tags_short_desc=descriptions,
        tags_full_desc=descriptions,
        inspected_on=date(2026, 12, 10),
        server_id="srv-profiles",
    )

    assert outcome.close_reason == expected_reason
    if expected_reason == "added":
        assert installer.install_calls == [("op-profiles", "srv-profiles")]
        server = repo.get_server_public(outcome.server_id)
        assert tuple(server["tags"]) == tags
    else:
        assert not installer.install_calls
        assert repo.list_servers_public() == []
    engine.dispose()


async def test_u_p5_t15_contract_simulation_clean_install_and_rollback(tmp_path: Path) -> None:
    """U-P5-T15 (Contract Simulation): Clean multi-input install -> 1 row -> removal; post-config failure -> 0 rows/residuals.

    NOTE: Real E07 VM execution with live H13/H14/A12 binaries is explicitly deferred to Phase U-P7
    (pending H-P6 and A-06 merges and E07 VM provisioning).
    """
    db_path = tmp_path / "t15_sim.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval", series_id="u-p5-t15-contract-sim")
    spec = _portal_web_manifest("v0.4-min")

    # Run 1: Clean success with new_write=True for every mandatory source/site/input and empty residual
    inst_ok = _ScriptedReconcilableInstaller(manifest_spec=spec)
    out_ok = await InstallCommitCoordinator(
        servers=repo, journal=journal, installer=inst_ok
    ).execute_confirmed_install(
        operation_id="op-t15-run1",
        session_id="sess-t15-run1",
        card_revision=1,
        manifest_spec=spec,
        credentials=_make_creds(ip="10.0.15.1", operation_id="op-t15-run1"),
        server_name="vm-e07",
        short_desc="Стендовый сервер портала E07",
        full_desc="Ubuntu 24.04 + nginx portal front/api",
        tags=("host", "web"),
        tags_short_desc={"host": "Linux host", "web": "Portal nginx"},
        tags_full_desc={"host": "Ubuntu 24.04", "web": "Portal nginx front+api"},
        inspected_on=date(2026, 12, 10),
        server_id="srv-t15-run1",
    )
    assert out_ok.close_reason == "added"
    assert out_ok.operation_id == "op-t15-run1"
    assert out_ok.server_id == "srv-t15-run1"
    assert out_ok.residual == ()
    assert out_ok.server_committed is True
    assert len(repo.list_servers_public()) == 1

    # Clean removal (simulating H14 uninstall before second clean run)
    deleted = repo.delete_server("srv-t15-run1")
    assert deleted.server_id == "srv-t15-run1"
    assert repo.list_servers_public() == []

    # Run 2: Failure after config write -> clean rollback -> 0 DB rows & 0 residuals
    inst_fail = _ScriptedReconcilableInstaller(
        manifest_spec=spec,
        install_receipt=InstallReceipt(
            operation_id="op-t15-run2",
            server_id="srv-t15-run2",
            outcome="failed_clean",
            applied=("write_config", "rollback_config"),
            residual=(),
            failure_step="start_service",
        ),
    )
    out_fail = await InstallCommitCoordinator(
        servers=repo, journal=journal, installer=inst_fail
    ).execute_confirmed_install(
        operation_id="op-t15-run2",
        session_id="sess-t15-run2",
        card_revision=1,
        manifest_spec=spec,
        credentials=_make_creds(ip="10.0.15.1", operation_id="op-t15-run2"),
        server_name="vm-e07",
        short_desc="Стендовый сервер портала E07",
        full_desc="Ubuntu 24.04 + nginx portal front/api",
        tags=("host", "web"),
        tags_short_desc={"host": "Linux host", "web": "Portal nginx"},
        tags_full_desc={"host": "Ubuntu 24.04", "web": "Portal nginx front+api"},
        inspected_on=date(2026, 12, 10),
        server_id="srv-t15-run2",
    )
    assert out_fail.close_reason == "install_failed"
    assert out_fail.server_committed is False
    assert out_fail.residual == ()
    assert repo.list_servers_public() == []
    engine.dispose()

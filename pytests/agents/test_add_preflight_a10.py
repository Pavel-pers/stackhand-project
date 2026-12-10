"""Phase A-05 tests for Check Row 1 & Invariant 1 (A10 preflight admission & SSH key protection).

Verifies through REAL merged U-P3/U-P4 FastAPI `create_app` + `H04PreflightChecker` +
`ServerRepository` + `SessionManager` + `LangGraphSessionRunner(add_graph=build_add_graph(deps))`:
- Duplicate IP with a DIFFERENT SSH account is rejected BEFORE any SSH attempt (409), preserving
  the existing active work chat and producing 0 model calls.
- Unreachable SSH retries up to 2 attempts with a 5 s pause (verified on real `HostReader` /
  `H04PreflightChecker`), rejects on form (422) without key leakage, preserves active chat, 0 model calls.
- Insufficient install rights (missing passwordless sudo on an applicable profile, e.g. `web`)
  rejects on form (422), preserves active chat, 0 model calls, 0 host writes.
- Direct `compile_add_graph` guard refuses unadmitted / rejected forms and rejects any SSH private key
  fields passed in LangGraph initial state with 0 model calls.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from pytests.handles._ssh_fixture import FixtureHost, get_unused_localhost_port
from stackhand.agents import (
    AddGraphDeps,
    FormNotAdmittedError,
    InvalidStateError,
    build_add_graph,
    compile_add_graph,
)
from stackhand.app.api import create_app
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.preflight import H04PreflightChecker
from stackhand.app.schemas import CreateSessionRequest
from stackhand.app.sessions import SessionManager
from stackhand.handles import Connection, HostReader
from stackhand.inference import TurnRunner

from .helpers_a05 import (
    configure_inspection_host,
    get_real_qwen38_gate,
    make_a05_client,
    make_add_connection_factory,
    make_add_host_context_factory,
    make_fixture_preflight_checker,
    make_sqlite_env,
    seed_server_for_fixture_host,
    step_utc_clock,
)


async def test_row01_duplicate_ip_different_user_rejected_before_ssh_preserves_active_chat(
    tmp_path: Path,
) -> None:
    """Row 1a: Duplicate IP with a different SSH account is rejected BEFORE SSH; active chat preserved, 0 model calls."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row01_dup_ip.sqlite")
    async with FixtureHost(allowed_user="ops-new") as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-existing-1",
                session_id="sess-existing-1",
                server_id="srv-existing-1",
                server_name="Кафе Тверская 12",
                ip="192.0.2.40",
                short_desc="Кассовый сервер кафе на Тверской, 12",
                full_desc="Linux-сервер кассы на Тверской, 12.",
                tags=("host",),
                override_user="ops-old",
            )

            # 0 scripted steps -> any unexpected model call immediately fails!
            client = make_a05_client([], fixture_ref="row01-dup-ip")
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=step_utc_clock())
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            # Open an active work chat BEFORE form submission — must stay active after rejection!
            work_receipt = await mgr.create_session(
                CreateSessionRequest(command_id="cmd-work-active", mode="work")
            )
            active_work_sid = work_receipt.session_id

            preflight_checker = make_fixture_preflight_checker(host)
            app = create_app(
                engine=engine,
                server_repo=repo,
                journal=journal,
                session_manager=mgr,
                preflight_checker=preflight_checker,
            )

            secret_key = host.user_key.export_private_key().decode("utf-8")
            host.reset_audit()

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
                resp = await http.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": "192.0.2.40",
                        "conn-user": "ops-new",  # DIFFERENT account on SAME canonical IP!
                        "conn-ssh-key": secret_key,
                        "description": "Повторный IP с другой учёткой",
                    },
                )

            assert resp.status_code == 409
            body = resp.json()
            assert body["code"] == "duplicate_ip"
            assert "IP" in body["message"]
            assert secret_key not in resp.text

            # Duplicate detected STRICTLY BEFORE any SSH connection attempt!
            assert len(host.auth_attempts) == 0
            assert len(host.commands) == 0
            assert len(host.write_operations) == 0

            # Existing active work chat preserved untouched; zero model calls!
            assert mgr.active_session_id == active_work_sid
            snap = await mgr.get_snapshot(active_work_sid)
            assert snap.closed is None
            assert snap.pending is not None and snap.pending.kind == "prompt"
            assert len(client.snapshots) == 0
            client.assert_complete()
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row01_ssh_unreachable_two_attempts_five_sec_delay_preserves_chat_zero_model_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Row 1b: Unreachable SSH attempts twice with 5 s pause -> form 422, active chat preserved, 0 model calls."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row01_ssh_unreachable.sqlite")
    async with FixtureHost() as host:
        try:
            unused_port = get_unused_localhost_port()
            sleep_calls: list[float] = []
            connect_calls: list[tuple[str, int]] = []

            real_sleep = asyncio.sleep

            async def _record_sleep(delay: float, *args: Any, **kwargs: Any) -> Any:
                sleep_calls.append(float(delay))
                # Do not stall test suite for 5 real seconds; record exact canonical 5.0 s pause!
                return await real_sleep(0.0)

            monkeypatch.setattr("stackhand.handles.ssh.asyncio.sleep", _record_sleep)

            def _reader_factory(conn: Connection, delay: float) -> HostReader:
                connect_calls.append((conn.host, unused_port))
                mapped = Connection(
                    host="127.0.0.1",
                    user=conn.user,
                    private_key=conn.private_key,
                    known_hosts=conn.known_hosts,
                    port=unused_port,
                )
                return HostReader(mapped, retry_delay_s=delay)

            # Use canonical 5.0 s retry_delay_s on real H04PreflightChecker!
            preflight_checker = H04PreflightChecker(
                known_hosts=str(host.known_hosts_path),
                port=unused_port,
                timeout_s=20.0,
                retry_delay_s=5.0,
                reader_factory=_reader_factory,
            )

            client = make_a05_client([], fixture_ref="row01-ssh-down")
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=step_utc_clock())
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host, port_override=unused_port),
                host_runtime_context_factory=make_add_host_context_factory(),
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            work_receipt = await mgr.create_session(
                CreateSessionRequest(command_id="cmd-work-keep", mode="work")
            )
            active_work_sid = work_receipt.session_id

            app = create_app(
                engine=engine,
                server_repo=repo,
                journal=journal,
                session_manager=mgr,
                preflight_checker=preflight_checker,
            )
            secret_key = host.user_key.export_private_key().decode("utf-8")

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
                resp = await http.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": "192.0.2.41",
                        "conn-user": host.allowed_user,
                        "conn-ssh-key": secret_key,
                        "description": "Недоступный сервер",
                    },
                )

            assert resp.status_code == 422
            body = resp.json()
            assert body["code"] == "preflight_failed"
            assert "SSH" in body["message"]
            assert secret_key not in resp.text

            # Verify exact canonical 2-attempt retry with 5.0 s pause!
            assert sleep_calls == [5.0]
            assert len(connect_calls) == 1

            # Active chat preserved; 0 model calls; 0 servers added.
            assert mgr.active_session_id == active_work_sid
            assert len(repo.list_servers_public()) == 0
            assert len(client.snapshots) == 0
            client.assert_complete()
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row01_insufficient_install_rights_rejected_preserves_chat_zero_model_calls(
    tmp_path: Path,
) -> None:
    """Row 1c: Missing sudo install rights on applicable `web` profile -> 422 reason on form, active chat kept, 0 model calls."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row01_rights_denied.sqlite")
    async with FixtureHost() as host:
        try:
            # Active nginx detected as applicable web service, but sudo ONLY allows `host` (NOT `web`)!
            configure_inspection_host(
                host,
                packages=(("nginx", "1.18.0"),),
                services_lines=("nginx.service loaded active running Nginx HTTP Server",),
                nginx_active=True,
                allowed_profiles=("host",),  # `web` install step intentionally NOT granted!
            )

            client = make_a05_client([], fixture_ref="row01-no-web-rights")
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=step_utc_clock())
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            work_receipt = await mgr.create_session(
                CreateSessionRequest(command_id="cmd-work-keep-2", mode="work")
            )
            active_work_sid = work_receipt.session_id

            preflight_checker = make_fixture_preflight_checker(host)
            app = create_app(
                engine=engine,
                server_repo=repo,
                journal=journal,
                session_manager=mgr,
                preflight_checker=preflight_checker,
            )
            secret_key = host.user_key.export_private_key().decode("utf-8")

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
                resp = await http.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": "192.0.2.42",
                        "conn-user": host.allowed_user,
                        "conn-ssh-key": secret_key,
                        "description": "Веб-сервер без прав на профиль web",
                    },
                )

            assert resp.status_code == 422
            body = resp.json()
            assert body["code"] == "preflight_failed"
            assert "прав" in body["message"].lower() or "sudo" in body["message"].lower()
            assert secret_key not in resp.text

            # Verify zero host mutations, active work chat preserved, 0 model calls!
            assert len(host.write_operations) == 0
            assert mgr.active_session_id == active_work_sid
            assert len(repo.list_servers_public()) == 0
            assert len(client.snapshots) == 0
            client.assert_complete()
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row01_add_graph_refuses_unadmitted_or_rejected_form_zero_model_calls() -> None:
    """Direct add-graph guard: refuses `preflight_status != 'admitted'`, missing `operation_id`, or SSH keys in state."""
    client = make_a05_client([], fixture_ref="row01-direct-guard")
    turn_runner = TurnRunner(
        client,
        get_real_qwen38_gate(),
        utc_now=step_utc_clock(datetime(2026, 12, 8, 8, 0, 0, tzinfo=UTC)),
    )
    deps = AddGraphDeps(turn_runner=turn_runner)
    app = compile_add_graph(deps)

    # 1. Rejected form status -> FormNotAdmittedError, 0 model calls.
    with pytest.raises(FormNotAdmittedError):
        await app.ainvoke(
            {
                "session_id": "sess-rej",
                "operation_id": "op-rej",
                "preflight_status": "rejected",
                "form_ip": "192.0.2.50",
                "form_user": "reader",
                "form_description": "Отклонённая форма",
            },
            config={"configurable": {"thread_id": "sess-rej"}},
        )

    # 2. Missing operation_id -> FormNotAdmittedError, 0 model calls.
    with pytest.raises(FormNotAdmittedError):
        await app.ainvoke(
            {
                "session_id": "sess-no-op",
                "form_ip": "192.0.2.50",
                "form_user": "reader",
                "form_description": "Без operation_id",
            },
            config={"configurable": {"thread_id": "sess-no-op"}},
        )

    # 3. Attempting to smuggle SSH private key in admitted_form or PEM in state -> InvalidStateError, 0 model calls!
    with pytest.raises(InvalidStateError, match="SSH private key"):
        await app.ainvoke(
            {
                "session_id": "sess-secret-1",
                "operation_id": "op-secret-1",
                "admitted_form": {
                    "conn-ip": "192.0.2.50",
                    "conn-user": "reader",
                    "description": "Попытка пронести ключ",
                    "conn-ssh-key": "-----BEGIN OPENSSH PRIVATE KEY-----\nSECRET\n-----END OPENSSH PRIVATE KEY-----",
                },
            },
            config={"configurable": {"thread_id": "sess-secret-1"}},
        )

    with pytest.raises(InvalidStateError, match="SSH private key"):
        await app.ainvoke(
            {
                "session_id": "sess-secret-2",
                "operation_id": "op-secret-2",
                "form_ip": "192.0.2.50",
                "form_user": "reader",
                "form_description": "-----BEGIN PRIVATE KEY-----\nSECRET\n-----END PRIVATE KEY-----",
            },
            config={"configurable": {"thread_id": "sess-secret-2"}},
        )

    assert len(client.snapshots) == 0
    client.assert_complete()

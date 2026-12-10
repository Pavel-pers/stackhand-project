"""U-P4-T10, U-P4-T11 (backend), and LangGraphSessionRunner recursion_limit tests with real H04 + AsyncSSH."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, TypedDict

import asyncssh
import httpx
import pytest
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from pytests.handles._ssh_fixture import FixtureHost, get_unused_localhost_port
from stackhand.app.api import create_app
from stackhand.app.config import build_client_config
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    LangGraphSessionRunner,
    WorkScriptStep,
    build_scripted_work_graph,
)
from stackhand.app.journal import JournalEventRow, JournalStore
from stackhand.app.preflight import (
    DEFAULT_HOST_INSTALL_POLICY,
    DEFAULT_MIN_INSTALL_POLICIES,
    DEFAULT_WEB_INSTALL_POLICY,
    H04PreflightChecker,
)
from stackhand.app.servers import ServerRepository
from stackhand.app.sessions import SessionManager
from stackhand.handles.ssh import InstallPolicy, ProfileInstallPolicies


async def _wait_for_active_question(
    client: httpx.AsyncClient,
    session_id: str,
) -> dict[str, Any]:
    for _ in range(100):
        snap = (await client.get(f"/sessions/{session_id}")).json()
        if snap["pending"] is not None and snap["pending"]["kind"] == "question":
            return snap
        await asyncio.sleep(0.02)
    raise AssertionError("Timed out waiting for active question wait")


def _all_journal_text(engine: Engine) -> str:
    with Session(engine) as db:
        rows = db.scalars(select(JournalEventRow)).all()
        return json.dumps([row.payload for row in rows], ensure_ascii=False)


def test_u_p4_t10_h04_preflight_defaults_and_known_hosts_required() -> None:
    """Canonical H04 defaults: retry_delay_s == 5.0 s, timeout_s == 30.0 s, known_hosts never disabled."""
    checker = H04PreflightChecker(known_hosts="/tmp/some_known_hosts")
    assert checker.retry_delay_s == 5.0
    assert checker.timeout_s == 30.0
    assert checker.port == 22

    with pytest.raises(ValueError):
        H04PreflightChecker(known_hosts="/tmp/kh", port=0)
    with pytest.raises(ValueError):
        H04PreflightChecker(known_hosts="/tmp/kh", timeout_s=0)
    with pytest.raises(ValueError):
        H04PreflightChecker(known_hosts="/tmp/kh", retry_delay_s=-1)


async def test_u_p4_t10_h04_preflight_real_asyncssh_failures_and_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """U-P4-T10: Real H04PreflightChecker + loopback AsyncSSH host with applicable `web` profile.

    Verifies:
    1. Unreachable host -> 2 connect attempts -> HTTP 422, active chat preserved, 0 new sessions/DB rows/leaks.
    2. Untrusted host key -> 0 retries / 0 auth attempts -> HTTP 422, active chat preserved, 0 leaks.
    3. Missing `web` sudo/install rights (active nginx detected) -> HTTP 422, active chat preserved, 0 leaks.
    4. Fix host key & sudo rights -> HTTP 200 with one-time `admission_id` (0 writes on host).
    """
    db_path = tmp_path / "u_p4_t10.sqlite"
    log_path = tmp_path / "u_p4_t10.log"
    cfg = build_client_config(db_url=f"sqlite:///{db_path}", log_file=log_path)
    engine = create_sqlite_engine(cfg.db_url)
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    host_step = DEFAULT_HOST_INSTALL_POLICY.steps[0]
    web_step = DEFAULT_WEB_INSTALL_POLICY.steps[0]
    policies = ProfileInstallPolicies(
        host=InstallPolicy((host_step,)),
        web=InstallPolicy((web_step,)),
    )

    work_graph = build_scripted_work_graph(
        [WorkScriptStep(action="question", text="Уточните сервер?", status_text="Уточняю…")]
    )
    runner = LangGraphSessionRunner(work_graph=work_graph)

    async with FixtureHost(allowed_user="ops") as host:
        # Simulate an active nginx web server on host so H04 auto-detects applicable `web` profile!
        host.exact_commands["/usr/bin/systemctl is-active nginx"] = (0, "active\n", "")
        # Initially allow ONLY `host` sudo step (missing `web` install right!).
        host.allow_sudo_step(host_step)

        user_key_pem = host.user_key.export_private_key().decode("utf-8")
        key_body_lines = [
            line.strip()
            for line in user_key_pem.splitlines()
            if line.strip() and not line.startswith("-----")
        ]
        key_canary = key_body_lines[0]

        closed_port = get_unused_localhost_port()

        checker = H04PreflightChecker(
            known_hosts=host.known_hosts_path,
            policies=policies,
            port=closed_port,
            retry_delay_s=0.02,  # fast retry in loopback test; canonical 5.0 default checked above
            timeout_s=10.0,
        )
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            session_manager=mgr,
            preflight_checker=checker,
            config=cfg,
        )

        real_connect = asyncssh.connect
        connect_calls: list[tuple[str, int]] = []

        async def spy_connect(target_host: str, *args: Any, **kwargs: Any) -> Any:
            connect_calls.append((target_host, int(kwargs.get("port", 22))))
            return await real_connect(target_host, *args, **kwargs)

        monkeypatch.setattr(asyncssh, "connect", spy_connect)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Start an active working chat BEFORE any preflight checks
            c_res = await client.post("/sessions", json={"mode": "work", "command_id": "cmd-w-1"})
            assert c_res.status_code == 200
            active_sid = c_res.json()["session_id"]
            init_snap = (await client.get(f"/sessions/{active_sid}")).json()
            in_res = await client.post(
                f"/sessions/{active_sid}/input",
                json={
                    "command_id": "cmd-w-prompt",
                    "input": {
                        "kind": "prompt",
                        "wait_id": init_snap["pending"]["id"],
                        "text": "Проверь нагрузку",
                    },
                },
            )
            assert in_res.status_code == 200
            snap_before = await _wait_for_active_question(client, active_sid)
            sessions_count_before = len((await client.get("/sessions")).json()["sessions"])

            form_payload = {
                "conn-ip": "127.0.0.1",
                "conn-user": "ops",
                "conn-ssh-key": user_key_pem,
                "description": "Веб-сервер компании с nginx.",
            }

            # 1. Unreachable host (closed port) -> 2 real connect attempts -> HTTP 422!
            r_unreach = await client.post("/servers/preflight", json=form_payload)
            assert r_unreach.status_code == 422
            assert len(connect_calls) == 2
            assert connect_calls == [("127.0.0.1", closed_port), ("127.0.0.1", closed_port)]
            assert "двух попыток" in r_unreach.json()["message"].lower()
            assert key_canary not in r_unreach.text

            # 2. Untrusted host key -> 0 retries / 0 auth attempts -> HTTP 422!
            checker.port = host.port
            connect_calls.clear()
            host.reset_audit()
            wrong_host_key = asyncssh.generate_private_key("ssh-ed25519")
            host.write_known_hosts(key=wrong_host_key)

            r_untrusted = await client.post("/servers/preflight", json=form_payload)
            assert r_untrusted.status_code == 422
            assert len(connect_calls) == 1  # single connect rejected on host key, NO retry!
            assert host.auth_attempts == []
            assert "known_hosts" in r_untrusted.json()["message"].lower()
            assert key_canary not in r_untrusted.text

            # Also verify `known_hosts=None` is safely rejected (never disables verification)
            checker.known_hosts = None
            r_no_kh = await client.post("/servers/preflight", json=form_payload)
            assert r_no_kh.status_code == 422
            assert "known_hosts" in r_no_kh.json()["message"].lower()
            assert key_canary not in r_no_kh.text

            # 3. Trusted host key, active nginx detected, missing `web` sudo right -> HTTP 422!
            host.write_known_hosts()
            checker.known_hosts = host.known_hosts_path
            host.reset_audit()

            r_rights = await client.post("/servers/preflight", json=form_payload)
            assert r_rights.status_code == 422
            assert "sudo" in r_rights.json()["message"].lower()
            assert key_canary not in r_rights.text
            assert any("/usr/bin/systemctl is-active nginx" in cmd for cmd in host.commands)
            assert any(web_step[2] in cmd for cmd in host.commands)

            # Across ALL 3 failures: active chat preserved, 0 new sessions, 0 DB rows, 0 key leaks!
            reg_after_fail = (await client.get("/sessions")).json()
            assert reg_after_fail["active_session_id"] == active_sid
            assert len(reg_after_fail["sessions"]) == sessions_count_before
            snap_after_fail = (await client.get(f"/sessions/{active_sid}")).json()
            assert snap_after_fail["pending"] == snap_before["pending"]
            assert (await client.get("/servers")).json() == []
            assert key_canary not in _all_journal_text(engine)
            if log_path.exists():
                assert key_canary not in log_path.read_text(encoding="utf-8")

            # 4. Fix sudo rights for applicable `web` profile -> HTTP 200 with one-time `admission_id`!
            host.allow_sudo_step(web_step)
            host.reset_audit()

            r_ok = await client.post("/servers/preflight", json=form_payload)
            assert r_ok.status_code == 200
            body_ok = r_ok.json()
            assert body_ok["admission_id"].startswith("adm-")
            assert body_ok["ip"] == "127.0.0.1"
            assert body_ok["user"] == "ops"
            assert host.write_operations == []
            assert key_canary not in r_ok.text
            assert key_canary not in _all_journal_text(engine)

            # Confirm known_hosts passed as sequence of lines works identically
            kh_lines = [host.known_hosts_path.read_text(encoding="utf-8").strip()]
            checker.known_hosts = kh_lines
            r_ok_seq = await client.post("/servers/preflight", json=form_payload)
            assert r_ok_seq.status_code == 200

        await mgr.shutdown()
    engine.dispose()


async def test_u_p4_t11_backend_multiline_ssh_key_intact_and_zero_leaks(tmp_path: Path) -> None:
    """U-P4-T11 (backend): Multiline PEM key reaches H04 Connection byte-for-byte with newlines intact and leaks nowhere."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'u_p4_t11.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    seen_private_keys: list[bytes] = []

    async with FixtureHost(allowed_user="ops") as host:
        host.allow_sudo_step(DEFAULT_HOST_INSTALL_POLICY.steps[0])
        real_pem = host.user_key.export_private_key().decode("utf-8")
        assert "\n" in real_pem
        canary_fragment = next(
            ln.strip()
            for ln in real_pem.splitlines()
            if ln.strip() and not ln.startswith("-----")
        )

        from stackhand.handles.ssh import Connection, HostReader

        def spy_reader_factory(conn: Connection, delay: float) -> HostReader:
            assert isinstance(conn.private_key, bytes)
            seen_private_keys.append(conn.private_key)
            return HostReader(conn, retry_delay_s=delay)

        checker = H04PreflightChecker(
            known_hosts=host.known_hosts_path,
            policies=DEFAULT_MIN_INSTALL_POLICIES,
            port=host.port,
            retry_delay_s=0.02,
            reader_factory=spy_reader_factory,
        )
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            preflight_checker=checker,
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Corrupt multiline key -> HTTP 422 without leaking canary!
            bad_canary = "MULTILINE_BAD_KEY_CANARY_XYZ_777"
            r_bad = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "127.0.0.1",
                    "conn-user": "ops",
                    "conn-ssh-key": f"-----BEGIN OPENSSH PRIVATE KEY-----\n{bad_canary}\n-----END OPENSSH PRIVATE KEY-----\n",
                    "description": "Тест",
                },
            )
            assert r_bad.status_code == 422
            assert bad_canary not in r_bad.text
            assert bad_canary not in _all_journal_text(engine)

            # Valid real multiline Ed25519 key -> arrives byte-for-byte intact at H04 Connection!
            r_good = await client.post(
                "/servers/preflight",
                json={
                    "conn-ip": "127.0.0.1",
                    "conn-user": "ops",
                    "conn-ssh-key": real_pem,
                    "description": "Сервер 1С, ночные копии в /backup.",
                },
            )
            assert r_good.status_code == 200
            assert seen_private_keys[-1] == real_pem.encode("utf-8")
            admission_id = r_good.json()["admission_id"]

            # Create `add` session with admission_id -> verify zero key leaks in snapshot/registry/journal!
            r_sess = await client.post(
                "/sessions",
                json={
                    "mode": "add",
                    "command_id": "cmd-add-t11",
                    "admission_id": admission_id,
                },
            )
            assert r_sess.status_code == 200
            sid = r_sess.json()["session_id"]

            snap_res = await client.get(f"/sessions/{sid}")
            reg_res = await client.get("/sessions")
            assert canary_fragment not in snap_res.text
            assert canary_fragment not in reg_res.text
            assert canary_fragment not in _all_journal_text(engine)

        await app.state.services.session_manager.shutdown()
    engine.dispose()


class _LoopState(TypedDict, total=False):
    counter: int
    close_reason: str
    final_message: str


async def test_langgraph_session_runner_recursion_limit_passes_through_and_handles_over_25_steps(
    tmp_path: Path,
) -> None:
    """Senior A handoff check: LangGraphSessionRunner defaults recursion_limit=1000 and passes it to ainvoke."""
    with pytest.raises(ValueError):
        LangGraphSessionRunner(recursion_limit=0)
    with pytest.raises(ValueError):
        LangGraphSessionRunner(recursion_limit=True)  # type: ignore[arg-type]

    def step_node(state: _LoopState) -> _LoopState:
        return {"counter": int(state.get("counter", 0)) + 1}

    def route_node(state: _LoopState) -> str:
        if int(state.get("counter", 0)) >= 32:
            return "finish"
        return "step"

    def finish_node(state: _LoopState) -> _LoopState:
        return {
            "counter": state.get("counter", 0),
            "close_reason": "stopped",
            "final_message": f"completed-{state.get('counter', 0)}",
        }

    builder: StateGraph[_LoopState, Any, Any, Any] = StateGraph(_LoopState)
    builder.add_node("step", step_node)
    builder.add_node("finish", finish_node)
    builder.add_edge(START, "step")
    builder.add_conditional_edges("step", route_node, {"step": "step", "finish": "finish"})
    builder.add_edge("finish", END)

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'rec.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    # 1. Default recursion_limit == 1000 cleanly completes 32+ supersteps (exceeding LangGraph's default 25)!
    runner_default = LangGraphSessionRunner(work_graph=builder)
    assert runner_default.recursion_limit == 1000

    from stackhand.app.graph_adapter import SessionRuntimeContext, SuccessToolkitInstaller

    async def _noop_status(*_a: Any, **_kw: Any) -> int:
        return 1

    async def _noop_msg(*_a: Any, **_kw: Any) -> tuple[str, int]:
        return ("m-1", 1)

    rt = SessionRuntimeContext(
        session_id="sess-rec-ok",
        mode="work",
        operation_id=None,
        server_repo=repo,
        journal=journal,
        installer=SuccessToolkitInstaller(),
        transport_credentials=None,
        emit_status=_noop_status,
        emit_message=_noop_msg,
    )
    res = await runner_default.start(
        session_id="sess-rec-ok",
        mode="work",
        initial_state={"counter": 0},
        runtime=rt,
    )
    assert getattr(res, "final_message", None) == "completed-32"

    # 2. Explicit small recursion_limit=5 is passed through and triggers GraphRecursionError!
    runner_small = LangGraphSessionRunner(work_graph=builder, recursion_limit=5)
    assert runner_small.recursion_limit == 5
    with pytest.raises(GraphRecursionError):
        await runner_small.start(
            session_id="sess-rec-fail",
            mode="work",
            initial_state={"counter": 0},
            runtime=rt,
        )

    engine.dispose()

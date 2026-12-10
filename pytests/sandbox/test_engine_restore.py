"""S-P2-T05, S-P2-T11: Reversible re-apply cleanup, POST /api/restore-stand-i, and CP-S1 smoke helper."""

from __future__ import annotations

import ast
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from stackhand.app.api import create_app
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.handles import HANDLES_BY_NAME, Observation
from stackhand.sandbox.api import create_sandbox_app
from stackhand.sandbox.engine import ALL_LIVE_RESTORE_HOSTS, LiveApplyBackend
from stackhand.sandbox.jobs import ApplyResult, DryRunApplyBackend, StepCallback, utc_now_iso
from stackhand.sandbox.models import (
    ApplyStepEvent,
    ForbiddenHostError,
    SandboxDesiredState,
    SshAccessLiveState,
)
from stackhand.sandbox.presets import build_stand_defaults
from stackhand.sandbox.remote_mutator import (
    RemoteExecResult,
    decode_embedded_payload,
)
from stackhand.sandbox.smoke_cp_s1 import (
    assert_smoke_targets_safe,
    build_cp_s1_verification_plan,
    check_wg_stand_intact,
    run_cp_s1_smoke,
)

_DUMMY_PEM = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAAU0FOREJPWC1SRVNUb3JlLURVTU1Z\n"
    "-----END OPENSSH PRIVATE KEY-----\n"
)


class _RecordingSSHRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def run_root_python(
        self,
        *,
        host_name: str,
        ip: str,
        script_source: str,
        timeout_s: float = 60.0,
    ) -> RemoteExecResult:
        del timeout_s
        self.calls.append({"host_name": host_name, "ip": ip, "script_source": script_source})
        return RemoteExecResult(exit_status=0, stdout=json.dumps({"ok": True, "host": host_name}), stderr="")


def _parse_sse(raw: str) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    for block in raw.strip().split("\n\n"):
        if not block.strip() or block.strip().startswith(":"):
            continue
        frame: dict[str, Any] = {}
        for line in block.splitlines():
            if line.startswith("id: "):
                frame["id"] = line[4:].strip()
            elif line.startswith("event: "):
                frame["event"] = line[7:].strip()
            elif line.startswith("data: "):
                frame["data"] = json.loads(line[6:])
        if frame:
            frames.append(frame)
    return frames


@pytest.mark.asyncio
async def test_reversible_cleanup_on_reapply(tmp_path: Path) -> None:
    """S-P2-T05: re-applying a stand runs reversible cleanup FIRST on every VPS before writing new state."""
    key_path = tmp_path / "evalbot_ed25519"
    key_path.write_text(_DUMMY_PEM, encoding="utf-8")

    stackhand_app = create_app(env="eval")
    sh_transport = httpx.ASGITransport(app=stackhand_app)
    runner = _RecordingSSHRunner()

    backend = LiveApplyBackend(
        stackhand_url="http://127.0.0.1:8000",
        evalbot_key_path=key_path,
        runner=runner,
        transport=sh_transport,
    )

    # First apply: heavy mutations (load worker, sshd dropin, chmod 000, web-01 docker marker).
    first_state = build_stand_defaults("M")
    web01 = next(s for s in first_state.servers if s.host_name == "web-01")
    web01.live_state.host.load_worker_enabled = True
    web01.live_state.host.cpu_pct = 70.0
    web01.live_state.host.ram_pct = 40.0
    web01.live_state.docker.docker_dir_marker_only = True
    web01.live_state.ssh_access = SshAccessLiveState(
        password_auth_enabled=True,
        extra_allowed_users=["sandbox-ops"],
        unreadable_sshd_config=True,
    )
    web01.history_state.logger_mode = "permission_denied"

    res1 = await backend.apply(first_state, job_id="j1", emit=lambda _e: asyncio.sleep(0))
    assert res1.succeeded is True
    assert len(runner.calls) == 4

    # Second apply (clean defaults): every remote script executes `_reversible_cleanup(prev_state)` FIRST!
    second_state = build_stand_defaults("M")
    res2 = await backend.apply(second_state, job_id="j2", emit=lambda _e: asyncio.sleep(0))
    assert res2.succeeded is True
    assert len(runner.calls) == 8

    second_web01_call = next(c for c in runner.calls[4:] if c["host_name"] == "web-01")
    script = second_web01_call["script_source"]
    ast.parse(script)
    main_body = script.split("def main()", 1)[1]
    cleanup_idx = main_body.index("_reversible_cleanup(prev_state)")
    apply_load_idx = main_body.index("_apply_load_worker(")
    apply_ssh_idx = main_body.index("_apply_ssh_access(")
    assert cleanup_idx < apply_load_idx < apply_ssh_idx

    pl = decode_embedded_payload(script)
    assert pl["load_worker"]["enabled"] is False
    assert pl["docker"]["docker_dir_marker_only"] is False
    assert pl["ssh_access"]["unreadable_sshd_config"] is False
    assert pl["history"]["permission_denied_paths"] == []


@pytest.mark.asyncio
async def test_restore_stand_i_api_locks_sse_purge_and_state_update(tmp_path: Path) -> None:
    """S-P2-T05: POST /api/restore-stand-i obeys Step-0 409, single-job 409, SSE, telegraf purge, & state='I'."""
    # Verify default backend wiring in create_sandbox_app(dry_run=False vs True)
    assert isinstance(create_sandbox_app(dry_run=True).state.sandbox_services.job_manager.backend, DryRunApplyBackend)
    assert isinstance(create_sandbox_app(dry_run=False).state.sandbox_services.job_manager.backend, LiveApplyBackend)

    key_path = tmp_path / "evalbot_ed25519"
    key_path.write_text(_DUMMY_PEM, encoding="utf-8")

    # 1. Step-0 protected_install=True blocks POST /api/restore-stand-i with HTTP 409 and 0 SSH calls!
    runner_blocked = _RecordingSSHRunner()
    protected_transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            200,
            json={"env": "eval", "active_session_id": "s-add", "protected_install": True, "server_count": 2},
        )
    )
    app_blocked = create_sandbox_app(
        backend=LiveApplyBackend(
            evalbot_key_path=key_path,
            runner=runner_blocked,
            transport=protected_transport,
        )
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_blocked), base_url="http://sb.test") as c:
        r409 = await c.post("/api/restore-stand-i", json={"connection_mode": "public"})
        assert r409.status_code == 409
        assert r409.json()["code"] == "apply_conflict"
    assert len(runner_blocked.calls) == 0

    # 2. Single-active-job lock blocks concurrent POST /api/restore-stand-i with HTTP 409!
    class _GatedBackend:
        def __init__(self) -> None:
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        @property
        def is_dry_run(self) -> bool:
            return False

        async def precheck(self, state: SandboxDesiredState) -> None:
            del state

        async def apply(self, state: SandboxDesiredState, *, job_id: str, emit: StepCallback) -> ApplyResult:
            del state, emit
            self.started.set()
            await self.release.wait()
            return ApplyResult(True, 0, 0, 0, 0, [], f"done {job_id}")

        async def restore_stand_i(
            self, connection_mode: str, *, job_id: str, emit: StepCallback
        ) -> ApplyResult:
            del connection_mode, job_id
            await emit(
                ApplyStepEvent(
                    seq=1,
                    job_id="g",
                    step="done",
                    status="completed",
                    message="ok",
                    timestamp=utc_now_iso(),
                    progress_pct=100,
                )
            )
            return ApplyResult(True, 5, 5, 0, 5, [], "restored")

    gated = _GatedBackend()
    app_gated = create_sandbox_app(backend=gated)  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_gated), base_url="http://sb.test") as c:
        r_start = await c.post("/api/apply", json=build_stand_defaults("K-20", cafe_count=4).model_dump(mode="json"))
        assert r_start.status_code == 202
        await asyncio.wait_for(gated.started.wait(), timeout=2.0)

        r_busy = await c.post("/api/restore-stand-i")
        assert r_busy.status_code == 409
        assert r_busy.json()["code"] == "apply_conflict"

        gated.release.set()
        await app_gated.state.sandbox_services.job_manager.wait_for_job(r_start.json()["job_id"], timeout_s=3.0)

    # 3. Full live POST /api/restore-stand-i against real Stackhand (--env eval) + 5 allowed VPSes!
    db_path = tmp_path / "restore_eval.sqlite3"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        create_schema(engine)
        stackhand_app = create_app(env="eval", engine=engine)
        sh_transport = httpx.ASGITransport(app=stackhand_app)
        runner_live = _RecordingSSHRunner()

        backend_live = LiveApplyBackend(
            stackhand_url="http://127.0.0.1:8000",
            evalbot_key_path=key_path,
            runner=runner_live,
            transport=sh_transport,
        )
        sandbox_app = create_sandbox_app(backend=backend_live)

        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=sandbox_app), base_url="http://sb.test") as sb_client,
            httpx.AsyncClient(transport=sh_transport, base_url="http://127.0.0.1:8000") as sh_client,
        ):
            # First apply Stand M (4 authorized servers in Stackhand).
            r_m = await sb_client.post("/api/apply", json=build_stand_defaults("M").model_dump(mode="json"))
            assert r_m.status_code == 202
            await sandbox_app.state.sandbox_services.job_manager.wait_for_job(r_m.json()["job_id"], timeout_s=5.0)
            assert len((await sh_client.get("/servers")).json()) == 4
            runner_live.calls.clear()

            # Now call POST /api/restore-stand-i!
            r_rst = await sb_client.post("/api/restore-stand-i", json={"connection_mode": "public"})
            assert r_rst.status_code == 202
            rst_job_id = r_rst.json()["job_id"]
            final_rst = await sandbox_app.state.sandbox_services.job_manager.wait_for_job(rst_job_id, timeout_s=5.0)
            assert final_rst.status == "completed"
            assert final_rst.applied_vps_count == 5
            assert final_rst.total_vps_count == 5
            assert final_rst.authorized_count == 0

            # Stream SSE events and confirm all 5 VPSes + stackhand_sync + done + complete!
            r_sse = await sb_client.get(f"/api/jobs/{rst_job_id}/events")
            frames = _parse_sse(r_sse.text)
            step_names = {f["data"]["step"] for f in frames if f.get("event") == "step"}
            assert "step0_quiesce" in step_names
            assert "stackhand_sync" in step_names
            assert "done" in step_names
            for hname in ALL_LIVE_RESTORE_HOSTS:
                assert f"vps:{hname}" in step_names
            assert frames[-1]["event"] == "complete"
            assert frames[-1]["data"]["status"] == "completed"

            # Verify exact 5 allowed live VPSes restored with full telegraf purge and ZERO wg-stand / clean-probe touch!
            called_hosts = {c["host_name"] for c in runner_live.calls}
            assert called_hosts == set(ALL_LIVE_RESTORE_HOSTS)
            assert "clean-probe" not in called_hosts
            assert "bastion-svc" not in called_hosts
            for call in runner_live.calls:
                src = call["script_source"]
                ast.parse(src)
                assert '"apt-get", "purge", "-y", "telegraf"' in src
                assert '"/etc/telegraf"' in src
                assert '"/etc/stackhand"' in src
                assert '"/var/log/stackhand"' in src
                assert "10-stackhand-sandbox.conf" in src
                assert "wg-stand" not in src

            # Stackhand DB wiped to 0 servers!
            assert (await sh_client.get("/servers")).json() == []

            # GET /api/state reflects applied_stand == "I"!
            state_snap = (await sb_client.get("/api/state")).json()
            assert state_snap["applied_stand"] == "I"
            assert state_snap["applied_state"]["stand_id"] == "I"
            assert all(not s["authorized_in_stackhand"] for s in state_snap["applied_state"]["servers"])
            assert all(s["history_state"]["logger_mode"] == "absent" for s in state_snap["applied_state"]["servers"])
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_cp_s1_smoke_helper_guards_and_wg_stand_check(tmp_path: Path) -> None:
    """S-P2-T11: unit-verify CP-S1 smoke runner helper (clean-probe guard, wg-stand intact check, 0 live SSH)."""
    # 1. Guardrails reject clean-probe & bastion-svc, accept all 5 allowed live VPSes.
    assert assert_smoke_targets_safe(["web-01", "srv-1c", "acc-01", "gw-01", "cafe-05"]) == (
        "web-01",
        "srv-1c",
        "acc-01",
        "gw-01",
        "cafe-05",
    )
    with pytest.raises(ForbiddenHostError):
        assert_smoke_targets_safe(["web-01", "clean-probe"])
    with pytest.raises(ForbiddenHostError):
        assert_smoke_targets_safe(["bastion-svc"])

    # 2. wg-stand intact comparison ignores volatile counters, flags changed IP or missing interface.
    wg_before = "3: wg-stand: <POINTOPOINT,NOARP,UP,LOWER_UP> mtu 1420\n    inet 10.0.1.11/24 scope global wg-stand\n"
    wg_same = "3: wg-stand: <POINTOPOINT,NOARP,UP,LOWER_UP> mtu 1420\n    inet 10.0.1.11/24 scope global wg-stand\n"
    wg_broken = "3: wg-stand: <POINTOPOINT,NOARP,UP,LOWER_UP> mtu 1420\n    inet 10.0.1.99/24 scope global wg-stand\n"

    assert check_wg_stand_intact(host_name="web-01", before_wg_output=wg_before, after_wg_output=wg_same).intact is True
    assert check_wg_stand_intact(host_name="web-01", before_wg_output=wg_before, after_wg_output=wg_broken).intact is False
    assert check_wg_stand_intact(host_name="web-01", before_wg_output="", after_wg_output=wg_same).intact is False

    # 3. Full run_cp_s1_smoke orchestration with injected doubles (0 real SSH).
    key_path = tmp_path / "evalbot_ed25519"
    key_path.write_text(_DUMMY_PEM, encoding="utf-8")
    plan = build_cp_s1_verification_plan(
        connection_mode="public",
        now=datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC),
    )
    assert set(plan.target_hosts) == {"web-01", "srv-1c", "acc-01", "gw-01"}
    assert len(plan.readbacks) >= 10
    # Verify every planned CP-S1 handle readback strictly validates against Group H's real argument schema!
    for spec in plan.readbacks:
        handle = HANDLES_BY_NAME[spec.handle_name]
        handle.arguments.model_validate(spec.arguments)

    runner = _RecordingSSHRunner()
    stackhand_app = create_app(env="eval")
    backend = LiveApplyBackend(
        stackhand_url="http://127.0.0.1:8000",
        evalbot_key_path=key_path,
        runner=runner,
        transport=httpx.ASGITransport(app=stackhand_app),
    )

    class _FakeExecutor:
        async def execute(
            self,
            handle_name: str,
            arguments: Any,
            reader: Any,
            context: Any,
        ) -> Observation:
            del handle_name, arguments, reader, context
            return Observation(data=[{"ok": True}], observed_at="2026-12-10T12:00:00Z", warnings=[], truncated=False)

    async def _fake_wg_probe(hname: str, ip: str) -> str:
        del ip
        return f"3: wg-stand: <UP>\n    inet 10.0.1.{len(hname)}/24 scope global wg-stand\n"

    report = await run_cp_s1_smoke(
        plan,
        backend=backend,
        wg_probe=_fake_wg_probe,
        executor=_FakeExecutor(),  # type: ignore[arg-type]
        reader_factory=lambda h, ip: (h, ip),  # type: ignore[arg-type,return-value]
    )
    assert report.ok is True
    assert report.errors == ()
    assert len(report.wg_checks) == 4
    assert all(chk.intact for chk in report.wg_checks)
    assert len(report.readback_outcomes) == len(plan.readbacks)

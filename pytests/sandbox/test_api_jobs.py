"""S-P1-T07: Dry-run apply lifecycle, 409 concurrency lock, SSE stream, /api/state, and static SPA."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from stackhand.sandbox.api import create_sandbox_app
from stackhand.sandbox.jobs import ApplyResult, DryRunApplyBackend, StepCallback, utc_now_iso
from stackhand.sandbox.models import ApplyStepEvent, SandboxDesiredState
from stackhand.sandbox.presets import build_stand_defaults


def _parse_sse_frames(raw_text: str) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    for block in raw_text.strip().split("\n\n"):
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


class _GatedApplyBackend:
    """Test double that pauses mid-apply on an asyncio.Event so 409 lock tests are 100% deterministic."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    @property
    def is_dry_run(self) -> bool:
        return True

    async def precheck(self, state: SandboxDesiredState) -> None:
        del state

    async def apply(
        self,
        state: SandboxDesiredState,
        *,
        job_id: str,
        emit: StepCallback,
    ) -> ApplyResult:
        await emit(
            ApplyStepEvent(
                seq=1,
                job_id=job_id,
                step="step0_quiesce",
                status="running",
                message="Ожидание разрешения шага в тесте.",
                timestamp=utc_now_iso(),
                progress_pct=20,
            )
        )
        self.started.set()
        await self.release.wait()
        await emit(
            ApplyStepEvent(
                seq=2,
                job_id=job_id,
                step="done",
                status="completed",
                message="Завершено.",
                timestamp=utc_now_iso(),
                progress_pct=100,
            )
        )
        live = sum(1 for s in state.servers if s.host_kind == "live_vps")
        auth = sum(1 for s in state.servers if s.authorized_in_stackhand)
        return ApplyResult(
            succeeded=True,
            applied_vps_count=live,
            total_vps_count=live,
            authorized_count=auth,
            unauthorized_count=len(state.servers) - auth,
            errors=[],
            summary_message="Gated dry-run complete",
        )


def test_dry_run_apply_sse_and_applied_state_persistence() -> None:
    """POST /api/apply runs step-by-step via SSE to completed and updates GET /api/state."""
    app = create_sandbox_app(backend=DryRunApplyBackend(step_delay_s=0.0))
    desired = build_stand_defaults("M")

    with TestClient(app) as client:
        # Before any apply: applied_stand is None
        init_state = client.get("/api/state").json()
        assert init_state == {
            "applied_stand": None,
            "applied_at": None,
            "applied_state": None,
            "active_job": None,
        }

        resp = client.post("/api/apply", json=desired.model_dump(mode="json"))
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]
        assert resp.json()["dry_run"] is True

        # Stream SSE events until clean server-side close
        with client.stream("GET", f"/api/jobs/{job_id}/events") as sse:
            assert sse.status_code == 200
            assert "text/event-stream" in sse.headers["content-type"]
            raw_sse = "".join(sse.iter_text())

        frames = _parse_sse_frames(raw_sse)
        step_frames = [f for f in frames if f.get("event") == "step"]
        complete_frames = [f for f in frames if f.get("event") == "complete"]

        assert len(step_frames) >= 12  # Step0 (2) + 4 VPS (8) + sync (2) + done (1)
        steps_seen = [f["data"]["step"] for f in step_frames]
        assert "step0_quiesce" in steps_seen
        assert "vps:web-01" in steps_seen
        assert "vps:srv-1c" in steps_seen
        assert "vps:acc-01" in steps_seen
        assert "vps:gw-01" in steps_seen
        assert "stackhand_sync" in steps_seen
        assert steps_seen[-1] == "done"
        assert step_frames[-1]["data"]["progress_pct"] == 100

        assert len(complete_frames) == 1
        assert complete_frames[0]["data"]["status"] == "completed"
        assert complete_frames[0]["data"]["applied_vps_count"] == 4
        assert complete_frames[0]["data"]["authorized_count"] == 4

        # Job endpoint reflects completed status
        job_snap = client.get(f"/api/jobs/{job_id}").json()
        assert job_snap["status"] == "completed"
        assert job_snap["finished_at"] is not None

        # GET /api/state persists Applied stand & desired state (survives browser F5)
        state_snap = client.get("/api/state").json()
        assert state_snap["applied_stand"] == "M"
        assert state_snap["applied_at"] == job_snap["finished_at"]
        assert state_snap["active_job"] is None
        assert state_snap["applied_state"]["stand_id"] == "M"
        assert len(state_snap["applied_state"]["servers"]) == 4


@pytest.mark.asyncio
async def test_concurrent_apply_blocked_with_409() -> None:
    """A second POST /api/apply while an apply is active MUST fail with HTTP 409."""
    gated = _GatedApplyBackend()
    app = create_sandbox_app(backend=gated)
    payload = build_stand_defaults("M").model_dump(mode="json")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://sandbox.test") as client:
        r1 = await client.post("/api/apply", json=payload)
        assert r1.status_code == 202
        job_id = r1.json()["job_id"]

        await asyncio.wait_for(gated.started.wait(), timeout=2.0)

        # GET /api/state exposes active_job while running
        state_mid = (await client.get("/api/state")).json()
        assert state_mid["active_job"] is not None
        assert state_mid["active_job"]["job_id"] == job_id
        assert state_mid["active_job"]["status"] == "running"

        # Second concurrent apply MUST be rejected with 409
        r2 = await client.post("/api/apply", json=payload)
        assert r2.status_code == 409
        assert r2.json()["code"] == "apply_conflict"

        # Release gate and wait for completion
        gated.release.set()
        final_job = await app.state.sandbox_services.job_manager.wait_for_job(job_id, timeout_s=3.0)
        assert final_job.status == "completed"

        # After completion, a subsequent apply succeeds (lock released)
        gated2_payload = build_stand_defaults("K-20", cafe_count=4).model_dump(mode="json")
        r3 = await client.post("/api/apply", json=gated2_payload)
        assert r3.status_code == 202
        final_job3 = await app.state.sandbox_services.job_manager.wait_for_job(
            r3.json()["job_id"], timeout_s=3.0
        )
        assert final_job3.status == "completed"
        state_after = (await client.get("/api/state")).json()
        assert state_after["applied_stand"] == "K-20"
        assert state_after["applied_state"]["cafe_count"] == 4


def test_sse_replay_on_completed_job_and_404_on_unknown_job() -> None:
    """SSE endpoint replays all events for an already-finished job and returns 404 for unknown jobs."""
    app = create_sandbox_app(backend=DryRunApplyBackend(step_delay_s=0.0))
    payload = build_stand_defaults("K-20", cafe_count=4).model_dump(mode="json")

    with TestClient(app) as client:
        assert client.get("/api/jobs/nonexistent-job").status_code == 404
        assert client.get("/api/jobs/nonexistent-job/events").status_code == 404

        r_apply = client.post("/api/apply", json=payload)
        job_id = r_apply.json()["job_id"]

        # Poll briefly until finished, then connect SSE AFTER completion
        job_resp = client.get(f"/api/jobs/{job_id}").json()
        assert job_resp["status"] in ("running", "completed")

        with client.stream("GET", f"/api/jobs/{job_id}/events") as sse1:
            frames1 = _parse_sse_frames("".join(sse1.iter_text()))
        assert frames1[-1]["event"] == "complete"
        assert frames1[-1]["data"]["status"] == "completed"

        # Second SSE read on already-completed job replays cleanly and terminates
        with client.stream("GET", f"/api/jobs/{job_id}/events") as sse2:
            frames2 = _parse_sse_frames("".join(sse2.iter_text()))
        assert len(frames2) == len(frames1)
        assert frames2[-1]["event"] == "complete"


def test_static_spa_serving_without_shadowing_api(tmp_path: Path) -> None:
    """When frontend-sandbox/dist exists with index.html, '/' serves SPA while '/api/*' stays intact."""
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><title>Stackhand Sandbox</title><body>OK</body></html>",
        encoding="utf-8",
    )

    app = create_sandbox_app(static_dir=dist_dir)
    with TestClient(app) as client:
        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "Stackhand Sandbox" in r_home.text

        r_fav = client.get("/favicon.ico")
        assert r_fav.status_code == 200
        assert "svg" in r_fav.headers["content-type"]

        # API routes are never shadowed by static mount
        r_api = client.get("/api/stands")
        assert r_api.status_code == 200
        assert len(r_api.json()["stands"]) == 4

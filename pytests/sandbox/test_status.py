"""S-P1-T06: Async /api/status probes (4 Stackhand states, Ollama, key booleans) & 0 secret leaks."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from stackhand.inference.profiles import BUILD_PROFILES
from stackhand.sandbox.api import create_sandbox_app
from stackhand.sandbox.presets import build_stand_defaults
from stackhand.sandbox.status import StatusChecker

_SECRET_SENTINEL = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    "b3BlbnNzaC1rZXktdjEAAAAACm5vbmUtU0VDUkVULVRFU1QtU0VOVElORUw=\n"
    "-----END OPENSSH PRIVATE KEY-----\n"
)


def _mock_transport(routes: dict[str, httpx.Response | Exception]) -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        key = str(request.url)
        outcome = routes.get(key)
        if outcome is None:
            return httpx.Response(404, json={"detail": "Not Found"})
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return httpx.MockTransport(_handler)


@pytest.mark.parametrize(
    ("routes", "expected_state", "expected_can_reset", "expected_protected", "expected_count"),
    [
        # 1. eval_ready
        (
            {
                "http://127.0.0.1:8000/internal/sandbox/status": httpx.Response(
                    200,
                    json={
                        "env": "eval",
                        "active_session_id": "sess-1",
                        "protected_install": False,
                        "server_count": 4,
                    },
                ),
            },
            "eval_ready",
            True,
            False,
            4,
        ),
        # 2. protected_install
        (
            {
                "http://127.0.0.1:8000/internal/sandbox/status": httpx.Response(
                    200,
                    json={
                        "env": "eval",
                        "active_session_id": "sess-add-1",
                        "protected_install": True,
                        "server_count": 3,
                    },
                ),
            },
            "protected_install",
            False,
            True,
            3,
        ),
        # 3. client_mode (404 on /internal/sandbox/status + 200 on /servers)
        (
            {
                "http://127.0.0.1:8000/internal/sandbox/status": httpx.Response(404, json={"detail": "Not Found"}),
                "http://127.0.0.1:8000/servers": httpx.Response(
                    200,
                    json=[{"server_id": "srv-1"}, {"server_id": "srv-2"}],
                ),
            },
            "client_mode",
            False,
            False,
            2,
        ),
        # 4. offline (connection error)
        (
            {
                "http://127.0.0.1:8000/internal/sandbox/status": httpx.ConnectError("Connection refused"),
            },
            "offline",
            False,
            False,
            None,
        ),
    ],
)
def test_status_stackhand_four_states(
    tmp_path: Path,
    routes: dict[str, Any],
    expected_state: str,
    expected_can_reset: bool,
    expected_protected: bool,
    expected_count: int | None,
) -> None:
    """GET /api/status accurately reports all 4 Stackhand states without crashing."""
    all_routes = {
        **routes,
        "http://127.0.0.1:11434/api/tags": httpx.Response(200, json={"models": []}),
        "http://127.0.0.1:11434/api/ps": httpx.Response(200, json={"models": []}),
    }
    checker = StatusChecker(
        transport=_mock_transport(all_routes),
        evalbot_key_path=tmp_path / "missing_evalbot",
        eval_seed_key_path=tmp_path / "missing_seed",
        known_hosts_path=tmp_path / "missing_kh",
    )
    app = create_sandbox_app(status_checker=checker)
    with TestClient(app) as client:
        resp = client.get("/api/status")
    assert resp.status_code == 200
    body = resp.json()
    sh = body["stackhand"]
    assert sh["state"] == expected_state
    assert sh["can_reset"] is expected_can_reset
    assert sh["protected_install"] is expected_protected
    assert sh["server_count"] == expected_count
    assert sh["diagnostic"].strip()
    if expected_state == "client_mode":
        assert "--env eval" in sh["diagnostic"]


def test_status_ollama_reachable_and_unreachable(tmp_path: Path) -> None:
    """GET /api/status reports Ollama /api/tags + /api/ps + BUILD_PROFILES and handles offline cleanly."""
    # Reachable Ollama
    transport_ok = _mock_transport(
        {
            "http://127.0.0.1:8000/internal/sandbox/status": httpx.ConnectError("refused"),
            "http://127.0.0.1:11434/api/tags": httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "stackhand-qwen38-27b:q8"},
                        {"name": "stackhand-qwen36-35b-a3b:q8"},
                    ]
                },
            ),
            "http://127.0.0.1:11434/api/ps": httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "stackhand-qwen38-27b:q8", "size_vram": 30_000_000_000},
                    ]
                },
            ),
        }
    )
    checker_ok = StatusChecker(
        transport=transport_ok,
        evalbot_key_path=tmp_path / "missing",
        eval_seed_key_path=tmp_path / "missing",
        known_hosts_path=tmp_path / "missing",
    )
    with TestClient(create_sandbox_app(status_checker=checker_ok)) as client:
        body_ok = client.get("/api/status").json()
    ol_ok = body_ok["ollama"]
    assert ol_ok["reachable"] is True
    assert ol_ok["available_models"] == [
        "stackhand-qwen38-27b:q8",
        "stackhand-qwen36-35b-a3b:q8",
    ]
    assert ol_ok["running_models"] == [
        {"name": "stackhand-qwen38-27b:q8", "size_vram_bytes": 30_000_000_000}
    ]
    for candidate_id in BUILD_PROFILES:
        assert any(candidate_id in p for p in ol_ok["configured_profiles"])

    # Unreachable Ollama (timeout / refused) never crashes
    transport_down = _mock_transport(
        {
            "http://127.0.0.1:8000/internal/sandbox/status": httpx.ConnectError("refused"),
            "http://127.0.0.1:11434/api/tags": httpx.ReadTimeout("timed out"),
            "http://127.0.0.1:11434/api/ps": httpx.ReadTimeout("timed out"),
        }
    )
    checker_down = StatusChecker(
        transport=transport_down,
        evalbot_key_path=tmp_path / "missing",
        eval_seed_key_path=tmp_path / "missing",
        known_hosts_path=tmp_path / "missing",
    )
    with TestClient(create_sandbox_app(status_checker=checker_down)) as client:
        resp_down = client.get("/api/status")
    assert resp_down.status_code == 200
    ol_down = resp_down.json()["ollama"]
    assert ol_down["reachable"] is False
    assert ol_down["available_models"] == []
    assert ol_down["running_models"] == []
    assert len(ol_down["configured_profiles"]) == len(BUILD_PROFILES)


def test_zero_secret_leakage_across_status_presets_validate_and_logs(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Private SSH key material NEVER leaks into /api/* responses or logs (only presence booleans)."""
    evalbot_key = tmp_path / "evalbot_ed25519"
    eval_seed_key = tmp_path / "eval_seed_ed25519"
    known_hosts = tmp_path / "stand_known_hosts"
    evalbot_key.write_text(_SECRET_SENTINEL, encoding="utf-8")
    eval_seed_key.write_text(_SECRET_SENTINEL, encoding="utf-8")
    known_hosts.write_text("10.0.1.11 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITEST\n", encoding="utf-8")

    transport = _mock_transport(
        {
            "http://127.0.0.1:8000/internal/sandbox/status": httpx.ConnectError("offline"),
            "http://127.0.0.1:11434/api/tags": httpx.ConnectError("offline"),
            "http://127.0.0.1:11434/api/ps": httpx.ConnectError("offline"),
        }
    )
    checker = StatusChecker(
        transport=transport,
        evalbot_key_path=evalbot_key,
        eval_seed_key_path=eval_seed_key,
        known_hosts_path=known_hosts,
    )
    app = create_sandbox_app(status_checker=checker)

    with caplog.at_level(logging.DEBUG), TestClient(app) as client:
        r_status = client.get("/api/status")
        assert r_status.status_code == 200
        status_json = r_status.json()
        assert status_json["keys"] == {
            "evalbot_key_present": True,
            "eval_seed_key_present": True,
            "known_hosts_present": True,
            "keys_dir_hint": "infra/keys",
        }

        responses_text = [r_status.text]
        for stand_id in ("M", "I", "K", "K-20"):
            responses_text.append(client.get(f"/api/stands/{stand_id}/defaults").text)

        # Even if a client mistakenly puts a private key in a failing field, 422 must scrub it!
        bad_payload = build_stand_defaults("M").model_dump(mode="json")
        bad_payload["servers"][0]["live_state"]["host"]["top_process_name"] = _SECRET_SENTINEL
        r_bad = client.post("/api/validate", json=bad_payload)
        assert r_bad.status_code == 422
        responses_text.append(r_bad.text)

        # Also check clean apply + state
        r_apply = client.post("/api/apply", json=build_stand_defaults("M").model_dump(mode="json"))
        assert r_apply.status_code == 202
        responses_text.append(r_apply.text)
        responses_text.append(client.get("/api/state").text)

    combined = "\n".join(responses_text) + "\n" + caplog.text
    assert "BEGIN OPENSSH PRIVATE KEY" not in combined
    assert "U0VDUkVULVRFU1QtU0VOVElORUw" not in combined
    assert str(tmp_path) not in r_status.text

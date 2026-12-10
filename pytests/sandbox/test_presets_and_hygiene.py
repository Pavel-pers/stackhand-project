"""S-P4-T03, S-P4-T04 & S-P4-T06: GET /api/presets, capability scoping, demo validation, SANDBOX.md & hygiene."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from stackhand.eval.stand_provision import (
    DEFAULT_TOPOLOGY_PATH,
    FORBIDDEN_STAND_IPS,
    load_stand_topology,
)
from stackhand.sandbox.api import create_sandbox_app
from stackhand.sandbox.models import (
    DEFAULT_BASTION_IPS,
    PresetsCatalogResponse,
    ServerCapabilities,
)
from stackhand.sandbox.presets import (
    apply_server_incident_preset,
    build_stand_defaults,
    server_matches_preset_capabilities,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SANDBOX_PKG_DIR = REPO_ROOT / "stackhand" / "sandbox"
SANDBOX_DOC_PATH = SANDBOX_PKG_DIR / "SANDBOX.md"
FRONTEND_SANDBOX_SRC_DIR = REPO_ROOT / "frontend-sandbox" / "src"

_FORBIDDEN_KEY_MARKERS = (
    "BEGIN " + "OPENSSH PRIVATE KEY",
    "BEGIN " + "RSA PRIVATE KEY",
    "BEGIN " + "PRIVATE KEY",
)
_PERSONAL_PATH_PREFIX = "/" + "Users/"


def _load_topology_public_ips() -> set[str]:
    raw = json.loads(DEFAULT_TOPOLOGY_PATH.read_text(encoding="utf-8"))
    ips: set[str] = set()
    gpu_host = raw.get("gpu_host")
    if isinstance(gpu_host, dict) and isinstance(gpu_host.get("public_ip"), str):
        ips.add(gpu_host["public_ip"].strip())
    vps_hosts = raw.get("vps_hosts")
    if isinstance(vps_hosts, dict):
        for entry in vps_hosts.values():
            if isinstance(entry, dict) and isinstance(entry.get("public_ip"), str):
                ips.add(entry["public_ip"].strip())
    return {ip for ip in ips if ip}


def test_api_presets_capability_scoping_and_container_targeting() -> None:
    """S-P4-T03: GET /api/presets returns 8 capability-scoped server presets with safe container targeting."""
    app = create_sandbox_app()
    valid_cap_fields = set(ServerCapabilities.model_fields.keys())

    with TestClient(app) as client:
        for mode in ("public", "stand_wg"):
            resp = client.get(f"/api/presets?connection_mode={mode}")
            assert resp.status_code == 200
            catalog = PresetsCatalogResponse.model_validate(resp.json())

            expected_ids = {
                "web_expiring_tls",
                "web_5xx_spike",
                "docker_container_oom",
                "backup_moved_1c",
                "host_cpu_peak_and_load",
                "host_log_permission_denied",
                "host_logger_stale",
                "host_reset_normal",
            }
            assert {p.preset_id for p in catalog.server_presets} == expected_ids

            for preset in catalog.server_presets:
                assert preset.required_capabilities
                for cap in preset.required_capabilities:
                    assert cap in valid_cap_fields, f"Unknown capability key {cap!r}"

        catalog = PresetsCatalogResponse.model_validate(client.get("/api/presets").json())
        stand_m = build_stand_defaults("M", connection_mode="public")
        stand_k = build_stand_defaults("K", connection_mode="public")
        servers_by_name = {s.host_name: s for s in (*stand_m.servers, *stand_k.servers)}

        # gw-01 MUST receive ZERO web, docker, or 1c presets
        gw01_presets = [
            p for p in catalog.server_presets if server_matches_preset_capabilities(servers_by_name["gw-01"], p)
        ]
        assert {p.preset_id for p in gw01_presets} == {
            "host_cpu_peak_and_load",
            "host_log_permission_denied",
            "host_logger_stale",
            "host_reset_normal",
        }
        assert all(p.category in {"host", "reset"} for p in gw01_presets)

        # web-01 gets web + host presets, ZERO docker / 1c
        web01_presets = {
            p.preset_id
            for p in catalog.server_presets
            if server_matches_preset_capabilities(servers_by_name["web-01"], p)
        }
        assert {"web_expiring_tls", "web_5xx_spike"}.issubset(web01_presets)
        assert "docker_container_oom" not in web01_presets
        assert "backup_moved_1c" not in web01_presets

        # srv-1c gets web + 1c + host presets, ZERO docker
        srv1c_presets = {
            p.preset_id
            for p in catalog.server_presets
            if server_matches_preset_capabilities(servers_by_name["srv-1c"], p)
        }
        assert "backup_moved_1c" in srv1c_presets
        assert "docker_container_oom" not in srv1c_presets

        # acc-01 & cafe-05 get docker + host presets, ZERO web / 1c
        for docker_host in ("acc-01", "cafe-05"):
            matching = {
                p.preset_id
                for p in catalog.server_presets
                if server_matches_preset_capabilities(servers_by_name[docker_host], p)
            }
            assert "docker_container_oom" in matching
            assert "web_expiring_tls" not in matching
            assert "backup_moved_1c" not in matching

        # DB-only record receives ZERO live incident presets
        office01_presets = [
            p for p in catalog.server_presets if server_matches_preset_capabilities(servers_by_name["office-01"], p)
        ]
        assert office01_presets == []

        # docker_container_oom targets the host's own container without inventing foreign names
        oom_preset = next(p for p in catalog.server_presets if p.preset_id == "docker_container_oom")

        acc_after = apply_server_incident_preset(servers_by_name["acc-01"], oom_preset)
        acc_names = [c.name for c in acc_after.live_state.docker.containers]
        assert acc_names == ["acc-api", "acc-worker", "acc-ocr", "redis", "postgres"]
        acc_worker = next(c for c in acc_after.live_state.docker.containers if c.name == "acc-worker")
        assert acc_worker.status == "exited"
        assert acc_worker.exit_code == 137
        assert any("OOM" in line.message for line in acc_worker.log_lines)
        assert {e.container for e in acc_after.history_state.docker.container_events} == {"acc-worker"}

        cafe_after = apply_server_incident_preset(servers_by_name["cafe-05"], oom_preset)
        cafe_names = [c.name for c in cafe_after.live_state.docker.containers]
        assert cafe_names == ["menu", "orders", "kds"]
        assert "acc-worker" not in cafe_names
        cafe_orders = next(c for c in cafe_after.live_state.docker.containers if c.name == "orders")
        assert cafe_orders.status == "exited"
        assert cafe_orders.exit_code == 137
        assert {e.container for e in cafe_after.history_state.docker.container_events} == {"orders"}

        # Every matching preset applied to Stand M hosts passes POST /api/validate (HTTP 200)
        for preset in catalog.server_presets:
            mutated_servers = [
                apply_server_incident_preset(srv, preset, default_server=srv)
                if server_matches_preset_capabilities(srv, preset)
                else srv
                for srv in stand_m.servers
            ]
            candidate = stand_m.model_copy(update={"servers": mutated_servers})
            val_resp = client.post("/api/validate", json=candidate.model_dump(mode="json"))
            assert val_resp.status_code == 200, f"Preset {preset.preset_id} failed validate: {val_resp.text}"
            assert val_resp.json() == {"valid": True, "issues": []}


def test_stand_demo_presets_validate_cleanly_and_exclude_forbidden_hosts() -> None:
    """S-P4-T04: All 4 Stand M demo presets pass POST /api/validate (200) with 0 forbidden hosts."""
    app = create_sandbox_app()
    topo = load_stand_topology()
    bastion = topo.get_host("bastion-svc")
    forbidden_tokens = (
        {"clean-probe", "bastion-svc"}
        | set(FORBIDDEN_STAND_IPS)
        | set(DEFAULT_BASTION_IPS)
        | {bastion.public_ip, bastion.vpc_ip, bastion.stand_ip}
    )

    with TestClient(app) as client:
        for mode in ("public", "stand_wg"):
            resp = client.get(f"/api/presets?connection_mode={mode}")
            assert resp.status_code == 200
            raw_text = resp.text
            for token in forbidden_tokens:
                assert token not in raw_text, f"Forbidden token {token!r} leaked in /api/presets ({mode})"

            catalog = PresetsCatalogResponse.model_validate(resp.json())
            assert [p.preset_id for p in catalog.stand_presets] == [
                "demo_morning_tls",
                "demo_mixed_add_gw01",
                "demo_1c_backup_disk",
                "demo_logs_denied_docker_down",
            ]

            for scenario in catalog.stand_presets:
                assert scenario.stand_id == "M"
                assert scenario.desired_state.stand_id == "M"
                assert scenario.desired_state.connection_mode == mode
                assert scenario.highlights

                val_resp = client.post(
                    "/api/validate",
                    json=scenario.desired_state.model_dump(mode="json"),
                )
                assert val_resp.status_code == 200, (
                    f"Scenario {scenario.preset_id} ({mode}) failed validate: {val_resp.text}"
                )
                assert val_resp.json() == {"valid": True, "issues": []}

            by_id = {p.preset_id: p for p in catalog.stand_presets}

            # Verify scenario-specific key mutations
            morning_web = next(
                s for s in by_id["demo_morning_tls"].desired_state.servers if s.host_name == "web-01"
            )
            assert morning_web.live_state.web.cert_remaining_days == 5
            assert morning_web.live_state.web.http_status_code == 503
            assert morning_web.live_state.host.load_worker_enabled is True
            assert morning_web.live_state.host.cpu_pct == 78.0

            mixed_gw = next(
                s for s in by_id["demo_mixed_add_gw01"].desired_state.servers if s.host_name == "gw-01"
            )
            mixed_web = next(
                s for s in by_id["demo_mixed_add_gw01"].desired_state.servers if s.host_name == "web-01"
            )
            assert mixed_gw.authorized_in_stackhand is False
            assert mixed_gw.history_state.logger_mode == "absent"
            assert mixed_web.authorized_in_stackhand is True

            one_c = next(
                s for s in by_id["demo_1c_backup_disk"].desired_state.servers if s.host_name == "srv-1c"
            )
            assert one_c.live_state.host.backup_target_dir == "/mnt/nas/pg"
            assert one_c.history_state.host.backup_dir == "/mnt/nas/pg"
            assert one_c.history_state.sync_backup_path_with_passport is True
            assert "/mnt/nas/pg" in one_c.passport.tags_full_desc["host"]
            assert one_c.history_state.host.volumes[0].growth_gib_per_day >= 1.5

            logs_acc = next(
                s for s in by_id["demo_logs_denied_docker_down"].desired_state.servers if s.host_name == "acc-01"
            )
            logs_web = next(
                s for s in by_id["demo_logs_denied_docker_down"].desired_state.servers if s.host_name == "web-01"
            )
            acc_worker = next(c for c in logs_acc.live_state.docker.containers if c.name == "acc-worker")
            assert acc_worker.status == "exited"
            assert acc_worker.exit_code == 137
            assert logs_web.history_state.logger_mode == "permission_denied"
            assert all(lf.unreadable_for_evalbot for lf in logs_web.live_state.host.log_files)


def test_sandbox_docs_exist_and_cover_operator_guide() -> None:
    """S-P4-T06: stackhand/sandbox/SANDBOX.md exists and covers all required operator topics."""
    assert SANDBOX_DOC_PATH.is_file(), "stackhand/sandbox/SANDBOX.md must exist"
    content = SANDBOX_DOC_PATH.read_text(encoding="utf-8")
    assert len(content) > 1500

    required_tokens = (
        "frontend-sandbox/dist",
        "stackhand-server --env eval",
        "python -m stackhand.sandbox",
        "--dry-run",
        "127.0.0.1:8000",
        "127.0.0.1:8090",
        "K-20",
        "public",
        "stand_wg",
        "U01",
        "eval-seed",
        "pbcopy < infra/keys/eval_seed_ed25519",
        "frozen_synthetic",
        "live_telegraf",
        "stale",
        "empty",
        "permission_denied",
        "absent",
        "apply_started_at",
        "GET /api/presets",
        "F5",
        "Вернуть стенд в чистый Stand I",
        "clean-probe",
        "bastion-svc",
        "wg-stand",
        "sshd -t",
        "--env client",
    )
    for token in required_tokens:
        assert token in content, f"SANDBOX.md is missing required operator guidance for {token!r}"


def test_zero_leak_hygiene_across_group_s_sources() -> None:
    """S-P4-T06: ZERO private key markers, ZERO /Users/ paths, ZERO real public IPs in Group S sources."""
    real_public_ips = _load_topology_public_ips()
    assert len(real_public_ips) >= 7, "Expected public IPs from infra/topology.json"

    scanned_files: list[Path] = []
    for root in (SANDBOX_PKG_DIR, FRONTEND_SANDBOX_SRC_DIR):
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if "__pycache__" in path.parts or path.suffix in {".pyc", ".png", ".jpg", ".ico"}:
                continue
            scanned_files.append(path)

    assert SANDBOX_DOC_PATH in scanned_files
    assert len(scanned_files) > 15

    violations: list[str] = []
    for file_path in scanned_files:
        text = file_path.read_text(encoding="utf-8", errors="ignore")
        rel = file_path.relative_to(REPO_ROOT)

        for marker in _FORBIDDEN_KEY_MARKERS:
            if marker in text:
                violations.append(f"{rel}: contains forbidden key marker {marker!r}")

        if _PERSONAL_PATH_PREFIX in text:
            violations.append(f"{rel}: contains personal path {_PERSONAL_PATH_PREFIX!r}")

        for ip in sorted(real_public_ips):
            if ip in text:
                violations.append(f"{rel}: contains real public IP {ip!r} from infra/topology.json")

    assert violations == [], "Zero-leak hygiene violations found:\n" + "\n".join(violations)

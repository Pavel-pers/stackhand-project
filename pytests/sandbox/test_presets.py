"""S-P1-T04 & S-P1-T05: Canonical 4-stand presets (M, I, K, K-20), network modes, capabilities & safety."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from stackhand.eval.stand_provision import (
    BAD_SSH_CLOSED_STAND_IP,
    BAD_SSH_KEY_STAND_IP,
    FORBIDDEN_STAND_IPS,
    load_stand_topology,
)
from stackhand.sandbox.api import create_sandbox_app
from stackhand.sandbox.models import DEFAULT_BASTION_IPS, VALID_CAFE_COUNTS


def test_stand_m_defaults_public_and_stand_wg() -> None:
    """Stand M has 4 live VPSes, all authorized=True and logger_mode='frozen_synthetic'."""
    topo = load_stand_topology()
    app = create_sandbox_app()

    with TestClient(app) as client:
        for mode in ("public", "stand_wg"):
            resp = client.get(f"/api/stands/M/defaults?connection_mode={mode}")
            assert resp.status_code == 200
            body = resp.json()
            assert body["stand_id"] == "M"
            assert body["connection_mode"] == mode
            servers = body["servers"]
            assert [s["host_name"] for s in servers] == ["web-01", "srv-1c", "acc-01", "gw-01"]
            for srv in servers:
                spec = topo.get_host(srv["host_name"])
                expected_ip = spec.public_ip if mode == "public" else spec.stand_ip
                assert srv["host_kind"] == "live_vps"
                assert srv["ip"] == expected_ip
                assert srv["authorized_in_stackhand"] is True
                assert srv["history_state"]["logger_mode"] == "frozen_synthetic"
                assert srv["capabilities"]["supports_live_ssh"] is True
                assert srv["onboarding_hint"]["ip"] == expected_ip


def test_stand_i_defaults_and_bad_ssh_stand_wg_only() -> None:
    """Stand I has 4 unauthorized/absent live VPSes; bad-ssh targets appear ONLY in stand_wg."""
    app = create_sandbox_app()
    with TestClient(app) as client:
        r_pub = client.get("/api/stands/I/defaults?connection_mode=public")
        assert r_pub.status_code == 200
        pub_servers = r_pub.json()["servers"]
        assert [s["host_name"] for s in pub_servers] == ["web-01", "srv-1c", "acc-01", "gw-01"]
        for srv in pub_servers:
            assert srv["host_kind"] == "live_vps"
            assert srv["authorized_in_stackhand"] is False
            assert srv["history_state"]["logger_mode"] == "absent"

        r_wg = client.get("/api/stands/I/defaults?connection_mode=stand_wg")
        assert r_wg.status_code == 200
        wg_servers = r_wg.json()["servers"]
        assert [s["host_name"] for s in wg_servers] == [
            "web-01",
            "srv-1c",
            "acc-01",
            "gw-01",
            "bad-ssh-closed",
            "bad-ssh-key",
        ]
        bad_targets = [s for s in wg_servers if s["host_kind"] == "virtual_target"]
        assert len(bad_targets) == 2
        assert {t["ip"] for t in bad_targets} == {BAD_SSH_CLOSED_STAND_IP, BAD_SSH_KEY_STAND_IP}
        for target in bad_targets:
            assert target["capabilities"]["stand_wg_only"] is True
            assert target["capabilities"]["supports_live_ssh"] is False
            assert target["authorized_in_stackhand"] is False


def test_stand_k_defaults_cafe05_and_five_db_only() -> None:
    """Stand K has live cafe-05 (unauthorized, absent) + 5 authorized DB-only neighbors."""
    topo = load_stand_topology()
    cafe05_spec = topo.get_host("cafe-05")
    app = create_sandbox_app()

    with TestClient(app) as client:
        for mode in ("public", "stand_wg"):
            resp = client.get(f"/api/stands/K/defaults?connection_mode={mode}")
            assert resp.status_code == 200
            servers = resp.json()["servers"]
            assert len(servers) == 6

            live = [s for s in servers if s["host_kind"] == "live_vps"]
            db_only = [s for s in servers if s["host_kind"] == "db_only"]
            assert [s["host_name"] for s in live] == ["cafe-05"]
            assert [s["host_name"] for s in db_only] == [
                "office-01",
                "cafe-01",
                "cafe-02",
                "cafe-03",
                "cafe-04",
            ]

            c5 = live[0]
            expected_ip = cafe05_spec.public_ip if mode == "public" else cafe05_spec.stand_ip
            assert c5["ip"] == expected_ip
            assert c5["authorized_in_stackhand"] is False
            assert c5["history_state"]["logger_mode"] == "absent"
            assert c5["capabilities"]["supports_docker"] is True
            assert [c["name"] for c in c5["live_state"]["docker"]["containers"]] == [
                "menu",
                "orders",
                "kds",
            ]

            for rec in db_only:
                assert rec["authorized_in_stackhand"] is True
                assert rec["capabilities"]["supports_live_ssh"] is False
                assert rec["onboarding_hint"] is None


def test_stand_k20_defaults_and_cafe_counts_4_15_16_20() -> None:
    """Stand K-20 has 0 live VPSes and 1 + cafe_count DB-only records for cafe_count in {4,15,16,20}."""
    app = create_sandbox_app()
    with TestClient(app) as client:
        for count in VALID_CAFE_COUNTS:
            resp = client.get(f"/api/stands/K-20/defaults?cafe_count={count}")
            assert resp.status_code == 200
            body = resp.json()
            assert body["stand_id"] == "K-20"
            assert body["cafe_count"] == count
            servers = body["servers"]
            assert len(servers) == 1 + count
            assert servers[0]["host_name"] == "office-01"
            cafe_names = [s["host_name"] for s in servers[1:]]
            assert cafe_names == [f"cafe-{idx:02d}" for idx in range(1, count + 1)]
            for srv in servers:
                assert srv["host_kind"] == "db_only"
                assert srv["authorized_in_stackhand"] is True
                assert srv["capabilities"]["supports_live_ssh"] is False

        # Invalid cafe_count rejected 422
        bad = client.get("/api/stands/K-20/defaults?cafe_count=7")
        assert bad.status_code == 422
        assert bad.json()["valid"] is False
        assert bad.json()["issues"][0]["path"] == "cafe_count"


def test_per_host_capabilities_containers_web_logs_and_onboarding_hints() -> None:
    """Verify exact per-host capabilities, container sets, Nginx/Apache log paths, and onboarding_hint."""
    app = create_sandbox_app()
    with TestClient(app) as client:
        m_servers = {s["host_name"]: s for s in client.get("/api/stands/M/defaults").json()["servers"]}
        k_servers = {s["host_name"]: s for s in client.get("/api/stands/K/defaults").json()["servers"]}

    # web-01
    web01 = m_servers["web-01"]
    assert web01["capabilities"]["supports_web"] is True
    assert web01["capabilities"]["supports_docker"] is False
    assert web01["live_state"]["web"]["access_log_path"] == "/var/log/nginx/example-trade.access.log"
    assert web01["live_state"]["web"]["error_log_path"] == "/var/log/nginx/example-trade.error.log"
    assert web01["live_state"]["docker"]["docker_dir_marker_only"] is False
    assert web01["live_state"]["docker"]["enabled"] is False

    # srv-1c
    srv1c = m_servers["srv-1c"]
    assert srv1c["capabilities"]["supports_web"] is True
    assert srv1c["capabilities"]["supports_1c"] is True
    assert srv1c["capabilities"]["supports_docker"] is False
    assert srv1c["live_state"]["web"]["access_log_path"] == "/var/log/apache2/1c-access.log"
    assert srv1c["live_state"]["host"]["backup_target_dir"] == "/backup/pg"
    assert srv1c["live_state"]["host"]["nfs_mounted"] is True

    # acc-01
    acc01 = m_servers["acc-01"]
    assert acc01["capabilities"]["supports_docker"] is True
    assert acc01["capabilities"]["supports_web"] is False
    assert acc01["capabilities"]["supports_gpu"] is False
    assert [c["name"] for c in acc01["live_state"]["docker"]["containers"]] == [
        "acc-api",
        "acc-worker",
        "acc-ocr",
        "redis",
        "postgres",
    ]

    # gw-01
    gw01 = m_servers["gw-01"]
    assert gw01["capabilities"]["supports_web"] is False
    assert gw01["capabilities"]["supports_docker"] is False

    # cafe-05
    cafe05 = k_servers["cafe-05"]
    assert cafe05["capabilities"]["supports_docker"] is True
    assert [c["name"] for c in cafe05["live_state"]["docker"]["containers"]] == [
        "menu",
        "orders",
        "kds",
    ]

    # Every live VPS has safe onboarding_hint with eval-seed, pbcopy, explanation, and 0 secrets
    for host in (*m_servers.values(), cafe05):
        hint = host["onboarding_hint"]
        assert hint is not None
        assert hint["ip"] == host["ip"]
        assert hint["user"] == "eval-seed"
        assert "sudo" in hint["user_explanation"]
        assert "evalbot" in hint["user_explanation"]
        assert hint["key_path"] == "infra/keys/eval_seed_ed25519"
        assert hint["pbcopy_cmd"] == "pbcopy < infra/keys/eval_seed_ed25519"
        assert hint["sample_description"].strip()
        assert "PRIVATE KEY" not in json.dumps(hint)


def test_clean_probe_and_bastion_absent_from_all_stands_and_defaults() -> None:
    """clean-probe and bastion-svc NEVER appear in /api/stands or any /api/stands/*/defaults."""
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
        stands_raw = client.get("/api/stands").text
        for token in forbidden_tokens:
            assert token not in stands_raw

        for stand_id in ("M", "I", "K", "K-20"):
            for mode in ("public", "stand_wg"):
                resp = client.get(f"/api/stands/{stand_id}/defaults?connection_mode={mode}")
                assert resp.status_code == 200
                raw = resp.text
                for token in forbidden_tokens:
                    assert token not in raw, f"Forbidden token {token!r} leaked in {stand_id}/{mode}"

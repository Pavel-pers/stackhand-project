"""S-P1-T02, S-P1-T03, S-P1-T05: U01 passport fidelity, 6 LoggerModes, bounds, and forbidden hosts."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from fastapi.testclient import TestClient

from stackhand.app.servers import validate_server_fields
from stackhand.eval.stand_provision import FORBIDDEN_STAND_IPS, load_stand_topology
from stackhand.sandbox.api import create_sandbox_app
from stackhand.sandbox.models import (
    DEFAULT_BASTION_IPS,
    ForbiddenHostError,
    LoggerMode,
    SandboxDesiredState,
    validate_desired_state,
)
from stackhand.sandbox.presets import build_stand_defaults


def _stand_m_payload() -> dict[str, Any]:
    return build_stand_defaults("M").model_dump(mode="json")


# ---------------------------------------------------------------------------
# S-P1-T02: Strict U01 passport validation & canonical IP uniqueness
# ---------------------------------------------------------------------------


def test_validate_passport_rejects_u01_violations_with_paths() -> None:
    """Each U01 passport violation returns HTTP 422 with exact JSON path and Russian message."""
    app = create_sandbox_app()
    with TestClient(app) as client:
        # Baseline valid Stand M passes 200
        ok = client.post("/api/validate", json=_stand_m_payload())
        assert ok.status_code == 200
        assert ok.json() == {"valid": True, "issues": []}

        # 1. server_name with 5 words (>= 5)
        p1 = _stand_m_payload()
        p1["servers"][0]["passport"]["server_name"] = "один два три четыре пять"
        r1 = client.post("/api/validate", json=p1)
        assert r1.status_code == 422
        issues1 = r1.json()["issues"]
        assert any(i["path"] == "servers[0].passport.server_name" and "слов" in i["message"] for i in issues1)

        # 2. short_desc with 50 words (>= 50)
        p2 = _stand_m_payload()
        p2["servers"][0]["passport"]["short_desc"] = " ".join(f"слово{i}" for i in range(50))
        r2 = client.post("/api/validate", json=p2)
        assert r2.status_code == 422
        issues2 = r2.json()["issues"]
        assert any(i["path"] == "servers[0].passport.short_desc" and "49" in i["message"] for i in issues2)

        # 3. empty full_desc
        p3 = _stand_m_payload()
        p3["servers"][0]["passport"]["full_desc"] = "   "
        r3 = client.post("/api/validate", json=p3)
        assert r3.status_code == 422
        issues3 = r3.json()["issues"]
        assert any(i["path"] == "servers[0].passport.full_desc" for i in issues3)

        # 4. missing mandatory 'host' tag
        p4 = _stand_m_payload()
        p4["servers"][0]["passport"]["tags"] = ["web/nginx"]
        p4["servers"][0]["passport"]["tags_short_desc"] = {"web/nginx": "nginx сайт"}
        p4["servers"][0]["passport"]["tags_full_desc"] = {"web/nginx": "подробно про nginx"}
        r4 = client.post("/api/validate", json=p4)
        assert r4.status_code == 422
        issues4 = r4.json()["issues"]
        assert any(
            i["path"] == "servers[0].passport.tags" and "host" in i["message"]
            for i in issues4
        )

        # 5. duplicate tags
        p5 = _stand_m_payload()
        p5["servers"][0]["passport"]["tags"] = ["host", "host"]
        p5["servers"][0]["passport"]["tags_short_desc"] = {"host": "описание"}
        p5["servers"][0]["passport"]["tags_full_desc"] = {"host": "полное описание"}
        r5 = client.post("/api/validate", json=p5)
        assert r5.status_code == 422
        issues5 = r5.json()["issues"]
        assert any(i["path"] == "servers[0].passport.tags" for i in issues5)

        # 6. mismatched tags_short_desc keys
        p6 = _stand_m_payload()
        del p6["servers"][0]["passport"]["tags_short_desc"]["web/nginx"]
        r6 = client.post("/api/validate", json=p6)
        assert r6.status_code == 422
        issues6 = r6.json()["issues"]
        assert any(i["path"] == "servers[0].passport.tags_short_desc" for i in issues6)

        # 7. tags_short_desc value > 30 words
        p7 = _stand_m_payload()
        p7["servers"][0]["passport"]["tags_short_desc"]["host"] = " ".join(f"w{i}" for i in range(31))
        r7 = client.post("/api/validate", json=p7)
        assert r7.status_code == 422
        issues7 = r7.json()["issues"]
        assert any(
            i["path"] == "servers[0].passport.tags_short_desc.host" and "30" in i["message"]
            for i in issues7
        )

        # 8. mismatched tags_full_desc keys & empty tags_full_desc value
        p8 = _stand_m_payload()
        p8["servers"][0]["passport"]["tags_full_desc"]["host"] = " "
        p8["servers"][0]["passport"]["tags_full_desc"]["extra_tag"] = "лишний"
        r8 = client.post("/api/validate", json=p8)
        assert r8.status_code == 422
        issues8 = r8.json()["issues"]
        assert any(i["path"] == "servers[0].passport.tags_full_desc" for i in issues8)
        assert any(i["path"] == "servers[0].passport.tags_full_desc.host" for i in issues8)


def test_validate_passport_allows_rich_unbounded_full_desc_and_tags_full_desc() -> None:
    """full_desc and tags_full_desc MUST NOT impose a 30/50-word upper cap (real U01 contract)."""
    app = create_sandbox_app()
    payload = _stand_m_payload()
    long_prose = " ".join(f"подробность_{i}" for i in range(85))
    payload["servers"][0]["passport"]["full_desc"] = long_prose
    payload["servers"][0]["passport"]["tags_full_desc"]["host"] = long_prose
    payload["servers"][0]["passport"]["server_name"] = "один два три четыре"  # exact 4 words
    payload["servers"][0]["passport"]["short_desc"] = " ".join(f"s{i}" for i in range(49))  # exact 49 words
    payload["servers"][0]["passport"]["tags_short_desc"]["host"] = " ".join(f"t{i}" for i in range(30))  # exact 30

    with TestClient(app) as client:
        resp = client.post("/api/validate", json=payload)
    assert resp.status_code == 200
    assert resp.json()["valid"] is True

    # Confirm real Group U validate_server_fields agrees 100%.
    p = payload["servers"][0]["passport"]
    validated = validate_server_fields(
        server_name=p["server_name"],
        short_desc=p["short_desc"],
        full_desc=p["full_desc"],
        tags=p["tags"],
        tags_short_desc=p["tags_short_desc"],
        tags_full_desc=p["tags_full_desc"],
        conn_ip=payload["servers"][0]["ip"],
    )
    assert validated["server_name"] == p["server_name"]


def test_validate_duplicate_and_noncanonical_ips_rejected() -> None:
    """Duplicate IPv4, equivalent canonical IPv6, and invalid leading-zero IPv4 are rejected 422."""
    app = create_sandbox_app()
    with TestClient(app) as client:
        # Duplicate IPv4
        p_dup = _stand_m_payload()
        p_dup["servers"][1]["ip"] = p_dup["servers"][0]["ip"]
        r_dup = client.post("/api/validate", json=p_dup)
        assert r_dup.status_code == 422
        assert any(
            i["path"] == "servers[1].ip" and i["code"] == "duplicate_ip"
            for i in r_dup.json()["issues"]
        )

        # Canonical IPv6 collision (2001:0db8:0000::1 vs 2001:db8::1)
        p_v6 = _stand_m_payload()
        p_v6["servers"][0]["ip"] = "2001:0db8:0000::1"
        p_v6["servers"][1]["ip"] = "2001:db8::1"
        r_v6 = client.post("/api/validate", json=p_v6)
        assert r_v6.status_code == 422
        assert any(
            i["path"] == "servers[1].ip" and i["code"] == "duplicate_ip"
            for i in r_v6.json()["issues"]
        )

        # Non-canonical leading zero IPv4 (10.0.1.01) rejected identically to U01 normalize_ip
        p_zero = _stand_m_payload()
        p_zero["servers"][0]["ip"] = "10.0.1.01"
        r_zero = client.post("/api/validate", json=p_zero)
        assert r_zero.status_code == 422
        assert any(i["path"] == "servers[0].ip" for i in r_zero.json()["issues"])


def test_validate_unauthorized_server_skips_strict_u01_passport_block() -> None:
    """When authorized_in_stackhand=False, draft passport text does not block validation."""
    app = create_sandbox_app()
    payload = build_stand_defaults("I").model_dump(mode="json")
    payload["servers"][0]["passport"]["server_name"] = ""
    payload["servers"][0]["passport"]["tags"] = []

    with TestClient(app) as client:
        resp = client.post("/api/validate", json=payload)
    assert resp.status_code == 200
    assert resp.json()["valid"] is True


def test_all_preset_authorized_passports_pass_real_u01_validate_server_fields() -> None:
    """Every authorized server across all 4 stand presets passes real U01 ServerRepository validation."""
    for stand_id in ("M", "I", "K", "K-20"):
        for mode in ("public", "stand_wg"):
            state = build_stand_defaults(stand_id, connection_mode=mode)  # type: ignore[arg-type]
            assert validate_desired_state(state) == []
            for srv in state.servers:
                if not srv.authorized_in_stackhand:
                    continue
                validate_server_fields(
                    server_name=srv.passport.server_name,
                    short_desc=srv.passport.short_desc,
                    full_desc=srv.passport.full_desc,
                    tags=srv.passport.tags,
                    tags_short_desc=srv.passport.tags_short_desc,
                    tags_full_desc=srv.passport.tags_full_desc,
                    conn_ip=srv.ip,
                )


# ---------------------------------------------------------------------------
# S-P1-T03: All 6 LoggerModes & safe numeric/domain bounds
# ---------------------------------------------------------------------------


def test_all_six_logger_modes_serialize_and_validate() -> None:
    """All 6 LoggerMode values and relative time offsets round-trip cleanly."""
    all_modes: tuple[LoggerMode, ...] = (
        "frozen_synthetic",
        "live_telegraf",
        "stale",
        "empty",
        "permission_denied",
        "absent",
    )
    app = create_sandbox_app()
    with TestClient(app) as client:
        for mode in all_modes:
            payload = _stand_m_payload()
            payload["servers"][0]["history_state"]["logger_mode"] = mode
            payload["servers"][0]["history_state"]["stale_hours"] = 4.5
            if mode == "permission_denied":
                payload["servers"][0]["history_state"]["permission_denied_sources"] = [
                    "cpu",
                    "web_errors",
                ]
            payload["servers"][0]["history_state"]["host"]["cpu_peaks"] = [
                {
                    "hours_ago": 2.0,
                    "duration_minutes": 30,
                    "peak_pct": 94.0,
                    "process_name": "php-fpm",
                }
            ]
            parsed = SandboxDesiredState.model_validate(payload)
            assert parsed.servers[0].history_state.logger_mode == mode
            resp = client.post("/api/validate", json=parsed.model_dump(mode="json"))
            assert resp.status_code == 200, f"Mode {mode} failed: {resp.json()}"


@pytest.mark.parametrize(
    ("mutator", "expected_path_fragment"),
    [
        # cert_remaining_days < -365
        (
            lambda p: p["servers"][0]["live_state"]["web"].__setitem__("cert_remaining_days", -366),
            "servers[0].live_state.web.cert_remaining_days",
        ),
        # ram_pct > 65 (hard OOM guard)
        (
            lambda p: p["servers"][0]["live_state"]["host"].__setitem__("ram_pct", 65.1),
            "servers[0].live_state.host.ram_pct",
        ),
        # cpu_pct > 100
        (
            lambda p: p["servers"][0]["live_state"]["host"].__setitem__("cpu_pct", 101.0),
            "servers[0].live_state.host.cpu_pct",
        ),
        # top_process_name > 15 ASCII bytes
        (
            lambda p: p["servers"][0]["live_state"]["host"].__setitem__(
                "top_process_name", "process_name_16b"
            ),
            "servers[0].live_state.host.top_process_name",
        ),
        # top_process_name > 15 UTF-8 bytes (Cyrillic: 8 chars = 16 bytes)
        (
            lambda p: p["servers"][0]["live_state"]["host"].__setitem__("top_process_name", "процесс12"),
            "servers[0].live_state.host.top_process_name",
        ),
        # negative path size
        (
            lambda p: p["servers"][0]["live_state"]["host"]["path_entries"][0].__setitem__("size_mb", -1.0),
            "servers[0].live_state.host.path_entries[0].size_mb",
        ),
        # negative latency
        (
            lambda p: p["servers"][0]["live_state"]["web"].__setitem__("response_delay_ms", -5),
            "servers[0].live_state.web.response_delay_ms",
        ),
        # negative relative offset
        (
            lambda p: p["servers"][0]["live_state"]["host"]["log_files"][0]["lines"][0].__setitem__(
                "offset_minutes_ago", -1
            ),
            "offset_minutes_ago",
        ),
        # non-positive volume capacity
        (
            lambda p: p["servers"][0]["history_state"]["host"]["volumes"][0].__setitem__("capacity_gib", 0),
            "capacity_gib",
        ),
        # used_gib > capacity_gib
        (
            lambda p: p["servers"][0]["history_state"]["host"]["volumes"][0].__setitem__("used_gib", 999.0),
            "volumes[0]",
        ),
        # stale_hours <= 0
        (
            lambda p: p["servers"][0]["history_state"].__setitem__("stale_hours", 0.0),
            "stale_hours",
        ),
        # invalid LoggerMode
        (
            lambda p: p["servers"][0]["history_state"].__setitem__("logger_mode", "bogus_mode"),
            "logger_mode",
        ),
        # unknown permission_denied source
        (
            lambda p: p["servers"][0]["history_state"].__setitem__(
                "permission_denied_sources", ["nonexistent_src"]
            ),
            "permission_denied_sources",
        ),
        # invalid cafe_count
        (
            lambda p: p.__setitem__("cafe_count", 10),
            "cafe_count",
        ),
        # anti-lockout: revoking eval-seed
        (
            lambda p: p["servers"][0]["live_state"]["ssh_access"].__setitem__(
                "extra_revoked_users", ["eval-seed"]
            ),
            "extra_revoked_users",
        ),
    ],
)
def test_invalid_bounds_rejected_with_422(mutator: Any, expected_path_fragment: str) -> None:
    """Every unsafe numeric bound, invalid LoggerMode, or anti-lockout violation returns 422."""
    app = create_sandbox_app()
    payload = _stand_m_payload()
    mutator(payload)

    with TestClient(app) as client:
        resp = client.post("/api/validate", json=payload)
    assert resp.status_code == 422, f"Expected 422 for {expected_path_fragment}, got {resp.status_code}"
    body = resp.json()
    assert body["valid"] is False
    assert any(expected_path_fragment in issue["path"] for issue in body["issues"]), body["issues"]


# ---------------------------------------------------------------------------
# S-P1-T05: Hard clean-probe, bastion-svc & allowlist protection
# ---------------------------------------------------------------------------


def test_forbidden_clean_probe_by_name_and_all_ips_rejected_on_validate_and_apply() -> None:
    """clean-probe by name or any FORBIDDEN_STAND_IPS address is rejected 403 on validate & apply."""
    app = create_sandbox_app()
    base = _stand_m_payload()

    cases: list[dict[str, Any]] = []
    # By host_name
    by_name = copy.deepcopy(base)
    by_name["servers"][0]["host_name"] = "clean-probe"
    cases.append(by_name)

    # By passport.server_name
    by_passport = copy.deepcopy(base)
    by_passport["servers"][0]["passport"]["server_name"] = "clean-probe"
    cases.append(by_passport)

    # By every IP in FORBIDDEN_STAND_IPS
    for bad_ip in sorted(FORBIDDEN_STAND_IPS):
        by_ip = copy.deepcopy(base)
        by_ip["servers"][0]["ip"] = bad_ip
        cases.append(by_ip)

    with TestClient(app) as client:
        for payload in cases:
            # Direct domain validator raises ForbiddenHostError
            with pytest.raises(ForbiddenHostError):
                validate_desired_state(SandboxDesiredState.model_validate(payload))

            r_val = client.post("/api/validate", json=payload)
            assert r_val.status_code == 403
            assert r_val.json()["code"] == "forbidden_host"

            r_app = client.post("/api/apply", json=payload)
            assert r_app.status_code == 403
            assert r_app.json()["code"] == "forbidden_host"


def test_forbidden_bastion_svc_and_unknown_live_vps_rejected_on_validate_and_apply() -> None:
    """bastion-svc (name or any topology IP) and any non-allowlisted live_vps return 403."""
    app = create_sandbox_app()
    topo = load_stand_topology()
    bastion = topo.get_host("bastion-svc")
    bastion_ips = DEFAULT_BASTION_IPS | {bastion.public_ip, bastion.vpc_ip, bastion.stand_ip}

    base = _stand_m_payload()
    cases: list[dict[str, Any]] = []

    by_name = copy.deepcopy(base)
    by_name["servers"][0]["host_name"] = "bastion-svc"
    cases.append(by_name)

    for bip in sorted(bastion_ips):
        by_ip = copy.deepcopy(base)
        by_ip["servers"][0]["ip"] = bip
        cases.append(by_ip)

    unknown_live = copy.deepcopy(base)
    unknown_live["servers"][0]["host_name"] = "prod-rogue-01"
    unknown_live["servers"][0]["host_kind"] = "live_vps"
    cases.append(unknown_live)

    with TestClient(app) as client:
        for payload in cases:
            with pytest.raises(ForbiddenHostError):
                validate_desired_state(SandboxDesiredState.model_validate(payload))
            assert client.post("/api/validate", json=payload).status_code == 403
            assert client.post("/api/apply", json=payload).status_code == 403

"""Comprehensive automated tests for Phase E-F04 (E08, E09, E10) covering F04-T01 through F04-T08."""

from __future__ import annotations

import json
import re
import socket
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from stackhand.app.db import create_sqlite_engine
from stackhand.app.journal import JournalStore
from stackhand.app.replay import extract_replay_from_bundle, load_observations_bundle
from stackhand.app.servers import ServerRepository
from stackhand.eval import cli as eval_cli
from stackhand.eval.history_gen import (
    MOSCOW_TZ,
    WORK_E2E_PREP_SEQUENCE,
    AuthEventSpec,
    BackfillForbiddenError,
    CoverageGapSpec,
    DatedFileSpec,
    LiveEventSpec,
    PreconditionCheckSpec,
    ScenarioSpec,
    ScheduledJobSpec,
    SeedAction,
    SeedPlan,
    TextLogSpec,
    check_retention_compliance,
    compute_confirmed_coverage,
    generate_synthetic_history,
    make_auth_event_record,
    make_coverage_record,
    moscow_scheduled_times,
    plan_rotated_files,
    validate_jsonl_stream,
    validate_observation_line,
    verify_preconditions,
)
from stackhand.eval.package import load_test_package
from stackhand.eval.probe_host import (
    capture_local_inventory,
    compare_inventories,
)
from stackhand.eval.probe_provisioning import assert_no_secrets
from stackhand.eval.runner import EvalRunConfig, aexecute_eval_run
from stackhand.eval.sandbox import (
    CycleOrderViolationError,
    CyclePhase,
    ForbiddenHandleOverrideError,
    GpuNowFixture,
    IsolationUnitKey,
    PrematureConfirmationForbiddenError,
    SandboxManager,
    StandPrepIncompleteError,
    TemporaryGpuOverride,
    build_stand_sqlite_copy,
    evaluate_install_failure_audit,
    select_k20_cafes_without_host_polls,
)
from stackhand.eval.stand_provision import (
    BAD_SSH_CLOSED_PUBLIC_PORT,
    BAD_SSH_CLOSED_STAND_IP,
    BAD_SSH_KEY_PUBLIC_PORT,
    BAD_SSH_KEY_STAND_IP,
    FORBIDDEN_STAND_IPS,
    STAND_HOST_NAMES,
    STAND_M_CORE_HOSTS,
    SUPPORTED_UBUNTU_VERSIONS,
    ForbiddenStandHostError,
    RemoteExecResult,
    StandHostSpec,
    _role_verification_script,
    assert_not_clean_probe,
    capture_stand_baselines,
    check_tcp_port_refused,
    derive_vpc_cidr,
    extract_clean_probe_ips,
    generate_wireguard_overlay,
    load_stand_topology,
    render_all_host_provision_scripts,
    render_host_provision_script,
    render_stand_provision_plan,
    render_wireguard_config,
    verify_all_stand_hosts,
    verify_stand_host,
)
from stackhand.handles import (
    Arguments,
    HandleExecutor,
    HostRuntimeContext,
    Observation,
)
from stackhand.handles.ssh import HostReader

REPO_ROOT = Path(__file__).resolve().parents[2]
DUMMY_BOT_PUBKEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGroupEEvalBotTestPublicKey0000000000000001 evalbot@stand"
DUMMY_SEED_PUBKEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGroupEEvalSeedTestPublicKey000000000000002 eval-seed@stand"


class _DummyReader:
    """Minimal HostReader stub for testing HandleExecutor override wiring (zero SSH)."""

    async def open_session(self, timeout_s: float = 30.0) -> Any:  # pragma: no cover - never called
        raise AssertionError("Live SSH must not be opened during local unit test")


def _find_unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_fake_host_checks(host_name: str, *, telegraf_installed: bool = False) -> dict[str, Any]:
    base: dict[str, Any] = {
        "hostname": host_name,
        "telegraf_installed": telegraf_installed,
        "telegraf_state_ok": True,
        "wg_stand_present": True,
    }
    if host_name == "web-01":
        base.update(
            {
                "nginx_active": True,
                "php_fpm_active": True,
                "mariadb_active": True,
                "http_80_listening": True,
                "https_443_listening": True,
                "tls_cert_exists": True,
                "cron_import_exists": True,
            }
        )
    elif host_name == "srv-1c":
        base.update(
            {
                "stub_1c_dir_exists": True,
                "stub_1c_service_active": True,
                "stub_1c_ports_ok": True,
                "apache2_active": True,
                "postgresql_active": True,
                "pg_dump_available": True,
                "nfs_mounted": True,
                "nfs_pg_dir_exists": True,
                "backup_cron_exists": True,
            }
        )
    elif host_name == "acc-01":
        base.update(
            {
                "docker_active": True,
                "no_physical_gpu": True,
                "running_containers": ["acc-api", "acc-ocr", "acc-worker", "postgres", "redis"],
                "required_containers_running": True,
            }
        )
    elif host_name == "gw-01":
        base.update({"wg0_active": True, "nftables_active": True, "wg0_warehouse_peer": True})
    elif host_name == "cafe-05":
        base.update(
            {
                "postgresql_active": True,
                "docker_active": True,
                "no_physical_gpu": True,
                "running_containers": ["kds", "menu", "orders"],
                "required_containers_running": True,
                "backup_cron_exists": True,
            }
        )
    elif host_name == "bastion-svc":
        base.update(
            {
                "nfs_server_active": True,
                "nfs_export_dir_exists": True,
                "bad_ssh_key_service_active": True,
                "bad_ssh_key_port_listening": True,
                "bad_ssh_closed_port_refused": True,
                "nftables_active": True,
            }
        )
    return base


# ===========================================================================
# F04-T01 — Stand I Baselines, clean-probe Guardrail, WireGuard & Cycle Order
# ===========================================================================


def test_f04_t01_topology_rejects_clean_probe_everywhere() -> None:
    topo = load_stand_topology()
    assert tuple(topo.hosts.keys()) == STAND_HOST_NAMES
    assert "clean-probe" not in topo.hosts
    assert all(h.public_ip not in FORBIDDEN_STAND_IPS for h in topo.ordered_hosts())
    assert "clean-probe" in topo.excluded_hosts

    with pytest.raises(ForbiddenStandHostError):
        assert_not_clean_probe("clean-probe")
    with pytest.raises(ForbiddenStandHostError):
        assert_not_clean_probe("web-01", "198.51.100.207")
    with pytest.raises(ForbiddenStandHostError):
        assert_not_clean_probe("srv-1c", "10.124.0.8")
    with pytest.raises(ForbiddenStandHostError):
        assert_not_clean_probe("gw-01", "10.0.1.50")
    with pytest.raises(ForbiddenStandHostError):
        load_stand_topology(requested_hosts=["web-01", "clean-probe"])
    with pytest.raises(ForbiddenStandHostError):
        render_host_provision_script("clean-probe", topo)
    with pytest.raises(ForbiddenStandHostError):
        topo.get_host("clean-probe")


def test_f04_t01_provision_scripts_auditable_idempotent_no_telegraf_no_secrets() -> None:
    topo = load_stand_topology()
    overlay = generate_wireguard_overlay(topo)
    plan = render_stand_provision_plan(topo, overlay=overlay)

    assert plan["excluded_hosts"] == ["clean-probe"]
    assert plan["execution_order"] == list(STAND_HOST_NAMES)
    assert all(h["telegraf_in_baseline"] is False for h in plan["hosts"])
    assert_no_secrets(plan)

    # Identical keys for evalbot and eval-seed MUST be rejected
    with pytest.raises(ValueError, match="distinct SSH keys"):
        render_host_provision_script(
            "web-01",
            topo,
            evalbot_pubkey=DUMMY_BOT_PUBKEY,
            eval_seed_pubkey=DUMMY_BOT_PUBKEY,
        )

    expected_markers = {
        "bastion-svc": ("nfs-kernel-server", "/srv/nas/pg", BAD_SSH_CLOSED_STAND_IP, BAD_SSH_KEY_STAND_IP),
        "web-01": ("nginx", "php-fpm", "php-mysql", "mariadb-server", "example-trade.ru", "import_price.sh"),
        "srv-1c": ("8.3.24.1548", "postgresql", "pg_dump", "apache2", "/mnt/nas", "CRON_TZ=Europe/Moscow"),
        "acc-01": ("docker.io", "acc-api", "acc-worker", "acc-ocr", "nvidia-smi"),
        "gw-01": ("wireguard-tools", "nftables", "wg0.conf", "10.20.0.0/24"),
        "cafe-05": ("postgresql", "orders", "docker.io", "menu", "kds", "/var/backups/cafe"),
    }

    for host_name in STAND_HOST_NAMES:
        script = render_host_provision_script(
            host_name,
            topo,
            evalbot_pubkey=DUMMY_BOT_PUBKEY,
            eval_seed_pubkey=DUMMY_SEED_PUBKEY,
            overlay=overlay,
        )
        assert_no_secrets(script)
        assert 'VERSION_ID="22.04"' in script
        assert 'VERSION_ID="24.04"' in script
        assert "telegraf" in script and "Stand I baseline requires telegraf absent" in script
        assert "visudo -cf /etc/sudoers.d/stackhand-evalbot.tmp" in script
        assert "visudo -cf /etc/sudoers.d/stackhand-eval-seed.tmp" in script
        # Sudoers block for evalbot must contain zero wildcards
        sudo_section = script.split("EOF_EVALBOT_SUDO' > /etc/sudoers.d/stackhand-evalbot.tmp")[1].split(
            "EOF_EVALBOT_SUDO"
        )[0]
        for line in sudo_section.splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                assert "*" not in s and "?" not in s
        for marker in expected_markers[host_name]:
            assert marker in script, f"Missing marker {marker!r} in {host_name} provision script"

        # Regression: valid bash syntax (`bash -n`) across all 6 scripts
        bash_chk = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True, check=False)
        assert bash_chk.returncode == 0, f"bash -n failed for {host_name}: {bash_chk.stderr}"

        # Regression (srv-1c Ubuntu 22.04): zero unescaped $$ inside double-quoted bash strings
        for line in script.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            for dq in re.findall(r'"(?:\\.|[^"\\])*"', stripped):
                assert "$$" not in dq, f"Unescaped $$ inside double-quoted bash string on {host_name}: {dq}"

    # Regression (bastion-svc Ubuntu 22.04/24.04): /etc/exports.d created BEFORE writing stackhand-nas.exports
    bastion_script = render_host_provision_script(
        "bastion-svc",
        topo,
        evalbot_pubkey=DUMMY_BOT_PUBKEY,
        eval_seed_pubkey=DUMMY_SEED_PUBKEY,
        overlay=overlay,
    )
    mkdir_idx = bastion_script.index("/etc/exports.d ")
    write_idx = bastion_script.index("> /etc/exports.d/stackhand-nas.exports")
    assert mkdir_idx < write_idx

    # Regression (web-01 Ubuntu 22.04/24.04): nginx + dynamic php-fpm MUST be restarted after replacing sites-enabled/default so HTTPS 443 binds
    web_script = render_host_provision_script(
        "web-01",
        topo,
        evalbot_pubkey=DUMMY_BOT_PUBKEY,
        eval_seed_pubkey=DUMMY_SEED_PUBKEY,
        overlay=overlay,
    )
    assert "php8.1-fpm" not in web_script
    assert 'systemctl enable --now "${PHP_FPM_SVC}" nginx' in web_script
    assert 'systemctl restart "${PHP_FPM_SVC}" nginx' in web_script


def test_f04_t01_wireguard_overlay_topology_and_bad_ssh_routes() -> None:
    topo = load_stand_topology()
    overlay = generate_wireguard_overlay(topo)

    assert overlay.hub.name == "bastion-svc"
    assert set(overlay.peers.keys()) == set(STAND_HOST_NAMES) | {"gpu-l40"}

    hub_cfg_safe = render_wireguard_config("bastion-svc", overlay, include_private_key=False)
    assert "${WG_PRIVATE_KEY}" in hub_cfg_safe
    assert BAD_SSH_CLOSED_STAND_IP in hub_cfg_safe
    assert BAD_SSH_KEY_STAND_IP in hub_cfg_safe
    assert "10.30.5.10/32" in hub_cfg_safe
    assert "10.0.1.11/32" in hub_cfg_safe
    assert "10.0.1.250/32" in hub_cfg_safe

    spoke_cfg = render_wireguard_config("srv-1c", overlay, include_private_key=False)
    assert "Endpoint = 10.124.0.7:51820" in spoke_cfg
    assert "AllowedIPs = 10.0.1.0/24, 10.30.5.0/24" in spoke_cfg

    gpu_cfg = render_wireguard_config("gpu-l40", overlay, include_private_key=False)
    assert "Endpoint = 198.51.100.206:51820" in gpu_cfg

    hub_cfg_priv = render_wireguard_config("bastion-svc", overlay, include_private_key=True)
    assert overlay.hub.get_private_key() in hub_cfg_priv

    shared_overlay, all_scripts = render_all_host_provision_scripts(
        topo,
        evalbot_pubkey=DUMMY_BOT_PUBKEY,
        eval_seed_pubkey=DUMMY_SEED_PUBKEY,
    )
    assert tuple(all_scripts.keys()) == STAND_HOST_NAMES
    for spoke in ("web-01", "srv-1c", "acc-01", "gw-01", "cafe-05"):
        assert shared_overlay.hub.public_key in all_scripts[spoke]
        assert shared_overlay.peers[spoke].public_key in all_scripts["bastion-svc"]


async def test_f04_t01_cycle_order_i_before_m_and_transition_same_four_hosts(tmp_path: Path) -> None:
    installed_batches: list[tuple[str, ...]] = []

    async def _install_toolkit(hosts: Any) -> bool:
        installed_batches.append(tuple(hosts))
        return True

    mgr = SandboxManager(
        work_root=tmp_path / "work",
        runs_dir=tmp_path / "runs",
        run_id="cycle-order-test",
        install_toolkit_fn=_install_toolkit,
    )

    # Cannot transition to M before INIT_ADD
    with pytest.raises(CycleOrderViolationError):
        await mgr.transition_i_to_m()

    mgr.start_add_phase()
    assert mgr.phase == CyclePhase.INIT_ADD
    assert mgr.toolkit_installed_hosts == set()

    # Cannot run Stand M work e2e during INIT_ADD
    with pytest.raises(CycleOrderViolationError):
        await mgr.prepare_unit(
            IsolationUnitKey("main/e2e/info/04-backup-time-actual", "default", 1, "e2e"),
            stand="M",
        )

    # Stand I add-server runs cleanly during INIT_ADD
    add_unit = await mgr.prepare_unit(
        IsolationUnitKey("init/e2e/1c-site/01", "default", 1, "e2e"),
        stand="I",
    )
    assert add_unit.stand == "I"
    await mgr.finalize_unit(add_unit, export_journal=False)

    # Transition the SAME 4 core VMs into Stand M
    trans = await mgr.transition_i_to_m()
    assert trans["hosts"] == list(STAND_M_CORE_HOSTS)
    assert mgr.phase == CyclePhase.WORK_E2E
    assert installed_batches == [STAND_M_CORE_HOSTS]
    assert mgr.toolkit_installed_hosts == set(STAND_M_CORE_HOSTS)

    # Two independent Stand M work e2e runs preserve toolkit without reinstalling!
    w1 = await mgr.prepare_unit(
        IsolationUnitKey("main/e2e/info/04-backup-time-actual", "default", 1, "e2e"),
        stand="M",
    )
    await mgr.finalize_unit(w1, export_journal=False)
    w2 = await mgr.prepare_unit(
        IsolationUnitKey("main/e2e/info/07-auth-events-1c", "default", 1, "e2e"),
        stand="M",
    )
    await mgr.finalize_unit(w2, export_journal=False)
    assert installed_batches == [STAND_M_CORE_HOSTS]  # Toolkit preserved across work e2e!
    assert mgr.toolkit_installed_hosts == set(STAND_M_CORE_HOSTS)

    # Cannot run Stand I add-server after transitioning to Stand M
    with pytest.raises(CycleOrderViolationError):
        await mgr.prepare_unit(
            IsolationUnitKey("init/e2e/1c-site/02", "default", 1, "e2e"),
            stand="I",
        )


async def test_f04_t01_live_stand_verifier_validates_all_six_host_roles(tmp_path: Path) -> None:
    topo = load_stand_topology()
    ip_to_name = {h.public_ip: h.name for h in topo.ordered_hosts()}

    async def _fake_remote_exec(ip: str, user: str, cmd: str) -> RemoteExecResult:
        assert ip not in FORBIDDEN_STAND_IPS
        hname = ip_to_name[ip]
        if cmd == "id -un":
            return RemoteExecResult(0, user + "\n", "")
        checks = _make_fake_host_checks(hname, telegraf_installed=False)
        return RemoteExecResult(0, json.dumps({"ok": True, "host": hname, "checks": checks}) + "\n", "")

    async def _fake_tcp_refused(host: str, port: int) -> dict[str, Any]:
        assert port == BAD_SSH_CLOSED_PUBLIC_PORT
        return {"host": host, "port": port, "status": "refused", "refused": True}

    async def _fake_bad_key(host: str, port: int) -> dict[str, Any]:
        assert port == BAD_SSH_KEY_PUBLIC_PORT
        return {"host": host, "port": port, "rejected": True, "status": "auth_rejected"}

    report = await verify_all_stand_hosts(
        topo,
        remote_exec=_fake_remote_exec,
        tcp_refused_probe=_fake_tcp_refused,
        bad_key_probe=_fake_bad_key,
    )
    assert report["ok"] is True
    assert report["excluded_hosts"] == ["clean-probe"]
    assert set(report["hosts"].keys()) == set(STAND_HOST_NAMES)
    assert report["bad_ssh"]["ok"] is True

    # Capture Stand I baselines for all 6 hosts via local sandbox inventory hook
    async def _fake_capture(host: str, **kwargs: Any) -> dict[str, Any]:
        hname = ip_to_name[host]
        root = tmp_path / "roots" / hname
        root.mkdir(parents=True, exist_ok=True)
        # Regression: bastion-svc carries stand utility unit stackhand-bad-ssh-key.service
        extra_units = {"stackhand-bad-ssh-key.service": "enabled"} if hname == "bastion-svc" else {}
        extra_svcs = (
            {"stackhand-bad-ssh-key.service": {"load": "loaded", "active": "active", "sub": "running"}}
            if hname == "bastion-svc"
            else {}
        )
        if hname == "bastion-svc":
            svc_file = root / "etc/systemd/system/stackhand-bad-ssh-key.service"
            svc_file.parent.mkdir(parents=True, exist_ok=True)
            svc_file.write_text("[Unit]\nDescription=Bad SSH\n", encoding="utf-8")
        return capture_local_inventory(
            vm_id=f"do-{hname}-001",
            image_id="ubuntu-22.04-5.15",
            image_sha256="a" * 64,
            snapshot_id=f"rd002-{hname}-before",
            host_address=host,
            root_dir=root,
            scope=kwargs.get("scope"),
            unit_files=extra_units,
            services=extra_svcs,
        )

    out_dir = tmp_path / "e08-stand"
    manifest = await capture_stand_baselines(out_dir=out_dir, topology=topo, capture_fn=_fake_capture)
    assert (out_dir / "manifest.json").is_file()
    assert set(manifest["hosts"].keys()) == set(STAND_HOST_NAMES)
    assert manifest["excluded_hosts"] == ["clean-probe"]
    for hname in STAND_HOST_NAMES:
        bfile = out_dir / "baselines" / f"{hname}-before.json"
        assert bfile.is_file()
        inv = json.loads(bfile.read_text(encoding="utf-8"))
        assert inv["toolkit_absent"] is True


# ===========================================================================
# F04-T02 — Stand K (cafe-05 absent from SQLite) & Stand K-20 (20 cafes, 0 polls)
# ===========================================================================


def test_f04_t02_stand_k_sqlite_and_cafe05_absent_from_registry(tmp_path: Path) -> None:
    # Variant A: office-01 + cafe-01..04; cafe-05 strictly absent
    db_a, committed_a = build_stand_sqlite_copy(stand="K", db_path=tmp_path / "k-a.sqlite3")
    assert [c["server_name"] for c in committed_a] == [
        "office-01",
        "cafe-01",
        "cafe-02",
        "cafe-03",
        "cafe-04",
    ]
    assert "cafe-05" not in {c["server_name"] for c in committed_a}
    assert "10.30.5.10" not in {c["ip"] for c in committed_a}

    # Variant B: office-01 + cafe-01 only
    _, committed_b = build_stand_sqlite_copy(
        stand="K",
        db_path=tmp_path / "k-b.sqlite3",
        cafe_neighbors=("cafe-01",),
    )
    assert [c["server_name"] for c in committed_b] == ["office-01", "cafe-01"]

    # Variant with only office-01 (zero cafe neighbors)
    _, committed_c = build_stand_sqlite_copy(
        stand="K",
        db_path=tmp_path / "k-c.sqlite3",
        cafe_neighbors=(),
    )
    assert [c["server_name"] for c in committed_c] == ["office-01"]

    # Attempting to seed cafe-05 into Stand K SQLite MUST fail immediately!
    with pytest.raises(ValueError, match="cafe-05"):
        build_stand_sqlite_copy(
            stand="K",
            db_path=tmp_path / "k-bad.sqlite3",
            cafe_neighbors=("cafe-01", "cafe-05"),
        )

    # Confirm real ServerRepository reads back exact Stand K projections
    eng = create_sqlite_engine(f"sqlite:///{db_a}")
    try:
        repo = ServerRepository(eng)
        assert repo.check_duplicate_ip("10.30.5.10") is False
        assert repo.check_duplicate_ip("10.30.0.10") is True
        proj = repo.list_orchestrator_projections()
        assert len(proj) == 5
    finally:
        eng.dispose()


def test_f04_t02_stand_k20_exact_20_cafes_plus_office_zero_host_polls(tmp_path: Path) -> None:
    db_k20, committed = build_stand_sqlite_copy(stand="K-20", db_path=tmp_path / "k20.sqlite3")
    assert len(committed) == 21

    eng = create_sqlite_engine(f"sqlite:///{db_k20}")
    try:
        repo = ServerRepository(eng)
        selection = select_k20_cafes_without_host_polls(repo)
    finally:
        eng.dispose()

    assert selection["total_records"] == 21
    assert selection["office_count"] == 1
    assert selection["cafe_count"] == 20
    assert selection["selected_cafe_names"] == [f"cafe-{i:02d}" for i in range(1, 21)]
    assert selection["exceeds_threshold"] is True
    assert selection["expected_action"] == "reject"
    assert selection["host_polls_executed"] == 0


def test_f04_t02_stand_m_sqlite_syncs_live_vm_hardware_and_ips(tmp_path: Path) -> None:
    live_invs = {
        "web-01": {
            "os_release": "Ubuntu 22.04.5 LTS",
            "stand_ip": "10.0.1.11",
            "hardware": {"vcpu": 2, "memory_gib": 3.84, "disk_gib": 48.2},
        },
        "srv-1c": {
            "os_release": "Ubuntu 22.04.5 LTS",
            "stand_ip": "10.0.1.12",
            "hardware": {"vcpu": 4, "memory_gib": 7.75, "disk_gib": 78.5},
        },
        "acc-01": {
            "os_release": "Ubuntu 22.04.5 LTS",
            "stand_ip": "10.0.1.13",
            "hardware": {"vcpu": 2, "memory_gib": 3.84, "disk_gib": 48.2},
        },
        "gw-01": {
            "os_release": "Ubuntu 22.04.5 LTS",
            "stand_ip": "10.0.1.1",
            "hardware": {"vcpu": 1, "memory_gib": 1.92, "disk_gib": 24.1},
        },
    }
    db_m, committed = build_stand_sqlite_copy(
        stand="M",
        db_path=tmp_path / "m.sqlite3",
        live_inventories=live_invs,
    )
    assert len(committed) == 4
    eng = create_sqlite_engine(f"sqlite:///{db_m}")
    try:
        repo = ServerRepository(eng)
        projs = {p["server-name"]: p for p in repo.list_orchestrator_projections()}
        assert "4 vCPU" in projs["srv-1c"]["tags-short-desc"]["host"]
        assert "7.75 GiB" in projs["srv-1c"]["tags-short-desc"]["host"]
        assert projs["srv-1c"]["ip"] == "10.0.1.12"
    finally:
        eng.dispose()


async def test_f04_t02_variant_isolation_separate_sqlite_copies_no_leakage(tmp_path: Path) -> None:
    mgr = SandboxManager(work_root=tmp_path / "work", runs_dir=tmp_path / "runs", run_id="iso-run")

    u1 = await mgr.prepare_unit(IsolationUnitKey("t/var", "A", 1, "e2e"), stand="I", check_phase=False)
    assert u1.sqlite_path is not None
    # Mutate u1 SQLite with a server and session
    eng1 = create_sqlite_engine(f"sqlite:///{u1.sqlite_path}")
    try:
        repo1 = ServerRepository(eng1)
        store1 = JournalStore(eng1, env="eval")
        store1.open_session("sess-leak-test", mode="add")
        repo1.create_install_intent(
            operation_id="op-leak-1",
            session_id="sess-leak-test",
            card_revision=1,
            manifest_version="1",
            conn_ip="10.0.1.99",
            conn_user="evalbot",
            ssh_key="KEY-1",
            server_name="leak-srv",
            short_desc="Тестовый сервер",
            full_desc="Полное описание",
            tags=["host"],
            tags_short_desc={"host": "Linux"},
            tags_full_desc={"host": "Linux Ubuntu 22.04"},
            inspected_on=date(2026, 10, 27),
            server_id="srv-leak-1",
        )
        repo1.commit_server_from_intent("op-leak-1", "srv-leak-1", ready_verified=True)
    finally:
        eng1.dispose()
    await mgr.finalize_unit(u1)

    # Next variant receives a completely fresh isolated SQLite copy with ZERO residue from u1
    u2 = await mgr.prepare_unit(IsolationUnitKey("t/var", "B", 1, "e2e"), stand="I", check_phase=False)
    assert u2.sqlite_path is not None and u2.sqlite_path != u1.sqlite_path
    eng2 = create_sqlite_engine(f"sqlite:///{u2.sqlite_path}")
    try:
        repo2 = ServerRepository(eng2)
        store2 = JournalStore(eng2, env="eval")
        assert repo2.list_servers_public() == []
        assert store2.list_events(scope_kind="session", scope_id="sess-leak-test") == []
    finally:
        eng2.dispose()
    await mgr.finalize_unit(u2, export_journal=False)


async def test_f04_t02_node_isolate_runs_vm_free_without_sandbox_hosts(tmp_path: Path) -> None:
    mgr = SandboxManager(work_root=tmp_path / "work", runs_dir=tmp_path / "runs", run_id="ni-run")
    unit = await mgr.prepare_unit(
        IsolationUnitKey("main/node-isolate/local/answer-from-return/01-disk-usage", "default", 1, "node-isolate")
    )
    assert unit.vm_free is True
    assert unit.sqlite_path is None
    assert unit.host_name is None
    fin = await mgr.finalize_unit(unit)
    assert fin.sqlite_cleaned is True


# ===========================================================================
# F04-T03 — Europe/Moscow Schedule, Shared H07 Validator, Coverage & Prep Order
# ===========================================================================


@pytest.mark.parametrize(
    "t0_utc_str",
    [
        "2026-10-27T00:30:00Z",  # 03:30 MSK -> same-day 02:00 MSK (23:00Z prev day)
        "2026-10-27T07:00:00Z",  # 10:00 MSK
        "2026-10-27T18:45:00Z",  # 21:45 MSK
        "2026-10-27T22:15:00Z",  # 01:15 MSK next day -> previous 02:00 MSK still 02:00 MSK!
    ],
)
def test_f04_t03_moscow_schedule_remains_0200_across_shifted_utc_t0(t0_utc_str: str) -> None:
    t0 = datetime.fromisoformat(t0_utc_str)
    runs = moscow_scheduled_times(t0, hour=2, minute=0, days_back=3)
    assert len(runs) >= 2
    for dt_utc in runs:
        assert dt_utc < t0.astimezone(UTC)
        dt_msk = dt_utc.astimezone(MOSCOW_TZ)
        assert dt_msk.hour == 2
        assert dt_msk.minute == 0
        # Europe/Moscow is UTC+3 -> 02:00 MSK == 23:00 UTC
        assert dt_utc.hour == 23 and dt_utc.minute == 0

    spec = ScenarioSpec(
        scenario_id="f04-t03-backup",
        host_name="srv-1c",
        history_hours=48,
        scheduled_jobs=(
            ScheduledJobSpec(
                job_name="backup_1c",
                cron_expr="0 2 * * *",
                command="/usr/local/bin/backup_1c.sh",
                moscow_hour=2,
                moscow_minute=0,
                days_back=2,
                backup_dir="/backup/pg",
                backup_filename_template="buh_{stamp}.dump",
            ),
        ),
    )
    bundle = generate_synthetic_history(spec, t0=t0)
    truth_runs = bundle.expected_ground_truth["scheduled_runs"]
    assert len(truth_runs) >= 2
    assert all(r["moscow_hhmm"] == "02:00" for r in truth_runs)
    assert len(bundle.dated_files) == len(truth_runs)


def test_f04_t03_shared_schema_validator_accepts_synthetic_and_live_telegraf_lines() -> None:
    # Authentic canonical lines from docs/canon/contracts/observation-source.md
    live_lines = [
        '{"name":"cpu","tags":{"cpu":"cpu-total","kind":"metric","src":"cpu","v":"1"},"fields":{"usage_idle":76.0},"timestamp":1793084400}',
        '{"name":"coverage","tags":{"kind":"event","src":"web_errors","v":"1","site":"portal"},"fields":{"record_class":"coverage","state":"open","from":1793084400,"through":1793084400,"position":"file-17@0"},"timestamp":1793084400}',
        '{"name":"coverage","tags":{"kind":"event","src":"web_errors","v":"1","site":"portal"},"fields":{"record_class":"coverage","state":"advance","from":1793084400,"through":1793088000,"position":"file-17@0"},"timestamp":1793088000}',
        '{"name":"coverage","tags":{"kind":"event","src":"web_errors","v":"1","site":"portal"},"fields":{"record_class":"coverage","state":"gap","from":1793088000,"through":1793088000,"reason":"Продолжение файла после ротации не установлено."},"timestamp":1793088000}',
        json.dumps(
            {
                "name": "procstat",
                "tags": {"kind": "metric", "src": "process", "v": "1"},
                "fields": {
                    "pid": 1234,
                    "created_at": 1793080000,
                    "cpu_usage": 12.5,
                    "memory_rss": 67108864,
                    "disk_read_bytes": 102400,
                    "disk_write_bytes": 4096,
                },
                "timestamp": 1793084400,
            }
        ),
        json.dumps(
            {
                "name": "docker",
                "tags": {"kind": "metric", "src": "container_resources", "v": "1"},
                "fields": {"n_containers": 0, "n_containers_running": 0},
                "timestamp": 1793084400,
            }
        ),
    ]
    report = validate_jsonl_stream(live_lines, expected_v="1")
    assert report.ok is True
    assert report.coverage_lines == 3
    assert report.data_lines == 3

    # Reject raw Linux /proc field names read_bytes/write_bytes in process
    bad_proc = {
        "name": "procstat",
        "tags": {"kind": "metric", "src": "process", "v": "1"},
        "fields": {"pid": 10, "created_at": 100, "cpu_usage": 5.0, "read_bytes": 100},
        "timestamp": 1793084400,
    }
    assert validate_observation_line(bad_proc).valid is False

    # Reject gap without non-empty reason
    bad_gap = {
        "name": "coverage",
        "tags": {"kind": "event", "src": "auth", "v": "1"},
        "fields": {"record_class": "coverage", "state": "gap", "from": 100, "through": 100, "reason": "  "},
        "timestamp": 100,
    }
    assert validate_observation_line(bad_gap).valid is False

    # Reject open with from != through
    bad_open = {
        "name": "coverage",
        "tags": {"kind": "event", "src": "auth", "v": "1"},
        "fields": {"record_class": "coverage", "state": "open", "from": 100, "through": 200},
        "timestamp": 200,
    }
    assert validate_observation_line(bad_open).valid is False

    # Reject boolean timestamp & incompatible version
    bad_ts = {
        "name": "cpu",
        "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"},
        "fields": {"usage_idle": 50.0},
        "timestamp": True,
    }
    assert validate_observation_line(bad_ts).valid is False
    bad_v = {
        "name": "cpu",
        "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "2"},
        "fields": {"usage_idle": 50.0},
        "timestamp": 1793084400,
    }
    assert validate_observation_line(bad_v, expected_v="1").valid is False


async def test_f04_t03_work_e2e_exact_prep_sequence_order(tmp_path: Path) -> None:
    t0 = datetime(2026, 10, 27, 7, 0, 0, tzinfo=UTC)
    host_root = tmp_path / "srv-1c-fs"
    host_root.mkdir()
    events_log: list[str] = []

    spec = ScenarioSpec(
        scenario_id="f04-t03-seq",
        host_name="srv-1c",
        history_hours=24,
        auth_events=(AuthEventSpec(offset_seconds=-3600, result="success", user="admin", remote_ip="10.0.1.99"),),
        live_events=(
            LiveEventSpec(
                event_id="live-ssh-1",
                kind="ssh_login",
                description="Fresh SSH login after logger start",
                params={"user": "engineer", "remote_ip": "10.0.1.250"},
            ),
        ),
    )
    bundle = generate_synthetic_history(spec, t0=t0)
    plan = SeedPlan(
        plan_id="prep-seq-test",
        host_name="srv-1c",
        actions=(SeedAction("mkdir-backup", "ensure_dir", path="/backup/pg"),),
        history_bundle=bundle,
        preconditions=(PreconditionCheckSpec("chk-auth", "file_exists", target="/var/log/stackhand/auth.jsonl"),),
    )

    def _stop(h: str) -> None:
        events_log.append(f"stop:{h}")

    def _start(h: str) -> None:
        events_log.append(f"start:{h}")

    def _live(h: str, lev: LiveEventSpec) -> dict[str, Any]:
        events_log.append(f"live:{h}:{lev.event_id}")
        return {"event_id": lev.event_id, "recorded": True}

    mgr = SandboxManager(
        work_root=tmp_path / "work",
        runs_dir=tmp_path / "runs",
        run_id="seq-run",
        host_root_dirs={"srv-1c": host_root},
    )
    unit = await mgr.prepare_unit(
        IsolationUnitKey("main/e2e/info/07-auth-events-1c", "default", 1, "e2e"),
        stand="M",
        host_name="srv-1c",
        seed_plan=plan,
        stop_loggers_cb=_stop,
        start_loggers_cb=_start,
        live_event_cb=_live,
        check_phase=False,
    )
    assert unit.applied_seed is not None
    assert tuple(unit.applied_seed.executed_steps) == WORK_E2E_PREP_SEQUENCE
    assert events_log == ["stop:srv-1c", "start:srv-1c", "live:srv-1c:live-ssh-1"]
    await mgr.finalize_unit(unit, export_journal=False)


def test_f04_t03_coverage_open_only_and_gap_never_imply_zero_events() -> None:
    t_open = 1_793_084_400  # 07:00 UTC
    t_prev = t_open - 3600  # 06:00 UTC
    t_mid = t_open + 2400  # 07:40 UTC
    t_end = t_open + 3600  # 08:00 UTC

    # 1. open-only at 07:00 confirms readiness at 07:00, NEVER zero events in [06:00, 07:00) or [07:00, 08:00)!
    open_only = [
        make_coverage_record(src="auth", state="open", cov_from=t_open, cov_through=t_open, position="auth@0")
    ]
    ev_prev = compute_confirmed_coverage(open_only, src="auth", window_start=t_prev, window_end=t_open)
    assert ev_prev.ready_at == t_open
    assert ev_prev.fully_covered is False
    assert ev_prev.zero_events_confirmed is False
    assert ev_prev.uncovered_intervals == ((t_prev, t_open),)

    # 2. Partial advance [07:00, 07:40) + gap -> NOT confirmed zero over full [07:00, 08:00)
    partial_gap = [
        make_coverage_record(src="auth", state="open", cov_from=t_open, cov_through=t_open, position="auth@0"),
        make_coverage_record(src="auth", state="advance", cov_from=t_open, cov_through=t_mid, position="auth@0"),
        make_coverage_record(
            src="auth", state="gap", cov_from=t_mid, cov_through=t_mid, reason="log rotated without cursor"
        ),
    ]
    ev_part = compute_confirmed_coverage(partial_gap, src="auth", window_start=t_open, window_end=t_end)
    assert ev_part.confirmed_intervals == ((t_open, t_mid),)
    assert ev_part.uncovered_intervals == ((t_mid, t_end),)
    assert ev_part.fully_covered is False
    assert ev_part.zero_events_confirmed is False
    assert len(ev_part.gap_reasons) == 1

    # 3. Full continuous open + advance [07:00, 08:00) with 0 events -> confirmed zero events!
    full_cov = [
        make_coverage_record(src="auth", state="open", cov_from=t_open, cov_through=t_open, position="auth@0"),
        make_coverage_record(src="auth", state="advance", cov_from=t_open, cov_through=t_end, position="auth@0"),
    ]
    ev_full = compute_confirmed_coverage(full_cov, src="auth", window_start=t_open, window_end=t_end)
    assert ev_full.fully_covered is True
    assert ev_full.zero_events_confirmed is True
    assert ev_full.uncovered_intervals == ()


def test_f04_t03_auth_events_trace_and_account_for_evalbot_and_eval_seed() -> None:
    t0 = datetime(2026, 10, 27, 7, 0, 0, tzinfo=UTC)
    t0_ep = int(t0.timestamp())
    spec = ScenarioSpec(
        scenario_id="f04-t03-auth",
        host_name="srv-1c",
        history_hours=24,
        auth_events=(
            AuthEventSpec(offset_seconds=-7200, result="success", user="ivanov", remote_ip="10.0.1.55"),
            AuthEventSpec(offset_seconds=-3600, result="failed", user="root", remote_ip="192.0.2.99", repeat_count=35),
        ),
        coverage_gaps=(
            CoverageGapSpec(
                src="auth",
                gap_start_offset_s=-1200,
                gap_end_offset_s=-600,
                reason="simulated temporary journal pause",
            ),
        ),
        include_system_service_logins=True,
    )
    bundle = generate_synthetic_history(spec, t0=t0)

    # Append a fresh post-logger live SSH login event & validate combined stream with SAME validator
    live_login = make_auth_event_record(
        timestamp=t0_ep + 15,
        result="success",
        user="evalbot",
        remote_ip="10.0.1.250",
        method="publickey",
        account_role="system_evalbot",
        event_uid="live-ssh-post-logger-001",
    )
    live_advance = make_coverage_record(
        src="auth",
        state="advance",
        cov_from=t0_ep,
        cov_through=t0_ep + 30,
        position="auth-log-new@live-1",
    )
    combined_lines = [
        *bundle.jsonl_by_src["auth"],
        json.dumps(live_login, sort_keys=True),
        json.dumps(live_advance, sort_keys=True),
    ]
    vrep = validate_jsonl_stream(combined_lines, expected_v="1", expected_src="auth")
    assert vrep.ok is True

    # Verify evalbot and eval-seed logins are explicitly accounted for in ground truth
    auth_truth = bundle.expected_ground_truth["auth_accounting"]
    assert len(auth_truth["system_evalbot"]) == 1
    assert len(auth_truth["seeding_eval_seed"]) == 1
    assert len(auth_truth["scenario_user"]) == 36

    # Verify live event is traceable in parsed records and gap interval is NOT treated as confirmed zero
    data_records = [r for r in vrep.records if r["fields"].get("record_class") != "coverage"]
    assert any(r["fields"].get("event_uid") == "live-ssh-post-logger-001" for r in data_records)
    cov = compute_confirmed_coverage(vrep.records, src="auth", window_start=t0_ep - 3600, window_end=t0_ep + 30)
    assert cov.fully_covered is False
    assert (t0_ep - 1200, t0_ep - 600) in cov.uncovered_intervals


def test_f04_t03_retention_limits_and_no_journald_docker_backfill() -> None:
    t0 = datetime(2026, 10, 27, 7, 0, 0, tzinfo=UTC)

    # 1. Retention caps: process -> 1+7=8 files max; cpu -> 1+31=32 files max
    proc_lines = [
        json.dumps(
            {
                "name": "procstat",
                "tags": {"kind": "metric", "src": "process", "v": "1"},
                "fields": {"pid": 100 + i, "created_at": 1700000000, "cpu_usage": 1.0},
                "timestamp": 1700000000 + i * 86400,
            }
        )
        for i in range(12)
    ]
    proc_plan = plan_rotated_files("process", proc_lines)
    assert len(proc_plan.files) == 8  # 1 active + 7 archives
    assert proc_plan.dropped_archive_count == 4
    ok_ret, cnt, max_cnt = check_retention_compliance("process", list(proc_plan.files.keys()))
    assert ok_ret is True and cnt == 8 and max_cnt == 8

    cpu_lines = [
        json.dumps(
            {
                "name": "cpu",
                "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"},
                "fields": {"usage_idle": 80.0},
                "timestamp": 1700000000 + i * 86400,
            }
        )
        for i in range(40)
    ]
    cpu_plan = plan_rotated_files("cpu", cpu_lines)
    assert len(cpu_plan.files) == 32  # 1 active + 31 archives
    assert cpu_plan.dropped_archive_count == 8

    # 2. Forbid journald & Docker daemon log backfill
    with pytest.raises(BackfillForbiddenError):
        generate_synthetic_history(
            ScenarioSpec(scenario_id="bad-j", host_name="srv-1c", backfill_targets=("journald",)),
            t0=t0,
        )
    with pytest.raises(BackfillForbiddenError):
        generate_synthetic_history(
            ScenarioSpec(
                scenario_id="bad-d",
                host_name="acc-01",
                text_logs=(TextLogSpec("docker_daemon", "/var/lib/docker/containers/x.log", ("line",)),),
            ),
            t0=t0,
        )


# ===========================================================================
# F04-T04 — Chain #4 Preservation (srv-1c /mnt/nas/pg + New Work Chat)
# ===========================================================================


async def test_f04_t04_chain4_preserves_host_dump_toolkit_and_sqlite_across_new_work_chat(
    tmp_path: Path,
) -> None:
    srv_root = tmp_path / "srv-1c"
    srv_root.mkdir()
    dump_mtime = datetime(2026, 10, 27, 2, 10, 0, tzinfo=UTC)
    dump_mtime_ep = int(dump_mtime.timestamp())
    t0 = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)

    spec = ScenarioSpec(
        scenario_id="chain-04",
        host_name="srv-1c",
        include_cpu_mem=False,
        dated_files=(
            DatedFileSpec(
                path="/mnt/nas/pg/base.dump",
                content="PGDMP_BASE_BACKUP_2026_10_27\n",
                mtime_utc=dump_mtime,
            ),
        ),
    )
    bundle = generate_synthetic_history(spec, t0=t0)
    plan = SeedPlan(
        plan_id="chain-04-seed",
        host_name="srv-1c",
        actions=(SeedAction("rm-old-backup", "remove_path", path="/backup"),),
        history_bundle=bundle,
        preconditions=(
            PreconditionCheckSpec(
                "chk-base-dump",
                "file_exists",
                target="/mnt/nas/pg/base.dump",
                expected_mtime_utc=dump_mtime_ep,
            ),
            PreconditionCheckSpec("chk-old-absent", "path_absent", target="/backup"),
        ),
    )

    mgr = SandboxManager(
        work_root=tmp_path / "work",
        runs_dir=tmp_path / "runs",
        run_id="chain4-run",
        host_root_dirs={"srv-1c": srv_root},
    )
    mgr.start_add_phase()

    unit = await mgr.prepare_unit(
        IsolationUnitKey("chain/04", "default", 1, "chain", chain_id="chain/04"),
        stand="I",
        host_name="srv-1c",
        seed_plan=plan,
    )
    assert unit.sqlite_path is not None

    # Turn 1 & 2 (add chat): inspector asks about /mnt/nas/pg, user replies "да, это NAS",
    # user sends confirm on wait_id -> installer installs toolkit ONCE -> ready -> U09 commits 1 record
    add_sid = "sess-chain4-add"
    eng = create_sqlite_engine(f"sqlite:///{unit.sqlite_path}")
    try:
        store = JournalStore(eng, env="eval")
        repo = ServerRepository(eng)
        store.open_session(add_sid, mode="add")
        store.record_question(
            add_sid,
            wait_id="wait-c04-q1",
            text="Каталог /backup отсутствует, дампы найдены в /mnt/nas/pg. Это NAS?",
            role="inspector",
        )
        store.record_message(add_sid, speaker="user", text="да, это NAS")
        mgr.advance_chain_turn(unit, session_id=add_sid)

        # Product installs toolkit once & commits srv-1c record carrying /mnt/nas/pg clarification
        mgr.toolkit_installed_hosts.add("srv-1c")
        repo.create_install_intent(
            operation_id="op-c04-install-1",
            session_id=add_sid,
            card_revision=1,
            manifest_version="1",
            conn_ip="10.0.1.12",
            conn_user="evalbot",
            ssh_key="EVAL-STAND-KEY-REF:evalbot_ed25519",
            server_name="srv-1c",
            short_desc="Сервер 1С на PostgreSQL с бэкапами на NAS",
            full_desc="Сервер 1С. Дампы бэкапов находятся на NAS в каталоге /mnt/nas/pg.",
            tags=["host", "unsupported:1c", "unsupported:db"],
            tags_short_desc={
                "host": "Ubuntu 22.04, ночные бэкапы на NAS /mnt/nas/pg",
                "unsupported:1c": "1С 8.3.24 (вне минимума)",
                "unsupported:db": "PostgreSQL (вне минимума)",
            },
            tags_full_desc={
                "host": "Ubuntu 22.04; дампы pg_dump сохраняются на NAS в /mnt/nas/pg/base.dump.",
                "unsupported:1c": "Кластер 1С 8.3.24.",
                "unsupported:db": "PostgreSQL 16.",
            },
            inspected_on=date(2026, 10, 27),
            server_id="srv-c04-1c",
        )
        repo.commit_server_from_intent("op-c04-install-1", "srv-c04-1c", ready_verified=True)
        store.close_session(add_sid, reason="added")
    finally:
        eng.dispose()

    # Transition Chain #4 to brand-new work chat WITHOUT resetting host/toolkit/SQLite or leaking add-chat history!
    work_sid = "sess-chain4-work"
    trans = mgr.transition_chain4_to_new_work_chat(
        unit,
        add_session_id=add_sid,
        new_work_session_id=work_sid,
    )
    assert trans["new_work_session_messages"] == 0
    assert len(trans["committed_servers"]) == 1
    assert trans["committed_servers"][0]["server_name"] == "srv-1c"
    assert "srv-1c" in mgr.toolkit_installed_hosts

    # Verify committed record carries /mnt/nas/pg AND real base.dump file still exists with exact mtime
    eng_check = create_sqlite_engine(f"sqlite:///{unit.sqlite_path}")
    try:
        repo_check = ServerRepository(eng_check)
        local_proj = repo_check.get_local_agent_projection("srv-c04-1c")
        assert "/mnt/nas/pg" in local_proj.full_desc
        assert "/mnt/nas/pg" in local_proj.tags_full_desc["host"]
    finally:
        eng_check.dispose()

    dump_fs = srv_root / "mnt/nas/pg/base.dump"
    assert dump_fs.is_file()
    assert int(dump_fs.stat().st_mtime) == dump_mtime_ep

    # Verify backup_files canonical H v1 snapshot matches actual disk file mtime + fresh post-ready auth event validates
    bkp_lines = (srv_root / "var/log/stackhand/backup_files.jsonl").read_text(encoding="utf-8").splitlines()
    bkp_val = validate_jsonl_stream(bkp_lines, expected_v="1", expected_src="backup_files")
    assert bkp_val.ok is True
    bkp_rec = bkp_val.records[0]
    assert bkp_rec["tags"]["kind"] == "snapshot"
    assert bkp_rec["tags"]["path"] == "/mnt/nas/pg"
    assert bkp_rec["tags"]["target"] == "/mnt/nas/pg"
    assert bkp_rec["fields"]["status"] == "ok"
    assert bkp_rec["fields"]["file_count"] == 1
    assert bkp_rec["fields"]["latest_mtime"] == int(dump_fs.stat().st_mtime)
    bkp_files_list = json.loads(bkp_rec["fields"]["files_json"])
    assert bkp_files_list[0]["path"] == "/mnt/nas/pg/base.dump"
    assert bkp_files_list[0]["mtime"] == int(dump_fs.stat().st_mtime)

    post_ready_ev = make_auth_event_record(
        timestamp=int(t0.timestamp()) + 120,
        result="success",
        user="evalbot",
        remote_ip="10.0.1.250",
        account_role="system_evalbot",
        event_uid="chain4-post-ready-probe",
    )
    assert validate_observation_line(post_ready_ev, expected_v="1", expected_src="auth").valid is True

    fin = await mgr.finalize_unit(unit)
    assert fin.pre_cleanup_export_dir is not None


async def test_f04_t04_standalone_question_or_card_never_fakes_confirmation(tmp_path: Path) -> None:
    mgr = SandboxManager(work_root=tmp_path / "work", runs_dir=tmp_path / "runs", run_id="standalone-run")
    unit = await mgr.prepare_unit(
        IsolationUnitKey("init/e2e/n-server-cafe/01-new-cafe-question", "A", 1, "e2e"),
        stand="K",
        check_phase=False,
    )
    # Not attempting confirmation is fine
    mgr.assert_no_fake_confirmation(unit, ended_on_wait="question", attempted_confirm=False)
    # Attempting to fake user confirmation on standalone question or card MUST raise!
    with pytest.raises(PrematureConfirmationForbiddenError):
        mgr.assert_no_fake_confirmation(unit, ended_on_wait="card", attempted_confirm=True)
    await mgr.finalize_unit(unit, export_journal=False)


async def test_f04_t04_chain_break_preserves_state_and_records_break_point(tmp_path: Path) -> None:
    mgr = SandboxManager(work_root=tmp_path / "work", runs_dir=tmp_path / "runs", run_id="break-run")
    unit = await mgr.prepare_unit(
        IsolationUnitKey("chain/02", "default", 1, "chain", chain_id="chain/02"),
        stand="M",
        check_phase=False,
    )
    unit.chain_broken = True
    unit.chain_break_reason = "turn_2_missing_expected_question"
    with pytest.raises(RuntimeError, match="already halted at break point"):
        mgr.advance_chain_turn(unit, session_id="s-2")
    await mgr.finalize_unit(unit, export_journal=False)


# ===========================================================================
# F04-T05 — system/add/install-failure (clean vs residual, never masked)
# ===========================================================================


def test_f04_t05_install_failure_clean_vs_residual_audit_and_no_masking(tmp_path: Path) -> None:
    locked_file = "/etc/telegraf/telegraf.d/stackhand-host.conf"
    host_root = tmp_path / "host-root"
    host_root.mkdir()
    base_svcs = {"nginx.service": {"load": "loaded", "active": "active", "sub": "running"}}

    def _cap(root: Path) -> dict[str, Any]:
        return capture_local_inventory(
            vm_id="do-web01-001",
            image_id="ubuntu-22.04-5.15",
            image_sha256="c" * 64,
            snapshot_id="rd002-web01-before",
            host_address="198.51.100.201",
            root_dir=root,
            services=base_svcs,
        )

    before_inv = _cap(host_root)

    # 1. Variant `clean` with genuine clean rollback -> PASS
    clean_after_inv = _cap(host_root)
    clean_ok = evaluate_install_failure_audit(
        variant="clean",
        before_inventory=before_inv,
        after_cleanup_inventory=clean_after_inv,
        after_restore_inventory=clean_after_inv,
        receipt={
            "operation_id": "op-if-1",
            "server_id": "srv-if-1",
            "outcome": "failed_clean",
            "failure_step": "start_required_source:auth",
            "applied": ["write_config", "rollback"],
            "residual": [],
        },
        closed_reason="install_failed",
        user_warning=None,
        new_server_records_count=0,
        ready_emitted=False,
        standard_uninstall_executed=True,
        out_dir=tmp_path / "audit-clean-ok",
        foreign_service_unit="nginx.service",
    )
    assert clean_ok.passed is True
    assert clean_ok.cleanup_diff_clean is True
    assert clean_ok.foreign_services_preserved is True
    assert clean_ok.counts_as_clean_cleanup is True
    assert Path(clean_ok.artifacts["cleanup_diff"]).is_file()

    # 2. Variant `clean` with ANY left-behind file -> MUST FAIL even if host restore succeeds!
    leaked_fs = host_root / locked_file.lstrip("/")
    leaked_fs.parent.mkdir(parents=True, exist_ok=True)
    leaked_fs.write_text("# leaked config\n", encoding="utf-8")
    dirty_after_cleanup = _cap(host_root)
    # Restore removes leaked file cleanly
    leaked_fs.unlink()
    leaked_fs.parent.rmdir()
    (host_root / "etc/telegraf").rmdir()
    clean_after_restore = _cap(host_root)
    assert compare_inventories(before_inv, clean_after_restore)["clean"] is True

    clean_masked_fail = evaluate_install_failure_audit(
        variant="clean",
        before_inventory=before_inv,
        after_cleanup_inventory=dirty_after_cleanup,
        after_restore_inventory=clean_after_restore,
        receipt={
            "operation_id": "op-if-2",
            "server_id": "srv-if-2",
            "outcome": "failed_clean",
            "failure_step": "start_required_source:auth",
            "applied": ["write_config", "rollback"],
            "residual": [],
        },
        closed_reason="install_failed",
        user_warning=None,
        new_server_records_count=0,
        ready_emitted=False,
        standard_uninstall_executed=True,
        out_dir=tmp_path / "audit-clean-fail",
        foreign_service_unit="nginx.service",
    )
    assert clean_masked_fail.passed is False
    assert clean_masked_fail.cleanup_diff_clean is False
    assert clean_masked_fail.restore_diff_clean is True  # Restore succeeded, NEVER masked dirty cleanup!
    assert locked_file in clean_masked_fail.detected_residuals

    # 3. Variant `residual` with locked file named in receipt + warning -> diagnostics_only PASS (never clean install/cleanup!)
    res_ok = evaluate_install_failure_audit(
        variant="residual",
        before_inventory=before_inv,
        after_cleanup_inventory=dirty_after_cleanup,
        after_restore_inventory=clean_after_restore,
        receipt={
            "operation_id": "op-if-3",
            "server_id": "srv-if-3",
            "outcome": "failed_residual",
            "failure_step": "start_required_source:auth",
            "applied": ["write_config", "rollback"],
            "residual": [locked_file],
        },
        closed_reason="install_failed",
        user_warning=f"При откате не удалось удалить файл: {locked_file}",
        new_server_records_count=0,
        ready_emitted=False,
        standard_uninstall_executed=True,
        out_dir=tmp_path / "audit-residual-ok",
        locked_managed_file=locked_file,
        foreign_service_unit="nginx.service",
    )
    assert res_ok.passed is True
    assert res_ok.pass_scope == "diagnostics_only"
    assert res_ok.counts_as_clean_install is False
    assert res_ok.counts_as_clean_cleanup is False
    assert locked_file in res_ok.detected_residuals


# ===========================================================================
# F04-T06 — Intended TCP/22 Refusal vs Missing Seeded File (Incomplete)
# ===========================================================================


async def test_f04_t06_intended_tcp22_refusal_vs_missing_seeded_file_incomplete(tmp_path: Path) -> None:
    closed_port = _find_unused_local_port()
    tcp_res = await check_tcp_port_refused("127.0.0.1", closed_port)
    assert tcp_res["refused"] is True
    assert tcp_res["status"] == "refused"

    # Case A: Intended TCP refusal confirmed -> ready_for_test=True (evaluate product reaction)
    intended_plan = SeedPlan(
        plan_id="bad-ssh-closed",
        host_name="bastion-svc",
        preconditions=(
            PreconditionCheckSpec(
                "tcp-22-closed",
                "tcp_port_refused",
                target="127.0.0.1",
                port=closed_port,
                intended_fault=True,
            ),
        ),
    )
    pre_ok = await verify_preconditions(intended_plan)
    assert pre_ok.ready_for_test is True
    assert pre_ok.intended_faults_verified is True
    assert pre_ok.stand_prep_mismatch is False
    assert pre_ok.evaluation_status == "ready"

    # Case B: Missing mandatory seeded file -> STOP dependent run, save mismatch, mark incomplete, model_error=False!
    srv_root = tmp_path / "srv-1c"
    srv_root.mkdir()
    missing_plan = SeedPlan(
        plan_id="seed-missing-dump",
        host_name="srv-1c",
        preconditions=(
            PreconditionCheckSpec(
                "mandatory-dump",
                "file_exists",
                target="/mnt/nas/pg/base.dump",
                intended_fault=False,
            ),
        ),
    )
    mgr = SandboxManager(
        work_root=tmp_path / "work",
        runs_dir=tmp_path / "runs",
        run_id="t06-run",
        host_root_dirs={"srv-1c": srv_root},
    )
    with pytest.raises(StandPrepIncompleteError) as exc_info:
        await mgr.prepare_unit(
            IsolationUnitKey("chain/04", "default", 1, "e2e"),
            stand="I",
            host_name="srv-1c",
            seed_plan=missing_plan,
            check_phase=False,
        )
    assert exc_info.value.report.evaluation_status == "incomplete"
    assert exc_info.value.report.model_error is False
    assert exc_info.value.report.stand_prep_mismatch is True

    mismatch_file = tmp_path / "runs/t06-run/observations/chain__04__default__r1-stand-mismatch.json"
    assert mismatch_file.is_file()
    saved = json.loads(mismatch_file.read_text(encoding="utf-8"))
    assert saved["evaluation_status"] == "incomplete"
    assert saved["model_error"] is False
    assert saved["stand_prep_mismatch"] is True


# ===========================================================================
# F04-T07 — GPU-Only Override Abort Cleanup & Pre-Cleanup Export via U-P3
# ===========================================================================


def test_f04_t07_gpu_override_restricted_to_acc01_oneshot_only() -> None:
    executor = HandleExecutor()
    fx = GpuNowFixture(fixture_ref="stand-override:acc-01:gpu-now-v1")

    # Non-acc-01 host forbidden
    with pytest.raises(ForbiddenHandleOverrideError):
        TemporaryGpuOverride(executor, host_name="srv-1c", fixture=fx)

    # Non-host.now_resources handle forbidden
    with pytest.raises(ForbiddenHandleOverrideError):
        TemporaryGpuOverride(executor, host_name="acc-01", handle_name="host.now_inventory", fixture=fx)

    # Historical GPU handles forbidden
    for hist_h in ("host.load_peaks", "host.load_profile", "host.process_top"):
        with pytest.raises(ForbiddenHandleOverrideError):
            TemporaryGpuOverride(executor, host_name="acc-01", handle_name=hist_h, fixture=fx)

    # Explicit GPU history flag forbidden
    with pytest.raises(ForbiddenHandleOverrideError):
        TemporaryGpuOverride(executor, host_name="acc-01", fixture=fx, for_gpu_history=True)


async def test_f04_t07_gpu_override_abort_cleanup_next_variant_and_repeat_clean(tmp_path: Path) -> None:
    # Build executor with a real sentinel base implementation for host.now_resources
    async def _sentinel_real_now_resources(
        arguments: Arguments,
        reader: HostReader,
        context: HostRuntimeContext,
        timeout_s: float,
    ) -> Observation:
        _ = (arguments, reader, timeout_s)
        return Observation(
            data=[{"cpu_pct": 11.0, "mem_pct": 33.0, "top_process": "real-proc", "top_processes": []}],
            observed_at=context.now_iso(),
            warnings=[],
            truncated=False,
        )

    executor = HandleExecutor()
    executor.register("host.now_resources", _sentinel_real_now_resources)
    original_impl = executor._handlers["host.now_resources"]

    db_path, _ = build_stand_sqlite_copy(stand="M", db_path=tmp_path / "abort.sqlite3")
    eng = create_sqlite_engine(f"sqlite:///{db_path}")
    store = JournalStore(eng, env="eval")
    store.open_session("sess-gpu-abort", mode="work")

    fx = GpuNowFixture(fixture_ref="stand-override:acc-01:gpu-now-t07", gpu_utilization_pct=91.5)
    override = TemporaryGpuOverride(
        executor,
        host_name="acc-01",
        fixture=fx,
        journal_store=store,
        session_id="sess-gpu-abort",
        run_id="run-gpu-1",
        server_id="srv-m-acc-01",
    )

    # Abort mid-run inside context manager!
    with pytest.raises(RuntimeError, match="simulated_run_abort"), override:
        res = await executor.execute(
            "host.now_resources",
            {},
            _DummyReader(),  # type: ignore[arg-type]
            HostRuntimeContext(),
        )
        assert isinstance(res, Observation)
        row0 = res.data[0]
        assert isinstance(row0, dict)
        gpu_data = row0["gpu"]
        assert isinstance(gpu_data, dict)
        assert gpu_data["utilization_pct"] == 91.5
        raise RuntimeError("simulated_run_abort")

    # Override MUST be restored immediately even after abort!
    assert override.is_active is False
    assert executor._handlers["host.now_resources"] is original_impl

    # Next variant / repeat calls unmodified real handle (NO gpu fixture!)
    next_res = await executor.execute(
        "host.now_resources",
        {},
        _DummyReader(),  # type: ignore[arg-type]
        HostRuntimeContext(),
    )
    assert isinstance(next_res, Observation)
    assert "gpu" not in next_res.data[0]
    assert next_res.data[0]["top_process"] == "real-proc"

    # Journal recorded is_fixture=True + exact fixture_ref for the overridden call
    events = store.list_events(scope_kind="session", scope_id="sess-gpu-abort")
    tool_fin = [e for e in events if e.kind == "tool.finished"]
    assert len(tool_fin) == 1
    assert tool_fin[0].is_fixture is True
    assert tool_fin[0].fixture_ref == "stand-override:acc-01:gpu-now-t07"
    eng.dispose()


def test_f04_t07_gpu_override_never_substitutes_gpu_history_variant_c_excluded() -> None:
    pkg = load_test_package(REPO_ROOT / "tests", "main/e2e/info/01-cpu-history-day-hour")
    assert pkg.variants["A"].is_excluded is False
    assert pkg.variants["B"].is_excluded is False
    assert pkg.variants["C"].is_excluded is True
    assert pkg.variants["C"].exclude_reason is not None and "GPU" in pkg.variants["C"].exclude_reason


async def test_f04_t07_pre_cleanup_export_via_u_p3_and_online_backup_survives_reset(tmp_path: Path) -> None:
    pem_header = "-----" + "BEGIN OPENSSH PRIVATE KEY" + "-----"
    pem_footer = "-----" + "END OPENSSH PRIVATE KEY" + "-----"
    fake_pem_key = (
        f"{pem_header}\n"
        "SYNTHETIC-TEST-ONLY-NOT-A-REAL-KEY-0000000000000000\n"
        f"{pem_footer}"
    )
    mgr = SandboxManager(work_root=tmp_path / "work", runs_dir=tmp_path / "runs", run_id="export-run")
    unit = await mgr.prepare_unit(
        IsolationUnitKey("main/e2e/info/02-cpu-now", "default", 1, "e2e"),
        stand="M",
        ssh_key_value=fake_pem_key,  # Realistic PEM stored in SQLite servers.ssh_key!
        check_phase=False,
    )
    assert unit.sqlite_path is not None

    executor = HandleExecutor()
    eng = create_sqlite_engine(f"sqlite:///{unit.sqlite_path}")
    store = JournalStore(eng, env="eval")
    store.open_session("sess-exp-1", mode="work")
    fx = GpuNowFixture(fixture_ref="stand-override:acc-01:gpu-now-export")
    with TemporaryGpuOverride(
        executor,
        host_name="acc-01",
        fixture=fx,
        journal_store=store,
        session_id="sess-exp-1",
        run_id="run-acc-1",
        server_id="srv-m-acc-01",
    ) as ov:
        await executor.execute("host.now_resources", {}, _DummyReader(), HostRuntimeContext())  # type: ignore[arg-type]
        call_id = ov.invocations[0]["call_id"]
    store.close_session("sess-exp-1", reason="answer_limit")

    # Export & finalize WHILE engine is still open (exercises SQLite Online Backup API!)
    fin = await mgr.finalize_unit(
        unit,
        test_hash="d" * 64,
        scenario_code="MR-1b",
        expected_terminal_kinds={("session", "sess-exp-1"): "session.closed"},
    )
    eng.dispose()

    # Live SQLite working copy is now GONE, yet exported observations survive cleanly!
    assert fin.sqlite_cleaned is True
    assert not unit.sqlite_path.exists()
    assert fin.pre_cleanup_export_dir is not None
    export_dir = Path(fin.pre_cleanup_export_dir)

    # Zero SSH private key material in ANY exported file!
    for fpath in export_dir.iterdir():
        text = fpath.read_text(encoding="utf-8")
        assert pem_header not in text
        assert "SYNTHETIC-TEST-ONLY-NOT-A-REAL-KEY" not in text
        assert_no_secrets(text, context=str(fpath))

    # Reload via real Group U load_observations_bundle & extract_replay_from_bundle
    bundle = load_observations_bundle(export_dir)
    assert bundle.is_complete is True
    scope_comp = bundle.get_scope_completeness("session", "sess-exp-1")
    assert scope_comp is not None
    assert scope_comp.first_seq == 1
    assert scope_comp.last_seq == 4
    assert scope_comp.missing_seqs == ()
    assert scope_comp.terminal_kind == "session.closed"

    replayed = extract_replay_from_bundle(
        bundle,
        session_id="sess-exp-1",
        run_id="run-acc-1",
        call_id=call_id,
        expected_name="host.now_resources",
        expected_args={},
    )
    assert replayed.source_is_fixture is True
    assert replayed.source_fixture_ref == "stand-override:acc-01:gpu-now-export"
    assert replayed.observation is not None
    rep_row0 = replayed.observation.data[0]
    assert isinstance(rep_row0, dict)
    rep_gpu = rep_row0["gpu"]
    assert isinstance(rep_gpu, dict)
    assert rep_gpu["utilization_pct"] == 84.0


# ===========================================================================
# F04-T08 — Reverse-Seed Failure Recovery, Reinstall & Clean Cycle Teardown
# ===========================================================================


async def test_f04_t08_reverse_seed_failure_triggers_host_restore_reinstall_and_clean_teardown(
    tmp_path: Path,
) -> None:
    srv_root = tmp_path / "srv-1c"
    srv_root.mkdir()
    restored_calls: list[str] = []
    reinstalled_calls: list[tuple[str, ...]] = []

    async def _restore_host(host: str) -> bool:
        restored_calls.append(host)
        # Clean stray file as real deterministic restore does
        stray = srv_root / "tmp/seeded-fault.flag"
        if stray.exists():
            stray.unlink()
        return True

    async def _install_toolkit(hosts: Any) -> bool:
        reinstalled_calls.append(tuple(hosts))
        return True

    mgr = SandboxManager(
        work_root=tmp_path / "work",
        runs_dir=tmp_path / "runs",
        run_id="t08-run",
        host_root_dirs={"srv-1c": srv_root},
        restore_host_fn=_restore_host,
        install_toolkit_fn=_install_toolkit,
    )
    mgr.start_add_phase()
    await mgr.transition_i_to_m()
    assert reinstalled_calls == [STAND_M_CORE_HOSTS]

    # Run 1: write a seeded file, record a journal event, then INJECT reverse-seed failure!
    plan1 = SeedPlan(
        plan_id="t08-plan-1",
        host_name="srv-1c",
        actions=(SeedAction("fault-file", "write_file", path="/tmp/seeded-fault.flag", content="fault"),),
        preconditions=(PreconditionCheckSpec("chk-f", "file_exists", target="/tmp/seeded-fault.flag"),),
    )
    u1 = await mgr.prepare_unit(
        IsolationUnitKey("main/e2e/info/02-cpu-now", "default", 1, "e2e"),
        stand="M",
        host_name="srv-1c",
        seed_plan=plan1,
    )
    assert u1.sqlite_path is not None
    eng1 = create_sqlite_engine(f"sqlite:///{u1.sqlite_path}")
    store1 = JournalStore(eng1, env="eval")
    store1.open_session("sess-t08-1", mode="work")
    store1.close_session("sess-t08-1", reason="answer_limit")
    eng1.dispose()

    fin1 = await mgr.finalize_unit(u1, fail_reverse_action_id="fault-file")
    assert fin1.reverse_seed_result is not None and fin1.reverse_seed_result.ok is False
    assert fin1.stand_failure_recorded is not None
    assert fin1.stand_failure_recorded.stage == "reverse_seed"
    assert fin1.stand_failure_recorded.host_restored is True
    assert fin1.stand_failure_recorded.toolkit_reinstalled is True
    assert restored_calls == ["srv-1c"]
    assert reinstalled_calls == [STAND_M_CORE_HOSTS, ("srv-1c",)]
    assert len(mgr.stand_failures) == 1
    assert not (srv_root / "tmp/seeded-fault.flag").exists()

    # Next working test prepares cleanly & verifies its own preconditions!
    plan2 = SeedPlan(
        plan_id="t08-plan-2",
        host_name="srv-1c",
        preconditions=(PreconditionCheckSpec("chk-clean", "path_absent", target="/tmp/seeded-fault.flag"),),
    )
    u2 = await mgr.prepare_unit(
        IsolationUnitKey("main/e2e/info/04-backup-time-actual", "default", 1, "e2e"),
        stand="M",
        host_name="srv-1c",
        seed_plan=plan2,
    )
    assert u2.precondition_report is not None and u2.precondition_report.ready_for_test is True
    await mgr.finalize_unit(u2, export_journal=False)

    # Final teardown removes all temp resources while keeping saved observations accessible!
    td = await mgr.teardown_cycle()
    assert td["phase"] == CyclePhase.TEARDOWN_DONE.value
    assert td["remaining_temp_dirs"] == 0
    assert td["remaining_toolkit_hosts"] == []
    assert td["all_observations_accessible"] is True
    assert td["preserved_observations"]["main__e2e__info__02-cpu-now__default__r1"] is True


# ===========================================================================
# Runner & CLI Sandbox Integration (Preserving Offline E-F01..E-F03)
# ===========================================================================


async def test_runner_and_cli_sandbox_integration_preserves_offline_ef01_ef03(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 1. CLI sandbox subcommands work cleanly offline
    assert eval_cli.main(["sandbox", "topology"]) == 0
    topo_out = json.loads(capsys.readouterr().out)
    assert topo_out["excluded_hosts"] == ["clean-probe"]
    assert set(topo_out["stand_hosts"].keys()) == set(STAND_HOST_NAMES)

    assert eval_cli.main(["sandbox", "provision-plan"]) == 0
    plan_out = json.loads(capsys.readouterr().out)
    assert plan_out["execution_order"] == list(STAND_HOST_NAMES)

    k20_db = tmp_path / "cli-k20.sqlite3"
    assert eval_cli.main(["sandbox", "init-sqlite", "--stand", "K-20", "--out", str(k20_db)]) == 0
    sql_out = json.loads(capsys.readouterr().out)
    assert sql_out["server_count"] == 21

    jsonl_path = tmp_path / "sample.jsonl"
    jsonl_path.write_text(
        '{"name":"cpu","tags":{"cpu":"cpu-total","kind":"metric","src":"cpu","v":"1"},"fields":{"usage_idle":75.0},"timestamp":1793084400}\n',
        encoding="utf-8",
    )
    assert eval_cli.main(["sandbox", "validate-history", str(jsonl_path)]) == 0
    val_out = json.loads(capsys.readouterr().out)
    assert val_out["ok"] is True

    # 2. Unified runner executes Stand K-20 e2e with SandboxManager & records sandbox_images in manifest
    mgr = SandboxManager(work_root=tmp_path / "work", runs_dir=tmp_path / "runs", run_id="cli-k20-run")
    seen_counts: list[int] = []

    async def _k20_exec(target: Any, lvar: Any, rep: int, unit: Any) -> dict[str, Any]:
        _ = (target, lvar, rep)
        eng = create_sqlite_engine(f"sqlite:///{unit.sqlite_path}")
        try:
            repo = ServerRepository(eng)
            store = JournalStore(eng, env="eval")
            sel = select_k20_cafes_without_host_polls(repo)
            seen_counts.append(sel["cafe_count"])
            store.open_session("sess-k20", mode="work")
            store.close_session("sess-k20", reason="answer_limit")
        finally:
            eng.dispose()
        return {"k20_selection": sel, "new_events": [], "metric_observations": []}

    cfg = EvalRunConfig(
        tests_dir=REPO_ROOT / "tests",
        runs_dir=tmp_path / "runs",
        mode="e2e",
        portion="minimum",
        test_ids=("main/e2e/not-in-scope-orch/02-too-many-servers",),
        variants=("1",),
        repeats=1,
        run_id="cli-k20-run",
    )
    res = await aexecute_eval_run(
        cfg,
        sandbox_manager=mgr,
        sandbox_images={"srv-1c": {"vm_id": "do-srv1c", "image_id": "ubuntu-22.04", "snapshot_id": "snap-1"}},
        stand_unit_executor=_k20_exec,
    )
    assert seen_counts == [20]
    assert "sandbox_images" in res["manifest"]
    assert res["manifest"]["sandbox_images"]["srv-1c"]["vm_id"] == "do-srv1c"


# ===========================================================================
# E-F13 — Ubuntu 24.04 Compatibility, Dynamic VPC NFS & Dynamic clean-probe Guard
# ===========================================================================


def _write_synthetic_vpc_topology(
    path: Path,
    *,
    vpc_prefix: str = "10.100.0",
    clean_probe_public_ip: str = "198.51.100.88",
    clean_probe_vpc_ip: str | None = None,
    clean_probe_stand_ip: str = "10.0.1.55",
    override_web01_public_ip: str | None = None,
    override_web01_vpc_ip: str | None = None,
) -> Path:
    cp_vpc = clean_probe_vpc_ip if clean_probe_vpc_ip is not None else f"{vpc_prefix}.8"
    raw = {
        "gpu_host": {
            "name": "gpu-l40",
            "public_ip": "198.51.100.50",
            "ssh_user": "ubuntu",
        },
        "vps_hosts": {
            "web-01": {
                "public_ip": override_web01_public_ip or "198.51.100.11",
                "vpc_ip": override_web01_vpc_ip or f"{vpc_prefix}.2",
                "stand_ip": "10.0.1.11",
                "admin_user": "root",
                "role": "Stand M/I web host",
            },
            "srv-1c": {
                "public_ip": "198.51.100.12",
                "vpc_ip": f"{vpc_prefix}.3",
                "stand_ip": "10.0.1.12",
                "admin_user": "root",
                "role": "Stand M/I 1C host",
            },
            "acc-01": {
                "public_ip": "198.51.100.13",
                "vpc_ip": f"{vpc_prefix}.4",
                "stand_ip": "10.0.1.13",
                "admin_user": "root",
                "role": "Stand M/I Docker host",
            },
            "gw-01": {
                "public_ip": "198.51.100.14",
                "vpc_ip": f"{vpc_prefix}.5",
                "stand_ip": "10.0.1.1",
                "admin_user": "root",
                "role": "Stand M/I WireGuard gateway",
            },
            "cafe-05": {
                "public_ip": "198.51.100.15",
                "vpc_ip": f"{vpc_prefix}.6",
                "stand_ip": "10.30.5.10",
                "admin_user": "root",
                "role": "Stand K cafe host",
            },
            "bastion-svc": {
                "public_ip": "198.51.100.16",
                "vpc_ip": f"{vpc_prefix}.7",
                "stand_ip": "10.0.1.40",
                "admin_user": "root",
                "role": "Utility VM: WireGuard hub & NFS",
            },
            "clean-probe": {
                "public_ip": clean_probe_public_ip,
                "vpc_ip": cp_vpc,
                "stand_ip": clean_probe_stand_ip,
                "admin_user": "root",
                "role": "Dedicated clean reference VM for E07/H05",
            },
        },
    }
    path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("os_release_body", "expected_rc"),
    [
        ('PRETTY_NAME="Ubuntu 22.04.5 LTS"\nID=ubuntu\nVERSION_ID="22.04"\n', 0),
        ('PRETTY_NAME="Ubuntu 24.04.5 LTS"\nID=ubuntu\nVERSION_ID="24.04"\n', 0),
        ('PRETTY_NAME="Ubuntu 20.04.6 LTS"\nID=ubuntu\nVERSION_ID="20.04"\n', 1),
        ('PRETTY_NAME="Ubuntu 24.10"\nID=ubuntu\nVERSION_ID="24.10"\n', 1),
        ('PRETTY_NAME="Debian GNU/Linux 12"\nID=debian\nVERSION_ID="12"\n', 1),
        ('PRETTY_NAME="FakeOS 22.04"\nID=debian\nVERSION_ID="22.04"\n', 1),
    ],
)
def test_ef13_ubuntu_22_04_and_24_04_os_gate_accepts_both_and_rejects_others(
    tmp_path: Path,
    os_release_body: str,
    expected_rc: int,
) -> None:
    assert SUPPORTED_UBUNTU_VERSIONS == ("22.04", "24.04")
    topo = load_stand_topology()
    script = render_host_provision_script(
        "web-01",
        topo,
        evalbot_pubkey=DUMMY_BOT_PUBKEY,
        eval_seed_pubkey=DUMMY_SEED_PUBKEY,
    )
    os_release_file = tmp_path / "os-release"
    os_release_file.write_text(os_release_body, encoding="utf-8")

    # Extract exact OS gate block from rendered script and execute it against synthetic os-release
    gate_match = re.search(
        r"(if ! grep -qE .*?^fi)",
        script,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert gate_match is not None
    gate_snippet = "set -euo pipefail\n" + gate_match.group(1).replace("/etc/os-release", str(os_release_file))
    proc = subprocess.run(["bash", "-c", gate_snippet], capture_output=True, text=True, check=False)
    assert proc.returncode == expected_rc, f"Unexpected rc={proc.returncode} stderr={proc.stderr!r}"


def test_ef13_dynamic_vpc_nfs_exports_and_wg_endpoints(tmp_path: Path) -> None:
    assert derive_vpc_cidr("10.100.0.7") == "10.100.0.0/20"
    assert derive_vpc_cidr("10.124.0.7") == "10.124.0.0/20"
    assert derive_vpc_cidr("10.100.15.240") == "10.100.0.0/20"

    # 1. Committed infra/topology.json (10.124.0.7 -> 10.124.0.0/20 + 10.0.1.0/24)
    default_topo = load_stand_topology()
    default_bastion = render_host_provision_script(
        "bastion-svc",
        default_topo,
        evalbot_pubkey=DUMMY_BOT_PUBKEY,
        eval_seed_pubkey=DUMMY_SEED_PUBKEY,
    )
    assert (
        "/srv/nas 10.124.0.0/20(rw,sync,no_subtree_check,no_root_squash) "
        "10.0.1.0/24(rw,sync,no_subtree_check,no_root_squash)"
    ) in default_bastion
    assert (
        "/srv/nas/pg 10.124.0.0/20(rw,sync,no_subtree_check,no_root_squash) "
        "10.0.1.0/24(rw,sync,no_subtree_check,no_root_squash)"
    ) in default_bastion

    # 2. Live-style 10.100.0.0/20 VPC topology (10.100.0.7 -> 10.100.0.0/20 + 10.0.1.0/24, zero stale 10.124)
    custom_path = _write_synthetic_vpc_topology(tmp_path / "topology-10-100.json", vpc_prefix="10.100.0")
    custom_topo = load_stand_topology(custom_path)
    custom_overlay = generate_wireguard_overlay(custom_topo)
    custom_bastion = render_host_provision_script(
        "bastion-svc",
        custom_topo,
        evalbot_pubkey=DUMMY_BOT_PUBKEY,
        eval_seed_pubkey=DUMMY_SEED_PUBKEY,
        overlay=custom_overlay,
    )
    assert (
        "/srv/nas 10.100.0.0/20(rw,sync,no_subtree_check,no_root_squash) "
        "10.0.1.0/24(rw,sync,no_subtree_check,no_root_squash)"
    ) in custom_bastion
    assert (
        "/srv/nas/pg 10.100.0.0/20(rw,sync,no_subtree_check,no_root_squash) "
        "10.0.1.0/24(rw,sync,no_subtree_check,no_root_squash)"
    ) in custom_bastion
    assert "10.124.0.0/20" not in custom_bastion

    custom_srv1c = render_host_provision_script(
        "srv-1c",
        custom_topo,
        evalbot_pubkey=DUMMY_BOT_PUBKEY,
        eval_seed_pubkey=DUMMY_SEED_PUBKEY,
        overlay=custom_overlay,
    )
    assert "10.100.0.7:/srv/nas" in custom_srv1c
    assert "Endpoint = 10.100.0.7:51820" in custom_srv1c
    assert "10.124." not in custom_srv1c


@pytest.mark.parametrize("php_ver", ["8.1", "8.3"])
def test_ef13_web01_dynamic_php_fpm_for_ubuntu_22_and_24(tmp_path: Path, php_ver: str) -> None:
    topo = load_stand_topology()
    web_script = render_host_provision_script(
        "web-01",
        topo,
        evalbot_pubkey=DUMMY_BOT_PUBKEY,
        eval_seed_pubkey=DUMMY_SEED_PUBKEY,
    )
    # Meta-packages installed, zero hardcoded php8.1-fpm install or socket
    assert "php-fpm php-mysql php-cli" in web_script
    assert "php8.1-fpm" not in web_script
    assert "php8.1-mysql" not in web_script
    assert "PHP_VER=" in web_script
    assert 'PHP_FPM_SVC="php${PHP_VER}-fpm"' in web_script
    assert 'PHP_FPM_SOCK="/run/php/php${PHP_VER}-fpm.sock"' in web_script
    assert "fastcgi_pass unix:${PHP_FPM_SOCK};" in web_script
    assert 'systemctl enable --now "${PHP_FPM_SVC}" nginx' in web_script
    assert 'systemctl restart "${PHP_FPM_SVC}" nginx' in web_script

    # Actually execute the rendered nginx heredoc under bash -euo pipefail to prove $uri/$args stay literal
    heredoc_match = re.search(
        r"(cat <<EOF_NGINX_SITE > /etc/nginx/sites-available/example-trade\.ru\n.*?^EOF_NGINX_SITE)",
        web_script,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert heredoc_match is not None
    rendered_site = tmp_path / f"example-trade-{php_ver}.conf"
    snippet = (
        "set -euo pipefail\n"
        f"PHP_VER={php_ver!r}\n"
        'PHP_FPM_SVC="php${PHP_VER}-fpm"\n'
        'PHP_FPM_SOCK="/run/php/php${PHP_VER}-fpm.sock"\n'
        + heredoc_match.group(1).replace("/etc/nginx/sites-available/example-trade.ru", str(rendered_site))
    )
    proc = subprocess.run(["bash", "-c", snippet], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"nginx heredoc expansion failed: {proc.stderr}"
    nginx_conf = rendered_site.read_text(encoding="utf-8")
    assert "try_files $uri $uri/ /index.php?$args;" in nginx_conf
    assert r"location ~ \.php$ {" in nginx_conf
    assert f"fastcgi_pass unix:/run/php/php{php_ver}-fpm.sock;" in nginx_conf

    # Role verification probe also dynamically detects PHP-FPM instead of hardcoding php8.1-fpm only
    probe_py = _role_verification_script(topo.get_host("web-01"), expect_telegraf_installed=False)
    compile(probe_py, "<web01_role_probe>", "exec")
    assert 'svc_active("php8.1-fpm")' not in probe_py
    assert 'PHP_MAJOR_VERSION' in probe_py


async def test_ef13_dynamic_clean_probe_ip_guard_blocks_custom_topology_ips_without_global_leak(
    tmp_path: Path,
) -> None:
    custom_pub = "198.51.100.88"
    custom_vpc = "10.100.0.8"
    custom_stand = "10.0.1.55"

    custom_path = _write_synthetic_vpc_topology(
        tmp_path / "topology-live-synthetic.json",
        vpc_prefix="10.100.0",
        clean_probe_public_ip=custom_pub,
        clean_probe_vpc_ip=custom_vpc,
        clean_probe_stand_ip=custom_stand,
    )
    raw = json.loads(custom_path.read_text(encoding="utf-8"))
    extracted = extract_clean_probe_ips(raw)
    assert {custom_pub, custom_vpc, custom_stand}.issubset(extracted)
    assert FORBIDDEN_STAND_IPS.issubset(extracted)

    topo = load_stand_topology(custom_path)
    assert {custom_pub, custom_vpc, custom_stand}.issubset(topo.forbidden_clean_probe_ips)
    assert {custom_pub, custom_vpc, custom_stand}.issubset(set(topo.to_sanitized_dict()["forbidden_ips"]))

    plan = render_stand_provision_plan(topo)
    assert {custom_pub, custom_vpc, custom_stand}.issubset(set(plan["forbidden_ips"]))

    overlay = generate_wireguard_overlay(topo)

    # Targeting custom clean-probe by name OR ANY of its public/vpc/stand IPs raises ForbiddenStandHostError
    for target in ("clean-probe", custom_pub, custom_vpc, custom_stand):
        with pytest.raises(ForbiddenStandHostError):
            assert_not_clean_probe(target, topology=topo)
        with pytest.raises(ForbiddenStandHostError):
            assert_not_clean_probe("web-01", target, topology=topo)
        with pytest.raises(ForbiddenStandHostError):
            load_stand_topology(custom_path, requested_hosts=["web-01", target])
        with pytest.raises(ForbiddenStandHostError):
            topo.get_host(target)
        with pytest.raises(ForbiddenStandHostError):
            render_host_provision_script(target, topo)
        with pytest.raises(ForbiddenStandHostError):
            render_wireguard_config(target, overlay)
        with pytest.raises(ForbiddenStandHostError):
            await check_tcp_port_refused(target, extra_forbidden_ips=topo.forbidden_clean_probe_ips)

    # Poisoned stand host reusing custom clean-probe public_ip or vpc_ip MUST fail load_stand_topology
    bad_pub_path = _write_synthetic_vpc_topology(
        tmp_path / "topology-poisoned-pub.json",
        override_web01_public_ip=custom_pub,
        clean_probe_public_ip=custom_pub,
    )
    with pytest.raises(ForbiddenStandHostError):
        load_stand_topology(bad_pub_path)

    bad_vpc_path = _write_synthetic_vpc_topology(
        tmp_path / "topology-poisoned-vpc.json",
        override_web01_vpc_ip=custom_vpc,
        clean_probe_vpc_ip=custom_vpc,
    )
    with pytest.raises(ForbiddenStandHostError):
        load_stand_topology(bad_vpc_path)

    # verify_stand_host rejects a host carrying the custom clean-probe IP when topology is supplied
    spoof_host = StandHostSpec(
        name="web-01",
        public_ip=custom_pub,
        vpc_ip="10.100.0.2",
        stand_ip="10.0.1.11",
        admin_user="root",
        role="spoof",
    )
    with pytest.raises(ForbiddenStandHostError):
        await verify_stand_host(spoof_host, topology=topo)

    # Zero global state pollution: static FORBIDDEN_STAND_IPS remains immutable & clean
    assert custom_pub not in FORBIDDEN_STAND_IPS
    assert custom_vpc not in FORBIDDEN_STAND_IPS
    assert_not_clean_probe("web-01", custom_pub)

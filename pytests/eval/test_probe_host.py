"""Automated regression tests for E07: clean-host inventory, diff, audit & provisioning (F01-T05)."""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

import asyncssh
import pytest

from stackhand.eval.probe_host import (
    DEFAULT_PROBE_SCOPE,
    REQUIRED_CATEGORIES,
    REQUIRED_IDENTITY_FIELDS,
    build_probe_manifest,
    capture_local_inventory,
    compare_inventories,
    compute_scope_manifest_hash,
    evaluate_toolkit_absent,
    record_cleanup_and_restore_audit,
    verify_probe_access,
    write_sanitized_json,
)
from stackhand.eval.probe_provisioning import (
    SecretLeakError,
    assert_no_secrets,
    iter_probe_commands,
    load_h05_probe_argv,
    render_h05_probe_stub,
    render_handoff_markdown,
    render_provision_script,
    render_restore_script,
    render_sudoers_file,
)


def _make_baseline_sandbox(root: Path) -> dict[str, Any]:
    """Create a realistic clean-probe sandbox directory with E07 baseline artifacts only."""
    probe_bin = root / "usr/local/libexec/stackhand-h05-probe"
    probe_bin.parent.mkdir(parents=True, exist_ok=True)
    probe_bin.write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
    probe_bin.chmod(0o755)

    sudoers = root / "etc/sudoers.d/stackhand-evalbot"
    sudoers.parent.mkdir(parents=True, exist_ok=True)
    sudoers.write_text(render_sudoers_file(), encoding="utf-8")
    sudoers.chmod(0o440)

    return capture_local_inventory(
        vm_id="do-clean-probe-001",
        image_id="ubuntu-22.04-5.15.0-100-generic",
        image_sha256="a" * 64,
        snapshot_id="rd002-baseline-1234567890abcdef",
        host_address="198.51.100.207",
        root_dir=root,
        os_release="Ubuntu 22.04.4 LTS",
        kernel="5.15.0-100-generic",
        hardware={
            "vcpu": 2,
            "memory_bytes": 4 * 1024**3,
            "memory_gib": 4.0,
            "disk_bytes": 40 * 1024**3,
            "disk_gib": 40.0,
        },
        packages={"openssh-server": "1:8.9p1-3ubuntu0.10", "python3": "3.10.6-1~22.04.1"},
        unit_files={"ssh.service": "enabled", "cron.service": "enabled"},
        services={"ssh.service": {"load": "loaded", "active": "active", "sub": "running"}},
        users={
            "root": {"uid": 0, "gid": 0, "home": "/root", "shell": "/bin/bash"},
            "evalbot": {"uid": 1001, "gid": 1001, "home": "/home/evalbot", "shell": "/bin/bash"},
            "eval-seed": {"uid": 1002, "gid": 1002, "home": "/home/eval-seed", "shell": "/bin/bash"},
        },
        groups={
            "adm": {"gid": 4, "members": ["evalbot"]},
            "systemd-journal": {"gid": 102, "members": ["evalbot"]},
        },
        evalbot_groups=["adm", "evalbot", "systemd-journal"],
    )


# ---------------------------------------------------------------------------
# Scope coverage & toolkit absence
# ---------------------------------------------------------------------------


def test_default_probe_scope_includes_all_h05_h07_paths() -> None:
    """Scope MUST cover all E07 + Senior H coordination paths/globs and all 6 categories."""
    paths = set(DEFAULT_PROBE_SCOPE["paths"])
    globs = set(DEFAULT_PROBE_SCOPE["globs"])

    for req_path in (
        "/etc/telegraf",
        "/etc/default/telegraf",
        "/var/log/telegraf",
        "/etc/stackhand",
        "/var/log/stackhand",
        "/var/lib/stackhand",
        "/etc/sudoers.d/stackhand-evalbot",
        "/usr/local/libexec/stackhand-h05-probe",
    ):
        assert req_path in paths, f"Missing required path in DEFAULT_PROBE_SCOPE: {req_path}"

    for req_glob in (
        "/usr/local/libexec/stackhand*",
        "/etc/systemd/system/telegraf*",
        "/lib/systemd/system/telegraf*",
        "/etc/systemd/system/stackhand*",
        "/etc/apt/sources.list.d/influx*",
        "/etc/apt/keyrings/influx*",
        "/usr/share/keyrings/influx*",
    ):
        assert req_glob in globs, f"Missing required glob in DEFAULT_PROBE_SCOPE: {req_glob}"

    assert tuple(DEFAULT_PROBE_SCOPE["categories"]) == REQUIRED_CATEGORIES
    h1 = compute_scope_manifest_hash(DEFAULT_PROBE_SCOPE)
    h2 = compute_scope_manifest_hash(copy.deepcopy(DEFAULT_PROBE_SCOPE))
    assert h1 == h2 and len(h1) == 64


def test_toolkit_absent_detection(tmp_path: Path) -> None:
    """Clean baseline has toolkit_absent=True; adding any Telegraf/Influx/Stackhand artifact flips it False."""
    root = tmp_path / "host"
    before = _make_baseline_sandbox(root)
    assert before["toolkit_absent"] is True
    assert before["toolkit_present_artifacts"] == []

    # Adding /etc/default/telegraf or /lib/systemd/system/telegraf.service or telegraf pkg is detected
    (root / "etc/default").mkdir(parents=True, exist_ok=True)
    (root / "etc/default/telegraf").write_text("TELEGRAF_OPTS=''\n", encoding="utf-8")
    (root / "lib/systemd/system").mkdir(parents=True, exist_ok=True)
    (root / "lib/systemd/system/telegraf.service").write_text("[Unit]\n", encoding="utf-8")

    dirty = capture_local_inventory(
        vm_id=before["vm_id"],
        image_id=before["image_id"],
        image_sha256=before["image_sha256"],
        snapshot_id=before["snapshot_id"],
        root_dir=root,
        packages={"telegraf": "1.32.0-1"},
    )
    assert dirty["toolkit_absent"] is False
    present = set(dirty["toolkit_present_artifacts"])
    assert "path:/etc/default/telegraf" in present
    assert "path:/lib/systemd/system/telegraf.service" in present
    assert "package:telegraf" in present

    absent, items = evaluate_toolkit_absent(before["categories"], DEFAULT_PROBE_SCOPE)
    assert absent is True and items == []


# ---------------------------------------------------------------------------
# F01-T05: Local hermetic mutations, restore to zero diff, invalid comparisons
# ---------------------------------------------------------------------------


def test_local_inventory_detects_extra_file_mode_and_content_changes_and_restore_f01_t05(
    tmp_path: Path,
) -> None:
    """F01-T05: detect extra file, mode change, content change; restore returns zero diff."""
    root = tmp_path / "sandbox"
    before = _make_baseline_sandbox(root)

    probe_bin = root / "usr/local/libexec/stackhand-h05-probe"
    sudoers = root / "etc/sudoers.d/stackhand-evalbot"
    orig_sudoers_content = sudoers.read_text(encoding="utf-8")

    # 1. Leave an extra file under /etc/stackhand
    extra_dir = root / "etc/stackhand"
    extra_dir.mkdir(parents=True, exist_ok=True)
    extra_file = extra_dir / "leftover.conf"
    extra_file.write_text("residual=true\n", encoding="utf-8")

    # 2. Change file mode on /usr/local/libexec/stackhand-h05-probe
    probe_bin.chmod(0o700)

    # 3. Change content on /etc/sudoers.d/stackhand-evalbot (making writable temporarily)
    sudoers.chmod(0o640)
    sudoers.write_text(orig_sudoers_content + "# mutated\n", encoding="utf-8")
    sudoers.chmod(0o440)

    after_dirty = capture_local_inventory(
        vm_id=before["vm_id"],
        image_id=before["image_id"],
        image_sha256=before["image_sha256"],
        snapshot_id=before["snapshot_id"],
        host_address=before["host_address"],
        root_dir=root,
        os_release=before["os_release"],
        kernel=before["kernel"],
        hardware=before["hardware"],
        packages=before["categories"]["packages"],
        unit_files=before["categories"]["unit_files"],
        services=before["categories"]["services"],
        users=before["categories"]["users"],
        groups=before["categories"]["groups"],
        evalbot_groups=before["evalbot_groups"],
    )

    diff = compare_inventories(before, after_dirty)
    assert diff["valid"] is True
    assert diff["clean"] is False
    assert diff["verdict"] == "dirty"

    path_diff = diff["changes_by_category"]["paths"]
    # Extra file detected
    assert "/etc/stackhand/leftover.conf" in path_diff["added"]
    assert "/etc/stackhand" in path_diff["changed"]
    assert path_diff["changed"]["/etc/stackhand"]["exists"] == {"before": False, "after": True}
    # Mode change detected
    assert "/usr/local/libexec/stackhand-h05-probe" in path_diff["changed"]
    assert path_diff["changed"]["/usr/local/libexec/stackhand-h05-probe"]["mode"] == {
        "before": "0755",
        "after": "0700",
    }
    # Content change detected via sha256 & size
    assert "/etc/sudoers.d/stackhand-evalbot" in path_diff["changed"]
    assert "sha256" in path_diff["changed"]["/etc/sudoers.d/stackhand-evalbot"]
    assert "size" in path_diff["changed"]["/etc/sudoers.d/stackhand-evalbot"]

    # Restore exact baseline state
    extra_file.unlink()
    extra_dir.rmdir()
    probe_bin.chmod(0o755)
    sudoers.chmod(0o640)
    sudoers.write_text(orig_sudoers_content, encoding="utf-8")
    sudoers.chmod(0o440)

    after_restore = capture_local_inventory(
        vm_id=before["vm_id"],
        image_id=before["image_id"],
        image_sha256=before["image_sha256"],
        snapshot_id=before["snapshot_id"],
        host_address=before["host_address"],
        root_dir=root,
        os_release=before["os_release"],
        kernel=before["kernel"],
        hardware=before["hardware"],
        packages=before["categories"]["packages"],
        unit_files=before["categories"]["unit_files"],
        services=before["categories"]["services"],
        users=before["categories"]["users"],
        groups=before["categories"]["groups"],
        evalbot_groups=before["evalbot_groups"],
    )

    restored_diff = compare_inventories(before, after_restore)
    assert restored_diff["valid"] is True
    assert restored_diff["clean"] is True
    assert restored_diff["verdict"] == "clean"
    assert restored_diff["total_changes"] == 0


@pytest.mark.parametrize("identity_field", REQUIRED_IDENTITY_FIELDS)
def test_compare_rejects_foreign_snapshot_vm_image_or_scope_f01_t05(
    tmp_path: Path, identity_field: str
) -> None:
    """F01-T05: foreign snapshot_id, vm_id, image_id, image_sha256, or scope_manifest_hash MUST invalidate diff."""
    root = tmp_path / "sandbox"
    before = _make_baseline_sandbox(root)
    foreign = copy.deepcopy(before)
    foreign[identity_field] = f"foreign-{identity_field}-9999"

    diff = compare_inventories(before, foreign)
    assert diff["valid"] is False
    assert diff["clean"] is False
    assert diff["verdict"] == "invalid"
    assert any(identity_field in reason for reason in diff["invalid_reasons"])


def test_compare_rejects_incomplete_inventory_f01_t05(tmp_path: Path) -> None:
    """F01-T05: missing category, missing identity field, or missing file hash MUST invalidate comparison."""
    root = tmp_path / "sandbox"
    before = _make_baseline_sandbox(root)

    # 1. Missing required category ('packages')
    missing_cat = copy.deepcopy(before)
    del missing_cat["categories"]["packages"]
    diff1 = compare_inventories(before, missing_cat)
    assert diff1["valid"] is False and diff1["verdict"] == "invalid"
    assert any("packages" in r for r in diff1["invalid_reasons"])

    # 2. Missing required identity field ('snapshot_id')
    missing_id = copy.deepcopy(before)
    missing_id["snapshot_id"] = ""
    diff2 = compare_inventories(before, missing_id)
    assert diff2["valid"] is False and diff2["verdict"] == "invalid"
    assert any("snapshot_id" in r for r in diff2["invalid_reasons"])

    # 3. Missing sha256 on an existing file
    missing_hash = copy.deepcopy(before)
    missing_hash["categories"]["paths"]["/usr/local/libexec/stackhand-h05-probe"]["sha256"] = None
    diff3 = compare_inventories(before, missing_hash)
    assert diff3["valid"] is False and diff3["verdict"] == "invalid"
    assert any("sha256" in r for r in diff3["invalid_reasons"])


def test_cleanup_diff_never_masked_by_clean_restore_and_control_check_flag(tmp_path: Path) -> None:
    """Invariant 7: cleanup-diff.json captured BEFORE restore; clean restore NEVER clears dirty cleanup verdict."""
    root = tmp_path / "sandbox"
    before = _make_baseline_sandbox(root)

    # Simulate leftover toolkit file after uninstall
    marker = root / "etc/stackhand/residual-file.txt"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("leaked\n", encoding="utf-8")
    after_cleanup = capture_local_inventory(
        vm_id=before["vm_id"],
        image_id=before["image_id"],
        image_sha256=before["image_sha256"],
        snapshot_id=before["snapshot_id"],
        host_address=before["host_address"],
        root_dir=root,
        os_release=before["os_release"],
        kernel=before["kernel"],
        hardware=before["hardware"],
        packages=before["categories"]["packages"],
        unit_files=before["categories"]["unit_files"],
        services=before["categories"]["services"],
        users=before["categories"]["users"],
        groups=before["categories"]["groups"],
        evalbot_groups=before["evalbot_groups"],
    )

    # Simulate deterministic restoration removing the leftover file
    marker.unlink()
    marker.parent.rmdir()
    after_restore = capture_local_inventory(
        vm_id=before["vm_id"],
        image_id=before["image_id"],
        image_sha256=before["image_sha256"],
        snapshot_id=before["snapshot_id"],
        host_address=before["host_address"],
        root_dir=root,
        os_release=before["os_release"],
        kernel=before["kernel"],
        hardware=before["hardware"],
        packages=before["categories"]["packages"],
        unit_files=before["categories"]["unit_files"],
        services=before["categories"]["services"],
        users=before["categories"]["users"],
        groups=before["categories"]["groups"],
        evalbot_groups=before["evalbot_groups"],
    )

    audit_dir = tmp_path / "audit_out"
    audit = record_cleanup_and_restore_audit(
        before,
        after_cleanup,
        after_restore,
        out_dir=audit_dir,
        control_check=True,
    )

    # Restore is clean, yet cleanup verdict MUST stay dirty!
    assert audit["restore_verdict"] == "clean"
    assert audit["restore_clean"] is True
    assert audit["cleanup_verdict"] == "dirty"
    assert audit["cleanup_clean"] is False
    assert audit["control_check"] is True

    # Persisted cleanup-diff.json preserves dirty verdict and control_check=True
    saved_cleanup = json.loads((audit_dir / "cleanup-diff.json").read_text(encoding="utf-8"))
    saved_restore = json.loads((audit_dir / "restore-diff.json").read_text(encoding="utf-8"))
    assert saved_cleanup["verdict"] == "dirty"
    assert saved_cleanup["clean"] is False
    assert saved_cleanup["control_check"] is True
    assert "/etc/stackhand/residual-file.txt" in saved_cleanup["changes_by_category"]["paths"]["added"]
    assert saved_restore["verdict"] == "clean"
    assert saved_restore["total_changes"] == 0


# ---------------------------------------------------------------------------
# Sudoers, probe stub, provisioning script & secret guard
# ---------------------------------------------------------------------------


def test_sudoers_generation_exact_12_argv_no_wildcards() -> None:
    """Generated sudoers MUST have exact 12 NOPASSWD rules matching H05 argv spec and ZERO wildcards."""
    spec = load_h05_probe_argv()
    commands = iter_probe_commands(spec)
    assert len(commands) == 12

    sudoers_text = render_sudoers_file(spec)
    rule_lines = [
        line.strip()
        for line in sudoers_text.splitlines()
        if line.strip() and not line.strip().startswith("#") and not line.strip().startswith("Defaults:")
    ]
    assert len(rule_lines) == 12

    for (_profile, _action, argv), rule in zip(commands, rule_lines, strict=True):
        expected_rule = f"evalbot ALL=(root) NOPASSWD: {' '.join(argv)}"
        assert rule == expected_rule
        assert not any(ch in rule for ch in ("*", "?", "[", "]"))


def test_probe_stub_enforces_exact_12_pairs_and_rejects_invalid(tmp_path: Path) -> None:
    """E07 probe stub accepts all 12 valid (action, profile) pairs under root and rejects invalid/non-root."""
    stub_file = tmp_path / "stackhand-h05-probe"
    stub_file.write_text(render_h05_probe_stub(), encoding="utf-8")
    stub_file.chmod(0o755)

    # Non-root execution must fail with exit 1 (when running tests as non-root)
    proc_nonroot = subprocess.run(
        [sys.executable, str(stub_file), "check", "host"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc_nonroot.returncode != 0:
        assert proc_nonroot.returncode == 1
        assert "must run as root" in proc_nonroot.stderr

    # Simulate euid=0 in isolated python invocation to validate all 12 valid pairs + invalid rejections
    test_harness = f"""
import json, os, runpy, sys
os.geteuid = lambda: 0
spec = {iter_probe_commands()!r}
for profile, action, argv in spec:
    sys.argv = [argv[0], action, profile]
    try:
        runpy.run_path({str(stub_file)!r}, run_name="__main__")
    except SystemExit as exc:
        assert exc.code == 0, f"Expected 0 for ({{action}}, {{profile}}), got {{exc.code}}"

for bad_args in (["apply", "invalid-profile"], ["delete", "host"], ["check"]):
    sys.argv = ["/usr/local/libexec/stackhand-h05-probe"] + bad_args
    try:
        runpy.run_path({str(stub_file)!r}, run_name="__main__")
    except SystemExit as exc:
        assert exc.code == 2, f"Expected 2 for {{bad_args}}, got {{exc.code}}"
"""
    proc = subprocess.run([sys.executable, "-c", test_harness], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"Stub harness failed: {proc.stderr}"
    json_lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert len(json_lines) == 12
    assert all(item["ok"] is True and item["uid"] == 0 for item in json_lines)


def test_provision_and_restore_scripts_enforce_distinct_keys_and_groups(tmp_path: Path) -> None:
    """Provision script rejects identical keys, adds evalbot to adm/systemd-journal, validates via visudo -cf."""
    key_a = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode("utf-8").strip()
    key_b = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode("utf-8").strip()

    with pytest.raises(ValueError, match="distinct"):
        render_provision_script(evalbot_pubkey=key_a, eval_seed_pubkey=key_a)

    script = render_provision_script(evalbot_pubkey=key_a, eval_seed_pubkey=key_b)
    assert "visudo -cf /etc/sudoers.d/stackhand-evalbot.tmp" in script
    assert "adm systemd-journal" in script
    assert "/usr/local/libexec/stackhand-h05-probe" in script
    assert "telegraf" in script
    assert_no_secrets(script, context="provision_script")

    # Restore script renders cleanly as valid Python syntax
    before = _make_baseline_sandbox(tmp_path / "sandbox")
    restore_src = render_restore_script(before)
    compile(restore_src, "<restore_script>", "exec")
    assert_no_secrets(restore_src, context="restore_script")


def test_secret_sanitization_rejects_private_keys_and_shadow_hashes(tmp_path: Path) -> None:
    """Secret guard MUST block private keys, shadow hashes, and forbidden key names from serialization."""
    priv_pem = asyncssh.generate_private_key("ssh-ed25519").export_private_key().decode("utf-8")
    with pytest.raises(SecretLeakError):
        assert_no_secrets({"note": priv_pem})

    with pytest.raises(SecretLeakError):
        assert_no_secrets({"users": {"root": {"hash": "$6$rounds=5000$saltsalt$abcdefghijklmnop"}}})

    with pytest.raises(SecretLeakError):
        write_sanitized_json(tmp_path / "bad.json", {"private_key": "should-never-be-allowed"})

    # Standard Linux /etc/group entry named 'shadow' (gid 42, no secrets) MUST NOT false-positive
    assert_no_secrets({"categories": {"groups": {"shadow": {"gid": 42, "members": []}}}})

    # Valid manifest + handoff pass secret guard cleanly
    before = _make_baseline_sandbox(tmp_path / "sandbox")
    manifest = build_probe_manifest(before)
    diff = compare_inventories(before, before)
    handoff = render_handoff_markdown(
        manifest=manifest,
        before_path="runs/e07-clean-probe/before.json",
        cleanup_diff=diff,
        restore_diff=diff,
        access_report={
            "ok": True,
            "keys_distinct": True,
            "evalbot_key_fingerprint": "SHA256:evalbot-fp",
            "eval_seed_key_fingerprint": "SHA256:evalseed-fp",
            "probe_binary_owner": "root:root",
            "probe_binary_mode": "755",
            "sudo_list_passed": 12,
            "sudo_exec_passed": 12,
            "negative_checks_passed": 3,
        },
    )
    assert "infra/keys/clean_probe_evalbot_ed25519" in handoff
    assert "BEGIN OPENSSH PRIVATE KEY" not in handoff


# ---------------------------------------------------------------------------
# AsyncSSH verification unit tests (mocked SSH transport — no live VPS touched)
# ---------------------------------------------------------------------------


@dataclass
class _FakeProc:
    exit_status: int
    stdout: str = ""
    stderr: str = ""


class _FakeConn:
    def __init__(self, username: str, *, fail_list_for: str | None = None, allow_true: bool = False):
        self.username = username
        self.fail_list_for = fail_list_for
        self.allow_true = allow_true
        self.commands: list[str] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def run(self, command: str, *, input: str | None = None, check: bool = False) -> _FakeProc:
        self.commands.append(command)
        if command == "id -un":
            return _FakeProc(0, f"{self.username}\n")
        if command == "id -Gn":
            return _FakeProc(0, "evalbot adm systemd-journal\n")
        if command == "/usr/bin/sudo -n -u root -- id -u":
            return _FakeProc(0, "0\n")
        if command.startswith("stat -c"):
            return _FakeProc(0, "root:root 755 regular file\n")
        if "/usr/bin/true" in command:
            return _FakeProc(0 if self.allow_true else 1, "", "" if self.allow_true else "not allowed\n")
        if "invalid-profile" in command:
            return _FakeProc(1, "", "not allowed\n")
        if command.startswith("/usr/bin/sudo -n -l -u root -- "):
            if self.fail_list_for and command.endswith(f" {self.fail_list_for}"):
                return _FakeProc(1, "", "sudo: a password is required\n")
            return _FakeProc(0, command + "\n")
        if command.startswith("/usr/bin/sudo -n -u root -- "):
            tokens = command.split()
            action, profile = tokens[-2], tokens[-1]
            payload = json.dumps({"ok": True, "uid": 0, "action": action, "profile": profile})
            return _FakeProc(0, payload + "\n")
        return _FakeProc(1, "", f"unexpected command: {command}")


async def test_verify_probe_access_checks_distinct_keys_known_hosts_and_all_three_sudo_tiers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify distinct keys, mandatory known_hosts, 12x sudo -n -l, 12x sudo -n exec, and 3x negative checks."""
    bot_key = tmp_path / "evalbot_ed25519"
    seed_key = tmp_path / "eval_seed_ed25519"
    kh_file = tmp_path / "known_hosts"

    k1 = asyncssh.generate_private_key("ssh-ed25519")
    k2 = asyncssh.generate_private_key("ssh-ed25519")
    bot_key.write_bytes(k1.export_private_key())
    Path(f"{bot_key}.pub").write_bytes(k1.export_public_key())
    seed_key.write_bytes(k2.export_private_key())
    Path(f"{seed_key}.pub").write_bytes(k2.export_public_key())
    kh_file.write_text("198.51.100.207 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestHostKey\n", encoding="utf-8")

    # 1. Missing known_hosts MUST be rejected immediately
    with pytest.raises(FileNotFoundError, match="known_hosts"):
        await verify_probe_access(
            host="198.51.100.207",
            evalbot_key_path=bot_key,
            eval_seed_key_path=seed_key,
            known_hosts=tmp_path / "missing_known_hosts",
        )

    # 2. Full happy-path verification with mocked AsyncSSH
    conns: list[_FakeConn] = []

    def fake_connect(host: str, **kwargs: Any) -> _FakeConn:
        assert kwargs["known_hosts"] == str(kh_file)
        conn = _FakeConn(kwargs["username"])
        conns.append(conn)
        return conn

    monkeypatch.setattr(asyncssh, "connect", fake_connect)
    report = await verify_probe_access(
        host="198.51.100.207",
        evalbot_key_path=bot_key,
        eval_seed_key_path=seed_key,
        known_hosts=kh_file,
    )
    assert report["ok"] is True
    assert report["keys_distinct"] is True
    assert report["sudo_list_passed"] == 12
    assert report["sudo_exec_passed"] == 12
    assert report["negative_checks_passed"] == 3
    assert report["evalbot_groups"] == ["adm", "evalbot", "systemd-journal"]

    # 3. H-P3-T01: failing sudo -n -l on rollback MUST fail access verification
    monkeypatch.setattr(
        asyncssh,
        "connect",
        lambda host, **kw: _FakeConn(kw["username"], fail_list_for="rollback host-web"),
    )
    failed_list = await verify_probe_access(
        host="198.51.100.207",
        evalbot_key_path=bot_key,
        eval_seed_key_path=seed_key,
        known_hosts=kh_file,
    )
    assert failed_list["ok"] is False
    assert failed_list["sudo_list_passed"] == 11

    # 4. Overly broad sudoers allowing /usr/bin/true MUST fail negative check
    monkeypatch.setattr(
        asyncssh,
        "connect",
        lambda host, **kw: _FakeConn(kw["username"], allow_true=True),
    )
    failed_neg = await verify_probe_access(
        host="198.51.100.207",
        evalbot_key_path=bot_key,
        eval_seed_key_path=seed_key,
        known_hosts=kh_file,
    )
    assert failed_neg["ok"] is False
    assert failed_neg["negative_checks_passed"] == 1

    # 5. Using the same key for both accounts MUST fail keys_distinct
    monkeypatch.setattr(asyncssh, "connect", lambda host, **kw: _FakeConn(kw["username"]))
    same_key_rep = await verify_probe_access(
        host="198.51.100.207",
        evalbot_key_path=bot_key,
        eval_seed_key_path=bot_key,
        known_hosts=kh_file,
    )
    assert same_key_rep["ok"] is False
    assert same_key_rep["keys_distinct"] is False


@pytest.mark.parametrize(
    ("os_release_body", "expected_rc"),
    [
        ('PRETTY_NAME="Ubuntu 22.04.5 LTS"\nID=ubuntu\nVERSION_ID="22.04"\n', 0),
        ('PRETTY_NAME="Ubuntu 24.04.5 LTS"\nID=ubuntu\nVERSION_ID="24.04"\n', 0),
        ('PRETTY_NAME="Ubuntu 20.04.6 LTS"\nID=ubuntu\nVERSION_ID="20.04"\n', 1),
        ('PRETTY_NAME="Debian GNU/Linux 12"\nID=debian\nVERSION_ID="12"\n', 1),
    ],
)
def test_ef13_clean_probe_provision_accepts_ubuntu_22_04_and_24_04_and_rejects_others(
    tmp_path: Path,
    os_release_body: str,
    expected_rc: int,
) -> None:
    """E-F13: clean-probe provisioning script accepts Ubuntu 22.04 & 24.04, rejects other OSes, passes bash -n."""
    key_a = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode("utf-8").strip()
    key_b = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode("utf-8").strip()
    script = render_provision_script(evalbot_pubkey=key_a, eval_seed_pubkey=key_b)

    assert 'VERSION_ID="22.04"' in script
    assert 'VERSION_ID="24.04"' in script
    assert "if [ -f /etc/ssh/sshd_config.d/50-cloud-init.conf ]; then chmod 0644 /etc/ssh/sshd_config.d/50-cloud-init.conf; fi" in script
    bash_chk = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True, check=False)
    assert bash_chk.returncode == 0, f"bash -n failed: {bash_chk.stderr}"

    os_release_file = tmp_path / "os-release"
    os_release_file.write_text(os_release_body, encoding="utf-8")
    gate_match = re.search(r"(if ! grep -qE .*?^fi)", script, flags=re.MULTILINE | re.DOTALL)
    assert gate_match is not None
    gate_snippet = "set -euo pipefail\n" + gate_match.group(1).replace("/etc/os-release", str(os_release_file))
    proc = subprocess.run(["bash", "-c", gate_snippet], capture_output=True, text=True, check=False)
    assert proc.returncode == expected_rc

    # Dynamic host_address in render_handoff_markdown reflects custom clean-probe IP
    before = _make_baseline_sandbox(tmp_path / "sandbox")
    before["host_address"] = "198.51.100.88"
    before["os_release"] = "Ubuntu 24.04.5 LTS"
    manifest = build_probe_manifest(before, vpc_ip="10.100.0.8", stand_ip="10.0.1.50")
    diff = compare_inventories(before, before)
    handoff = render_handoff_markdown(
        manifest=manifest,
        before_path="runs/e07-clean-probe/before.json",
        cleanup_diff=diff,
        restore_diff=diff,
        access_report={"ok": True, "keys_distinct": True},
    )
    assert "198.51.100.88" in handoff
    assert "10.100.0.8" in handoff
    assert "198.51.100.207" not in handoff

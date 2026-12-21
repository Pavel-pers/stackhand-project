"""H-P3 (H05) Stage A local tests covering H-P3-T01..H-P3-T08 over AsyncSSH/SFTP and probe_host."""

from __future__ import annotations

import copy
import importlib.machinery
import importlib.util
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from stackhand.eval.h05_probe import (
    DEFAULT_H05_INSTALL_TIMEOUT_S,
    H05_ACTIONS,
    H05_ALL_ALLOWED_ARGV,
    H05_COLLECTORS_DIR,
    H05_FAULT_AFTER_CONFIG_MARKER,
    H05_INSTALL_POLICIES,
    H05_LOG_DIR,
    H05_MANIFEST_PATH,
    H05_PROBE_ACCOUNT,
    H05_PROBE_ARGV,
    H05_PROBE_PATH,
    H05_PROBE_RUN_AS,
    H05_PROFILE_SPECS,
    H05_PROFILES,
    H05_STATE_PATH,
    H05_TELEGRAF_DROPIN_PATH,
    H05_TELEGRAF_MAIN_CONF_PATH,
    REGULAR_HANDLE_TIMEOUT_S,
    FirstRecordRequirement,
    H05ProfileName,
    H05ProfileSpec,
    ProbeEnvironmentMeta,
    build_h05_probe_report,
    capture_file_boundaries,
    describe_h05_probe_mutations,
    evaluate_cleanup_audit,
    get_h05_probe_argv,
    propose_install_timeout,
    render_h05_probe_script,
    run_h05_probe_step,
    run_h05_trial,
    verify_first_records_from_files,
)
from stackhand.eval.probe_host import capture_local_inventory
from stackhand.eval.probe_provisioning import assert_no_secrets, load_h05_probe_argv
from stackhand.handles.boundaries import (
    FileBoundary,
    ObservedSourceFile,
    SourceFileBoundaries,
)
from stackhand.handles.installer_script import (
    INFLUXDATA_APT_LIST_PATH,
    INFLUXDATA_GPG_FINGERPRINT,
    INFLUXDATA_KEYRING_PATH,
)

from ._ssh_fixture import FixtureHost


class _FakeClock:
    """Deterministic controllable monotonic clock for timing tests."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, delta: float) -> float:
        self.now += delta
        return self.now


def _valid_record_for_requirement(
    req: FirstRecordRequirement,
    *,
    ts: int = 1793084400,
    cpu_first_sample_only: bool = False,
) -> dict[str, Any]:
    tags: dict[str, Any] = {"kind": req.kind, "src": req.src, "v": req.v, "host": "clean-probe"}
    if req.site is not None:
        tags["site"] = req.site
    if req.target is not None:
        tags["target"] = req.target
    if req.input is not None:
        tags["input"] = req.input

    if req.mode == "event":
        pos = (
            "file-17@0"
            if req.src == "web_errors"
            else (f"docker-events@{ts}" if req.src == "container_events" else "journald:s=abc123;i=1")
        )
        return {
            "name": "coverage",
            "tags": tags,
            "fields": {
                "record_class": "coverage",
                "state": "open",
                "from": ts,
                "through": ts,
                "position": pos,
            },
            "timestamp": ts,
        }

    if req.src == "cpu":
        tags["cpu"] = "cpu-total"
        fields = {"time_idle": 12345.0} if cpu_first_sample_only else {"usage_idle": 76.0, "usage_user": 18.5}
        return {"name": "cpu", "tags": tags, "fields": fields, "timestamp": ts}
    if req.src == "mem":
        return {"name": "mem", "tags": tags, "fields": {"used_percent": 31.2, "total": 4101832704}, "timestamp": ts}
    if req.src == "diskio":
        return {"name": "diskio", "tags": tags, "fields": {"io_time": 420, "reads": 15, "writes": 9}, "timestamp": ts}
    if req.src == "process":
        return {"name": "procstat", "tags": tags, "fields": {"memory_rss": 12000000, "cpu_usage": 0.4}, "timestamp": ts}
    if req.src == "volumes":
        return {"name": "disk", "tags": tags, "fields": {"total": 31024283648, "used": 4100000000}, "timestamp": ts}
    if req.src == "dirs":
        return {"name": "dirs", "tags": tags, "fields": {"size_bytes": 1048576, "count": 42}, "timestamp": ts}
    if req.src == "jobs":
        return {
            "name": "jobs",
            "tags": tags,
            "fields": {"jobs_count": 0, "jobs_json": "[]", "snapshot_complete": True},
            "timestamp": ts,
        }
    if req.src == "web_probe":
        return {
            "name": "http_response",
            "tags": tags,
            "fields": {"http_response_code": 200, "response_time": 0.012, "result_code": 0},
            "timestamp": ts,
        }
    if req.src == "container_resources":
        return {
            "name": "docker",
            "tags": tags,
            "fields": {"n_containers": 0, "n_containers_running": 0},
            "timestamp": ts,
        }
    raise AssertionError(f"Unhandled test requirement: {req}")


def _append_jsonl_line(host: FixtureHost, src: str, record: dict[str, Any], *, log_dir: str = H05_LOG_DIR) -> None:
    local_path = host.root / f"{log_dir.lstrip('/')}/{src}.jsonl"
    local_path.parent.mkdir(parents=True, exist_ok=True)
    with local_path.open("ab") as fh:
        fh.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))


def _posix_stat_handler(host: FixtureHost, cmd: str) -> tuple[int, str, str] | None:
    prefix = "/usr/bin/stat -c '%d %i %s %Y' -- "
    if not cmd.startswith(prefix):
        return None
    tokens = shlex.split(cmd)
    if len(tokens) != 5 or tokens[:4] != ["/usr/bin/stat", "-c", "%d %i %s %Y", "--"]:
        return 1, "", "bad stat invocation\n"
    logical = tokens[4]
    local_path = host.root / logical.lstrip("/")
    if not local_path.exists():
        return 1, "", "stat: No such file or directory\n"
    st = os.stat(local_path)
    return 0, f"{st.st_dev} {st.st_ino} {st.st_size} {int(st.st_mtime)}\n", ""


def _load_rendered_probe_module(tmp_path: Path, *, telegraf_version: str | None = None) -> tuple[Path, Any]:
    script_text = render_h05_probe_script(telegraf_version=telegraf_version)
    script_path = tmp_path / "stackhand-h05-probe"
    script_path.write_text(script_text, encoding="utf-8")
    script_path.chmod(0o755)
    loader = importlib.machinery.SourceFileLoader("h05_rendered_probe", str(script_path))
    spec = importlib.util.spec_from_loader("h05_rendered_probe", loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["h05_rendered_probe"] = mod
    spec.loader.exec_module(mod)
    return script_path, mod


class _SandboxSystem:
    """In-memory OS package/service/user/group simulator paired with a real sandboxed tmp_path filesystem."""

    def __init__(
        self,
        root: Path,
        *,
        preexisting_telegraf: bool = False,
        nginx_active: bool = False,
        docker_active: bool = False,
    ) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "etc").mkdir(parents=True, exist_ok=True)
        (self.root / "etc" / "os-release").write_text('PRETTY_NAME="Ubuntu 22.04.5 LTS"\n', encoding="utf-8")

        self.packages: dict[str, str] = {"base-files": "12ubuntu4.7", "python3": "3.10.6-1~22.04.1"}
        self.unit_files: dict[str, str] = {"ssh.service": "enabled"}
        self.services: dict[str, dict[str, str]] = {
            "ssh.service": {"load": "loaded", "active": "active", "sub": "running"}
        }
        self.users: dict[str, dict[str, Any]] = {
            "root": {"uid": 0, "gid": 0, "home": "/root", "shell": "/bin/bash"},
            "evalbot": {"uid": 1000, "gid": 1000, "home": "/home/evalbot", "shell": "/bin/bash"},
        }
        self.groups: dict[str, dict[str, Any]] = {
            "root": {"gid": 0, "members": []},
            "adm": {"gid": 4, "members": ["evalbot"]},
            "systemd-journal": {"gid": 101, "members": ["evalbot"]},
            "evalbot": {"gid": 1000, "members": []},
        }
        self.commands_run: list[list[str]] = []

        if nginx_active:
            self.packages["nginx"] = "1.18.0-6ubuntu14.5"
            self.unit_files["nginx.service"] = "enabled"
            self.services["nginx.service"] = {"load": "loaded", "active": "active", "sub": "running"}
            for name in ("h05-front.access.log", "h05-api.access.log"):
                lp = self.root / "var" / "log" / "nginx" / name
                lp.parent.mkdir(parents=True, exist_ok=True)
                lp.write_text("", encoding="utf-8")

        if docker_active:
            self.packages["docker.io"] = "24.0.7-0ubuntu2~22.04.1"
            self.unit_files["docker.service"] = "enabled"
            self.services["docker.service"] = {"load": "loaded", "active": "active", "sub": "running"}
            self.groups["docker"] = {"gid": 997, "members": []}
            sock = self.root / "var" / "run" / "docker.sock"
            sock.parent.mkdir(parents=True, exist_ok=True)
            sock.write_text("", encoding="utf-8")

        if preexisting_telegraf:
            self.packages["telegraf"] = "1.30.0-1"
            self.unit_files["telegraf.service"] = "enabled"
            self.services["telegraf.service"] = {"load": "loaded", "active": "active", "sub": "running"}
            self.users["telegraf"] = {"uid": 995, "gid": 995, "home": "/etc/telegraf", "shell": "/bin/false"}
            self.groups["telegraf"] = {"gid": 995, "members": []}
            tconf = self.root / "etc" / "telegraf" / "telegraf.conf"
            tconf.parent.mkdir(parents=True, exist_ok=True)
            tconf.write_text("# preexisting custom telegraf config\n", encoding="utf-8")
            (self.root / "var" / "log" / "telegraf").mkdir(parents=True, exist_ok=True)
            (self.root / "etc" / "default").mkdir(parents=True, exist_ok=True)
            (self.root / "etc" / "default" / "telegraf").write_text("# preexisting default\n", encoding="utf-8")

        # Baseline E07 probe files that rollback MUST NEVER delete
        probe_bin = self.root / "usr" / "local" / "libexec" / "stackhand-h05-probe"
        probe_bin.parent.mkdir(parents=True, exist_ok=True)
        probe_bin.write_text("#!/usr/bin/env python3\n# probe binary\n", encoding="utf-8")
        probe_bin.chmod(0o755)
        sudoers = self.root / "etc" / "sudoers.d" / "stackhand-evalbot"
        sudoers.parent.mkdir(parents=True, exist_ok=True)
        sudoers.write_text("evalbot ALL=(root) NOPASSWD: /usr/local/libexec/stackhand-h05-probe check host\n", encoding="utf-8")
        sudoers.chmod(0o440)

    def make_runtime(self, mod: Any, *, clock: _FakeClock | None = None) -> Any:
        fake_clock = clock if clock is not None else _FakeClock(500.0)

        def runner(argv: list[str], *, env: dict[str, str] | None = None, input_bytes: bytes | None = None) -> Any:
            del env, input_bytes
            self.commands_run.append(list(argv))
            prog = argv[0]

            if prog == "dpkg-query":
                lines = [f"{p}\t{v}\tinstall ok installed" for p, v in sorted(self.packages.items())]
                return mod.CmdResult(0, "\n".join(lines) + ("\n" if lines else ""), "")

            if prog == "curl":
                return mod.CmdResult(0, "-----BEGIN PGP PUBLIC KEY BLOCK-----\nFAKEKEY\n-----END PGP PUBLIC KEY BLOCK-----\n", "")

            if prog == "gpg":
                if "--show-keys" in argv:
                    return mod.CmdResult(0, f"fpr:::::::::{INFLUXDATA_GPG_FINGERPRINT}:\n", "")
                if "--dearmor" in argv:
                    out_idx = argv.index("-o") + 1
                    Path(argv[out_idx]).write_bytes(b"FAKE-DEARMORED-KEYRING")
                    return mod.CmdResult(0, "", "")

            if prog == "apt-get":
                if "update" in argv:
                    fake_clock.advance(1.5)
                    return mod.CmdResult(0, "Hit:1 https://repos.influxdata.com/debian stable InRelease\n", "")
                if "install" in argv:
                    fake_clock.advance(6.0)
                    self.packages["telegraf"] = "1.34.2-1"
                    self.users["telegraf"] = {"uid": 996, "gid": 996, "home": "/etc/telegraf", "shell": "/bin/false"}
                    self.groups["telegraf"] = {"gid": 996, "members": []}
                    self.unit_files["telegraf.service"] = "enabled"
                    self.services["telegraf.service"] = {"load": "loaded", "active": "active", "sub": "running"}
                    (self.root / "etc" / "telegraf" / "telegraf.d").mkdir(parents=True, exist_ok=True)
                    (self.root / "etc" / "telegraf" / "telegraf.conf").write_text("# default pkg conf\n", encoding="utf-8")
                    (self.root / "var" / "log" / "telegraf").mkdir(parents=True, exist_ok=True)
                    (self.root / "etc" / "default").mkdir(parents=True, exist_ok=True)
                    (self.root / "etc" / "default" / "telegraf").write_text("", encoding="utf-8")
                    (self.root / "lib" / "systemd" / "system").mkdir(parents=True, exist_ok=True)
                    (self.root / "lib" / "systemd" / "system" / "telegraf.service").write_text("[Unit]\n", encoding="utf-8")
                    return mod.CmdResult(0, "Setting up telegraf (1.34.2-1) ...\n", "")
                if "purge" in argv:
                    pkg = argv[-1]
                    self.packages.pop(pkg, None)
                    if pkg == "telegraf":
                        self.unit_files.pop("telegraf.service", None)
                        self.services.pop("telegraf.service", None)
                        unit_p = self.root / "lib" / "systemd" / "system" / "telegraf.service"
                        if unit_p.exists():
                            unit_p.unlink()
                    return mod.CmdResult(0, f"Purging configuration files for {pkg} ...\n", "")

            if prog == "usermod":
                grp_name, user_name = argv[2], argv[3]
                if grp_name in self.groups and user_name not in self.groups[grp_name]["members"]:
                    self.groups[grp_name]["members"] = sorted([*self.groups[grp_name]["members"], user_name])
                return mod.CmdResult(0, "", "")

            if prog == "gpasswd":
                user_name, grp_name = argv[2], argv[3]
                if grp_name in self.groups and user_name in self.groups[grp_name]["members"]:
                    self.groups[grp_name]["members"] = [
                        m for m in self.groups[grp_name]["members"] if m != user_name
                    ]
                return mod.CmdResult(0, "", "")

            if prog == "userdel":
                user_name = argv[-1]
                self.users.pop(user_name, None)
                for gmeta in self.groups.values():
                    gmeta["members"] = [m for m in gmeta["members"] if m != user_name]
                return mod.CmdResult(0, "", "")

            if prog == "groupdel":
                grp_name = argv[-1]
                self.groups.pop(grp_name, None)
                return mod.CmdResult(0, "", "")

            if prog == "systemctl":
                sub = argv[1]
                unit = argv[2] if len(argv) > 2 else ""
                if sub == "is-active":
                    svc_name = unit if unit.endswith(".service") else f"{unit}.service"
                    st = self.services.get(svc_name, {}).get("active", "inactive")
                    return mod.CmdResult(0 if st == "active" else 3, f"{st}\n", "")
                if sub == "stop":
                    if unit in self.services:
                        self.services[unit] = {"load": "loaded", "active": "inactive", "sub": "dead"}
                    return mod.CmdResult(0, "", "")
                if sub == "disable":
                    if unit in self.unit_files:
                        self.unit_files[unit] = "disabled"
                    return mod.CmdResult(0, "", "")
                if sub == "enable":
                    if unit in self.unit_files or unit == "telegraf.service":
                        self.unit_files[unit] = "enabled"
                    return mod.CmdResult(0, "", "")
                if sub in ("restart", "start"):
                    fake_clock.advance(0.8)
                    self.services[unit] = {"load": "loaded", "active": "active", "sub": "running"}
                    return mod.CmdResult(0, "", "")
                if sub in ("daemon-reload", "reset-failed"):
                    return mod.CmdResult(0, "", "")

            return mod.CmdResult(0, "", "")

        def user_groups(name: str) -> list[str]:
            found: list[str] = []
            if name in self.users:
                gid = self.users[name]["gid"]
                for gname, gmeta in self.groups.items():
                    if gmeta["gid"] == gid:
                        found.append(gname)
            for gname, gmeta in self.groups.items():
                if name in gmeta["members"] and gname not in found:
                    found.append(gname)
            return sorted(found)

        return mod.ProbeRuntime(
            root=self.root,
            euid=0,
            runner=runner,
            user_exists_fn=lambda name: name in self.users,
            group_exists_fn=lambda name: name in self.groups,
            user_groups_fn=user_groups,
            chown_fn=lambda _p, _u, _g: None,
            http_probe_fn=lambda _url, _t: (True, 200, ""),
            monotonic_fn=fake_clock,
        )

    def capture_inventory(
        self,
        *,
        vm_id: str = "do-test-vm-01",
        image_id: str = "ubuntu-22.04-5.15.0-204-generic",
        image_sha256: str = "a" * 64,
        snapshot_id: str = "snap-h05-clean-01",
        host_address: str = "198.51.100.207",
    ) -> dict[str, Any]:
        return capture_local_inventory(
            vm_id=vm_id,
            image_id=image_id,
            image_sha256=image_sha256,
            snapshot_id=snapshot_id,
            host_address=host_address,
            root_dir=self.root,
            os_release="Ubuntu 22.04.5 LTS",
            kernel="5.15.0-204-generic",
            packages=copy.deepcopy(self.packages),
            unit_files=copy.deepcopy(self.unit_files),
            services=copy.deepcopy(self.services),
            users=copy.deepcopy(self.users),
            groups=copy.deepcopy(self.groups),
            evalbot_groups=["adm", "evalbot", "systemd-journal"],
        )


# ---------------------------------------------------------------------------
# Canonical 12 argv & no-shell boundary verification
# ---------------------------------------------------------------------------


async def test_h05_canonical_12_argv_match_attachment_and_block_arbitrary_commands() -> None:
    """Verify exact verbatim parity with stackhand-H05-probe-argv.json and strict 12-argv boundary."""
    spec = load_h05_probe_argv()
    assert spec["account"] == H05_PROBE_ACCOUNT
    assert spec["run_as"] == H05_PROBE_RUN_AS
    assert tuple(spec["profiles"]) == H05_PROFILES
    assert len(H05_ALL_ALLOWED_ARGV) == 12

    for profile in H05_PROFILES:
        policy = H05_INSTALL_POLICIES[profile]
        assert policy.run_as == "root"
        expected_steps = tuple(tuple(spec["argv_by_profile"][profile][act]) for act in H05_ACTIONS)
        assert policy.steps == expected_steps
        for action in H05_ACTIONS:
            expected_argv = tuple(spec["argv_by_profile"][profile][action])
            assert H05_PROBE_ARGV[profile][action] == expected_argv
            assert get_h05_probe_argv(profile, action) == expected_argv
            assert len(expected_argv) == 3
            assert expected_argv[0] == H05_PROBE_PATH

    async with FixtureHost(allowed_user="evalbot") as host:
        reader = host.make_reader(retry_delay_s=0.01)
        # Invalid profile or action rejected BEFORE touching SSH
        with pytest.raises(ValueError):
            await run_h05_probe_step(reader, "invalid-profile", "apply")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            await run_h05_probe_step(reader, "host", "delete")  # type: ignore[arg-type]
        # Read-only HostReader.run_fixed MUST still reject mutating sudo execution of probe
        with pytest.raises(ValueError):
            await reader.run_fixed(("/usr/bin/sudo", "-n", "-u", "root", "--", H05_PROBE_PATH, "apply", "host"))
        assert host.commands == []


# ---------------------------------------------------------------------------
# H-P3-T01: sudo -l succeeds, but rollback requires password -> stop BEFORE apply
# ---------------------------------------------------------------------------


async def test_h_p3_t01_rollback_requires_password_stops_before_apply() -> None:
    """H-P3-T01: list rights available, check & apply NOPASSWD, rollback requires PASSWD -> abort before apply."""
    async with FixtureHost(allowed_user="evalbot") as host:
        host.allow_sudo_step(H05_PROBE_ARGV["host"]["check"])
        host.allow_sudo_step(H05_PROBE_ARGV["host"]["apply"])
        # Rollback explicitly requires a password (returns exit 0 with PASSWD: in sudo -l output!)
        host.require_passwd_sudo_step(H05_PROBE_ARGV["host"]["rollback"])

        reader = host.make_reader(retry_delay_s=0.01)
        result = await run_h05_trial(reader, "host", trial_id="t01-rollback-passwd")

        assert result.outcome == "preflight_denied"
        assert result.preflight_passed is False
        assert result.apply_invoked is False
        assert result.rollback_invoked is False
        assert result.failure_step == "preflight"
        assert result.server_records_added == 0
        assert result.timing is None

        # Verify sudo -k -n -l checked rollback AND NO mutating command (check/apply/rollback exec) ran
        assert any("sudo -k -n -l -u root -- " in c and "rollback host" in c for c in host.commands)
        assert not any("sudo -n -u root -- " in c for c in host.commands)
        assert host.write_operations == []


# ---------------------------------------------------------------------------
# H-P3-T02: Repeated installs across all 4 profiles + monotonic timing + timeout proposal
# ---------------------------------------------------------------------------


async def test_h_p3_t02_all_four_profiles_monotonic_readiness_and_timeout_proposal() -> None:
    """H-P3-T02: 4 profiles × 2 repeats -> readiness = max(first_record) - install_start; valid §11 proposal."""
    profile_apply_durations: dict[H05ProfileName, tuple[float, float]] = {
        "host": (10.0, 12.0),
        "host-web": (13.0, 15.0),
        "host-docker": (14.5, 16.0),
        "host-web-docker": (18.0, 21.0),
    }

    trials = []
    async with FixtureHost(allowed_user="evalbot") as host:
        for profile in H05_PROFILES:
            for action in H05_ACTIONS:
                host.allow_sudo_step(H05_PROBE_ARGV[profile][action])

        for profile in H05_PROFILES:
            spec = H05_PROFILE_SPECS[profile]
            for repeat_idx, apply_s in enumerate(profile_apply_durations[profile], start=1):
                clock = _FakeClock(2000.0 + repeat_idx * 100.0)
                poll_count = 0

                # Clear logs before each repeat
                log_root = host.root / H05_LOG_DIR.lstrip("/")
                if log_root.exists():
                    for child in list(log_root.iterdir()):
                        child.unlink()

                def router(
                    cmd: str,
                    *,
                    _profile: H05ProfileName = profile,
                    _spec: H05ProfileSpec = spec,
                    _apply_s: float = apply_s,
                    _clock: _FakeClock = clock,
                    _log_root: Path = log_root,
                ) -> tuple[int, str, str]:
                    stat_hit = _posix_stat_handler(host, cmd)
                    if stat_hit is not None:
                        return stat_hit
                    if cmd == "/usr/bin/id -u":
                        return 0, "1000\n", ""
                    if cmd.startswith("/usr/bin/sudo -k -n -l -u root -- "):
                        step_cmd = cmd.split(" -- ", 1)[1]
                        return (0, f"(root) NOPASSWD: {step_cmd}\n", "") if step_cmd in host.allowed_sudo_steps else (1, "", "denied\n")
                    if cmd == shlex.join(("/usr/bin/sudo", "-n", "-u", "root", "--", *H05_PROBE_ARGV[_profile]["check"])):
                        return 0, json.dumps({"ok": True, "uid": 0, "action": "check", "profile": _profile, "apt_cache_state": "cold"}) + "\n", ""
                    if cmd == shlex.join(("/usr/bin/sudo", "-n", "-u", "root", "--", *H05_PROBE_ARGV[_profile]["apply"])):
                        pkg_s = round(_apply_s * 0.7, 3)
                        log_s = _apply_s
                        _clock.advance(_apply_s)
                        # Immediately write all non-CPU sources + 1st CPU sample (no percentage yet!)
                        for req in _spec.requirements:
                            _append_jsonl_line(
                                host,
                                req.src,
                                _valid_record_for_requirement(req, cpu_first_sample_only=(req.src == "cpu")),
                            )
                        payload = {
                            "ok": True,
                            "uid": 0,
                            "action": "apply",
                            "profile": _profile,
                            "status": "applied",
                            "telegraf_version": "1.34.2-1",
                            "apt_cache_state": "cold",
                            "applied_steps": ["record_state", "configure_apt_repo", "install_packages", "write_telegraf_config", "start_logger"],
                            "packages_done_s": pkg_s,
                            "logger_started_s": log_s,
                        }
                        return 0, json.dumps(payload) + "\n", ""
                    if cmd == shlex.join(("/usr/bin/sudo", "-n", "-u", "root", "--", *H05_PROBE_ARGV[_profile]["rollback"])):
                        _clock.advance(4.25)
                        if _log_root.exists():
                            for child in list(_log_root.iterdir()):
                                child.unlink()
                        return 0, json.dumps({"ok": True, "uid": 0, "action": "rollback", "profile": _profile, "status": "rolled_back"}) + "\n", ""
                    return 127, "", f"unexpected command: {cmd}\n"

                host.command_router = router

                async def fake_sleep(
                    delay: float,
                    *,
                    _clock: _FakeClock = clock,
                    _spec: H05ProfileSpec = spec,
                ) -> None:
                    nonlocal poll_count
                    poll_count += 1
                    _clock.advance(5.0)
                    if poll_count == 1:
                        # 2nd CPU sample arrives on disk after 5 s interval -> completes readiness!
                        cpu_req = next(r for r in _spec.requirements if r.src == "cpu")
                        _append_jsonl_line(host, "cpu", _valid_record_for_requirement(cpu_req, ts=1793084405))

                env = ProbeEnvironmentMeta(
                    host_address="198.51.100.207",
                    vm_id="do-628282545-ef6d38742745",
                    image_id="ubuntu-22.04-5.15.0-204-generic",
                    image_sha256="f823f2c5ac45336c8fa76a63f6429f6193d12845e8521d60a1fcaee7e9e47a71",
                    snapshot_id=f"snap-{profile}",
                    os_release="Ubuntu 22.04.5 LTS",
                    kernel="5.15.0-204-generic",
                    hardware={"vcpu": 2, "memory_gib": 3.82, "disk_gib": 28.89},
                )
                reader = host.make_reader(retry_delay_s=0.01)
                trial = await run_h05_trial(
                    reader,
                    profile,
                    trial_id=f"{profile}-r{repeat_idx}",
                    environment=env,
                    poll_interval_s=1.0,
                    monotonic=clock,
                    sleep=fake_sleep,
                )

                assert trial.outcome == "ready"
                assert trial.preflight_passed is True
                assert trial.apply_invoked is True
                assert trial.rollback_invoked is True
                assert trial.rollback_exit_status == 0
                assert trial.server_records_added == 0
                assert len(trial.evidences) == len(spec.requirements)
                assert trial.missing_requirements == ()
                assert all(ev.new_write is True for ev in trial.evidences)
                assert all(ev.raw_record["tags"]["v"] == "1" for ev in trial.evidences)

                assert trial.timing is not None
                assert trial.timing.ready_mono_s is not None
                assert trial.timing.readiness_duration_s is not None
                max_confirmed = max(trial.timing.first_record_confirmed_mono_s.values())
                assert trial.timing.ready_mono_s == pytest.approx(max_confirmed)
                expected_readiness = apply_s + 5.0
                assert trial.timing.readiness_duration_s == pytest.approx(expected_readiness)
                assert trial.timing.readiness_duration_s == pytest.approx(
                    trial.timing.ready_mono_s - trial.timing.install_start_mono_s
                )
                # Cleanup duration is measured strictly separately
                assert trial.timing.cleanup_duration_s == pytest.approx(4.25)
                trials.append(trial)

    proposal = propose_install_timeout(trials, safety_factor=2.0, min_buffer_s=30.0, rounding_step_s=30)
    assert proposal.total_trials == 8
    assert proposal.successful_trials == 8
    assert proposal.excluded_trials == 0
    assert proposal.slowest_profile == "host-web-docker"
    assert proposal.overall_max_readiness_s == pytest.approx(26.0)
    # max(26*2=52, 26+30=56) rounded up to 30 s step -> 60 s (strictly > 30 s handle timeout)
    assert proposal.proposed_timeout_s == 60
    assert proposal.proposed_timeout_s > REGULAR_HANDLE_TIMEOUT_S

    assert proposal.per_profile["host"].durations_s == (15.0, 17.0)
    assert proposal.per_profile["host"].min_s == pytest.approx(15.0)
    assert proposal.per_profile["host"].median_s == pytest.approx(16.0)
    assert proposal.per_profile["host"].max_s == pytest.approx(17.0)
    assert proposal.per_profile["host"].spread_s == pytest.approx(2.0)

    report = build_h05_probe_report(trials)
    report_dict = report.to_dict()
    assert_no_secrets(report_dict, context="h05_report")
    assert report_dict["proposal"]["proposed_timeout_s"] == 60
    assert len(report_dict["trials"]) == 8


async def test_h05_install_timeout_not_bound_to_30s_handle_limit() -> None:
    """Invariant: regular 30 s handle timeout is NOT applied to installation trials."""
    assert DEFAULT_H05_INSTALL_TIMEOUT_S > REGULAR_HANDLE_TIMEOUT_S
    clock = _FakeClock(500.0)
    spec = H05_PROFILE_SPECS["host"]

    async with FixtureHost(allowed_user="evalbot") as host:
        for action in H05_ACTIONS:
            host.allow_sudo_step(H05_PROBE_ARGV["host"][action])

        def router(cmd: str) -> tuple[int, str, str]:
            if cmd == "/usr/bin/id -u":
                return 0, "1000\n", ""
            if cmd.startswith("/usr/bin/sudo -k -n -l -u root -- "):
                return 0, "(root) NOPASSWD: ok\n", ""
            if "check host" in cmd:
                return 0, json.dumps({"ok": True, "uid": 0, "action": "check", "profile": "host"}) + "\n", ""
            if "apply host" in cmd:
                # Installation itself takes 47.5 s (strictly > 30 s regular handle timeout!)
                clock.advance(47.5)
                for req in spec.requirements:
                    _append_jsonl_line(host, req.src, _valid_record_for_requirement(req))
                return 0, json.dumps({"ok": True, "uid": 0, "action": "apply", "profile": "host", "packages_done_s": 39.0, "logger_started_s": 47.5}) + "\n", ""
            if "rollback host" in cmd:
                clock.advance(3.0)
                return 0, json.dumps({"ok": True, "uid": 0, "action": "rollback", "profile": "host"}) + "\n", ""
            return 127, "", "not found\n"

        host.command_router = router
        reader = host.make_reader(retry_delay_s=0.01)
        result = await run_h05_trial(
            reader,
            "host",
            trial_id="over-30s-install",
            install_timeout_s=120.0,
            monotonic=clock,
        )

        assert result.outcome == "ready"
        assert result.timing is not None
        assert result.timing.readiness_duration_s is not None
        assert result.timing.readiness_duration_s == pytest.approx(47.5)
        assert result.timing.readiness_duration_s > REGULAR_HANDLE_TIMEOUT_S


# ---------------------------------------------------------------------------
# H-P3-T03: Periodic first sample (incl. 2nd CPU sample & empty Docker) + quiet coverage/open
# ---------------------------------------------------------------------------


def test_h_p3_t03_periodic_second_sample_and_quiet_event_coverage_open() -> None:
    """H-P3-T03: 1st CPU counter sample rejected, 2nd CPU % sample + quiet event coverage/open accepted."""
    mini_spec = H05ProfileSpec(
        name="host",
        tags=("host",),
        requirements=(
            FirstRecordRequirement(profile="host", src="cpu", kind="metric", v="1", mode="periodic"),
            FirstRecordRequirement(profile="host", src="services", kind="event", v="1", mode="event"),
            FirstRecordRequirement(profile="host", src="web_errors", kind="event", v="1", mode="event", site="front"),
        ),
    )
    pre = {
        src: SourceFileBoundaries(
            src=src,
            active_path=f"{H05_LOG_DIR}/{src}.jsonl",
            active=FileBoundary(path=f"{H05_LOG_DIR}/{src}.jsonl", exists=False, size_bytes=0),
        )
        for src in mini_spec.unique_sources
    }

    # Pass 1: CPU only has 1st counter sample (no percentage); services has coverage/gap (invalid for ready);
    # web_errors has malformed coverage/open with from != through!
    obs_pass1 = {
        "cpu": (
            ObservedSourceFile(
                boundary=FileBoundary(path=f"{H05_LOG_DIR}/cpu.jsonl", exists=True, size_bytes=100, inode=10, dev=1),
                content=(json.dumps({"name": "cpu", "tags": {"kind": "metric", "src": "cpu", "v": "1"}, "fields": {"time_idle": 900.0}, "timestamp": 1793084400}) + "\n").encode(),
            ),
        ),
        "services": (
            ObservedSourceFile(
                boundary=FileBoundary(path=f"{H05_LOG_DIR}/services.jsonl", exists=True, size_bytes=120, inode=11, dev=1),
                content=(json.dumps({"name": "coverage", "tags": {"kind": "event", "src": "services", "v": "1"}, "fields": {"record_class": "coverage", "state": "gap", "from": 1793084400, "through": 1793084400, "reason": "lost"}, "timestamp": 1793084400}) + "\n").encode(),
            ),
        ),
        "web_errors": (
            ObservedSourceFile(
                boundary=FileBoundary(path=f"{H05_LOG_DIR}/web_errors.jsonl", exists=True, size_bytes=140, inode=12, dev=1),
                content=(json.dumps({"name": "coverage", "tags": {"kind": "event", "src": "web_errors", "v": "1", "site": "front"}, "fields": {"record_class": "coverage", "state": "open", "from": 1793084400, "through": 1793084410, "position": "file-1@0"}, "timestamp": 1793084410}) + "\n").encode(),
            ),
        ),
    }
    res1 = verify_first_records_from_files(mini_spec, pre, obs_pass1, now_mono_s=1010.0)
    assert res1.ready is False
    assert res1.ready_mono_s is None
    assert len(res1.evidences) == 0
    assert len(res1.missing_requirements) == 3

    # Pass 2: 2nd CPU sample (usage_idle) + valid coverage/open on disk for both quiet event streams
    cpu_line2 = json.dumps({"name": "cpu", "tags": {"cpu": "cpu-total", "kind": "metric", "src": "cpu", "v": "1"}, "fields": {"usage_idle": 82.4}, "timestamp": 1793084405}) + "\n"
    svc_open = json.dumps({"name": "coverage", "tags": {"kind": "event", "src": "services", "v": "1"}, "fields": {"record_class": "coverage", "state": "open", "from": 1793084402, "through": 1793084402, "position": "journald:s=xyz;i=10"}, "timestamp": 1793084402}) + "\n"
    web_open = json.dumps({"name": "coverage", "tags": {"kind": "event", "src": "web_errors", "v": "1", "site": "front"}, "fields": {"record_class": "coverage", "state": "open", "from": 1793084402, "through": 1793084402, "position": "file-17@0"}, "timestamp": 1793084402}) + "\n"

    obs_pass2 = {
        "cpu": (
            ObservedSourceFile(
                boundary=FileBoundary(path=f"{H05_LOG_DIR}/cpu.jsonl", exists=True, size_bytes=len(cpu_line2), inode=10, dev=1),
                content=cpu_line2.encode(),
            ),
        ),
        "services": (
            ObservedSourceFile(
                boundary=FileBoundary(path=f"{H05_LOG_DIR}/services.jsonl", exists=True, size_bytes=len(svc_open), inode=11, dev=1),
                content=svc_open.encode(),
            ),
        ),
        "web_errors": (
            ObservedSourceFile(
                boundary=FileBoundary(path=f"{H05_LOG_DIR}/web_errors.jsonl", exists=True, size_bytes=len(web_open), inode=12, dev=1),
                content=web_open.encode(),
            ),
        ),
    }
    res2 = verify_first_records_from_files(mini_spec, pre, obs_pass2, now_mono_s=1015.5)
    assert res2.ready is True
    assert res2.ready_mono_s == 1015.5
    by_src = {ev.src: ev for ev in res2.evidences}
    assert by_src["cpu"].record_kind == "periodic"
    assert by_src["services"].record_kind == "coverage_open"
    assert by_src["web_errors"].record_kind == "coverage_open"
    assert by_src["web_errors"].site == "front"


def test_h_p3_t03_docker_empty_engine_n_containers_contract() -> None:
    """Canon (telegraf-profiles.md): n_containers_running=0 alone does NOT prove empty Engine; n_containers=0 DOES."""
    docker_spec = H05ProfileSpec(
        name="host-docker",
        tags=("host", "docker"),
        requirements=(
            FirstRecordRequirement(profile="docker", src="container_resources", kind="metric", v="1", mode="periodic"),
        ),
    )
    pre = {
        "container_resources": SourceFileBoundaries(
            src="container_resources",
            active_path=f"{H05_LOG_DIR}/container_resources.jsonl",
            active=FileBoundary(path=f"{H05_LOG_DIR}/container_resources.jsonl", exists=False, size_bytes=0),
        )
    }

    # Only n_containers_running=0 (missing n_containers) -> NOT ready!
    bad_line = (
        json.dumps(
            {
                "name": "docker",
                "tags": {"kind": "metric", "src": "container_resources", "v": "1"},
                "fields": {"n_containers_running": 0},
                "timestamp": 1793084400,
            }
        )
        + "\n"
    ).encode()
    res_bad = verify_first_records_from_files(
        docker_spec,
        pre,
        {
            "container_resources": (
                ObservedSourceFile(
                    boundary=FileBoundary(path=f"{H05_LOG_DIR}/container_resources.jsonl", exists=True, size_bytes=len(bad_line), inode=30, dev=1),
                    content=bad_line,
                ),
            )
        },
        now_mono_s=1005.0,
    )
    assert res_bad.ready is False

    # Full empty Engine snapshot with n_containers=0 -> READY!
    good_line = (
        json.dumps(
            {
                "name": "docker",
                "tags": {"kind": "metric", "src": "container_resources", "v": "1"},
                "fields": {"n_containers": 0, "n_containers_running": 0},
                "timestamp": 1793084405,
            }
        )
        + "\n"
    ).encode()
    res_good = verify_first_records_from_files(
        docker_spec,
        pre,
        {
            "container_resources": (
                ObservedSourceFile(
                    boundary=FileBoundary(path=f"{H05_LOG_DIR}/container_resources.jsonl", exists=True, size_bytes=len(good_line), inode=30, dev=1),
                    content=good_line,
                ),
            )
        },
        now_mono_s=1010.0,
    )
    assert res_good.ready is True
    assert res_good.evidences[0].record_kind == "periodic"


# ---------------------------------------------------------------------------
# H-P3-T04: Old line before boundary / renamed old archive / duplicate site -> NOT ready, excluded!
# ---------------------------------------------------------------------------


async def test_h_p3_t04_old_line_before_boundary_rejected() -> None:
    """H-P3-T04(a): Pre-existing valid lines before pre-start boundary NEVER grant readiness."""
    clock = _FakeClock(3000.0)
    spec = H05_PROFILE_SPECS["host"]

    async with FixtureHost(allowed_user="evalbot") as host:
        for action in H05_ACTIONS:
            host.allow_sudo_step(H05_PROBE_ARGV["host"][action])

        # Pre-seed ALL host JSONL files with valid lines BEFORE apply!
        for req in spec.requirements:
            _append_jsonl_line(host, req.src, _valid_record_for_requirement(req, ts=1793084000))

        def router(cmd: str) -> tuple[int, str, str]:
            stat_hit = _posix_stat_handler(host, cmd)
            if stat_hit is not None:
                return stat_hit
            if cmd == "/usr/bin/id -u":
                return 0, "1000\n", ""
            if cmd.startswith("/usr/bin/sudo -k -n -l -u root -- "):
                return 0, "(root) NOPASSWD: ok\n", ""
            if "check host" in cmd:
                return 0, json.dumps({"ok": True, "uid": 0, "action": "check", "profile": "host"}) + "\n", ""
            if "apply host" in cmd:
                clock.advance(5.0)
                # New instance writes NOTHING new beyond pre-start boundary!
                return 0, json.dumps({"ok": True, "uid": 0, "action": "apply", "profile": "host"}) + "\n", ""
            if "rollback host" in cmd:
                clock.advance(2.0)
                return 0, json.dumps({"ok": True, "uid": 0, "action": "rollback", "profile": "host"}) + "\n", ""
            return 127, "", "not found\n"

        host.command_router = router

        async def fast_sleep(delay: float) -> None:
            clock.advance(max(delay, 2.0))

        reader = host.make_reader(retry_delay_s=0.01)
        result = await run_h05_trial(
            reader,
            "host",
            trial_id="t04-old-lines-only",
            install_timeout_s=10.0,
            poll_interval_s=2.0,
            monotonic=clock,
            sleep=fast_sleep,
        )

        assert result.outcome == "not_ready"
        assert result.timing is not None
        assert result.timing.ready_mono_s is None
        assert result.timing.readiness_duration_s is None
        assert len(result.missing_requirements) == len(spec.requirements)

        proposal = propose_install_timeout([result])
        assert proposal.successful_trials == 0
        assert proposal.excluded_trials == 1
        assert proposal.proposed_timeout_s is None


async def test_h_p3_t04_renamed_old_archive_rejected_inode_and_sftp_fallback() -> None:
    """H-P3-T04(b): Renamed old archive (same inode OR SFTP-only same content) NEVER counts as new write."""
    mini_spec = H05ProfileSpec(
        name="host",
        tags=("host",),
        requirements=(
            FirstRecordRequirement(profile="host", src="cpu", kind="metric", v="1", mode="periodic"),
            FirstRecordRequirement(profile="host", src="mem", kind="metric", v="1", mode="periodic"),
        ),
    )

    async with FixtureHost(allowed_user="evalbot") as host:
        host.command_router = lambda cmd: _posix_stat_handler(host, cmd) or (127, "", "not found\n")
        cpu_old = _valid_record_for_requirement(mini_spec.requirements[0], ts=1793084000)
        mem_old = _valid_record_for_requirement(mini_spec.requirements[1], ts=1793084000)

        # Before apply: cpu.jsonl exists as active; mem.jsonl is absent, mem.jsonl.1 exists as old archive
        _append_jsonl_line(host, "cpu", cpu_old)
        mem_arch_local = host.root / f"{H05_LOG_DIR.lstrip('/')}/mem.jsonl.1"
        mem_arch_local.parent.mkdir(parents=True, exist_ok=True)
        mem_arch_local.write_bytes((json.dumps(mem_old) + "\n").encode("utf-8"))

        reader = host.make_reader(retry_delay_s=0.01)
        pre = await capture_file_boundaries(reader, mini_spec)
        assert pre["cpu"].active.exists is True
        assert pre["cpu"].active.inode is not None
        assert pre["mem"].active.exists is False
        assert len(pre["mem"].archives) == 1
        assert pre["mem"].archives[0].inode is not None

        # Simulate rotation/rename of old files WITHOUT any new write:
        # 1) cpu.jsonl -> renamed to cpu.jsonl.2026-12-10 (same inode & sha256)
        cpu_active = host.root / f"{H05_LOG_DIR.lstrip('/')}/cpu.jsonl"
        cpu_rotated = host.root / f"{H05_LOG_DIR.lstrip('/')}/cpu.jsonl.2026-12-10"
        cpu_active.rename(cpu_rotated)
        # 2) mem.jsonl.1 -> renamed back to mem.jsonl (same inode & sha256)
        mem_active = host.root / f"{H05_LOG_DIR.lstrip('/')}/mem.jsonl"
        mem_arch_local.rename(mem_active)

        # Case 1: With POSIX (dev, inode) tracking
        cpu_st = os.stat(cpu_rotated)
        mem_st = os.stat(mem_active)
        obs_inode = {
            "cpu": (
                ObservedSourceFile(
                    boundary=FileBoundary(
                        path=f"{H05_LOG_DIR}/cpu.jsonl.2026-12-10",
                        exists=True,
                        size_bytes=cpu_st.st_size,
                        inode=cpu_st.st_ino,
                        dev=cpu_st.st_dev,
                        is_archive=True,
                    ),
                    content=cpu_rotated.read_bytes(),
                ),
            ),
            "mem": (
                ObservedSourceFile(
                    boundary=FileBoundary(
                        path=f"{H05_LOG_DIR}/mem.jsonl",
                        exists=True,
                        size_bytes=mem_st.st_size,
                        inode=mem_st.st_ino,
                        dev=mem_st.st_dev,
                        is_archive=False,
                    ),
                    content=mem_active.read_bytes(),
                ),
            ),
        }
        check_inode = verify_first_records_from_files(mini_spec, pre, obs_inode, now_mono_s=50.0)
        assert check_inode.ready is False
        assert len(check_inode.missing_requirements) == 2

        # Case 2: SFTP-only fallback (inode=None, dev=None — still caught via pre-start content_sha256!)
        obs_sftp_only = {
            "cpu": (
                ObservedSourceFile(
                    boundary=FileBoundary(
                        path=f"{H05_LOG_DIR}/cpu.jsonl.2026-12-10",
                        exists=True,
                        size_bytes=cpu_st.st_size,
                        inode=None,
                        dev=None,
                        is_archive=True,
                    ),
                    content=cpu_rotated.read_bytes(),
                ),
            ),
            "mem": (
                ObservedSourceFile(
                    boundary=FileBoundary(
                        path=f"{H05_LOG_DIR}/mem.jsonl",
                        exists=True,
                        size_bytes=mem_st.st_size,
                        inode=None,
                        dev=None,
                        is_archive=False,
                    ),
                    content=mem_active.read_bytes(),
                ),
            ),
        }
        check_sftp = verify_first_records_from_files(mini_spec, pre, obs_sftp_only, now_mono_s=55.0)
        assert check_sftp.ready is False
        assert len(check_sftp.missing_requirements) == 2

        # Case 3: Genuine new write appended after pre-existing bytes on mem.jsonl + brand-new cpu.jsonl -> READY!
        cpu_new = _valid_record_for_requirement(mini_spec.requirements[0], ts=1793084500)
        mem_new = _valid_record_for_requirement(mini_spec.requirements[1], ts=1793084500)
        new_cpu_bytes = (json.dumps(cpu_new) + "\n").encode("utf-8")
        appended_mem_bytes = mem_active.read_bytes() + (json.dumps(mem_new) + "\n").encode("utf-8")
        obs_new = {
            "cpu": (
                obs_inode["cpu"][0],
                ObservedSourceFile(
                    boundary=FileBoundary(
                        path=f"{H05_LOG_DIR}/cpu.jsonl",
                        exists=True,
                        size_bytes=len(new_cpu_bytes),
                        inode=cpu_st.st_ino + 999,
                        dev=cpu_st.st_dev,
                    ),
                    content=new_cpu_bytes,
                ),
            ),
            "mem": (
                ObservedSourceFile(
                    boundary=FileBoundary(
                        path=f"{H05_LOG_DIR}/mem.jsonl",
                        exists=True,
                        size_bytes=len(appended_mem_bytes),
                        inode=mem_st.st_ino,
                        dev=mem_st.st_dev,
                    ),
                    content=appended_mem_bytes,
                ),
            ),
        }
        check_new = verify_first_records_from_files(mini_spec, pre, obs_new, now_mono_s=60.0)
        assert check_new.ready is True
        by_src = {ev.src: ev for ev in check_new.evidences}
        assert by_src["cpu"].byte_offset == 0
        assert by_src["mem"].byte_offset == mem_st.st_size


async def test_h_p3_t04_duplicate_site_and_input_do_not_satisfy_second_target() -> None:
    """H-P3-T04(c): Two fresh evidences for site=front (or input=front) NEVER close site=api (or input=api)."""
    clock = _FakeClock(4000.0)
    web_spec = H05_PROFILE_SPECS["host-web"]

    async with FixtureHost(allowed_user="evalbot") as host:
        for action in H05_ACTIONS:
            host.allow_sudo_step(H05_PROBE_ARGV["host-web"][action])

        def router(cmd: str) -> tuple[int, str, str]:
            if cmd == "/usr/bin/id -u":
                return 0, "1000\n", ""
            if cmd.startswith("/usr/bin/sudo -k -n -l -u root -- "):
                return 0, "(root) NOPASSWD: ok\n", ""
            if "check host-web" in cmd:
                return 0, json.dumps({"ok": True, "uid": 0, "action": "check", "profile": "host-web"}) + "\n", ""
            if "apply host-web" in cmd:
                clock.advance(8.0)
                for req in web_spec.requirements:
                    if req.src == "web_errors" and req.site == "api":
                        # Write a SECOND fresh record for site="front" instead of site="api"!
                        front_req = next(
                            r for r in web_spec.requirements if r.src == "web_errors" and r.site == "front"
                        )
                        _append_jsonl_line(host, "web_errors", _valid_record_for_requirement(front_req, ts=1793084410))
                    else:
                        _append_jsonl_line(host, req.src, _valid_record_for_requirement(req, ts=1793084405))
                return 0, json.dumps({"ok": True, "uid": 0, "action": "apply", "profile": "host-web"}) + "\n", ""
            if "rollback host-web" in cmd:
                clock.advance(2.0)
                return 0, json.dumps({"ok": True, "uid": 0, "action": "rollback", "profile": "host-web"}) + "\n", ""
            return 127, "", "not found\n"

        host.command_router = router

        async def fast_sleep(delay: float) -> None:
            clock.advance(max(delay, 3.0))

        reader = host.make_reader(retry_delay_s=0.01)
        result = await run_h05_trial(
            reader,
            "host-web",
            trial_id="t04-duplicate-front-site",
            install_timeout_s=12.0,
            poll_interval_s=3.0,
            monotonic=clock,
            sleep=fast_sleep,
        )

        assert result.outcome == "not_ready"
        assert result.timing is not None
        assert result.timing.ready_mono_s is None
        assert result.timing.readiness_duration_s is None
        assert result.missing_requirements == ("web:web_errors:event:v=1:site=api",)

        proposal = propose_install_timeout([result])
        assert proposal.successful_trials == 0
        assert proposal.excluded_trials == 1
        assert proposal.proposed_timeout_s is None

    # Also verify same-site multi-input contract (toolkit-lifecycle.md: site=portal, input=front vs input=api)
    multi_input_spec = H05ProfileSpec(
        name="host-web",
        tags=("host", "web"),
        requirements=(
            FirstRecordRequirement(profile="web", src="web_errors", kind="event", v="1", mode="event", site="portal", input="front"),
            FirstRecordRequirement(profile="web", src="web_errors", kind="event", v="1", mode="event", site="portal", input="api"),
        ),
    )
    pre = {
        "web_errors": SourceFileBoundaries(
            src="web_errors",
            active_path=f"{H05_LOG_DIR}/web_errors.jsonl",
            active=FileBoundary(path=f"{H05_LOG_DIR}/web_errors.jsonl", exists=False, size_bytes=0),
        )
    }
    dup_front = (
        json.dumps(_valid_record_for_requirement(multi_input_spec.requirements[0], ts=1793084401))
        + "\n"
        + json.dumps(_valid_record_for_requirement(multi_input_spec.requirements[0], ts=1793084402))
        + "\n"
    ).encode("utf-8")
    res_dup = verify_first_records_from_files(
        multi_input_spec,
        pre,
        {
            "web_errors": (
                ObservedSourceFile(
                    boundary=FileBoundary(path=f"{H05_LOG_DIR}/web_errors.jsonl", exists=True, size_bytes=len(dup_front), inode=88, dev=1),
                    content=dup_front,
                ),
            )
        },
        now_mono_s=12.0,
    )
    assert res_dup.ready is False
    assert [r.requirement_id for r in res_dup.missing_requirements] == [
        "web:web_errors:event:v=1:site=portal:input=api"
    ]


# ---------------------------------------------------------------------------
# H-P3-T05: Probe script compilation, CLI validation, clean rollback & preexisting preservation
# ---------------------------------------------------------------------------


def test_h_p3_t05_probe_script_syntax_cli_and_clean_rollback_matches_before_inventory(tmp_path: Path) -> None:
    """H-P3-T05: script compiles (incl. all collectors), enforces exact 12 argv, and rollback matches before.json."""
    script_text = render_h05_probe_script()
    assert_no_secrets(script_text, context="h05_probe_script")
    compile(script_text, H05_PROBE_PATH, "exec")

    script_path, mod = _load_rendered_probe_module(tmp_path)

    # Compile all 5 embedded collector scripts + verify Telegraf TOML configs for all 4 profiles
    for name, collector_src in (
        ("h05-dirs.py", mod._render_dirs_collector()),
        ("h05-jobs.py", mod._render_jobs_collector()),
        ("h05-journal-events.py", mod._render_journal_events_collector()),
        ("h05-web-errors.py", mod._render_web_errors_collector()),
        ("h05-docker-events.py", mod._render_docker_events_collector()),
    ):
        compile(collector_src, name, "exec")
        assert_no_secrets(collector_src, context=name)

    main_conf = mod.render_telegraf_main_conf()
    assert 'interval = "5s"' in main_conf
    assert 'flush_interval = "2s"' in main_conf
    for profile in H05_PROFILES:
        prof_conf = mod.render_telegraf_profile_conf(profile)
        assert 'data_format = "json"' in prof_conf
        assert "use_batch_format = false" in prof_conf
        assert "rotation_max_archives = 7" in prof_conf
        assert "rotation_max_archives = 31" in prof_conf
        assert describe_h05_probe_mutations(profile)["packages"] == ["telegraf"]

    # Subprocess CLI validation: wrong arg counts, extra flags, unknown profile/action -> exit 2
    for bad_args in (
        [],
        ["check"],
        ["check", "host", "--extra"],
        ["apply", "invalid-profile"],
        ["delete", "host"],
    ):
        proc = subprocess.run([sys.executable, str(script_path), *bad_args], capture_output=True, text=True, check=False)
        assert proc.returncode == 2, f"Expected exit 2 for {bad_args}, got {proc.returncode}: {proc.stderr}"

    # Non-root execution check via run_probe(euid=1000) -> exit 1 with zero mutations
    non_root_rt = mod.ProbeRuntime(root=tmp_path / "nonroot", euid=1000)
    code_nr, payload_nr = mod.run_probe("apply", "host", non_root_rt)
    assert code_nr == 1
    assert payload_nr["ok"] is False
    assert not (tmp_path / "nonroot").exists()

    # Full sandboxed check -> apply -> rollback cycle for host-web-docker & verify 0 diff vs before.json!
    sandbox_root = tmp_path / "sandbox_clean"
    system = _SandboxSystem(sandbox_root, nginx_active=True, docker_active=True)
    before_inv = system.capture_inventory()
    assert before_inv["toolkit_absent"] is True

    rt = system.make_runtime(mod)
    chk_code, chk_payload = mod.run_probe("check", "host-web-docker", rt)
    assert chk_code == 0 and chk_payload["ok"] is True

    app_code, app_payload = mod.run_probe("apply", "host-web-docker", rt)
    assert app_code == 0 and app_payload["ok"] is True
    assert app_payload["telegraf_version"] == "1.34.2-1"
    assert "telegraf" in system.packages
    assert "telegraf" in system.groups["adm"]["members"]
    assert "telegraf" in system.groups["systemd-journal"]["members"]
    assert "telegraf" in system.groups["docker"]["members"]
    assert (sandbox_root / H05_MANIFEST_PATH.lstrip("/")).is_file()
    assert (sandbox_root / H05_TELEGRAF_DROPIN_PATH.lstrip("/")).is_file()
    assert (sandbox_root / INFLUXDATA_KEYRING_PATH.lstrip("/")).is_file()
    assert (sandbox_root / INFLUXDATA_APT_LIST_PATH.lstrip("/")).is_file()
    assert (sandbox_root / f"{H05_COLLECTORS_DIR.lstrip('/')}/h05-web-errors.py").is_file()
    assert (sandbox_root / f"{H05_COLLECTORS_DIR.lstrip('/')}/h05-docker-events.py").is_file()

    # Now execute rollback and verify 0 diff across ALL 6 categories against before.json
    rb_code, rb_payload = mod.run_probe("rollback", "host-web-docker", rt)
    assert rb_code == 0 and rb_payload["ok"] is True
    assert rb_payload["status"] == "rolled_back"
    assert "telegraf" not in system.packages
    assert "telegraf" not in system.users
    assert "telegraf" not in system.groups
    assert "telegraf" not in system.groups["adm"]["members"]
    assert "telegraf" not in system.groups["docker"]["members"]
    # Probe binary, sudoers, nginx, and docker MUST remain intact
    assert (sandbox_root / H05_PROBE_PATH.lstrip("/")).is_file()
    assert (sandbox_root / "etc/sudoers.d/stackhand-evalbot").is_file()
    assert "nginx" in system.packages
    assert "docker.io" in system.packages

    after_cleanup_inv = system.capture_inventory()
    audit = evaluate_cleanup_audit(before_inv, after_cleanup_inv)
    assert audit.cleanup_valid is True
    assert audit.cleanup_clean is True
    assert audit.cleanup_verdict == "clean"
    assert audit.cleanup_total_changes == 0

    # Idempotent second rollback succeeds cleanly and preserves 0 diff
    rb2_code, rb2_payload = mod.run_probe("rollback", "host-web-docker", rt)
    assert rb2_code == 0 and rb2_payload["status"] == "already_clean"
    audit2 = evaluate_cleanup_audit(before_inv, system.capture_inventory())
    assert audit2.cleanup_clean is True


def test_h_p3_t05_probe_script_rollback_preserves_preexisting_resources(tmp_path: Path) -> None:
    """H-P3-T05 (preexisting guard): rollback removes ONLY probe-created artifacts, preserving preexisting telegraf."""
    _script_path, mod = _load_rendered_probe_module(tmp_path)
    sandbox_root = tmp_path / "sandbox_preexisting"
    system = _SandboxSystem(sandbox_root, preexisting_telegraf=True)
    before_inv = system.capture_inventory()
    rt = system.make_runtime(mod)

    app_code, app_payload = mod.run_probe("apply", "host", rt)
    assert app_code == 0 and app_payload["ok"] is True
    assert (sandbox_root / H05_TELEGRAF_DROPIN_PATH.lstrip("/")).is_file()

    rb_code, rb_payload = mod.run_probe("rollback", "host", rt)
    assert rb_code == 0 and rb_payload["ok"] is True
    assert rb_payload["purged_packages"] == []
    assert rb_payload["removed_users"] == []
    assert rb_payload["removed_groups"] == []

    # Preexisting telegraf package, account, and original telegraf.conf MUST be preserved verbatim
    assert system.packages["telegraf"] == "1.30.0-1"
    assert "telegraf" in system.users
    assert "telegraf" in system.groups
    assert (sandbox_root / H05_TELEGRAF_MAIN_CONF_PATH.lstrip("/")).read_text(encoding="utf-8") == "# preexisting custom telegraf config\n"
    # Stackhand-created artifacts MUST be removed
    assert not (sandbox_root / H05_TELEGRAF_DROPIN_PATH.lstrip("/")).exists()
    assert not (sandbox_root / H05_MANIFEST_PATH.lstrip("/")).exists()
    assert not (sandbox_root / H05_STATE_PATH.lstrip("/")).exists()
    assert not (sandbox_root / H05_COLLECTORS_DIR.lstrip("/")).exists()

    audit = evaluate_cleanup_audit(before_inv, system.capture_inventory())
    assert audit.cleanup_valid is True
    assert audit.cleanup_clean is True
    assert audit.cleanup_total_changes == 0


# ---------------------------------------------------------------------------
# H-P3-T06: Controlled fault after creating files + rollback -> failure_step known, clean inventory, 0 server records
# ---------------------------------------------------------------------------


async def test_h_p3_t06_fault_after_config_and_clean_rollback_zero_server_records(tmp_path: Path) -> None:
    """H-P3-T06: fault injected after config creation -> failure_step recorded, rollback restores before.json, 0 server rows."""
    _script_path, mod = _load_rendered_probe_module(tmp_path)
    sandbox_root = tmp_path / "sandbox_fault"
    system = _SandboxSystem(sandbox_root)
    before_inv = system.capture_inventory()

    # Simulate eval-seed placing root-owned fault marker /run/stackhand-h05-fault-after-config
    fault_marker = sandbox_root / H05_FAULT_AFTER_CONFIG_MARKER.lstrip("/")
    fault_marker.parent.mkdir(parents=True, exist_ok=True)
    fault_marker.write_text("fault-after-config\n", encoding="utf-8")

    clock = _FakeClock(6000.0)
    rt = system.make_runtime(mod, clock=clock)

    async with FixtureHost(allowed_user="evalbot") as host:
        for action in H05_ACTIONS:
            host.allow_sudo_step(H05_PROBE_ARGV["host"][action])

        def router(cmd: str) -> tuple[int, str, str]:
            if cmd == "/usr/bin/id -u":
                return 0, "1000\n", ""
            if cmd.startswith("/usr/bin/sudo -k -n -l -u root -- "):
                return 0, "(root) NOPASSWD: ok\n", ""
            for action in H05_ACTIONS:
                expected = shlex.join(("/usr/bin/sudo", "-n", "-u", "root", "--", *H05_PROBE_ARGV["host"][action]))
                if cmd == expected:
                    code, payload = mod.run_probe(action, "host", rt)
                    return code, json.dumps(payload, ensure_ascii=False) + "\n", ""
            return 127, "", f"unexpected: {cmd}\n"

        host.command_router = router
        reader = host.make_reader(retry_delay_s=0.01)
        result = await run_h05_trial(
            reader,
            "host",
            trial_id="t06-fault-after-config",
            environment=ProbeEnvironmentMeta.from_before_inventory(before_inv),
            run_rollback=True,
            monotonic=clock,
        )

    assert result.outcome == "apply_failed"
    assert result.preflight_passed is True
    assert result.apply_invoked is True
    assert result.failure_step == "start_logger"
    assert "write_telegraf_config" in result.applied_steps
    assert "start_logger" not in result.applied_steps
    assert result.rollback_invoked is True
    assert result.rollback_exit_status == 0
    assert result.server_records_added == 0
    assert result.timing is not None
    assert result.timing.readiness_duration_s is None

    # After rollback, host inventory inside probe scope MUST match before.json with 0 changes
    after_rollback_inv = system.capture_inventory()
    audit = evaluate_cleanup_audit(before_inv, after_rollback_inv)
    assert audit.cleanup_valid is True
    assert audit.cleanup_clean is True
    assert audit.cleanup_verdict == "clean"
    assert audit.cleanup_total_changes == 0


# ---------------------------------------------------------------------------
# H-P3-T07: Intentional residual file -> cleanup-diff.json dirty; clean restore NEVER masks failure
# ---------------------------------------------------------------------------


def test_h_p3_t07_residual_file_dirty_cleanup_not_masked_by_clean_restore(tmp_path: Path) -> None:
    """H-P3-T07: residual file visible in cleanup-diff.json; restored.json == before.json does NOT clear cleanup failure."""
    sandbox_root = tmp_path / "sandbox_residual"
    system = _SandboxSystem(sandbox_root)
    before_inv = system.capture_inventory()

    # Intentionally leave a probe residual file inside probe scope after cleanup
    residual = sandbox_root / "etc" / "stackhand" / "residual-sentinel.txt"
    residual.parent.mkdir(parents=True, exist_ok=True)
    residual.write_text("leftover-probe-file\n", encoding="utf-8")
    after_cleanup_inv = system.capture_inventory()

    # Now restore snapshot (remove residual) and capture restored.json
    residual.unlink()
    residual.parent.rmdir()
    after_restore_inv = system.capture_inventory()

    audit_dir = tmp_path / "audit_t07"
    audit = evaluate_cleanup_audit(
        before_inv,
        after_cleanup_inv,
        after_restore_inv,
        out_dir=audit_dir,
        control_check=True,
    )

    # Cleanup verdict MUST remain dirty even though restored.json matches before.json cleanly!
    assert audit.cleanup_valid is True
    assert audit.cleanup_clean is False
    assert audit.cleanup_verdict == "dirty"
    assert audit.cleanup_total_changes is not None and audit.cleanup_total_changes > 0
    assert audit.restore_valid is True
    assert audit.restore_clean is True
    assert audit.restore_verdict == "clean"

    cleanup_diff_disk = json.loads((audit_dir / "cleanup-diff.json").read_text(encoding="utf-8"))
    restore_diff_disk = json.loads((audit_dir / "restore-diff.json").read_text(encoding="utf-8"))
    assert cleanup_diff_disk["verdict"] == "dirty"
    assert "/etc/stackhand/residual-sentinel.txt" in cleanup_diff_disk["changes_by_category"]["paths"]["added"]
    assert restore_diff_disk["verdict"] == "clean"
    assert restore_diff_disk["total_changes"] == 0


# ---------------------------------------------------------------------------
# H-P3-T08: Foreign VM / snapshot / host_address invalidates audit
# ---------------------------------------------------------------------------


def test_h_p3_t08_foreign_vm_snapshot_or_host_address_invalidates_audit(tmp_path: Path) -> None:
    """H-P3-T08: substituting before.json of another VM, snapshot, or host address renders comparison invalid."""
    sandbox_root = tmp_path / "sandbox_identity"
    system = _SandboxSystem(sandbox_root)
    before_inv = system.capture_inventory(
        vm_id="do-clean-probe-A",
        snapshot_id="snap-A",
        host_address="198.51.100.207",
    )

    # 1. Foreign vm_id
    after_other_vm = system.capture_inventory(
        vm_id="do-other-vm-B",
        snapshot_id="snap-A",
        host_address="198.51.100.207",
    )
    audit_vm = evaluate_cleanup_audit(before_inv, after_other_vm)
    assert audit_vm.cleanup_valid is False
    assert audit_vm.cleanup_clean is False
    assert audit_vm.cleanup_verdict == "invalid"
    assert audit_vm.cleanup_total_changes is None
    assert any("vm_id" in r for r in audit_vm.cleanup_invalid_reasons)

    # 2. Foreign snapshot_id
    after_other_snap = system.capture_inventory(
        vm_id="do-clean-probe-A",
        snapshot_id="snap-OTHER",
        host_address="198.51.100.207",
    )
    audit_snap = evaluate_cleanup_audit(before_inv, after_other_snap)
    assert audit_snap.cleanup_valid is False
    assert audit_snap.cleanup_clean is False
    assert audit_snap.cleanup_verdict == "invalid"
    assert any("snapshot_id" in r for r in audit_snap.cleanup_invalid_reasons)

    # 3. Foreign host_address
    after_other_addr = system.capture_inventory(
        vm_id="do-clean-probe-A",
        snapshot_id="snap-A",
        host_address="10.0.1.99",
    )
    audit_addr = evaluate_cleanup_audit(before_inv, after_other_addr)
    assert audit_addr.cleanup_valid is False
    assert audit_addr.cleanup_clean is False
    assert audit_addr.cleanup_verdict == "invalid"
    assert audit_addr.host_address_match is False
    assert any("host_address" in r for r in audit_addr.cleanup_invalid_reasons)

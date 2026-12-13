"""H04 & H-P2-T01..T03 tests: AsyncSSH/SFTP transport, known_hosts, retries, preflight, and read-only guard."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import asyncssh
import pytest

from stackhand.handles.ssh import (
    Connection,
    HostReader,
    InstallPolicy,
    ProfileInstallPolicies,
    TransportFailure,
)

from ._ssh_fixture import FixtureHost, get_unused_localhost_port


def test_connection_validates_known_hosts_and_hides_private_key() -> None:
    key_bytes = asyncssh.generate_private_key("ssh-ed25519").export_private_key()
    key_str = key_bytes.decode("utf-8")

    # Accepts both bytes and str (for U-P1 TransportCredentials.get_ssh_key() integration)
    conn_bytes = Connection("127.0.0.1", "reader", key_bytes, "/tmp/known_hosts", 2222)
    conn_str = Connection("127.0.0.1", "reader", key_str, "/tmp/known_hosts", 2222)
    assert conn_bytes.private_key == key_bytes
    assert conn_str.private_key == key_bytes

    for conn in (conn_bytes, conn_str):
        assert "PRIVATE" not in repr(conn)
        assert "PRIVATE" not in str(conn)
        assert key_str[:24] not in repr(conn)
        assert key_str[:24] not in str(conn)

    # Disabling known_hosts is forbidden
    with pytest.raises(ValueError):
        Connection("127.0.0.1", "reader", key_bytes, "", 22)
    with pytest.raises(ValueError):
        Connection("127.0.0.1", "reader", key_bytes, "   ", 22)
    with pytest.raises(ValueError):
        Connection("", "reader", key_bytes, "/tmp/known_hosts", 22)
    with pytest.raises(ValueError):
        Connection("127.0.0.1", "", key_bytes, "/tmp/known_hosts", 22)
    with pytest.raises(ValueError):
        Connection("127.0.0.1", "reader", b"", "/tmp/known_hosts", 22)
    with pytest.raises(ValueError):
        Connection("127.0.0.1", "reader", key_bytes, "/tmp/known_hosts", 0)
    with pytest.raises(ValueError):
        Connection("127.0.0.1", "reader", key_bytes, "/tmp/known_hosts", True)  # type: ignore[arg-type]


async def test_h_p2_t01_closed_port_preflight_and_before_delegate_two_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-P2-T01: closed port on form preflight and before_delegate -> 2 real attempts, infra/unreachable."""
    async with FixtureHost() as host:
        closed_port = get_unused_localhost_port()
        conn = host.make_connection(port=closed_port)
        reader = HostReader(conn, retry_delay_s=0.02)
        policy = InstallPolicy((("/usr/local/libexec/stackhand-h05-probe", "apply", "host"),))

        real_connect = asyncssh.connect
        connect_calls: list[tuple[str, int]] = []

        async def spy_connect(target_host: str, *args: Any, **kwargs: Any) -> Any:
            connect_calls.append((target_host, int(kwargs.get("port", 22))))
            return await real_connect(target_host, *args, **kwargs)

        monkeypatch.setattr(asyncssh, "connect", spy_connect)

        # 1. Form preflight against closed port -> exactly 2 attempts, infra/unreachable
        with pytest.raises(TransportFailure) as preflight_exc:
            await reader.preflight(policy)
        assert preflight_exc.value.error.code == "infra"
        assert preflight_exc.value.error.subcode == "unreachable"
        assert len(connect_calls) == 2
        assert connect_calls == [("127.0.0.1", closed_port), ("127.0.0.1", closed_port)]

        # 2. Working before_delegate against closed port -> exactly 2 attempts, infra/unreachable
        connect_calls.clear()
        with pytest.raises(TransportFailure) as delegate_exc:
            await reader.before_delegate()
        assert delegate_exc.value.error.code == "infra"
        assert delegate_exc.value.error.subcode == "unreachable"
        assert len(connect_calls) == 2
        # No remote commands or agent session could have started
        assert host.commands == []


async def test_h_p2_t02_wrong_key_auth_rejected_with_default_5s_delay() -> None:
    """H-P2-T02 (part 1): wrong client key -> 2 attempts separated by real default 5 s delay, auth-rejected, no key leak."""
    async with FixtureHost() as host:
        wrong_key = asyncssh.generate_private_key("ssh-ed25519").export_private_key()
        wrong_conn = replace(host.make_connection(), private_key=wrong_key)
        # Use default retry_delay_s (must be 5.0 s per §4.2/§5.1)
        reader = HostReader(wrong_conn)
        assert reader.retry_delay_s == 5.0

        with pytest.raises(TransportFailure) as exc_info:
            await reader.before_delegate()

        err = exc_info.value.error
        assert err.code == "infra"
        assert err.subcode == "auth-rejected"
        assert len(host.auth_attempts) == 2
        elapsed = host.auth_attempts[1][1] - host.auth_attempts[0][1]
        assert elapsed >= 4.95
        # Key material must never leak into exception text or wire payload
        assert "PRIVATE" not in str(exc_info.value)
        assert "PRIVATE" not in err.wire()
        assert "OPENSSH" not in err.wire()


async def test_h_p2_t02_corrupt_key_rejected_immediately() -> None:
    """H-P2-T02 (malformed key): corrupt private key -> immediate auth-rejected with 0 network attempts."""
    async with FixtureHost() as host:
        bad_key_conn = replace(host.make_connection(), private_key=b"not-a-valid-ssh-key")
        reader = HostReader(bad_key_conn, retry_delay_s=0.02)

        with pytest.raises(TransportFailure) as exc_info:
            await reader.before_delegate()
        assert exc_info.value.error.subcode == "auth-rejected"
        assert host.auth_attempts == []
        assert "not-a-valid-ssh-key" not in exc_info.value.error.wire()


async def test_h_p2_t02_untrusted_host_rejected_immediately() -> None:
    """H-P2-T02 (part 2): empty, mismatched, or missing known_hosts -> immediate unreachable, 0 auth attempts."""
    async with FixtureHost() as host:
        reader = host.make_reader(retry_delay_s=0.02)

        # Case A: empty known_hosts file
        host.known_hosts_path.write_text("", encoding="utf-8")
        with pytest.raises(TransportFailure) as empty_exc:
            await reader.before_delegate()
        assert empty_exc.value.error.subcode == "unreachable"
        assert host.auth_attempts == []

        # Case B: known_hosts contains a different host key (MITM / spoofed host)
        other_host_key = asyncssh.generate_private_key("ssh-ed25519")
        host.write_known_hosts(key=other_host_key)
        with pytest.raises(TransportFailure) as mismatch_exc:
            await reader.before_delegate()
        assert mismatch_exc.value.error.subcode == "unreachable"
        assert host.auth_attempts == []

        # Case C: known_hosts file path does not exist locally
        missing_path = str(Path(host.known_hosts_path).with_name("nonexistent_known_hosts"))
        missing_reader = host.make_reader(
            connection=host.make_connection(known_hosts=missing_path),
            retry_delay_s=0.02,
        )
        with pytest.raises(TransportFailure) as missing_exc:
            await missing_reader.before_delegate()
        assert missing_exc.value.error.subcode == "unreachable"
        assert host.auth_attempts == []


async def test_h_p2_t03_preflight_applicable_profiles_vs_before_delegate() -> None:
    """H-P2-T03: sudoers allows only host steps -> form preflight passes without web, fails with web; before_delegate passes in both."""
    host_step = ("/usr/local/libexec/stackhand-h05-probe", "apply", "host")
    web_step = ("/usr/local/libexec/stackhand-h05-probe", "apply", "host-web")
    policies = ProfileInstallPolicies(
        host=InstallPolicy((host_step,)),
        web=InstallPolicy((web_step,)),
    )

    async with FixtureHost() as host:
        # Only host install step is permitted in sudoers; web step is NOT permitted
        host.allow_sudo_step(host_step)
        reader = host.make_reader(retry_delay_s=0.02)

        # 1. Server WITHOUT web -> form preflight succeeds, using sudo -k -n -l
        await reader.preflight(policies, applicable_tags=("host",))
        assert any(cmd.startswith("/usr/bin/sudo -k -n -l -u root -- ") for cmd in host.commands)

        # Working check passes with 0 sudo commands
        host.reset_audit()
        await reader.before_delegate()
        assert host.commands == []

        # 2. Server WITH applicable web -> form preflight fails with infra/permission-denied
        host.reset_audit()
        with pytest.raises(TransportFailure) as exc_info:
            await reader.preflight(policies, applicable_tags=("host", "web"))
        assert exc_info.value.error.code == "infra"
        assert exc_info.value.error.subcode == "permission-denied"

        # Working check before_delegate STILL passes (SSH connectivity only, no sudo!)
        host.reset_audit()
        await reader.before_delegate()
        assert host.commands == []


async def test_h_p2_t03_preflight_auto_detects_applicable_web_profile() -> None:
    """H-P2-T03 (auto-detection): preflight with applicable_tags=None detects serviced nginx on host."""
    host_step = ("/usr/local/libexec/stackhand-h05-probe", "apply", "host")
    web_step = ("/usr/local/libexec/stackhand-h05-probe", "apply", "host-web")
    policies = {"host": InstallPolicy((host_step,)), "web": InstallPolicy((web_step,))}

    async with FixtureHost() as host:
        host.allow_sudo_step(host_step)
        reader = host.make_reader(retry_delay_s=0.02)

        # No web service on host -> auto-detected applicable profiles = [host] -> passes!
        await reader.preflight(policies)

        # Now add an active nginx service on host -> auto-detected applicable profiles = [host, web] -> denied!
        host.exact_commands["/usr/bin/systemctl is-active nginx"] = (0, "active\n", "")
        with pytest.raises(TransportFailure) as exc_info:
            await reader.preflight(policies)
        assert exc_info.value.error.subcode == "permission-denied"

        # Grant web step -> now preflight passes!
        host.allow_sudo_step(web_step)
        await reader.preflight(policies)
        assert host.write_operations == []


async def test_h_p2_t03_recheck_install_rights_after_inspection() -> None:
    """Post-inspection recheck_install_rights checks selected supported tags and ignores unsupported:*."""
    host_step = ("/usr/local/libexec/stackhand-h05-probe", "apply", "host")
    web_step = ("/usr/local/libexec/stackhand-h05-probe", "apply", "host-web")
    docker_step = ("/usr/local/libexec/stackhand-h05-probe", "apply", "host-docker")
    policies = ProfileInstallPolicies(
        host=InstallPolicy((host_step,)),
        web=InstallPolicy((web_step,)),
        docker=InstallPolicy((docker_step,)),
    )

    async with FixtureHost() as host:
        host.allow_sudo_step(host_step)
        host.allow_sudo_step(web_step)
        reader = host.make_reader(retry_delay_s=0.02)

        # unsupported:1c and unsupported:db do NOT require extra install policies
        await reader.recheck_install_rights(
            ("host", "web/nginx", "unsupported:1c", "unsupported:db"),
            policies,
        )

        # Adding docker when docker step is NOT allowed fails with permission-denied
        with pytest.raises(TransportFailure) as exc_info:
            await reader.recheck_install_rights(("host", "web", "docker"), policies)
        assert exc_info.value.error.subcode == "permission-denied"


async def test_h_p2_t03_sudo_passwd_trap_and_root_shortcut() -> None:
    """Sudo list output showing PASSWD: (listpw=never / cached password trap) must be rejected; uid=0 shortcuts."""
    step = ("/usr/local/libexec/stackhand-h05-probe", "apply", "host")
    policy = InstallPolicy((step,))

    async with FixtureHost() as host:
        # Simulate sudo -k -n -l exiting 0 with "(root) PASSWD: <step>"
        host.require_passwd_sudo_step(step)
        reader = host.make_reader(retry_delay_s=0.02)

        with pytest.raises(TransportFailure) as exc_info:
            await reader.preflight(policy)
        assert exc_info.value.error.subcode == "permission-denied"

        # Explicit NOPASSWD: output MUST pass (must not false-positive on "PASSWD:" substring!)
        host.passwd_required_sudo_steps.clear()
        host.exact_commands[
            "/usr/bin/sudo -k -n -l -u root -- /usr/local/libexec/stackhand-h05-probe apply host"
        ] = (0, "(root) NOPASSWD: /usr/local/libexec/stackhand-h05-probe apply host\n", "")
        await reader.preflight(policy)
        host.exact_commands.clear()

        # Also verify str private_key (as returned by U-P1 TransportCredentials.get_ssh_key()) works live
        str_conn = host.make_connection(private_key=host.user_key.export_private_key().decode("utf-8"))
        await HostReader(str_conn, retry_delay_s=0.02).before_delegate()

        # Missing sudo binary -> source-missing
        host.sudo_missing = True
        with pytest.raises(TransportFailure) as missing_exc:
            await reader.preflight(policy)
        assert missing_exc.value.error.subcode == "source-missing"

        # Root account (uid=0) bypasses sudo checks completely
        host.sudo_missing = False
        host.uid = "0"
        host.reset_audit()
        await reader.preflight(policy)
        assert host.commands == ["/usr/bin/id -u"]


async def test_no_retry_on_post_connect_errors() -> None:
    """Once SSH session is established, SFTP permission-denied / source-missing raise immediately without retrying."""
    async with FixtureHost() as host:
        host.write_fixture_file("/os-release", "NAME=TestLinux\n")
        host.write_fixture_file("/secret", "top-secret\n")
        host.denied_open_paths.add("/secret")
        reader = host.make_reader(
            sources={"os": "/os-release", "blocked": "/secret", "absent": "/missing"},
            retry_delay_s=0.02,
        )

        assert await reader.read_source("os") == b"NAME=TestLinux\n"
        assert len(host.auth_attempts) == 1

        with pytest.raises(TransportFailure) as denied_exc:
            await reader.read_source("blocked")
        assert denied_exc.value.error.subcode == "permission-denied"
        assert len(host.auth_attempts) == 2  # Exactly 1 login for this call, 0 retries

        with pytest.raises(TransportFailure) as missing_exc:
            await reader.read_source("absent")
        assert missing_exc.value.error.subcode == "source-missing"
        assert len(host.auth_attempts) == 3  # Exactly 1 login for this call, 0 retries

        with pytest.raises(KeyError):
            await reader.read_source("/etc/unregistered")


async def test_fixed_readonly_allowlist_blocks_shell_and_mutations() -> None:
    """Invariant 6: arbitrary shell and mutating commands are blocked before reaching SSH."""
    async with FixtureHost() as host:
        reader = host.make_reader(retry_delay_s=0.02)

        forbidden_argvs = [
            ("/bin/sh", "-c", "id"),
            ("/bin/bash", "-c", "echo hi"),
            ("/usr/bin/rm", "-rf", "/tmp/x"),
            ("/usr/bin/sudo", "/usr/bin/apt-get", "install", "-y", "telegraf"),
            ("/usr/bin/systemctl", "restart", "nginx"),
            ("/usr/bin/docker", "rm", "-f", "abc"),
            ("/usr/bin/curl", "-X", "POST", "http://127.0.0.1/"),
            ("/usr/bin/curl", "-o", "/tmp/out", "http://127.0.0.1/"),
            ("/usr/sbin/nginx", "-s", "reload"),
            ("/usr/bin/passwd", "root"),
            ("id", "-u"),  # relative path forbidden
        ]

        for bad_argv in forbidden_argvs:
            with pytest.raises(ValueError):
                await reader.run_fixed(bad_argv)

        assert host.commands == []
        assert host.write_operations == []


async def test_procfs_zero_st_size_chunked_sftp_read_and_handles() -> None:
    """Regression: Linux procfs/sysfs files report st_size==0 on stat/fstat; chunked SFTP read must read all bytes."""
    from stackhand.handles import HandleExecutor, HostRuntimeContext, Observation

    proc_stat_t1 = (
        b"cpu  1000 0 500 8500 0 0 0 0 0 0\n"
        b"cpu0 500 0 250 4250 0 0 0 0 0 0\n"
        b"cpu1 500 0 250 4250 0 0 0 0 0 0\n"
    )
    proc_stat_t2 = (
        b"cpu  1200 0 600 9200 0 0 0 0 0 0\n"
        b"cpu0 600 0 300 4600 0 0 0 0 0 0\n"
        b"cpu1 600 0 300 4600 0 0 0 0 0 0\n"
    )
    proc_meminfo = (
        b"MemTotal:        4096000 kB\n"
        b"MemFree:         1024000 kB\n"
        b"MemAvailable:    2048000 kB\n"
        b"Buffers:          128000 kB\n"
        b"Cached:           896000 kB\n"
    )
    proc_cpuinfo = (
        b"processor\t: 0\nmodel name\t: Intel(R) Xeon(R) Virtual CPU\n\n"
        b"processor\t: 1\nmodel name\t: Intel(R) Xeon(R) Virtual CPU\n\n"
    )
    large_procfs_payload = b"line-entry=value\n" * 6000  # > 65536 bytes -> proves multi-chunk loop!

    async with FixtureHost() as host:
        host.write_fixture_file("/proc/stat", proc_stat_t1)
        host.sequential_file_bytes["/proc/stat"] = [proc_stat_t1, proc_stat_t2]
        host.write_fixture_file("/proc/meminfo", proc_meminfo)
        host.write_fixture_file("/proc/cpuinfo", proc_cpuinfo)
        host.write_fixture_file("/proc/large_virtual", large_procfs_payload)

        # Simulate Linux procfs/sysfs reporting st_size == 0 on stat/lstat/fstat!
        for vpath in ("/proc/stat", "/proc/meminfo", "/proc/cpuinfo", "/proc/large_virtual"):
            host.zero_size_stat_paths.add(vpath)

        import shlex

        host.exact_commands[
            shlex.join(("/usr/bin/ps", "-eo", "pid=,comm=,%cpu=,%mem=,rss=,user=", "--sort=-%cpu", "--no-headers"))
        ] = (
            0,
            "101 nginx 12.5 1.2 40960 www-data\n202 python3 4.0 2.5 81920 app\n",
            "",
        )

        reader = host.make_reader(retry_delay_s=0.02)

        # 1. Direct HostSession.read_file reads full single-chunk & multi-chunk st_size==0 files and respects max_bytes
        async with reader.open_session(10.0) as session:
            assert await session.read_file("/proc/meminfo") == proc_meminfo
            assert await session.read_file("/proc/large_virtual") == large_procfs_payload
            assert await session.read_file("/proc/large_virtual", max_bytes=100) == large_procfs_payload[:100]
            assert await session.read_file("/proc/large_virtual", max_bytes=0) == b""

        # 2. host.now_resources returns genuine non-null cpu_pct (30.0%) and mem_pct (50.0%) over st_size==0 procfs!
        executor = HandleExecutor()
        now_res = await executor.execute(
            "host.now_resources",
            {},
            reader,
            HostRuntimeContext(cpu_sample_interval_s=0.0),
        )
        assert isinstance(now_res, Observation)
        row = now_res.data[0]
        assert isinstance(row["cpu_pct"], float) and row["cpu_pct"] == pytest.approx(30.0, abs=0.1)
        assert isinstance(row["mem_pct"], float) and row["mem_pct"] == pytest.approx(50.0, abs=0.1)
        assert isinstance(row["mem_total_bytes"], int) and row["mem_total_bytes"] == 4_096_000 * 1024
        assert isinstance(row["top_processes"], list) and len(row["top_processes"]) == 2

        # 3. insp.hardware returns genuine non-null cpu_cores, cpu_model, and mem_total_bytes over st_size==0 procfs!
        hw_res = await executor.execute("insp.hardware", {}, reader, HostRuntimeContext())
        assert isinstance(hw_res, Observation)
        hw = hw_res.data[0]
        assert isinstance(hw["cpu_cores"], int) and hw["cpu_cores"] == 2
        assert hw["cpu_model"] == "Intel(R) Xeon(R) Virtual CPU"
        assert isinstance(hw["mem_total_bytes"], int) and hw["mem_total_bytes"] == 4_096_000 * 1024


# ---------------------------------------------------------------------------
# H-P13: SFTP known_size (0 fstat on rotated archives), 128 KiB pipelining
#        short-read reassembly, and growing active file zero-truncation
# ---------------------------------------------------------------------------


async def test_h_p13_read_file_known_size_skips_fstat_and_reassembles_capped_reads() -> None:
    """H-P13: rotated archives with known_size skip fstat() completely and reassemble 128 KiB reads under 32 KiB server cap."""
    import json

    from stackhand.handles import HostRuntimeContext
    from stackhand.handles.history import load_source_observations

    # >300 KiB unique JSONL archive so any misaligned slice or zero-padding corruption fails immediately
    base_ts = 1_761_550_000
    archive_lines = [
        json.dumps(
            {
                "name": "cpu",
                "tags": {"kind": "metric", "src": "cpu", "v": "1", "cpu": "cpu-total", "seq": f"arch-{idx:05d}"},
                "fields": {"usage_idle": round(10.0 + (idx % 70) * 0.5, 2)},
                "timestamp": base_ts + idx * 10,
            }
        )
        for idx in range(2600)
    ]
    archive_bytes = ("\n".join(archive_lines) + "\n").encode("utf-8")
    assert len(archive_bytes) > 300_000

    active_line = (
        json.dumps(
            {
                "name": "cpu",
                "tags": {"kind": "metric", "src": "cpu", "v": "1", "cpu": "cpu-total", "seq": "active-0"},
                "fields": {"usage_idle": 42.0},
                "timestamp": base_ts + 30_000,
            }
        )
        + "\n"
    ).encode("utf-8")

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/cpu.jsonl.1", archive_bytes)
        host.write_fixture_file("/var/log/stackhand/cpu.jsonl", active_line)
        # Simulate OpenSSH server capping individual SFTP READ responses at 32 KiB while client requests 128 KiB blocks
        host.max_sftp_read_len = 32768
        reader = host.make_reader(retry_delay_s=0.02)

        async with reader.open_session(10.0) as session:
            # 1. Validation rejects negative or bool known_size
            with pytest.raises(ValueError):
                await session.read_file("/var/log/stackhand/cpu.jsonl.1", known_size=-1)
            with pytest.raises(ValueError):
                await session.read_file("/var/log/stackhand/cpu.jsonl.1", known_size=True)

            # 2. Direct read_file(known_size=...) issues 0 fstat() calls and reassembles >300 KiB cleanly under 32 KiB cap
            host.reset_audit()
            raw = await session.read_file("/var/log/stackhand/cpu.jsonl.1", known_size=len(archive_bytes))
            assert raw == archive_bytes
            fstat_paths = [p for op, p in host.sftp_ops if op == "fstat"]
            assert fstat_paths == []
            assert any(
                p == "/var/log/stackhand/cpu.jsonl.1" and req == 131072 and got == 32768
                for p, _off, req, got in host.sftp_read_sizes
            )

            # 3. load_source_observations passes known_size ONLY for immutable rotated archive, NOT active file
            host.reset_audit()
            loaded = await load_source_observations(session, "cpu", HostRuntimeContext())
            assert loaded.files_read == ("cpu.jsonl.1", "cpu.jsonl")
            assert len(loaded.observations) == len(archive_lines) + 1
            fstat_paths = [p for op, p in host.sftp_ops if op == "fstat"]
            assert "/var/log/stackhand/cpu.jsonl.1" not in fstat_paths
            assert fstat_paths == ["/var/log/stackhand/cpu.jsonl"]


async def test_h_p13_read_file_growing_active_file_zero_truncation_and_procfs() -> None:
    """H-P13: active files growing after readdir AND after fstat() suffer 0 truncated bytes; procfs st_size==0 intact."""
    import json

    from stackhand.handles import HostRuntimeContext
    from stackhand.handles.history import load_source_observations

    base_ts = 1_761_600_000

    def _cpu_row(idx: int) -> str:
        return json.dumps(
            {
                "name": "cpu",
                "tags": {"kind": "metric", "src": "cpu", "v": "1", "cpu": "cpu-total", "seq": f"row-{idx:05d}"},
                "fields": {"usage_idle": 25.0},
                "timestamp": base_ts + idx * 10,
            }
        )

    initial_bytes = ("\n".join(_cpu_row(i) for i in range(10)) + "\n").encode("utf-8")
    grown_before_open = ("\n".join(_cpu_row(i) for i in range(10, 20)) + "\n").encode("utf-8")
    # >70 KiB appended AFTER fstat() to prove multi-chunk EOF tail drain (chunk_size=65536)!
    grown_after_fstat = ("\n".join(_cpu_row(i) for i in range(20, 720)) + "\n").encode("utf-8")
    assert len(grown_after_fstat) > 70_000
    full_expected = initial_bytes + grown_before_open + grown_after_fstat

    proc_virtual_payload = b"proc-metric-line=42\n" * 7000  # ~140 KiB, st_size == 0

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/stackhand/cpu.jsonl", initial_bytes)
        host.append_before_open_bytes["/var/log/stackhand/cpu.jsonl"] = grown_before_open
        host.append_after_fstat_bytes["/var/log/stackhand/cpu.jsonl"] = grown_after_fstat

        host.write_fixture_file("/proc/h_p13_virtual", proc_virtual_payload)
        host.zero_size_stat_paths.add("/proc/h_p13_virtual")

        reader = host.make_reader(retry_delay_s=0.02)

        async with reader.open_session(10.0) as session:
            # 1. load_source_observations reads active file with known_size=None -> 0 truncated bytes across both growths!
            loaded = await load_source_observations(session, "cpu", HostRuntimeContext())
            assert loaded.files_read == ("cpu.jsonl",)
            assert len(loaded.observations) == 720
            assert loaded.observations[0].tags["seq"] == "row-00000"
            assert loaded.observations[-1].tags["seq"] == "row-00719"

            # 2. Direct HostSession.read_file also drains tail bytes appended after fstat()
            direct_init = b"HEAD-" * 100
            direct_tail = b"TAIL-" * 20000  # 100 KiB appended after fstat()
            host.write_fixture_file("/var/log/stackhand/direct_active.jsonl", direct_init)
            host.append_after_fstat_bytes["/var/log/stackhand/direct_active.jsonl"] = direct_tail
            assert await session.read_file("/var/log/stackhand/direct_active.jsonl") == direct_init + direct_tail

            # 3. Direct read_file(known_size=0) safely falls back to fstat()+EOF drain (never skips data)
            assert await session.read_file("/var/log/stackhand/cpu.jsonl", known_size=0) == full_expected

            # 4. /proc/* virtual file (st_size == 0) reads 100% of bytes with block_size=131072
            assert await session.read_file("/proc/h_p13_virtual") == proc_virtual_payload


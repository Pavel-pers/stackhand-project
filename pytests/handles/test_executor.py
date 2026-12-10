"""Executor & H-P2-T05, H-P2-T06, H-P2-T12 end-to-end tests across all 22 H-P2 handles."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from stackhand.handles import (
    CATALOG,
    IMPLEMENTED_HANDLES,
    Arguments,
    HandleError,
    HandleExecutor,
    HostReader,
    HostRuntimeContext,
    InstallPolicy,
    Observation,
    ProfileInstallPolicies,
    WebAccessLogConfig,
    WebTargetConfig,
)

from ._ssh_fixture import FixtureHost, generate_test_cert_pem

FIXED_NOW = datetime(2026, 10, 27, 7, 0, 0, tzinfo=UTC)
EXCERPT_WINDOW = {"start": "2026-10-27T06:00:00Z", "end": "2026-10-27T07:00:00Z"}


async def test_h_p2_t05_infra_subcodes_and_timeout_override() -> None:
    """H-P2-T05: source-missing, timeout (with timeout_s override), and command-failed map to exact infra subcodes."""
    executor = HandleExecutor()
    ctx = HostRuntimeContext(clock=lambda: FIXED_NOW, cpu_sample_interval_s=0.0)

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/slow.log", "2026-10-27T06:10:00Z INFO slow\n")
        host.delay_on_open_paths["/var/log/slow.log"] = 0.6
        host.exact_commands["/usr/bin/df -B1 -P -T"] = (2, "", "df: internal I/O failure\n")
        reader = host.make_reader()

        # 1. Disappeared mandatory log -> infra/source-missing
        res_missing = await executor.execute(
            "host.log_excerpt",
            {"filter": "ERR", "window": EXCERPT_WINDOW, "max_lines": 5, "path": "/var/log/disappeared.log"},
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(res_missing, HandleError)
        assert res_missing.code == "infra"
        assert res_missing.subcode == "source-missing"

        # 2. Exceeded overridden timeout_s (0.15 s < 0.6 s delay) -> infra/timeout
        res_timeout = await executor.execute(
            "host.log_excerpt",
            {"filter": "INFO", "window": EXCERPT_WINDOW, "max_lines": 5, "path": "/var/log/slow.log"},
            reader,
            ctx,
            role="local",
            tags=("host",),
            timeout_s=0.15,
        )
        assert isinstance(res_timeout, HandleError)
        assert res_timeout.code == "infra"
        assert res_timeout.subcode == "timeout"

        # 3. Failing read operation on host -> infra/command-failed
        res_cmd_fail = await executor.execute(
            "insp.volumes",
            {},
            reader,
            ctx,
            role="inspector",
        )
        assert isinstance(res_cmd_fail, HandleError)
        assert res_cmd_fail.code == "infra"
        assert res_cmd_fail.subcode == "command-failed"


async def test_h_p2_t05_unexpected_python_exception_propagates() -> None:
    """H-P2-T05 (system error): unexpected Python exception inside handle code propagates unhandled (NOT HandleError)."""

    async def buggy_handle(
        arguments: Arguments,
        reader: HostReader,
        ctx: HostRuntimeContext,
        timeout_s: float,
    ) -> Observation:
        _ = (arguments, reader, ctx, timeout_s)
        raise RuntimeError("unexpected parser crash")

    executor = HandleExecutor({"insp.hardware": buggy_handle})
    async with FixtureHost() as host:
        reader = host.make_reader()
        with pytest.raises(RuntimeError, match="unexpected parser crash"):
            await executor.execute("insp.hardware", {}, reader, role="inspector")


async def test_h_p2_t06_ssh_drop_during_path_check_no_retry() -> None:
    """H-P2-T06: forced SSH drop mid insp.path_check -> infra/unreachable with ZERO retry (1 login attempt total)."""
    executor = HandleExecutor()
    ctx = HostRuntimeContext(clock=lambda: FIXED_NOW)

    async with FixtureHost() as host:
        host.mkdir("/backup/drop-me")
        host.drop_on_stat_paths.add("/backup/drop-me")
        reader = host.make_reader(retry_delay_s=0.02)

        res = await executor.execute(
            "insp.path_check",
            {"path": "/backup/drop-me"},
            reader,
            ctx,
            role="inspector",
        )
        assert isinstance(res, HandleError)
        assert res.code == "infra"
        assert res.subcode == "unreachable"
        # Exactly 1 SSH authentication attempt occurred — ZERO post-connect retries!
        assert len(host.auth_attempts) == 1
        assert host.write_operations == []


async def test_executor_catalog_role_gating_and_extensibility() -> None:
    """HandleExecutor registers all 36 catalog handles, enforces role/tag gating, and supports custom handlers/register()."""
    executor = HandleExecutor()
    assert len(IMPLEMENTED_HANDLES) == 36 == len(CATALOG)
    expected_36 = {h.name for h in CATALOG}
    assert executor.implemented_names == expected_36
    assert executor.is_implemented("host.load_peaks")
    assert executor.is_implemented("host.log_errors")

    async with FixtureHost() as host:
        reader = host.make_reader()

        # Role gating: inspector cannot invoke working handle; local without web cannot invoke web.*
        with pytest.raises(PermissionError):
            await executor.execute("host.now_resources", {}, reader, role="inspector")
        with pytest.raises(PermissionError):
            await executor.execute("web.now_probe", {}, reader, role="local", tags=("host",))
        with pytest.raises(PermissionError):
            await executor.execute("insp.hardware", {}, reader, role="local", tags=("host", "web", "docker"))

        # Custom partial executor raises NotImplementedError for unregistered handle until registered
        partial_executor = HandleExecutor({})
        with pytest.raises(NotImplementedError):
            await partial_executor.execute("host.dir_sizes", {}, reader, role="local", tags=("host",))

        # Unknown handle raises KeyError
        with pytest.raises(KeyError):
            await executor.execute("host.nonexistent", {}, reader)

        # Clean override/registration via register()
        async def stub_dir_sizes(
            arguments: Arguments,
            reader_arg: HostReader,
            ctx_arg: HostRuntimeContext,
            timeout_s: float,
        ) -> Observation:
            _ = (arguments, reader_arg, timeout_s)
            return Observation(data=[{"path": "/var", "size_bytes": 42}], observed_at=ctx_arg.now_iso())

        partial_executor.register("host.dir_sizes", stub_dir_sizes)
        res = await partial_executor.execute(
            "host.dir_sizes",
            {},
            reader,
            HostRuntimeContext(clock=lambda: FIXED_NOW),
            role="local",
            tags=("host",),
        )
        assert isinstance(res, Observation)
        assert res.data == [{"path": "/var", "size_bytes": 42}]


async def test_executor_applies_token_budget_truncation() -> None:
    """HandleExecutor automatically enforces Observation.bounded(count_tokens, limit) over the entire wire envelope."""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        many_lines = "\n".join(
            f"2026-10-27T06:{i:02d}:00Z INFO event payload number {i} with some extra diagnostic text"
            for i in range(40)
        )
        host.write_fixture_file("/var/log/big.log", many_lines + "\n")
        reader = host.make_reader()

        budget_bytes = 350
        ctx = HostRuntimeContext(
            clock=lambda: FIXED_NOW,
            count_tokens=lambda s: len(s.encode("utf-8")),
            token_limit=budget_bytes,
        )
        res = await executor.execute(
            "host.log_excerpt",
            {"filter": "INFO", "window": EXCERPT_WINDOW, "max_lines": 40, "path": "/var/log/big.log"},
            reader,
            ctx,
            role="local",
            tags=("host",),
        )
        assert isinstance(res, Observation)
        assert res.truncated is True
        assert len(res.wire().encode("utf-8")) <= budget_bytes
        assert res.data[0]["source"] == "/var/log/big.log"
        assert res.data[0]["window"] == EXCERPT_WINDOW


async def test_h_p2_t12_all_22_handles_end_to_end_zero_writes() -> None:
    """H-P2-T12: execute ALL 12 insp.* and ALL 10 Type B handles end-to-end against real local AsyncSSH with verified values and 0 host writes."""
    executor = HandleExecutor()
    cert_pem = generate_test_cert_pem(
        "portal.example.ru",
        datetime(2026, 10, 1, 0, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC),
    )
    nginx_dump = """# configuration file /etc/nginx/sites-enabled/portal.conf:
server {
    listen 443 ssl;
    server_name portal.example.ru;
    root /var/www/portal;
    ssl_certificate /etc/ssl/certs/portal.pem;
    access_log /var/log/nginx/portal.access.log combined;
    error_log /var/log/nginx/portal.error.log warn;
}
"""
    docker_ps_row = json.dumps(
        {
            "ID": "1111222233334444",
            "Names": "web-worker",
            "Image": "myapp/worker:2.1",
            "Status": "Up 2 days",
            "State": "running",
        }
    )
    docker_inspect_row = json.dumps(
        {
            "Id": "1111222233334444",
            "Name": "/web-worker",
            "Mounts": [{"Type": "bind", "Source": "/data/work", "Destination": "/app/data", "RW": True}],
            "HostConfig": {"DeviceRequests": [], "Devices": []},
        }
    )

    host_step = ("/usr/local/libexec/stackhand-h05-probe", "apply", "host")
    policies = ProfileInstallPolicies(host=InstallPolicy((host_step,)))

    async with FixtureHost() as host:
        # ---- Populate controlled remote filesystem ----
        host.sequential_file_bytes["/proc/stat"] = [
            b"cpu  1000 0 200 8800 0 0 0 0\n",
            b"cpu  1040 0 210 8950 0 0 0 0\n",  # total_delta=200, idle_delta=150 -> busy=50 -> 25.0%
        ]
        host.write_fixture_file(
            "/proc/cpuinfo",
            "processor\t: 0\nmodel name\t: Fixture Xeon E5\n\nprocessor\t: 1\nmodel name\t: Fixture Xeon E5\n",
        )
        host.write_fixture_file(
            "/proc/meminfo",
            "MemTotal:       4000000 kB\nMemAvailable:   3000000 kB\nSwapTotal:      1000000 kB\n",  # 25.0% mem used
        )
        host.write_fixture_file(
            "/etc/os-release",
            'PRETTY_NAME="Ubuntu 22.04.5 LTS"\nID=ubuntu\nVERSION_ID="22.04"\n',
        )
        host.write_fixture_file("/proc/mounts", "/dev/vda1 / ext4 rw,relatime 0 0\n")
        host.write_fixture_file(
            "/etc/cron.d/nightly-backup",
            "30 2 * * * root /usr/bin/pg_dump -Fc appdb -f /backup/pg/appdb.dump\n",
        )
        host.write_fixture_file(
            "/backup/pg/appdb.dump",
            b"D" * 4096,
            mtime=datetime(2026, 10, 27, 2, 35, 0, tzinfo=UTC),
        )
        host.write_fixture_file(
            "/var/log/syslog",
            "2026-10-27T06:20:00Z host kernel: disk ok\n2026-10-27T06:40:00Z host app: ERROR timeout\n",
        )
        host.write_fixture_file("/var/log/auth.log", "2026-10-27T06:00:00Z sshd: ok\n")
        host.write_fixture_file(
            "/var/log/nginx/portal.access.log",
            '10.1.2.3 - - [27/Oct/2026:06:15:00 +0000] "GET /api HTTP/1.1" 502 120\n',
            mtime=datetime(2026, 10, 27, 6, 15, 0, tzinfo=UTC),
        )
        host.write_fixture_file(
            "/var/log/nginx/portal.error.log",
            "2026/10/27 06:15:00 [error] upstream closed\n",
            mtime=datetime(2026, 10, 27, 6, 15, 0, tzinfo=UTC),
        )
        host.write_fixture_file("/etc/ssl/certs/portal.pem", cert_pem)
        host.write_fixture_file("/etc/ssh/sshd_config", "PermitRootLogin no\nPasswordAuthentication no\n")
        host.write_fixture_file(
            "/etc/passwd",
            "root:x:0:0:root:/root:/bin/bash\nanna:x:1001:1001:Anna:/home/anna:/bin/bash\n",
        )
        host.write_fixture_file("/etc/group", "root:x:0:\nanna:x:1001:\n")
        host.write_fixture_file("/etc/shadow", "root:*:19000::::::\nanna:*:19000::::::\n")
        host.write_fixture_file(
            "/home/anna/.ssh/authorized_keys",
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAnnaFixtureKey anna@office\n",
        )
        host.allow_sudo_step(host_step)

        # ---- Populate controlled read-only command outputs ----
        host.exact_commands["/usr/bin/lsblk -J -b -o NAME,SIZE,TYPE,MODEL,ROTA,MOUNTPOINT"] = (
            0,
            json.dumps({"blockdevices": [{"name": "vda", "size": 40000000000, "type": "disk", "model": "VirtIO", "rota": False}]}),
            "",
        )
        host.exact_commands["/usr/bin/lspci"] = (0, "00:00.0 Host bridge: QEMU\n", "")
        host.exact_commands["/usr/bin/systemd-detect-virt"] = (0, "kvm\n", "")
        host.exact_commands["/usr/bin/uname -r"] = (0, "5.15.0-119-generic\n", "")
        host.exact_commands["/usr/bin/dpkg-query -W '-f=${Package}\t${Version}\n'"] = (
            0,
            "nginx\t1.18.0\ndocker-ce\t24.0.7\npostgresql-15\t15.8\n",
            "",
        )
        host.exact_commands[
            "/usr/bin/systemctl list-units --type=service --all --no-pager --no-legend --plain"
        ] = (0, "nginx.service loaded active running Nginx HTTP Server\n", "")
        host.exact_commands["/usr/bin/ps -eo pid=,ppid=,user=,stat=,comm=,args= --no-headers"] = (
            0,
            "200 1 www-data S nginx nginx: worker\n",
            "",
        )
        host.exact_commands[
            "/usr/bin/ps -eo pid=,comm=,%cpu=,%mem=,rss=,user= --sort=-%cpu --no-headers"
        ] = (0, "200 nginx 12.5 2.0 32768 www-data\n", "")
        host.exact_commands["/usr/bin/ss -tulnpH"] = (
            0,
            'tcp LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=200,fd=6))\n',
            "",
        )
        host.exact_commands["/usr/bin/df -B1 -P -T"] = (
            0,
            (
                "Filesystem Type 1B-blocks Used Available Capacity Mounted on\n"
                "/dev/vda1 ext4 40000000000 10000000000 30000000000 25% /\n"
            ),
            "",
        )
        host.exact_commands[
            "/usr/bin/systemctl list-timers --all --no-pager --no-legend --plain"
        ] = (0, "Tue 2026-10-27 08:00:00 UTC 1h left n/a n/a logrotate.timer logrotate.service\n", "")
        host.exact_commands["/usr/sbin/nginx -T"] = (0, nginx_dump, "")
        host.exact_commands["/usr/bin/docker ps -a --no-trunc --format '{{json .}}'"] = (
            0,
            docker_ps_row + "\n",
            "",
        )
        host.exact_commands["/usr/bin/docker inspect --format '{{json .}}' -- 1111222233334444"] = (
            0,
            docker_inspect_row + "\n",
            "",
        )
        host.exact_commands["/usr/bin/docker inspect --format '{{.Id}}\t{{.Name}}' -- web-worker"] = (
            0,
            "1111222233334444\t/web-worker\n",
            "",
        )
        host.exact_commands[
            "/usr/bin/docker logs --timestamps --since 2026-10-27T06:00:00Z --until 2026-10-27T07:00:00Z -- 1111222233334444"
        ] = (0, "2026-10-27T06:30:00.000000000Z worker job=42 ok\n", "")
        host.exact_commands[
            "/usr/bin/curl -sS -o /dev/null -w '%{http_code}\t%{time_total}\n' --max-time 10 -- https://portal.example.ru/"
        ] = (0, "200\t0.035\n", "")
        host.exact_commands["/usr/sbin/sshd -T"] = (
            0,
            "permitrootlogin no\npubkeyauthentication yes\npasswordauthentication no\nauthorizedkeysfile .ssh/authorized_keys\n",
            "",
        )

        reader = host.make_reader()
        ctx = HostRuntimeContext(
            web_targets=(WebTargetConfig(target_id="portal", url="https://portal.example.ru/", site="portal"),),
            web_access_logs=(WebAccessLogConfig(path="/var/log/nginx/portal.access.log", site="portal"),),
            https_sites={"portal": "/etc/ssl/certs/portal.pem"},
            install_policies=policies,
            clock=lambda: FIXED_NOW,
            cpu_sample_interval_s=0.0,
        )

        all_22_calls: list[tuple[str, dict[str, object], str]] = [
            # 12 inspection handles
            ("insp.hardware", {}, "inspector"),
            ("insp.os_packages", {}, "inspector"),
            ("insp.services_processes", {}, "inspector"),
            ("insp.ports", {}, "inspector"),
            ("insp.volumes", {}, "inspector"),
            ("insp.scheduler", {}, "inspector"),
            ("insp.backup_jobs", {}, "inspector"),
            ("insp.web_sites", {}, "inspector"),
            ("insp.web_logs", {}, "inspector"),
            ("insp.docker_containers", {}, "inspector"),
            ("insp.path_check", {"path": "/backup/pg"}, "inspector"),
            ("insp.account_rights", {}, "inspector"),
            # 10 Type B handles
            ("host.now_resources", {}, "local"),
            ("host.now_inventory", {"section": "hardware"}, "local"),
            ("host.path_size", {"path": "/backup/pg"}, "local"),
            (
                "host.log_excerpt",
                {"filter": "ERROR", "window": EXCERPT_WINDOW, "max_lines": 5, "path": "/var/log/syslog"},
                "local",
            ),
            ("host.ssh_access", {}, "local"),
            ("web.now_probe", {}, "local"),
            ("web.access_excerpt", {"filter": " 5", "window": EXCERPT_WINDOW, "max_lines": 5}, "local"),
            ("web.cert_expiry", {"site": "portal", "as_of": "2026-12-08T12:00:00Z"}, "local"),
            ("docker.now_containers", {}, "local"),
            (
                "docker.log_excerpt",
                {"filter": "job=42", "window": EXCERPT_WINDOW, "max_lines": 5, "container": "web-worker"},
                "local",
            ),
        ]

        assert len(all_22_calls) == 22
        assert {name for name, _, _ in all_22_calls} == {h.name for h in CATALOG if h.kind in {"B", "inspection"}}
        assert {name for name, _, _ in all_22_calls}.issubset(set(IMPLEMENTED_HANDLES))

        results: dict[str, Observation] = {}
        for name, args, role in all_22_calls:
            res = await executor.execute(
                name,
                args,
                reader,
                ctx,
                role=role,  # type: ignore[arg-type]
                tags=("host", "web", "docker"),
            )
            assert isinstance(res, Observation), f"{name} returned error: {res}"
            assert res.observed_at == "2026-10-27T07:00:00Z"
            assert res.period is None
            # Verify valid wire JSON without period and without top-level source
            parsed_wire = json.loads(res.wire())
            assert "observed_at" in parsed_wire
            assert "period" not in parsed_wire
            assert "source" not in parsed_wire
            results[name] = res

        # Verify distinct, concrete observed facts & units for every single one of the 22 handles!
        assert results["insp.hardware"].data[0]["cpu_cores"] == 2
        assert results["insp.hardware"].data[0]["gpu_present"] is False
        assert results["insp.os_packages"].data[0]["unsupported_markers"] == ["unsupported:db"]
        assert any(r["name"] == "nginx.service" and r["running"] is True for r in results["insp.services_processes"].data if r["kind"] == "service")
        assert results["insp.ports"].data[0]["port"] == 443
        assert results["insp.volumes"].data[0]["total_bytes"] == 40000000000
        assert results["insp.volumes"].data[0]["has_network_volumes"] is False
        assert len(results["insp.scheduler"].data) == 2
        assert results["insp.backup_jobs"].data[0]["tool"] == "pg_dump"
        assert results["insp.web_sites"].data[0]["site"] == "portal.example.ru"
        assert len(results["insp.web_logs"].data) == 2
        assert results["insp.docker_containers"].data[0]["name"] == "web-worker"
        assert results["insp.path_check"].data[0]["exists"] is True
        assert any(r["operation"] == "install:host" and r["allowed"] is True for r in results["insp.account_rights"].data)

        assert results["host.now_resources"].data[0]["cpu_pct"] == 25.0
        assert results["host.now_resources"].data[0]["mem_pct"] == 25.0
        assert results["host.now_inventory"].data[0]["section"] == "hardware"
        assert results["host.path_size"].data[0]["size_bytes"] == 4096
        assert results["host.log_excerpt"].data[0]["lines"] == ["2026-10-27T06:40:00Z host app: ERROR timeout"]
        assert results["host.ssh_access"].data == [
            {
                "account": "anna",
                "status": "permitted",
                "basis": results["host.ssh_access"].data[0]["basis"],
            }
        ]
        assert results["web.now_probe"].data[0]["http_status"] == 200
        assert results["web.now_probe"].data[0]["latency_ms"] == 35.0
        assert results["web.access_excerpt"].data[0]["site"] == "portal"
        assert len(results["web.access_excerpt"].data[0]["lines"]) == 1  # type: ignore[arg-type]
        assert results["web.cert_expiry"].data[0]["remaining_seconds"] == 604800
        assert results["web.cert_expiry"].data[0]["remaining_days"] == 7
        assert results["docker.now_containers"].data[0]["name"] == "web-worker"
        assert results["docker.log_excerpt"].data[0]["lines"] == ["2026-10-27T06:30:00.000000000Z worker job=42 ok"]

        # Zero write operations across all 22 handles!
        assert host.write_operations == []

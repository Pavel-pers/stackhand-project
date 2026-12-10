"""H10 & H-P2-T04, H-P2-T07 tests: all 12 inspection handles (insp.*), read-only without toolkit."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from stackhand.handles import (
    HandleError,
    HandleExecutor,
    HostRuntimeContext,
    InstallPolicy,
    Observation,
    ProfileInstallPolicies,
)
from stackhand.handles.validation import INVALID_PARAM_MESSAGES

from ._ssh_fixture import FixtureHost

FIXED_NOW = datetime(2026, 10, 27, 7, 0, 0, tzinfo=UTC)


def _ctx(**kwargs: object) -> HostRuntimeContext:
    return HostRuntimeContext(clock=lambda: FIXED_NOW, **kwargs)  # type: ignore[arg-type]


async def test_h_p2_t04_path_check_absent_vs_denied_and_zero_writes() -> None:
    """H-P2-T04: absent path returns confirmed Observation(exists=False); denied path returns infra/permission-denied; 0 writes."""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.mkdir("/backup/existing")
        host.write_fixture_file(
            "/backup/existing/dump-old.sql",
            "old",
            mtime=datetime(2026, 10, 25, 2, 0, 0, tzinfo=UTC),
        )
        host.write_fixture_file(
            "/backup/existing/dump-new.sql",
            "new-dump-data",
            mtime=datetime(2026, 10, 27, 2, 0, 0, tzinfo=UTC),
        )
        host.mkdir("/root/secret")
        host.denied_stat_paths.add("/root/secret")
        host.mkdir("/var/restricted_dir")
        host.denied_listdir_paths.add("/var/restricted_dir")

        reader = host.make_reader()

        # 1. Confirmed absent path -> Observation(exists=False)
        res_absent = await executor.execute(
            "insp.path_check", {"path": "/backup/absent"}, reader, _ctx(), role="inspector"
        )
        assert isinstance(res_absent, Observation)
        assert res_absent.observed_at == "2026-10-27T07:00:00Z"
        assert res_absent.data == [
            {
                "path": "/backup/absent",
                "exists": False,
                "kind": None,
                "size_bytes": None,
                "mtime": None,
                "recent_files": [],
            }
        ]
        assert res_absent.warnings == []

        # 2. Permission-denied path -> HandleError(code="infra", subcode="permission-denied")
        res_denied = await executor.execute(
            "insp.path_check", {"path": "/root/secret"}, reader, _ctx(), role="inspector"
        )
        assert isinstance(res_denied, HandleError)
        assert res_denied.code == "infra"
        assert res_denied.subcode == "permission-denied"

        # 3. Existing directory -> sorted newest-first recent_files
        res_exists = await executor.execute(
            "insp.path_check", {"path": "/backup/existing"}, reader, _ctx(), role="inspector"
        )
        assert isinstance(res_exists, Observation)
        row = res_exists.data[0]
        assert row["exists"] is True
        assert row["kind"] == "directory"
        recent = row["recent_files"]
        assert isinstance(recent, list)
        assert [item["name"] for item in recent if isinstance(item, dict)] == ["dump-new.sql", "dump-old.sql"]

        # 4. Existing dir where readdir is denied -> exists=True + warning
        res_partial = await executor.execute(
            "insp.path_check", {"path": "/var/restricted_dir"}, reader, _ctx(), role="inspector"
        )
        assert isinstance(res_partial, Observation)
        assert res_partial.data[0]["exists"] is True
        assert res_partial.data[0]["kind"] == "directory"
        assert res_partial.data[0]["recent_files"] == []
        assert res_partial.warnings

        # 5. Pre-SSH semantic check: NUL byte rejected before SSH
        host.reset_audit()
        res_nul = await executor.execute(
            "insp.path_check", {"path": "/backup/\x00bad"}, reader, _ctx(), role="inspector"
        )
        assert isinstance(res_nul, HandleError)
        assert res_nul.code == "invalid-param"
        assert res_nul.comment == INVALID_PARAM_MESSAGES["path_nul"].comment
        assert host.auth_attempts == []

        # 6. Zero write operations anywhere on server
        assert host.write_operations == []


async def test_h_p2_t07_web_sites_confirms_web_and_web_logs_warns_on_denied_metadata() -> None:
    """H-P2-T07: active nginx config confirms web tag; denied log metadata preserves path with unknown freshness warning."""
    nginx_dump = """# configuration file /etc/nginx/sites-enabled/portal.conf:
server {
    listen 443 ssl;
    server_name portal.example.ru www.portal.example.ru;
    root /var/www/portal;
    ssl_certificate /etc/ssl/certs/portal.pem;
    access_log /var/log/nginx/portal.access.log combined;
    error_log /var/log/nginx/portal.error.log warn;
}
"""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.exact_commands["/usr/sbin/nginx -T"] = (0, nginx_dump, "")
        # Error log is readable with known mtime; access log stat is DENIED
        host.write_fixture_file(
            "/var/log/nginx/portal.error.log",
            "2026/10/27 06:50:00 [warn] sample\n",
            mtime=datetime(2026, 10, 27, 6, 50, 0, tzinfo=UTC),
        )
        host.write_fixture_file("/var/log/nginx/portal.access.log", "secret\n")
        host.denied_stat_paths.add("/var/log/nginx/portal.access.log")

        reader = host.make_reader()

        # 1. insp.web_sites confirms active site & web tag
        sites_res = await executor.execute("insp.web_sites", {}, reader, _ctx(), role="inspector")
        assert isinstance(sites_res, Observation)
        assert len(sites_res.data) == 1
        site = sites_res.data[0]
        assert site["site"] == "portal.example.ru"
        assert site["server_type"] == "nginx"
        assert site["domains"] == ["portal.example.ru", "www.portal.example.ru"]
        assert site["root"] == "/var/www/portal"
        assert site["ssl_certificate"] == "/etc/ssl/certs/portal.pem"

        # 2. insp.web_logs preserves denied access log path with unknown freshness + warning
        logs_res = await executor.execute("insp.web_logs", {}, reader, _ctx(), role="inspector")
        assert isinstance(logs_res, Observation)
        by_path = {str(item["path"]): item for item in logs_res.data}

        access_entry = by_path["/var/log/nginx/portal.access.log"]
        assert access_entry["kind"] == "access"
        assert access_entry["site"] == "portal.example.ru"
        assert access_entry["mtime"] is None
        assert access_entry["readable"] is False
        assert access_entry["freshness_known"] is False
        assert any("portal.access.log" in w and "свежесть" in w.lower() for w in logs_res.warnings)

        error_entry = by_path["/var/log/nginx/portal.error.log"]
        assert error_entry["kind"] == "error"
        assert error_entry["exists"] is True
        assert error_entry["readable"] is True
        assert error_entry["mtime"] == "2026-10-27T06:50:00Z"
        assert error_entry["freshness_known"] is True
        assert host.write_operations == []


async def test_insp_hardware_gpu_absent_vs_unchecked() -> None:
    """insp.hardware distinguishes confirmed GPU absence (gpu_present=False) from unavailable probes (None + warning)."""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.write_fixture_file(
            "/proc/cpuinfo",
            "processor\t: 0\nmodel name\t: AMD EPYC 7763\n\nprocessor\t: 1\nmodel name\t: AMD EPYC 7763\n",
        )
        host.write_fixture_file("/proc/meminfo", "MemTotal:       4096000 kB\nSwapTotal:      1048576 kB\n")
        host.exact_commands["/usr/bin/lsblk -J -b -o NAME,SIZE,TYPE,MODEL,ROTA,MOUNTPOINT"] = (
            0,
            json.dumps({"blockdevices": [{"name": "vda", "size": 42949672960, "type": "disk", "model": "VirtIO", "rota": False}]}),
            "",
        )
        host.exact_commands["/usr/bin/lspci"] = (
            0,
            "00:02.0 VGA compatible controller: Red Hat, Inc. Virtio 1.0 GPU\n",
            "",
        )
        host.exact_commands["/usr/bin/systemd-detect-virt"] = (0, "kvm\n", "")
        reader = host.make_reader()

        # Confirmed absent GPU (lspci ran and found only virtual display, nvidia-smi absent)
        res = await executor.execute("insp.hardware", {}, reader, _ctx(), role="inspector")
        assert isinstance(res, Observation)
        hw = res.data[0]
        assert hw["cpu_cores"] == 2
        assert hw["cpu_model"] == "AMD EPYC 7763"
        assert hw["mem_total_bytes"] == 4096000 * 1024
        assert hw["gpu_present"] is False
        assert hw["gpus"] == []
        assert hw["virtualization"] == "kvm"
        assert res.warnings == []

        # Now simulate neither lspci nor nvidia-smi available -> gpu_present=None + warning
        host.exact_commands.pop("/usr/bin/lspci")
        res_unknown = await executor.execute("insp.hardware", {}, reader, _ctx(), role="inspector")
        assert isinstance(res_unknown, Observation)
        assert res_unknown.data[0]["gpu_present"] is None
        assert any("GPU" in w for w in res_unknown.warnings)


async def test_insp_os_packages_unsupported_markers() -> None:
    """insp.os_packages detects OS, kernel, package categories, and unsupported:1c / unsupported:db markers."""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.write_fixture_file(
            "/etc/os-release",
            'PRETTY_NAME="Ubuntu 22.04.5 LTS"\nID=ubuntu\nVERSION_ID="22.04"\n',
        )
        host.exact_commands["/usr/bin/uname -r"] = (0, "5.15.0-119-generic\n", "")
        host.exact_commands["/usr/bin/dpkg-query -W '-f=${Package}\t${Version}\n'"] = (
            0,
            (
                "nginx\t1.18.0-6ubuntu14.5\n"
                "postgresql-15\t15.8-1\n"
                "1c-enterprise-8.3.24-server\t8.3.24-1548\n"
                "borgbackup\t1.2.0-1\n"
                "bash\t5.1-6ubuntu1\n"
            ),
            "",
        )
        reader = host.make_reader()

        res = await executor.execute("insp.os_packages", {}, reader, _ctx(), role="inspector")
        assert isinstance(res, Observation)
        row = res.data[0]
        assert row["os_name"] == "Ubuntu 22.04.5 LTS"
        assert row["kernel"] == "5.15.0-119-generic"
        assert row["total_packages"] == 5
        assert row["unsupported_markers"] == ["unsupported:1c", "unsupported:db"]
        groups = row["package_groups"]
        assert isinstance(groups, dict)
        assert "nginx=1.18.0-6ubuntu14.5" in groups["web"]  # type: ignore[operator]
        assert "postgresql-15=15.8-1" in groups["db"]  # type: ignore[operator]
        assert "1c-enterprise-8.3.24-server=8.3.24-1548" in groups["1c"]  # type: ignore[operator]


async def test_insp_services_stopped_and_ports_hidden_owners() -> None:
    """insp.services_processes separates stopped vs active services; insp.ports warns when process owners are hidden."""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.exact_commands[
            "/usr/bin/systemctl list-units --type=service --all --no-pager --no-legend --plain"
        ] = (
            0,
            (
                "nginx.service loaded active running A high performance web server\n"
                "postgresql.service loaded inactive dead PostgreSQL RDBMS\n"
            ),
            "",
        )
        host.exact_commands["/usr/bin/ps -eo pid=,ppid=,user=,stat=,comm=,args= --no-headers"] = (
            0,
            "101 1 www-data S nginx nginx: worker process\n",
            "",
        )
        host.exact_commands["/usr/bin/ss -tulnpH"] = (
            0,
            (
                'tcp LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=101,fd=6))\n'
                "tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\n"
            ),
            "",
        )
        reader = host.make_reader()

        svc_res = await executor.execute("insp.services_processes", {}, reader, _ctx(), role="inspector")
        assert isinstance(svc_res, Observation)
        services = {item["name"]: item for item in svc_res.data if item["kind"] == "service"}
        assert services["nginx.service"]["running"] is True
        assert services["postgresql.service"]["running"] is False
        assert services["postgresql.service"]["active_state"] == "inactive"

        ports_res = await executor.execute("insp.ports", {}, reader, _ctx(), role="inspector")
        assert isinstance(ports_res, Observation)
        by_port = {item["port"]: item for item in ports_res.data}
        assert by_port[443]["process"] == "nginx"
        assert by_port[443]["pid"] == 101
        assert by_port[22]["process"] is None
        assert any("владельц" in w.lower() for w in ports_res.warnings)


async def test_insp_volumes_scheduler_backup_docker_and_rights() -> None:
    """Verify insp.volumes, insp.scheduler, insp.backup_jobs, insp.docker_containers, and insp.account_rights."""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        # Volumes without network mounts -> confirmed has_network_volumes=False
        host.exact_commands["/usr/bin/df -B1 -P -T"] = (
            0,
            (
                "Filesystem Type 1B-blocks Used Available Capacity Mounted on\n"
                "/dev/vda1 ext4 40000000000 10000000000 30000000000 25% /\n"
            ),
            "",
        )
        host.write_fixture_file("/proc/mounts", "/dev/vda1 / ext4 rw,relatime 0 0\n")

        # Scheduler with cron backup job + denied user spool
        host.write_fixture_file(
            "/etc/cron.d/pg-backup",
            "0 2 * * * postgres /usr/bin/pg_dump -Fc mydb -f /backup/pg/mydb.dump\n",
        )
        host.mkdir("/var/spool/cron/crontabs")
        host.denied_listdir_paths.add("/var/spool/cron/crontabs")
        host.exact_commands[
            "/usr/bin/systemctl list-timers --all --no-pager --no-legend --plain"
        ] = (0, "", "")

        # Docker Engine: first empty, then denied
        host.exact_commands["/usr/bin/docker ps -a --no-trunc --format '{{json .}}'"] = (0, "", "")

        # Account rights fixtures
        host.write_fixture_file("/etc/os-release", "ID=ubuntu\n")
        host.write_fixture_file("/etc/ssh/sshd_config", "PermitRootLogin no\n")
        host.write_fixture_file("/var/log/syslog", "line\n")
        host.denied_open_paths.add("/var/log/syslog")
        host_step = ("/usr/local/libexec/stackhand-h05-probe", "apply", "host")
        host.allow_sudo_step(host_step)

        reader = host.make_reader()

        # 1. insp.volumes
        vol_res = await executor.execute("insp.volumes", {}, reader, _ctx(), role="inspector")
        assert isinstance(vol_res, Observation)
        assert vol_res.data[0]["mountpoint"] == "/"
        assert vol_res.data[0]["is_network"] is False
        assert vol_res.data[0]["has_network_volumes"] is False

        # 2. insp.scheduler (partial: cron.d read, spool denied -> warning)
        sched_res = await executor.execute("insp.scheduler", {}, reader, _ctx(), role="inspector")
        assert isinstance(sched_res, Observation)
        assert len(sched_res.data) == 1
        assert sched_res.data[0]["schedule"] == "0 2 * * *"
        assert any("crontabs" in w for w in sched_res.warnings)

        # 3. insp.backup_jobs recognizes pg_dump and /backup/pg/mydb.dump
        bkp_res = await executor.execute("insp.backup_jobs", {}, reader, _ctx(), role="inspector")
        assert isinstance(bkp_res, Observation)
        assert len(bkp_res.data) == 1
        assert bkp_res.data[0]["tool"] == "pg_dump"
        assert bkp_res.data[0]["target_path"] == "/backup/pg/mydb.dump"

        # 4. insp.docker_containers: empty Engine -> data=[], warnings=[]
        dock_empty = await executor.execute("insp.docker_containers", {}, reader, _ctx(), role="inspector")
        assert isinstance(dock_empty, Observation)
        assert dock_empty.data == []
        assert dock_empty.warnings == []

        # 5. insp.docker_containers: permission denied on socket -> infra/permission-denied
        host.exact_commands["/usr/bin/docker ps -a --no-trunc --format '{{json .}}'"] = (
            1,
            "",
            "permission denied while trying to connect to the Docker daemon socket\n",
        )
        dock_denied = await executor.execute("insp.docker_containers", {}, reader, _ctx(), role="inspector")
        assert isinstance(dock_denied, HandleError)
        assert dock_denied.code == "infra"
        assert dock_denied.subcode == "permission-denied"

        # 6. insp.account_rights checks read-only access and sudo policies without running install
        policies = ProfileInstallPolicies(host=InstallPolicy((host_step,)))
        rights_res = await executor.execute(
            "insp.account_rights",
            {},
            reader,
            _ctx(install_policies=policies),
            role="inspector",
        )
        assert isinstance(rights_res, Observation)
        by_op = {str(item["operation"]): item for item in rights_res.data}
        assert by_op["read:/etc/os-release"]["allowed"] is True
        assert by_op["read:/var/log/syslog"]["allowed"] is False
        assert by_op["install:host"]["allowed"] is True
        assert host.write_operations == []


async def test_insp_edge_cases_network_volume_empty_scheduler_apache_and_docker_gpu() -> None:
    """Verify network volumes, empty scheduler + no backup warning, SFTP nginx/Apache fallback, and Docker GPU mounts."""
    executor = HandleExecutor()
    apache_vhost = (
        "<VirtualHost *:443>\n"
        "    ServerName billing.example.ru\n"
        "    ServerAlias www.billing.example.ru\n"
        "    DocumentRoot /var/www/billing\n"
        "    SSLCertificateFile /etc/ssl/billing.crt\n"
        "    CustomLog /var/log/apache2/billing.access.log combined\n"
        "    ErrorLog /var/log/apache2/billing.error.log\n"
        "</VirtualHost>\n"
    )
    gpu_inspect = json.dumps(
        {
            "Id": "gpu1234567890",
            "Name": "/ml-runner",
            "Mounts": [{"Type": "volume", "Source": "models", "Destination": "/models", "RW": False}],
            "HostConfig": {
                "DeviceRequests": [{"Driver": "nvidia", "Count": 1, "Capabilities": [["gpu"]]}],
                "Devices": [],
            },
        }
    )

    async with FixtureHost() as host:
        host.exact_commands["/usr/bin/df -B1 -P -T"] = (
            0,
            (
                "Filesystem Type 1B-blocks Used Available Capacity Mounted on\n"
                "/dev/vda1 ext4 40000000000 10000000000 30000000000 25% /\n"
                "10.0.0.5:/export/backups nfs4 100000000000 20000000000 80000000000 20% /mnt/nas\n"
            ),
            "",
        )
        host.write_fixture_file(
            "/proc/mounts",
            "/dev/vda1 / ext4 rw 0 0\n10.0.0.5:/export/backups /mnt/nas nfs4 rw 0 0\n",
        )
        host.write_fixture_file("/etc/crontab", "# empty crontab\n")
        host.exact_commands[
            "/usr/bin/systemctl list-timers --all --no-pager --no-legend --plain"
        ] = (0, "", "")
        # nginx -T fails -> falls back cleanly to Apache /etc/apache2/sites-enabled/*
        host.exact_commands["/usr/sbin/nginx -T"] = (1, "", "nginx: permission denied\n")
        host.write_fixture_file("/etc/apache2/sites-enabled/billing.conf", apache_vhost)

        # Docker container with GPU DeviceRequests & mounts
        host.exact_commands["/usr/bin/docker ps -a --no-trunc --format '{{json .}}'"] = (
            0,
            json.dumps(
                {
                    "ID": "gpu1234567890",
                    "Names": "ml-runner",
                    "Image": "ml/infer:v1",
                    "Status": "Up 1 hour",
                    "State": "running",
                }
            )
            + "\n",
            "",
        )
        host.exact_commands["/usr/bin/docker inspect --format '{{json .}}' -- gpu1234567890"] = (
            0,
            gpu_inspect + "\n",
            "",
        )

        reader = host.make_reader()

        vol_res = await executor.execute("insp.volumes", {}, reader, _ctx(), role="inspector")
        assert isinstance(vol_res, Observation)
        by_mp = {str(r["mountpoint"]): r for r in vol_res.data}
        assert by_mp["/"]["is_network"] is False
        assert by_mp["/mnt/nas"]["is_network"] is True
        assert by_mp["/mnt/nas"]["has_network_volumes"] is True

        sched_empty = await executor.execute("insp.scheduler", {}, reader, _ctx(), role="inspector")
        assert isinstance(sched_empty, Observation)
        assert sched_empty.data == []
        assert sched_empty.warnings == []

        bkp_empty = await executor.execute("insp.backup_jobs", {}, reader, _ctx(), role="inspector")
        assert isinstance(bkp_empty, Observation)
        assert bkp_empty.data == []
        assert bkp_empty.warnings

        apache_res = await executor.execute("insp.web_sites", {}, reader, _ctx(), role="inspector")
        assert isinstance(apache_res, Observation)
        assert len(apache_res.data) == 1
        assert apache_res.data[0]["server_type"] == "apache"
        assert apache_res.data[0]["site"] == "billing.example.ru"
        assert apache_res.data[0]["ssl_certificate"] == "/etc/ssl/billing.crt"

        gpu_res = await executor.execute("insp.docker_containers", {}, reader, _ctx(), role="inspector")
        assert isinstance(gpu_res, Observation)
        assert gpu_res.data[0]["name"] == "ml-runner"
        assert gpu_res.data[0]["gpu_devices"] == ["driver=nvidia count=1"]
        mounts = gpu_res.data[0]["mounts"]
        assert isinstance(mounts, list) and len(mounts) == 1
        assert host.write_operations == []


async def test_h_p10_apache_log_dir_expansion_unquoted_and_quoted() -> None:
    """H-P10: Apache CustomLog/ErrorLog expand ${APACHE_LOG_DIR} -> /var/log/apache2 for both unquoted and quoted paths."""
    from stackhand.handles.inspection import _parse_apache_config

    apache_conf = (
        "<VirtualHost *:8080>\n"
        "    ServerName 1c-pub.local\n"
        "    DocumentRoot /var/www/1c\n"
        "    CustomLog ${APACHE_LOG_DIR}/1c-access.log combined\n"
        "    ErrorLog ${APACHE_LOG_DIR}/1c-error.log\n"
        '    CustomLog "${APACHE_LOG_DIR}/1c-quoted-access.log" combined\n'
        '    ErrorLog "${APACHE_LOG_DIR}/1c-quoted-error.log"\n'
        "    CustomLog '${APACHE_LOG_DIR}/1c-single-access.log' combined\n"
        "    CustomLog /dev/null combined\n"
        "    CustomLog ${UNKNOWN_VAR}/ignored.log combined\n"
        "</VirtualHost>\n"
    )

    sites, logs = _parse_apache_config(apache_conf, "/etc/apache2/sites-enabled/1c.conf")
    assert len(sites) == 1
    assert sites[0]["site"] == "1c-pub.local"
    assert sites[0]["access_logs"] == [
        "/var/log/apache2/1c-access.log",
        "/var/log/apache2/1c-quoted-access.log",
        "/var/log/apache2/1c-single-access.log",
    ]
    assert sites[0]["error_logs"] == [
        "/var/log/apache2/1c-error.log",
        "/var/log/apache2/1c-quoted-error.log",
    ]
    assert logs == [
        {"site": "1c-pub.local", "kind": "access", "path": "/var/log/apache2/1c-access.log"},
        {"site": "1c-pub.local", "kind": "access", "path": "/var/log/apache2/1c-quoted-access.log"},
        {"site": "1c-pub.local", "kind": "access", "path": "/var/log/apache2/1c-single-access.log"},
        {"site": "1c-pub.local", "kind": "error", "path": "/var/log/apache2/1c-error.log"},
        {"site": "1c-pub.local", "kind": "error", "path": "/var/log/apache2/1c-quoted-error.log"},
    ]

    # End-to-end via insp.web_logs over read-only SFTP
    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.write_fixture_file("/etc/apache2/sites-enabled/1c.conf", apache_conf)
        host.write_fixture_file(
            "/var/log/apache2/1c-access.log",
            '127.0.0.1 - - [27/Oct/2026:06:30:00 +0000] "GET / HTTP/1.1" 200 42\n',
            mtime=datetime(2026, 10, 27, 6, 30, 0, tzinfo=UTC),
        )
        host.write_fixture_file(
            "/var/log/apache2/1c-error.log",
            "[Tue Oct 27 06:31:00 2026] [error] sample\n",
            mtime=datetime(2026, 10, 27, 6, 31, 0, tzinfo=UTC),
        )
        reader = host.make_reader()

        res_logs = await executor.execute("insp.web_logs", {}, reader, _ctx(), role="inspector")
        assert isinstance(res_logs, Observation)
        by_path = {str(item["path"]): item for item in res_logs.data}
        assert by_path["/var/log/apache2/1c-access.log"]["kind"] == "access"
        assert by_path["/var/log/apache2/1c-access.log"]["exists"] is True
        assert by_path["/var/log/apache2/1c-access.log"]["site"] == "1c-pub.local"
        assert by_path["/var/log/apache2/1c-error.log"]["kind"] == "error"
        assert by_path["/var/log/apache2/1c-error.log"]["exists"] is True
        assert host.write_operations == []

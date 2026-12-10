"""H09 + Type B of H11/H12 tests (H-P2-T08..T11 and all 10 one-shot/excerpt handles)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from stackhand.handles import (
    HandleError,
    HandleExecutor,
    HostRuntimeContext,
    Observation,
    WebAccessLogConfig,
    WebTargetConfig,
)
from stackhand.handles.validation import INVALID_PARAM_MESSAGES

from ._ssh_fixture import FixtureHost, generate_test_cert_pem

FIXED_NOW = datetime(2026, 10, 27, 7, 0, 0, tzinfo=UTC)


def _ctx(**kwargs: object) -> HostRuntimeContext:
    kwargs.setdefault("cpu_sample_interval_s", 0.0)
    kwargs.setdefault("clock", lambda: FIXED_NOW)
    return HostRuntimeContext(**kwargs)  # type: ignore[arg-type]


async def test_h_p2_t08_now_resources_cpu_delta_mem_and_processes() -> None:
    """H-P2-T08: host.now_resources computes exact CPU % from two /proc/stat snapshots, memory %, and top processes."""
    # Snapshot 1: user=100, nice=0, sys=50, idle=800, iowait=50, irq=0, softirq=0, steal=0 -> total=1000, idle=850
    # Snapshot 2: user=140, nice=0, sys=70, idle=910, iowait=80, irq=0, softirq=0, steal=0 -> total=1200, idle=990
    # Delta: total_delta = 200, idle_delta = 140, busy = 60 -> exact cpu_pct = 100 * 60 / 200 = 30.0 %
    stat_1 = b"cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 50 0 25 400 25 0 0 0 0 0\n"
    stat_2 = b"cpu  140 0 70 910 80 0 0 0 0 0\ncpu0 70 0 35 455 40 0 0 0 0 0\n"
    meminfo = "MemTotal:       8000000 kB\nMemAvailable:   2000000 kB\n"  # exact 75.0 % used
    ps_out = "2042 worker 28.5 14.2 524288 app\n1011 nginx 1.2 0.8 16384 www-data\n"

    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.sequential_file_bytes["/proc/stat"] = [stat_1, stat_2]
        host.write_fixture_file("/proc/meminfo", meminfo)
        host.exact_commands[
            "/usr/bin/ps -eo pid=,comm=,%cpu=,%mem=,rss=,user= --sort=-%cpu --no-headers"
        ] = (0, ps_out, "")
        reader = host.make_reader()

        res = await executor.execute("host.now_resources", {}, reader, _ctx(), role="local", tags=("host",))
        assert isinstance(res, Observation)
        assert res.observed_at == "2026-10-27T07:00:00Z"
        assert res.warnings == []
        assert res.truncated is False

        row = res.data[0]
        assert row["cpu_pct"] == 30.0
        assert row["mem_pct"] == 75.0
        assert row["mem_total_bytes"] == 8000000 * 1024
        assert row["mem_available_bytes"] == 2000000 * 1024
        assert row["mem_used_bytes"] == 6000000 * 1024
        assert row["top_process"] == "worker"
        procs = row["top_processes"]
        assert isinstance(procs, list)
        assert isinstance(procs[0], dict)
        assert procs[0]["pid"] == 2042
        assert procs[0]["rss_bytes"] == 524288 * 1024
        # Single SSH session used for both /proc/stat samples, /proc/meminfo, and ps
        assert len(host.auth_attempts) == 1
        assert host.write_operations == []


async def test_now_resources_partial_degradation_warning() -> None:
    """When one metric part fails while others succeed, host.now_resources returns available measurements + warning."""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.write_fixture_file("/proc/stat", "cpu  100 0 50 800 50 0 0 0\n")
        host.denied_open_paths.add("/proc/stat")
        host.write_fixture_file("/proc/meminfo", "MemTotal:       4000000 kB\nMemAvailable:   1000000 kB\n")
        host.exact_commands[
            "/usr/bin/ps -eo pid=,comm=,%cpu=,%mem=,rss=,user= --sort=-%cpu --no-headers"
        ] = (0, "100 python3 10.0 5.0 65536 app\n", "")
        reader = host.make_reader()

        res = await executor.execute("host.now_resources", {}, reader, _ctx(), role="local", tags=("host",))
        assert isinstance(res, Observation)
        assert res.data[0]["cpu_pct"] is None
        assert res.data[0]["mem_pct"] == 75.0
        assert res.data[0]["top_process"] == "python3"
        assert any("/proc/stat" in w for w in res.warnings)


async def test_now_inventory_sections() -> None:
    """host.now_inventory returns requested section and preserves confirmed GPU absence."""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.write_fixture_file("/proc/cpuinfo", "processor\t: 0\nmodel name\t: Intel Xeon\n")
        host.write_fixture_file("/proc/meminfo", "MemTotal: 2048000 kB\nSwapTotal: 0 kB\n")
        host.exact_commands["/usr/bin/lsblk -J -b -o NAME,SIZE,TYPE,MODEL,ROTA,MOUNTPOINT"] = (
            0,
            json.dumps({"blockdevices": []}),
            "",
        )
        host.exact_commands["/usr/bin/lspci"] = (0, "00:00.0 Host bridge: Intel\n", "")
        host.exact_commands["/usr/bin/systemd-detect-virt"] = (1, "none\n", "")
        host.write_fixture_file("/etc/os-release", 'PRETTY_NAME="Debian 12"\nID=debian\nVERSION_ID="12"\n')
        host.exact_commands["/usr/bin/uname -r"] = (0, "6.1.0-25-amd64\n", "")
        host.exact_commands["/usr/bin/dpkg-query -W '-f=${Package}\t${Version}\n'"] = (
            0,
            "nginx\t1.22.1\n",
            "",
        )
        reader = host.make_reader()

        hw_res = await executor.execute(
            "host.now_inventory", {"section": "hardware"}, reader, _ctx(), role="local", tags=("host",)
        )
        assert isinstance(hw_res, Observation)
        assert hw_res.data[0]["section"] == "hardware"
        assert hw_res.data[0]["gpu_present"] is False
        assert hw_res.data[0]["virtualization"] == "none"

        os_res = await executor.execute(
            "host.now_inventory", {"section": "os"}, reader, _ctx(), role="local", tags=("host",)
        )
        assert isinstance(os_res, Observation)
        assert os_res.data[0]["os_name"] == "Debian 12"
        assert os_res.data[0]["kernel"] == "6.1.0-25-amd64"

        all_res = await executor.execute(
            "host.now_inventory", {"section": "all"}, reader, _ctx(), role="local", tags=("host",)
        )
        assert isinstance(all_res, Observation)
        assert all_res.data[0]["section"] == "all"
        assert set(all_res.data[0].keys()) == {"section", "hardware", "os", "packages"}


async def test_path_size_dir_partial_and_file_invalid_param() -> None:
    """host.path_size measures nested dir, handles unreadable subtree with partial warning, rejects regular file with canonical invalid-param."""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.write_fixture_file("/data/a.bin", b"x" * 1000)
        host.write_fixture_file("/data/sub/b.bin", b"y" * 2500)
        host.mkdir("/data/locked")
        host.denied_listdir_paths.add("/data/locked")
        reader = host.make_reader()

        # 1. Directory with unreadable nested subtree -> partial=True + warning + accurate sum of readable files
        res_dir = await executor.execute(
            "host.path_size", {"path": "/data"}, reader, _ctx(), role="local", tags=("host",)
        )
        assert isinstance(res_dir, Observation)
        row = res_dir.data[0]
        assert row["path"] == "/data"
        assert row["size_bytes"] == 3500
        assert row["file_count"] == 2
        assert row["partial"] is True
        largest = row["largest_files"]
        assert isinstance(largest, list)
        assert isinstance(largest[0], dict)
        assert largest[0]["path"] == "/data/sub/b.bin"
        assert largest[0]["size_bytes"] == 2500
        assert any("/data/locked" in w for w in res_dir.warnings)

        # 2. Regular file passed to host.path_size -> exact canonical invalid-param ("тип каталога")
        res_file = await executor.execute(
            "host.path_size", {"path": "/data/a.bin"}, reader, _ctx(), role="local", tags=("host",)
        )
        assert isinstance(res_file, HandleError)
        assert res_file.code == "invalid-param"
        assert res_file.comment == INVALID_PARAM_MESSAGES["path_not_dir"].comment
        assert res_file.example == INVALID_PARAM_MESSAGES["path_not_dir"].example

        # 3. Missing directory -> infra/source-missing
        res_missing = await executor.execute(
            "host.path_size", {"path": "/no/such/dir"}, reader, _ctx(), role="local", tags=("host",)
        )
        assert isinstance(res_missing, HandleError)
        assert res_missing.code == "infra"
        assert res_missing.subcode == "source-missing"


async def test_host_log_excerpt_window_filter_and_dir_invalid_param() -> None:
    """host.log_excerpt enforces [start, end), literal filter, max_lines, zero-match lines=[], and rejects directory with canonical invalid-param."""
    executor = HandleExecutor()
    window = {"start": "2026-10-27T06:00:00Z", "end": "2026-10-27T07:00:00Z"}
    log_content = (
        "2026-10-27T05:59:59Z ERROR before window\n"
        "2026-10-27T06:00:00Z ERROR exact start included\n"
        "2026-10-27T06:15:00Z INFO unrelated line\n"
        "2026-10-27T06:30:00Z ERROR middle match\n"
        "2026-10-27T07:00:00Z ERROR exact end excluded\n"
    )

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/app.log", log_content)
        host.mkdir("/var/log/a_dir")
        reader = host.make_reader()

        # 1. Exact [start, end) + literal filter + max_lines=1 -> truncated=True
        res = await executor.execute(
            "host.log_excerpt",
            {"filter": "ERROR", "window": window, "max_lines": 1, "path": "/var/log/app.log"},
            reader,
            _ctx(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res, Observation)
        assert res.truncated is True
        assert res.data == [
            {
                "source": "/var/log/app.log",
                "window": window,
                "lines": ["2026-10-27T06:00:00Z ERROR exact start included"],
            }
        ]

        # 2. Full coverage with 0 matches -> lines=[], truncated=False
        res_empty = await executor.execute(
            "host.log_excerpt",
            {"filter": "CRITICAL", "window": window, "max_lines": 10, "path": "/var/log/app.log"},
            reader,
            _ctx(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_empty, Observation)
        assert res_empty.truncated is False
        assert res_empty.data == [{"source": "/var/log/app.log", "window": window, "lines": []}]

        # 3. Empty string filter matches all lines inside [start, end)
        res_all = await executor.execute(
            "host.log_excerpt",
            {"filter": "", "window": window, "max_lines": 10, "path": "/var/log/app.log"},
            reader,
            _ctx(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_all, Observation)
        assert len(res_all.data[0]["lines"]) == 3  # type: ignore[arg-type]
        assert res_all.truncated is False

        # 4. Directory passed as path -> exact canonical invalid-param ("тип журнала")
        res_dir = await executor.execute(
            "host.log_excerpt",
            {"filter": "", "window": window, "max_lines": 10, "path": "/var/log/a_dir"},
            reader,
            _ctx(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_dir, HandleError)
        assert res_dir.code == "invalid-param"
        assert res_dir.comment == INVALID_PARAM_MESSAGES["path_not_log"].comment

        # 5. Reversed window checked BEFORE SSH even when path doesn't exist
        host.reset_audit()
        res_bad_win = await executor.execute(
            "host.log_excerpt",
            {
                "filter": "",
                "window": {"start": "2026-10-27T07:00:00Z", "end": "2026-10-27T06:00:00Z"},
                "max_lines": 5,
                "path": "/nonexistent.log",
            },
            reader,
            _ctx(),
            role="local",
            tags=("host",),
        )
        assert isinstance(res_bad_win, HandleError)
        assert res_bad_win.code == "invalid-param"
        assert host.auth_attempts == []


async def test_web_now_probe_measured_failure_vs_infra() -> None:
    """web.now_probe treats HTTP 502 / target timeout as Observation data; missing curl is infra/source-missing."""
    executor = HandleExecutor()
    targets = (
        WebTargetConfig(target_id="portal-main", url="https://portal.example.ru/health", site="portal"),
        WebTargetConfig(target_id="shop-api", url="https://shop.example.ru/api", site="shop"),
        WebTargetConfig(target_id="down-site", url="https://down.example.ru/", site="down"),
    )

    async with FixtureHost() as host:
        host.exact_commands[
            "/usr/bin/curl -sS -o /dev/null -w '%{http_code}\t%{time_total}\n' --max-time 10 -- https://portal.example.ru/health"
        ] = (0, "200\t0.042\n", "")
        host.exact_commands[
            "/usr/bin/curl -sS -o /dev/null -w '%{http_code}\t%{time_total}\n' --max-time 10 -- https://shop.example.ru/api"
        ] = (0, "502\t0.185\n", "")
        host.exact_commands[
            "/usr/bin/curl -sS -o /dev/null -w '%{http_code}\t%{time_total}\n' --max-time 10 -- https://down.example.ru/"
        ] = (7, "000\t0.003\n", "curl: (7) Failed to connect to down.example.ru port 443: Connection refused\n")
        reader = host.make_reader()

        res = await executor.execute(
            "web.now_probe", {}, reader, _ctx(web_targets=targets), role="local", tags=("host", "web")
        )
        assert isinstance(res, Observation)
        by_target = {str(item["target"]): item for item in res.data}
        assert by_target["portal-main"]["ok"] is True
        assert by_target["portal-main"]["http_status"] == 200
        assert by_target["portal-main"]["latency_ms"] == 42.0

        assert by_target["shop-api"]["ok"] is False
        assert by_target["shop-api"]["http_status"] == 502
        assert by_target["shop-api"]["latency_ms"] == 185.0

        assert by_target["down-site"]["ok"] is False
        assert by_target["down-site"]["http_status"] is None
        assert "Connection refused" in str(by_target["down-site"]["error"])

        # Missing curl binary -> infra/source-missing (cannot execute probe itself)
        host.exact_commands.clear()
        res_missing = await executor.execute(
            "web.now_probe", {}, reader, _ctx(web_targets=targets[:1]), role="local", tags=("host", "web")
        )
        assert isinstance(res_missing, HandleError)
        assert res_missing.code == "infra"
        assert res_missing.subcode == "source-missing"


async def test_h_p2_t09_web_access_excerpt_multisite_filter_max_lines_and_budget() -> None:
    """H-P2-T09: multi-site web.access_excerpt with literal ' 5' filter, global max_lines, denied site warning, and token truncation."""
    executor = HandleExecutor()
    window = {"start": "2026-10-27T06:00:00Z", "end": "2026-10-27T07:00:00Z"}

    portal_log = (
        '10.0.0.1 - - [27/Oct/2026:06:05:00 +0000] "GET /item502 HTTP/1.1" 200 123\n'
        '10.0.0.1 - - [27/Oct/2026:06:10:00 +0000] "GET /checkout HTTP/1.1" 502 512\n'
        '10.0.0.2 - - [27/Oct/2026:06:30:00 +0000] "POST /pay HTTP/1.1" 504 0\n'
    )
    shop_log = (
        '10.0.0.3 - - [27/Oct/2026:06:20:00 +0000] "GET /cart HTTP/1.1" 500 256\n'
        '10.0.0.4 - - [27/Oct/2026:06:40:00 +0000] "GET /api HTTP/1.1" 503 128\n'
    )

    logs = (
        WebAccessLogConfig(path="/var/log/nginx/portal.access.log", site="portal"),
        WebAccessLogConfig(path="/var/log/nginx/shop.access.log", site="shop"),
        WebAccessLogConfig(path="/var/log/nginx/admin.access.log", site="admin"),
    )

    async with FixtureHost() as host:
        host.write_fixture_file("/var/log/nginx/portal.access.log", portal_log)
        host.write_fixture_file("/var/log/nginx/shop.access.log", shop_log)
        host.write_fixture_file("/var/log/nginx/admin.access.log", "denied\n")
        host.denied_open_paths.add("/var/log/nginx/admin.access.log")
        reader = host.make_reader()

        # 1. Global max_lines=2 across 2 readable sites + 1 denied site
        res = await executor.execute(
            "web.access_excerpt",
            {"filter": " 5", "window": window, "max_lines": 2},
            reader,
            _ctx(web_access_logs=logs),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res, Observation)
        assert res.truncated is True
        assert res.observed_at == "2026-10-27T07:00:00Z"
        assert any("admin" in w for w in res.warnings)

        by_site = {str(item["site"]): item for item in res.data}
        assert set(by_site.keys()) == {"portal", "shop"}
        # Only the 2 earliest lines globally across both sites were kept: 06:10 (portal) and 06:20 (shop)
        assert by_site["portal"]["source"] == "/var/log/nginx/portal.access.log"
        assert by_site["portal"]["window"] == window
        assert by_site["portal"]["lines"] == [
            '10.0.0.1 - - [27/Oct/2026:06:10:00 +0000] "GET /checkout HTTP/1.1" 502 512'
        ]
        assert by_site["shop"]["lines"] == [
            '10.0.0.3 - - [27/Oct/2026:06:20:00 +0000] "GET /cart HTTP/1.1" 500 256'
        ]
        # Verify literal space in " 5" excluded "/item502" with HTTP 200
        for entry in res.data:
            entry_lines = entry["lines"]
            assert isinstance(entry_lines, list)
            assert all("/item502" not in str(line) for line in entry_lines)

        # 2. Token budget truncation triggers truncated=True while keeping whole lines & source metadata
        res_budget = await executor.execute(
            "web.access_excerpt",
            {"filter": " 5", "window": window, "max_lines": 100},
            reader,
            _ctx(
                web_access_logs=logs[:2],
                count_tokens=lambda s: len(s.encode("utf-8")),
                token_limit=420,
            ),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_budget, Observation)
        assert res_budget.truncated is True
        assert len(res_budget.wire().encode("utf-8")) <= 420
        assert all(isinstance(entry["source"], str) and isinstance(entry["window"], dict) for entry in res_budget.data)


async def test_web_access_excerpt_zero_matches_and_all_denied() -> None:
    """Full coverage with 0 matches returns lines=[], truncated=False; all unreadable logs return infra/permission-denied."""
    executor = HandleExecutor()
    window = {"start": "2026-10-27T06:00:00Z", "end": "2026-10-27T07:00:00Z"}
    logs = (WebAccessLogConfig(path="/var/log/nginx/portal.access.log", site="portal"),)

    async with FixtureHost() as host:
        host.write_fixture_file(
            "/var/log/nginx/portal.access.log",
            '10.0.0.1 - - [27/Oct/2026:06:10:00 +0000] "GET /ok HTTP/1.1" 200 10\n',
        )
        reader = host.make_reader()

        res_zero = await executor.execute(
            "web.access_excerpt",
            {"filter": " 5", "window": window, "max_lines": 10},
            reader,
            _ctx(web_access_logs=logs),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_zero, Observation)
        assert res_zero.truncated is False
        assert res_zero.warnings == []
        assert res_zero.data == [
            {
                "source": "/var/log/nginx/portal.access.log",
                "site": "portal",
                "window": window,
                "lines": [],
            }
        ]

        # All logs denied -> HandleError(infra/permission-denied)
        host.denied_open_paths.add("/var/log/nginx/portal.access.log")
        res_denied = await executor.execute(
            "web.access_excerpt",
            {"filter": " 5", "window": window, "max_lines": 10},
            reader,
            _ctx(web_access_logs=logs),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_denied, HandleError)
        assert res_denied.code == "infra"
        assert res_denied.subcode == "permission-denied"


async def test_docker_now_containers_and_log_excerpt_ambiguity() -> None:
    """docker.now_containers handles empty Engine & containers; docker.log_excerpt handles ambiguity, [start, end), and missing container."""
    executor = HandleExecutor()
    window = {"start": "2026-10-27T06:00:00Z", "end": "2026-10-27T07:00:00Z"}

    async with FixtureHost() as host:
        # 1. Empty Engine -> data=[]
        host.exact_commands["/usr/bin/docker ps -a --no-trunc --format '{{json .}}'"] = (0, "", "")
        reader = host.make_reader()
        empty_res = await executor.execute(
            "docker.now_containers", {}, reader, _ctx(), role="local", tags=("host", "docker")
        )
        assert isinstance(empty_res, Observation)
        assert empty_res.data == []

        # 2. Populated containers
        host.exact_commands["/usr/bin/docker ps -a --no-trunc --format '{{json .}}'"] = (
            0,
            json.dumps(
                {
                    "ID": "abcdef1234567890",
                    "Names": "acc-api",
                    "Image": "acc/api:1.4",
                    "Status": "Up 3 hours",
                    "State": "running",
                }
            )
            + "\n",
            "",
        )
        res_list = await executor.execute(
            "docker.now_containers", {}, reader, _ctx(), role="local", tags=("host", "docker")
        )
        assert isinstance(res_list, Observation)
        assert res_list.data == [
            {
                "id": "abcdef1234567890",
                "name": "acc-api",
                "image": "acc/api:1.4",
                "status": "Up 3 hours",
                "state": "running",
            }
        ]

        # 3. docker.log_excerpt: single container match, nanosecond RFC3339 timestamps, strict [start, end)
        host.exact_commands["/usr/bin/docker inspect --format '{{.Id}}\t{{.Name}}' -- acc-api"] = (
            0,
            "abcdef1234567890\t/acc-api\n",
            "",
        )
        host.exact_commands[
            "/usr/bin/docker logs --timestamps --since 2026-10-27T06:00:00Z --until 2026-10-27T07:00:00Z -- abcdef1234567890"
        ] = (
            0,
            (
                "2026-10-27T06:10:00.123456789Z timeout talking to db\n"
                "2026-10-27T07:00:00.000000000Z timeout exact end must be excluded\n"
            ),
            "2026-10-27T06:05:00.500000000Z stderr timeout warning\n",
        )
        res_logs = await executor.execute(
            "docker.log_excerpt",
            {"filter": "timeout", "window": window, "max_lines": 10, "container": "acc-api"},
            reader,
            _ctx(),
            role="local",
            tags=("host", "docker"),
        )
        assert isinstance(res_logs, Observation)
        assert res_logs.truncated is False
        assert res_logs.data == [
            {
                "source": "acc-api",
                "window": window,
                "lines": [
                    "2026-10-27T06:05:00.500000000Z stderr timeout warning",
                    "2026-10-27T06:10:00.123456789Z timeout talking to db",
                ],
            }
        ]

        # 4. Ambiguous prefix reported by Docker Engine -> exact canonical invalid-param ("контейнер")
        host.exact_commands["/usr/bin/docker inspect --format '{{.Id}}\t{{.Name}}' -- abc"] = (
            1,
            "",
            "Error: Multiple IDs found with provided prefix: abc\n",
        )
        res_amb = await executor.execute(
            "docker.log_excerpt",
            {"filter": "timeout", "window": window, "max_lines": 10, "container": "abc"},
            reader,
            _ctx(),
            role="local",
            tags=("host", "docker"),
        )
        assert isinstance(res_amb, HandleError)
        assert res_amb.code == "invalid-param"
        assert res_amb.comment == INVALID_PARAM_MESSAGES["container_ambiguous"].comment
        assert res_amb.example == INVALID_PARAM_MESSAGES["container_ambiguous"].example

        # 5. Missing container -> infra/source-missing
        host.exact_commands["/usr/bin/docker inspect --format '{{.Id}}\t{{.Name}}' -- ghost"] = (
            1,
            "",
            "Error: No such object: ghost\n",
        )
        res_missing = await executor.execute(
            "docker.log_excerpt",
            {"filter": "timeout", "window": window, "max_lines": 10, "container": "ghost"},
            reader,
            _ctx(),
            role="local",
            tags=("host", "docker"),
        )
        assert isinstance(res_missing, HandleError)
        assert res_missing.code == "infra"
        assert res_missing.subcode == "source-missing"


async def test_h_p2_t10_cert_expiry_boundaries_and_leaf_chain() -> None:
    """H-P2-T10: real X.509 PEM chain uses ONLY leaf cert; verifies as_of == not_after, 7d=604800s, not_yet_valid, expired floor days, and separate observed_at."""
    leaf_nb = datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC)
    leaf_na = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    # Intermediate cert in chain has MUCH later expiry — must be ignored!
    ca_nb = datetime(2020, 1, 1, 0, 0, 0, tzinfo=UTC)
    ca_na = datetime(2035, 1, 1, 0, 0, 0, tzinfo=UTC)

    leaf_pem = generate_test_cert_pem("portal.example.ru", leaf_nb, leaf_na)
    ca_pem = generate_test_cert_pem("Example Intermediate CA", ca_nb, ca_na)
    fullchain_pem = leaf_pem + b"\n" + ca_pem

    read_time = datetime(2026, 11, 1, 9, 30, 0, tzinfo=UTC)
    executor = HandleExecutor()

    async with FixtureHost() as host:
        host.write_fixture_file("/etc/ssl/certs/portal-fullchain.pem", fullchain_pem)
        reader = host.make_reader()
        ctx = HostRuntimeContext(
            https_sites={"portal": "/etc/ssl/certs/portal-fullchain.pem"},
            clock=lambda: read_time,
        )

        # 1. Exact H-P2-T10 boundary: as_of == not_after -> validity="valid", remaining_seconds=0, remaining_days=0, observed_at != as_of
        res_eq = await executor.execute(
            "web.cert_expiry",
            {"site": "portal", "as_of": "2026-12-15T12:00:00Z"},
            reader,
            ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_eq, Observation)
        assert res_eq.observed_at == "2026-11-01T09:30:00Z"
        assert res_eq.data == [
            {
                "site": "portal",
                "not_before": "2026-10-01T12:00:00Z",
                "not_after": "2026-12-15T12:00:00Z",
                "as_of": "2026-12-15T12:00:00Z",
                "remaining_seconds": 0,
                "remaining_days": 0,
                "validity": "valid",
            }
        ]

        # 2. Canon example: 8 Dec 12:00 UTC -> 604800 s, 7 days, valid
        res_7d = await executor.execute(
            "web.cert_expiry",
            {"site": "portal", "as_of": "2026-12-08T12:00:00Z"},
            reader,
            ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_7d, Observation)
        assert res_7d.data[0]["remaining_seconds"] == 604800
        assert res_7d.data[0]["remaining_days"] == 7
        assert res_7d.data[0]["validity"] == "valid"

        # 3. Before not_before -> not_yet_valid
        res_early = await executor.execute(
            "web.cert_expiry",
            {"site": "portal", "as_of": "2026-10-01T11:59:59Z"},
            reader,
            ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_early, Observation)
        assert res_early.data[0]["validity"] == "not_yet_valid"

        # 4. 1 second after not_after -> expired, remaining_seconds=-1, remaining_days=-1 (floor division!)
        res_exp = await executor.execute(
            "web.cert_expiry",
            {"site": "portal", "as_of": "2026-12-15T12:00:01Z"},
            reader,
            ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_exp, Observation)
        assert res_exp.data[0]["validity"] == "expired"
        assert res_exp.data[0]["remaining_seconds"] == -1
        assert res_exp.data[0]["remaining_days"] == -1

        # 5. Timezone offset conversion: 2026-12-15T15:00:00+03:00 == 2026-12-15T12:00:00Z
        res_tz = await executor.execute(
            "web.cert_expiry",
            {"site": "portal", "as_of": "2026-12-15T15:00:00+03:00"},
            reader,
            ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_tz, Observation)
        assert res_tz.data[0]["remaining_seconds"] == 0
        assert res_tz.data[0]["validity"] == "valid"
        assert res_tz.data[0]["as_of"] == "2026-12-15T15:00:00+03:00"


async def test_h_p2_t10_cert_expiry_errors_and_empty_catalog() -> None:
    """web.cert_expiry: unknown site -> pre-SSH invalid-param; empty catalog -> data=[]; missing/denied cert -> infra."""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.write_fixture_file("/etc/ssl/certs/denied.pem", "x")
        host.denied_open_paths.add("/etc/ssl/certs/denied.pem")
        reader = host.make_reader()

        # 1. Empty HTTPS catalog on host with no Nginx/Apache HTTPS configs -> data=[], zero writes
        res_empty = await executor.execute(
            "web.cert_expiry", {}, reader, _ctx(https_sites={}), role="local", tags=("host", "web")
        )
        assert isinstance(res_empty, Observation)
        assert res_empty.data == []
        assert host.write_operations == []

        # 2. Unknown site against non-empty configured catalog -> canonical invalid-param ("сайт") BEFORE SSH
        attempts_before_unknown = len(host.auth_attempts)
        res_unknown = await executor.execute(
            "web.cert_expiry",
            {"site": "ghost"},
            reader,
            _ctx(https_sites={"portal": "/etc/ssl/certs/portal.pem"}),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_unknown, HandleError)
        assert res_unknown.code == "invalid-param"
        assert res_unknown.comment == INVALID_PARAM_MESSAGES["site_unknown"].comment
        assert len(host.auth_attempts) == attempts_before_unknown

        # 3. Configured site with missing certificate file -> infra/source-missing
        res_missing = await executor.execute(
            "web.cert_expiry",
            {"site": "portal"},
            reader,
            _ctx(https_sites={"portal": "/etc/ssl/certs/missing.pem"}),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_missing, HandleError)
        assert res_missing.code == "infra"
        assert res_missing.subcode == "source-missing"

        # 4. Configured site with permission-denied cert -> infra/permission-denied
        res_denied = await executor.execute(
            "web.cert_expiry",
            {"site": "portal"},
            reader,
            _ctx(https_sites={"portal": "/etc/ssl/certs/denied.pem"}),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_denied, HandleError)
        assert res_denied.code == "infra"
        assert res_denied.subcode == "permission-denied"


async def test_h_p2_t11_ssh_access_permitted_undetermined_and_revoked() -> None:
    """H-P2-T11: host.ssh_access without login history: Anna->permitted, Boris->undetermined with reason, revoked/locked/nologin excluded."""
    executor = HandleExecutor()
    sshd_t = (
        "permitrootlogin no\n"
        "pubkeyauthentication yes\n"
        "passwordauthentication no\n"
        "allowgroups sshusers\n"
        "authorizedkeysfile .ssh/authorized_keys\n"
    )
    passwd = (
        "root:x:0:0:root:/root:/bin/bash\n"
        "daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin\n"
        "anna:x:1001:1001:Anna:/home/anna:/bin/bash\n"
        "boris:x:1002:1002:Boris:/home/boris:/bin/bash\n"
        "igor:x:1003:1003:Igor Locked:/home/igor:/bin/bash\n"
        "olga:x:1004:1004:Olga NotInGroup:/home/olga:/bin/bash\n"
        "petr:x:1005:1005:Petr NoKeys:/home/petr:/bin/bash\n"
    )
    groups = "root:x:0:\nsshusers:x:2000:anna,boris,igor,petr\n"
    shadow = (
        "root:*:19000:0:99999:7:::\n"
        "anna:*:19000:0:99999:7:::\n"
        "boris:*:19000:0:99999:7:::\n"
        "igor:!$6$locked:19000:0:99999:7:::\n"
        "olga:*:19000:0:99999:7:::\n"
        "petr:*:19000:0:99999:7:::\n"
    )

    async with FixtureHost() as host:
        host.exact_commands["/usr/sbin/sshd -T"] = (0, sshd_t, "")
        host.write_fixture_file("/etc/passwd", passwd)
        host.write_fixture_file("/etc/group", groups)
        host.write_fixture_file("/etc/shadow", shadow)
        host.write_fixture_file(
            "/home/anna/.ssh/authorized_keys",
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestAnnaKey anna@workstation\n",
        )
        host.write_fixture_file(
            "/home/boris/.ssh/authorized_keys",
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestBorisKey boris@laptop\n",
        )
        host.denied_open_paths.add("/home/boris/.ssh/authorized_keys")
        # Igor still has an authorized_keys file on disk, but his account is locked (!) -> must be excluded!
        host.write_fixture_file(
            "/home/igor/.ssh/authorized_keys",
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestIgorKey igor@old\n",
        )
        # Olga has keys, but is not in AllowGroups sshusers -> must be excluded!
        host.write_fixture_file(
            "/home/olga/.ssh/authorized_keys",
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestOlgaKey olga@pc\n",
        )
        # Petr is in sshusers, unlocked, PasswordAuthentication no, and has no authorized_keys -> excluded!
        reader = host.make_reader()

        res = await executor.execute("host.ssh_access", {}, reader, _ctx(), role="local", tags=("host",))
        assert isinstance(res, Observation)
        assert res.observed_at == "2026-10-27T07:00:00Z"

        by_acc = {str(item["account"]): item for item in res.data}
        assert set(by_acc.keys()) == {"anna", "boris"}
        assert by_acc["anna"]["status"] == "permitted"
        assert "publickey" in str(by_acc["anna"]["basis"])
        assert by_acc["boris"]["status"] == "undetermined"
        assert "/home/boris/.ssh/authorized_keys" in str(by_acc["boris"]["basis"])
        # Boundary warning about local OS / PAM / LDAP scope must be present
        assert any("PAM" in w or "LDAP" in w for w in res.warnings)


async def test_h_p2_t11_ssh_access_all_denied_and_policy_denied() -> None:
    """host.ssh_access: all local accounts denied -> data=[]; unreadable SSH policy -> infra/permission-denied."""
    executor = HandleExecutor()
    async with FixtureHost() as host:
        host.exact_commands["/usr/sbin/sshd -T"] = (
            0,
            "permitrootlogin no\npubkeyauthentication no\npasswordauthentication no\n",
            "",
        )
        host.write_fixture_file("/etc/passwd", "root:x:0:0:root:/root:/bin/bash\nanna:x:1001:1001::/home/anna:/bin/bash\n")
        host.write_fixture_file("/etc/group", "root:x:0:\n")
        host.write_fixture_file("/etc/shadow", "root:*:19000::::::\nanna:*:19000::::::\n")
        reader = host.make_reader()

        res_empty = await executor.execute("host.ssh_access", {}, reader, _ctx(), role="local", tags=("host",))
        assert isinstance(res_empty, Observation)
        assert res_empty.data == []

        # Denied SSH policy (both sshd -T and /etc/ssh/sshd_config denied) -> infra/permission-denied
        host.exact_commands["/usr/sbin/sshd -T"] = (1, "", "Permission denied\n")
        host.write_fixture_file("/etc/ssh/sshd_config", "PermitRootLogin no\n")
        host.denied_open_paths.add("/etc/ssh/sshd_config")

        res_denied = await executor.execute("host.ssh_access", {}, reader, _ctx(), role="local", tags=("host",))
        assert isinstance(res_denied, HandleError)
        assert res_denied.code == "infra"
        assert res_denied.subcode == "permission-denied"


async def test_oneshot_edge_cases_syslog_offset_multisite_cert_and_sshd_fallback() -> None:
    """Verify RFC 3164 syslog + non-UTC window, multi-site cert partial warning + omitted as_of, and sshd_config fallback with password auth."""
    executor = HandleExecutor()
    read_time = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    cert_pem = generate_test_cert_pem(
        "portal.example.ru",
        datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC),
    )

    async with FixtureHost() as host:
        # 1. RFC 3164 syslog lines with +03:00 window (09:00..10:00 +03:00 == 06:00..07:00 UTC)
        host.write_fixture_file(
            "/var/log/syslog",
            (
                "Oct 27 08:59:59 srv sshd[1]: Failed password\n"
                "Oct 27 09:15:00 srv sshd[2]: Failed password for admin\n"
                "Oct 27 10:00:00 srv sshd[3]: Failed password at exclusive end\n"
            ),
        )
        # 2. Multi-site cert: portal readable, shop denied -> partial Observation + warning, omitted as_of defaults to observed_at
        host.write_fixture_file("/etc/ssl/portal.pem", cert_pem)
        host.write_fixture_file("/etc/ssl/shop.pem", b"secret")
        host.denied_open_paths.add("/etc/ssl/shop.pem")

        # 3. sshd -T unavailable (permission denied), falls back to /etc/ssh/sshd_config with PasswordAuthentication yes
        host.exact_commands["/usr/sbin/sshd -T"] = (1, "", "Permission denied\n")
        host.write_fixture_file(
            "/etc/ssh/sshd_config",
            "PermitRootLogin no\nPubkeyAuthentication no\nPasswordAuthentication yes\n",
        )
        host.write_fixture_file("/etc/passwd", "dmitry:x:1010:1010::/home/dmitry:/bin/bash\n")
        host.write_fixture_file("/etc/group", "dmitry:x:1010:\n")
        host.write_fixture_file("/etc/shadow", "dmitry:$6$saltedhash:19000:0:99999:7:::\n")

        reader = host.make_reader()

        # Syslog with +03:00 offset
        sys_res = await executor.execute(
            "host.log_excerpt",
            {
                "filter": "Failed password",
                "window": {"start": "2026-10-27T09:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"},
                "max_lines": 10,
                "path": "/var/log/syslog",
            },
            reader,
            _ctx(),
            role="local",
            tags=("host",),
        )
        assert isinstance(sys_res, Observation)
        assert sys_res.data[0]["lines"] == ["Oct 27 09:15:00 srv sshd[2]: Failed password for admin"]

        # Multi-site cert with omitted site & as_of
        cert_res = await executor.execute(
            "web.cert_expiry",
            {},
            reader,
            HostRuntimeContext(
                https_sites={"portal": "/etc/ssl/portal.pem", "shop": "/etc/ssl/shop.pem"},
                clock=lambda: read_time,
            ),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(cert_res, Observation)
        assert len(cert_res.data) == 1
        assert cert_res.data[0]["site"] == "portal"
        assert cert_res.data[0]["as_of"] == "2026-12-08T12:00:00Z"
        assert cert_res.data[0]["remaining_days"] == 7
        assert any("shop" in w for w in cert_res.warnings)

        # sshd_config fallback + password auth permitted
        ssh_res = await executor.execute("host.ssh_access", {}, reader, _ctx(), role="local", tags=("host",))
        assert isinstance(ssh_res, Observation)
        assert len(ssh_res.data) == 1
        assert ssh_res.data[0]["account"] == "dmitry"
        assert ssh_res.data[0]["status"] == "permitted"
        assert "password" in str(ssh_res.data[0]["basis"])
        assert host.write_operations == []


async def test_h_p8_web_cert_expiry_autodiscovers_nginx_and_apache_when_context_empty() -> None:
    """H-P8: when ctx.https_sites is empty, web.cert_expiry auto-discovers Nginx/Apache TLS certs read-only."""
    executor = HandleExecutor()
    read_time = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    trade_cert = generate_test_cert_pem(
        "example-trade.ru",
        datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC),
    )
    shop_cert = generate_test_cert_pem(
        "shop.example.ru",
        datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC),
    )
    nginx_site_conf = """
server {
    listen 80;
    server_name example-trade.ru www.example-trade.ru;
    return 301 https://$host$request_uri;
}
server {
    listen 443 ssl default_server;
    server_name example-trade.ru www.example-trade.ru _;
    ssl_certificate /etc/nginx/ssl/example-trade.crt;
    ssl_certificate_key /etc/nginx/ssl/example-trade.key;
}
server {
    listen [::]:443 ssl;
    server_name example-trade.ru www.example-trade.ru;
    ssl_certificate /etc/nginx/ssl/example-trade.crt;
}
"""
    apache_site_conf = """
<VirtualHost *:443>
    ServerName shop.example.ru
    ServerAlias www.shop.example.ru
    SSLCertificateFile /etc/ssl/certs/shop.crt
</VirtualHost>
"""

    async with FixtureHost() as host:
        host.write_fixture_file("/etc/nginx/sites-enabled/example-trade.ru", nginx_site_conf)
        host.write_fixture_file("/etc/nginx/ssl/example-trade.crt", trade_cert)
        reader = host.make_reader()
        empty_ctx = HostRuntimeContext(https_sites={}, clock=lambda: read_time)

        # 1. Omitted site discovers example-trade.ru cleanly (deduplicated to 1 row, 1 SSH session)
        attempts_0 = len(host.auth_attempts)
        res_all = await executor.execute(
            "web.cert_expiry", {}, reader, empty_ctx, role="local", tags=("host", "web")
        )
        assert isinstance(res_all, Observation)
        assert len(host.auth_attempts) == attempts_0 + 1
        assert len(res_all.data) == 1
        row = res_all.data[0]
        assert row["site"] == "example-trade.ru"
        assert row["remaining_days"] == 12
        assert row["remaining_seconds"] == 12 * 86400
        assert row["validity"] == "valid"
        assert res_all.observed_at == "2026-12-08T12:00:00Z"

        # 2. Explicit primary server_name succeeds via HandleExecutor (not rejected pre-SSH!)
        res_primary = await executor.execute(
            "web.cert_expiry",
            {"site": "example-trade.ru"},
            reader,
            empty_ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_primary, Observation)
        assert len(res_primary.data) == 1
        assert res_primary.data[0]["site"] == "example-trade.ru"
        assert res_primary.data[0]["remaining_days"] == 12

        # 3. Explicit alias server_name resolves to canonical site_id
        res_alias = await executor.execute(
            "web.cert_expiry",
            {"site": "www.example-trade.ru"},
            reader,
            empty_ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_alias, Observation)
        assert len(res_alias.data) == 1
        assert res_alias.data[0]["site"] == "example-trade.ru"

        # 4. Unknown site returns canonical invalid-param citing a real discovered site in example
        res_unknown = await executor.execute(
            "web.cert_expiry",
            {"site": "unknown.invalid"},
            reader,
            empty_ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_unknown, HandleError)
        assert res_unknown.code == "invalid-param"
        assert res_unknown.comment == INVALID_PARAM_MESSAGES["site_unknown"].comment
        assert "example-trade.ru" in res_unknown.example

        # 5. Adding Apache HTTPS vhost is discovered alongside Nginx in sorted canonical order
        host.write_fixture_file("/etc/apache2/sites-enabled/shop.conf", apache_site_conf)
        host.write_fixture_file("/etc/ssl/certs/shop.crt", shop_cert)
        res_both = await executor.execute(
            "web.cert_expiry", {}, reader, empty_ctx, role="local", tags=("host", "web")
        )
        assert isinstance(res_both, Observation)
        assert [r["site"] for r in res_both.data] == ["example-trade.ru", "shop.example.ru"]
        assert res_both.data[1]["remaining_days"] == 7
        assert res_both.data[1]["validity"] == "valid"

        res_apache_alias = await executor.execute(
            "web.cert_expiry",
            {"site": "www.shop.example.ru"},
            reader,
            empty_ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_apache_alias, Observation)
        assert len(res_apache_alias.data) == 1
        assert res_apache_alias.data[0]["site"] == "shop.example.ru"
        assert host.write_operations == []


async def test_h_p8_web_cert_expiry_autodiscovery_http_only_returns_empty() -> None:
    """H-P8: HTTP-only Nginx config (no ssl_certificate) returns data=[] and canonical unknown-site error."""
    executor = HandleExecutor()
    read_time = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    http_only_conf = """
server {
    listen 80 default_server;
    server_name plain.example.ru;
    root /var/www/html;
}
"""
    async with FixtureHost() as host:
        host.write_fixture_file("/etc/nginx/sites-enabled/plain.conf", http_only_conf)
        reader = host.make_reader()
        empty_ctx = HostRuntimeContext(https_sites={}, clock=lambda: read_time)

        res_empty = await executor.execute(
            "web.cert_expiry", {}, reader, empty_ctx, role="local", tags=("host", "web")
        )
        assert isinstance(res_empty, Observation)
        assert res_empty.data == []

        res_unknown = await executor.execute(
            "web.cert_expiry",
            {"site": "plain.example.ru"},
            reader,
            empty_ctx,
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_unknown, HandleError)
        assert res_unknown.code == "invalid-param"
        assert res_unknown.comment == INVALID_PARAM_MESSAGES["site_unknown"].comment
        assert res_unknown.example == INVALID_PARAM_MESSAGES["site_unknown"].example
        assert host.write_operations == []


async def test_h_p10_web_now_probe_autodiscovery_nginx_apache_empty_and_explicit() -> None:
    """H-P10: web.now_probe auto-discovers local HTTP targets when ctx.web_targets is empty, preserves explicit targets & empty-host errors."""
    executor = HandleExecutor()
    nginx_conf = """
server {
    listen 80;
    listen [::]:80 default_server;
    server_name example-trade.ru www.example-trade.ru;
    return 301 https://$host$request_uri;
}
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name example-trade.ru www.example-trade.ru;
    ssl_certificate /etc/nginx/ssl/example-trade.crt;
}
"""
    apache_conf = """
<VirtualHost *:8080>
    ServerName 1c-pub.local
    DocumentRoot /var/www/1c
    CustomLog ${APACHE_LOG_DIR}/1c-access.log combined
</VirtualHost>
"""
    curl_80 = (
        "/usr/bin/curl -sS -o /dev/null -w '%{http_code}\t%{time_total}\n' --max-time 10 -- http://127.0.0.1:80/"
    )
    curl_8080 = (
        "/usr/bin/curl -sS -o /dev/null -w '%{http_code}\t%{time_total}\n' --max-time 10 -- http://127.0.0.1:8080/"
    )
    curl_443 = (
        "/usr/bin/curl -sS -o /dev/null -w '%{http_code}\t%{time_total}\n' --max-time 10 -- https://127.0.0.1:443/"
    )
    curl_8081 = (
        "/usr/bin/curl -sS -o /dev/null -w '%{http_code}\t%{time_total}\n' --max-time 10 -- http://127.0.0.1:8081/"
    )

    # 1. Nginx (:80 + [::]:80 + 443 ssl) -> probes ONLY http://127.0.0.1:80/ once in the same SSH session
    async with FixtureHost() as host:
        host.write_fixture_file("/etc/nginx/sites-enabled/example-trade.ru", nginx_conf)
        host.exact_commands[curl_80] = (0, "301\t0.015\n", "")
        reader = host.make_reader()

        attempts_before = len(host.auth_attempts)
        res_nginx = await executor.execute(
            "web.now_probe", {}, reader, _ctx(web_targets=()), role="local", tags=("host", "web")
        )
        assert isinstance(res_nginx, Observation)
        assert len(host.auth_attempts) == attempts_before + 1
        assert len(res_nginx.data) == 1
        row = res_nginx.data[0]
        assert row["site"] == "example-trade.ru"
        assert row["url"] == "http://127.0.0.1:80/"
        assert row["ok"] is True
        assert row["http_status"] == 301
        assert row["latency_ms"] == 15.0
        assert row["error"] is None
        curl_cmds = [cmd for cmd in host.commands if cmd.startswith("/usr/bin/curl")]
        assert curl_cmds == [curl_80]
        assert host.write_operations == []

        # 2. Explicit non-empty ctx.web_targets on the same host remains 100% unchanged (skips auto-discovery)
        explicit_url = "https://explicit.example.ru/healthz"
        curl_explicit = (
            f"/usr/bin/curl -sS -o /dev/null -w '%{{http_code}}\t%{{time_total}}\n' --max-time 10 -- {explicit_url}"
        )
        host.exact_commands[curl_explicit] = (0, "200\t0.020\n", "")
        host.reset_audit()
        res_explicit = await executor.execute(
            "web.now_probe",
            {},
            reader,
            _ctx(web_targets=(WebTargetConfig(target_id="explicit-id", url=explicit_url, site="explicit"),)),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_explicit, Observation)
        assert len(res_explicit.data) == 1
        assert res_explicit.data[0]["target"] == "explicit-id"
        assert res_explicit.data[0]["url"] == explicit_url
        assert res_explicit.data[0]["ok"] is True
        assert not any("nginx" in cmd for cmd in host.commands)

    # 3. Apache (<VirtualHost *:8080>) -> probes http://127.0.0.1:8080/
    async with FixtureHost() as host:
        host.write_fixture_file("/etc/apache2/sites-enabled/1c.conf", apache_conf)
        host.exact_commands[curl_8080] = (0, "200\t0.032\n", "")
        reader = host.make_reader()

        res_apache = await executor.execute(
            "web.now_probe", {}, reader, _ctx(web_targets=()), role="local", tags=("host", "web")
        )
        assert isinstance(res_apache, Observation)
        assert len(res_apache.data) == 1
        assert res_apache.data[0]["site"] == "1c-pub.local"
        assert res_apache.data[0]["url"] == "http://127.0.0.1:8080/"
        assert res_apache.data[0]["ok"] is True
        assert res_apache.data[0]["http_status"] == 200
        assert host.write_operations == []

    # 4. /etc/nginx/nginx.conf fallback (no sites-enabled) with 127.0.0.1:8081
    async with FixtureHost() as host:
        host.write_fixture_file(
            "/etc/nginx/nginx.conf",
            "http { server { listen 127.0.0.1:8081; server_name inline.local; } }\n",
        )
        host.exact_commands[curl_8081] = (0, "200\t0.011\n", "")
        reader = host.make_reader()

        res_fallback = await executor.execute(
            "web.now_probe", {}, reader, _ctx(web_targets=()), role="local", tags=("host", "web")
        )
        assert isinstance(res_fallback, Observation)
        assert len(res_fallback.data) == 1
        assert res_fallback.data[0]["site"] == "inline.local"
        assert res_fallback.data[0]["url"] == "http://127.0.0.1:8081/"
        assert res_fallback.data[0]["ok"] is True

    # 5. HTTPS-only host (no plain HTTP port) falls back to https://127.0.0.1:443/
    async with FixtureHost() as host:
        host.write_fixture_file(
            "/etc/nginx/sites-enabled/tls-only.conf",
            "server {\n    listen 443 ssl;\n    server_name secure.example.ru;\n    ssl_certificate /etc/ssl/s.crt;\n}\n",
        )
        host.exact_commands[curl_443] = (0, "200\t0.025\n", "")
        reader = host.make_reader()

        res_tls_only = await executor.execute(
            "web.now_probe", {}, reader, _ctx(web_targets=()), role="local", tags=("host", "web")
        )
        assert isinstance(res_tls_only, Observation)
        assert len(res_tls_only.data) == 1
        assert res_tls_only.data[0]["url"] == "https://127.0.0.1:443/"
        assert res_tls_only.data[0]["site"] == "secure.example.ru"

    # 6. Empty host with 0 web configs -> still returns infra/source-missing
    async with FixtureHost() as host:
        reader = host.make_reader()
        res_empty = await executor.execute(
            "web.now_probe", {}, reader, _ctx(web_targets=()), role="local", tags=("host", "web")
        )
        assert isinstance(res_empty, HandleError)
        assert res_empty.code == "infra"
        assert res_empty.subcode == "source-missing"
        assert host.write_operations == []


async def test_h_p10_web_access_excerpt_autodiscovery_nginx_apache_empty_and_explicit() -> None:
    """H-P10: web.access_excerpt auto-discovers Nginx + Apache (${APACHE_LOG_DIR}) access logs when ctx.web_access_logs is empty."""
    executor = HandleExecutor()
    window = {"start": "2026-10-27T06:00:00Z", "end": "2026-10-27T07:00:00Z"}

    nginx_conf = """
server {
    listen 80;
    server_name example-trade.ru;
    access_log /var/log/nginx/example-trade.access.log combined;
    error_log /var/log/nginx/example-trade.error.log warn;
}
server {
    listen 443 ssl;
    server_name example-trade.ru;
    ssl_certificate /etc/nginx/ssl/example-trade.crt;
    access_log /var/log/nginx/example-trade.access.log combined;
}
"""
    apache_conf = """
<VirtualHost *:8080>
    ServerName 1c-pub.local
    CustomLog ${APACHE_LOG_DIR}/1c-access.log combined
    ErrorLog ${APACHE_LOG_DIR}/1c-error.log
</VirtualHost>
"""
    nginx_access_lines = (
        '10.0.0.1 - - [27/Oct/2026:06:10:00 +0000] "GET /shop HTTP/1.1" 502 512\n'
        '10.0.0.2 - - [27/Oct/2026:06:15:00 +0000] "GET /ok HTTP/1.1" 200 64\n'
    )
    apache_access_lines = (
        '10.0.0.9 - - [27/Oct/2026:06:20:00 +0000] "POST /1c/ws HTTP/1.1" 500 128\n'
    )

    # 1. Nginx + Apache (${APACHE_LOG_DIR}) auto-discovery in a single SSH session, deduplicated by path
    async with FixtureHost() as host:
        host.write_fixture_file("/etc/nginx/sites-enabled/example-trade.ru", nginx_conf)
        host.write_fixture_file("/etc/apache2/sites-enabled/1c.conf", apache_conf)
        host.write_fixture_file("/var/log/nginx/example-trade.access.log", nginx_access_lines)
        host.write_fixture_file("/var/log/apache2/1c-access.log", apache_access_lines)
        reader = host.make_reader()

        attempts_before = len(host.auth_attempts)
        res = await executor.execute(
            "web.access_excerpt",
            {"filter": " 5", "window": window, "max_lines": 20},
            reader,
            _ctx(web_access_logs=()),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res, Observation)
        assert len(host.auth_attempts) == attempts_before + 1
        assert res.truncated is False
        assert len(res.data) == 2

        by_source = {str(entry["source"]): entry for entry in res.data}
        assert set(by_source.keys()) == {
            "/var/log/nginx/example-trade.access.log",
            "/var/log/apache2/1c-access.log",
        }
        assert by_source["/var/log/nginx/example-trade.access.log"]["site"] == "example-trade.ru"
        assert by_source["/var/log/nginx/example-trade.access.log"]["lines"] == [
            '10.0.0.1 - - [27/Oct/2026:06:10:00 +0000] "GET /shop HTTP/1.1" 502 512'
        ]
        assert by_source["/var/log/apache2/1c-access.log"]["site"] == "1c-pub.local"
        assert by_source["/var/log/apache2/1c-access.log"]["lines"] == [
            '10.0.0.9 - - [27/Oct/2026:06:20:00 +0000] "POST /1c/ws HTTP/1.1" 500 128'
        ]
        assert host.write_operations == []

        # 2. Explicit non-empty ctx.web_access_logs remains 100% unchanged (reads ONLY explicit path)
        host.write_fixture_file(
            "/var/log/custom/only-explicit.log",
            '10.0.0.5 - - [27/Oct/2026:06:25:00 +0000] "GET /explicit HTTP/1.1" 503 10\n',
        )
        host.reset_audit()
        res_explicit = await executor.execute(
            "web.access_excerpt",
            {"filter": " 5", "window": window, "max_lines": 20},
            reader,
            _ctx(web_access_logs=(WebAccessLogConfig(path="/var/log/custom/only-explicit.log", site="custom"),)),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_explicit, Observation)
        assert len(res_explicit.data) == 1
        assert res_explicit.data[0]["source"] == "/var/log/custom/only-explicit.log"
        assert res_explicit.data[0]["site"] == "custom"
        assert not any("nginx" in cmd for cmd in host.commands)

        # 3. Pre-SSH reversed window check still fails before SSH even with empty ctx.web_access_logs
        host.reset_audit()
        res_bad_win = await executor.execute(
            "web.access_excerpt",
            {
                "filter": " 5",
                "window": {"start": "2026-10-27T07:00:00Z", "end": "2026-10-27T06:00:00Z"},
                "max_lines": 10,
            },
            reader,
            _ctx(web_access_logs=()),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_bad_win, HandleError)
        assert res_bad_win.code == "invalid-param"
        assert host.auth_attempts == []

    # 4. Nginx global http-level access_log fallback in /etc/nginx/nginx.conf when site file omits access_log
    async with FixtureHost() as host:
        host.write_fixture_file(
            "/etc/nginx/sites-enabled/example-trade.ru",
            "server {\n    listen 80;\n    server_name example-trade.ru;\n}\n",
        )
        host.write_fixture_file(
            "/etc/nginx/nginx.conf",
            "http {\n    access_log /var/log/nginx/access.log;\n    include /etc/nginx/sites-enabled/*;\n}\n",
        )
        host.write_fixture_file(
            "/var/log/nginx/access.log",
            '10.0.0.7 - - [27/Oct/2026:06:40:00 +0000] "GET /global HTTP/1.1" 504 0\n',
        )
        reader = host.make_reader()

        res_global = await executor.execute(
            "web.access_excerpt",
            {"filter": " 5", "window": window, "max_lines": 10},
            reader,
            _ctx(web_access_logs=()),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_global, Observation)
        assert len(res_global.data) == 1
        assert res_global.data[0]["source"] == "/var/log/nginx/access.log"
        assert res_global.data[0]["site"] == "example-trade.ru"
        assert len(res_global.data[0]["lines"]) == 1  # type: ignore[arg-type]

    # 5. Empty host with 0 access logs -> still returns infra/source-missing
    async with FixtureHost() as host:
        reader = host.make_reader()
        res_empty = await executor.execute(
            "web.access_excerpt",
            {"filter": " 5", "window": window, "max_lines": 10},
            reader,
            _ctx(web_access_logs=()),
            role="local",
            tags=("host", "web"),
        )
        assert isinstance(res_empty, HandleError)
        assert res_empty.code == "infra"
        assert res_empty.subcode == "source-missing"
        assert host.write_operations == []

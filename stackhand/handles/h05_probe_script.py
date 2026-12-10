"""Generator for the root-owned Ubuntu 22.04 H05 probe script ``/usr/local/libexec/stackhand-h05-probe``.

The rendered script is pure Python 3.10+ stdlib (zero third-party runtime dependencies), enforces
root execution and exact validation of the 12 canonical ``(action, profile)`` pairs from
``docs/sources/attachments/H/stackhand-H05-probe-argv.json``, installs/configures official
InfluxData Telegraf for H05 timing probes, supports controlled root-owned fault injection
(``/run/stackhand-h05-fault-after-config``) for ``H-P3-T06``, and performs clean reverse-order
idempotent rollback restoring only resources created by the probe.
"""

from __future__ import annotations

from typing import Literal

from .probe import H05_MANIFEST_VERSION, H05_PROFILES, H05_TOOLKIT_VERSION, H05ProfileName

INFLUXDATA_GPG_KEY_URL = "https://repos.influxdata.com/influxdata-archive.key"
INFLUXDATA_GPG_FINGERPRINT = "24C975CBA61A024EE1B631787C3D57159FC2F927"
INFLUXDATA_KEYRING_PATH = "/etc/apt/keyrings/influxdata-archive.gpg"
INFLUXDATA_APT_LIST_PATH = "/etc/apt/sources.list.d/influxdata.list"
INFLUXDATA_APT_REPO_LINE = (
    f"deb [signed-by={INFLUXDATA_KEYRING_PATH}] https://repos.influxdata.com/debian stable main\n"
)

H05_STATE_PATH = "/var/lib/stackhand/h05-state.json"
H05_MANIFEST_PATH = "/etc/stackhand/probe-manifest.json"
H05_TELEGRAF_MAIN_CONF_PATH = "/etc/telegraf/telegraf.conf"
H05_TELEGRAF_DROPIN_PATH = "/etc/telegraf/telegraf.d/stackhand-h05.conf"
H05_COLLECTORS_DIR = "/usr/local/libexec/stackhand"
H05_FAULT_AFTER_CONFIG_MARKER = "/run/stackhand-h05-fault-after-config"

H05_WEB_SITES: tuple[tuple[str, str, str], ...] = (
    ("front", "http://127.0.0.1:18081/health", "/var/log/nginx/h05-front.access.log"),
    ("api", "http://127.0.0.1:18082/health", "/var/log/nginx/h05-api.access.log"),
)

_SCRIPT_TEMPLATE = r'''#!/usr/bin/env python3
"""Stackhand H05 clean-host installation & rollback probe entrypoint.

Contract:
- Must run as effective root (UID 0).
- Accepts strictly 2 positional arguments: <action> <profile> from the 12 exact
  combinations in docs/sources/attachments/H/stackhand-H05-probe-argv.json.
- Never accepts extra flags, shell strings, or environment variable path overrides.
- Leaves unrelated packages, nginx, Docker, evalbot, eval-seed, preexisting telegraf,
  and /usr/local/libexec/stackhand-h05-probe untouched during rollback.
"""

from __future__ import annotations

import glob
import grp
import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ALLOWED_PROFILES = ("host", "host-web", "host-docker", "host-web-docker")
ALLOWED_ACTIONS = ("check", "apply", "rollback")
ALLOWED_PAIRS = frozenset((a, p) for p in ALLOWED_PROFILES for a in ALLOWED_ACTIONS)

MANIFEST_VERSION = __MANIFEST_VERSION__
TOOLKIT_VERSION = __TOOLKIT_VERSION__
PINNED_TELEGRAF_VERSION = __PINNED_TELEGRAF_VERSION__

INFLUXDATA_GPG_KEY_URL = __INFLUXDATA_GPG_KEY_URL__
INFLUXDATA_GPG_FINGERPRINT = __INFLUXDATA_GPG_FINGERPRINT__
INFLUXDATA_KEYRING_PATH = __INFLUXDATA_KEYRING_PATH__
INFLUXDATA_APT_LIST_PATH = __INFLUXDATA_APT_LIST_PATH__
INFLUXDATA_APT_REPO_LINE = __INFLUXDATA_APT_REPO_LINE__

STATE_PATH = __H05_STATE_PATH__
MANIFEST_PATH = __H05_MANIFEST_PATH__
TELEGRAF_MAIN_CONF_PATH = __H05_TELEGRAF_MAIN_CONF_PATH__
TELEGRAF_DROPIN_PATH = __H05_TELEGRAF_DROPIN_PATH__
COLLECTORS_DIR = __H05_COLLECTORS_DIR__
LOG_DIR = "/var/log/stackhand"
FAULT_AFTER_CONFIG_MARKER = __H05_FAULT_AFTER_CONFIG_MARKER__
PROBE_SELF_PATH = "/usr/local/libexec/stackhand-h05-probe"

WEB_SITES = __H05_WEB_SITES__

PROFILE_SOURCES = {
    "host": (
        "cpu",
        "mem",
        "diskio",
        "process",
        "volumes",
        "dirs",
        "jobs",
        "services",
        "auth",
        "log_errors",
        "job_runs",
    ),
    "host-web": (
        "cpu",
        "mem",
        "diskio",
        "process",
        "volumes",
        "dirs",
        "jobs",
        "services",
        "auth",
        "log_errors",
        "job_runs",
        "web_probe",
        "web_errors",
    ),
    "host-docker": (
        "cpu",
        "mem",
        "diskio",
        "process",
        "volumes",
        "dirs",
        "jobs",
        "services",
        "auth",
        "log_errors",
        "job_runs",
        "container_resources",
        "container_events",
    ),
    "host-web-docker": (
        "cpu",
        "mem",
        "diskio",
        "process",
        "volumes",
        "dirs",
        "jobs",
        "services",
        "auth",
        "log_errors",
        "job_runs",
        "web_probe",
        "web_errors",
        "container_resources",
        "container_events",
    ),
}

TRACKED_PREEXISTING_PATHS = (
    "/etc/telegraf",
    "/etc/telegraf/telegraf.conf",
    "/etc/telegraf/telegraf.d",
    "/var/log/telegraf",
    "/etc/default/telegraf",
    "/var/lib/telegraf",
    INFLUXDATA_KEYRING_PATH,
    INFLUXDATA_APT_LIST_PATH,
    "/etc/stackhand",
    "/var/lib/stackhand",
    "/var/log/stackhand",
    COLLECTORS_DIR,
)


@dataclass
class CmdResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


def _default_run(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    input_bytes: bytes | None = None,
) -> CmdResult:
    proc = subprocess.run(
        argv,
        input=input_bytes,
        capture_output=True,
        check=False,
        env=env,
    )
    return CmdResult(
        returncode=proc.returncode,
        stdout=proc.stdout.decode("utf-8", errors="replace"),
        stderr=proc.stderr.decode("utf-8", errors="replace"),
    )


def _default_user_exists(name: str) -> bool:
    try:
        pwd.getpwnam(name)
        return True
    except KeyError:
        return False


def _default_group_exists(name: str) -> bool:
    try:
        grp.getgrnam(name)
        return True
    except KeyError:
        return False


def _default_user_groups(name: str) -> list[str]:
    groups: list[str] = []
    try:
        pw = pwd.getpwnam(name)
        primary = grp.getgrgid(pw.pw_gid).gr_name
        groups.append(primary)
    except KeyError:
        return []
    for gr in grp.getgrall():
        if name in gr.gr_mem and gr.gr_name not in groups:
            groups.append(gr.gr_name)
    return sorted(groups)


def _default_chown(fs_path: Path, user: str, group: str) -> None:
    try:
        uid = pwd.getpwnam(user).pw_uid
        gid = grp.getgrnam(group).gr_gid
        os.chown(fs_path, uid, gid)
    except (KeyError, PermissionError):
        pass


def _default_http_probe(url: str, timeout_s: float = 3.0) -> tuple[bool, int | None, str]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return True, int(resp.status), ""
    except urllib.error.HTTPError as exc:
        return True, int(exc.code), str(exc)
    except Exception as exc:  # noqa: BLE001
        return False, None, str(exc)


@dataclass
class ProbeRuntime:
    root: Path = field(default_factory=lambda: Path("/"))
    euid: int = field(default_factory=os.geteuid)
    runner: Callable[..., CmdResult] = _default_run
    user_exists_fn: Callable[[str], bool] = _default_user_exists
    group_exists_fn: Callable[[str], bool] = _default_group_exists
    user_groups_fn: Callable[[str], list[str]] = _default_user_groups
    chown_fn: Callable[[Path, str, str], None] = _default_chown
    http_probe_fn: Callable[[str, float], tuple[bool, int | None, str]] = _default_http_probe
    monotonic_fn: Callable[[], float] = time.monotonic

    def resolve(self, logical_path: str) -> Path:
        if self.root == Path("/"):
            return Path(logical_path)
        return self.root / logical_path.lstrip("/")

    def glob_logical(self, pattern: str) -> list[str]:
        if self.root == Path("/"):
            return sorted(glob.glob(pattern))
        mapped = str(self.root / pattern.lstrip("/"))
        matches: list[str] = []
        for hit in sorted(glob.glob(mapped)):
            rel = Path(hit).relative_to(self.root).as_posix()
            matches.append("/" + rel.lstrip("/"))
        return matches

    def run(
        self,
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
        input_bytes: bytes | None = None,
    ) -> CmdResult:
        return self.runner(argv, env=env, input_bytes=input_bytes)


def _installed_packages(rt: ProbeRuntime) -> dict[str, str]:
    res = rt.run(["dpkg-query", "-W", "-f=${Package}\t${Version}\t${Status}\n"])
    pkgs: dict[str, str] = {}
    if res.returncode != 0:
        return pkgs
    for line in res.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and "install ok installed" in parts[2]:
            pkgs[parts[0]] = parts[1]
    return pkgs


def _apt_cache_state(rt: ProbeRuntime) -> str:
    matches = rt.glob_logical("/var/cache/apt/archives/telegraf_*.deb")
    return "warm" if matches else "cold"


def _read_os_release(rt: ProbeRuntime) -> str:
    path = rt.resolve("/etc/os-release")
    if not path.is_file():
        return "unknown"
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip().strip('"')
    return "unknown"


def _write_file(
    rt: ProbeRuntime,
    logical_path: str,
    content: str,
    *,
    mode: int = 0o644,
    owner: str = "root",
    group: str = "root",
) -> None:
    target = rt.resolve(logical_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.h05.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.chmod(tmp_path, mode)
    rt.chown_fn(tmp_path, owner, group)
    os.replace(tmp_path, target)


def _ensure_dir(
    rt: ProbeRuntime,
    logical_path: str,
    *,
    mode: int = 0o755,
    owner: str = "root",
    group: str = "root",
) -> None:
    target = rt.resolve(logical_path)
    target.mkdir(parents=True, exist_ok=True)
    os.chmod(target, mode)
    rt.chown_fn(target, owner, group)


def _remove_path(rt: ProbeRuntime, logical_path: str) -> bool:
    if logical_path == PROBE_SELF_PATH:
        return False
    target = rt.resolve(logical_path)
    if not os.path.lexists(target):
        return False
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)
    return True


def _save_state(rt: ProbeRuntime, state: dict[str, Any]) -> None:
    _ensure_dir(rt, "/var/lib/stackhand", mode=0o755)
    _write_file(
        rt,
        STATE_PATH,
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        mode=0o644,
    )


def _load_state(rt: ProbeRuntime) -> dict[str, Any] | None:
    path = rt.resolve(STATE_PATH)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _render_dirs_collector() -> str:
    return """#!/usr/bin/env python3
import os
import stat
import sys
import time

DIRS = ("/var/log", "/etc/stackhand")


def esc_tag(val: str) -> str:
    return val.replace("\\\\", "\\\\\\\\").replace(",", "\\\\,").replace("=", "\\\\=").replace(" ", "\\\\ ")


def scan_dir(path: str):
    total_bytes = 0
    file_count = 0
    incomplete = False
    if not os.path.isdir(path):
        return 0, 0, True

    def on_err(_exc):
        nonlocal incomplete
        incomplete = True

    for root, _dirs, files in os.walk(path, followlinks=False, onerror=on_err):
        for fname in files:
            fpath = os.path.join(root, fname)
            try:
                st = os.lstat(fpath)
                if stat.S_ISREG(st.st_mode):
                    total_bytes += int(st.st_size)
                    file_count += 1
            except OSError:
                incomplete = True
    return total_bytes, file_count, incomplete


def main() -> int:
    ts_ns = int(time.time()) * 1_000_000_000
    for dpath in DIRS:
        if os.path.isdir(dpath):
            size_b, cnt, inc = scan_dir(dpath)
            inc_str = "true" if inc else "false"
            sys.stdout.write(
                f"dirs,dir={esc_tag(dpath)},kind=metric,src=dirs,v=__V__ "
                f"count={cnt}i,incomplete={inc_str},size_bytes={size_b}i {ts_ns}\\n"
            )
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
""".replace("__V__", TOOLKIT_VERSION)


def _render_jobs_collector() -> str:
    return """#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import time


def esc_field(val: str) -> str:
    return val.replace("\\\\", "\\\\\\\\").replace('"', '\\\\"').replace("\\n", " ")


def collect_jobs():
    jobs = []
    if os.path.isfile("/etc/crontab"):
        try:
            with open("/etc/crontab", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    s = line.strip()
                    if not s or s.startswith("#") or "=" in s.split()[0]:
                        continue
                    jobs.append({"source": "/etc/crontab", "entry": s[:120]})
        except OSError:
            pass
    for cdir in ("/etc/cron.d", "/etc/cron.hourly", "/etc/cron.daily", "/etc/cron.weekly", "/etc/cron.monthly"):
        if os.path.isdir(cdir):
            try:
                for name in sorted(os.listdir(cdir)):
                    if name.startswith("."):
                        continue
                    jobs.append({"source": cdir, "name": name})
            except OSError:
                pass
    proc = subprocess.run(
        ["systemctl", "list-timers", "--all", "--no-legend", "--no-pager"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            parts = line.split()
            for tok in parts:
                if tok.endswith(".timer"):
                    jobs.append({"source": "systemd-timer", "name": tok})
                    break
    return jobs


def main() -> int:
    jobs = collect_jobs()
    ts_ns = int(time.time()) * 1_000_000_000
    payload = esc_field(json.dumps(jobs[:50], ensure_ascii=False))
    sys.stdout.write(
        f'jobs,kind=snapshot,src=jobs,v=__V__ '
        f'jobs_count={len(jobs)}i,jobs_json="{payload}",snapshot_complete=true {ts_ns}\\n'
    )
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
""".replace("__V__", TOOLKIT_VERSION)


def _render_journal_events_collector() -> str:
    return """#!/usr/bin/env python3
import json
import select
import signal
import subprocess
import sys
import time

SOURCES = ("services", "auth", "log_errors", "job_runs")
RUNNING = True
CHILD_PROC = None


def _stop(_sig, _frame):
    global RUNNING
    RUNNING = False
    if CHILD_PROC is not None and CHILD_PROC.poll() is None:
        try:
            CHILD_PROC.terminate()
        except OSError:
            pass


def esc_field(val: str) -> str:
    return val.replace("\\\\", "\\\\\\\\").replace('"', '\\\\"').replace("\\n", " ")


def read_journal_cursor():
    proc = subprocess.run(
        ["journalctl", "--no-pager", "-n", "1", "--show-cursor", "-o", "json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    cursor = None
    for line in proc.stdout.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("{"):
            try:
                obj = json.loads(s)
                if isinstance(obj, dict) and obj.get("__CURSOR"):
                    cursor = str(obj["__CURSOR"])
            except json.JSONDecodeError:
                pass
        elif s.startswith("-- cursor:"):
            cursor = s.split(":", 1)[1].strip()
    return cursor or "eof"


def emit_open(position: str) -> None:
    ts_s = int(time.time())
    ts_ns = ts_s * 1_000_000_000
    pos_esc = esc_field(f"journald:{position}")
    for src in SOURCES:
        sys.stdout.write(
            f'coverage,kind=event,src={src},v=__V__ '
            f'record_class="coverage",state="open",from={ts_s}i,through={ts_s}i,position="{pos_esc}" '
            f"{ts_ns}\\n"
        )
    sys.stdout.flush()


def main() -> int:
    global CHILD_PROC
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    cursor = read_journal_cursor()
    if cursor is None:
        sys.stderr.write("h05-journal-events: unable to read systemd journal\\n")
        return 1

    emit_open(cursor)

    proc = subprocess.Popen(
        ["journalctl", "--follow", "--lines=0", "-o", "json"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    CHILD_PROC = proc
    try:
        while RUNNING and proc.poll() is None:
            if proc.stdout is None:
                time.sleep(0.2)
                continue
            ready, _, _ = select.select([proc.stdout], [], [], 0.2)
            if not ready:
                continue
            line = proc.stdout.readline()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            prio_raw = entry.get("PRIORITY")
            try:
                prio = int(prio_raw) if prio_raw is not None else 6
            except (TypeError, ValueError):
                prio = 6
            if prio <= 3:
                unit = esc_field(str(entry.get("_SYSTEMD_UNIT") or entry.get("SYSLOG_IDENTIFIER") or "system"))
                msg = esc_field(str(entry.get("MESSAGE") or "")[:200])
                ts_ns = int(time.time()) * 1_000_000_000
                sys.stdout.write(
                    f'log_error,kind=event,src=log_errors,v=__V__ '
                    f'priority={prio}i,unit="{unit}",message="{msg}" {ts_ns}\\n'
                )
                sys.stdout.flush()
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
""".replace("__V__", TOOLKIT_VERSION)


def _render_web_errors_collector() -> str:
    sites_literal = repr([(site, log_path) for site, _url, log_path in WEB_SITES])
    return """#!/usr/bin/env python3
import os
import re
import signal
import sys
import time

SITE_LOGS = __SITES__
STATUS_RE = re.compile(r'"\\s+(\\d{3})\\s+')
RUNNING = True


def _stop(_sig, _frame):
    global RUNNING
    RUNNING = False


def esc_field(val: str) -> str:
    return val.replace("\\\\", "\\\\\\\\").replace('"', '\\\\"').replace("\\n", " ")


def main() -> int:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    handles = []
    for site, path in SITE_LOGS:
        try:
            fh = open(path, "rb")
            st = os.fstat(fh.fileno())
            fh.seek(0, os.SEEK_END)
            pos = fh.tell()
            ts_s = int(time.time())
            ts_ns = ts_s * 1_000_000_000
            position = esc_field(f"file-{st.st_ino}@{pos}")
            sys.stdout.write(
                f'coverage,kind=event,site={site},src=web_errors,v=__V__ '
                f'record_class="coverage",state="open",from={ts_s}i,through={ts_s}i,position="{position}" '
                f"{ts_ns}\\n"
            )
            sys.stdout.flush()
            handles.append((site, path, fh))
        except OSError as exc:
            sys.stderr.write(f"h05-web-errors: failed to open {path}: {exc}\\n")

    try:
        while RUNNING:
            for site, _path, fh in handles:
                while True:
                    raw = fh.readline()
                    if not raw:
                        break
                    text = raw.decode("utf-8", errors="replace").strip()
                    m = STATUS_RE.search(text)
                    if m:
                        code = int(m.group(1))
                        if code >= 400:
                            ts_ns = int(time.time()) * 1_000_000_000
                            sys.stdout.write(
                                f'web_error,kind=event,site={site},src=web_errors,v=__V__ '
                                f'status={code}i,line="{esc_field(text[:200])}" {ts_ns}\\n'
                            )
                            sys.stdout.flush()
            time.sleep(0.5)
    finally:
        for _site, _path, fh in handles:
            fh.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
""".replace("__V__", TOOLKIT_VERSION).replace("__SITES__", sites_literal)


def _render_docker_events_collector() -> str:
    return """#!/usr/bin/env python3
import http.client
import json
import signal
import socket
import sys
import time

DOCKER_SOCK = "/var/run/docker.sock"
RUNNING = True


def _stop(_sig, _frame):
    global RUNNING
    RUNNING = False


def esc_field(val: str) -> str:
    return val.replace("\\\\", "\\\\\\\\").replace('"', '\\\\"').replace("\\n", " ")


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, sock_path: str, timeout: float = 5.0):
        super().__init__("localhost", timeout=timeout)
        self._sock_path = sock_path

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._sock_path)
        self.sock = s


def main() -> int:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    # 1. Verify Docker Engine responds to /_ping
    ping_conn = UnixHTTPConnection(DOCKER_SOCK, timeout=5.0)
    try:
        ping_conn.request("GET", "/_ping")
        ping_resp = ping_conn.getresponse()
        body = ping_resp.read()
        if ping_resp.status != 200 or b"OK" not in body:
            sys.stderr.write(f"h05-docker-events: unexpected /_ping status={ping_resp.status}\\n")
            return 1
    except OSError as exc:
        sys.stderr.write(f"h05-docker-events: cannot reach {DOCKER_SOCK}: {exc}\\n")
        return 1
    finally:
        ping_conn.close()

    # 2. Establish active /events subscription
    ev_conn = UnixHTTPConnection(DOCKER_SOCK, timeout=0.3)
    try:
        ev_conn.request("GET", "/events")
        resp = ev_conn.getresponse()
        if resp.status != 200:
            sys.stderr.write(f"h05-docker-events: /events subscription rejected status={resp.status}\\n")
            return 1

        ts_s = int(time.time())
        ts_ns = ts_s * 1_000_000_000
        position = esc_field(f"docker-events@{ts_s}")
        sys.stdout.write(
            f'coverage,kind=event,src=container_events,v=__V__ '
            f'record_class="coverage",state="open",from={ts_s}i,through={ts_s}i,position="{position}" '
            f"{ts_ns}\\n"
        )
        sys.stdout.flush()

        while RUNNING:
            try:
                raw = resp.fp.readline()
            except socket.timeout:
                continue
            except OSError:
                break
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(ev, dict) and ev.get("Type") == "container":
                cid = esc_field(str(ev.get("id") or ev.get("Actor", {}).get("ID") or ""))
                action = esc_field(str(ev.get("Action") or ev.get("status") or "unknown"))
                ts_ev = int(ev.get("time") or time.time())
                sys.stdout.write(
                    f'container_event,kind=event,src=container_events,v=__V__ '
                    f'action="{action}",container_id="{cid}" {ts_ev * 1_000_000_000}\\n'
                )
                sys.stdout.flush()
    finally:
        ev_conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
""".replace("__V__", TOOLKIT_VERSION)


def render_telegraf_main_conf() -> str:
    return """# Managed by Stackhand H05 probe (removed completely on rollback).
[agent]
  interval = "5s"
  round_interval = false
  metric_batch_size = 1000
  metric_buffer_limit = 10000
  collection_jitter = "0s"
  flush_interval = "2s"
  flush_jitter = "0s"
  precision = "1s"
  omit_hostname = false
"""


def render_telegraf_profile_conf(profile: str) -> str:
    sources = PROFILE_SOURCES[profile]
    blocks = [
        f"# Managed by Stackhand H05 probe (profile={profile}, manifest={MANIFEST_VERSION})",
        f"""[[inputs.cpu]]
  percpu = false
  totalcpu = true
  collect_cpu_time = false
  report_active = true
  [inputs.cpu.tags]
    kind = "metric"
    src = "cpu"
    v = "{TOOLKIT_VERSION}"
""",
        f"""[[inputs.mem]]
  [inputs.mem.tags]
    kind = "metric"
    src = "mem"
    v = "{TOOLKIT_VERSION}"
""",
        f"""[[inputs.diskio]]
  [inputs.diskio.tags]
    kind = "metric"
    src = "diskio"
    v = "{TOOLKIT_VERSION}"
""",
        f"""[[inputs.procstat]]
  pid_finder = "native"
  pattern = "."
  [inputs.procstat.tags]
    kind = "metric"
    src = "process"
    v = "{TOOLKIT_VERSION}"
""",
        f"""[[inputs.disk]]
  ignore_fs = ["tmpfs", "devtmpfs", "devfs", "iso9660", "overlay", "aufs", "squashfs"]
  [inputs.disk.tags]
    kind = "metric"
    src = "volumes"
    v = "{TOOLKIT_VERSION}"
""",
        f"""[[inputs.exec]]
  commands = ["{COLLECTORS_DIR}/h05-dirs.py"]
  timeout = "5s"
  data_format = "influx"
""",
        f"""[[inputs.exec]]
  commands = ["{COLLECTORS_DIR}/h05-jobs.py"]
  timeout = "5s"
  data_format = "influx"
""",
        f"""[[inputs.execd]]
  command = ["/usr/bin/python3", "-u", "{COLLECTORS_DIR}/h05-journal-events.py"]
  signal = "none"
  restart_delay = "5s"
  data_format = "influx"
""",
    ]

    if profile in ("host-web", "host-web-docker"):
        for site, url, _log_path in WEB_SITES:
            blocks.append(
                f"""[[inputs.http_response]]
  urls = ["{url}"]
  method = "GET"
  response_timeout = "5s"
  [inputs.http_response.tags]
    kind = "metric"
    src = "web_probe"
    v = "{TOOLKIT_VERSION}"
    target = "{site}"
    site = "{site}"
"""
            )
        blocks.append(
            f"""[[inputs.execd]]
  command = ["/usr/bin/python3", "-u", "{COLLECTORS_DIR}/h05-web-errors.py"]
  signal = "none"
  restart_delay = "5s"
  data_format = "influx"
"""
        )

    if profile in ("host-docker", "host-web-docker"):
        blocks.append(
            f"""[[inputs.docker]]
  endpoint = "unix:///var/run/docker.sock"
  gather_services = false
  perdevice_include = ["cpu", "blkio", "network"]
  total_include = ["cpu", "blkio", "network"]
  timeout = "5s"
  [inputs.docker.tags]
    kind = "metric"
    src = "container_resources"
    v = "{TOOLKIT_VERSION}"
"""
        )
        blocks.append(
            f"""[[inputs.execd]]
  command = ["/usr/bin/python3", "-u", "{COLLECTORS_DIR}/h05-docker-events.py"]
  signal = "none"
  restart_delay = "5s"
  data_format = "influx"
"""
        )

    for src in sources:
        max_archives = 7 if src in ("process", "container_resources") else 31
        blocks.append(
            f"""[[outputs.file]]
  files = ["{LOG_DIR}/{src}.jsonl"]
  data_format = "json"
  use_batch_format = false
  json_timestamp_units = "1s"
  rotation_interval = "24h"
  rotation_max_size = "4MB"
  rotation_max_archives = {max_archives}
  [outputs.file.tagpass]
    src = ["{src}"]
"""
        )

    return "\n".join(blocks)


def _action_check(profile: str, rt: ProbeRuntime) -> tuple[int, dict[str, Any]]:
    errors: list[str] = []
    pkgs = _installed_packages(rt)
    prereqs: dict[str, Any] = {
        "os_release": _read_os_release(rt),
        "telegraf_preinstalled": "telegraf" in pkgs,
        "state_present": rt.resolve(STATE_PATH).exists(),
    }

    if profile in ("host-web", "host-web-docker"):
        nginx_res = rt.run(["systemctl", "is-active", "nginx"])
        nginx_active = nginx_res.returncode == 0 and nginx_res.stdout.strip() == "active"
        prereqs["nginx_active"] = nginx_active
        if not nginx_active:
            errors.append("nginx service is not active")

        site_checks: dict[str, Any] = {}
        for site, url, log_path in WEB_SITES:
            log_exists = rt.resolve(log_path).is_file()
            http_ok, http_code, http_err = rt.http_probe_fn(url, 3.0)
            site_checks[site] = {
                "url": url,
                "log_path": log_path,
                "log_exists": log_exists,
                "http_reachable": http_ok,
                "http_status": http_code,
            }
            if not log_exists:
                errors.append(f"missing access log for site {site}: {log_path}")
            if not http_ok:
                errors.append(f"unreachable web probe target {site} ({url}): {http_err}")
        prereqs["web_sites"] = site_checks

    if profile in ("host-docker", "host-web-docker"):
        docker_res = rt.run(["systemctl", "is-active", "docker"])
        docker_active = docker_res.returncode == 0 and docker_res.stdout.strip() == "active"
        sock_exists = os.path.lexists(rt.resolve("/var/run/docker.sock"))
        prereqs["docker_active"] = docker_active
        prereqs["docker_sock_exists"] = sock_exists
        if not docker_active:
            errors.append("docker service is not active")
        if not sock_exists:
            errors.append("missing /var/run/docker.sock")

    ok = len(errors) == 0
    return (0 if ok else 1), {
        "ok": ok,
        "uid": rt.euid,
        "action": "check",
        "profile": profile,
        "manifest_version": MANIFEST_VERSION,
        "apt_cache_state": _apt_cache_state(rt),
        "prerequisites": prereqs,
        "errors": errors,
        "error": "; ".join(errors) if errors else None,
    }


def _configure_influxdata_apt_repo(rt: ProbeRuntime) -> tuple[bool, str]:
    _ensure_dir(rt, "/etc/apt/keyrings", mode=0o755)
    key_dl = rt.run(
        ["curl", "-fsSL", "--retry", "2", "--connect-timeout", "15", INFLUXDATA_GPG_KEY_URL]
    )
    if key_dl.returncode != 0 or not key_dl.stdout:
        return False, f"failed to download InfluxData GPG key: {key_dl.stderr.strip()}"

    key_bytes = key_dl.stdout.encode("utf-8")
    with tempfile.NamedTemporaryFile(prefix="h05-influx-", suffix=".key", delete=False) as tf:
        tf.write(key_bytes)
        tmp_key_path = tf.name
    try:
        fpr_res = rt.run(
            ["gpg", "--show-keys", "--with-fingerprint", "--with-colons", tmp_key_path]
        )
        expected_line = f"fpr:::::::::{INFLUXDATA_GPG_FINGERPRINT}:"
        if fpr_res.returncode != 0 or expected_line not in fpr_res.stdout.splitlines():
            return False, "InfluxData GPG key fingerprint verification failed"

        keyring_fs = str(rt.resolve(INFLUXDATA_KEYRING_PATH))
        dearmor_res = rt.run(["gpg", "--dearmor", "--yes", "-o", keyring_fs, tmp_key_path])
        if dearmor_res.returncode != 0:
            return False, f"gpg --dearmor failed: {dearmor_res.stderr.strip()}"
        os.chmod(keyring_fs, 0o644)
        rt.chown_fn(Path(keyring_fs), "root", "root")
    finally:
        if os.path.exists(tmp_key_path):
            os.unlink(tmp_key_path)

    _write_file(rt, INFLUXDATA_APT_LIST_PATH, INFLUXDATA_APT_REPO_LINE, mode=0o644)
    upd_res = rt.run(
        [
            "apt-get",
            "update",
            "-o",
            f"Dir::Etc::sourcelist={INFLUXDATA_APT_LIST_PATH}",
            "-o",
            "Dir::Etc::sourceparts=-",
            "-o",
            "APT::Get::List-Cleanup=0",
        ]
    )
    if upd_res.returncode != 0:
        return False, f"apt-get update failed for InfluxData repo: {upd_res.stderr.strip()}"
    return True, ""


def _action_apply(profile: str, rt: ProbeRuntime) -> tuple[int, dict[str, Any]]:
    start_mono = rt.monotonic_fn()
    apt_cache_state = _apt_cache_state(rt)
    before_pkgs = _installed_packages(rt)
    preexisting_telegraf_pkg = "telegraf" in before_pkgs
    preexisting_telegraf_active = (
        rt.run(["systemctl", "is-active", "telegraf.service"]).stdout.strip() == "active"
        if preexisting_telegraf_pkg
        else False
    )
    preexisting_conf_content: str | None = None
    preexisting_conf_mode: int | None = None
    conf_fs = rt.resolve(TELEGRAF_MAIN_CONF_PATH)
    if preexisting_telegraf_pkg and conf_fs.is_file():
        preexisting_conf_content = conf_fs.read_text(encoding="utf-8", errors="replace")
        preexisting_conf_mode = os.lstat(conf_fs).st_mode & 0o7777

    preexisting_paths = {
        p: os.path.lexists(rt.resolve(p)) for p in TRACKED_PREEXISTING_PATHS
    }
    preexisting_user = rt.user_exists_fn("telegraf")
    preexisting_group = rt.group_exists_fn("telegraf")
    preexisting_user_groups = rt.user_groups_fn("telegraf") if preexisting_user else []

    applied_steps: list[str] = []
    state: dict[str, Any] = {
        "schema_version": "h05-state-v1",
        "manifest_version": MANIFEST_VERSION,
        "profile": profile,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "apt_cache_state": apt_cache_state,
        "preexisting_telegraf_pkg": preexisting_telegraf_pkg,
        "preexisting_telegraf_active": preexisting_telegraf_active,
        "preexisting_telegraf_conf": preexisting_conf_content,
        "preexisting_telegraf_conf_mode": preexisting_conf_mode,
        "preexisting_user_telegraf": preexisting_user,
        "preexisting_group_telegraf": preexisting_group,
        "preexisting_user_groups": preexisting_user_groups,
        "preexisting_paths": preexisting_paths,
        "installed_packages": [],
        "added_groups": [],
        "applied_steps": applied_steps,
        "failure_step": None,
        "telegraf_version": before_pkgs.get("telegraf"),
        "status": "in_progress",
    }

    def fail(step: str, msg: str, pkg_done_s: float | None = None) -> tuple[int, dict[str, Any]]:
        state["failure_step"] = step
        state["status"] = "failed"
        state["error"] = msg
        _save_state(rt, state)
        return 1, {
            "ok": False,
            "uid": rt.euid,
            "action": "apply",
            "profile": profile,
            "status": "failed",
            "manifest_version": MANIFEST_VERSION,
            "telegraf_version": state.get("telegraf_version"),
            "apt_cache_state": apt_cache_state,
            "applied_steps": list(applied_steps),
            "failure_step": step,
            "error": msg,
            "packages_done_s": pkg_done_s,
            "logger_started_s": None,
        }

    # Step 1: Record pre-mutation state
    _save_state(rt, state)
    applied_steps.append("record_state")
    _save_state(rt, state)

    # Step 2 & 3: Configure InfluxData apt repo & install Telegraf if not already present
    packages_done_s: float | None = None
    if not preexisting_telegraf_pkg:
        repo_ok, repo_err = _configure_influxdata_apt_repo(rt)
        if not repo_ok:
            return fail("configure_apt_repo", repo_err)
        applied_steps.append("configure_apt_repo")
        _save_state(rt, state)

        pkg_spec = f"telegraf={PINNED_TELEGRAF_VERSION}" if PINNED_TELEGRAF_VERSION else "telegraf"
        apt_env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
        inst_res = rt.run(["apt-get", "install", "-y", "--no-install-recommends", pkg_spec], env=apt_env)
        if inst_res.returncode != 0:
            # Fallback once with full apt-get update in case base Ubuntu index was empty
            rt.run(["apt-get", "update"], env=apt_env)
            inst_res = rt.run(
                ["apt-get", "install", "-y", "--no-install-recommends", pkg_spec], env=apt_env
            )
        if inst_res.returncode != 0:
            return fail("install_packages", f"apt-get install {pkg_spec} failed: {inst_res.stderr.strip()}")

        after_pkgs = _installed_packages(rt)
        newly_installed = sorted(set(after_pkgs.keys()) - set(before_pkgs.keys()))
        if "telegraf" not in newly_installed and "telegraf" in after_pkgs:
            newly_installed.append("telegraf")
        state["installed_packages"] = newly_installed
        state["telegraf_version"] = after_pkgs.get("telegraf")

        # Stop postinst default telegraf immediately before writing H05 config
        rt.run(["systemctl", "stop", "telegraf.service"])
        packages_done_s = round(max(0.0, rt.monotonic_fn() - start_mono), 6)
        applied_steps.append("install_packages")
        _save_state(rt, state)
    else:
        packages_done_s = round(max(0.0, rt.monotonic_fn() - start_mono), 6)

    # Step 4: Configure supplementary groups for telegraf user
    desired_groups = ["adm", "systemd-journal"]
    if profile in ("host-docker", "host-web-docker"):
        desired_groups.append("docker")

    current_groups = set(rt.user_groups_fn("telegraf"))
    added_groups: list[str] = []
    for grp_name in desired_groups:
        if rt.group_exists_fn(grp_name) and grp_name not in current_groups:
            um_res = rt.run(["usermod", "-aG", grp_name, "telegraf"])
            if um_res.returncode != 0:
                return fail(
                    "configure_groups",
                    f"usermod -aG {grp_name} telegraf failed: {um_res.stderr.strip()}",
                    packages_done_s,
                )
            added_groups.append(grp_name)
    state["added_groups"] = added_groups
    applied_steps.append("configure_groups")
    _save_state(rt, state)

    # Step 5: Create manifest and log directories
    _ensure_dir(rt, "/etc/stackhand", mode=0o755)
    manifest_payload = {
        "manifest_version": MANIFEST_VERSION,
        "toolkit_version": TOOLKIT_VERSION,
        "profile": profile,
        "telegraf_version": state.get("telegraf_version"),
        "sources": list(PROFILE_SOURCES[profile]),
        "log_dir": LOG_DIR,
        "applied_at": datetime.now(timezone.utc).isoformat(),
    }
    _write_file(
        rt,
        MANIFEST_PATH,
        json.dumps(manifest_payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        mode=0o644,
    )
    log_owner = "telegraf" if rt.user_exists_fn("telegraf") else "root"
    log_group = "adm" if rt.group_exists_fn("adm") else "root"
    _ensure_dir(rt, LOG_DIR, mode=0o755, owner=log_owner, group=log_group)
    _ensure_dir(rt, COLLECTORS_DIR, mode=0o755)
    applied_steps.append("write_manifest_and_dirs")
    _save_state(rt, state)

    # Step 6: Install lightweight fixed Python collectors
    _write_file(rt, f"{COLLECTORS_DIR}/h05-dirs.py", _render_dirs_collector(), mode=0o755)
    _write_file(rt, f"{COLLECTORS_DIR}/h05-jobs.py", _render_jobs_collector(), mode=0o755)
    _write_file(
        rt, f"{COLLECTORS_DIR}/h05-journal-events.py", _render_journal_events_collector(), mode=0o755
    )
    if profile in ("host-web", "host-web-docker"):
        _write_file(
            rt, f"{COLLECTORS_DIR}/h05-web-errors.py", _render_web_errors_collector(), mode=0o755
        )
    if profile in ("host-docker", "host-web-docker"):
        _write_file(
            rt, f"{COLLECTORS_DIR}/h05-docker-events.py", _render_docker_events_collector(), mode=0o755
        )
    applied_steps.append("install_collectors")
    _save_state(rt, state)

    # Step 7: Write Telegraf configuration
    _ensure_dir(rt, "/etc/telegraf/telegraf.d", mode=0o755)
    _write_file(rt, TELEGRAF_MAIN_CONF_PATH, render_telegraf_main_conf(), mode=0o644)
    _write_file(rt, TELEGRAF_DROPIN_PATH, render_telegraf_profile_conf(profile), mode=0o644)
    applied_steps.append("write_telegraf_config")
    _save_state(rt, state)

    # Controlled fault injection point for H-P3-T06 (strictly root-owned marker created by eval-seed)
    fault_fs = rt.resolve(FAULT_AFTER_CONFIG_MARKER)
    if os.path.lexists(fault_fs):
        st = os.lstat(fault_fs)
        # In sandboxed unit tests rt.root != "/", allow current test UID; on live host require root (uid 0)
        if rt.root != Path("/") or st.st_uid == 0:
            return fail(
                "start_logger",
                f"controlled fault injected via {FAULT_AFTER_CONFIG_MARKER}",
                packages_done_s,
            )

    # Step 8: Start Telegraf logger service
    rt.run(["systemctl", "daemon-reload"])
    en_res = rt.run(["systemctl", "enable", "telegraf.service"])
    if en_res.returncode != 0:
        return fail("start_logger", f"systemctl enable telegraf failed: {en_res.stderr.strip()}", packages_done_s)
    st_res = rt.run(["systemctl", "restart", "telegraf.service"])
    if st_res.returncode != 0:
        return fail("start_logger", f"systemctl restart telegraf failed: {st_res.stderr.strip()}", packages_done_s)
    act_res = rt.run(["systemctl", "is-active", "telegraf.service"])
    if act_res.returncode != 0 or act_res.stdout.strip() != "active":
        return fail(
            "start_logger",
            f"telegraf service not active after start: {act_res.stdout.strip()} {act_res.stderr.strip()}",
            packages_done_s,
        )

    logger_started_s = round(max(0.0, rt.monotonic_fn() - start_mono), 6)
    applied_steps.append("start_logger")
    state["status"] = "applied"
    state["packages_done_s"] = packages_done_s
    state["logger_started_s"] = logger_started_s
    _save_state(rt, state)

    return 0, {
        "ok": True,
        "uid": rt.euid,
        "action": "apply",
        "profile": profile,
        "status": "applied",
        "manifest_version": MANIFEST_VERSION,
        "telegraf_version": state.get("telegraf_version"),
        "apt_cache_state": apt_cache_state,
        "applied_steps": list(applied_steps),
        "packages_done_s": packages_done_s,
        "logger_started_s": logger_started_s,
    }


def _action_rollback(profile: str, rt: ProbeRuntime) -> tuple[int, dict[str, Any]]:
    state = _load_state(rt)
    state_present = state is not None
    if state is None:
        state = {
            "preexisting_telegraf_pkg": False,
            "preexisting_telegraf_active": False,
            "preexisting_telegraf_conf": None,
            "preexisting_user_telegraf": False,
            "preexisting_group_telegraf": False,
            "preexisting_paths": {},
            "installed_packages": [],
            "added_groups": [],
        }

    pre_paths: dict[str, bool] = dict(state.get("preexisting_paths") or {})
    pre_telegraf_pkg = bool(state.get("preexisting_telegraf_pkg", False))
    pre_telegraf_active = bool(state.get("preexisting_telegraf_active", False))
    pre_telegraf_conf = state.get("preexisting_telegraf_conf")
    pre_telegraf_conf_mode = state.get("preexisting_telegraf_conf_mode")
    pre_user = bool(state.get("preexisting_user_telegraf", False))
    pre_group = bool(state.get("preexisting_group_telegraf", False))
    added_groups: list[str] = list(state.get("added_groups") or [])
    installed_packages: list[str] = list(state.get("installed_packages") or [])

    reverted_steps: list[str] = []
    removed_paths: list[str] = []
    purged_packages: list[str] = []
    removed_users: list[str] = []
    removed_groups: list[str] = []

    # R1: Stop/disable telegraf or restore preexisting config
    if state_present and not pre_telegraf_pkg:
        rt.run(["systemctl", "stop", "telegraf.service"])
        rt.run(["systemctl", "disable", "telegraf.service"])
        reverted_steps.append("stop_logger")
    elif state_present and pre_telegraf_pkg:
        if _remove_path(rt, TELEGRAF_DROPIN_PATH):
            removed_paths.append(TELEGRAF_DROPIN_PATH)
        if not pre_paths.get("/etc/telegraf/telegraf.d", False):
            dropin_dir = rt.resolve("/etc/telegraf/telegraf.d")
            if dropin_dir.is_dir() and not any(dropin_dir.iterdir()):
                dropin_dir.rmdir()
                removed_paths.append("/etc/telegraf/telegraf.d")
        if isinstance(pre_telegraf_conf, str):
            restore_mode = int(pre_telegraf_conf_mode) if isinstance(pre_telegraf_conf_mode, int) else 0o644
            _write_file(rt, TELEGRAF_MAIN_CONF_PATH, pre_telegraf_conf, mode=restore_mode)
        if pre_telegraf_active:
            rt.run(["systemctl", "restart", "telegraf.service"])
        else:
            rt.run(["systemctl", "stop", "telegraf.service"])
        reverted_steps.append("restore_preexisting_logger")

    # R2: Remove our drop-in config
    if _remove_path(rt, TELEGRAF_DROPIN_PATH):
        removed_paths.append(TELEGRAF_DROPIN_PATH)
        reverted_steps.append("remove_telegraf_config")

    # R3: Remove our collector directory (NEVER touch /usr/local/libexec/stackhand-h05-probe)
    if not pre_paths.get(COLLECTORS_DIR, False):
        if _remove_path(rt, COLLECTORS_DIR):
            removed_paths.append(COLLECTORS_DIR)
            reverted_steps.append("remove_collectors")

    # R4: Remove our logs and manifest dirs
    if not pre_paths.get(LOG_DIR, False) and _remove_path(rt, LOG_DIR):
        removed_paths.append(LOG_DIR)
    if not pre_paths.get("/etc/stackhand", False) and _remove_path(rt, "/etc/stackhand"):
        removed_paths.append("/etc/stackhand")
    reverted_steps.append("remove_manifest_and_logs")

    # R5: Remove supplementary groups added by apply
    if added_groups:
        for grp_name in reversed(added_groups):
            rt.run(["gpasswd", "-d", "telegraf", grp_name])
        reverted_steps.append("restore_groups")

    # R6: Purge packages installed by apply (ONLY if state recorded we installed them!)
    apt_env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
    if state_present and not pre_telegraf_pkg:
        pkgs_to_purge = list(reversed(installed_packages))
        if not pkgs_to_purge and state_present and "telegraf" in _installed_packages(rt):
            pkgs_to_purge = ["telegraf"]
        for pkg in pkgs_to_purge:
            rt.run(["apt-get", "purge", "-y", pkg], env=apt_env)
            purged_packages.append(pkg)

        # Clean telegraf paths left behind by dpkg purge (only if not preexisting)
        for tpath in ("/etc/telegraf", "/var/log/telegraf", "/etc/default/telegraf", "/var/lib/telegraf"):
            if not pre_paths.get(tpath, False) and _remove_path(rt, tpath):
                removed_paths.append(tpath)

        # Clean any leftover telegraf unit files/symlinks
        for pattern in (
            "/etc/systemd/system/telegraf*",
            "/etc/systemd/system/multi-user.target.wants/telegraf*",
            "/lib/systemd/system/telegraf*",
        ):
            for hit in rt.glob_logical(pattern):
                if _remove_path(rt, hit):
                    removed_paths.append(hit)

        # Remove telegraf user/group only if absent prior to apply
        if not pre_user and rt.user_exists_fn("telegraf"):
            # Ensure supplementary group entries are removed before userdel
            for grp_name in ("adm", "systemd-journal", "docker"):
                if rt.group_exists_fn(grp_name):
                    rt.run(["gpasswd", "-d", "telegraf", grp_name])
            rt.run(["userdel", "telegraf"])
            removed_users.append("telegraf")
        if not pre_group and rt.group_exists_fn("telegraf"):
            rt.run(["groupdel", "telegraf"])
            removed_groups.append("telegraf")

        if purged_packages or removed_users or removed_groups:
            reverted_steps.append("purge_packages")

    # R7: Remove InfluxData apt repo & keyring (only if we configured them and not preexisting)
    apt_cleaned = False
    if state_present and not pre_paths.get(INFLUXDATA_APT_LIST_PATH, False) and _remove_path(rt, INFLUXDATA_APT_LIST_PATH):
        removed_paths.append(INFLUXDATA_APT_LIST_PATH)
        apt_cleaned = True
    if state_present and not pre_paths.get(INFLUXDATA_KEYRING_PATH, False) and _remove_path(rt, INFLUXDATA_KEYRING_PATH):
        removed_paths.append(INFLUXDATA_KEYRING_PATH)
        apt_cleaned = True
    if apt_cleaned:
        for list_hit in rt.glob_logical("/var/lib/apt/lists/repos.influxdata.com*"):
            _remove_path(rt, list_hit)
        reverted_steps.append("remove_apt_repo")

    # R8: Reload systemd and reset any failed telegraf unit state
    rt.run(["systemctl", "daemon-reload"])
    rt.run(["systemctl", "reset-failed", "telegraf.service"])
    reverted_steps.append("reload_systemd")

    # R9: Remove state file and /var/lib/stackhand (last!)
    if _remove_path(rt, STATE_PATH):
        removed_paths.append(STATE_PATH)
    if not pre_paths.get("/var/lib/stackhand", False):
        if _remove_path(rt, "/var/lib/stackhand"):
            removed_paths.append("/var/lib/stackhand")
    reverted_steps.append("remove_state")

    return 0, {
        "ok": True,
        "uid": rt.euid,
        "action": "rollback",
        "profile": profile,
        "status": "rolled_back" if state_present else "already_clean",
        "manifest_version": MANIFEST_VERSION,
        "reverted_steps": reverted_steps,
        "removed_paths": removed_paths,
        "purged_packages": purged_packages,
        "removed_users": removed_users,
        "removed_groups": removed_groups,
    }


def run_probe(action: str, profile: str, runtime: ProbeRuntime | None = None) -> tuple[int, dict[str, Any]]:
    rt = runtime if runtime is not None else ProbeRuntime()
    if (action, profile) not in ALLOWED_PAIRS:
        return 2, {
            "ok": False,
            "error": "disallowed (action, profile)",
            "action": action,
            "profile": profile,
        }
    if rt.euid != 0:
        return 1, {
            "ok": False,
            "error": "must run as root",
            "euid": rt.euid,
        }
    if action == "check":
        return _action_check(profile, rt)
    if action == "apply":
        return _action_apply(profile, rt)
    return _action_rollback(profile, rt)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv if argv is None else argv
    if len(args) != 3:
        sys.stderr.write(
            json.dumps(
                {
                    "ok": False,
                    "error": "expected exactly 2 arguments: <action> <profile>",
                    "argv": args,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        return 2

    action, profile = args[1], args[2]
    if (action, profile) not in ALLOWED_PAIRS:
        sys.stderr.write(
            json.dumps(
                {
                    "ok": False,
                    "error": "disallowed (action, profile)",
                    "action": action,
                    "profile": profile,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        return 2

    code, payload = run_probe(action, profile, ProbeRuntime(root=Path("/"), euid=os.geteuid()))
    stream = sys.stdout if code == 0 or action == "apply" else sys.stderr
    stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
'''


def render_h05_probe_script(*, telegraf_version: str | None = None) -> str:
    """Render the complete standalone Ubuntu 22.04 ``/usr/local/libexec/stackhand-h05-probe`` script."""
    if telegraf_version is not None and (not isinstance(telegraf_version, str) or not telegraf_version.strip()):
        raise ValueError("Версия telegraf_version при указании должна быть непустой строкой.")

    replacements = {
        "__MANIFEST_VERSION__": repr(H05_MANIFEST_VERSION),
        "__TOOLKIT_VERSION__": repr(H05_TOOLKIT_VERSION),
        "__PINNED_TELEGRAF_VERSION__": repr(telegraf_version),
        "__INFLUXDATA_GPG_KEY_URL__": repr(INFLUXDATA_GPG_KEY_URL),
        "__INFLUXDATA_GPG_FINGERPRINT__": repr(INFLUXDATA_GPG_FINGERPRINT),
        "__INFLUXDATA_KEYRING_PATH__": repr(INFLUXDATA_KEYRING_PATH),
        "__INFLUXDATA_APT_LIST_PATH__": repr(INFLUXDATA_APT_LIST_PATH),
        "__INFLUXDATA_APT_REPO_LINE__": repr(INFLUXDATA_APT_REPO_LINE),
        "__H05_STATE_PATH__": repr(H05_STATE_PATH),
        "__H05_MANIFEST_PATH__": repr(H05_MANIFEST_PATH),
        "__H05_TELEGRAF_MAIN_CONF_PATH__": repr(H05_TELEGRAF_MAIN_CONF_PATH),
        "__H05_TELEGRAF_DROPIN_PATH__": repr(H05_TELEGRAF_DROPIN_PATH),
        "__H05_COLLECTORS_DIR__": repr(H05_COLLECTORS_DIR),
        "__H05_FAULT_AFTER_CONFIG_MARKER__": repr(H05_FAULT_AFTER_CONFIG_MARKER),
        "__H05_WEB_SITES__": repr(H05_WEB_SITES),
    }
    rendered = _SCRIPT_TEMPLATE
    for placeholder, literal in replacements.items():
        rendered = rendered.replace(placeholder, literal)
    return rendered


def describe_h05_probe_mutations(profile: H05ProfileName) -> dict[str, list[str]]:
    """Return a concise static inventory of paths, packages, services, and groups touched by ``apply``."""
    if profile not in H05_PROFILES:
        raise ValueError(f"Неизвестный профиль пробы H05: {profile!r}.")
    groups = ["adm", "systemd-journal"]
    if profile in ("host-docker", "host-web-docker"):
        groups.append("docker")
    return {
        "apt_files": [INFLUXDATA_KEYRING_PATH, INFLUXDATA_APT_LIST_PATH],
        "packages": ["telegraf"],
        "system_accounts": ["telegraf"],
        "supplementary_groups_for_telegraf": groups,
        "directories_and_configs": [
            "/var/lib/stackhand",
            H05_STATE_PATH,
            "/etc/stackhand",
            H05_MANIFEST_PATH,
            "/var/log/stackhand",
            H05_COLLECTORS_DIR,
            "/etc/telegraf",
            H05_TELEGRAF_MAIN_CONF_PATH,
            H05_TELEGRAF_DROPIN_PATH,
            "/var/log/telegraf",
            "/etc/default/telegraf",
        ],
        "services": ["telegraf.service"],
        "untouched_paths": [
            "/usr/local/libexec/stackhand-h05-probe",
            "/etc/sudoers.d/stackhand-evalbot",
            "/etc/nginx",
            "/var/log/nginx",
            "/etc/docker",
        ],
    }


WebSiteSpec = tuple[Literal["front", "api"], str, str]

__all__ = [
    "H05_COLLECTORS_DIR",
    "H05_FAULT_AFTER_CONFIG_MARKER",
    "H05_MANIFEST_PATH",
    "H05_STATE_PATH",
    "H05_TELEGRAF_DROPIN_PATH",
    "H05_TELEGRAF_MAIN_CONF_PATH",
    "H05_WEB_SITES",
    "INFLUXDATA_APT_LIST_PATH",
    "INFLUXDATA_APT_REPO_LINE",
    "INFLUXDATA_GPG_FINGERPRINT",
    "INFLUXDATA_GPG_KEY_URL",
    "INFLUXDATA_KEYRING_PATH",
    "describe_h05_probe_mutations",
    "render_h05_probe_script",
]

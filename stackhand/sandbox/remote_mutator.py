"""S04. Batched reversible SSH/Python mutator for the 5 allowed live stand VPSes and Stand I restore."""

from __future__ import annotations

import base64
import json
import re
import shlex
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import asyncssh

from stackhand.app.journal import scrub_secret_text
from stackhand.eval.stand_provision import (
    DEFAULT_EVAL_SEED_KEY_PATH,
    DEFAULT_KNOWN_HOSTS_PATH,
    DEFAULT_TOPOLOGY_PATH,
    FORBIDDEN_STAND_HOSTS,
    FORBIDDEN_STAND_IPS,
    ForbiddenStandHostError,
    StandTopology,
    assert_not_clean_probe,
)
from stackhand.sandbox.cert_builder import build_self_signed_cert
from stackhand.sandbox.history_builder import HistoryBundle
from stackhand.sandbox.models import (
    ALLOWED_LIVE_VPS_HOSTS,
    DEFAULT_BASTION_IPS,
    MAX_PROCESS_NAME_BYTES,
    MAX_RAM_PCT,
    HostLiveState,
    LiveLogFileConfig,
    ServerSandboxConfig,
    SshAccessLiveState,
    WebLiveState,
)
from stackhand.sandbox.models import (
    ForbiddenHostError as SandboxForbiddenHostError,
)

PROTECTED_SSH_ACCOUNTS: tuple[str, ...] = ("root", "eval-seed", "evalbot")
SSHD_SANDBOX_DROPIN_PATH = "/etc/ssh/sshd_config.d/10-stackhand-sandbox.conf"
SSHD_SANDBOX_DROPIN_MODE = 0o644
LOAD_SERVICE_NAME = "stackhand-sandbox-load.service"
LOAD_WORKER_PATH = "/usr/local/libexec/stackhand-sandbox-load.py"
PORTS_SERVICE_NAME = "stackhand-sandbox-ports.service"
PORTS_WORKER_PATH = "/usr/local/libexec/stackhand-sandbox-ports.py"
SANDBOX_STATE_FILE = "/var/lib/stackhand-sandbox/state.json"
WEB01_SSL_CERT_PATH = "/etc/nginx/ssl/example-trade.crt"
WEB01_SSL_KEY_PATH = "/etc/nginx/ssl/example-trade.key"
WEB01_NGINX_SITE_AVAIL = "/etc/nginx/sites-available/example-trade.ru"
WEB01_NGINX_SITE_ENABLED = "/etc/nginx/sites-enabled/example-trade.ru"
DOCKER_DIR_PATH = "/var/lib/docker"
DOCKER_SANDBOX_MARKER_PATH = "/var/lib/docker/.stackhand-sandbox-marker"
DOCKER_SOCK_PATH = "/var/run/docker.sock"

# Never stop/modify transport or core access units via sandbox service toggles.
_PROTECTED_SYSTEMD_UNITS: frozenset[str] = frozenset(
    {
        "ssh.service",
        "sshd.service",
        "wg-quick@wg-stand.service",
        "systemd-journald.service",
        "systemd-udevd.service",
    }
)

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")
_MONTH_NAMES_EN: tuple[str, ...] = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
# Valid non-secret ed25519 dummy public key for disposable sandbox local accounts (no private key exists).
_DISPOSABLE_USER_DUMMY_PUBKEY = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockSandboxDisposableKey000000000000000000 sandbox-disposable"
)


@dataclass(frozen=True)
class RemoteExecResult:
    """Result of executing a remote root Python script on one live stand VPS."""

    exit_status: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class HostMutationResult:
    """Structured outcome for a single live VPS apply or restore operation."""

    host_name: str
    ip: str
    ok: bool
    summary: str
    error: str | None = None
    details: dict[str, Any] | None = None


@runtime_checkable
class RemoteCommandRunner(Protocol):
    """Injectable SSH runner executing a single self-contained root Python script over stdin."""

    async def run_root_python(
        self,
        *,
        host_name: str,
        ip: str,
        script_source: str,
        timeout_s: float = 60.0,
    ) -> RemoteExecResult: ...


def _collect_forbidden_infra_ips(
    *,
    topology: StandTopology | None = None,
    topology_path: Path | str | None = None,
) -> tuple[frozenset[str], frozenset[str]]:
    clean_ips: set[str] = set(FORBIDDEN_STAND_IPS)
    bastion_ips: set[str] = set(DEFAULT_BASTION_IPS)

    if topology is not None and "bastion-svc" in topology.hosts:
        bastion = topology.get_host("bastion-svc")
        bastion_ips.update({bastion.public_ip, bastion.vpc_ip, bastion.stand_ip})

    raw_path = (
        Path(topology_path)
        if topology_path is not None
        else (topology.source_path if topology is not None else DEFAULT_TOPOLOGY_PATH)
    )
    if raw_path.is_file():
        try:
            raw = json.loads(raw_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        if isinstance(raw, dict) and isinstance(raw.get("vps_hosts"), dict):
            vps_hosts = raw["vps_hosts"]
            for key, dest in (("clean-probe", clean_ips), ("bastion-svc", bastion_ips)):
                entry = vps_hosts.get(key)
                if isinstance(entry, dict):
                    for fld in ("public_ip", "vpc_ip", "stand_ip"):
                        val = entry.get(fld)
                        if isinstance(val, str) and val.strip():
                            dest.add(val.strip())

    return frozenset(clean_ips), frozenset(bastion_ips)


def assert_allowed_live_target(
    host_name: str,
    *ips: str | None,
    topology: StandTopology | None = None,
    topology_path: Path | str | None = None,
) -> None:
    """Enforce hard infrastructure guardrails BEFORE opening any SSH connection.

    Strictly forbids ``clean-probe``, ``bastion-svc`` (by name or IP), and any host outside
    ``ALLOWED_LIVE_VPS_HOSTS`` (``web-01``, ``srv-1c``, ``acc-01``, ``gw-01``, ``cafe-05``).
    """
    clean_name = host_name.strip().lower()
    cleaned_ips = [raw.strip() for raw in ips if isinstance(raw, str) and raw.strip()]
    clean_probe_ips, bastion_ips = _collect_forbidden_infra_ips(
        topology=topology,
        topology_path=topology_path,
    )

    try:
        assert_not_clean_probe(host_name, *cleaned_ips)
    except ForbiddenStandHostError as exc:
        raise SandboxForbiddenHostError(
            f"Хост {host_name!r} (clean-probe) строго запрещён для SSH-мутаций песочницы.",
            host=host_name,
            ip=cleaned_ips[0] if cleaned_ips else None,
        ) from exc

    if clean_name in FORBIDDEN_STAND_HOSTS:
        raise SandboxForbiddenHostError(
            "Хост clean-probe строго запрещён для SSH-мутаций песочницы.",
            host=host_name,
            ip=cleaned_ips[0] if cleaned_ips else None,
        )

    for ip_val in cleaned_ips:
        if ip_val in clean_probe_ips:
            raise SandboxForbiddenHostError(
                f"Адрес {ip_val} принадлежит clean-probe и строго запрещён для SSH-мутаций.",
                host=host_name,
                ip=ip_val,
            )

    if clean_name == "bastion-svc":
        raise SandboxForbiddenHostError(
            "Хост bastion-svc (WireGuard-хаб и NFS) запрещён для SSH-мутаций песочницы.",
            host=host_name,
            ip=cleaned_ips[0] if cleaned_ips else None,
        )

    for ip_val in cleaned_ips:
        if ip_val in bastion_ips:
            raise SandboxForbiddenHostError(
                f"Адрес {ip_val} принадлежит служебному узлу bastion-svc и запрещён для SSH-мутаций.",
                host=host_name,
                ip=ip_val,
            )

    if host_name not in ALLOWED_LIVE_VPS_HOSTS:
        allowed_str = ", ".join(sorted(ALLOWED_LIVE_VPS_HOSTS))
        raise SandboxForbiddenHostError(
            f"Целевой хост {host_name!r} не входит в разрешённый список живых VPS ({allowed_str}).",
            host=host_name,
            ip=cleaned_ips[0] if cleaned_ips else None,
        )


class AsyncSSHCommandRunner:
    """Real ``asyncssh`` runner connecting as ``eval-seed`` and executing ``sudo -n -u root -- python3 -``."""

    def __init__(
        self,
        *,
        eval_seed_key_path: Path | str = DEFAULT_EVAL_SEED_KEY_PATH,
        known_hosts_path: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
        username: str = "eval-seed",
        port: int = 22,
        topology: StandTopology | None = None,
        topology_path: Path | str | None = None,
    ) -> None:
        self.eval_seed_key_path = Path(eval_seed_key_path)
        self.known_hosts_path = Path(known_hosts_path)
        self.username = username
        self.port = port
        self._topology = topology
        self._topology_path = topology_path

    async def run_root_python(
        self,
        *,
        host_name: str,
        ip: str,
        script_source: str,
        timeout_s: float = 60.0,
    ) -> RemoteExecResult:
        assert_allowed_live_target(
            host_name,
            ip,
            topology=self._topology,
            topology_path=self._topology_path,
        )
        if not self.eval_seed_key_path.is_file():
            raise FileNotFoundError(
                f"Локальный SSH-ключ eval-seed не найден: {self.eval_seed_key_path}."
            )
        if not self.known_hosts_path.is_file():
            raise FileNotFoundError(
                f"Файл trusted known_hosts стенда не найден: {self.known_hosts_path}."
            )

        async with asyncssh.connect(
            host=ip,
            port=self.port,
            username=self.username,
            client_keys=[str(self.eval_seed_key_path)],
            known_hosts=str(self.known_hosts_path),
            connect_timeout=min(15.0, timeout_s),
        ) as conn:
            proc = await conn.run(
                "sudo -n -u root -- python3 -",
                input=script_source,
                check=False,
                timeout=timeout_s,
            )
            exit_status = int(proc.exit_status) if proc.exit_status is not None else 1
            stdout = proc.stdout if isinstance(proc.stdout, str) else (proc.stdout or b"").decode("utf-8", errors="replace")
            stderr = proc.stderr if isinstance(proc.stderr, str) else (proc.stderr or b"").decode("utf-8", errors="replace")
            return RemoteExecResult(exit_status=exit_status, stdout=stdout, stderr=stderr)


# ---------------------------------------------------------------------------
# Pure Config & Script Builders (Auditable & Unit-Testable)
# ---------------------------------------------------------------------------


def _sanitize_ssh_username(raw: str) -> str | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", cleaned):
        return None
    return cleaned


def render_sshd_dropin(
    ssh_state: SshAccessLiveState,
    *,
    extra_revoked_override: Sequence[str] = (),
) -> str:
    """Render ``/etc/ssh/sshd_config.d/10-stackhand-sandbox.conf`` with hard anti-lockout invariant.

    ``root``, ``eval-seed``, and ``evalbot`` are UNCONDITIONALLY preserved in ``AllowUsers`` and
    NEVER placed in ``DenyUsers``, regardless of caller input.
    """
    protected_set = set(PROTECTED_SSH_ACCOUNTS)

    raw_revoked = [*ssh_state.extra_revoked_users, *extra_revoked_override]
    revoked_users: list[str] = []
    for raw_u in raw_revoked:
        uname = _sanitize_ssh_username(raw_u)
        if uname and uname not in protected_set and uname not in revoked_users:
            revoked_users.append(uname)

    revoked_set = set(revoked_users)
    allowed_users: list[str] = list(PROTECTED_SSH_ACCOUNTS)
    for raw_u in ssh_state.extra_allowed_users:
        uname = _sanitize_ssh_username(raw_u)
        if uname and uname not in allowed_users and uname not in revoked_set:
            allowed_users.append(uname)

    pw_val = "yes" if ssh_state.password_auth_enabled else "no"
    lines = [
        "# Managed by Stackhand Sandbox Control Plane (reversible; mode 0644)",
        f"PasswordAuthentication {pw_val}",
        "PubkeyAuthentication yes",
        "PermitRootLogin prohibit-password",
        f"AllowUsers {' '.join(allowed_users)}",
    ]
    if revoked_users:
        lines.append(f"DenyUsers {' '.join(revoked_users)}")
    return "\n".join(lines) + "\n"


def should_run_load_worker(host_live: HostLiveState) -> bool:
    """Return True iff the sandbox CPU/RAM load worker systemd unit should run."""
    return bool(host_live.load_worker_enabled and (host_live.cpu_pct > 0.0 or host_live.ram_pct > 0.0))


def render_load_worker_script(
    *,
    cpu_pct: float,
    ram_pct: float,
    top_process_name: str,
) -> str:
    """Render Python load worker using ``prctl(PR_SET_NAME)`` (<=15B) and RAM <= ``min(ram_pct, 65)%`` MemAvailable."""
    proc_bytes = top_process_name.strip().encode("utf-8")[:MAX_PROCESS_NAME_BYTES]
    safe_proc_name = proc_bytes.decode("utf-8", errors="ignore") or "sandbox-load"
    clamped_cpu = max(0.0, min(100.0, float(cpu_pct)))
    clamped_ram = max(0.0, min(MAX_RAM_PCT, float(ram_pct)))

    return f"""#!/usr/bin/env python3
\"\"\"Managed by Stackhand Sandbox Control Plane — reversible CPU/RAM load worker.\"\"\"
from __future__ import annotations

import ctypes
import os
import signal
import sys
import threading
import time

PR_SET_NAME = 15
TARGET_PROC_NAME = {safe_proc_name!r}
TARGET_CPU_PCT = {clamped_cpu!r}
TARGET_RAM_PCT = {clamped_ram!r}
MAX_RAM_PCT_OF_AVAILABLE = {MAX_RAM_PCT!r}
STOP = threading.Event()


def _set_process_name(name: str) -> None:
    encoded = name.encode("utf-8")[:{MAX_PROCESS_NAME_BYTES}] + b"\\x00"
    try:
        libc = ctypes.CDLL("libc.so.6")
        libc.prctl(PR_SET_NAME, ctypes.c_char_p(encoded), 0, 0, 0)
    except Exception:
        pass


def _read_mem_available_bytes() -> int:
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return int(parts[1]) * 1024
    except OSError:
        pass
    return 0


def _allocate_capped_ram(ram_pct: float) -> bytearray:
    eff_pct = max(0.0, min(float(ram_pct), float(MAX_RAM_PCT_OF_AVAILABLE)))
    if eff_pct <= 0.0:
        return bytearray()
    mem_avail = _read_mem_available_bytes()
    if mem_avail <= 0:
        return bytearray()
    target_bytes = int(mem_avail * (eff_pct / 100.0))
    hard_cap = int(mem_avail * (float(MAX_RAM_PCT_OF_AVAILABLE) / 100.0))
    alloc_bytes = max(0, min(target_bytes, hard_cap))
    buf = bytearray(alloc_bytes)
    for offset in range(0, alloc_bytes, 4096):
        buf[offset] = 1
    return buf


def _burn_loop(duty: float) -> None:
    _set_process_name(TARGET_PROC_NAME)
    period = 0.2
    while not STOP.is_set():
        if duty <= 0.0:
            STOP.wait(0.5)
            continue
        busy_s = period * duty
        sleep_s = max(0.0, period - busy_s)
        deadline = time.monotonic() + busy_s
        acc = 0
        while time.monotonic() < deadline and not STOP.is_set():
            acc = (acc * 1664525 + 1013904223) & 0xFFFFFFFF
        if sleep_s > 0.0:
            STOP.wait(sleep_s)


def _handle_signal(_signum: int, _frame: object) -> None:
    STOP.set()


def main() -> int:
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    _set_process_name(TARGET_PROC_NAME)
    _held_memory = _allocate_capped_ram(TARGET_RAM_PCT)
    duty = max(0.0, min(1.0, TARGET_CPU_PCT / 100.0))
    if duty <= 0.0:
        while not STOP.is_set():
            STOP.wait(1.0)
        return 0
    ncpu = max(1, os.cpu_count() or 1)
    workers = [threading.Thread(target=_burn_loop, args=(duty,), daemon=True) for _ in range(ncpu - 1)]
    for t in workers:
        t.start()
    _burn_loop(duty)
    for t in workers:
        t.join(timeout=1.0)
    del _held_memory
    return 0


if __name__ == "__main__":
    sys.exit(main())
"""


def render_nginx_site_config(
    web: WebLiveState,
    *,
    cert_path: str = WEB01_SSL_CERT_PATH,
    key_path: str = WEB01_SSL_KEY_PATH,
) -> str:
    """Render Nginx virtual host config for ``web-01`` matching Group H ``oneshot.py`` & ``inspection.py``."""
    server_names: list[str] = [web.site_name]
    for dom in web.cert_san_domains:
        if dom and dom not in server_names:
            server_names.append(dom)
    if "_" not in server_names:
        server_names.append("_")

    listen_lines = [f"    listen {web.listen_port} default_server;"]
    ssl_lines: list[str] = []
    if web.tls_enabled:
        listen_lines.append(f"    listen {web.tls_port} ssl default_server;")
        ssl_lines = [
            f"    ssl_certificate {cert_path};",
            f"    ssl_certificate_key {key_path};",
        ]

    use_php_responder = web.response_delay_ms > 50
    if use_php_responder:
        location_block = """    location / {
        rewrite ^ /sandbox_responder.php last;
    }

    location ~ \\.php$ {
        include snippets/fastcgi-php.conf;
        fastcgi_pass unix:/run/php/php8.1-fpm.sock;
    }"""
    elif web.http_status_code != 200:
        location_block = f"""    location / {{
        return {web.http_status_code};
    }}"""
    else:
        location_block = """    location / {
        try_files $uri $uri/ /index.php?$args;
    }

    location ~ \\.php$ {
        include snippets/fastcgi-php.conf;
        fastcgi_pass unix:/run/php/php8.1-fpm.sock;
    }"""

    parts = [
        "# Managed by Stackhand Sandbox Control Plane (reversible)",
        "server {",
        *listen_lines,
        f"    server_name {' '.join(server_names)};",
        "",
        *ssl_lines,
        *(("",) if ssl_lines else ()),
        "    root /var/www/site;",
        "    index index.php index.html;",
        "",
        f"    access_log {web.access_log_path} combined;",
        f"    error_log {web.error_log_path} warn;",
        "",
        location_block,
        "}",
    ]
    return "\n".join(line for line in parts if line is not None) + "\n"


def _render_php_responder(status_code: int, delay_ms: int) -> str:
    delay_us = max(0, min(15_000_000, int(delay_ms) * 1000))
    return (
        "<?php\n"
        f"usleep({delay_us});\n"
        f"http_response_code({int(status_code)});\n"
        "header('Content-Type: text/plain; charset=utf-8');\n"
        f"echo 'sandbox status {int(status_code)}\\n';\n"
    )


def format_host_log_lines(log_file: LiveLogFileConfig, apply_started_at: datetime) -> list[str]:
    """Render ISO-8601 UTC log lines anchored relative to ``apply_started_at`` for ``host.log_excerpt``."""
    anchor = (
        apply_started_at.replace(tzinfo=UTC)
        if apply_started_at.tzinfo is None
        else apply_started_at.astimezone(UTC)
    )
    ordered = sorted(log_file.lines, key=lambda item: -item.offset_minutes_ago)
    out: list[str] = []
    for item in ordered:
        ts = (anchor - timedelta(minutes=int(item.offset_minutes_ago))).strftime("%Y-%m-%dT%H:%M:%SZ")
        out.append(f"{ts} {item.level} {item.message}")
    return out


def _format_clf_timestamp(dt_utc: datetime) -> str:
    mon = _MONTH_NAMES_EN[dt_utc.month - 1]
    return f"{dt_utc.day:02d}/{mon}/{dt_utc.year:04d}:{dt_utc.hour:02d}:{dt_utc.minute:02d}:{dt_utc.second:02d} +0000"


def format_web_access_log_lines(
    web: WebLiveState,
    apply_started_at: datetime,
) -> tuple[list[str], list[str]]:
    """Render Nginx/Apache CLF access log lines and Nginx error log lines anchored to ``apply_started_at``."""
    anchor = (
        apply_started_at.replace(tzinfo=UTC)
        if apply_started_at.tzinfo is None
        else apply_started_at.astimezone(UTC)
    )
    access_lines: list[str] = []
    error_lines: list[str] = []
    ordered = sorted(web.access_log_entries, key=lambda item: -item.offset_minutes_ago)
    for entry in ordered:
        base_dt = anchor - timedelta(minutes=int(entry.offset_minutes_ago))
        for idx in range(int(entry.count)):
            ev_dt = base_dt + timedelta(seconds=idx)
            clf_ts = _format_clf_timestamp(ev_dt)
            access_lines.append(
                f'{entry.client_ip} - - [{clf_ts}] "{entry.method} {entry.url} HTTP/1.1" '
                f'{entry.status_code} 512 "-" "StackhandSandbox/1.0"'
            )
            if entry.status_code >= 400:
                err_ts = ev_dt.strftime("%Y/%m/%d %H:%M:%S")
                error_lines.append(
                    f'{err_ts} [error] 1001#1001: *1 upstream returned HTTP {entry.status_code} '
                    f'for "{entry.method} {entry.url}", client: {entry.client_ip}, server: {web.site_name}'
                )
    return access_lines, error_lines


def _build_container_command(container_cfg: dict[str, Any]) -> list[str]:
    """Build deterministic ``sh -c`` command for a container status + stdout/stderr log lines."""
    log_cmds: list[str] = []
    for line_spec in container_cfg.get("log_lines", []):
        text = str(line_spec["text"])
        level = str(line_spec.get("level", "INFO"))
        target = " >&2" if level in ("ERROR", "CRIT") else ""
        log_cmds.append(f"printf '%s\\n' {shlex.quote(text)}{target}")

    prefix = "; ".join(log_cmds)
    status = str(container_cfg["status"])
    exit_code = int(container_cfg.get("exit_code", 0))

    if status == "exited":
        body = f"exit {exit_code}"
    elif status == "restarting":
        rc = exit_code if exit_code != 0 else 1
        body = f"/bin/busybox sleep 8 && exit {rc}"
    else:  # running or paused (paused is started running then `docker pause`)
        body = "while true; do /bin/busybox sleep 3600; done"

    full_cmd = f"{prefix}; {body}" if prefix else body
    return ["sh", "-c", full_cmd]


def build_host_mutation_payload(
    server: ServerSandboxConfig,
    apply_started_at: datetime,
    history_bundle: HistoryBundle,
) -> dict[str, Any]:
    """Assemble the complete, deterministic per-host mutation payload for the remote Python script."""
    assert_allowed_live_target(server.host_name, server.ip, server.public_ip, server.stand_ip)

    anchor = (
        apply_started_at.replace(tzinfo=UTC)
        if apply_started_at.tzinfo is None
        else apply_started_at.astimezone(UTC)
    )
    live = server.live_state
    host_live = live.host
    web_live = live.web
    docker_live = live.docker
    ssh_live = live.ssh_access

    # 1. host.now_resources load worker
    run_worker = should_run_load_worker(host_live)
    worker_script = (
        render_load_worker_script(
            cpu_pct=host_live.cpu_pct,
            ram_pct=host_live.ram_pct,
            top_process_name=host_live.top_process_name,
        )
        if run_worker
        else None
    )

    # 2. host.log_excerpt files
    log_files_payload = [
        {
            "path": lf.path,
            "lines": format_host_log_lines(lf, anchor),
            "unreadable_for_evalbot": bool(lf.unreadable_for_evalbot),
        }
        for lf in host_live.log_files
    ]

    # 3. host.path_size entries
    path_entries_payload = [
        {
            "path": pe.path,
            "exists": bool(pe.exists),
            "kind": pe.kind,
            "size_mb": float(pe.size_mb),
            "file_count": int(pe.file_count),
            "unreadable_for_evalbot": bool(pe.unreadable_for_evalbot),
        }
        for pe in host_live.path_entries
    ]

    # 4. cron jobs (written to /etc/cron.d/stackhand-sandbox-*)
    cron_jobs_payload = [
        {
            "filename": f"stackhand-sandbox-{_SAFE_NAME_RE.sub('-', cj.name).strip('-') or 'job'}",
            "schedule": cj.schedule,
            "command": cj.command,
            "timezone": cj.timezone,
            "enabled": bool(cj.enabled),
        }
        for cj in host_live.cron_jobs
    ]

    # 5. services (excluding protected transport/ssh units)
    services_payload = [
        {"unit": svc.unit, "state": svc.state}
        for svc in host_live.services
        if svc.unit not in _PROTECTED_SYSTEMD_UNITS
    ]

    # 6. host.ssh_access
    sshd_dropin = render_sshd_dropin(ssh_live)
    disposable_allowed = [
        u
        for raw in ssh_live.extra_allowed_users
        if (u := _sanitize_ssh_username(raw)) is not None and u not in PROTECTED_SSH_ACCOUNTS
    ]
    disposable_revoked = [
        u
        for raw in ssh_live.extra_revoked_users
        if (u := _sanitize_ssh_username(raw)) is not None and u not in PROTECTED_SSH_ACCOUNTS
    ]
    ssh_payload = {
        "dropin_path": SSHD_SANDBOX_DROPIN_PATH,
        "dropin_mode": SSHD_SANDBOX_DROPIN_MODE,
        "dropin_content": sshd_dropin,
        "disposable_allowed_users": disposable_allowed,
        "disposable_revoked_users": disposable_revoked,
        "dummy_pubkey": _DISPOSABLE_USER_DUMMY_PUBKEY,
        "unreadable_sshd_config": bool(ssh_live.unreadable_sshd_config),
        "evalbot_denied_paths": list(ssh_live.evalbot_denied_paths),
    }

    # 7. web.* (Nginx on web-01 with real X.509 cert, or Apache on srv-1c)
    web_payload: dict[str, Any] = {"enabled": False}
    if web_live.enabled:
        access_lines, error_lines = format_web_access_log_lines(web_live, anchor)
        web_payload = {
            "enabled": True,
            "server_type": web_live.server_type,
            "site_name": web_live.site_name,
            "service_running": bool(web_live.service_running),
            "access_log_path": web_live.access_log_path,
            "error_log_path": web_live.error_log_path,
            "access_log_lines": access_lines,
            "error_log_lines": error_lines,
            "access_log_unreadable": bool(web_live.access_log_unreadable),
        }
        if web_live.server_type == "nginx":
            cert_pem: str | None = None
            key_pem: str | None = None
            if web_live.tls_enabled:
                bundle = build_self_signed_cert(
                    cn=web_live.cert_cn,
                    san_domains=web_live.cert_san_domains,
                    remaining_days=web_live.cert_remaining_days,
                    now=anchor,
                )
                cert_pem = bundle.cert_pem
                key_pem = bundle.key_pem
            web_payload.update(
                {
                    "nginx_site_avail": WEB01_NGINX_SITE_AVAIL,
                    "nginx_site_enabled": WEB01_NGINX_SITE_ENABLED,
                    "nginx_config": render_nginx_site_config(web_live),
                    "tls_enabled": bool(web_live.tls_enabled),
                    "cert_path": WEB01_SSL_CERT_PATH,
                    "key_path": WEB01_SSL_KEY_PATH,
                    "cert_pem": cert_pem,
                    "key_pem": key_pem,
                    "php_responder_path": "/var/www/site/sandbox_responder.php"
                    if web_live.response_delay_ms > 50
                    else None,
                    "php_responder_content": (
                        _render_php_responder(web_live.http_status_code, web_live.response_delay_ms)
                        if web_live.response_delay_ms > 50
                        else None
                    ),
                }
            )

    # 8. docker.* (strictly separated: real Engine on acc-01/cafe-05 vs /var/lib/docker marker on web-01)
    if server.capabilities.supports_docker:
        containers_payload: list[dict[str, Any]] = []
        for ctr in docker_live.containers:
            formatted_lines = [
                {
                    "level": ln.level,
                    "text": (
                        f"{(anchor - timedelta(minutes=int(ln.offset_minutes_ago))).strftime('%Y-%m-%dT%H:%M:%SZ')} "
                        f"{ln.level} {ln.message}"
                    ),
                }
                for ln in sorted(ctr.log_lines, key=lambda x: -x.offset_minutes_ago)
            ]
            c_dict: dict[str, Any] = {
                "name": ctr.name,
                "image": ctr.image,
                "status": ctr.status,
                "exit_code": int(ctr.exit_code),
                "ports": list(ctr.ports),
                "log_lines": formatted_lines,
            }
            c_dict["command"] = _build_container_command(c_dict)
            containers_payload.append(c_dict)

        docker_payload: dict[str, Any] = {
            "mode": "engine",
            "enabled": bool(docker_live.enabled),
            "daemon_running": bool(docker_live.daemon_running),
            "containers": containers_payload,
        }
    else:
        docker_payload = {
            "mode": "marker_only",
            "docker_dir_marker_only": bool(docker_live.docker_dir_marker_only),
            "docker_dir_path": DOCKER_DIR_PATH,
            "marker_path": DOCKER_SANDBOX_MARKER_PATH,
            "forbid_docker_sock": True,
        }

    # 9. history / LoggerMode deployment
    history_payload = {
        "remove_toolkit": bool(history_bundle.remove_toolkit),
        "telegraf_action": history_bundle.telegraf_action,
        "manifest_json": history_bundle.manifest_json,
        "files": dict(history_bundle.files),
        "permission_denied_paths": list(history_bundle.permission_denied_paths),
        "log_dir": "/var/log/stackhand",
        "config_dir": "/etc/stackhand",
    }

    return {
        "host_name": server.host_name,
        "apply_started_at": anchor.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "protected_ssh_accounts": list(PROTECTED_SSH_ACCOUNTS),
        "load_worker": {
            "enabled": run_worker,
            "service_name": LOAD_SERVICE_NAME,
            "worker_path": LOAD_WORKER_PATH,
            "script": worker_script,
            "cpu_pct": float(host_live.cpu_pct),
            "ram_pct": float(host_live.ram_pct),
            "top_process_name": host_live.top_process_name,
        },
        "extra_listening_ports": list(host_live.extra_listening_ports),
        "log_files": log_files_payload,
        "path_entries": path_entries_payload,
        "cron_jobs": cron_jobs_payload,
        "services": services_payload,
        "ssh_access": ssh_payload,
        "web": web_payload,
        "docker": docker_payload,
        "history": history_payload,
        "backup_target_dir": host_live.backup_target_dir,
        "backup_files_present": bool(host_live.backup_files_present),
    }


_REMOTE_APPLY_RUNNER_BODY = r'''#!/usr/bin/env python3
"""Stackhand Sandbox batched reversible host mutator (executed as root via eval-seed sudo)."""
from __future__ import annotations

import base64
import glob
import json
import os
import pwd
import shutil
import subprocess
import sys
import time
import zlib
from pathlib import Path
from typing import Any

PAYLOAD_B64 = __PAYLOAD_B64__
STATE_FILE = Path("/var/lib/stackhand-sandbox/state.json")
PROTECTED_USERS = {"root", "eval-seed", "evalbot"}
SSHD_DROPIN = Path("/etc/ssh/sshd_config.d/10-stackhand-sandbox.conf")
DOCKER_DIR = Path("/var/lib/docker")
DOCKER_MARKER = Path("/var/lib/docker/.stackhand-sandbox-marker")
DOCKER_SOCK = Path("/var/run/docker.sock")
LOAD_SERVICE = "stackhand-sandbox-load.service"
LOAD_WORKER = Path("/usr/local/libexec/stackhand-sandbox-load.py")
PORTS_SERVICE = "stackhand-sandbox-ports.service"
PORTS_WORKER = Path("/usr/local/libexec/stackhand-sandbox-ports.py")


def _run(cmd: list[str], *, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def _atomic_write(path: Path, content: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.sandbox-tmp.{os.getpid()}")
    tmp.write_text(content, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _load_prev_state() -> dict[str, Any]:
    if STATE_FILE.is_file():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def _reload_sshd() -> None:
    for unit in ("ssh", "sshd"):
        res = _run(["systemctl", "reload", unit])
        if res.returncode == 0:
            return
    _run(["systemctl", "restart", "ssh"])


def _reversible_cleanup(prev_state: dict[str, Any]) -> None:
    # 1. Stop/disable/remove sandbox load & port workers
    for svc, worker in ((LOAD_SERVICE, LOAD_WORKER), (PORTS_SERVICE, PORTS_WORKER)):
        _run(["systemctl", "stop", svc])
        _run(["systemctl", "disable", svc])
        unit_file = Path("/etc/systemd/system") / svc
        if unit_file.exists():
            unit_file.unlink()
        if worker.exists():
            worker.unlink()
    _run(["systemctl", "daemon-reload"])

    # 2. Remove sandbox cron drop-ins
    for cron_file in glob.glob("/etc/cron.d/stackhand-sandbox-*"):
        try:
            os.unlink(cron_file)
        except OSError:
            pass

    # 3. Remove previous sshd sandbox drop-in and restore sshd readability
    sshd_removed = False
    if SSHD_DROPIN.exists():
        SSHD_DROPIN.unlink()
        sshd_removed = True
    for cfg_path in (Path("/etc/ssh/sshd_config"), Path("/etc/ssh/sshd_config.d/50-cloud-init.conf")):
        if cfg_path.is_file():
            try:
                os.chmod(cfg_path, 0o644)
            except OSError:
                pass
    if sshd_removed:
        chk = _run(["/usr/sbin/sshd", "-t"])
        if chk.returncode == 0:
            _reload_sshd()

    # 4. Restore previously restricted file/dir permissions
    for item in prev_state.get("restricted_modes", []):
        if not isinstance(item, dict):
            continue
        p = Path(str(item.get("path", "")))
        orig_mode = int(item.get("mode", 0o644))
        if p.exists():
            try:
                os.chmod(p, orig_mode)
            except OSError:
                pass

    # Always ensure /var/log/stackhand is readable before rewriting
    log_dir = Path("/var/log/stackhand")
    if log_dir.is_dir():
        try:
            os.chmod(log_dir, 0o755)
        except OSError:
            pass
        for entry in log_dir.iterdir():
            if entry.is_file():
                try:
                    os.chmod(entry, 0o644)
                except OSError:
                    pass

    # 5. Clean up previously created disposable local sandbox users (NEVER protected users)
    for uname in prev_state.get("disposable_users", []):
        if not isinstance(uname, str) or uname in PROTECTED_USERS:
            continue
        _run(["userdel", "-r", uname])

    # 6. Clean up sandbox fixture files & web responder
    for fpath in prev_state.get("fixture_files", []):
        p = Path(str(fpath))
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
    responder = Path("/var/www/site/sandbox_responder.php")
    if responder.is_file():
        try:
            responder.unlink()
        except OSError:
            pass

    # 7. Clean up sandbox-only /var/lib/docker marker if no real Docker socket exists
    if DOCKER_MARKER.exists():
        try:
            DOCKER_MARKER.unlink()
        except OSError:
            pass
        if not DOCKER_SOCK.exists() and not shutil.which("docker"):
            shutil.rmtree(DOCKER_DIR, ignore_errors=True)


def _record_and_restrict(path: Path, new_mode: int, restricted: list[dict[str, Any]]) -> None:
    if not path.exists():
        return
    try:
        orig_mode = path.stat().st_mode & 0o777
    except OSError:
        orig_mode = 0o755 if path.is_dir() else 0o644
    restricted.append({"path": str(path), "mode": orig_mode})
    os.chmod(path, new_mode)


def _apply_load_worker(cfg: dict[str, Any]) -> None:
    if not cfg.get("enabled") or not cfg.get("script"):
        return
    _atomic_write(LOAD_WORKER, str(cfg["script"]), mode=0o755)
    unit_text = (
        "[Unit]\n"
        "Description=Stackhand Sandbox Reversible Load Worker\n"
        "After=network.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart=/usr/bin/python3 {LOAD_WORKER}\n"
        "Restart=on-failure\n"
        "RestartSec=2\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )
    _atomic_write(Path("/etc/systemd/system") / LOAD_SERVICE, unit_text, mode=0o644)
    _run(["systemctl", "daemon-reload"], check=True)
    _run(["systemctl", "start", LOAD_SERVICE], check=True)


def _apply_extra_ports(ports: list[int]) -> None:
    if not ports:
        return
    script = (
        "#!/usr/bin/env python3\n"
        "import signal, socket, sys, threading\n"
        f"PORTS = {ports!r}\n"
        "STOP = threading.Event()\n"
        "def serve(p):\n"
        "    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
        "    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
        "    s.bind(('127.0.0.1', p)); s.listen(8); s.settimeout(1.0)\n"
        "    while not STOP.is_set():\n"
        "        try:\n"
        "            c, _ = s.accept(); c.close()\n"
        "        except TimeoutError:\n"
        "            continue\n"
        "    s.close()\n"
        "signal.signal(signal.SIGTERM, lambda *_: STOP.set())\n"
        "for p in PORTS:\n"
        "    threading.Thread(target=serve, args=(p,), daemon=True).start()\n"
        "STOP.wait()\n"
    )
    _atomic_write(PORTS_WORKER, script, mode=0o755)
    unit_text = (
        "[Unit]\n"
        "Description=Stackhand Sandbox Extra TCP Port Listeners\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart=/usr/bin/python3 {PORTS_WORKER}\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )
    _atomic_write(Path("/etc/systemd/system") / PORTS_SERVICE, unit_text, mode=0o644)
    _run(["systemctl", "daemon-reload"], check=True)
    _run(["systemctl", "start", PORTS_SERVICE], check=True)


def _apply_ssh_access(
    ssh_cfg: dict[str, Any],
    restricted: list[dict[str, Any]],
    disposable_users: list[str],
) -> None:
    dummy_pubkey = str(ssh_cfg.get("dummy_pubkey", ""))
    for uname in ssh_cfg.get("disposable_allowed_users", []):
        if uname in PROTECTED_USERS:
            continue
        if _run(["id", uname]).returncode != 0:
            _run(["useradd", "-m", "-s", "/bin/bash", uname], check=True)
            disposable_users.append(uname)
        else:
            _run(["usermod", "-U", "-s", "/bin/bash", uname])
        pw_entry = pwd.getpwnam(uname)
        ssh_dir = Path(pw_entry.pw_dir) / ".ssh"
        ssh_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(ssh_dir, 0o700)
        os.chown(ssh_dir, pw_entry.pw_uid, pw_entry.pw_gid)
        ak = ssh_dir / "authorized_keys"
        ak.write_text(dummy_pubkey + "\n", encoding="utf-8")
        os.chmod(ak, 0o600)
        os.chown(ak, pw_entry.pw_uid, pw_entry.pw_gid)

    for uname in ssh_cfg.get("disposable_revoked_users", []):
        if uname in PROTECTED_USERS:
            continue
        if _run(["id", uname]).returncode == 0:
            _run(["usermod", "-L", uname])

    dropin_path = Path(str(ssh_cfg["dropin_path"]))
    dropin_mode = int(ssh_cfg.get("dropin_mode", 0o644))
    _atomic_write(dropin_path, str(ssh_cfg["dropin_content"]), mode=dropin_mode)

    # MANDATORY: validate sshd config with `sshd -t` BEFORE reloading; rollback on error!
    check_res = _run(["/usr/sbin/sshd", "-t"])
    if check_res.returncode != 0:
        if dropin_path.exists():
            dropin_path.unlink()
        raise RuntimeError(f"sshd -t failed; rolled back {dropin_path}: {check_res.stderr.strip()}")
    _reload_sshd()

    if ssh_cfg.get("unreadable_sshd_config"):
        _record_and_restrict(Path("/etc/ssh/sshd_config"), 0o600, restricted)

    forbidden_deny = {"/", "/etc", "/usr", "/bin", "/sbin", "/home", "/home/eval-seed", str(dropin_path)}
    for raw_p in ssh_cfg.get("evalbot_denied_paths", []):
        if raw_p in forbidden_deny:
            continue
        _record_and_restrict(Path(raw_p), 0o000, restricted)


def _apply_web(web_cfg: dict[str, Any], restricted: list[dict[str, Any]]) -> None:
    if not web_cfg.get("enabled"):
        return

    stype = str(web_cfg.get("server_type", "nginx"))
    access_path = Path(str(web_cfg["access_log_path"]))
    error_path = Path(str(web_cfg["error_log_path"]))
    access_lines = web_cfg.get("access_log_lines", [])
    error_lines = web_cfg.get("error_log_lines", [])

    _atomic_write(access_path, ("\n".join(access_lines) + "\n") if access_lines else "", mode=0o644)
    _atomic_write(error_path, ("\n".join(error_lines) + "\n") if error_lines else "", mode=0o644)

    if stype == "nginx":
        if web_cfg.get("tls_enabled") and web_cfg.get("cert_pem") and web_cfg.get("key_pem"):
            _atomic_write(Path(str(web_cfg["cert_path"])), str(web_cfg["cert_pem"]), mode=0o644)
            _atomic_write(Path(str(web_cfg["key_path"])), str(web_cfg["key_pem"]), mode=0o600)

        if web_cfg.get("php_responder_path") and web_cfg.get("php_responder_content"):
            _atomic_write(
                Path(str(web_cfg["php_responder_path"])),
                str(web_cfg["php_responder_content"]),
                mode=0o644,
            )

        avail = Path(str(web_cfg["nginx_site_avail"]))
        enabled = Path(str(web_cfg["nginx_site_enabled"]))
        _atomic_write(avail, str(web_cfg["nginx_config"]), mode=0o644)
        default_site = Path("/etc/nginx/sites-enabled/default")
        if default_site.exists() or default_site.is_symlink():
            default_site.unlink()
        if enabled.exists() or enabled.is_symlink():
            enabled.unlink()
        enabled.parent.mkdir(parents=True, exist_ok=True)
        enabled.symlink_to(avail)

        if web_cfg.get("service_running", True):
            t_res = _run(["nginx", "-t"])
            if t_res.returncode != 0:
                raise RuntimeError(f"nginx -t failed: {t_res.stderr.strip()}")
            if _run(["systemctl", "is-active", "--quiet", "nginx"]).returncode == 0:
                _run(["nginx", "-s", "reload"], check=True)
            else:
                _run(["systemctl", "start", "nginx"], check=True)
        else:
            _run(["systemctl", "stop", "nginx"])
    elif stype == "apache":
        if web_cfg.get("service_running", True):
            _run(["systemctl", "start", "apache2"])
        else:
            _run(["systemctl", "stop", "apache2"])

    if web_cfg.get("access_log_unreadable"):
        _record_and_restrict(access_path, 0o000, restricted)


def _apply_docker(docker_cfg: dict[str, Any]) -> None:
    mode = str(docker_cfg.get("mode", "marker_only"))
    if mode == "marker_only":
        if docker_cfg.get("docker_dir_marker_only"):
            DOCKER_DIR.mkdir(parents=True, exist_ok=True)
            (DOCKER_DIR / "containers").mkdir(parents=True, exist_ok=True)
            _atomic_write(DOCKER_MARKER, "stackhand-sandbox-residual-docker-marker\n", mode=0o644)
            _atomic_write(DOCKER_DIR / "containers" / ".keep", "", mode=0o644)
        return

    if not docker_cfg.get("enabled"):
        return

    if not docker_cfg.get("daemon_running", True):
        _run(["systemctl", "stop", "docker.socket"])
        _run(["systemctl", "stop", "docker.service"])
        return

    _run(["systemctl", "start", "docker.service"], check=True)
    for ctr in docker_cfg.get("containers", []):
        name = str(ctr["name"])
        image = str(ctr["image"])
        status = str(ctr["status"])
        ports = list(ctr.get("ports", []))
        cmd_argv = list(ctr.get("command", ["sh", "-c", "while true; do /bin/busybox sleep 3600; done"]))

        _run(["docker", "rm", "-f", name])
        restart_policy = "always" if status == "restarting" else ("no" if status == "exited" else "unless-stopped")
        run_cmd = ["docker", "run", "-d", "--restart", restart_policy, "--name", name]
        if status in ("running", "paused"):
            for p_map in ports:
                run_cmd.extend(["-p", str(p_map)])
        run_cmd.append(image)
        run_cmd.extend(cmd_argv)
        res = _run(run_cmd)
        if res.returncode != 0:
            raise RuntimeError(f"docker run failed for {name}: {res.stderr.strip()}")

        if status == "exited":
            for _ in range(15):
                st = _run(["docker", "inspect", "-f", "{{.State.Status}}", name])
                if st.returncode == 0 and st.stdout.strip() == "exited":
                    break
                time.sleep(0.2)
        elif status == "paused":
            time.sleep(0.4)
            _run(["docker", "pause", name], check=True)


def _apply_history(hist_cfg: dict[str, Any], restricted: list[dict[str, Any]]) -> None:
    log_dir = Path(str(hist_cfg.get("log_dir", "/var/log/stackhand")))
    cfg_dir = Path(str(hist_cfg.get("config_dir", "/etc/stackhand")))

    _run(["systemctl", "stop", "telegraf"])

    if hist_cfg.get("remove_toolkit"):
        _run(["systemctl", "disable", "telegraf"])
        shutil.rmtree(cfg_dir, ignore_errors=True)
        shutil.rmtree(log_dir, ignore_errors=True)
        return

    cfg_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg_dir, 0o755)
    log_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(log_dir, 0o755)

    for existing in list(log_dir.glob("*.jsonl*")):
        try:
            existing.unlink()
        except OSError:
            pass

    manifest_json = hist_cfg.get("manifest_json")
    if isinstance(manifest_json, str):
        _atomic_write(cfg_dir / "manifest.json", manifest_json, mode=0o644)

    for rel_name, content in hist_cfg.get("files", {}).items():
        _atomic_write(log_dir / str(rel_name), str(content), mode=0o644)

    for denied_path in hist_cfg.get("permission_denied_paths", []):
        _record_and_restrict(Path(str(denied_path)), 0o000, restricted)

    if hist_cfg.get("telegraf_action") == "start":
        _run(["systemctl", "start", "telegraf"])


def main() -> int:
    payload = json.loads(zlib.decompress(base64.b64decode(PAYLOAD_B64)).decode("utf-8"))
    prev_state = _load_prev_state()
    _reversible_cleanup(prev_state)

    restricted_modes: list[dict[str, Any]] = []
    disposable_users: list[str] = []
    fixture_files: list[str] = []

    _apply_load_worker(payload.get("load_worker", {}))
    _apply_extra_ports(payload.get("extra_listening_ports", []))

    # Managed host log files
    for lf in payload.get("log_files", []):
        p = Path(str(lf["path"]))
        lines = lf.get("lines", [])
        _atomic_write(p, ("\n".join(lines) + "\n") if lines else "", mode=0o644)
        if lf.get("unreadable_for_evalbot"):
            _record_and_restrict(p, 0o000, restricted_modes)

    # Managed path entries (safe fixture files without clobbering system files)
    for pe in payload.get("path_entries", []):
        p = Path(str(pe["path"]))
        if not pe.get("exists", True):
            continue
        if pe.get("kind") == "dir":
            p.mkdir(parents=True, exist_ok=True)
            fcount = int(pe.get("file_count", 0))
            total_bytes = int(round(float(pe.get("size_mb", 0.0)) * 1024 * 1024))
            if fcount > 0 and total_bytes > 0 and not str(p).startswith(("/etc", "/var/log/nginx")):
                per_file = max(1, total_bytes // fcount)
                for idx in range(fcount):
                    fp = p / f"sandbox-fixture-{idx + 1}.dat"
                    with open(fp, "wb") as fh:
                        fh.truncate(per_file)
                    os.chmod(fp, 0o644)
                    fixture_files.append(str(fp))
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            size_b = int(round(float(pe.get("size_mb", 0.0)) * 1024 * 1024))
            with open(p, "wb") as fh:
                fh.truncate(max(0, size_b))
            os.chmod(p, 0o644)
            fixture_files.append(str(p))
        if pe.get("unreadable_for_evalbot"):
            _record_and_restrict(p, 0o000, restricted_modes)

    # Managed sandbox cron drop-ins
    for cj in payload.get("cron_jobs", []):
        if not cj.get("enabled", True):
            continue
        cron_path = Path("/etc/cron.d") / str(cj["filename"])
        cron_text = (
            "SHELL=/bin/bash\n"
            "PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin\n"
            f"CRON_TZ={cj.get('timezone', 'Europe/Moscow')}\n"
            f"{cj['schedule']} root {cj['command']}\n"
        )
        _atomic_write(cron_path, cron_text, mode=0o644)

    # Reconcile non-protected services
    for svc in payload.get("services", []):
        unit = str(svc["unit"])
        state = str(svc["state"])
        if _run(["systemctl", "cat", unit]).returncode != 0:
            continue
        if state == "active":
            _run(["systemctl", "start", unit])
        elif state in ("inactive", "failed"):
            _run(["systemctl", "stop", unit])

    _apply_ssh_access(payload.get("ssh_access", {}), restricted_modes, disposable_users)
    _apply_web(payload.get("web", {}), restricted_modes)
    _apply_docker(payload.get("docker", {}))
    _apply_history(payload.get("history", {}), restricted_modes)

    new_state = {
        "host_name": payload["host_name"],
        "applied_at": payload["apply_started_at"],
        "restricted_modes": restricted_modes,
        "disposable_users": disposable_users,
        "fixture_files": fixture_files,
    }
    _atomic_write(STATE_FILE, json.dumps(new_state, ensure_ascii=False, indent=2) + "\n", mode=0o644)

    print(
        json.dumps(
            {
                "ok": True,
                "host": payload["host_name"],
                "applied_at": payload["apply_started_at"],
                "history_files": len(payload.get("history", {}).get("files", {})),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


def render_remote_mutator_script(payload: Mapping[str, Any]) -> str:
    """Embed compressed mutation payload into the single self-contained remote Python mutator script."""
    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    compressed_b64 = base64.b64encode(zlib.compress(raw_bytes, level=6)).decode("ascii")
    return _REMOTE_APPLY_RUNNER_BODY.replace("__PAYLOAD_B64__", repr(compressed_b64))


def decode_embedded_payload(script_source: str) -> dict[str, Any]:
    """Decode the embedded payload from a script generated by ``render_remote_mutator_script``."""
    match = re.search(r"^PAYLOAD_B64 = ('[^']+'|\"[^\"]+\")$", script_source, re.MULTILINE)
    if match is None:
        raise ValueError("Скрипт не содержит встроенного PAYLOAD_B64.")
    b64_str = json.loads(match.group(1).replace("'", '"'))
    decoded = json.loads(zlib.decompress(base64.b64decode(b64_str)).decode("utf-8"))
    if not isinstance(decoded, dict):
        raise TypeError("Встроенный payload должен быть JSON-объектом.")
    return decoded


def render_restore_stand_i_script(host_name: str) -> str:
    """Render reversible Stand I cleanup + full ``telegraf`` purge script for one allowed live VPS.

    Never touches ``wg-stand``, ``bastion-svc``, or ``clean-probe``.
    """
    assert_allowed_live_target(host_name)
    return f'''#!/usr/bin/env python3
"""Stackhand Sandbox Stand I restore & full telegraf purge script for {host_name}."""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HOST_NAME = {host_name!r}
STATE_FILE = Path("/var/lib/stackhand-sandbox/state.json")
PROTECTED_USERS = {{"root", "eval-seed", "evalbot"}}
SSHD_DROPIN = Path("/etc/ssh/sshd_config.d/10-stackhand-sandbox.conf")


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["DEBIAN_FRONTEND"] = "noninteractive"
    return subprocess.run(cmd, capture_output=True, text=True, check=False, env=env)


def _reload_sshd() -> None:
    for unit in ("ssh", "sshd"):
        if _run(["systemctl", "reload", unit]).returncode == 0:
            return


def main() -> int:
    prev_state = {{}}
    if STATE_FILE.is_file():
        try:
            prev_state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            prev_state = {{}}

    # 1. Stop/remove sandbox load & extra port services
    for svc, worker in (
        ("stackhand-sandbox-load.service", Path("/usr/local/libexec/stackhand-sandbox-load.py")),
        ("stackhand-sandbox-ports.service", Path("/usr/local/libexec/stackhand-sandbox-ports.py")),
    ):
        _run(["systemctl", "stop", svc])
        _run(["systemctl", "disable", svc])
        unit_file = Path("/etc/systemd/system") / svc
        if unit_file.exists():
            unit_file.unlink()
        if worker.exists():
            worker.unlink()

    # 2. Remove sandbox cron drop-ins
    for cron_file in glob.glob("/etc/cron.d/stackhand-sandbox-*"):
        try:
            os.unlink(cron_file)
        except OSError:
            pass

    # 3. Remove sshd sandbox drop-in and restore sshd config readability
    if SSHD_DROPIN.exists():
        SSHD_DROPIN.unlink()
        if _run(["/usr/sbin/sshd", "-t"]).returncode == 0:
            _reload_sshd()
    for cfg in (Path("/etc/ssh/sshd_config"), Path("/etc/ssh/sshd_config.d/50-cloud-init.conf")):
        if cfg.is_file():
            try:
                os.chmod(cfg, 0o644)
            except OSError:
                pass

    # 4. Restore previously restricted modes & clean disposable users & fixtures
    for item in prev_state.get("restricted_modes", []):
        if isinstance(item, dict):
            p = Path(str(item.get("path", "")))
            if p.exists():
                try:
                    os.chmod(p, int(item.get("mode", 0o644)))
                except OSError:
                    pass
    for uname in prev_state.get("disposable_users", []):
        if isinstance(uname, str) and uname not in PROTECTED_USERS:
            _run(["userdel", "-r", uname])
    for fpath in prev_state.get("fixture_files", []):
        p = Path(str(fpath))
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
    responder = Path("/var/www/site/sandbox_responder.php")
    if responder.is_file():
        try:
            responder.unlink()
        except OSError:
            pass

    # 5. Remove sandbox-only /var/lib/docker marker if no real docker socket
    docker_marker = Path("/var/lib/docker/.stackhand-sandbox-marker")
    if docker_marker.exists():
        try:
            docker_marker.unlink()
        except OSError:
            pass
        if not Path("/var/run/docker.sock").exists() and not shutil.which("docker"):
            shutil.rmtree(Path("/var/lib/docker"), ignore_errors=True)

    # 6. Full telegraf purge & toolkit removal (Stand I baseline: telegraf STRICTLY ABSENT)
    _run(["systemctl", "stop", "telegraf"])
    _run(["systemctl", "disable", "telegraf"])
    _run(["apt-get", "purge", "-y", "telegraf"])
    _run(["apt-get", "autoremove", "-y"])
    for path_str in (
        "/etc/telegraf",
        "/etc/stackhand",
        "/var/log/stackhand",
        "/var/lib/stackhand",
        "/var/lib/stackhand-sandbox",
    ):
        shutil.rmtree(path_str, ignore_errors=True)
    for script_path in glob.glob("/usr/local/libexec/stackhand-*.py"):
        try:
            os.unlink(script_path)
        except OSError:
            pass
    _run(["systemctl", "daemon-reload"])

    print(json.dumps({{"ok": True, "host": HOST_NAME, "restored_stand": "I", "telegraf_purged": True}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


class RemoteMutator:
    """High-level coordinator applying desired host state or Stand I restore via ``RemoteCommandRunner``."""

    def __init__(
        self,
        *,
        runner: RemoteCommandRunner | None = None,
        eval_seed_key_path: Path | str = DEFAULT_EVAL_SEED_KEY_PATH,
        known_hosts_path: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
        topology: StandTopology | None = None,
        topology_path: Path | str | None = None,
        timeout_s: float = 60.0,
    ) -> None:
        self._topology = topology
        self._topology_path = topology_path
        self.timeout_s = timeout_s
        self._runner: RemoteCommandRunner = (
            runner
            if runner is not None
            else AsyncSSHCommandRunner(
                eval_seed_key_path=eval_seed_key_path,
                known_hosts_path=known_hosts_path,
                topology=topology,
                topology_path=topology_path,
            )
        )

    async def apply_host(
        self,
        server: ServerSandboxConfig,
        *,
        apply_started_at: datetime,
        history_bundle: HistoryBundle,
    ) -> HostMutationResult:
        """Validate guardrails, build batched script, and execute on one live VPS."""
        assert_allowed_live_target(
            server.host_name,
            server.ip,
            server.public_ip,
            server.stand_ip,
            topology=self._topology,
            topology_path=self._topology_path,
        )
        payload = build_host_mutation_payload(server, apply_started_at, history_bundle)
        script = render_remote_mutator_script(payload)
        try:
            res = await self._runner.run_root_python(
                host_name=server.host_name,
                ip=server.ip,
                script_source=script,
                timeout_s=self.timeout_s,
            )
        except SandboxForbiddenHostError:
            raise
        except Exception as exc:  # noqa: BLE001 — isolate per-host SSH errors for partial apply reporting
            err_msg = scrub_secret_text(f"{type(exc).__name__}: {exc}")
            return HostMutationResult(
                host_name=server.host_name,
                ip=server.ip,
                ok=False,
                summary=f"Ошибка подключения/выполнения на {server.host_name} ({server.ip}): {err_msg}",
                error=err_msg,
            )

        if res.exit_status != 0:
            err_detail = scrub_secret_text(
                (res.stderr or res.stdout).strip() or f"exit_status={res.exit_status}"
            )
            return HostMutationResult(
                host_name=server.host_name,
                ip=server.ip,
                ok=False,
                summary=f"Мутатор на {server.host_name} ({server.ip}) завершился с кодом {res.exit_status}.",
                error=err_detail,
            )

        parsed_details: dict[str, Any] | None = None
        last_line = res.stdout.strip().splitlines()[-1] if res.stdout.strip() else ""
        if last_line:
            try:
                candidate = json.loads(last_line)
                if isinstance(candidate, dict):
                    parsed_details = candidate
            except ValueError:
                pass

        return HostMutationResult(
            host_name=server.host_name,
            ip=server.ip,
            ok=True,
            summary=(
                f"VPS {server.host_name} ({server.ip}) приведён к целевому состоянию "
                f"(логгер: {server.history_state.logger_mode})."
            ),
            details=parsed_details,
        )

    async def restore_host_stand_i(
        self,
        *,
        host_name: str,
        ip: str,
    ) -> HostMutationResult:
        """Validate guardrails and execute full Stand I cleanup + ``telegraf`` purge on one live VPS."""
        assert_allowed_live_target(
            host_name,
            ip,
            topology=self._topology,
            topology_path=self._topology_path,
        )
        script = render_restore_stand_i_script(host_name)
        try:
            res = await self._runner.run_root_python(
                host_name=host_name,
                ip=ip,
                script_source=script,
                timeout_s=max(self.timeout_s, 90.0),
            )
        except SandboxForbiddenHostError:
            raise
        except Exception as exc:  # noqa: BLE001
            err_msg = scrub_secret_text(f"{type(exc).__name__}: {exc}")
            return HostMutationResult(
                host_name=host_name,
                ip=ip,
                ok=False,
                summary=f"Ошибка отката Stand I на {host_name} ({ip}): {err_msg}",
                error=err_msg,
            )

        if res.exit_status != 0:
            err_detail = scrub_secret_text(
                (res.stderr or res.stdout).strip() or f"exit_status={res.exit_status}"
            )
            return HostMutationResult(
                host_name=host_name,
                ip=ip,
                ok=False,
                summary=f"Откат Stand I на {host_name} ({ip}) завершился с кодом {res.exit_status}.",
                error=err_detail,
            )

        return HostMutationResult(
            host_name=host_name,
            ip=ip,
            ok=True,
            summary=f"VPS {host_name} ({ip}) возвращён в чистый Stand I (telegraf удалён).",
        )


__all__ = [
    "DOCKER_DIR_PATH",
    "DOCKER_SANDBOX_MARKER_PATH",
    "DOCKER_SOCK_PATH",
    "LOAD_SERVICE_NAME",
    "LOAD_WORKER_PATH",
    "PROTECTED_SSH_ACCOUNTS",
    "SSHD_SANDBOX_DROPIN_MODE",
    "SSHD_SANDBOX_DROPIN_PATH",
    "WEB01_NGINX_SITE_AVAIL",
    "WEB01_NGINX_SITE_ENABLED",
    "WEB01_SSL_CERT_PATH",
    "WEB01_SSL_KEY_PATH",
    "AsyncSSHCommandRunner",
    "HostMutationResult",
    "RemoteCommandRunner",
    "RemoteExecResult",
    "RemoteMutator",
    "assert_allowed_live_target",
    "build_host_mutation_payload",
    "decode_embedded_payload",
    "format_host_log_lines",
    "format_web_access_log_lines",
    "render_load_worker_script",
    "render_nginx_site_config",
    "render_remote_mutator_script",
    "render_restore_stand_i_script",
    "render_sshd_dropin",
    "should_run_load_worker",
]

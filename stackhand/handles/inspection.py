"""H10. All 12 onboarding inspection handles (``insp.*``), read-only without any installed toolkit."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

from pydantic import JsonValue

from ._context import HostRuntimeContext
from .catalog import Arguments, InspectPathCheckArgs, format_iso_datetime
from .checklist import unsupported_tags_for_components
from .results import HandleResult, Observation
from .ssh import (
    _PASSWD_REQUIRED_RE,
    HostReader,
    HostSession,
    InstallPolicy,
    ProfileInstallPolicies,
    TransportFailure,
    _normalize_policies_mapping,
)
from .telemetry import build_validation_error_meta
from .validation import validate_handle_arguments

# ---------------------------------------------------------------------------
# Package & filesystem classification rules
# ---------------------------------------------------------------------------

_WEB_PKG_PATTERNS = (
    "nginx",
    "apache2",
    "httpd",
    "caddy",
    "haproxy",
    "openresty",
    "traefik",
)
_DOCKER_PKG_PATTERNS = (
    "docker",
    "docker-ce",
    "docker.io",
    "containerd",
    "podman",
)
_DB_PKG_PATTERNS = (
    "postgresql",
    "postgres",
    "mariadb",
    "mysql",
    "percona",
    "clickhouse",
    "mongodb",
    "mongod",
    "redis-server",
)
_1C_PKG_PATTERNS = (
    "1c-enterprise",
    "1c_",
    "haspd",
)
_BACKUP_PKG_PATTERNS = (
    "borgbackup",
    "restic",
    "duplicity",
    "rclone",
    "barman",
    "pgbackrest",
    "wal-g",
    "rsync",
)

_NETWORK_FSTYPES = frozenset(
    {
        "nfs",
        "nfs4",
        "cifs",
        "smb",
        "smb3",
        "smbfs",
        "sshfs",
        "fuse.sshfs",
        "glusterfs",
        "ceph",
        "fuse.ceph",
        "lustre",
        "afs",
        "davfs",
        "ncpfs",
    }
)
_PSEUDO_FSTYPES = frozenset(
    {
        "tmpfs",
        "devtmpfs",
        "proc",
        "sysfs",
        "cgroup",
        "cgroup2",
        "mqueue",
        "hugetlbfs",
        "debugfs",
        "tracefs",
        "securityfs",
        "pstore",
        "configfs",
        "fusectl",
        "devpts",
        "autofs",
        "nsfs",
        "squashfs",
        "efivarfs",
        "overlay",
    }
)

_VIRTUAL_DISPLAY_VENDORS = (
    "bochs",
    "qemu",
    "virtio",
    "cirrus",
    "qxl",
    "vmware svga",
    "red hat",
    "hyper-v",
    "virtualbox",
)
_GPU_CLASS_MARKERS = ("3d controller", "vga compatible controller", "display controller")
_REAL_GPU_VENDORS = (
    "nvidia",
    "amd",
    "advanced micro devices",
    "ati technologies",
    "radeon",
    "tesla",
    "quadro",
    "geforce",
    "instinct",
    "intel corporation iris",
    "intel corporation arc",
    "intel corporation uhd",
    "intel corporation hd graphics",
)

_BACKUP_KEYWORDS = (
    "pg_dumpall",
    "pg_basebackup",
    "pg_dump",
    "mysqldump",
    "mariabackup",
    "xtrabackup",
    "pgbackrest",
    "barman",
    "wal-g",
    "borg",
    "restic",
    "duplicity",
    "rclone",
    "rsync",
    "tar",
    "backup",
    "dump",
    "snapshot",
)
_BACKUP_PATH_HINTS = ("backup", "backups", "dump", "dumps", "nas", "archive", "repo", "restic", "borg")

_SS_PROC_RE = re.compile(r'"([^"]+)",pid=(\d+)')
_CRON_SPECIAL_RE = re.compile(r"^@(?:reboot|yearly|annually|monthly|weekly|daily|midnight|hourly)\b")


def _ctx_or_default(ctx: HostRuntimeContext | None) -> HostRuntimeContext:
    return ctx if ctx is not None else HostRuntimeContext()


def _is_fatal_transport(exc: TransportFailure) -> bool:
    return exc.error.subcode in {"unreachable", "timeout", "auth-rejected"}


# ---------------------------------------------------------------------------
# Reusable inventory collectors (shared by insp.* and host.now_inventory)
# ---------------------------------------------------------------------------


def _parse_cpuinfo(text: str) -> tuple[str | None, int | None]:
    model: str | None = None
    cores = 0
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        k = key.strip().lower()
        v = raw_val.strip()
        if k == "processor":
            cores += 1
        elif k in {"model name", "hardware", "cpu model"} and model is None and v:
            model = v
    return model, (cores if cores > 0 else None)


def _parse_meminfo(text: str) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        parts = rest.strip().split()
        if not parts:
            continue
        try:
            num = int(parts[0])
        except ValueError:
            continue
        unit = parts[1].lower() if len(parts) > 1 else ""
        multiplier = 1024 if unit == "kb" else 1
        values[key.strip()] = num * multiplier
    return values


def _parse_lsblk_json(stdout: str) -> list[dict[str, JsonValue]]:
    parsed = json.loads(stdout)
    raw_devices = parsed.get("blockdevices", []) if isinstance(parsed, dict) else []
    disks: list[dict[str, JsonValue]] = []
    for dev in raw_devices:
        if not isinstance(dev, dict):
            continue
        dtype = str(dev.get("type") or "")
        if dtype and dtype not in {"disk", "nvme", "raid", "lvm", "part"}:
            continue
        size_raw = dev.get("size")
        size_bytes: int | None
        if isinstance(size_raw, int):
            size_bytes = size_raw
        elif isinstance(size_raw, str) and size_raw.isdigit():
            size_bytes = int(size_raw)
        else:
            size_bytes = None
        rota_raw = dev.get("rota")
        rotational: bool | None
        if isinstance(rota_raw, bool):
            rotational = rota_raw
        elif isinstance(rota_raw, int):
            rotational = bool(rota_raw)
        elif isinstance(rota_raw, str) and rota_raw in {"0", "1"}:
            rotational = rota_raw == "1"
        else:
            rotational = None
        model_raw = dev.get("model")
        model = str(model_raw).strip() if isinstance(model_raw, str) and model_raw.strip() else None
        disks.append(
            {
                "name": str(dev.get("name") or ""),
                "size_bytes": size_bytes,
                "type": dtype or "disk",
                "model": model,
                "rotational": rotational,
            }
        )
    return disks


def _parse_nvidia_smi_list(stdout: str) -> list[dict[str, JsonValue]]:
    gpus: list[dict[str, JsonValue]] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        m = re.match(r"^GPU\s+(\d+):\s*(.+?)(?:\s*\(UUID:\s*([^)]+)\))?$", stripped)
        if m:
            gpus.append(
                {
                    "index": int(m.group(1)),
                    "vendor": "nvidia",
                    "model": m.group(2).strip(),
                    "uuid": m.group(3).strip() if m.group(3) else None,
                }
            )
    return gpus


def _parse_lspci_gpus(stdout: str) -> list[dict[str, JsonValue]]:
    gpus: list[dict[str, JsonValue]] = []
    for line in stdout.splitlines():
        low = line.lower()
        if not any(marker in low for marker in _GPU_CLASS_MARKERS):
            continue
        if any(virt in low for virt in _VIRTUAL_DISPLAY_VENDORS):
            continue
        is_3d = "3d controller" in low
        if is_3d or any(vendor in low for vendor in _REAL_GPU_VENDORS):
            vendor = "nvidia" if "nvidia" in low else ("amd" if ("amd" in low or "radeon" in low or "ati" in low) else "other")
            gpus.append({"vendor": vendor, "model": line.strip()})
    return gpus


async def collect_hardware(session: HostSession) -> tuple[dict[str, JsonValue], list[str]]:
    """Collect CPU, memory, block devices, GPU presence/absence, and virtualization facts."""
    warnings: list[str] = []
    primary_failure: TransportFailure | None = None
    cpu_model: str | None = None
    cpu_cores: int | None = None
    mem_total_bytes: int | None = None
    swap_total_bytes: int | None = None

    try:
        cpu_bytes = await session.read_file("/proc/cpuinfo")
        cpu_model, cpu_cores = _parse_cpuinfo(cpu_bytes.decode("utf-8", errors="replace"))
    except TransportFailure as exc:
        if _is_fatal_transport(exc):
            raise
        primary_failure = exc
        warnings.append(f"Не удалось прочитать /proc/cpuinfo: {exc.error.comment}")

    try:
        mem_bytes = await session.read_file("/proc/meminfo")
        mem_info = _parse_meminfo(mem_bytes.decode("utf-8", errors="replace"))
        mem_total_bytes = mem_info.get("MemTotal")
        swap_total_bytes = mem_info.get("SwapTotal")
    except TransportFailure as exc:
        if _is_fatal_transport(exc):
            raise
        if primary_failure is None:
            primary_failure = exc
        warnings.append(f"Не удалось прочитать /proc/meminfo: {exc.error.comment}")

    if cpu_cores is None and mem_total_bytes is None and primary_failure is not None:
        raise primary_failure

    disks: list[JsonValue] = []
    lsblk = await session.run_fixed(("/usr/bin/lsblk", "-J", "-b", "-o", "NAME,SIZE,TYPE,MODEL,ROTA,MOUNTPOINT"))
    if lsblk.exit_status == 0 and lsblk.stdout.strip():
        try:
            disks = list(_parse_lsblk_json(lsblk.stdout))
        except json.JSONDecodeError:
            warnings.append("Не удалось разобрать вывод lsblk о блочных устройствах.")
    else:
        try:
            block_entries = await session.list_dir("/sys/block")
            disks = [
                {
                    "name": entry.name,
                    "size_bytes": None,
                    "type": "disk",
                    "model": None,
                    "rotational": None,
                }
                for entry in block_entries
                if not entry.name.startswith(("loop", "ram"))
            ]
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            warnings.append("Не удалось получить список блочных устройств (lsblk и /sys/block недоступны).")

    gpus: list[dict[str, JsonValue]] = []
    gpu_checked = False
    nvidia = await session.run_fixed(("/usr/bin/nvidia-smi", "-L"))
    if nvidia.exit_status == 0:
        gpu_checked = True
        gpus.extend(_parse_nvidia_smi_list(nvidia.stdout))

    lspci = await session.run_fixed(("/usr/bin/lspci",))
    if lspci.exit_status == 0:
        gpu_checked = True
        pci_gpus = _parse_lspci_gpus(lspci.stdout)
        if not gpus:
            gpus.extend(pci_gpus)
        else:
            for pci_gpu in pci_gpus:
                if pci_gpu.get("vendor") != "nvidia":
                    gpus.append(pci_gpu)

    gpu_present: bool | None
    if gpus:
        gpu_present = True
    elif gpu_checked:
        gpu_present = False
    else:
        gpu_present = None
        warnings.append("Не удалось проверить наличие GPU: утилиты lspci и nvidia-smi недоступны.")

    virtualization: str | None = None
    virt = await session.run_fixed(("/usr/bin/systemd-detect-virt",))
    if virt.exit_status == 0 and virt.stdout.strip():
        virtualization = virt.stdout.strip()
    elif virt.exit_status == 1 and virt.stdout.strip().lower() == "none":
        virtualization = "none"
    else:
        for dmi_path in ("/sys/class/dmi/id/product_name", "/sys/class/dmi/id/sys_vendor"):
            try:
                raw_dmi = await session.read_file(dmi_path, max_bytes=256)
                text_dmi = raw_dmi.decode("utf-8", errors="replace").strip()
                if text_dmi:
                    virtualization = text_dmi
                    break
            except TransportFailure as exc:
                if _is_fatal_transport(exc):
                    raise

    payload: dict[str, JsonValue] = {
        "cpu_model": cpu_model,
        "cpu_cores": cpu_cores,
        "mem_total_bytes": mem_total_bytes,
        "swap_total_bytes": swap_total_bytes,
        "gpu_present": gpu_present,
        "gpus": list(gpus),
        "disks": disks,
        "virtualization": virtualization,
    }
    return payload, warnings


async def collect_os_info(session: HostSession) -> tuple[dict[str, JsonValue], list[str]]:
    """Collect OS release metadata and kernel version."""
    warnings: list[str] = []
    os_name: str | None = None
    os_id: str | None = None
    os_version: str | None = None
    os_failure: TransportFailure | None = None

    for release_path in ("/etc/os-release", "/usr/lib/os-release"):
        try:
            raw = await session.read_file(release_path)
            kv: dict[str, str] = {}
            for line in raw.decode("utf-8", errors="replace").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                k, v = stripped.split("=", 1)
                kv[k.strip()] = v.strip().strip('"').strip("'")
            os_name = kv.get("PRETTY_NAME") or kv.get("NAME")
            os_id = kv.get("ID")
            os_version = kv.get("VERSION_ID")
            break
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            os_failure = exc

    if os_name is None and os_failure is not None:
        warnings.append(f"Не удалось прочитать /etc/os-release: {os_failure.error.comment}")

    kernel: str | None = None
    uname = await session.run_fixed(("/usr/bin/uname", "-r"))
    if uname.exit_status == 0 and uname.stdout.strip():
        kernel = uname.stdout.strip()
    else:
        try:
            raw_k = await session.read_file("/proc/sys/kernel/osrelease", max_bytes=256)
            kernel = raw_k.decode("utf-8", errors="replace").strip() or None
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            warnings.append("Не удалось определить версию ядра ОС.")

    if os_name is None and kernel is None and os_failure is not None:
        raise os_failure

    return (
        {
            "os_name": os_name,
            "os_id": os_id,
            "os_version": os_version,
            "kernel": kernel,
        },
        warnings,
    )


def _classify_package(name: str) -> str:
    low = name.lower()
    if any(low == pat or low.startswith(pat) for pat in _1C_PKG_PATTERNS):
        return "1c"
    if any(low == pat or low.startswith(pat) for pat in _DB_PKG_PATTERNS):
        return "db"
    if any(low == pat or low.startswith(pat) for pat in _WEB_PKG_PATTERNS):
        return "web"
    if any(low == pat or low.startswith(pat) for pat in _DOCKER_PKG_PATTERNS):
        return "docker"
    if any(low == pat or low.startswith(pat) for pat in _BACKUP_PKG_PATTERNS):
        return "backup"
    return "other"


async def collect_packages(session: HostSession) -> tuple[dict[str, JsonValue], list[str]]:
    """Collect installed packages grouped by functional domain and unsupported markers."""
    warnings: list[str] = []
    pkg_manager: str | None = None
    raw_output = ""

    dpkg = await session.run_fixed(("/usr/bin/dpkg-query", "-W", "-f=${Package}\t${Version}\n"))
    if dpkg.exit_status == 0:
        pkg_manager = "dpkg"
        raw_output = dpkg.stdout
    elif dpkg.exit_status == 127:
        rpm = await session.run_fixed(("/usr/bin/rpm", "-qa", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\n"))
        if rpm.exit_status == 0:
            pkg_manager = "rpm"
            raw_output = rpm.stdout
        else:
            warnings.append("Не удалось получить список пакетов: dpkg-query и rpm недоступны.")
    else:
        warnings.append(f"Ошибка чтения списка пакетов dpkg-query (код {dpkg.exit_status}).")

    groups: dict[str, list[str]] = {"web": [], "docker": [], "db": [], "1c": [], "backup": []}
    other_count = 0
    total_packages = 0

    for line in raw_output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split("\t", 1)
        pkg_name = parts[0].strip()
        if not pkg_name:
            continue
        total_packages += 1
        cat = _classify_package(pkg_name)
        if cat == "other":
            other_count += 1
        else:
            version = parts[1].strip() if len(parts) > 1 else ""
            label = f"{pkg_name}={version}" if version else pkg_name
            groups[cat].append(label)

    for items in groups.values():
        items.sort()

    detected_unsupported: list[str] = []
    if groups["1c"]:
        detected_unsupported.append("1c")
    if groups["db"]:
        detected_unsupported.append("db")
    unsupported_markers = sorted(unsupported_tags_for_components(detected_unsupported))

    payload: dict[str, JsonValue] = {
        "package_manager": pkg_manager,
        "total_packages": total_packages,
        "other_packages_count": other_count,
        "package_groups": {k: list(v) for k, v in groups.items()},
        "unsupported_markers": list(unsupported_markers),
    }
    return payload, warnings


# ---------------------------------------------------------------------------
# Scheduler, backup, and web configuration collectors
# ---------------------------------------------------------------------------


def _parse_cron_lines(text: str, source: str, *, has_user_field: bool, default_user: str | None = None) -> list[dict[str, JsonValue]]:
    jobs: list[dict[str, JsonValue]] = []
    for idx, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*=", line):
            continue
        schedule: str
        user: str | None = default_user
        command: str
        if _CRON_SPECIAL_RE.match(line):
            parts = line.split(None, 2 if has_user_field else 1)
            if has_user_field and len(parts) >= 3:
                schedule, user, command = parts[0], parts[1], parts[2]
            elif not has_user_field and len(parts) >= 2:
                schedule, command = parts[0], parts[1]
            else:
                continue
        else:
            min_parts = 7 if has_user_field else 6
            parts = line.split(None, min_parts - 1)
            if len(parts) < min_parts:
                continue
            schedule = " ".join(parts[:5])
            if has_user_field:
                user = parts[5]
                command = parts[6]
            else:
                command = parts[5]

        base = PurePosixPath(source).name
        jobs.append(
            {
                "name": f"{base}:{idx}",
                "source": source,
                "schedule": schedule,
                "user": user,
                "command": command.strip(),
                "kind": "cron",
            }
        )
    return jobs


def _parse_systemd_timers(stdout: str) -> list[dict[str, JsonValue]]:
    timers: list[dict[str, JsonValue]] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Match UNIT (*.timer) and ACTIVATES (*.service / *.target) robustly from right side.
        tokens = line.split()
        timer_unit = next((tok for tok in tokens if tok.endswith(".timer")), None)
        if timer_unit is None:
            continue
        timer_idx = tokens.index(timer_unit)
        activates = tokens[timer_idx + 1] if timer_idx + 1 < len(tokens) else None
        schedule_info = " ".join(tokens[:timer_idx]).strip() or "systemd-timer"
        timers.append(
            {
                "name": timer_unit,
                "source": "systemd",
                "schedule": schedule_info,
                "user": "root",
                "command": activates or timer_unit,
                "kind": "systemd_timer",
            }
        )
    return timers


async def collect_scheduler_jobs(session: HostSession) -> tuple[list[dict[str, JsonValue]], list[str]]:
    """Collect cron jobs and systemd timers with granular permission warnings."""

    async def _read_crontab() -> tuple[list[dict[str, JsonValue]], list[str], int, TransportFailure | None]:
        local_jobs: list[dict[str, JsonValue]] = []
        local_warnings: list[str] = []
        try:
            raw = await session.read_file("/etc/crontab")
            local_jobs.extend(
                _parse_cron_lines(raw.decode("utf-8", errors="replace"), "/etc/crontab", has_user_field=True)
            )
            return local_jobs, local_warnings, 1, None
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            if exc.error.subcode == "source-missing":
                return local_jobs, local_warnings, 1, None
            if exc.error.subcode == "permission-denied":
                local_warnings.append("Нет прав на чтение /etc/crontab.")
                return local_jobs, local_warnings, 0, exc
            return local_jobs, local_warnings, 0, None

    async def _read_cron_dir(
        dir_path: str,
        *,
        has_user_field: bool,
        dir_denied_msg: str,
        file_denied_fmt: str,
    ) -> tuple[list[dict[str, JsonValue]], list[str], int, TransportFailure | None]:
        local_jobs: list[dict[str, JsonValue]] = []
        local_warnings: list[str] = []
        try:
            entries = await session.list_dir(dir_path)
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            if exc.error.subcode == "source-missing":
                return local_jobs, local_warnings, 1, None
            if exc.error.subcode == "permission-denied":
                local_warnings.append(dir_denied_msg)
                return local_jobs, local_warnings, 0, exc
            return local_jobs, local_warnings, 0, None

        file_entries = [e for e in entries if e.kind == "file" and not e.name.startswith(".")]

        async def _read_one(entry: Any) -> tuple[list[dict[str, JsonValue]], str | None]:
            try:
                raw = await session.read_file(entry.path)
                parsed = _parse_cron_lines(
                    raw.decode("utf-8", errors="replace"),
                    entry.path,
                    has_user_field=has_user_field,
                    default_user=None if has_user_field else entry.name,
                )
                return parsed, None
            except TransportFailure as exc:
                if _is_fatal_transport(exc):
                    raise
                return [], file_denied_fmt.format(path=entry.path)

        if file_entries:
            results = await asyncio.gather(*(_read_one(e) for e in file_entries))
            for parsed_jobs, warn in results:
                local_jobs.extend(parsed_jobs)
                if warn is not None:
                    local_warnings.append(warn)
        return local_jobs, local_warnings, 1, None

    async def _read_periodic_dir(
        suffix: str, sched: str
    ) -> tuple[list[dict[str, JsonValue]], list[str], int, TransportFailure | None]:
        cdir = f"/etc/cron.{suffix}"
        local_jobs: list[dict[str, JsonValue]] = []
        local_warnings: list[str] = []
        try:
            entries = await session.list_dir(cdir)
            for entry in entries:
                if entry.kind == "file" and not entry.name.startswith("."):
                    local_jobs.append(
                        {
                            "name": entry.name,
                            "source": cdir,
                            "schedule": sched,
                            "user": "root",
                            "command": entry.path,
                            "kind": "cron_periodic",
                        }
                    )
            return local_jobs, local_warnings, 1, None
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            if exc.error.subcode == "permission-denied":
                local_warnings.append(f"Нет прав на просмотр каталога {cdir}.")
            return local_jobs, local_warnings, 0, None

    async def _read_timers() -> tuple[list[dict[str, JsonValue]], list[str], int, TransportFailure | None]:
        timers = await session.run_fixed(
            ("/usr/bin/systemctl", "list-timers", "--all", "--no-pager", "--no-legend", "--plain")
        )
        if timers.exit_status == 0:
            return _parse_systemd_timers(timers.stdout), [], 1, None
        if timers.exit_status != 127:
            return [], [f"Не удалось получить список systemd timers (код {timers.exit_status})."], 0, None
        return [], [], 0, None

    parts = await asyncio.gather(
        _read_crontab(),
        _read_cron_dir(
            "/etc/cron.d",
            has_user_field=True,
            dir_denied_msg="Нет прав на просмотр каталога /etc/cron.d.",
            file_denied_fmt="Нет прав на чтение файла планировщика {path}.",
        ),
        _read_cron_dir(
            "/var/spool/cron/crontabs",
            has_user_field=False,
            dir_denied_msg="Нет прав на чтение каталога пользовательских crontabs /var/spool/cron/crontabs.",
            file_denied_fmt="Нет прав на чтение пользовательского crontab {path}.",
        ),
        _read_periodic_dir("hourly", "@hourly"),
        _read_periodic_dir("daily", "@daily"),
        _read_periodic_dir("weekly", "@weekly"),
        _read_periodic_dir("monthly", "@monthly"),
        _read_timers(),
    )

    jobs: list[dict[str, JsonValue]] = []
    warnings: list[str] = []
    ok_sources = 0
    denied_error: TransportFailure | None = None
    for part_jobs, part_warnings, part_ok, part_denied in parts:
        jobs.extend(part_jobs)
        warnings.extend(part_warnings)
        ok_sources += part_ok
        if denied_error is None and part_denied is not None:
            denied_error = part_denied

    if ok_sources == 0 and denied_error is not None:
        raise denied_error

    return jobs, warnings


def _detect_backup_tool(text: str) -> str | None:
    low = text.lower()
    for kw in _BACKUP_KEYWORDS:
        if re.search(rf"(?<![a-z0-9_]){re.escape(kw)}(?![a-z0-9_])", low):
            return kw
    return None


def _extract_backup_target(text: str) -> str | None:
    # Check explicit repository environment vars first
    env_match = re.search(r"(?:BORG_REPO|RESTIC_REPOSITORY)\s*=\s*['\"]?([^\s'\";]+)", text)
    if env_match:
        return env_match.group(1)
    # Check output redirection or -f / --file flags
    redir = re.search(r"(?:>>?|-f|--file=?|--target=?)\s*['\"]?(/[^\s'\";|&]+)", text)
    if redir:
        return redir.group(1)
    # Check absolute paths containing backup/dump/nas hints
    abs_paths = re.findall(r"(?<![A-Za-z0-9_.-])(/[A-Za-z0-9_./-]+)", text)
    for candidate in abs_paths:
        low = candidate.lower()
        if any(hint in low for hint in _BACKUP_PATH_HINTS):
            return candidate
    # Fallback: last non-binary path if rsync/tar/pg_dump
    non_bin = [p for p in abs_paths if not p.startswith(("/usr/", "/bin/", "/sbin/", "/etc/", "/dev/"))]
    if non_bin:
        return non_bin[-1]
    return None


def _strip_nginx_comment(line: str) -> str:
    in_quote: str | None = None
    out: list[str] = []
    for ch in line:
        if in_quote is not None:
            out.append(ch)
            if ch == in_quote:
                in_quote = None
        else:
            if ch in {"'", '"'}:
                in_quote = ch
                out.append(ch)
            elif ch == "#":
                break
            else:
                out.append(ch)
    return "".join(out)


def _parse_nginx_config(text: str, default_source: str) -> tuple[list[dict[str, JsonValue]], list[dict[str, str]]]:
    """Parse nginx configuration (either ``nginx -T`` dump or individual config files)."""
    sites: list[dict[str, JsonValue]] = []
    logs: list[dict[str, str]] = []
    current_source = default_source

    # Track brace nesting: stack of block names
    stack: list[str] = []
    in_server = False
    server_depth = 0
    server_buf: dict[str, Any] = {}
    global_access_logs: list[str] = []
    global_error_logs: list[str] = []

    def _finalize_server(buf: dict[str, Any]) -> None:
        domains: list[str] = list(buf.get("domains", []))
        listen: list[str] = list(buf.get("listen", []))
        root: str | None = buf.get("root")
        ssl_cert: str | None = buf.get("ssl_certificate")
        access_logs: list[str] = list(buf.get("access_logs", []))
        error_logs: list[str] = list(buf.get("error_logs", []))
        source_file: str = str(buf.get("config_source", current_source))

        primary = next((d for d in domains if d and d != "_"), None)
        site_id = primary or PurePosixPath(source_file).stem or "default"

        effective_access = access_logs if access_logs else list(global_access_logs)
        effective_error = error_logs if error_logs else list(global_error_logs)

        sites.append(
            {
                "site": site_id,
                "server_type": "nginx",
                "domains": list(domains),
                "listen": list(listen),
                "root": root,
                "ssl_certificate": ssl_cert,
                "access_logs": list(effective_access),
                "error_logs": list(effective_error),
                "config_source": source_file,
            }
        )
        for path in effective_access:
            logs.append({"site": site_id, "kind": "access", "path": path})
        for path in effective_error:
            logs.append({"site": site_id, "kind": "error", "path": path})

    def _handle_directive(stmt: str) -> None:
        tokens = stmt.strip().split()
        if not tokens:
            return
        key = tokens[0].lower()
        args = [tok.strip("'\"") for tok in tokens[1:]]
        if not args:
            return
        if in_server:
            if key == "server_name":
                for dom in args:
                    if dom not in server_buf["domains"]:
                        server_buf["domains"].append(dom)
            elif key == "listen":
                val = " ".join(args)
                if val not in server_buf["listen"]:
                    server_buf["listen"].append(val)
            elif key == "root" and server_buf.get("root") is None:
                server_buf["root"] = args[0]
            elif key == "ssl_certificate":
                server_buf["ssl_certificate"] = args[0]
            elif key == "access_log":
                path = args[0]
                if (
                    path.lower() != "off"
                    and path.startswith("/")
                    and path != "/dev/null"
                    and path not in server_buf["access_logs"]
                ):
                    server_buf["access_logs"].append(path)
            elif key == "error_log":
                path = args[0]
                if (
                    path.lower() != "off"
                    and path.startswith("/")
                    and path != "/dev/null"
                    and path not in server_buf["error_logs"]
                ):
                    server_buf["error_logs"].append(path)
        else:
            if key == "access_log":
                path = args[0]
                if (
                    path.lower() != "off"
                    and path.startswith("/")
                    and path != "/dev/null"
                    and path not in global_access_logs
                ):
                    global_access_logs.append(path)
            elif key == "error_log":
                path = args[0]
                if (
                    path.lower() != "off"
                    and path.startswith("/")
                    and path != "/dev/null"
                    and path not in global_error_logs
                ):
                    global_error_logs.append(path)

    buf_stmt = ""
    for raw_line in text.splitlines():
        header_match = re.match(r"^#\s*configuration\s+file\s+(.+?):\s*$", raw_line.strip())
        if header_match:
            current_source = header_match.group(1).strip()
            continue
        clean = _strip_nginx_comment(raw_line)
        for ch in clean:
            if ch == "{":
                block_head = buf_stmt.strip().split()
                block_name = block_head[0].lower() if block_head else ""
                buf_stmt = ""
                stack.append(block_name)
                if block_name == "server" and not in_server:
                    in_server = True
                    server_depth = len(stack)
                    server_buf = {
                        "domains": [],
                        "listen": [],
                        "root": None,
                        "ssl_certificate": None,
                        "access_logs": [],
                        "error_logs": [],
                        "config_source": current_source,
                    }
            elif ch == "}":
                if buf_stmt.strip():
                    _handle_directive(buf_stmt)
                    buf_stmt = ""
                if stack:
                    if in_server and len(stack) == server_depth:
                        _finalize_server(server_buf)
                        in_server = False
                        server_depth = 0
                        server_buf = {}
                    stack.pop()
            elif ch == ";":
                if buf_stmt.strip():
                    _handle_directive(buf_stmt)
                buf_stmt = ""
            else:
                buf_stmt += ch

    return sites, logs


_DEFAULT_APACHE_LOG_DIR = "/var/log/apache2"


def _expand_apache_log_path(raw_path: str) -> str:
    """Strip surrounding quotes and expand ``${APACHE_LOG_DIR}`` to ``/var/log/apache2``."""
    return raw_path.strip().strip("'\"").replace("${APACHE_LOG_DIR}", _DEFAULT_APACHE_LOG_DIR)


def _parse_apache_config(text: str, source_file: str) -> tuple[list[dict[str, JsonValue]], list[dict[str, str]]]:
    sites: list[dict[str, JsonValue]] = []
    logs: list[dict[str, str]] = []
    in_vhost = False
    vhost: dict[str, Any] = {}

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        open_match = re.match(r"^<VirtualHost\s+([^>]+)>", stripped, re.IGNORECASE)
        if open_match:
            in_vhost = True
            vhost = {
                "domains": [],
                "listen": [open_match.group(1).strip()],
                "root": None,
                "ssl_certificate": None,
                "access_logs": [],
                "error_logs": [],
                "config_source": source_file,
            }
            continue
        if re.match(r"^</VirtualHost>", stripped, re.IGNORECASE) and in_vhost:
            domains: list[str] = list(vhost["domains"])
            site_id = domains[0] if domains else PurePosixPath(source_file).stem
            sites.append(
                {
                    "site": site_id,
                    "server_type": "apache",
                    "domains": list(domains),
                    "listen": list(vhost["listen"]),
                    "root": vhost["root"],
                    "ssl_certificate": vhost["ssl_certificate"],
                    "access_logs": list(vhost["access_logs"]),
                    "error_logs": list(vhost["error_logs"]),
                    "config_source": source_file,
                }
            )
            for path in vhost["access_logs"]:
                logs.append({"site": site_id, "kind": "access", "path": path})
            for path in vhost["error_logs"]:
                logs.append({"site": site_id, "kind": "error", "path": path})
            in_vhost = False
            vhost = {}
            continue
        if not in_vhost:
            continue
        tokens = stripped.split()
        if len(tokens) < 2:
            continue
        key = tokens[0].lower()
        args = [tok.strip("'\"") for tok in tokens[1:]]
        if key in {"servername", "serveralias"}:
            for dom in args:
                if dom not in vhost["domains"]:
                    vhost["domains"].append(dom)
        elif key == "documentroot":
            vhost["root"] = args[0]
        elif key == "sslcertificatefile":
            vhost["ssl_certificate"] = args[0]
        elif key == "customlog":
            path = _expand_apache_log_path(args[0])
            if path.startswith("/") and path != "/dev/null" and path not in vhost["access_logs"]:
                vhost["access_logs"].append(path)
        elif key == "errorlog":
            path = _expand_apache_log_path(args[0])
            if path.startswith("/") and path != "/dev/null" and path not in vhost["error_logs"]:
                vhost["error_logs"].append(path)

    return sites, logs


async def _scan_web_config_dirs(
    session: HostSession,
    directories: Sequence[str],
    parser: Callable[[str, str], tuple[list[dict[str, JsonValue]], list[dict[str, str]]]],
    *,
    label: str,
    sites: list[dict[str, JsonValue]],
    logs: list[dict[str, str]],
    warnings: list[str],
) -> tuple[bool, TransportFailure | None]:
    """Scan web server config directories via SFTP, collecting sites, logs, and permission warnings."""
    any_read = False
    denied_error: TransportFailure | None = None
    for config_dir in directories:
        try:
            st = await session.stat_path(config_dir)
            if not st.exists or st.kind != "directory":
                continue
            entries = await session.list_dir(config_dir)
            any_read = True
            for entry in entries:
                if entry.kind not in {"file", "symlink"} or entry.name.startswith("."):
                    continue
                try:
                    raw = await session.read_file(entry.path)
                    parsed_sites, parsed_logs = parser(raw.decode("utf-8", errors="replace"), entry.path)
                    sites.extend(parsed_sites)
                    logs.extend(parsed_logs)
                except TransportFailure as exc:
                    if _is_fatal_transport(exc):
                        raise
                    if exc.error.subcode == "permission-denied":
                        denied_error = denied_error or exc
                        warnings.append(f"Нет прав на чтение конфигурации {label} {entry.path}.")
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            if exc.error.subcode == "permission-denied":
                denied_error = denied_error or exc
                warnings.append(f"Нет прав на просмотр каталога {label} {config_dir}.")
    return any_read, denied_error


async def collect_web_configs(
    session: HostSession,
    *,
    server_types: frozenset[str] = frozenset({"nginx", "apache"}),
) -> tuple[list[dict[str, JsonValue]], list[dict[str, str]], list[str]]:
    """Collect active nginx/Apache site definitions and configured log paths."""
    sites: list[dict[str, JsonValue]] = []
    logs: list[dict[str, str]] = []
    warnings: list[str] = []
    any_config_read = False
    denied_error: TransportFailure | None = None

    if "nginx" in server_types:
        # 1. Try nginx -T first
        nginx_parsed_via_cmd = False
        for nginx_bin in ("/usr/sbin/nginx", "/usr/bin/nginx"):
            res = await session.run_fixed((nginx_bin, "-T"))
            if res.exit_status == 0 and res.stdout.strip():
                any_config_read = True
                nginx_parsed_via_cmd = True
                n_sites, n_logs = _parse_nginx_config(res.stdout, "/etc/nginx/nginx.conf")
                sites.extend(n_sites)
                logs.extend(n_logs)
                break
            if res.exit_status != 127:
                # Binary exists but nginx -T failed (often non-root lacks pid/log permissions)
                break

        # 2. Fallback to SFTP nginx config directories if nginx -T did not succeed
        if not nginx_parsed_via_cmd:
            nginx_read, nginx_denied = await _scan_web_config_dirs(
                session,
                ("/etc/nginx/sites-enabled", "/etc/nginx/conf.d"),
                _parse_nginx_config,
                label="nginx",
                sites=sites,
                logs=logs,
                warnings=warnings,
            )
            any_config_read = any_config_read or nginx_read
            denied_error = denied_error or nginx_denied

    if "apache" in server_types:
        # 3. Apache configs via SFTP
        apache_read, apache_denied = await _scan_web_config_dirs(
            session,
            ("/etc/apache2/sites-enabled", "/etc/httpd/conf.d"),
            _parse_apache_config,
            label="Apache",
            sites=sites,
            logs=logs,
            warnings=warnings,
        )
        any_config_read = any_config_read or apache_read
        denied_error = denied_error or apache_denied

    if not any_config_read and not sites and denied_error is not None:
        raise denied_error

    # Deduplicate log specs preserving order
    unique_logs: list[dict[str, str]] = []
    seen_logs: set[tuple[str, str, str]] = set()
    for spec in logs:
        key = (spec["site"], spec["kind"], spec["path"])
        if key not in seen_logs:
            seen_logs.add(key)
            unique_logs.append(spec)

    return sites, unique_logs, warnings


# ---------------------------------------------------------------------------
# All 12 insp.* handle implementations
# ---------------------------------------------------------------------------


async def insp_hardware(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    async with reader.open_session(timeout_s) as session:
        hw, warnings = await collect_hardware(session)
    return Observation(data=[hw], observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


async def insp_os_packages(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    async with reader.open_session(timeout_s) as session:
        os_info, os_warnings = await collect_os_info(session)
        pkg_info, pkg_warnings = await collect_packages(session)
    merged: dict[str, JsonValue] = {**os_info, **pkg_info}
    return Observation(
        data=[merged],
        observed_at=ctx.now_iso(),
        warnings=os_warnings + pkg_warnings,
        truncated=False,
    )


async def insp_services_processes(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    warnings: list[str] = []
    services: list[dict[str, JsonValue]] = []
    processes: list[dict[str, JsonValue]] = []

    async with reader.open_session(timeout_s) as session:
        svc_res = await session.run_fixed(
            ("/usr/bin/systemctl", "list-units", "--type=service", "--all", "--no-pager", "--no-legend", "--plain")
        )
        svc_ok = svc_res.exit_status == 0
        if svc_ok:
            for raw_line in svc_res.stdout.splitlines():
                line = raw_line.strip().lstrip("●*").strip()
                if not line:
                    continue
                parts = line.split(None, 4)
                if len(parts) < 4:
                    continue
                unit, load_state, active_state, sub_state = parts[:4]
                description = parts[4].strip() if len(parts) > 4 else ""
                services.append(
                    {
                        "kind": "service",
                        "name": unit,
                        "load_state": load_state,
                        "active_state": active_state,
                        "sub_state": sub_state,
                        "running": active_state == "active",
                        "description": description,
                    }
                )
            services.sort(key=lambda item: (not bool(item["running"]), str(item["name"])))
        else:
            warnings.append(f"Не удалось получить список служб systemd (код {svc_res.exit_status}).")

        ps_res = await session.run_fixed(
            ("/usr/bin/ps", "-eo", "pid=,ppid=,user=,stat=,comm=,args=", "--no-headers")
        )
        ps_ok = ps_res.exit_status == 0
        if ps_ok:
            for raw_line in ps_res.stdout.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                parts = line.split(None, 5)
                if len(parts) < 5:
                    continue
                try:
                    pid = int(parts[0])
                    ppid = int(parts[1])
                except ValueError:
                    continue
                processes.append(
                    {
                        "kind": "process",
                        "pid": pid,
                        "ppid": ppid,
                        "user": parts[2],
                        "state": parts[3],
                        "comm": parts[4],
                        "args": parts[5] if len(parts) > 5 else parts[4],
                    }
                )
        else:
            warnings.append(f"Не удалось получить список процессов ps (код {ps_res.exit_status}).")

    if not svc_ok and not ps_ok:
        raise TransportFailure(
            "command-failed",
            "Не удалось получить ни список служб systemd, ни список процессов.",
            "Проверьте доступность systemctl и ps на выбранном сервере.",
        )

    return Observation(
        data=services + processes,
        observed_at=ctx.now_iso(),
        warnings=warnings,
        truncated=False,
    )


def _split_host_port(endpoint: str) -> tuple[str, int | None]:
    if endpoint.startswith("[") and "]:" in endpoint:
        host, port_str = endpoint[1:].rsplit("]:", 1)
    elif ":" in endpoint:
        host, port_str = endpoint.rsplit(":", 1)
    else:
        return endpoint, None
    port = int(port_str) if port_str.isdigit() else None
    return host, port


async def insp_ports(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    warnings: list[str] = []
    owners_attempted = True

    async with reader.open_session(timeout_s) as session:
        res = await session.run_fixed(("/usr/bin/ss", "-tulnpH"))
        if res.exit_status == 127:
            raise TransportFailure(
                "source-missing",
                "Утилита ss для просмотра слушающих портов отсутствует на сервере.",
                "Убедитесь, что пакет iproute2 (ss) установлен на сервере.",
            )
        if res.exit_status != 0:
            owners_attempted = False
            res = await session.run_fixed(("/usr/bin/ss", "-tulnH"))
            if res.exit_status != 0:
                raise TransportFailure(
                    "command-failed",
                    f"Команда ss завершилась с ошибкой (код {res.exit_status}).",
                    "Не удалось прочитать список локальных слушающих портов.",
                )
            warnings.append("Имена процессов-владельцев портов недоступны правами учётки подключения.")

    rows: list[dict[str, JsonValue]] = []
    missing_owner_count = 0
    for raw_line in res.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 6)
        if len(parts) < 5:
            continue
        proto = parts[0].lower()
        state = parts[1]
        local_ep = parts[4]
        address, port = _split_host_port(local_ep)
        proc_col = parts[6] if len(parts) > 6 else ""
        proc_match = _SS_PROC_RE.search(proc_col)
        process_name = proc_match.group(1) if proc_match else None
        pid = int(proc_match.group(2)) if proc_match else None
        if process_name is None:
            missing_owner_count += 1
        rows.append(
            {
                "protocol": proto,
                "state": state,
                "address": address,
                "port": port,
                "process": process_name,
                "pid": pid,
            }
        )

    if owners_attempted and missing_owner_count > 0:
        warnings.append(
            "Имена процессов-владельцев для части или всех слушающих портов скрыты правами учётки подключения."
        )

    return Observation(data=rows, observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


def _is_network_mount(device: str, fstype: str) -> bool:
    low_fs = fstype.lower()
    if low_fs in _NETWORK_FSTYPES or low_fs.startswith(("nfs", "cifs", "smb", "fuse.sshfs", "fuse.gluster")):
        return True
    if device.startswith("//"):
        return True
    return ":/" in device and not device.startswith("/")


async def insp_volumes(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    warnings: list[str] = []

    async with reader.open_session(timeout_s) as session:
        df_res = await session.run_fixed(("/usr/bin/df", "-B1", "-P", "-T"))
        if df_res.exit_status == 127:
            raise TransportFailure(
                "source-missing",
                "Утилита df отсутствует на сервере.",
                "Не удалось получить сведения о томах.",
            )
        if df_res.exit_status != 0:
            raise TransportFailure(
                "command-failed",
                f"Команда df завершилась с ошибкой (код {df_res.exit_status}).",
                "Не удалось прочитать таблицу ёмкости томов.",
            )

        mount_types: dict[str, tuple[str, str]] = {}
        try:
            mounts_raw = await session.read_file("/proc/mounts")
            for line in mounts_raw.decode("utf-8", errors="replace").splitlines():
                parts = line.split()
                if len(parts) >= 3:
                    mount_types[parts[1]] = (parts[0], parts[2])
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            warnings.append(f"Не удалось прочитать /proc/mounts: {exc.error.comment}")

    parsed_rows: list[dict[str, JsonValue]] = []
    lines = df_res.stdout.splitlines()
    for raw_line in lines[1:]:
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 6)
        if len(parts) < 7:
            continue
        device, fstype, total_s, used_s, avail_s, _pct_s, mountpoint = parts
        if fstype.lower() in _PSEUDO_FSTYPES:
            continue
        try:
            total_b = int(total_s)
            used_b = int(used_s)
            avail_b = int(avail_s)
        except ValueError:
            continue
        is_net = _is_network_mount(device, fstype)
        if not is_net and mountpoint in mount_types:
            m_dev, m_fs = mount_types[mountpoint]
            is_net = _is_network_mount(m_dev, m_fs)
        used_pct = round(100.0 * used_b / total_b, 2) if total_b > 0 else 0.0
        parsed_rows.append(
            {
                "device": device,
                "mountpoint": mountpoint,
                "fstype": fstype,
                "total_bytes": total_b,
                "used_bytes": used_b,
                "available_bytes": avail_b,
                "used_pct": used_pct,
                "is_network": is_net,
            }
        )

    has_network = any(bool(row["is_network"]) for row in parsed_rows) or any(
        _is_network_mount(dev, fs) for dev, fs in mount_types.values()
    )
    for row in parsed_rows:
        row["has_network_volumes"] = has_network

    return Observation(data=parsed_rows, observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


async def insp_scheduler(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    async with reader.open_session(timeout_s) as session:
        jobs, warnings = await collect_scheduler_jobs(session)
    return Observation(data=jobs, observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


async def insp_backup_jobs(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    backup_rows: list[dict[str, JsonValue]] = []

    async with reader.open_session(timeout_s) as session:
        jobs, warnings = await collect_scheduler_jobs(session)

        # Deduplicate and read candidate job scripts concurrently over the active SFTP session
        script_paths_ordered: list[str] = []
        seen_scripts: set[str] = set()
        job_script_map: list[str | None] = []
        for job in jobs:
            command = str(job.get("command") or "")
            script_match = re.match(r"^(/[^\s;|&]+)", command)
            if script_match:
                candidate = script_match.group(1)
                if not candidate.startswith(("/usr/bin/", "/bin/", "/usr/sbin/", "/sbin/")):
                    job_script_map.append(candidate)
                    if candidate not in seen_scripts:
                        seen_scripts.add(candidate)
                        script_paths_ordered.append(candidate)
                    continue
            job_script_map.append(None)

        async def _read_script(path: str) -> tuple[str, str]:
            try:
                raw_script = await session.read_file(path, max_bytes=32768)
                return path, raw_script.decode("utf-8", errors="replace")
            except TransportFailure as exc:
                if _is_fatal_transport(exc):
                    raise
            return path, ""

        script_texts: dict[str, str] = {}
        if script_paths_ordered:
            for spath, stext in await asyncio.gather(*(_read_script(p) for p in script_paths_ordered)):
                if stext:
                    script_texts[spath] = stext

        for job, script_path_opt in zip(jobs, job_script_map, strict=True):
            name = str(job.get("name") or "")
            command = str(job.get("command") or "")
            source = str(job.get("source") or "")
            schedule = str(job.get("schedule") or "")

            combined_text = f"{name} {command}"
            if script_path_opt is not None and script_path_opt in script_texts:
                combined_text += "\n" + script_texts[script_path_opt]

            tool = _detect_backup_tool(combined_text)
            if tool is None:
                continue
            target_path = _extract_backup_target(combined_text)
            backup_rows.append(
                {
                    "job": name,
                    "schedule": schedule,
                    "source": source,
                    "tool": tool,
                    "target_path": target_path,
                    "command": command,
                }
            )

    if not backup_rows:
        warnings.append(
            "В доступных настройках планировщика не распознаны задания резервного копирования; "
            "отсутствие записей не исключает внешнее копирование или недоступные скрипты."
        )

    return Observation(data=backup_rows, observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


async def insp_web_sites(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    async with reader.open_session(timeout_s) as session:
        sites, _logs, warnings = await collect_web_configs(session)
    return Observation(data=sites, observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


async def insp_web_logs(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    log_rows: list[dict[str, JsonValue]] = []

    async with reader.open_session(timeout_s) as session:
        _sites, log_specs, warnings = await collect_web_configs(session)
        for spec in log_specs:
            site = spec["site"]
            kind = spec["kind"]
            path = spec["path"]
            try:
                st = await session.stat_path(path, follow_symlinks=True)
            except TransportFailure as exc:
                if _is_fatal_transport(exc):
                    raise
                if exc.error.subcode == "permission-denied":
                    log_rows.append(
                        {
                            "site": site,
                            "path": path,
                            "kind": kind,
                            "exists": None,
                            "readable": False,
                            "size_bytes": None,
                            "mtime": None,
                            "freshness_known": False,
                        }
                    )
                    warnings.append(
                        f"Нет прав на чтение метаданных журнала {path} ({kind}, сайт {site}): свежесть неизвестна."
                    )
                    continue
                raise

            if not st.exists:
                log_rows.append(
                    {
                        "site": site,
                        "path": path,
                        "kind": kind,
                        "exists": False,
                        "readable": False,
                        "size_bytes": None,
                        "mtime": None,
                        "freshness_known": False,
                    }
                )
                warnings.append(f"Настроенный файл журнала {path} ({kind}, сайт {site}) отсутствует на диске.")
                continue

            readable = True
            try:
                await session.read_file(path, max_bytes=1)
            except TransportFailure as exc:
                if _is_fatal_transport(exc):
                    raise
                if exc.error.subcode == "permission-denied":
                    readable = False
                    warnings.append(
                        f"Метаданные журнала {path} ({kind}, сайт {site}) доступны, но чтение содержимого запрещено."
                    )
                else:
                    readable = False
                    warnings.append(f"Не удалось проверить чтение журнала {path}: {exc.error.comment}")

            mtime_str = format_iso_datetime(st.mtime) if st.mtime is not None else None
            log_rows.append(
                {
                    "site": site,
                    "path": path,
                    "kind": kind,
                    "exists": True,
                    "readable": readable,
                    "size_bytes": st.size_bytes,
                    "mtime": mtime_str,
                    "freshness_known": mtime_str is not None,
                }
            )

    return Observation(data=log_rows, observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


def _extract_gpu_devices_from_inspect(obj: dict[str, Any]) -> list[str]:
    devices: list[str] = []
    host_cfg = obj.get("HostConfig")
    if not isinstance(host_cfg, dict):
        return devices
    dev_reqs = host_cfg.get("DeviceRequests")
    if isinstance(dev_reqs, list):
        for req in dev_reqs:
            if not isinstance(req, dict):
                continue
            driver = str(req.get("Driver") or "")
            caps = req.get("Capabilities")
            caps_str = json.dumps(caps, ensure_ascii=False) if caps else ""
            if "gpu" in caps_str.lower() or "nvidia" in driver.lower():
                count = req.get("Count")
                device_ids = req.get("DeviceIDs")
                desc = f"driver={driver or 'default'}"
                if device_ids:
                    desc += f" ids={device_ids}"
                elif count is not None:
                    desc += f" count={count}"
                devices.append(desc)
    raw_devs = host_cfg.get("Devices")
    if isinstance(raw_devs, list):
        for dev in raw_devs:
            if isinstance(dev, dict):
                host_path = str(dev.get("PathOnHost") or "")
                if any(tok in host_path.lower() for tok in ("nvidia", "dri", "kfd", "gpu")):
                    devices.append(host_path)
    return devices


def _extract_mounts_from_inspect(obj: dict[str, Any]) -> list[JsonValue]:
    mounts: list[JsonValue] = []
    raw_mounts = obj.get("Mounts")
    if isinstance(raw_mounts, list):
        for item in raw_mounts:
            if not isinstance(item, dict):
                continue
            mounts.append(
                {
                    "type": str(item.get("Type") or ""),
                    "source": str(item.get("Source") or ""),
                    "destination": str(item.get("Destination") or ""),
                    "rw": bool(item.get("RW", True)),
                }
            )
    return mounts


def _classify_docker_error(exit_status: int, stderr: str) -> tuple[str, str]:
    low = stderr.lower()
    if exit_status == 127 or "no such file" in low and "docker" in low and "sock" not in low:
        return "missing", "Docker CLI не обнаружен на сервере."
    if "permission denied" in low:
        return "permission-denied", "Учётка подключения не имеет прав доступа к сокету Docker."
    if "cannot connect to the docker daemon" in low or "is the docker daemon running" in low or "docker.sock" in low:
        return "daemon-stopped", "Служба Docker не запущена или сокет Docker недоступен."
    return "command-failed", f"Команда docker завершилась с ошибкой (код {exit_status})."


async def insp_docker_containers(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    warnings: list[str] = []

    async with reader.open_session(timeout_s) as session:
        ps_res = await session.run_fixed(("/usr/bin/docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}"))
        if ps_res.exit_status != 0:
            kind, msg = _classify_docker_error(ps_res.exit_status, ps_res.stderr)
            if kind == "permission-denied":
                raise TransportFailure(
                    "permission-denied",
                    msg,
                    "Добавьте учётку в группу docker или проверьте права на /var/run/docker.sock.",
                )
            if kind in {"missing", "daemon-stopped"}:
                return Observation(data=[], observed_at=ctx.now_iso(), warnings=[msg], truncated=False)
            raise TransportFailure("command-failed", msg, "Не удалось опросить Docker Engine.")

        containers: list[dict[str, JsonValue]] = []
        ids: list[str] = []
        for raw_line in ps_res.stdout.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                warnings.append("Пропущена некорректная JSON-строка из docker ps.")
                continue
            cid = str(obj.get("ID") or "")
            name = str(obj.get("Names") or "").lstrip("/")
            ids.append(cid)
            containers.append(
                {
                    "id": cid,
                    "name": name,
                    "image": str(obj.get("Image") or ""),
                    "status": str(obj.get("Status") or ""),
                    "state": str(obj.get("State") or ""),
                    "mounts": [],
                    "gpu_devices": [],
                }
            )

        if ids:
            insp_res = await session.run_fixed(
                ("/usr/bin/docker", "inspect", "--format", "{{json .}}", "--", *ids)
            )
            if insp_res.exit_status == 0:
                by_id: dict[str, dict[str, Any]] = {}
                for raw_line in insp_res.stdout.splitlines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        detail = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(detail, dict) and isinstance(detail.get("Id"), str):
                        by_id[detail["Id"]] = detail
                for container in containers:
                    cid = str(container["id"])
                    detail = by_id.get(cid)
                    if detail is None:
                        # Match prefix if docker ps returned short ID
                        detail = next((val for full_id, val in by_id.items() if full_id.startswith(cid)), None)
                    if detail is not None:
                        container["mounts"] = _extract_mounts_from_inspect(detail)
                        container["gpu_devices"] = list(_extract_gpu_devices_from_inspect(detail))
            else:
                warnings.append("Не удалось выполнить docker inspect: тома и устройства GPU не уточнены.")

    return Observation(data=containers, observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


async def insp_path_check(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, InspectPathCheckArgs):
        raise TypeError(f"Для insp.path_check ожидается InspectPathCheckArgs, получено {type(arguments).__name__}.")
    sem_err = validate_handle_arguments("insp.path_check", arguments)
    if sem_err is not None:
        return sem_err.with_telemetry_meta(build_validation_error_meta("insp.path_check", arguments, sem_err))

    ctx = _ctx_or_default(context)
    target_path = arguments.path
    warnings: list[str] = []

    async with reader.open_session(timeout_s) as session:
        st = await session.stat_path(target_path, follow_symlinks=False)
        if not st.exists:
            return Observation(
                data=[
                    {
                        "path": target_path,
                        "exists": False,
                        "kind": None,
                        "size_bytes": None,
                        "mtime": None,
                        "recent_files": [],
                    }
                ],
                observed_at=ctx.now_iso(),
                warnings=[],
                truncated=False,
            )

        mtime_str = format_iso_datetime(st.mtime) if st.mtime is not None else None
        recent_files: list[JsonValue] = []
        if st.kind == "directory":
            try:
                entries = await session.list_dir(target_path)
                min_dt = datetime.min.replace(tzinfo=UTC)
                entries.sort(
                    key=lambda e: (e.mtime is not None, e.mtime or min_dt, e.name),
                    reverse=True,
                )
                for entry in entries[:20]:
                    recent_files.append(
                        {
                            "name": entry.name,
                            "path": entry.path,
                            "kind": entry.kind,
                            "size_bytes": entry.size_bytes,
                            "mtime": format_iso_datetime(entry.mtime) if entry.mtime is not None else None,
                        }
                    )
            except TransportFailure as exc:
                if _is_fatal_transport(exc):
                    raise
                if exc.error.subcode == "permission-denied":
                    warnings.append(
                        f"Каталог {target_path} существует, но чтение его содержимого запрещено правами учётки."
                    )
                else:
                    raise

    return Observation(
        data=[
            {
                "path": target_path,
                "exists": True,
                "kind": st.kind,
                "size_bytes": st.size_bytes,
                "mtime": mtime_str,
                "recent_files": recent_files,
            }
        ],
        observed_at=ctx.now_iso(),
        warnings=warnings,
        truncated=False,
    )


async def _check_install_policy_readonly(
    session: HostSession,
    uid: str,
    tag: str,
    policy: InstallPolicy,
) -> dict[str, JsonValue]:
    if uid == "0":
        return {
            "operation": f"install:{tag}",
            "allowed": True,
            "detail": "Учётка root (uid=0) имеет полные права без sudo.",
        }
    for step in policy.steps:
        res = await session.run_fixed(("/usr/bin/sudo", "-k", "-n", "-l", "-u", policy.run_as, "--", *step))
        if res.exit_status in (126, 127):
            return {
                "operation": f"install:{tag}",
                "allowed": False,
                "detail": "Утилита sudo недоступна на сервере.",
            }
        combined = f"{res.stdout}\n{res.stderr}"
        if res.exit_status != 0 or _PASSWD_REQUIRED_RE.search(combined):
            return {
                "operation": f"install:{tag}",
                "allowed": False,
                "detail": f"Нет беспарольного права sudo для шага {step[0]}.",
            }
    return {
        "operation": f"install:{tag}",
        "allowed": True,
        "detail": f"Подтверждены беспарольные права sudo для всех шагов профиля {tag}.",
    }


async def insp_account_rights(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    rows: list[dict[str, JsonValue]] = []
    warnings: list[str] = []

    probe_paths: Sequence[tuple[str, str, str]] = (
        ("read:/etc/os-release", "/etc/os-release", "file"),
        ("read:/etc/ssh/sshd_config", "/etc/ssh/sshd_config", "file"),
        ("read:/var/log/syslog", "/var/log/syslog", "file"),
        ("read:/var/log/auth.log", "/var/log/auth.log", "file"),
        ("read:/etc/nginx", "/etc/nginx", "dir"),
        ("stat:/var/run/docker.sock", "/var/run/docker.sock", "stat"),
    )

    async with reader.open_session(timeout_s) as session:
        uid_res, user_res, groups_res = await asyncio.gather(
            session.run_fixed(("/usr/bin/id", "-u")),
            session.run_fixed(("/usr/bin/id", "-un")),
            session.run_fixed(("/usr/bin/id", "-Gn")),
        )

        if uid_res.exit_status != 0 or not uid_res.stdout.strip().isdigit():
            raise TransportFailure(
                "command-failed",
                "Не удалось определить учётку подключения (id -u).",
                "Проверка прав учётки не выполнена.",
            )

        uid_str = uid_res.stdout.strip()
        username = user_res.stdout.strip() if user_res.exit_status == 0 else reader.connection.user
        groups = groups_res.stdout.strip().split() if groups_res.exit_status == 0 else []

        rows.append(
            {
                "operation": "account.identity",
                "allowed": True,
                "detail": f"user={username}, uid={uid_str}, groups={','.join(groups)}",
            }
        )

        async def _probe_one(op_name: str, path: str, mode: str) -> dict[str, JsonValue]:
            try:
                st = await session.stat_path(path)
                if not st.exists:
                    return {"operation": op_name, "allowed": False, "detail": f"Путь {path} отсутствует."}
                if mode == "file":
                    await session.read_file(path, max_bytes=1)
                    return {"operation": op_name, "allowed": True, "detail": f"Файл {path} доступен для чтения."}
                if mode == "dir":
                    await session.list_dir(path)
                    return {
                        "operation": op_name,
                        "allowed": True,
                        "detail": f"Каталог {path} доступен для просмотра.",
                    }
                return {
                    "operation": op_name,
                    "allowed": True,
                    "detail": f"Объект {path} доступен (вид: {st.kind}).",
                }
            except TransportFailure as exc:
                if _is_fatal_transport(exc):
                    raise
                if exc.error.subcode == "permission-denied":
                    return {"operation": op_name, "allowed": False, "detail": f"Нет прав на доступ к {path}."}
                return {"operation": op_name, "allowed": False, "detail": exc.error.comment}

        rows.extend(
            await asyncio.gather(*(_probe_one(op_name, path, mode) for op_name, path, mode in probe_paths))
        )

        if ctx.install_policies is not None:
            policies_map = (
                ctx.install_policies.as_mapping()
                if isinstance(ctx.install_policies, ProfileInstallPolicies)
                else _normalize_policies_mapping(ctx.install_policies)
            )
            policy_rows = await asyncio.gather(
                *(
                    _check_install_policy_readonly(session, uid_str, tag, policy)
                    for tag, policy in policies_map.items()
                )
            )
            rows.extend(policy_rows)

    return Observation(data=rows, observed_at=ctx.now_iso(), warnings=warnings, truncated=False)

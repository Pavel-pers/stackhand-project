"""H09 + Type B of H11/H12. All 10 one-shot and excerpt handles executed read-only over SSH/SFTP."""

from __future__ import annotations

import asyncio
import fnmatch
import json
import math
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta, timezone
from pathlib import PurePosixPath
from typing import Any

from cryptography import x509
from pydantic import JsonValue

from ._context import HostRuntimeContext, WebAccessLogConfig, WebTargetConfig
from .catalog import (
    Arguments,
    DockerLogExcerptArgs,
    HostLogExcerptArgs,
    NowInventoryArgs,
    PathSizeArgs,
    WebAccessExcerptArgs,
    WebCertExpiryArgs,
    Window,
    format_iso_datetime,
    parse_iso_datetime,
)
from .inspection import (
    _is_fatal_transport,
    _parse_meminfo,
    _parse_nginx_config,
    _strip_nginx_comment,
    collect_hardware,
    collect_os_info,
    collect_packages,
    collect_web_configs,
)
from .results import HandleError, HandleResult, Observation, excerpt_entry, invalid_param
from .ssh import HostReader, HostSession, TransportFailure
from .telemetry import build_handle_telemetry_meta, build_validation_error_meta
from .validation import INVALID_PARAM_MESSAGES, ValidationContext, validate_handle_arguments


def _attach_oneshot_meta(
    handle_name: str,
    arguments: Arguments,
    result: HandleResult,
) -> HandleResult:
    meta = build_handle_telemetry_meta(
        handle_name,
        result,
        arguments=arguments,
        source_kind="oneshot_ssh",
    )
    return result.with_telemetry_meta(meta)


def _attach_validation_meta(
    handle_name: str,
    arguments: Arguments,
    error: HandleError,
) -> HandleError:
    return error.with_telemetry_meta(build_validation_error_meta(handle_name, arguments, error))

# ---------------------------------------------------------------------------
# Timestamp parsing for log excerpts (locale-independent)
# ---------------------------------------------------------------------------

_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

_ISO_LOG_RE = re.compile(
    r"(\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?([Zz]|[+-]\d{2}:?\d{2})"
)
_CLF_LOG_RE = re.compile(
    r"\[(\d{2})/([A-Za-z]{3})/(\d{4}):(\d{2}):(\d{2}):(\d{2})\s+([+-]\d{4})\]"
)
_NGINX_ERR_RE = re.compile(r"^(\d{4})/(\d{2})/(\d{2})\s+(\d{2}):(\d{2}):(\d{2})\b")
_SYSLOG_RFC3164_RE = re.compile(r"^([A-Za-z]{3})\s+(\d{1,2})\s+(\d{2}):(\d{2}):(\d{2})\b")

_NOLOGIN_SHELLS = frozenset(
    {
        "",
        "/usr/sbin/nologin",
        "/sbin/nologin",
        "/bin/false",
        "/usr/bin/false",
        "/bin/sync",
        "/sbin/halt",
        "/sbin/shutdown",
    }
)
_SSH_KEY_TYPES = (
    "ssh-ed25519",
    "ssh-rsa",
    "ssh-dss",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "sk-ssh-ed25519@openssh.com",
    "sk-ecdsa-sha2-nistp256@openssh.com",
)
_PEM_CERT_RE = re.compile(
    rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----",
    re.DOTALL,
)


def _ctx_or_default(ctx: HostRuntimeContext | None) -> HostRuntimeContext:
    return ctx if ctx is not None else HostRuntimeContext()


def _parse_tz_offset(raw: str) -> timezone:
    if raw in {"Z", "z"}:
        return UTC
    sign = 1 if raw[0] == "+" else -1
    digits = raw[1:].replace(":", "")
    hours = int(digits[:2])
    minutes = int(digits[2:4])
    return timezone(timedelta(minutes=sign * (hours * 60 + minutes)))


def _parse_log_line_timestamp(line: str, window: Window) -> datetime | None:
    """Parse common Linux/web/Docker log line timestamps into UTC-aware ``datetime``."""
    head = line[:96]

    # 1. ISO 8601 / RFC 3339 (including Docker nanosecond timestamps)
    m_iso = _ISO_LOG_RE.search(head)
    if m_iso:
        base, frac, tz_raw = m_iso.groups()
        micro = int((frac[:6]).ljust(6, "0")) if frac else 0
        try:
            dt = datetime.fromisoformat(base.replace(" ", "T")).replace(
                microsecond=micro,
                tzinfo=_parse_tz_offset(tz_raw),
            )
            return dt.astimezone(UTC)
        except ValueError:
            pass

    # 2. Nginx / Apache Common / Combined Log Format: [27/Oct/2026:06:15:00 +0000]
    m_clf = _CLF_LOG_RE.search(line[:160])
    if m_clf:
        day_s, mon_s, year_s, hh_s, mm_s, ss_s, tz_raw = m_clf.groups()
        mon = _MONTH_MAP.get(mon_s.lower())
        if mon is not None:
            try:
                dt = datetime(
                    int(year_s),
                    mon,
                    int(day_s),
                    int(hh_s),
                    int(mm_s),
                    int(ss_s),
                    tzinfo=_parse_tz_offset(tz_raw),
                )
                return dt.astimezone(UTC)
            except ValueError:
                pass

    # 3. Nginx error log: 2026/10/27 06:15:00
    m_nerr = _NGINX_ERR_RE.match(head)
    if m_nerr:
        year_s, mon_s, day_s, hh_s, mm_s, ss_s = m_nerr.groups()
        tz = window.start_dt.tzinfo or UTC
        try:
            dt = datetime(int(year_s), int(mon_s), int(day_s), int(hh_s), int(mm_s), int(ss_s), tzinfo=tz)
            return dt.astimezone(UTC)
        except ValueError:
            pass

    # 4. RFC 3164 syslog: Oct 27 06:15:00
    m_sys = _SYSLOG_RFC3164_RE.match(head)
    if m_sys:
        mon_s, day_s, hh_s, mm_s, ss_s = m_sys.groups()
        mon = _MONTH_MAP.get(mon_s.lower())
        if mon is not None:
            tz = window.start_dt.tzinfo or UTC
            candidate_years = sorted({window.start_dt.year, window.end_dt.year})
            candidates: list[datetime] = []
            for year in candidate_years:
                try:
                    dt = datetime(year, mon, int(day_s), int(hh_s), int(mm_s), int(ss_s), tzinfo=tz).astimezone(UTC)
                    candidates.append(dt)
                except ValueError:
                    continue
            for dt in candidates:
                if window.start_utc <= dt < window.end_utc:
                    return dt
            if candidates:
                return min(candidates, key=lambda dt: abs((dt - window.end_utc).total_seconds()))

    return None


# ---------------------------------------------------------------------------
# 1. host.now_resources
# ---------------------------------------------------------------------------


def _parse_proc_stat_cpu(text: str) -> tuple[int, int] | None:
    """Return ``(idle_ticks, total_ticks)`` from aggregate ``cpu `` line in ``/proc/stat``."""
    for line in text.splitlines():
        if line.startswith("cpu "):
            parts = line.split()[1:]
            if len(parts) < 4:
                return None
            try:
                nums = [int(tok) for tok in parts[:8]]
            except ValueError:
                return None
            idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
            total = sum(nums)
            return idle, total
    return None


async def host_now_resources(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    warnings: list[str] = []
    first_error: TransportFailure | None = None
    any_data = False

    cpu_pct: float | None = None
    mem_total_bytes: int | None = None
    mem_used_bytes: int | None = None
    mem_available_bytes: int | None = None
    mem_pct: float | None = None
    top_processes: list[dict[str, JsonValue]] = []

    async with reader.open_session(timeout_s) as session:
        # 1. CPU delta from two /proc/stat snapshots
        try:
            raw_stat_1 = await session.read_file("/proc/stat")
            sample_1 = _parse_proc_stat_cpu(raw_stat_1.decode("utf-8", errors="replace"))
            if ctx.cpu_sample_interval_s > 0:
                await asyncio.sleep(ctx.cpu_sample_interval_s)
            raw_stat_2 = await session.read_file("/proc/stat")
            sample_2 = _parse_proc_stat_cpu(raw_stat_2.decode("utf-8", errors="replace"))
            if sample_1 is None or sample_2 is None:
                warnings.append("Не удалось разобрать агрегированные счётчики CPU в /proc/stat.")
            else:
                idle_1, total_1 = sample_1
                idle_2, total_2 = sample_2
                total_delta = total_2 - total_1
                idle_delta = idle_2 - idle_1
                if total_delta > 0:
                    busy = max(0, total_delta - idle_delta)
                    cpu_pct = round(min(100.0, (100.0 * busy) / total_delta), 2)
                    any_data = True
                else:
                    warnings.append("Счётчики CPU в /proc/stat не изменились за интервал разового замера.")
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            first_error = first_error or exc
            warnings.append(f"Не удалось измерить загрузку CPU из /proc/stat: {exc.error.comment}")

        # 2. Memory from /proc/meminfo
        try:
            raw_mem = await session.read_file("/proc/meminfo")
            mem_info = _parse_meminfo(raw_mem.decode("utf-8", errors="replace"))
            total_b = mem_info.get("MemTotal")
            if total_b is not None and total_b > 0:
                avail_b = mem_info.get("MemAvailable")
                if avail_b is None:
                    avail_b = (
                        mem_info.get("MemFree", 0)
                        + mem_info.get("Buffers", 0)
                        + mem_info.get("Cached", 0)
                    )
                used_b = max(0, total_b - avail_b)
                mem_total_bytes = total_b
                mem_available_bytes = avail_b
                mem_used_bytes = used_b
                mem_pct = round((100.0 * used_b) / total_b, 2)
                any_data = True
            else:
                warnings.append("Не удалось определить объём памяти из /proc/meminfo.")
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            first_error = first_error or exc
            warnings.append(f"Не удалось прочитать /proc/meminfo: {exc.error.comment}")

        # 3. Leading processes via ps
        ps_res = await session.run_fixed(
            ("/usr/bin/ps", "-eo", "pid=,comm=,%cpu=,%mem=,rss=,user=", "--sort=-%cpu", "--no-headers")
        )
        if ps_res.exit_status == 0:
            for raw_line in ps_res.stdout.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                parts = line.split(None, 5)
                if len(parts) < 6:
                    continue
                try:
                    pid = int(parts[0])
                    name = parts[1]
                    p_cpu = float(parts[2])
                    p_mem = float(parts[3])
                    rss_bytes = int(parts[4]) * 1024
                    user = parts[5]
                except ValueError:
                    continue
                top_processes.append(
                    {
                        "pid": pid,
                        "name": name,
                        "cpu_pct": p_cpu,
                        "mem_pct": p_mem,
                        "rss_bytes": rss_bytes,
                        "user": user,
                    }
                )
                if len(top_processes) >= 10:
                    break
            any_data = True
        else:
            if first_error is None:
                first_error = TransportFailure(
                    "command-failed",
                    f"Команда ps завершилась с ошибкой (код {ps_res.exit_status}).",
                    "Не удалось получить список текущих процессов.",
                )
            warnings.append(f"Не удалось получить список ведущих процессов ps (код {ps_res.exit_status}).")

    if not any_data:
        if first_error is not None:
            raise first_error
        raise TransportFailure(
            "command-failed",
            "Не удалось получить текущие показатели ресурсов ОС.",
            "Счётчики ОС и список процессов недоступны.",
        )

    top_name: str | None = str(top_processes[0]["name"]) if top_processes else None
    row: dict[str, JsonValue] = {
        "cpu_pct": cpu_pct,
        "mem_pct": mem_pct,
        "mem_total_bytes": mem_total_bytes,
        "mem_used_bytes": mem_used_bytes,
        "mem_available_bytes": mem_available_bytes,
        "top_process": top_name,
        "top_processes": list(top_processes),
    }
    return Observation(data=[row], observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


# ---------------------------------------------------------------------------
# 2. host.now_inventory
# ---------------------------------------------------------------------------


async def host_now_inventory(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, NowInventoryArgs):
        raise TypeError(f"Для host.now_inventory ожидается NowInventoryArgs, получено {type(arguments).__name__}.")
    ctx = _ctx_or_default(context)
    section = arguments.section
    warnings: list[str] = []

    async with reader.open_session(timeout_s) as session:
        if section == "hardware":
            hw, hw_warn = await collect_hardware(session)
            warnings.extend(hw_warn)
            payload: dict[str, JsonValue] = {"section": "hardware", **hw}
        elif section == "os":
            os_info, os_warn = await collect_os_info(session)
            warnings.extend(os_warn)
            payload = {"section": "os", **os_info}
        elif section == "packages":
            pkg_info, pkg_warn = await collect_packages(session)
            warnings.extend(pkg_warn)
            payload = {"section": "packages", **pkg_info}
        else:
            hw, hw_warn = await collect_hardware(session)
            os_info, os_warn = await collect_os_info(session)
            pkg_info, pkg_warn = await collect_packages(session)
            warnings.extend(hw_warn + os_warn + pkg_warn)
            payload = {
                "section": "all",
                "hardware": hw,
                "os": os_info,
                "packages": pkg_info,
            }

    return Observation(data=[payload], observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


# ---------------------------------------------------------------------------
# 3. host.path_size
# ---------------------------------------------------------------------------


async def host_path_size(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, PathSizeArgs):
        raise TypeError(f"Для host.path_size ожидается PathSizeArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.path_size", arguments)
    if pre_err is not None:
        return _attach_validation_meta("host.path_size", arguments, pre_err)

    ctx = _ctx_or_default(context)
    root_path = arguments.path
    warnings: list[str] = []
    partial = False
    total_bytes = 0
    file_count = 0
    files: list[tuple[int, str, str | None]] = []

    async with reader.open_session(timeout_s) as session:
        st = await session.stat_path(root_path, follow_symlinks=True)
        if not st.exists:
            raise TransportFailure(
                "source-missing",
                f"Указанный каталог {root_path} отсутствует на выбранном сервере.",
                "Проверьте путь к каталогу на сервере.",
            )
        type_err = validate_handle_arguments("host.path_size", arguments, ValidationContext(path_kind=st.kind))
        if type_err is not None:
            return type_err

        # Iterative SFTP traversal without following symlinks to avoid cycles
        stack: list[str] = [root_path]
        visited: set[str] = set()
        while stack:
            current = stack.pop()
            if current in visited:
                continue
            visited.add(current)
            try:
                entries = await session.list_dir(current)
            except TransportFailure as exc:
                if _is_fatal_transport(exc):
                    raise
                if current == root_path:
                    raise
                partial = True
                warnings.append(f"Подкаталог {current} недоступен ({exc.error.subcode}): размер подсчитан частично.")
                continue

            for entry in entries:
                if entry.kind == "directory":
                    stack.append(entry.path)
                elif entry.kind == "file":
                    fsize = entry.size_bytes if entry.size_bytes is not None else 0
                    total_bytes += fsize
                    file_count += 1
                    mtime_str = format_iso_datetime(entry.mtime) if entry.mtime is not None else None
                    files.append((fsize, entry.path, mtime_str))

    files.sort(key=lambda item: (-item[0], item[1]))
    largest_files: list[JsonValue] = [
        {"path": fpath, "size_bytes": fsize, "mtime": fmtime}
        for fsize, fpath, fmtime in files[:20]
    ]

    return Observation(
        data=[
            {
                "path": root_path,
                "size_bytes": total_bytes,
                "file_count": file_count,
                "partial": partial,
                "largest_files": largest_files,
            }
        ],
        observed_at=ctx.now_iso(),
        warnings=warnings,
        truncated=False,
    )


# ---------------------------------------------------------------------------
# 4. host.log_excerpt
# ---------------------------------------------------------------------------


def _filter_log_lines(
    raw_lines: Sequence[str],
    window: Window,
    literal_filter: str,
) -> tuple[list[tuple[datetime, int, str]], int]:
    """Filter lines strictly into ``[window.start_utc, window.end_utc)`` matching ``literal_filter``."""
    matched: list[tuple[datetime, int, str]] = []
    unparsed_count = 0
    start_utc = window.start_utc
    end_utc = window.end_utc

    for idx, line in enumerate(raw_lines):
        if not line:
            continue
        ts = _parse_log_line_timestamp(line, window)
        if ts is None:
            unparsed_count += 1
            continue
        if start_utc <= ts < end_utc and literal_filter in line:
            matched.append((ts, idx, line))

    matched.sort(key=lambda item: (item[0], item[1]))
    return matched, unparsed_count


async def host_log_excerpt(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, HostLogExcerptArgs):
        raise TypeError(f"Для host.log_excerpt ожидается HostLogExcerptArgs, получено {type(arguments).__name__}.")
    pre_err = validate_handle_arguments("host.log_excerpt", arguments)
    if pre_err is not None:
        return _attach_validation_meta("host.log_excerpt", arguments, pre_err)

    ctx = _ctx_or_default(context)
    target_path = arguments.path
    warnings: list[str] = []

    async with reader.open_session(timeout_s) as session:
        st = await session.stat_path(target_path, follow_symlinks=True)
        if not st.exists:
            raise TransportFailure(
                "source-missing",
                f"Файл журнала {target_path} отсутствует на выбранном сервере.",
                "Проверьте путь к файлу журнала.",
            )
        type_err = validate_handle_arguments(
            "host.log_excerpt", arguments, ValidationContext(path_kind=st.kind)
        )
        if type_err is not None:
            return type_err

        raw_bytes = await session.read_file(target_path)

    text = raw_bytes.decode("utf-8", errors="replace")
    matched, unparsed = _filter_log_lines(text.splitlines(), arguments.window, arguments.filter)
    if unparsed > 0:
        warnings.append(f"В журнале {target_path} пропущено строк без распознаваемой метки времени: {unparsed}.")

    truncated = len(matched) > arguments.max_lines
    kept_lines = [line for _, _, line in matched[: arguments.max_lines]]
    entry = excerpt_entry(source=target_path, window=arguments.window, lines=kept_lines)

    return _attach_oneshot_meta(
        "host.log_excerpt",
        arguments,
        Observation(
            data=[entry],
            observed_at=ctx.now_iso(),
            warnings=warnings,
            truncated=truncated,
        ),
    )


# ---------------------------------------------------------------------------
# Shared read-only web config auto-discovery helpers (H-P8 / H-P10)
# ---------------------------------------------------------------------------

_GENERIC_WEB_CONFIG_STEMS = frozenset({"default", "default-ssl", "000-default", "nginx"})
_IPV4_ONLY_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
_IPV6_PORT_RE = re.compile(r"^\[[^\]]+\]:(\d+)$")


def _is_concrete_site_name(name: str) -> bool:
    stripped = name.strip()
    return bool(stripped) and stripped != "_" and "*" not in stripped and not stripped.startswith("~")


def _canonical_site_info(entry: Mapping[str, JsonValue]) -> tuple[str, bool]:
    """Return ``(canonical_site_id, is_concrete)`` for a parsed web site entry."""
    raw_domains = entry.get("domains")
    concrete_domains: list[str] = []
    if isinstance(raw_domains, list):
        for dom in raw_domains:
            if isinstance(dom, str) and _is_concrete_site_name(dom):
                concrete_domains.append(dom.strip())

    raw_site = entry.get("site")
    config_source = str(entry.get("config_source") or "")
    config_stem = PurePosixPath(config_source).stem if config_source else ""

    if concrete_domains:
        return concrete_domains[0], True
    if isinstance(raw_site, str) and _is_concrete_site_name(raw_site):
        cleaned = raw_site.strip()
        return cleaned, cleaned not in _GENERIC_WEB_CONFIG_STEMS
    if config_stem:
        return config_stem, config_stem not in _GENERIC_WEB_CONFIG_STEMS
    return "default", False


async def _read_nginx_conf_fallback(
    session: HostSession,
    warnings: list[str],
) -> str | None:
    """Read ``/etc/nginx/nginx.conf`` read-only if present; record permission warnings cleanly."""
    try:
        st = await session.stat_path("/etc/nginx/nginx.conf")
        if st.exists and st.kind in {"file", "symlink"}:
            raw_conf = await session.read_file("/etc/nginx/nginx.conf")
            return raw_conf.decode("utf-8", errors="replace")
    except TransportFailure as exc:
        if _is_fatal_transport(exc):
            raise
        if exc.error.subcode == "permission-denied":
            warnings.append("Нет прав на чтение конфигурации nginx /etc/nginx/nginx.conf.")
    return None


async def _collect_web_configs_with_nginx_fallback(
    session: HostSession,
) -> tuple[list[dict[str, JsonValue]], list[dict[str, str]], list[str], str | None, bool]:
    """Run ``collect_web_configs`` plus ``/etc/nginx/nginx.conf`` fallback when no sites were found.

    Returns ``(raw_sites, raw_logs, warnings, nginx_conf_text, nginx_conf_checked)``.
    """
    raw_sites, raw_logs, warnings = await collect_web_configs(session)
    nginx_conf_text: str | None = None
    nginx_conf_checked = False
    if not raw_sites:
        nginx_conf_checked = True
        nginx_conf_text = await _read_nginx_conf_fallback(session, warnings)
        if nginx_conf_text is not None:
            n_sites, n_logs = _parse_nginx_config(nginx_conf_text, "/etc/nginx/nginx.conf")
            raw_sites.extend(n_sites)
            raw_logs.extend(n_logs)
    return raw_sites, raw_logs, warnings, nginx_conf_text, nginx_conf_checked


def _extract_port_from_addr_token(token: str, *, default_port: int | None = None) -> int | None:
    tok = token.strip()
    if not tok or tok.startswith("unix:"):
        return None
    if tok.isdigit():
        port = int(tok)
        return port if 1 <= port <= 65535 else None
    ipv6_match = _IPV6_PORT_RE.match(tok)
    if ipv6_match is not None:
        port = int(ipv6_match.group(1))
        return port if 1 <= port <= 65535 else None
    if ":" in tok:
        _, maybe_port = tok.rsplit(":", 1)
        if maybe_port.isdigit():
            port = int(maybe_port)
            return port if 1 <= port <= 65535 else None
        if maybe_port == "*":
            return default_port
        return None
    if tok in {"*", "_default_"} or _IPV4_ONLY_RE.match(tok):
        return default_port
    return None


def _parse_listen_ports(
    listen_values: Sequence[str],
    *,
    server_type: str,
    has_ssl_cert: bool,
) -> list[tuple[int, bool]]:
    """Extract ``(port, is_ssl)`` pairs from parsed Nginx ``listen`` or Apache ``VirtualHost`` specs."""
    parsed: list[tuple[int, bool]] = []
    for raw_spec in listen_values:
        spec = raw_spec.strip()
        if not spec:
            continue
        tokens = spec.split()
        if not tokens:
            continue
        if server_type == "apache":
            default_port = 443 if has_ssl_cert else 80
            for tok in tokens:
                port = _extract_port_from_addr_token(tok, default_port=default_port)
                if port is None:
                    continue
                is_ssl = has_ssl_cert or port == 443
                parsed.append((port, is_ssl))
        else:
            addr_tok = tokens[0]
            flags = {t.lower() for t in tokens[1:]}
            explicit_ssl = "ssl" in flags or "quic" in flags
            default_port = 443 if explicit_ssl else 80
            port = _extract_port_from_addr_token(addr_tok, default_port=default_port)
            if port is None:
                continue
            is_ssl = explicit_ssl or (port == 443 and has_ssl_cert)
            parsed.append((port, is_ssl))
    return parsed


async def _discover_web_targets(
    session: HostSession,
) -> tuple[list[WebTargetConfig], list[str]]:
    """Auto-discover local HTTP(S) probe targets from Nginx/Apache configs inside a read-only session.

    Prefers plain HTTP (non-SSL) local loopback ports (``http://127.0.0.1:<port>/``) when present
    to avoid missing local DNS entries and self-signed TLS curl failures, deduplicating by port.
    """
    raw_sites, _, warnings, _, _ = await _collect_web_configs_with_nginx_fallback(session)
    http_candidates: list[tuple[int, str, bool]] = []
    ssl_candidates: list[tuple[int, str, bool]] = []

    for entry in raw_sites:
        raw_listen = entry.get("listen")
        if not isinstance(raw_listen, list) or not raw_listen:
            continue
        listen_strs = [str(item) for item in raw_listen if isinstance(item, str)]
        server_type = str(entry.get("server_type") or "").lower()
        raw_cert = entry.get("ssl_certificate")
        has_ssl_cert = isinstance(raw_cert, str) and bool(raw_cert.strip())
        site_id, is_concrete = _canonical_site_info(entry)

        for port, is_ssl in _parse_listen_ports(
            listen_strs,
            server_type=server_type,
            has_ssl_cert=has_ssl_cert,
        ):
            if is_ssl:
                ssl_candidates.append((port, site_id, is_concrete))
            else:
                http_candidates.append((port, site_id, is_concrete))

    if http_candidates:
        scheme = "http"
        chosen = http_candidates
    elif ssl_candidates:
        scheme = "https"
        chosen = ssl_candidates
    else:
        return [], warnings

    by_port: dict[int, tuple[str, bool]] = {}
    for port, site_id, is_concrete in chosen:
        existing = by_port.get(port)
        if existing is None or (is_concrete and not existing[1]):
            by_port[port] = (site_id, is_concrete)

    targets = [
        WebTargetConfig(
            target_id=f"{site_id}:{port}",
            url=f"{scheme}://127.0.0.1:{port}/",
            site=site_id,
        )
        for port, (site_id, _is_concrete) in sorted(by_port.items())
    ]
    return targets, warnings


def _extract_nginx_global_access_logs(text: str) -> list[str]:
    """Extract top-level / ``http``-block ``access_log`` paths outside ``server`` blocks."""
    global_logs: list[str] = []
    stack: list[str] = []
    in_server = False
    server_depth = 0
    buf_stmt = ""

    def _handle_stmt(stmt: str) -> None:
        if in_server:
            return
        tokens = stmt.strip().split()
        if len(tokens) < 2 or tokens[0].lower() != "access_log":
            return
        path = tokens[1].strip("'\"")
        if (
            path.lower() != "off"
            and path.startswith("/")
            and path != "/dev/null"
            and "$" not in path
            and "\x00" not in path
            and path not in global_logs
        ):
            global_logs.append(path)

    for raw_line in text.splitlines():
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
            elif ch == "}":
                if buf_stmt.strip():
                    _handle_stmt(buf_stmt)
                    buf_stmt = ""
                if stack:
                    if in_server and len(stack) == server_depth:
                        in_server = False
                        server_depth = 0
                    stack.pop()
            elif ch == ";":
                if buf_stmt.strip():
                    _handle_stmt(buf_stmt)
                buf_stmt = ""
            else:
                buf_stmt += ch

    return global_logs


async def _discover_web_access_logs(
    session: HostSession,
) -> tuple[list[WebAccessLogConfig], list[str]]:
    """Auto-discover active Nginx/Apache access log paths inside an already-open read-only session."""
    raw_sites, raw_logs, warnings, nginx_conf_text, nginx_conf_checked = (
        await _collect_web_configs_with_nginx_fallback(session)
    )

    site_is_concrete: dict[str, bool] = {}
    nginx_concrete_sites: list[str] = []
    has_nginx_site = False
    has_nginx_access_log = False

    for entry in raw_sites:
        canonical_site, is_concrete = _canonical_site_info(entry)
        site_is_concrete[canonical_site] = site_is_concrete.get(canonical_site, False) or is_concrete
        raw_site_val = entry.get("site")
        if isinstance(raw_site_val, str) and raw_site_val.strip():
            cleaned_raw_site = raw_site_val.strip()
            site_is_concrete[cleaned_raw_site] = site_is_concrete.get(cleaned_raw_site, False) or is_concrete
        if str(entry.get("server_type") or "").lower() == "nginx":
            has_nginx_site = True
            if is_concrete and canonical_site not in nginx_concrete_sites:
                nginx_concrete_sites.append(canonical_site)
            entry_access = entry.get("access_logs")
            if isinstance(entry_access, list) and entry_access:
                has_nginx_access_log = True

    order: list[str] = []
    by_path: dict[str, tuple[str | None, bool]] = {}

    def _add_access_log(path: str, site: str | None, is_concrete: bool) -> None:
        if path not in by_path:
            order.append(path)
            by_path[path] = (site, is_concrete)
            return
        cur_site, cur_concrete = by_path[path]
        if site is not None and (cur_site is None or (is_concrete and not cur_concrete)):
            by_path[path] = (site, is_concrete)

    for spec in raw_logs:
        if spec.get("kind") != "access":
            continue
        raw_path = spec.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        path = raw_path.strip()
        if "\x00" in path or "$" in path:
            warnings.append(
                f"Пропущен динамический или некорректный путь журнала обращений в конфигурации: {path}."
            )
            continue
        if not path.startswith("/") or path == "/dev/null":
            continue
        raw_site = spec.get("site")
        site = raw_site.strip() if isinstance(raw_site, str) and raw_site.strip() else None
        is_concrete = bool(
            site is not None
            and site_is_concrete.get(
                site,
                _is_concrete_site_name(site) and site not in _GENERIC_WEB_CONFIG_STEMS,
            )
        )
        _add_access_log(path, site, is_concrete)

    if (has_nginx_site and not has_nginx_access_log) or not order:
        if not nginx_conf_checked:
            nginx_conf_text = await _read_nginx_conf_fallback(session, warnings)
        if nginx_conf_text is not None:
            global_paths = _extract_nginx_global_access_logs(nginx_conf_text)
            inferred_site: str | None = (
                nginx_concrete_sites[0] if len(nginx_concrete_sites) == 1 else None
            )
            for gpath in global_paths:
                _add_access_log(gpath, inferred_site, inferred_site is not None)

    discovered = [WebAccessLogConfig(path=path, site=by_path[path][0]) for path in order]
    return discovered, warnings


# ---------------------------------------------------------------------------
# 5. web.now_probe
# ---------------------------------------------------------------------------


def _parse_curl_probe_metrics(stdout: str) -> tuple[int | None, float | None]:
    line = stdout.strip().splitlines()[-1] if stdout.strip() else ""
    parts = line.split("\t")
    http_status: int | None = None
    latency_ms: float | None = None
    if parts and parts[0].strip().isdigit():
        code = int(parts[0].strip())
        if code > 0:
            http_status = code
    if len(parts) >= 2:
        try:
            latency_ms = round(float(parts[1].strip()) * 1000.0, 2)
        except ValueError:
            pass
    return http_status, latency_ms


async def web_now_probe(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)

    probe_timeout = max(1, math.ceil(min(ctx.web_probe_timeout_s, timeout_s)))
    warnings: list[str] = []
    results: list[dict[str, JsonValue]] = []

    async with reader.open_session(timeout_s) as session:
        targets: Sequence[WebTargetConfig] = ctx.web_targets
        if not targets:
            discovered_targets, discover_warnings = await _discover_web_targets(session)
            warnings.extend(discover_warnings)
            if not discovered_targets:
                raise TransportFailure(
                    "source-missing",
                    "Для выбранного сервера не настроены цели HTTP-пробы.",
                    "Настройте цели веб-сайтов в конфигурации сервера.",
                )
            targets = discovered_targets

        for target in targets:
            res = await session.run_fixed(
                (
                    "/usr/bin/curl",
                    "-sS",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}\t%{time_total}\n",
                    "--max-time",
                    str(probe_timeout),
                    "--",
                    target.url,
                )
            )
            if res.exit_status == 127:
                raise TransportFailure(
                    "source-missing",
                    "Утилита curl для выполнения HTTP-пробы отсутствует на сервере.",
                    "Установите curl или проверьте его доступность.",
                )
            if res.exit_status == 126:
                raise TransportFailure(
                    "permission-denied",
                    "Учётка не имеет прав на запуск утилиты curl для HTTP-пробы.",
                    "Проверьте права на выполнение /usr/bin/curl.",
                )

            http_status, latency_ms = _parse_curl_probe_metrics(res.stdout)
            if res.exit_status == 0 and http_status is not None:
                ok = 200 <= http_status < 400
                err_msg: str | None = None if ok else f"HTTP {http_status}"
            else:
                ok = False
                err_msg = res.stderr.strip() or f"curl exit {res.exit_status}"

            results.append(
                {
                    "target": target.target_id,
                    "site": target.site,
                    "url": target.url,
                    "ok": ok,
                    "http_status": http_status,
                    "latency_ms": latency_ms,
                    "error": err_msg,
                }
            )

    return Observation(data=results, observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


# ---------------------------------------------------------------------------
# 6. web.access_excerpt
# ---------------------------------------------------------------------------


async def web_access_excerpt(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, WebAccessExcerptArgs):
        raise TypeError(
            f"Для web.access_excerpt ожидается WebAccessExcerptArgs, получено {type(arguments).__name__}."
        )
    pre_err = validate_handle_arguments("web.access_excerpt", arguments)
    if pre_err is not None:
        return _attach_validation_meta("web.access_excerpt", arguments, pre_err)

    ctx = _ctx_or_default(context)
    warnings: list[str] = []
    first_error: TransportFailure | None = None
    readable_logs: list[WebAccessLogConfig] = []
    global_matches: list[tuple[datetime, int, int, str]] = []

    async with reader.open_session(timeout_s) as session:
        access_logs: Sequence[WebAccessLogConfig] = ctx.web_access_logs
        if not access_logs:
            discovered_logs, discover_warnings = await _discover_web_access_logs(session)
            warnings.extend(discover_warnings)
            if not discovered_logs:
                raise TransportFailure(
                    "source-missing",
                    "Для выбранного сервера не настроены журналы обращений веб-сайтов.",
                    "Настройте пути журналов обращений сайтов в конфигурации сервера.",
                )
            access_logs = discovered_logs

        for log_cfg in access_logs:
            site_label = f"сайт {log_cfg.site}" if log_cfg.site else "без привязки к сайту"
            try:
                st = await session.stat_path(log_cfg.path, follow_symlinks=True)
                if not st.exists:
                    raise TransportFailure(
                        "source-missing",
                        f"Журнал обращений {log_cfg.path} ({site_label}) отсутствует.",
                        "Проверьте наличие файла журнала на сервере.",
                    )
                if st.kind not in {"file", "regular", "log"}:
                    raise TransportFailure(
                        "command-failed",
                        f"Путь журнала {log_cfg.path} ({site_label}) не является обычным файлом (вид: {st.kind}).",
                        "Проверьте настройку пути к журналу обращений.",
                    )
                raw_bytes = await session.read_file(log_cfg.path)
            except TransportFailure as exc:
                if _is_fatal_transport(exc):
                    raise
                first_error = first_error or exc
                warnings.append(
                    f"Не удалось прочитать журнал обращений {log_cfg.path} ({site_label}): {exc.error.comment}"
                )
                continue

            read_idx = len(readable_logs)
            readable_logs.append(log_cfg)
            if log_cfg.site is None:
                warnings.append(
                    f"Журнал обращений {log_cfg.path} не привязан к конкретному сайту: атрибуция ограничена файлом."
                )

            text = raw_bytes.decode("utf-8", errors="replace")
            matched, unparsed = _filter_log_lines(text.splitlines(), arguments.window, arguments.filter)
            if unparsed > 0:
                warnings.append(
                    f"В журнале {log_cfg.path} ({site_label}) пропущено строк без метки времени: {unparsed}."
                )
            for ts, line_idx, line in matched:
                global_matches.append((ts, read_idx, line_idx, line))

    if not readable_logs:
        if first_error is not None:
            raise first_error
        raise TransportFailure(
            "source-missing",
            "Ни один из журналов обращений сайтов не удалось прочитать.",
            "Проверьте пути и права чтения журналов веб-сервера.",
        )

    global_matches.sort(key=lambda item: (item[0], item[1], item[2]))
    truncated = len(global_matches) > arguments.max_lines
    kept = global_matches[: arguments.max_lines]

    lines_by_log: list[list[str]] = [[] for _ in readable_logs]
    for _ts, read_idx, _line_idx, line in kept:
        lines_by_log[read_idx].append(line)

    entries: list[dict[str, JsonValue]] = [
        excerpt_entry(
            source=log_cfg.path,
            window=arguments.window,
            lines=lines_by_log[idx],
            site=log_cfg.site,
        )
        for idx, log_cfg in enumerate(readable_logs)
    ]

    return _attach_oneshot_meta(
        "web.access_excerpt",
        arguments,
        Observation(
            data=entries,
            observed_at=ctx.now_iso(),
            warnings=warnings,
            truncated=truncated,
        ),
    )


# ---------------------------------------------------------------------------
# 7. docker.now_containers
# ---------------------------------------------------------------------------


async def docker_now_containers(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    warnings: list[str] = []

    async with reader.open_session(timeout_s) as session:
        res = await session.run_fixed(("/usr/bin/docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}"))

    if res.exit_status != 0:
        low = res.stderr.lower()
        if res.exit_status == 127:
            raise TransportFailure(
                "source-missing",
                "Интерфейс Docker CLI отсутствует на выбранном сервере.",
                "Проверьте наличие Docker на сервере.",
            )
        if "permission denied" in low:
            raise TransportFailure(
                "permission-denied",
                "Учётка не имеет прав доступа к сокету Docker.",
                "Проверьте членство учётки в группе docker или права на /var/run/docker.sock.",
            )
        if "cannot connect to the docker daemon" in low or "is the docker daemon running" in low:
            raise TransportFailure(
                "source-missing",
                "Источник состояния Docker Engine недоступен (демон не запущен или сокет отсутствует).",
                "Проверьте состояние службы docker на сервере.",
            )
        raise TransportFailure(
            "command-failed",
            f"Опрос контейнеров Docker завершился с ошибкой (код {res.exit_status}).",
            "Не удалось получить текущее состояние контейнеров.",
        )

    rows: list[dict[str, JsonValue]] = []
    for raw_line in res.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            warnings.append("Пропущена некорректная JSON-строка из docker ps.")
            continue
        rows.append(
            {
                "id": str(obj.get("ID") or ""),
                "name": str(obj.get("Names") or "").lstrip("/"),
                "image": str(obj.get("Image") or ""),
                "status": str(obj.get("Status") or ""),
                "state": str(obj.get("State") or ""),
            }
        )

    return Observation(data=rows, observed_at=ctx.now_iso(), warnings=warnings, truncated=False)


# ---------------------------------------------------------------------------
# 8. docker.log_excerpt
# ---------------------------------------------------------------------------


def _is_docker_ambiguous_error(stderr: str) -> bool:
    low = stderr.lower()
    return (
        "multiple ids found" in low
        or "multiple containers" in low
        or "ambiguous" in low
        or "multiple matches" in low
    )


async def docker_log_excerpt(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, DockerLogExcerptArgs):
        raise TypeError(
            f"Для docker.log_excerpt ожидается DockerLogExcerptArgs, получено {type(arguments).__name__}."
        )
    pre_err = validate_handle_arguments("docker.log_excerpt", arguments)
    if pre_err is not None:
        return _attach_validation_meta("docker.log_excerpt", arguments, pre_err)

    ctx = _ctx_or_default(context)
    warnings: list[str] = []

    async with reader.open_session(timeout_s) as session:
        # Resolve container via standard Docker Engine interface (never calling docker.now_containers)
        insp = await session.run_fixed(
            ("/usr/bin/docker", "inspect", "--format", "{{.Id}}\t{{.Name}}", "--", arguments.container)
        )
        if insp.exit_status == 127:
            raise TransportFailure(
                "source-missing",
                "Интерфейс Docker CLI отсутствует на выбранном сервере.",
                "Проверьте наличие Docker на сервере.",
            )
        if insp.exit_status != 0:
            if _is_docker_ambiguous_error(insp.stderr):
                amb_err = validate_handle_arguments(
                    "docker.log_excerpt",
                    arguments,
                    ValidationContext(container_ambiguous=True),
                )
                assert amb_err is not None
                return amb_err
            low_err = insp.stderr.lower()
            if "permission denied" in low_err:
                raise TransportFailure(
                    "permission-denied",
                    "Учётка не имеет прав доступа к Docker для чтения журнала контейнера.",
                    "Проверьте права доступа учётки к сокету Docker.",
                )
            if "no such" in low_err or "not found" in low_err:
                raise TransportFailure(
                    "source-missing",
                    f"Контейнер {arguments.container} не найден в Docker Engine.",
                    "Проверьте имя или идентификатор контейнера.",
                )
            raise TransportFailure(
                "command-failed",
                f"Не удалось проверить контейнер {arguments.container} через Docker Engine (код {insp.exit_status}).",
                "Операция чтения состояния контейнера завершилась ошибкой.",
            )

        resolved_lines = [line.strip() for line in insp.stdout.splitlines() if line.strip()]
        if len(resolved_lines) > 1:
            amb_err = validate_handle_arguments(
                "docker.log_excerpt",
                arguments,
                ValidationContext(container_matches=resolved_lines),
            )
            assert amb_err is not None
            return amb_err
        if not resolved_lines:
            raise TransportFailure(
                "source-missing",
                f"Контейнер {arguments.container} не найден в Docker Engine.",
                "Проверьте имя или идентификатор контейнера.",
            )

        parts = resolved_lines[0].split("\t", 1)
        container_id = parts[0].strip()
        container_name = parts[1].strip().lstrip("/") if len(parts) > 1 else ""
        source_label = container_name or container_id

        since_iso = format_iso_datetime(arguments.window.start_utc)
        until_iso = format_iso_datetime(arguments.window.end_utc)
        logs_res = await session.run_fixed(
            (
                "/usr/bin/docker",
                "logs",
                "--timestamps",
                "--since",
                since_iso,
                "--until",
                until_iso,
                "--",
                container_id,
            )
        )
        if logs_res.exit_status != 0:
            low_log_err = logs_res.stderr.lower()
            if "permission denied" in low_log_err:
                raise TransportFailure(
                    "permission-denied",
                    f"Нет прав на чтение журнала контейнера {source_label}.",
                    "Проверьте права доступа учётки к Docker Engine.",
                )
            if (
                "does not support reading" in low_log_err
                or "no such" in low_log_err
                or "not found" in low_log_err
            ):
                raise TransportFailure(
                    "source-missing",
                    f"Журнал контейнера {source_label} недоступен для чтения.",
                    "Проверьте драйвер логирования и наличие контейнера.",
                )
            raise TransportFailure(
                "command-failed",
                f"Чтение журнала контейнера {source_label} завершилось ошибкой (код {logs_res.exit_status}).",
                "Не удалось получить строки журнала из Docker Engine.",
            )

    # Docker logs emits container stdout to stdout and container stderr to stderr
    combined_lines = logs_res.stdout.splitlines() + logs_res.stderr.splitlines()
    matched, unparsed = _filter_log_lines(combined_lines, arguments.window, arguments.filter)
    if unparsed > 0:
        warnings.append(f"В журнале контейнера {source_label} пропущено строк без метки времени: {unparsed}.")

    truncated = len(matched) > arguments.max_lines
    kept_lines = [line for _, _, line in matched[: arguments.max_lines]]
    entry = excerpt_entry(source=source_label, window=arguments.window, lines=kept_lines)

    return _attach_oneshot_meta(
        "docker.log_excerpt",
        arguments,
        Observation(
            data=[entry],
            observed_at=ctx.now_iso(),
            warnings=warnings,
            truncated=truncated,
        ),
    )


# ---------------------------------------------------------------------------
# 9. host.ssh_access
# ---------------------------------------------------------------------------


def _parse_sshd_directives(text: str) -> tuple[dict[str, list[str]], bool]:
    """Parse ``sshd -T`` or ``sshd_config`` directives (first-match-wins per OpenSSH)."""
    directives: dict[str, list[str]] = {}
    has_match_blocks = False
    in_match = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Strip inline comment unless inside quotes
        if "#" in line:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
        parts = line.replace("=", " ", 1).split()
        if not parts:
            continue
        key = parts[0].lower()
        values = parts[1:]
        if key == "match":
            has_match_blocks = True
            in_match = True
            continue
        if in_match:
            continue
        # OpenSSH uses first obtained value for scalar options; Allow*/Deny* lists accumulate
        if key in {"allowusers", "denyusers", "allowgroups", "denygroups"}:
            directives.setdefault(key, []).extend(values)
        elif key not in directives:
            directives[key] = values
    return directives, has_match_blocks


def _parse_passwd(text: str) -> list[dict[str, Any]]:
    accounts: list[dict[str, Any]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(":")
        if len(parts) < 7:
            continue
        try:
            uid = int(parts[2])
            gid = int(parts[3])
        except ValueError:
            continue
        accounts.append(
            {
                "name": parts[0],
                "uid": uid,
                "gid": gid,
                "home": parts[5],
                "shell": parts[6],
            }
        )
    return accounts


def _parse_groups(text: str) -> tuple[dict[int, str], dict[str, set[str]]]:
    gid_to_name: dict[int, str] = {}
    user_groups: dict[str, set[str]] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(":")
        if len(parts) < 4:
            continue
        gname = parts[0]
        try:
            gid = int(parts[2])
        except ValueError:
            continue
        gid_to_name[gid] = gname
        members = [m.strip() for m in parts[3].split(",") if m.strip()]
        for member in members:
            user_groups.setdefault(member, set()).add(gname)
    return gid_to_name, user_groups


def _parse_shadow(text: str, today_epoch_days: int) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(":")
        if len(parts) < 2:
            continue
        user = parts[0]
        pw_field = parts[1]
        expire_raw = parts[7] if len(parts) > 7 else ""
        expired = False
        if expire_raw.isdigit():
            expire_days = int(expire_raw)
            if expire_days > 0 and expire_days <= today_epoch_days:
                expired = True
        locked = pw_field.startswith("!")
        has_password = bool(pw_field) and not pw_field.startswith(("!", "*"))
        result[user] = {
            "locked": locked,
            "expired": expired,
            "has_password": has_password,
        }
    return result


def _match_ssh_user_patterns(username: str, patterns: Sequence[str]) -> tuple[bool, bool]:
    """Return ``(matched, host_conditional)`` for OpenSSH AllowUsers/DenyUsers patterns."""
    matched = False
    host_conditional = False
    for pat in patterns:
        if "@" in pat:
            user_pat, _host_pat = pat.split("@", 1)
            if fnmatch.fnmatchcase(username, user_pat):
                host_conditional = True
        else:
            if fnmatch.fnmatchcase(username, pat):
                matched = True
    return matched, host_conditional


def _expand_authorized_keys_paths(patterns: Sequence[str], home: str, username: str) -> list[str]:
    paths: list[str] = []
    for raw_pat in patterns:
        if raw_pat.lower() == "none":
            continue
        expanded = raw_pat.replace("%%", "\x01").replace("%h", home).replace("%u", username).replace("\x01", "%")
        if not expanded.startswith("/"):
            expanded = str(PurePosixPath(home) / expanded)
        if expanded not in paths:
            paths.append(expanded)
    return paths


def _count_valid_ssh_keys(text: str) -> int:
    count = 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if any(key_type in line for key_type in _SSH_KEY_TYPES):
            count += 1
    return count


async def host_ssh_access(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    _ = arguments
    ctx = _ctx_or_default(context)
    now_dt = ctx.now()
    today_epoch_days = int((now_dt - datetime(1970, 1, 1, tzinfo=UTC)).total_seconds() // 86400)
    warnings: list[str] = []

    async with reader.open_session(timeout_s) as session:
        # 1. Mandatory SSH policy: prefer sshd -T, fallback to /etc/ssh/sshd_config (+ .d/*.conf)
        directives: dict[str, list[str]] | None = None
        has_match_blocks = False
        policy_source = ""
        sshd_denied = False

        sshd_res = await session.run_fixed(("/usr/sbin/sshd", "-T"))
        if sshd_res.exit_status == 0 and sshd_res.stdout.strip():
            directives, has_match_blocks = _parse_sshd_directives(sshd_res.stdout)
            policy_source = "sshd -T"
        else:
            if "permission denied" in sshd_res.stderr.lower():
                sshd_denied = True
            config_chunks: list[str] = []
            try:
                # OpenSSH loads drop-in Include files in lexical order (typically before main defaults)
                dropin_st = await session.stat_path("/etc/ssh/sshd_config.d")
                if dropin_st.exists and dropin_st.kind == "directory":
                    for entry in await session.list_dir("/etc/ssh/sshd_config.d"):
                        if entry.kind == "file" and entry.name.endswith(".conf"):
                            try:
                                raw_drop = await session.read_file(entry.path)
                                config_chunks.append(raw_drop.decode("utf-8", errors="replace"))
                            except TransportFailure as exc:
                                if _is_fatal_transport(exc):
                                    raise
                                if exc.error.subcode == "permission-denied":
                                    raise
            except TransportFailure as exc:
                if _is_fatal_transport(exc) or exc.error.subcode == "permission-denied":
                    raise

            try:
                raw_cfg = await session.read_file("/etc/ssh/sshd_config")
                config_chunks.append(raw_cfg.decode("utf-8", errors="replace"))
                directives, has_match_blocks = _parse_sshd_directives("\n".join(config_chunks))
                policy_source = "/etc/ssh/sshd_config"
            except TransportFailure as exc:
                if _is_fatal_transport(exc):
                    raise
                if exc.error.subcode == "permission-denied" or sshd_denied:
                    raise TransportFailure(
                        "permission-denied",
                        "Учётка не имеет прав на чтение конфигурации политики SSH.",
                        "Для оценки доступа по SSH требуется чтение sshd -T или /etc/ssh/sshd_config.",
                    ) from None
                raise TransportFailure(
                    "source-missing",
                    "Конфигурация политики OpenSSH (/etc/ssh/sshd_config) не найдена.",
                    "Проверьте наличие конфигурации OpenSSH на сервере.",
                ) from None

        assert directives is not None
        permit_root = (directives.get("permitrootlogin", ["prohibit-password"])[0]).lower()
        pubkey_auth = (directives.get("pubkeyauthentication", ["yes"])[0]).lower() == "yes"
        password_auth = (directives.get("passwordauthentication", ["yes"])[0]).lower() == "yes"
        allow_users = directives.get("allowusers", [])
        deny_users = directives.get("denyusers", [])
        allow_groups = directives.get("allowgroups", [])
        deny_groups = directives.get("denygroups", [])
        auth_keys_patterns = directives.get("authorizedkeysfile", [".ssh/authorized_keys", ".ssh/authorized_keys2"])
        auth_keys_cmd = (directives.get("authorizedkeyscommand", ["none"])[0]).lower()
        has_external_key_cmd = auth_keys_cmd not in {"", "none"}

        # 2. Local accounts (/etc/passwd) and groups (/etc/group)
        raw_passwd = await session.read_file("/etc/passwd")
        accounts = _parse_passwd(raw_passwd.decode("utf-8", errors="replace"))

        groups_readable = True
        gid_to_name: dict[int, str] = {}
        user_groups: dict[str, set[str]] = {}
        try:
            raw_group = await session.read_file("/etc/group")
            gid_to_name, user_groups = _parse_groups(raw_group.decode("utf-8", errors="replace"))
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            groups_readable = False
            warnings.append("Файл /etc/group недоступен для чтения: групповые правила SSH могут быть неполными.")

        # 3. Account lock/password status (/etc/shadow or fallback passwd -S)
        shadow_map: dict[str, dict[str, Any]] | None = None
        try:
            raw_shadow = await session.read_file("/etc/shadow")
            shadow_map = _parse_shadow(raw_shadow.decode("utf-8", errors="replace"), today_epoch_days)
        except TransportFailure as exc:
            if _is_fatal_transport(exc):
                raise
            shadow_map = None

        # 4. Evaluate each local account with a valid login shell
        rows: list[dict[str, JsonValue]] = []
        for acc in accounts:
            uname = str(acc["name"])
            uid = int(acc["uid"])
            gid = int(acc["gid"])
            home = str(acc["home"])
            shell = str(acc["shell"])

            # Condition 1a: login shell
            if shell in _NOLOGIN_SHELLS or shell.endswith(("/nologin", "/false")):
                continue

            # Condition 2a: PermitRootLogin for uid 0 / root
            root_pubkey_allowed = pubkey_auth
            root_password_allowed = password_auth
            if uid == 0 or uname == "root":
                if permit_root == "no":
                    continue
                if permit_root in {"prohibit-password", "without-password", "forced-commands-only"}:
                    root_password_allowed = False
            eff_pubkey = root_pubkey_allowed
            eff_password = root_password_allowed

            # Condition 2b: DenyUsers / AllowUsers / DenyGroups / AllowGroups
            uncertain_reasons: list[str] = []

            denied_u, denied_u_host = _match_ssh_user_patterns(uname, deny_users)
            if denied_u:
                continue
            if denied_u_host:
                uncertain_reasons.append("правило DenyUsers содержит ограничение по адресу клиента")

            if allow_users:
                allowed_u, allowed_u_host = _match_ssh_user_patterns(uname, allow_users)
                if not allowed_u and not allowed_u_host:
                    continue
                if not allowed_u and allowed_u_host:
                    uncertain_reasons.append("правило AllowUsers ограничивает вход по адресу клиента")

            acc_groups: set[str] = set(user_groups.get(uname, set()))
            if gid in gid_to_name:
                acc_groups.add(gid_to_name[gid])

            if deny_groups:
                if not groups_readable:
                    uncertain_reasons.append("действует DenyGroups, но /etc/group недоступен для чтения")
                elif any(fnmatch.fnmatchcase(g, pat) for g in acc_groups for pat in deny_groups):
                    continue

            if allow_groups:
                if not groups_readable:
                    uncertain_reasons.append("действует AllowGroups, но /etc/group недоступен для чтения")
                elif not any(fnmatch.fnmatchcase(g, pat) for g in acc_groups for pat in allow_groups):
                    continue

            if has_match_blocks:
                uncertain_reasons.append("в конфигурации SSH присутствуют блоки Match, зависящие от условий подключения")

            # Condition 1b: account lock/expiry & password status
            acc_shadow: dict[str, Any] | None = None
            if shadow_map is not None:
                acc_shadow = shadow_map.get(uname)
            else:
                ps_status = await session.run_fixed(("/usr/bin/passwd", "-S", uname))
                if ps_status.exit_status == 0 and ps_status.stdout.strip():
                    sparts = ps_status.stdout.strip().split()
                    if len(sparts) >= 2:
                        code = sparts[1]
                        acc_shadow = {
                            "locked": code == "L",
                            "expired": False,
                            "has_password": code == "P",
                        }

            if acc_shadow is not None:
                if acc_shadow["locked"] or acc_shadow["expired"]:
                    continue
                has_active_password = bool(acc_shadow["has_password"])
            else:
                has_active_password = False
                uncertain_reasons.append("не удалось проверить блокировку и пароль учётки (/etc/shadow недоступен)")

            # Condition 3: observable allowed authentication methods
            confirmed_methods: list[str] = []
            auth_uncertain_reasons: list[str] = []
            if eff_password and has_active_password:
                confirmed_methods.append("password")

            if eff_pubkey:
                key_paths = _expand_authorized_keys_paths(auth_keys_patterns, home, uname)
                total_keys = 0
                for kpath in key_paths:
                    try:
                        st = await session.stat_path(kpath, follow_symlinks=True)
                        if not st.exists:
                            continue
                        raw_keys = await session.read_file(kpath)
                        total_keys += _count_valid_ssh_keys(raw_keys.decode("utf-8", errors="replace"))
                    except TransportFailure as exc:
                        if _is_fatal_transport(exc):
                            raise
                        if exc.error.subcode == "permission-denied":
                            auth_uncertain_reasons.append(f"нет прав на чтение файла ключей {kpath}")
                        else:
                            auth_uncertain_reasons.append(f"ошибка чтения {kpath}: {exc.error.comment}")
                if total_keys > 0:
                    confirmed_methods.append(f"publickey ({total_keys} ключ.)")
                elif has_external_key_cmd:
                    auth_uncertain_reasons.append(
                        f"настроен внешний источник ключей AuthorizedKeysCommand={auth_keys_cmd}"
                    )

            if confirmed_methods and not uncertain_reasons:
                rows.append(
                    {
                        "account": uname,
                        "status": "permitted",
                        "basis": (
                            f"Локальная учётка активна (shell={shell}), политика SSH ({policy_source}) "
                            f"допускает вход, подтверждён способ аутентификации: {', '.join(confirmed_methods)}."
                        ),
                    }
                )
            elif uncertain_reasons or (not confirmed_methods and auth_uncertain_reasons):
                all_reasons = list(uncertain_reasons)
                if not confirmed_methods:
                    all_reasons.extend(auth_uncertain_reasons)
                detail = "; ".join(all_reasons)
                if confirmed_methods:
                    detail += f"; наблюдаемые способы: {', '.join(confirmed_methods)}"
                rows.append(
                    {
                        "account": uname,
                        "status": "undetermined",
                        "basis": f"Недостаточно данных для окончательной оценки допуска: {detail}.",
                    }
                )
            # Else: account is active and policy checked completely, but has zero permitted auth methods -> excluded

    warnings.append(
        "Граница проверки: локальные учётные записи ОС в доступном контексте OpenSSH; "
        "внешние провайдеры (PAM/LDAP/AD) и права внутри приложений не проверялись."
    )

    return Observation(
        data=rows,
        observed_at=format_iso_datetime(now_dt),
        warnings=warnings,
        truncated=False,
    )


# ---------------------------------------------------------------------------
# 10. web.cert_expiry
# ---------------------------------------------------------------------------


def _load_leaf_certificate(raw_bytes: bytes, site_id: str) -> x509.Certificate:
    """Parse ONLY the first (leaf) X.509 certificate from PEM chain (or DER fallback)."""
    pem_match = _PEM_CERT_RE.search(raw_bytes)
    try:
        if pem_match is not None:
            return x509.load_pem_x509_certificate(pem_match.group(0))
        return x509.load_der_x509_certificate(raw_bytes)
    except ValueError as exc:
        raise TransportFailure(
            "command-failed",
            f"Не удалось разобрать листовой X.509 сертификат сайта {site_id}.",
            "Проверьте формат файла сертификата (PEM/DER).",
        ) from exc


async def _discover_https_sites(
    session: HostSession,
) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """Auto-discover active HTTPS sites and certificate paths from Nginx/Apache configs.

    Reuses ``_collect_web_configs_with_nginx_fallback`` inside the already-open
    read-only ``HostSession``. Deduplicates repeated ``(site_id, cert_path)`` entries and
    builds an alias index mapping ``server_name`` / ``ServerAlias`` / config stems to the
    canonical ``site_id`` so explicit ``site=`` queries match cleanly.
    """
    raw_sites, _, warnings, _, _ = await _collect_web_configs_with_nginx_fallback(session)

    discovered_sites: dict[str, str] = {}
    alias_to_site: dict[str, str] = {}
    seen_pairs: set[tuple[str, str]] = set()

    for entry in raw_sites:
        raw_cert = entry.get("ssl_certificate")
        if not isinstance(raw_cert, str) or not raw_cert.strip():
            continue
        cert_path = raw_cert.strip()
        if "\x00" in cert_path or "$" in cert_path:
            warnings.append(
                f"Пропущен динамический или некорректный путь сертификата в конфигурации: {cert_path}."
            )
            continue
        if not cert_path.startswith("/"):
            if entry.get("server_type") == "nginx":
                cert_path = str(PurePosixPath("/etc/nginx") / cert_path)
            else:
                continue

        raw_domains = entry.get("domains")
        concrete_domains: list[str] = []
        if isinstance(raw_domains, list):
            for dom in raw_domains:
                if isinstance(dom, str) and _is_concrete_site_name(dom):
                    concrete_domains.append(dom.strip())

        raw_site = entry.get("site")
        config_source = str(entry.get("config_source") or "")
        config_stem = PurePosixPath(config_source).stem if config_source else ""

        if concrete_domains:
            canonical_site = concrete_domains[0]
        elif isinstance(raw_site, str) and _is_concrete_site_name(raw_site):
            canonical_site = raw_site.strip()
        elif config_stem:
            canonical_site = config_stem
        else:
            canonical_site = "default"

        pair = (canonical_site, cert_path)
        if pair not in seen_pairs and canonical_site not in discovered_sites:
            discovered_sites[canonical_site] = cert_path
            seen_pairs.add(pair)

        # Register canonical name + non-wildcard aliases pointing to the canonical site ID
        if canonical_site in discovered_sites:
            alias_to_site[canonical_site] = canonical_site
            for dom in concrete_domains:
                alias_to_site.setdefault(dom, canonical_site)
            if isinstance(raw_site, str) and _is_concrete_site_name(raw_site):
                alias_to_site.setdefault(raw_site.strip(), canonical_site)
            if config_stem and config_stem not in _GENERIC_WEB_CONFIG_STEMS:
                alias_to_site.setdefault(config_stem, canonical_site)

    return discovered_sites, alias_to_site, warnings


async def web_cert_expiry(
    arguments: Arguments,
    reader: HostReader,
    context: HostRuntimeContext | None = None,
    timeout_s: float = 30.0,
) -> HandleResult:
    if not isinstance(arguments, WebCertExpiryArgs):
        raise TypeError(f"Для web.cert_expiry ожидается WebCertExpiryArgs, получено {type(arguments).__name__}.")

    ctx = _ctx_or_default(context)
    warnings: list[str] = []
    first_error: TransportFailure | None = None
    loaded_certs: list[tuple[str, x509.Certificate]] = []

    if ctx.https_sites:
        # Explicit backend HTTPS catalog supplied: preserve exact pre-SSH validation and reading behavior.
        pre_err = validate_handle_arguments(
            "web.cert_expiry",
            arguments,
            ValidationContext(configured_https_sites=frozenset(ctx.https_sites.keys())),
        )
        if pre_err is not None:
            return _attach_validation_meta("web.cert_expiry", arguments, pre_err)

        effective_sites: Mapping[str, str] = ctx.https_sites
        target_sites = [arguments.site] if arguments.site is not None else sorted(effective_sites.keys())

        async with reader.open_session(timeout_s) as session:
            for site_id in target_sites:
                cert_path = effective_sites[site_id]
                try:
                    raw_cert = await session.read_file(cert_path)
                    cert = _load_leaf_certificate(raw_cert, site_id)
                    loaded_certs.append((site_id, cert))
                except TransportFailure as exc:
                    if _is_fatal_transport(exc) or len(target_sites) == 1:
                        raise
                    first_error = first_error or exc
                    warnings.append(
                        f"Не удалось прочитать сертификат сайта {site_id} ({cert_path}): {exc.error.comment}"
                    )
    else:
        # Backend ctx.https_sites is empty: auto-discover active HTTPS sites from Nginx/Apache configs
        # within the same read-only SSH/SFTP session before validating site= and reading certificates.
        async with reader.open_session(timeout_s) as session:
            discovered_sites, alias_to_site, discover_warnings = await _discover_https_sites(session)
            warnings.extend(discover_warnings)

            if arguments.site is not None:
                resolved_site = alias_to_site.get(arguments.site)
                if resolved_site is None:
                    if discovered_sites:
                        first_site = min(discovered_sites.keys())
                        return invalid_param(
                            comment=INVALID_PARAM_MESSAGES["site_unknown"].comment,
                            example=(
                                f'Например, site="{first_site}". '
                                "Для обзора всех HTTPS-сайтов опустите site."
                            ),
                        )
                    unknown_err = validate_handle_arguments(
                        "web.cert_expiry",
                        arguments,
                        ValidationContext(configured_https_sites=frozenset()),
                    )
                    assert unknown_err is not None
                    return unknown_err
                target_sites = [resolved_site]
            else:
                if not discovered_sites:
                    return Observation(
                        data=[],
                        observed_at=ctx.now_iso(),
                        warnings=warnings,
                        truncated=False,
                    )
                target_sites = sorted(discovered_sites.keys())

            for site_id in target_sites:
                cert_path = discovered_sites[site_id]
                try:
                    raw_cert = await session.read_file(cert_path)
                    cert = _load_leaf_certificate(raw_cert, site_id)
                    loaded_certs.append((site_id, cert))
                except TransportFailure as exc:
                    if _is_fatal_transport(exc) or len(target_sites) == 1:
                        raise
                    first_error = first_error or exc
                    warnings.append(
                        f"Не удалось прочитать сертификат сайта {site_id} ({cert_path}): {exc.error.comment}"
                    )

    if not loaded_certs:
        if first_error is not None:
            raise first_error
        raise TransportFailure(
            "source-missing",
            "Ни один сертификат настроенных HTTPS-сайтов не удалось прочитать.",
            "Проверьте пути и права чтения сертификатов.",
        )

    observed_dt = ctx.now()
    observed_str = format_iso_datetime(observed_dt)
    if arguments.as_of is not None:
        calc_as_of_utc = parse_iso_datetime(arguments.as_of).astimezone(UTC)
        as_of_str = arguments.as_of
    else:
        calc_as_of_utc = observed_dt.astimezone(UTC)
        as_of_str = observed_str

    rows: list[dict[str, JsonValue]] = []
    for site_id, cert in loaded_certs:
        not_before_utc = cert.not_valid_before_utc.astimezone(UTC)
        not_after_utc = cert.not_valid_after_utc.astimezone(UTC)

        remaining_seconds = math.floor((not_after_utc - calc_as_of_utc).total_seconds())
        remaining_days = remaining_seconds // 86400

        if calc_as_of_utc < not_before_utc:
            validity = "not_yet_valid"
        elif calc_as_of_utc > not_after_utc:
            validity = "expired"
        else:
            validity = "valid"

        rows.append(
            {
                "site": site_id,
                "not_before": format_iso_datetime(not_before_utc),
                "not_after": format_iso_datetime(not_after_utc),
                "as_of": as_of_str,
                "remaining_seconds": remaining_seconds,
                "remaining_days": remaining_days,
                "validity": validity,
            }
        )

    return Observation(
        data=rows,
        observed_at=observed_str,
        warnings=warnings,
        truncated=False,
    )

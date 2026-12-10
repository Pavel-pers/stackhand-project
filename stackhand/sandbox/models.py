"""S01. Declarative Pydantic schemas and domain validation for Stackhand Sandbox Control Plane."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stackhand.app.servers import ServerValidationError, normalize_ip, validate_tags
from stackhand.eval.stand_provision import (
    DEFAULT_TOPOLOGY_PATH,
    FORBIDDEN_STAND_HOSTS,
    FORBIDDEN_STAND_IPS,
    ForbiddenStandHostError,
    StandTopology,
    assert_not_clean_probe,
)
from stackhand.handles.profiles import SOURCES_BY_NAME

StandId = Literal["M", "I", "K", "K-20"]
ConnectionMode = Literal["public", "stand_wg"]
HostKind = Literal["live_vps", "virtual_target", "db_only"]
LoggerMode = Literal[
    "frozen_synthetic",
    "live_telegraf",
    "stale",
    "empty",
    "permission_denied",
    "absent",
]
ApplyStepStatus = Literal["pending", "running", "completed", "failed", "skipped"]
ApplyJobStatus = Literal["pending", "running", "completed", "failed"]
StackhandStateKind = Literal["eval_ready", "protected_install", "client_mode", "offline"]
HandleKindShort = Literal["A", "B", "insp"]
HandleUiSection = Literal["live", "history", "readonly"]
HandleMutability = Literal["mutable", "read_only_host_fact"]
HandleTagFamily = Literal["host", "web", "docker", "universal"]
HandleRole = Literal["local", "inspector"]
PresetCategory = Literal["host", "web", "docker", "1c", "reset"]

VALID_CAFE_COUNTS: tuple[int, ...] = (4, 15, 16, 20)
ALLOWED_LIVE_VPS_HOSTS: frozenset[str] = frozenset({"web-01", "srv-1c", "acc-01", "gw-01", "cafe-05"})
FORBIDDEN_MUTABLE_HOSTS: frozenset[str] = frozenset({"clean-probe", "bastion-svc"})
PROTECTED_SSH_USERS: frozenset[str] = frozenset({"root", "eval-seed", "evalbot"})

MAX_RAM_PCT: float = 65.0
MIN_CERT_REMAINING_DAYS: int = -365
MAX_PROCESS_NAME_BYTES: int = 15

# Static RFC1918 bastion-svc VPC/stand IPs (extended dynamically with public_ip from infra/topology.json).
DEFAULT_BASTION_IPS: frozenset[str] = frozenset({"10.124.0.7", "10.0.1.40"})


class SandboxError(Exception):
    """Base exception for Stackhand Sandbox Control Plane."""


class ForbiddenHostError(SandboxError, PermissionError):
    """Raised when a forbidden host (clean-probe, bastion-svc, or unlisted live VPS) is targeted."""

    def __init__(self, message: str, *, host: str | None = None, ip: str | None = None) -> None:
        self.host = host
        self.ip = ip
        super().__init__(message)


class SandboxModel(BaseModel):
    """Base Pydantic model with strict unknown-field rejection and finite numbers."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


def _word_count(value: str) -> int:
    return len(value.split())


def _validate_abs_linux_path(value: str, label: str) -> str:
    cleaned = value.strip()
    if not cleaned.startswith("/") or "\x00" in cleaned:
        raise ValueError(f"{label} должен быть абсолютным Linux-путём, начинающимся с '/'.")
    return cleaned


def _validate_process_name_bytes(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Имя процесса не может быть пустым.")
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError("Имя процесса не должно содержать пробелы или управляющие символы.")
    byte_len = len(cleaned.encode("utf-8"))
    if byte_len > MAX_PROCESS_NAME_BYTES:
        raise ValueError(
            f"Имя процесса превышает ограничение prctl(PR_SET_NAME) в {MAX_PROCESS_NAME_BYTES} байт UTF-8 "
            f"(получено {byte_len} байт)."
        )
    return cleaned


# ---------------------------------------------------------------------------
# Passport, Onboarding & Capabilities
# ---------------------------------------------------------------------------


class ServerPassportConfig(SandboxModel):
    """Server passport fields (strictly validated against U01 when authorized_in_stackhand=True)."""

    server_name: str = ""
    short_desc: str = ""
    full_desc: str = ""
    tags: list[str] = Field(default_factory=lambda: ["host"])
    tags_short_desc: dict[str, str] = Field(default_factory=dict)
    tags_full_desc: dict[str, str] = Field(default_factory=dict)


class OnboardingHint(SandboxModel):
    """Safe manual onboarding cheat-sheet for unauthorized live VPS hosts (0 secrets)."""

    ip: str
    user: str = "eval-seed"
    user_explanation: str
    key_path: str = "infra/keys/eval_seed_ed25519"
    pbcopy_cmd: str = "pbcopy < infra/keys/eval_seed_ed25519"
    sample_description: str


class ServerCapabilities(SandboxModel):
    """Physical and topological capabilities of a stand server."""

    supports_live_ssh: bool = False
    supports_web: bool = False
    supports_docker: bool = False
    supports_1c: bool = False
    supports_gpu: bool = False
    stand_wg_only: bool = False
    default_containers: list[str] = Field(default_factory=list)
    disabled_reasons: dict[str, str] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Live State (Type B + Inspector artifacts)
# ---------------------------------------------------------------------------


class LiveServiceState(SandboxModel):
    """Desired systemd service state observed by insp.services_processes."""

    unit: str = Field(min_length=1)
    state: Literal["active", "inactive", "failed"] = "active"


class LivePathEntry(SandboxModel):
    """Directory or file fixture on disk for host.path_size and insp.path_check."""

    path: str
    exists: bool = True
    kind: Literal["dir", "file"] = "dir"
    size_mb: float = Field(default=10.0, ge=0.0)
    file_count: int = Field(default=3, ge=0)
    unreadable_for_evalbot: bool = False

    @field_validator("path")
    @classmethod
    def _check_path(cls, value: str) -> str:
        return _validate_abs_linux_path(value, "Путь каталога/файла")


class LiveLogLineConfig(SandboxModel):
    """Single ISO-8601 UTC log line anchored relative to apply_started_at."""

    offset_minutes_ago: int = Field(default=5, ge=0)
    level: Literal["INFO", "WARN", "ERROR", "CRIT"] = "INFO"
    message: str = Field(min_length=1)


class LiveLogFileConfig(SandboxModel):
    """Text log file with ISO-8601 UTC lines for host.log_excerpt."""

    path: str
    lines: list[LiveLogLineConfig] = Field(default_factory=list)
    unreadable_for_evalbot: bool = False

    @field_validator("path")
    @classmethod
    def _check_path(cls, value: str) -> str:
        return _validate_abs_linux_path(value, "Путь файла журнала")


class LiveCronJobConfig(SandboxModel):
    """Scheduled cron task definition for insp.scheduler / insp.backup_jobs."""

    name: str = Field(min_length=1)
    schedule: str = Field(min_length=1)
    command: str = Field(min_length=1)
    timezone: str = "Europe/Moscow"
    enabled: bool = True


class HostLiveState(SandboxModel):
    """Live host controls (host.now_resources, host.path_size, host.log_excerpt, insp.*)."""

    cpu_pct: float = Field(default=5.0, ge=0.0, le=100.0)
    ram_pct: float = Field(default=15.0, ge=0.0, le=MAX_RAM_PCT)
    top_process_name: str = Field(default="sandbox-idle")
    load_worker_enabled: bool = False
    services: list[LiveServiceState] = Field(default_factory=list)
    extra_listening_ports: list[int] = Field(default_factory=list)
    path_entries: list[LivePathEntry] = Field(default_factory=list)
    log_files: list[LiveLogFileConfig] = Field(default_factory=list)
    cron_jobs: list[LiveCronJobConfig] = Field(default_factory=list)
    backup_target_dir: str | None = None
    backup_files_present: bool = True
    nfs_mounted: bool = False

    @field_validator("top_process_name")
    @classmethod
    def _check_process_name(cls, value: str) -> str:
        return _validate_process_name_bytes(value)

    @field_validator("extra_listening_ports")
    @classmethod
    def _check_ports(cls, ports: list[int]) -> list[int]:
        for port in ports:
            if port < 1 or port > 65535:
                raise ValueError("Номер TCP-порта должен находиться в диапазоне 1..65535.")
        if len(set(ports)) != len(ports):
            raise ValueError("Список дополнительных портов не должен содержать дубликатов.")
        return ports

    @field_validator("backup_target_dir")
    @classmethod
    def _check_backup_dir(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_abs_linux_path(value, "Каталог бэкапов")


class WebAccessLogEntry(SandboxModel):
    """Access log entry written to Nginx/Apache log for web.access_excerpt."""

    offset_minutes_ago: int = Field(default=5, ge=0)
    client_ip: str = "198.51.100.10"
    method: str = Field(default="GET", min_length=1)
    url: str = Field(default="/", min_length=1)
    status_code: int = Field(default=200, ge=100, le=599)
    count: int = Field(default=1, ge=1)


class WebLiveState(SandboxModel):
    """Live web server, TLS certificate, and access log controls (web.*, insp.web_*)."""

    enabled: bool = False
    server_type: Literal["nginx", "apache"] = "nginx"
    site_name: str = Field(default="example-trade.ru", min_length=1)
    listen_port: int = Field(default=80, ge=1, le=65535)
    tls_enabled: bool = False
    tls_port: int = Field(default=443, ge=1, le=65535)
    service_running: bool = True
    http_status_code: int = Field(default=200, ge=100, le=599)
    response_delay_ms: int = Field(default=25, ge=0)
    probe_url: str | None = None
    cert_cn: str = Field(default="example-trade.ru", min_length=1)
    cert_san_domains: list[str] = Field(default_factory=list)
    cert_remaining_days: int = Field(default=364, ge=MIN_CERT_REMAINING_DAYS)
    access_log_path: str = "/var/log/nginx/example-trade.access.log"
    error_log_path: str = "/var/log/nginx/example-trade.error.log"
    access_log_entries: list[WebAccessLogEntry] = Field(default_factory=list)
    access_log_unreadable: bool = False

    @field_validator("access_log_path", "error_log_path")
    @classmethod
    def _check_web_log_paths(cls, value: str) -> str:
        return _validate_abs_linux_path(value, "Путь веб-журнала")


class DockerContainerLiveConfig(SandboxModel):
    """Live container desired state and log lines (docker.now_containers, docker.log_excerpt)."""

    name: str = Field(min_length=1)
    image: str = Field(default="stackhand/acc-stub:latest", min_length=1)
    status: Literal["running", "exited", "restarting", "paused"] = "running"
    exit_code: int = Field(default=0, ge=0, le=255)
    ports: list[str] = Field(default_factory=list)
    log_lines: list[LiveLogLineConfig] = Field(default_factory=list)


class DockerLiveState(SandboxModel):
    """Live Docker Engine and container controls (including /var/lib/docker marker on web-01)."""

    enabled: bool = False
    daemon_running: bool = False
    docker_dir_marker_only: bool = False
    containers: list[DockerContainerLiveConfig] = Field(default_factory=list)


class SshAccessLiveState(SandboxModel):
    """Live SSH policy and evalbot permission controls (host.ssh_access, insp.account_rights)."""

    password_auth_enabled: bool = False
    extra_allowed_users: list[str] = Field(default_factory=list)
    extra_revoked_users: list[str] = Field(default_factory=list)
    unreadable_sshd_config: bool = False
    evalbot_denied_paths: list[str] = Field(default_factory=list)

    @field_validator("extra_revoked_users")
    @classmethod
    def _protect_system_ssh_accounts(cls, users: list[str]) -> list[str]:
        for user in users:
            if user.strip() in PROTECTED_SSH_USERS:
                raise ValueError(
                    f"Запрещено отзывать SSH-доступ у системной учётной записи {user!r} "
                    "(root, eval-seed и evalbot всегда сохраняются)."
                )
        return users

    @field_validator("evalbot_denied_paths")
    @classmethod
    def _check_denied_paths(cls, paths: list[str]) -> list[str]:
        return [_validate_abs_linux_path(p, "Путь ограничения evalbot") for p in paths]


class UnsupportedLiveState(SandboxModel):
    """Unsupported software artifacts (DB/1C/markers) inspected during onboarding."""

    db_engine: Literal["none", "mariadb", "postgresql"] = "none"
    db_service_running: bool = False
    db_names: list[str] = Field(default_factory=list)
    one_c_enabled: bool = False
    one_c_service_running: bool = False
    extra_markers: list[str] = Field(default_factory=list)


class LiveStateConfig(SandboxModel):
    """Complete live / one-shot / inspector state configuration for one server."""

    host: HostLiveState = Field(default_factory=HostLiveState)
    web: WebLiveState = Field(default_factory=WebLiveState)
    docker: DockerLiveState = Field(default_factory=DockerLiveState)
    ssh_access: SshAccessLiveState = Field(default_factory=SshAccessLiveState)
    unsupported: UnsupportedLiveState = Field(default_factory=UnsupportedLiveState)


# ---------------------------------------------------------------------------
# History State (17 Type-A sources & 6 LoggerModes)
# ---------------------------------------------------------------------------


class ResourcePeakEvent(SandboxModel):
    """Historical resource peak anchored relative to apply_started_at."""

    hours_ago: float = Field(default=2.0, ge=0.0)
    duration_minutes: int = Field(default=30, ge=1)
    peak_pct: float = Field(default=92.0, ge=0.0, le=100.0)
    process_name: str = Field(default="worker", min_length=1)


class ProcessHistoryEntry(SandboxModel):
    """Synthetic historical top process resource consumption (process source)."""

    name: str = Field(min_length=1)
    cpu_pct: float = Field(default=10.0, ge=0.0, le=100.0)
    mem_rss_mb: float = Field(default=128.0, ge=0.0)
    disk_io_mb_s: float = Field(default=0.0, ge=0.0)


class VolumeHistoryEntry(SandboxModel):
    """Synthetic volume usage & growth history (14d hourly series for forecast_days)."""

    mountpoint: str = "/"
    device: str = Field(default="/dev/vda1", min_length=1)
    capacity_gib: float = Field(default=40.0, gt=0.0)
    used_gib: float = Field(default=18.0, ge=0.0)
    growth_gib_per_day: float = Field(default=0.1, ge=0.0)
    history_days: int = Field(default=14, ge=1, le=31)

    @field_validator("mountpoint")
    @classmethod
    def _check_mountpoint(cls, value: str) -> str:
        return _validate_abs_linux_path(value, "Точка монтирования тома")

    @model_validator(mode="after")
    def _check_used_le_capacity(self) -> VolumeHistoryEntry:
        if self.used_gib > self.capacity_gib:
            raise ValueError("Занятый объём тома (used_gib) не может превышать его ёмкость (capacity_gib).")
        return self


class DirSizeHistoryEntry(SandboxModel):
    """Synthetic dated directory size snapshot (dirs source)."""

    path: str
    size_mb: float = Field(default=100.0, ge=0.0)
    snapshot_hours_ago: float = Field(default=1.0, ge=0.0)

    @field_validator("path")
    @classmethod
    def _check_path(cls, value: str) -> str:
        return _validate_abs_linux_path(value, "Путь каталога снимка")


class SchedJobHistoryEntry(SandboxModel):
    """Synthetic scheduled job & 7d run history (jobs + job_runs sources)."""

    name: str = Field(min_length=1)
    schedule: str = Field(min_length=1)
    command: str = Field(min_length=1)
    timezone: str = "Europe/Moscow"
    runs_count_7d: int = Field(default=7, ge=0)
    failed_runs_7d: int = Field(default=0, ge=0)
    last_run_hours_ago: float = Field(default=2.0, ge=0.0)
    last_duration_s: float = Field(default=15.0, ge=0.0)
    last_exit_code: int = Field(default=0, ge=0, le=255)

    @model_validator(mode="after")
    def _check_failed_le_total(self) -> SchedJobHistoryEntry:
        if self.failed_runs_7d > self.runs_count_7d:
            raise ValueError("Число неуспешных запусков (failed_runs_7d) не может превышать runs_count_7d.")
        return self


class BackupFileHistoryEntry(SandboxModel):
    """Synthetic dated backup archive entry (backup_files source)."""

    filename: str = Field(min_length=1)
    size_mb: float = Field(default=256.0, ge=0.0)
    age_hours: float = Field(default=4.0, ge=0.0)


class ServiceEventHistoryEntry(SandboxModel):
    """Synthetic systemd service state transition (services source)."""

    unit: str = Field(min_length=1)
    transition: Literal["started", "stopped", "failed", "restarted"] = "restarted"
    restarts: int = Field(default=1, ge=0)
    hours_ago: float = Field(default=3.0, ge=0.0)


class AuthEventHistoryEntry(SandboxModel):
    """Synthetic OS authentication event (auth source)."""

    username: str = Field(min_length=1)
    source_ip: str = Field(default="198.51.100.25", min_length=1)
    method: Literal["publickey", "password"] = "publickey"
    outcome: Literal["success", "failed"] = "success"
    count: int = Field(default=1, ge=1)
    hours_ago: float = Field(default=2.0, ge=0.0)


class LogErrorHistoryEntry(SandboxModel):
    """Synthetic system journal error summary (log_errors source, priority 0-3)."""

    unit: str = Field(min_length=1)
    priority: int = Field(default=3, ge=0, le=3)
    count: int = Field(default=1, ge=1)
    first_hours_ago: float = Field(default=4.0, ge=0.0)
    last_hours_ago: float = Field(default=1.0, ge=0.0)
    sample_message: str = Field(default="service error", min_length=1)

    @model_validator(mode="after")
    def _check_time_order(self) -> LogErrorHistoryEntry:
        if self.first_hours_ago < self.last_hours_ago:
            raise ValueError("first_hours_ago должно быть больше или равно last_hours_ago.")
        return self


class HostHistoryState(SandboxModel):
    """Synthetic history parameters for all 13 host Type-A sources."""

    window_days: int = Field(default=7, ge=1, le=31)
    cpu_baseline_pct: float = Field(default=18.0, ge=0.0, le=100.0)
    cpu_peaks: list[ResourcePeakEvent] = Field(default_factory=list)
    mem_baseline_pct: float = Field(default=38.0, ge=0.0, le=100.0)
    mem_peaks: list[ResourcePeakEvent] = Field(default_factory=list)
    diskio_baseline_pct: float = Field(default=12.0, ge=0.0, le=100.0)
    diskio_peaks: list[ResourcePeakEvent] = Field(default_factory=list)
    gpu_present: bool = False
    gpu_baseline_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    process_top: list[ProcessHistoryEntry] = Field(default_factory=list)
    volumes: list[VolumeHistoryEntry] = Field(default_factory=list)
    dir_sizes: list[DirSizeHistoryEntry] = Field(default_factory=list)
    sched_jobs: list[SchedJobHistoryEntry] = Field(default_factory=list)
    backup_dir: str | None = None
    backup_files: list[BackupFileHistoryEntry] = Field(default_factory=list)
    service_events: list[ServiceEventHistoryEntry] = Field(default_factory=list)
    auth_events: list[AuthEventHistoryEntry] = Field(default_factory=list)
    log_errors: list[LogErrorHistoryEntry] = Field(default_factory=list)

    @field_validator("backup_dir")
    @classmethod
    def _check_backup_dir(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_abs_linux_path(value, "Каталог бэкапов истории")


class WebErrorHistoryEntry(SandboxModel):
    """Synthetic HTTP error aggregate (web_errors source, status 400-599)."""

    status_code: int = Field(default=502, ge=400, le=599)
    count: int = Field(default=1, ge=1)
    top_url: str = Field(default="/", min_length=1)
    first_hours_ago: float = Field(default=3.0, ge=0.0)
    last_hours_ago: float = Field(default=0.5, ge=0.0)

    @model_validator(mode="after")
    def _check_time_order(self) -> WebErrorHistoryEntry:
        if self.first_hours_ago < self.last_hours_ago:
            raise ValueError("first_hours_ago должно быть больше или равно last_hours_ago.")
        return self


class WebProbeOutageEntry(SandboxModel):
    """Synthetic HTTP probe outage interval (web_probe source)."""

    hours_ago: float = Field(default=2.0, ge=0.0)
    duration_minutes: int = Field(default=10, ge=1)
    status_code: int = Field(default=502, ge=0, le=599)


class WebHistoryState(SandboxModel):
    """Synthetic history parameters for the 2 web Type-A sources."""

    site: str = Field(default="example-trade.ru", min_length=1)
    error_events: list[WebErrorHistoryEntry] = Field(default_factory=list)
    probe_target: str = Field(default="example-trade.ru", min_length=1)
    probe_url: str = Field(default="http://127.0.0.1:80/", min_length=1)
    probe_success_rate_pct: float = Field(default=100.0, ge=0.0, le=100.0)
    probe_avg_latency_ms: float = Field(default=35.0, ge=0.0)
    probe_outages: list[WebProbeOutageEntry] = Field(default_factory=list)


class DockerResourceHistoryEntry(SandboxModel):
    """Synthetic container resource usage history (container_resources source)."""

    container: str = Field(min_length=1)
    cpu_pct: float = Field(default=5.0, ge=0.0, le=100.0)
    mem_mb: float = Field(default=64.0, ge=0.0)


class DockerEventHistoryEntry(SandboxModel):
    """Synthetic container lifecycle event (container_events source)."""

    container: str = Field(min_length=1)
    action: Literal["start", "stop", "die", "oom", "restart"] = "restart"
    restarts: int = Field(default=1, ge=0)
    exit_code: int = Field(default=0, ge=0, le=255)
    hours_ago: float = Field(default=2.0, ge=0.0)


class DockerHistoryState(SandboxModel):
    """Synthetic history parameters for the 2 docker Type-A sources."""

    container_resources: list[DockerResourceHistoryEntry] = Field(default_factory=list)
    container_events: list[DockerEventHistoryEntry] = Field(default_factory=list)


class HistoryStateConfig(SandboxModel):
    """Complete Type-A synthetic history and logger mode configuration."""

    logger_mode: LoggerMode = "frozen_synthetic"
    stale_hours: float = Field(default=6.0, gt=0.0)
    permission_denied_sources: list[str] = Field(default_factory=list)
    sync_backup_path_with_passport: bool = True
    host: HostHistoryState = Field(default_factory=HostHistoryState)
    web: WebHistoryState = Field(default_factory=WebHistoryState)
    docker: DockerHistoryState = Field(default_factory=DockerHistoryState)

    @field_validator("permission_denied_sources")
    @classmethod
    def _check_sources(cls, sources: list[str]) -> list[str]:
        unknown = [src for src in sources if src not in SOURCES_BY_NAME]
        if unknown:
            raise ValueError(
                f"Неизвестные источники Type A в permission_denied_sources: {', '.join(unknown)}."
            )
        if len(set(sources)) != len(sources):
            raise ValueError("Список permission_denied_sources содержит дубликаты.")
        return sources


# ---------------------------------------------------------------------------
# Per-Server & Stand Desired State
# ---------------------------------------------------------------------------


class ServerSandboxConfig(SandboxModel):
    """Full desired state for a single server (live VPS, virtual target, or DB-only record)."""

    host_name: str = Field(min_length=1)
    host_kind: HostKind
    ip: str = Field(min_length=1)
    public_ip: str | None = None
    stand_ip: str | None = None
    role_summary: str = ""
    authorized_in_stackhand: bool
    capabilities: ServerCapabilities = Field(default_factory=ServerCapabilities)
    passport: ServerPassportConfig = Field(default_factory=ServerPassportConfig)
    onboarding_hint: OnboardingHint | None = None
    live_state: LiveStateConfig = Field(default_factory=LiveStateConfig)
    history_state: HistoryStateConfig = Field(default_factory=HistoryStateConfig)


class SandboxDesiredState(SandboxModel):
    """Top-level declarative state of a sandbox stand sent to /api/validate and /api/apply."""

    stand_id: StandId
    connection_mode: ConnectionMode = "public"
    cafe_count: int | None = None
    servers: list[ServerSandboxConfig] = Field(default_factory=list)

    @field_validator("cafe_count")
    @classmethod
    def _check_cafe_count(cls, value: int | None) -> int | None:
        if value is not None and value not in VALID_CAFE_COUNTS:
            allowed = ", ".join(str(v) for v in VALID_CAFE_COUNTS)
            raise ValueError(f"Параметр cafe_count должен быть одним из {{{allowed}}}, получено {value}.")
        return value


# ---------------------------------------------------------------------------
# Validation, Matrix, Presets, Jobs, State & Status API Models
# ---------------------------------------------------------------------------


class RestoreStandIRequest(SandboxModel):
    """Optional request body for POST /api/restore-stand-i."""

    connection_mode: ConnectionMode = "public"


class ValidationIssue(SandboxModel):
    """Single actionable Russian validation error tied to an exact JSON path."""

    path: str
    code: str
    message: str


class ValidationResponse(SandboxModel):
    """Response from POST /api/validate (HTTP 200 if valid, HTTP 422 if invalid)."""

    valid: bool
    issues: list[ValidationIssue] = Field(default_factory=list)


class SandboxErrorResponse(SandboxModel):
    """Structured error response for 403/404/409 responses."""

    code: str
    message: str
    issues: list[ValidationIssue] = Field(default_factory=list)


class HandleMatrixEntry(SandboxModel):
    """One row of the 36-handle coverage matrix."""

    handle_name: str
    role: HandleRole
    tag: HandleTagFamily
    kind: HandleKindShort
    ui_section: HandleUiSection
    mutability: HandleMutability
    read_only_sections: list[str] = Field(default_factory=list)
    control_paths: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    summary_ru: str
    read_only_reason: str | None = None


class HandlesMatrixResponse(SandboxModel):
    """Response from GET /api/handles-matrix."""

    total: int
    counts_by_kind: dict[str, int]
    entries: list[HandleMatrixEntry]


class StandSummary(SandboxModel):
    """Summary metadata for one canonical stand in GET /api/stands."""

    stand_id: StandId
    title: str
    description: str
    live_vps_count: int
    db_only_count: int
    virtual_targets_wg_only_count: int
    default_authorized_summary: str
    default_logger_mode: LoggerMode | None = None
    supports_cafe_count: bool = False
    allowed_cafe_counts: list[int] = Field(default_factory=list)


class StandsListResponse(SandboxModel):
    """Response from GET /api/stands."""

    stands: list[StandSummary]


class ServerIncidentPreset(SandboxModel):
    """Capability-scoped 1-click incident preset for a single server in draft."""

    preset_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    category: PresetCategory
    required_capabilities: list[str] = Field(default_factory=list)
    reset_to_default: bool = False
    live_patch: dict[str, Any] = Field(default_factory=dict)
    history_patch: dict[str, Any] = Field(default_factory=dict)
    authorized_override: bool | None = None


class StandDemoPreset(SandboxModel):
    """Ready-to-demo multi-server stand scenario loaded into draft via GET /api/presets."""

    preset_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    stand_id: StandId
    highlights: list[str] = Field(default_factory=list)
    desired_state: SandboxDesiredState


class PresetsCatalogResponse(SandboxModel):
    """Response from GET /api/presets (capability-scoped server presets + stand demo scenarios)."""

    server_presets: list[ServerIncidentPreset] = Field(default_factory=list)
    stand_presets: list[StandDemoPreset] = Field(default_factory=list)


class ApplyStepEvent(SandboxModel):
    """Single step progress event emitted by an ApplyBackend and streamed via SSE."""

    seq: int = Field(ge=1)
    job_id: str
    step: str
    target: str | None = None
    status: ApplyStepStatus
    message: str
    timestamp: str
    progress_pct: int = Field(ge=0, le=100)


class ApplyJobState(SandboxModel):
    """Observable state of an asynchronous apply job."""

    job_id: str
    stand_id: StandId
    connection_mode: ConnectionMode
    dry_run: bool
    status: ApplyJobStatus
    started_at: str
    finished_at: str | None = None
    applied_vps_count: int = Field(default=0, ge=0)
    total_vps_count: int = Field(default=0, ge=0)
    authorized_count: int = Field(default=0, ge=0)
    unauthorized_count: int = Field(default=0, ge=0)
    steps: list[ApplyStepEvent] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    summary_message: str | None = None


class AppliedStateSnapshot(SandboxModel):
    """Server-persisted Applied vs Draft state snapshot returned by GET /api/state."""

    applied_stand: StandId | None = None
    applied_at: str | None = None
    applied_state: SandboxDesiredState | None = None
    active_job: ApplyJobState | None = None


class StackhandStatusInfo(SandboxModel):
    """Read-only probe status of the Stackhand backend (:8000)."""

    state: StackhandStateKind
    url: str
    env: str | None = None
    active_session_id: str | None = None
    protected_install: bool = False
    server_count: int | None = None
    can_reset: bool = False
    diagnostic: str


class OllamaRunningModel(SandboxModel):
    """Model currently loaded in Ollama memory (/api/ps)."""

    name: str
    size_vram_bytes: int | None = Field(default=None, ge=0)


class OllamaStatusInfo(SandboxModel):
    """Read-only probe status of the local Ollama server (:11434)."""

    reachable: bool
    url: str
    available_models: list[str] = Field(default_factory=list)
    running_models: list[OllamaRunningModel] = Field(default_factory=list)
    configured_profiles: list[str] = Field(default_factory=list)
    diagnostic: str


class KeysStatusInfo(SandboxModel):
    """Presence booleans for local stand SSH keys (never reads or exposes key contents)."""

    evalbot_key_present: bool
    eval_seed_key_present: bool
    known_hosts_present: bool
    keys_dir_hint: str = "infra/keys"


class SandboxStatusResponse(SandboxModel):
    """Response from GET /api/status."""

    checked_at: str
    dry_run: bool
    stackhand: StackhandStatusInfo
    ollama: OllamaStatusInfo
    keys: KeysStatusInfo


# ---------------------------------------------------------------------------
# Domain Validation Helpers (Forbidden Hosts, U01 Passport, Canonical IPs)
# ---------------------------------------------------------------------------


def _collect_forbidden_ips(
    topology: StandTopology | None = None,
    topology_path: Path | str | None = None,
) -> tuple[frozenset[str], frozenset[str]]:
    """Return ``(clean_probe_ips, bastion_ips)`` combining static guardrails and topology.json."""
    clean_probe_ips: set[str] = set(FORBIDDEN_STAND_IPS)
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
            for key, target_set in (("clean-probe", clean_probe_ips), ("bastion-svc", bastion_ips)):
                entry = vps_hosts.get(key)
                if isinstance(entry, dict):
                    for ip_field in ("public_ip", "vpc_ip", "stand_ip"):
                        val = entry.get(ip_field)
                        if isinstance(val, str) and val.strip():
                            target_set.add(val.strip())

    return frozenset(clean_probe_ips), frozenset(bastion_ips)


def _check_server_forbidden(
    server: ServerSandboxConfig,
    *,
    clean_probe_ips: frozenset[str],
    bastion_ips: frozenset[str],
) -> None:
    """Enforce hard protection of clean-probe, bastion-svc, and the 5-VPS live allowlist."""
    candidate_names = [server.host_name.strip().lower(), server.passport.server_name.strip().lower()]
    candidate_ips: list[str] = []
    for raw_ip in (server.ip, server.public_ip, server.stand_ip):
        if raw_ip is None:
            continue
        cleaned = raw_ip.strip()
        if not cleaned:
            continue
        candidate_ips.append(cleaned)
        try:
            canonical = normalize_ip(cleaned)
            if canonical != cleaned:
                candidate_ips.append(canonical)
        except ServerValidationError:
            pass

    # 1. clean-probe guardrail via Group E assert_not_clean_probe + topology clean-probe IPs
    for name in candidate_names:
        try:
            assert_not_clean_probe(name, *candidate_ips)
        except ForbiddenStandHostError as exc:
            raise ForbiddenHostError(
                "Хост clean-probe строго защищён от любых операций песочницы "
                "(эталонная ВМ зарезервирована за группой H).",
                host=server.host_name,
                ip=server.ip,
            ) from exc
        if name in FORBIDDEN_STAND_HOSTS:
            raise ForbiddenHostError(
                "Хост clean-probe строго защищён от любых операций песочницы.",
                host=server.host_name,
                ip=server.ip,
            )

    for ip_val in candidate_ips:
        if ip_val in clean_probe_ips:
            raise ForbiddenHostError(
                f"Адрес {ip_val} принадлежит эталонной ВМ clean-probe и строго запрещён в песочнице.",
                host=server.host_name,
                ip=ip_val,
            )

    # 2. bastion-svc guardrail (WireGuard hub / NFS / bad-ssh utility VM is never a mutable target)
    if "bastion-svc" in candidate_names:
        raise ForbiddenHostError(
            "Хост bastion-svc (WireGuard-хаб и NFS-узел стенда) запрещён как мутируемая цель песочницы.",
            host=server.host_name,
            ip=server.ip,
        )
    for ip_val in candidate_ips:
        if ip_val in bastion_ips:
            raise ForbiddenHostError(
                f"Адрес {ip_val} принадлежит служебному узлу bastion-svc и запрещён как цель песочницы.",
                host=server.host_name,
                ip=ip_val,
            )

    # 3. Explicit 5-host live VPS whitelist
    if server.host_kind == "live_vps" and server.host_name not in ALLOWED_LIVE_VPS_HOSTS:
        allowed_str = ", ".join(sorted(ALLOWED_LIVE_VPS_HOSTS))
        raise ForbiddenHostError(
            f"Живой VPS {server.host_name!r} не входит в разрешённый список целевых хостов песочницы "
            f"({allowed_str}).",
            host=server.host_name,
            ip=server.ip,
        )


def _validate_u01_passport(
    passport: ServerPassportConfig,
    prefix: str,
) -> list[ValidationIssue]:
    """Validate ServerPassportConfig strictly against canonical U01 rules with exact paths."""
    issues: list[ValidationIssue] = []

    name_words = _word_count(passport.server_name)
    if not (1 <= name_words <= 4):
        issues.append(
            ValidationIssue(
                path=f"{prefix}.server_name",
                code="invalid_server_name",
                message=(
                    f"Имя сервера должно содержать от 1 до 4 слов (требование U01: < 5 слов; "
                    f"получено {name_words})."
                ),
            )
        )

    short_words = _word_count(passport.short_desc)
    if not (1 <= short_words <= 49):
        issues.append(
            ValidationIssue(
                path=f"{prefix}.short_desc",
                code="invalid_short_desc",
                message=(
                    f"Краткое описание сервера (short_desc) должно содержать от 1 до 49 слов "
                    f"(требование U01: < 50 слов; получено {short_words})."
                ),
            )
        )

    if _word_count(passport.full_desc) < 1:
        issues.append(
            ValidationIssue(
                path=f"{prefix}.full_desc",
                code="invalid_full_desc",
                message="Полное описание сервера (full_desc) не может быть пустым.",
            )
        )

    # Tag list validation consistent with stackhand.app.servers.validate_tags
    try:
        clean_tags = validate_tags(passport.tags)
    except ServerValidationError as exc:
        if exc.code == "missing_host_tag":
            msg = "Обязательный тег 'host' отсутствует в списке tags."
        elif exc.code == "duplicate_tags":
            msg = "Список tags не должен содержать повторяющихся тегов."
        else:
            msg = (
                "Каждый тег в tags должен быть непустой строкой без пробелов "
                "(для unsupported:* требуется имя компонента)."
            )
        issues.append(ValidationIssue(path=f"{prefix}.tags", code=exc.code, message=msg))
        clean_tags = list(dict.fromkeys(t for t in passport.tags if isinstance(t, str) and t.strip()))

    tag_set = set(clean_tags)

    short_keys = set(passport.tags_short_desc.keys())
    if short_keys != tag_set:
        missing = sorted(tag_set - short_keys)
        extra = sorted(short_keys - tag_set)
        parts: list[str] = []
        if missing:
            parts.append(f"отсутствуют описания для тегов: {', '.join(missing)}")
        if extra:
            parts.append(f"лишние ключи: {', '.join(extra)}")
        issues.append(
            ValidationIssue(
                path=f"{prefix}.tags_short_desc",
                code="tag_map_mismatch",
                message=f"Ключи tags_short_desc должны точно совпадать с tags ({'; '.join(parts)}).",
            )
        )

    for tag, desc in passport.tags_short_desc.items():
        if tag not in tag_set:
            continue
        words = _word_count(desc)
        if not (1 <= words <= 30):
            issues.append(
                ValidationIssue(
                    path=f"{prefix}.tags_short_desc.{tag}",
                    code="invalid_tag_short_desc_length",
                    message=(
                        f"Краткое описание тега '{tag}' должно содержать от 1 до 30 слов "
                        f"(получено {words})."
                    ),
                )
            )

    full_keys = set(passport.tags_full_desc.keys())
    if full_keys != tag_set:
        missing = sorted(tag_set - full_keys)
        extra = sorted(full_keys - tag_set)
        parts = []
        if missing:
            parts.append(f"отсутствуют описания для тегов: {', '.join(missing)}")
        if extra:
            parts.append(f"лишние ключи: {', '.join(extra)}")
        issues.append(
            ValidationIssue(
                path=f"{prefix}.tags_full_desc",
                code="tag_map_mismatch",
                message=f"Ключи tags_full_desc должны точно совпадать с tags ({'; '.join(parts)}).",
            )
        )

    for tag, desc in passport.tags_full_desc.items():
        if tag not in tag_set:
            continue
        if _word_count(desc) < 1:
            issues.append(
                ValidationIssue(
                    path=f"{prefix}.tags_full_desc.{tag}",
                    code="invalid_tag_full_desc",
                    message=f"Полное описание тега '{tag}' не может быть пустым.",
                )
            )

    return issues


def validate_desired_state(
    state: SandboxDesiredState,
    *,
    topology: StandTopology | None = None,
    topology_path: Path | str | None = None,
) -> list[ValidationIssue]:
    """Run complete domain validation on ``SandboxDesiredState``.

    - Raises ``ForbiddenHostError`` immediately if any server targets ``clean-probe``,
      ``bastion-svc``, or an unlisted ``live_vps`` host.
    - Returns a list of ``ValidationIssue`` entries (empty list means valid).
    """
    clean_probe_ips, bastion_ips = _collect_forbidden_ips(
        topology=topology,
        topology_path=topology_path,
    )

    # First pass: hard security/infrastructure guardrails fail immediately with 403.
    for server in state.servers:
        _check_server_forbidden(
            server,
            clean_probe_ips=clean_probe_ips,
            bastion_ips=bastion_ips,
        )

    issues: list[ValidationIssue] = []

    if state.stand_id == "K-20" and state.cafe_count is not None and state.cafe_count not in VALID_CAFE_COUNTS:
        allowed = ", ".join(str(v) for v in VALID_CAFE_COUNTS)
        issues.append(
            ValidationIssue(
                path="cafe_count",
                code="invalid_cafe_count",
                message=f"Для стенда K-20 допустимы значения cafe_count: {allowed}.",
            )
        )

    seen_ips: dict[str, tuple[int, str]] = {}
    seen_host_names: dict[str, int] = {}

    for idx, server in enumerate(state.servers):
        srv_prefix = f"servers[{idx}]"

        # Unique host_name within a stand
        if server.host_name in seen_host_names:
            first_idx = seen_host_names[server.host_name]
            issues.append(
                ValidationIssue(
                    path=f"{srv_prefix}.host_name",
                    code="duplicate_host_name",
                    message=(
                        f"Дублирующееся имя хоста '{server.host_name}' "
                        f"(уже задано в servers[{first_idx}])."
                    ),
                )
            )
        else:
            seen_host_names[server.host_name] = idx

        # Canonical IP normalization & uniqueness (matches U01 normalize_ip)
        try:
            canonical_ip = normalize_ip(server.ip)
        except ServerValidationError as exc:
            issues.append(
                ValidationIssue(
                    path=f"{srv_prefix}.ip",
                    code=exc.code,
                    message=f"Некорректный IP-адрес сервера '{server.host_name}': {exc.message}",
                )
            )
        else:
            if canonical_ip in seen_ips:
                prev_idx, prev_name = seen_ips[canonical_ip]
                issues.append(
                    ValidationIssue(
                        path=f"{srv_prefix}.ip",
                        code="duplicate_ip",
                        message=(
                            f"Дублирующийся канонический IP-адрес {canonical_ip} "
                            f"(совпадает с servers[{prev_idx}] '{prev_name}')."
                        ),
                    )
                )
            else:
                seen_ips[canonical_ip] = (idx, server.host_name)

        # Strict U01 passport validation when authorized_in_stackhand=True
        if server.authorized_in_stackhand:
            issues.extend(_validate_u01_passport(server.passport, f"{srv_prefix}.passport"))

    return issues


def format_pydantic_loc(loc: Sequence[Any]) -> str:
    """Format a Pydantic error location tuple into a clean path like ``servers[0].live_state.host.ram_pct``."""
    parts: list[str] = []
    for item in loc:
        if item == "body" and not parts:
            continue
        if isinstance(item, int):
            if parts:
                parts[-1] = f"{parts[-1]}[{item}]"
            else:
                parts.append(f"[{item}]")
        else:
            parts.append(str(item))
    return ".".join(parts) if parts else "body"


__all__ = [
    "ALLOWED_LIVE_VPS_HOSTS",
    "DEFAULT_BASTION_IPS",
    "FORBIDDEN_MUTABLE_HOSTS",
    "MAX_PROCESS_NAME_BYTES",
    "MAX_RAM_PCT",
    "MIN_CERT_REMAINING_DAYS",
    "PROTECTED_SSH_USERS",
    "VALID_CAFE_COUNTS",
    "AppliedStateSnapshot",
    "ApplyJobState",
    "ApplyJobStatus",
    "ApplyStepEvent",
    "ApplyStepStatus",
    "AuthEventHistoryEntry",
    "BackupFileHistoryEntry",
    "ConnectionMode",
    "DirSizeHistoryEntry",
    "DockerContainerLiveConfig",
    "DockerEventHistoryEntry",
    "DockerHistoryState",
    "DockerLiveState",
    "DockerResourceHistoryEntry",
    "ForbiddenHostError",
    "HandleKindShort",
    "HandleMatrixEntry",
    "HandleMutability",
    "HandleRole",
    "HandleTagFamily",
    "HandleUiSection",
    "HandlesMatrixResponse",
    "HistoryStateConfig",
    "HostHistoryState",
    "HostKind",
    "HostLiveState",
    "KeysStatusInfo",
    "LiveCronJobConfig",
    "LiveLogFileConfig",
    "LiveLogLineConfig",
    "LivePathEntry",
    "LiveServiceState",
    "LiveStateConfig",
    "LogErrorHistoryEntry",
    "LoggerMode",
    "OllamaRunningModel",
    "OllamaStatusInfo",
    "OnboardingHint",
    "PresetCategory",
    "PresetsCatalogResponse",
    "ProcessHistoryEntry",
    "ResourcePeakEvent",
    "RestoreStandIRequest",
    "SandboxDesiredState",
    "SandboxError",
    "SandboxErrorResponse",
    "SandboxModel",
    "SandboxStatusResponse",
    "SchedJobHistoryEntry",
    "ServerCapabilities",
    "ServerIncidentPreset",
    "ServerPassportConfig",
    "ServerSandboxConfig",
    "ServiceEventHistoryEntry",
    "SshAccessLiveState",
    "StackhandStateKind",
    "StackhandStatusInfo",
    "StandDemoPreset",
    "StandId",
    "StandSummary",
    "StandsListResponse",
    "UnsupportedLiveState",
    "ValidationIssue",
    "ValidationResponse",
    "VolumeHistoryEntry",
    "WebAccessLogEntry",
    "WebErrorHistoryEntry",
    "WebHistoryState",
    "WebLiveState",
    "WebProbeOutageEntry",
    "format_pydantic_loc",
    "validate_desired_state",
]

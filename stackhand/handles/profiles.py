"""H07. Versioned Telegraf profiles (all 17 ``src``), RD-005 timeouts, manifests, and TOML rendering.

Implements the canonical source catalog and manifest contract from:
- ``docs/canon/design/telegraf-profiles.md``
- ``docs/canon/contracts/observation-source.md``
- ``docs/canon/contracts/toolkit-lifecycle.md``
- ``journals/root/decisions.md`` (RD-005: 120 s install timeout, 60 s rollback/uninstall timeout)
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal

from .catalog import HANDLES_BY_NAME, LocalTagFamily, normalize_tags
from .installer_script import (
    INFLUXDATA_APT_LIST_PATH,
    INFLUXDATA_KEYRING_PATH,
    PROTECTED_PATHS,
    TOOLKIT_COLLECTORS_DIR,
    TOOLKIT_CONFIG_DIR,
    TOOLKIT_CURSOR_DIR,
    TOOLKIT_INSTANCE_STATE_PATH,
    TOOLKIT_LOG_DIR,
    TOOLKIT_MANIFEST_PATH,
    TOOLKIT_STATE_DIR,
    TOOLKIT_SYSTEMD_UNIT,
    TOOLKIT_TELEGRAF_DROPIN_PATH,
    TOOLKIT_TELEGRAF_MAIN_CONF_PATH,
)

# ---------------------------------------------------------------------------
# Release constants & RD-005 timeouts
# ---------------------------------------------------------------------------

TOOLKIT_VERSION = "1"
MANIFEST_SCHEMA_VERSION = "1"
PINNED_TELEGRAF_VERSION = "1.40.4-1"

# Approved in journals/root/decisions.md (RD-005), strictly decoupled from 30 s handle reads.
TOOLKIT_INSTALL_TIMEOUT_S: float = 120.0
TOOLKIT_ROLLBACK_TIMEOUT_S: float = 60.0
TOOLKIT_UNINSTALL_TIMEOUT_S: float = 60.0

ROTATION_INTERVAL = "24h"
ROTATION_INTERVAL_SECONDS = 86_400
ROTATION_MAX_SIZE = "4MB"
ROTATION_MAX_SIZE_BYTES = 4 * 1024 * 1024

SHORT_ARCHIVE_SOURCES: frozenset[str] = frozenset({"process", "container_resources"})
SHORT_ARCHIVE_COUNT = 7
DEFAULT_ARCHIVE_COUNT = 31

DEFAULT_LOG_DIR = TOOLKIT_LOG_DIR
DEFAULT_COLLECTORS_DIR = TOOLKIT_COLLECTORS_DIR
DEFAULT_STATE_DIR = TOOLKIT_STATE_DIR
DEFAULT_CURSOR_DIR = TOOLKIT_CURSOR_DIR
DEFAULT_CONFIG_DIR = TOOLKIT_CONFIG_DIR
DEFAULT_MANIFEST_PATH = TOOLKIT_MANIFEST_PATH
DEFAULT_TELEGRAF_MAIN_CONF_PATH = TOOLKIT_TELEGRAF_MAIN_CONF_PATH
DEFAULT_TELEGRAF_DROPIN_PATH = TOOLKIT_TELEGRAF_DROPIN_PATH
DEFAULT_SYSTEMD_UNIT = TOOLKIT_SYSTEMD_UNIT

DEFAULT_WATCHED_DIRS: tuple[str, ...] = ("/var/log", "/etc", "/home", "/opt")

VOLUME_TARGET_MIN_MB_MONTH: float = 20.0
VOLUME_TARGET_MAX_MB_MONTH: float = 50.0

JOURNAL_EXEC_SOURCES: tuple[str, ...] = ("services", "auth", "log_errors", "job_runs")

# Focused canonical fields keeping disk volume within the 20–50 MB/month guideline
# (telegraf-profiles.md: "Отбираются поля, нужные для ранжирования").
PROCSTAT_RANKING_FIELDS: tuple[str, ...] = (
    "pid",
    "created_at",
    "cpu_usage",
    "memory_rss",
    "disk_read_bytes",
    "disk_write_bytes",
)
MEM_CANONICAL_FIELDS: tuple[str, ...] = (
    "total",
    "used",
    "available",
    "free",
    "used_percent",
    "available_percent",
)
DISKIO_CANONICAL_FIELDS: tuple[str, ...] = (
    "io_time",
    "weighted_io_time",
    "read_bytes",
    "write_bytes",
    "reads",
    "writes",
)

ObservationKind = Literal["metric", "snapshot", "event"]
CollectorType = Literal["telegraf_input", "exec", "execd"]
CollectionMode = Literal["periodic", "event"]
GpuProbeStatus = Literal["absent", "nvidia", "amd_rocm", "unreadable"]
WebLogFormat = Literal["nginx_access", "apache_access", "error_with_status"]

_SUPPORTED_RAW_TAGS = frozenset({"host", "web", "web/nginx", "web/apache", "docker"})
_TAG_ORDER: tuple[LocalTagFamily, ...] = ("host", "web", "docker")

_COLLECTOR_SCRIPT_NAMES = {
    "dirs": "stackhand-dirs.py",
    "jobs": "stackhand-jobs.py",
    "backup_files": "stackhand-backup-files.py",
    "journal": "stackhand-journal-execd.py",
    "web_errors": "stackhand-web-errors-execd.py",
    "container_events": "stackhand-docker-events-execd.py",
}

_BACKUP_CLAUSE_RE = re.compile(
    r"(?:бэкап|резервн|backup|дамп|dump|nas)",
    re.IGNORECASE,
)
_POSIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9_.\-/])(/[A-Za-z0-9_.\-/]+)")
_NEGATED_PREFIX_RE = re.compile(
    r"(?:не\s+в|не\s+из|не\s+на|не|вместо|отсутств\w*|нет\s+в|устарел\w*)\s*$",
    re.IGNORECASE,
)


def _clean_extracted_path(raw: str) -> str | None:
    cleaned = raw.rstrip(".,;:!?)\"'»")
    if not cleaned.startswith("/") or cleaned == "/" or "\x00" in cleaned:
        return None
    if "//" in cleaned:
        cleaned = re.sub(r"/{2,}", "/", cleaned)
    return cleaned.rstrip("/") or None


def extract_backup_dirs_from_passport(
    full_desc: str = "",
    tags_full_desc: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """Conservatively extract declared backup directories from confirmed passport descriptions.

    Scans sentences mentioning backups/dumps/NAS and skips paths explicitly negated
    (e.g. ``(а не в /backup)``), preserving first-seen order without duplicates.
    """
    texts: list[str] = []
    if isinstance(full_desc, str) and full_desc.strip():
        texts.append(full_desc)
    if isinstance(tags_full_desc, Mapping):
        for val in tags_full_desc.values():
            if isinstance(val, str) and val.strip():
                texts.append(val)

    found: list[str] = []
    seen: set[str] = set()
    for block in texts:
        for sentence in re.split(r"[\n;]+|(?<=[.!?])\s+", block):
            if not _BACKUP_CLAUSE_RE.search(sentence):
                continue
            for match in _POSIX_PATH_RE.finditer(sentence):
                prefix = sentence[max(0, match.start() - 32) : match.start()]
                if _NEGATED_PREFIX_RE.search(prefix):
                    continue
                candidate = _clean_extracted_path(match.group(1))
                if candidate is None or candidate in seen:
                    continue
                # Skip common non-backup system config/log directories unless explicitly under /mnt or /backup.
                if candidate.startswith(("/etc", "/usr", "/var/log", "/proc", "/sys", "/dev")):
                    continue
                seen.add(candidate)
                found.append(candidate)
    return tuple(found)


def _validate_non_empty_str(value: str, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} не может быть пустым.")


def _validate_abs_linux_path(path: str, label: str) -> None:
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
        raise ValueError(f"{label} должен быть абсолютным путём Linux без U+0000: {path!r}.")


def _toml_str(value: str) -> str:
    """Render a TOML basic string literal with proper escaping."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\b", "\\b")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\f", "\\f")
        .replace("\r", "\\r")
    )
    return f'"{escaped}"'


def _format_telegraf_duration(seconds: int) -> str:
    if seconds <= 0:
        raise ValueError("Интервал сбора должен быть положительным числом секунд.")
    if seconds % 86_400 == 0:
        return f"{seconds // 86_400 * 24}h"
    if seconds % 3_600 == 0:
        return f"{seconds // 3_600}h"
    if seconds % 60 == 0:
        return f"{seconds // 60}m"
    return f"{seconds}s"


def rotation_archives_for_source(src: str) -> int:
    """Return canonical rotated archive retention count (7 for high-volume, 31 for others)."""
    return SHORT_ARCHIVE_COUNT if src in SHORT_ARCHIVE_SOURCES else DEFAULT_ARCHIVE_COUNT


def is_archive_filename_for_src(filename: str, src: str) -> bool:
    """Return True if ``filename`` is a rotated JSONL archive for ``src``.

    Matches both Telegraf 1.40 ``outputs.file`` native rotation naming
    (``<src>.<YYYY-MM-DD>-<unix>.jsonl``) and suffix-appended naming (``<src>.jsonl.<suffix>``),
    while excluding the active file ``<src>.jsonl``.
    """
    active = f"{src}.jsonl"
    if filename == active:
        return False
    if filename.startswith(f"{active}.") and len(filename) > len(active) + 1:
        return True
    prefix = f"{src}."
    return (
        filename.startswith(prefix)
        and filename.endswith(".jsonl")
        and len(filename) > len(prefix) + len(".jsonl")
    )


# ---------------------------------------------------------------------------
# Canonical 17-source specification (13 host + 2 web + 2 docker)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceSpec:
    """Canonical specification of one logical observation source (``src``)."""

    src: str
    profile: LocalTagFamily
    kind: ObservationKind
    mode: CollectionMode
    collector_type: CollectorType
    telegraf_plugin: str
    interval_s: int | None
    rotation_max_archives: int
    handles: tuple[str, ...]
    units: str
    mandatory_rule: str

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.src, "Имя источника src")
        _validate_non_empty_str(self.telegraf_plugin, "Плагин Telegraf")
        _validate_non_empty_str(self.units, "Единицы измерения")
        _validate_non_empty_str(self.mandatory_rule, "Правило обязательности")
        if self.mode == "periodic":
            if self.interval_s is None or self.interval_s <= 0:
                raise ValueError(f"Периодический источник {self.src!r} обязан задавать interval_s > 0.")
        elif self.interval_s is not None:
            raise ValueError(f"Событийный источник {self.src!r} должен иметь interval_s=None.")
        expected_archives = rotation_archives_for_source(self.src)
        if self.rotation_max_archives != expected_archives:
            raise ValueError(
                f"Источник {self.src!r} должен иметь rotation_max_archives={expected_archives}, "
                f"получено {self.rotation_max_archives}."
            )
        for handle_name in self.handles:
            if handle_name not in HANDLES_BY_NAME:
                raise ValueError(f"Источник {self.src!r} ссылается на неизвестную ручку {handle_name!r}.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "src": self.src,
            "profile": self.profile,
            "kind": self.kind,
            "mode": self.mode,
            "collector_type": self.collector_type,
            "telegraf_plugin": self.telegraf_plugin,
            "interval_s": self.interval_s,
            "rotation_max_archives": self.rotation_max_archives,
            "handles": list(self.handles),
            "units": self.units,
            "mandatory_rule": self.mandatory_rule,
        }


ALL_17_SOURCES: tuple[SourceSpec, ...] = (
    # ---------------- host (13) ----------------
    SourceSpec(
        src="cpu",
        profile="host",
        kind="metric",
        mode="periodic",
        collector_type="telegraf_input",
        telegraf_plugin="inputs.cpu",
        interval_s=300,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.load_peaks", "host.load_profile"),
        units="%",
        mandatory_rule=(
            "Всегда обязателен в профиле host; процент загрузки CPU требует двух сопоставимых замеров."
        ),
    ),
    SourceSpec(
        src="mem",
        profile="host",
        kind="metric",
        mode="periodic",
        collector_type="telegraf_input",
        telegraf_plugin="inputs.mem",
        interval_s=300,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.load_peaks", "host.load_profile"),
        units="bytes, %",
        mandatory_rule="Всегда обязателен в профиле host.",
    ),
    SourceSpec(
        src="diskio",
        profile="host",
        kind="metric",
        mode="periodic",
        collector_type="telegraf_input",
        telegraf_plugin="inputs.diskio",
        interval_s=300,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.load_peaks", "host.load_profile"),
        units="ms, bytes",
        mandatory_rule="Обязателен при наличии видимого блочного устройства; исключается при его отсутствии.",
    ),
    SourceSpec(
        src="gpu",
        profile="host",
        kind="metric",
        mode="periodic",
        collector_type="telegraf_input",
        telegraf_plugin="inputs.nvidia_smi|inputs.amd_rocm_smi",
        interval_s=300,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.load_peaks", "host.load_profile", "host.process_top"),
        units="%",
        mandatory_rule=(
            "Обязателен при обнаруженном GPU; исключается только при подтверждённом отсутствии GPU. "
            "Невозможность прочитать счётчики обнаруженного GPU блокирует готовность."
        ),
    ),
    SourceSpec(
        src="process",
        profile="host",
        kind="metric",
        mode="periodic",
        collector_type="telegraf_input",
        telegraf_plugin="inputs.procstat",
        interval_s=300,
        rotation_max_archives=SHORT_ARCHIVE_COUNT,
        handles=("host.process_top", "host.load_peaks"),
        units="%, bytes (RSS, disk_read_bytes, disk_write_bytes)",
        mandatory_rule="Всегда обязателен в профиле host.",
    ),
    SourceSpec(
        src="volumes",
        profile="host",
        kind="metric",
        mode="periodic",
        collector_type="telegraf_input",
        telegraf_plugin="inputs.disk",
        interval_s=3600,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.volumes_usage",),
        units="bytes, %",
        mandatory_rule="Всегда обязателен в профиле host.",
    ),
    SourceSpec(
        src="dirs",
        profile="host",
        kind="metric",
        mode="periodic",
        collector_type="exec",
        telegraf_plugin="inputs.exec",
        interval_s=86_400,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.dir_sizes",),
        units="bytes",
        mandatory_rule=(
            "Обязателен для каталогов обхода, заданных профилем по результатам осмотра; "
            "отражает логический размер обычных файлов и флаг неполноты."
        ),
    ),
    SourceSpec(
        src="jobs",
        profile="host",
        kind="snapshot",
        mode="periodic",
        collector_type="exec",
        telegraf_plugin="inputs.exec",
        interval_s=3600,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.sched_jobs",),
        units="snapshot",
        mandatory_rule=(
            "Обязателен при наличии планировщика cron или системных таймеров; "
            "полный пустой список заданий является действительным снимком."
        ),
    ),
    SourceSpec(
        src="job_runs",
        profile="host",
        kind="event",
        mode="event",
        collector_type="execd",
        telegraf_plugin="inputs.execd",
        interval_s=None,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.sched_jobs",),
        units="event",
        mandatory_rule=(
            "Обязателен при наличии существующего источника фактических запусков планировщика или задания; "
            "пауза между запусками сохраняет обязательность."
        ),
    ),
    SourceSpec(
        src="backup_files",
        profile="host",
        kind="snapshot",
        mode="periodic",
        collector_type="exec",
        telegraf_plugin="inputs.exec",
        interval_s=3600,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.backup_files",),
        units="bytes, unix_s",
        mandatory_rule=(
            "Обязателен для каталогов бэкапов из паспорта сервера; читаемый пустой каталог даёт "
            "действительный пустой снимок, отказ чтения блокирует готовность."
        ),
    ),
    SourceSpec(
        src="services",
        profile="host",
        kind="event",
        mode="event",
        collector_type="execd",
        telegraf_plugin="inputs.execd",
        interval_s=None,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.service_events",),
        units="event",
        mandatory_rule=(
            "Обязателен при наличии источника переходов системных служб; "
            "подтверждение своего потока обязательно даже при нуле совпадений."
        ),
    ),
    SourceSpec(
        src="auth",
        profile="host",
        kind="event",
        mode="event",
        collector_type="execd",
        telegraf_plugin="inputs.execd",
        interval_s=None,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.auth_events",),
        units="event",
        mandatory_rule=(
            "Обязателен при наличии источника событий аутентификации; "
            "подтверждение своего потока обязательно даже при нуле совпадений."
        ),
    ),
    SourceSpec(
        src="log_errors",
        profile="host",
        kind="event",
        mode="event",
        collector_type="execd",
        telegraf_plugin="inputs.execd",
        interval_s=None,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("host.log_errors",),
        units="event (priority 0-3)",
        mandatory_rule=(
            "Обязателен при наличии системного журнала с исходными приоритетами 0–3; "
            "подтверждение своего потока обязательно даже при нуле совпадений."
        ),
    ),
    # ---------------- web (2) ----------------
    SourceSpec(
        src="web_errors",
        profile="web",
        kind="event",
        mode="event",
        collector_type="execd",
        telegraf_plugin="inputs.execd",
        interval_s=None,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("web.errors",),
        units="event (HTTP status 400-599)",
        mandatory_rule=(
            "Обязателен для каждого настроенного журнала HTTP-статусов подтверждённого тега web; "
            "несколько журналов одного сайта различаются по tags.input."
        ),
    ),
    SourceSpec(
        src="web_probe",
        profile="web",
        kind="metric",
        mode="periodic",
        collector_type="telegraf_input",
        telegraf_plugin="inputs.http_response",
        interval_s=300,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("web.probes",),
        units="s, HTTP status",
        mandatory_rule=(
            "Обязателен для каждой настроенной HTTP(S)-цели подтверждённого тега web; "
            "отказ выполненной пробы также является наблюдением."
        ),
    ),
    # ---------------- docker (2) ----------------
    SourceSpec(
        src="container_resources",
        profile="docker",
        kind="metric",
        mode="periodic",
        collector_type="telegraf_input",
        telegraf_plugin="inputs.docker",
        interval_s=300,
        rotation_max_archives=SHORT_ARCHIVE_COUNT,
        handles=("docker.container_resources",),
        units="%, bytes",
        mandatory_rule=(
            "Обязателен для подтверждённого тега docker; при пустом Engine свежая метрика docker "
            "с n_containers=0 подтверждает полный пустой снимок."
        ),
    ),
    SourceSpec(
        src="container_events",
        profile="docker",
        kind="event",
        mode="event",
        collector_type="execd",
        telegraf_plugin="inputs.execd",
        interval_s=None,
        rotation_max_archives=DEFAULT_ARCHIVE_COUNT,
        handles=("docker.container_events",),
        units="event",
        mandatory_rule=(
            "Обязателен для подтверждённого тега docker, включая пустой Engine "
            "с нулём контейнеров или перезапусков."
        ),
    ),
)

SOURCES_BY_NAME: Mapping[str, SourceSpec] = MappingProxyType({s.src: s for s in ALL_17_SOURCES})

if len(ALL_17_SOURCES) != 17 or len(SOURCES_BY_NAME) != 17:  # pragma: no cover
    raise RuntimeError("Ожидается ровно 17 уникальных канонических источников наблюдений.")


# ---------------------------------------------------------------------------
# Host observation profile inputs (from inspection / server passport)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WebSiteLogSpec:
    """One configured HTTP status log file for ``web_errors``."""

    site: str
    input_id: str
    path: str
    log_format: WebLogFormat = "nginx_access"

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.site, "Идентификатор сайта site")
        _validate_non_empty_str(self.input_id, "Идентификатор входа input_id")
        _validate_abs_linux_path(self.path, "Путь к журналу сайта")
        if self.log_format not in ("nginx_access", "apache_access", "error_with_status"):
            raise ValueError(f"Неподдерживаемый формат веб-журнала: {self.log_format!r}.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "site": self.site,
            "input_id": self.input_id,
            "path": self.path,
            "log_format": self.log_format,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> WebSiteLogSpec:
        return cls(
            site=str(data["site"]),
            input_id=str(data["input_id"]),
            path=str(data["path"]),
            log_format=data.get("log_format", "nginx_access"),
        )


@dataclass(frozen=True)
class WebProbeTargetSpec:
    """One configured HTTP(S) probe target for ``web_probe``."""

    site: str
    target: str
    url: str

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.site, "Идентификатор сайта site")
        _validate_non_empty_str(self.target, "Идентификатор цели target")
        _validate_non_empty_str(self.url, "URL цели пробы")
        if not (self.url.startswith("http://") or self.url.startswith("https://")) or "\x00" in self.url:
            raise ValueError(f"URL цели пробы должен начинаться с http:// или https:// без U+0000: {self.url!r}.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "site": self.site,
            "target": self.target,
            "url": self.url,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> WebProbeTargetSpec:
        return cls(
            site=str(data["site"]),
            target=str(data["target"]),
            url=str(data["url"]),
        )


@dataclass(frozen=True)
class HostObservationProfile:
    """Confirmed host environment & server-passport inputs driving ``ToolkitManifest`` generation."""

    tags: tuple[str, ...] = ("host",)
    has_block_devices: bool = True
    gpu_status: GpuProbeStatus = "absent"
    gpu_unreadable_reason: str | None = None
    watched_dirs: tuple[str, ...] = DEFAULT_WATCHED_DIRS
    has_scheduler: bool = True
    has_job_runs_source: bool = True
    backup_dirs: tuple[str, ...] = ()
    has_services_source: bool = True
    has_auth_source: bool = True
    has_log_errors_source: bool = True
    web_error_logs: tuple[WebSiteLogSpec, ...] = ()
    web_probe_targets: tuple[WebProbeTargetSpec, ...] = ()
    docker_socket: str = "/var/run/docker.sock"
    docker_available: bool = False

    def __post_init__(self) -> None:
        if self.gpu_status not in ("absent", "nvidia", "amd_rocm", "unreadable"):
            raise ValueError(f"Некорректный статус GPU: {self.gpu_status!r}.")
        for d in self.watched_dirs:
            _validate_abs_linux_path(d, "Каталог обхода watched_dirs")
        for d in self.backup_dirs:
            _validate_abs_linux_path(d, "Каталог бэкапов backup_dirs")
        if len(set(self.backup_dirs)) != len(self.backup_dirs):
            raise ValueError("Список backup_dirs содержит дублирующиеся пути.")
        _validate_abs_linux_path(self.docker_socket, "Путь к сокету Docker")

        seen_web_logs: set[tuple[str, str]] = set()
        seen_input_ids: set[str] = set()
        for log_spec in self.web_error_logs:
            pair = (log_spec.site, log_spec.input_id)
            if pair in seen_web_logs or log_spec.input_id in seen_input_ids:
                raise ValueError(
                    f"Дублирующийся идентификатор входа web_errors: site={log_spec.site!r}, "
                    f"input_id={log_spec.input_id!r}."
                )
            seen_web_logs.add(pair)
            seen_input_ids.add(log_spec.input_id)

        seen_targets: set[str] = set()
        for target_spec in self.web_probe_targets:
            if target_spec.target in seen_targets:
                raise ValueError(f"Дублирующийся идентификатор цели web_probe: {target_spec.target!r}.")
            seen_targets.add(target_spec.target)


# ---------------------------------------------------------------------------
# Versioned Toolkit Manifest
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceManifestEntry:
    """One mandatory input binding inside a versioned ``ToolkitManifest``."""

    profile: LocalTagFamily
    src: str
    kind: ObservationKind
    v: str
    mode: CollectionMode
    collector_type: CollectorType
    telegraf_plugin: str
    interval_s: int | None
    file_path: str
    rotation_interval: str
    rotation_max_size: str
    rotation_max_archives: int
    site: str | None = None
    target: str | None = None
    input_id: str | None = None
    source_path: str | None = None
    log_format: WebLogFormat | None = None
    probe_url: str | None = None
    readiness_blocked: bool = False
    blocked_reason: str | None = None

    def __post_init__(self) -> None:
        if self.src not in SOURCES_BY_NAME:
            raise ValueError(f"Неизвестный источник src={self.src!r}.")
        _validate_non_empty_str(self.v, "Версия тулкита v")
        _validate_abs_linux_path(self.file_path, "Путь к файлу наблюдений")
        if self.site is not None:
            _validate_non_empty_str(self.site, "site")
        if self.target is not None:
            _validate_non_empty_str(self.target, "target")
        if self.input_id is not None:
            _validate_non_empty_str(self.input_id, "input_id")
        if self.source_path is not None:
            _validate_abs_linux_path(self.source_path, "source_path")
        if self.readiness_blocked and not (self.blocked_reason and self.blocked_reason.strip()):
            raise ValueError(f"Для заблокированного входа {self.src!r} обязательна blocked_reason.")

    @property
    def entry_id(self) -> str:
        parts = [self.profile, self.src, self.kind, f"v={self.v}"]
        if self.site is not None:
            parts.append(f"site={self.site}")
        if self.target is not None:
            parts.append(f"target={self.target}")
        if self.input_id is not None:
            parts.append(f"input={self.input_id}")
        return ":".join(parts)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "entry_id": self.entry_id,
            "profile": self.profile,
            "src": self.src,
            "kind": self.kind,
            "v": self.v,
            "mode": self.mode,
            "collector_type": self.collector_type,
            "telegraf_plugin": self.telegraf_plugin,
            "interval_s": self.interval_s,
            "file_path": self.file_path,
            "rotation_interval": self.rotation_interval,
            "rotation_max_size": self.rotation_max_size,
            "rotation_max_archives": self.rotation_max_archives,
            "readiness_blocked": self.readiness_blocked,
        }
        if self.site is not None:
            payload["site"] = self.site
        if self.target is not None:
            payload["target"] = self.target
        if self.input_id is not None:
            payload["input_id"] = self.input_id
        if self.source_path is not None:
            payload["source_path"] = self.source_path
        if self.log_format is not None:
            payload["log_format"] = self.log_format
        if self.probe_url is not None:
            payload["probe_url"] = self.probe_url
        if self.blocked_reason is not None:
            payload["blocked_reason"] = self.blocked_reason
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SourceManifestEntry:
        return cls(
            profile=data["profile"],
            src=str(data["src"]),
            kind=data["kind"],
            v=str(data["v"]),
            mode=data["mode"],
            collector_type=data["collector_type"],
            telegraf_plugin=str(data["telegraf_plugin"]),
            interval_s=int(data["interval_s"]) if data.get("interval_s") is not None else None,
            file_path=str(data["file_path"]),
            rotation_interval=str(data["rotation_interval"]),
            rotation_max_size=str(data["rotation_max_size"]),
            rotation_max_archives=int(data["rotation_max_archives"]),
            site=str(data["site"]) if data.get("site") is not None else None,
            target=str(data["target"]) if data.get("target") is not None else None,
            input_id=str(data["input_id"]) if data.get("input_id") is not None else None,
            source_path=str(data["source_path"]) if data.get("source_path") is not None else None,
            log_format=data.get("log_format"),
            probe_url=str(data["probe_url"]) if data.get("probe_url") is not None else None,
            readiness_blocked=bool(data.get("readiness_blocked", False)),
            blocked_reason=str(data["blocked_reason"]) if data.get("blocked_reason") is not None else None,
        )


@dataclass(frozen=True)
class ExcludedSource:
    """Explicit exclusion record for a non-applicable source in a manifest."""

    src: str
    profile: LocalTagFamily
    reason: str

    def __post_init__(self) -> None:
        if self.src not in SOURCES_BY_NAME:
            raise ValueError(f"Неизвестный исключённый источник src={self.src!r}.")
        _validate_non_empty_str(self.reason, f"Причина исключения {self.src!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "src": self.src,
            "profile": self.profile,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ExcludedSource:
        return cls(
            src=str(data["src"]),
            profile=data["profile"],
            reason=str(data["reason"]),
        )


@dataclass(frozen=True)
class ToolkitManifest:
    """Versioned declarative toolkit installation & observation manifest (v1)."""

    manifest_version: str
    toolkit_version: str
    telegraf_version: str
    install_timeout_s: float
    rollback_timeout_s: float
    uninstall_timeout_s: float
    tags: tuple[LocalTagFamily, ...]
    ignored_unsupported_tags: tuple[str, ...]
    log_dir: str
    collectors_dir: str
    cursor_dir: str
    telegraf_config_path: str
    manifest_path: str
    entries: tuple[SourceManifestEntry, ...]
    excluded: tuple[ExcludedSource, ...]
    watched_dirs: tuple[str, ...]
    backup_dirs: tuple[str, ...]
    web_error_logs: tuple[WebSiteLogSpec, ...]
    web_probe_targets: tuple[WebProbeTargetSpec, ...]
    docker_socket: str
    owned_paths: tuple[str, ...]
    collector_scripts: tuple[str, ...]
    systemd_unit: str
    packages: tuple[str, ...]
    permissions: Mapping[str, Any]
    uninstall_steps: tuple[str, ...]

    def __post_init__(self) -> None:
        if "host" not in self.tags:
            raise ValueError("Профиль host обязателен в каждом манифесте тулкита.")
        active_srcs = {entry.src for entry in self.entries}
        excluded_srcs = {item.src for item in self.excluded}
        if not active_srcs.isdisjoint(excluded_srcs):
            overlap = sorted(active_srcs & excluded_srcs)
            raise ValueError(f"Источники не могут одновременно входить в entries и excluded: {overlap}.")
        all_known = set(SOURCES_BY_NAME)
        if (active_srcs | excluded_srcs) != all_known:
            missing = sorted(all_known - (active_srcs | excluded_srcs))
            raise ValueError(f"Манифест обязан классифицировать все 17 источников; пропущены: {missing}.")
        entry_ids = [e.entry_id for e in self.entries]
        if len(entry_ids) != len(set(entry_ids)):
            raise ValueError("В манифесте обнаружены дублирующиеся обязательные входы.")
        # Freeze permissions mapping defensively
        object.__setattr__(self, "permissions", MappingProxyType(dict(self.permissions)))

    @property
    def active_sources(self) -> tuple[str, ...]:
        seen: list[str] = []
        for entry in self.entries:
            if entry.src not in seen:
                seen.append(entry.src)
        return tuple(seen)

    @property
    def excluded_by_src(self) -> Mapping[str, ExcludedSource]:
        return MappingProxyType({item.src: item for item in self.excluded})

    @property
    def blocked_entries(self) -> tuple[SourceManifestEntry, ...]:
        return tuple(e for e in self.entries if e.readiness_blocked)

    @property
    def has_readiness_blockers(self) -> bool:
        return any(e.readiness_blocked for e in self.entries)

    @property
    def enabled_journal_streams(self) -> tuple[str, ...]:
        active = set(self.active_sources)
        return tuple(src for src in JOURNAL_EXEC_SOURCES if src in active)

    def entries_for_src(self, src: str) -> tuple[SourceManifestEntry, ...]:
        return tuple(e for e in self.entries if e.src == src)

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_version": self.manifest_version,
            "toolkit_version": self.toolkit_version,
            "telegraf_version": self.telegraf_version,
            "install_timeout_s": self.install_timeout_s,
            "rollback_timeout_s": self.rollback_timeout_s,
            "uninstall_timeout_s": self.uninstall_timeout_s,
            "tags": list(self.tags),
            "ignored_unsupported_tags": list(self.ignored_unsupported_tags),
            "log_dir": self.log_dir,
            "collectors_dir": self.collectors_dir,
            "cursor_dir": self.cursor_dir,
            "telegraf_config_path": self.telegraf_config_path,
            "manifest_path": self.manifest_path,
            "entries": [entry.to_dict() for entry in self.entries],
            "excluded": [item.to_dict() for item in self.excluded],
            "watched_dirs": list(self.watched_dirs),
            "backup_dirs": list(self.backup_dirs),
            "web_error_logs": [log.to_dict() for log in self.web_error_logs],
            "web_probe_targets": [target.to_dict() for target in self.web_probe_targets],
            "docker_socket": self.docker_socket,
            "owned_paths": list(self.owned_paths),
            "collector_scripts": list(self.collector_scripts),
            "systemd_unit": self.systemd_unit,
            "packages": list(self.packages),
            "permissions": dict(self.permissions),
            "uninstall_steps": list(self.uninstall_steps),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ToolkitManifest:
        return cls(
            manifest_version=str(data["manifest_version"]),
            toolkit_version=str(data.get("toolkit_version", TOOLKIT_VERSION)),
            telegraf_version=str(data["telegraf_version"]),
            install_timeout_s=float(data["install_timeout_s"]),
            rollback_timeout_s=float(data["rollback_timeout_s"]),
            uninstall_timeout_s=float(data["uninstall_timeout_s"]),
            tags=tuple(data["tags"]),
            ignored_unsupported_tags=tuple(str(t) for t in data.get("ignored_unsupported_tags", ())),
            log_dir=str(data["log_dir"]),
            collectors_dir=str(data["collectors_dir"]),
            cursor_dir=str(data["cursor_dir"]),
            telegraf_config_path=str(data["telegraf_config_path"]),
            manifest_path=str(data["manifest_path"]),
            entries=tuple(SourceManifestEntry.from_dict(item) for item in data["entries"]),
            excluded=tuple(ExcludedSource.from_dict(item) for item in data["excluded"]),
            watched_dirs=tuple(str(p) for p in data.get("watched_dirs", ())),
            backup_dirs=tuple(str(p) for p in data.get("backup_dirs", ())),
            web_error_logs=tuple(WebSiteLogSpec.from_dict(item) for item in data.get("web_error_logs", ())),
            web_probe_targets=tuple(
                WebProbeTargetSpec.from_dict(item) for item in data.get("web_probe_targets", ())
            ),
            docker_socket=str(data.get("docker_socket", "/var/run/docker.sock")),
            owned_paths=tuple(str(p) for p in data["owned_paths"]),
            collector_scripts=tuple(str(p) for p in data["collector_scripts"]),
            systemd_unit=str(data["systemd_unit"]),
            packages=tuple(str(p) for p in data["packages"]),
            permissions=dict(data["permissions"]),
            uninstall_steps=tuple(str(s) for s in data["uninstall_steps"]),
        )

    @classmethod
    def from_json(cls, raw_json: str) -> ToolkitManifest:
        parsed = json.loads(raw_json)
        if not isinstance(parsed, dict):
            raise TypeError("JSON манифеста должен представлять объект.")
        return cls.from_dict(parsed)


def _make_entry(
    spec: SourceSpec,
    *,
    log_dir: str,
    telegraf_plugin: str | None = None,
    site: str | None = None,
    target: str | None = None,
    input_id: str | None = None,
    source_path: str | None = None,
    log_format: WebLogFormat | None = None,
    probe_url: str | None = None,
    readiness_blocked: bool = False,
    blocked_reason: str | None = None,
) -> SourceManifestEntry:
    base_log_dir = log_dir.rstrip("/") or "/"
    return SourceManifestEntry(
        profile=spec.profile,
        src=spec.src,
        kind=spec.kind,
        v=TOOLKIT_VERSION,
        mode=spec.mode,
        collector_type=spec.collector_type,
        telegraf_plugin=telegraf_plugin or spec.telegraf_plugin,
        interval_s=spec.interval_s,
        file_path=f"{base_log_dir}/{spec.src}.jsonl",
        rotation_interval=ROTATION_INTERVAL,
        rotation_max_size=ROTATION_MAX_SIZE,
        rotation_max_archives=spec.rotation_max_archives,
        site=site,
        target=target,
        input_id=input_id,
        source_path=source_path,
        log_format=log_format,
        probe_url=probe_url,
        readiness_blocked=readiness_blocked,
        blocked_reason=blocked_reason,
    )


def build_toolkit_manifest(
    profile: HostObservationProfile,
    *,
    log_dir: str = DEFAULT_LOG_DIR,
    collectors_dir: str = DEFAULT_COLLECTORS_DIR,
    cursor_dir: str = DEFAULT_CURSOR_DIR,
    telegraf_config_path: str = DEFAULT_TELEGRAF_DROPIN_PATH,
    manifest_path: str = DEFAULT_MANIFEST_PATH,
) -> ToolkitManifest:
    """Build a versioned ``ToolkitManifest`` covering every applicable source of all 17 ``src``."""
    _validate_abs_linux_path(log_dir, "log_dir")
    _validate_abs_linux_path(collectors_dir, "collectors_dir")
    _validate_abs_linux_path(cursor_dir, "cursor_dir")
    _validate_abs_linux_path(telegraf_config_path, "telegraf_config_path")
    _validate_abs_linux_path(manifest_path, "manifest_path")

    normalized_set = normalize_tags(profile.tags)
    ordered_tags: tuple[LocalTagFamily, ...] = tuple(t for t in _TAG_ORDER if t in normalized_set)
    ignored_unsupported = tuple(
        dict.fromkeys(tag for tag in profile.tags if tag not in _SUPPORTED_RAW_TAGS)
    )

    entries: list[SourceManifestEntry] = []
    excluded: list[ExcludedSource] = []

    # --- host (13 sources) ---
    entries.append(_make_entry(SOURCES_BY_NAME["cpu"], log_dir=log_dir))
    entries.append(_make_entry(SOURCES_BY_NAME["mem"], log_dir=log_dir))

    if profile.has_block_devices:
        entries.append(_make_entry(SOURCES_BY_NAME["diskio"], log_dir=log_dir))
    else:
        excluded.append(
            ExcludedSource(
                src="diskio",
                profile="host",
                reason="Подтверждённое отсутствие видимых блочных устройств на хосте.",
            )
        )

    # H-P4-T02: exclude ONLY on confirmed GPU absence; unreadable detected GPU remains mandatory & blocked!
    if profile.gpu_status == "absent":
        excluded.append(
            ExcludedSource(
                src="gpu",
                profile="host",
                reason="Подтверждённое отсутствие GPU на хосте.",
            )
        )
    elif profile.gpu_status == "nvidia":
        entries.append(
            _make_entry(
                SOURCES_BY_NAME["gpu"],
                log_dir=log_dir,
                telegraf_plugin="inputs.nvidia_smi",
            )
        )
    elif profile.gpu_status == "amd_rocm":
        entries.append(
            _make_entry(
                SOURCES_BY_NAME["gpu"],
                log_dir=log_dir,
                telegraf_plugin="inputs.amd_rocm_smi",
            )
        )
    else:  # "unreadable"
        reason = (
            profile.gpu_unreadable_reason
            or "Обнаружен GPU, но чтение поддерживаемых счётчиков устройства недоступно; готовность заблокирована."
        )
        entries.append(
            _make_entry(
                SOURCES_BY_NAME["gpu"],
                log_dir=log_dir,
                readiness_blocked=True,
                blocked_reason=reason,
            )
        )

    entries.append(_make_entry(SOURCES_BY_NAME["process"], log_dir=log_dir))
    entries.append(_make_entry(SOURCES_BY_NAME["volumes"], log_dir=log_dir))

    if profile.watched_dirs:
        entries.append(_make_entry(SOURCES_BY_NAME["dirs"], log_dir=log_dir))
    else:
        excluded.append(
            ExcludedSource(
                src="dirs",
                profile="host",
                reason="В профиле осмотра не заданы каталоги обхода для измерения размеров.",
            )
        )

    if profile.has_scheduler:
        entries.append(_make_entry(SOURCES_BY_NAME["jobs"], log_dir=log_dir))
    else:
        excluded.append(
            ExcludedSource(
                src="jobs",
                profile="host",
                reason="Подтверждённое отсутствие планировщика cron и системных таймеров на хосте.",
            )
        )

    if profile.has_job_runs_source:
        entries.append(_make_entry(SOURCES_BY_NAME["job_runs"], log_dir=log_dir))
    else:
        excluded.append(
            ExcludedSource(
                src="job_runs",
                profile="host",
                reason="Подтверждённое отсутствие существующего источника фактических запусков планировщика.",
            )
        )

    if profile.backup_dirs:
        for bdir in profile.backup_dirs:
            entries.append(
                _make_entry(
                    SOURCES_BY_NAME["backup_files"],
                    log_dir=log_dir,
                    target=bdir,
                    source_path=bdir,
                )
            )
    else:
        excluded.append(
            ExcludedSource(
                src="backup_files",
                profile="host",
                reason="В паспорте сервера не заданы каталоги резервных копий.",
            )
        )

    if profile.has_services_source:
        entries.append(_make_entry(SOURCES_BY_NAME["services"], log_dir=log_dir))
    else:
        excluded.append(
            ExcludedSource(
                src="services",
                profile="host",
                reason="Подтверждённое отсутствие источника переходов системных служб.",
            )
        )

    if profile.has_auth_source:
        entries.append(_make_entry(SOURCES_BY_NAME["auth"], log_dir=log_dir))
    else:
        excluded.append(
            ExcludedSource(
                src="auth",
                profile="host",
                reason="Подтверждённое отсутствие источника событий аутентификации.",
            )
        )

    if profile.has_log_errors_source:
        entries.append(_make_entry(SOURCES_BY_NAME["log_errors"], log_dir=log_dir))
    else:
        excluded.append(
            ExcludedSource(
                src="log_errors",
                profile="host",
                reason="Подтверждённое отсутствие системного журнала с исходными приоритетами.",
            )
        )

    # --- web (2 sources) ---
    if "web" not in normalized_set:
        excluded.append(
            ExcludedSource(
                src="web_errors",
                profile="web",
                reason="Тег web не включён в подтверждённую карточку сервера.",
            )
        )
        excluded.append(
            ExcludedSource(
                src="web_probe",
                profile="web",
                reason="Тег web не включён в подтверждённую карточку сервера.",
            )
        )
    else:
        if profile.web_error_logs:
            for log_spec in profile.web_error_logs:
                entries.append(
                    _make_entry(
                        SOURCES_BY_NAME["web_errors"],
                        log_dir=log_dir,
                        site=log_spec.site,
                        input_id=log_spec.input_id,
                        source_path=log_spec.path,
                        log_format=log_spec.log_format,
                    )
                )
        else:
            excluded.append(
                ExcludedSource(
                    src="web_errors",
                    profile="web",
                    reason="Для подтверждённого тега web не настроены источники журналов HTTP-статусов.",
                )
            )

        if profile.web_probe_targets:
            for target_spec in profile.web_probe_targets:
                entries.append(
                    _make_entry(
                        SOURCES_BY_NAME["web_probe"],
                        log_dir=log_dir,
                        site=target_spec.site,
                        target=target_spec.target,
                        probe_url=target_spec.url,
                    )
                )
        else:
            excluded.append(
                ExcludedSource(
                    src="web_probe",
                    profile="web",
                    reason="Для подтверждённого тега web не настроены HTTP(S)-цели проверок.",
                )
            )

    # --- docker (2 sources) ---
    if "docker" not in normalized_set:
        excluded.append(
            ExcludedSource(
                src="container_resources",
                profile="docker",
                reason="Тег docker не включён в подтверждённую карточку сервера.",
            )
        )
        excluded.append(
            ExcludedSource(
                src="container_events",
                profile="docker",
                reason="Тег docker не включён в подтверждённую карточку сервера.",
            )
        )
    else:
        docker_blocked = not profile.docker_available
        docker_reason = (
            f"Подтверждён тег docker, но локальный Docker Engine недоступен по сокету {profile.docker_socket}."
            if docker_blocked
            else None
        )
        entries.append(
            _make_entry(
                SOURCES_BY_NAME["container_resources"],
                log_dir=log_dir,
                source_path=profile.docker_socket,
                readiness_blocked=docker_blocked,
                blocked_reason=docker_reason,
            )
        )
        entries.append(
            _make_entry(
                SOURCES_BY_NAME["container_events"],
                log_dir=log_dir,
                source_path=profile.docker_socket,
                readiness_blocked=docker_blocked,
                blocked_reason=docker_reason,
            )
        )

    active_srcs = {e.src for e in entries}
    base_collectors = collectors_dir.rstrip("/") or "/"
    collector_scripts: list[str] = []
    if "dirs" in active_srcs:
        collector_scripts.append(f"{base_collectors}/{_COLLECTOR_SCRIPT_NAMES['dirs']}")
    if "jobs" in active_srcs:
        collector_scripts.append(f"{base_collectors}/{_COLLECTOR_SCRIPT_NAMES['jobs']}")
    if "backup_files" in active_srcs:
        collector_scripts.append(f"{base_collectors}/{_COLLECTOR_SCRIPT_NAMES['backup_files']}")
    if any(src in active_srcs for src in JOURNAL_EXEC_SOURCES):
        collector_scripts.append(f"{base_collectors}/{_COLLECTOR_SCRIPT_NAMES['journal']}")
    if "web_errors" in active_srcs:
        collector_scripts.append(f"{base_collectors}/{_COLLECTOR_SCRIPT_NAMES['web_errors']}")
    if "container_events" in active_srcs:
        collector_scripts.append(f"{base_collectors}/{_COLLECTOR_SCRIPT_NAMES['container_events']}")

    base_log_dir = log_dir.rstrip("/") or "/"
    owned_paths: list[str] = [
        manifest_path,
        telegraf_config_path,
        base_log_dir,
        cursor_dir,
        *collector_scripts,
        *(f"{base_log_dir}/{src}.jsonl" for src in dict.fromkeys(e.src for e in entries)),
    ]

    telegraf_groups = ["systemd-journal"]
    if "web" in normalized_set:
        telegraf_groups.append("adm")
    if "docker" in normalized_set:
        telegraf_groups.append("docker")

    permissions: dict[str, Any] = {
        "ssh_reader_access": f"Чтение активных и ротированных файлов в {base_log_dir} без прав записи.",
        "telegraf_service_user": "telegraf",
        "telegraf_groups": telegraf_groups,
        "telegraf_write_paths": [base_log_dir, cursor_dir],
        "foreign_configs_untouched": ["/etc/nginx", "/etc/apache2", "/etc/crontab", "/etc/ssh", "/etc/docker"],
    }

    uninstall_steps: tuple[str, ...] = (
        f"Остановить и отключить службу {DEFAULT_SYSTEMD_UNIT} (при принадлежности тулкиту).",
        f"Сбросить статус отказа строго для {DEFAULT_SYSTEMD_UNIT} (`systemctl reset-failed {DEFAULT_SYSTEMD_UNIT}`).",
        f"Удалить собственный конфиг Telegraf {telegraf_config_path} и манифест {manifest_path}.",
        f"Удалить собственные скрипты сборщиков в {base_collectors} и курсоры в {cursor_dir}.",
        f"Удалить активные и ротированные JSONL-файлы в {base_log_dir}.",
        f"Удалить пакет telegraf={PINNED_TELEGRAF_VERSION} и источник APT InfluxData, только если они были установлены тулкитом.",
        "Не затрагивать чужие службы, конфиги nginx/apache/cron/SSH/Docker и пользовательские данные.",
    )

    return ToolkitManifest(
        manifest_version=MANIFEST_SCHEMA_VERSION,
        toolkit_version=TOOLKIT_VERSION,
        telegraf_version=PINNED_TELEGRAF_VERSION,
        install_timeout_s=TOOLKIT_INSTALL_TIMEOUT_S,
        rollback_timeout_s=TOOLKIT_ROLLBACK_TIMEOUT_S,
        uninstall_timeout_s=TOOLKIT_UNINSTALL_TIMEOUT_S,
        tags=ordered_tags,
        ignored_unsupported_tags=ignored_unsupported,
        log_dir=base_log_dir,
        collectors_dir=base_collectors,
        cursor_dir=cursor_dir.rstrip("/") or "/",
        telegraf_config_path=telegraf_config_path,
        manifest_path=manifest_path,
        entries=tuple(entries),
        excluded=tuple(excluded),
        watched_dirs=profile.watched_dirs,
        backup_dirs=profile.backup_dirs,
        web_error_logs=profile.web_error_logs if "web" in normalized_set else (),
        web_probe_targets=profile.web_probe_targets if "web" in normalized_set else (),
        docker_socket=profile.docker_socket,
        owned_paths=tuple(dict.fromkeys(owned_paths)),
        collector_scripts=tuple(collector_scripts),
        systemd_unit=DEFAULT_SYSTEMD_UNIT,
        packages=(f"telegraf={PINNED_TELEGRAF_VERSION}",),
        permissions=permissions,
        uninstall_steps=uninstall_steps,
    )


# ---------------------------------------------------------------------------
# Telegraf 1.40.x TOML generator
# ---------------------------------------------------------------------------


def render_telegraf_config(
    manifest: ToolkitManifest,
    *,
    agent_interval: str = "5m",
    flush_interval: str = "10s",
    fast_startup: bool = False,
    include_agent_section: bool = True,
    rotation_interval: str | None = None,
    rotation_max_size: str | None = None,
) -> str:
    """Render syntactically valid Telegraf 1.40.x TOML for every applicable source in ``manifest``.

    Writes strictly to Stackhand-owned JSONL outputs (never modifies nginx, cron, SSH, or Docker
    configs). Uses direct script paths in ``inputs.exec`` (avoiding Telegraf 1.40 DeprecationWarning).
    """
    eff_agent_interval = "5s" if (fast_startup and agent_interval == "5m") else agent_interval
    eff_flush_interval = "2s" if (fast_startup and flush_interval == "10s") else flush_interval
    v = manifest.toolkit_version
    cdir = manifest.collectors_dir

    def _input_interval_line(entry_interval_s: int | None) -> str:
        if entry_interval_s is None:
            return ""
        dur = eff_agent_interval if fast_startup else _format_telegraf_duration(entry_interval_s)
        return f"  interval = {_toml_str(dur)}\n"

    blocks: list[str] = [
        (
            f"# Managed by Stackhand toolkit v{v} "
            f"(manifest={manifest.manifest_version}, telegraf={manifest.telegraf_version}, "
            f"tags={','.join(manifest.tags)})"
        )
    ]

    if include_agent_section:
        blocks.append(
            f"""[agent]
  interval = {_toml_str(eff_agent_interval)}
  round_interval = false
  metric_batch_size = 1000
  metric_buffer_limit = 10000
  collection_jitter = "0s"
  flush_interval = {_toml_str(eff_flush_interval)}
  flush_jitter = "0s"
  precision = "1s"
  omit_hostname = false
"""
        )

    active_srcs = set(manifest.active_sources)

    if "cpu" in active_srcs:
        entry = manifest.entries_for_src("cpu")[0]
        blocks.append(
            f"""[[inputs.cpu]]
{_input_interval_line(entry.interval_s)}  percpu = false
  totalcpu = true
  collect_cpu_time = false
  report_active = true
  [inputs.cpu.tags]
    kind = "metric"
    src = "cpu"
    v = {_toml_str(v)}
"""
        )

    if "mem" in active_srcs:
        entry = manifest.entries_for_src("mem")[0]
        mem_fields_toml = ", ".join(_toml_str(f) for f in MEM_CANONICAL_FIELDS)
        blocks.append(
            f"""[[inputs.mem]]
{_input_interval_line(entry.interval_s)}  fieldinclude = [{mem_fields_toml}]
  [inputs.mem.tags]
    kind = "metric"
    src = "mem"
    v = {_toml_str(v)}
"""
        )

    if "diskio" in active_srcs:
        entry = manifest.entries_for_src("diskio")[0]
        diskio_fields_toml = ", ".join(_toml_str(f) for f in DISKIO_CANONICAL_FIELDS)
        blocks.append(
            f"""[[inputs.diskio]]
{_input_interval_line(entry.interval_s)}  skip_serial_number = true
  fieldinclude = [{diskio_fields_toml}]
  [inputs.diskio.tags]
    kind = "metric"
    src = "diskio"
    v = {_toml_str(v)}
"""
        )

    if "gpu" in active_srcs:
        gpu_entry = manifest.entries_for_src("gpu")[0]
        if gpu_entry.readiness_blocked:
            blocks.append(
                f"# BLOCKED mandatory input: gpu ({gpu_entry.blocked_reason})\n"
            )
        elif gpu_entry.telegraf_plugin == "inputs.nvidia_smi":
            blocks.append(
                f"""[[inputs.nvidia_smi]]
{_input_interval_line(gpu_entry.interval_s)}  timeout = "5s"
  [inputs.nvidia_smi.tags]
    kind = "metric"
    src = "gpu"
    v = {_toml_str(v)}
"""
            )
        elif gpu_entry.telegraf_plugin == "inputs.amd_rocm_smi":
            blocks.append(
                f"""[[inputs.amd_rocm_smi]]
{_input_interval_line(gpu_entry.interval_s)}  timeout = "5s"
  [inputs.amd_rocm_smi.tags]
    kind = "metric"
    src = "gpu"
    v = {_toml_str(v)}
"""
            )

    if "process" in active_srcs:
        entry = manifest.entries_for_src("process")[0]
        fields_toml = ", ".join(_toml_str(f) for f in PROCSTAT_RANKING_FIELDS)
        blocks.append(
            f"""[[inputs.procstat]]
{_input_interval_line(entry.interval_s)}  pid_finder = "native"
  pattern = "."
  fieldinclude = [{fields_toml}]
  tagexclude = ["pattern"]
  [inputs.procstat.tags]
    kind = "metric"
    src = "process"
    v = {_toml_str(v)}
"""
        )

    if "volumes" in active_srcs:
        entry = manifest.entries_for_src("volumes")[0]
        blocks.append(
            f"""[[inputs.disk]]
{_input_interval_line(entry.interval_s)}  ignore_fs = ["tmpfs", "devtmpfs", "devfs", "iso9660", "overlay", "aufs", "squashfs"]
  [inputs.disk.tags]
    kind = "metric"
    src = "volumes"
    v = {_toml_str(v)}
"""
        )

    if "dirs" in active_srcs:
        entry = manifest.entries_for_src("dirs")[0]
        script = f"{cdir}/{_COLLECTOR_SCRIPT_NAMES['dirs']}"
        blocks.append(
            f"""[[inputs.exec]]
{_input_interval_line(entry.interval_s)}  commands = [[{_toml_str(script)}]]
  timeout = "30s"
  data_format = "influx"
"""
        )

    if "jobs" in active_srcs:
        entry = manifest.entries_for_src("jobs")[0]
        script = f"{cdir}/{_COLLECTOR_SCRIPT_NAMES['jobs']}"
        blocks.append(
            f"""[[inputs.exec]]
{_input_interval_line(entry.interval_s)}  commands = [[{_toml_str(script)}]]
  timeout = "15s"
  data_format = "influx"
"""
        )

    if "backup_files" in active_srcs:
        entry = manifest.entries_for_src("backup_files")[0]
        script = f"{cdir}/{_COLLECTOR_SCRIPT_NAMES['backup_files']}"
        blocks.append(
            f"""[[inputs.exec]]
{_input_interval_line(entry.interval_s)}  commands = [[{_toml_str(script)}]]
  timeout = "15s"
  data_format = "influx"
"""
        )

    if manifest.enabled_journal_streams:
        script = f"{cdir}/{_COLLECTOR_SCRIPT_NAMES['journal']}"
        blocks.append(
            f"""[[inputs.execd]]
  command = ["/usr/bin/python3", "-u", {_toml_str(script)}]
  signal = "none"
  restart_delay = "5s"
  data_format = "influx"
"""
        )

    if "web_probe" in active_srcs:
        for probe_entry in manifest.entries_for_src("web_probe"):
            assert probe_entry.probe_url is not None
            assert probe_entry.site is not None
            assert probe_entry.target is not None
            blocks.append(
                f"""[[inputs.http_response]]
{_input_interval_line(probe_entry.interval_s)}  urls = [{_toml_str(probe_entry.probe_url)}]
  method = "GET"
  response_timeout = "5s"
  [inputs.http_response.tags]
    kind = "metric"
    src = "web_probe"
    v = {_toml_str(v)}
    site = {_toml_str(probe_entry.site)}
    target = {_toml_str(probe_entry.target)}
"""
            )

    if "web_errors" in active_srcs:
        script = f"{cdir}/{_COLLECTOR_SCRIPT_NAMES['web_errors']}"
        blocks.append(
            f"""[[inputs.execd]]
  command = ["/usr/bin/python3", "-u", {_toml_str(script)}]
  signal = "none"
  restart_delay = "5s"
  data_format = "influx"
"""
        )

    if "container_resources" in active_srcs:
        docker_entry = manifest.entries_for_src("container_resources")[0]
        if docker_entry.readiness_blocked:
            blocks.append(
                f"# BLOCKED mandatory input: container_resources ({docker_entry.blocked_reason})\n"
            )
        else:
            endpoint = f"unix://{manifest.docker_socket}"
            blocks.append(
                f"""[[inputs.docker]]
{_input_interval_line(docker_entry.interval_s)}  endpoint = {_toml_str(endpoint)}
  gather_services = false
  perdevice_include = ["cpu", "blkio", "network"]
  total_include = ["cpu", "blkio", "network"]
  timeout = "5s"
  [inputs.docker.tags]
    kind = "metric"
    src = "container_resources"
    v = {_toml_str(v)}
"""
            )

    if "container_events" in active_srcs:
        ev_entry = manifest.entries_for_src("container_events")[0]
        if ev_entry.readiness_blocked:
            blocks.append(
                f"# BLOCKED mandatory input: container_events ({ev_entry.blocked_reason})\n"
            )
        else:
            script = f"{cdir}/{_COLLECTOR_SCRIPT_NAMES['container_events']}"
            blocks.append(
                f"""[[inputs.execd]]
  command = ["/usr/bin/python3", "-u", {_toml_str(script)}]
  signal = "none"
  restart_delay = "5s"
  data_format = "influx"
"""
            )

    # One dedicated [[outputs.file]] per active logical src with tagpass & rotation
    for src in manifest.active_sources:
        first_entry = manifest.entries_for_src(src)[0]
        rot_int = rotation_interval or first_entry.rotation_interval
        rot_size = rotation_max_size or first_entry.rotation_max_size
        blocks.append(
            f"""[[outputs.file]]
  files = [{_toml_str(first_entry.file_path)}]
  data_format = "json"
  use_batch_format = false
  json_timestamp_units = "1s"
  rotation_interval = {_toml_str(rot_int)}
  rotation_max_size = {_toml_str(rot_size)}
  rotation_max_archives = {first_entry.rotation_max_archives}
  [outputs.file.tagpass]
    src = [{_toml_str(src)}]
"""
        )

    return "\n".join(blocks)


def toolkit_owned_file_inventory(manifest: ToolkitManifest | None = None) -> tuple[str, ...]:
    """Return canonical sorted paths owned by the Stackhand toolkit for Group E cleanup auditing.

    Guaranteed to exclude all ``PROTECTED_PATHS`` (E07/H05 stand stubs and sudoers).
    """
    paths: set[str] = {
        INFLUXDATA_KEYRING_PATH,
        INFLUXDATA_APT_LIST_PATH,
        TOOLKIT_CONFIG_DIR,
        TOOLKIT_MANIFEST_PATH,
        TOOLKIT_STATE_DIR,
        TOOLKIT_INSTANCE_STATE_PATH,
        TOOLKIT_CURSOR_DIR,
        TOOLKIT_COLLECTORS_DIR,
        TOOLKIT_LOG_DIR,
        TOOLKIT_TELEGRAF_MAIN_CONF_PATH,
        TOOLKIT_TELEGRAF_DROPIN_PATH,
    }
    for script_name in _COLLECTOR_SCRIPT_NAMES.values():
        paths.add(f"{TOOLKIT_COLLECTORS_DIR}/{script_name}")

    sources = (
        manifest.active_sources
        if manifest is not None
        else tuple(spec.src for spec in ALL_17_SOURCES)
    )
    log_dir = manifest.log_dir if manifest is not None else TOOLKIT_LOG_DIR
    for src in sources:
        paths.add(f"{log_dir}/{src}.jsonl")

    paths.difference_update(PROTECTED_PATHS)
    return tuple(sorted(paths))


__all__ = [
    "ALL_17_SOURCES",
    "DEFAULT_ARCHIVE_COUNT",
    "DEFAULT_COLLECTORS_DIR",
    "DEFAULT_CONFIG_DIR",
    "DEFAULT_CURSOR_DIR",
    "DEFAULT_LOG_DIR",
    "DEFAULT_MANIFEST_PATH",
    "DEFAULT_STATE_DIR",
    "DEFAULT_SYSTEMD_UNIT",
    "DEFAULT_TELEGRAF_DROPIN_PATH",
    "DEFAULT_TELEGRAF_MAIN_CONF_PATH",
    "DEFAULT_WATCHED_DIRS",
    "DISKIO_CANONICAL_FIELDS",
    "JOURNAL_EXEC_SOURCES",
    "MANIFEST_SCHEMA_VERSION",
    "MEM_CANONICAL_FIELDS",
    "PINNED_TELEGRAF_VERSION",
    "PROCSTAT_RANKING_FIELDS",
    "ROTATION_INTERVAL",
    "ROTATION_INTERVAL_SECONDS",
    "ROTATION_MAX_SIZE",
    "ROTATION_MAX_SIZE_BYTES",
    "SHORT_ARCHIVE_COUNT",
    "SHORT_ARCHIVE_SOURCES",
    "SOURCES_BY_NAME",
    "TOOLKIT_INSTALL_TIMEOUT_S",
    "TOOLKIT_ROLLBACK_TIMEOUT_S",
    "TOOLKIT_UNINSTALL_TIMEOUT_S",
    "TOOLKIT_VERSION",
    "VOLUME_TARGET_MAX_MB_MONTH",
    "VOLUME_TARGET_MIN_MB_MONTH",
    "CollectionMode",
    "CollectorType",
    "ExcludedSource",
    "GpuProbeStatus",
    "HostObservationProfile",
    "ObservationKind",
    "SourceManifestEntry",
    "SourceSpec",
    "ToolkitManifest",
    "WebLogFormat",
    "WebProbeTargetSpec",
    "WebSiteLogSpec",
    "build_toolkit_manifest",
    "extract_backup_dirs_from_passport",
    "is_archive_filename_for_src",
    "render_telegraf_config",
    "rotation_archives_for_source",
    "toolkit_owned_file_inventory",
]

"""S01. Programmatically verified 36-handle coverage matrix synced 1-to-1 with H catalog."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from stackhand.handles.catalog import HANDLES_BY_NAME, Handle
from stackhand.handles.profiles import ALL_17_SOURCES
from stackhand.sandbox.models import (
    HandleKindShort,
    HandleMatrixEntry,
    HandleMutability,
    HandlesMatrixResponse,
    HandleUiSection,
)


@dataclass(frozen=True)
class _HandleMatrixSpec:
    ui_section: HandleUiSection
    mutability: HandleMutability
    control_paths: tuple[str, ...]
    summary_ru: str
    read_only_sections: tuple[str, ...] = ()
    read_only_reason: str | None = None


_HANDLE_SPECS: Mapping[str, _HandleMatrixSpec] = {
    # ------------------------------------------------------------------
    # Type A · host (10)
    # ------------------------------------------------------------------
    "host.load_peaks": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.host.cpu_baseline_pct",
            "history_state.host.cpu_peaks",
            "history_state.host.mem_baseline_pct",
            "history_state.host.mem_peaks",
            "history_state.host.diskio_baseline_pct",
            "history_state.host.diskio_peaks",
            "history_state.host.gpu_present",
            "history_state.host.process_top",
        ),
        summary_ru="Исторические пики нагрузки CPU, RAM, disk_io и активные процессы в пиках.",
    ),
    "host.load_profile": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.host.window_days",
            "history_state.host.cpu_baseline_pct",
            "history_state.host.cpu_peaks",
            "history_state.host.mem_baseline_pct",
            "history_state.host.mem_peaks",
            "history_state.host.diskio_baseline_pct",
            "history_state.host.diskio_peaks",
            "history_state.host.gpu_present",
            "history_state.host.gpu_baseline_pct",
        ),
        summary_ru="Профиль нагрузки ресурсов по часам суток и дням (7 сут. / 24 ч).",
    ),
    "host.volumes_usage": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.host.volumes",
        ),
        summary_ru="История заполнения томов (14 сут., постоянная ёмкость, скорость роста и прогноз).",
    ),
    "host.dir_sizes": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.host.dir_sizes",
        ),
        summary_ru="Датированный снимок размеров крупнейших каталогов на хосте.",
    ),
    "host.process_top": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.host.process_top",
            "history_state.host.gpu_present",
        ),
        summary_ru="Топ процессов по CPU, RSS памяти и disk I/O за исторический период.",
    ),
    "host.service_events": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.host.service_events",
        ),
        summary_ru="Зарегистрированные падения, остановки и перезапуски системных служб.",
    ),
    "host.auth_events": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.host.auth_events",
        ),
        summary_ru="История успешных и неуспешных входов SSH (пользователи, адреса, счётчики).",
    ),
    "host.sched_jobs": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.host.sched_jobs",
        ),
        summary_ru="Снимок расписания планировщика и 7-дневный журнал фактических запусков.",
    ),
    "host.backup_files": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.sync_backup_path_with_passport",
            "history_state.host.backup_dir",
            "history_state.host.backup_files",
        ),
        summary_ru="Снимок файлов резервных копий в каталоге бэкапов и синхронизация с паспортом.",
    ),
    "host.log_errors": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.host.log_errors",
        ),
        summary_ru="Сводка ошибок системного журнала (приоритеты 0–3) по службам и покрытию.",
    ),
    # ------------------------------------------------------------------
    # Type A · web (2)
    # ------------------------------------------------------------------
    "web.errors": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.web.site",
            "history_state.web.error_events",
        ),
        summary_ru="Историческая сводка HTTP-ошибок (4xx/5xx) по сайтам и частым URL.",
    ),
    "web.probes": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.web.probe_target",
            "history_state.web.probe_url",
            "history_state.web.probe_success_rate_pct",
            "history_state.web.probe_avg_latency_ms",
            "history_state.web.probe_outages",
        ),
        summary_ru="История HTTP-проб доступности сайта: доля успеха, задержки и провалы.",
    ),
    # ------------------------------------------------------------------
    # Type A · docker (2)
    # ------------------------------------------------------------------
    "docker.container_events": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.docker.container_events",
        ),
        summary_ru="История событий Docker-контейнеров: падения, OOM, остановки и рестарты.",
    ),
    "docker.container_resources": _HandleMatrixSpec(
        ui_section="history",
        mutability="mutable",
        control_paths=(
            "history_state.logger_mode",
            "history_state.docker.container_resources",
        ),
        summary_ru="Историческое потребление CPU и памяти контейнерами Docker.",
    ),
    # ------------------------------------------------------------------
    # Type B · host (5)
    # ------------------------------------------------------------------
    "host.now_resources": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.host.load_worker_enabled",
            "live_state.host.cpu_pct",
            "live_state.host.ram_pct",
            "live_state.host.top_process_name",
        ),
        summary_ru="Текущая загрузка CPU/RAM и имя процесса-лидера через воркер нагрузки (RAM <= 65%).",
    ),
    "host.now_inventory": _HandleMatrixSpec(
        ui_section="readonly",
        mutability="read_only_host_fact",
        read_only_sections=("hardware", "os"),
        control_paths=(),
        summary_ru="Инвентаризация ОС, оборудования (hardware/os — факты реальной ВМ) и пакетов.",
        read_only_reason=(
            "Разделы hardware (CPU/RAM/GPU/диски) и os (версия ОС/ядра) отражают реальные факты "
            "стендовой ВМ и не подделываются песочницей."
        ),
    ),
    "host.path_size": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.host.path_entries",
        ),
        summary_ru="Разовый замер размера каталога и крупнейших файлов на диске VPS.",
    ),
    "host.log_excerpt": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.host.log_files",
        ),
        summary_ru="Чтение свежих ISO-8601 строк текстовых журналов и симуляция chmod 000.",
    ),
    "host.ssh_access": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.ssh_access.password_auth_enabled",
            "live_state.ssh_access.extra_allowed_users",
            "live_state.ssh_access.extra_revoked_users",
            "live_state.ssh_access.unreadable_sshd_config",
        ),
        summary_ru="Политика SSH (10-stackhand-sandbox.conf) и допуск локальных учёток с анти-lockout.",
    ),
    # ------------------------------------------------------------------
    # Type B · web (3)
    # ------------------------------------------------------------------
    "web.now_probe": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.web.enabled",
            "live_state.web.service_running",
            "live_state.web.listen_port",
            "live_state.web.http_status_code",
            "live_state.web.response_delay_ms",
            "live_state.web.probe_url",
        ),
        summary_ru="Живая HTTP-проба сайта: статус-код ответа (200/502/503/504), задержка или стоп сервиса.",
    ),
    "web.access_excerpt": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.web.access_log_path",
            "live_state.web.error_log_path",
            "live_state.web.access_log_entries",
            "live_state.web.access_log_unreadable",
        ),
        summary_ru="Выдержка из живых access-журналов Nginx/Apache и проверка прав чтения.",
    ),
    "web.cert_expiry": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.web.tls_enabled",
            "live_state.web.cert_cn",
            "live_state.web.cert_san_domains",
            "live_state.web.cert_remaining_days",
        ),
        summary_ru="Реальный X.509-сертификат HTTPS-сайта с точным остатком дней (включая просроченные).",
    ),
    # ------------------------------------------------------------------
    # Type B · docker (2)
    # ------------------------------------------------------------------
    "docker.now_containers": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.docker.enabled",
            "live_state.docker.daemon_running",
            "live_state.docker.containers",
        ),
        summary_ru="Список и состояния живых Docker-контейнеров (running/exited/restarting/paused).",
    ),
    "docker.log_excerpt": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.docker.containers",
        ),
        summary_ru="Выдержка stdout/stderr логов конкретного Docker-контейнера.",
    ),
    # ------------------------------------------------------------------
    # Inspector · insp.* (12)
    # ------------------------------------------------------------------
    "insp.hardware": _HandleMatrixSpec(
        ui_section="readonly",
        mutability="read_only_host_fact",
        read_only_sections=("cpu", "memory", "gpu", "disks", "virtualization"),
        control_paths=(),
        summary_ru="Осмотр реального оборудования ВМ (CPU, ОЗУ, GPU, диски, виртуализация).",
        read_only_reason=(
            "Оборудование ВМ (число vCPU, объём ОЗУ, отсутствие GPU, диски) является реальным "
            "фактом стендовой ВМ и доступно только для чтения."
        ),
    ),
    "insp.os_packages": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        read_only_sections=("os", "kernel"),
        control_paths=(
            "live_state.unsupported.db_engine",
            "live_state.unsupported.one_c_enabled",
            "live_state.unsupported.extra_markers",
        ),
        summary_ru="Осмотр ОС/ядра (факт ВМ) и признаков установленного ПО (БД, 1С, веб, Docker).",
    ),
    "insp.services_processes": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.host.services",
            "live_state.host.top_process_name",
            "live_state.web.service_running",
            "live_state.unsupported.db_service_running",
            "live_state.unsupported.one_c_service_running",
        ),
        summary_ru="Осмотр активных systemd-служб и запущенных процессов кандидата.",
    ),
    "insp.ports": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.host.extra_listening_ports",
            "live_state.web.listen_port",
            "live_state.web.tls_port",
            "live_state.docker.containers",
        ),
        summary_ru="Осмотр локально слушающих TCP-портов и связанных служб.",
    ),
    "insp.volumes": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        read_only_sections=("block_devices",),
        control_paths=(
            "live_state.host.nfs_mounted",
            "live_state.host.backup_target_dir",
        ),
        summary_ru="Осмотр смонтированных томов, ёмкости и сетевых NFS-точек (/mnt/nas).",
    ),
    "insp.scheduler": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.host.cron_jobs",
        ),
        summary_ru="Осмотр заданий cron и системного планировщика кандидата.",
    ),
    "insp.backup_jobs": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.host.cron_jobs",
            "live_state.host.backup_target_dir",
            "live_state.host.backup_files_present",
        ),
        summary_ru="Осмотр скриптов/заданий резервного копирования и целевого каталога дампов.",
    ),
    "insp.web_sites": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.web.enabled",
            "live_state.web.server_type",
            "live_state.web.site_name",
            "live_state.web.listen_port",
            "live_state.web.tls_enabled",
            "live_state.web.cert_cn",
        ),
        summary_ru="Осмотр конфигурации Nginx/Apache: домены, порты, корни сайтов и TLS.",
    ),
    "insp.web_logs": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.web.access_log_path",
            "live_state.web.error_log_path",
            "live_state.web.access_log_entries",
            "live_state.web.access_log_unreadable",
        ),
        summary_ru="Осмотр путей и метаданных журналов веб-сервера.",
    ),
    "insp.docker_containers": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.docker.enabled",
            "live_state.docker.daemon_running",
            "live_state.docker.docker_dir_marker_only",
            "live_state.docker.containers",
        ),
        summary_ru="Осмотр Docker-контейнеров, образов, томов и маркера /var/lib/docker.",
    ),
    "insp.path_check": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.host.path_entries",
            "live_state.host.backup_target_dir",
            "live_state.docker.docker_dir_marker_only",
        ),
        summary_ru="Проверка наличия, вида, размера и прав чтения конкретного пути на хосте.",
    ),
    "insp.account_rights": _HandleMatrixSpec(
        ui_section="live",
        mutability="mutable",
        control_paths=(
            "live_state.ssh_access.unreadable_sshd_config",
            "live_state.ssh_access.evalbot_denied_paths",
            "live_state.host.log_files",
            "live_state.web.access_log_unreadable",
        ),
        summary_ru="Проверка прав учётки подключения на осмотр и установку тулкита.",
    ),
}


def _map_kind(handle: Handle) -> HandleKindShort:
    if handle.kind == "A":
        return "A"
    if handle.kind == "B":
        return "B"
    if handle.kind == "inspection":
        return "insp"
    raise RuntimeError(f"Unsupported handle kind {handle.kind!r} for handle {handle.name!r}")


def _map_role(handle: Handle) -> Literal["local", "inspector"]:
    if handle.role == "local":
        return "local"
    if handle.role == "inspector":
        return "inspector"
    raise RuntimeError(f"Unsupported handle role {handle.role!r} for handle {handle.name!r}")


def _sources_by_handle() -> dict[str, list[str]]:
    mapping: dict[str, list[str]] = {}
    for spec in ALL_17_SOURCES:
        for handle_name in spec.handles:
            mapping.setdefault(handle_name, []).append(spec.src)
    return mapping


def build_handles_matrix(
    handles_by_name: Mapping[str, Handle] | None = None,
) -> HandlesMatrixResponse:
    """Build and programmatically verify the 36-handle sandbox coverage matrix.

    Raises ``RuntimeError`` immediately if ``HANDLES_BY_NAME`` diverges from the sandbox matrix,
    or if any Type-A handle has no linked observation source from ``ALL_17_SOURCES``.
    """
    catalog = handles_by_name if handles_by_name is not None else HANDLES_BY_NAME
    catalog_keys = set(catalog.keys())
    matrix_keys = set(_HANDLE_SPECS.keys())

    missing_in_matrix = sorted(catalog_keys - matrix_keys)
    extra_in_matrix = sorted(matrix_keys - catalog_keys)
    if missing_in_matrix or extra_in_matrix:
        raise RuntimeError(
            "Sandbox handle matrix diverged from stackhand.handles.catalog.HANDLES_BY_NAME: "
            f"missing_in_matrix={missing_in_matrix}, extra_in_matrix={extra_in_matrix}."
        )

    sources_map = _sources_by_handle()
    entries: list[HandleMatrixEntry] = []
    counts_by_kind: dict[str, int] = {"A": 0, "B": 0, "insp": 0}

    for handle_name, handle in catalog.items():
        spec = _HANDLE_SPECS[handle_name]
        short_kind = _map_kind(handle)
        counts_by_kind[short_kind] += 1
        linked_sources = list(sources_map.get(handle_name, ()))
        if short_kind == "A" and not linked_sources:
            raise RuntimeError(f"Type-A handle {handle_name!r} has no linked source in ALL_17_SOURCES.")

        entries.append(
            HandleMatrixEntry(
                handle_name=handle.name,
                role=_map_role(handle),
                tag=handle.tag_family,
                kind=short_kind,
                ui_section=spec.ui_section,
                mutability=spec.mutability,
                read_only_sections=list(spec.read_only_sections),
                control_paths=list(spec.control_paths),
                sources=linked_sources,
                summary_ru=spec.summary_ru,
                read_only_reason=spec.read_only_reason,
            )
        )

    return HandlesMatrixResponse(
        total=len(entries),
        counts_by_kind=counts_by_kind,
        entries=entries,
    )


__all__ = [
    "build_handles_matrix",
]

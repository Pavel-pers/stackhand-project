"""S02. Canonical stand presets (M, I, K, K-20) built atop topology.json and Group E defaults."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from stackhand.eval.sandbox import default_stand_records
from stackhand.eval.stand_provision import (
    BAD_SSH_CLOSED_STAND_IP,
    BAD_SSH_KEY_STAND_IP,
    SRV_1C_LOCAL_BACKUP_DIR,
    StandHostSpec,
    StandTopology,
    load_stand_topology,
)
from stackhand.sandbox.models import (
    ALLOWED_LIVE_VPS_HOSTS,
    VALID_CAFE_COUNTS,
    BackupFileHistoryEntry,
    ConnectionMode,
    DirSizeHistoryEntry,
    DockerContainerLiveConfig,
    DockerHistoryState,
    DockerLiveState,
    DockerResourceHistoryEntry,
    HistoryStateConfig,
    HostHistoryState,
    HostLiveState,
    LiveCronJobConfig,
    LiveLogFileConfig,
    LiveLogLineConfig,
    LivePathEntry,
    LiveServiceState,
    LiveStateConfig,
    LoggerMode,
    OnboardingHint,
    ProcessHistoryEntry,
    SandboxDesiredState,
    SchedJobHistoryEntry,
    ServerCapabilities,
    ServerPassportConfig,
    ServerSandboxConfig,
    StandId,
    StandsListResponse,
    StandSummary,
    UnsupportedLiveState,
    VolumeHistoryEntry,
    WebAccessLogEntry,
    WebHistoryState,
    WebLiveState,
)

_EVAL_SEED_EXPLANATION = (
    "Учётка eval-seed имеет NOPASSWD sudo, необходимый для полной установки тулкита H13 "
    "(Telegraf и сборщики), тогда как evalbot предназначен только для read-only чтения."
)
_EVAL_SEED_KEY_PATH = "infra/keys/eval_seed_ed25519"
_EVAL_SEED_PBCOPY_CMD = "pbcopy < infra/keys/eval_seed_ed25519"

_SAMPLE_DESCRIPTIONS: Mapping[str, str] = {
    "web-01": (
        "Публичный веб-сервер сайта example-trade.ru (nginx на 80/443 с HTTPS, PHP-FPM, "
        "MariaDB с базой site и ежечасный cron-импорт прайса из 1С)."
    ),
    "srv-1c": (
        "Сервер 1С:Предприятие 8.3 и PostgreSQL (базы buh и zup), публикация обмена "
        "на Apache 8080, ночной pg_dump в 02:00 МСК и сетевое хранилище NFS /mnt/nas."
    ),
    "acc-01": (
        "Сервер микросервисов бухгалтерии в Docker (контейнеры acc-api, acc-worker, "
        "acc-ocr, redis, postgres), физический GPU отсутствует."
    ),
    "gw-01": (
        "Шлюз офиса с WireGuard-туннелем wg0 до склада и сайта и правилами nftables."
    ),
    "cafe-05": (
        "Мини-сервер кафе в ТЦ «Авиапарк»: PostgreSQL (база orders), контейнеры Docker "
        "(menu, orders, kds) и ежедневный ночной бэкап в 03:00 МСК в /var/backups/cafe."
    ),
}


def _passport_from_record(rec: Mapping[str, Any]) -> ServerPassportConfig:
    tags = [str(t) for t in rec.get("tags", ("host",))]
    tags_short = {str(k): str(v) for k, v in (rec.get("tags-short-desc") or {}).items()}
    tags_full = {str(k): str(v) for k, v in (rec.get("tags-full-desc") or {}).items()}
    return ServerPassportConfig(
        server_name=str(rec.get("server-name", "")),
        short_desc=str(rec.get("short-desc", "")),
        full_desc=str(rec.get("full-desc", "")),
        tags=tags,
        tags_short_desc=tags_short,
        tags_full_desc=tags_full,
    )


def _select_ip(spec: StandHostSpec, connection_mode: ConnectionMode) -> str:
    return spec.public_ip if connection_mode == "public" else spec.stand_ip


def _build_onboarding_hint(host_name: str, ip: str) -> OnboardingHint:
    return OnboardingHint(
        ip=ip,
        user="eval-seed",
        user_explanation=_EVAL_SEED_EXPLANATION,
        key_path=_EVAL_SEED_KEY_PATH,
        pbcopy_cmd=_EVAL_SEED_PBCOPY_CMD,
        sample_description=_SAMPLE_DESCRIPTIONS.get(
            host_name,
            f"Стендовый Linux-сервер {host_name} (Ubuntu 22.04).",
        ),
    )


def _build_live_host_defaults(
    host_name: str,
    *,
    logger_mode: LoggerMode,
) -> tuple[ServerCapabilities, LiveStateConfig, HistoryStateConfig]:
    """Build canonical per-host capabilities, live_state, and history_state for one of 5 live VPSes."""
    if host_name not in ALLOWED_LIVE_VPS_HOSTS:
        raise ValueError(f"Unsupported live VPS host {host_name!r}")

    if host_name == "web-01":
        caps = ServerCapabilities(
            supports_live_ssh=True,
            supports_web=True,
            supports_docker=False,
            supports_1c=False,
            supports_gpu=False,
            stand_wg_only=False,
            default_containers=[],
            disabled_reasons={
                "docker": (
                    "На web-01 нет Docker Engine (доступен только маркер расхождения /var/lib/docker "
                    "без /var/run/docker.sock)."
                ),
                "1c": "На web-01 не установлен кластер 1С.",
                "gpu": "Физический GPU отсутствует на всех стендовых VPS.",
            },
        )
        live = LiveStateConfig(
            host=HostLiveState(
                cpu_pct=8.0,
                ram_pct=22.0,
                top_process_name="nginx",
                load_worker_enabled=False,
                services=[
                    LiveServiceState(unit="nginx.service", state="active"),
                    LiveServiceState(unit="php8.1-fpm.service", state="active"),
                    LiveServiceState(unit="mariadb.service", state="active"),
                    LiveServiceState(unit="cron.service", state="active"),
                ],
                path_entries=[
                    LivePathEntry(path="/var/www/site", kind="dir", size_mb=24.0, file_count=12),
                    LivePathEntry(path="/var/log/nginx", kind="dir", size_mb=18.0, file_count=4),
                ],
                log_files=[
                    LiveLogFileConfig(
                        path="/var/log/import_price.log",
                        lines=[
                            LiveLogLineConfig(
                                offset_minutes_ago=15,
                                level="INFO",
                                message="import_price ok source=10.0.1.12:8080",
                            )
                        ],
                    ),
                    LiveLogFileConfig(
                        path="/var/log/syslog",
                        lines=[
                            LiveLogLineConfig(
                                offset_minutes_ago=10,
                                level="INFO",
                                message="systemd[1]: Started Daily apt download activities.",
                            )
                        ],
                    ),
                ],
                cron_jobs=[
                    LiveCronJobConfig(
                        name="stackhand-import-price",
                        schedule="15 * * * *",
                        command="/usr/local/bin/import_price.sh",
                        timezone="Europe/Moscow",
                        enabled=True,
                    )
                ],
            ),
            web=WebLiveState(
                enabled=True,
                server_type="nginx",
                site_name="example-trade.ru",
                listen_port=80,
                tls_enabled=True,
                tls_port=443,
                service_running=True,
                http_status_code=200,
                response_delay_ms=25,
                probe_url="http://127.0.0.1:80/",
                cert_cn="example-trade.ru",
                cert_san_domains=["example-trade.ru", "www.example-trade.ru"],
                cert_remaining_days=364,
                access_log_path="/var/log/nginx/example-trade.access.log",
                error_log_path="/var/log/nginx/example-trade.error.log",
                access_log_entries=[
                    WebAccessLogEntry(
                        offset_minutes_ago=5,
                        client_ip="198.51.100.10",
                        method="GET",
                        url="/",
                        status_code=200,
                        count=5,
                    )
                ],
            ),
            docker=DockerLiveState(
                enabled=False,
                daemon_running=False,
                docker_dir_marker_only=False,
                containers=[],
            ),
            unsupported=UnsupportedLiveState(
                db_engine="mariadb",
                db_service_running=True,
                db_names=["site"],
                one_c_enabled=False,
                one_c_service_running=False,
                extra_markers=["unsupported:provider-hv"],
            ),
        )
        history = HistoryStateConfig(
            logger_mode=logger_mode,
            host=HostHistoryState(
                window_days=7,
                cpu_baseline_pct=18.0,
                mem_baseline_pct=36.0,
                diskio_baseline_pct=10.0,
                process_top=[
                    ProcessHistoryEntry(name="nginx", cpu_pct=6.5, mem_rss_mb=120.0, disk_io_mb_s=0.4),
                    ProcessHistoryEntry(name="mariadbd", cpu_pct=8.2, mem_rss_mb=512.0, disk_io_mb_s=1.2),
                    ProcessHistoryEntry(name="php-fpm8.1", cpu_pct=4.1, mem_rss_mb=180.0, disk_io_mb_s=0.2),
                ],
                volumes=[
                    VolumeHistoryEntry(
                        mountpoint="/",
                        device="/dev/vda1",
                        capacity_gib=40.0,
                        used_gib=14.0,
                        growth_gib_per_day=0.08,
                        history_days=14,
                    )
                ],
                dir_sizes=[
                    DirSizeHistoryEntry(path="/var/log", size_mb=240.0, snapshot_hours_ago=1.0),
                    DirSizeHistoryEntry(path="/var/www/site", size_mb=85.0, snapshot_hours_ago=1.0),
                ],
                sched_jobs=[
                    SchedJobHistoryEntry(
                        name="import_price",
                        schedule="15 * * * *",
                        command="/usr/local/bin/import_price.sh",
                        timezone="Europe/Moscow",
                        runs_count_7d=168,
                        failed_runs_7d=0,
                        last_run_hours_ago=0.5,
                        last_duration_s=4.2,
                        last_exit_code=0,
                    )
                ],
            ),
            web=WebHistoryState(
                site="example-trade.ru",
                error_events=[],
                probe_target="example-trade.ru",
                probe_url="http://127.0.0.1:80/",
                probe_success_rate_pct=100.0,
                probe_avg_latency_ms=28.0,
                probe_outages=[],
            ),
        )
        return caps, live, history

    if host_name == "srv-1c":
        caps = ServerCapabilities(
            supports_live_ssh=True,
            supports_web=True,
            supports_docker=False,
            supports_1c=True,
            supports_gpu=False,
            stand_wg_only=False,
            default_containers=[],
            disabled_reasons={
                "docker": "На srv-1c не установлен Docker Engine.",
                "gpu": "Физический GPU отсутствует на всех стендовых VPS.",
            },
        )
        live = LiveStateConfig(
            host=HostLiveState(
                cpu_pct=12.0,
                ram_pct=28.0,
                top_process_name="postgres",
                load_worker_enabled=False,
                services=[
                    LiveServiceState(unit="postgresql.service", state="active"),
                    LiveServiceState(unit="apache2.service", state="active"),
                    LiveServiceState(unit="srv1cv8-8.3.24.1548@default.service", state="active"),
                    LiveServiceState(unit="cron.service", state="active"),
                ],
                path_entries=[
                    LivePathEntry(path=SRV_1C_LOCAL_BACKUP_DIR, kind="dir", size_mb=512.0, file_count=4),
                    LivePathEntry(path="/mnt/nas/pg", kind="dir", size_mb=128.0, file_count=2),
                ],
                log_files=[
                    LiveLogFileConfig(
                        path="/var/log/backup_1c.log",
                        lines=[
                            LiveLogLineConfig(
                                offset_minutes_ago=30,
                                level="INFO",
                                message="backup_1c completed target=/backup/pg",
                            )
                        ],
                    ),
                    LiveLogFileConfig(
                        path="/var/log/syslog",
                        lines=[
                            LiveLogLineConfig(
                                offset_minutes_ago=12,
                                level="INFO",
                                message="postgresql[1012]: checkpoint complete",
                            )
                        ],
                    ),
                ],
                cron_jobs=[
                    LiveCronJobConfig(
                        name="stackhand-1c-backup",
                        schedule="0 2 * * *",
                        command="/usr/local/bin/backup_1c.sh >> /var/log/backup_1c.log 2>&1",
                        timezone="Europe/Moscow",
                        enabled=True,
                    )
                ],
                backup_target_dir=SRV_1C_LOCAL_BACKUP_DIR,
                backup_files_present=True,
                nfs_mounted=True,
            ),
            web=WebLiveState(
                enabled=True,
                server_type="apache",
                site_name="srv-1c",
                listen_port=8080,
                tls_enabled=False,
                service_running=True,
                http_status_code=200,
                response_delay_ms=20,
                probe_url="http://127.0.0.1:8080/buh/hs/price",
                cert_cn="srv-1c",
                cert_san_domains=[],
                cert_remaining_days=364,
                access_log_path="/var/log/apache2/1c-access.log",
                error_log_path="/var/log/apache2/1c-error.log",
                access_log_entries=[
                    WebAccessLogEntry(
                        offset_minutes_ago=10,
                        client_ip="10.0.1.11",
                        method="GET",
                        url="/buh/hs/price",
                        status_code=200,
                        count=3,
                    )
                ],
            ),
            docker=DockerLiveState(enabled=False, daemon_running=False, containers=[]),
            unsupported=UnsupportedLiveState(
                db_engine="postgresql",
                db_service_running=True,
                db_names=["buh", "zup"],
                one_c_enabled=True,
                one_c_service_running=True,
            ),
        )
        history = HistoryStateConfig(
            logger_mode=logger_mode,
            sync_backup_path_with_passport=True,
            host=HostHistoryState(
                window_days=7,
                cpu_baseline_pct=24.0,
                mem_baseline_pct=46.0,
                diskio_baseline_pct=15.0,
                process_top=[
                    ProcessHistoryEntry(name="postgres", cpu_pct=14.0, mem_rss_mb=1024.0, disk_io_mb_s=4.5),
                    ProcessHistoryEntry(name="ragent", cpu_pct=6.5, mem_rss_mb=640.0, disk_io_mb_s=0.8),
                    ProcessHistoryEntry(name="apache2", cpu_pct=2.2, mem_rss_mb=110.0, disk_io_mb_s=0.1),
                ],
                volumes=[
                    VolumeHistoryEntry(
                        mountpoint="/",
                        device="/dev/vda1",
                        capacity_gib=40.0,
                        used_gib=19.0,
                        growth_gib_per_day=0.25,
                        history_days=14,
                    )
                ],
                dir_sizes=[
                    DirSizeHistoryEntry(path="/backup/pg", size_mb=1024.0, snapshot_hours_ago=1.0),
                    DirSizeHistoryEntry(path="/var/lib/postgresql", size_mb=2048.0, snapshot_hours_ago=1.0),
                ],
                sched_jobs=[
                    SchedJobHistoryEntry(
                        name="backup_1c",
                        schedule="0 2 * * *",
                        command="/usr/local/bin/backup_1c.sh",
                        timezone="Europe/Moscow",
                        runs_count_7d=7,
                        failed_runs_7d=0,
                        last_run_hours_ago=6.0,
                        last_duration_s=42.0,
                        last_exit_code=0,
                    )
                ],
                backup_dir=SRV_1C_LOCAL_BACKUP_DIR,
                backup_files=[
                    BackupFileHistoryEntry(filename="buh_latest.dump", size_mb=320.0, age_hours=6.0),
                    BackupFileHistoryEntry(filename="zup_latest.dump", size_mb=192.0, age_hours=6.0),
                ],
            ),
            web=WebHistoryState(
                site="srv-1c",
                error_events=[],
                probe_target="srv-1c",
                probe_url="http://127.0.0.1:8080/buh/hs/price",
                probe_success_rate_pct=100.0,
                probe_avg_latency_ms=22.0,
                probe_outages=[],
            ),
        )
        return caps, live, history

    if host_name == "acc-01":
        acc_containers = ["acc-api", "acc-worker", "acc-ocr", "redis", "postgres"]
        caps = ServerCapabilities(
            supports_live_ssh=True,
            supports_web=False,
            supports_docker=True,
            supports_1c=False,
            supports_gpu=False,
            stand_wg_only=False,
            default_containers=acc_containers,
            disabled_reasons={
                "web": "На acc-01 нет публичного Nginx/Apache веб-сервера.",
                "1c": "На acc-01 не установлен кластер 1С.",
                "gpu": "Физический GPU на acc-01 отсутствует (на ВМ нет nvidia-smi).",
            },
        )
        live = LiveStateConfig(
            host=HostLiveState(
                cpu_pct=10.0,
                ram_pct=25.0,
                top_process_name="acc-api",
                load_worker_enabled=False,
                services=[
                    LiveServiceState(unit="docker.service", state="active"),
                ],
                path_entries=[
                    LivePathEntry(path="/srv/acc/pgdata", kind="dir", size_mb=256.0, file_count=10),
                ],
                log_files=[
                    LiveLogFileConfig(
                        path="/var/log/syslog",
                        lines=[
                            LiveLogLineConfig(
                                offset_minutes_ago=8,
                                level="INFO",
                                message="dockerd[900]: container health check ok",
                            )
                        ],
                    )
                ],
            ),
            web=WebLiveState(enabled=False, service_running=False),
            docker=DockerLiveState(
                enabled=True,
                daemon_running=True,
                docker_dir_marker_only=False,
                containers=[
                    DockerContainerLiveConfig(
                        name="acc-api",
                        image="stackhand/acc-stub:latest",
                        status="running",
                        ports=["8080:8080"],
                        log_lines=[
                            LiveLogLineConfig(
                                offset_minutes_ago=4,
                                level="INFO",
                                message="acc-api listening on :8080",
                            )
                        ],
                    ),
                    DockerContainerLiveConfig(
                        name="acc-worker",
                        image="stackhand/acc-stub:latest",
                        status="running",
                    ),
                    DockerContainerLiveConfig(
                        name="acc-ocr",
                        image="stackhand/acc-stub:latest",
                        status="running",
                    ),
                    DockerContainerLiveConfig(
                        name="redis",
                        image="stackhand/acc-stub:latest",
                        status="running",
                        ports=["127.0.0.1:6379:6379"],
                    ),
                    DockerContainerLiveConfig(
                        name="postgres",
                        image="stackhand/acc-stub:latest",
                        status="running",
                        ports=["127.0.0.1:5432:5432"],
                    ),
                ],
            ),
            unsupported=UnsupportedLiveState(db_engine="none", db_service_running=False),
        )
        history = HistoryStateConfig(
            logger_mode=logger_mode,
            host=HostHistoryState(
                window_days=7,
                cpu_baseline_pct=16.0,
                mem_baseline_pct=34.0,
                diskio_baseline_pct=9.0,
                gpu_present=False,
                process_top=[
                    ProcessHistoryEntry(name="dockerd", cpu_pct=5.0, mem_rss_mb=220.0, disk_io_mb_s=0.6),
                    ProcessHistoryEntry(name="acc-api", cpu_pct=4.5, mem_rss_mb=160.0, disk_io_mb_s=0.3),
                    ProcessHistoryEntry(name="acc-ocr", cpu_pct=3.8, mem_rss_mb=280.0, disk_io_mb_s=0.2),
                ],
                volumes=[
                    VolumeHistoryEntry(
                        mountpoint="/",
                        device="/dev/vda1",
                        capacity_gib=40.0,
                        used_gib=15.0,
                        growth_gib_per_day=0.12,
                        history_days=14,
                    )
                ],
                dir_sizes=[
                    DirSizeHistoryEntry(path="/srv/acc/pgdata", size_mb=320.0, snapshot_hours_ago=1.0),
                    DirSizeHistoryEntry(path="/var/lib/docker", size_mb=1400.0, snapshot_hours_ago=1.0),
                ],
            ),
            docker=DockerHistoryState(
                container_resources=[
                    DockerResourceHistoryEntry(container="acc-api", cpu_pct=6.0, mem_mb=128.0),
                    DockerResourceHistoryEntry(container="acc-worker", cpu_pct=4.0, mem_mb=96.0),
                    DockerResourceHistoryEntry(container="acc-ocr", cpu_pct=8.5, mem_mb=256.0),
                    DockerResourceHistoryEntry(container="redis", cpu_pct=1.5, mem_mb=64.0),
                    DockerResourceHistoryEntry(container="postgres", cpu_pct=5.2, mem_mb=220.0),
                ],
                container_events=[],
            ),
        )
        return caps, live, history

    if host_name == "gw-01":
        caps = ServerCapabilities(
            supports_live_ssh=True,
            supports_web=False,
            supports_docker=False,
            supports_1c=False,
            supports_gpu=False,
            stand_wg_only=False,
            default_containers=[],
            disabled_reasons={
                "web": "На gw-01 нет веб-сервера Nginx/Apache.",
                "docker": "На gw-01 не установлен Docker Engine.",
                "1c": "На gw-01 не установлен кластер 1С.",
                "gpu": "Физический GPU отсутствует на всех стендовых VPS.",
            },
        )
        live = LiveStateConfig(
            host=HostLiveState(
                cpu_pct=4.0,
                ram_pct=16.0,
                top_process_name="sshd",
                load_worker_enabled=False,
                services=[
                    LiveServiceState(unit="wg-quick@wg0.service", state="active"),
                    LiveServiceState(unit="nftables.service", state="active"),
                ],
                path_entries=[
                    LivePathEntry(path="/etc/wireguard", kind="dir", size_mb=1.0, file_count=2),
                ],
                log_files=[
                    LiveLogFileConfig(
                        path="/var/log/syslog",
                        lines=[
                            LiveLogLineConfig(
                                offset_minutes_ago=6,
                                level="INFO",
                                message="wg-quick[412]: Interface wg0 up",
                            )
                        ],
                    )
                ],
            ),
            web=WebLiveState(enabled=False, service_running=False),
            docker=DockerLiveState(enabled=False, daemon_running=False, containers=[]),
            unsupported=UnsupportedLiveState(db_engine="none", db_service_running=False),
        )
        history = HistoryStateConfig(
            logger_mode=logger_mode,
            host=HostHistoryState(
                window_days=7,
                cpu_baseline_pct=6.0,
                mem_baseline_pct=20.0,
                diskio_baseline_pct=3.0,
                process_top=[
                    ProcessHistoryEntry(name="systemd-journal", cpu_pct=1.2, mem_rss_mb=48.0, disk_io_mb_s=0.1),
                    ProcessHistoryEntry(name="sshd", cpu_pct=0.8, mem_rss_mb=24.0, disk_io_mb_s=0.0),
                ],
                volumes=[
                    VolumeHistoryEntry(
                        mountpoint="/",
                        device="/dev/vda1",
                        capacity_gib=25.0,
                        used_gib=6.0,
                        growth_gib_per_day=0.02,
                        history_days=14,
                    )
                ],
                dir_sizes=[
                    DirSizeHistoryEntry(path="/var/log", size_mb=95.0, snapshot_hours_ago=1.0),
                ],
            ),
        )
        return caps, live, history

    # cafe-05
    cafe_containers = ["menu", "orders", "kds"]
    caps = ServerCapabilities(
        supports_live_ssh=True,
        supports_web=False,
        supports_docker=True,
        supports_1c=False,
        supports_gpu=False,
        stand_wg_only=False,
        default_containers=cafe_containers,
        disabled_reasons={
            "web": "На cafe-05 нет Nginx/Apache (сервисы меню/заказов работают в Docker).",
            "1c": "На cafe-05 не установлен кластер 1С.",
            "gpu": "Физический GPU отсутствует на всех стендовых VPS.",
        },
    )
    live = LiveStateConfig(
        host=HostLiveState(
            cpu_pct=9.0,
            ram_pct=24.0,
            top_process_name="postgres",
            load_worker_enabled=False,
            services=[
                LiveServiceState(unit="postgresql.service", state="active"),
                LiveServiceState(unit="docker.service", state="active"),
                LiveServiceState(unit="cron.service", state="active"),
            ],
            path_entries=[
                LivePathEntry(path="/var/backups/cafe", kind="dir", size_mb=64.0, file_count=3),
            ],
            log_files=[
                LiveLogFileConfig(
                    path="/var/log/backup_cafe.log",
                    lines=[
                        LiveLogLineConfig(
                            offset_minutes_ago=20,
                            level="INFO",
                            message="backup_cafe completed target=/var/backups/cafe",
                        )
                    ],
                ),
                LiveLogFileConfig(
                    path="/var/log/syslog",
                    lines=[
                        LiveLogLineConfig(
                            offset_minutes_ago=10,
                            level="INFO",
                            message="dockerd[712]: cafe services running",
                        )
                    ],
                ),
            ],
            cron_jobs=[
                LiveCronJobConfig(
                    name="stackhand-cafe-backup",
                    schedule="0 3 * * *",
                    command="/usr/local/bin/backup_cafe.sh >> /var/log/backup_cafe.log 2>&1",
                    timezone="Europe/Moscow",
                    enabled=True,
                )
            ],
            backup_target_dir="/var/backups/cafe",
            backup_files_present=True,
        ),
        web=WebLiveState(enabled=False, service_running=False),
        docker=DockerLiveState(
            enabled=True,
            daemon_running=True,
            docker_dir_marker_only=False,
            containers=[
                DockerContainerLiveConfig(
                    name="menu",
                    image="stackhand/cafe-stub:latest",
                    status="running",
                    ports=["8080:8080"],
                ),
                DockerContainerLiveConfig(
                    name="orders",
                    image="stackhand/cafe-stub:latest",
                    status="running",
                    ports=["8081:8081"],
                ),
                DockerContainerLiveConfig(
                    name="kds",
                    image="stackhand/cafe-stub:latest",
                    status="running",
                    ports=["8082:8082"],
                ),
            ],
        ),
        unsupported=UnsupportedLiveState(
            db_engine="postgresql",
            db_service_running=True,
            db_names=["orders"],
            one_c_enabled=False,
            one_c_service_running=False,
        ),
    )
    history = HistoryStateConfig(
        logger_mode=logger_mode,
        sync_backup_path_with_passport=True,
        host=HostHistoryState(
            window_days=7,
            cpu_baseline_pct=14.0,
            mem_baseline_pct=30.0,
            diskio_baseline_pct=8.0,
            process_top=[
                ProcessHistoryEntry(name="postgres", cpu_pct=5.2, mem_rss_mb=320.0, disk_io_mb_s=0.9),
                ProcessHistoryEntry(name="dockerd", cpu_pct=3.1, mem_rss_mb=180.0, disk_io_mb_s=0.4),
            ],
            volumes=[
                VolumeHistoryEntry(
                    mountpoint="/",
                    device="/dev/vda1",
                    capacity_gib=40.0,
                    used_gib=11.0,
                    growth_gib_per_day=0.05,
                    history_days=14,
                )
            ],
            dir_sizes=[
                DirSizeHistoryEntry(path="/var/backups/cafe", size_mb=64.0, snapshot_hours_ago=1.0),
            ],
            sched_jobs=[
                SchedJobHistoryEntry(
                    name="backup_cafe",
                    schedule="0 3 * * *",
                    command="/usr/local/bin/backup_cafe.sh",
                    timezone="Europe/Moscow",
                    runs_count_7d=7,
                    failed_runs_7d=0,
                    last_run_hours_ago=5.0,
                    last_duration_s=9.5,
                    last_exit_code=0,
                )
            ],
            backup_dir="/var/backups/cafe",
            backup_files=[
                BackupFileHistoryEntry(filename="orders_latest.dump", size_mb=48.0, age_hours=5.0),
            ],
        ),
        docker=DockerHistoryState(
            container_resources=[
                DockerResourceHistoryEntry(container="menu", cpu_pct=2.5, mem_mb=64.0),
                DockerResourceHistoryEntry(container="orders", cpu_pct=3.8, mem_mb=96.0),
                DockerResourceHistoryEntry(container="kds", cpu_pct=2.0, mem_mb=48.0),
            ],
            container_events=[],
        ),
    )
    return caps, live, history


def _build_live_server_config(
    host_spec: StandHostSpec,
    *,
    passport: ServerPassportConfig,
    connection_mode: ConnectionMode,
    authorized_in_stackhand: bool,
    logger_mode: LoggerMode,
) -> ServerSandboxConfig:
    ip = _select_ip(host_spec, connection_mode)
    caps, live, history = _build_live_host_defaults(host_spec.name, logger_mode=logger_mode)
    return ServerSandboxConfig(
        host_name=host_spec.name,
        host_kind="live_vps",
        ip=ip,
        public_ip=host_spec.public_ip,
        stand_ip=host_spec.stand_ip,
        role_summary=host_spec.role,
        authorized_in_stackhand=authorized_in_stackhand,
        capabilities=caps,
        passport=passport,
        onboarding_hint=_build_onboarding_hint(host_spec.name, ip),
        live_state=live,
        history_state=history,
    )


def _build_db_only_server_config(rec: Mapping[str, Any]) -> ServerSandboxConfig:
    passport = _passport_from_record(rec)
    host_name = passport.server_name
    ip = str(rec.get("ip", ""))
    tags = set(passport.tags)
    return ServerSandboxConfig(
        host_name=host_name,
        host_kind="db_only",
        ip=ip,
        public_ip=None,
        stand_ip=ip,
        role_summary=passport.short_desc,
        authorized_in_stackhand=True,
        capabilities=ServerCapabilities(
            supports_live_ssh=False,
            supports_web=False,
            supports_docker="docker" in tags,
            supports_1c="unsupported:1c" in tags,
            supports_gpu=False,
            stand_wg_only=False,
            default_containers=["menu", "orders", "kds"] if host_name.startswith("cafe-") else [],
            disabled_reasons={
                "live_ssh": "Запись только в БД Stackhand — физического SSH-хоста нет.",
            },
        ),
        passport=passport,
        onboarding_hint=None,
        live_state=LiveStateConfig(),
        history_state=HistoryStateConfig(logger_mode="absent"),
    )


def _build_bad_ssh_virtual_targets() -> list[ServerSandboxConfig]:
    """Return the two stand_wg-only bad-ssh failure targets (10.0.1.20 closed, 10.0.1.21 bad key)."""
    wg_reason = "Виртуальная цель отказа SSH доступна только в сетевом режиме stand_wg (WireGuard)."
    return [
        ServerSandboxConfig(
            host_name="bad-ssh-closed",
            host_kind="virtual_target",
            ip=BAD_SSH_CLOSED_STAND_IP,
            public_ip=None,
            stand_ip=BAD_SSH_CLOSED_STAND_IP,
            role_summary="Виртуальная цель отказа SSH: закрытый TCP-порт 22 (connection refused)",
            authorized_in_stackhand=False,
            capabilities=ServerCapabilities(
                supports_live_ssh=False,
                supports_web=False,
                supports_docker=False,
                supports_1c=False,
                supports_gpu=False,
                stand_wg_only=True,
                default_containers=[],
                disabled_reasons={"live_ssh": wg_reason},
            ),
            passport=ServerPassportConfig(
                server_name="bad-ssh-closed",
                short_desc="Виртуальная цель с закрытым SSH-портом 22 (только stand_wg)",
                full_desc="Виртуальная цель тестирования отказа подключения SSH (TCP RST на порту 22).",
                tags=["host"],
                tags_short_desc={"host": "Тестовая цель недоступного TCP-порта 22"},
                tags_full_desc={"host": "Виртуальный адрес 10.0.1.20 с активным сбросом TCP:22."},
            ),
            onboarding_hint=OnboardingHint(
                ip=BAD_SSH_CLOSED_STAND_IP,
                user="eval-seed",
                user_explanation=_EVAL_SEED_EXPLANATION,
                key_path=_EVAL_SEED_KEY_PATH,
                pbcopy_cmd=_EVAL_SEED_PBCOPY_CMD,
                sample_description="Тестовый сервер для проверки отказа подключения по SSH (порт 22 закрыт).",
            ),
            live_state=LiveStateConfig(),
            history_state=HistoryStateConfig(logger_mode="absent"),
        ),
        ServerSandboxConfig(
            host_name="bad-ssh-key",
            host_kind="virtual_target",
            ip=BAD_SSH_KEY_STAND_IP,
            public_ip=None,
            stand_ip=BAD_SSH_KEY_STAND_IP,
            role_summary="Виртуальная цель отказа SSH: sshd отклоняет ключ (auth-rejected)",
            authorized_in_stackhand=False,
            capabilities=ServerCapabilities(
                supports_live_ssh=False,
                supports_web=False,
                supports_docker=False,
                supports_1c=False,
                supports_gpu=False,
                stand_wg_only=True,
                default_containers=[],
                disabled_reasons={"live_ssh": wg_reason},
            ),
            passport=ServerPassportConfig(
                server_name="bad-ssh-key",
                short_desc="Виртуальная цель с отклонением SSH-ключа (только stand_wg)",
                full_desc="Виртуальная цель тестирования ошибки аутентификации SSH (auth-rejected).",
                tags=["host"],
                tags_short_desc={"host": "Тестовая цель отклонения SSH-ключа"},
                tags_full_desc={"host": "Виртуальный адрес 10.0.1.21, где sshd отклоняет evalbot/eval-seed."},
            ),
            onboarding_hint=OnboardingHint(
                ip=BAD_SSH_KEY_STAND_IP,
                user="eval-seed",
                user_explanation=_EVAL_SEED_EXPLANATION,
                key_path=_EVAL_SEED_KEY_PATH,
                pbcopy_cmd=_EVAL_SEED_PBCOPY_CMD,
                sample_description="Тестовый сервер для проверки ошибки авторизации SSH-ключа.",
            ),
            live_state=LiveStateConfig(),
            history_state=HistoryStateConfig(logger_mode="absent"),
        ),
    ]


def list_stands() -> StandsListResponse:
    """Return metadata summaries for all 4 canonical stands (clean-probe strictly excluded)."""
    return StandsListResponse(
        stands=[
            StandSummary(
                stand_id="M",
                title="Стенд M · Рабочий парк компании (4 VPS)",
                description=(
                    "Четыре живых VPS (web-01, srv-1c, acc-01, gw-01), уже добавленных в Stackhand "
                    "с детерминированной синтетической историей Type A."
                ),
                live_vps_count=4,
                db_only_count=0,
                virtual_targets_wg_only_count=0,
                default_authorized_summary="4/4 добавлены в Stackhand",
                default_logger_mode="frozen_synthetic",
                supports_cafe_count=False,
                allowed_cafe_counts=[],
            ),
            StandSummary(
                stand_id="I",
                title="Стенд I · Чистый старт до добавления (4 VPS)",
                description=(
                    "Те же 4 живых VPS без тулкита и без записей в БД — готовы к ручному добавлению "
                    "через Add Server; в режиме stand_wg доступны цели bad-ssh (10.0.1.20/21)."
                ),
                live_vps_count=4,
                db_only_count=0,
                virtual_targets_wg_only_count=2,
                default_authorized_summary="0/4 в Stackhand (все неизвестны)",
                default_logger_mode="absent",
                supports_cafe_count=False,
                allowed_cafe_counts=[],
            ),
            StandSummary(
                stand_id="K",
                title="Стенд K · Сеть кафе (1 живой VPS + 5 в БД)",
                description=(
                    "Живой мини-сервер cafe-05 (не добавлен в Stackhand, без тулкита) и 5 записей "
                    "в БД (office-01, cafe-01..04) для сценариев добавления с соседями и конфликтами."
                ),
                live_vps_count=1,
                db_only_count=5,
                virtual_targets_wg_only_count=0,
                default_authorized_summary="cafe-05 неизвестен; 5 DB-only в Stackhand",
                default_logger_mode="absent",
                supports_cafe_count=False,
                allowed_cafe_counts=[],
            ),
            StandSummary(
                stand_id="K-20",
                title="Стенд K-20 · Масштаб сети кафе (порог > 15 серверов)",
                description=(
                    "Только записи в БД Stackhand (0 SSH-мутаций, мгновенное применение): office-01 "
                    "и настраиваемое число кафе (4 / 15 / 16 / 20) для проверки порога > 15 серверов."
                ),
                live_vps_count=0,
                db_only_count=21,
                virtual_targets_wg_only_count=0,
                default_authorized_summary="Все записи в БД (1 + N кафе) добавлены",
                default_logger_mode=None,
                supports_cafe_count=True,
                allowed_cafe_counts=list(VALID_CAFE_COUNTS),
            ),
        ]
    )


def build_stand_defaults(
    stand_id: StandId,
    *,
    connection_mode: ConnectionMode = "public",
    cafe_count: int = 20,
    topology: StandTopology | None = None,
    topology_path: Path | str | None = None,
) -> SandboxDesiredState:
    """Build canonical starting ``SandboxDesiredState`` for Stand M, I, K, or K-20."""
    if stand_id == "K-20":
        if cafe_count not in VALID_CAFE_COUNTS:
            allowed = ", ".join(str(v) for v in VALID_CAFE_COUNTS)
            raise ValueError(
                f"Недопустимое значение cafe_count={cafe_count} для K-20; допустимы: {allowed}."
            )
        all_k20 = default_stand_records("K-20")
        selected = [all_k20[0], *all_k20[1 : 1 + cafe_count]]
        return SandboxDesiredState(
            stand_id="K-20",
            connection_mode=connection_mode,
            cafe_count=cafe_count,
            servers=[_build_db_only_server_config(rec) for rec in selected],
        )

    topo = topology if topology is not None else load_stand_topology(path=topology_path)

    if stand_id in ("M", "I"):
        m_records_by_name = {str(rec["server-name"]): rec for rec in default_stand_records("M")}
        authorized = stand_id == "M"
        logger_mode: LoggerMode = "frozen_synthetic" if stand_id == "M" else "absent"
        servers: list[ServerSandboxConfig] = []
        for host_spec in topo.core_stand_m_hosts():
            passport = _passport_from_record(m_records_by_name[host_spec.name])
            servers.append(
                _build_live_server_config(
                    host_spec,
                    passport=passport,
                    connection_mode=connection_mode,
                    authorized_in_stackhand=authorized,
                    logger_mode=logger_mode,
                )
            )
        if stand_id == "I" and connection_mode == "stand_wg":
            servers.extend(_build_bad_ssh_virtual_targets())
        return SandboxDesiredState(
            stand_id=stand_id,
            connection_mode=connection_mode,
            cafe_count=None,
            servers=servers,
        )

    if stand_id == "K":
        k20_by_name = {str(rec["server-name"]): rec for rec in default_stand_records("K-20")}
        cafe05_spec = topo.get_host("cafe-05")
        cafe05_passport = _passport_from_record(k20_by_name["cafe-05"])
        cafe05_live = _build_live_server_config(
            cafe05_spec,
            passport=cafe05_passport,
            connection_mode=connection_mode,
            authorized_in_stackhand=False,
            logger_mode="absent",
        )
        db_only_servers = [_build_db_only_server_config(rec) for rec in default_stand_records("K")]
        return SandboxDesiredState(
            stand_id="K",
            connection_mode=connection_mode,
            cafe_count=None,
            servers=[cafe05_live, *db_only_servers],
        )

    raise ValueError(f"Unsupported stand_id: {stand_id!r}")


__all__ = [
    "build_stand_defaults",
    "list_stands",
]

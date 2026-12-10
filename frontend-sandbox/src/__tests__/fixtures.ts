import { vi } from "vitest";
import type {
  AppliedStateSnapshot,
  ApplyJobState,
  ApplyStepEvent,
  ConnectionMode,
  HandleMatrixEntry,
  HandlesMatrixResponse,
  LoggerMode,
  PresetsCatalogResponse,
  RestoreStandIRequest,
  SandboxDesiredState,
  SandboxStatusResponse,
  ServerIncidentPreset,
  ServerSandboxConfig,
  StandDemoPreset,
  StandId,
  StandsListResponse,
} from "../api/types";
import { applyServerIncidentPreset } from "../utils/presets";
import { deepClone } from "../utils/sandbox";

export const STANDS_LIST_FIXTURE: StandsListResponse = {
  stands: [
    {
      stand_id: "M",
      title: "Стенд M · Рабочий парк компании (4 VPS)",
      description:
        "Четыре живых VPS (web-01, srv-1c, acc-01, gw-01), уже добавленных в Stackhand с синтетической историей Type A.",
      live_vps_count: 4,
      db_only_count: 0,
      virtual_targets_wg_only_count: 0,
      default_authorized_summary: "4/4 добавлены в Stackhand",
      default_logger_mode: "frozen_synthetic",
      supports_cafe_count: false,
      allowed_cafe_counts: [],
    },
    {
      stand_id: "I",
      title: "Стенд I · Чистый старт до добавления (4 VPS)",
      description:
        "Те же 4 живых VPS без тулкита и без записей в БД — готовы к Add Server; в stand_wg доступны bad-ssh.",
      live_vps_count: 4,
      db_only_count: 0,
      virtual_targets_wg_only_count: 2,
      default_authorized_summary: "0/4 в Stackhand",
      default_logger_mode: "absent",
      supports_cafe_count: false,
      allowed_cafe_counts: [],
    },
    {
      stand_id: "K",
      title: "Стенд K · Сеть кафе (1 живой VPS + 5 в БД)",
      description:
        "Живой cafe-05 (не добавлен в Stackhand) и 5 записей в БД (office-01, cafe-01..04).",
      live_vps_count: 1,
      db_only_count: 5,
      virtual_targets_wg_only_count: 0,
      default_authorized_summary: "cafe-05 неизвестен; 5 DB-only в Stackhand",
      default_logger_mode: "absent",
      supports_cafe_count: false,
      allowed_cafe_counts: [],
    },
    {
      stand_id: "K-20",
      title: "Стенд K-20 · Масштаб сети кафе (порог > 15 серверов)",
      description:
        "Только записи в БД Stackhand (0 SSH-мутаций): office-01 и настраиваемое число кафе (4 / 15 / 16 / 20).",
      live_vps_count: 0,
      db_only_count: 21,
      virtual_targets_wg_only_count: 0,
      default_authorized_summary: "Все записи в БД добавлены",
      default_logger_mode: null,
      supports_cafe_count: true,
      allowed_cafe_counts: [4, 15, 16, 20],
    },
  ],
};

function makeLiveServer(
  hostName: string,
  opts: {
    publicIp: string;
    standIp: string;
    connectionMode: ConnectionMode;
    authorized: boolean;
    loggerMode: LoggerMode;
    roleSummary: string;
    shortDesc: string;
    fullDesc: string;
    tags: string[];
    supportsWeb: boolean;
    supportsDocker: boolean;
    supports1c: boolean;
    containers?: string[];
    disabledReasons: Record<string, string>;
  },
): ServerSandboxConfig {
  const ip = opts.connectionMode === "public" ? opts.publicIp : opts.standIp;
  const tagsShort: Record<string, string> = {};
  const tagsFull: Record<string, string> = {};
  for (const tag of opts.tags) {
    tagsShort[tag] = `Краткое описание тега ${tag} для ${hostName}.`;
    tagsFull[tag] = `Подробное описание тега ${tag} для хоста ${hostName} в стенде Stackhand.`;
  }

  return {
    host_name: hostName,
    host_kind: "live_vps",
    ip,
    public_ip: opts.publicIp,
    stand_ip: opts.standIp,
    role_summary: opts.roleSummary,
    authorized_in_stackhand: opts.authorized,
    capabilities: {
      supports_live_ssh: true,
      supports_web: opts.supportsWeb,
      supports_docker: opts.supportsDocker,
      supports_1c: opts.supports1c,
      supports_gpu: false,
      stand_wg_only: false,
      default_containers: opts.containers ?? [],
      disabled_reasons: opts.disabledReasons,
    },
    passport: {
      server_name: hostName,
      short_desc: opts.shortDesc,
      full_desc: opts.fullDesc,
      tags: [...opts.tags],
      tags_short_desc: tagsShort,
      tags_full_desc: tagsFull,
    },
    onboarding_hint: {
      ip,
      user: "eval-seed",
      user_explanation:
        "Учётка eval-seed имеет NOPASSWD sudo для полной установки тулкита H13, тогда как evalbot только read-only.",
      key_path: "infra/keys/eval_seed_ed25519",
      pbcopy_cmd: "pbcopy < infra/keys/eval_seed_ed25519",
      sample_description: `Описание для ручного добавления ${hostName} в Stackhand.`,
    },
    live_state: {
      host: {
        cpu_pct: 10,
        ram_pct: 22,
        top_process_name: opts.supportsWeb ? "nginx" : "sshd",
        load_worker_enabled: false,
        services: [{ unit: "cron.service", state: "active" }],
        extra_listening_ports: [],
        path_entries: [
          {
            path: "/var/log",
            exists: true,
            kind: "dir",
            size_mb: 120,
            file_count: 4,
            unreadable_for_evalbot: false,
          },
        ],
        log_files: [
          {
            path: "/var/log/syslog",
            lines: [
              { offset_minutes_ago: 10, level: "INFO", message: "service ok" },
            ],
            unreadable_for_evalbot: false,
          },
        ],
        cron_jobs: [
          {
            name: "backup-job",
            schedule: "0 2 * * *",
            command: "/usr/local/bin/backup.sh",
            timezone: "Europe/Moscow",
            enabled: true,
          },
        ],
        backup_target_dir: hostName === "srv-1c" ? "/backup/pg" : null,
        backup_files_present: true,
        nfs_mounted: hostName === "srv-1c",
      },
      web: {
        enabled: opts.supportsWeb,
        server_type: hostName === "srv-1c" ? "apache" : "nginx",
        site_name: hostName === "web-01" ? "example-trade.ru" : hostName,
        listen_port: hostName === "srv-1c" ? 8080 : 80,
        tls_enabled: hostName === "web-01",
        tls_port: 443,
        service_running: opts.supportsWeb,
        http_status_code: 200,
        response_delay_ms: 25,
        probe_url: opts.supportsWeb ? "http://127.0.0.1:80/" : null,
        cert_cn: "example-trade.ru",
        cert_san_domains: ["example-trade.ru"],
        cert_remaining_days: 364,
        access_log_path: "/var/log/nginx/access.log",
        error_log_path: "/var/log/nginx/error.log",
        access_log_entries: [],
        access_log_unreadable: false,
      },
      docker: {
        enabled: opts.supportsDocker,
        daemon_running: opts.supportsDocker,
        docker_dir_marker_only: false,
        containers: (opts.containers ?? []).map((name) => ({
          name,
          image: "stackhand/stub:latest",
          status: "running",
          exit_code: 0,
          ports: ["8080:8080"],
          log_lines: [],
        })),
      },
      ssh_access: {
        password_auth_enabled: false,
        extra_allowed_users: [],
        extra_revoked_users: [],
        unreadable_sshd_config: false,
        evalbot_denied_paths: [],
      },
      unsupported: {
        db_engine: hostName === "web-01" ? "mariadb" : "none",
        db_service_running: hostName === "web-01",
        db_names: hostName === "web-01" ? ["site"] : [],
        one_c_enabled: opts.supports1c,
        one_c_service_running: opts.supports1c,
        extra_markers: [],
      },
    },
    history_state: {
      logger_mode: opts.loggerMode,
      stale_hours: 6,
      permission_denied_sources: [],
      sync_backup_path_with_passport: true,
      host: {
        window_days: 7,
        cpu_baseline_pct: 18,
        cpu_peaks: [
          {
            hours_ago: 2,
            duration_minutes: 30,
            peak_pct: 88,
            process_name: "worker",
          },
        ],
        mem_baseline_pct: 36,
        mem_peaks: [],
        diskio_baseline_pct: 10,
        diskio_peaks: [],
        gpu_present: false,
        gpu_baseline_pct: 0,
        process_top: [],
        volumes: [
          {
            mountpoint: "/",
            device: "/dev/vda1",
            capacity_gib: 40,
            used_gib: 14,
            growth_gib_per_day: 0.1,
            history_days: 14,
          },
        ],
        dir_sizes: [],
        sched_jobs: [
          {
            name: "import_price",
            schedule: "15 * * * *",
            command: "/usr/local/bin/import_price.sh",
            timezone: "Europe/Moscow",
            runs_count_7d: 168,
            failed_runs_7d: 0,
            last_run_hours_ago: 0.5,
            last_duration_s: 4.2,
            last_exit_code: 0,
          },
        ],
        backup_dir: hostName === "srv-1c" ? "/backup/pg" : null,
        backup_files: [
          { filename: "dump_latest.tar.gz", size_mb: 128, age_hours: 4 },
        ],
        service_events: [],
        auth_events: [],
        log_errors: [],
      },
      web: {
        site: "example-trade.ru",
        error_events: [],
        probe_target: "example-trade.ru",
        probe_url: "http://127.0.0.1:80/",
        probe_success_rate_pct: 100,
        probe_avg_latency_ms: 28,
        probe_outages: [],
      },
      docker: {
        container_resources: (opts.containers ?? []).map((container) => ({
          container,
          cpu_pct: 5,
          mem_mb: 128,
        })),
        container_events: [],
      },
    },
  };
}

function makeDbOnlyServer(name: string, ip: string, tags: string[]): ServerSandboxConfig {
  const tagsShort: Record<string, string> = {};
  const tagsFull: Record<string, string> = {};
  for (const tag of tags) {
    tagsShort[tag] = `Тег ${tag} для ${name}.`;
    tagsFull[tag] = `Подробное описание тега ${tag} для записи ${name}.`;
  }
  return {
    host_name: name,
    host_kind: "db_only",
    ip,
    public_ip: null,
    stand_ip: ip,
    role_summary: `Запись БД ${name}`,
    authorized_in_stackhand: true,
    capabilities: {
      supports_live_ssh: false,
      supports_web: false,
      supports_docker: tags.includes("docker"),
      supports_1c: tags.includes("unsupported:1c"),
      supports_gpu: false,
      stand_wg_only: false,
      default_containers: [],
      disabled_reasons: {
        live_ssh: "Запись только в БД Stackhand — физического SSH-хоста нет.",
      },
    },
    passport: {
      server_name: name,
      short_desc: `Сервер сети кафе ${name}`,
      full_desc: `Полное описание сервера ${name} в базе данных Stackhand.`,
      tags,
      tags_short_desc: tagsShort,
      tags_full_desc: tagsFull,
    },
    onboarding_hint: null,
    live_state: {
      host: {
        cpu_pct: 5,
        ram_pct: 15,
        top_process_name: "sandbox-idle",
        load_worker_enabled: false,
        services: [],
        extra_listening_ports: [],
        path_entries: [],
        log_files: [],
        cron_jobs: [],
        backup_target_dir: null,
        backup_files_present: false,
        nfs_mounted: false,
      },
      web: {
        enabled: false,
        server_type: "nginx",
        site_name: name,
        listen_port: 80,
        tls_enabled: false,
        tls_port: 443,
        service_running: false,
        http_status_code: 200,
        response_delay_ms: 25,
        probe_url: null,
        cert_cn: name,
        cert_san_domains: [],
        cert_remaining_days: 364,
        access_log_path: "/var/log/nginx/access.log",
        error_log_path: "/var/log/nginx/error.log",
        access_log_entries: [],
        access_log_unreadable: false,
      },
      docker: {
        enabled: false,
        daemon_running: false,
        docker_dir_marker_only: false,
        containers: [],
      },
      ssh_access: {
        password_auth_enabled: false,
        extra_allowed_users: [],
        extra_revoked_users: [],
        unreadable_sshd_config: false,
        evalbot_denied_paths: [],
      },
      unsupported: {
        db_engine: "none",
        db_service_running: false,
        db_names: [],
        one_c_enabled: false,
        one_c_service_running: false,
        extra_markers: [],
      },
    },
    history_state: {
      logger_mode: "absent",
      stale_hours: 6,
      permission_denied_sources: [],
      sync_backup_path_with_passport: true,
      host: {
        window_days: 7,
        cpu_baseline_pct: 10,
        cpu_peaks: [],
        mem_baseline_pct: 20,
        mem_peaks: [],
        diskio_baseline_pct: 5,
        diskio_peaks: [],
        gpu_present: false,
        gpu_baseline_pct: 0,
        process_top: [],
        volumes: [],
        dir_sizes: [],
        sched_jobs: [],
        backup_dir: null,
        backup_files: [],
        service_events: [],
        auth_events: [],
        log_errors: [],
      },
      web: {
        site: name,
        error_events: [],
        probe_target: name,
        probe_url: "http://127.0.0.1:80/",
        probe_success_rate_pct: 100,
        probe_avg_latency_ms: 25,
        probe_outages: [],
      },
      docker: {
        container_resources: [],
        container_events: [],
      },
    },
  };
}

export function buildStandFixture(
  standId: StandId,
  connectionMode: ConnectionMode = "public",
  cafeCount = 20,
): SandboxDesiredState {
  if (standId === "K-20") {
    const servers: ServerSandboxConfig[] = [
      makeDbOnlyServer("office-01", "10.30.0.10", [
        "host",
        "unsupported:1c",
        "unsupported:db",
      ]),
    ];
    for (let i = 1; i <= cafeCount; i += 1) {
      const padded = String(i).padStart(2, "0");
      servers.push(
        makeDbOnlyServer(`cafe-${padded}`, `10.30.${i}.10`, [
          "host",
          "unsupported:db",
          "docker",
        ]),
      );
    }
    return {
      stand_id: "K-20",
      connection_mode: connectionMode,
      cafe_count: cafeCount,
      servers,
    };
  }

  if (standId === "K") {
    const cafe05 = makeLiveServer("cafe-05", {
      publicIp: "203.0.113.15",
      standIp: "10.0.1.31",
      connectionMode,
      authorized: false,
      loggerMode: "absent",
      roleSummary: "Stand K cafe mini-server for add-server conflict tests (host)",
      shortDesc: "Мини-сервер кафе cafe-05 с Docker и PostgreSQL",
      fullDesc: "Живой мини-сервер cafe-05 с контейнерами menu, orders, kds.",
      tags: ["host", "unsupported:db", "docker"],
      supportsWeb: false,
      supportsDocker: true,
      supports1c: false,
      containers: ["menu", "orders", "kds"],
      disabledReasons: {
        web: "На cafe-05 нет Nginx/Apache.",
        "1c": "На cafe-05 нет 1С.",
        gpu: "Физический GPU отсутствует на всех стендовых VPS.",
      },
    });
    const dbRows: ServerSandboxConfig[] = [
      makeDbOnlyServer("office-01", "10.30.0.10", ["host", "unsupported:1c", "unsupported:db"]),
      makeDbOnlyServer("cafe-01", "10.30.1.10", ["host", "unsupported:db", "docker"]),
      makeDbOnlyServer("cafe-02", "10.30.2.10", ["host", "unsupported:db", "docker"]),
      makeDbOnlyServer("cafe-03", "10.30.3.10", ["host", "unsupported:db", "docker"]),
      makeDbOnlyServer("cafe-04", "10.30.4.10", ["host", "unsupported:db", "docker"]),
    ];
    return {
      stand_id: "K",
      connection_mode: connectionMode,
      cafe_count: null,
      servers: [cafe05, ...dbRows],
    };
  }

  const authorized = standId === "M";
  const loggerMode: LoggerMode = standId === "M" ? "frozen_synthetic" : "absent";

  const core: ServerSandboxConfig[] = [
    makeLiveServer("web-01", {
      publicIp: "203.0.113.11",
      standIp: "10.0.1.11",
      connectionMode,
      authorized,
      loggerMode,
      roleSummary: "Stand M/I web host (nginx, PHP, MariaDB; host + web)",
      shortDesc: "Веб-сервер example-trade.ru (Nginx, PHP-FPM, MariaDB)",
      fullDesc: "Публичный веб-сервер сайта example-trade.ru на Ubuntu 22.04.",
      tags: ["host", "web/nginx", "unsupported:db", "unsupported:provider-hv"],
      supportsWeb: true,
      supportsDocker: false,
      supports1c: false,
      disabledReasons: {
        docker:
          "На web-01 нет Docker Engine (доступен только маркер расхождения /var/lib/docker без /var/run/docker.sock).",
        "1c": "На web-01 не установлен кластер 1С.",
        gpu: "Физический GPU отсутствует на всех стендовых VPS.",
      },
    }),
    makeLiveServer("srv-1c", {
      publicIp: "203.0.113.12",
      standIp: "10.0.1.12",
      connectionMode,
      authorized,
      loggerMode,
      roleSummary: "Stand M/I 1C stub + real PostgreSQL",
      shortDesc: "Сервер 1С:Предприятие 8.3 и PostgreSQL (buh, zup)",
      fullDesc: "Сервер 1С:Предприятие и PostgreSQL с ночным бэкапом в /backup/pg.",
      tags: ["host", "web/apache", "unsupported:1c", "unsupported:db"],
      supportsWeb: true,
      supportsDocker: false,
      supports1c: true,
      disabledReasons: {
        docker: "На srv-1c не установлен Docker Engine.",
        gpu: "Физический GPU отсутствует на всех стендовых VPS.",
      },
    }),
    makeLiveServer("acc-01", {
      publicIp: "203.0.113.13",
      standIp: "10.0.1.13",
      connectionMode,
      authorized,
      loggerMode,
      roleSummary: "Stand M/I Docker host without GPU",
      shortDesc: "Сервер Docker-микросервисов бухгалтерии (5 контейнеров)",
      fullDesc: "Контейнеры acc-api, acc-worker, acc-ocr, redis, postgres без физического GPU.",
      tags: ["host", "docker"],
      supportsWeb: false,
      supportsDocker: true,
      supports1c: false,
      containers: ["acc-api", "acc-worker", "acc-ocr", "redis", "postgres"],
      disabledReasons: {
        web: "На acc-01 нет публичного Nginx/Apache веб-сервера.",
        "1c": "На acc-01 не установлен кластер 1С.",
        gpu: "Физический GPU на acc-01 отсутствует (на ВМ нет nvidia-smi).",
      },
    }),
    makeLiveServer("gw-01", {
      publicIp: "203.0.113.14",
      standIp: "10.0.1.1",
      connectionMode,
      authorized,
      loggerMode,
      roleSummary: "Stand M/I WireGuard gateway (host)",
      shortDesc: "Офисный шлюз WireGuard и nftables",
      fullDesc: "Шлюз офиса с туннелем wg0 и правилами межсетевого экрана nftables.",
      tags: ["host"],
      supportsWeb: false,
      supportsDocker: false,
      supports1c: false,
      disabledReasons: {
        web: "На gw-01 нет веб-сервера Nginx/Apache.",
        docker: "На gw-01 не установлен Docker Engine.",
        "1c": "На gw-01 не установлен кластер 1С.",
        gpu: "Физический GPU отсутствует на всех стендовых VPS.",
      },
    }),
  ];

  if (standId === "I" && connectionMode === "stand_wg") {
    core.push(
      {
        ...makeDbOnlyServer("bad-ssh-closed", "10.0.1.20", ["host"]),
        host_kind: "virtual_target",
        authorized_in_stackhand: false,
        role_summary: "Виртуальная цель отказа SSH: закрытый порт 22",
        capabilities: {
          supports_live_ssh: false,
          supports_web: false,
          supports_docker: false,
          supports_1c: false,
          supports_gpu: false,
          stand_wg_only: true,
          default_containers: [],
          disabled_reasons: {
            live_ssh: "Виртуальная цель отказа SSH доступна только в stand_wg.",
          },
        },
      },
      {
        ...makeDbOnlyServer("bad-ssh-key", "10.0.1.21", ["host"]),
        host_kind: "virtual_target",
        authorized_in_stackhand: false,
        role_summary: "Виртуальная цель отказа SSH: отклонение ключа",
        capabilities: {
          supports_live_ssh: false,
          supports_web: false,
          supports_docker: false,
          supports_1c: false,
          supports_gpu: false,
          stand_wg_only: true,
          default_containers: [],
          disabled_reasons: {
            live_ssh: "Виртуальная цель отказа SSH доступна только в stand_wg.",
          },
        },
      },
    );
  }

  return {
    stand_id: standId,
    connection_mode: connectionMode,
    cafe_count: null,
    servers: core,
  };
}

const MATRIX_ENTRIES: HandleMatrixEntry[] = [
  // Type A
  {
    handle_name: "host.load_peaks",
    role: "local",
    tag: "host",
    kind: "A",
    ui_section: "history",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["history_state.host.cpu_peaks"],
    sources: ["cpu", "mem", "diskio", "gpu", "process"],
    summary_ru: "Исторические пики нагрузки CPU/RAM/disk_io.",
    read_only_reason: null,
  },
  {
    handle_name: "host.volumes_usage",
    role: "local",
    tag: "host",
    kind: "A",
    ui_section: "history",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["history_state.host.volumes"],
    sources: ["volumes"],
    summary_ru: "История заполнения томов за 14 дней.",
    read_only_reason: null,
  },
  {
    handle_name: "host.backup_files",
    role: "local",
    tag: "host",
    kind: "A",
    ui_section: "history",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["history_state.host.backup_files"],
    sources: ["backup_files"],
    summary_ru: "Файлы резервных копий и синхронизация с паспортом.",
    read_only_reason: null,
  },
  {
    handle_name: "web.errors",
    role: "local",
    tag: "web",
    kind: "A",
    ui_section: "history",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["history_state.web.error_events"],
    sources: ["web_errors"],
    summary_ru: "Историческая сводка HTTP-ошибок.",
    read_only_reason: null,
  },
  {
    handle_name: "web.probes",
    role: "local",
    tag: "web",
    kind: "A",
    ui_section: "history",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["history_state.web.probe_outages"],
    sources: ["web_probe"],
    summary_ru: "История HTTP-проб доступности.",
    read_only_reason: null,
  },
  {
    handle_name: "docker.container_events",
    role: "local",
    tag: "docker",
    kind: "A",
    ui_section: "history",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["history_state.docker.container_events"],
    sources: ["container_events"],
    summary_ru: "История событий контейнеров Docker.",
    read_only_reason: null,
  },
  {
    handle_name: "docker.container_resources",
    role: "local",
    tag: "docker",
    kind: "A",
    ui_section: "history",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["history_state.docker.container_resources"],
    sources: ["container_resources"],
    summary_ru: "Историческое потребление ресурсов контейнерами.",
    read_only_reason: null,
  },
  // Type B & Readonly
  {
    handle_name: "host.now_resources",
    role: "local",
    tag: "host",
    kind: "B",
    ui_section: "live",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["live_state.host.cpu_pct"],
    sources: [],
    summary_ru: "Текущая загрузка CPU/RAM и топ-процесс.",
    read_only_reason: null,
  },
  {
    handle_name: "host.now_inventory",
    role: "local",
    tag: "host",
    kind: "B",
    ui_section: "readonly",
    mutability: "read_only_host_fact",
    read_only_sections: ["hardware", "os"],
    control_paths: [],
    sources: [],
    summary_ru: "Инвентаризация ОС и оборудования ВМ.",
    read_only_reason:
      "Разделы hardware (CPU/RAM/GPU/диски) и os (версия ОС/ядра) отражают реальные факты стендовой ВМ и не подделываются песочницей.",
  },
  {
    handle_name: "host.ssh_access",
    role: "local",
    tag: "host",
    kind: "B",
    ui_section: "live",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["live_state.ssh_access.password_auth_enabled"],
    sources: [],
    summary_ru: "Политика SSH и допуск учёток.",
    read_only_reason: null,
  },
  {
    handle_name: "web.now_probe",
    role: "local",
    tag: "web",
    kind: "B",
    ui_section: "live",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["live_state.web.http_status_code"],
    sources: [],
    summary_ru: "Живая HTTP-проба сайта.",
    read_only_reason: null,
  },
  {
    handle_name: "web.cert_expiry",
    role: "local",
    tag: "web",
    kind: "B",
    ui_section: "live",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["live_state.web.cert_remaining_days"],
    sources: [],
    summary_ru: "Остаток дней до истечения TLS-сертификата.",
    read_only_reason: null,
  },
  {
    handle_name: "docker.now_containers",
    role: "local",
    tag: "docker",
    kind: "B",
    ui_section: "live",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["live_state.docker.containers"],
    sources: [],
    summary_ru: "Живые Docker-контейнеры и их статусы.",
    read_only_reason: null,
  },
  // Inspector
  {
    handle_name: "insp.hardware",
    role: "inspector",
    tag: "host",
    kind: "insp",
    ui_section: "readonly",
    mutability: "read_only_host_fact",
    read_only_sections: ["cpu", "memory", "gpu", "disks", "virtualization"],
    control_paths: [],
    sources: [],
    summary_ru: "Осмотр реального оборудования ВМ.",
    read_only_reason:
      "Оборудование ВМ (число vCPU, ОЗУ, отсутствие GPU, диски) является реальным фактом стендовой ВМ и доступно только для чтения.",
  },
  {
    handle_name: "insp.docker_containers",
    role: "inspector",
    tag: "docker",
    kind: "insp",
    ui_section: "live",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["live_state.docker.docker_dir_marker_only"],
    sources: [],
    summary_ru: "Осмотр Docker-контейнеров и маркера /var/lib/docker.",
    read_only_reason: null,
  },
  {
    handle_name: "insp.account_rights",
    role: "inspector",
    tag: "universal",
    kind: "insp",
    ui_section: "live",
    mutability: "mutable",
    read_only_sections: [],
    control_paths: ["live_state.ssh_access.unreadable_sshd_config"],
    sources: [],
    summary_ru: "Проверка прав учётки на осмотр и установку тулкита.",
    read_only_reason: null,
  },
];

export const HANDLES_MATRIX_FIXTURE: HandlesMatrixResponse = {
  total: MATRIX_ENTRIES.length,
  counts_by_kind: { A: 7, B: 6, insp: 3 },
  entries: MATRIX_ENTRIES,
};

export function buildStatusFixture(
  overrides: Partial<SandboxStatusResponse> = {},
): SandboxStatusResponse {
  return {
    checked_at: "2026-12-10T11:30:00Z",
    dry_run: true,
    stackhand: {
      state: "eval_ready",
      url: "http://127.0.0.1:8000",
      env: "eval",
      active_session_id: null,
      protected_install: false,
      server_count: 4,
      can_reset: true,
      diagnostic: "Stackhand запущен в режиме --env eval и готов к синхронному сбросу.",
    },
    ollama: {
      reachable: true,
      url: "http://127.0.0.1:11434",
      available_models: ["qwen3.5:35b-a3b", "gemma4:26b"],
      running_models: [{ name: "qwen3.5:35b-a3b", size_vram_bytes: 21000000000 }],
      configured_profiles: ["qwen3.5-35b-a3b (qwen3.5:35b-a3b)"],
      diagnostic: "Ollama доступна: моделей в хранилище 2, загружено в память 1.",
    },
    keys: {
      evalbot_key_present: true,
      eval_seed_key_present: true,
      known_hosts_present: true,
      keys_dir_hint: "infra/keys",
    },
    ...overrides,
  };
}

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

export const SERVER_INCIDENT_PRESETS_FIXTURE: ServerIncidentPreset[] = [
  {
    preset_id: "web_expiring_tls",
    title: "Истекающий TLS (5 дн.)",
    description: "Уменьшает остаток срока действия TLS-сертификата до 5 дней.",
    category: "web",
    required_capabilities: ["supports_live_ssh", "supports_web"],
    reset_to_default: false,
    live_patch: {
      web: {
        enabled: true,
        service_running: true,
        tls_enabled: true,
        cert_remaining_days: 5,
      },
    },
    history_patch: {},
    authorized_override: null,
  },
  {
    preset_id: "web_5xx_spike",
    title: "Всплеск 5xx + HTTP 503",
    description: "Переводит ответ на HTTP 503 и добавляет ошибки 502/503 в историю.",
    category: "web",
    required_capabilities: ["supports_live_ssh", "supports_web"],
    reset_to_default: false,
    live_patch: {
      web: { enabled: true, service_running: true, http_status_code: 503 },
    },
    history_patch: {
      web: {
        error_events: [
          {
            status_code: 503,
            count: 24,
            top_url: "/price-import",
            first_hours_ago: 3.0,
            last_hours_ago: 0.25,
          },
        ],
        probe_success_rate_pct: 87.5,
      },
    },
    authorized_override: null,
  },
  {
    preset_id: "docker_container_oom",
    title: "Упал контейнер + OOM в логах",
    description: "Останавливает рабочий контейнер с OOMKilled (137).",
    category: "docker",
    required_capabilities: ["supports_live_ssh", "supports_docker"],
    reset_to_default: false,
    live_patch: {
      docker: {
        enabled: true,
        daemon_running: true,
        target_container_patch: {
          preferred_names: ["acc-worker", "orders"],
          status: "exited",
          exit_code: 137,
          log_lines: [
            {
              offset_minutes_ago: 8,
              level: "CRIT",
              message: "Fatal: worker terminated by OOMKiller (OOMKilled exit_code=137)",
            },
          ],
        },
      },
    },
    history_patch: {
      docker: {
        target_container_events: [
          { action: "oom", restarts: 3, exit_code: 137, hours_ago: 1.0 },
          { action: "die", restarts: 3, exit_code: 137, hours_ago: 0.9 },
        ],
      },
    },
    authorized_override: null,
  },
  {
    preset_id: "backup_moved_1c",
    title: "Бэкапы уехали в /mnt/nas/pg + рост диска",
    description: "Переносит каталог бэкапов в /mnt/nas/pg и ускоряет рост тома.",
    category: "1c",
    required_capabilities: ["supports_live_ssh", "supports_1c"],
    reset_to_default: false,
    live_patch: {
      host: {
        backup_target_dir: "/mnt/nas/pg",
        backup_files_present: true,
        nfs_mounted: true,
      },
    },
    history_patch: {
      sync_backup_path_with_passport: true,
      host: {
        backup_dir: "/mnt/nas/pg",
        volumes: [
          {
            mountpoint: "/",
            device: "/dev/vda1",
            capacity_gib: 40.0,
            used_gib: 31.5,
            growth_gib_per_day: 1.85,
            history_days: 14,
          },
        ],
      },
    },
    authorized_override: null,
  },
  {
    preset_id: "host_cpu_peak_and_load",
    title: "Пик CPU ночью + live-воркер",
    description: "Включает live-воркер (CPU 78%, RAM 35%) и добавляет пик CPU.",
    category: "host",
    required_capabilities: ["supports_live_ssh"],
    reset_to_default: false,
    live_patch: {
      host: {
        load_worker_enabled: true,
        cpu_pct: 78.0,
        ram_pct: 35.0,
        top_process_name: "batch-worker",
      },
    },
    history_patch: {
      host: {
        cpu_peaks: [
          {
            hours_ago: 6.0,
            duration_minutes: 45,
            peak_pct: 94.0,
            process_name: "batch-worker",
          },
        ],
      },
    },
    authorized_override: null,
  },
  {
    preset_id: "host_log_permission_denied",
    title: "Пропал доступ к логу (permission_denied)",
    description: "Переводит логгер в permission_denied и закрывает чтение логов.",
    category: "host",
    required_capabilities: ["supports_live_ssh"],
    reset_to_default: false,
    live_patch: { host: { log_files_unreadable: true } },
    history_patch: {
      logger_mode: "permission_denied",
      permission_denied_sources: [],
    },
    authorized_override: null,
  },
  {
    preset_id: "host_logger_stale",
    title: "Устаревший логгер (stale)",
    description: "Переводит логгер в режим stale (8 ч).",
    category: "host",
    required_capabilities: ["supports_live_ssh"],
    reset_to_default: false,
    live_patch: {},
    history_patch: { logger_mode: "stale", stale_hours: 8.0 },
    authorized_override: null,
  },
  {
    preset_id: "host_reset_normal",
    title: "Сброс хоста к норме",
    description: "Возвращает параметры хоста к дефолтам стенда.",
    category: "reset",
    required_capabilities: ["supports_live_ssh"],
    reset_to_default: true,
    live_patch: {},
    history_patch: {},
    authorized_override: null,
  },
];

export function buildPresetsCatalogFixture(
  connectionMode: ConnectionMode = "public",
): PresetsCatalogResponse {
  const byId = new Map(
    SERVER_INCIDENT_PRESETS_FIXTURE.map((p) => [p.preset_id, p]),
  );

  const buildMScenario = (
    mutate: (servers: ServerSandboxConfig[]) => ServerSandboxConfig[],
  ): SandboxDesiredState => {
    const base = buildStandFixture("M", connectionMode);
    return { ...base, servers: mutate(base.servers) };
  };

  const standPresets: StandDemoPreset[] = [
    {
      preset_id: "demo_morning_tls",
      title: "Утренняя диагностика + истекающий TLS на web-01",
      description: "web-01: TLS 5 дн., 5xx/HTTP 503 и пик CPU.",
      stand_id: "M",
      highlights: ["web-01: TLS 5 дн.", "web-01: HTTP 503 + 5xx"],
      desired_state: buildMScenario((servers) =>
        servers.map((srv) => {
          if (srv.host_name !== "web-01") return srv;
          let cur = applyServerIncidentPreset(srv, byId.get("web_expiring_tls")!, srv);
          cur = applyServerIncidentPreset(cur, byId.get("web_5xx_spike")!, srv);
          return applyServerIncidentPreset(cur, byId.get("host_cpu_peak_and_load")!, srv);
        }),
      ),
    },
    {
      preset_id: "demo_mixed_add_gw01",
      title: "Смешанный стенд: web-01 в Stackhand, gw-01 на ручное добавление",
      description: "gw-01 исключён из Stackhand и переведён в absent.",
      stand_id: "M",
      highlights: ["3/4 VPS в Stackhand", "gw-01: Неизвестен"],
      desired_state: buildMScenario((servers) =>
        servers.map((srv) =>
          srv.host_name === "gw-01"
            ? {
                ...deepClone(srv),
                authorized_in_stackhand: false,
                history_state: {
                  ...deepClone(srv.history_state),
                  logger_mode: "absent",
                },
              }
            : srv,
        ),
      ),
    },
    {
      preset_id: "demo_1c_backup_disk",
      title: "Инцидент 1С: бэкапы в /mnt/nas/pg + рост диска",
      description: "srv-1c: бэкапы в /mnt/nas/pg и рост корневого тома.",
      stand_id: "M",
      highlights: ["srv-1c: /mnt/nas/pg", "рост диска 1.85 GiB/сут"],
      desired_state: buildMScenario((servers) =>
        servers.map((srv) =>
          srv.host_name === "srv-1c"
            ? applyServerIncidentPreset(srv, byId.get("backup_moved_1c")!, srv)
            : srv,
        ),
      ),
    },
    {
      preset_id: "demo_logs_denied_docker_down",
      title: "Отказ доступа к логам и упавший контейнер",
      description: "acc-01: OOM контейнера; web-01: permission_denied.",
      stand_id: "M",
      highlights: ["acc-01: acc-worker OOM 137", "web-01: permission_denied"],
      desired_state: buildMScenario((servers) =>
        servers.map((srv) => {
          if (srv.host_name === "acc-01") {
            return applyServerIncidentPreset(srv, byId.get("docker_container_oom")!, srv);
          }
          if (srv.host_name === "web-01") {
            return applyServerIncidentPreset(srv, byId.get("host_log_permission_denied")!, srv);
          }
          return srv;
        }),
      ),
    },
  ];

  return {
    server_presets: deepClone(SERVER_INCIDENT_PRESETS_FIXTURE),
    stand_presets: standPresets,
  };
}

export interface FetchMockOptions {
  initialState?: AppliedStateSnapshot;
  status?: SandboxStatusResponse | (() => Promise<Response> | Response);
  onApply?: (state: SandboxDesiredState) => Promise<Response> | Response;
  onRestoreStandI?: (req: RestoreStandIRequest) => Promise<Response> | Response;
  onJob?: (jobId: string) => Promise<Response> | Response;
}

export function installSandboxFetchMock(options: FetchMockOptions = {}) {
  let currentState: AppliedStateSnapshot = options.initialState
    ? deepClone(options.initialState)
    : {
        applied_stand: null,
        applied_at: null,
        applied_state: null,
        active_job: null,
      };

  const fetchMock = vi.fn(
    async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const urlStr = typeof input === "string" ? input : input.toString();
      const url = new URL(urlStr, "http://127.0.0.1:8090");
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.pathname === "/api/stands" && method === "GET") {
        return jsonResponse(STANDS_LIST_FIXTURE);
      }

      const defaultsMatch = url.pathname.match(/^\/api\/stands\/([^/]+)\/defaults$/);
      if (defaultsMatch && method === "GET") {
        const standId = decodeURIComponent(defaultsMatch[1]!) as StandId;
        const mode = (url.searchParams.get("connection_mode") ?? "public") as ConnectionMode;
        const cafeCount = Number(url.searchParams.get("cafe_count") ?? "20");
        return jsonResponse(buildStandFixture(standId, mode, cafeCount));
      }

      if (url.pathname === "/api/handles-matrix" && method === "GET") {
        return jsonResponse(HANDLES_MATRIX_FIXTURE);
      }

      if (url.pathname === "/api/presets" && method === "GET") {
        const mode = (url.searchParams.get("connection_mode") ?? "public") as ConnectionMode;
        return jsonResponse(buildPresetsCatalogFixture(mode));
      }

      if (url.pathname === "/api/status" && method === "GET") {
        if (typeof options.status === "function") {
          return await options.status();
        }
        return jsonResponse(options.status ?? buildStatusFixture());
      }

      if (url.pathname === "/api/state" && method === "GET") {
        return jsonResponse(currentState);
      }

      if (url.pathname === "/api/apply" && method === "POST") {
        const payload = JSON.parse(String(init?.body ?? "{}")) as SandboxDesiredState;
        if (options.onApply) {
          return await options.onApply(payload);
        }
        const job: ApplyJobState = {
          job_id: "job-test-1",
          stand_id: payload.stand_id,
          connection_mode: payload.connection_mode,
          dry_run: true,
          status: "running",
          started_at: "2026-12-10T11:30:00Z",
          finished_at: null,
          applied_vps_count: 0,
          total_vps_count: payload.servers.filter((s) => s.host_kind === "live_vps").length,
          authorized_count: payload.servers.filter((s) => s.authorized_in_stackhand).length,
          unauthorized_count: payload.servers.filter((s) => !s.authorized_in_stackhand).length,
          steps: [],
          errors: [],
          summary_message: null,
        };
        return jsonResponse(job, 202);
      }

      if (url.pathname === "/api/restore-stand-i" && method === "POST") {
        const payload = JSON.parse(String(init?.body ?? "{}")) as RestoreStandIRequest;
        if (options.onRestoreStandI) {
          return await options.onRestoreStandI(payload);
        }
        const job: ApplyJobState = {
          job_id: "job-restore-stand-i",
          stand_id: "I",
          connection_mode: payload.connection_mode ?? "public",
          dry_run: true,
          status: "running",
          started_at: "2026-12-10T11:40:00Z",
          finished_at: null,
          applied_vps_count: 0,
          total_vps_count: 5,
          authorized_count: 0,
          unauthorized_count: 5,
          steps: [],
          errors: [],
          summary_message: null,
        };
        return jsonResponse(job, 202);
      }

      const jobMatch = url.pathname.match(/^\/api\/jobs\/([^/]+)$/);
      if (jobMatch && method === "GET" && options.onJob) {
        return await options.onJob(decodeURIComponent(jobMatch[1]!));
      }

      return jsonResponse(
        { code: "not_found", message: `Unhandled mock URL ${method} ${url.pathname}`, issues: [] },
        404,
      );
    },
  );

  vi.stubGlobal("fetch", fetchMock);

  return {
    fetchMock,
    setStateSnapshot(next: AppliedStateSnapshot) {
      currentState = deepClone(next);
    },
  };
}

/** Deterministic EventSource test double for SSE (`step` + `complete` + `onerror`). */
export class MockEventSource {
  static instances: MockEventSource[] = [];

  readonly url: string;
  closed = false;
  onerror: ((ev: Event) => void) | null = null;
  private listeners = new Map<string, Array<(ev: Event) => void>>();

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: (ev: Event) => void) {
    const list = this.listeners.get(type) ?? [];
    list.push(listener);
    this.listeners.set(type, list);
  }

  emitStep(event: ApplyStepEvent) {
    const msg = new MessageEvent("step", { data: JSON.stringify(event) });
    for (const fn of this.listeners.get("step") ?? []) {
      fn(msg);
    }
  }

  emitComplete(job: ApplyJobState) {
    const msg = new MessageEvent("complete", { data: JSON.stringify(job) });
    for (const fn of this.listeners.get("complete") ?? []) {
      fn(msg);
    }
  }

  emitError() {
    this.onerror?.(new Event("error"));
  }

  close() {
    this.closed = true;
  }

  static reset() {
    MockEventSource.instances = [];
  }
}

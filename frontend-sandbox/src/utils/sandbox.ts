import type {
  LoggerMode,
  SandboxDesiredState,
  ServerPassportConfig,
  ServerSandboxConfig,
} from "../api/types";

export const STACKHAND_UI_URL = "http://127.0.0.1:8000";
export const CAFE_COUNT_OPTIONS = [4, 15, 16, 20] as const;
export const MAX_PROCESS_NAME_BYTES = 15;
export const MAX_RAM_PCT = 65;

export const QUICK_ADD_TAGS: readonly string[] = [
  "web",
  "web/nginx",
  "web/apache",
  "docker",
  "unsupported:1c",
  "unsupported:db",
  "unsupported:vpn",
];

export interface LoggerModeOption {
  value: LoggerMode;
  label: string;
  shortLabel: string;
  description: string;
}

export const LOGGER_MODE_OPTIONS: readonly LoggerModeOption[] = [
  {
    value: "frozen_synthetic",
    label: "Замороженная синтетика (frozen_synthetic)",
    shortLabel: "Синтетика",
    description:
      "Telegraf остановлен, в /var/log/stackhand записана детерминированная история Type A по параметрам ниже.",
  },
  {
    value: "live_telegraf",
    label: "Живой Telegraf (live_telegraf)",
    shortLabel: "Живой Telegraf",
    description:
      "Синтетическая история дополняется активной работой службы stackhand-telegraf в реальном времени.",
  },
  {
    value: "stale",
    label: "Устаревший журнал (stale)",
    shortLabel: "Устаревший",
    description:
      "Свежих записей нет последние N часов — проверяет реакцию агента на устаревшие данные.",
  },
  {
    value: "empty",
    label: "Пустой каталог (empty)",
    shortLabel: "Пустой",
    description:
      "Каталог /var/log/stackhand существует, но JSONL-источники пусты (проверка no-data сценариев).",
  },
  {
    value: "permission_denied",
    label: "Нет прав чтения (permission_denied)",
    shortLabel: "Нет прав",
    description:
      "Учётке evalbot закрыто чтение выбранных источников Type A (chmod 000) для проверки диагностики прав.",
  },
  {
    value: "absent",
    label: "Без тулкита (absent)",
    shortLabel: "Без тулкита",
    description:
      "Тулкит и Telegraf полностью удалены с VPS — сервер готов к сценарию ручного добавления Add Server.",
  },
];

export interface TypeASourceMeta {
  src: string;
  family: "host" | "web" | "docker";
  label: string;
}

export const ALL_17_TYPE_A_SOURCES: readonly TypeASourceMeta[] = [
  { src: "cpu", family: "host", label: "CPU (cpu)" },
  { src: "mem", family: "host", label: "Память (mem)" },
  { src: "diskio", family: "host", label: "Диск I/O (diskio)" },
  { src: "gpu", family: "host", label: "GPU (gpu)" },
  { src: "process", family: "host", label: "Процессы (process)" },
  { src: "volumes", family: "host", label: "Тома (volumes)" },
  { src: "dirs", family: "host", label: "Каталоги (dirs)" },
  { src: "jobs", family: "host", label: "Задания cron (jobs)" },
  { src: "job_runs", family: "host", label: "Запуски cron (job_runs)" },
  { src: "backup_files", family: "host", label: "Бэкапы (backup_files)" },
  { src: "services", family: "host", label: "Службы (services)" },
  { src: "auth", family: "host", label: "Входы SSH (auth)" },
  { src: "log_errors", family: "host", label: "Ошибки журнала (log_errors)" },
  { src: "web_errors", family: "web", label: "HTTP-ошибки (web_errors)" },
  { src: "web_probe", family: "web", label: "HTTP-пробы (web_probe)" },
  {
    src: "container_resources",
    family: "docker",
    label: "Ресурсы контейнеров (container_resources)",
  },
  {
    src: "container_events",
    family: "docker",
    label: "События контейнеров (container_events)",
  },
];

export function deepClone<T>(value: T): T {
  if (typeof structuredClone === "function") {
    return structuredClone(value);
  }
  return JSON.parse(JSON.stringify(value)) as T;
}

export function countWords(value: string): number {
  const trimmed = value.trim();
  if (!trimmed) {
    return 0;
  }
  return trimmed.split(/\s+/).length;
}

export function utf8ByteLength(value: string): number {
  return new TextEncoder().encode(value).length;
}

export function formatMskTime(isoUtc: string | null | undefined): string {
  if (!isoUtc) {
    return "—";
  }
  const parsed = new Date(isoUtc);
  if (Number.isNaN(parsed.getTime())) {
    return "—";
  }
  try {
    const formatter = new Intl.DateTimeFormat("ru-RU", {
      timeZone: "Europe/Moscow",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
    return `${formatter.format(parsed)} MSK`;
  } catch {
    // Deterministic UTC+3 fallback when ICU timezone data is absent.
    const msk = new Date(parsed.getTime() + 3 * 60 * 60 * 1000);
    const hh = String(msk.getUTCHours()).padStart(2, "0");
    const mm = String(msk.getUTCMinutes()).padStart(2, "0");
    return `${hh}:${mm} MSK`;
  }
}

export function formatRelativeHoursAgo(hours: number): string {
  const normalized = Number.isFinite(hours) ? Math.max(0, hours) : 0;
  const display = Number.isInteger(normalized)
    ? String(normalized)
    : normalized.toFixed(1);
  return `за ${display} ч до применения`;
}

export function formatRelativeMinutesAgo(minutes: number): string {
  const normalized = Number.isFinite(minutes) ? Math.max(0, Math.round(minutes)) : 0;
  return `за ${normalized} мин до применения`;
}

export function getLoggerModeLabel(mode: LoggerMode): string {
  return LOGGER_MODE_OPTIONS.find((opt) => opt.value === mode)?.shortLabel ?? mode;
}

export function hasTagFamily(
  tags: readonly string[],
  family: "host" | "web" | "docker" | "unsupported",
): boolean {
  if (family === "host") {
    return tags.includes("host");
  }
  if (family === "web") {
    return tags.some((t) => t === "web" || t.startsWith("web/"));
  }
  if (family === "docker") {
    return tags.includes("docker");
  }
  return tags.some((t) => t.startsWith("unsupported:"));
}

const DEFAULT_TAG_SHORT_DESCRIPTIONS: Record<string, string> = {
  host: "Базовый Linux-сервер стенда (CPU, ОЗУ, диски, службы, SSH).",
  web: "Веб-сервер Nginx/Apache, HTTP-пробы и TLS-сертификаты.",
  "web/nginx": "Веб-сервер Nginx, HTTP-пробы, журналы доступа и TLS.",
  "web/apache": "Веб-сервер Apache, HTTP-пробы и журналы доступа.",
  docker: "Контейнеры Docker Engine, их ресурсы, события и логи.",
  "unsupported:1c": "Сервер 1С:Предприятие (вне стандартного наблюдения Stackhand).",
  "unsupported:db": "СУБД (PostgreSQL/MariaDB), не поддерживаемая напрямую Stackhand.",
  "unsupported:vpn": "VPN-шлюз / туннель WireGuard (вне стандартного наблюдения).",
  "unsupported:provider-hv": "Гипервизор/маркер провайдера вне зоны ответственности.",
};

const DEFAULT_TAG_FULL_DESCRIPTIONS: Record<string, string> = {
  host: "Базовый Linux-хост стенда: отслеживаются ресурсы CPU/RAM/диски, системные службы, расписание cron, бэкапы, журналы и политика SSH.",
  web: "Контур веб-сервера: отслеживаются HTTP-ошибки, пробы доступности, сроки действия X.509-сертификатов и выдержки из access-журналов.",
  "web/nginx":
    "Публичный веб-сервер Nginx: отслеживаются HTTP-пробы, ошибки 4xx/5xx, TLS-сертификаты и выдержки из журналов доступа.",
  "web/apache":
    "Веб-сервер Apache: отслеживаются публикации приложений, HTTP-пробы, ошибки и журналы доступа.",
  docker:
    "Контур Docker Engine: отслеживаются запущенные и упавшие контейнеры, их потребление CPU/RAM, перезапуски и логи stdout/stderr.",
  "unsupported:1c":
    "Компонент 1С:Предприятие установлен на сервере, но относится к неподдерживаемым технологиям и фиксируется только на уровне паспорта.",
  "unsupported:db":
    "Реляционная СУБД установлена на сервере; внутренние запросы и схемы БД не входят в поддерживаемые ручки Stackhand.",
  "unsupported:vpn":
    "Сетевой VPN-туннель обслуживается на уровне ОС; специализированные ручки для туннеля отсутствуют.",
};

export function validateTagSyntax(rawTag: string): string | null {
  const tag = rawTag.trim();
  if (!tag) {
    return "Введите имя тега.";
  }
  if (/\s/.test(tag)) {
    return "Тег не должен содержать пробелы.";
  }
  if (tag.startsWith("unsupported:") && tag.slice("unsupported:".length).trim().length === 0) {
    return "Для тега unsupported:* укажите имя компонента после двоеточия.";
  }
  return null;
}

export function addTagToPassport(
  passport: ServerPassportConfig,
  rawTag: string,
): { passport: ServerPassportConfig; error: string | null } {
  const tag = rawTag.trim();
  const syntaxError = validateTagSyntax(tag);
  if (syntaxError) {
    return { passport, error: syntaxError };
  }
  if (passport.tags.includes(tag)) {
    return { passport, error: `Тег «${tag}» уже добавлен в паспорт.` };
  }

  const shortDesc =
    DEFAULT_TAG_SHORT_DESCRIPTIONS[tag] ??
    `Компонент «${tag}» на сервере стенда.`;
  const fullDesc =
    DEFAULT_TAG_FULL_DESCRIPTIONS[tag] ??
    `Подробное описание компонента «${tag}» на сервере стенда для паспорта Stackhand.`;

  return {
    passport: {
      ...passport,
      tags: [...passport.tags, tag],
      tags_short_desc: {
        ...passport.tags_short_desc,
        [tag]: shortDesc,
      },
      tags_full_desc: {
        ...passport.tags_full_desc,
        [tag]: fullDesc,
      },
    },
    error: null,
  };
}

export function removeTagFromPassport(
  passport: ServerPassportConfig,
  tag: string,
): ServerPassportConfig {
  if (tag === "host") {
    return passport;
  }
  const nextShort = { ...passport.tags_short_desc };
  const nextFull = { ...passport.tags_full_desc };
  delete nextShort[tag];
  delete nextFull[tag];

  return {
    ...passport,
    tags: passport.tags.filter((t) => t !== tag),
    tags_short_desc: nextShort,
    tags_full_desc: nextFull,
  };
}

export interface PassportValidationResult {
  valid: boolean;
  serverNameError: string | null;
  shortDescError: string | null;
  fullDescError: string | null;
  tagsError: string | null;
  tagShortErrors: Record<string, string>;
  tagFullErrors: Record<string, string>;
  allErrors: string[];
}

export function validatePassportLocal(
  passport: ServerPassportConfig,
): PassportValidationResult {
  const allErrors: string[] = [];

  const nameWords = countWords(passport.server_name);
  let serverNameError: string | null = null;
  if (nameWords < 1 || nameWords >= 5) {
    serverNameError = `Имя сервера должно содержать от 1 до 4 слов (U01: < 5 слов; сейчас ${nameWords}).`;
    allErrors.push(serverNameError);
  }

  const shortWords = countWords(passport.short_desc);
  let shortDescError: string | null = null;
  if (shortWords < 1 || shortWords >= 50) {
    shortDescError = `Краткое описание должно содержать от 1 до 49 слов (U01: < 50 слов; сейчас ${shortWords}).`;
    allErrors.push(shortDescError);
  }

  const fullWords = countWords(passport.full_desc);
  let fullDescError: string | null = null;
  if (fullWords < 1) {
    fullDescError = "Полное описание сервера не может быть пустым.";
    allErrors.push(fullDescError);
  }

  let tagsError: string | null = null;
  if (!passport.tags.includes("host")) {
    tagsError = "Обязательный тег «host» должен присутствовать в паспорте.";
    allErrors.push(tagsError);
  } else if (new Set(passport.tags).size !== passport.tags.length) {
    tagsError = "Список тегов не должен содержать дубликатов.";
    allErrors.push(tagsError);
  } else {
    for (const tag of passport.tags) {
      const syn = validateTagSyntax(tag);
      if (syn) {
        tagsError = syn;
        allErrors.push(syn);
        break;
      }
    }
  }

  const tagShortErrors: Record<string, string> = {};
  const tagFullErrors: Record<string, string> = {};

  for (const tag of passport.tags) {
    const tShort = passport.tags_short_desc[tag] ?? "";
    const tShortWords = countWords(tShort);
    if (tShortWords < 1 || tShortWords > 30) {
      const msg = `Краткое описание тега «${tag}» должно содержать от 1 до 30 слов (сейчас ${tShortWords}).`;
      tagShortErrors[tag] = msg;
      allErrors.push(msg);
    }

    const tFull = passport.tags_full_desc[tag] ?? "";
    const tFullWords = countWords(tFull);
    if (tFullWords < 1) {
      const msg = `Полное описание тега «${tag}» не может быть пустым.`;
      tagFullErrors[tag] = msg;
      allErrors.push(msg);
    }
  }

  return {
    valid: allErrors.length === 0,
    serverNameError,
    shortDescError,
    fullDescError,
    tagsError,
    tagShortErrors,
    tagFullErrors,
    allErrors,
  };
}

export function validateServerLocal(server: ServerSandboxConfig): string[] {
  const errors: string[] = [];
  if (server.authorized_in_stackhand) {
    errors.push(...validatePassportLocal(server.passport).allErrors);
  }
  if (server.host_kind === "live_vps") {
    const procBytes = utf8ByteLength(server.live_state.host.top_process_name.trim());
    if (procBytes === 0) {
      errors.push("Имя топ-процесса (live) не может быть пустым.");
    } else if (procBytes > MAX_PROCESS_NAME_BYTES) {
      errors.push(
        `Имя топ-процесса превышает лимит 15 байт UTF-8 (сейчас ${procBytes} байт).`,
      );
    }
    if (server.live_state.host.ram_pct < 0 || server.live_state.host.ram_pct > MAX_RAM_PCT) {
      errors.push(`Загрузка RAM (live) должна быть в диапазоне 0..${MAX_RAM_PCT}%.`);
    }
  }
  return errors;
}

export function isServerModified(
  server: ServerSandboxConfig,
  baseline: ServerSandboxConfig | undefined,
): boolean {
  if (!baseline) {
    return true;
  }
  return JSON.stringify(server) !== JSON.stringify(baseline);
}

export function countModifiedServers(
  draft: SandboxDesiredState | null,
  baseline: SandboxDesiredState | null,
): number {
  if (!draft || !baseline) {
    return 0;
  }
  if (
    draft.stand_id !== baseline.stand_id ||
    draft.connection_mode !== baseline.connection_mode ||
    draft.cafe_count !== baseline.cafe_count
  ) {
    return draft.servers.length;
  }
  const baseByName = new Map(baseline.servers.map((s) => [s.host_name, s]));
  let count = 0;
  for (const srv of draft.servers) {
    if (isServerModified(srv, baseByName.get(srv.host_name))) {
      count += 1;
    }
  }
  return count;
}

export function pluralizeRu(
  n: number,
  one: string,
  few: string,
  many: string,
): string {
  const abs = Math.abs(Math.trunc(n));
  const mod100 = abs % 100;
  const mod10 = abs % 10;
  if (mod100 >= 11 && mod100 <= 14) {
    return many;
  }
  if (mod10 === 1) {
    return one;
  }
  if (mod10 >= 2 && mod10 <= 4) {
    return few;
  }
  return many;
}

export function pluralizeHosts(count: number): string {
  return `${count} ${pluralizeRu(count, "хост", "хоста", "хостов")}`;
}

export function formatRecordsCountRu(count: number): string {
  return `${count} ${pluralizeRu(count, "запись", "записи", "записей")}`;
}

export function formatModifiedHostsRu(count: number): string {
  const verb = pluralizeRu(count, "изменён", "изменены", "изменено");
  const noun = pluralizeRu(count, "хост", "хоста", "хостов");
  return `${verb} ${count} ${noun}`;
}

const RUSSIAN_HOST_ROLE_MAP: Readonly<Record<string, string>> = {
  "web-01": "Веб-сервер Nginx / PHP",
  "srv-1c": "Сервер 1С + PostgreSQL",
  "acc-01": "Docker-хост сервисов",
  "gw-01": "WireGuard-шлюз",
  "cafe-05": "Мини-сервер кафе",
  "bad-ssh": "Цель проверки ошибок SSH",
};

export function getRussianHostRole(server: ServerSandboxConfig): string {
  const key = server.host_name.trim().toLowerCase();
  if (key in RUSSIAN_HOST_ROLE_MAP) {
    return RUSSIAN_HOST_ROLE_MAP[key]!;
  }
  if (key.startsWith("bad-ssh") || server.host_kind === "virtual_target") {
    return "Цель проверки ошибок SSH";
  }
  if (server.host_kind === "db_only") {
    if (key.startsWith("office-")) {
      return "Офисный сервер (только БД)";
    }
    if (key.startsWith("cafe-")) {
      return "Сервер кафе (только БД)";
    }
    return "Сервер (только БД)";
  }
  const raw = server.role_summary.trim();
  if (!raw || /^stand\s+[mik]/i.test(raw) || /^[a-z0-9\s/()+:,.-]+$/i.test(raw)) {
    return "Стендовый Linux-сервер";
  }
  return raw;
}

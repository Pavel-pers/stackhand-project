export type OperatorEnumTone = "ok" | "warn" | "fail" | "info" | "neutral";

export interface OperatorEnumMeta {
  code: string;
  shortRu: string | null;
  descriptionRu: string;
  tone: OperatorEnumTone;
}

export interface OperatorLegendItem {
  codes: readonly string[];
  descriptionRu: string;
  tone: OperatorEnumTone;
}

export interface OperatorLegendSection {
  id: string;
  title: string;
  subtitle: string;
  items: readonly OperatorLegendItem[];
}

export type TraceEventFamily =
  | "turn"
  | "model"
  | "tool"
  | "tool_error"
  | "add"
  | "session"
  | "state"
  | "other";

export const OPERATOR_PATH_ENUMS: Readonly<Record<string, OperatorEnumMeta>> = {
  work: {
    code: "work",
    shortRu: "чат",
    descriptionRu: "рабочий чат",
    tone: "info",
  },
  add: {
    code: "add",
    shortRu: "добавление",
    descriptionRu: "добавление сервера",
    tone: "ok",
  },
  preflight: {
    code: "preflight",
    shortRu: "проверка",
    descriptionRu: "проверка SSH/прав формы",
    tone: "neutral",
  },
  delete: {
    code: "delete",
    shortRu: "удаление",
    descriptionRu: "удаление сервера",
    tone: "warn",
  },
  replay: {
    code: "replay",
    shortRu: "повтор",
    descriptionRu: "воспроизведение (replay)",
    tone: "neutral",
  },
};

export const OPERATOR_OUTCOME_ENUMS: Readonly<Record<string, OperatorEnumMeta>> = {
  // Success / completion (green)
  ok: {
    code: "ok",
    shortRu: "успех",
    descriptionRu: "выполнено успешно",
    tone: "ok",
  },
  answered: {
    code: "answered",
    shortRu: "ответ",
    descriptionRu: "ответ получен",
    tone: "ok",
  },
  added: {
    code: "added",
    shortRu: "добавлен",
    descriptionRu: "сервер добавлен",
    tone: "ok",
  },
  answer: {
    code: "answer",
    shortRu: "ответ",
    descriptionRu: "завершение запуска / готовый ответ",
    tone: "ok",
  },
  completed: {
    code: "completed",
    shortRu: "завершён",
    descriptionRu: "завершение запуска / готовый ответ",
    tone: "ok",
  },
  finish_run: {
    code: "finish_run",
    shortRu: "финал",
    descriptionRu: "завершение запуска / готовый ответ",
    tone: "ok",
  },
  ready: {
    code: "ready",
    shortRu: "готов",
    descriptionRu: "тулкит готов / запись зафиксирована в SQLite",
    tone: "ok",
  },
  saved: {
    code: "saved",
    shortRu: "сохранено",
    descriptionRu: "тулкит готов / запись зафиксирована в SQLite",
    tone: "ok",
  },
  committed: {
    code: "committed",
    shortRu: "зафиксир.",
    descriptionRu: "тулкит готов / запись зафиксирована в SQLite",
    tone: "ok",
  },
  allow: {
    code: "allow",
    shortRu: "разрешено",
    descriptionRu: "проверка пройдена успешно",
    tone: "ok",
  },
  allowed: {
    code: "allowed",
    shortRu: "разрешено",
    descriptionRu: "проверка пройдена успешно",
    tone: "ok",
  },
  success: {
    code: "success",
    shortRu: "успех",
    descriptionRu: "выполнено успешно",
    tone: "ok",
  },

  // Wait / retry / escalation / limits / interruption (amber/orange)
  wait: {
    code: "wait",
    shortRu: "ждёт",
    descriptionRu: "ожидание ввода инженера (вопрос или карточка)",
    tone: "warn",
  },
  retry: {
    code: "retry",
    shortRu: "повтор",
    descriptionRu: "повтор хода после замечания формата/схемы",
    tone: "warn",
  },
  remark: {
    code: "remark",
    shortRu: "замечание",
    descriptionRu: "замечание инженера по карточке",
    tone: "warn",
  },
  escalate: {
    code: "escalate",
    shortRu: "эскалация",
    descriptionRu: "эскалация из локального агента оркестратору",
    tone: "warn",
  },
  handoff: {
    code: "handoff",
    shortRu: "передача",
    descriptionRu: "передача результатов осмотра куратору",
    tone: "warn",
  },
  interrupted: {
    code: "interrupted",
    shortRu: "прервано",
    descriptionRu: "прервано закрытием подграфа (model_limit)",
    tone: "warn",
  },
  stopped: {
    code: "stopped",
    shortRu: "остановлен",
    descriptionRu: "остановлен инженером",
    tone: "warn",
  },
  exhausted: {
    code: "exhausted",
    shortRu: "лимит",
    descriptionRu: "исчерпан лимит",
    tone: "warn",
  },
  model_limit: {
    code: "model_limit",
    shortRu: "лимит мод.",
    descriptionRu: "исчерпан лимит модели",
    tone: "warn",
  },
  tool_limit: {
    code: "tool_limit",
    shortRu: "лимит инстр.",
    descriptionRu: "исчерпан лимит инструментов",
    tone: "warn",
  },
  in_progress: {
    code: "in_progress",
    shortRu: "в работе",
    descriptionRu: "не завершён / нет финала",
    tone: "warn",
  },
  cancelled: {
    code: "cancelled",
    shortRu: "отменено",
    descriptionRu: "выполнение отменено",
    tone: "warn",
  },

  // Errors / rejections / denials (red)
  error: {
    code: "error",
    shortRu: "ошибка",
    descriptionRu: "ошибка инструмента, транспорта или SSH",
    tone: "fail",
  },
  rejected: {
    code: "rejected",
    shortRu: "отклонён",
    descriptionRu: "вызов отклонён харнесом до исполнения (формат/квота) или запрос отклонён",
    tone: "fail",
  },
  deny: {
    code: "deny",
    shortRu: "отказ",
    descriptionRu: "отказ добавления",
    tone: "fail",
  },
  denied: {
    code: "denied",
    shortRu: "отказ",
    descriptionRu: "добавление отклонено",
    tone: "fail",
  },
  failed_clean: {
    code: "failed_clean",
    shortRu: "сбой (чисто)",
    descriptionRu: "сбой установки (чистый откат)",
    tone: "fail",
  },
  failed_residual: {
    code: "failed_residual",
    shortRu: "сбой (остатки)",
    descriptionRu: "сбой установки (есть остатки)",
    tone: "fail",
  },
  internal_error: {
    code: "internal_error",
    shortRu: "внутр. сбой",
    descriptionRu: "внутренняя ошибка",
    tone: "fail",
  },
  failed: {
    code: "failed",
    shortRu: "сбой",
    descriptionRu: "завершилось с ошибкой",
    tone: "fail",
  },
  timeout: {
    code: "timeout",
    shortRu: "таймаут",
    descriptionRu: "превышено время ожидания",
    tone: "fail",
  },
  lost: {
    code: "lost",
    shortRu: "потеряно",
    descriptionRu: "результат вызова потерян",
    tone: "fail",
  },

  // Informational / progression (blue)
  continue: {
    code: "continue",
    shortRu: "след. шаг",
    descriptionRu: "следующий шаг в том же запуске",
    tone: "info",
  },
  started: {
    code: "started",
    shortRu: "запущен",
    descriptionRu: "этап запущен",
    tone: "info",
  },
  shown: {
    code: "shown",
    shortRu: "показана",
    descriptionRu: "карточка показана инженеру",
    tone: "info",
  },
  delegate: {
    code: "delegate",
    shortRu: "поручение",
    descriptionRu: "поручение локальному агенту на сервере",
    tone: "info",
  },
  confirm: {
    code: "confirm",
    shortRu: "согласие",
    descriptionRu: "согласие инженера принято",
    tone: "info",
  },
  accepted: {
    code: "accepted",
    shortRu: "принято",
    descriptionRu: "согласие инженера принято",
    tone: "info",
  },
  close: {
    code: "close",
    shortRu: "закрытие",
    descriptionRu: "закрытие сессии",
    tone: "info",
  },
  info: {
    code: "info",
    shortRu: "инфо",
    descriptionRu: "информационное событие",
    tone: "info",
  },
};

export function lookupPathEnum(raw: string): OperatorEnumMeta {
  const key = raw.trim().toLowerCase();
  const found = OPERATOR_PATH_ENUMS[key];
  if (found) {
    return found;
  }
  return {
    code: raw,
    shortRu: null,
    descriptionRu: raw,
    tone: "neutral",
  };
}

export function lookupOutcomeEnum(raw: string): OperatorEnumMeta {
  const key = raw.trim().toLowerCase();
  const found = OPERATOR_OUTCOME_ENUMS[key];
  if (found) {
    return found;
  }
  return {
    code: raw,
    shortRu: null,
    descriptionRu: raw,
    tone: "neutral",
  };
}

export interface StepOutcomeDisplayMeta extends OperatorEnumMeta {
  title: string;
}

/**
 * Resolve the visual `Исход` badge metadata for a trace step.
 * For `model.finished` / `model.attempt.finished` where transport succeeded (`ok`)
 * yet harness schema/format validation failed (`format_valid === false`), downgrade
 * the bright green `ok успех` pill to an amber warning pill (`ok формат ✗`) so
 * operators never confuse a format-rejected turn with a healthy step.
 */
export function resolveStepOutcomeMeta(params: {
  kind: string;
  primaryValue: string;
  formatValid: boolean | null;
  httpStatus: number | null;
}): StepOutcomeDisplayMeta {
  const base = lookupOutcomeEnum(params.primaryValue);
  const kindNorm = params.kind.trim().toLowerCase();
  const isModelFinished =
    kindNorm === "model.finished" || kindNorm === "model.attempt.finished";

  if (isModelFinished && base.code === "ok" && params.formatValid === false) {
    const statusDetail =
      params.httpStatus !== null
        ? `status=ok, HTTP ${params.httpStatus}`
        : "status=ok";
    const descriptionRu = `Модель ответила (${statusDetail}), но ответ не прошёл проверку формата/схемы (format_valid=false)`;
    return {
      code: "ok",
      shortRu: "формат ✗",
      descriptionRu,
      tone: "warn",
      title: descriptionRu,
    };
  }

  return {
    ...base,
    title: `${base.code}: ${base.descriptionRu}`,
  };
}

function buildLegendItem(
  dict: Readonly<Record<string, OperatorEnumMeta>>,
  codes: readonly string[],
  descriptionOverride?: string,
): OperatorLegendItem {
  const firstCode = codes[0] ?? "";
  const firstMeta = dict[firstCode.toLowerCase()];
  return {
    codes,
    descriptionRu: descriptionOverride ?? firstMeta?.descriptionRu ?? firstCode,
    tone: firstMeta?.tone ?? "neutral",
  };
}

export const REQUESTS_PATH_LEGEND_ITEMS: readonly OperatorLegendItem[] = [
  buildLegendItem(OPERATOR_PATH_ENUMS, ["work"]),
  buildLegendItem(OPERATOR_PATH_ENUMS, ["add"]),
  buildLegendItem(OPERATOR_PATH_ENUMS, ["preflight"]),
  buildLegendItem(OPERATOR_PATH_ENUMS, ["delete"]),
];

export const REQUESTS_OUTCOME_LEGEND_ITEMS: readonly OperatorLegendItem[] = [
  buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["answered"]),
  buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["added"]),
  buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["deny"]),
  buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["rejected"], "запрос отклонён"),
  buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["stopped"]),
  buildLegendItem(
    OPERATOR_OUTCOME_ENUMS,
    ["exhausted", "model_limit", "tool_limit"],
    "исчерпан лимит",
  ),
  buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["internal_error"]),
  buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["in_progress", "н/д"], "не завершён / нет финала"),
];

export const TRACE_ENUM_LEGEND_SECTIONS: readonly OperatorLegendSection[] = [
  {
    id: "turn",
    title: "Переходы хода",
    subtitle: "turn",
    items: [
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["continue"]),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["retry"]),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["wait"]),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["delegate"]),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["handoff"]),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["escalate"]),
      buildLegendItem(
        OPERATOR_OUTCOME_ENUMS,
        ["answer", "completed", "finish_run"],
        "завершение запуска / готовый ответ",
      ),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["close"]),
    ],
  },
  {
    id: "model-tool-ssh",
    title: "Модель, инструменты и SSH",
    subtitle: "model / tool / ssh",
    items: [
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["ok"]),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["error"]),
      buildLegendItem(
        OPERATOR_OUTCOME_ENUMS,
        ["rejected"],
        "вызов отклонён харнесом до исполнения (формат/квота)",
      ),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["interrupted"]),
    ],
  },
  {
    id: "add-session",
    title: "Этапы добавления и сессия",
    subtitle: "add.step / request / session",
    items: [
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["started"]),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["shown"]),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["remark"]),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["confirm", "accepted"], "согласие инженера принято"),
      buildLegendItem(
        OPERATOR_OUTCOME_ENUMS,
        ["ready", "saved", "committed"],
        "тулкит готов / запись зафиксирована в SQLite",
      ),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["added"]),
      buildLegendItem(OPERATOR_OUTCOME_ENUMS, ["deny", "denied"], "добавление отклонено"),
      buildLegendItem(
        OPERATOR_OUTCOME_ENUMS,
        ["failed_clean", "failed_residual"],
        "сбой установки (чистый откат / есть остатки)",
      ),
    ],
  },
];

const KEY_EVENT_EXACT = new Set([
  "add.step",
  "ssh.attempt",
  "server.deleted",
  "system.error",
  "feedback",
  "message",
]);

const KEY_EVENT_PREFIXES = [
  "request.",
  "session.",
  "turn.",
  "model.",
  "tool.",
  "agent.",
  "add.",
  "ssh.",
  "server.",
  "system.",
  "feedback.",
  "message.",
];

/**
 * True for key diagnostic steps shown in the "Ключевые шаги" quick-filter mode.
 * Excludes verbose `state.read`, `state.write`, and `status` chatter.
 */
export function isKeyTraceEventKind(kind: string): boolean {
  const normalized = kind.trim().toLowerCase();
  if (KEY_EVENT_EXACT.has(normalized)) {
    return true;
  }
  return KEY_EVENT_PREFIXES.some((prefix) => normalized.startsWith(prefix));
}

/**
 * Classify an event kind into a visual family for subtle left-border / row-tint scanning.
 */
export function classifyEventFamily(
  kind: string,
  outcome: string | null = null,
  errorCode: string | null = null,
): TraceEventFamily {
  const k = kind.trim().toLowerCase();
  if (k === "tool.rejected" || (k.startsWith("tool.") && (outcome === "error" || errorCode !== null))) {
    return "tool_error";
  }
  if (k.startsWith("turn.")) {
    return "turn";
  }
  if (k.startsWith("model.")) {
    return "model";
  }
  if (k.startsWith("tool.") || k.startsWith("ssh.")) {
    return "tool";
  }
  if (k === "add.step" || k.startsWith("add.")) {
    return "add";
  }
  if (k.startsWith("session.") || k.startsWith("request.") || k.startsWith("agent.")) {
    return "session";
  }
  if (k.startsWith("state.") || k === "status" || k.startsWith("status.")) {
    return "state";
  }
  return "other";
}

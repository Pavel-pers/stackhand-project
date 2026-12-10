import type {
  ConnectionMode,
  SandboxStatusResponse,
  StandId,
  StandSummary,
} from "../api/types";
import { STACKHAND_UI_URL } from "../utils/sandbox";

export interface SandboxHeaderProps {
  stands: StandSummary[];
  activeStandId: StandId;
  connectionMode: ConnectionMode;
  status: SandboxStatusResponse | null;
  statusLoading: boolean;
  statusError: string | null;
  disabledSwitching: boolean;
  onSelectStand: (standId: StandId) => void;
  onSelectConnectionMode: (mode: ConnectionMode) => void;
  onRefreshStatus: () => void;
}

const STAND_SHORT_SUBTITLES: Record<StandId, string> = {
  M: "4 живых VPS · парк",
  I: "4 VPS · чистый старт",
  K: "cafe-05 + 5 в БД",
  "K-20": "Только БД · 4–20 кафе",
};

const STAND_ORDER: readonly StandId[] = ["M", "I", "K", "K-20"];

export function SandboxHeader({
  stands,
  activeStandId,
  connectionMode,
  status,
  statusLoading,
  statusError,
  disabledSwitching,
  onSelectStand,
  onSelectConnectionMode,
  onRefreshStatus,
}: SandboxHeaderProps) {
  const stackhandHref = status?.stackhand.url || STACKHAND_UI_URL;
  const standById = new Map(stands.map((s) => [s.stand_id, s]));

  const renderStackhandBadge = () => {
    if (statusError) {
      return (
        <div
          className="status-pill status-pill--danger"
          data-testid="status-stackhand"
          title={statusError}
        >
          <span className="status-dot status-dot--danger" aria-hidden="true" />
          <span className="status-pill__label">Stackhand:</span>
          <span className="status-pill__value">ошибка статуса</span>
        </div>
      );
    }
    if (!status) {
      return (
        <div className="status-pill status-pill--neutral" data-testid="status-stackhand">
          <span className="status-dot status-dot--neutral" aria-hidden="true" />
          <span className="status-pill__label">Stackhand:</span>
          <span className="status-pill__value">проверка…</span>
        </div>
      );
    }

    const sh = status.stackhand;
    if (sh.state === "eval_ready") {
      const countText =
        sh.server_count !== null ? ` · ${sh.server_count} серв.` : "";
      return (
        <div
          className="status-pill status-pill--ok"
          data-testid="status-stackhand"
          title={sh.diagnostic}
        >
          <span className="status-dot status-dot--ok" aria-hidden="true" />
          <span className="status-pill__label">Stackhand:</span>
          <span className="status-pill__value">eval готов{countText}</span>
        </div>
      );
    }

    if (sh.state === "protected_install") {
      return (
        <div
          className="status-pill status-pill--warn"
          data-testid="status-stackhand"
          title={sh.diagnostic}
        >
          <span className="status-dot status-dot--warn" aria-hidden="true" />
          <span className="status-pill__label">Stackhand:</span>
          <span className="status-pill__value">идёт установка</span>
        </div>
      );
    }

    if (sh.state === "client_mode") {
      return (
        <div
          className="status-pill status-pill--danger"
          data-testid="status-stackhand"
          title={sh.diagnostic}
        >
          <span className="status-dot status-dot--danger" aria-hidden="true" />
          <span className="status-pill__label">Stackhand:</span>
          <span className="status-pill__value">client — сброс недоступен</span>
        </div>
      );
    }

    return (
      <div
        className="status-pill status-pill--muted"
        data-testid="status-stackhand"
        title={sh.diagnostic}
      >
        <span className="status-dot status-dot--warn" aria-hidden="true" />
        <span className="status-pill__label">Stackhand:</span>
        <span className="status-pill__value">offline — SQLite fallback</span>
      </div>
    );
  };

  const renderOllamaBadge = () => {
    if (!status) {
      return (
        <div className="status-pill status-pill--neutral" data-testid="status-ollama">
          <span className="status-dot status-dot--neutral" aria-hidden="true" />
          <span className="status-pill__label">Ollama:</span>
          <span className="status-pill__value">—</span>
        </div>
      );
    }
    const ol = status.ollama;
    if (!ol.reachable) {
      return (
        <div
          className="status-pill status-pill--danger"
          data-testid="status-ollama"
          title={ol.diagnostic}
        >
          <span className="status-dot status-dot--danger" aria-hidden="true" />
          <span className="status-pill__label">Ollama:</span>
          <span className="status-pill__value">недоступна</span>
        </div>
      );
    }

    const runningNames = ol.running_models.map((m) => m.name);
    const runningText =
      runningNames.length > 0
        ? `в памяти: ${runningNames.slice(0, 2).join(", ")}${
            runningNames.length > 2 ? ` +${runningNames.length - 2}` : ""
          }`
        : "в памяти: 0";
    const availText = `доступно: ${ol.available_models.length}`;

    return (
      <div
        className="status-pill status-pill--ok"
        data-testid="status-ollama"
        title={`${ol.diagnostic} Доступные: ${ol.available_models.join(", ") || "нет"}`}
      >
        <span className="status-dot status-dot--ok" aria-hidden="true" />
        <span className="status-pill__label">Ollama:</span>
        <span className="status-pill__value">
          {runningText} · {availText}
        </span>
      </div>
    );
  };

  const renderKeysBadge = () => {
    if (!status) {
      return (
        <div className="status-pill status-pill--neutral" data-testid="status-keys">
          <span className="status-dot status-dot--neutral" aria-hidden="true" />
          <span className="status-pill__label">Ключи:</span>
          <span className="status-pill__value">—</span>
        </div>
      );
    }

    const keys = status.keys;
    const missing: string[] = [];
    if (!keys.evalbot_key_present) missing.push("evalbot");
    if (!keys.eval_seed_key_present) missing.push("eval-seed");
    if (!keys.known_hosts_present) missing.push("known_hosts");

    if (missing.length === 0) {
      return (
        <div
          className="status-pill status-pill--ok"
          data-testid="status-keys"
          title={`Все ключи на месте (${keys.keys_dir_hint}): evalbot, eval-seed, known_hosts`}
        >
          <span className="status-dot status-dot--ok" aria-hidden="true" />
          <span className="status-pill__value">Ключи: OK</span>
        </div>
      );
    }

    return (
      <div
        className="status-pill status-pill--warn"
        data-testid="status-keys"
        title={`Отсутствуют файлы в ${keys.keys_dir_hint}: ${missing.join(", ")}`}
      >
        <span className="status-dot status-dot--warn" aria-hidden="true" />
        <span className="status-pill__value">
          Ключи: нет {missing.join(", ")}
        </span>
      </div>
    );
  };

  const showStatusWarningBanner =
    status?.stackhand.state === "protected_install" ||
    status?.stackhand.state === "client_mode" ||
    Boolean(statusError);

  return (
    <header className="sb-header">
      <div className="sb-header__inner">
        <div className="sb-header__top">
          <div className="sb-brand">
            <div className="sb-brand__mark" aria-hidden="true">
              <svg viewBox="0 0 28 28" width="22" height="22" fill="none">
                <path
                  d="M4 9.5 14 4l10 5.5v9L14 24 4 18.5v-9Z"
                  fill="#14b8a6"
                  fillOpacity="0.22"
                  stroke="#2dd4bf"
                  strokeWidth="1.8"
                />
                <path
                  d="m10 12 4-2.2 4 2.2v4.4L14 18.6 10 16.4V12Z"
                  fill="#38bdf8"
                />
              </svg>
            </div>
            <div className="sb-brand__text">
              <div className="sb-brand__title-row">
                <h1 className="sb-brand__title">Stackhand Sandbox</h1>
                <span className="sb-badge-control">SANDBOX</span>
                {status?.dry_run && (
                  <span
                    className="sb-badge-dryrun"
                    title="Сервер песочницы запущен в режиме --dry-run (без SSH-мутаций и изменений БД)"
                  >
                    DRY-RUN
                  </span>
                )}
              </div>
              <p className="sb-brand__subtitle">
                Пульт управления стендами M · I · K · K-20
              </p>
            </div>
          </div>

          <div className="sb-header__right">
            <div className="sb-status-group" aria-label="Статус окружения">
              {renderStackhandBadge()}
              {renderOllamaBadge()}
              {renderKeysBadge()}
              <button
                type="button"
                className={`sb-icon-btn ${statusLoading ? "sb-icon-btn--loading" : ""}`}
                onClick={onRefreshStatus}
                disabled={statusLoading}
                aria-label="Обновить статус"
                title="Обновить статус окружения (/api/status)"
                data-testid="btn-refresh-status"
              >
                <svg
                  className="sb-icon-btn__svg"
                  viewBox="0 0 20 20"
                  width="15"
                  height="15"
                  fill="none"
                  aria-hidden="true"
                >
                  <path
                    d="M16.5 10a6.5 6.5 0 1 1-1.68-4.36M16.5 4.25v3.25h-3.25"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              </button>
            </div>

            <a
              href={stackhandHref}
              target="_blank"
              rel="noopener noreferrer"
              className="sb-external-link"
            >
              Открыть Stackhand (:8000) ↗
            </a>
          </div>
        </div>

        <div className="sb-header__controls">
          <div className="sb-stand-tabs" role="tablist" aria-label="Выбор стенда">
            {STAND_ORDER.map((standId) => {
              const summary = standById.get(standId);
              const isActive = activeStandId === standId;
              return (
                <button
                  key={standId}
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  disabled={disabledSwitching}
                  className={`sb-stand-tab ${isActive ? "sb-stand-tab--active" : ""}`}
                  onClick={() => onSelectStand(standId)}
                  title={summary?.description ?? STAND_SHORT_SUBTITLES[standId]}
                  data-testid={`stand-tab-${standId}`}
                >
                  <span className="sb-stand-tab__id">Стенд {standId}</span>
                  <span className="sb-stand-tab__meta">
                    {STAND_SHORT_SUBTITLES[standId]}
                  </span>
                </button>
              );
            })}
          </div>

          <div className="sb-net-control">
            <div
              className="sb-segmented"
              role="group"
              aria-label="Сетевой режим подключения"
            >
              <button
                type="button"
                disabled={disabledSwitching}
                className={`sb-segmented__btn ${
                  connectionMode === "public" ? "sb-segmented__btn--active" : ""
                }`}
                onClick={() => onSelectConnectionMode("public")}
                aria-pressed={connectionMode === "public"}
                data-testid="mode-public"
              >
                public
              </button>
              <button
                type="button"
                disabled={disabledSwitching}
                className={`sb-segmented__btn ${
                  connectionMode === "stand_wg" ? "sb-segmented__btn--active" : ""
                }`}
                onClick={() => onSelectConnectionMode("stand_wg")}
                aria-pressed={connectionMode === "stand_wg"}
                data-testid="mode-stand_wg"
              >
                stand_wg
              </button>
            </div>
            <span className="sb-net-control__hint">
              В <code>stand_wg</code> в стенде I появляются цели <code>bad-ssh</code>
            </span>
          </div>
        </div>

        {showStatusWarningBanner && (
          <div
            className={`sb-header-alert ${
              status?.stackhand.state === "protected_install"
                ? "sb-header-alert--warn"
                : "sb-header-alert--danger"
            }`}
            role="alert"
            data-testid="header-status-warning"
          >
            {status?.stackhand.state === "protected_install" && (
              <>
                <strong>Применение временно заблокировано:</strong>{" "}
                {status.stackhand.diagnostic}
              </>
            )}
            {status?.stackhand.state === "client_mode" && (
              <>
                <strong>Сброс Stackhand недоступен:</strong>{" "}
                {status.stackhand.diagnostic}
              </>
            )}
            {statusError &&
              status?.stackhand.state !== "protected_install" &&
              status?.stackhand.state !== "client_mode" && (
                <>
                  <strong>Ошибка проверки статуса:</strong> {statusError}
                </>
              )}
          </div>
        )}
      </div>
    </header>
  );
}

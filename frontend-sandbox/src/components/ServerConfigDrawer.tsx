import { useEffect, useState } from "react";
import type {
  HandleMatrixEntry,
  ServerSandboxConfig,
} from "../api/types";
import { validateServerLocal } from "../utils/sandbox";
import { HistoryStateTab } from "./drawer/HistoryStateTab";
import { LiveStateTab } from "./drawer/LiveStateTab";
import { PassportPresenceSection } from "./drawer/PassportPresenceSection";

export interface ServerConfigDrawerProps {
  server: ServerSandboxConfig | null;
  matrixEntries: HandleMatrixEntry[];
  onChange: (updated: ServerSandboxConfig) => void;
  onResetServer: (hostName: string) => void;
  onClose: () => void;
}

type DrawerTab = "passport" | "live" | "history";

export function ServerConfigDrawer({
  server,
  matrixEntries,
  onChange,
  onResetServer,
  onClose,
}: ServerConfigDrawerProps) {
  const [activeTab, setActiveTab] = useState<DrawerTab>("passport");

  useEffect(() => {
    setActiveTab("passport");
  }, [server?.host_name]);

  useEffect(() => {
    if (!server) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [server, onClose]);

  if (!server) {
    return null;
  }

  const errors = validateServerLocal(server);
  const hostKindLabel =
    server.host_kind === "live_vps"
      ? "Живой VPS"
      : server.host_kind === "virtual_target"
        ? "Виртуальная цель (stand_wg)"
        : "Только в БД Stackhand";

  return (
    <div
      className="sb-drawer-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          onClose();
        }
      }}
    >
      <aside
        className="sb-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="drawer-server-title"
        data-testid="server-config-drawer"
      >
        <header className="sb-drawer__header">
          <div className="sb-drawer__title-block">
            <div className="sb-drawer__title-row">
              <h3 id="drawer-server-title" className="sb-drawer__title">
                {server.host_name}
              </h3>
              <code className="sb-tile__ip">{server.ip}</code>
              <span className="sb-pill sb-pill--sm sb-pill--neutral">
                {hostKindLabel}
              </span>
            </div>
            <p className="sb-drawer__subtitle">{server.role_summary}</p>
          </div>
          <button
            type="button"
            className="sb-drawer__close"
            onClick={onClose}
            aria-label="Закрыть панель настройки сервера"
            data-testid="drawer-close-btn"
          >
            ✕
          </button>
        </header>

        <nav
          className="sb-drawer__tabs"
          role="tablist"
          aria-label="Разделы настройки сервера"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "passport"}
            className={`sb-drawer__tab ${
              activeTab === "passport" ? "sb-drawer__tab--active" : ""
            }`}
            onClick={() => setActiveTab("passport")}
            data-testid="drawer-tab-passport"
          >
            Присутствие и паспорт
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "live"}
            className={`sb-drawer__tab ${
              activeTab === "live" ? "sb-drawer__tab--active" : ""
            }`}
            onClick={() => setActiveTab("live")}
            data-testid="drawer-tab-live"
          >
            Текущее состояние (live)
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "history"}
            className={`sb-drawer__tab ${
              activeTab === "history" ? "sb-drawer__tab--active" : ""
            }`}
            onClick={() => setActiveTab("history")}
            data-testid="drawer-tab-history"
          >
            Исторические данные (синтетика)
          </button>
        </nav>

        <div className="sb-drawer__body">
          {activeTab === "passport" && (
            <PassportPresenceSection
              key={server.host_name}
              server={server}
              onChange={onChange}
            />
          )}
          {activeTab === "live" && (
            <LiveStateTab
              key={server.host_name}
              server={server}
              matrixEntries={matrixEntries}
              onChange={onChange}
            />
          )}
          {activeTab === "history" && (
            <HistoryStateTab
              key={server.host_name}
              server={server}
              matrixEntries={matrixEntries}
              onChange={onChange}
            />
          )}
        </div>

        <footer className="sb-drawer__footer">
          <div className="sb-drawer__footer-status">
            {errors.length > 0 ? (
              <span className="sb-drawer__error-badge" data-testid="drawer-validation-count">
                Ошибок валидации: {errors.length}
              </span>
            ) : (
              <span className="sb-drawer__ok-badge">
                Конфигурация сервера валидна
              </span>
            )}
          </div>
          <div className="sb-drawer__footer-actions">
            <button
              type="button"
              className="sb-btn sb-btn--ghost sb-btn--sm"
              onClick={() => onResetServer(server.host_name)}
              data-testid="drawer-reset-server-btn"
            >
              Сбросить хост
            </button>
            <button
              type="button"
              className="sb-btn sb-btn--primary sb-btn--sm"
              onClick={onClose}
              data-testid="drawer-done-btn"
            >
              Готово
            </button>
          </div>
        </footer>
      </aside>
    </div>
  );
}

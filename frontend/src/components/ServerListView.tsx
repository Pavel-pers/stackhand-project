import React, { useEffect, useRef } from "react";

import type { ServerListItem } from "../api/types";
import { useStackhand } from "../state/store";
import { handleFocusTrapKeyDown } from "../utils/focusTrap";
import { Icon } from "./Icons";

export function DeleteServerModal({
  server,
  deleting,
  onCancel,
  onConfirm,
}: {
  server: ServerListItem;
  deleting: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}): React.ReactElement {
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    cancelBtnRef.current?.focus({ preventScroll: true });

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        if (!deleting) {
          onCancel();
        }
        return;
      }
      handleFocusTrapKeyDown(event, dialogRef.current);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [deleting, onCancel]);

  return (
    <div className="sh-warningboard registry-overlay">
      <div
        className="registry-shade"
        aria-hidden="true"
        onClick={() => {
          if (!deleting) {
            onCancel();
          }
        }}
      />
      <div
        ref={dialogRef}
        className="sh-dialog registry-confirm"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="registry-delete-title"
        aria-describedby="registry-delete-ip"
      >
        <div className="sh-alert-head">
          <span>
            <Icon name="trash" size={21} />
          </span>
        </div>
        <h2 id="registry-delete-title">Удалить сервер {server.server_name}?</h2>
        <p id="registry-delete-ip">IP-адрес {server.ip}</p>
        <div className="sh-action">
          <button
            ref={cancelBtnRef}
            type="button"
            className="sh-btn sh-secondary"
            disabled={deleting}
            onClick={onCancel}
          >
            Нет
          </button>
          <button
            type="button"
            className="sh-btn sh-danger"
            disabled={deleting}
            onClick={onConfirm}
          >
            Да
          </button>
        </div>
      </div>
    </div>
  );
}

export function ServerListView(): React.ReactElement {
  const {
    serverList,
    loadServers,
    openServerDetail,
    openAddServerForm,
    isProtectedInstall,
    deleteTarget,
    requestDeleteServer,
    pendingServerListFocus,
    clearPendingServerListFocus,
    registryWarning,
    dismissRegistryWarning,
  } = useStackhand();

  const addServerBtnRef = useRef<HTMLButtonElement | null>(null);
  const tileBtnRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const deleteBtnRefs = useRef<Record<string, HTMLButtonElement | null>>({});

  useEffect(() => {
    if (!pendingServerListFocus || deleteTarget !== null) {
      return;
    }
    if (serverList.status !== "loaded") {
      return;
    }
    if (pendingServerListFocus.kind === "delete-trigger") {
      const btn = deleteBtnRefs.current[pendingServerListFocus.serverId];
      if (btn) {
        btn.focus({ preventScroll: true });
      }
      clearPendingServerListFocus();
      return;
    }
    if (pendingServerListFocus.kind === "tile") {
      const btn = tileBtnRefs.current[pendingServerListFocus.serverId];
      if (btn) {
        btn.focus({ preventScroll: true });
      }
      clearPendingServerListFocus();
      return;
    }
    if (pendingServerListFocus.kind === "add-server") {
      const addBtn = addServerBtnRef.current;
      if (addBtn && !addBtn.disabled) {
        addBtn.focus({ preventScroll: true });
      }
      clearPendingServerListFocus();
    }
  }, [clearPendingServerListFocus, deleteTarget, pendingServerListFocus, serverList]);

  return (
    <section className="sv-page sv-A">
      <div className="sv-head">
        <h1>Серверы</h1>
        <button
          ref={addServerBtnRef}
          type="button"
          className="sh-btn sh-primary"
          disabled={isProtectedInstall}
          title={isProtectedInstall ? "Идёт установка логгеров" : undefined}
          onClick={openAddServerForm}
        >
          <Icon name="plus" size={17} />
          Добавить сервер
        </button>
      </div>

      {serverList.status === "error" && (
        <div className="v5-error-box" role="alert">
          <Icon name="alert" size={24} />
          <p>{serverList.error ?? "Не удалось загрузить список серверов."}</p>
          <button
            type="button"
            className="sh-btn sh-primary"
            onClick={() => {
              dismissRegistryWarning();
              void loadServers();
            }}
          >
            Повторить
          </button>
        </div>
      )}

      {serverList.status === "loading" && (
        <div className="v5-empty" role="status">
          Загрузка списка серверов…
        </div>
      )}

      {serverList.status === "loaded" && serverList.items.length === 0 && (
        <div className="v5-empty">Серверов пока нет</div>
      )}

      {serverList.status === "loaded" && serverList.items.length > 0 && (
        <div className="sv-cards">
          {serverList.items.map((server) => (
            <div key={server.server_id} className="sv-frame sv-tile" data-server-id={server.server_id}>
              <button
                ref={(el) => {
                  if (el) {
                    tileBtnRefs.current[server.server_id] = el;
                  } else {
                    delete tileBtnRefs.current[server.server_id];
                  }
                }}
                type="button"
                className="sv-pair"
                onClick={() => openServerDetail(server.server_id)}
              >
                <span className="sv-name">
                  {server.server_name}
                  <Icon name="right" size={16} />
                </span>
                <span className="sv-ip">{server.ip}</span>
              </button>
              <div className="sv-foot">
                <button
                  ref={(el) => {
                    if (el) {
                      deleteBtnRefs.current[server.server_id] = el;
                    } else {
                      delete deleteBtnRefs.current[server.server_id];
                    }
                  }}
                  type="button"
                  className="sv-erase"
                  aria-label={`Удалить сервер ${server.server_name} (${server.ip})`}
                  onClick={() => requestDeleteServer(server)}
                >
                  <Icon name="trash" size={18} />
                  Удалить
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {registryWarning && (
        <div className="sr-notice registry-warning" role="status">
          <Icon name="alert" size={22} color="#a55720" />
          <div>
            <strong>Запись {registryWarning.serverName} удалена</strong>
            {registryWarning.message}
          </div>
          <button
            type="button"
            aria-label="Закрыть предупреждение"
            onClick={dismissRegistryWarning}
          >
            <Icon name="x" size={17} />
          </button>
        </div>
      )}
    </section>
  );
}

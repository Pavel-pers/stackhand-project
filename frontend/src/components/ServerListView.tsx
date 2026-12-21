import React, { useEffect, useRef } from "react";

import type { ServerListItem } from "../api/types";
import { useStackhand } from "../state/store";
import { ConfirmAlertDialog } from "./ConfirmAlertDialog";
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
  return (
    <ConfirmAlertDialog
      dialogClassName="registry-confirm"
      titleId="registry-delete-title"
      descriptionId="registry-delete-ip"
      iconName="trash"
      iconSize={21}
      title={`Удалить сервер ${server.server_name}?`}
      confirming={deleting}
      cancelLabel="Нет"
      confirmLabel="Да"
      confirmVariant="danger"
      onCancel={onCancel}
      onConfirm={onConfirm}
    >
      <p id="registry-delete-ip">IP-адрес {server.ip}</p>
    </ConfirmAlertDialog>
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

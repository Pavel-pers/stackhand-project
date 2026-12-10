import { useEffect } from "react";
import type { ConnectionMode } from "../api/types";

export interface RestoreStandIDialogProps {
  open: boolean;
  connectionMode: ConnectionMode;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

export function RestoreStandIDialog({
  open,
  connectionMode,
  busy,
  onCancel,
  onConfirm,
}: RestoreStandIDialogProps) {
  useEffect(() => {
    if (!open) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) {
        event.preventDefault();
        onCancel();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, busy, onCancel]);

  if (!open) {
    return null;
  }

  return (
    <div
      className="sb-modal-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget && !busy) {
          onCancel();
        }
      }}
      data-testid="restore-stand-i-backdrop"
    >
      <div
        className="sb-modal"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="restore-stand-i-title"
        aria-describedby="restore-stand-i-desc"
        data-testid="restore-stand-i-dialog"
      >
        <div className="sb-modal__header">
          <h3 id="restore-stand-i-title" className="sb-modal__title">
            Вернуть стенд в чистый Stand I?
          </h3>
          <span className="sb-pill sb-pill--sm sb-pill--warn">
            Режим: {connectionMode}
          </span>
        </div>

        <div id="restore-stand-i-desc" className="sb-modal__body">
          <p className="sb-modal__lead">
            Откат выполнит полную очистку всех 5 живых целевых VPS стенда и
            сбросит работающий Stackhand в чистое начальное состояние:
          </p>
          <ul className="sb-modal__list">
            <li>
              Очистит все sandbox-артефакты, остановит воркеры нагрузки, удалит{" "}
              <code>/etc/stackhand</code> и <code>/var/log/stackhand</code>;
            </li>
            <li>
              Выполнит полный <strong>purge</strong> <code>telegraf</code> на 5
              живых целевых VPS (<code>web-01</code>, <code>srv-1c</code>,{" "}
              <code>acc-01</code>, <code>gw-01</code>, <code>cafe-05</code>);
            </li>
            <li>
              Очистит серверы и активную сессию в работающем Stackhand (0
              авторизованных серверов).
            </li>
          </ul>
          <p className="sb-modal__safe-note">
            Инфраструктурная защита: эталонная ВМ <code>clean-probe</code>,
            служебный узел <code>bastion-svc</code> и туннель{" "}
            <code>wg-stand</code> гарантированно не затрагиваются.
          </p>
        </div>

        <div className="sb-modal__footer">
          <button
            type="button"
            className="sb-btn sb-btn--secondary"
            onClick={onCancel}
            disabled={busy}
            data-testid="btn-cancel-restore-stand-i"
          >
            Отмена
          </button>
          <button
            type="button"
            className="sb-btn sb-btn--danger"
            onClick={onConfirm}
            disabled={busy}
            data-testid="btn-confirm-restore-stand-i"
          >
            {busy ? "Запуск отката…" : "Подтвердить откат в Stand I"}
          </button>
        </div>
      </div>
    </div>
  );
}

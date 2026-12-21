import React, { useEffect, useRef } from "react";

import { handleFocusTrapKeyDown } from "../utils/focusTrap";
import { Icon, type IconName } from "./Icons";

export interface ConfirmAlertDialogProps {
  titleId: string;
  descriptionId?: string;
  dialogClassName?: string;
  iconName: IconName;
  iconSize: number;
  title: string;
  confirming: boolean;
  cancelLabel: string;
  confirmLabel: string;
  confirmVariant: "primary" | "danger";
  onCancel: () => void;
  onConfirm: () => void;
  children?: React.ReactNode;
}

export function ConfirmAlertDialog({
  titleId,
  descriptionId,
  dialogClassName,
  iconName,
  iconSize,
  title,
  confirming,
  cancelLabel,
  confirmLabel,
  confirmVariant,
  onCancel,
  onConfirm,
  children,
}: ConfirmAlertDialogProps): React.ReactElement {
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    cancelBtnRef.current?.focus({ preventScroll: true });
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        if (!confirming) {
          onCancel();
        }
        return;
      }
      handleFocusTrapKeyDown(event, dialogRef.current);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [confirming, onCancel]);

  return (
    <div className="sh-warningboard registry-overlay">
      <div
        className="registry-shade"
        aria-hidden="true"
        onClick={() => {
          if (!confirming) {
            onCancel();
          }
        }}
      />
      <div
        ref={dialogRef}
        className={dialogClassName ? `sh-dialog ${dialogClassName}` : "sh-dialog"}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descriptionId}
      >
        <div className="sh-alert-head">
          <span>
            <Icon name={iconName} size={iconSize} />
          </span>
        </div>
        <h2 id={titleId}>{title}</h2>
        {children}
        <div className="sh-action">
          <button
            ref={cancelBtnRef}
            type="button"
            className="sh-btn sh-secondary"
            disabled={confirming}
            onClick={onCancel}
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            className={`sh-btn ${confirmVariant === "danger" ? "sh-danger" : "sh-primary"}`}
            disabled={confirming}
            onClick={onConfirm}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

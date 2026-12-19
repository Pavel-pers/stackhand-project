import React, { useEffect, useRef, useState } from "react";

import { type PendingAddReplace, useStackhand } from "../state/store";
import { handleFocusTrapKeyDown } from "../utils/focusTrap";
import { normalizeClientIp } from "../utils/ip";
import { Icon } from "./Icons";

type FormFieldName = "ip" | "user" | "key" | "description" | "name";

export function ReplaceChatModal({
  pending,
  confirming,
  onCancel,
  onConfirm,
}: {
  pending: PendingAddReplace;
  confirming: boolean;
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
        onCancel();
        return;
      }
      handleFocusTrapKeyDown(event, dialogRef.current);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onCancel]);

  return (
    <div className="sh-warningboard registry-overlay">
      <div className="registry-shade" aria-hidden="true" onClick={onCancel} />
      <div
        ref={dialogRef}
        className="sh-dialog"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="replace-title"
      >
        <div className="sh-alert-head">
          <span>
            <Icon name="alert" size={22} />
          </span>
        </div>
        <h2 id="replace-title">Прервать текущий чат?</h2>
        <p>
          Чтобы начать осмотр сервера, придётся закрыть текущий чат. Переписка останется в истории.
        </p>
        <div className="sh-waiting">
          <Icon name="chat" size={18} />
          {pending.targetTitle}
        </div>
        <div className="sh-action">
          <button
            ref={cancelBtnRef}
            type="button"
            className="sh-btn sh-secondary"
            disabled={confirming}
            onClick={onCancel}
          >
            Отмена
          </button>
          <button
            type="button"
            className="sh-btn sh-primary"
            disabled={confirming}
            onClick={onConfirm}
          >
            Прервать и добавить
          </button>
        </div>
      </div>
    </div>
  );
}

export function AddServerFormView(): React.ReactElement {
  const {
    addFormDraft,
    updateAddFormField,
    serverList,
    isProtectedInstall,
    cancelAddServerForm,
    preflightAndStartAdd,
  } = useStackhand();

  const nameRef = useRef<HTMLInputElement | null>(null);
  const [baseline, setBaseline] = useState(false);
  const ipRef = useRef<HTMLInputElement | null>(null);
  const userRef = useRef<HTMLInputElement | null>(null);
  // SSH private key lives strictly in an uncontrolled masked multiline textarea ref (NEVER React state/storage).
  const keyRef = useRef<HTMLTextAreaElement | null>(null);
  const descRef = useRef<HTMLTextAreaElement | null>(null);

  const [invalidField, setInvalidField] = useState<FormFieldName | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [hasFailedOnce, setHasFailedOnce] = useState(false);
  const [checking, setChecking] = useState(false);

  useEffect(() => {
    const el = keyRef.current;
    return () => {
      if (el) {
        el.value = "";
      }
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void fetch("/runtime", { cache: "no-store", signal: controller.signal })
      .then((response) => response.ok ? response.json() : null)
      .then((runtime) => setBaseline(runtime?.architecture === "baseline"))
      .catch(() => {});
    return () => controller.abort();
  }, []);

  const clearError = () => {
    if (invalidField !== null) {
      setInvalidField(null);
    }
    if (errorMessage !== null) {
      setErrorMessage(null);
    }
  };

  const focusField = (field: FormFieldName) => {
    const map: Record<FormFieldName, HTMLElement | null> = {
      name: nameRef.current,
      ip: ipRef.current,
      user: userRef.current,
      key: keyRef.current,
      description: descRef.current,
    };
    map[field]?.focus();
  };

  const failValidation = (field: FormFieldName, reason: string) => {
    setInvalidField(field);
    setErrorMessage(reason);
    setHasFailedOnce(true);
    focusField(field);
  };

  const handleSubmit = async () => {
    if (checking || isProtectedInstall) {
      return;
    }

    // Strict validation order per frontend-servers.md:
    // 1. IPv4/IPv6 syntax -> 2. known duplicate canonical IP -> 3. SSH user -> 4. SSH key -> 5. description.
    const canonicalIp = normalizeClientIp(addFormDraft.ip);
    if (!canonicalIp) {
      failValidation("ip", "Введите корректный IPv4 или IPv6-адрес сервера.");
      return;
    }

    if (serverList.items.some((item) => item.ip === canonicalIp)) {
      failValidation(
        "ip",
        "Сервер с таким IP-адресом уже есть в списке. Укажите другой адрес.",
      );
      return;
    }

    const trimmedUser = addFormDraft.user.trim();
    if (!trimmedUser) {
      failValidation("user", "Укажите пользователя SSH.");
      return;
    }

    // Preserve multiline SSH key verbatim (including internal `\n` newlines).
    const rawKey = keyRef.current?.value ?? "";
    if (!rawKey.trim()) {
      failValidation("key", "Укажите приватный SSH-ключ.");
      return;
    }

    const trimmedDescription = addFormDraft.description.trim();
    if (!trimmedDescription) {
      failValidation("description", "Опишите назначение сервера.");
      return;
    }

    const serverName = nameRef.current?.value.trim() ?? "";
    if (baseline && (!serverName || serverName.split(/\s+/).length > 4)) {
      failValidation("name", "Введите имя сервера из одного–четырёх слов.");
      return;
    }

    setChecking(true);
    clearError();
    try {
      const outcome = await preflightAndStartAdd({
        ip: canonicalIp,
        user: trimmedUser,
        sshKey: rawKey,
        description: baseline ? addFormDraft.description : trimmedDescription,
        ...(baseline ? { serverName } : {}),
      });

      if (!outcome.ok) {
        setHasFailedOnce(true);
        setErrorMessage(outcome.errorMessage ?? "Не удалось проверить доступ по SSH.");
        if (outcome.errorField) {
          setInvalidField(outcome.errorField);
          focusField(outcome.errorField);
        }
        return;
      }

      if (!outcome.openedReplaceModal && keyRef.current) {
        keyRef.current.value = "";
      }
    } finally {
      setChecking(false);
    }
  };

  const handleSingleLineKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing) {
      return;
    }
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (!event.repeat) {
        void handleSubmit();
      }
    }
  };

  const handleCancel = () => {
    if (keyRef.current) {
      keyRef.current.value = "";
    }
    cancelAddServerForm();
  };

  return (
    <section className="ob-form ob-fD ix-add">
      <h1>Добавить сервер</h1>
      <p>Сначала проверим доступ по SSH и права на установку логгеров.</p>
      {baseline && (
        <label>
          Имя сервера
          <input
            ref={nameRef}
            aria-invalid={invalidField === "name"}
            disabled={checking || isProtectedInstall}
            onChange={clearError}
            onKeyDown={handleSingleLineKeyDown}
          />
        </label>
      )}

      <div className="ob-duo">
        <div className="ob-fields">
          <label className={`ob-field ob-ip${invalidField === "ip" ? " ob-invalid" : ""}`}>
            <span className="ob-label">IP-адрес</span>
            <span className="ob-input">
              <Icon name="server" size={17} />
              <input
                ref={ipRef}
                type="text"
                aria-label="IP-адрес"
                aria-invalid={invalidField === "ip" ? "true" : undefined}
                autoComplete="off"
                spellCheck={false}
                autoCapitalize="none"
                value={addFormDraft.ip}
                disabled={checking}
                onChange={(e) => {
                  updateAddFormField("ip", e.target.value);
                  clearError();
                }}
                onKeyDown={handleSingleLineKeyDown}
              />
            </span>
          </label>

          <label className={`ob-field ob-user${invalidField === "user" ? " ob-invalid" : ""}`}>
            <span className="ob-label">Пользователь SSH</span>
            <span className="ob-input">
              <Icon name="user" size={17} />
              <input
                ref={userRef}
                type="text"
                aria-label="Пользователь SSH"
                aria-invalid={invalidField === "user" ? "true" : undefined}
                autoComplete="off"
                spellCheck={false}
                autoCapitalize="none"
                value={addFormDraft.user}
                disabled={checking}
                onChange={(e) => {
                  updateAddFormField("user", e.target.value);
                  clearError();
                }}
                onKeyDown={handleSingleLineKeyDown}
              />
            </span>
          </label>

          <label className={`ob-field ob-key${invalidField === "key" ? " ob-invalid" : ""}`}>
            <span className="ob-label">SSH-ключ</span>
            <span className="ob-input">
              <Icon name="key" size={17} />
              <textarea
                ref={keyRef}
                className="ob-key-textarea"
                rows={3}
                aria-label="SSH-ключ"
                aria-describedby="ad-key-info"
                aria-invalid={invalidField === "key" ? "true" : undefined}
                autoComplete="off"
                spellCheck={false}
                autoCapitalize="none"
                disabled={checking}
                onInput={clearError}
              />
            </span>
          </label>
        </div>

        <label
          className={`ob-field ob-desc${invalidField === "description" ? " ob-invalid" : ""}`}
        >
          <span className="ob-label">Описание сервера</span>
          <span className="ob-input">
            <textarea
              ref={descRef}
              aria-label="Описание сервера"
              aria-invalid={invalidField === "description" ? "true" : undefined}
              placeholder="Для чего используется сервер?"
              rows={5}
              value={addFormDraft.description}
              disabled={checking}
              onChange={(e) => {
                updateAddFormField("description", e.target.value);
                clearError();
              }}
            />
          </span>
        </label>
      </div>

      {errorMessage && (
        <div className="ob-alert" role="alert">
          <Icon name="alert" size={18} />
          <span>{errorMessage}</span>
        </div>
      )}

      <div className="ob-foot">
        <div className="ob-privacy" id="ad-key-info">
          <Icon name="lock" size={15} />
          <span>
            Приватный SSH-ключ используется только для подключения по SSH и не сохраняется в истории
            чата.
          </span>
        </div>
        <div className="ob-actions">
          <button
            type="button"
            className="sh-btn sh-ghost"
            disabled={checking}
            onClick={handleCancel}
          >
            Отмена
          </button>
          <button
            type="button"
            className="sh-btn sh-primary"
            disabled={checking || isProtectedInstall}
            onClick={() => void handleSubmit()}
          >
            {checking ? (
              <>
                Проверяю доступ…
                <Icon name="loader" size={17} />
              </>
            ) : (
              <>
                {hasFailedOnce ? "Проверить снова" : "Проверить доступ"}
                <Icon name="arrowright" size={17} />
              </>
            )}
          </button>
        </div>
      </div>
    </section>
  );
}

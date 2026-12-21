import { useEffect, useRef, useState } from "react";
import type { ServerSandboxConfig } from "../../../api/types";

export interface OnboardingCheatsheetProps {
  server: ServerSandboxConfig;
  onSetLoggerAbsent: () => void;
}

export function OnboardingCheatsheet({
  server,
  onSetLoggerAbsent,
}: OnboardingCheatsheetProps) {
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const copyTimerRef = useRef<ReturnType<typeof window.setTimeout> | null>(
    null,
  );

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
        copyTimerRef.current = null;
      }
    };
  }, []);

  const handleCopy = async (key: string, text: string) => {
    try {
      if (
        !navigator.clipboard ||
        typeof navigator.clipboard.writeText !== "function"
      ) {
        return;
      }
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = window.setTimeout(() => {
        copyTimerRef.current = null;
        setCopiedKey((curr) => (curr === key ? null : curr));
      }, 1500);
    } catch {
      // Clipboard write failed or was denied; do not show false copied confirmation.
    }
  };

  const hint = server.onboarding_hint;

  return (
    <div className="sb-onboarding-panel" data-testid="onboarding-cheatsheet">
      {server.host_kind === "live_vps" && (
        <div className="sb-absent-shortcut">
          <div>
            <div className="sb-absent-shortcut__title">
              Подготовка к чистому Add Server
            </div>
            <p className="sb-absent-shortcut__desc">
              Текущий режим логгера:{" "}
              <code>{server.history_state.logger_mode}</code>. Для проверки
              установки тулкита H13 с нуля переведите логгер в режим{" "}
              <code>absent</code>.
            </p>
          </div>
          <button
            type="button"
            className="sb-btn sb-btn--secondary sb-btn--sm"
            onClick={onSetLoggerAbsent}
            disabled={server.history_state.logger_mode === "absent"}
            data-testid="btn-set-logger-absent"
          >
            {server.history_state.logger_mode === "absent"
              ? "Логгер уже в режиме «Без тулкита» (absent)"
              : "Перевести логгер в режим «Без тулкита» (absent)"}
          </button>
        </div>
      )}

      {hint ? (
        <div className="sb-cheatsheet-card">
          <div className="sb-cheatsheet-card__header">
            <h4>Шпаргалка для ручного Add Server в Stackhand</h4>
            <span className="sb-pill sb-pill--ok sb-pill--sm">
              0 секретов в DOM
            </span>
          </div>
          <p className="sb-cheatsheet-card__note">
            Используйте эти поля в окне «Добавить сервер» Stackhand. Приватный
            ключ никогда не загружается в браузер — скопируйте его локальной
            командой <code>pbcopy</code>.
          </p>

          <dl className="sb-cheatsheet-grid">
            <div className="sb-cheatsheet-row">
              <dt>IP-адрес</dt>
              <dd>
                <div className="sb-cheatsheet-user">
                  <code>{hint.ip || server.ip}</code>
                  <button
                    type="button"
                    className="sb-copy-btn"
                    onClick={() => void handleCopy("ip", hint.ip || server.ip)}
                    data-testid="copy-onboarding-ip"
                  >
                    {copiedKey === "ip" ? "Скопировано" : "Копировать"}
                  </button>
                </div>
              </dd>
            </div>

            <div className="sb-cheatsheet-row">
              <dt>Пользователь SSH</dt>
              <dd>
                <div className="sb-cheatsheet-user">
                  <code>{hint.user}</code>
                  <button
                    type="button"
                    className="sb-copy-btn"
                    onClick={() => void handleCopy("user", hint.user)}
                    data-testid="copy-onboarding-user"
                  >
                    {copiedKey === "user" ? "Скопировано" : "Копировать"}
                  </button>
                </div>
                <p className="sb-cheatsheet-explain">{hint.user_explanation}</p>
              </dd>
            </div>

            <div className="sb-cheatsheet-row">
              <dt>Путь к ключу и команда</dt>
              <dd>
                <div className="sb-cheatsheet-cmd-wrap">
                  <div>
                    <div className="sb-cheatsheet-keypath">
                      Файл: <code>{hint.key_path}</code>
                    </div>
                    <code className="sb-cheatsheet-cmd">{hint.pbcopy_cmd}</code>
                  </div>
                  <button
                    type="button"
                    className="sb-copy-btn"
                    onClick={() => void handleCopy("pbcopy", hint.pbcopy_cmd)}
                    data-testid="copy-onboarding-pbcopy"
                  >
                    {copiedKey === "pbcopy" ? "Скопировано" : "Копировать"}
                  </button>
                </div>
              </dd>
            </div>

            <div className="sb-cheatsheet-row">
              <dt>Пример описания</dt>
              <dd>
                <div className="sb-cheatsheet-desc-wrap">
                  <span>{hint.sample_description}</span>
                  <button
                    type="button"
                    className="sb-copy-btn"
                    onClick={() =>
                      void handleCopy("desc", hint.sample_description)
                    }
                    data-testid="copy-onboarding-desc"
                  >
                    {copiedKey === "desc" ? "Скопировано" : "Копировать"}
                  </button>
                </div>
              </dd>
            </div>
          </dl>
        </div>
      ) : (
        <div className="sb-info-banner">
          Сервер отмечен как «Неизвестен» (будет исключён из БД Stackhand при
          применении).
        </div>
      )}
    </div>
  );
}

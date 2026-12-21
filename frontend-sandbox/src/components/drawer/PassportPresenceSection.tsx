import { useEffect, useRef, useState } from "react";
import type { ServerSandboxConfig } from "../../api/types";
import {
  QUICK_ADD_TAGS,
  addTagToPassport,
  countWords,
  removeTagFromPassport,
  validatePassportLocal,
} from "../../utils/sandbox";

export interface PassportPresenceSectionProps {
  server: ServerSandboxConfig;
  onChange: (updated: ServerSandboxConfig) => void;
}

export function PassportPresenceSection({
  server,
  onChange,
}: PassportPresenceSectionProps) {
  const [customTag, setCustomTag] = useState("");
  const [tagInputError, setTagInputError] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const copyTimerRef = useRef<ReturnType<typeof window.setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
        copyTimerRef.current = null;
      }
    };
  }, []);

  const validation = validatePassportLocal(server.passport);
  const nameWords = countWords(server.passport.server_name);
  const shortWords = countWords(server.passport.short_desc);
  const fullWords = countWords(server.passport.full_desc);

  const updatePassport = (
    updater: (
      passport: ServerSandboxConfig["passport"],
    ) => ServerSandboxConfig["passport"],
  ) => {
    onChange({
      ...server,
      passport: updater(server.passport),
    });
  };

  const handleToggleAuthorized = (checked: boolean) => {
    onChange({
      ...server,
      authorized_in_stackhand: checked,
    });
  };

  const handleSetLoggerAbsent = () => {
    onChange({
      ...server,
      history_state: {
        ...server.history_state,
        logger_mode: "absent",
      },
    });
  };

  const handleAddTag = (raw: string) => {
    const { passport, error } = addTagToPassport(server.passport, raw);
    if (error) {
      setTagInputError(error);
      return;
    }
    setTagInputError(null);
    setCustomTag("");
    onChange({ ...server, passport });
  };

  const handleRemoveTag = (tag: string) => {
    if (tag === "host") {
      return;
    }
    setTagInputError(null);
    onChange({
      ...server,
      passport: removeTagFromPassport(server.passport, tag),
    });
  };

  const handleCopy = async (key: string, text: string) => {
    try {
      if (!navigator.clipboard || typeof navigator.clipboard.writeText !== "function") {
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
    <div className="sb-drawer-section" data-testid="passport-presence-section">
      <div className="sb-presence-card">
        <label className="sb-toggle-row">
          <input
            type="checkbox"
            checked={server.authorized_in_stackhand}
            onChange={(e) => handleToggleAuthorized(e.target.checked)}
            data-testid="toggle-authorized-in-stackhand"
          />
          <div>
            <div className="sb-toggle-row__title">
              Уже добавлен в Stackhand со старта
            </div>
            <div className="sb-toggle-row__hint">
              {server.authorized_in_stackhand
                ? "Сервер будет присутствовать в БД Stackhand сразу после применения с паспортом U01 ниже."
                : "Сервер будет отсутствовать в БД Stackhand — подходит для сценариев ручного Add Server."}
            </div>
          </div>
        </label>
      </div>

      {server.authorized_in_stackhand ? (
        <div className="sb-passport-editor" data-testid="passport-editor">
          <h4 className="sb-subhead">Паспорт сервера (строгая проверка U01)</h4>

          <div className="sb-field">
            <div className="sb-field__label-row">
              <label htmlFor="passport-server-name" className="sb-label">
                Имя сервера (<code>server_name</code>)
              </label>
              <span
                className={`sb-counter ${
                  validation.serverNameError ? "sb-counter--error" : ""
                }`}
                data-testid="counter-server-name"
              >
                {nameWords} / 4 слов
              </span>
            </div>
            <input
              id="passport-server-name"
              type="text"
              className={`sb-input ${
                validation.serverNameError ? "sb-input--error" : ""
              }`}
              value={server.passport.server_name}
              onChange={(e) =>
                updatePassport((p) => ({ ...p, server_name: e.target.value }))
              }
            />
            {validation.serverNameError && (
              <p className="sb-field-error" role="alert" data-testid="error-server-name">
                {validation.serverNameError}
              </p>
            )}
          </div>

          <div className="sb-field">
            <div className="sb-field__label-row">
              <label htmlFor="passport-short-desc" className="sb-label">
                Краткое описание (<code>short_desc</code>)
              </label>
              <span
                className={`sb-counter ${
                  validation.shortDescError ? "sb-counter--error" : ""
                }`}
                data-testid="counter-short-desc"
              >
                {shortWords} / 49 слов
              </span>
            </div>
            <textarea
              id="passport-short-desc"
              rows={2}
              className={`sb-textarea ${
                validation.shortDescError ? "sb-input--error" : ""
              }`}
              value={server.passport.short_desc}
              onChange={(e) =>
                updatePassport((p) => ({ ...p, short_desc: e.target.value }))
              }
            />
            {validation.shortDescError && (
              <p className="sb-field-error" role="alert" data-testid="error-short-desc">
                {validation.shortDescError}
              </p>
            )}
          </div>

          <div className="sb-field">
            <div className="sb-field__label-row">
              <label htmlFor="passport-full-desc" className="sb-label">
                Полное описание (<code>full_desc</code>)
              </label>
              <span
                className={`sb-counter ${
                  validation.fullDescError ? "sb-counter--error" : ""
                }`}
                data-testid="counter-full-desc"
              >
                {fullWords} слов · без лимита
              </span>
            </div>
            <textarea
              id="passport-full-desc"
              rows={4}
              className={`sb-textarea ${
                validation.fullDescError ? "sb-input--error" : ""
              }`}
              value={server.passport.full_desc}
              onChange={(e) =>
                updatePassport((p) => ({ ...p, full_desc: e.target.value }))
              }
            />
            {validation.fullDescError && (
              <p className="sb-field-error" role="alert" data-testid="error-full-desc">
                {validation.fullDescError}
              </p>
            )}
          </div>

          <div className="sb-field">
            <div className="sb-field__label-row">
              <span className="sb-label">
                Теги паспорта (<code>tags</code>)
              </span>
              <span className="sb-counter">
                Автосинхронизация с <code>tags_short_desc</code> и{" "}
                <code>tags_full_desc</code>
              </span>
            </div>

            <div className="sb-tag-editor-chips" data-testid="passport-tags-list">
              {server.passport.tags.map((tag) => {
                const isProtected = tag === "host";
                return (
                  <span
                    key={tag}
                    className={`sb-edit-chip ${
                      isProtected ? "sb-edit-chip--locked" : ""
                    }`}
                    data-testid={`passport-tag-chip-${tag}`}
                  >
                    <span>{tag}</span>
                    <button
                      type="button"
                      className="sb-edit-chip__remove"
                      disabled={isProtected}
                      onClick={() => handleRemoveTag(tag)}
                      aria-label={
                        isProtected
                          ? "Тег host защищён от удаления"
                          : `Удалить тег ${tag}`
                      }
                      title={
                        isProtected
                          ? "Обязательный тег host нельзя удалить (U01)"
                          : `Удалить тег ${tag}`
                      }
                      data-testid={`remove-tag-${tag}`}
                    >
                      {isProtected ? "🔒" : "×"}
                    </button>
                  </span>
                );
              })}
            </div>

            <div className="sb-quick-tags" aria-label="Быстрое добавление тегов">
              <span className="sb-quick-tags__label">Быстро добавить:</span>
              {QUICK_ADD_TAGS.map((tag) => {
                const alreadyAdded = server.passport.tags.includes(tag);
                return (
                  <button
                    key={tag}
                    type="button"
                    disabled={alreadyAdded}
                    className="sb-quick-tag-btn"
                    onClick={() => handleAddTag(tag)}
                    data-testid={`quick-add-tag-${tag}`}
                  >
                    + {tag}
                  </button>
                );
              })}
            </div>

            <div className="sb-custom-tag-row">
              <input
                type="text"
                className="sb-input"
                value={customTag}
                onChange={(e) => {
                  setCustomTag(e.target.value);
                  if (tagInputError) setTagInputError(null);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    handleAddTag(customTag);
                  }
                }}
                placeholder="Свой тег, например unsupported:redis"
                aria-label="Добавить пользовательский тег"
                data-testid="custom-tag-input"
              />
              <button
                type="button"
                className="sb-btn sb-btn--secondary sb-btn--sm"
                onClick={() => handleAddTag(customTag)}
                data-testid="custom-tag-add-btn"
              >
                Добавить тег
              </button>
            </div>
            {(tagInputError || validation.tagsError) && (
              <p className="sb-field-error" role="alert">
                {tagInputError || validation.tagsError}
              </p>
            )}
          </div>

          <div className="sb-tag-descs" data-testid="passport-tag-descriptions">
            <h5 className="sb-subhead-sm">Описания тегов (U01)</h5>
            {server.passport.tags.map((tag) => {
              const shortVal = server.passport.tags_short_desc[tag] ?? "";
              const fullVal = server.passport.tags_full_desc[tag] ?? "";
              const tShortWords = countWords(shortVal);
              const tFullWords = countWords(fullVal);
              const shortErr = validation.tagShortErrors[tag];
              const fullErr = validation.tagFullErrors[tag];

              return (
                <div
                  key={tag}
                  className="sb-tag-desc-card"
                  data-testid={`tag-desc-card-${tag}`}
                >
                  <div className="sb-tag-desc-card__head">
                    <code className="sb-tag-desc-card__name">{tag}</code>
                  </div>

                  <div className="sb-field">
                    <div className="sb-field__label-row">
                      <label
                        htmlFor={`tag-short-${tag}`}
                        className="sb-label sb-label--sm"
                      >
                        Краткое описание тега (<code>tags_short_desc[{tag}]</code>)
                      </label>
                      <span
                        className={`sb-counter ${
                          shortErr ? "sb-counter--error" : ""
                        }`}
                        data-testid={`counter-tag-short-${tag}`}
                      >
                        {tShortWords} / 30 слов
                      </span>
                    </div>
                    <input
                      id={`tag-short-${tag}`}
                      type="text"
                      className={`sb-input ${shortErr ? "sb-input--error" : ""}`}
                      value={shortVal}
                      onChange={(e) =>
                        updatePassport((p) => ({
                          ...p,
                          tags_short_desc: {
                            ...p.tags_short_desc,
                            [tag]: e.target.value,
                          },
                        }))
                      }
                      data-testid={`input-tag-short-${tag}`}
                    />
                    {shortErr && (
                      <p
                        className="sb-field-error"
                        role="alert"
                        data-testid={`error-tag-short-${tag}`}
                      >
                        {shortErr}
                      </p>
                    )}
                  </div>

                  <div className="sb-field">
                    <div className="sb-field__label-row">
                      <label
                        htmlFor={`tag-full-${tag}`}
                        className="sb-label sb-label--sm"
                      >
                        Полное описание тега (<code>tags_full_desc[{tag}]</code>)
                      </label>
                      <span
                        className={`sb-counter ${
                          fullErr ? "sb-counter--error" : ""
                        }`}
                        data-testid={`counter-tag-full-${tag}`}
                      >
                        {tFullWords} слов · без лимита
                      </span>
                    </div>
                    <textarea
                      id={`tag-full-${tag}`}
                      rows={2}
                      className={`sb-textarea ${fullErr ? "sb-input--error" : ""}`}
                      value={fullVal}
                      onChange={(e) =>
                        updatePassport((p) => ({
                          ...p,
                          tags_full_desc: {
                            ...p.tags_full_desc,
                            [tag]: e.target.value,
                          },
                        }))
                      }
                      data-testid={`input-tag-full-${tag}`}
                    />
                    {fullErr && (
                      <p
                        className="sb-field-error"
                        role="alert"
                        data-testid={`error-tag-full-${tag}`}
                      >
                        {fullErr}
                      </p>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ) : (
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
                onClick={handleSetLoggerAbsent}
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
                Используйте эти поля в окне «Добавить сервер» Stackhand.
                Приватный ключ никогда не загружается в браузер — скопируйте его
                локальной командой <code>pbcopy</code>.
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
                    <p className="sb-cheatsheet-explain">
                      {hint.user_explanation}
                    </p>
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
                        <code className="sb-cheatsheet-cmd">
                          {hint.pbcopy_cmd}
                        </code>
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
              Сервер отмечен как «Неизвестен» (будет исключён из БД Stackhand
              при применении).
            </div>
          )}
        </div>
      )}
    </div>
  );
}

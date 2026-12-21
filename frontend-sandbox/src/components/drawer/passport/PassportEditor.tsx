import type { ServerPassportConfig } from "../../../api/types";
import { countWords, validatePassportLocal } from "../../../utils/sandbox";
import { PassportTagEditor } from "./PassportTagEditor";

export interface PassportEditorProps {
  passport: ServerPassportConfig;
  onChangePassport: (
    updater: (passport: ServerPassportConfig) => ServerPassportConfig,
  ) => void;
}

export function PassportEditor({
  passport,
  onChangePassport,
}: PassportEditorProps) {
  const validation = validatePassportLocal(passport);
  const nameWords = countWords(passport.server_name);
  const shortWords = countWords(passport.short_desc);
  const fullWords = countWords(passport.full_desc);

  return (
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
          value={passport.server_name}
          onChange={(e) =>
            onChangePassport((p) => ({ ...p, server_name: e.target.value }))
          }
        />
        {validation.serverNameError && (
          <p
            className="sb-field-error"
            role="alert"
            data-testid="error-server-name"
          >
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
          value={passport.short_desc}
          onChange={(e) =>
            onChangePassport((p) => ({ ...p, short_desc: e.target.value }))
          }
        />
        {validation.shortDescError && (
          <p
            className="sb-field-error"
            role="alert"
            data-testid="error-short-desc"
          >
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
          value={passport.full_desc}
          onChange={(e) =>
            onChangePassport((p) => ({ ...p, full_desc: e.target.value }))
          }
        />
        {validation.fullDescError && (
          <p
            className="sb-field-error"
            role="alert"
            data-testid="error-full-desc"
          >
            {validation.fullDescError}
          </p>
        )}
      </div>

      <PassportTagEditor
        passport={passport}
        validation={validation}
        onChangePassport={onChangePassport}
      />
    </div>
  );
}

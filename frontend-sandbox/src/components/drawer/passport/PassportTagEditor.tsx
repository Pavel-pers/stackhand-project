import { useState } from "react";
import type { ServerPassportConfig } from "../../../api/types";
import {
  QUICK_ADD_TAGS,
  addTagToPassport,
  countWords,
  removeTagFromPassport,
  type PassportValidationResult,
} from "../../../utils/sandbox";

export interface PassportTagEditorProps {
  passport: ServerPassportConfig;
  validation: PassportValidationResult;
  onChangePassport: (
    updater: (passport: ServerPassportConfig) => ServerPassportConfig,
  ) => void;
}

export function PassportTagEditor({
  passport,
  validation,
  onChangePassport,
}: PassportTagEditorProps) {
  const [customTag, setCustomTag] = useState("");
  const [tagInputError, setTagInputError] = useState<string | null>(null);

  const handleAddTag = (raw: string) => {
    const { passport: nextPassport, error } = addTagToPassport(passport, raw);
    if (error) {
      setTagInputError(error);
      return;
    }
    setTagInputError(null);
    setCustomTag("");
    onChangePassport(() => nextPassport);
  };

  const handleRemoveTag = (tag: string) => {
    if (tag === "host") {
      return;
    }
    setTagInputError(null);
    onChangePassport((curr) => removeTagFromPassport(curr, tag));
  };

  return (
    <>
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
          {passport.tags.map((tag) => {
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
            const alreadyAdded = passport.tags.includes(tag);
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
        {passport.tags.map((tag) => {
          const shortVal = passport.tags_short_desc[tag] ?? "";
          const fullVal = passport.tags_full_desc[tag] ?? "";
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
                    onChangePassport((p) => ({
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
                    onChangePassport((p) => ({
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
    </>
  );
}

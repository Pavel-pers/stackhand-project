import type { StandDemoPreset } from "../api/types";

export interface DemoScenariosStripProps {
  presets: StandDemoPreset[];
  activePresetId: string | null;
  disabled: boolean;
  toastMessage: string | null;
  onSelectPreset: (preset: StandDemoPreset) => void;
  onDismissToast: () => void;
}

export function DemoScenariosStrip({
  presets,
  activePresetId,
  disabled,
  toastMessage,
  onSelectPreset,
  onDismissToast,
}: DemoScenariosStripProps) {
  if (presets.length === 0) {
    return null;
  }

  return (
    <section
      className="sb-demo-strip"
      aria-labelledby="demo-scenarios-heading"
      data-testid="demo-scenarios-strip"
    >
      <div className="sb-demo-strip__head">
        <div>
          <h2 id="demo-scenarios-heading" className="sb-demo-strip__title">
            Готовые демо-сценарии (в 1 клик)
          </h2>
          <p className="sb-demo-strip__subtitle">
            Загружает сценарий в черновик без автоматического применения —
            нажмите «Применить состояние» для разворачивания.
          </p>
        </div>
      </div>

      <div className="sb-demo-strip__grid">
        {presets.map((preset) => {
          const isSelected = activePresetId === preset.preset_id;
          return (
            <button
              key={preset.preset_id}
              type="button"
              disabled={disabled}
              className={`sb-demo-card ${
                isSelected ? "sb-demo-card--active" : ""
              }`}
              onClick={() => onSelectPreset(preset)}
              title={preset.description}
              data-testid={`stand-preset-${preset.preset_id}`}
            >
              <div className="sb-demo-card__top">
                <span className="sb-demo-card__stand">
                  Стенд {preset.stand_id}
                </span>
                {isSelected && (
                  <span className="sb-pill sb-pill--sm sb-pill--modified">
                    В черновике
                  </span>
                )}
              </div>
              <span className="sb-demo-card__title">{preset.title}</span>
              {preset.highlights.length > 0 && (
                <span className="sb-demo-card__tags">
                  {preset.highlights.map((item) => (
                    <span key={item} className="sb-demo-card__chip">
                      {item}
                    </span>
                  ))}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {toastMessage && (
        <div
          className="sb-preset-toast"
          role="status"
          data-testid="preset-toast"
        >
          <span>{toastMessage}</span>
          <button
            type="button"
            className="sb-btn sb-btn--ghost sb-btn--xs"
            onClick={onDismissToast}
            aria-label="Скрыть уведомление о пресете"
          >
            ✕
          </button>
        </div>
      )}
    </section>
  );
}

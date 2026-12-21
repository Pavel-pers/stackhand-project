import type { HandleMatrixEntry, ServerSandboxConfig } from "../../../api/types";

export interface ReadonlyHostFactsCardProps {
  readonlyHandles: HandleMatrixEntry[];
  capabilities: ServerSandboxConfig["capabilities"];
}

export function ReadonlyHostFactsCard({
  readonlyHandles,
  capabilities,
}: ReadonlyHostFactsCardProps) {
  return (
    <div className="sb-readonly-card" data-testid="readonly-host-facts">
      <div className="sb-readonly-card__head">
        <h4>Факты реальной ВМ (только чтение)</h4>
        <span className="sb-pill sb-pill--sm sb-pill--readonly">
          read_only_host_fact
        </span>
      </div>
      {readonlyHandles.length > 0 ? (
        <ul className="sb-readonly-list">
          {readonlyHandles.map((entry) => (
            <li key={entry.handle_name} className="sb-readonly-item">
              <div className="sb-readonly-item__top">
                <span
                  className={`sb-handle-chip sb-handle-chip--${entry.kind}`}
                  data-testid={`handle-chip-${entry.handle_name}`}
                >
                  {entry.handle_name}
                </span>
                {entry.read_only_sections.length > 0 && (
                  <code className="sb-readonly-sections">
                    {entry.read_only_sections.join(", ")}
                  </code>
                )}
              </div>
              <p className="sb-readonly-item__reason">
                {entry.read_only_reason || entry.summary_ru}
              </p>
            </li>
          ))}
        </ul>
      ) : (
        <p className="sb-readonly-item__reason">
          Разделы <code>hardware</code> и <code>os</code> отражают реальные
          факты стендовой ВМ и не подделываются песочницей.
        </p>
      )}
      {!capabilities.supports_gpu && capabilities.disabled_reasons.gpu && (
        <p className="sb-readonly-gpu-note">
          <strong>GPU:</strong> {capabilities.disabled_reasons.gpu}
        </p>
      )}
    </div>
  );
}

import type { HandleMatrixEntry } from "../../api/types";

export interface HandleChipsProps {
  entries: HandleMatrixEntry[];
  variant?: "live" | "history";
}

export function HandleChips({ entries, variant = "live" }: HandleChipsProps) {
  if (entries.length === 0) {
    return null;
  }

  const isHistory = variant === "history";

  return (
    <div
      className="sb-handle-chips"
      aria-label={
        isHistory
          ? "Связанные Type-A ручки Group H"
          : "Связанные ручки Group H"
      }
    >
      {entries.map((entry) => {
        const chipKind = isHistory ? "A" : entry.kind;
        const title =
          isHistory && entry.sources.length > 0
            ? `${entry.summary_ru} · источники: ${entry.sources.join(", ")}`
            : entry.summary_ru;

        return (
          <span
            key={entry.handle_name}
            className={`sb-handle-chip sb-handle-chip--${chipKind}`}
            title={title}
            data-testid={`handle-chip-${entry.handle_name}`}
          >
            {entry.handle_name}
          </span>
        );
      })}
    </div>
  );
}

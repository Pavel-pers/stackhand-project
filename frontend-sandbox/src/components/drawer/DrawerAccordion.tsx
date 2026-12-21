import type { ReactNode } from "react";

export interface DrawerAccordionProps {
  title: string;
  open: boolean;
  inPassport: boolean;
  testId: string;
  triggerTestId: string;
  onToggle: () => void;
  children: ReactNode;
}

export function DrawerAccordion({
  title,
  open,
  inPassport,
  testId,
  triggerTestId,
  onToggle,
  children,
}: DrawerAccordionProps) {
  return (
    <div
      className="sb-accordion"
      data-testid={testId}
      data-in-passport={String(inPassport)}
    >
      <button
        type="button"
        className="sb-accordion__trigger"
        aria-expanded={open}
        onClick={onToggle}
        data-testid={triggerTestId}
      >
        <span className="sb-accordion__title-group">
          <span className="sb-accordion__chevron" aria-hidden="true">
            {open ? "▾" : "▸"}
          </span>
          <span className="sb-accordion__title">{title}</span>
        </span>
        <span
          className={`sb-pill sb-pill--sm ${
            inPassport ? "sb-pill--in-passport" : "sb-pill--discrepancy"
          }`}
        >
          {inPassport ? "В паспорте" : "Для осмотра / расхождение с паспортом"}
        </span>
      </button>

      {open && <div className="sb-accordion__body">{children}</div>}
    </div>
  );
}

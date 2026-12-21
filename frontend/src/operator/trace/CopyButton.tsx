import React, { useEffect, useRef, useState } from "react";

import { copyTextToClipboard } from "../traceHelpers";

export interface CopyButtonProps {
  text: string;
  label?: string;
  testId?: string;
  compact?: boolean;
}

export function CopyButton({
  text,
  label = "Копировать",
  testId,
  compact = false,
}: CopyButtonProps): React.ReactElement {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current);
      }
    };
  }, []);

  const handleCopy = (e: React.MouseEvent<HTMLButtonElement>): void => {
    e.stopPropagation();
    void copyTextToClipboard(text);
    setCopied(true);
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
    }
    timerRef.current = setTimeout(() => {
      setCopied(false);
    }, 1800);
  };

  return (
    <button
      type="button"
      className={`op-copy-btn${compact ? " op-copy-btn-compact" : ""}${copied ? " is-copied" : ""}`}
      data-testid={testId}
      onClick={handleCopy}
    >
      {copied ? "Скопировано" : label}
    </button>
  );
}

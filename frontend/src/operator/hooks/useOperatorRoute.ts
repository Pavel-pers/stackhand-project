import { useCallback, useEffect, useRef, useState } from "react";

import {
  OPERATOR_OVERVIEW_PATH,
  buildOperatorTracePath,
  isEditableKeyboardTarget,
  parseOperatorTraceIdFromPathname,
} from "../routing";

export interface UseOperatorRouteResult {
  selectedTraceId: string | null;
  openTrace: (traceId: string) => void;
  closeTrace: () => void;
}

/**
 * Synchronize full-page operator trace route (`/operator` <-> `/operator/traces/<trace_id>`)
 * with `history.pushState`, browser `popstate` Back/Forward, and non-editable `Escape` shortcut.
 */
export function useOperatorRoute(onNavigate?: () => void): UseOperatorRouteResult {
  const onNavigateRef = useRef(onNavigate);
  useEffect(() => {
    onNavigateRef.current = onNavigate;
  }, [onNavigate]);

  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(() =>
    typeof window !== "undefined"
      ? parseOperatorTraceIdFromPathname(window.location.pathname)
      : null,
  );

  const openTrace = useCallback((traceId: string): void => {
    const targetPath = buildOperatorTracePath(traceId);
    if (typeof window !== "undefined" && window.location.pathname !== targetPath) {
      window.history.pushState({ traceId }, "", targetPath);
    }
    setSelectedTraceId(traceId);
    onNavigateRef.current?.();
  }, []);

  const closeTrace = useCallback((): void => {
    if (typeof window !== "undefined" && window.location.pathname !== OPERATOR_OVERVIEW_PATH) {
      window.history.pushState(null, "", OPERATOR_OVERVIEW_PATH);
    }
    setSelectedTraceId(null);
    onNavigateRef.current?.();
  }, []);

  // Synchronize with browser Back / Forward navigation
  useEffect(() => {
    if (typeof window === "undefined") {
      return undefined;
    }
    const handlePopState = (): void => {
      const nextTraceId = parseOperatorTraceIdFromPathname(window.location.pathname);
      setSelectedTraceId(nextTraceId);
      onNavigateRef.current?.();
    };
    window.addEventListener("popstate", handlePopState);
    return () => {
      window.removeEventListener("popstate", handlePopState);
    };
  }, []);

  // Escape shortcut to return from full-page Trace Detail View back to `/operator`
  useEffect(() => {
    if (selectedTraceId === null || typeof window === "undefined") {
      return undefined;
    }
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key !== "Escape" || event.defaultPrevented) {
        return;
      }
      if (
        isEditableKeyboardTarget(event.target) ||
        isEditableKeyboardTarget(document.activeElement)
      ) {
        return;
      }
      closeTrace();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [closeTrace, selectedTraceId]);

  return { selectedTraceId, openTrace, closeTrace };
}

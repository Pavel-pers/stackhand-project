const FOCUSABLE_SELECTOR =
  'button:not(:disabled), [href], input:not(:disabled), textarea:not(:disabled), select:not(:disabled), [tabindex]:not([tabindex="-1"])';

export function getFocusableElements(container: HTMLElement): HTMLElement[] {
  const candidates = Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
  return candidates.filter((el) => {
    if (el.hasAttribute("hidden") || el.getAttribute("aria-hidden") === "true") {
      return false;
    }
    // Support both real browsers (getClientRects) and jsdom (where layout rects are empty).
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") {
      return false;
    }
    return true;
  });
}

/** Trap Tab / Shift+Tab focus cleanly inside `container`. */
export function handleFocusTrapKeyDown(event: KeyboardEvent, container: HTMLElement | null): void {
  if (event.key !== "Tab" || !container) {
    return;
  }
  const controls = getFocusableElements(container);
  if (controls.length === 0) {
    return;
  }
  const first = controls[0]!;
  const last = controls[controls.length - 1]!;
  const active = document.activeElement as HTMLElement | null;

  if (!active || !container.contains(active)) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
    return;
  }

  if (event.shiftKey && active === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && active === last) {
    event.preventDefault();
    first.focus();
  }
}

/** Auto-grow a textarea marked with `data-grow` up to 180 px per `frontend-shell.md`. */
export function autoGrowTextarea(el: HTMLTextAreaElement | null): void {
  if (!el) {
    return;
  }
  el.style.height = "auto";
  const nextHeight = Math.min(180, Math.max(el.scrollHeight + 2, 0));
  if (nextHeight > 0) {
    el.style.height = `${String(nextHeight)}px`;
  }
  el.style.overflowY = el.scrollHeight > 180 ? "auto" : "hidden";
}

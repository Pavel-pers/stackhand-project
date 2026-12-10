let fallbackCounter = 0;

/** Generate a unique client `command_id` for idempotent REST command delivery. */
export function generateCommandId(prefix = "cmd"): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  fallbackCounter += 1;
  return `${prefix}-${Date.now().toString(36)}-${fallbackCounter.toString(36)}`;
}

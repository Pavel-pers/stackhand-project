import type {
  DockerEventHistoryEntry,
  LiveLogLineConfig,
  ServerIncidentPreset,
  ServerSandboxConfig,
} from "../api/types";
import { deepClone } from "./sandbox";

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function deepMergeObjects(
  base: Record<string, unknown>,
  patch: Record<string, unknown>,
): Record<string, unknown> {
  const merged: Record<string, unknown> = { ...base };
  for (const [key, val] of Object.entries(patch)) {
    const existing = merged[key];
    if (isPlainObject(existing) && isPlainObject(val)) {
      merged[key] = deepMergeObjects(existing, val);
    } else {
      merged[key] = deepClone(val);
    }
  }
  return merged;
}

/**
 * Return true iff EVERY capability key listed in `requiredCapabilities`
 * is strictly `true` on `server.capabilities`.
 */
export function serverMatchesCapabilities(
  server: ServerSandboxConfig,
  requiredCapabilities: readonly string[],
): boolean {
  const caps = server.capabilities as unknown as Record<string, unknown>;
  return requiredCapabilities.every((cap) => caps[cap] === true);
}

function pickTargetContainerName(
  server: ServerSandboxConfig,
  preferredNames: readonly string[] | undefined,
): string | null {
  const existing = server.live_state.docker.containers.map((c) => c.name);
  const candidates =
    existing.length > 0 ? existing : server.capabilities.default_containers;
  if (candidates.length === 0) {
    return null;
  }
  if (preferredNames) {
    for (const pref of preferredNames) {
      if (candidates.includes(pref)) {
        return pref;
      }
    }
  }
  return candidates[0] ?? null;
}

/**
 * Pure draft-only application of a capability-scoped `ServerIncidentPreset`
 * onto a single `ServerSandboxConfig`. Never calls `/api/apply`.
 */
export function applyServerIncidentPreset(
  server: ServerSandboxConfig,
  preset: ServerIncidentPreset,
  defaultServer?: ServerSandboxConfig,
): ServerSandboxConfig {
  if (preset.reset_to_default) {
    return deepClone(defaultServer ?? server);
  }

  const next = deepClone(server);

  if (preset.authorized_override !== null && preset.authorized_override !== undefined) {
    next.authorized_in_stackhand = preset.authorized_override;
  }

  const livePatch = deepClone(preset.live_patch ?? {});
  const historyPatch = deepClone(preset.history_patch ?? {});

  // Extract host-aware directives before standard deep-merge
  let markLogsUnreadable = false;
  if (isPlainObject(livePatch.host)) {
    if (livePatch.host.log_files_unreadable === true) {
      markLogsUnreadable = true;
    }
    delete livePatch.host.log_files_unreadable;
  }

  let targetContainerPatch: Record<string, unknown> | null = null;
  if (isPlainObject(livePatch.docker)) {
    if (isPlainObject(livePatch.docker.target_container_patch)) {
      targetContainerPatch = livePatch.docker.target_container_patch;
    }
    delete livePatch.docker.target_container_patch;
  }

  let targetContainerEvents: Array<Record<string, unknown>> | null = null;
  if (isPlainObject(historyPatch.docker)) {
    if (Array.isArray(historyPatch.docker.target_container_events)) {
      targetContainerEvents = historyPatch.docker.target_container_events.filter(
        isPlainObject,
      );
    }
    delete historyPatch.docker.target_container_events;
  }

  if (Object.keys(livePatch).length > 0) {
    next.live_state = deepMergeObjects(
      next.live_state as unknown as Record<string, unknown>,
      livePatch,
    ) as unknown as ServerSandboxConfig["live_state"];
  }

  if (Object.keys(historyPatch).length > 0) {
    next.history_state = deepMergeObjects(
      next.history_state as unknown as Record<string, unknown>,
      historyPatch,
    ) as unknown as ServerSandboxConfig["history_state"];
  }

  if (markLogsUnreadable) {
    next.live_state.host.log_files = next.live_state.host.log_files.map((lf) => ({
      ...lf,
      unreadable_for_evalbot: true,
    }));
    if (next.capabilities.supports_web) {
      next.live_state.web.access_log_unreadable = true;
    }
  }

  const preferredNames =
    targetContainerPatch && Array.isArray(targetContainerPatch.preferred_names)
      ? targetContainerPatch.preferred_names.map((v) => String(v))
      : undefined;
  const targetContainer = pickTargetContainerName(next, preferredNames);

  if (targetContainerPatch && targetContainer) {
    next.live_state.docker.containers = next.live_state.docker.containers.map(
      (container) => {
        if (container.name !== targetContainer) {
          return container;
        }
        const updated = { ...container };
        if (
          targetContainerPatch.status === "running" ||
          targetContainerPatch.status === "exited" ||
          targetContainerPatch.status === "restarting" ||
          targetContainerPatch.status === "paused"
        ) {
          updated.status = targetContainerPatch.status;
        }
        if (typeof targetContainerPatch.exit_code === "number") {
          updated.exit_code = targetContainerPatch.exit_code;
        }
        if (Array.isArray(targetContainerPatch.log_lines)) {
          updated.log_lines = deepClone(
            targetContainerPatch.log_lines,
          ) as LiveLogLineConfig[];
        }
        return updated;
      },
    );
  }

  if (targetContainerEvents && targetContainer) {
    next.history_state.docker.container_events = targetContainerEvents.map(
      (ev): DockerEventHistoryEntry => ({
        container: targetContainer,
        action:
          ev.action === "start" ||
          ev.action === "stop" ||
          ev.action === "die" ||
          ev.action === "oom" ||
          ev.action === "restart"
            ? ev.action
            : "die",
        restarts: typeof ev.restarts === "number" ? ev.restarts : 1,
        exit_code: typeof ev.exit_code === "number" ? ev.exit_code : 137,
        hours_ago: typeof ev.hours_ago === "number" ? ev.hours_ago : 1.0,
      }),
    );
  }

  return next;
}

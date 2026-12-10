/**
 * Pure deterministic snapshot/SSE reconciliation and timeline projections for `work` & `add` sessions.
 */

import type {
  CardEventData,
  CloseReason,
  ClosedEventData,
  PublicEventEnvelope,
  SessionSnapshotResponse,
} from "../api/types";

export interface SessionCacheEntry {
  snapshot: SessionSnapshotResponse;
  seenSeqs: ReadonlySet<number>;
}

export interface StreamEventApplyResult {
  entry: SessionCacheEntry;
  applied: boolean;
  needsSnapshotRefresh: boolean;
  closedArrived: boolean;
}

function mergeNonStatusEvents(
  existing: readonly PublicEventEnvelope[],
  incoming: readonly PublicEventEnvelope[],
): PublicEventEnvelope[] {
  const bySeq = new Map<number, PublicEventEnvelope>();
  for (const env of existing) {
    if (env.data.kind !== "status") {
      bySeq.set(env.seq, env);
    }
  }
  for (const env of incoming) {
    if (env.data.kind !== "status") {
      bySeq.set(env.seq, env);
    }
  }
  return Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq);
}

/**
 * Reconcile an incoming authoritative `SessionSnapshotResponse` with monotonic cursor guard.
 * Older snapshots (`incoming.cursor < prev.snapshot.cursor`) are strictly ignored so stale responses
 * can never roll back the rendered timeline or re-open consumed waits.
 */
export function applySnapshot(
  prev: SessionCacheEntry | undefined,
  incoming: SessionSnapshotResponse,
): SessionCacheEntry {
  if (prev && incoming.cursor < prev.snapshot.cursor) {
    return prev;
  }

  const mergedEvents = prev
    ? mergeNonStatusEvents(prev.snapshot.events, incoming.events)
    : mergeNonStatusEvents([], incoming.events);

  const seen = new Set<number>(prev ? prev.seenSeqs : []);
  for (const env of mergedEvents) {
    seen.add(env.seq);
  }

  const effectiveClosed = incoming.closed ?? prev?.snapshot.closed ?? null;
  const normalizedSnapshot: SessionSnapshotResponse = {
    ...incoming,
    cursor: Math.max(incoming.cursor, prev?.snapshot.cursor ?? 0),
    events: mergedEvents,
    closed: effectiveClosed,
    pending: effectiveClosed !== null ? null : incoming.pending,
    can_stop: effectiveClosed !== null ? false : incoming.can_stop,
    current_status: effectiveClosed !== null ? null : incoming.current_status,
  };

  return {
    snapshot: normalizedSnapshot,
    seenSeqs: seen,
  };
}

/**
 * Apply a single SSE event envelope deduplicated strictly by `(session_id, seq)`.
 */
export function applyStreamEvent(
  prev: SessionCacheEntry,
  envelope: PublicEventEnvelope,
): StreamEventApplyResult {
  if (prev.seenSeqs.has(envelope.seq)) {
    return {
      entry: prev,
      applied: false,
      needsSnapshotRefresh: false,
      closedArrived: false,
    };
  }

  const nextSeen = new Set<number>(prev.seenSeqs);
  nextSeen.add(envelope.seq);

  const nextCursor = Math.max(prev.snapshot.cursor, envelope.seq);
  const ev = envelope.data;

  if (ev.kind === "status") {
    if (prev.snapshot.closed !== null) {
      return {
        entry: {
          snapshot: { ...prev.snapshot, cursor: nextCursor },
          seenSeqs: nextSeen,
        },
        applied: true,
        needsSnapshotRefresh: false,
        closedArrived: false,
      };
    }
    const canStopChanged = ev.can_stop !== prev.snapshot.can_stop;
    const nextSnapshot: SessionSnapshotResponse = {
      ...prev.snapshot,
      cursor: nextCursor,
      current_status: ev,
      can_stop: ev.can_stop,
      // When protected install starts (`can_stop` flips to false in add mode), drop pending wait immediately.
      pending: prev.snapshot.mode === "add" && !ev.can_stop ? null : prev.snapshot.pending,
    };
    return {
      entry: { snapshot: nextSnapshot, seenSeqs: nextSeen },
      applied: true,
      needsSnapshotRefresh: canStopChanged,
      closedArrived: false,
    };
  }

  const mergedEvents = mergeNonStatusEvents(prev.snapshot.events, [envelope]);

  if (ev.kind === "closed") {
    return {
      entry: {
        snapshot: {
          ...prev.snapshot,
          cursor: nextCursor,
          events: mergedEvents,
          closed: ev,
          pending: null,
          can_stop: false,
          current_status: null,
        },
        seenSeqs: nextSeen,
      },
      applied: true,
      needsSnapshotRefresh: false,
      closedArrived: true,
    };
  }

  if (ev.kind === "question" || ev.kind === "card") {
    return {
      entry: {
        snapshot: {
          ...prev.snapshot,
          cursor: nextCursor,
          events: mergedEvents,
          current_status: null,
        },
        seenSeqs: nextSeen,
      },
      applied: true,
      needsSnapshotRefresh: true,
      closedArrived: false,
    };
  }

  // ev.kind === "message"
  const isAgentOrSystem = ev.speaker === "assistant" || ev.speaker === "system";
  return {
    entry: {
      snapshot: {
        ...prev.snapshot,
        cursor: nextCursor,
        events: mergedEvents,
        current_status: isAgentOrSystem ? null : prev.snapshot.current_status,
      },
      seenSeqs: nextSeen,
    },
    applied: true,
    needsSnapshotRefresh: isAgentOrSystem,
    closedArrived: false,
  };
}

export interface QuestionItemView {
  seq: number;
  waitId: string;
  text: string;
  options: readonly string[];
  reply: string | null;
}

export interface AssistantMessageView {
  seq: number;
  messageId: string;
  text: string;
}

export interface SystemMessageView {
  seq: number;
  messageId: string;
  text: string;
}

export interface WorkTurnView {
  promptSeq: number;
  promptText: string;
  questions: QuestionItemView[];
  answers: AssistantMessageView[];
}

export interface WorkTimeline {
  turns: WorkTurnView[];
  systemMessages: SystemMessageView[];
  closedEvent: ClosedEventData | null;
}

export function buildWorkTimeline(events: readonly PublicEventEnvelope[]): WorkTimeline {
  const turns: WorkTurnView[] = [];
  const systemMessages: SystemMessageView[] = [];
  let closedEvent: ClosedEventData | null = null;
  let expectingReplyFor: QuestionItemView | null = null;

  for (const env of events) {
    const data = env.data;
    if (data.kind === "status") {
      continue;
    }
    if (data.kind === "closed") {
      closedEvent = data;
      expectingReplyFor = null;
      continue;
    }
    if (data.kind === "question") {
      let currentTurn = turns[turns.length - 1];
      if (!currentTurn) {
        currentTurn = { promptSeq: env.seq, promptText: "", questions: [], answers: [] };
        turns.push(currentTurn);
      }
      const q: QuestionItemView = {
        seq: env.seq,
        waitId: data.wait_id,
        text: data.text,
        options: data.options,
        reply: null,
      };
      currentTurn.questions.push(q);
      expectingReplyFor = q;
      continue;
    }
    if (data.kind === "message") {
      if (data.speaker === "user") {
        if (expectingReplyFor && expectingReplyFor.reply === null) {
          expectingReplyFor.reply = data.text;
          expectingReplyFor = null;
        } else {
          turns.push({
            promptSeq: env.seq,
            promptText: data.text,
            questions: [],
            answers: [],
          });
          expectingReplyFor = null;
        }
        continue;
      }
      if (data.speaker === "assistant") {
        let currentTurn = turns[turns.length - 1];
        if (!currentTurn) {
          currentTurn = { promptSeq: env.seq, promptText: "", questions: [], answers: [] };
          turns.push(currentTurn);
        }
        currentTurn.answers.push({
          seq: env.seq,
          messageId: data.message_id,
          text: data.text,
        });
        expectingReplyFor = null;
        continue;
      }
      if (data.speaker === "system") {
        systemMessages.push({
          seq: env.seq,
          messageId: data.message_id,
          text: data.text,
        });
        expectingReplyFor = null;
      }
    }
  }

  return { turns, systemMessages, closedEvent };
}

export interface AddCardItemView {
  seq: number;
  card: CardEventData;
  remark: string | null;
}

export interface AddNonUserMessageView {
  seq: number;
  messageId: string;
  speaker: "assistant" | "system";
  text: string;
}

export interface AddTimeline {
  questions: QuestionItemView[];
  cards: AddCardItemView[];
  assistantMessages: AssistantMessageView[];
  systemMessages: SystemMessageView[];
  nonUserMessages: AddNonUserMessageView[];
  closedEvent: ClosedEventData | null;
}

export function buildAddTimeline(events: readonly PublicEventEnvelope[]): AddTimeline {
  const questions: QuestionItemView[] = [];
  const cards: AddCardItemView[] = [];
  const assistantMessages: AssistantMessageView[] = [];
  const systemMessages: SystemMessageView[] = [];
  const nonUserMessages: AddNonUserMessageView[] = [];
  let closedEvent: ClosedEventData | null = null;
  let lastWaitTarget: { kind: "question"; item: QuestionItemView } | { kind: "card"; item: AddCardItemView } | null =
    null;

  for (const env of events) {
    const data = env.data;
    if (data.kind === "status") {
      continue;
    }
    if (data.kind === "closed") {
      closedEvent = data;
      lastWaitTarget = null;
      continue;
    }
    if (data.kind === "question") {
      const q: QuestionItemView = {
        seq: env.seq,
        waitId: data.wait_id,
        text: data.text,
        options: data.options,
        reply: null,
      };
      questions.push(q);
      lastWaitTarget = { kind: "question", item: q };
      continue;
    }
    if (data.kind === "card") {
      const c: AddCardItemView = {
        seq: env.seq,
        card: data,
        remark: null,
      };
      cards.push(c);
      lastWaitTarget = { kind: "card", item: c };
      continue;
    }
    if (data.kind === "message") {
      if (data.speaker === "user") {
        if (lastWaitTarget?.kind === "question" && lastWaitTarget.item.reply === null) {
          lastWaitTarget.item.reply = data.text;
          lastWaitTarget = null;
        } else if (lastWaitTarget?.kind === "card" && lastWaitTarget.item.remark === null) {
          lastWaitTarget.item.remark = data.text;
          lastWaitTarget = null;
        }
        continue;
      }
      if (data.speaker === "assistant") {
        assistantMessages.push({
          seq: env.seq,
          messageId: data.message_id,
          text: data.text,
        });
        nonUserMessages.push({
          seq: env.seq,
          messageId: data.message_id,
          speaker: "assistant",
          text: data.text,
        });
        continue;
      }
      if (data.speaker === "system") {
        systemMessages.push({
          seq: env.seq,
          messageId: data.message_id,
          text: data.text,
        });
        nonUserMessages.push({
          seq: env.seq,
          messageId: data.message_id,
          speaker: "system",
          text: data.text,
        });
      }
    }
  }

  return { questions, cards, assistantMessages, systemMessages, nonUserMessages, closedEvent };
}

/** Fallback text ONLY when a closed session has no preceding terminal system message. */
export function formatCloseFallback(reason: CloseReason): string {
  switch (reason) {
    case "added":
      return "Сервер добавлен. Логгеры установлены.";
    case "deny":
      return "Добавление отменено. Сервер не добавлен, логгеры не установлены.";
    case "last_card":
      return "Лимит редакций карточки исчерпан. Сервер не добавлен.";
    case "install_failed":
      return "Установка логгеров завершилась ошибкой. Сервер не добавлен.";
    case "inspection_access_lost":
      return "Доступ к серверу потерян во время осмотра. Сервер не добавлен.";
    case "answer_limit":
      return "Лимит исчерпан, попробуйте снова.";
    case "question_limit":
      return "Исчерпан лимит уточнений.";
    case "tool_limit":
      return "Превышен лимит обращений к инструментам.";
    case "model_limit":
      return "Превышен лимит обращений к модели.";
    case "stopped":
      return "Работа остановлена инженером.";
    case "new_chat":
      return "Чат закрыт в связи с переходом к новому чату.";
    case "internal_error":
      return "Внутренняя ошибка, попробуйте снова.";
  }
}

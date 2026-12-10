"""U13: Operational SLI SQL, latency P50/P95 series, role input lengths, and measured GPU cost."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, text

from stackhand.app.config import DEFAULT_GPU_HOURLY_RATE_USD
from stackhand.app.db import normalize_utc_timestamp
from stackhand.app.journal import VALID_CLOSE_REASONS, VALID_ENVS, VALID_ROLES

VALID_PCT_TARGET = 99.0
VALID_PCT_BUDGET = 1.0
COMPLETED_PCT_TARGET = 97.0
COMPLETED_PCT_BUDGET = 3.0
DISLIKES_WEEKLY_BUDGET = 3
MINIMAL_PATH_P95_BUDGET_S = 120.0

# Verbatim operations.md SLI SQL extended with optional series_id predicate over `ev`.
SLI_SERIES_SQL_QUERY = """
WITH sample AS (
  SELECT kind, payload FROM ev
  WHERE env = :env
    AND ts >= :from_utc
    AND ts < :to_utc
    AND (:series_id IS NULL OR series_id = :series_id)
), models AS (
  SELECT json_extract(payload, '$.status') AS status,
         json_extract(payload, '$.expected_tool') AS expected,
         json_extract(payload, '$.format_valid') AS valid
  FROM sample WHERE kind = 'model.finished'
), closures AS (
  SELECT json_extract(payload, '$.reason') AS reason
  FROM sample WHERE kind = 'session.closed'
), feedback AS (
  SELECT json_extract(payload, '$.rating') AS rating
  FROM sample WHERE kind = 'feedback'
)
SELECT
  CASE WHEN NOT EXISTS (
    SELECT 1 FROM models WHERE status IS NULL OR
      (status = 'ok' AND (expected IS NULL OR expected NOT IN (0, 1) OR
       (expected = 1 AND (valid IS NULL OR valid NOT IN (0, 1)))))
  ) THEN (SELECT 100.0 * avg(valid) FROM models
          WHERE status = 'ok' AND expected = 1) END AS valid_pct,
  CASE WHEN NOT EXISTS (
    SELECT 1 FROM closures WHERE reason IS NULL OR reason NOT IN
      (SELECT value FROM json_each(:close_reasons))
  ) THEN (SELECT 100.0 * avg(reason <> 'internal_error') FROM closures)
  END AS completed_pct,
  CASE WHEN NOT EXISTS (
    SELECT 1 FROM feedback WHERE rating IS NULL OR rating NOT IN ('up', 'down')
  ) THEN (SELECT count(*) FROM feedback WHERE rating = 'down') END AS dislikes
"""

_SLI_DIAGNOSTICS_SQL = """
WITH sample AS (
  SELECT scope_kind, scope_id, event_id, kind, model_call_id, attempt_no, payload
  FROM ev
  WHERE env = :env
    AND ts >= :from_utc
    AND ts < :to_utc
    AND (:series_id IS NULL OR series_id = :series_id)
), models AS (
  SELECT scope_kind, scope_id, model_call_id, attempt_no,
         json_extract(payload, '$.status') AS status,
         json_extract(payload, '$.expected_tool') AS expected,
         json_extract(payload, '$.format_valid') AS valid
  FROM sample WHERE kind = 'model.finished'
), closures AS (
  SELECT scope_id, json_extract(payload, '$.reason') AS reason
  FROM sample WHERE kind = 'session.closed'
), feedback AS (
  SELECT json_extract(payload, '$.rating') AS rating
  FROM sample WHERE kind = 'feedback'
), preflights AS (
  SELECT json_extract(payload, '$.sent') AS sent
  FROM sample WHERE kind = 'model.preflight'
), tools_done AS (
  SELECT json_extract(payload, '$.executed') AS executed
  FROM sample WHERE kind = 'tool.finished'
), tools_rej AS (
  SELECT 1 AS one
  FROM sample WHERE kind = 'tool.rejected'
), started_attempts AS (
  SELECT scope_kind, scope_id, model_call_id, attempt_no
  FROM sample WHERE kind = 'model.started'
)
SELECT
  (SELECT count(*) FROM models) AS physical_model_attempts,
  (SELECT count(DISTINCT scope_kind || ':' || scope_id || ':' || COALESCE(model_call_id, ''))
     FROM models WHERE status = 'ok') AS logical_model_calls_with_reply,
  (SELECT count(*) FROM models WHERE status = 'ok' AND expected = 1) AS valid_denominator,
  (SELECT count(*) FROM models WHERE status = 'ok' AND expected = 1 AND valid = 1) AS valid_numerator,
  (SELECT count(*) FROM models WHERE status IS NULL) AS bad_model_status_count,
  (SELECT count(*) FROM models
     WHERE status = 'ok' AND (expected IS NULL OR expected NOT IN (0, 1))) AS bad_expected_tool_count,
  (SELECT count(*) FROM models
     WHERE status = 'ok' AND expected = 1 AND (valid IS NULL OR valid NOT IN (0, 1))) AS bad_format_valid_count,
  (SELECT count(*) FROM preflights WHERE sent = 0) AS preflight_not_sent_count,
  (SELECT count(*) FROM tools_done WHERE executed = 1) AS executed_tool_calls,
  (SELECT count(*) FROM tools_rej) AS rejected_tool_calls,
  (SELECT count(*) FROM started_attempts sa
     WHERE NOT EXISTS (
       SELECT 1 FROM models m
       WHERE m.scope_kind = sa.scope_kind
         AND m.scope_id = sa.scope_id
         AND m.model_call_id = sa.model_call_id
         AND m.attempt_no = sa.attempt_no
     )) AS unterminated_model_attempts,
  (SELECT count(*) FROM closures) AS closed_sessions_count,
  (SELECT count(*) FROM closures
     WHERE reason IS NOT NULL
       AND reason IN (SELECT value FROM json_each(:close_reasons))
       AND reason <> 'internal_error') AS completed_numerator,
  (SELECT count(*) FROM closures
     WHERE reason IS NULL OR reason NOT IN (SELECT value FROM json_each(:close_reasons))) AS bad_close_reason_count,
  (SELECT count(DISTINCT scope_id) FROM sample WHERE kind = 'session.opened') AS opened_sessions_count,
  (SELECT count(*) FROM feedback) AS feedback_total,
  (SELECT count(*) FROM feedback
     WHERE rating IS NULL OR rating NOT IN ('up', 'down')) AS bad_feedback_rating_count
"""

_UNCLOSED_SESSIONS_SQL = """
SELECT DISTINCT o.scope_id AS session_id
FROM ev AS o
WHERE o.env = :env
  AND o.scope_kind = 'session'
  AND o.kind = 'session.opened'
  AND o.ts >= :from_utc
  AND o.ts < :to_utc
  AND (:series_id IS NULL OR o.series_id = :series_id)
  AND NOT EXISTS (
    SELECT 1 FROM ev AS c
    WHERE c.env = o.env
      AND c.scope_kind = 'session'
      AND c.scope_id = o.scope_id
      AND c.kind = 'session.closed'
      AND (:series_id IS NULL OR c.series_id = :series_id)
  )
ORDER BY o.scope_id ASC
"""


# ---------------------------------------------------------------------------
# Public Value Objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SliReport:
    """Operational SLI summary for a single ``env``, UTC ``[from_utc, to_utc)``, and optional series."""

    env: str
    series_id: str | None
    from_utc: str
    to_utc: str
    valid_pct: float | None
    valid_numerator: int
    valid_denominator: int
    physical_model_attempts: int
    logical_model_calls_with_reply: int
    preflight_not_sent_count: int
    unterminated_model_attempts: int
    executed_tool_calls: int
    rejected_tool_calls: int
    completed_pct: float | None
    completed_numerator: int
    closed_sessions_count: int
    opened_sessions_count: int
    unclosed_sessions_count: int
    unclosed_session_ids: tuple[str, ...]
    dislikes: int | None
    feedback_total: int
    incomplete_metrics: dict[str, tuple[str, ...]]
    valid_target_pct: float = VALID_PCT_TARGET
    completed_target_pct: float = COMPLETED_PCT_TARGET
    dislikes_weekly_budget: int = DISLIKES_WEEKLY_BUDGET

    @property
    def valid_meets_target(self) -> bool | None:
        return None if self.valid_pct is None else self.valid_pct >= self.valid_target_pct

    @property
    def completed_meets_target(self) -> bool | None:
        return None if self.completed_pct is None else self.completed_pct >= self.completed_target_pct

    @property
    def dislikes_within_budget(self) -> bool | None:
        return None if self.dislikes is None else self.dislikes <= self.dislikes_weekly_budget


@dataclass(frozen=True)
class LatencySeriesStats:
    """P50/P95 summary for one latency series with explicit unit, method, and retry accounting."""

    name: str
    unit: str
    method: str
    observation_unit: str
    retry_handling: str
    sample_size: int
    excluded_count: int
    min_s: float | None
    p50_s: float | None
    p95_s: float | None
    max_s: float | None
    budget_p95_s: float | None
    within_budget: bool | None
    values_s: tuple[float, ...]


@dataclass(frozen=True)
class LatencyReport:
    """Separate P50/P95 latency statistics for sessions, model attempts/calls, and minimal path."""

    env: str
    series_id: str | None
    from_utc: str
    to_utc: str
    sessions: LatencySeriesStats
    model_physical_attempts: LatencySeriesStats
    model_logical_calls: LatencySeriesStats
    minimal_work_path: LatencySeriesStats


@dataclass(frozen=True)
class RoleInputLengthStats:
    """Input prompt token distribution for one Stackhand role (KT-4 §9.6)."""

    role: str
    count: int
    missing_count: int
    min_tokens: int | None
    max_tokens: int | None
    avg_tokens: float | None
    p50_tokens: float | None
    p95_tokens: float | None
    values: tuple[int, ...]


@dataclass(frozen=True)
class SessionGpuCost:
    """Measured GPU time and USD cost for a single session (strictly ``None`` when unmeasured)."""

    session_id: str
    gpu_seconds: float | None
    gpu_hours: float | None
    cost_usd: float | None
    measured_model_attempts: int
    total_model_attempts: int
    gpu_measurement_complete: bool


@dataclass(frozen=True)
class ResourceReport:
    """Input token lengths by role and measured GPU hours/USD cost with explicit coverage."""

    env: str
    series_id: str | None
    from_utc: str
    to_utc: str
    role_input_lengths: dict[str, RoleInputLengthStats]
    session_gpu_costs: dict[str, SessionGpuCost]
    gpu_measured_sessions: int
    total_sessions: int
    gpu_coverage_ratio: float | None
    gpu_coverage_label: str
    gpu_hourly_rate_usd: float | None
    currency: str
    measured_gpu_hours: float | None
    measured_cost_usd: float | None
    total_gpu_hours: float | None
    total_cost_usd: float | None


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------


def _validate_window(env: str, from_utc: datetime | str, to_utc: datetime | str) -> tuple[str, str]:
    if env not in VALID_ENVS:
        raise ValueError(f"Unsupported env {env!r}; expected one of {sorted(VALID_ENVS)}.")
    from_norm = normalize_utc_timestamp(from_utc)
    to_norm = normalize_utc_timestamp(to_utc)
    if from_norm >= to_norm:
        raise ValueError(f"from_utc ({from_norm}) must be strictly earlier than to_utc ({to_norm}).")
    return from_norm, to_norm


def _parse_utc(ts_str: str) -> datetime:
    return datetime.fromisoformat(ts_str)


def _is_non_neg_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value)) and float(value) >= 0.0


def _is_non_neg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def compute_percentile(values: Sequence[float], q: float) -> float | None:
    """Compute quantile ``q`` in ``[0.0, 1.0]`` via deterministic R-7 linear interpolation."""
    if not (0.0 <= q <= 1.0):
        raise ValueError(f"Quantile q must be in [0.0, 1.0], got {q!r}.")
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    n = len(ordered)
    if n == 1:
        return ordered[0]
    pos = (n - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] + frac * (ordered[hi] - ordered[lo])


def _build_latency_series(
    *,
    name: str,
    observation_unit: str,
    retry_handling: str,
    values_s: Sequence[float],
    excluded_count: int,
    budget_p95_s: float | None,
) -> LatencySeriesStats:
    ordered = tuple(sorted(float(v) for v in values_s))
    p50 = compute_percentile(ordered, 0.50)
    p95 = compute_percentile(ordered, 0.95)
    within: bool | None = None
    if budget_p95_s is not None and p95 is not None:
        within = p95 <= budget_p95_s
    return LatencySeriesStats(
        name=name,
        unit="seconds",
        method="linear_interpolation",
        observation_unit=observation_unit,
        retry_handling=retry_handling,
        sample_size=len(ordered),
        excluded_count=excluded_count,
        min_s=ordered[0] if ordered else None,
        p50_s=p50,
        p95_s=p95,
        max_s=ordered[-1] if ordered else None,
        budget_p95_s=budget_p95_s,
        within_budget=within,
        values_s=ordered,
    )


def _extract_measured_gpu_seconds(payload: Mapping[str, Any]) -> float | None:
    """Extract strictly measured GPU execution duration in seconds.

    NEVER substitutes client ``elapsed_ns`` or Ollama ``total_duration``/``load_duration``/
    ``prompt_eval_duration``/``eval_duration``.
    """
    if _is_non_neg_number(payload.get("gpu_time_ns")):
        return float(payload["gpu_time_ns"]) / 1e9
    if _is_non_neg_number(payload.get("gpu_ns")):
        return float(payload["gpu_ns"]) / 1e9
    if _is_non_neg_number(payload.get("gpu_ms")):
        return float(payload["gpu_ms"]) / 1e3
    if _is_non_neg_number(payload.get("gpu_time_s")):
        return float(payload["gpu_time_s"])
    if _is_non_neg_number(payload.get("gpu_seconds")):
        return float(payload["gpu_seconds"])
    return None


def _extract_input_tokens(payload: Mapping[str, Any]) -> int | None:
    """Read input token length for role sizing (KT-4 §9.6)."""
    for key in ("input_tokens", "input_length", "prompt_eval_count"):
        val = payload.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            return val
    return None


# ---------------------------------------------------------------------------
# Public Metric Calculators
# ---------------------------------------------------------------------------


def compute_sli_report(
    engine: Engine,
    *,
    env: str,
    from_utc: datetime | str,
    to_utc: datetime | str,
    series_id: str | None = None,
    close_reasons: Iterable[str] = VALID_CLOSE_REASONS,
) -> SliReport:
    """Compute operational SLIs via SQL over ``ev`` with strict UTC ``[from_utc, to_utc)`` bounds."""
    from_norm, to_norm = _validate_window(env, from_utc, to_utc)
    reasons_json = json.dumps(sorted(set(close_reasons)), ensure_ascii=False)
    params = {
        "env": env,
        "from_utc": from_norm,
        "to_utc": to_norm,
        "series_id": series_id,
        "close_reasons": reasons_json,
    }

    with engine.connect() as conn:
        sli_row = conn.execute(text(SLI_SERIES_SQL_QUERY), params).mappings().one()
        diag_row = conn.execute(text(_SLI_DIAGNOSTICS_SQL), params).mappings().one()
        unclosed_ids = tuple(
            str(r[0]) for r in conn.execute(text(_UNCLOSED_SESSIONS_SQL), params).all()
        )

    incomplete: dict[str, tuple[str, ...]] = {}

    valid_issues: list[str] = []
    if int(diag_row["bad_model_status_count"] or 0) > 0:
        valid_issues.append("invalid_or_missing_model_status")
    if int(diag_row["bad_expected_tool_count"] or 0) > 0:
        valid_issues.append("missing_or_invalid_expected_tool")
    if int(diag_row["bad_format_valid_count"] or 0) > 0:
        valid_issues.append("missing_or_invalid_format_valid")
    if valid_issues:
        incomplete["valid_pct"] = tuple(valid_issues)

    if int(diag_row["bad_close_reason_count"] or 0) > 0:
        incomplete["completed_pct"] = ("missing_or_invalid_close_reason",)

    if int(diag_row["bad_feedback_rating_count"] or 0) > 0:
        incomplete["dislikes"] = ("missing_or_invalid_feedback_rating",)

    raw_valid_pct = sli_row["valid_pct"]
    raw_completed_pct = sli_row["completed_pct"]
    raw_dislikes = sli_row["dislikes"]

    return SliReport(
        env=env,
        series_id=series_id,
        from_utc=from_norm,
        to_utc=to_norm,
        valid_pct=float(raw_valid_pct) if raw_valid_pct is not None else None,
        valid_numerator=int(diag_row["valid_numerator"] or 0),
        valid_denominator=int(diag_row["valid_denominator"] or 0),
        physical_model_attempts=int(diag_row["physical_model_attempts"] or 0),
        logical_model_calls_with_reply=int(diag_row["logical_model_calls_with_reply"] or 0),
        preflight_not_sent_count=int(diag_row["preflight_not_sent_count"] or 0),
        unterminated_model_attempts=int(diag_row["unterminated_model_attempts"] or 0),
        executed_tool_calls=int(diag_row["executed_tool_calls"] or 0),
        rejected_tool_calls=int(diag_row["rejected_tool_calls"] or 0),
        completed_pct=float(raw_completed_pct) if raw_completed_pct is not None else None,
        completed_numerator=int(diag_row["completed_numerator"] or 0),
        closed_sessions_count=int(diag_row["closed_sessions_count"] or 0),
        opened_sessions_count=int(diag_row["opened_sessions_count"] or 0),
        unclosed_sessions_count=len(unclosed_ids),
        unclosed_session_ids=unclosed_ids,
        dislikes=int(raw_dislikes) if raw_dislikes is not None else None,
        feedback_total=int(diag_row["feedback_total"] or 0),
        incomplete_metrics=incomplete,
    )


def compute_latency_stats(
    engine: Engine,
    *,
    env: str,
    from_utc: datetime | str,
    to_utc: datetime | str,
    series_id: str | None = None,
    minimal_path_budget_s: float = MINIMAL_PATH_P95_BUDGET_S,
) -> LatencyReport:
    """Compute separate P50/P95 latency series for sessions, attempts, logical calls, and minimal path."""
    from_norm, to_norm = _validate_window(env, from_utc, to_utc)
    if isinstance(minimal_path_budget_s, bool) or not math.isfinite(minimal_path_budget_s) or minimal_path_budget_s <= 0:
        raise ValueError("minimal_path_budget_s must be a positive finite number.")

    params = {
        "env": env,
        "from_utc": from_norm,
        "to_utc": to_norm,
        "series_id": series_id,
    }

    with engine.connect() as conn:
        # 1. Closed session durations (`session.closed.ts - session.opened.ts`).
        closed_rows = conn.execute(
            text(
                """
                SELECT c.scope_id AS session_id, o.ts AS open_ts, c.ts AS close_ts
                FROM ev AS c
                LEFT JOIN ev AS o
                  ON o.env = c.env
                 AND o.scope_kind = 'session'
                 AND o.scope_id = c.scope_id
                 AND o.kind = 'session.opened'
                 AND (:series_id IS NULL OR o.series_id = :series_id)
                WHERE c.env = :env
                  AND c.scope_kind = 'session'
                  AND c.kind = 'session.closed'
                  AND c.ts >= :from_utc
                  AND c.ts < :to_utc
                  AND (:series_id IS NULL OR c.series_id = :series_id)
                ORDER BY c.scope_id ASC
                """
            ),
            params,
        ).mappings().all()

        unclosed_count = len(conn.execute(text(_UNCLOSED_SESSIONS_SQL), params).all())

        # 2 & 3. Model attempts & logical calls (`elapsed_ns / 1e9`).
        model_rows = conn.execute(
            text(
                """
                SELECT scope_kind, scope_id, event_id, model_call_id, payload
                FROM ev
                WHERE env = :env
                  AND kind = 'model.finished'
                  AND ts >= :from_utc
                  AND ts < :to_utc
                  AND (:series_id IS NULL OR series_id = :series_id)
                ORDER BY scope_kind ASC, scope_id ASC, seq ASC
                """
            ),
            params,
        ).mappings().all()

        # 4. Work session timelines for minimal working path (prompt -> assistant answer).
        work_session_ids = [
            str(r[0])
            for r in conn.execute(
                text(
                    """
                    SELECT DISTINCT o.scope_id
                    FROM ev AS o
                    WHERE o.env = :env
                      AND o.scope_kind = 'session'
                      AND o.kind = 'session.opened'
                      AND json_extract(o.payload, '$.mode') = 'work'
                      AND (:series_id IS NULL OR o.series_id = :series_id)
                      AND EXISTS (
                        SELECT 1 FROM ev AS e
                        WHERE e.env = o.env
                          AND e.scope_kind = 'session'
                          AND e.scope_id = o.scope_id
                          AND e.ts >= :from_utc
                          AND e.ts < :to_utc
                          AND (:series_id IS NULL OR e.series_id = :series_id)
                      )
                    ORDER BY o.scope_id ASC
                    """
                ),
                params,
            ).all()
        ]

        work_events_by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
        if work_session_ids:
            timeline_rows = conn.execute(
                text(
                    """
                    SELECT scope_id, event_id, seq, ts, kind, model_call_id, payload
                    FROM ev
                    WHERE env = :env
                      AND scope_kind = 'session'
                      AND kind IN ('message', 'agent.started', 'tool.finished', 'model.finished')
                      AND (:series_id IS NULL OR series_id = :series_id)
                    ORDER BY scope_id ASC, seq ASC
                    """
                ),
                params,
            ).mappings().all()
            work_set = set(work_session_ids)
            for row in timeline_rows:
                sid = str(row["scope_id"])
                if sid in work_set:
                    work_events_by_session[sid].append(
                        {
                            "event_id": str(row["event_id"]),
                            "seq": int(row["seq"]),
                            "ts": str(row["ts"]),
                            "kind": str(row["kind"]),
                            "model_call_id": row["model_call_id"],
                            "payload": json.loads(str(row["payload"])),
                        }
                    )

    # Assemble series 1: closed sessions
    session_durations: list[float] = []
    session_excluded = unclosed_count
    for row in closed_rows:
        open_ts = row["open_ts"]
        close_ts = row["close_ts"]
        if open_ts is None or close_ts is None:
            session_excluded += 1
            continue
        delta = (_parse_utc(str(close_ts)) - _parse_utc(str(open_ts))).total_seconds()
        if delta < 0.0:
            session_excluded += 1
            continue
        session_durations.append(delta)

    # Assemble series 2 & 3: physical attempts and logical calls
    physical_durations: list[float] = []
    physical_excluded = 0
    logical_groups: dict[tuple[str, str, str], list[float | None]] = defaultdict(list)

    for row in model_rows:
        payload = json.loads(str(row["payload"]))
        elapsed_raw = payload.get("elapsed_ns")
        key = (
            str(row["scope_kind"]),
            str(row["scope_id"]),
            str(row["model_call_id"]) if row["model_call_id"] is not None else str(row["event_id"]),
        )
        if _is_non_neg_number(elapsed_raw):
            sec = float(elapsed_raw) / 1e9
            physical_durations.append(sec)
            logical_groups[key].append(sec)
        else:
            physical_excluded += 1
            logical_groups[key].append(None)

    logical_durations: list[float] = []
    logical_excluded = 0
    for parts in logical_groups.values():
        if any(p is None for p in parts):
            logical_excluded += 1
        else:
            logical_durations.append(sum(p for p in parts if p is not None))

    # Assemble series 4: minimal working path (prompt -> assistant answer; 1 agent, 1 handle read,
    # 4 logical model calls with ok replies, 0 clarification questions).
    minimal_durations: list[float] = []
    minimal_excluded = 0

    for sid in work_session_ids:
        events = work_events_by_session.get(sid, [])
        user_indices = [
            idx
            for idx, ev in enumerate(events)
            if ev["kind"] == "message"
            and ev["payload"].get("public_kind", "message") == "message"
            and ev["payload"].get("speaker") == "user"
        ]
        for pos, start_idx in enumerate(user_indices):
            end_idx = user_indices[pos + 1] if pos + 1 < len(user_indices) else len(events)
            segment = events[start_idx:end_idx]
            prompt_ev = segment[0]

            answer_idx: int | None = None
            for seg_i in range(1, len(segment)):
                ev = segment[seg_i]
                if (
                    ev["kind"] == "message"
                    and ev["payload"].get("public_kind", "message") == "message"
                    and ev["payload"].get("speaker") == "assistant"
                ):
                    answer_idx = seg_i
                    break

            anchor_ts = segment[answer_idx]["ts"] if answer_idx is not None else prompt_ev["ts"]
            if not (from_norm <= anchor_ts < to_norm):
                continue

            if answer_idx is None:
                minimal_excluded += 1
                continue

            turn_events = segment[: answer_idx + 1]
            answer_ev = segment[answer_idx]

            question_count = sum(
                1
                for ev in turn_events
                if ev["kind"] == "message" and ev["payload"].get("public_kind") == "question"
            )
            agent_runs = sum(1 for ev in turn_events if ev["kind"] == "agent.started")
            handle_reads = sum(
                1
                for ev in turn_events
                if ev["kind"] == "tool.finished"
                and isinstance(ev["payload"].get("name"), str)
                and "." in ev["payload"]["name"]
            )
            model_finished = [ev for ev in turn_events if ev["kind"] == "model.finished"]
            logical_ids = {
                str(ev["model_call_id"]) if ev["model_call_id"] is not None else str(ev["event_id"])
                for ev in model_finished
            }
            ok_replies = sum(1 for ev in model_finished if ev["payload"].get("status") == "ok")

            if (
                question_count == 0
                and agent_runs == 1
                and handle_reads == 1
                and len(logical_ids) == 4
                and ok_replies == 4
            ):
                delta = (_parse_utc(answer_ev["ts"]) - _parse_utc(prompt_ev["ts"])).total_seconds()
                if delta >= 0.0:
                    minimal_durations.append(delta)
                else:
                    minimal_excluded += 1
            else:
                minimal_excluded += 1

    return LatencyReport(
        env=env,
        series_id=series_id,
        from_utc=from_norm,
        to_utc=to_norm,
        sessions=_build_latency_series(
            name="sessions",
            observation_unit="closed_session",
            retry_handling="not_applicable",
            values_s=session_durations,
            excluded_count=session_excluded,
            budget_p95_s=None,
        ),
        model_physical_attempts=_build_latency_series(
            name="model_physical_attempts",
            observation_unit="physical_attempt",
            retry_handling="each_physical_attempt_separate",
            values_s=physical_durations,
            excluded_count=physical_excluded,
            budget_p95_s=None,
        ),
        model_logical_calls=_build_latency_series(
            name="model_logical_calls",
            observation_unit="logical_call",
            retry_handling="sum_attempts_per_model_call_id",
            values_s=logical_durations,
            excluded_count=logical_excluded,
            budget_p95_s=None,
        ),
        minimal_work_path=_build_latency_series(
            name="minimal_work_path",
            observation_unit="minimal_work_turn_prompt_to_answer",
            retry_handling="included_within_prompt_to_answer_wall_time",
            values_s=minimal_durations,
            excluded_count=minimal_excluded,
            budget_p95_s=float(minimal_path_budget_s),
        ),
    )


def compute_resource_stats(
    engine: Engine,
    *,
    env: str,
    from_utc: datetime | str,
    to_utc: datetime | str,
    series_id: str | None = None,
    gpu_hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
) -> ResourceReport:
    """Compute input token lengths by role and measured GPU hours/USD cost with coverage.

    Default ``gpu_hourly_rate_usd`` is ``0.50`` (RD-003), configurable per call.
    Sessions without measured GPU execution time strictly report ``gpu_hours=None`` and
    ``cost_usd=None`` — client ``elapsed_ns`` and Ollama engine durations are NEVER used.
    """
    from_norm, to_norm = _validate_window(env, from_utc, to_utc)
    if gpu_hourly_rate_usd is not None:
        if (
            isinstance(gpu_hourly_rate_usd, bool)
            or not isinstance(gpu_hourly_rate_usd, (int, float))
            or not math.isfinite(float(gpu_hourly_rate_usd))
            or float(gpu_hourly_rate_usd) < 0.0
        ):
            raise ValueError("gpu_hourly_rate_usd must be a non-negative finite number or None.")
        rate_usd: float | None = float(gpu_hourly_rate_usd)
    else:
        rate_usd = None

    params = {
        "env": env,
        "from_utc": from_norm,
        "to_utc": to_norm,
        "series_id": series_id,
    }

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT scope_kind, scope_id, event_id, kind, role, model_call_id, payload
                FROM ev
                WHERE env = :env
                  AND ts >= :from_utc
                  AND ts < :to_utc
                  AND (:series_id IS NULL OR series_id = :series_id)
                ORDER BY scope_kind ASC, scope_id ASC, seq ASC
                """
            ),
            params,
        ).mappings().all()

    # Role input lengths deduplicated per logical model_call_id.
    role_call_tokens: dict[str, dict[tuple[str, str, str], int | None]] = {
        role: {} for role in sorted(VALID_ROLES)
    }

    session_ids: set[str] = set()
    session_gpu_sec_values: dict[str, list[float]] = defaultdict(list)
    session_measured_attempts: dict[str, int] = defaultdict(int)
    session_total_attempts: dict[str, int] = defaultdict(int)
    session_has_session_level_gpu: dict[str, bool] = defaultdict(bool)

    for row in rows:
        scope_kind = str(row["scope_kind"])
        scope_id = str(row["scope_id"])
        kind = str(row["kind"])
        payload = json.loads(str(row["payload"]))

        if scope_kind == "session":
            session_ids.add(scope_id)

        if kind == "model.finished":
            role = row["role"]
            if isinstance(role, str) and role in VALID_ROLES:
                call_key = (
                    scope_kind,
                    scope_id,
                    str(row["model_call_id"]) if row["model_call_id"] is not None else str(row["event_id"]),
                )
                tok = _extract_input_tokens(payload)
                existing_tok = role_call_tokens[role].get(call_key)
                if existing_tok is None:
                    role_call_tokens[role][call_key] = tok

            if scope_kind == "session":
                session_total_attempts[scope_id] += 1
                gpu_s = _extract_measured_gpu_seconds(payload)
                if gpu_s is not None:
                    session_gpu_sec_values[scope_id].append(gpu_s)
                    session_measured_attempts[scope_id] += 1

        elif kind == "session.closed" and scope_kind == "session":
            gpu_s = _extract_measured_gpu_seconds(payload)
            if gpu_s is not None:
                session_gpu_sec_values[scope_id].append(gpu_s)
                session_has_session_level_gpu[scope_id] = True

    role_input_lengths: dict[str, RoleInputLengthStats] = {}
    for role in sorted(VALID_ROLES):
        call_map = role_call_tokens[role]
        vals = tuple(v for v in call_map.values() if v is not None)
        missing = sum(1 for v in call_map.values() if v is None)
        p50 = compute_percentile(vals, 0.50) if vals else None
        p95 = compute_percentile(vals, 0.95) if vals else None
        role_input_lengths[role] = RoleInputLengthStats(
            role=role,
            count=len(vals),
            missing_count=missing,
            min_tokens=min(vals) if vals else None,
            max_tokens=max(vals) if vals else None,
            avg_tokens=(sum(vals) / len(vals)) if vals else None,
            p50_tokens=p50,
            p95_tokens=p95,
            values=vals,
        )

    session_gpu_costs: dict[str, SessionGpuCost] = {}
    measured_sessions_count = 0
    measured_gpu_hours_acc = 0.0

    for sid in sorted(session_ids):
        gpu_vals = session_gpu_sec_values.get(sid, [])
        total_att = session_total_attempts.get(sid, 0)
        meas_att = session_measured_attempts.get(sid, 0)
        if gpu_vals:
            gpu_s = sum(gpu_vals)
            gpu_h = gpu_s / 3600.0
            cost = (gpu_h * rate_usd) if rate_usd is not None else None
            measured_sessions_count += 1
            measured_gpu_hours_acc += gpu_h
            complete_meas = session_has_session_level_gpu.get(sid, False) or (
                total_att > 0 and meas_att == total_att
            )
            session_gpu_costs[sid] = SessionGpuCost(
                session_id=sid,
                gpu_seconds=gpu_s,
                gpu_hours=gpu_h,
                cost_usd=cost,
                measured_model_attempts=meas_att,
                total_model_attempts=total_att,
                gpu_measurement_complete=complete_meas,
            )
        else:
            session_gpu_costs[sid] = SessionGpuCost(
                session_id=sid,
                gpu_seconds=None,
                gpu_hours=None,
                cost_usd=None,
                measured_model_attempts=0,
                total_model_attempts=total_att,
                gpu_measurement_complete=False,
            )

    total_sessions = len(session_ids)
    coverage_ratio = (measured_sessions_count / total_sessions) if total_sessions > 0 else None
    coverage_label = f"{measured_sessions_count}/{total_sessions}"

    measured_gpu_h: float | None = measured_gpu_hours_acc if measured_sessions_count > 0 else None
    measured_cost: float | None = (
        measured_gpu_hours_acc * rate_usd
        if (measured_sessions_count > 0 and rate_usd is not None)
        else None
    )

    all_covered = total_sessions > 0 and measured_sessions_count == total_sessions
    total_gpu_h: float | None = measured_gpu_h if all_covered else None
    total_cost: float | None = measured_cost if all_covered else None

    return ResourceReport(
        env=env,
        series_id=series_id,
        from_utc=from_norm,
        to_utc=to_norm,
        role_input_lengths=role_input_lengths,
        session_gpu_costs=session_gpu_costs,
        gpu_measured_sessions=measured_sessions_count,
        total_sessions=total_sessions,
        gpu_coverage_ratio=coverage_ratio,
        gpu_coverage_label=coverage_label,
        gpu_hourly_rate_usd=rate_usd,
        currency="USD",
        measured_gpu_hours=measured_gpu_h,
        measured_cost_usd=measured_cost,
        total_gpu_hours=total_gpu_h,
        total_cost_usd=total_cost,
    )


__all__ = [
    "COMPLETED_PCT_BUDGET",
    "COMPLETED_PCT_TARGET",
    "DISLIKES_WEEKLY_BUDGET",
    "MINIMAL_PATH_P95_BUDGET_S",
    "SLI_SERIES_SQL_QUERY",
    "VALID_PCT_BUDGET",
    "VALID_PCT_TARGET",
    "LatencyReport",
    "LatencySeriesStats",
    "ResourceReport",
    "RoleInputLengthStats",
    "SessionGpuCost",
    "SliReport",
    "compute_latency_stats",
    "compute_percentile",
    "compute_resource_stats",
    "compute_sli_report",
]

"""U13 & O-05: Operational SLI SQL, latency/steps/TTFT/tools/GPU statistics, and consistent snapshots."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, TypeGuard
from uuid import uuid4

from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection

from stackhand.app.config import DEFAULT_GPU_HOURLY_RATE_USD
from stackhand.app.db import normalize_utc_timestamp, utc_now_iso
from stackhand.app.journal import (
    VALID_CLOSE_REASONS,
    VALID_ENVS,
    VALID_MODEL_FINISHED_STATUSES,
    VALID_ROLES,
    StoredJournalEvent,
    canonical_json,
)
from stackhand.observability.contracts import (
    TOOL_CLASSES,
    TTFT_CANONICAL_CLOCK,
    TTFT_CANONICAL_MEASURER,
    normalize_role_name,
)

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


def is_non_neg_int(value: Any) -> TypeGuard[int]:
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


def extract_measured_gpu_seconds(payload: Mapping[str, Any]) -> float | None:
    """Extract strictly measured GPU execution duration in seconds.

    NEVER substitutes client ``elapsed_ns``, Ollama ``total_duration``/``load_duration``/
    ``prompt_eval_duration``/``eval_duration``, or ``util_weighted_gpu_time_ns``.
    Returns ``None`` if ``gpu_complete is False``.
    """
    if payload.get("gpu_complete") is False:
        return None
    if _is_non_neg_number(payload.get("active_gpu_time_ns")):
        return float(payload["active_gpu_time_ns"]) / 1e9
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


@contextmanager
def _use_read_connection(engine_or_conn: Engine | Connection) -> Iterator[Connection]:
    """Yield an active read-snapshot ``Connection``.

    - If the caller already passed a ``Connection``, reuse it directly without committing or closing.
    - If passed an ``Engine``, open a connection with a single short ``BEGIN`` read transaction
      so every query executed inside shares one consistent SQLite WAL snapshot (05.1).
    """
    if isinstance(engine_or_conn, Connection):
        yield engine_or_conn
        return
    with engine_or_conn.connect() as conn, conn.begin():
        yield conn


def _extract_input_tokens(payload: Mapping[str, Any]) -> int | None:
    """Read input token length for role sizing (KT-4 §9.6)."""
    for key in ("input_tokens", "input_length", "prompt_eval_count"):
        val = payload.get(key)
        if is_non_neg_int(val):
            return val
    return None


# ---------------------------------------------------------------------------
# Public Metric Calculators
# ---------------------------------------------------------------------------


def compute_sli_report(
    engine: Engine | Connection,
    *,
    env: str,
    from_utc: datetime | str,
    to_utc: datetime | str,
    series_id: str | None = None,
    close_reasons: Iterable[str] = VALID_CLOSE_REASONS,
) -> SliReport:
    """Compute operational SLIs via SQL over ``ev`` with strict UTC ``[from_utc, to_utc)`` bounds.

    Accepts either a SQLAlchemy ``Engine`` (runs all 3 queries inside one short SQLite read snapshot)
    or an already-open ``Connection`` (05.1).
    """
    from_norm, to_norm = _validate_window(env, from_utc, to_utc)
    reasons_json = json.dumps(sorted(set(close_reasons)), ensure_ascii=False)
    params = {
        "env": env,
        "from_utc": from_norm,
        "to_utc": to_norm,
        "series_id": series_id,
        "close_reasons": reasons_json,
    }

    with _use_read_connection(engine) as conn:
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
    engine: Engine | Connection,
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

    with _use_read_connection(engine) as conn:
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
    engine: Engine | Connection,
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

    with _use_read_connection(engine) as conn:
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
    session_attempt_gpu_sec: dict[str, list[float]] = defaultdict(list)
    session_closed_gpu_sec: dict[str, float] = {}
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
                gpu_s = extract_measured_gpu_seconds(payload)
                if gpu_s is not None:
                    session_attempt_gpu_sec[scope_id].append(gpu_s)
                    session_measured_attempts[scope_id] += 1

        elif kind == "session.closed" and scope_kind == "session":
            gpu_s = extract_measured_gpu_seconds(payload)
            if gpu_s is not None:
                session_closed_gpu_sec[scope_id] = gpu_s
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
        attempt_vals = session_attempt_gpu_sec.get(sid, [])
        total_att = session_total_attempts.get(sid, 0)
        meas_att = session_measured_attempts.get(sid, 0)
        # Single-source rule (05.6): never add session.closed totals on top of per-attempt measurements.
        resolved_gpu_s: float | None
        if attempt_vals:
            resolved_gpu_s = sum(attempt_vals)
        elif sid in session_closed_gpu_sec:
            resolved_gpu_s = session_closed_gpu_sec[sid]
        else:
            resolved_gpu_s = None

        if resolved_gpu_s is not None:
            gpu_h = resolved_gpu_s / 3600.0
            cost = (gpu_h * rate_usd) if rate_usd is not None else None
            measured_sessions_count += 1
            measured_gpu_hours_acc += gpu_h
            complete_meas = (
                (total_att > 0 and meas_att == total_att)
                or (not attempt_vals and session_has_session_level_gpu.get(sid, False))
            )
            session_gpu_costs[sid] = SessionGpuCost(
                session_id=sid,
                gpu_seconds=resolved_gpu_s,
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


# ---------------------------------------------------------------------------
# O-05: Shared Pure-Python Statistics Engine, Consistent Snapshots & Bundles
# ---------------------------------------------------------------------------

VALID_OPERATOR_PATHS: frozenset[str] = frozenset(
    {"all", "work", "add", "preflight", "delete", "replay"}
)
_CONTAMINATED_REQUEST_KINDS: frozenset[str] = frozenset(
    {"eval_node_isolate", "eval_system", "replay"}
)
_INTERRUPTION_CLOSE_REASONS: frozenset[str] = frozenset(
    {
        "model_limit",
        "tool_limit",
        "answer_limit",
        "question_limit",
        "stopped",
        "new_chat",
        "inspection_access_lost",
        "internal_error",
        "install_failed",
    }
)
_INTERRUPTION_OUTCOMES: frozenset[str] = frozenset(
    {
        "model_limit",
        "tool_limit",
        "answer_limit",
        "question_limit",
        "stopped",
        "new_chat",
        "interrupted",
        "cancelled",
        "internal_error",
    }
)
_TRANSPORT_ERROR_STATUSES: frozenset[str] = frozenset(
    {"network", "timeout", "http", "transport_error"}
)
_OPERATOR_REQUEST_SORT_KEYS: frozenset[str] = frozenset(
    {"observed_at_utc", "duration_ns", "steps", "wait_ns", "ttft_ms", "gpu_cost_usd"}
)
_INVALID_FLAG_SENTINEL = object()


@dataclass(frozen=True)
class OperatorGap:
    """Structured data-completeness or conflict gap surfaced by O-05 calculations."""

    code: str
    reason: str
    count: int = 1
    event_id: str | None = None
    trace_id: str | None = None
    model_call_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "reason": self.reason,
            "count": self.count,
            "event_id": self.event_id,
            "trace_id": self.trace_id,
            "model_call_id": self.model_call_id,
        }


@dataclass(frozen=True)
class OperatorRequestSummary:
    """Safe read-only per-task metadata row (zero prompts, chat text, SSH keys, or host logs)."""

    trace_id: str
    request_id: str
    session_id: str | None
    scope_kind: str
    scope_id: str
    request_kind: str
    path: str
    outcome: str | None
    close_reason: str | None
    observed_at_utc: str | None
    started_at_utc: str | None
    completed: bool
    steps: int
    logical_calls: int
    physical_sends: int
    retries: int
    unterminated_attempts: int
    tool_calls: int
    tool_errors: int
    tool_interrupted: int
    tool_rejected: int
    escalations: int
    duration_ns: int | None
    duration_ms: float | None
    duration_reason: str | None
    wait_ns: int | None
    wait_ms: float | None
    wait_reason: str | None
    ttft_p50_ms: float | None
    ttft_p95_ms: float | None
    ttft_measured_attempts: int
    ttft_denominator_attempts: int
    ttft_coverage: str
    gpu_seconds: float | None
    gpu_cost_usd: float | None
    gpu_complete: bool
    gpu_measured_attempts: int
    gpu_total_attempts: int
    gpu_measured_lower_bound_s: float | None
    minimal_path_eligible: bool
    minimal_e2e_ns: int | None
    minimal_e2e_reason: str | None
    is_contaminated: bool
    has_fixture_events: bool
    incomplete: bool
    tool_provenance: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "scope_kind": self.scope_kind,
            "scope_id": self.scope_id,
            "request_kind": self.request_kind,
            "path": self.path,
            "outcome": self.outcome,
            "close_reason": self.close_reason,
            "observed_at_utc": self.observed_at_utc,
            "started_at_utc": self.started_at_utc,
            "completed": self.completed,
            "steps": self.steps,
            "logical_calls": self.logical_calls,
            "physical_sends": self.physical_sends,
            "retries": self.retries,
            "unterminated_attempts": self.unterminated_attempts,
            "tool_calls": self.tool_calls,
            "tool_errors": self.tool_errors,
            "tool_interrupted": self.tool_interrupted,
            "tool_rejected": self.tool_rejected,
            "escalations": self.escalations,
            "duration_ns": self.duration_ns,
            "duration_ms": self.duration_ms,
            "duration_reason": self.duration_reason,
            "wait_ns": self.wait_ns,
            "wait_ms": self.wait_ms,
            "wait_reason": self.wait_reason,
            "ttft_p50_ms": self.ttft_p50_ms,
            "ttft_p95_ms": self.ttft_p95_ms,
            "ttft_measured_attempts": self.ttft_measured_attempts,
            "ttft_denominator_attempts": self.ttft_denominator_attempts,
            "ttft_coverage": self.ttft_coverage,
            "gpu_seconds": self.gpu_seconds,
            "gpu_cost_usd": self.gpu_cost_usd,
            "gpu_complete": self.gpu_complete,
            "gpu_measured_attempts": self.gpu_measured_attempts,
            "gpu_total_attempts": self.gpu_total_attempts,
            "gpu_measured_lower_bound_s": self.gpu_measured_lower_bound_s,
            "minimal_path_eligible": self.minimal_path_eligible,
            "minimal_e2e_ns": self.minimal_e2e_ns,
            "minimal_e2e_reason": self.minimal_e2e_reason,
            "is_contaminated": self.is_contaminated,
            "has_fixture_events": self.has_fixture_events,
            "incomplete": self.incomplete,
            "tool_provenance": [dict(tp) for tp in self.tool_provenance],
        }


@dataclass(frozen=True)
class OperatorOverviewReport:
    """Consistent-snapshot operator statistics report shared across SQLite, O-04 bundles, and HTTP API."""

    snapshot_id: str
    captured_at_utc: str
    env: str
    filters: dict[str, Any]
    slis: dict[str, Any]
    format_breakdown: dict[str, Any]
    attempts_and_ttft: dict[str, Any]
    tools: dict[str, Any]
    escalations_and_outcomes: dict[str, Any]
    steps: dict[str, Any]
    latencies: dict[str, Any]
    gpu_and_cost: dict[str, Any]
    sessions_summary: dict[str, Any]
    gaps: tuple[OperatorGap, ...]
    requests: tuple[OperatorRequestSummary, ...]
    unterminated_tasks: tuple[OperatorRequestSummary, ...]
    duplicate_events_collapsed: int = 0
    has_conflicts: bool = False
    phoenix_status: str = "disabled_client"

    def to_dict(self, *, include_requests: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "snapshot_id": self.snapshot_id,
            "captured_at_utc": self.captured_at_utc,
            "env": self.env,
            "filters": dict(self.filters),
            "slis": dict(self.slis),
            "format_breakdown": dict(self.format_breakdown),
            "attempts_and_ttft": dict(self.attempts_and_ttft),
            "tools": dict(self.tools),
            "escalations_and_outcomes": dict(self.escalations_and_outcomes),
            "steps": dict(self.steps),
            "latencies": dict(self.latencies),
            "gpu_and_cost": dict(self.gpu_and_cost),
            "sessions_summary": dict(self.sessions_summary),
            "gaps": [g.to_dict() for g in self.gaps],
            "phoenix_status": self.phoenix_status,
        }
        if include_requests:
            out["requests"] = [r.to_dict() for r in self.requests]
            out["unterminated_tasks"] = [r.to_dict() for r in self.unterminated_tasks]
        return out

    def to_comparable_dict(self) -> dict[str, Any]:
        """Deterministic representation omitting volatile ``snapshot_id`` / ``captured_at_utc`` for parity checks."""
        data = self.to_dict(include_requests=True)
        data.pop("snapshot_id", None)
        data.pop("captured_at_utc", None)
        return data


def classify_tool_name(name: str | None, explicit_class: Any = None) -> str:
    """Classify tool/action name into the 5 canonical O-03 tool classes."""
    if isinstance(explicit_class, str) and explicit_class in TOOL_CLASSES:
        return explicit_class
    if not isinstance(name, str) or not name.strip():
        return "role_action"
    clean = name.strip()
    if clean == "delegate":
        return "delegate"
    if clean.startswith("insp."):
        return "handle_insp"
    if "." in clean:
        try:
            from stackhand.handles.catalog import get_handle

            spec = get_handle(clean)
            if spec.kind == "A":
                return "handle_a"
            if spec.kind == "B":
                return "handle_b"
            return "handle_insp"
        except Exception:  # noqa: BLE001 — unknown handle defaults safely by prefix
            return "handle_b"
    return "role_action"


def coerce_binary_flag(val: Any) -> bool | None | object:
    if val is None:
        return None
    if type(val) is bool:
        return val
    if type(val) is int and val in (0, 1):
        return bool(val)
    return _INVALID_FLAG_SENTINEL


def extract_ttft_ns(payload: Mapping[str, Any]) -> tuple[int | None, str | None]:
    """Extract strictly verified O-02 server TTFT in nanoseconds; NEVER substitute full latency."""
    raw_reason = payload.get("ttft_missing_reason")
    if isinstance(raw_reason, str) and raw_reason.strip():
        return None, raw_reason.strip()

    raw_ttft = payload.get("ttft_ns")
    if is_non_neg_int(raw_ttft):
        return int(raw_ttft), None
    if raw_ttft is not None:
        return None, "invalid_timestamp_format"

    start_ns = payload.get("ttft_start_monotonic_ns")
    first_ns = payload.get("ttft_first_token_monotonic_ns")
    clock = payload.get("ttft_clock")
    measurer = payload.get("ttft_measurer")
    if start_ns is not None or first_ns is not None:
        if start_ns is None:
            return None, "start_mark_missing"
        if first_ns is None:
            return None, "first_token_mark_missing"
        if not (is_non_neg_int(start_ns) and is_non_neg_int(first_ns)):
            return None, "invalid_timestamp_format"
        if clock is None:
            return None, "clock_missing"
        if clock != TTFT_CANONICAL_CLOCK:
            return None, "clock_incompatible"
        if measurer is None:
            return None, "measurer_missing"
        if measurer != TTFT_CANONICAL_MEASURER:
            return None, "measurer_unrecognized"
        if first_ns < start_ns:
            return None, "non_monotonic_order"
        return int(first_ns) - int(start_ns), None

    if payload.get("status") != "ok":
        return None, "transport_error_no_response"
    return None, "both_marks_missing"


def extract_usage_counts(payload: Mapping[str, Any]) -> tuple[int | None, int | None]:
    """Extract actual Ollama usage counters (``prompt_eval_count``, ``eval_count``) without fabricating 0."""
    prompt_cnt = payload.get("prompt_eval_count")
    eval_cnt = payload.get("eval_count")
    p_val = int(prompt_cnt) if is_non_neg_int(prompt_cnt) else None
    e_val = int(eval_cnt) if is_non_neg_int(eval_cnt) else None
    return p_val, e_val


def normalize_raw_event(
    raw: Mapping[str, Any] | StoredJournalEvent,
    *,
    default_schema_version: int = 2,
    default_env: str | None = None,
) -> dict[str, Any]:
    if isinstance(raw, StoredJournalEvent):
        payload = dict(raw.payload)
        return {
            "event_id": raw.event_id,
            "schema_version": int(raw.schema_version),
            "env": raw.env,
            "series_id": raw.series_id or (
                str(payload["series_id"]) if isinstance(payload.get("series_id"), str) else None
            ),
            "scope_kind": raw.scope_kind,
            "scope_id": raw.scope_id,
            "seq": int(raw.seq),
            "ts": raw.ts,
            "observed_at_utc": raw.observed_at_utc,
            "clock_source": raw.clock_source,
            "kind": raw.kind,
            "session_id": raw.session_id,
            "operation_id": raw.operation_id,
            "server_id": raw.server_id,
            "role": raw.role,
            "turn_id": raw.turn_id,
            "run_id": raw.run_id,
            "call_id": raw.call_id,
            "parent_call_id": raw.parent_call_id,
            "model_call_id": raw.model_call_id,
            "attempt_no": raw.attempt_no,
            "message_id": raw.message_id,
            "request_id": raw.request_id,
            "trace_id": raw.trace_id,
            "span_id": raw.span_id,
            "parent_span_id": raw.parent_span_id,
            "trace_mode": raw.trace_mode,
            "is_fixture": bool(raw.is_fixture),
            "fixture_ref": raw.fixture_ref,
            "sli_excluded": bool(raw.sli_excluded),
            "duration_ns": raw.duration_ns,
            "duration_reason": raw.duration_reason,
            "payload": payload,
        }

    raw_payload = raw.get("payload")
    if isinstance(raw_payload, str):
        try:
            parsed_p = json.loads(raw_payload)
            payload = parsed_p if isinstance(parsed_p, dict) else {}
        except ValueError:
            payload = {}
    elif isinstance(raw_payload, Mapping):
        payload = dict(raw_payload)
    else:
        payload = {}

    raw_sv = raw.get("schema_version")
    sv = int(raw_sv) if isinstance(raw_sv, int) and not isinstance(raw_sv, bool) else int(default_schema_version)

    raw_env = raw.get("env")
    env_val = str(raw_env) if isinstance(raw_env, str) and raw_env else (default_env or "eval")

    raw_series = raw.get("series_id")
    if raw_series is None and isinstance(payload.get("series_id"), str):
        raw_series = payload["series_id"]

    raw_seq = raw.get("seq")
    seq_val = int(raw_seq) if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) else 0

    raw_att = raw.get("attempt_no")
    if raw_att is None and is_non_neg_int(payload.get("attempt_no")):
        raw_att = payload["attempt_no"]
    att_val = int(raw_att) if isinstance(raw_att, int) and not isinstance(raw_att, bool) else None

    raw_dur = raw.get("duration_ns")
    dur_val = int(raw_dur) if is_non_neg_int(raw_dur) else None

    raw_scope_kind = str(raw.get("scope_kind") or "session")
    raw_scope_id = str(raw.get("scope_id") or "")
    raw_session_id = raw.get("session_id")
    if raw_session_id is None and raw_scope_kind == "session" and raw_scope_id:
        raw_session_id = raw_scope_id

    return {
        "event_id": str(raw.get("event_id") or ""),
        "schema_version": sv,
        "env": env_val,
        "series_id": str(raw_series) if raw_series is not None else None,
        "scope_kind": raw_scope_kind,
        "scope_id": raw_scope_id,
        "seq": seq_val,
        "ts": str(raw["ts"]) if raw.get("ts") is not None else None,
        "observed_at_utc": str(raw["observed_at_utc"]) if raw.get("observed_at_utc") is not None else None,
        "clock_source": str(raw["clock_source"]) if raw.get("clock_source") is not None else None,
        "kind": str(raw.get("kind") or ""),
        "session_id": str(raw_session_id) if raw_session_id is not None else None,
        "operation_id": str(raw["operation_id"]) if raw.get("operation_id") is not None else None,
        "server_id": str(raw["server_id"]) if raw.get("server_id") is not None else None,
        "role": str(raw["role"]) if raw.get("role") is not None else (
            str(payload["role"]) if isinstance(payload.get("role"), str) else None
        ),
        "turn_id": str(raw["turn_id"]) if raw.get("turn_id") is not None else (
            str(payload["turn_id"]) if isinstance(payload.get("turn_id"), str) else None
        ),
        "run_id": str(raw["run_id"]) if raw.get("run_id") is not None else (
            str(payload["run_id"]) if isinstance(payload.get("run_id"), str) else None
        ),
        "call_id": str(raw["call_id"]) if raw.get("call_id") is not None else (
            str(payload["call_id"]) if isinstance(payload.get("call_id"), str) else None
        ),
        "parent_call_id": str(raw["parent_call_id"]) if raw.get("parent_call_id") is not None else (
            str(payload["parent_call_id"]) if isinstance(payload.get("parent_call_id"), str) else None
        ),
        "model_call_id": str(raw["model_call_id"]) if raw.get("model_call_id") is not None else (
            str(payload["model_call_id"]) if isinstance(payload.get("model_call_id"), str) else None
        ),
        "attempt_no": att_val,
        "message_id": str(raw["message_id"]) if raw.get("message_id") is not None else (
            str(payload["message_id"]) if isinstance(payload.get("message_id"), str) else None
        ),
        "request_id": str(raw["request_id"]) if raw.get("request_id") is not None else (
            str(payload["request_id"]) if isinstance(payload.get("request_id"), str) else None
        ),
        "trace_id": str(raw["trace_id"]) if raw.get("trace_id") is not None else (
            str(payload["trace_id"]) if isinstance(payload.get("trace_id"), str) else None
        ),
        "span_id": str(raw["span_id"]) if raw.get("span_id") is not None else None,
        "parent_span_id": str(raw["parent_span_id"]) if raw.get("parent_span_id") is not None else None,
        "trace_mode": str(raw["trace_mode"]) if raw.get("trace_mode") is not None else None,
        "is_fixture": bool(raw.get("is_fixture", False)),
        "fixture_ref": str(raw["fixture_ref"]) if raw.get("fixture_ref") is not None else None,
        "sli_excluded": bool(raw.get("sli_excluded", False)),
        "duration_ns": dur_val,
        "duration_reason": str(raw["duration_reason"]) if raw.get("duration_reason") is not None else None,
        "payload": payload,
    }


def _event_dedup_signature(ev: Mapping[str, Any]) -> str:
    sig_obj = {
        "env": ev["env"],
        "schema_version": ev["schema_version"],
        "series_id": ev["series_id"],
        "scope_kind": ev["scope_kind"],
        "scope_id": ev["scope_id"],
        "kind": ev["kind"],
        "ts": ev["ts"],
        "observed_at_utc": ev["observed_at_utc"],
        "clock_source": ev["clock_source"],
        "role": ev["role"],
        "turn_id": ev["turn_id"],
        "run_id": ev["run_id"],
        "call_id": ev["call_id"],
        "parent_call_id": ev["parent_call_id"],
        "model_call_id": ev["model_call_id"],
        "attempt_no": ev["attempt_no"],
        "message_id": ev["message_id"],
        "request_id": ev["request_id"],
        "trace_id": ev["trace_id"],
        "is_fixture": ev["is_fixture"],
        "sli_excluded": ev["sli_excluded"],
        "duration_ns": ev["duration_ns"],
        "duration_reason": ev["duration_reason"],
        "payload": ev["payload"],
    }
    return canonical_json(sig_obj)


def resolve_event_utc(ev: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Resolve effective real UTC timestamp for windowing (05.1 / O-05-T09).

    - Uses ``observed_at_utc`` when present (invariant to shifting scenario ``ts``!).
    - For legacy ``schema_version == 1`` with ``observed_at_utc is None``:
      uses ``ts`` ONLY when ``clock_source in ("wall_utc", "explicit_utc", None)``.
    - Excludes events with ``observed_at_utc is None`` and ``clock_source in ("scenario_clock", "legacy_unknown")``
      (or v2 rows missing ``observed_at_utc``) and reports explicit ``unconfirmed_utc_timestamp``.
    """
    obs = ev.get("observed_at_utc")
    if isinstance(obs, str) and obs.strip():
        try:
            return normalize_utc_timestamp(obs), None
        except ValueError:
            return None, "unconfirmed_utc_timestamp"

    cs = ev.get("clock_source")
    sv = int(ev.get("schema_version", 2))
    if cs in ("scenario_clock", "legacy_unknown"):
        return None, "unconfirmed_utc_timestamp"
    if sv == 1 and cs in ("wall_utc", "explicit_utc", None):
        raw_ts = ev.get("ts")
        if isinstance(raw_ts, str) and raw_ts.strip():
            try:
                return normalize_utc_timestamp(raw_ts), None
            except ValueError:
                return None, "unconfirmed_utc_timestamp"
    return None, "unconfirmed_utc_timestamp"


def _in_utc_window(ts_utc: str | None, from_norm: str | None, to_norm: str | None) -> bool:
    if ts_utc is None:
        return False
    if from_norm is not None and ts_utc < from_norm:
        return False
    return not (to_norm is not None and ts_utc >= to_norm)


def _extract_build_hashes_from_event(ev: Mapping[str, Any]) -> set[str]:
    found: set[str] = set()
    p = ev.get("payload")
    if isinstance(p, Mapping):
        for k in ("model_hash", "build_hash", "runtime_tag_digest", "model_digest"):
            v = p.get(k)
            if isinstance(v, str) and v.strip():
                found.add(v.strip())
    return found


def infer_task_path(
    *,
    request_kind: str | None,
    scope_kind: str,
    session_mode: str | None,
    events: Sequence[Mapping[str, Any]],
) -> str:
    if request_kind == "work_prompt":
        return "work"
    if request_kind == "add_session":
        return "add"
    if request_kind == "preflight":
        return "preflight"
    if request_kind == "delete":
        return "delete"
    if request_kind == "replay":
        return "replay"
    if session_mode in ("work", "add"):
        return session_mode
    if scope_kind == "operation":
        if any(e["kind"] == "server.deleted" for e in events):
            return "delete"
        if any(
            e["kind"] == "add.step" and e["payload"].get("step") == "preflight"
            for e in events
        ):
            return "preflight"
    if any(
        e["kind"] == "add.step" and e["payload"].get("step") not in ("minimal_e2e_measurement", "preflight")
        for e in events
    ):
        return "add"
    if any(e.get("role") in ("inspector", "curator") for e in events):
        return "add"
    return "work"


def _reconstruct_request_records(
    *,
    explicit_records: Sequence[Mapping[str, Any]],
    events: Sequence[Mapping[str, Any]],
    env: str,
    clocks_timing: Mapping[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for raw in explicit_records:
        r_env = str(raw.get("env") or env)
        if r_env != env:
            continue
        rid = raw.get("request_id")
        if not isinstance(rid, str) or not rid.strip():
            continue
        records[rid] = {
            "request_id": rid,
            "env": r_env,
            "scope_kind": str(raw.get("scope_kind") or "session"),
            "scope_id": str(raw.get("scope_id") or ""),
            "session_id": str(raw["session_id"]) if raw.get("session_id") is not None else None,
            "operation_id": str(raw["operation_id"]) if raw.get("operation_id") is not None else None,
            "request_kind": str(raw.get("request_kind") or "work_prompt"),
            "trace_id": str(raw["trace_id"]) if raw.get("trace_id") is not None else None,
            "root_span_id": str(raw["root_span_id"]) if raw.get("root_span_id") is not None else None,
            "trace_mode": str(raw["trace_mode"]) if raw.get("trace_mode") is not None else None,
            "process_instance_id": str(raw["process_instance_id"]) if raw.get("process_instance_id") is not None else None,
            "started_at_utc": str(raw["started_at_utc"]) if raw.get("started_at_utc") is not None else None,
            "started_mono_ns": raw.get("started_mono_ns") if is_non_neg_int(raw.get("started_mono_ns")) else None,
            "ended_at_utc": str(raw["ended_at_utc"]) if raw.get("ended_at_utc") is not None else None,
            "ended_mono_ns": raw.get("ended_mono_ns") if is_non_neg_int(raw.get("ended_mono_ns")) else None,
            "outcome": str(raw["outcome"]) if raw.get("outcome") is not None else None,
            "close_reason": str(raw["close_reason"]) if raw.get("close_reason") is not None else None,
            "response_message_id": str(raw["response_message_id"]) if raw.get("response_message_id") is not None else None,
            "duration_ns": int(raw["duration_ns"]) if is_non_neg_int(raw.get("duration_ns")) else None,
            "duration_reason": str(raw["duration_reason"]) if raw.get("duration_reason") is not None else None,
            "wait_ns": int(raw["wait_ns"]) if is_non_neg_int(raw.get("wait_ns")) else None,
            "wait_reason": str(raw["wait_reason"]) if raw.get("wait_reason") is not None else None,
            "minimal_e2e_ns": int(raw["minimal_e2e_ns"]) if is_non_neg_int(raw.get("minimal_e2e_ns")) else None,
            "minimal_e2e_reason": str(raw["minimal_e2e_reason"]) if raw.get("minimal_e2e_reason") is not None else None,
            "minimal_e2e_method": str(raw["minimal_e2e_method"]) if raw.get("minimal_e2e_method") is not None else None,
            "sli_excluded": bool(raw.get("sli_excluded", False)),
        }

    # Reconstruct missing request_records (or enrich minimal_e2e_ns) from journal events (O-04 bundles).
    for ev in events:
        kind = ev["kind"]
        p = ev["payload"]
        if kind == "request.started":
            rid = ev.get("request_id") or p.get("request_id")
            if not isinstance(rid, str) or not rid.strip():
                continue
            eff_utc, _ = resolve_event_utc(ev)
            rec = records.setdefault(
                rid,
                {
                    "request_id": rid,
                    "env": ev["env"],
                    "scope_kind": ev["scope_kind"],
                    "scope_id": ev["scope_id"],
                    "session_id": ev["session_id"],
                    "operation_id": ev["operation_id"],
                    "request_kind": str(p.get("request_kind") or "work_prompt"),
                    "trace_id": ev["trace_id"],
                    "root_span_id": ev["span_id"],
                    "trace_mode": ev["trace_mode"] or p.get("trace_mode"),
                    "process_instance_id": p.get("process_instance_id"),
                    "started_at_utc": eff_utc,
                    "started_mono_ns": p.get("started_mono_ns") if is_non_neg_int(p.get("started_mono_ns")) else None,
                    "ended_at_utc": None,
                    "ended_mono_ns": None,
                    "outcome": None,
                    "close_reason": None,
                    "response_message_id": None,
                    "duration_ns": None,
                    "duration_reason": "unterminated",
                    "wait_ns": 0,
                    "wait_reason": None,
                    "minimal_e2e_ns": None,
                    "minimal_e2e_reason": "not_measured",
                    "minimal_e2e_method": None,
                    "sli_excluded": bool(ev["sli_excluded"] or p.get("sli_excluded", False)),
                },
            )
            if rec["started_at_utc"] is None and eff_utc is not None:
                rec["started_at_utc"] = eff_utc
            if bool(ev["sli_excluded"] or p.get("sli_excluded", False)):
                rec["sli_excluded"] = True

        elif kind == "request.finished":
            rid = ev.get("request_id") or p.get("request_id")
            if not isinstance(rid, str) or not rid.strip():
                continue
            eff_utc, _ = resolve_event_utc(ev)
            rec = records.setdefault(
                rid,
                {
                    "request_id": rid,
                    "env": ev["env"],
                    "scope_kind": ev["scope_kind"],
                    "scope_id": ev["scope_id"],
                    "session_id": ev["session_id"],
                    "operation_id": ev["operation_id"],
                    "request_kind": "work_prompt",
                    "trace_id": ev["trace_id"],
                    "root_span_id": ev["span_id"],
                    "trace_mode": ev["trace_mode"],
                    "process_instance_id": None,
                    "started_at_utc": None,
                    "started_mono_ns": None,
                    "ended_at_utc": eff_utc,
                    "ended_mono_ns": None,
                    "outcome": None,
                    "close_reason": None,
                    "response_message_id": None,
                    "duration_ns": None,
                    "duration_reason": None,
                    "wait_ns": None,
                    "wait_reason": None,
                    "minimal_e2e_ns": None,
                    "minimal_e2e_reason": "not_measured",
                    "minimal_e2e_method": None,
                    "sli_excluded": bool(ev["sli_excluded"]),
                },
            )
            if rec["outcome"] is None and isinstance(p.get("outcome"), str):
                rec["outcome"] = p["outcome"]
            if rec["close_reason"] is None and isinstance(p.get("close_reason"), str):
                rec["close_reason"] = p["close_reason"]
            if rec["ended_at_utc"] is None and eff_utc is not None:
                rec["ended_at_utc"] = eff_utc
            if rec["duration_ns"] is None:
                raw_d = ev.get("duration_ns") if ev.get("duration_ns") is not None else p.get("duration_ns")
                if is_non_neg_int(raw_d):
                    rec["duration_ns"] = int(raw_d)
                    rec["duration_reason"] = None
            if rec["duration_ns"] is None and rec["duration_reason"] in (None, "unterminated"):
                dr = p.get("duration_reason") or ev.get("duration_reason")
                if isinstance(dr, str):
                    rec["duration_reason"] = dr
            if "wait_ns" in p:
                raw_w = p.get("wait_ns")
                if is_non_neg_int(raw_w):
                    rec["wait_ns"] = int(raw_w)
                    rec["wait_reason"] = None
                elif raw_w is None:
                    rec["wait_ns"] = None
                    if isinstance(p.get("wait_reason"), str):
                        rec["wait_reason"] = p["wait_reason"]
            if rec["minimal_e2e_ns"] is None and is_non_neg_int(p.get("minimal_e2e_ns")):
                rec["minimal_e2e_ns"] = int(p["minimal_e2e_ns"])
                rec["minimal_e2e_reason"] = None
                if isinstance(p.get("minimal_e2e_method"), str):
                    rec["minimal_e2e_method"] = p["minimal_e2e_method"]
            if bool(ev["sli_excluded"]):
                rec["sli_excluded"] = True

        elif kind == "add.step" and p.get("step") == "minimal_e2e_measurement":
            rid = p.get("request_id") or ev.get("request_id")
            if isinstance(rid, str) and rid in records:
                rec = records[rid]
                if is_non_neg_int(p.get("minimal_e2e_ns")):
                    rec["minimal_e2e_ns"] = int(p["minimal_e2e_ns"])
                    rec["minimal_e2e_reason"] = None
                elif rec["minimal_e2e_ns"] is None and isinstance(p.get("minimal_e2e_reason"), str):
                    rec["minimal_e2e_reason"] = p["minimal_e2e_reason"]
                if isinstance(p.get("minimal_e2e_method"), str):
                    rec["minimal_e2e_method"] = p["minimal_e2e_method"]

    # Optional O-04 clocks.json original_timing fallback when exactly one request record lacks timing.
    if isinstance(clocks_timing, Mapping) and len(records) == 1:
        only_rec = next(iter(records.values()))
        if only_rec["duration_ns"] is None and is_non_neg_int(clocks_timing.get("duration_ns")):
            only_rec["duration_ns"] = int(clocks_timing["duration_ns"])
            only_rec["duration_reason"] = None
        if only_rec["wait_ns"] is None and is_non_neg_int(clocks_timing.get("wait_ns")):
            only_rec["wait_ns"] = int(clocks_timing["wait_ns"])
            only_rec["wait_reason"] = None
        if only_rec["minimal_e2e_ns"] is None and is_non_neg_int(clocks_timing.get("minimal_e2e_ns")):
            only_rec["minimal_e2e_ns"] = int(clocks_timing["minimal_e2e_ns"])
            only_rec["minimal_e2e_reason"] = None
        if only_rec["ended_at_utc"] is None and isinstance(clocks_timing.get("observed_at_utc"), str):
            try:
                only_rec["ended_at_utc"] = normalize_utc_timestamp(clocks_timing["observed_at_utc"])
            except ValueError:
                pass

    return records


def _compute_wait_from_wait_rows(wait_rows: Sequence[Mapping[str, Any]]) -> tuple[int | None, str | None]:
    if not wait_rows:
        return 0, None
    intervals: list[tuple[int, int]] = []
    procs: set[str] = set()
    for row in wait_rows:
        proc = row.get("process_instance_id")
        if isinstance(proc, str) and proc:
            procs.add(proc)
        s = row.get("presented_mono_ns")
        e = row.get("resolved_mono_ns")
        if not (is_non_neg_int(s) and is_non_neg_int(e)) or int(e) < int(s):
            return None, "wait_boundary_lost"
        intervals.append((int(s), int(e)))
    if len(procs) > 1:
        return None, "process_changed"
    intervals.sort()
    total = 0
    cur_s, cur_e = intervals[0]
    for s, e in intervals[1:]:
        if s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            total += cur_e - cur_s
            cur_s, cur_e = s, e
    total += cur_e - cur_s
    return total, None


def compute_operator_overview_from_events(
    events: Sequence[Mapping[str, Any] | StoredJournalEvent],
    *,
    dispatch_validations: Sequence[Mapping[str, Any]] = (),
    request_records: Sequence[Mapping[str, Any]] = (),
    request_waits: Sequence[Mapping[str, Any]] = (),
    env: str = "client",
    from_utc: datetime | str | None = None,
    to_utc: datetime | str | None = None,
    series_id: str | None = None,
    build_hash: str | None = None,
    path: str | None = None,
    include_eval_mixed: bool = False,
    gpu_hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    close_reasons: Iterable[str] = VALID_CLOSE_REASONS,
    snapshot_id: str | None = None,
    captured_at_utc: str | None = None,
    default_schema_version: int = 2,
    clocks_timing: Mapping[str, Any] | None = None,
    manifest_build_hashes: Sequence[str] = (),
) -> OperatorOverviewReport:
    """Pure shared O-05 statistics engine over normalized events, validations, and request records.

    Runs identically over SQLite snapshots and exported O-04 / U14 bundles so both produce
    bit-for-bit matching statistics (O-05-T08, O-05-T12).
    """
    if env not in VALID_ENVS:
        raise ValueError(f"Unsupported env {env!r}; expected one of {sorted(VALID_ENVS)}.")
    norm_path = "all" if path is None or not str(path).strip() else str(path).strip().lower()
    if norm_path not in VALID_OPERATOR_PATHS:
        raise ValueError(f"Unsupported path {path!r}; expected one of {sorted(VALID_OPERATOR_PATHS)}.")

    from_norm = normalize_utc_timestamp(from_utc) if from_utc is not None else None
    to_norm = normalize_utc_timestamp(to_utc) if to_utc is not None else None
    if from_norm is not None and to_norm is not None and from_norm >= to_norm:
        raise ValueError(f"from_utc ({from_norm}) must be strictly earlier than to_utc ({to_norm}).")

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

    clean_series = series_id.strip() if isinstance(series_id, str) and series_id.strip() else None
    clean_build = build_hash.strip() if isinstance(build_hash, str) and build_hash.strip() else None
    valid_close_set = frozenset(close_reasons)

    eff_snapshot_id = snapshot_id or f"snap-{uuid4().hex[:16]}"
    eff_captured_at = captured_at_utc or utc_now_iso()

    gaps: list[OperatorGap] = []
    has_conflicts = False

    def _add_gap(
        code: str,
        reason: str,
        *,
        count: int = 1,
        event_id: str | None = None,
        trace_id: str | None = None,
        model_call_id: str | None = None,
    ) -> None:
        gaps.append(
            OperatorGap(
                code=code,
                reason=reason,
                count=count,
                event_id=event_id,
                trace_id=trace_id,
                model_call_id=model_call_id,
            )
        )

    # ------------------------------------------------------------------
    # 1. Normalize & Deduplicate Events by event_id (with Conflict Check)
    # ------------------------------------------------------------------
    seen_event_sigs: dict[str, str] = {}
    dedup_events: list[dict[str, Any]] = []
    duplicate_events_collapsed = 0

    for raw_ev in events:
        norm_ev = normalize_raw_event(
            raw_ev,
            default_schema_version=default_schema_version,
            default_env=env,
        )
        if norm_ev["env"] != env:
            continue
        eid = norm_ev["event_id"]
        sig = _event_dedup_signature(norm_ev)
        if eid:
            prev_sig = seen_event_sigs.get(eid)
            if prev_sig is not None:
                if prev_sig == sig:
                    duplicate_events_collapsed += 1
                    continue
                has_conflicts = True
                _add_gap(
                    "conflicting_event_id",
                    f"Duplicate event_id {eid} appeared with conflicting content.",
                    event_id=eid,
                )
                continue
            seen_event_sigs[eid] = sig
        dedup_events.append(norm_ev)

    dedup_events.sort(
        key=lambda e: (
            e["scope_kind"],
            e["scope_id"],
            e["seq"],
            e["observed_at_utc"] or e["ts"] or "",
            e["event_id"],
        )
    )

    # ------------------------------------------------------------------
    # 2. Index model_dispatch_validations with Conflict Detection (05.2)
    # ------------------------------------------------------------------
    mdv_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    mdv_conflicted_keys: set[tuple[str, str, str]] = set()
    for raw_mdv in dispatch_validations:
        sk = str(raw_mdv.get("scope_kind") or "session")
        sid = str(raw_mdv.get("scope_id") or "")
        mcid = str(raw_mdv.get("model_call_id") or "")
        if not sid or not mcid:
            continue
        mkey = (sk, sid, mcid)
        entry = {
            "scope_kind": sk,
            "scope_id": sid,
            "model_call_id": mcid,
            "format_valid": coerce_binary_flag(raw_mdv.get("format_valid")),
            "fmt_json": coerce_binary_flag(raw_mdv.get("fmt_json")),
            "fmt_schema": coerce_binary_flag(raw_mdv.get("fmt_schema")),
            "executed": coerce_binary_flag(raw_mdv.get("executed")),
            "linked_event_id": raw_mdv.get("linked_event_id"),
        }
        prev = mdv_by_key.get(mkey)
        if prev is not None:
            same = (
                prev["format_valid"] is entry["format_valid"]
                and prev["fmt_json"] is entry["fmt_json"]
                and prev["fmt_schema"] is entry["fmt_schema"]
                and prev["executed"] is entry["executed"]
            )
            if not same:
                mdv_conflicted_keys.add(mkey)
                has_conflicts = True
                _add_gap(
                    "conflicting_dispatch_validation",
                    f"Conflicting model_dispatch_validations entries for {mcid}.",
                    model_call_id=mcid,
                )
        else:
            mdv_by_key[mkey] = entry

    # ------------------------------------------------------------------
    # 3. Reconstruct request_records & Index request_waits
    # ------------------------------------------------------------------
    req_by_id = _reconstruct_request_records(
        explicit_records=request_records,
        events=dedup_events,
        env=env,
        clocks_timing=clocks_timing,
    )
    waits_by_req: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for raw_w in request_waits:
        rid = raw_w.get("request_id")
        if isinstance(rid, str) and rid.strip():
            waits_by_req[rid].append(dict(raw_w))

    # ------------------------------------------------------------------
    # 4. Group Events into Sessions & Tasks BEFORE Any Exclusion (05.1)
    # ------------------------------------------------------------------
    session_events: dict[str, list[dict[str, Any]]] = defaultdict(list)
    session_modes: dict[str, str] = {}
    session_series_ids: dict[str, set[str]] = defaultdict(set)
    session_build_hashes: dict[str, set[str]] = defaultdict(set)
    scope_has_explicit_tasks: set[tuple[str, str]] = set()

    for rr in req_by_id.values():
        scope_has_explicit_tasks.add((rr["scope_kind"], rr["scope_id"]))
    for ev in dedup_events:
        if ev["request_id"] is not None or ev["trace_id"] is not None:
            scope_has_explicit_tasks.add((ev["scope_kind"], ev["scope_id"]))
        if ev["scope_kind"] == "session":
            sid = ev["scope_id"]
            session_events[sid].append(ev)
            if ev["kind"] == "session.opened" and isinstance(ev["payload"].get("mode"), str):
                session_modes[sid] = str(ev["payload"]["mode"])
            if ev["series_id"] is not None:
                session_series_ids[sid].add(ev["series_id"])
            session_build_hashes[sid].update(_extract_build_hashes_from_event(ev))
            if manifest_build_hashes:
                session_build_hashes[sid].update(manifest_build_hashes)

    # Pre-segment pure legacy sessions (with no request_id/trace_id) by user prompt if multiple prompts exist.
    legacy_event_task_key: dict[str, str] = {}
    for sid, evs in session_events.items():
        if ("session", sid) in scope_has_explicit_tasks:
            continue
        user_msg_positions = [
            idx
            for idx, e in enumerate(evs)
            if e["kind"] == "message"
            and e["payload"].get("public_kind", "message") == "message"
            and e["payload"].get("speaker") == "user"
        ]
        if len(user_msg_positions) >= 2:
            for pos, start_idx in enumerate(user_msg_positions):
                end_idx = user_msg_positions[pos + 1] if pos + 1 < len(user_msg_positions) else len(evs)
                leg_key = f"legacy:session:{sid}:p{pos + 1}"
                for e in evs[start_idx:end_idx]:
                    legacy_event_task_key[e["event_id"]] = leg_key

    task_events: dict[str, list[dict[str, Any]]] = defaultdict(list)
    event_to_task: dict[str, str] = {}

    for rid in req_by_id:
        task_events.setdefault(rid, [])

    for ev in dedup_events:
        assigned_tkey: str | None = None
        if ev["request_id"] is not None:
            assigned_tkey = ev["request_id"]
        elif ev["trace_id"] is not None:
            # Map trace_id to matching request_id if one exists in req_by_id
            matched_rid = next(
                (rid for rid, req_rec in req_by_id.items() if req_rec.get("trace_id") == ev["trace_id"]),
                None,
            )
            assigned_tkey = matched_rid if matched_rid is not None else f"trace:{ev['trace_id']}"
        else:
            skey = (ev["scope_kind"], ev["scope_id"])
            if skey in scope_has_explicit_tasks:
                if ev["kind"] in ("session.opened", "session.closed", "feedback", "status"):
                    assigned_tkey = None  # Pure session lifecycle event; never fabricate an extra task!
                else:
                    # Attach stray event in scope to the sole task if unique, else synthetic scope task.
                    scope_rids = [
                        rid
                        for rid, req_rec in req_by_id.items()
                        if (req_rec["scope_kind"], req_rec["scope_id"]) == skey
                    ]
                    assigned_tkey = scope_rids[0] if len(scope_rids) == 1 else f"scope:{skey[0]}:{skey[1]}"
            else:
                assigned_tkey = legacy_event_task_key.get(ev["event_id"]) or f"legacy:{skey[0]}:{skey[1]}"

        if assigned_tkey is not None:
            task_events[assigned_tkey].append(ev)
            if ev["event_id"]:
                event_to_task[ev["event_id"]] = assigned_tkey

    # ------------------------------------------------------------------
    # 5. Pre-Filter Contamination & Replay Detection (05.1 / O-05-T09)
    # ------------------------------------------------------------------
    task_contaminated: dict[str, bool] = {}
    task_has_fixture: dict[str, bool] = {}
    task_is_replay: dict[str, bool] = {}
    session_contaminated: dict[str, bool] = defaultdict(bool)
    session_is_replay: dict[str, bool] = defaultdict(bool)

    for tkey, evs in task_events.items():
        task_rr: dict[str, Any] | None = req_by_id.get(tkey)
        contam = False
        has_fix = False
        is_rep = False
        if task_rr is not None:
            if task_rr.get("sli_excluded"):
                contam = True
            rk = task_rr.get("request_kind")
            if rk in _CONTAMINATED_REQUEST_KINDS:
                contam = True
            if rk == "replay":
                is_rep = True
        for ev in evs:
            if ev["is_fixture"] or ev["payload"].get("is_fixture") is True:
                contam = True
                has_fix = True
            if ev["sli_excluded"] or ev["payload"].get("sli_excluded") is True:
                contam = True
            rk_ev = ev["payload"].get("request_kind")
            if rk_ev in _CONTAMINATED_REQUEST_KINDS:
                contam = True
            if rk_ev == "replay":
                is_rep = True
        task_contaminated[tkey] = contam
        task_has_fixture[tkey] = has_fix
        task_is_replay[tkey] = is_rep

        # Propagate contamination to entire session!
        sess_id = (
            task_rr.get("session_id")
            if task_rr is not None
            else next((e["session_id"] for e in evs if e["session_id"]), None)
        )
        if sess_id:
            if contam:
                session_contaminated[sess_id] = True
            if is_rep:
                session_is_replay[sess_id] = True

    # Also scan session-level events (e.g., session.opened/session.closed with is_fixture=True)
    for sid, evs in session_events.items():
        for ev in evs:
            if ev["is_fixture"] or ev["sli_excluded"] or ev["payload"].get("is_fixture") is True:
                session_contaminated[sid] = True
            rk_ev = ev["payload"].get("request_kind")
            if rk_ev in _CONTAMINATED_REQUEST_KINDS:
                session_contaminated[sid] = True
            if rk_ev == "replay":
                session_is_replay[sid] = True

    excluded_contaminated_tasks = 0
    excluded_contaminated_sessions = 0
    excluded_replay_tasks = 0
    excluded_task_keys: set[str] = set()
    excluded_session_ids: set[str] = set()

    for tkey in task_events:
        if task_is_replay.get(tkey) and norm_path != "replay":
            excluded_task_keys.add(tkey)
            excluded_replay_tasks += 1
            if not include_eval_mixed:
                excluded_contaminated_tasks += 1
            continue
        if not include_eval_mixed and task_contaminated.get(tkey):
            excluded_task_keys.add(tkey)
            excluded_contaminated_tasks += 1

    for sid in session_events:
        if session_is_replay.get(sid) and norm_path != "replay":
            excluded_session_ids.add(sid)
            if not include_eval_mixed:
                excluded_contaminated_sessions += 1
            continue
        if not include_eval_mixed and session_contaminated.get(sid):
            excluded_session_ids.add(sid)
            excluded_contaminated_sessions += 1

    # Track unconfirmed UTC timestamps across non-excluded events matching series/build filters.
    unconfirmed_utc_event_ids: list[str] = []
    event_effective_utc: dict[str, str | None] = {}
    for ev in dedup_events:
        eff_utc, utc_gap = resolve_event_utc(ev)
        event_effective_utc[ev["event_id"]] = eff_utc
        if utc_gap is not None:
            tkey_ev = event_to_task.get(ev["event_id"])
            if tkey_ev in excluded_task_keys:
                continue
            if ev["scope_kind"] == "session" and ev["scope_id"] in excluded_session_ids:
                continue
            if clean_series is not None:
                ev_series = ev["series_id"] or (
                    next(iter(session_series_ids.get(ev["scope_id"], ())), None)
                    if ev["scope_kind"] == "session"
                    else None
                )
                if ev_series != clean_series:
                    continue
            unconfirmed_utc_event_ids.append(ev["event_id"])

    if unconfirmed_utc_event_ids:
        _add_gap(
            "unconfirmed_utc_timestamp",
            f"{len(unconfirmed_utc_event_ids)} event(s) lacked confirmed real UTC timestamp and were excluded from the time window.",
            count=len(unconfirmed_utc_event_ids),
            event_id=unconfirmed_utc_event_ids[0],
        )

    # ------------------------------------------------------------------
    # 6. Build Full Task Summaries & Select by Outcome Window [from, to)
    # ------------------------------------------------------------------
    completed_tasks: list[OperatorRequestSummary] = []
    unterminated_tasks: list[OperatorRequestSummary] = []
    selected_task_events: dict[str, list[dict[str, Any]]] = {}
    selected_task_path: dict[str, str] = {}
    selected_task_outcome: dict[str, str | None] = {}
    selected_task_close_reason: dict[str, str | None] = {}
    selected_task_completed: dict[str, bool] = {}

    for tkey in sorted(task_events.keys()):
        if tkey in excluded_task_keys:
            continue
        evs = task_events[tkey]
        opt_rr: dict[str, Any] | None = req_by_id.get(tkey)
        if not evs and opt_rr is None:
            continue

        scope_kind = opt_rr["scope_kind"] if opt_rr is not None else evs[0]["scope_kind"]
        scope_id = opt_rr["scope_id"] if opt_rr is not None else evs[0]["scope_id"]
        if scope_kind == "session" and scope_id in excluded_session_ids:
            continue
        sess_id = (
            opt_rr["session_id"]
            if opt_rr is not None
            else (scope_id if scope_kind == "session" else None)
        )
        if sess_id and sess_id in excluded_session_ids:
            continue

        # Series filter
        t_series: set[str] = {e["series_id"] for e in evs if e["series_id"] is not None}
        if sess_id:
            t_series.update(session_series_ids.get(sess_id, ()))
        if clean_series is not None and clean_series not in t_series:
            continue

        # Build hash filter
        t_builds: set[str] = set()
        for e in evs:
            t_builds.update(_extract_build_hashes_from_event(e))
        if sess_id:
            t_builds.update(session_build_hashes.get(sess_id, ()))
        if manifest_build_hashes:
            t_builds.update(manifest_build_hashes)
        if clean_build is not None and clean_build not in t_builds:
            continue

        # Path filter
        req_kind = opt_rr["request_kind"] if opt_rr is not None else None
        if req_kind is None:
            for e in evs:
                if e["kind"] == "request.started" and isinstance(e["payload"].get("request_kind"), str):
                    req_kind = str(e["payload"]["request_kind"])
                    break
        sess_mode = session_modes.get(sess_id) if sess_id else None
        t_path = infer_task_path(
            request_kind=req_kind,
            scope_kind=scope_kind,
            session_mode=sess_mode,
            events=evs,
        )
        if req_kind is None:
            req_kind = (
                "add_session"
                if t_path == "add"
                else ("preflight" if t_path == "preflight" else ("delete" if t_path == "delete" else "work_prompt"))
            )
        if norm_path != "all" and t_path != norm_path:
            continue

        # Determine completion, outcome, and timestamps
        completed = False
        outcome: str | None = None
        close_reason: str | None = None
        outcome_utc: str | None = None
        started_utc: str | None = None

        eff_utcs: list[str] = [
            u
            for e in evs
            if (u := event_effective_utc.get(e["event_id"])) is not None
        ]
        if eff_utcs:
            started_utc = min(eff_utcs)
        elif opt_rr is not None and opt_rr.get("started_at_utc"):
            try:
                started_utc = normalize_utc_timestamp(opt_rr["started_at_utc"])
            except ValueError:
                started_utc = None

        req_fin_ev = next((e for e in reversed(evs) if e["kind"] == "request.finished"), None)
        sess_close_ev = next((e for e in reversed(evs) if e["kind"] == "session.closed"), None)
        if sess_close_ev is None and sess_id:
            sess_close_ev = next(
                (e for e in reversed(session_events.get(sess_id, ())) if e["kind"] == "session.closed"),
                None,
            )

        if opt_rr is not None and opt_rr.get("outcome") is not None:
            completed = True
            outcome = str(opt_rr["outcome"])
            close_reason = opt_rr.get("close_reason")
            if req_fin_ev is not None:
                outcome_utc = event_effective_utc.get(req_fin_ev["event_id"])
            if outcome_utc is None and opt_rr.get("ended_at_utc"):
                try:
                    outcome_utc = normalize_utc_timestamp(opt_rr["ended_at_utc"])
                except ValueError:
                    outcome_utc = None
            if outcome_utc is None and eff_utcs:
                outcome_utc = max(eff_utcs)
        elif req_fin_ev is not None:
            completed = True
            raw_o = req_fin_ev["payload"].get("outcome")
            outcome = str(raw_o) if isinstance(raw_o, str) else None
            raw_cr = req_fin_ev["payload"].get("close_reason")
            close_reason = str(raw_cr) if isinstance(raw_cr, str) else None
            outcome_utc = event_effective_utc.get(req_fin_ev["event_id"])
        else:
            # Legacy task completion detection
            del_ev = next((e for e in reversed(evs) if e["kind"] == "server.deleted"), None)
            pf_ev = next(
                (
                    e
                    for e in reversed(evs)
                    if e["kind"] == "add.step" and e["payload"].get("step") == "preflight"
                ),
                None,
            )
            ans_ev = next(
                (
                    e
                    for e in reversed(evs)
                    if e["kind"] == "message"
                    and e["payload"].get("public_kind", "message") == "message"
                    and e["payload"].get("speaker") == "assistant"
                ),
                None,
            )
            rej_tool_ev = next(
                (
                    e
                    for e in reversed(evs)
                    if e["kind"] == "tool.finished" and e["payload"].get("name") == "reject"
                ),
                None,
            )
            if sess_close_ev is not None and sess_close_ev in evs:
                completed = True
                cr = sess_close_ev["payload"].get("reason")
                close_reason = str(cr) if isinstance(cr, str) else None
                outcome = "rejected" if rej_tool_ev is not None else close_reason
                outcome_utc = event_effective_utc.get(sess_close_ev["event_id"])
            elif del_ev is not None:
                completed = True
                outcome = str(del_ev["payload"].get("cleanup_outcome") or "deleted")
                outcome_utc = event_effective_utc.get(del_ev["event_id"])
            elif pf_ev is not None:
                completed = True
                outcome = str(pf_ev["payload"].get("outcome") or "passed")
                outcome_utc = event_effective_utc.get(pf_ev["event_id"])
            elif rej_tool_ev is not None:
                completed = True
                outcome = "rejected"
                outcome_utc = event_effective_utc.get(rej_tool_ev["event_id"])
            elif ans_ev is not None:
                completed = True
                outcome = "answered"
                outcome_utc = event_effective_utc.get(ans_ev["event_id"])

        # Apply UTC window filter (completed tasks by outcome_utc; unterminated by started_utc / latest UTC).
        if from_norm is not None or to_norm is not None:
            if completed:
                if not _in_utc_window(outcome_utc, from_norm, to_norm):
                    continue
            else:
                anchor = max(eff_utcs) if eff_utcs else started_utc
                if not _in_utc_window(anchor, from_norm, to_norm):
                    continue
        else:
            # Even with open window, skip tasks whose ONLY timestamps are unconfirmed UTC.
            if completed and outcome_utc is None and not eff_utcs:
                continue
            if not completed and started_utc is None and not eff_utcs:
                continue

        # Task passed all filters! Compute complete per-task stats over FULL task history (`evs`).
        trace_id = (
            (opt_rr["trace_id"] if opt_rr is not None and opt_rr.get("trace_id") else None)
            or next((e["trace_id"] for e in evs if e.get("trace_id")), None)
            or tkey
        )
        request_id = opt_rr["request_id"] if opt_rr is not None else tkey

        # Steps: unique started role turns keyed by (trace_id, normalize_role_name(role), run_id or "", turn_id)
        step_keys: set[tuple[str, str, str, str]] = set()
        for e in evs:
            if e["kind"] in ("turn.started", "turn.finished", "model.started", "model.finished"):
                raw_role = e.get("role")
                raw_tid = e.get("turn_id")
                if isinstance(raw_role, str) and isinstance(raw_tid, str) and raw_tid.strip():
                    try:
                        norm_r = normalize_role_name(raw_role)
                    except ValueError:
                        continue
                    step_keys.add((trace_id, norm_r, e.get("run_id") or "", raw_tid.strip()))

        # Task model attempts (full 4-tuple)
        t_started_att: dict[tuple[str, str, str, int], dict[str, Any]] = {}
        t_finished_att: dict[tuple[str, str, str, int], dict[str, Any]] = {}
        for e in evs:
            if e["kind"] not in ("model.started", "model.finished"):
                continue
            mcid = e.get("model_call_id") or e["event_id"]
            att_no = int(e["attempt_no"]) if e.get("attempt_no") is not None else 1
            akey = (e["scope_kind"], e["scope_id"], mcid, att_no)
            if e["kind"] == "model.started":
                t_started_att[akey] = e
            else:
                t_finished_att[akey] = e

        t_all_att = set(t_started_att.keys()) | set(t_finished_att.keys())
        t_logical = {(a[0], a[1], a[2]) for a in t_all_att}
        t_unterminated_att = len(set(t_started_att.keys()) - set(t_finished_att.keys()))
        t_retries = sum(1 for a in t_all_att if a[3] > 1)

        # Task TTFT & GPU
        t_ttft_ms_vals: list[float] = []
        t_gpu_secs: list[float] = []
        for akey in sorted(t_all_att):
            fev = t_finished_att.get(akey)
            if fev is None:
                continue
            ttft_ns_val, _ = extract_ttft_ns(fev["payload"])
            if ttft_ns_val is not None:
                t_ttft_ms_vals.append(ttft_ns_val / 1e6)
            gpu_s = extract_measured_gpu_seconds(fev["payload"])
            if gpu_s is not None:
                t_gpu_secs.append(gpu_s)

        t_phys_count = len(t_all_att)
        t_gpu_measured = len(t_gpu_secs)
        t_gpu_lb: float | None = sum(t_gpu_secs) if t_gpu_secs else (0.0 if t_phys_count == 0 else None)
        t_gpu_complete = t_phys_count == 0 or (t_gpu_measured == t_phys_count and t_unterminated_att == 0)
        t_gpu_total_s: float | None = (sum(t_gpu_secs) if t_phys_count > 0 else 0.0) if t_gpu_complete else None
        t_gpu_cost: float | None = (
            (t_gpu_total_s * rate_usd / 3600.0)
            if (t_gpu_total_s is not None and rate_usd is not None)
            else None
        )

        # Task tools (aggregated by unique (scope_kind, scope_id, run_id or "", call_id))
        t_tools_map: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        t_agent_runs: dict[tuple[str, str, str], dict[str, Any]] = {}
        for e in evs:
            if e["kind"] in ("tool.started", "tool.finished", "tool.rejected"):
                cid = e.get("call_id") or f"__rejected__:{e['event_id']}"
                tool_k = (e["scope_kind"], e["scope_id"], e.get("run_id") or "", cid)
                slot = t_tools_map.setdefault(
                    tool_k,
                    {"started": None, "finished": None, "rejected": None},
                )
                if e["kind"] == "tool.started":
                    slot["started"] = e
                elif e["kind"] == "tool.finished":
                    slot["finished"] = e
                else:
                    slot["rejected"] = e
            elif e["kind"] in ("agent.started", "agent.finished") and e.get("run_id"):
                ak = (e["scope_kind"], e["scope_id"], str(e["run_id"]))
                aslot = t_agent_runs.setdefault(ak, {"started": None, "finished": None})
                if e["kind"] == "agent.started":
                    aslot["started"] = e
                else:
                    aslot["finished"] = e

        task_interrupted_signal = (
            (close_reason in _INTERRUPTION_CLOSE_REASONS)
            or (outcome in _INTERRUPTION_OUTCOMES)
            or (
                sess_close_ev is not None
                and sess_close_ev["payload"].get("reason") in _INTERRUPTION_CLOSE_REASONS
            )
        )

        t_tool_exec = 0
        t_tool_err = 0
        t_tool_int = 0
        t_tool_rej = 0
        t_handle_reads = 0
        t_tool_provenance: list[dict[str, Any]] = []
        for slot in t_tools_map.values():
            s_ev = slot["started"]
            f_ev = slot["finished"]
            r_ev = slot["rejected"]
            rep_ev = f_ev or s_ev or r_ev
            assert rep_ev is not None
            t_name = rep_ev["payload"].get("name")
            t_cls = classify_tool_name(t_name, rep_ev["payload"].get("tool_class"))
            t_is_fix = bool(
                (f_ev and (f_ev["is_fixture"] or f_ev["payload"].get("is_fixture") is True))
                or (s_ev and s_ev["is_fixture"])
                or (r_ev and r_ev["is_fixture"])
            )
            if f_ev is not None:
                executed_flag = f_ev["payload"].get("executed", True) is not False
                if executed_flag:
                    t_tool_exec += 1
                    if f_ev["payload"].get("outcome") == "error":
                        t_tool_err += 1
                    if t_cls in ("handle_a", "handle_b", "handle_insp"):
                        t_handle_reads += 1
                t_tool_provenance.append(
                    {
                        "call_id": f_ev.get("call_id"),
                        "name": t_name,
                        "tool_class": t_cls,
                        "outcome": f_ev["payload"].get("outcome"),
                        "is_fixture": t_is_fix,
                    }
                )
            elif r_ev is not None:
                t_tool_rej += 1
            elif s_ev is not None:
                # Check child agent.finished(outcome='closed') or task interruption signal
                child_closed = any(
                    a["finished"] is not None
                    and a["finished"].get("parent_call_id") == s_ev.get("call_id")
                    and a["finished"]["payload"].get("outcome") == "closed"
                    for a in t_agent_runs.values()
                )
                if task_interrupted_signal or child_closed:
                    t_tool_int += 1

        # Task escalations (unique agent.finished per (scope_kind, scope_id, run_id))
        t_escalations = 0
        for aslot in t_agent_runs.values():
            af = aslot["finished"]
            if af is None:
                continue
            afp = af["payload"]
            res_obj = afp.get("result")
            is_esc = afp.get("outcome") == "escalate" or (
                isinstance(res_obj, Mapping) and res_obj.get("action") == "escalate"
            )
            if is_esc:
                t_escalations += 1

        # Monotonic duration_ns & wait_ns (NEVER subtract UTC!)
        dur_ns: int | None = None
        dur_reason: str | None = None
        wait_ns_val: int | None = None
        wait_reason_val: str | None = None
        min_e2e_ns: int | None = None
        min_e2e_reason: str | None = None

        if opt_rr is not None:
            dur_ns = opt_rr.get("duration_ns")
            dur_reason = opt_rr.get("duration_reason") if dur_ns is None else None
            wait_ns_val = opt_rr.get("wait_ns")
            wait_reason_val = opt_rr.get("wait_reason") if wait_ns_val is None else None
            min_e2e_ns = opt_rr.get("minimal_e2e_ns")
            min_e2e_reason = opt_rr.get("minimal_e2e_reason") if min_e2e_ns is None else None
        elif req_fin_ev is not None:
            raw_d = req_fin_ev.get("duration_ns") if req_fin_ev.get("duration_ns") is not None else req_fin_ev["payload"].get("duration_ns")
            if is_non_neg_int(raw_d):
                dur_ns = int(raw_d)
            else:
                dur_reason = req_fin_ev["payload"].get("duration_reason") or req_fin_ev.get("duration_reason") or "not_measured"
            raw_w = req_fin_ev["payload"].get("wait_ns")
            if is_non_neg_int(raw_w):
                wait_ns_val = int(raw_w)
            elif raw_w is None and "wait_ns" in req_fin_ev["payload"]:
                wait_reason_val = req_fin_ev["payload"].get("wait_reason") or "wait_boundary_lost"
            else:
                wait_ns_val = 0
        else:
            # Legacy task: only accept monotonic session_duration_ns if explicitly recorded; NEVER subtract ts!
            if sess_close_ev is not None and is_non_neg_int(sess_close_ev["payload"].get("session_duration_ns")):
                dur_ns = int(sess_close_ev["payload"]["session_duration_ns"])
            elif sess_close_ev is not None and is_non_neg_int(sess_close_ev.get("duration_ns")):
                dur_ns = int(sess_close_ev["duration_ns"])
            else:
                dur_reason = "not_measured"
            wait_ns_val = 0

        if wait_ns_val is None and wait_reason_val is None and request_id in waits_by_req:
            wait_ns_val, wait_reason_val = _compute_wait_from_wait_rows(waits_by_req[request_id])

        # Minimal path §3.2 eligibility: work, 1 agent run, 1 handle read, 4 logical calls with 4 ok replies, 0 clarifications/waits
        q_count = sum(
            1
            for e in evs
            if e["kind"] == "message" and e["payload"].get("public_kind") == "question"
        )
        q_waits = sum(1 for w in waits_by_req.get(request_id, ()) if w.get("wait_kind") == "question")
        ok_logical_replies = {
            (a[0], a[1], a[2])
            for a, fev in t_finished_att.items()
            if fev["payload"].get("status") == "ok"
        }
        minimal_eligible = (
            completed
            and t_path == "work"
            and len(t_agent_runs) == 1
            and t_handle_reads == 1
            and len(t_logical) == 4
            and len(ok_logical_replies) == 4
            and q_count == 0
            and q_waits == 0
            and (wait_ns_val == 0)
        )

        task_incomplete = (
            (not completed)
            or (dur_ns is None)
            or (wait_ns_val is None)
            or (t_unterminated_att > 0)
            or (t_phys_count > 0 and not t_gpu_complete)
        )

        summary = OperatorRequestSummary(
            trace_id=trace_id,
            request_id=request_id,
            session_id=sess_id,
            scope_kind=scope_kind,
            scope_id=scope_id,
            request_kind=req_kind,
            path=t_path,
            outcome=outcome,
            close_reason=close_reason,
            observed_at_utc=outcome_utc if completed else started_utc,
            started_at_utc=started_utc,
            completed=completed,
            steps=len(step_keys),
            logical_calls=len(t_logical),
            physical_sends=t_phys_count,
            retries=t_retries,
            unterminated_attempts=t_unterminated_att,
            tool_calls=t_tool_exec,
            tool_errors=t_tool_err,
            tool_interrupted=t_tool_int,
            tool_rejected=t_tool_rej,
            escalations=t_escalations,
            duration_ns=dur_ns,
            duration_ms=(dur_ns / 1e6) if dur_ns is not None else None,
            duration_reason=dur_reason,
            wait_ns=wait_ns_val,
            wait_ms=(wait_ns_val / 1e6) if wait_ns_val is not None else None,
            wait_reason=wait_reason_val,
            ttft_p50_ms=compute_percentile(t_ttft_ms_vals, 0.50),
            ttft_p95_ms=compute_percentile(t_ttft_ms_vals, 0.95),
            ttft_measured_attempts=len(t_ttft_ms_vals),
            ttft_denominator_attempts=t_phys_count,
            ttft_coverage=f"{len(t_ttft_ms_vals)}/{t_phys_count}",
            gpu_seconds=t_gpu_total_s,
            gpu_cost_usd=t_gpu_cost,
            gpu_complete=t_gpu_complete,
            gpu_measured_attempts=t_gpu_measured,
            gpu_total_attempts=t_phys_count,
            gpu_measured_lower_bound_s=t_gpu_lb,
            minimal_path_eligible=minimal_eligible,
            minimal_e2e_ns=min_e2e_ns,
            minimal_e2e_reason=min_e2e_reason,
            is_contaminated=bool(task_contaminated.get(tkey, False)),
            has_fixture_events=bool(task_has_fixture.get(tkey, False)),
            incomplete=task_incomplete,
            tool_provenance=tuple(t_tool_provenance),
        )
        selected_task_events[tkey] = evs
        selected_task_path[tkey] = t_path
        selected_task_outcome[tkey] = outcome
        selected_task_close_reason[tkey] = close_reason
        selected_task_completed[tkey] = completed
        if completed:
            completed_tasks.append(summary)
        else:
            unterminated_tasks.append(summary)

    # ------------------------------------------------------------------
    # 7. Event-Windowed Canonical SLIs & Format Breakdown (05.2)
    # ------------------------------------------------------------------
    # Select in-window non-excluded events matching active series/build/path filters.
    def _event_matches_filters(ev: Mapping[str, Any]) -> bool:
        tkey_ev = event_to_task.get(ev["event_id"])
        if tkey_ev in excluded_task_keys:
            return False
        if ev["scope_kind"] == "session" and ev["scope_id"] in excluded_session_ids:
            return False
        if clean_series is not None:
            ev_s: set[str] = set()
            if ev["series_id"] is not None:
                ev_s.add(ev["series_id"])
            if ev["scope_kind"] == "session":
                ev_s.update(session_series_ids.get(ev["scope_id"], ()))
            if clean_series not in ev_s:
                return False
        if clean_build is not None:
            ev_b = _extract_build_hashes_from_event(ev)
            if ev["scope_kind"] == "session":
                ev_b.update(session_build_hashes.get(ev["scope_id"], ()))
            if manifest_build_hashes:
                ev_b.update(manifest_build_hashes)
            if clean_build not in ev_b:
                return False
        if norm_path != "all":
            if tkey_ev is not None and tkey_ev in selected_task_path:
                if selected_task_path[tkey_ev] != norm_path:
                    return False
            elif ev["scope_kind"] == "session":
                sm = session_modes.get(ev["scope_id"])
                if sm is not None and sm != norm_path:
                    return False
        return True

    in_window_events: list[dict[str, Any]] = []
    for ev in dedup_events:
        if not _event_matches_filters(ev):
            continue
        eff_utc = event_effective_utc.get(ev["event_id"])
        if from_norm is not None or to_norm is not None:
            if not _in_utc_window(eff_utc, from_norm, to_norm):
                continue
        elif eff_utc is None:
            continue
        in_window_events.append(ev)

    # Index tool.rejected & tool.finished by (scope_kind, scope_id, model_call_id) across ALL non-excluded events
    # strictly for conflict cross-checking against model_dispatch_validations (NEVER as fallback!).
    rejected_by_mc: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    finished_tool_by_mc: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for ev in dedup_events:
        if ev.get("model_call_id") is None:
            continue
        mkey = (ev["scope_kind"], ev["scope_id"], str(ev["model_call_id"]))
        if ev["kind"] == "tool.rejected":
            rejected_by_mc[mkey].append(ev)
        elif ev["kind"] == "tool.finished" and ev["payload"].get("executed", True) is not False:
            finished_tool_by_mc[mkey].append(ev)

    # 7a. Format SLI & split fmt_json / fmt_schema (zero COALESCE / tool.finished masking on v2!)
    sli_model_finished = [e for e in in_window_events if e["kind"] == "model.finished"]
    format_valid_invalid_reasons: list[str] = []
    fmt_json_invalid_reasons: list[str] = []
    fmt_schema_invalid_reasons: list[str] = []

    valid_denom = 0
    valid_num = 0
    fmt_json_fail_num = 0
    fmt_schema_fail_num = 0
    fmt_json_known_denom = 0
    fmt_schema_known_denom = 0

    for mf in sli_model_finished:
        p = mf["payload"]
        status = p.get("status")
        if status not in VALID_MODEL_FINISHED_STATUSES:
            format_valid_invalid_reasons.append("invalid_or_missing_model_status")
            fmt_json_invalid_reasons.append("invalid_or_missing_model_status")
            fmt_schema_invalid_reasons.append("invalid_or_missing_model_status")
            _add_gap(
                "invalid_or_missing_model_status",
                f"model.finished event has missing or invalid status ({status!r}).",
                event_id=mf["event_id"],
                model_call_id=mf.get("model_call_id"),
            )
            continue
        if status != "ok":
            continue

        exp_tool = coerce_binary_flag(p.get("expected_tool"))
        if exp_tool is None or exp_tool is _INVALID_FLAG_SENTINEL:
            format_valid_invalid_reasons.append("missing_or_invalid_expected_tool")
            fmt_json_invalid_reasons.append("missing_or_invalid_expected_tool")
            fmt_schema_invalid_reasons.append("missing_or_invalid_expected_tool")
            _add_gap(
                "missing_or_invalid_expected_tool",
                "model.finished(status='ok') is missing valid boolean expected_tool.",
                event_id=mf["event_id"],
                model_call_id=mf.get("model_call_id"),
            )
            continue
        if exp_tool is False:
            continue

        valid_denom += 1
        mf_mcid: str | None = str(mf["model_call_id"]) if mf.get("model_call_id") is not None else None
        mf_mkey: tuple[str, str, str] | None = (
            (str(mf["scope_kind"]), str(mf["scope_id"]), mf_mcid) if mf_mcid else None
        )
        sv = int(mf["schema_version"])
        mdv = mdv_by_key.get(mf_mkey) if mf_mkey is not None else None

        if sv >= 2:
            if mf_mkey is None or mdv is None:
                format_valid_invalid_reasons.append("missing_dispatch_validation")
                fmt_json_invalid_reasons.append("missing_dispatch_validation")
                fmt_schema_invalid_reasons.append("missing_dispatch_validation")
                _add_gap(
                    "missing_dispatch_validation",
                    f"Missing model_dispatch_validations row for schema v2 model_call_id={mf_mcid!r} (COALESCE/tool.finished fallback forbidden).",
                    event_id=mf["event_id"],
                    model_call_id=mf_mcid,
                )
                continue

            if mf_mkey in mdv_conflicted_keys:
                format_valid_invalid_reasons.append("conflicting_dispatch_validation")
                fmt_json_invalid_reasons.append("conflicting_dispatch_validation")
                fmt_schema_invalid_reasons.append("conflicting_dispatch_validation")
                continue

            fv = mdv["format_valid"]
            fj = mdv["fmt_json"]
            fs = mdv["fmt_schema"]
            ex = mdv["executed"]

            # Validate flag types and check conflicts against payload / tool.rejected / internal consistency.
            conflict_fields: list[str] = []
            if fv is None or fv is _INVALID_FLAG_SENTINEL:
                format_valid_invalid_reasons.append("missing_dispatch_validation")
                _add_gap(
                    "missing_dispatch_validation",
                    f"Invalid or null format_valid in model_dispatch_validations for {mf_mcid!r}.",
                    event_id=mf["event_id"],
                    model_call_id=mf_mcid,
                )
                fv = None
            if fj is _INVALID_FLAG_SENTINEL:
                conflict_fields.append("fmt_json")
                fj = None
            if fs is _INVALID_FLAG_SENTINEL:
                conflict_fields.append("fmt_schema")
                fs = None
            if ex is _INVALID_FLAG_SENTINEL:
                conflict_fields.append("executed")
                ex = None

            # Cross-check against event payload flags (when explicitly recorded on event).
            ev_fv = coerce_binary_flag(p.get("format_valid"))
            ev_fj = coerce_binary_flag(p.get("fmt_json"))
            ev_fs = coerce_binary_flag(p.get("fmt_schema"))
            ev_ex = coerce_binary_flag(p.get("executed"))

            if isinstance(fv, bool) and isinstance(ev_fv, bool) and fv != ev_fv:
                conflict_fields.append("format_valid")
            if isinstance(fj, bool) and isinstance(ev_fj, bool) and fj != ev_fj:
                conflict_fields.append("fmt_json")
            if isinstance(fs, bool) and isinstance(ev_fs, bool) and fs != ev_fs:
                conflict_fields.append("fmt_schema")
            if isinstance(ex, bool) and isinstance(ev_ex, bool) and ex != ev_ex:
                conflict_fields.append("executed")

            # Cross-check against tool.rejected flags for the same model_call_id.
            for rej_ev in rejected_by_mc.get(mf_mkey, ()):
                rp = rej_ev["payload"]
                r_fv = coerce_binary_flag(rp.get("format_valid"))
                r_fj = coerce_binary_flag(rp.get("fmt_json"))
                r_fs = coerce_binary_flag(rp.get("fmt_schema"))
                if isinstance(fv, bool) and isinstance(r_fv, bool) and fv != r_fv:
                    conflict_fields.append("format_valid")
                if isinstance(fj, bool) and isinstance(r_fj, bool) and fj != r_fj:
                    conflict_fields.append("fmt_json")
                if isinstance(fs, bool) and isinstance(r_fs, bool) and fs != r_fs:
                    conflict_fields.append("fmt_schema")

            # Cross-check mdv.executed == False contradicting an actual executed tool.finished.
            if ex is False and finished_tool_by_mc.get(mf_mkey):
                conflict_fields.append("executed")

            # Internal consistency of (format_valid, fmt_json, fmt_schema):
            if fv is True and (fj is False or fs is False):
                conflict_fields.append("format_valid")
                if fj is False:
                    conflict_fields.append("fmt_json")
                if fs is False:
                    conflict_fields.append("fmt_schema")
            if fv is False and fj is True and fs is True:
                conflict_fields.append("format_valid")
                conflict_fields.append("fmt_json")
                conflict_fields.append("fmt_schema")

            if conflict_fields:
                has_conflicts = True
                uniq_cf = sorted(set(conflict_fields))
                _add_gap(
                    "conflicting_dispatch_validation",
                    f"Conflicting dispatch validation flags ({', '.join(uniq_cf)}) for model_call_id={mf_mcid!r}.",
                    event_id=mf["event_id"],
                    model_call_id=mf_mcid,
                )
                if "format_valid" in uniq_cf or "executed" in uniq_cf:
                    format_valid_invalid_reasons.append("conflicting_dispatch_validation")
                if "fmt_json" in uniq_cf:
                    fmt_json_invalid_reasons.append("conflicting_dispatch_validation")
                    format_valid_invalid_reasons.append("conflicting_dispatch_validation")
                if "fmt_schema" in uniq_cf:
                    fmt_schema_invalid_reasons.append("conflicting_dispatch_validation")
                    format_valid_invalid_reasons.append("conflicting_dispatch_validation")
                continue

            if fv is True:
                valid_num += 1

            if isinstance(fj, bool):
                fmt_json_known_denom += 1
                if not fj:
                    fmt_json_fail_num += 1
            else:
                fmt_json_invalid_reasons.append("missing_fmt_json_validation")

            if isinstance(fs, bool):
                fmt_schema_known_denom += 1
                if not fs:
                    fmt_schema_fail_num += 1
            else:
                fmt_schema_invalid_reasons.append("missing_fmt_schema_validation")
        else:
            # Legacy schema_version == 1 fallback for format_valid ONLY (never fabricating split flags).
            ev_fv = mdv["format_valid"] if mdv is not None else coerce_binary_flag(p.get("format_valid"))
            if isinstance(ev_fv, bool):
                if ev_fv:
                    valid_num += 1
            else:
                format_valid_invalid_reasons.append("missing_or_invalid_format_valid")
                _add_gap(
                    "missing_or_invalid_format_valid",
                    "Legacy schema v1 model.finished(expected_tool=1) is missing format_valid.",
                    event_id=mf["event_id"],
                    model_call_id=mf_mcid,
                )
            ev_fj = mdv["fmt_json"] if mdv is not None else coerce_binary_flag(p.get("fmt_json"))
            ev_fs = mdv["fmt_schema"] if mdv is not None else coerce_binary_flag(p.get("fmt_schema"))
            if isinstance(ev_fj, bool):
                fmt_json_known_denom += 1
                if not ev_fj:
                    fmt_json_fail_num += 1
            else:
                fmt_json_invalid_reasons.append("legacy_v1_no_split_format")
            if isinstance(ev_fs, bool):
                fmt_schema_known_denom += 1
                if not ev_fs:
                    fmt_schema_fail_num += 1
            else:
                fmt_schema_invalid_reasons.append("legacy_v1_no_split_format")

    if any(r == "legacy_v1_no_split_format" for r in fmt_json_invalid_reasons + fmt_schema_invalid_reasons):
        _add_gap(
            "legacy_v1_no_split_format",
            "Legacy schema v1 replies lack separate fmt_json / fmt_schema dispatch validation flags.",
        )

    format_valid_pct: float | None = (
        (100.0 * valid_num / valid_denom)
        if (valid_denom > 0 and not format_valid_invalid_reasons)
        else None
    )
    fmt_json_fail_pct: float | None = (
        (100.0 * fmt_json_fail_num / valid_denom)
        if (valid_denom > 0 and not fmt_json_invalid_reasons and fmt_json_known_denom == valid_denom)
        else None
    )
    fmt_schema_fail_pct: float | None = (
        (100.0 * fmt_schema_fail_num / valid_denom)
        if (valid_denom > 0 and not fmt_schema_invalid_reasons and fmt_schema_known_denom == valid_denom)
        else None
    )

    # 7b. Session Closure SLI & Unclosed Sessions
    sli_closures = [e for e in in_window_events if e["kind"] == "session.closed"]
    sli_opens = [e for e in in_window_events if e["kind"] == "session.opened"]
    closed_total = len(sli_closures)
    completed_ok_num = 0
    closure_invalid = False
    close_reasons_breakdown: dict[str, int] = defaultdict(int)
    for ce in sli_closures:
        reason = ce["payload"].get("reason")
        if not isinstance(reason, str) or reason not in valid_close_set:
            closure_invalid = True
            _add_gap(
                "missing_or_invalid_close_reason",
                f"session.closed has missing or unsupported close reason ({reason!r}).",
                event_id=ce["event_id"],
            )
        else:
            close_reasons_breakdown[reason] += 1
            if reason != "internal_error":
                completed_ok_num += 1

    completed_without_internal_error_pct: float | None = (
        (100.0 * completed_ok_num / closed_total)
        if (closed_total > 0 and not closure_invalid)
        else None
    )

    # Unclosed sessions opened in window with no session.closed anywhere in journal
    all_closed_session_ids = {
        ev["scope_id"]
        for ev in dedup_events
        if ev["scope_kind"] == "session" and ev["kind"] == "session.closed"
    }
    opened_session_ids = sorted({e["scope_id"] for e in sli_opens if e["scope_kind"] == "session"})
    unclosed_session_ids = [sid for sid in opened_session_ids if sid not in all_closed_session_ids]

    # 7c. Deduplicated Feedback Dislikes SLI
    sli_feedbacks = [e for e in in_window_events if e["kind"] == "feedback"]
    fb_by_cmd: dict[tuple[str, str], str] = {}
    feedback_invalid = False
    dislikes_num = 0
    feedback_unique_total = 0
    for fe in sli_feedbacks:
        rating = fe["payload"].get("rating")
        if rating not in ("up", "down"):
            feedback_invalid = True
            _add_gap(
                "missing_or_invalid_feedback_rating",
                f"feedback event has missing or invalid rating ({rating!r}).",
                event_id=fe["event_id"],
            )
            continue
        cmd_id = fe["payload"].get("command_id")
        if isinstance(cmd_id, str) and cmd_id.strip():
            ckey = (fe["scope_id"], cmd_id.strip())
            prev_rating = fb_by_cmd.get(ckey)
            if prev_rating is not None:
                if prev_rating != rating:
                    feedback_invalid = True
                    has_conflicts = True
                    _add_gap(
                        "conflicting_feedback",
                        f"Conflicting feedback ratings for command_id={cmd_id!r}.",
                        event_id=fe["event_id"],
                    )
                continue
            fb_by_cmd[ckey] = rating
        feedback_unique_total += 1
        if rating == "down":
            dislikes_num += 1

    dislikes_count: int | None = None if feedback_invalid else dislikes_num

    # ------------------------------------------------------------------
    # 8. Attempts, Retries, Preflight, Tokens & TTFT (05.3 / T03, T04, T11)
    # ------------------------------------------------------------------
    # Combine full event history of selected tasks + in-window events (deduped by event_id!).
    analysis_events_by_id: dict[str, dict[str, Any]] = {}
    for ev_list in selected_task_events.values():
        for e in ev_list:
            analysis_events_by_id[e["event_id"] or f"anon:{id(e)}"] = e
    for e in in_window_events:
        analysis_events_by_id.setdefault(e["event_id"] or f"anon:{id(e)}", e)
    analysis_events = list(analysis_events_by_id.values())

    started_attempts: dict[tuple[str, str, str, int], dict[str, Any]] = {}
    finished_attempts: dict[tuple[str, str, str, int], dict[str, Any]] = {}
    preflight_rejections = 0
    preflight_reasons: dict[str, int] = defaultdict(int)

    for e in analysis_events:
        kind = e["kind"]
        if kind == "model.preflight":
            if e["payload"].get("sent") is False:
                preflight_rejections += 1
                reason_str = str(e["payload"].get("reason") or "unknown")
                preflight_reasons[reason_str] += 1
        elif kind in ("model.started", "model.finished"):
            mcid = e.get("model_call_id") or e["event_id"]
            att_no = int(e["attempt_no"]) if e.get("attempt_no") is not None else 1
            akey = (e["scope_kind"], e["scope_id"], mcid, att_no)
            if kind == "model.started":
                started_attempts[akey] = e
            else:
                finished_attempts[akey] = e

    started_keys = set(started_attempts.keys())
    finished_keys = set(finished_attempts.keys())
    unterminated_attempt_keys = started_keys - finished_keys
    missing_start_keys = finished_keys - started_keys
    all_attempt_keys = started_keys | finished_keys
    logical_call_keys = {(a[0], a[1], a[2]) for a in all_attempt_keys}

    if unterminated_attempt_keys:
        _add_gap(
            "unterminated_model_attempt",
            f"{len(unterminated_attempt_keys)} physical model attempt(s) started without a matching model.finished.",
            count=len(unterminated_attempt_keys),
        )
    if missing_start_keys and started_keys:
        _add_gap(
            "missing_model_started",
            f"{len(missing_start_keys)} model.finished event(s) had no matching model.started (reverse gap).",
            count=len(missing_start_keys),
        )

    physical_sends = len(all_attempt_keys)
    logical_calls = len(logical_call_keys)
    retries_count = sum(1 for a in all_attempt_keys if a[3] > 1)

    replies_received = 0
    transport_errors = 0
    transport_errors_by_status: dict[str, int] = defaultdict(int)
    protocol_errors = 0
    cancelled_attempts = 0

    ttft_values_ms: list[float] = []
    ttft_missing_reasons: dict[str, int] = defaultdict(int)

    prompt_tokens_sum = 0
    completion_tokens_sum = 0
    prompt_measured_att = 0
    completion_measured_att = 0
    both_usage_measured_att = 0

    attempt_gpu_by_key: dict[tuple[str, str, str, int], float] = {}
    session_attempt_gpu_sum: dict[str, float] = defaultdict(float)
    session_attempt_counts: dict[str, list[bool]] = defaultdict(list)

    attempt_elapsed_s_list: list[float] = []
    logical_elapsed_groups: dict[tuple[str, str, str], list[float | None]] = defaultdict(list)

    for akey in sorted(all_attempt_keys):
        fev = finished_attempts.get(akey)
        if fev is None:
            ttft_missing_reasons["unterminated_attempt"] += 1
            if akey[0] == "session":
                session_attempt_counts[akey[1]].append(False)
            logical_elapsed_groups[(akey[0], akey[1], akey[2])].append(None)
            continue

        p = fev["payload"]
        status = p.get("status")
        if status == "ok":
            replies_received += 1
        elif status in _TRANSPORT_ERROR_STATUSES:
            transport_errors += 1
            transport_errors_by_status[str(status)] += 1
        elif status == "protocol":
            protocol_errors += 1
        elif status == "cancelled":
            cancelled_attempts += 1

        ttft_ns_val, ttft_miss = extract_ttft_ns(p)
        if ttft_ns_val is not None:
            ttft_values_ms.append(ttft_ns_val / 1e6)
        else:
            ttft_missing_reasons[ttft_miss or "both_marks_missing"] += 1

        p_tok, e_tok = extract_usage_counts(p)
        if p_tok is not None:
            prompt_tokens_sum += p_tok
            prompt_measured_att += 1
        if e_tok is not None:
            completion_tokens_sum += e_tok
            completion_measured_att += 1
        if p_tok is not None and e_tok is not None:
            both_usage_measured_att += 1

        gpu_s = extract_measured_gpu_seconds(p)
        if gpu_s is not None:
            attempt_gpu_by_key[akey] = gpu_s
            if akey[0] == "session":
                session_attempt_gpu_sum[akey[1]] += gpu_s
                session_attempt_counts[akey[1]].append(True)
        elif akey[0] == "session":
            session_attempt_counts[akey[1]].append(False)

        if _is_non_neg_number(p.get("elapsed_ns")):
            el_s = float(p["elapsed_ns"]) / 1e9
            attempt_elapsed_s_list.append(el_s)
            logical_elapsed_groups[(akey[0], akey[1], akey[2])].append(el_s)
        else:
            logical_elapsed_groups[(akey[0], akey[1], akey[2])].append(None)

    ttft_measured = len(ttft_values_ms)
    ttft_p50_ms = compute_percentile(ttft_values_ms, 0.50)
    ttft_p95_ms = compute_percentile(ttft_values_ms, 0.95)
    if physical_sends > 0 and ttft_measured == 0:
        _add_gap(
            "ttft_unavailable",
            f"No valid O-02 server TTFT measurements across {physical_sends} physical send(s).",
            count=physical_sends,
        )
    elif physical_sends > 0 and ttft_measured < physical_sends:
        _add_gap(
            "ttft_partial_coverage",
            f"TTFT measured for {ttft_measured}/{physical_sends} physical send(s).",
            count=physical_sends - ttft_measured,
        )

    # ------------------------------------------------------------------
    # 9. Tools, SSH, Delegations, Agent Runs, Escalations & Outcomes (05.4)
    # ------------------------------------------------------------------
    tools_by_key: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    agent_runs_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    ssh_attempts_by_outcome: dict[str, int] = defaultdict(int)
    ssh_attempts_total = 0
    executor_exceptions = 0

    for e in analysis_events:
        kind = e["kind"]
        if kind in ("tool.started", "tool.finished", "tool.rejected"):
            cid = e.get("call_id") or f"__rejected__:{e['event_id']}"
            tk = (e["scope_kind"], e["scope_id"], e.get("run_id") or "", cid)
            slot = tools_by_key.setdefault(tk, {"started": None, "finished": None, "rejected": None})
            if kind == "tool.started":
                slot["started"] = e
            elif kind == "tool.finished":
                slot["finished"] = e
                if e["payload"].get("executor_exception") is True:
                    executor_exceptions += 1
            else:
                slot["rejected"] = e
        elif kind in ("agent.started", "agent.finished") and e.get("run_id"):
            ak = (e["scope_kind"], e["scope_id"], str(e["run_id"]))
            aslot = agent_runs_by_key.setdefault(ak, {"started": None, "finished": None})
            if kind == "agent.started":
                aslot["started"] = e
            else:
                aslot["finished"] = e
        elif kind == "ssh.attempt":
            ssh_attempts_total += 1
            ssh_out = str(e["payload"].get("outcome") or "unknown")
            ssh_attempts_by_outcome[ssh_out] += 1
        elif kind == "system.error":
            executor_exceptions += 1

    # Map session -> closed reason for tool interruption detection
    session_close_reason_map: dict[str, str] = {}
    for e in dedup_events:
        if e["scope_kind"] == "session" and e["kind"] == "session.closed":
            r = e["payload"].get("reason")
            if isinstance(r, str):
                session_close_reason_map[e["scope_id"]] = r

    class_stats: dict[str, dict[str, int]] = {
        cls_name: {
            "started": 0,
            "finished_executed": 0,
            "errors": 0,
            "interrupted": 0,
            "lost": 0,
            "rejected": 0,
        }
        for cls_name in sorted(TOOL_CLASSES)
    }
    errors_by_code_subcode: dict[tuple[str, str | None], int] = defaultdict(int)
    rejected_by_reason: dict[str, int] = defaultdict(int)

    tools_started_total = 0
    tools_finished_executed = 0
    tools_errors_total = 0
    tools_interrupted_total = 0
    tools_lost_total = 0
    tools_rejected_total = 0
    delegations_started = 0
    delegations_finished = 0
    delegations_interrupted = 0

    for slot in tools_by_key.values():
        s_ev = slot["started"]
        f_ev = slot["finished"]
        r_ev = slot["rejected"]
        rep_ev = f_ev or s_ev or r_ev
        assert rep_ev is not None
        t_name = rep_ev["payload"].get("name")
        t_cls = classify_tool_name(t_name, rep_ev["payload"].get("tool_class"))
        cs = class_stats[t_cls]

        if s_ev is not None:
            tools_started_total += 1
            cs["started"] += 1
            if t_cls == "delegate":
                delegations_started += 1

        if f_ev is not None:
            executed_flag = f_ev["payload"].get("executed", True) is not False
            if executed_flag:
                tools_finished_executed += 1
                cs["finished_executed"] += 1
                if t_cls == "delegate":
                    delegations_finished += 1
                if f_ev["payload"].get("outcome") == "error":
                    tools_errors_total += 1
                    cs["errors"] += 1
                    err_obj = f_ev["payload"].get("error")
                    if isinstance(err_obj, Mapping):
                        ecode = str(err_obj.get("code") or "unknown")
                        esub = str(err_obj["subcode"]) if err_obj.get("subcode") is not None else None
                    else:
                        ecode = "unknown"
                        esub = None
                    errors_by_code_subcode[(ecode, esub)] += 1
        elif r_ev is not None:
            tools_rejected_total += 1
            cs["rejected"] += 1
            r_reason = str(r_ev["payload"].get("reason") or "unknown")
            rejected_by_reason[r_reason] += 1
        elif s_ev is not None:
            # Determine interrupted vs lost
            ev_tkey = event_to_task.get(s_ev["event_id"])
            t_cr = selected_task_close_reason.get(ev_tkey) if ev_tkey else None
            t_out = selected_task_outcome.get(ev_tkey) if ev_tkey else None
            sess_cr = (
                session_close_reason_map.get(s_ev["scope_id"])
                if s_ev["scope_kind"] == "session"
                else None
            )
            child_closed = any(
                a["finished"] is not None
                and a["finished"].get("parent_call_id") == s_ev.get("call_id")
                and a["finished"]["payload"].get("outcome") == "closed"
                for a in agent_runs_by_key.values()
            )
            is_interrupted = (
                (t_cr in _INTERRUPTION_CLOSE_REASONS)
                or (t_out in _INTERRUPTION_OUTCOMES)
                or (sess_cr in _INTERRUPTION_CLOSE_REASONS)
                or child_closed
            )
            if is_interrupted:
                tools_interrupted_total += 1
                cs["interrupted"] += 1
                if t_cls == "delegate":
                    delegations_interrupted += 1
            else:
                tools_lost_total += 1
                cs["lost"] += 1

    by_class_out: dict[str, dict[str, Any]] = {}
    for cls_name, cs in class_stats.items():
        denom = cs["finished_executed"]
        by_class_out[cls_name] = {
            **cs,
            "error_rate_pct": (100.0 * cs["errors"] / denom) if denom > 0 else None,
        }

    handles_exec = sum(class_stats[c]["finished_executed"] for c in ("handle_a", "handle_b", "handle_insp"))
    handles_err = sum(class_stats[c]["errors"] for c in ("handle_a", "handle_b", "handle_insp"))
    handles_summary = {
        "finished_executed": handles_exec,
        "errors": handles_err,
        "error_rate_pct": (100.0 * handles_err / handles_exec) if handles_exec > 0 else None,
    }

    # Escalations & Work / Add Outcomes (05.4 / O-05-T06)
    escalations_by_kind: dict[str, int] = defaultdict(int)
    total_escalations = 0
    for aslot in agent_runs_by_key.values():
        af = aslot["finished"]
        if af is None:
            continue
        afp = af["payload"]
        res_obj = afp.get("result")
        is_esc = afp.get("outcome") == "escalate" or (
            isinstance(res_obj, Mapping) and res_obj.get("action") == "escalate"
        )
        if is_esc:
            total_escalations += 1
            ekind = afp.get("escalation_kind") or (
                res_obj.get("kind") if isinstance(res_obj, Mapping) else None
            )
            escalations_by_kind[str(ekind or "unknown")] += 1

    work_resolved = [t for t in completed_tasks if t.path == "work"]
    add_resolved = [t for t in completed_tasks if t.path == "add"]
    preflight_resolved = [t for t in completed_tasks if t.path == "preflight"]
    delete_resolved = [t for t in completed_tasks if t.path == "delete"]

    work_outcomes_breakdown: dict[str, int] = defaultdict(int)
    work_reject_count = 0
    work_tasks_with_escalation = 0
    for t in work_resolved:
        out_label = t.outcome or "unknown"
        work_outcomes_breakdown[out_label] += 1
        if out_label in ("reject", "rejected"):
            work_reject_count += 1
        if t.escalations > 0:
            work_tasks_with_escalation += 1

    add_outcomes_breakdown: dict[str, int] = defaultdict(int)
    add_deny_count = 0
    add_deny_reasons: dict[str, int] = defaultdict(int)
    for t in add_resolved:
        out_label = t.outcome or "unknown"
        add_outcomes_breakdown[out_label] += 1
        if out_label in ("deny", "denied", "declined") or t.close_reason in ("deny", "declined"):
            add_deny_count += 1
            # Extract specific reason from add.step details if present
            t_evs = selected_task_events.get(t.request_id, ())
            deny_reason: str | None = None
            for ev in reversed(t_evs):
                if ev["kind"] == "add.step":
                    ev_out = ev["payload"].get("outcome")
                    if ev_out in ("deny", "denied", "declined"):
                        deny_reason = str(
                            ev["payload"].get("reason")
                            or ev["payload"].get("code")
                            or ev_out
                        )
                        break
            add_deny_reasons[deny_reason or t.close_reason or out_label] += 1

    preflight_outcomes_breakdown: dict[str, int] = defaultdict(int)
    for t in preflight_resolved:
        preflight_outcomes_breakdown[t.outcome or "unknown"] += 1

    delete_outcomes_breakdown: dict[str, int] = defaultdict(int)
    for t in delete_resolved:
        delete_outcomes_breakdown[t.outcome or "unknown"] += 1

    # ------------------------------------------------------------------
    # 10. Steps Distribution, Monotonic Latencies & Exemplars (05.5)
    # ------------------------------------------------------------------
    step_tasks = [
        t for t in completed_tasks if t.path in ("work", "add") or t.steps > 0 or norm_path in ("preflight", "delete")
    ]
    step_values = [float(t.steps) for t in step_tasks]
    steps_mean = (sum(step_values) / len(step_values)) if step_values else None
    steps_p50 = compute_percentile(step_values, 0.50)
    steps_p95 = compute_percentile(step_values, 0.95)
    steps_max = int(max(t.steps for t in step_tasks)) if step_tasks else None

    dist_buckets: dict[int, list[str]] = defaultdict(list)
    for t in step_tasks:
        dist_buckets[t.steps].append(t.trace_id)
    steps_distribution = [
        {"steps": k, "count": len(tids), "trace_ids": sorted(tids)}
        for k, tids in sorted(dist_buckets.items())
    ]
    steps_tail_exemplars = [
        {
            "trace_id": t.trace_id,
            "request_id": t.request_id,
            "session_id": t.session_id,
            "steps": t.steps,
            "duration_ms": t.duration_ms,
            "path": t.path,
            "outcome": t.outcome,
        }
        for t in sorted(
            (t for t in step_tasks if steps_p95 is not None and float(t.steps) >= steps_p95),
            key=lambda x: (-x.steps, -(x.duration_ms if x.duration_ms is not None else -1.0), x.trace_id),
        )
    ]

    # Monotonic task e2e latencies
    dur_tasks = [t for t in completed_tasks if t.duration_ns is not None]
    dur_missing_count = len(completed_tasks) - len(dur_tasks)
    dur_values_s = [float(t.duration_ns) / 1e9 for t in dur_tasks if t.duration_ns is not None]
    e2e_p50_s = compute_percentile(dur_values_s, 0.50)
    e2e_p95_s = compute_percentile(dur_values_s, 0.95)

    by_path_lat: dict[str, dict[str, Any]] = {}
    for pname in ("work", "add", "preflight", "delete"):
        p_tasks = [t for t in completed_tasks if t.path == pname]
        p_durs = [float(t.duration_ns) / 1e9 for t in p_tasks if t.duration_ns is not None]
        by_path_lat[pname] = {
            "sample_size": len(p_durs),
            "missing_count": len(p_tasks) - len(p_durs),
            "min_s": min(p_durs) if p_durs else None,
            "p50_s": compute_percentile(p_durs, 0.50),
            "p95_s": compute_percentile(p_durs, 0.95),
            "max_s": max(p_durs) if p_durs else None,
        }

    by_outcome_lat: dict[str, dict[str, Any]] = {}
    outcome_groups: dict[str, list[OperatorRequestSummary]] = defaultdict(list)
    for t in completed_tasks:
        outcome_groups[t.outcome or "unknown"].append(t)
    for oname, o_tasks in sorted(outcome_groups.items()):
        o_durs = [float(t.duration_ns) / 1e9 for t in o_tasks if t.duration_ns is not None]
        by_outcome_lat[oname] = {
            "sample_size": len(o_durs),
            "missing_count": len(o_tasks) - len(o_durs),
            "p50_s": compute_percentile(o_durs, 0.50),
            "p95_s": compute_percentile(o_durs, 0.95),
        }

    latency_tail_exemplars = [
        {
            "trace_id": t.trace_id,
            "request_id": t.request_id,
            "session_id": t.session_id,
            "duration_s": float(t.duration_ns or 0) / 1e9,
            "wait_s": (float(t.wait_ns) / 1e9) if t.wait_ns is not None else None,
            "steps": t.steps,
            "path": t.path,
            "outcome": t.outcome,
        }
        for t in sorted(
            (
                t
                for t in dur_tasks
                if e2e_p95_s is not None and t.duration_ns is not None and (float(t.duration_ns) / 1e9) >= e2e_p95_s
            ),
            key=lambda x: (-(x.duration_ns or 0), x.trace_id),
        )
    ]

    # Wait summary (separate from e2e!)
    wait_known_tasks = [t for t in completed_tasks if t.wait_ns is not None]
    wait_missing_count = len(completed_tasks) - len(wait_known_tasks)
    positive_waits_s = [float(t.wait_ns) / 1e9 for t in wait_known_tasks if t.wait_ns is not None and t.wait_ns > 0]
    wait_summary = {
        "unit": "seconds",
        "tasks_with_wait": len(positive_waits_s),
        "total_wait_s": sum(positive_waits_s),
        "p50_wait_s": compute_percentile(positive_waits_s, 0.50),
        "p95_wait_s": compute_percentile(positive_waits_s, 0.95),
        "max_wait_s": max(positive_waits_s) if positive_waits_s else None,
        "missing_wait_count": wait_missing_count,
    }

    # Minimal path §3.2 (strictly sender minimal_e2e_ns, P95 <= 120s)
    min_eligible_tasks = [t for t in completed_tasks if t.minimal_path_eligible]
    min_measured_s: list[float] = []
    min_missing_reasons: dict[str, int] = defaultdict(int)
    for t in min_eligible_tasks:
        if t.minimal_e2e_ns is not None:
            min_measured_s.append(float(t.minimal_e2e_ns) / 1e9)
        else:
            min_missing_reasons[t.minimal_e2e_reason or "not_measured"] += 1
    min_p50_s = compute_percentile(min_measured_s, 0.50)
    min_p95_s = compute_percentile(min_measured_s, 0.95)
    minimal_path_summary = {
        "unit": "seconds",
        "method": "linear_interpolation",
        "budget_p95_s": MINIMAL_PATH_P95_BUDGET_S,
        "eligible_tasks": len(min_eligible_tasks),
        "sample_size": len(min_measured_s),
        "missing_count": len(min_eligible_tasks) - len(min_measured_s),
        "missing_reasons": dict(sorted(min_missing_reasons.items())),
        "p50_s": min_p50_s,
        "p95_s": min_p95_s,
        "within_budget": (min_p95_s <= MINIMAL_PATH_P95_BUDGET_S) if min_p95_s is not None else None,
    }

    # Preserved U monotonic latency series: closed sessions (monotonic session_duration_ns only), attempts, logical calls
    session_mono_durs_s: list[float] = []
    session_mono_missing = 0
    for ce in sli_closures:
        sd = ce["payload"].get("session_duration_ns")
        if not is_non_neg_int(sd):
            sd = ce.get("duration_ns")
        if is_non_neg_int(sd):
            session_mono_durs_s.append(float(sd) / 1e9)
        else:
            session_mono_missing += 1

    logical_durs_s: list[float] = []
    logical_durs_missing = 0
    for parts in logical_elapsed_groups.values():
        if any(p is None for p in parts):
            logical_durs_missing += 1
        else:
            logical_durs_s.append(sum(p for p in parts if p is not None))

    # ------------------------------------------------------------------
    # 11. Single-Source GPU Time & Cost + Session Reconciliation (05.6)
    # ------------------------------------------------------------------
    # Reconcile session.closed GPU totals diagnostically (NEVER add to attempt totals!).
    for ce in sli_closures:
        sid = ce["scope_id"]
        closed_gpu_s = extract_measured_gpu_seconds(ce["payload"])
        if closed_gpu_s is None:
            continue
        att_flags = session_attempt_counts.get(sid, [])
        if att_flags and all(att_flags):
            att_sum = session_attempt_gpu_sum.get(sid, 0.0)
            if abs(att_sum - closed_gpu_s) > 1e-3:
                _add_gap(
                    "session_gpu_reconciliation_mismatch",
                    f"Session {sid} closed GPU ({closed_gpu_s:.4f}s) disagrees with attempt sum ({att_sum:.4f}s); using attempt sum only.",
                    event_id=ce["event_id"],
                )

    measured_gpu_attempts = len(attempt_gpu_by_key)
    measured_gpu_s_lower_bound = sum(attempt_gpu_by_key.values())
    has_any_gpu_meas = measured_gpu_attempts > 0
    all_attempts_gpu_measured = (
        physical_sends > 0 and measured_gpu_attempts == physical_sends and len(unterminated_attempt_keys) == 0
    )

    gpu_bearing_tasks = [t for t in completed_tasks if t.physical_sends > 0]
    fully_measured_tasks = [t for t in gpu_bearing_tasks if t.gpu_complete and t.gpu_seconds is not None]

    mean_task_gpu_s: float | None = (
        sum(t.gpu_seconds for t in fully_measured_tasks if t.gpu_seconds is not None) / len(fully_measured_tasks)
        if fully_measured_tasks
        else None
    )
    mean_task_cost_usd: float | None = (
        (mean_task_gpu_s * rate_usd / 3600.0)
        if (mean_task_gpu_s is not None and rate_usd is not None)
        else None
    )

    if physical_sends == 0:
        total_gpu_s: float | None = 0.0
        total_gpu_h: float | None = 0.0
        total_cost_usd: float | None = 0.0 if rate_usd is not None else None
    elif all_attempts_gpu_measured:
        total_gpu_s = measured_gpu_s_lower_bound
        total_gpu_h = total_gpu_s / 3600.0
        total_cost_usd = (total_gpu_h * rate_usd) if rate_usd is not None else None
    else:
        total_gpu_s = None
        total_gpu_h = None
        total_cost_usd = None
        _add_gap(
            "gpu_partial_coverage",
            f"GPU time measured for {measured_gpu_attempts}/{physical_sends} physical send(s); full cost is unknown.",
            count=physical_sends - measured_gpu_attempts,
        )

    if rate_usd is None and physical_sends > 0:
        _add_gap("gpu_rate_missing", "GPU hourly tariff is not set; USD cost is unknown.")

    # ------------------------------------------------------------------
    # 12. Assemble Structured Overview Sections
    # ------------------------------------------------------------------
    slis_dict: dict[str, Any] = {
        "format_valid_pct": format_valid_pct,
        "format_valid_numerator": valid_num,
        "format_valid_denominator": valid_denom,
        "format_valid_target_pct": VALID_PCT_TARGET,
        "format_valid_budget_pct": VALID_PCT_BUDGET,
        "format_valid_meets_target": (format_valid_pct >= VALID_PCT_TARGET) if format_valid_pct is not None else None,
        "format_valid_incomplete_reasons": sorted(set(format_valid_invalid_reasons)),
        "completed_without_internal_error_pct": completed_without_internal_error_pct,
        "completed_numerator": completed_ok_num,
        "completed_denominator": closed_total,
        "completed_target_pct": COMPLETED_PCT_TARGET,
        "completed_budget_pct": COMPLETED_PCT_BUDGET,
        "completed_meets_target": (
            completed_without_internal_error_pct >= COMPLETED_PCT_TARGET
            if completed_without_internal_error_pct is not None
            else None
        ),
        "completed_incomplete": closure_invalid,
        "unclosed_sessions_count": len(unclosed_session_ids),
        "unclosed_session_ids": unclosed_session_ids,
        "dislikes_count": dislikes_count,
        "feedback_total": feedback_unique_total,
        "dislikes_weekly_budget": DISLIKES_WEEKLY_BUDGET,
        "dislikes_within_budget": (dislikes_count <= DISLIKES_WEEKLY_BUDGET) if dislikes_count is not None else None,
        "dislikes_incomplete": feedback_invalid,
    }

    format_breakdown_dict: dict[str, Any] = {
        "denominator": valid_denom,
        "format_valid_count": valid_num,
        "format_valid_pct": format_valid_pct,
        "fmt_json_fail_count": fmt_json_fail_num,
        "fmt_json_fail_pct": fmt_json_fail_pct,
        "fmt_json_incomplete_reasons": sorted(set(fmt_json_invalid_reasons)),
        "fmt_schema_fail_count": fmt_schema_fail_num,
        "fmt_schema_fail_pct": fmt_schema_fail_pct,
        "fmt_schema_incomplete_reasons": sorted(set(fmt_schema_invalid_reasons)),
        "incomplete": bool(
            format_valid_invalid_reasons or fmt_json_invalid_reasons or fmt_schema_invalid_reasons
        ),
    }

    attempts_and_ttft_dict: dict[str, Any] = {
        "logical_calls": logical_calls,
        "physical_sends": physical_sends,
        "retries": retries_count,
        "replies_received": replies_received,
        "unterminated_attempts": len(unterminated_attempt_keys),
        "missing_start_attempts": len(missing_start_keys),
        "preflight_rejections": preflight_rejections,
        "preflight_rejection_reasons": dict(sorted(preflight_reasons.items())),
        "transport_errors": transport_errors,
        "transport_errors_by_status": dict(sorted(transport_errors_by_status.items())),
        "protocol_errors": protocol_errors,
        "cancelled_attempts": cancelled_attempts,
        "tokens": {
            "prompt_tokens_confirmed": prompt_tokens_sum,
            "completion_tokens_confirmed": completion_tokens_sum,
            "prompt_measured_attempts": prompt_measured_att,
            "completion_measured_attempts": completion_measured_att,
            "both_measured_attempts": both_usage_measured_att,
            "coverage_denominator": physical_sends,
            "coverage_ratio": (both_usage_measured_att / physical_sends) if physical_sends > 0 else None,
            "coverage_label": f"{both_usage_measured_att}/{physical_sends}",
            "total_prompt_tokens": (
                prompt_tokens_sum
                if (prompt_measured_att == physical_sends and len(unterminated_attempt_keys) == 0)
                else None
            ),
            "total_completion_tokens": (
                completion_tokens_sum
                if (completion_measured_att == physical_sends and len(unterminated_attempt_keys) == 0)
                else None
            ),
        },
        "ttft": {
            "unit": "ms",
            "method": "linear_interpolation",
            "p50_ms": ttft_p50_ms,
            "p95_ms": ttft_p95_ms,
            "min_ms": min(ttft_values_ms) if ttft_values_ms else None,
            "max_ms": max(ttft_values_ms) if ttft_values_ms else None,
            "measured_attempts": ttft_measured,
            "denominator_attempts": physical_sends,
            "coverage_ratio": (ttft_measured / physical_sends) if physical_sends > 0 else None,
            "coverage_label": f"{ttft_measured}/{physical_sends}",
            "missing_reasons": dict(sorted(ttft_missing_reasons.items())),
        },
    }

    tools_dict: dict[str, Any] = {
        "started": tools_started_total,
        "finished_executed": tools_finished_executed,
        "errors": tools_errors_total,
        "error_rate_pct": (100.0 * tools_errors_total / tools_finished_executed)
        if tools_finished_executed > 0
        else None,
        "interrupted": tools_interrupted_total,
        "lost": tools_lost_total,
        "rejected": tools_rejected_total,
        "rejected_by_reason": dict(sorted(rejected_by_reason.items())),
        "executor_exceptions": executor_exceptions,
        "ssh_attempts_total": ssh_attempts_total,
        "ssh_attempts_by_outcome": dict(sorted(ssh_attempts_by_outcome.items())),
        "delegations_started": delegations_started,
        "delegations_finished": delegations_finished,
        "delegations_interrupted": delegations_interrupted,
        "agent_runs_total": len(agent_runs_by_key),
        "by_class": by_class_out,
        "handles_summary": handles_summary,
        "errors_by_code_subcode": [
            {"code": code, "subcode": subcode, "count": cnt}
            for (code, subcode), cnt in sorted(
                errors_by_code_subcode.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")
            )
        ],
    }

    escalations_and_outcomes_dict: dict[str, Any] = {
        "resolved_work_tasks": len(work_resolved),
        "work_reject_count": work_reject_count,
        "work_reject_share": (work_reject_count / len(work_resolved)) if work_resolved else None,
        "work_reject_pct": (100.0 * work_reject_count / len(work_resolved)) if work_resolved else None,
        "escalation_count": total_escalations,
        "work_tasks_with_escalation": work_tasks_with_escalation,
        "work_escalation_task_share": (
            work_tasks_with_escalation / len(work_resolved) if work_resolved else None
        ),
        "work_escalation_task_pct": (
            100.0 * work_tasks_with_escalation / len(work_resolved) if work_resolved else None
        ),
        "escalations_by_kind": dict(sorted(escalations_by_kind.items())),
        "work_outcomes_breakdown": dict(sorted(work_outcomes_breakdown.items())),
        "resolved_add_tasks": len(add_resolved),
        "add_deny_count": add_deny_count,
        "add_deny_share": (add_deny_count / len(add_resolved)) if add_resolved else None,
        "add_deny_pct": (100.0 * add_deny_count / len(add_resolved)) if add_resolved else None,
        "add_deny_reasons": dict(sorted(add_deny_reasons.items())),
        "add_outcomes_breakdown": dict(sorted(add_outcomes_breakdown.items())),
        "resolved_preflight_tasks": len(preflight_resolved),
        "preflight_outcomes_breakdown": dict(sorted(preflight_outcomes_breakdown.items())),
        "resolved_delete_tasks": len(delete_resolved),
        "delete_outcomes_breakdown": dict(sorted(delete_outcomes_breakdown.items())),
    }

    steps_dict: dict[str, Any] = {
        "unit": "turns",
        "method": "linear_interpolation",
        "sample_size": len(step_tasks),
        "mean": steps_mean,
        "p50": steps_p50,
        "p95": steps_p95,
        "max": steps_max,
        "distribution": steps_distribution,
        "tail_exemplars": steps_tail_exemplars,
    }

    latencies_dict: dict[str, Any] = {
        "unit": "seconds",
        "method": "linear_interpolation",
        "task_e2e": {
            "sample_size": len(dur_values_s),
            "missing_count": dur_missing_count,
            "min_s": min(dur_values_s) if dur_values_s else None,
            "p50_s": e2e_p50_s,
            "p95_s": e2e_p95_s,
            "max_s": max(dur_values_s) if dur_values_s else None,
        },
        "by_path": by_path_lat,
        "by_outcome": by_outcome_lat,
        "wait_summary": wait_summary,
        "minimal_path": minimal_path_summary,
        "tail_exemplars": latency_tail_exemplars,
        "u_series": {
            "sessions_monotonic": {
                "unit": "seconds",
                "sample_size": len(session_mono_durs_s),
                "missing_count": session_mono_missing,
                "p50_s": compute_percentile(session_mono_durs_s, 0.50),
                "p95_s": compute_percentile(session_mono_durs_s, 0.95),
            },
            "model_physical_attempts": {
                "unit": "seconds",
                "sample_size": len(attempt_elapsed_s_list),
                "p50_s": compute_percentile(attempt_elapsed_s_list, 0.50),
                "p95_s": compute_percentile(attempt_elapsed_s_list, 0.95),
            },
            "model_logical_calls": {
                "unit": "seconds",
                "sample_size": len(logical_durs_s),
                "missing_count": logical_durs_missing,
                "p50_s": compute_percentile(logical_durs_s, 0.50),
                "p95_s": compute_percentile(logical_durs_s, 0.95),
            },
        },
    }

    gpu_and_cost_dict: dict[str, Any] = {
        "currency": "USD",
        "gpu_hourly_rate_usd": rate_usd,
        "measured_attempts": measured_gpu_attempts,
        "total_physical_sends": physical_sends,
        "attempt_coverage_ratio": (measured_gpu_attempts / physical_sends) if physical_sends > 0 else None,
        "attempt_coverage_label": f"{measured_gpu_attempts}/{physical_sends}",
        "fully_measured_tasks": len(fully_measured_tasks),
        "total_gpu_tasks": len(gpu_bearing_tasks),
        "task_coverage_ratio": (
            len(fully_measured_tasks) / len(gpu_bearing_tasks) if gpu_bearing_tasks else None
        ),
        "task_coverage_label": f"{len(fully_measured_tasks)}/{len(gpu_bearing_tasks)}",
        "measured_gpu_seconds_lower_bound": measured_gpu_s_lower_bound if has_any_gpu_meas else (0.0 if physical_sends == 0 else None),
        "measured_gpu_hours_lower_bound": (
            measured_gpu_s_lower_bound / 3600.0
            if has_any_gpu_meas
            else (0.0 if physical_sends == 0 else None)
        ),
        "measured_cost_usd_lower_bound": (
            (measured_gpu_s_lower_bound * rate_usd / 3600.0)
            if (has_any_gpu_meas and rate_usd is not None)
            else (0.0 if (physical_sends == 0 and rate_usd is not None) else None)
        ),
        "total_gpu_seconds": total_gpu_s,
        "total_gpu_hours": total_gpu_h,
        "total_cost_usd": total_cost_usd,
        "mean_task_gpu_seconds": mean_task_gpu_s,
        "mean_task_cost_usd": mean_task_cost_usd,
    }

    sessions_summary_dict: dict[str, Any] = {
        "opened_in_window": len(opened_session_ids),
        "closed_in_window": closed_total,
        "unclosed_count": len(unclosed_session_ids),
        "close_reasons_breakdown": dict(sorted(close_reasons_breakdown.items())),
        "completed_tasks_count": len(completed_tasks),
        "unterminated_tasks_count": len(unterminated_tasks),
        "excluded_contaminated_tasks": excluded_contaminated_tasks,
        "excluded_contaminated_sessions": excluded_contaminated_sessions,
        "excluded_replay_tasks": excluded_replay_tasks,
        "duplicate_events_collapsed": duplicate_events_collapsed,
    }

    filters_dict: dict[str, Any] = {
        "env": env,
        "series": clean_series,
        "build_hash": clean_build,
        "path": norm_path,
        "from_utc": from_norm,
        "to_utc": to_norm,
        "include_eval_mixed": bool(include_eval_mixed),
        "gpu_hourly_rate_usd": rate_usd,
    }

    # Sort requests default descending by observed_at_utc
    completed_tasks.sort(
        key=lambda r: (r.observed_at_utc or "", r.trace_id, r.request_id),
        reverse=True,
    )
    unterminated_tasks.sort(
        key=lambda r: (r.started_at_utc or "", r.trace_id, r.request_id),
        reverse=True,
    )

    return OperatorOverviewReport(
        snapshot_id=eff_snapshot_id,
        captured_at_utc=eff_captured_at,
        env=env,
        filters=filters_dict,
        slis=slis_dict,
        format_breakdown=format_breakdown_dict,
        attempts_and_ttft=attempts_and_ttft_dict,
        tools=tools_dict,
        escalations_and_outcomes=escalations_and_outcomes_dict,
        steps=steps_dict,
        latencies=latencies_dict,
        gpu_and_cost=gpu_and_cost_dict,
        sessions_summary=sessions_summary_dict,
        gaps=tuple(gaps),
        requests=tuple(completed_tasks),
        unterminated_tasks=tuple(unterminated_tasks),
        duplicate_events_collapsed=duplicate_events_collapsed,
        has_conflicts=has_conflicts,
        phoenix_status="disabled_client" if env == "client" else "unconfigured",
    )


def load_operator_snapshot_tables(
    conn: Connection,
    *,
    env: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Load raw journal, validation, request, and wait rows inside one active SQLite read snapshot."""
    existing_tables = {
        str(r[0])
        for r in conn.execute(
            text("SELECT name FROM sqlite_master WHERE type = 'table'")
        ).all()
    }

    events_rows: list[dict[str, Any]] = []
    if "journal_events" in existing_tables:
        je_cols = {
            str(r[1]) for r in conn.execute(text("PRAGMA table_info(journal_events)")).all()
        }
        desired_cols = [
            "event_id",
            "schema_version",
            "env",
            "series_id",
            "scope_kind",
            "scope_id",
            "seq",
            "ts",
            "kind",
            "session_id",
            "operation_id",
            "server_id",
            "role",
            "turn_id",
            "run_id",
            "call_id",
            "parent_call_id",
            "model_call_id",
            "attempt_no",
            "message_id",
            "is_fixture",
            "fixture_ref",
            "trace_id",
            "span_id",
            "request_id",
            "parent_span_id",
            "trace_mode",
            "observed_at_utc",
            "clock_source",
            "duration_ns",
            "duration_reason",
            "sli_excluded",
            "payload",
        ]
        select_exprs = [
            col if col in je_cols else f"NULL AS {col}"
            for col in desired_cols
        ]
        raw_evs = conn.execute(
            text(
                f"SELECT {', '.join(select_exprs)} FROM journal_events "
                "WHERE env = :env ORDER BY scope_kind ASC, scope_id ASC, seq ASC, event_id ASC"
            ),
            {"env": env},
        ).mappings().all()
        events_rows = [dict(r) for r in raw_evs]

    mdv_rows: list[dict[str, Any]] = []
    if "model_dispatch_validations" in existing_tables:
        raw_mdvs = conn.execute(
            text(
                "SELECT scope_kind, scope_id, model_call_id, format_valid, fmt_json, fmt_schema, executed, first_problem, linked_event_id, ts "
                "FROM model_dispatch_validations ORDER BY scope_kind ASC, scope_id ASC, model_call_id ASC"
            )
        ).mappings().all()
        mdv_rows = [dict(r) for r in raw_mdvs]

    req_rows: list[dict[str, Any]] = []
    if "request_records" in existing_tables:
        raw_reqs = conn.execute(
            text("SELECT * FROM request_records WHERE env = :env ORDER BY request_id ASC"),
            {"env": env},
        ).mappings().all()
        req_rows = [dict(r) for r in raw_reqs]

    wait_rows: list[dict[str, Any]] = []
    if "request_waits" in existing_tables:
        raw_waits = conn.execute(
            text("SELECT * FROM request_waits ORDER BY request_id ASC, wait_id ASC")
        ).mappings().all()
        wait_rows = [dict(r) for r in raw_waits]

    return events_rows, mdv_rows, req_rows, wait_rows


def compute_operator_overview(
    engine_or_conn: Engine | Connection,
    *,
    env: str = "client",
    from_utc: datetime | str | None = None,
    to_utc: datetime | str | None = None,
    series_id: str | None = None,
    build_hash: str | None = None,
    path: str | None = None,
    include_eval_mixed: bool = False,
    gpu_hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    close_reasons: Iterable[str] = VALID_CLOSE_REASONS,
    snapshot_id: str | None = None,
    captured_at_utc: str | None = None,
) -> OperatorOverviewReport:
    """Compute O-05 operator overview from SQLite inside ONE consistent read snapshot (05.1)."""
    if env not in VALID_ENVS:
        raise ValueError(f"Unsupported env {env!r}; expected one of {sorted(VALID_ENVS)}.")
    with _use_read_connection(engine_or_conn) as conn:
        eff_captured = captured_at_utc or utc_now_iso()
        events_rows, mdv_rows, req_rows, wait_rows = load_operator_snapshot_tables(conn, env=env)
    return compute_operator_overview_from_events(
        events_rows,
        dispatch_validations=mdv_rows,
        request_records=req_rows,
        request_waits=wait_rows,
        env=env,
        from_utc=from_utc,
        to_utc=to_utc,
        series_id=series_id,
        build_hash=build_hash,
        path=path,
        include_eval_mixed=include_eval_mixed,
        gpu_hourly_rate_usd=gpu_hourly_rate_usd,
        close_reasons=close_reasons,
        snapshot_id=snapshot_id,
        captured_at_utc=eff_captured,
    )


def list_operator_requests(
    engine_or_conn: Engine | Connection,
    *,
    env: str = "client",
    from_utc: datetime | str | None = None,
    to_utc: datetime | str | None = None,
    series_id: str | None = None,
    build_hash: str | None = None,
    path: str | None = None,
    include_eval_mixed: bool = False,
    gpu_hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    include_unterminated: bool = True,
    sort_by: Literal["observed_at_utc", "duration_ns", "steps", "wait_ns", "ttft_ms", "gpu_cost_usd"] = "observed_at_utc",
    sort_dir: Literal["asc", "desc"] = "desc",
    limit: int = 200,
    offset: int = 0,
    snapshot_id: str | None = None,
    captured_at_utc: str | None = None,
) -> tuple[str, str, int, list[OperatorRequestSummary]]:
    """List safe per-task request summaries from a single consistent SQLite read snapshot."""
    if sort_by not in _OPERATOR_REQUEST_SORT_KEYS:
        raise ValueError(f"Unsupported sort_by {sort_by!r}; expected one of {sorted(_OPERATOR_REQUEST_SORT_KEYS)}.")
    if sort_dir not in ("asc", "desc"):
        raise ValueError(f"Unsupported sort_dir {sort_dir!r}; expected 'asc' or 'desc'.")
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000.")
    if offset < 0:
        raise ValueError("offset must be >= 0.")

    overview = compute_operator_overview(
        engine_or_conn,
        env=env,
        from_utc=from_utc,
        to_utc=to_utc,
        series_id=series_id,
        build_hash=build_hash,
        path=path,
        include_eval_mixed=include_eval_mixed,
        gpu_hourly_rate_usd=gpu_hourly_rate_usd,
        snapshot_id=snapshot_id,
        captured_at_utc=captured_at_utc,
    )
    items = list(overview.requests)
    if include_unterminated:
        items.extend(overview.unterminated_tasks)

    reverse = sort_dir == "desc"

    def _sort_key(item: OperatorRequestSummary) -> tuple[int, Any, str, str]:
        if sort_by == "observed_at_utc":
            val: Any = item.observed_at_utc
        elif sort_by == "duration_ns":
            val = item.duration_ns
        elif sort_by == "steps":
            val = item.steps
        elif sort_by == "wait_ns":
            val = item.wait_ns
        elif sort_by == "ttft_ms":
            val = item.ttft_p50_ms
        else:
            val = item.gpu_cost_usd
        # Keep None values always at the bottom regardless of asc/desc.
        if val is None:
            return (1 if not reverse else -1, 0 if sort_by != "observed_at_utc" else "", item.trace_id, item.request_id)
        return (0, val, item.trace_id, item.request_id)

    non_null = [it for it in items if _sort_key(it)[0] == 0]
    nulls = [it for it in items if _sort_key(it)[0] != 0]
    non_null.sort(key=lambda it: (_sort_key(it)[1], it.trace_id, it.request_id), reverse=reverse)
    nulls.sort(key=lambda it: (it.trace_id, it.request_id))
    ordered = non_null + nulls
    total_count = len(ordered)
    page = ordered[offset : offset + limit]
    return overview.snapshot_id, overview.captured_at_utc, total_count, page


def _load_json_list_if_present(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise TypeError(f"{path.name} must contain a JSON array.")
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def compute_operator_overview_from_bundle(
    bundle_dir_or_obj: Path | str | Mapping[str, Any] | Any,
    *,
    env: str | None = None,
    from_utc: datetime | str | None = None,
    to_utc: datetime | str | None = None,
    series_id: str | None = None,
    build_hash: str | None = None,
    path: str | None = None,
    include_eval_mixed: bool = False,
    gpu_hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    close_reasons: Iterable[str] = VALID_CLOSE_REASONS,
    snapshot_id: str | None = None,
    captured_at_utc: str | None = None,
) -> OperatorOverviewReport:
    """Compute O-05 operator overview from an O-04 strict v2 bundle OR U14 ObservationsBundle / dict.

    Supports:
    - O-04 strict v2 directory (``events.json``, ``model_dispatch_validations.json``, ``manifest.json``,
      ``clocks.json``, optional ``request_records.json`` / ``request_waits.json``).
    - U14 ``ObservationsBundle`` directory (``observations.jsonl``, ``manifest.json``,
      optional ``model_dispatch_validations.json`` / ``request_records.json`` / ``request_waits.json``).
    - In-memory ``ObservationsBundle`` instance or plain dict payload.
    Delegates to ``compute_operator_overview_from_events(...)`` for bit-for-bit parity with SQLite!
    """
    from stackhand.app.replay import ObservationsBundle

    events_in: Sequence[Mapping[str, Any] | StoredJournalEvent] = ()
    mdv_in: Sequence[Mapping[str, Any]] = ()
    req_in: Sequence[Mapping[str, Any]] = ()
    wait_in: Sequence[Mapping[str, Any]] = ()
    manifest_schema_ver = 2
    manifest_env: str | None = None
    manifest_hashes: list[str] = []
    clocks_timing: Mapping[str, Any] | None = None

    if isinstance(bundle_dir_or_obj, ObservationsBundle):
        events_in = list(bundle_dir_or_obj.events)
        mdv_in = list(bundle_dir_or_obj.dispatch_validations)
        req_in = list(bundle_dir_or_obj.request_records)
        wait_in = list(bundle_dir_or_obj.request_waits)
        manifest_env = bundle_dir_or_obj.env
        if bundle_dir_or_obj.manifest.build.model_digest:
            manifest_hashes.append(bundle_dir_or_obj.manifest.build.model_digest)

    elif isinstance(bundle_dir_or_obj, Mapping):
        raw_evs = bundle_dir_or_obj.get("events")
        if raw_evs is None:
            raw_evs = bundle_dir_or_obj.get("journal_events", ())
        events_in = list(raw_evs)
        raw_mdvs = bundle_dir_or_obj.get("model_dispatch_validations")
        if raw_mdvs is None:
            raw_mdvs = bundle_dir_or_obj.get("dispatch_validations", ())
        mdv_in = [dict(m) for m in raw_mdvs if isinstance(m, Mapping)]
        req_in = [dict(r) for r in bundle_dir_or_obj.get("request_records", ()) if isinstance(r, Mapping)]
        wait_in = [dict(w) for w in bundle_dir_or_obj.get("request_waits", ()) if isinstance(w, Mapping)]
        manifest_obj = bundle_dir_or_obj.get("manifest")
        if isinstance(manifest_obj, Mapping):
            if isinstance(manifest_obj.get("schema_version"), int):
                manifest_schema_ver = int(manifest_obj["schema_version"])
            if isinstance(manifest_obj.get("env"), str):
                manifest_env = manifest_obj["env"]
            for hkey in ("model_hash", "build_hash", "runtime_tag_digest", "model_digest"):
                hv = manifest_obj.get(hkey)
                if isinstance(hv, str) and hv.strip():
                    manifest_hashes.append(hv.strip())
        clocks_obj = bundle_dir_or_obj.get("clocks")
        if isinstance(clocks_obj, Mapping):
            ot = clocks_obj.get("original_timing")
            clocks_timing = ot if isinstance(ot, Mapping) else clocks_obj

    elif isinstance(bundle_dir_or_obj, (str, Path)):
        root = Path(bundle_dir_or_obj)
        if not root.is_dir():
            raise FileNotFoundError(f"Observations bundle directory not found: {root}")

        manifest_path = root / "manifest.json"
        if manifest_path.is_file():
            m_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(m_raw, Mapping):
                if isinstance(m_raw.get("schema_version"), int):
                    manifest_schema_ver = int(m_raw["schema_version"])
                if isinstance(m_raw.get("env"), str):
                    manifest_env = m_raw["env"]
                for hkey in ("model_hash", "build_hash", "runtime_tag_digest", "model_digest"):
                    hv = m_raw.get(hkey)
                    if isinstance(hv, str) and hv.strip():
                        manifest_hashes.append(hv.strip())
                build_sec = m_raw.get("build")
                if isinstance(build_sec, Mapping):
                    for hkey in ("model_hash", "build_hash", "runtime_tag_digest", "model_digest"):
                        hv = build_sec.get(hkey)
                        if isinstance(hv, str) and hv.strip():
                            manifest_hashes.append(hv.strip())

        events_json_path = root / "events.json"
        obs_jsonl_path = root / "observations.jsonl"
        if events_json_path.is_file():
            events_in = _load_json_list_if_present(events_json_path)
        elif obs_jsonl_path.is_file():
            jsonl_events: list[dict[str, Any]] = []
            for line in obs_jsonl_path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if not stripped:
                    continue
                parsed = json.loads(stripped)
                if isinstance(parsed, Mapping):
                    jsonl_events.append(dict(parsed))
            events_in = jsonl_events
        else:
            raise FileNotFoundError(
                f"Bundle directory {root} must contain events.json or observations.jsonl."
            )

        mdv_in = _load_json_list_if_present(root / "model_dispatch_validations.json")
        if not mdv_in and (root / "dispatch_validations.json").is_file():
            mdv_in = _load_json_list_if_present(root / "dispatch_validations.json")
        req_in = _load_json_list_if_present(root / "request_records.json")
        wait_in = _load_json_list_if_present(root / "request_waits.json")

        clocks_path = root / "clocks.json"
        if clocks_path.is_file():
            c_raw = json.loads(clocks_path.read_text(encoding="utf-8"))
            if isinstance(c_raw, Mapping):
                ot = c_raw.get("original_timing")
                clocks_timing = ot if isinstance(ot, Mapping) else c_raw
    elif hasattr(bundle_dir_or_obj, "events") and hasattr(
        bundle_dir_or_obj, "model_dispatch_validations"
    ):
        # Duck-typed support for O-04 VerifiedReplayBundle without importing observability.replay_bundle.
        events_in = list(bundle_dir_or_obj.events)
        mdv_in = [
            dict(m)
            for m in bundle_dir_or_obj.model_dispatch_validations
            if isinstance(m, Mapping)
        ]
        manifest_obj = getattr(bundle_dir_or_obj, "manifest", None)
        if isinstance(manifest_obj, Mapping):
            if isinstance(manifest_obj.get("schema_version"), int):
                manifest_schema_ver = int(manifest_obj["schema_version"])
            if isinstance(manifest_obj.get("env"), str):
                manifest_env = manifest_obj["env"]
            for hkey in ("model_hash", "build_hash", "runtime_tag_digest", "model_digest"):
                hv = manifest_obj.get(hkey)
                if isinstance(hv, str) and hv.strip():
                    manifest_hashes.append(hv.strip())
        clocks_obj = getattr(bundle_dir_or_obj, "clocks", None)
        if isinstance(clocks_obj, Mapping):
            ot = clocks_obj.get("original_timing")
            clocks_timing = ot if isinstance(ot, Mapping) else clocks_obj
    else:
        raise TypeError(
            "bundle_dir_or_obj must be a Path/str directory, ObservationsBundle, VerifiedReplayBundle, or Mapping."
        )

    effective_env = env or manifest_env or "eval"
    return compute_operator_overview_from_events(
        events_in,
        dispatch_validations=mdv_in,
        request_records=req_in,
        request_waits=wait_in,
        env=effective_env,
        from_utc=from_utc,
        to_utc=to_utc,
        series_id=series_id,
        build_hash=build_hash,
        path=path,
        include_eval_mixed=include_eval_mixed,
        gpu_hourly_rate_usd=gpu_hourly_rate_usd,
        close_reasons=close_reasons,
        snapshot_id=snapshot_id,
        captured_at_utc=captured_at_utc,
        default_schema_version=manifest_schema_ver,
        clocks_timing=clocks_timing,
        manifest_build_hashes=manifest_hashes,
    )


# Backwards-compatible private aliases for existing tests/callers (BK-05).
_classify_tool_name = classify_tool_name
_coerce_binary_flag = coerce_binary_flag
_extract_measured_gpu_seconds = extract_measured_gpu_seconds
_extract_ttft_ns = extract_ttft_ns
_extract_usage_counts = extract_usage_counts
_infer_task_path = infer_task_path
_is_non_neg_int = is_non_neg_int
_normalize_raw_event = normalize_raw_event
_resolve_event_utc = resolve_event_utc


__all__ = [
    "COMPLETED_PCT_BUDGET",
    "COMPLETED_PCT_TARGET",
    "DISLIKES_WEEKLY_BUDGET",
    "MINIMAL_PATH_P95_BUDGET_S",
    "SLI_SERIES_SQL_QUERY",
    "VALID_OPERATOR_PATHS",
    "VALID_PCT_BUDGET",
    "VALID_PCT_TARGET",
    "LatencyReport",
    "LatencySeriesStats",
    "OperatorGap",
    "OperatorOverviewReport",
    "OperatorRequestSummary",
    "ResourceReport",
    "RoleInputLengthStats",
    "SessionGpuCost",
    "SliReport",
    "classify_tool_name",
    "coerce_binary_flag",
    "compute_latency_stats",
    "compute_operator_overview",
    "compute_operator_overview_from_bundle",
    "compute_operator_overview_from_events",
    "compute_percentile",
    "compute_resource_stats",
    "compute_sli_report",
    "extract_measured_gpu_seconds",
    "extract_ttft_ns",
    "extract_usage_counts",
    "infer_task_path",
    "is_non_neg_int",
    "list_operator_requests",
    "load_operator_snapshot_tables",
    "normalize_raw_event",
    "resolve_event_utc",
]

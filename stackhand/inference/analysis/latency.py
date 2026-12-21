"""Deterministic R-7 percentiles and I11 latency/path metrics (Subsystem B)."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from ._common import (
    ATTEMPT_TIMEOUT_S,
    MINIMAL_PATH_LOGICAL_CALLS,
    MINIMAL_PATH_P95_BUDGET_S,
    PERCENTILE_METHOD,
    PERCENTILE_METHOD_DESCRIPTION,
    TYPICAL_PATH_MAX_CALLS,
    TYPICAL_PATH_MIN_CALLS,
    _is_non_neg_number,
    _parse_utc_datetime,
)
from .events import BaselineEvent, deduplicate_events, normalize_baseline_event


def compute_percentile(values: Sequence[float], q: float) -> float | None:
    """Compute quantile ``q`` in ``[0.0, 1.0]`` via deterministic R-7 linear interpolation.

    Exact parity with ``stackhand.app.metrics.compute_percentile``.
    """
    if isinstance(q, bool) or not isinstance(q, (int, float)) or not (0.0 <= float(q) <= 1.0):
        raise ValueError(f"Quantile q must be in [0.0, 1.0], got {q!r}.")
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    n = len(ordered)
    if n == 1:
        return ordered[0]
    pos = (n - 1) * float(q)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] + frac * (ordered[hi] - ordered[lo])


@dataclass(frozen=True)
class LatencyInterval:
    """Explicit latency interval (start/end UTC timestamps or direct duration_s) with provenance."""

    key: str
    start_ts: str | None = None
    end_ts: str | None = None
    duration_s: float | None = None
    user_wait_s: float = 0.0
    is_fixture: bool = False
    missing_reason: str | None = None
    provenance: dict[str, Any] = field(default_factory=dict)

    def resolve_duration_s(self) -> tuple[float | None, str | None]:
        """Return ``(duration_s, missing_reason)`` without fabricating missing ends."""
        if self.duration_s is not None:
            if _is_non_neg_number(self.duration_s):
                return float(self.duration_s), None
            return None, self.missing_reason or "invalid_negative_or_nonfinite_duration"
        if self.start_ts is None:
            return None, self.missing_reason or "missing_start_timestamp"
        if self.end_ts is None:
            return None, self.missing_reason or "missing_end_timestamp"
        try:
            delta = (_parse_utc_datetime(self.end_ts) - _parse_utc_datetime(self.start_ts)).total_seconds()
        except ValueError:
            return None, self.missing_reason or "invalid_timestamp_format"
        if delta < 0.0:
            return None, self.missing_reason or "negative_interval_duration"
        return delta, None


@dataclass(frozen=True)
class IncompleteInterval:
    """Recorded incomplete/missing-end interval explicitly surfaced in I11 reports."""

    key: str
    reason: str
    start_ts: str | None = None
    end_ts: str | None = None
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LatencySeriesSummary:
    """Reproducible P50/P95 latency statistics over complete intervals with explicit incompletes."""

    name: str
    unit: str
    method: str
    method_description: str
    observation_unit: str
    retry_handling: str
    sample_size: int
    complete_count: int
    incomplete_count: int
    excluded_fixture_count: int
    total_observed: int
    min_s: float | None
    p50_s: float | None
    p95_s: float | None
    max_s: float | None
    mean_s: float | None
    budget_p95_s: float | None
    within_budget: bool | None
    coverage_complete: bool
    values_s: tuple[float, ...]
    incomplete_intervals: tuple[IncompleteInterval, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "unit": self.unit,
            "method": self.method,
            "method_description": self.method_description,
            "observation_unit": self.observation_unit,
            "retry_handling": self.retry_handling,
            "sample_size": self.sample_size,
            "complete_count": self.complete_count,
            "incomplete_count": self.incomplete_count,
            "excluded_fixture_count": self.excluded_fixture_count,
            "total_observed": self.total_observed,
            "min_s": self.min_s,
            "p50_s": self.p50_s,
            "p95_s": self.p95_s,
            "max_s": self.max_s,
            "mean_s": self.mean_s,
            "budget_p95_s": self.budget_p95_s,
            "within_budget": self.within_budget,
            "coverage_complete": self.coverage_complete,
            "values_s": list(self.values_s),
            "incomplete_intervals": [inc.to_dict() for inc in self.incomplete_intervals],
        }


@dataclass(frozen=True)
class SessionTimingRecord:
    """Per-session total duration and explicit multi-turn user wait breakdown."""

    session_id: str
    open_ts: str | None
    close_ts: str | None
    total_duration_s: float | None
    user_wait_seconds: float
    active_processing_seconds: float | None
    user_wait_segments: int
    complete: bool
    missing_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BaselineLatencyReport:
    """Complete I11 latency report separating attempts, logical calls, minimal/typical paths & sessions."""

    model_attempts: LatencySeriesSummary
    model_logical_calls: LatencySeriesSummary
    minimal_path: LatencySeriesSummary
    typical_path: LatencySeriesSummary
    sessions: LatencySeriesSummary
    user_wait: LatencySeriesSummary
    session_timings: tuple[SessionTimingRecord, ...]
    minimal_path_p95_budget_s: float = MINIMAL_PATH_P95_BUDGET_S
    attempt_timeout_s: float = ATTEMPT_TIMEOUT_S
    percentile_method: str = PERCENTILE_METHOD
    unit: str = "seconds"

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit": self.unit,
            "percentile_method": self.percentile_method,
            "minimal_path_p95_budget_s": self.minimal_path_p95_budget_s,
            "attempt_timeout_s": self.attempt_timeout_s,
            "model_attempts": self.model_attempts.to_dict(),
            "model_logical_calls": self.model_logical_calls.to_dict(),
            "minimal_path": self.minimal_path.to_dict(),
            "typical_path": self.typical_path.to_dict(),
            "sessions": self.sessions.to_dict(),
            "user_wait": self.user_wait.to_dict(),
            "session_timings": [s.to_dict() for s in self.session_timings],
        }


def summarize_latency_series(
    intervals: Sequence[LatencyInterval],
    *,
    name: str,
    observation_unit: str,
    retry_handling: str,
    budget_p95_s: float | None = None,
    excluded_fixture_count: int = 0,
) -> LatencySeriesSummary:
    """Compute reproducible P50/P95 statistics over complete intervals while listing incompletes."""
    complete_vals: list[float] = []
    incompletes: list[IncompleteInterval] = []
    fixture_excluded = excluded_fixture_count

    for iv in intervals:
        if iv.is_fixture:
            fixture_excluded += 1
            continue
        dur, reason = iv.resolve_duration_s()
        if dur is None:
            incompletes.append(
                IncompleteInterval(
                    key=iv.key,
                    reason=reason or "incomplete_interval",
                    start_ts=iv.start_ts,
                    end_ts=iv.end_ts,
                    provenance=dict(iv.provenance),
                )
            )
        else:
            complete_vals.append(dur)

    ordered = tuple(sorted(complete_vals))
    p50 = compute_percentile(ordered, 0.50)
    p95 = compute_percentile(ordered, 0.95)
    mean_s = (sum(ordered) / len(ordered)) if ordered else None
    within: bool | None = None
    if budget_p95_s is not None and p95 is not None:
        within = round(p95, 12) <= round(float(budget_p95_s), 12)

    return LatencySeriesSummary(
        name=name,
        unit="seconds",
        method=PERCENTILE_METHOD,
        method_description=PERCENTILE_METHOD_DESCRIPTION,
        observation_unit=observation_unit,
        retry_handling=retry_handling,
        sample_size=len(ordered),
        complete_count=len(ordered),
        incomplete_count=len(incompletes),
        excluded_fixture_count=fixture_excluded,
        total_observed=len(ordered) + len(incompletes),
        min_s=ordered[0] if ordered else None,
        p50_s=p50,
        p95_s=p95,
        max_s=ordered[-1] if ordered else None,
        mean_s=mean_s,
        budget_p95_s=float(budget_p95_s) if budget_p95_s is not None else None,
        within_budget=within,
        coverage_complete=(len(incompletes) == 0 and len(ordered) > 0),
        values_s=ordered,
        incomplete_intervals=tuple(incompletes),
    )


def _extract_journal_latency_intervals(
    events: Sequence[BaselineEvent],
) -> tuple[
    list[LatencyInterval],
    list[LatencyInterval],
    list[LatencyInterval],
    list[LatencyInterval],
    list[LatencyInterval],
    list[LatencyInterval],
    list[SessionTimingRecord],
]:
    """Extract attempt, logical-call, minimal-path, typical-path, session, and user-wait intervals."""
    dedup = deduplicate_events(events)
    unique_events = dedup.events

    # 1. Physical attempts and logical calls
    started_by_attempt: dict[tuple[str, str, str, int], BaselineEvent] = {}
    finished_by_attempt: dict[tuple[str, str, str, int], BaselineEvent] = {}

    for ev in unique_events:
        if ev.kind == "model.started":
            mc = ev.model_call_id or ev.event_id
            att = ev.attempt_no if ev.attempt_no is not None else 1
            started_by_attempt[(ev.scope_kind, ev.scope_id, mc, att)] = ev
        elif ev.kind == "model.finished":
            mc = ev.model_call_id or ev.event_id
            att = ev.attempt_no if ev.attempt_no is not None else 1
            finished_by_attempt[(ev.scope_kind, ev.scope_id, mc, att)] = ev

    all_attempt_keys = sorted(set(started_by_attempt.keys()) | set(finished_by_attempt.keys()))
    attempt_intervals: list[LatencyInterval] = []
    logical_groups: dict[tuple[str, str, str], list[tuple[float | None, bool, str | None, dict[str, Any]]]] = defaultdict(list)

    for akey in all_attempt_keys:
        scope_kind, scope_id, mc_id, att_no = akey
        se = started_by_attempt.get(akey)
        fe = finished_by_attempt.get(akey)
        is_fix = bool((fe.is_fixture if fe is not None else False) or (se.is_fixture if se is not None else False))
        ref_ev = fe if fe is not None else se
        prov = {
            "scope_kind": scope_kind,
            "scope_id": scope_id,
            "model_call_id": mc_id,
            "attempt_no": att_no,
            "event_id": ref_ev.event_id if ref_ev is not None else None,
            "test_id": ref_ev.test_id if ref_ev is not None else None,
            "variant": ref_ev.variant if ref_ev is not None else None,
            "repeat": ref_ev.repeat if ref_ev is not None else None,
        }
        if fe is None:
            attempt_intervals.append(
                LatencyInterval(
                    key=f"{scope_kind}:{scope_id}:{mc_id}:a{att_no}",
                    start_ts=se.ts if se is not None else None,
                    end_ts=None,
                    duration_s=None,
                    is_fixture=is_fix,
                    missing_reason="missing_model_finished",
                    provenance=prov,
                )
            )
            logical_groups[(scope_kind, scope_id, mc_id)].append((None, is_fix, "missing_model_finished", prov))
        else:
            elapsed_raw = fe.payload.get("elapsed_ns")
            if _is_non_neg_number(elapsed_raw):
                sec = float(elapsed_raw) / 1e9
                attempt_intervals.append(
                    LatencyInterval(
                        key=f"{scope_kind}:{scope_id}:{mc_id}:a{att_no}",
                        start_ts=se.ts if se is not None else None,
                        end_ts=fe.ts,
                        duration_s=sec,
                        is_fixture=is_fix,
                        provenance=prov,
                    )
                )
                logical_groups[(scope_kind, scope_id, mc_id)].append((sec, is_fix, None, prov))
            else:
                attempt_intervals.append(
                    LatencyInterval(
                        key=f"{scope_kind}:{scope_id}:{mc_id}:a{att_no}",
                        start_ts=se.ts if se is not None else None,
                        end_ts=fe.ts,
                        duration_s=None,
                        is_fixture=is_fix,
                        missing_reason="missing_elapsed_ns",
                        provenance=prov,
                    )
                )
                logical_groups[(scope_kind, scope_id, mc_id)].append((None, is_fix, "missing_elapsed_ns", prov))

    logical_intervals: list[LatencyInterval] = []
    for lkey in sorted(logical_groups.keys()):
        parts = logical_groups[lkey]
        is_fix = any(p[1] for p in parts)
        if any(p[0] is None for p in parts):
            reason = next((p[2] for p in parts if p[2] is not None), "incomplete_logical_call")
            logical_intervals.append(
                LatencyInterval(
                    key=f"{lkey[0]}:{lkey[1]}:{lkey[2]}",
                    duration_s=None,
                    is_fixture=is_fix,
                    missing_reason=reason,
                    provenance=parts[0][3],
                )
            )
        else:
            logical_intervals.append(
                LatencyInterval(
                    key=f"{lkey[0]}:{lkey[1]}:{lkey[2]}",
                    duration_s=sum(float(p[0]) for p in parts if p[0] is not None),
                    is_fixture=is_fix,
                    provenance=parts[0][3],
                )
            )

    # 2. Group events by session scope for sessions, user_wait, minimal_path & typical_path
    by_session: dict[str, list[BaselineEvent]] = defaultdict(list)
    for ev in unique_events:
        if ev.scope_kind == "session":
            by_session[ev.scope_id].append(ev)

    session_intervals: list[LatencyInterval] = []
    user_wait_intervals: list[LatencyInterval] = []
    session_timings: list[SessionTimingRecord] = []
    minimal_intervals: list[LatencyInterval] = []
    typical_intervals: list[LatencyInterval] = []

    for sid in sorted(by_session.keys()):
        sevs = sorted(by_session[sid], key=lambda e: (e.seq, e.event_id))
        model_evs_in_session = [e for e in sevs if e.kind in ("model.started", "model.finished")]
        session_is_scripted = bool(model_evs_in_session) and all(e.is_fixture for e in model_evs_in_session)

        opened_ev = next((e for e in sevs if e.kind == "session.opened"), None)
        closed_ev = next((e for e in sevs if e.kind == "session.closed"), None)
        session_mode = opened_ev.payload.get("mode") if opened_ev is not None else None

        # Multi-turn user wait segments: time between assistant message/question/card and next user message
        wait_total_s = 0.0
        wait_segments = 0
        last_system_wait_ts: str | None = None
        for ev in sevs:
            if ev.kind == "message":
                pub_kind = ev.payload.get("public_kind", "message")
                speaker = ev.payload.get("speaker")
                if pub_kind in ("question", "card") or (pub_kind == "message" and speaker == "assistant"):
                    if ev.ts is not None:
                        last_system_wait_ts = ev.ts
                elif pub_kind == "message" and speaker == "user":
                    if last_system_wait_ts is not None and ev.ts is not None:
                        try:
                            gap = (_parse_utc_datetime(ev.ts) - _parse_utc_datetime(last_system_wait_ts)).total_seconds()
                        except ValueError:
                            gap = -1.0
                        if gap >= 0.0:
                            wait_total_s += gap
                            wait_segments += 1
                            user_wait_intervals.append(
                                LatencyInterval(
                                    key=f"session:{sid}:wait:{wait_segments}",
                                    start_ts=last_system_wait_ts,
                                    end_ts=ev.ts,
                                    duration_s=gap,
                                    is_fixture=session_is_scripted,
                                    provenance={"scope_id": sid, "segment": wait_segments},
                                )
                            )
                    last_system_wait_ts = None

        if opened_ev is not None or closed_ev is not None:
            open_ts = opened_ev.ts if opened_ev is not None else None
            close_ts = closed_ev.ts if closed_ev is not None else None
            missing_reason: str | None = None
            total_s: float | None = None
            if opened_ev is None:
                missing_reason = "missing_session_opened"
            elif closed_ev is None:
                missing_reason = "missing_session_closed"
            elif open_ts is None or close_ts is None:
                missing_reason = "missing_session_timestamp"
            else:
                try:
                    delta = (_parse_utc_datetime(close_ts) - _parse_utc_datetime(open_ts)).total_seconds()
                    if delta < 0.0:
                        missing_reason = "negative_session_duration"
                    else:
                        total_s = delta
                except ValueError:
                    missing_reason = "invalid_session_timestamp"

            session_intervals.append(
                LatencyInterval(
                    key=f"session:{sid}",
                    start_ts=open_ts,
                    end_ts=close_ts,
                    duration_s=total_s,
                    user_wait_s=wait_total_s,
                    is_fixture=session_is_scripted,
                    missing_reason=missing_reason,
                    provenance={"scope_id": sid, "mode": session_mode},
                )
            )
            if not session_is_scripted:
                active_s = max(0.0, total_s - wait_total_s) if total_s is not None else None
                session_timings.append(
                    SessionTimingRecord(
                        session_id=sid,
                        open_ts=open_ts,
                        close_ts=close_ts,
                        total_duration_s=total_s,
                        user_wait_seconds=wait_total_s,
                        active_processing_seconds=active_s,
                        user_wait_segments=wait_segments,
                        complete=(total_s is not None),
                        missing_reason=missing_reason,
                    )
                )

        # Work-path segmentation (user prompt -> assistant answer)
        if session_mode not in (None, "work"):
            continue
        user_indices = [
            idx
            for idx, ev in enumerate(sevs)
            if ev.kind == "message"
            and ev.payload.get("public_kind", "message") == "message"
            and ev.payload.get("speaker") == "user"
        ]
        for pos, start_idx in enumerate(user_indices):
            end_idx = user_indices[pos + 1] if pos + 1 < len(user_indices) else len(sevs)
            segment = sevs[start_idx:end_idx]
            prompt_ev = segment[0]
            answer_idx: int | None = None
            for seg_i in range(1, len(segment)):
                cand_ev = segment[seg_i]
                if (
                    cand_ev.kind == "message"
                    and cand_ev.payload.get("public_kind", "message") == "message"
                    and cand_ev.payload.get("speaker") == "assistant"
                ):
                    answer_idx = seg_i
                    break

            turn_events = segment[: answer_idx + 1] if answer_idx is not None else segment
            model_finished = [e for e in turn_events if e.kind == "model.finished"]
            turn_is_scripted = bool(model_finished) and any(e.is_fixture for e in model_finished)

            question_count = sum(
                1 for e in turn_events if e.kind == "message" and e.payload.get("public_kind") == "question"
            )
            agent_runs = sum(1 for e in turn_events if e.kind == "agent.started")
            handle_reads = sum(
                1
                for e in turn_events
                if e.kind == "tool.finished"
                and isinstance(e.payload.get("name"), str)
                and "." in str(e.payload["name"])
            )
            logical_ids = {e.model_call_id or e.event_id for e in model_finished}
            ok_logical_ids = {
                e.model_call_id or e.event_id
                for e in model_finished
                if e.payload.get("status") == "ok"
            }

            is_minimal = (
                question_count == 0
                and agent_runs == 1
                and handle_reads == 1
                and len(logical_ids) == MINIMAL_PATH_LOGICAL_CALLS
                and len(ok_logical_ids) == MINIMAL_PATH_LOGICAL_CALLS
            )
            is_typical = (
                question_count == 0
                and not is_minimal
                and TYPICAL_PATH_MIN_CALLS <= len(logical_ids) <= TYPICAL_PATH_MAX_CALLS
                and len(ok_logical_ids) == len(logical_ids)
            )
            # Also detect explicit path_kind hints on prompt payload when testing incomplete paths
            path_hint = prompt_ev.payload.get("path_kind")
            if not is_minimal and path_hint == "minimal":
                is_minimal = True
            elif not is_typical and path_hint == "typical":
                is_typical = True

            if not is_minimal and not is_typical:
                continue

            answer_ev = segment[answer_idx] if answer_idx is not None else None
            iv = LatencyInterval(
                key=f"session:{sid}:turn:{pos + 1}",
                start_ts=prompt_ev.ts,
                end_ts=answer_ev.ts if answer_ev is not None else None,
                is_fixture=turn_is_scripted,
                missing_reason=None if answer_ev is not None else "missing_assistant_reply",
                provenance={
                    "scope_id": sid,
                    "turn_index": pos + 1,
                    "agent_runs": agent_runs,
                    "handle_reads": handle_reads,
                    "logical_model_calls": len(logical_ids),
                    "question_count": question_count,
                },
            )
            if is_minimal:
                minimal_intervals.append(iv)
            else:
                typical_intervals.append(iv)

    return (
        attempt_intervals,
        logical_intervals,
        minimal_intervals,
        typical_intervals,
        session_intervals,
        user_wait_intervals,
        session_timings,
    )


def compute_baseline_latency(
    events: Sequence[Any] = (),
    *,
    attempt_intervals: Sequence[LatencyInterval] | None = None,
    logical_call_intervals: Sequence[LatencyInterval] | None = None,
    minimal_intervals: Sequence[LatencyInterval] | None = None,
    typical_intervals: Sequence[LatencyInterval] | None = None,
    session_intervals: Sequence[LatencyInterval] | None = None,
    user_wait_intervals: Sequence[LatencyInterval] | None = None,
    minimal_path_p95_budget_s: float = MINIMAL_PATH_P95_BUDGET_S,
    attempt_timeout_s: float = ATTEMPT_TIMEOUT_S,
) -> BaselineLatencyReport:
    """Compute I11 P50/P95 latency series across attempts, minimal/typical paths, sessions & user wait."""
    if (
        isinstance(minimal_path_p95_budget_s, bool)
        or not math.isfinite(float(minimal_path_p95_budget_s))
        or float(minimal_path_p95_budget_s) <= 0.0
    ):
        raise ValueError("minimal_path_p95_budget_s must be a positive finite number.")
    if (
        isinstance(attempt_timeout_s, bool)
        or not math.isfinite(float(attempt_timeout_s))
        or float(attempt_timeout_s) <= 0.0
    ):
        raise ValueError("attempt_timeout_s must be a positive finite number.")

    norm_events = [normalize_baseline_event(ev, default_index=i) for i, ev in enumerate(events)]
    (
        ev_attempts,
        ev_logical,
        ev_minimal,
        ev_typical,
        ev_sessions,
        ev_user_wait,
        ev_session_timings,
    ) = _extract_journal_latency_intervals(norm_events)

    eff_attempts = list(attempt_intervals) if attempt_intervals is not None else ev_attempts
    eff_logical = list(logical_call_intervals) if logical_call_intervals is not None else ev_logical
    eff_minimal = list(minimal_intervals) if minimal_intervals is not None else ev_minimal
    eff_typical = list(typical_intervals) if typical_intervals is not None else ev_typical
    eff_sessions = list(session_intervals) if session_intervals is not None else ev_sessions
    eff_user_wait = list(user_wait_intervals) if user_wait_intervals is not None else ev_user_wait

    # Build session_timings from explicit session_intervals if caller passed them directly
    timings = list(ev_session_timings)
    if session_intervals is not None:
        timings = []
        for iv in session_intervals:
            if iv.is_fixture:
                continue
            dur, reason = iv.resolve_duration_s()
            active = max(0.0, dur - iv.user_wait_s) if dur is not None else None
            timings.append(
                SessionTimingRecord(
                    session_id=iv.key,
                    open_ts=iv.start_ts,
                    close_ts=iv.end_ts,
                    total_duration_s=dur,
                    user_wait_seconds=iv.user_wait_s,
                    active_processing_seconds=active,
                    user_wait_segments=1 if iv.user_wait_s > 0.0 else 0,
                    complete=(dur is not None),
                    missing_reason=reason,
                )
            )
            if user_wait_intervals is None and iv.user_wait_s > 0.0:
                eff_user_wait.append(
                    LatencyInterval(
                        key=f"{iv.key}:user_wait",
                        duration_s=iv.user_wait_s,
                        is_fixture=iv.is_fixture,
                        provenance={"session": iv.key},
                    )
                )

    return BaselineLatencyReport(
        model_attempts=summarize_latency_series(
            eff_attempts,
            name="model_attempts",
            observation_unit="physical_attempt_elapsed_ns",
            retry_handling="each_physical_attempt_separate",
            budget_p95_s=None,
        ),
        model_logical_calls=summarize_latency_series(
            eff_logical,
            name="model_logical_calls",
            observation_unit="logical_model_call",
            retry_handling="sum_attempts_per_model_call_id",
            budget_p95_s=None,
        ),
        minimal_path=summarize_latency_series(
            eff_minimal,
            name="minimal_path",
            observation_unit="minimal_work_turn_prompt_to_reply_4_calls",
            retry_handling="included_within_prompt_to_reply_wall_time",
            budget_p95_s=float(minimal_path_p95_budget_s),
        ),
        typical_path=summarize_latency_series(
            eff_typical,
            name="typical_path",
            observation_unit="typical_work_turn_prompt_to_reply_5_to_7_calls",
            retry_handling="included_within_prompt_to_reply_wall_time",
            budget_p95_s=None,
        ),
        sessions=summarize_latency_series(
            eff_sessions,
            name="sessions",
            observation_unit="session_open_to_close",
            retry_handling="includes_user_wait_tracked_separately",
            budget_p95_s=None,
        ),
        user_wait=summarize_latency_series(
            eff_user_wait,
            name="user_wait",
            observation_unit="multi_turn_user_wait_segment",
            retry_handling="not_applicable",
            budget_p95_s=None,
        ),
        session_timings=tuple(timings),
        minimal_path_p95_budget_s=float(minimal_path_p95_budget_s),
        attempt_timeout_s=float(attempt_timeout_s),
    )


__all__ = [
    "MINIMAL_PATH_LOGICAL_CALLS",
    "MINIMAL_PATH_P95_BUDGET_S",
    "PERCENTILE_METHOD",
    "PERCENTILE_METHOD_DESCRIPTION",
    "TYPICAL_PATH_MAX_CALLS",
    "TYPICAL_PATH_MIN_CALLS",
    "BaselineLatencyReport",
    "IncompleteInterval",
    "LatencyInterval",
    "LatencySeriesSummary",
    "SessionTimingRecord",
    "compute_baseline_latency",
    "compute_percentile",
    "summarize_latency_series",
]

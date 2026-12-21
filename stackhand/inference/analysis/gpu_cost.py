"""I11/I12 GPU occupancy and cost calculator (Invariant 6 + RD-003, Subsystem C)."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

from ._common import (
    _CANONICAL_POS_INT_STR_RE,
    _GPU_CATEGORIES,
    _GPU_FIELD_UNITS,
    _GPU_INT_NS_FIELDS,
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_GPU_RATE_CURRENCY,
    DEFAULT_GPU_RATE_SOURCE,
    _is_non_neg_int,
    _is_non_neg_number,
    _is_strict_non_neg_int,
    _is_strict_pos_int,
    _optional_str,
)
from .events import (
    BaselineEvent,
    deduplicate_events,
    physical_attempt_key,
)


@dataclass(frozen=True)
class GpuMeasurementObservation:
    """Single attempt's measured GPU occupancy + separate Ollama engine durations."""

    key: str
    gpu_seconds: float | None = None
    gpu_measurement_source: str | None = None
    gpu_missing_reason: str | None = None
    elapsed_ns: int | None = None
    prompt_eval_duration_ns: int | None = None
    eval_duration_ns: int | None = None
    load_duration_ns: int | None = None
    total_duration_ns: int | None = None
    is_fixture: bool = False
    gpu_ns: int | None = None
    attempt_key: str | None = None
    attempt_id: str | None = None
    scope_kind: str | None = None
    scope_id: str | None = None
    model_call_id: str | None = None
    attempt_no: int | None = None
    category: str = "planned"
    role: str | None = None
    repeat: int | None = None
    complete: bool | None = None
    missing_reason: str | None = None
    orphan_finished: bool = False

    def __post_init__(self) -> None:
        if self.category not in _GPU_CATEGORIES:
            raise ValueError(
                f"Unsupported GPU observation category {self.category!r}; "
                f"expected one of {sorted(_GPU_CATEGORIES)}"
            )
        if self.repeat is not None and not _is_strict_pos_int(self.repeat):
            raise ValueError(
                f"GpuMeasurementObservation.repeat must be a positive int or None, got {self.repeat!r}"
            )
        if self.complete is not None and type(self.complete) is not bool:
            raise TypeError(
                f"GpuMeasurementObservation.complete must be bool or None, got {type(self.complete).__name__}"
            )
        if self.attempt_key is None:
            if self.scope_kind and self.scope_id and self.model_call_id:
                derived_key = (
                    f"{self.scope_kind}:{self.scope_id}:{self.model_call_id}:a{self.attempt_no or 1}"
                )
            else:
                derived_key = self.key
            object.__setattr__(self, "attempt_key", derived_key)

        gpu_ns = self.gpu_ns
        gpu_s = self.gpu_seconds
        if gpu_ns is not None:
            if not _is_strict_non_neg_int(gpu_ns):
                raise ValueError(
                    f"GpuMeasurementObservation.gpu_ns must be a non-negative int or None, got {gpu_ns!r}"
                )
            if gpu_s is None:
                gpu_s = float(gpu_ns) / 1e9
                object.__setattr__(self, "gpu_seconds", gpu_s)
        elif gpu_s is not None and _is_non_neg_number(gpu_s):
            gpu_ns = round(float(gpu_s) * 1e9)
            object.__setattr__(self, "gpu_ns", gpu_ns)

        eff_missing = self.missing_reason if self.missing_reason is not None else self.gpu_missing_reason
        if eff_missing is not None:
            object.__setattr__(self, "missing_reason", eff_missing)
            object.__setattr__(self, "gpu_missing_reason", eff_missing)

        if self.complete is None:
            inferred_complete = (
                not self.is_fixture
                and gpu_s is not None
                and _is_non_neg_number(gpu_s)
            )
            object.__setattr__(self, "complete", inferred_complete)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EngineDurationSummary:
    """Separately reported Ollama engine durations — strictly NOT a GPU occupancy substitute."""

    total_attempts: int
    compute_covered_attempts: int
    load_covered_attempts: int
    total_duration_covered_attempts: int
    engine_compute_seconds: float | None
    known_engine_compute_seconds: float
    engine_load_seconds: float | None
    known_engine_load_seconds: float
    engine_total_seconds: float | None
    known_engine_total_seconds: float
    is_gpu_occupancy_substitute: Literal[False] = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GpuCostReport:
    """Measured GPU occupancy and cost report enforcing Invariant 6 honesty & RD-003 tariffing."""

    total_attempts: int
    measured_count: int
    missing_count: int
    excluded_fixture_count: int
    coverage_complete: bool
    coverage_label: str
    gpu_measurement_source: str | None
    observed_gpu_sources: tuple[str, ...]
    gpu_source_uniform: bool
    known_gpu_seconds: float
    total_gpu_seconds: float | None
    total_gpu_hours: float | None
    hourly_rate_usd: float | None
    currency: str
    rate_source: str | None
    known_cost_usd: float | None
    total_cost_usd: float | None
    cost_status: Literal[
        "complete",
        "missing_tariff",
        "incomplete_gpu_measurements",
        "mixed_gpu_sources",
        "no_observations",
    ]
    missing_reasons: tuple[str, ...]
    engine_durations: EngineDurationSummary

    @property
    def covered_count(self) -> int:
        return self.measured_count

    @property
    def total_count(self) -> int:
        return self.total_attempts

    @property
    def coverage(self) -> float | None:
        return (self.measured_count / self.total_attempts) if self.total_attempts > 0 else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_attempts": self.total_attempts,
            "measured_count": self.measured_count,
            "missing_count": self.missing_count,
            "covered_count": self.covered_count,
            "total_count": self.total_count,
            "coverage": self.coverage,
            "excluded_fixture_count": self.excluded_fixture_count,
            "coverage_complete": self.coverage_complete,
            "coverage_label": self.coverage_label,
            "gpu_measurement_source": self.gpu_measurement_source,
            "observed_gpu_sources": list(self.observed_gpu_sources),
            "gpu_source_uniform": self.gpu_source_uniform,
            "known_gpu_seconds": self.known_gpu_seconds,
            "total_gpu_seconds": self.total_gpu_seconds,
            "total_gpu_hours": self.total_gpu_hours,
            "hourly_rate_usd": self.hourly_rate_usd,
            "currency": self.currency,
            "rate_source": self.rate_source,
            "known_cost_usd": self.known_cost_usd,
            "total_cost_usd": self.total_cost_usd,
            "cost_status": self.cost_status,
            "missing_reasons": list(self.missing_reasons),
            "engine_durations": self.engine_durations.to_dict(),
        }


def _extract_gpu_obs_from_mapping(
    raw: Mapping[str, Any],
    *,
    key: str,
    is_fixture: bool = False,
    attempt_key: str | None = None,
    attempt_id: str | None = None,
    scope_kind: str | None = None,
    scope_id: str | None = None,
    model_call_id: str | None = None,
    attempt_no: int | None = None,
    category: str = "planned",
    role: str | None = None,
    repeat: int | None = None,
    orphan_finished: bool = False,
) -> GpuMeasurementObservation:
    """Extract strictly measured GPU occupancy and separate Ollama engine durations from a mapping.

    NEVER substitutes ``elapsed_ns``, ``util_weighted_gpu_time_ns``, or Ollama ``total_duration`` /
    ``prompt_eval_duration`` / ``eval_duration`` / ``load_duration`` into ``gpu_seconds``.
    """
    explicit_incomplete = raw.get("gpu_complete") is False or raw.get("complete") is False
    gpu_ns: int | None = None
    gpu_s: float | None = None
    inferred_source: str | None = None

    if not explicit_incomplete:
        for field_name, scale, default_src in _GPU_FIELD_UNITS:
            val = raw.get(field_name)
            if field_name in _GPU_INT_NS_FIELDS:
                if _is_strict_non_neg_int(val):
                    gpu_ns = int(val)
                    gpu_s = float(val) * scale
                    inferred_source = default_src
                    break
            elif _is_non_neg_number(val):
                gpu_s = float(val) * scale
                gpu_ns = round(gpu_s * 1e9)
                inferred_source = default_src
                break

    explicit_source = _optional_str(
        raw.get("gpu_measurement_source") or raw.get("gpu_source") or raw.get("gpu_time_source")
    )
    source = explicit_source if explicit_source is not None else (inferred_source if gpu_s is not None else None)

    complete = (not is_fixture) and (not explicit_incomplete) and (gpu_s is not None)
    missing_reason: str | None = None
    if (not complete and not is_fixture) or explicit_incomplete:
        missing_reason = (
            _optional_str(raw.get("gpu_missing_reason") or raw.get("missing_reason"))
            or "missing_gpu_measurement"
        )

    elapsed_ns = int(raw["elapsed_ns"]) if _is_non_neg_int(raw.get("elapsed_ns")) else None
    pe_dur = int(raw["prompt_eval_duration"]) if _is_non_neg_int(raw.get("prompt_eval_duration")) else None
    ev_dur = int(raw["eval_duration"]) if _is_non_neg_int(raw.get("eval_duration")) else None
    ld_dur = int(raw["load_duration"]) if _is_non_neg_int(raw.get("load_duration")) else None
    tot_dur = int(raw["total_duration"]) if _is_non_neg_int(raw.get("total_duration")) else None

    raw_cat = _optional_str(raw.get("category"))
    eff_category = category if category != "planned" else (raw_cat if raw_cat in _GPU_CATEGORIES else "planned")
    eff_role = role if role is not None else _optional_str(raw.get("role"))
    raw_repeat = raw.get("repeat")
    eff_repeat = repeat if repeat is not None else (int(raw_repeat) if _is_strict_pos_int(raw_repeat) else None)
    eff_attempt_id = attempt_id if attempt_id is not None else _optional_str(raw.get("attempt_id"))

    return GpuMeasurementObservation(
        key=key,
        gpu_seconds=gpu_s if not explicit_incomplete else None,
        gpu_measurement_source=source if not explicit_incomplete else None,
        gpu_missing_reason=missing_reason,
        elapsed_ns=elapsed_ns,
        prompt_eval_duration_ns=pe_dur,
        eval_duration_ns=ev_dur,
        load_duration_ns=ld_dur,
        total_duration_ns=tot_dur,
        is_fixture=is_fixture,
        gpu_ns=gpu_ns if not explicit_incomplete else None,
        attempt_key=attempt_key or key,
        attempt_id=eff_attempt_id,
        scope_kind=scope_kind,
        scope_id=scope_id,
        model_call_id=model_call_id,
        attempt_no=attempt_no,
        category=eff_category,
        role=eff_role,
        repeat=eff_repeat,
        complete=complete,
        missing_reason=missing_reason,
        orphan_finished=orphan_finished,
    )


def _gpu_obs_measurement_signature(obs: GpuMeasurementObservation) -> tuple[Any, ...]:
    return (
        obs.is_fixture,
        obs.complete,
        obs.gpu_ns,
        obs.gpu_seconds,
        obs.gpu_measurement_source,
        obs.missing_reason,
        obs.category,
    )


def _deduplicate_gpu_observations(
    observations: Sequence[GpuMeasurementObservation],
) -> tuple[list[GpuMeasurementObservation], int, list[str]]:
    """Deduplicate ``GpuMeasurementObservation`` records by physical ``attempt_key`` (zero double-counting)."""
    by_key: dict[str, GpuMeasurementObservation] = {}
    order: list[str] = []
    collapsed = 0
    conflicts: list[str] = []

    for obs in observations:
        akey = obs.attempt_key or obs.key
        prev = by_key.get(akey)
        if prev is None:
            by_key[akey] = obs
            order.append(akey)
            continue
        if _gpu_obs_measurement_signature(prev) == _gpu_obs_measurement_signature(obs):
            collapsed += 1
            continue
        conflicts.append(
            f"Conflicting duplicate GPU observation for attempt_key={akey!r}"
        )
        by_key[akey] = GpuMeasurementObservation(
            key=prev.key,
            gpu_seconds=None,
            gpu_measurement_source=None,
            gpu_missing_reason="conflicting_duplicate_attempt",
            elapsed_ns=prev.elapsed_ns,
            prompt_eval_duration_ns=prev.prompt_eval_duration_ns,
            eval_duration_ns=prev.eval_duration_ns,
            load_duration_ns=prev.load_duration_ns,
            total_duration_ns=prev.total_duration_ns,
            is_fixture=prev.is_fixture or obs.is_fixture,
            gpu_ns=None,
            attempt_key=akey,
            attempt_id=prev.attempt_id or obs.attempt_id,
            scope_kind=prev.scope_kind or obs.scope_kind,
            scope_id=prev.scope_id or obs.scope_id,
            model_call_id=prev.model_call_id or obs.model_call_id,
            attempt_no=prev.attempt_no or obs.attempt_no,
            category=prev.category,
            role=prev.role or obs.role,
            repeat=prev.repeat if prev.repeat is not None else obs.repeat,
            complete=False,
            missing_reason="conflicting_duplicate_attempt",
            orphan_finished=prev.orphan_finished and obs.orphan_finished,
        )

    return ([by_key[k] for k in order], collapsed, conflicts)


def build_gpu_observations_from_model_events(
    events: Sequence[Any],
    *,
    extra_attempt_keys: Collection[str] = (),
    judge_attempt_keys: Collection[str] = (),
) -> list[GpuMeasurementObservation]:
    """Build start-anchored ``GpuMeasurementObservation`` records from journal/model events (O-06 06.7).

    Invariants:
    - Anchored on unique physical ``model.started`` attempts keyed by
      ``(scope_kind, scope_id, model_call_id, attempt_no)`` (falling back to ``attempt_id`` / ``event_id``).
    - Redelivered duplicate ``model.started`` or ``model.finished`` events are deduplicated (ZERO double-counting).
    - Unterminated ``model.started`` attempts (no matching ``model.finished``) emit an explicit
      ``GpuMeasurementObservation(gpu_ns=None, complete=False, missing_reason="unterminated_attempt")``
      so coverage reflects e.g. ``1/2`` (50%) instead of a fabricated ``1/1`` (100%).
    - Matching ``model.finished`` with ``gpu_complete=False`` or missing GPU time emits ``complete=False``.
    - Orphan ``model.finished`` without a corresponding ``model.started`` is preserved once
      (``orphan_finished=True``) so no real measurement is silently dropped while never double-counting.
    """
    extra_set = {str(k).strip() for k in extra_attempt_keys if str(k).strip()}
    judge_set = {str(k).strip() for k in judge_attempt_keys if str(k).strip()}
    overlap = extra_set & judge_set
    if overlap:
        raise ValueError(
            "Attempt key(s) cannot belong to both extra_attempt_keys and judge_attempt_keys: "
            + ", ".join(sorted(overlap))
        )

    dedup = deduplicate_events(events)
    started_by_key: dict[str, BaselineEvent] = {}
    started_order: list[str] = []
    finished_by_key: dict[str, BaselineEvent] = {}
    finished_order: list[str] = []
    finished_conflicts: set[str] = set()
    fixture_keys: set[str] = set()

    for ev in dedup.events:
        if ev.kind == "model.started":
            akey = physical_attempt_key(ev)
            if ev.is_fixture:
                fixture_keys.add(akey)
            if akey not in started_by_key:
                started_by_key[akey] = ev
                started_order.append(akey)
        elif ev.kind == "model.finished":
            akey = physical_attempt_key(ev)
            if ev.is_fixture:
                fixture_keys.add(akey)
            prev_fin = finished_by_key.get(akey)
            if prev_fin is None:
                finished_by_key[akey] = ev
                finished_order.append(akey)
            else:
                prev_obs = _extract_gpu_obs_from_mapping(prev_fin.payload, key=akey, is_fixture=prev_fin.is_fixture)
                curr_obs = _extract_gpu_obs_from_mapping(ev.payload, key=akey, is_fixture=ev.is_fixture)
                if _gpu_obs_measurement_signature(prev_obs) != _gpu_obs_measurement_signature(curr_obs):
                    finished_conflicts.add(akey)

    def _resolve_repeat(s_ev: BaselineEvent | None, f_ev: BaselineEvent | None) -> int | None:
        for cand in (
            s_ev.repeat if s_ev is not None else None,
            f_ev.repeat if f_ev is not None else None,
            s_ev.payload.get("repeat") if s_ev is not None else None,
            f_ev.payload.get("repeat") if f_ev is not None else None,
        ):
            if _is_strict_pos_int(cand):
                return int(cand)
        return None

    def _resolve_category(
        akey: str,
        attempt_id: str | None,
        role: str | None,
        s_ev: BaselineEvent | None,
        f_ev: BaselineEvent | None,
    ) -> str:
        lookup_tokens = {akey}
        if attempt_id is not None:
            lookup_tokens.add(attempt_id)
        if lookup_tokens & judge_set:
            return "judge"
        if lookup_tokens & extra_set:
            return "extra"
        for src_ev in (s_ev, f_ev):
            if src_ev is not None:
                raw_cat = _optional_str(src_ev.payload.get("category"))
                if raw_cat in _GPU_CATEGORIES:
                    return raw_cat
        if (role or "").lower() == "judge":
            return "judge"
        return "planned"

    out: list[GpuMeasurementObservation] = []

    for akey in started_order:
        s_ev = started_by_key[akey]
        f_ev = finished_by_key.get(akey)
        is_fixture = s_ev.is_fixture or (f_ev.is_fixture if f_ev is not None else False) or (akey in fixture_keys)
        attempt_id = _optional_str(s_ev.payload.get("attempt_id")) or (
            _optional_str(f_ev.payload.get("attempt_id")) if f_ev is not None else None
        )
        role = (
            s_ev.role
            or (f_ev.role if f_ev is not None else None)
            or _optional_str(s_ev.payload.get("role"))
            or (_optional_str(f_ev.payload.get("role")) if f_ev is not None else None)
        )
        repeat = _resolve_repeat(s_ev, f_ev)
        category = _resolve_category(akey, attempt_id, role, s_ev, f_ev)
        attempt_no = s_ev.attempt_no or (f_ev.attempt_no if f_ev is not None else None) or 1

        if f_ev is None:
            out.append(
                GpuMeasurementObservation(
                    key=akey,
                    gpu_seconds=None,
                    gpu_measurement_source=None,
                    gpu_missing_reason="unterminated_attempt",
                    is_fixture=is_fixture,
                    gpu_ns=None,
                    attempt_key=akey,
                    attempt_id=attempt_id,
                    scope_kind=s_ev.scope_kind,
                    scope_id=s_ev.scope_id,
                    model_call_id=s_ev.model_call_id,
                    attempt_no=attempt_no,
                    category=category,
                    role=role,
                    repeat=repeat,
                    complete=False,
                    missing_reason="unterminated_attempt",
                    orphan_finished=False,
                )
            )
        elif akey in finished_conflicts:
            out.append(
                GpuMeasurementObservation(
                    key=akey,
                    gpu_seconds=None,
                    gpu_measurement_source=None,
                    gpu_missing_reason="conflicting_duplicate_model_finished",
                    is_fixture=is_fixture,
                    gpu_ns=None,
                    attempt_key=akey,
                    attempt_id=attempt_id,
                    scope_kind=s_ev.scope_kind,
                    scope_id=s_ev.scope_id,
                    model_call_id=s_ev.model_call_id,
                    attempt_no=attempt_no,
                    category=category,
                    role=role,
                    repeat=repeat,
                    complete=False,
                    missing_reason="conflicting_duplicate_model_finished",
                    orphan_finished=False,
                )
            )
        else:
            out.append(
                _extract_gpu_obs_from_mapping(
                    f_ev.payload,
                    key=akey,
                    is_fixture=is_fixture,
                    attempt_key=akey,
                    attempt_id=attempt_id,
                    scope_kind=s_ev.scope_kind,
                    scope_id=s_ev.scope_id,
                    model_call_id=s_ev.model_call_id,
                    attempt_no=attempt_no,
                    category=category,
                    role=role,
                    repeat=repeat,
                    orphan_finished=False,
                )
            )

    # Preserve orphan model.finished events (without a matching model.started) once without double-counting.
    for akey in finished_order:
        if akey in started_by_key:
            continue
        f_ev = finished_by_key[akey]
        is_fixture = f_ev.is_fixture or (akey in fixture_keys)
        attempt_id = _optional_str(f_ev.payload.get("attempt_id"))
        role = f_ev.role or _optional_str(f_ev.payload.get("role"))
        repeat = _resolve_repeat(None, f_ev)
        category = _resolve_category(akey, attempt_id, role, None, f_ev)
        attempt_no = f_ev.attempt_no or 1

        if akey in finished_conflicts:
            out.append(
                GpuMeasurementObservation(
                    key=akey,
                    gpu_seconds=None,
                    gpu_measurement_source=None,
                    gpu_missing_reason="conflicting_duplicate_model_finished",
                    is_fixture=is_fixture,
                    gpu_ns=None,
                    attempt_key=akey,
                    attempt_id=attempt_id,
                    scope_kind=f_ev.scope_kind,
                    scope_id=f_ev.scope_id,
                    model_call_id=f_ev.model_call_id,
                    attempt_no=attempt_no,
                    category=category,
                    role=role,
                    repeat=repeat,
                    complete=False,
                    missing_reason="conflicting_duplicate_model_finished",
                    orphan_finished=True,
                )
            )
        else:
            out.append(
                _extract_gpu_obs_from_mapping(
                    f_ev.payload,
                    key=akey,
                    is_fixture=is_fixture,
                    attempt_key=akey,
                    attempt_id=attempt_id,
                    scope_kind=f_ev.scope_kind,
                    scope_id=f_ev.scope_id,
                    model_call_id=f_ev.model_call_id,
                    attempt_no=attempt_no,
                    category=category,
                    role=role,
                    repeat=repeat,
                    orphan_finished=True,
                )
            )

    return out


def _normalize_gpu_observations(
    observations: Sequence[GpuMeasurementObservation | BaselineEvent | Mapping[str, Any]],
    *,
    deduplicate: bool = True,
) -> list[GpuMeasurementObservation]:
    """Normalize heterogeneous GPU records or journal events into start-anchored ``GpuMeasurementObservation`` list."""
    looks_like_events = any(
        isinstance(item, BaselineEvent)
        or (isinstance(item, Mapping) and "kind" in item)
        or (not isinstance(item, (GpuMeasurementObservation, Mapping)) and isinstance(getattr(item, "kind", None), str))
        for item in observations
    )
    if looks_like_events:
        return build_gpu_observations_from_model_events(observations)

    out: list[GpuMeasurementObservation] = []
    for idx, item in enumerate(observations):
        if isinstance(item, GpuMeasurementObservation):
            out.append(item)
        elif isinstance(item, Mapping):
            key = str(item.get("attempt_key") or item.get("key") or item.get("model_call_id") or f"obs-{idx + 1}")
            out.append(
                _extract_gpu_obs_from_mapping(
                    item,
                    key=key,
                    attempt_key=key,
                    is_fixture=bool(item.get("is_fixture", False)),
                )
            )
        else:
            raise TypeError(f"Unsupported GPU observation type: {type(item).__name__}")
    if not deduplicate:
        return out
    deduped, _, _ = _deduplicate_gpu_observations(out)
    return deduped


def compute_gpu_cost(
    observations: Sequence[GpuMeasurementObservation | BaselineEvent | Mapping[str, Any]],
    *,
    hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
    rate_source: str | None = DEFAULT_GPU_RATE_SOURCE,
) -> GpuCostReport:
    """Calculate measured GPU occupancy & USD cost (``gpu_seconds * hourly_rate_usd / 3600.0``).

    Enforces Invariant 6 & O-06 06.7:
    - Strictly uses measured GPU occupancy only; NEVER substitutes client ``elapsed_ns`` or
      Ollama engine durations.
    - Event inputs are anchored on unique physical ``model.started`` attempts so unterminated
      attempts stay in the denominator (e.g. ``1/2`` coverage) and redeliveries never double-count.
    - Separately aggregates Ollama ``engine_compute_seconds`` (``prompt_eval_duration + eval_duration``),
      ``engine_load_seconds``, and ``engine_total_seconds``.
    - Missing tariff (``hourly_rate_usd=None``): reports ``total_gpu_seconds`` & ``total_gpu_hours``,
      sets ``total_cost_usd=None`` with reason ``"missing_tariff"``.
    - Incomplete or missing GPU measurement (``complete=False`` or ``gpu_seconds=None``): reports
      ``known_gpu_seconds`` / ``known_cost_usd`` lower bound, ``missing_count``, ``missing_reasons``,
      ``coverage_complete=False``, ``total_gpu_seconds=None``, ``total_cost_usd=None``.
    """
    if hourly_rate_usd is not None:
        if (
            isinstance(hourly_rate_usd, bool)
            or not isinstance(hourly_rate_usd, (int, float))
            or not math.isfinite(float(hourly_rate_usd))
            or float(hourly_rate_usd) < 0.0
        ):
            raise ValueError("hourly_rate_usd must be a non-negative finite number or None.")
        rate: float | None = float(hourly_rate_usd)
    else:
        rate = None

    normalized = _normalize_gpu_observations(observations)
    excluded_fixtures = 0
    candidate_obs: list[GpuMeasurementObservation] = []
    for obs in normalized:
        if obs.is_fixture:
            excluded_fixtures += 1
        else:
            candidate_obs.append(obs)

    total_attempts = len(candidate_obs)
    measured_count = 0
    missing_count = 0
    known_gpu_s = 0.0
    sources: set[str] = set()
    missing_reasons: list[str] = []

    compute_covered = 0
    load_covered = 0
    total_dur_covered = 0
    known_compute_s = 0.0
    known_load_s = 0.0
    known_total_dur_s = 0.0

    for obs in candidate_obs:
        if obs.complete is True and obs.gpu_seconds is not None and _is_non_neg_number(obs.gpu_seconds):
            measured_count += 1
            known_gpu_s += float(obs.gpu_seconds)
            sources.add(obs.gpu_measurement_source or "measured_gpu_seconds")
        else:
            missing_count += 1
            missing_reasons.append(
                obs.missing_reason or obs.gpu_missing_reason or "missing_gpu_measurement"
            )

        if obs.prompt_eval_duration_ns is not None and obs.eval_duration_ns is not None:
            compute_covered += 1
            known_compute_s += (obs.prompt_eval_duration_ns + obs.eval_duration_ns) / 1e9
        if obs.load_duration_ns is not None:
            load_covered += 1
            known_load_s += obs.load_duration_ns / 1e9
        if obs.total_duration_ns is not None:
            total_dur_covered += 1
            known_total_dur_s += obs.total_duration_ns / 1e9

    engine_durations = EngineDurationSummary(
        total_attempts=total_attempts,
        compute_covered_attempts=compute_covered,
        load_covered_attempts=load_covered,
        total_duration_covered_attempts=total_dur_covered,
        engine_compute_seconds=known_compute_s if (total_attempts > 0 and compute_covered == total_attempts) else None,
        known_engine_compute_seconds=known_compute_s,
        engine_load_seconds=known_load_s if (total_attempts > 0 and load_covered == total_attempts) else None,
        known_engine_load_seconds=known_load_s,
        engine_total_seconds=known_total_dur_s if (total_attempts > 0 and total_dur_covered == total_attempts) else None,
        known_engine_total_seconds=known_total_dur_s,
    )

    sorted_sources = tuple(sorted(sources))
    source_uniform = len(sorted_sources) <= 1
    single_source = sorted_sources[0] if len(sorted_sources) == 1 else None
    coverage_complete = total_attempts > 0 and missing_count == 0 and source_uniform

    if total_attempts == 0:
        cost_status: Literal[
            "complete",
            "missing_tariff",
            "incomplete_gpu_measurements",
            "mixed_gpu_sources",
            "no_observations",
        ] = "no_observations"
        total_gpu_s: float | None = None
        total_gpu_h: float | None = None
        known_cost: float | None = None
        total_cost: float | None = None
        uniq_reasons: tuple[str, ...] = ("no_candidate_observations",)
    elif not source_uniform:
        cost_status = "mixed_gpu_sources"
        total_gpu_s = None
        total_gpu_h = None
        known_cost = None
        total_cost = None
        uniq_reasons = tuple(sorted(set(missing_reasons) | {"mixed_gpu_measurement_sources"}))
    elif missing_count > 0:
        cost_status = "incomplete_gpu_measurements"
        total_gpu_s = None
        total_gpu_h = None
        known_cost = (known_gpu_s * rate / 3600.0) if (measured_count > 0 and rate is not None) else None
        total_cost = None
        reasons_set = set(missing_reasons)
        if rate is None:
            reasons_set.add("missing_tariff")
        uniq_reasons = tuple(sorted(reasons_set))
    elif rate is None:
        cost_status = "missing_tariff"
        total_gpu_s = known_gpu_s
        total_gpu_h = known_gpu_s / 3600.0
        known_cost = None
        total_cost = None
        uniq_reasons = ("missing_tariff",)
    else:
        cost_status = "complete"
        total_gpu_s = known_gpu_s
        total_gpu_h = known_gpu_s / 3600.0
        known_cost = known_gpu_s * rate / 3600.0
        total_cost = known_cost
        uniq_reasons = ()

    return GpuCostReport(
        total_attempts=total_attempts,
        measured_count=measured_count,
        missing_count=missing_count,
        excluded_fixture_count=excluded_fixtures,
        coverage_complete=coverage_complete,
        coverage_label=f"{measured_count}/{total_attempts}",
        gpu_measurement_source=single_source,
        observed_gpu_sources=sorted_sources,
        gpu_source_uniform=source_uniform,
        known_gpu_seconds=known_gpu_s,
        total_gpu_seconds=total_gpu_s,
        total_gpu_hours=total_gpu_h,
        hourly_rate_usd=rate,
        currency=currency,
        rate_source=rate_source if rate is not None else None,
        known_cost_usd=known_cost,
        total_cost_usd=total_cost,
        cost_status=cost_status,
        missing_reasons=uniq_reasons,
        engine_durations=engine_durations,
    )


def summarize_cycle_gpu_costs(
    observations: Sequence[GpuMeasurementObservation],
    *,
    rate_usd_per_hour: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    rate_source: str | None = None,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
) -> dict[str, Any]:
    """Partition unique physical GPU observations into ``planned``, ``extra``, and ``judge`` buckets (O-06 06.7).

    Guarantees:
    - Deduplicates by physical ``attempt_key`` BEFORE bucketing so no attempt is ever double-counted.
    - Separates ``planned``, ``extra``, and ``judge`` BEFORE calling ``compute_gpu_cost`` so ``extra``
      and ``judge`` attempts NEVER contaminate ``planned`` cost or coverage.
    - Computes per-role (``planned_by_role``) and per-repeat (``planned_by_repeat``) breakdowns over
      ``planned`` attempts only, plus an ``overall`` summary across all unique physical attempts.
    """
    raw_obs = _normalize_gpu_observations(observations, deduplicate=False)
    unique_obs, duplicate_collapsed, duplicate_conflicts = _deduplicate_gpu_observations(raw_obs)

    planned_obs = [obs for obs in unique_obs if obs.category == "planned"]
    extra_obs = [obs for obs in unique_obs if obs.category == "extra"]
    judge_obs = [obs for obs in unique_obs if obs.category == "judge"]

    planned_rep = compute_gpu_cost(
        planned_obs,
        hourly_rate_usd=rate_usd_per_hour,
        currency=currency,
        rate_source=rate_source,
    )
    extra_rep = compute_gpu_cost(
        extra_obs,
        hourly_rate_usd=rate_usd_per_hour,
        currency=currency,
        rate_source=rate_source,
    )
    judge_rep = compute_gpu_cost(
        judge_obs,
        hourly_rate_usd=rate_usd_per_hour,
        currency=currency,
        rate_source=rate_source,
    )
    overall_rep = compute_gpu_cost(
        unique_obs,
        hourly_rate_usd=rate_usd_per_hour,
        currency=currency,
        rate_source=rate_source,
    )

    by_role_groups: dict[str, list[GpuMeasurementObservation]] = defaultdict(list)
    by_repeat_groups: dict[str, list[GpuMeasurementObservation]] = defaultdict(list)
    for obs in planned_obs:
        by_role_groups[obs.role or "unknown"].append(obs)
        by_repeat_groups[str(obs.repeat) if obs.repeat is not None else "unknown"].append(obs)

    planned_by_role: dict[str, dict[str, Any]] = {
        role_key: compute_gpu_cost(
            by_role_groups[role_key],
            hourly_rate_usd=rate_usd_per_hour,
            currency=currency,
            rate_source=rate_source,
        ).to_dict()
        for role_key in sorted(by_role_groups.keys())
    }

    def _repeat_sort_key(k: str) -> tuple[int, int, str]:
        if _CANONICAL_POS_INT_STR_RE.fullmatch(k):
            return (0, int(k), k)
        return (1, 0, k)

    planned_by_repeat: dict[str, dict[str, Any]] = {
        rep_key: compute_gpu_cost(
            by_repeat_groups[rep_key],
            hourly_rate_usd=rate_usd_per_hour,
            currency=currency,
            rate_source=rate_source,
        ).to_dict()
        for rep_key in sorted(by_repeat_groups.keys(), key=_repeat_sort_key)
    }

    return {
        "planned": planned_rep.to_dict(),
        "extra": extra_rep.to_dict(),
        "judge": judge_rep.to_dict(),
        "overall": overall_rep.to_dict(),
        "planned_by_role": planned_by_role,
        "planned_by_repeat": planned_by_repeat,
        "unique_attempts_total": len(unique_obs),
        "bucket_attempt_counts": {
            "planned": len(planned_obs),
            "extra": len(extra_obs),
            "judge": len(judge_obs),
        },
        "duplicate_attempts_collapsed": duplicate_collapsed,
        "duplicate_attempt_conflicts": duplicate_conflicts,
    }


__all__ = [
    "DEFAULT_GPU_HOURLY_RATE_USD",
    "DEFAULT_GPU_RATE_CURRENCY",
    "DEFAULT_GPU_RATE_SOURCE",
    "EngineDurationSummary",
    "GpuCostReport",
    "GpuMeasurementObservation",
    "build_gpu_observations_from_model_events",
    "compute_gpu_cost",
    "summarize_cycle_gpu_costs",
]

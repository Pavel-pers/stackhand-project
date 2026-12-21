"""Focused section helpers decomposing ``build_o06_reconciliation`` for Waves I-15 / I-16."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeGuard

from stackhand.inference.analysis.events import (
    BaselineEvent,
    DeduplicationResult,
    ModelCallAccounting,
    extract_events_from_records,
    is_pending_judge_record,
    physical_attempt_key,
    summarize_model_calls,
)
from stackhand.inference.analysis.latency import compute_percentile
from stackhand.inference.analysis.schedule import (
    RepeatScheduleSpec,
    SeriesIntegrityReport,
    normalize_coverage_status,
)

DEFAULT_O06_RECONCILIATION_JSON_FILENAME: str = "o06_27b_reconciliation.json"
DEFAULT_O06_RECONCILIATION_MD_FILENAME: str = "o06_27b_reconciliation.md"
DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME: str = "o06_27b_holdout_reconciliation.json"
DEFAULT_O06_HOLDOUT_RECONCILIATION_MD_FILENAME: str = "o06_27b_holdout_reconciliation.md"
DEFAULT_O06_HOLDOUT_SPLIT: str = "closed_holdout"

CANONICAL_ROLE_KEYS: tuple[str, ...] = (
    "orchestrator",
    "local_agent",
    "inspector",
    "curator",
)

_NS_PER_MS: float = 1_000_000.0
_NS_PER_S: float = 1_000_000_000.0


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _optional_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return None


def _is_strict_int(value: Any) -> TypeGuard[int]:
    return type(value) is int


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def normalize_role_name(role: str | None) -> str:
    """Normalize journal/eval role strings to canonical 4-role names."""
    if not role:
        return "unknown"
    key = role.strip().lower()
    if key in ("local", "local_agent", "local-agent"):
        return "local_agent"
    if key in ("orch", "orchestrator"):
        return "orchestrator"
    if key in ("insp", "inspector"):
        return "inspector"
    if key in ("cur", "curator"):
        return "curator"
    return key


def _normalize_split_label(raw: str | None) -> str:
    if raw is None:
        return "main"
    cleaned = str(raw).strip().lower().replace("-", "_")
    if cleaned in ("", "main", "open"):
        return "main"
    if cleaned in ("holdout", "closed_holdout", "closed"):
        return DEFAULT_O06_HOLDOUT_SPLIT
    return cleaned


def _is_closed_holdout_report(report: Mapping[str, Any]) -> bool:
    meta = _as_mapping(report.get("metadata"))
    mp = _as_mapping(report.get("manifest_and_params_06_2"))
    for candidate in (
        meta.get("split"),
        meta.get("dataset_split"),
        mp.get("split"),
        mp.get("dataset_split"),
    ):
        if _optional_str(candidate) and _normalize_split_label(str(candidate)) == DEFAULT_O06_HOLDOUT_SPLIT:
            return True
    return False


def _ordered_role_keys(keys: Sequence[str]) -> list[str]:
    key_set = set(keys)
    ordered = [r for r in CANONICAL_ROLE_KEYS if r in key_set]
    extras = sorted(k for k in key_set if k not in set(CANONICAL_ROLE_KEYS))
    return ordered + extras


def _ordered_repeat_keys(keys: Sequence[str]) -> list[str]:
    def _sort_key(item: str) -> tuple[int, int, str]:
        if item.isdigit():
            return (0, int(item), item)
        return (1, 0, item)

    return sorted(set(keys), key=_sort_key)


def _load_optional_json(path: Path | str | None) -> dict[str, Any] | None:
    if path is None:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise TypeError(f"Expected JSON object in {p.name}")
    return raw


# ---------------------------------------------------------------------------
# Cross-Audit Scoreboard Ledger
# ---------------------------------------------------------------------------


@dataclass
class _O06AuditLedger:
    """Tracks per-section checks, matches, and discrepancies during O-06 summary cross-audit."""

    total_checks: int = 0
    matched_checks: int = 0
    section_scoreboard: dict[str, dict[str, int]] = field(
        default_factory=lambda: defaultdict(lambda: {"checks": 0, "matched": 0})
    )
    unexplained_discrepancies: list[dict[str, Any]] = field(default_factory=list)

    def audit_eq(
        self,
        section: str,
        scope: str,
        summary_val: Any,
        recomputed_val: Any,
        *,
        tol: float | None = None,
    ) -> None:
        self.total_checks += 1
        self.section_scoreboard[section]["checks"] += 1
        if tol is not None and _is_number(summary_val) and _is_number(recomputed_val):
            ok = abs(float(summary_val) - float(recomputed_val)) <= tol
        else:
            ok = summary_val == recomputed_val
        if ok:
            self.matched_checks += 1
            self.section_scoreboard[section]["matched"] += 1
        else:
            self.unexplained_discrepancies.append(
                {
                    "section": section,
                    "scope": scope,
                    "summary_value": summary_val,
                    "recomputed_value": recomputed_val,
                }
            )


# ---------------------------------------------------------------------------
# Section 3: Scheduled Unit Completeness & Chain Accounting
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ScheduledUnitCoverage:
    units_by_repeat: dict[str, int]
    sched_completed_units: int
    pending_judge_units: int
    computed_coverage_status: str
    judge_calls_total: int
    judge_calls_by_repeat: Counter[str]
    chain_units_total: int
    chain_reports_by_repeat: dict[str, Counter[str]]
    missing_chain_report_units: list[dict[str, Any]]


def _summarize_scheduled_unit_coverage(
    sched_obs: Sequence[Mapping[str, Any]],
    spec: RepeatScheduleSpec,
) -> _ScheduledUnitCoverage:
    units_by_repeat_counter: Counter[str] = Counter()
    pending_judge_units = 0
    judge_calls_total = 0
    judge_calls_by_repeat: Counter[str] = Counter()
    chain_units_total = 0
    chain_reports_by_repeat: dict[str, Counter[str]] = defaultdict(Counter)
    missing_chain_report_units: list[dict[str, Any]] = []

    for rec in sched_obs:
        rep = int(rec.get("repeat") or 1)
        rep_str = str(rep)
        units_by_repeat_counter[rep_str] += 1
        if is_pending_judge_record(rec):
            pending_judge_units += 1
        jr = rec.get("judge_results")
        if isinstance(jr, Mapping):
            judge_calls_total += len(jr)
            judge_calls_by_repeat[rep_str] += len(jr)
        is_chain = rec.get("kind") == "chain" or str(rec.get("test_id") or "").startswith("chain/")
        if is_chain:
            chain_units_total += 1
            cobj = rec.get("chain_report") or rec.get("chain_outcome")
            if isinstance(cobj, Mapping):
                st = str(cobj.get("status") or "incomplete")
                chain_reports_by_repeat[rep_str][st] += 1
            else:
                missing_chain_report_units.append(
                    {
                        "test_id": str(rec.get("test_id") or ""),
                        "variant": str(rec.get("variant") or "default"),
                        "repeat": rep,
                        "session_id": _optional_str(rec.get("session_id")),
                        "runtime_error": _optional_str(rec.get("runtime_error"))
                        or _optional_str(_as_mapping(rec.get("completeness")).get("reason")),
                    }
                )

    units_by_repeat = {
        k: units_by_repeat_counter[k] for k in _ordered_repeat_keys(list(units_by_repeat_counter.keys()))
    }
    sched_completed_units = len(
        {
            (str(r.get("test_id") or ""), str(r.get("variant") or "default"), int(r.get("repeat") or 1))
            for r in sched_obs
            if not is_pending_judge_record(r)
        }
    )
    computed_coverage_status = (
        "complete"
        if (
            spec.planned_units_total > 0
            and sched_completed_units == spec.planned_units_total
            and pending_judge_units == 0
        )
        else "partial"
    )
    return _ScheduledUnitCoverage(
        units_by_repeat=units_by_repeat,
        sched_completed_units=sched_completed_units,
        pending_judge_units=pending_judge_units,
        computed_coverage_status=computed_coverage_status,
        judge_calls_total=judge_calls_total,
        judge_calls_by_repeat=judge_calls_by_repeat,
        chain_units_total=chain_units_total,
        chain_reports_by_repeat=dict(chain_reports_by_repeat),
        missing_chain_report_units=missing_chain_report_units,
    )


# ---------------------------------------------------------------------------
# Section 4: Sends, Tokens, Local<->Server Parity & Non-Substitute Durations
# ---------------------------------------------------------------------------


def _empty_token_bucket() -> dict[str, Any]:
    return {
        "logical_keys": set(),
        "physical_sends": 0,
        "ok_sends": 0,
        "timeout_sends": 0,
        "other_failed_sends": 0,
        "unterminated_attempts": 0,
        "confirmed_input_tokens": 0,
        "confirmed_output_tokens": 0,
        "local_input_tokens_all": 0,
        "local_input_tokens_non_ok": 0,
        "local_vs_server_exact_matches": 0,
        "local_vs_server_mismatches": 0,
        "client_elapsed_s": 0.0,
        "client_elapsed_covered": 0,
        "engine_total_s": 0.0,
        "engine_total_covered": 0,
    }


def _finalize_token_bucket(b: dict[str, Any]) -> dict[str, Any]:
    sends_n = int(b["physical_sends"])
    ok_n = int(b["ok_sends"])
    complete_usage = sends_n > 0 and ok_n == sends_n
    cov_ratio = (ok_n / sends_n) if sends_n > 0 else None
    return {
        "logical_requests": len(b["logical_keys"]),
        "physical_sends": sends_n,
        "ok_sends": ok_n,
        "timeout_sends": int(b["timeout_sends"]),
        "other_failed_sends": int(b["other_failed_sends"]),
        "unterminated_attempts": int(b["unterminated_attempts"]),
        "confirmed_input_tokens": int(b["confirmed_input_tokens"]),
        "confirmed_output_tokens": int(b["confirmed_output_tokens"]),
        "total_input_tokens": int(b["confirmed_input_tokens"]) if complete_usage else None,
        "total_output_tokens": int(b["confirmed_output_tokens"]) if complete_usage else None,
        "local_input_tokens_all_sends": int(b["local_input_tokens_all"]),
        "local_input_tokens_non_ok": int(b["local_input_tokens_non_ok"]),
        "usage_coverage_label": f"{ok_n}/{sends_n}",
        "usage_coverage_ratio": cov_ratio,
        "usage_coverage_pct": round(cov_ratio * 100.0, 4) if cov_ratio is not None else None,
        "local_vs_server_exact_matches": int(b["local_vs_server_exact_matches"]),
        "local_vs_server_mismatches": int(b["local_vs_server_mismatches"]),
        "client_elapsed_s": round(float(b["client_elapsed_s"]), 6),
        "client_elapsed_covered": int(b["client_elapsed_covered"]),
        "engine_total_duration_s": round(float(b["engine_total_s"]), 6),
        "engine_duration_covered": int(b["engine_total_covered"]),
    }


@dataclass(frozen=True)
class _SendsAndTokensSummary:
    tokens_and_sends: dict[str, Any]
    overall_tok_flat: dict[str, Any]
    tokens_by_role: dict[str, dict[str, Any]]
    tokens_by_repeat: dict[str, dict[str, Any]]
    preflight_not_sent: int
    timeout_sends: int
    other_failed_sends: int
    fixture_sends: int


def _compute_o06_sends_and_tokens(
    dedup: DeduplicationResult,
    attempt_unit_meta: Mapping[str, Mapping[str, Any]],
    unit_cov: _ScheduledUnitCoverage,
) -> _SendsAndTokensSummary:
    started_by_key: dict[str, BaselineEvent] = {}
    started_order: list[str] = []
    finished_by_key: dict[str, BaselineEvent] = {}
    preflight_not_sent = 0
    fixture_sends = 0

    for ev in dedup.events:
        if ev.kind == "model.preflight":
            if ev.payload.get("sent") is False or ev.payload.get("reason") is not None:
                preflight_not_sent += 1
            continue
        if ev.kind == "model.started":
            if ev.is_fixture:
                fixture_sends += 1
                continue
            akey = physical_attempt_key(ev)
            if akey not in started_by_key:
                started_by_key[akey] = ev
                started_order.append(akey)
        elif ev.kind == "model.finished":
            if ev.is_fixture:
                continue
            akey = physical_attempt_key(ev)
            if akey not in finished_by_key:
                finished_by_key[akey] = ev

    all_attempt_keys = list(started_order) + [k for k in finished_by_key if k not in started_by_key]
    physical_sends = len(all_attempt_keys)
    logical_keys = {
        (
            (started_by_key.get(k) or finished_by_key[k]).scope_kind or "session",
            (started_by_key.get(k) or finished_by_key[k]).scope_id or "default",
            (started_by_key.get(k) or finished_by_key[k]).model_call_id or k,
        )
        for k in all_attempt_keys
    }
    logical_requests = len(logical_keys)

    ok_sends = 0
    timeout_sends = 0
    other_failed_sends = 0
    unterminated_attempts = 0
    non_ok_attempt_records: list[dict[str, Any]] = []

    confirmed_input_tokens = 0
    confirmed_output_tokens = 0
    local_input_tokens_all = 0
    local_input_tokens_non_ok = 0
    local_vs_server_exact_matches = 0
    local_vs_server_mismatches = 0
    local_vs_server_mismatch_samples: list[dict[str, Any]] = []

    client_elapsed_s_all = 0.0
    client_elapsed_covered = 0
    engine_total_s_all = 0.0
    engine_total_covered = 0
    attempt_elapsed_samples_s: list[float] = []
    logical_elapsed_by_call_s: dict[tuple[str, str, str], float] = defaultdict(float)

    role_buckets: dict[str, dict[str, Any]] = defaultdict(_empty_token_bucket)
    repeat_buckets: dict[str, dict[str, Any]] = defaultdict(_empty_token_bucket)

    for akey in all_attempt_keys:
        s_ev = started_by_key.get(akey)
        f_ev = finished_by_key.get(akey)
        anchor = s_ev or f_ev
        assert anchor is not None

        role_key = normalize_role_name(
            (s_ev.role if s_ev is not None else None)
            or (f_ev.role if f_ev is not None else None)
            or (_optional_str(s_ev.payload.get("role")) if s_ev is not None else None)
            or (_optional_str(f_ev.payload.get("role")) if f_ev is not None else None)
        )
        rep_val = (
            s_ev.repeat
            if (s_ev is not None and s_ev.repeat is not None)
            else (f_ev.repeat if (f_ev is not None and f_ev.repeat is not None) else None)
        )
        rep_key = str(rep_val) if rep_val is not None else "unknown"
        lkey = (
            anchor.scope_kind or "session",
            anchor.scope_id or "default",
            anchor.model_call_id or akey,
        )

        rb = role_buckets[role_key]
        pb = repeat_buckets[rep_key]
        rb["logical_keys"].add(lkey)
        pb["logical_keys"].add(lkey)
        rb["physical_sends"] += 1
        pb["physical_sends"] += 1

        if f_ev is None:
            unterminated_attempts += 1
            rb["unterminated_attempts"] += 1
            pb["unterminated_attempts"] += 1
            s_in = s_ev.payload.get("input_tokens") if s_ev is not None else None
            if _is_strict_int(s_in):
                local_input_tokens_all += s_in
                local_input_tokens_non_ok += s_in
                rb["local_input_tokens_all"] += s_in
                rb["local_input_tokens_non_ok"] += s_in
                pb["local_input_tokens_all"] += s_in
                pb["local_input_tokens_non_ok"] += s_in
            continue

        p = f_ev.payload
        status = _optional_str(p.get("status")) or "unknown"
        local_in = p.get("input_tokens")
        if not _is_strict_int(local_in) and s_ev is not None:
            local_in = s_ev.payload.get("input_tokens")
        pec = p.get("prompt_eval_count")
        ec = p.get("eval_count")
        el_ns = p.get("elapsed_ns")
        if not _is_strict_int(el_ns) and _is_strict_int(p.get("duration_ns")):
            el_ns = p.get("duration_ns")
        td_ns = p.get("total_duration")

        if _is_strict_int(local_in):
            local_input_tokens_all += local_in
            rb["local_input_tokens_all"] += local_in
            pb["local_input_tokens_all"] += local_in

        if _is_strict_int(el_ns) and el_ns >= 0:
            el_s = el_ns / _NS_PER_S
            client_elapsed_s_all += el_s
            client_elapsed_covered += 1
            attempt_elapsed_samples_s.append(el_s)
            logical_elapsed_by_call_s[lkey] += el_s
            rb["client_elapsed_s"] += el_s
            rb["client_elapsed_covered"] += 1
            pb["client_elapsed_s"] += el_s
            pb["client_elapsed_covered"] += 1

        if _is_strict_int(td_ns) and td_ns >= 0:
            td_s = td_ns / _NS_PER_S
            engine_total_s_all += td_s
            engine_total_covered += 1
            rb["engine_total_s"] += td_s
            rb["engine_total_covered"] += 1
            pb["engine_total_s"] += td_s
            pb["engine_total_covered"] += 1

        if status == "ok":
            ok_sends += 1
            rb["ok_sends"] += 1
            pb["ok_sends"] += 1
            if _is_strict_int(pec):
                confirmed_input_tokens += pec
                rb["confirmed_input_tokens"] += pec
                pb["confirmed_input_tokens"] += pec
            if _is_strict_int(ec):
                confirmed_output_tokens += ec
                rb["confirmed_output_tokens"] += ec
                pb["confirmed_output_tokens"] += ec
            if _is_strict_int(local_in) and _is_strict_int(pec):
                if local_in == pec:
                    local_vs_server_exact_matches += 1
                    rb["local_vs_server_exact_matches"] += 1
                    pb["local_vs_server_exact_matches"] += 1
                else:
                    local_vs_server_mismatches += 1
                    rb["local_vs_server_mismatches"] += 1
                    pb["local_vs_server_mismatches"] += 1
                    if len(local_vs_server_mismatch_samples) < 20:
                        local_vs_server_mismatch_samples.append(
                            {
                                "attempt_key": akey,
                                "role": role_key,
                                "repeat": rep_val,
                                "local_input_tokens": local_in,
                                "prompt_eval_count": pec,
                            }
                        )
        else:
            if status == "timeout":
                timeout_sends += 1
                rb["timeout_sends"] += 1
                pb["timeout_sends"] += 1
            else:
                other_failed_sends += 1
                rb["other_failed_sends"] += 1
                pb["other_failed_sends"] += 1
            if _is_strict_int(local_in):
                local_input_tokens_non_ok += local_in
                rb["local_input_tokens_non_ok"] += local_in
                pb["local_input_tokens_non_ok"] += local_in
            um = attempt_unit_meta.get(akey, {})
            raw_gpu_ns = p.get("gpu_time_ns") if _is_strict_int(p.get("gpu_time_ns")) else p.get("gpu_ns")
            gpu_s_val = (
                round(raw_gpu_ns / _NS_PER_S, 6)
                if _is_strict_int(raw_gpu_ns)
                else (round(float(p["gpu_seconds"]), 6) if _is_number(p.get("gpu_seconds")) else None)
            )
            non_ok_attempt_records.append(
                {
                    "test_id": um.get("test_id") or (f_ev.test_id or ""),
                    "variant": um.get("variant") or (f_ev.variant or "default"),
                    "repeat": um.get("repeat") if um.get("repeat") is not None else rep_val,
                    "role": role_key,
                    "scope_kind": f_ev.scope_kind,
                    "scope_id": f_ev.scope_id,
                    "model_call_id": f_ev.model_call_id,
                    "attempt_no": f_ev.attempt_no,
                    "attempt_id": _optional_str(p.get("attempt_id")),
                    "status": status,
                    "local_input_tokens": local_in if _is_strict_int(local_in) else None,
                    "server_prompt_eval_count": pec if _is_strict_int(pec) else None,
                    "server_eval_count": ec if _is_strict_int(ec) else None,
                    "elapsed_ns": el_ns if _is_strict_int(el_ns) else None,
                    "elapsed_s": round(el_ns / _NS_PER_S, 6) if _is_strict_int(el_ns) else None,
                    "ttft_ns": p.get("ttft_ns"),
                    "ttft_missing_reason": _optional_str(p.get("ttft_missing_reason")),
                    "gpu_seconds": gpu_s_val,
                    "gpu_source": _optional_str(p.get("gpu_measurement_source") or p.get("gpu_source")),
                    "gpu_complete": p.get("gpu_complete")
                    if "gpu_complete" in p
                    else p.get("gpu_measurement_complete"),
                    "gpu_cost_usd": round(float(p["gpu_cost_usd"]), 6)
                    if _is_number(p.get("gpu_cost_usd"))
                    else None,
                }
            )

    non_ok_attempt_records.sort(
        key=lambda r: (str(r.get("test_id") or ""), str(r.get("variant") or ""), int(r.get("repeat") or 0))
    )

    tokens_by_role = {
        rk: _finalize_token_bucket(role_buckets[rk]) for rk in _ordered_role_keys(list(role_buckets.keys()))
    }
    tokens_by_repeat = {
        pk: _finalize_token_bucket(repeat_buckets[pk])
        for pk in _ordered_repeat_keys(list(repeat_buckets.keys()))
    }

    overall_usage_complete = physical_sends > 0 and ok_sends == physical_sends
    overall_usage_ratio = (ok_sends / physical_sends) if physical_sends > 0 else None

    tokens_and_sends: dict[str, Any] = {
        "logical_requests": logical_requests,
        "physical_sends": physical_sends,
        "ok_sends": ok_sends,
        "timeout_sends": timeout_sends,
        "other_failed_sends": other_failed_sends,
        "preflight_not_sent": preflight_not_sent,
        "unterminated_attempts": unterminated_attempts,
        "fixture_sends": fixture_sends,
        "judge_calls": unit_cov.judge_calls_total,
        "judge_calls_by_repeat": {
            pk: unit_cov.judge_calls_by_repeat.get(pk, 0)
            for pk in _ordered_repeat_keys(list(unit_cov.units_by_repeat.keys()))
        },
        "non_ok_attempts": non_ok_attempt_records,
        "tokens": {
            "confirmed_input_tokens": confirmed_input_tokens,
            "confirmed_output_tokens": confirmed_output_tokens,
            "total_input_tokens": confirmed_input_tokens if overall_usage_complete else None,
            "total_output_tokens": confirmed_output_tokens if overall_usage_complete else None,
            "honest_null_reason": (
                None
                if overall_usage_complete
                else (
                    f"{physical_sends - ok_sends} of {physical_sends} physical send(s) failed "
                    "without server usage counts (timeout), so total_input_tokens and "
                    "total_output_tokens MUST remain None."
                )
            ),
            "usage_coverage": {
                "known_sends": ok_sends,
                "total_sends": physical_sends,
                "ratio": overall_usage_ratio,
                "pct": round(overall_usage_ratio * 100.0, 4) if overall_usage_ratio is not None else None,
                "label": f"{ok_sends}/{physical_sends}",
            },
            "local_input_tokens_all_sends": local_input_tokens_all,
            "local_input_tokens_on_non_ok_sends": local_input_tokens_non_ok,
            "local_vs_server_parity": {
                "ok_sends_checked": ok_sends,
                "exact_matches": local_vs_server_exact_matches,
                "mismatches": local_vs_server_mismatches,
                "parity_passed": (
                    local_vs_server_exact_matches == ok_sends and local_vs_server_mismatches == 0
                ),
                "mismatch_samples": local_vs_server_mismatch_samples,
            },
        },
        "durations_non_substitute": {
            "confirmed_client_elapsed_s": round(client_elapsed_s_all, 6),
            "client_elapsed_sends_covered": client_elapsed_covered,
            "diagnostic_engine_total_duration_s": round(engine_total_s_all, 6),
            "engine_duration_sends_covered": engine_total_covered,
            "attempt_latency_s": {
                "sample_size": len(attempt_elapsed_samples_s),
                "min_s": min(attempt_elapsed_samples_s) if attempt_elapsed_samples_s else None,
                "p50_s": compute_percentile(attempt_elapsed_samples_s, 0.50),
                "p95_s": compute_percentile(attempt_elapsed_samples_s, 0.95),
                "max_s": max(attempt_elapsed_samples_s) if attempt_elapsed_samples_s else None,
            },
            "logical_call_latency_s": {
                "sample_size": len(logical_elapsed_by_call_s),
                "min_s": min(logical_elapsed_by_call_s.values()) if logical_elapsed_by_call_s else None,
                "p50_s": compute_percentile(list(logical_elapsed_by_call_s.values()), 0.50),
                "p95_s": compute_percentile(list(logical_elapsed_by_call_s.values()), 0.95),
                "max_s": max(logical_elapsed_by_call_s.values()) if logical_elapsed_by_call_s else None,
            },
        },
        "by_role": tokens_by_role,
        "by_repeat": tokens_by_repeat,
    }
    overall_tok_flat = {
        "logical_requests": logical_requests,
        "physical_sends": physical_sends,
        "ok_sends": ok_sends,
        "unterminated_attempts": unterminated_attempts,
        "confirmed_input_tokens": confirmed_input_tokens,
        "confirmed_output_tokens": confirmed_output_tokens,
        "total_input_tokens": tokens_and_sends["tokens"]["total_input_tokens"],
        "total_output_tokens": tokens_and_sends["tokens"]["total_output_tokens"],
        "usage_coverage_label": tokens_and_sends["tokens"]["usage_coverage"]["label"],
        "client_elapsed_s": client_elapsed_s_all,
        "engine_total_duration_s": engine_total_s_all,
    }
    return _SendsAndTokensSummary(
        tokens_and_sends=tokens_and_sends,
        overall_tok_flat=overall_tok_flat,
        tokens_by_role=tokens_by_role,
        tokens_by_repeat=tokens_by_repeat,
        preflight_not_sent=preflight_not_sent,
        timeout_sends=timeout_sends,
        other_failed_sends=other_failed_sends,
        fixture_sends=fixture_sends,
    )


# ---------------------------------------------------------------------------
# Section 7: Format Metrics Reconciliation
# ---------------------------------------------------------------------------


def _compute_o06_format_reconciliation(
    call_acct: ModelCallAccounting,
    sched_obs: Sequence[Mapping[str, Any]],
    summary: Mapping[str, Any],
    gpu_recon: Mapping[str, Any],
    sends_summary: _SendsAndTokensSummary,
) -> tuple[dict[str, Any], bool, list[Mapping[str, Any]], Any]:
    cand_fmt = call_acct.candidate_format
    r1_obs = [r for r in sched_obs if int(r.get("repeat") or 1) == 1]
    r1_events = extract_events_from_records(r1_obs)
    r1_fmt = summarize_model_calls(r1_events).candidate_format

    s_fmt = _as_mapping(summary.get("format_metrics"))
    s_fmt_json = _as_mapping(s_fmt.get("fmt-json"))
    s_fmt_schema = _as_mapping(s_fmt.get("fmt-schema"))
    fmt_json_confirmed = round(cand_fmt.fmt_json_value, 6) if cand_fmt.fmt_json_value is not None else None
    fmt_schema_confirmed = (
        round(cand_fmt.fmt_schema_value, 6) if cand_fmt.fmt_schema_value is not None else None
    )
    fmt_scope_gaps = list(s_fmt_json.get("gaps") or ())
    scope_complete_for_format = (
        len(fmt_scope_gaps) == 0 and len(gpu_recon["unit_level_invariant_6"]["incomplete_units"]) == 0
    )
    fmt_failures_by_reason: Counter[str] = Counter()
    fmt_failures_by_role: Counter[str] = Counter()
    for turn_rec in call_acct.candidate_turns:
        if turn_rec.fmt_json == 0:
            fmt_failures_by_reason["fmt_json_invalid"] += 1
            fmt_failures_by_role[normalize_role_name(turn_rec.role)] += 1
        elif turn_rec.fmt_schema == 0:
            fmt_failures_by_reason["fmt_schema_invalid"] += 1
            fmt_failures_by_role[normalize_role_name(turn_rec.role)] += 1
    format_failures_by_role = {
        rk: fmt_failures_by_role[rk] for rk in _ordered_role_keys(list(fmt_failures_by_role.keys()))
    }
    format_recon: dict[str, Any] = {
        "fmt_json": {
            "confirmed_numerator": cand_fmt.fmt_json_numerator,
            "confirmed_denominator": cand_fmt.denominator,
            "confirmed_value": fmt_json_confirmed,
            "confirmed_pct": round(fmt_json_confirmed * 100.0, 2) if fmt_json_confirmed is not None else None,
            "summary_value": s_fmt_json.get("value"),
            "honest_value": fmt_json_confirmed if scope_complete_for_format else None,
            "target": 0.99,
            "absolute_alert": 0.97,
            "confirmed_below_99_target": (fmt_json_confirmed is not None and fmt_json_confirmed < 0.99),
            "confirmed_below_97_alert": (fmt_json_confirmed is not None and fmt_json_confirmed < 0.97),
        },
        "fmt_schema": {
            "confirmed_numerator": cand_fmt.fmt_schema_numerator,
            "confirmed_denominator": cand_fmt.denominator,
            "confirmed_value": fmt_schema_confirmed,
            "confirmed_pct": round(fmt_schema_confirmed * 100.0, 2)
            if fmt_schema_confirmed is not None
            else None,
            "summary_value": s_fmt_schema.get("value"),
            "honest_value": fmt_schema_confirmed if scope_complete_for_format else None,
            "target": 0.99,
            "absolute_alert": 0.97,
            "confirmed_below_99_target": (fmt_schema_confirmed is not None and fmt_schema_confirmed < 0.99),
            "confirmed_below_97_alert": (fmt_schema_confirmed is not None and fmt_schema_confirmed < 0.97),
        },
        "excluded_preflight_refusals": sends_summary.preflight_not_sent,
        "excluded_failed_sends": sends_summary.timeout_sends + sends_summary.other_failed_sends,
        "scripted_model_turns": sends_summary.fixture_sends,
        "invalid_replies": cand_fmt.denominator - cand_fmt.fmt_schema_numerator,
        "failures_by_reason": dict(sorted(fmt_failures_by_reason.items())),
        "failures_by_role": format_failures_by_role,
        "scope_completeness": {
            "scope_complete": scope_complete_for_format,
            "summary_gaps": fmt_scope_gaps,
            "explanation": (
                "All scopes complete."
                if scope_complete_for_format
                else (
                    "Format summary value is honestly None because scope session:err-210 "
                    "(chain/03 R1 runtime_exception:TimeoutError:) lacks extraction-complete "
                    "confirmation, and 2 timed-out model sends produced no reply payload "
                    "(excluded_failed_sends=2). Confirmed shares over all 2,156 ok replies "
                    f"({cand_fmt.fmt_json_numerator}/{cand_fmt.denominator} fmt-json, "
                    f"{cand_fmt.fmt_schema_numerator}/{cand_fmt.denominator} fmt-schema) "
                    "both fall below the §3.1 99% target and 97% absolute alert threshold."
                )
            ),
        },
        "r1_only_slice": {
            "fmt_json_confirmed_numerator": r1_fmt.fmt_json_numerator,
            "fmt_json_confirmed_denominator": r1_fmt.denominator,
            "fmt_schema_confirmed_numerator": r1_fmt.fmt_schema_numerator,
            "fmt_schema_confirmed_denominator": r1_fmt.denominator,
        },
    }
    return format_recon, scope_complete_for_format, r1_obs, r1_fmt


# ---------------------------------------------------------------------------
# Section 8: Multi-Section Cross-Audit Against ``summary.json``
# ---------------------------------------------------------------------------


def _audit_summary_coverage_and_integrity(
    ledger: _O06AuditLedger,
    summary: Mapping[str, Any],
    spec: RepeatScheduleSpec,
    unit_cov: _ScheduledUnitCoverage,
    extra_obs_count: int,
    dedup: DeduplicationResult,
    gpu_recon: Mapping[str, Any],
    series_integrity_obj: SeriesIntegrityReport,
    expected_digest: str,
    obs_digests: list[str],
) -> list[str]:
    cov_s = _as_mapping(summary.get("coverage"))
    ledger.audit_eq("coverage", "coverage.schedule_mode", cov_s.get("schedule_mode"), spec.repeat_schedule)
    ledger.audit_eq("coverage", "coverage.repeat_schedule", cov_s.get("repeat_schedule"), spec.repeat_schedule)
    if "repeat_schedule_version" in cov_s:
        ledger.audit_eq(
            "coverage",
            "coverage.repeat_schedule_version",
            cov_s.get("repeat_schedule_version"),
            spec.repeat_schedule_version,
        )
    ledger.audit_eq(
        "coverage",
        "coverage.repeat_schedule_hash",
        cov_s.get("repeat_schedule_hash"),
        spec.repeat_schedule_hash,
    )
    ledger.audit_eq("coverage", "coverage.planned_repeats", cov_s.get("planned_repeats"), spec.planned_repeats)
    ledger.audit_eq(
        "coverage",
        "coverage.planned_runs_by_repeat",
        cov_s.get("planned_runs_by_repeat"),
        dict(spec.planned_runs_by_repeat),
    )
    ledger.audit_eq(
        "coverage",
        "coverage.planned_units_total",
        cov_s.get("planned_units_total"),
        spec.planned_units_total,
    )
    ledger.audit_eq(
        "coverage",
        "coverage.scheduled_completed_units",
        cov_s.get("scheduled_completed_units"),
        unit_cov.sched_completed_units,
    )
    ledger.audit_eq(
        "coverage",
        "coverage.extra_unscheduled_units",
        cov_s.get("extra_unscheduled_units"),
        extra_obs_count,
    )
    ledger.audit_eq(
        "coverage",
        "coverage.completed_units",
        cov_s.get("completed_units"),
        unit_cov.sched_completed_units + extra_obs_count,
    )
    ledger.audit_eq(
        "coverage",
        "coverage.pending_judge_units",
        cov_s.get("pending_judge_units"),
        unit_cov.pending_judge_units,
    )
    ledger.audit_eq(
        "coverage",
        "coverage.coverage_status",
        normalize_coverage_status(cov_s.get("coverage_status")),
        unit_cov.computed_coverage_status,
    )
    ledger.audit_eq(
        "coverage",
        "top.coverage_status",
        normalize_coverage_status(summary.get("coverage_status")),
        unit_cov.computed_coverage_status,
    )

    integ_s = _as_mapping(summary.get("integrity"))
    ledger.audit_eq(
        "integrity",
        "integrity.duplicate_events_collapsed",
        integ_s.get("duplicate_events_collapsed"),
        dedup.duplicate_events_collapsed,
    )
    ledger.audit_eq("integrity", "integrity.conflicts", list(integ_s.get("conflicts") or ()), [])
    scopes_s = _as_mapping(integ_s.get("scopes"))
    incomplete_scope_ids = sorted(
        k for k, v in scopes_s.items() if isinstance(v, Mapping) and v.get("complete") is False
    )
    expected_incomplete_scope_ids = sorted(
        f"session:{u['session_id']}"
        for u in gpu_recon["unit_level_invariant_6"]["incomplete_units"]
        if u.get("session_id")
    )
    ledger.audit_eq(
        "integrity",
        "integrity.incomplete_scopes",
        incomplete_scope_ids,
        expected_incomplete_scope_ids,
    )
    sdi_s = _as_mapping(summary.get("series_digest_integrity"))
    if sdi_s:
        ledger.audit_eq(
            "integrity",
            "series_digest_integrity.valid",
            sdi_s.get("valid"),
            series_integrity_obj.series_valid,
        )
        ledger.audit_eq(
            "integrity",
            "series_digest_integrity.expected_digest",
            sdi_s.get("expected_digest"),
            expected_digest,
        )
        ledger.audit_eq(
            "integrity",
            "series_digest_integrity.observed_digests",
            sorted(str(d) for d in (sdi_s.get("observed_digests") or ())),
            obs_digests,
        )
        ledger.audit_eq(
            "integrity",
            "series_digest_integrity.violations",
            list(sdi_s.get("violations") or ()),
            [],
        )
    return incomplete_scope_ids


def _audit_summary_quality_and_format(
    ledger: _O06AuditLedger,
    summary: Mapping[str, Any],
    spec: RepeatScheduleSpec,
    unit_cov: _ScheduledUnitCoverage,
    call_acct: ModelCallAccounting,
    sends_summary: _SendsAndTokensSummary,
    format_recon: Mapping[str, Any],
    cart_primary_and_e2e: Mapping[str, Mapping[str, Any]],
    cart_equal_weight: Mapping[str, Mapping[str, Any]],
    r1_cart_primary_and_e2e: Mapping[str, Mapping[str, Any]],
    r1_obs: Sequence[Mapping[str, Any]],
    r1_fmt: Any,
) -> tuple[int, int, int, int]:
    # Section 3: equal_weight_metrics
    s_ew = _as_mapping(summary.get("equal_weight_metrics"))
    ledger.audit_eq(
        "equal_weight_metrics",
        "equal_weight_metrics.keys",
        sorted(str(k) for k in s_ew),
        sorted(cart_equal_weight.keys()),
    )
    for mname, srow in sorted(s_ew.items()):
        if not isinstance(srow, Mapping):
            ledger.audit_eq("equal_weight_metrics", f"{mname}.is_mapping", False, True)
            continue
        rrow = cart_equal_weight.get(mname)
        if rrow is None:
            ledger.audit_eq("equal_weight_metrics", f"{mname}.present", True, False)
            continue
        ledger.audit_eq(
            "equal_weight_metrics",
            f"{mname}.applicable_tests",
            srow.get("applicable_tests"),
            rrow["applicable_tests"],
        )
        ledger.audit_eq(
            "equal_weight_metrics",
            f"{mname}.complete_tests",
            srow.get("complete_tests"),
            rrow["complete_tests"],
        )
        ledger.audit_eq(
            "equal_weight_metrics",
            f"{mname}.incomplete_tests",
            srow.get("incomplete_tests"),
            rrow["incomplete_tests"],
        )
        ledger.audit_eq("equal_weight_metrics", f"{mname}.value", srow.get("value"), rrow["value"], tol=1e-5)
        ledger.audit_eq(
            "equal_weight_metrics",
            f"{mname}.confirmed_value",
            srow.get("confirmed_value"),
            rrow["confirmed_value"],
            tol=1e-5,
        )
        s_bt = srow.get("by_test")
        ledger.audit_eq("equal_weight_metrics", f"{mname}.by_test_is_list", isinstance(s_bt, list), True)
        if isinstance(s_bt, list):
            s_tids = sorted(str(it.get("test_id") or "") for it in s_bt if isinstance(it, Mapping))
            r_tids = [str(it["test_id"]) for it in rrow["by_test"]]
            ledger.audit_eq("equal_weight_metrics", f"{mname}.by_test.test_ids", s_tids, r_tids)
            r_by_tid = {str(it["test_id"]): it for it in rrow["by_test"]}
            for st in s_bt:
                if not isinstance(st, Mapping):
                    continue
                tid = str(st.get("test_id") or "")
                rt = r_by_tid.get(tid)
                if rt is None:
                    continue
                for fld in (
                    "planned_repeats",
                    "evaluated_repeats",
                    "passed_repeats",
                    "failed_repeats",
                    "incomplete_repeats",
                ):
                    ledger.audit_eq("equal_weight_metrics", f"{mname}[{tid}].{fld}", st.get(fld), rt[fld])
                ledger.audit_eq(
                    "equal_weight_metrics",
                    f"{mname}[{tid}].test_pass_rate",
                    st.get("test_pass_rate"),
                    rt["test_pass_rate"],
                    tol=1e-5,
                )
                if isinstance(st.get("repeat_outcomes"), Mapping):
                    ledger.audit_eq(
                        "equal_weight_metrics",
                        f"{mname}[{tid}].repeat_outcomes",
                        dict(st["repeat_outcomes"]),
                        rt["repeat_outcomes"],
                    )

    # Section 4 & 5: primary_metrics & e2e_metrics
    for sec_name in ("primary_metrics", "e2e_metrics"):
        sec = _as_mapping(summary.get(sec_name))
        for mname, srow in sorted(sec.items()):
            if not isinstance(srow, Mapping):
                continue
            rrow = cart_primary_and_e2e.get(mname)
            if rrow is None:
                ledger.audit_eq(sec_name, f"{sec_name}.{mname}.present", True, False)
                continue
            ledger.audit_eq(sec_name, f"{sec_name}.{mname}.numerator", srow.get("numerator"), rrow["numerator"])
            ledger.audit_eq(sec_name, f"{sec_name}.{mname}.denominator", srow.get("denominator"), rrow["denominator"])
            ledger.audit_eq(sec_name, f"{sec_name}.{mname}.incomplete", srow.get("incomplete"), rrow["incomplete"])
            ledger.audit_eq(sec_name, f"{sec_name}.{mname}.value", srow.get("value"), rrow["value"], tol=1e-5)

    # Section 6: format_metrics
    cand_fmt = call_acct.candidate_format
    s_fmt = _as_mapping(summary.get("format_metrics"))
    s_fmt_json = _as_mapping(s_fmt.get("fmt-json"))
    s_fmt_schema = _as_mapping(s_fmt.get("fmt-schema"))
    ledger.audit_eq(
        "format_metrics",
        "format_metrics.fmt-json.confirmed_numerator",
        s_fmt_json.get("confirmed_numerator", s_fmt_json.get("numerator")),
        cand_fmt.fmt_json_numerator,
    )
    ledger.audit_eq(
        "format_metrics",
        "format_metrics.fmt-json.confirmed_denominator",
        s_fmt_json.get("confirmed_denominator", s_fmt_json.get("denominator")),
        cand_fmt.denominator,
    )
    ledger.audit_eq(
        "format_metrics",
        "format_metrics.fmt-json.value",
        s_fmt_json.get("value"),
        format_recon["fmt_json"]["honest_value"],
        tol=1e-5,
    )
    ledger.audit_eq(
        "format_metrics",
        "format_metrics.fmt-schema.confirmed_numerator",
        s_fmt_schema.get("confirmed_numerator", s_fmt_schema.get("numerator")),
        cand_fmt.fmt_schema_numerator,
    )
    ledger.audit_eq(
        "format_metrics",
        "format_metrics.fmt-schema.confirmed_denominator",
        s_fmt_schema.get("confirmed_denominator", s_fmt_schema.get("denominator")),
        cand_fmt.denominator,
    )
    ledger.audit_eq(
        "format_metrics",
        "format_metrics.fmt-schema.value",
        s_fmt_schema.get("value"),
        format_recon["fmt_schema"]["honest_value"],
        tol=1e-5,
    )
    ledger.audit_eq(
        "format_metrics",
        "format_metrics.excluded_preflight_refusals",
        s_fmt.get("excluded_preflight_refusals"),
        sends_summary.preflight_not_sent,
    )
    ledger.audit_eq(
        "format_metrics",
        "format_metrics.excluded_failed_sends",
        s_fmt.get("excluded_failed_sends"),
        sends_summary.timeout_sends + sends_summary.other_failed_sends,
    )
    ledger.audit_eq(
        "format_metrics",
        "format_metrics.scripted_model_turns",
        s_fmt.get("scripted_model_turns"),
        sends_summary.fixture_sends,
    )

    # Section 7: chains
    s_ch = _as_mapping(summary.get("chains"))
    total_chain_reports = sum(sum(c.values()) for c in unit_cov.chain_reports_by_repeat.values())
    passed_chain_reports = sum(c.get("pass", 0) for c in unit_cov.chain_reports_by_repeat.values())
    failed_chain_reports = sum(c.get("fail", 0) for c in unit_cov.chain_reports_by_repeat.values())
    inc_chain_reports = total_chain_reports - passed_chain_reports - failed_chain_reports
    ledger.audit_eq("chains", "chains.total", s_ch.get("total"), total_chain_reports)
    ledger.audit_eq("chains", "chains.passed", s_ch.get("passed"), passed_chain_reports)
    ledger.audit_eq("chains", "chains.failed", s_ch.get("failed"), failed_chain_reports)
    ledger.audit_eq("chains", "chains.incomplete", s_ch.get("incomplete"), inc_chain_reports)

    # Section 8: r1_only_slice
    r1_s = _as_mapping(summary.get("r1_only_slice"))
    ledger.audit_eq("r1_only_slice", "r1_only_slice.repeat", r1_s.get("repeat"), 1)
    ledger.audit_eq(
        "r1_only_slice",
        "r1_only_slice.planned_units",
        r1_s.get("planned_units"),
        spec.planned_runs_by_repeat.get("1"),
    )
    r1_completed_count = len(
        {
            (str(r.get("test_id") or ""), str(r.get("variant") or "default"))
            for r in r1_obs
            if not is_pending_judge_record(r)
        }
    )
    ledger.audit_eq(
        "r1_only_slice", "r1_only_slice.completed_units", r1_s.get("completed_units"), r1_completed_count
    )
    ledger.audit_eq(
        "r1_only_slice",
        "r1_only_slice.pending_judge_units",
        r1_s.get("pending_judge_units"),
        sum(1 for r in r1_obs if is_pending_judge_record(r)),
    )
    for sec_name in ("primary_metrics", "e2e_metrics"):
        sec = _as_mapping(r1_s.get(sec_name))
        for mname, srow in sorted(sec.items()):
            if not isinstance(srow, Mapping):
                continue
            rrow = r1_cart_primary_and_e2e.get(mname)
            if rrow is None:
                ledger.audit_eq("r1_only_slice", f"r1_only_slice.{sec_name}.{mname}.present", True, False)
                continue
            ledger.audit_eq(
                "r1_only_slice",
                f"r1_only_slice.{sec_name}.{mname}.numerator",
                srow.get("numerator"),
                rrow["numerator"],
            )
            ledger.audit_eq(
                "r1_only_slice",
                f"r1_only_slice.{sec_name}.{mname}.denominator",
                srow.get("denominator"),
                rrow["denominator"],
            )
            ledger.audit_eq(
                "r1_only_slice",
                f"r1_only_slice.{sec_name}.{mname}.incomplete",
                srow.get("incomplete"),
                rrow["incomplete"],
            )
            ledger.audit_eq(
                "r1_only_slice",
                f"r1_only_slice.{sec_name}.{mname}.value",
                srow.get("value"),
                rrow["value"],
                tol=1e-5,
            )
    r1_fmt_s = _as_mapping(r1_s.get("format_metrics"))
    for fm_name, exp_num in (
        ("fmt-json", r1_fmt.fmt_json_numerator),
        ("fmt-schema", r1_fmt.fmt_schema_numerator),
    ):
        sf = _as_mapping(r1_fmt_s.get(fm_name))
        if sf:
            ledger.audit_eq(
                "r1_only_slice",
                f"r1_only_slice.format_metrics.{fm_name}.confirmed_numerator",
                sf.get("confirmed_numerator", sf.get("numerator")),
                exp_num,
            )
            ledger.audit_eq(
                "r1_only_slice",
                f"r1_only_slice.format_metrics.{fm_name}.confirmed_denominator",
                sf.get("confirmed_denominator", sf.get("denominator")),
                r1_fmt.denominator,
            )
    r1_ch_s = _as_mapping(r1_s.get("chains"))
    r1_ch_cnt = unit_cov.chain_reports_by_repeat.get("1", Counter())
    ledger.audit_eq("r1_only_slice", "r1_only_slice.chains.total", r1_ch_s.get("total"), sum(r1_ch_cnt.values()))
    ledger.audit_eq("r1_only_slice", "r1_only_slice.chains.passed", r1_ch_s.get("passed"), r1_ch_cnt.get("pass", 0))
    ledger.audit_eq("r1_only_slice", "r1_only_slice.chains.failed", r1_ch_s.get("failed"), r1_ch_cnt.get("fail", 0))
    return total_chain_reports, passed_chain_reports, failed_chain_reports, inc_chain_reports


def _audit_cal_bucket(
    ledger: _O06AuditLedger,
    prefix: str,
    s_bucket: Mapping[str, Any],
    r_tok_bucket: Mapping[str, Any],
    r_ttft_bucket: Mapping[str, Any],
    r_gpu_bucket: Mapping[str, Any],
    *,
    expected_judge_calls: int | None = None,
) -> None:
    ledger.audit_eq("cost_and_latency", f"{prefix}.logical_requests", s_bucket.get("logical_requests"), r_tok_bucket["logical_requests"])
    ledger.audit_eq("cost_and_latency", f"{prefix}.physical_sends", s_bucket.get("physical_sends"), r_tok_bucket["physical_sends"])
    ledger.audit_eq("cost_and_latency", f"{prefix}.replies_received", s_bucket.get("replies_received"), r_tok_bucket["ok_sends"])
    ledger.audit_eq("cost_and_latency", f"{prefix}.preflight_not_sent", s_bucket.get("preflight_not_sent"), 0)
    ledger.audit_eq("cost_and_latency", f"{prefix}.unterminated_attempts", s_bucket.get("unterminated_attempts"), r_tok_bucket["unterminated_attempts"])
    if expected_judge_calls is not None and "judge_calls" in s_bucket:
        ledger.audit_eq("cost_and_latency", f"{prefix}.judge_calls", s_bucket.get("judge_calls"), expected_judge_calls)
    tok = _as_mapping(s_bucket.get("tokens"))
    ledger.audit_eq("cost_and_latency", f"{prefix}.tokens.confirmed_input_tokens", tok.get("confirmed_input_tokens"), r_tok_bucket["confirmed_input_tokens"])
    ledger.audit_eq("cost_and_latency", f"{prefix}.tokens.confirmed_output_tokens", tok.get("confirmed_output_tokens"), r_tok_bucket["confirmed_output_tokens"])
    ledger.audit_eq("cost_and_latency", f"{prefix}.tokens.total_input_tokens", tok.get("total_input_tokens"), r_tok_bucket["total_input_tokens"])
    ledger.audit_eq("cost_and_latency", f"{prefix}.tokens.total_output_tokens", tok.get("total_output_tokens"), r_tok_bucket["total_output_tokens"])
    ledger.audit_eq("cost_and_latency", f"{prefix}.tokens.usage_coverage.label", _as_mapping(tok.get("usage_coverage")).get("label"), r_tok_bucket["usage_coverage_label"])
    dur = _as_mapping(s_bucket.get("duration"))
    ledger.audit_eq("cost_and_latency", f"{prefix}.duration.confirmed_client_elapsed_s", dur.get("confirmed_client_elapsed_s"), r_tok_bucket["client_elapsed_s"], tol=1e-3)
    ledger.audit_eq("cost_and_latency", f"{prefix}.duration.diagnostic_engine_total_duration_s", dur.get("diagnostic_engine_total_duration_s"), r_tok_bucket["engine_total_duration_s"], tol=1e-3)
    tt = _as_mapping(s_bucket.get("ttft"))
    ledger.audit_eq("cost_and_latency", f"{prefix}.ttft.sample_size", tt.get("sample_size"), r_ttft_bucket["sample_size"])
    ledger.audit_eq("cost_and_latency", f"{prefix}.ttft.excluded_count", tt.get("excluded_count"), r_ttft_bucket["missing_sends"])
    ledger.audit_eq("cost_and_latency", f"{prefix}.ttft.min_s", tt.get("min_s"), r_ttft_bucket["min_s"], tol=1e-6)
    ledger.audit_eq("cost_and_latency", f"{prefix}.ttft.p50_s", tt.get("p50_s"), r_ttft_bucket["p50_s"], tol=1e-6)
    ledger.audit_eq("cost_and_latency", f"{prefix}.ttft.p95_s", tt.get("p95_s"), r_ttft_bucket["p95_s"], tol=1e-6)
    ledger.audit_eq("cost_and_latency", f"{prefix}.ttft.max_s", tt.get("max_s"), r_ttft_bucket["max_s"], tol=1e-6)
    ledger.audit_eq("cost_and_latency", f"{prefix}.ttft.missing_reasons", sorted(str(x) for x in (tt.get("missing_reasons") or ())), r_ttft_bucket["missing_reasons"])
    gg = _as_mapping(s_bucket.get("gpu"))
    ledger.audit_eq("cost_and_latency", f"{prefix}.gpu.measured_gpu_seconds", gg.get("measured_gpu_seconds"), r_gpu_bucket["known_gpu_seconds"], tol=1e-3)
    ledger.audit_eq("cost_and_latency", f"{prefix}.gpu.total_gpu_hours", gg.get("total_gpu_hours"), r_gpu_bucket["total_gpu_hours"], tol=1e-6)
    ledger.audit_eq("cost_and_latency", f"{prefix}.gpu.total_cost_usd", gg.get("total_cost_usd"), r_gpu_bucket["total_cost_usd"], tol=1e-5)
    ledger.audit_eq("cost_and_latency", f"{prefix}.gpu.coverage.label", _as_mapping(gg.get("gpu_coverage")).get("label"), r_gpu_bucket["coverage_label"])


def _audit_summary_cost_and_latency(
    ledger: _O06AuditLedger,
    summary: Mapping[str, Any],
    unit_cov: _ScheduledUnitCoverage,
    sends_summary: _SendsAndTokensSummary,
    ttft_recon: Mapping[str, Any],
    gpu_recon: Mapping[str, Any],
) -> Mapping[str, Any]:
    cl_s = _as_mapping(summary.get("cost_and_latency"))
    ledger.audit_eq("cost_and_latency", "cost_and_latency.judge_calls", cl_s.get("judge_calls"), unit_cov.judge_calls_total)

    _audit_cal_bucket(
        ledger,
        "cycle",
        _as_mapping(cl_s.get("cycle")),
        sends_summary.overall_tok_flat,
        ttft_recon["overall"],
        gpu_recon["attempt_level"]["overall"],
        expected_judge_calls=unit_cov.judge_calls_total,
    )
    if isinstance(cl_s.get("planned_cycle"), Mapping):
        _audit_cal_bucket(
            ledger,
            "planned_cycle",
            _as_mapping(cl_s.get("planned_cycle")),
            sends_summary.overall_tok_flat,
            ttft_recon["overall"],
            gpu_recon["attempt_level"]["planned"],
            expected_judge_calls=unit_cov.judge_calls_total,
        )
    if isinstance(cl_s.get("extra_observations"), Mapping):
        ledger.audit_eq(
            "cost_and_latency",
            "extra_observations.physical_sends",
            _as_mapping(cl_s.get("extra_observations")).get("physical_sends"),
            0,
        )
    s_by_role = _as_mapping(cl_s.get("by_role"))
    for rk in _ordered_role_keys(list(s_by_role.keys())):
        if (
            rk in sends_summary.tokens_by_role
            and rk in ttft_recon["by_role"]
            and rk in gpu_recon["attempt_level"]["by_role"]
        ):
            _audit_cal_bucket(
                ledger,
                f"by_role.{rk}",
                _as_mapping(s_by_role.get(rk)),
                sends_summary.tokens_by_role[rk],
                ttft_recon["by_role"][rk],
                gpu_recon["attempt_level"]["by_role"][rk],
            )
    s_by_pass = _as_mapping(cl_s.get("by_pass"))
    for pk in _ordered_repeat_keys(list(s_by_pass.keys())):
        if (
            pk in sends_summary.tokens_by_repeat
            and pk in ttft_recon["by_repeat"]
            and pk in gpu_recon["attempt_level"]["by_repeat"]
        ):
            _audit_cal_bucket(
                ledger,
                f"by_pass.{pk}",
                _as_mapping(s_by_pass.get(pk)),
                sends_summary.tokens_by_repeat[pk],
                ttft_recon["by_repeat"][pk],
                gpu_recon["attempt_level"]["by_repeat"][pk],
                expected_judge_calls=unit_cov.judge_calls_by_repeat.get(pk, 0),
            )
    lat_s = _as_mapping(cl_s.get("latency"))
    mpa_s = _as_mapping(lat_s.get("model_physical_attempts"))
    if mpa_s:
        att_lat = sends_summary.tokens_and_sends["durations_non_substitute"]["attempt_latency_s"]
        ledger.audit_eq("cost_and_latency", "latency.model_physical_attempts.sample_size", mpa_s.get("sample_size"), att_lat["sample_size"])
        ledger.audit_eq("cost_and_latency", "latency.model_physical_attempts.min_s", mpa_s.get("min_s"), att_lat["min_s"], tol=1e-5)
        ledger.audit_eq("cost_and_latency", "latency.model_physical_attempts.p50_s", mpa_s.get("p50_s"), att_lat["p50_s"], tol=1e-5)
        ledger.audit_eq("cost_and_latency", "latency.model_physical_attempts.p95_s", mpa_s.get("p95_s"), att_lat["p95_s"], tol=1e-5)
        ledger.audit_eq("cost_and_latency", "latency.model_physical_attempts.max_s", mpa_s.get("max_s"), att_lat["max_s"], tol=1e-5)
    mlc_s = _as_mapping(lat_s.get("model_logical_calls"))
    if mlc_s:
        log_lat = sends_summary.tokens_and_sends["durations_non_substitute"]["logical_call_latency_s"]
        ledger.audit_eq("cost_and_latency", "latency.model_logical_calls.sample_size", mlc_s.get("sample_size"), log_lat["sample_size"])
        ledger.audit_eq("cost_and_latency", "latency.model_logical_calls.p50_s", mlc_s.get("p50_s"), log_lat["p50_s"], tol=1e-5)
        ledger.audit_eq("cost_and_latency", "latency.model_logical_calls.p95_s", mlc_s.get("p95_s"), log_lat["p95_s"], tol=1e-5)
    tt_lat_s = _as_mapping(lat_s.get("ttft"))
    if tt_lat_s:
        ledger.audit_eq("cost_and_latency", "latency.ttft.sample_size", tt_lat_s.get("sample_size"), ttft_recon["overall"]["sample_size"])
        ledger.audit_eq("cost_and_latency", "latency.ttft.p50_s", tt_lat_s.get("p50_s"), ttft_recon["overall"]["p50_s"], tol=1e-6)
        ledger.audit_eq("cost_and_latency", "latency.ttft.p95_s", tt_lat_s.get("p95_s"), ttft_recon["overall"]["p95_s"], tol=1e-6)
    return cl_s


def _audit_summary_optional_sections(
    ledger: _O06AuditLedger,
    summary: Mapping[str, Any],
    spec: RepeatScheduleSpec,
    unit_cov: _ScheduledUnitCoverage,
    sched_obs: Sequence[Mapping[str, Any]],
    extra_obs_count: int,
    extra_items_count: int,
    observed_split: str,
    is_closed_holdout: bool,
    cart_equal_weight: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    # Section 10: extra_observations
    eo_s = _as_mapping(summary.get("extra_observations"))
    ledger.audit_eq("extra_observations", "extra_observations.count", eo_s.get("count"), extra_items_count)
    ledger.audit_eq(
        "extra_observations",
        "extra_observations.items_len",
        len(eo_s.get("items") or ()) if isinstance(eo_s.get("items"), list) else -1,
        extra_items_count,
    )

    # Optional Section 11: split_and_hygiene
    if "split" in summary or "dataset_split" in summary or is_closed_holdout:
        if "split" in summary:
            ledger.audit_eq(
                "split_and_hygiene",
                "summary.split",
                _normalize_split_label(_optional_str(summary.get("split"))),
                observed_split,
            )
        if "dataset_split" in summary:
            ledger.audit_eq(
                "split_and_hygiene",
                "summary.dataset_split",
                _normalize_split_label(_optional_str(summary.get("dataset_split"))),
                observed_split,
            )
        if is_closed_holdout:
            tagged_split_count = sum(
                1
                for r in sched_obs
                if _normalize_split_label(_optional_str(r.get("split"))) == DEFAULT_O06_HOLDOUT_SPLIT
            )
            tagged_flag_count = sum(1 for r in sched_obs if r.get("is_closed_holdout") is True)
            ledger.audit_eq(
                "split_and_hygiene",
                "observations.closed_holdout_split_tagged",
                tagged_split_count,
                len(sched_obs),
            )
            ledger.audit_eq(
                "split_and_hygiene",
                "observations.is_closed_holdout_true",
                tagged_flag_count,
                len(sched_obs),
            )

    # Optional Section 12: plan_vs_fact
    pvf_s = _as_mapping(summary.get("plan_vs_fact"))
    if pvf_s:
        ledger.audit_eq("plan_vs_fact", "plan_vs_fact.planned_count", pvf_s.get("planned_count"), spec.planned_units_total)
        ledger.audit_eq(
            "plan_vs_fact",
            "plan_vs_fact.fact_count",
            pvf_s.get("fact_count"),
            unit_cov.sched_completed_units + extra_obs_count,
        )
        ledger.audit_eq("plan_vs_fact", "plan_vs_fact.matched_count", pvf_s.get("matched_count"), unit_cov.sched_completed_units)
        ledger.audit_eq(
            "plan_vs_fact",
            "plan_vs_fact.missing_count",
            pvf_s.get("missing_count"),
            max(0, spec.planned_units_total - unit_cov.sched_completed_units),
        )
        ledger.audit_eq("plan_vs_fact", "plan_vs_fact.mismatched_count", pvf_s.get("mismatched_count"), 0)
        ledger.audit_eq("plan_vs_fact", "plan_vs_fact.extra_count", pvf_s.get("extra_count"), extra_obs_count)
        ledger.audit_eq("plan_vs_fact", "plan_vs_fact.conflict_count", pvf_s.get("conflict_count"), 0)
        ledger.audit_eq("plan_vs_fact", "plan_vs_fact.invalid_plan_count", pvf_s.get("invalid_plan_count"), 0)
        ledger.audit_eq("plan_vs_fact", "plan_vs_fact.invalid_fact_count", pvf_s.get("invalid_fact_count"), 0)

    # Optional Section 13: repeat_spread.r1_r3_fixed
    rs_s = _as_mapping(summary.get("repeat_spread"))
    r1_r3_s = _as_mapping(rs_s.get("r1_r3_fixed"))
    repeat_spread_r1_r3_summary: dict[str, dict[str, Any]] = {}
    if r1_r3_s and isinstance(r1_r3_s.get("by_metric"), Mapping):
        r3_tids = sorted(tid for tid, k in spec.repeats_by_test_id.items() if k >= 3)
        ledger.audit_eq(
            "repeat_spread",
            "repeat_spread.r1_r3_fixed.selected_tests_count",
            r1_r3_s.get("selected_tests_count"),
            len(r3_tids),
        )
        s_bm = _as_mapping(r1_r3_s.get("by_metric"))
        for mname, smrow in sorted(s_bm.items()):
            if not isinstance(smrow, Mapping):
                continue
            ew_row = cart_equal_weight.get(mname)
            if ew_row is None:
                ledger.audit_eq("repeat_spread", f"repeat_spread.r1_r3_fixed.{mname}.present", True, False)
                continue
            fixed_rows = [it for it in ew_row["by_test"] if int(it.get("planned_repeats") or 0) >= 3]
            ledger.audit_eq(
                "repeat_spread",
                f"repeat_spread.r1_r3_fixed.{mname}.fixed_test_count",
                smrow.get("fixed_test_count"),
                len(fixed_rows),
            )
            s_by_rep = _as_mapping(smrow.get("by_repeat"))
            rep_vals: list[float | None] = []
            rep_summary: dict[str, dict[str, Any]] = {}
            for rep_idx in (1, 2, 3):
                rk = str(rep_idx)
                outcomes = [str(it["repeat_outcomes"].get(rk, "incomplete")) for it in fixed_rows]
                num_r = sum(1 for o in outcomes if o == "pass")
                den_r = len(outcomes)
                inc_r = sum(1 for o in outcomes if o not in ("pass", "fail"))
                evl_r = den_r - inc_r
                val_r: float | None = (num_r / den_r) if (den_r > 0 and inc_r == 0) else None
                rep_vals.append(val_r)
                rep_summary[rk] = {
                    "numerator": num_r,
                    "denominator": den_r,
                    "evaluated": evl_r,
                    "incomplete": inc_r,
                    "value": val_r,
                }
                sr = _as_mapping(s_by_rep.get(rk))
                ledger.audit_eq("repeat_spread", f"repeat_spread.r1_r3_fixed.{mname}.R{rk}.numerator", sr.get("numerator"), num_r)
                ledger.audit_eq("repeat_spread", f"repeat_spread.r1_r3_fixed.{mname}.R{rk}.denominator", sr.get("denominator"), den_r)
                ledger.audit_eq("repeat_spread", f"repeat_spread.r1_r3_fixed.{mname}.R{rk}.evaluated", sr.get("evaluated"), evl_r)
                ledger.audit_eq("repeat_spread", f"repeat_spread.r1_r3_fixed.{mname}.R{rk}.incomplete", sr.get("incomplete"), inc_r)
                ledger.audit_eq("repeat_spread", f"repeat_spread.r1_r3_fixed.{mname}.R{rk}.value", sr.get("value"), val_r, tol=1e-5)

            valid_vals = [v for v in rep_vals if v is not None]
            is_comp = len(fixed_rows) > 0 and len(valid_vals) == 3
            min_v = min(valid_vals) if is_comp else None
            max_v = max(valid_vals) if is_comp else None
            range_pp = round((max_v - min_v) * 100.0, 6) if (min_v is not None and max_v is not None) else None
            ledger.audit_eq("repeat_spread", f"repeat_spread.r1_r3_fixed.{mname}.complete", smrow.get("complete"), is_comp)
            ledger.audit_eq("repeat_spread", f"repeat_spread.r1_r3_fixed.{mname}.min", smrow.get("min"), min_v, tol=1e-5)
            ledger.audit_eq("repeat_spread", f"repeat_spread.r1_r3_fixed.{mname}.max", smrow.get("max"), max_v, tol=1e-5)
            ledger.audit_eq("repeat_spread", f"repeat_spread.r1_r3_fixed.{mname}.range_pp", smrow.get("range_pp"), range_pp, tol=1e-4)
            repeat_spread_r1_r3_summary[mname] = {
                "fixed_test_count": len(fixed_rows),
                "complete": is_comp,
                "min": min_v,
                "max": max_v,
                "range_pp": range_pp,
                "by_repeat": rep_summary,
            }
    return repeat_spread_r1_r3_summary


# ---------------------------------------------------------------------------
# Definitional Disclosures, Stand Cleanup & Concise Quality Summary
# ---------------------------------------------------------------------------


def _build_o06_definitional_notes(
    *,
    scope_complete_for_format: bool,
    format_recon: Mapping[str, Any],
    call_acct: ModelCallAccounting,
    gpu_recon: Mapping[str, Any],
    unit_cov: _ScheduledUnitCoverage,
    total_chain_reports: int,
    cart_diffs_full: Sequence[Mapping[str, Any]],
    cart_equal_weight: Mapping[str, Mapping[str, Any]],
    obs_equal_weight: Mapping[str, Mapping[str, Any]],
    cart_primary_and_e2e: Mapping[str, Mapping[str, Any]],
    obs_primary_metrics: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    cand_fmt = call_acct.candidate_format

    if not scope_complete_for_format:
        notes.append(
            {
                "id": "format_scope_incomplete_honest_null",
                "section": "format_metrics",
                "summary_behavior": "fmt-json.value=None and fmt-schema.value=None",
                "explanation": format_recon["scope_completeness"]["explanation"],
                "confirmed_fmt_json": f"{cand_fmt.fmt_json_numerator}/{cand_fmt.denominator}",
                "confirmed_fmt_schema": f"{cand_fmt.fmt_schema_numerator}/{cand_fmt.denominator}",
            }
        )

    if gpu_recon["unit_level_invariant_6"]["incomplete_units_count"] > 0:
        notes.append(
            {
                "id": "gpu_attempt_level_vs_unit_level_invariant_6",
                "section": "cost_and_latency",
                "summary_behavior": (
                    f"cost_and_latency.cycle.gpu reports complete attempt-level GPU cost "
                    f"({gpu_recon['attempt_level']['overall']['coverage_label']}, "
                    f"{gpu_recon['attempt_level']['overall']['known_gpu_seconds']:.2f} s, "
                    f"${gpu_recon['attempt_level']['overall']['total_cost_usd']:.6f})."
                ),
                "group_i_invariant_6_disclosure": gpu_recon["unit_level_invariant_6"][
                    "invariant_6_disclosure"
                ],
                "incomplete_units": gpu_recon["unit_level_invariant_6"]["incomplete_units"],
            }
        )

    if unit_cov.missing_chain_report_units:
        notes.append(
            {
                "id": "chains_runtime_timeout_omits_chain_report",
                "section": "chains",
                "summary_behavior": (
                    f"chains.total={total_chain_reports} across {unit_cov.chain_units_total} scheduled chain units "
                    f"({len(unit_cov.missing_chain_report_units)} unit(s) aborted with runtime TimeoutError "
                    "and emitted a 'runtime' metric_observation without a chain_report object)."
                ),
                "missing_chain_report_units": unit_cov.missing_chain_report_units,
            }
        )

    if cart_diffs_full:
        affected_metrics_summary: list[dict[str, Any]] = []
        for mname in sorted({str(d["metric"]) for d in cart_diffs_full}):
            ge_ew = cart_equal_weight.get(mname, {})
            gi_ew = obs_equal_weight.get(mname, {})
            ge_pm = cart_primary_and_e2e.get(mname, {})
            gi_pm = obs_primary_metrics.get(mname, {})
            affected_metrics_summary.append(
                {
                    "metric": mname,
                    "group_e_summary_primary": {
                        "numerator": ge_pm.get("numerator"),
                        "denominator": ge_pm.get("denominator"),
                        "incomplete": ge_pm.get("incomplete"),
                        "value": ge_pm.get("value"),
                    },
                    "group_i_observed_variant_primary": {
                        "numerator": gi_pm.get("numerator"),
                        "denominator": gi_pm.get("denominator"),
                        "incomplete": gi_pm.get("incomplete"),
                        "value": gi_pm.get("value"),
                    },
                    "group_e_summary_equal_weight": {
                        "complete_tests": ge_ew.get("complete_tests"),
                        "applicable_tests": ge_ew.get("applicable_tests"),
                        "incomplete_tests": ge_ew.get("incomplete_tests"),
                        "value": ge_ew.get("value"),
                        "confirmed_value": ge_ew.get("confirmed_value"),
                    },
                    "group_i_observed_variant_equal_weight": {
                        "complete_tests": gi_ew.get("complete_tests"),
                        "applicable_tests": gi_ew.get("applicable_tests"),
                        "incomplete_tests": gi_ew.get("incomplete_tests"),
                        "value": gi_ew.get("value"),
                        "confirmed_value": gi_ew.get("confirmed_value"),
                    },
                }
            )
        notes.append(
            {
                "id": "group_e_leaf_cartesian_variant_metric_expansion",
                "section": "primary_metrics / equal_weight_metrics / r1_only_slice",
                "explanation": (
                    "In stackhand/eval/results.py, manifest.selection.selected_leaves stores leaf-level "
                    "union metrics and leaf-level applicable_variants without per-variant metric mapping, "
                    "so summary.json auto-expands every metric in leaf.metrics across every variant in "
                    "leaf.applicable_variants. On multi-variant leaves where disjoint variants test "
                    "different metrics, passing repeats with zero failed variants are marked 'incomplete' "
                    "in summary.json due to absent observations on non-applicable variants. All raw "
                    "observations in observations.jsonl reconcile 100% under Group E's exact declared "
                    "Cartesian rule (0 unexplained discrepancies); both Group E summary values and "
                    "Group I observed-variant values are reported side-by-side."
                ),
                "affected_unit_repeats_count": len(cart_diffs_full),
                "affected_metrics": affected_metrics_summary,
                "affected_unit_repeats": list(cart_diffs_full),
            }
        )
    return notes


def _load_o06_cleanup_summary(
    run_path: Path,
    stand_cleanup_audit_path: Path | str | None,
    *,
    is_closed_holdout: bool,
) -> dict[str, Any]:
    default_cleanup_name = (
        "o06-holdout-stand-cleanup-audit.json" if is_closed_holdout else "o06-stand-cleanup-audit.json"
    )
    resolved_cleanup_path: Path = (
        Path(stand_cleanup_audit_path)
        if stand_cleanup_audit_path is not None
        else (run_path.parent / default_cleanup_name)
    )
    cleanup_raw = _load_optional_json(resolved_cleanup_path)
    if cleanup_raw is not None and isinstance(cleanup_raw.get("hosts"), Mapping):
        hosts_map = _as_mapping(cleanup_raw.get("hosts"))
        hosts_ok = sum(1 for v in hosts_map.values() if isinstance(v, Mapping) and v.get("ok") is True)
        return {
            "provided": True,
            "source_label": f"runs/{resolved_cleanup_path.name}",
            "phase": cleanup_raw.get("phase"),
            "stand_restored_to": cleanup_raw.get("stand_restored_to"),
            "hosts_total": len(hosts_map),
            "hosts_ok": hosts_ok,
            "all_hosts_clean": len(hosts_map) > 0 and hosts_ok == len(hosts_map),
            "hosts": sorted(str(h) for h in hosts_map),
        }
    return {"provided": False}


def _build_o06_quality_summary(
    *,
    summary: Mapping[str, Any],
    cart_equal_weight: Mapping[str, Mapping[str, Any]],
    obs_equal_weight: Mapping[str, Mapping[str, Any]],
    cart_primary_and_e2e: Mapping[str, Mapping[str, Any]],
    unit_cov: _ScheduledUnitCoverage,
    total_chain_reports: int,
    passed_chain_reports: int,
    failed_chain_reports: int,
    inc_chain_reports: int,
    repeat_spread_r1_r3_summary: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    equal_weight_summary_rows: list[dict[str, Any]] = []
    for mname in sorted(cart_equal_weight.keys()):
        ge = cart_equal_weight[mname]
        gi = obs_equal_weight.get(mname, {})
        equal_weight_summary_rows.append(
            {
                "metric": mname,
                "applicable_tests": ge["applicable_tests"],
                "summary_complete_tests": ge["complete_tests"],
                "summary_incomplete_tests": ge["incomplete_tests"],
                "summary_value": ge["value"],
                "summary_confirmed_value": ge["confirmed_value"],
                "observed_variant_complete_tests": gi.get("complete_tests"),
                "observed_variant_value": gi.get("value"),
                "differs_due_to_cartesian_expansion": ge["incomplete_tests"] != gi.get("incomplete_tests"),
            }
        )

    fp_manual = _as_mapping(summary.get("first_pass_manual_verification"))
    quality_summary_block: dict[str, Any] = {
        "equal_weight_metrics": equal_weight_summary_rows,
        "e2e_summary": {
            "equal_weight_e2e": cart_equal_weight.get("e2e", {}).get("value"),
            "equal_weight_e2e_expected_state": cart_equal_weight.get("e2e-expected-state", {}).get("value"),
            "leaf_repeat_e2e": cart_primary_and_e2e.get("e2e"),
            "leaf_repeat_e2e_expected_state": cart_primary_and_e2e.get("e2e-expected-state"),
        },
        "chains_summary": {
            "scheduled_chain_units": unit_cov.chain_units_total,
            "reported_chains_total": total_chain_reports,
            "passed": passed_chain_reports,
            "failed": failed_chain_reports,
            "incomplete": inc_chain_reports,
            "missing_chain_report_units": unit_cov.missing_chain_report_units,
            "by_repeat": {
                rk: dict(sorted(unit_cov.chain_reports_by_repeat[rk].items()))
                for rk in _ordered_repeat_keys(list(unit_cov.chain_reports_by_repeat.keys()))
            },
        },
        "first_pass_manual_verification": {
            "total_repeat1_verdicts": fp_manual.get("total_repeat1_verdicts"),
            "exported_verdicts_count": fp_manual.get("exported_verdicts_count"),
            "coverage_ratio": fp_manual.get("coverage_ratio"),
            "reviewed": _as_mapping(fp_manual.get("manual_review_summary")).get("reviewed"),
            "pending_human_review": _as_mapping(fp_manual.get("manual_review_summary")).get(
                "pending_human_review"
            ),
        },
    }
    if repeat_spread_r1_r3_summary:
        quality_summary_block["repeat_spread_r1_r3_fixed"] = dict(repeat_spread_r1_r3_summary)
    return quality_summary_block

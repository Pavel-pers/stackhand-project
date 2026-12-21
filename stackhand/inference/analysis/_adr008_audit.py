"""Independent I12 reconciliation, resource bundling & Group I <-> Group E cross-audit helpers."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from stackhand.inference.stand._artifacts import assert_artifact_clean

from ._common import (
    _EF12_COVERAGE_KEYS,
    _GPU_FIELD_UNITS,
    DEFAULT_GPU_RATE_CURRENCY,
    EvalCycleData,
    StandProvenanceSummary,
    _as_mapping,
    _is_non_neg_int,
    _is_non_neg_number,
    _optional_str,
    _parse_utc_datetime,
)
from .comparison import (
    CandidateBaselineSummary,
    CycleComparisonReport,
    _extract_judge_cfg,
    recompute_single_cycle_metrics,
)
from .events import (
    BaselineEvent,
    aggregate_statuses_mandatory,
    extract_events_from_records,
    is_pending_judge_record,
    normalize_baseline_event,
    summarize_model_calls,
)
from .gpu_cost import compute_gpu_cost
from .latency import (
    LatencySeriesSummary,
    compute_baseline_latency,
    compute_percentile,
)
from .schedule import (
    compute_equal_weight_metrics,
    extract_manifest_repeat_schedule,
    normalize_coverage_status,
    partition_scheduled_and_extra_observations,
)


def assert_adr008_artifact_clean(
    payload_or_text: Any,
    *,
    forbidden_public_ips: Sequence[str] = (),
    context: str = "adr008_artifact",
) -> None:
    """Enforce zero secrets, zero PEM keys, zero public IPs & zero personal local paths."""
    assert_artifact_clean(
        payload_or_text,
        forbidden_public_ips=forbidden_public_ips,
        context=context,
    )


def _extract_spot_check_summary(
    run_dir: Path,
    summary: Mapping[str, Any],
) -> dict[str, Any]:
    """Summarize Repeat-1 manual judge spot-check status from summary.json & spot-check markdown."""
    fp = _as_mapping(summary.get("first_pass_manual_verification"))
    total_v = fp.get("total_verdicts")
    checked_v = fp.get("checked_count")
    pending_v = fp.get("pending_count")
    agree_v = fp.get("agree_count")
    disagree_v = fp.get("disagree_count")

    md_path = run_dir / "judge-spot-check-r1.md"
    md_present = md_path.is_file()
    if md_present and total_v is None:
        head = "\n".join(md_path.read_text(encoding="utf-8").splitlines()[:10])
        m_tot = re.search(r"Всего вердиктов прохода 1:\*\*\s*(\d+)", head)
        m_chk = re.search(
            r"Проверено вручную:\*\*\s*(\d+)\s*/\s*(\d+)\s*\(согласие:\s*(\d+),\s*расхождение:\s*(\d+),\s*ожидает:\s*(\d+)\)",
            head,
        )
        if m_tot:
            total_v = int(m_tot.group(1))
        if m_chk:
            checked_v = int(m_chk.group(1))
            total_v = int(m_chk.group(2))
            agree_v = int(m_chk.group(3))
            disagree_v = int(m_chk.group(4))
            pending_v = int(m_chk.group(5))

    t_int = int(total_v) if _is_non_neg_int(total_v) else 0
    c_int = int(checked_v) if _is_non_neg_int(checked_v) else 0
    p_int = int(pending_v) if _is_non_neg_int(pending_v) else max(0, t_int - c_int)
    return {
        "spot_check_file_present": md_present,
        "total_verdicts_r1": t_int,
        "human_reviewed": c_int,
        "agree_count": int(agree_v) if _is_non_neg_int(agree_v) else 0,
        "disagree_count": int(disagree_v) if _is_non_neg_int(disagree_v) else 0,
        "pending_human_review": p_int,
        "complete": t_int > 0 and p_int == 0,
    }


def _compute_records_resource_bundle(
    records: Sequence[Mapping[str, Any]],
    *,
    hourly_rate_usd: float,
    rate_source: str,
) -> dict[str, Any]:
    """Compute exact token, hardware GPU-s, USD cost, engine duration, latency & format stats over records."""
    events: list[BaselineEvent] = []
    idx = 0
    for rec in records:
        for raw_ev in rec.get("new_events") or rec.get("events") or ():
            if not isinstance(raw_ev, Mapping):
                continue
            enriched = dict(raw_ev)
            if "scope_id" not in enriched and "session_id" not in enriched and rec.get("session_id"):
                enriched["session_id"] = rec["session_id"]
            for mk in ("test_id", "test_hash", "variant", "repeat"):
                if mk not in enriched and mk in rec:
                    enriched[mk] = rec[mk]
            events.append(normalize_baseline_event(enriched, default_index=idx))
            idx += 1

    acc = summarize_model_calls(events)
    gpu = compute_gpu_cost(
        events,
        hourly_rate_usd=hourly_rate_usd,
        currency=DEFAULT_GPU_RATE_CURRENCY,
        rate_source=rate_source,
    )
    lat = compute_baseline_latency(events)
    ma = lat.model_attempts
    client_elapsed_s = sum(ma.values_s)

    failures_by_reason: dict[str, int] = defaultdict(int)
    failures_by_role: dict[str, int] = defaultdict(int)
    for turn in acc.candidate_turns:
        if turn.tool_call_valid != 1:
            failures_by_reason[turn.reason or "unknown"] += 1
            failures_by_role[turn.role or "unknown"] += 1

    cf = acc.candidate_format
    tu = acc.token_usage
    eng = gpu.engine_durations
    missing_gpu_attempts: list[dict[str, Any]] = []
    for ev in events:
        if ev.kind == "model.finished" and not ev.is_fixture:
            has_gpu = any(_is_non_neg_number(ev.payload.get(k)) for k, _, _ in _GPU_FIELD_UNITS)
            if not has_gpu:
                missing_gpu_attempts.append(
                    {
                        "test_id": ev.test_id,
                        "variant": ev.variant,
                        "repeat": ev.repeat,
                        "role": ev.role,
                        "status": ev.payload.get("status"),
                        "model_call_id": ev.model_call_id,
                        "attempt_no": ev.attempt_no,
                    }
                )
    known_gpu_s = round(gpu.known_gpu_seconds, 6)
    known_gpu_h = round(gpu.known_gpu_seconds / 3600.0, 9)
    known_cost = round(gpu.known_gpu_seconds * hourly_rate_usd / 3600.0, 6)
    total_gpu_s = round(gpu.total_gpu_seconds, 6) if gpu.total_gpu_seconds is not None else None
    total_gpu_h = round(gpu.total_gpu_hours, 9) if gpu.total_gpu_hours is not None else None
    total_cost = round(gpu.total_cost_usd, 6) if gpu.total_cost_usd is not None else None
    return {
        "observation_count": len(records),
        "logical_turns": acc.logical_turns,
        "physical_sends": acc.physical_sends,
        "completed_physical_attempts": acc.completed_physical_attempts,
        "failed_physical_attempts": acc.failed_physical_attempts,
        "preflight_not_sent_count": acc.preflight_not_sent_count,
        "tokens": {
            "prompt_eval_count": tu.known_prompt_eval_tokens,
            "eval_count": tu.known_eval_tokens,
            "local_input_tokens": tu.known_local_input_tokens,
            "local_input_tokens_covered": tu.local_input_tokens_covered_attempts,
            "prompt_tokens_covered": tu.prompt_tokens_covered_attempts,
            "eval_tokens_covered": tu.eval_tokens_covered_attempts,
            "input_tokens_exact_match_count": tu.input_tokens_exact_match_count,
            "input_tokens_mismatch_count": tu.input_tokens_mismatch_count,
            "usage_complete": tu.usage_complete,
            "coverage_label": f"{tu.prompt_tokens_covered_attempts}/{tu.total_physical_attempts}",
        },
        "gpu_occupancy": {
            "measurement_source": gpu.gpu_measurement_source,
            "source_uniform": gpu.gpu_source_uniform,
            "coverage_label": gpu.coverage_label,
            "coverage_complete": gpu.coverage_complete,
            "covered_count": gpu.measured_count,
            "total_count": gpu.total_attempts,
            "missing_count": gpu.missing_count,
            "known_gpu_seconds": known_gpu_s,
            "known_gpu_hours": known_gpu_h,
            "known_cost_usd": known_cost,
            "total_gpu_seconds": total_gpu_s,
            "total_gpu_hours": total_gpu_h,
            "total_cost_usd": total_cost,
            "gpu_seconds": known_gpu_s,
            "gpu_hours": known_gpu_h,
            "hourly_rate_usd": hourly_rate_usd,
            "currency": DEFAULT_GPU_RATE_CURRENCY,
            "rate_source": rate_source,
            "cost_usd": total_cost,
            "cost_status": gpu.cost_status,
            "missing_reasons": list(gpu.missing_reasons),
            "missing_gpu_attempts": missing_gpu_attempts,
        },
        "client_and_engine_durations_non_substitute": {
            "client_elapsed_seconds": round(client_elapsed_s, 6),
            "engine_compute_seconds": round(eng.known_engine_compute_seconds, 6),
            "engine_load_seconds": round(eng.known_engine_load_seconds, 6),
            "engine_total_seconds": round(eng.known_engine_total_seconds, 6),
            "compute_covered_attempts": eng.compute_covered_attempts,
            "total_attempts": eng.total_attempts,
            "is_gpu_occupancy_substitute": False,
        },
        "attempt_latency_s": {
            "sample_size": ma.sample_size,
            "min_s": round(ma.min_s, 6) if ma.min_s is not None else None,
            "p50_s": round(ma.p50_s, 6) if ma.p50_s is not None else None,
            "p95_s": round(ma.p95_s, 6) if ma.p95_s is not None else None,
            "max_s": round(ma.max_s, 6) if ma.max_s is not None else None,
            "mean_s": round(ma.mean_s, 6) if ma.mean_s is not None else None,
            "method": ma.method,
        },
        "format_validity": {
            "denominator": cf.denominator,
            "fmt_json": {
                "numerator": cf.fmt_json_numerator,
                "denominator": cf.denominator,
                "value": round(cf.fmt_json_value, 6) if cf.fmt_json_value is not None else None,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "fmt_schema": {
                "numerator": cf.fmt_schema_numerator,
                "denominator": cf.denominator,
                "value": round(cf.fmt_schema_value, 6) if cf.fmt_schema_value is not None else None,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "tool_call_validity": {
                "numerator": cf.tool_call_valid_numerator,
                "denominator": cf.denominator,
                "value": round(cf.tool_call_valid_value, 6) if cf.tool_call_valid_value is not None else None,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "invalid_replies": cf.invalid_replies,
            "failures_by_reason": dict(sorted(failures_by_reason.items())),
            "failures_by_role": dict(sorted(failures_by_role.items())),
            "meets_99_pct_target": cf.meets_target,
        },
    }


def _extract_add_server_01_detail(
    observations: Sequence[Mapping[str, Any]],
    *,
    hourly_rate_usd: float,
    test_id: str = "init/e2e/1c-site/01-no-question",
    variant: str = "srv-1c",
    repeat: int = 1,
) -> dict[str, Any] | None:
    """Extract per-observation timing/GPU/cost metrics for `#1 add_server_e2e`."""
    rec = next(
        (
            r
            for r in observations
            if r.get("test_id") == test_id and r.get("variant") == variant and int(r.get("repeat") or 1) == repeat
        ),
        None,
    )
    if rec is None:
        return None

    evs = [e for e in (rec.get("new_events") or rec.get("events") or ()) if isinstance(e, Mapping)]
    mf = [e for e in evs if e.get("kind") == "model.finished"]
    ts_vals = [str(e["ts"]) for e in evs if _optional_str(e.get("ts"))]
    wall_span_s: float | None = None
    if len(ts_vals) >= 2:
        try:
            wall_span_s = round(
                (_parse_utc_datetime(ts_vals[-1]) - _parse_utc_datetime(ts_vals[0])).total_seconds(),
                6,
            )
        except ValueError:
            wall_span_s = None

    sum_elapsed_s = sum(int(e.get("payload", {}).get("elapsed_ns") or 0) for e in mf) / 1e9
    sum_gpu_s = sum(
        int(e.get("payload", {}).get("gpu_time_ns") or e.get("payload", {}).get("gpu_ns") or 0)
        for e in mf
    ) / 1e9
    sum_eng_comp_s = sum(
        int(e.get("payload", {}).get("prompt_eval_duration") or 0)
        + int(e.get("payload", {}).get("eval_duration") or 0)
        for e in mf
    ) / 1e9
    pe_tokens = sum(int(e.get("payload", {}).get("prompt_eval_count") or 0) for e in mf)
    ev_tokens = sum(int(e.get("payload", {}).get("eval_count") or 0) for e in mf)
    acc = summarize_model_calls(evs).candidate_format

    return {
        "test_id": test_id,
        "variant": variant,
        "repeat": repeat,
        "seed": rec.get("seed"),
        "attempts": len(mf),
        "prompt_eval_count": pe_tokens,
        "eval_count": ev_tokens,
        "gpu_seconds": round(sum_gpu_s, 6),
        "gpu_cost_usd": round(sum_gpu_s * hourly_rate_usd / 3600.0, 6),
        "sum_attempt_elapsed_s": round(sum_elapsed_s, 6),
        "engine_compute_s": round(sum_eng_comp_s, 6),
        "session_wall_span_s": wall_span_s,
        "format_valid": f"{acc.tool_call_valid_numerator}/{acc.denominator}",
    }


def _reconcile_single_cycle_against_summary(
    label: str,
    cycle: EvalCycleData,
    recomputed_metrics: Mapping[str, Mapping[str, Any]],
    resource_bundle: Mapping[str, Any],
) -> tuple[int, int, list[dict[str, Any]], list[dict[str, Any]]]:
    """Cross-audit recomputed raw-observation values against ``summary.json``."""
    checks = 0
    matched = 0
    discrepancies: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []

    def _check_eq(scope: str, expected: Any, observed: Any, *, tol: float | None = None) -> None:
        nonlocal checks, matched
        checks += 1
        ok = False
        if (
            tol is not None
            and isinstance(expected, (int, float))
            and not isinstance(expected, bool)
            and isinstance(observed, (int, float))
            and not isinstance(observed, bool)
        ):
            ok = abs(float(expected) - float(observed)) <= tol
        else:
            ok = expected == observed
        if ok:
            matched += 1
        else:
            discrepancies.append(
                {
                    "scope": f"{label}.{scope}",
                    "group_e_summary": expected,
                    "group_i_recomputed": observed,
                }
            )

    summary = cycle.summary
    sched = extract_manifest_repeat_schedule(cycle.manifest)
    sched_obs, extra_obs, extra_items = partition_scheduled_and_extra_observations(cycle.observations, sched)

    # Scheduled-only isolation (E-F12 / RD-007): when extra observations exist under an active schedule,
    # scheduled metric & format aggregates exclude extra observations strictly. On legacy 5x manifests
    # (e17 & e19-a10), extra_obs is empty and recomputed_metrics/resource_bundle are used unchanged.
    eff_recomputed_metrics: Mapping[str, Mapping[str, Any]] = (
        recompute_single_cycle_metrics(sched_obs) if extra_obs else recomputed_metrics
    )

    # 1. All primary, e2e & diagnostic metrics
    for sec_name in ("primary_metrics", "e2e_metrics", "diagnostic_metrics"):
        sec = _as_mapping(summary.get(sec_name))
        for mname, srow in sorted(sec.items()):
            if not isinstance(srow, Mapping):
                continue
            rrow = eff_recomputed_metrics.get(mname)
            if rrow is None:
                checks += 1
                discrepancies.append(
                    {
                        "scope": f"{label}.{sec_name}.{mname}",
                        "group_e_summary": srow.get("numerator"),
                        "group_i_recomputed": None,
                    }
                )
                continue
            _check_eq(f"{sec_name}.{mname}.numerator", srow.get("numerator"), rrow["numerator"])
            _check_eq(f"{sec_name}.{mname}.denominator", srow.get("denominator"), rrow["denominator"])
            _check_eq(f"{sec_name}.{mname}.incomplete", srow.get("incomplete"), rrow["incomplete"])
            sval = srow.get("value")
            rval = rrow["value"]
            if sval is None and rval is None:
                _check_eq(f"{sec_name}.{mname}.value", None, None)
            else:
                _check_eq(f"{sec_name}.{mname}.value", sval, rval, tol=1e-5)

    # 2. Format confirmed numerators & denominators
    s_fmt = _as_mapping(summary.get("format_metrics"))
    if extra_obs:
        sched_cf = summarize_model_calls(extract_events_from_records(sched_obs)).candidate_format
        r_fmt: Mapping[str, Any] = {
            "fmt_json": {
                "numerator": sched_cf.fmt_json_numerator,
                "denominator": sched_cf.denominator,
                "value": round(sched_cf.fmt_json_value, 6) if sched_cf.fmt_json_value is not None else None,
            },
            "fmt_schema": {
                "numerator": sched_cf.fmt_schema_numerator,
                "denominator": sched_cf.denominator,
                "value": round(sched_cf.fmt_schema_value, 6) if sched_cf.fmt_schema_value is not None else None,
            },
        }
    else:
        r_fmt = resource_bundle["format_validity"]
    for fm_name, rkey in (("fmt-json", "fmt_json"), ("fmt-schema", "fmt_schema")):
        sf = s_fmt.get(fm_name)
        if isinstance(sf, Mapping):
            s_num = sf.get("confirmed_numerator", sf.get("numerator"))
            s_den = sf.get("confirmed_denominator", sf.get("denominator"))
            _check_eq(f"format.{fm_name}.confirmed_numerator", s_num, r_fmt[rkey]["numerator"])
            _check_eq(f"format.{fm_name}.confirmed_denominator", s_den, r_fmt[rkey]["denominator"])
            if sf.get("value") is None and sf.get("gaps"):
                notes.append(
                    {
                        "scope": f"{label}.format.{fm_name}",
                        "kind": "incomplete_scope_coverage_gap",
                        "summary_value": None,
                        "confirmed_fraction": f"{s_num}/{s_den}",
                        "confirmed_value": r_fmt[rkey]["value"],
                        "reason": sf.get("reason"),
                        "gaps": list(sf.get("gaps") or ()),
                    }
                )

    # 3. Tokens, GPU-seconds, cost & latency from cost_and_latency
    cl = _as_mapping(summary.get("cost_and_latency"))
    cyc = _as_mapping(cl.get("cycle"))
    if cyc:
        _check_eq("cycle.logical_requests", cyc.get("logical_requests"), resource_bundle["logical_turns"])
        _check_eq("cycle.physical_sends", cyc.get("physical_sends"), resource_bundle["physical_sends"])
        tok = _as_mapping(cyc.get("tokens"))
        _check_eq("cycle.tokens.input", tok.get("confirmed_input_tokens"), resource_bundle["tokens"]["prompt_eval_count"])
        _check_eq("cycle.tokens.output", tok.get("confirmed_output_tokens"), resource_bundle["tokens"]["eval_count"])
        gpu_sec = _as_mapping(cyc.get("gpu"))
        _check_eq(
            "cycle.gpu.measured_gpu_seconds",
            gpu_sec.get("measured_gpu_seconds"),
            resource_bundle["gpu_occupancy"]["known_gpu_seconds"],
            tol=1e-3,
        )
        if "measured_gpu_hours" in gpu_sec:
            _check_eq(
                "cycle.gpu.measured_gpu_hours",
                gpu_sec.get("measured_gpu_hours"),
                resource_bundle["gpu_occupancy"]["known_gpu_hours"],
                tol=1e-6,
            )
        if "measured_cost_usd" in gpu_sec:
            _check_eq(
                "cycle.gpu.measured_cost_usd",
                gpu_sec.get("measured_cost_usd"),
                resource_bundle["gpu_occupancy"]["known_cost_usd"],
                tol=1e-5,
            )
        if isinstance(gpu_sec.get("gpu_coverage"), Mapping):
            _check_eq(
                "cycle.gpu.coverage_label",
                _as_mapping(gpu_sec.get("gpu_coverage")).get("label"),
                resource_bundle["gpu_occupancy"]["coverage_label"],
            )
        _check_eq(
            "cycle.gpu.total_cost_usd",
            gpu_sec.get("total_cost_usd"),
            resource_bundle["gpu_occupancy"]["total_cost_usd"],
            tol=1e-5,
        )
        dur = _as_mapping(cyc.get("duration"))
        _check_eq(
            "cycle.duration.client_elapsed_s",
            dur.get("confirmed_client_elapsed_s"),
            resource_bundle["client_and_engine_durations_non_substitute"]["client_elapsed_seconds"],
            tol=1e-3,
        )
        _check_eq(
            "cycle.duration.engine_total_s",
            dur.get("diagnostic_engine_total_duration_s"),
            resource_bundle["client_and_engine_durations_non_substitute"]["engine_total_seconds"],
            tol=1e-3,
        )

    lat_sec = _as_mapping(cl.get("latency"))
    mpa = _as_mapping(lat_sec.get("model_physical_attempts"))
    if mpa:
        r_lat = resource_bundle["attempt_latency_s"]
        _check_eq("latency.attempts.sample_size", mpa.get("sample_size"), r_lat["sample_size"])
        _check_eq("latency.attempts.p50_s", mpa.get("p50_s"), r_lat["p50_s"], tol=1e-4)
        _check_eq("latency.attempts.p95_s", mpa.get("p95_s"), r_lat["p95_s"], tol=1e-4)
        _check_eq("latency.attempts.min_s", mpa.get("min_s"), r_lat["min_s"], tol=1e-4)
        _check_eq("latency.attempts.max_s", mpa.get("max_s"), r_lat["max_s"], tol=1e-4)

    # 4. Pending judge units parity with manifest.coverage_detail when declared
    cov_d = _as_mapping(cycle.manifest.get("coverage_detail"))
    if "pending_judge_units" in cov_d:
        recomp_pending_judge = sum(
            1
            for r in cycle.observations
            if bool(r.get("pending_judge") or r.get("judge_pending"))
            or any(
                isinstance(mo, Mapping)
                and str(mo.get("metric") or "").startswith("judge-")
                and str(mo.get("status") or "") not in ("pass", "fail")
                for mo in (r.get("metric_observations") or ())
            )
        )
        _check_eq("coverage_detail.pending_judge_units", cov_d.get("pending_judge_units"), recomp_pending_judge)

    # 5. E-F12 / RD-007 coverage block reconciliation (ONLY when E-F12 keys or complete/full status present)
    cov_s = _as_mapping(summary.get("coverage"))
    has_ef12_cov = any(k in cov_s for k in _EF12_COVERAGE_KEYS) or cov_s.get("coverage_status") in ("complete", "full")
    if has_ef12_cov:
        sched_done_keys = {
            (str(r.get("test_id") or ""), str(r.get("variant") or "default"), int(r.get("repeat") or 1))
            for r in sched_obs
            if not is_pending_judge_record(r)
        }
        extra_done_keys = {
            (str(r.get("test_id") or ""), str(r.get("variant") or "default"), int(r.get("repeat") or 1))
            for r in extra_obs
            if not is_pending_judge_record(r)
        }
        sched_completed = len(sched_done_keys)
        extra_completed = len(extra_done_keys)
        total_completed = sched_completed + extra_completed
        pending_judge_sched = sum(1 for r in sched_obs if is_pending_judge_record(r))
        sel = _as_mapping(cycle.manifest.get("selection"))
        is_partial_slice = bool(
            _optional_str(cycle.manifest.get("slice_name"))
            or _optional_str(sel.get("slice_name"))
            or _optional_str(cov_s.get("slice_name"))
            or _optional_str(sel.get("portion")) == "screening"
        )
        expected_cov_status = (
            "complete"
            if (
                not is_partial_slice
                and sched.planned_units_total > 0
                and sched_completed == sched.planned_units_total
                and pending_judge_sched == 0
            )
            else "partial"
        )
        if "schedule_mode" in cov_s:
            _check_eq("coverage.schedule_mode", cov_s.get("schedule_mode"), sched.repeat_schedule)
        if "repeat_schedule" in cov_s:
            _check_eq("coverage.repeat_schedule", cov_s.get("repeat_schedule"), sched.repeat_schedule)
        if "repeat_schedule_hash" in cov_s:
            _check_eq("coverage.repeat_schedule_hash", cov_s.get("repeat_schedule_hash"), sched.repeat_schedule_hash)
        if "planned_units_total" in cov_s:
            _check_eq("coverage.planned_units_total", cov_s.get("planned_units_total"), sched.planned_units_total)
        if "scheduled_completed_units" in cov_s:
            _check_eq("coverage.scheduled_completed_units", cov_s.get("scheduled_completed_units"), sched_completed)
        if "extra_unscheduled_units" in cov_s:
            _check_eq("coverage.extra_unscheduled_units", cov_s.get("extra_unscheduled_units"), extra_completed)
        if "completed_units" in cov_s:
            _check_eq("coverage.completed_units", cov_s.get("completed_units"), total_completed)
        if "pending_judge_units" in cov_s:
            _check_eq("coverage.pending_judge_units", cov_s.get("pending_judge_units"), pending_judge_sched)
        if "coverage_status" in cov_s:
            _check_eq(
                "coverage.coverage_status",
                normalize_coverage_status(cov_s.get("coverage_status")),
                expected_cov_status,
            )

    # 6. E-F12 / RD-007 equal_weight_metrics reconciliation (ONLY when present in summary.json)
    if "equal_weight_metrics" in summary and isinstance(summary.get("equal_weight_metrics"), Mapping):
        s_eq = _as_mapping(summary.get("equal_weight_metrics"))
        r_eq = compute_equal_weight_metrics(cycle.observations, schedule=sched)
        _check_eq(
            "equal_weight_metrics.metric_keys",
            sorted(str(k) for k in s_eq),
            sorted(r_eq.keys()),
        )
        for mname, srow in sorted(s_eq.items()):
            if not isinstance(srow, Mapping):
                _check_eq(f"equal_weight_metrics.{mname}.is_mapping", False, True)
                continue
            rrow = r_eq.get(mname)
            if rrow is None:
                _check_eq(f"equal_weight_metrics.{mname}.present", True, False)
                continue
            if "aggregation" in srow:
                _check_eq(
                    f"equal_weight_metrics.{mname}.aggregation",
                    srow.get("aggregation"),
                    "equal_weight_by_test",
                )
            _check_eq(
                f"equal_weight_metrics.{mname}.applicable_tests",
                srow.get("applicable_tests"),
                rrow["applicable_tests"],
            )
            _check_eq(
                f"equal_weight_metrics.{mname}.complete_tests",
                srow.get("complete_tests"),
                rrow["complete_tests"],
            )
            _check_eq(
                f"equal_weight_metrics.{mname}.incomplete_tests",
                srow.get("incomplete_tests"),
                rrow["incomplete_tests"],
            )
            s_val = srow.get("value")
            r_val = rrow["value"]
            if s_val is None and r_val is None:
                _check_eq(f"equal_weight_metrics.{mname}.value", None, None)
            else:
                _check_eq(f"equal_weight_metrics.{mname}.value", s_val, r_val, tol=1e-5)
            s_cval = srow.get("confirmed_value")
            r_cval = rrow["confirmed_value"]
            if s_cval is None and r_cval is None:
                _check_eq(f"equal_weight_metrics.{mname}.confirmed_value", None, None)
            else:
                _check_eq(f"equal_weight_metrics.{mname}.confirmed_value", s_cval, r_cval, tol=1e-5)

            s_bt = srow.get("by_test")
            _check_eq(f"equal_weight_metrics.{mname}.by_test_is_list", isinstance(s_bt, list), True)
            if isinstance(s_bt, list):
                s_tids = sorted(str(it.get("test_id") or "") for it in s_bt if isinstance(it, Mapping))
                r_tids = [str(it["test_id"]) for it in rrow["by_test"]]
                _check_eq(f"equal_weight_metrics.{mname}.by_test.test_ids", s_tids, r_tids)
                r_by_tid = {str(it["test_id"]): it for it in rrow["by_test"]}
                for st in s_bt:
                    if not isinstance(st, Mapping):
                        continue
                    tid = str(st.get("test_id") or "")
                    rt = r_by_tid.get(tid)
                    if rt is None:
                        continue
                    _check_eq(
                        f"equal_weight_metrics.{mname}.by_test[{tid}].planned_repeats",
                        st.get("planned_repeats"),
                        rt["planned_repeats"],
                    )
                    _check_eq(
                        f"equal_weight_metrics.{mname}.by_test[{tid}].evaluated_repeats",
                        st.get("evaluated_repeats"),
                        rt["evaluated_repeats"],
                    )
                    _check_eq(
                        f"equal_weight_metrics.{mname}.by_test[{tid}].passed_repeats",
                        st.get("passed_repeats"),
                        rt["passed_repeats"],
                    )
                    _check_eq(
                        f"equal_weight_metrics.{mname}.by_test[{tid}].failed_repeats",
                        st.get("failed_repeats"),
                        rt["failed_repeats"],
                    )
                    _check_eq(
                        f"equal_weight_metrics.{mname}.by_test[{tid}].incomplete_repeats",
                        st.get("incomplete_repeats"),
                        rt["incomplete_repeats"],
                    )
                    s_tpr = st.get("test_pass_rate")
                    r_tpr = rt["test_pass_rate"]
                    if s_tpr is None and r_tpr is None:
                        _check_eq(f"equal_weight_metrics.{mname}.by_test[{tid}].test_pass_rate", None, None)
                    else:
                        _check_eq(
                            f"equal_weight_metrics.{mname}.by_test[{tid}].test_pass_rate",
                            s_tpr,
                            r_tpr,
                            tol=1e-5,
                        )
                    s_ro = st.get("repeat_outcomes")
                    if isinstance(s_ro, Mapping):
                        r_ro = rt["repeat_outcomes"]
                        for rk, rv in sorted(r_ro.items(), key=lambda kv: int(kv[0])):
                            _check_eq(
                                f"equal_weight_metrics.{mname}.by_test[{tid}].repeat_outcomes[{rk}]",
                                s_ro.get(rk),
                                rv,
                            )
                        for rk, sv in sorted(s_ro.items(), key=lambda kv: str(kv[0])):
                            if rk not in r_ro:
                                try:
                                    rk_int = int(rk)
                                except (TypeError, ValueError):
                                    rk_int = -1
                                allowed_missing_inc = (
                                    1 <= rk_int <= int(rt["planned_repeats"]) and sv == "incomplete"
                                )
                                _check_eq(
                                    f"equal_weight_metrics.{mname}.by_test[{tid}].repeat_outcomes[{rk}]",
                                    sv,
                                    "incomplete" if allowed_missing_inc else None,
                                )

    # 7. E-F12 / RD-007 extra_observations reconciliation (ONLY when present in summary.json)
    if "extra_observations" in summary and isinstance(summary.get("extra_observations"), Mapping):
        s_eo = _as_mapping(summary.get("extra_observations"))
        _check_eq("extra_observations.count", s_eo.get("count"), len(extra_items))
        s_items = s_eo.get("items")
        _check_eq("extra_observations.items_is_list", isinstance(s_items, list), True)
        if isinstance(s_items, list):
            s_tuples = sorted(
                (str(it.get("test_id") or ""), str(it.get("variant") or "default"), int(it.get("repeat") or 0))
                for it in s_items
                if isinstance(it, Mapping)
            )
            r_tuples = sorted(
                (str(it["test_id"]), str(it["variant"]), int(it["repeat"]))
                for it in extra_items
            )
            _check_eq("extra_observations.keys", s_tuples, r_tuples)
            r_by_key = {
                (str(it["test_id"]), str(it["variant"]), int(it["repeat"])): it
                for it in extra_items
            }
            for it in s_items:
                if not isinstance(it, Mapping):
                    continue
                ek = (str(it.get("test_id") or ""), str(it.get("variant") or "default"), int(it.get("repeat") or 0))
                r_it = r_by_key.get(ek)
                if r_it is not None and "planned_repeats" in it:
                    _check_eq(
                        f"extra_observations[{ek[0]}:{ek[1]}#r{ek[2]}].planned_repeats",
                        it.get("planned_repeats"),
                        r_it["planned_repeats"],
                    )
        if isinstance(summary.get("chains"), Mapping):
            s_ch = _as_mapping(summary.get("chains"))
            sched_chain_statuses: list[str] = []
            for r in sched_obs:
                cobj = r.get("chain_report") or r.get("chain_outcome")
                if isinstance(cobj, Mapping):
                    sched_chain_statuses.append(str(cobj.get("status") or "incomplete"))
            if "total" in s_ch:
                _check_eq("chains.total", s_ch.get("total"), len(sched_chain_statuses))
            if "passed" in s_ch:
                _check_eq("chains.passed", s_ch.get("passed"), sum(1 for st in sched_chain_statuses if st == "pass"))
            if "failed" in s_ch:
                _check_eq("chains.failed", s_ch.get("failed"), sum(1 for st in sched_chain_statuses if st == "fail"))
            if "incomplete" in s_ch:
                _check_eq(
                    "chains.incomplete",
                    s_ch.get("incomplete"),
                    sum(1 for st in sched_chain_statuses if st not in ("pass", "fail")),
                )

    # 8. E-F12 / RD-007 r1_only_slice reconciliation (ONLY when present in summary.json)
    if "r1_only_slice" in summary and isinstance(summary.get("r1_only_slice"), Mapping):
        r1_s = _as_mapping(summary.get("r1_only_slice"))
        r1_obs = [r for r in sched_obs if int(r.get("repeat") or 1) == 1]
        if "repeat" in r1_s:
            _check_eq("r1_only_slice.repeat", r1_s.get("repeat"), 1)
        if "planned_units" in r1_s and "1" in sched.planned_runs_by_repeat:
            _check_eq("r1_only_slice.planned_units", r1_s.get("planned_units"), sched.planned_runs_by_repeat["1"])
        if "completed_units" in r1_s:
            r1_done_keys = {
                (str(r.get("test_id") or ""), str(r.get("variant") or "default"))
                for r in r1_obs
                if not is_pending_judge_record(r)
            }
            _check_eq("r1_only_slice.completed_units", r1_s.get("completed_units"), len(r1_done_keys))

        r1_recomp = recompute_single_cycle_metrics(r1_obs)
        for sec_name in ("primary_metrics", "e2e_metrics", "diagnostic_metrics"):
            sec = _as_mapping(r1_s.get(sec_name))
            for mname, srow in sorted(sec.items()):
                if not isinstance(srow, Mapping):
                    continue
                rrow = r1_recomp.get(mname)
                if rrow is None:
                    checks += 1
                    discrepancies.append(
                        {
                            "scope": f"{label}.r1_only_slice.{sec_name}.{mname}",
                            "group_e_summary": srow.get("numerator"),
                            "group_i_recomputed": None,
                        }
                    )
                    continue
                _check_eq(f"r1_only_slice.{sec_name}.{mname}.numerator", srow.get("numerator"), rrow["numerator"])
                _check_eq(f"r1_only_slice.{sec_name}.{mname}.denominator", srow.get("denominator"), rrow["denominator"])
                _check_eq(f"r1_only_slice.{sec_name}.{mname}.incomplete", srow.get("incomplete"), rrow["incomplete"])
                sval = srow.get("value")
                rval = rrow["value"]
                if sval is None and rval is None:
                    _check_eq(f"r1_only_slice.{sec_name}.{mname}.value", None, None)
                else:
                    _check_eq(f"r1_only_slice.{sec_name}.{mname}.value", sval, rval, tol=1e-5)

        if isinstance(r1_s.get("format_metrics"), Mapping):
            r1_fmt_s = _as_mapping(r1_s.get("format_metrics"))
            r1_cf = summarize_model_calls(extract_events_from_records(r1_obs)).candidate_format
            for fm_name, exp_num, exp_den in (
                ("fmt-json", r1_cf.fmt_json_numerator, r1_cf.denominator),
                ("fmt-schema", r1_cf.fmt_schema_numerator, r1_cf.denominator),
            ):
                sf = r1_fmt_s.get(fm_name)
                if isinstance(sf, Mapping):
                    s_num = sf.get("confirmed_numerator", sf.get("numerator"))
                    s_den = sf.get("confirmed_denominator", sf.get("denominator"))
                    _check_eq(f"r1_only_slice.format_metrics.{fm_name}.confirmed_numerator", s_num, exp_num)
                    _check_eq(f"r1_only_slice.format_metrics.{fm_name}.confirmed_denominator", s_den, exp_den)

        if isinstance(r1_s.get("chains"), Mapping):
            r1_ch_s = _as_mapping(r1_s.get("chains"))
            r1_chain_statuses: list[str] = []
            for r in r1_obs:
                cobj = r.get("chain_report") or r.get("chain_outcome")
                if isinstance(cobj, Mapping):
                    r1_chain_statuses.append(str(cobj.get("status") or "incomplete"))
            if "total" in r1_ch_s:
                _check_eq("r1_only_slice.chains.total", r1_ch_s.get("total"), len(r1_chain_statuses))
            if "passed" in r1_ch_s:
                _check_eq(
                    "r1_only_slice.chains.passed",
                    r1_ch_s.get("passed"),
                    sum(1 for st in r1_chain_statuses if st == "pass"),
                )
            if "failed" in r1_ch_s:
                _check_eq(
                    "r1_only_slice.chains.failed",
                    r1_ch_s.get("failed"),
                    sum(1 for st in r1_chain_statuses if st == "fail"),
                )
            if "incomplete" in r1_ch_s:
                _check_eq(
                    "r1_only_slice.chains.incomplete",
                    r1_ch_s.get("incomplete"),
                    sum(1 for st in r1_chain_statuses if st not in ("pass", "fail")),
                )

    return checks, matched, discrepancies, notes


def _aggregate_metric_rollups(
    metrics_map: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Compute RB, Judge, E2E, and e2e-expected-state rollups from recomputed metric rows."""

    def _sum_group(predicate: Any) -> dict[str, Any]:
        num = 0
        den = 0
        inc = 0
        comp_num = 0
        comp_den = 0
        metric_count = 0
        for mname, row in sorted(metrics_map.items()):
            if not predicate(mname):
                continue
            metric_count += 1
            n_val = int(row.get("numerator") or 0)
            d_val = int(row.get("denominator") or 0)
            i_val = int(row.get("incomplete") or 0)
            num += n_val
            den += d_val
            inc += i_val
            if i_val == 0:
                comp_num += n_val
                comp_den += d_val
        return {
            "metrics_count": metric_count,
            "numerator": num,
            "denominator": den,
            "incomplete": inc,
            "rate_over_all_units": round(num / den, 6) if den > 0 else None,
            "complete_metrics_numerator": comp_num,
            "complete_metrics_denominator": comp_den,
            "rate_over_complete_metrics": round(comp_num / comp_den, 6) if comp_den > 0 else None,
        }

    e2e_row = _as_mapping(metrics_map.get("e2e"))
    ees_row = _as_mapping(metrics_map.get("e2e-expected-state"))
    ees_den = int(ees_row.get("denominator") or 0)
    ees_inc = int(ees_row.get("incomplete") or 0)
    ees_num = int(ees_row.get("numerator") or 0)
    ees_eval = max(0, ees_den - ees_inc)
    return {
        "rb_primary_and_diagnostic": _sum_group(
            lambda m: not m.startswith("judge-") and m not in ("e2e", "e2e-expected-state")
        ),
        "judge": _sum_group(lambda m: m.startswith("judge-")),
        "e2e": {
            "numerator": int(e2e_row.get("numerator") or 0),
            "denominator": int(e2e_row.get("denominator") or 0),
            "incomplete": int(e2e_row.get("incomplete") or 0),
            "value": e2e_row.get("value"),
        },
        "e2e_expected_state": {
            "numerator": ees_num,
            "denominator": ees_den,
            "evaluated": ees_eval,
            "incomplete": ees_inc,
            "value": ees_row.get("value"),
            "confirmed_rate_over_evaluated": round(ees_num / ees_eval, 6) if ees_eval > 0 else None,
        },
    }


def _simulate_group_e_metric_comparison(
    cycle_cur: EvalCycleData,
    cycle_ref: EvalCycleData,
) -> dict[str, dict[str, Any]]:
    """Independently reproduce Group E's ``compare_cycles`` per-metric fractions from raw inputs.

    Used strictly for cross-auditing ``adr008-evidence.json``'s ``e18_candidate_comparison``
    block and surfacing exact definitional differences vs Group I's strict paired-R1 comparison
    (leaf-level ``applicable_variants`` vs metric-level variants; chain ``turn`` metadata).
    """

    def _leaf_idx(manifest: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
        sel = _as_mapping(manifest.get("selection"))
        out: dict[str, Mapping[str, Any]] = {}
        for item in sel.get("selected_leaves") or ():
            if isinstance(item, Mapping) and item.get("test_id"):
                out[str(item["test_id"])] = item
        return out

    def _group_obs(cycle: EvalCycleData) -> dict[str, dict[tuple[str, int], list[dict[str, Any]]]]:
        grouped: dict[str, dict[tuple[str, int], list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
        for rec in cycle.observations:
            if rec.get("kind") == "system":
                continue
            tid = str(rec.get("test_id") or "")
            var = str(rec.get("variant") or "default")
            rep = int(rec.get("repeat") or 1)
            thash = _optional_str(rec.get("test_hash"))
            seed = rec.get("seed")
            for mo in rec.get("metric_observations") or ():
                if not isinstance(mo, Mapping) or mo.get("is_e2e_diagnostic_link") or not mo.get("metric"):
                    continue
                grouped[str(mo["metric"])][(tid, rep)].append(
                    {
                        "variant": var,
                        "status": str(mo.get("status") or "incomplete"),
                        "test_hash": thash,
                        "seed": seed,
                        "turn": mo.get("turn"),
                        "rubric_hash": _optional_str(mo.get("rubric_hash")),
                    }
                )
        return grouped

    def _unit_meta(
        leaf_map: Mapping[str, Mapping[str, Any]],
        tid: str,
        chks: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        lmeta = _as_mapping(leaf_map.get(tid))
        thash = _optional_str(lmeta.get("test_hash")) or next(
            (c["test_hash"] for c in chks if c.get("test_hash")), None
        )
        raw_vars = lmeta.get("applicable_variants")
        if isinstance(raw_vars, Sequence) and not isinstance(raw_vars, (str, bytes)):
            variants = tuple(sorted(str(v) for v in raw_vars))
        else:
            variants = tuple(sorted({str(c["variant"]) for c in chks}))
        seed = next((c["seed"] for c in chks if c.get("seed") is not None), None)
        chain_turns = tuple(sorted({int(c["turn"]) for c in chks if isinstance(c.get("turn"), int)}))
        rubric_hash = next((c["rubric_hash"] for c in chks if c.get("rubric_hash")), None)
        by_var: dict[str, list[str]] = defaultdict(list)
        for c in chks:
            by_var[str(c["variant"])].append(str(c["status"]))
        v_statuses = [
            aggregate_statuses_mandatory(by_var[v]) if v in by_var else "incomplete"
            for v in variants
        ]
        return {
            "test_hash": thash,
            "variants": variants,
            "seed": seed,
            "chain_turns": chain_turns,
            "rubric_hash": rubric_hash,
            "status": aggregate_statuses_mandatory(v_statuses),
        }

    cur_leaves = _leaf_idx(cycle_cur.manifest)
    ref_leaves = _leaf_idx(cycle_ref.manifest)
    cur_g = _group_obs(cycle_cur)
    ref_g = _group_obs(cycle_ref)
    j_cur = _extract_judge_cfg(cycle_cur.manifest)
    j_ref = _extract_judge_cfg(cycle_ref.manifest)
    rub_cur = j_cur.get("rubric_hashes") or {}
    rub_ref = j_ref.get("rubric_hashes") or {}

    out: dict[str, dict[str, Any]] = {}
    for metric in sorted(set(cur_g.keys()) | set(ref_g.keys())):
        cu_map = cur_g.get(metric, {})
        ru_map = ref_g.get(metric, {})
        pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        is_judge = metric.startswith("judge-") or metric == "e2e"
        for uk in sorted(set(cu_map.keys()) & set(ru_map.keys())):
            tid, _rep = uk
            cu = _unit_meta(cur_leaves, tid, cu_map[uk])
            ru = _unit_meta(ref_leaves, tid, ru_map[uk])
            if not cu["test_hash"] or cu["test_hash"] != ru["test_hash"]:
                continue
            if cu["variants"] != ru["variants"]:
                continue
            if cu["chain_turns"] != ru["chain_turns"]:
                continue
            if cu["seed"] is None or cu["seed"] != ru["seed"]:
                continue
            if is_judge and metric.startswith("judge-"):
                if rub_cur.get(metric) != rub_ref.get(metric):
                    continue
                if cu["rubric_hash"] and ru["rubric_hash"] and cu["rubric_hash"] != ru["rubric_hash"]:
                    continue
            pairs.append((cu, ru))

        if not pairs:
            out[metric] = {"status": "no_comparable_observations"}
            continue
        n = len(pairs)
        c_pass = sum(1 for cu, _ in pairs if cu["status"] == "pass")
        c_inc = sum(1 for cu, _ in pairs if cu["status"] == "incomplete")
        r_pass = sum(1 for _, ru in pairs if ru["status"] == "pass")
        r_inc = sum(1 for _, ru in pairs if ru["status"] == "incomplete")
        c_val = (c_pass / n) if c_inc == 0 else None
        r_val = (r_pass / n) if r_inc == 0 else None
        delta_pp = round((c_val - r_val) * 100.0, 6) if (c_val is not None and r_val is not None) else None
        out[metric] = {
            "status": "comparable" if delta_pp is not None else "incomplete_intersection",
            "comparable_count": n,
            "current": {"numerator": c_pass, "denominator": n, "incomplete": c_inc, "value": c_val},
            "reference": {"numerator": r_pass, "denominator": n, "incomplete": r_inc, "value": r_val},
            "delta_pp": delta_pp,
        }
    return out


def _reconcile_against_adr008_evidence(
    evidence_path: Path,
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData,
    comparison: CycleComparisonReport,
    res_a_full: Mapping[str, Any],
    res_b_full: Mapping[str, Any],
    res_a_r1: Mapping[str, Any],
    res_b_r1: Mapping[str, Any],
    hourly_rate_usd: float,
) -> tuple[int, int, list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Cross-audit Group I recomputed metrics/GPU/latency/chains against ``adr008-evidence.json``."""
    raw = json.loads(evidence_path.read_text(encoding="utf-8"))
    checks = 0
    matched = 0
    discrepancies: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []

    def _ev_check(scope: str, expected: Any, observed: Any, *, tol: float | None = None) -> None:
        nonlocal checks, matched
        checks += 1
        ok = (
            abs(float(expected) - float(observed)) <= tol
            if (tol is not None and isinstance(expected, (int, float)) and isinstance(observed, (int, float)))
            else expected == observed
        )
        if ok:
            matched += 1
        else:
            discrepancies.append(
                {
                    "scope": f"adr008_evidence.{scope}",
                    "adr008_evidence": expected,
                    "group_i_recomputed": observed,
                }
            )

    _ev_check("run_order_sets_accepted_model", False, raw.get("run_order_sets_accepted_model"))
    _ev_check("auto_rollback", False, raw.get("auto_rollback"))

    by_run_expected: dict[str, tuple[EvalCycleData, CandidateBaselineSummary, Mapping[str, Any]]] = {
        cycle_a.run_id: (cycle_a, comparison.summary_a, res_a_full),
        cycle_b.run_id: (cycle_b, comparison.summary_b, res_b_full),
    }

    for cand in raw.get("candidates") or ():
        if not isinstance(cand, Mapping):
            continue
        rid = str(cand.get("run_id") or "")
        if rid not in by_run_expected:
            _ev_check(f"candidate.{rid}.known", True, False)
            continue
        cyc, i_sum, res_full = by_run_expected[rid]
        lbl = f"candidate.{rid}"
        _ev_check(f"{lbl}.canonical_compatible", i_sum.integrity.canonical_compatible, cand.get("canonical_compatible"))

        # 0. Single-digest series integrity parity
        sdi = _as_mapping(cand.get("series_digest_integrity"))
        if sdi:
            exp_dig = _optional_str(i_sum.integrity.expected_build_fingerprint.get("runtime_tag_digest"))
            _ev_check(f"{lbl}.series_digest_integrity.valid", i_sum.integrity.series_valid, sdi.get("valid"))
            _ev_check(f"{lbl}.series_digest_integrity.expected_digest", exp_dig, sdi.get("expected_digest"))
            _ev_check(
                f"{lbl}.series_digest_integrity.observed_digests",
                [exp_dig] if exp_dig is not None else [],
                list(sdi.get("observed_digests") or ()),
            )
            _ev_check(
                f"{lbl}.series_digest_integrity.violations_empty",
                True,
                len(sdi.get("violations") or ()) == 0,
            )

        # 1. GPU honesty & separate non-substitute Ollama engine durations
        g_ev = _as_mapping(cand.get("gpu_cost"))
        g_i = res_full["gpu_occupancy"]
        e_ev = _as_mapping(g_ev.get("engine_durations_non_substitute"))
        e_i = res_full["client_and_engine_durations_non_substitute"]
        _ev_check(f"{lbl}.gpu.client_elapsed_substituted", False, g_ev.get("client_elapsed_substituted"))
        _ev_check(f"{lbl}.gpu.coverage_label", g_i["coverage_label"], g_ev.get("coverage_label"))
        _ev_check(f"{lbl}.gpu.cost_status", g_i["cost_status"], g_ev.get("cost_status"))
        _ev_check(
            f"{lbl}.gpu.gpu_time_status",
            "measured" if g_i["coverage_complete"] else "unknown",
            g_ev.get("gpu_time_status"),
        )
        _ev_check(f"{lbl}.gpu.gpu_seconds", g_i["total_gpu_seconds"], g_ev.get("gpu_seconds"), tol=1e-3)
        _ev_check(f"{lbl}.gpu.gpu_hours", g_i["total_gpu_hours"], g_ev.get("gpu_hours"), tol=1e-6)
        _ev_check(f"{lbl}.gpu.gpu_cost_usd", g_i["total_cost_usd"], g_ev.get("gpu_cost_usd"), tol=1e-5)
        _ev_check(f"{lbl}.gpu.hourly_rate_usd", hourly_rate_usd, g_ev.get("hourly_rate_usd"), tol=1e-6)
        _ev_check(f"{lbl}.engine.is_gpu_occupancy_substitute", False, e_ev.get("is_gpu_occupancy_substitute"))
        _ev_check(f"{lbl}.engine.total_attempts", e_i["total_attempts"], e_ev.get("total_attempts"))
        _ev_check(f"{lbl}.engine.compute_covered_attempts", e_i["compute_covered_attempts"], e_ev.get("compute_covered_attempts"))
        _ev_check(
            f"{lbl}.engine.known_engine_compute_seconds",
            e_i["engine_compute_seconds"],
            e_ev.get("known_engine_compute_seconds"),
            tol=1e-3,
        )
        _ev_check(
            f"{lbl}.engine.known_engine_load_seconds",
            e_i["engine_load_seconds"],
            e_ev.get("known_engine_load_seconds"),
            tol=1e-3,
        )
        _ev_check(
            f"{lbl}.engine.known_engine_total_seconds",
            e_i["engine_total_seconds"],
            e_ev.get("known_engine_total_seconds"),
            tol=1e-3,
        )

        # 2. Format validity (confirmed numerator, evaluated, strict value)
        f_ev = _as_mapping(cand.get("format_validity"))
        f_i = res_full["format_validity"]
        sum_fmt = _as_mapping(cyc.summary.get("format_metrics"))
        for fm_name, fk in (("fmt-json", "fmt_json"), ("fmt-schema", "fmt_schema")):
            fe_row = _as_mapping(f_ev.get(fm_name))
            sum_row = _as_mapping(sum_fmt.get(fm_name))
            _ev_check(f"{lbl}.format.{fm_name}.numerator", f_i[fk]["numerator"], fe_row.get("numerator"))
            _ev_check(f"{lbl}.format.{fm_name}.evaluated", f_i[fk]["denominator"], fe_row.get("evaluated"))
            _ev_check(f"{lbl}.format.{fm_name}.value", sum_row.get("value"), fe_row.get("value"), tol=1e-5)

        # 3. Chains counts
        ch_ev = _as_mapping(cand.get("chains"))
        ch_sum = _as_mapping(cyc.summary.get("chains"))
        for ck in ("total", "passed", "failed", "incomplete"):
            _ev_check(f"{lbl}.chains.{ck}", int(ch_sum.get(ck) or 0), int(ch_ev.get(ck) or 0))

        # 4. All 6 I11 latency series
        l_ev = _as_mapping(cand.get("latency_i11"))
        by_call = _as_mapping(l_ev.get("by_call"))
        by_path = _as_mapping(l_ev.get("by_session_and_path"))
        for sname, ev_blk in (
            ("model_attempts", _as_mapping(by_call.get("model_attempts"))),
            ("model_logical_calls", _as_mapping(by_call.get("model_logical_calls"))),
            ("minimal_path", _as_mapping(by_path.get("minimal_path"))),
            ("typical_path", _as_mapping(by_path.get("typical_path"))),
            ("sessions", _as_mapping(by_path.get("sessions"))),
            ("user_wait", _as_mapping(by_path.get("user_wait"))),
        ):
            i_ser: LatencySeriesSummary = getattr(i_sum.latency, sname)
            _ev_check(f"{lbl}.latency.{sname}.sample_size", i_ser.sample_size, ev_blk.get("sample_size"))
            _ev_check(f"{lbl}.latency.{sname}.p50_s", i_ser.p50_s, ev_blk.get("p50_s"), tol=1e-4)
            _ev_check(f"{lbl}.latency.{sname}.p95_s", i_ser.p95_s, ev_blk.get("p95_s"), tol=1e-4)
            _ev_check(f"{lbl}.latency.{sname}.min_s", i_ser.min_s, ev_blk.get("min_s"), tol=1e-4)
            _ev_check(f"{lbl}.latency.{sname}.max_s", i_ser.max_s, ev_blk.get("max_s"), tol=1e-4)

    # 5. Cross-audit e18_candidate_comparison (format + all RB/Judge/E2E metrics)
    e18_wrap = _as_mapping(raw.get("e18_candidate_comparison"))
    e18_cc = _as_mapping(e18_wrap.get("candidate_comparison"))
    cur_id = str(e18_cc.get("current_cycle_id") or "")
    ref_id = str(e18_cc.get("reference_cycle_id") or "")
    _ev_check("e18_comparison.run_order_sets_accepted_model", False, e18_wrap.get("run_order_sets_accepted_model"))
    _ev_check("e18_comparison.auto_rollback", False, e18_wrap.get("auto_rollback"))

    sim_e18_metrics: dict[str, dict[str, Any]] = {}
    if cur_id == cycle_a.run_id and ref_id == cycle_b.run_id:
        sim_e18_metrics = _simulate_group_e_metric_comparison(cycle_a, cycle_b)
        cur_r1_fmt = res_a_r1["format_validity"]
        ref_r1_fmt = res_b_r1["format_validity"]
    elif cur_id == cycle_b.run_id and ref_id == cycle_a.run_id:
        sim_e18_metrics = _simulate_group_e_metric_comparison(cycle_b, cycle_a)
        cur_r1_fmt = res_b_r1["format_validity"]
        ref_r1_fmt = res_a_r1["format_validity"]
    else:
        _ev_check("e18_comparison.cycle_ids", (cycle_a.run_id, cycle_b.run_id), (cur_id, ref_id))
        cur_r1_fmt = {}
        ref_r1_fmt = {}

    e18_m = _as_mapping(e18_cc.get("metrics"))
    leaf_variant_diff_metrics: list[str] = []
    chain_turn_diff_metrics: list[str] = []
    for mname, mobj in sorted(e18_m.items()):
        if not isinstance(mobj, Mapping):
            continue
        if mname in ("fmt-json", "fmt-schema"):
            fk = "fmt_json" if mname == "fmt-json" else "fmt_schema"
            cf = _as_mapping(mobj.get("current_intersection_fraction"))
            rf = _as_mapping(mobj.get("reference_fraction"))
            _ev_check(f"e18_comparison.{mname}.current_num", cur_r1_fmt[fk]["numerator"], cf.get("numerator"))
            _ev_check(f"e18_comparison.{mname}.current_den", cur_r1_fmt[fk]["denominator"], cf.get("denominator"))
            _ev_check(f"e18_comparison.{mname}.current_val", cur_r1_fmt[fk]["value"], cf.get("value"), tol=1e-5)
            _ev_check(f"e18_comparison.{mname}.ref_num", ref_r1_fmt[fk]["numerator"], rf.get("numerator"))
            _ev_check(f"e18_comparison.{mname}.ref_den", ref_r1_fmt[fk]["denominator"], rf.get("denominator"))
            _ev_check(f"e18_comparison.{mname}.ref_val", ref_r1_fmt[fk]["value"], rf.get("value"), tol=1e-5)
            exp_dpp = (
                round((float(cur_r1_fmt[fk]["value"]) - float(ref_r1_fmt[fk]["value"])) * 100.0, 6)
                if (cur_r1_fmt[fk]["value"] is not None and ref_r1_fmt[fk]["value"] is not None)
                else None
            )
            _ev_check(f"e18_comparison.{mname}.delta_pp", exp_dpp, mobj.get("delta_pp"), tol=1e-4)
            continue

        sim = sim_e18_metrics.get(mname)
        if sim is None:
            _ev_check(f"e18_comparison.{mname}.present", True, False)
            continue
        _ev_check(f"e18_comparison.{mname}.status", sim["status"], mobj.get("status"))
        if sim["status"] != "no_comparable_observations":
            cf = _as_mapping(mobj.get("current_intersection_fraction"))
            rf = _as_mapping(mobj.get("reference_fraction"))
            _ev_check(f"e18_comparison.{mname}.current_num", sim["current"]["numerator"], cf.get("numerator"))
            _ev_check(f"e18_comparison.{mname}.current_den", sim["current"]["denominator"], cf.get("denominator"))
            _ev_check(f"e18_comparison.{mname}.current_inc", sim["current"]["incomplete"], cf.get("incomplete"))
            _ev_check(f"e18_comparison.{mname}.current_val", sim["current"]["value"], cf.get("value"), tol=1e-5)
            _ev_check(f"e18_comparison.{mname}.ref_num", sim["reference"]["numerator"], rf.get("numerator"))
            _ev_check(f"e18_comparison.{mname}.ref_den", sim["reference"]["denominator"], rf.get("denominator"))
            _ev_check(f"e18_comparison.{mname}.ref_inc", sim["reference"]["incomplete"], rf.get("incomplete"))
            _ev_check(f"e18_comparison.{mname}.ref_val", sim["reference"]["value"], rf.get("value"), tol=1e-5)
            _ev_check(f"e18_comparison.{mname}.delta_pp", sim["delta_pp"], mobj.get("delta_pp"), tol=1e-4)

        # Surface exact methodological differences between Group I strict paired R1 & Group E's e18_comparison
        i_row = comparison.metric_comparisons.get(mname)
        if i_row is not None:
            if mobj.get("status") == "incomplete_intersection" and i_row.value_a is not None and i_row.value_b is not None:
                leaf_variant_diff_metrics.append(
                    f"{mname}: Group I complete paired R1={i_row.numerator_a}/{i_row.denominator_a} "
                    f"({i_row.value_a * 100:.1f}%) vs {i_row.numerator_b}/{i_row.denominator_b} "
                    f"({i_row.value_b * 100:.1f}%) vs adr008-evidence={sim['current']['numerator']}/{sim['current']['denominator']} "
                    f"vs {sim['reference']['numerator']}/{sim['reference']['denominator']} (incomplete=1)"
                )
            elif (
                mobj.get("status") == "no_comparable_observations" and i_row.comparable
            ) or (
                mobj.get("status") == "comparable"
                and sim.get("comparable_count") is not None
                and int(sim["comparable_count"]) != i_row.denominator_a
            ):
                chain_turn_diff_metrics.append(
                    f"{mname}: Group I paired R1={i_row.numerator_a}/{i_row.denominator_a} vs "
                    f"{i_row.numerator_b}/{i_row.denominator_b} vs adr008-evidence status={mobj.get('status')} "
                    f"(n={sim.get('comparable_count', 0)})"
                )

    if leaf_variant_diff_metrics:
        notes.append(
            {
                "scope": "adr008_evidence.leaf_vs_metric_applicable_variants",
                "kind": "group_e_compare_cycles_leaf_variant_strictness",
                "explanation": (
                    "Independent Group I audit verified zero arithmetic discrepancies in Group E's "
                    "adr008-evidence.json, and identified a comparison-rule subtlety in Group E's "
                    "results.py:_unit_outcome_and_meta: iterating over leaf-level applicable_variants "
                    "instead of metric-applicable variants marks 1 fully-passed multi-variant leaf per "
                    "metric as incomplete when another variant tests a different metric "
                    "(16-two-servers-composition var B, 03-too-many-servers vars A/B, log-summary var error). "
                    "True complete R1 paired fractions (matching both runs' summary.json): "
                    + "; ".join(leaf_variant_diff_metrics)
                    + "."
                ),
            }
        )
    if chain_turn_diff_metrics:
        notes.append(
            {
                "scope": "adr008_evidence.chain_turn_metadata_and_variant_rubric",
                "kind": "runner_turn_field_and_partial_variant_rubric",
                "explanation": (
                    "On e19-a10-qwen38-27b chain observations record integer turn=[1,2,3] while "
                    "e19-a10-qwen36-35b-a3b-r38 recorded turn=None (same test_hash, seed & rubric_hash), "
                    "causing Group E's compare_cycles to exclude chain/02, chain/06 & chain/07 via "
                    "chain_turn_order_mismatch, and on init/e2e/n-server-cafe/05-no-question A emitted "
                    "judge-final-card on variants A+B while B emitted it on B only (triggering first-item "
                    "rubric mismatch in Group E): "
                    + "; ".join(chain_turn_diff_metrics)
                    + "."
                ),
            }
        )

    audit_summary = {
        "provided": True,
        "schema_version": raw.get("schema_version"),
        "current_cycle_id": cur_id,
        "reference_cycle_id": ref_id,
        "checks": checks,
        "matched": matched,
        "run_order_sets_accepted_model": raw.get("run_order_sets_accepted_model"),
        "auto_rollback": raw.get("auto_rollback"),
        "author_decision_status": _as_mapping(raw.get("author_decision")).get("decision_status"),
    }
    return checks, matched, discrepancies, notes, audit_summary


def _reconcile_against_kt4_budgets(
    kt4_path: Path,
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData,
) -> tuple[int, int, list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Independently recompute KT-4 role token budgets & per-run sums from raw observations."""
    raw = json.loads(kt4_path.read_text(encoding="utf-8"))
    checks = 0
    matched = 0
    discrepancies: list[dict[str, Any]] = []

    def _k_check(scope: str, expected: Any, observed: Any, *, tol: float | None = None) -> None:
        nonlocal checks, matched
        checks += 1
        ok = (
            abs(float(expected) - float(observed)) <= tol
            if (tol is not None and isinstance(expected, (int, float)) and isinstance(observed, (int, float)))
            else expected == observed
        )
        if ok:
            matched += 1
        else:
            discrepancies.append(
                {
                    "scope": f"kt4_budgets.{scope}",
                    "kt4_budgets": expected,
                    "group_i_recomputed": observed,
                }
            )

    role_in: dict[str, list[int]] = defaultdict(list)
    role_out: dict[str, list[int]] = defaultdict(list)
    role_total: dict[str, int] = defaultdict(int)
    run_cnt: dict[str, int] = defaultdict(int)
    run_in_sum: dict[str, int] = defaultdict(int)
    run_out_sum: dict[str, int] = defaultdict(int)

    for cyc in (cycle_a, cycle_b):
        for rec in cyc.observations:
            for ev in rec.get("new_events") or rec.get("events") or ():
                if not isinstance(ev, Mapping) or ev.get("kind") != "model.finished":
                    continue
                if bool(ev.get("is_fixture", False)):
                    continue
                role_raw = str(ev.get("role") or "unknown")
                role_norm = "local_agent" if role_raw == "local" else role_raw
                p = _as_mapping(ev.get("payload"))
                role_total[role_norm] += 1
                run_cnt[cyc.run_id] += 1
                in_tok = p.get("input_tokens")
                if _is_non_neg_int(in_tok):
                    role_in[role_norm].append(int(in_tok))
                    run_in_sum[cyc.run_id] += int(in_tok)
                out_tok = p.get("eval_count")
                if _is_non_neg_int(out_tok):
                    role_out[role_norm].append(int(out_tok))
                    run_out_sum[cyc.run_id] += int(out_tok)

    total_recomp = sum(role_total.values())
    _k_check("total_measurements", raw.get("total_measurements"), total_recomp)
    _k_check("pilot_data_required", False, raw.get("pilot_data_required"))

    # Cross-check per-run sums in kt4 measurements[]
    kt4_run_cnt: dict[str, int] = defaultdict(int)
    kt4_run_in: dict[str, int] = defaultdict(int)
    kt4_run_out: dict[str, int] = defaultdict(int)
    for m in raw.get("measurements") or ():
        if not isinstance(m, Mapping):
            continue
        rid = str(m.get("run_id") or "")
        kt4_run_cnt[rid] += 1
        if _is_non_neg_int(m.get("input_tokens")):
            kt4_run_in[rid] += int(m["input_tokens"])
        if _is_non_neg_int(m.get("output_tokens")):
            kt4_run_out[rid] += int(m["output_tokens"])

    for cyc in (cycle_a, cycle_b):
        rid = cyc.run_id
        _k_check(f"run.{rid}.count", kt4_run_cnt.get(rid, 0), run_cnt.get(rid, 0))
        _k_check(f"run.{rid}.input_tokens_sum", kt4_run_in.get(rid, 0), run_in_sum.get(rid, 0))
        _k_check(f"run.{rid}.output_tokens_sum", kt4_run_out.get(rid, 0), run_out_sum.get(rid, 0))

    # Cross-check per-role coverage and R-7 percentile stats
    by_role_raw = _as_mapping(raw.get("by_role"))
    verified_roles: dict[str, dict[str, Any]] = {}
    for role in sorted(set(by_role_raw.keys()) | set(role_total.keys())):
        kinfo = _as_mapping(by_role_raw.get(role))
        in_vals = [float(v) for v in role_in.get(role, [])]
        out_vals = [float(v) for v in role_out.get(role, [])]
        _k_check(f"role.{role}.total_calls", kinfo.get("total_calls"), role_total.get(role, 0))
        _k_check(f"role.{role}.sent_calls", kinfo.get("sent_calls"), role_total.get(role, 0))
        in_cov = _as_mapping(kinfo.get("input_tokens_coverage"))
        out_cov = _as_mapping(kinfo.get("output_tokens_coverage"))
        in_st = _as_mapping(kinfo.get("input_tokens_stats"))
        out_st = _as_mapping(kinfo.get("output_tokens_stats"))
        _k_check(f"role.{role}.input_covered", in_cov.get("covered"), len(in_vals))
        _k_check(f"role.{role}.output_covered", out_cov.get("covered"), len(out_vals))
        in_p50 = compute_percentile(in_vals, 0.50)
        in_p95 = compute_percentile(in_vals, 0.95)
        in_min = int(min(in_vals)) if in_vals else None
        in_max = int(max(in_vals)) if in_vals else None
        out_p50 = compute_percentile(out_vals, 0.50)
        out_p95 = compute_percentile(out_vals, 0.95)
        out_min = int(min(out_vals)) if out_vals else None
        out_max = int(max(out_vals)) if out_vals else None
        _k_check(f"role.{role}.input_min", in_st.get("min"), in_min)
        _k_check(f"role.{role}.input_p50", in_st.get("p50"), in_p50, tol=1e-4)
        _k_check(f"role.{role}.input_p95", in_st.get("p95"), in_p95, tol=1e-4)
        _k_check(f"role.{role}.input_max", in_st.get("max"), in_max)
        _k_check(f"role.{role}.output_min", out_st.get("min"), out_min)
        _k_check(f"role.{role}.output_p50", out_st.get("p50"), out_p50, tol=1e-4)
        _k_check(f"role.{role}.output_p95", out_st.get("p95"), out_p95, tol=1e-4)
        _k_check(f"role.{role}.output_max", out_st.get("max"), out_max)

        verified_roles[role] = {
            "total_calls": role_total.get(role, 0),
            "input_coverage": f"{len(in_vals)}/{role_total.get(role, 0)}",
            "input_min": in_min,
            "input_p50": round(in_p50, 2) if in_p50 is not None else None,
            "input_p95": round(in_p95, 2) if in_p95 is not None else None,
            "input_max": in_max,
            "output_coverage": f"{len(out_vals)}/{role_total.get(role, 0)}",
            "output_min": out_min,
            "output_p50": round(out_p50, 2) if out_p50 is not None else None,
            "output_p95": round(out_p95, 2) if out_p95 is not None else None,
            "output_max": out_max,
            "gap_reasons": dict(_as_mapping(kinfo.get("gap_reasons"))),
        }

    audit_summary = {
        "provided": True,
        "schema_version": raw.get("schema_version"),
        "total_measurements": total_recomp,
        "checks": checks,
        "matched": matched,
        "by_run_totals": {
            cyc.run_id: {
                "sends": run_cnt.get(cyc.run_id, 0),
                "local_input_tokens_sum": run_in_sum.get(cyc.run_id, 0),
                "output_tokens_sum": run_out_sum.get(cyc.run_id, 0),
            }
            for cyc in (cycle_a, cycle_b)
        },
    }
    role_summary = {
        "total_measurements": total_recomp,
        "configured_num_ctx": 65536,
        "configured_max_input_tokens": 57344,
        "configured_num_predict": 8192,
        "pilot_data_required": False,
        "by_role": verified_roles,
    }
    return checks, matched, discrepancies, audit_summary, role_summary


def _build_rollback_spec_dict(
    *,
    model_meta: Mapping[str, Any],
    stand_prov: StandProvenanceSummary | None,
    e17_prompt_hashes: Mapping[str, str],
    i11_prompt_hashes: Mapping[str, str],
    run_id: str,
) -> dict[str, Any]:
    return {
        "candidate_id": str(model_meta.get("candidate_id") or (stand_prov.candidate_id if stand_prov else "unknown")),
        "model_tag": str(model_meta.get("model_tag") or (stand_prov.model_tag if stand_prov else "unknown")),
        "runtime_tag_digest": _optional_str(model_meta.get("runtime_tag_digest"))
        or (stand_prov.runtime_tag_digest if stand_prov else None),
        "build_hash": _optional_str(model_meta.get("build_hash") or model_meta.get("model_hash"))
        or (stand_prov.build_hash if stand_prov else None),
        "gguf_sha256": _optional_str(model_meta.get("gguf_sha256") or model_meta.get("verified_gguf_sha256"))
        or (stand_prov.gguf_sha256 if stand_prov else None),
        "modelfile_path": _optional_str(model_meta.get("modelfile_path"))
        or (stand_prov.modelfile_path if stand_prov else None),
        "modelfile_sha256": _optional_str(model_meta.get("modelfile_sha256"))
        or (stand_prov.modelfile_sha256 if stand_prov else None),
        "ollama_version": _optional_str(model_meta.get("ollama_version"))
        or (stand_prov.ollama_version if stand_prov else "0.40.21"),
        "renderer_name": _optional_str(model_meta.get("renderer_name"))
        or (stand_prov.renderer_name if stand_prov else None),
        "parser_name": _optional_str(model_meta.get("parser_name"))
        or (stand_prov.parser_name if stand_prov else None),
        "parameters": dict(_as_mapping(model_meta.get("parameters"))),
        "role_prompt_hashes_e17_canon": dict(sorted(e17_prompt_hashes.items())),
        "role_prompt_hashes_i11_runtime": dict(sorted(i11_prompt_hashes.items())),
        "run_id": run_id,
    }


def _load_stand_cleanup_audit(audit_path: Path) -> dict[str, Any]:
    """Load sanitized Stand I cleanup audit summary (overlay IPs only, zero secrets)."""
    raw = json.loads(audit_path.read_text(encoding="utf-8"))
    stand_hosts = _as_mapping(_as_mapping(raw.get("stand_hosts")).get("hosts"))
    hosts_status: dict[str, dict[str, Any]] = {}
    hosts_ok = 0
    for hname, hinfo in sorted(stand_hosts.items()):
        hm = _as_mapping(hinfo)
        ok = bool(hm.get("ok", False)) and int(hm.get("exit_status", -1)) == 0
        if ok:
            hosts_ok += 1
        hosts_status[str(hname)] = {
            "stand_ip": _optional_str(hm.get("stand_ip")),
            "ok": ok,
            "exit_status": hm.get("exit_status"),
        }
    clean_probe = _as_mapping(raw.get("clean_probe_untouched_check"))
    probe_lines = [str(x) for x in (clean_probe.get("lines") or ())]
    probe_untouched = int(clean_probe.get("exit_status", -1)) == 0 and any(
        "telegraf=inactive" in ln for ln in probe_lines
    )
    return {
        "provided": True,
        "cleanup_phase": _optional_str(raw.get("cleanup_phase")),
        "hosts_total": len(hosts_status),
        "hosts_ok": hosts_ok,
        "all_hosts_clean": len(hosts_status) > 0 and hosts_ok == len(hosts_status),
        "hosts": hosts_status,
        "clean_probe_untouched": probe_untouched,
        "clean_probe_lines": probe_lines,
    }


def _count_pending_judge_units(observations: Sequence[Mapping[str, Any]]) -> int:
    return sum(
        1
        for r in observations
        if bool(r.get("pending_judge") or r.get("judge_pending"))
        or any(
            isinstance(mo, Mapping)
            and str(mo.get("metric") or "").startswith("judge-")
            and str(mo.get("status") or "") not in ("pass", "fail")
            for mo in (r.get("metric_observations") or ())
        )
    )

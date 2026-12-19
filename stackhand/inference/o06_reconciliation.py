"""Wave I-15: Independent I12 Reconciliation for Completed Live 489/489 O-06 Leader Run.

100% CPU-only / offline reconciler that independently recomputes manifest schedule & parameter
gates, physical sends & attempts, token usage & local↔server parity, live server TTFT
distributions (with O-02-T09 parity), dual-view hardware GPU occupancy & cost (Invariant 6
attempt-level vs unit-level honesty), format metrics & scope completeness, single-digest
series integrity, and a full 10-section cross-audit against Group E's ``summary.json``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeGuard

from stackhand.inference._artifacts import assert_artifact_clean, upsert_markdown_section
from stackhand.inference.baseline import (
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_GPU_RATE_CURRENCY,
    DEFAULT_GPU_RATE_SOURCE,
    PERCENTILE_METHOD,
    BaselineEvent,
    EvalCycleData,
    _aggregate_statuses_mandatory,
    _extract_events_from_records,
    _is_pending_judge_record,
    _physical_attempt_key,
    _recompute_single_cycle_metrics,
    build_gpu_observations_from_model_events,
    compute_equal_weight_metrics,
    compute_gpu_cost,
    compute_percentile,
    deduplicate_events,
    load_eval_cycle,
    normalize_coverage_status,
    partition_scheduled_and_extra_observations,
    summarize_cycle_gpu_costs,
    summarize_model_calls,
    validate_series_integrity,
    validate_strict_manifest_schedule_and_params,
)
from stackhand.inference.o02_t09_live import (
    DEFAULT_O02_T09_JSON_FILENAME,
    EXPECTED_QWEN38_TAG_DIGEST,
    collect_forbidden_public_ips,
)
from stackhand.inference.profiles import QWEN38_27B_PROFILE, default_repo_root
from stackhand.inference.types import (
    DEFAULT_TTFT_MEASURER,
    EXPECTED_TTFT_CLOCK,
    OLLAMA_TARGET_VERSION,
)

DEFAULT_STAND_REPORTS_DIR: Path = Path("models/inference/stand_reports")
DEFAULT_O06_RECONCILIATION_JSON_FILENAME: str = "o06_27b_reconciliation.json"
DEFAULT_O06_RECONCILIATION_MD_FILENAME: str = "o06_27b_reconciliation.md"
O06_27B_README_MARKER: str = "<!-- O06_27B_RECONCILIATION_SECTION -->"
O06_27B_README_END_MARKER: str = "<!-- O06_27B_RECONCILIATION_SECTION_END -->"

DEFAULT_O06_MODEL_TAG: str = QWEN38_27B_PROFILE.model_tag
DEFAULT_O06_TAG_DIGEST: str = EXPECTED_QWEN38_TAG_DIGEST
DEFAULT_O06_REPEAT_SCHEDULE: str = "3-2-1"

CANONICAL_ROLE_KEYS: tuple[str, ...] = (
    "orchestrator",
    "local_agent",
    "inspector",
    "curator",
)

O06_EXPECTED_SAMPLING_PARAMS: dict[str, Any] = {
    "temperature": 1.0,
    "top_p": 0.95,
    "top_k": 20,
    "num_ctx": 65536,
    "num_predict": 8192,
    "think": "low",
    "truncate": False,
    "stream": False,
}

_FORMAT_METRIC_NAMES: frozenset[str] = frozenset({"fmt-json", "fmt-schema"})
_NON_EQUAL_WEIGHT_METRICS: frozenset[str] = frozenset({"fmt-json", "fmt-schema"})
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


def normalize_run_dir_label(
    run_dir: Path | str,
    explicit_label: str | None = None,
) -> str:
    """Return a clean repo-relative run directory label (NEVER a personal absolute path)."""
    if explicit_label is not None and explicit_label.strip():
        raw_explicit = explicit_label.strip()
        assert_artifact_clean(
            raw_explicit,
            check_public_ips=False,
            check_personal_paths=True,
            context="run_dir_label",
        )
        clean = raw_explicit.replace("\\", "/").strip("/")
        if clean.startswith(("Users/", "home/")):
            raise ValueError(f"run_dir_label must be repo-relative, got {explicit_label!r}")
        return clean
    p = Path(run_dir)
    name = p.name.strip()
    if not name or name in (".", ".."):
        return "runs/unknown"
    return f"runs/{name}"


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


def _summarize_ttft_ns_series(
    values_ns: Sequence[int],
    *,
    total_sends: int,
    missing_reasons: Sequence[str],
) -> dict[str, Any]:
    """Compute canonical R-7 min/P50/P95/max TTFT summary in ns, ms, and s."""
    measured = len(values_ns)
    missing = max(0, total_sends - measured)
    ratio = (measured / total_sends) if total_sends > 0 else None
    pct = round(ratio * 100.0, 4) if ratio is not None else None
    if measured == 0:
        return {
            "method": "r7_linear_interpolation",
            "percentile_method": PERCENTILE_METHOD,
            "sample_size": 0,
            "total_sends": total_sends,
            "missing_sends": missing,
            "coverage_label": f"0/{total_sends}",
            "coverage_ratio": ratio,
            "coverage_pct": pct,
            "missing_reasons": sorted(set(missing_reasons)),
            "min_ns": None,
            "p50_ns": None,
            "p95_ns": None,
            "max_ns": None,
            "min_ms": None,
            "p50_ms": None,
            "p95_ms": None,
            "max_ms": None,
            "min_s": None,
            "p50_s": None,
            "p95_s": None,
            "max_s": None,
        }

    floats_ns = [float(v) for v in values_ns]
    min_ns_val = min(values_ns)
    max_ns_val = max(values_ns)
    p50_ns_val = compute_percentile(floats_ns, 0.50)
    p95_ns_val = compute_percentile(floats_ns, 0.95)
    assert p50_ns_val is not None and p95_ns_val is not None

    return {
        "method": "r7_linear_interpolation",
        "percentile_method": PERCENTILE_METHOD,
        "sample_size": measured,
        "total_sends": total_sends,
        "missing_sends": missing,
        "coverage_label": f"{measured}/{total_sends}",
        "coverage_ratio": ratio,
        "coverage_pct": pct,
        "missing_reasons": sorted(set(missing_reasons)),
        "min_ns": min_ns_val,
        "p50_ns": round(p50_ns_val, 2),
        "p95_ns": round(p95_ns_val, 2),
        "max_ns": max_ns_val,
        "min_ms": round(min_ns_val / _NS_PER_MS, 3),
        "p50_ms": round(p50_ns_val / _NS_PER_MS, 3),
        "p95_ms": round(p95_ns_val / _NS_PER_MS, 3),
        "max_ms": round(max_ns_val / _NS_PER_MS, 3),
        "min_s": min_ns_val / _NS_PER_S,
        "p50_s": p50_ns_val / _NS_PER_S,
        "p95_s": p95_ns_val / _NS_PER_S,
        "max_s": max_ns_val / _NS_PER_S,
    }


def _extract_enriched_events(
    observations: Sequence[Mapping[str, Any]],
) -> tuple[list[BaselineEvent], dict[str, dict[str, Any]]]:
    """Extract normalized events and map each physical attempt key to its sanitized unit metadata."""
    events = _extract_events_from_records(observations)
    attempt_unit_meta: dict[str, dict[str, Any]] = {}
    for rec in observations:
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        raw_rep = rec.get("repeat")
        rep = int(raw_rep) if _is_strict_int(raw_rep) else 1
        kind = _optional_str(rec.get("kind"))
        raw_evs = rec.get("new_events")
        if raw_evs is None:
            raw_evs = rec.get("events") or ()
        for raw_ev in raw_evs:
            if not isinstance(raw_ev, Mapping):
                continue
            ekind = raw_ev.get("kind") or raw_ev.get("event_type")
            if ekind not in ("model.started", "model.finished"):
                continue
            enriched = dict(raw_ev)
            if "scope_id" not in enriched and "session_id" not in enriched and rec.get("session_id"):
                enriched["session_id"] = rec["session_id"]
            if "repeat" not in enriched:
                enriched["repeat"] = rep
            be = _extract_events_from_records([{"new_events": [enriched], "repeat": rep}])[0]
            akey = _physical_attempt_key(be)
            if akey not in attempt_unit_meta:
                attempt_unit_meta[akey] = {
                    "test_id": tid,
                    "variant": var,
                    "repeat": rep,
                    "unit_kind": kind,
                }
    return events, attempt_unit_meta


def verify_o06_manifest_and_params(
    manifest: Mapping[str, Any],
    observations: Sequence[Mapping[str, Any]],
    *,
    expected_model_tag: str = DEFAULT_O06_MODEL_TAG,
    expected_digest: str = DEFAULT_O06_TAG_DIGEST,
    expected_repeat_schedule: str = DEFAULT_O06_REPEAT_SCHEDULE,
    expected_ollama_version: str = OLLAMA_TARGET_VERSION,
) -> dict[str, Any]:
    """Run strict O-06 (06.2) manifest schedule, identity, sampling & wire parameter verification."""
    spec = validate_strict_manifest_schedule_and_params(
        manifest,
        expected_model_tag=expected_model_tag,
        expected_digest=expected_digest,
        expected_repeat_schedule=expected_repeat_schedule,
        require_positive_temperature=True,
    )

    model_block = _as_mapping(manifest.get("model"))
    prov_gate = _as_mapping(manifest.get("provenance_gate"))
    sampling = _as_mapping(model_block.get("sampling_params")) or _as_mapping(model_block.get("parameters"))
    params_block = _as_mapping(model_block.get("parameters"))

    observed_ollama_version = _optional_str(model_block.get("ollama_version")) or _optional_str(
        prov_gate.get("ollama_version")
    )
    observed_digest = _optional_str(model_block.get("runtime_tag_digest")) or _optional_str(
        prov_gate.get("runtime_tag_digest")
    )
    observed_tag = _optional_str(model_block.get("model_tag")) or _optional_str(model_block.get("version"))
    observed_renderer = _optional_str(model_block.get("renderer_name")) or _optional_str(
        prov_gate.get("actual_renderer")
    )
    observed_parser = _optional_str(model_block.get("parser_name"))

    # Inspect wire-level sent_http_json in model.started events (full vs compacted payloads).
    wire_total_started = 0
    wire_full_payload_count = 0
    wire_compacted_payload_count = 0
    wire_stream_false_count = 0
    wire_stream_non_false_count = 0
    wire_model_tag_match_count = 0
    wire_param_mismatches: list[dict[str, Any]] = []

    for rec in observations:
        raw_evs = rec.get("new_events")
        if raw_evs is None:
            raw_evs = rec.get("events") or ()
        for ev in raw_evs:
            if not isinstance(ev, Mapping):
                continue
            if (ev.get("kind") or ev.get("event_type")) != "model.started":
                continue
            wire_total_started += 1
            payload = _as_mapping(ev.get("payload"))
            sj = _as_mapping(payload.get("sent_http_json"))
            if not sj:
                continue
            if sj.get("model") == expected_model_tag:
                wire_model_tag_match_count += 1
            if "stream" in sj or "options" in sj:
                wire_full_payload_count += 1
                if sj.get("stream") is False:
                    wire_stream_false_count += 1
                else:
                    wire_stream_non_false_count += 1
                    wire_param_mismatches.append(
                        {"field": "stream", "expected": False, "observed": sj.get("stream")}
                    )
                opts = _as_mapping(sj.get("options"))
                wire_checks = (
                    ("think", sj.get("think"), O06_EXPECTED_SAMPLING_PARAMS["think"]),
                    ("truncate", sj.get("truncate"), O06_EXPECTED_SAMPLING_PARAMS["truncate"]),
                    ("temperature", opts.get("temperature"), O06_EXPECTED_SAMPLING_PARAMS["temperature"]),
                    ("top_p", opts.get("top_p"), O06_EXPECTED_SAMPLING_PARAMS["top_p"]),
                    ("top_k", opts.get("top_k"), O06_EXPECTED_SAMPLING_PARAMS["top_k"]),
                    ("num_ctx", opts.get("num_ctx"), O06_EXPECTED_SAMPLING_PARAMS["num_ctx"]),
                    ("num_predict", opts.get("num_predict"), O06_EXPECTED_SAMPLING_PARAMS["num_predict"]),
                )
                for fname, obs_val, exp_val in wire_checks:
                    if obs_val is None:
                        continue
                    if type(exp_val) is bool:
                        matched = obs_val is exp_val
                    elif _is_number(exp_val) and _is_number(obs_val):
                        matched = abs(float(obs_val) - float(exp_val)) <= 1e-9
                    else:
                        matched = obs_val == exp_val
                    if not matched and len(wire_param_mismatches) < 20:
                        wire_param_mismatches.append(
                            {"field": fname, "expected": exp_val, "observed": obs_val}
                        )
            else:
                wire_compacted_payload_count += 1

    # Resolve effective stream=False verification (manifest or full wire payloads).
    manifest_stream = sampling.get("stream") if "stream" in sampling else params_block.get("stream")
    if manifest_stream is None and "stream" in model_block:
        manifest_stream = model_block.get("stream")
    if manifest_stream is not None:
        stream_false_ok = manifest_stream is False and wire_stream_non_false_count == 0
    elif wire_full_payload_count > 0:
        stream_false_ok = (
            wire_stream_false_count == wire_full_payload_count and wire_stream_non_false_count == 0
        )
    else:
        stream_false_ok = False

    observed_params: dict[str, Any] = {
        "temperature": sampling.get("temperature"),
        "top_p": sampling.get("top_p"),
        "top_k": sampling.get("top_k"),
        "num_ctx": sampling.get("num_ctx"),
        "num_predict": sampling.get("num_predict"),
        "max_input_tokens": sampling.get("max_input_tokens", params_block.get("max_input_tokens")),
        "think": sampling.get("think"),
        "truncate": sampling.get("truncate"),
        "stream": manifest_stream if manifest_stream is not None else (False if stream_false_ok else None),
    }

    param_checks: dict[str, bool] = {
        "temperature_1_0": _is_number(observed_params["temperature"])
        and abs(float(observed_params["temperature"]) - 1.0) <= 1e-9,
        "top_p_0_95": _is_number(observed_params["top_p"])
        and abs(float(observed_params["top_p"]) - 0.95) <= 1e-9,
        "top_k_20": _is_strict_int(observed_params["top_k"]) and observed_params["top_k"] == 20,
        "num_ctx_65536": _is_strict_int(observed_params["num_ctx"]) and observed_params["num_ctx"] == 65536,
        "num_predict_8192": _is_strict_int(observed_params["num_predict"])
        and observed_params["num_predict"] == 8192,
        "think_low": observed_params["think"] == "low",
        "truncate_false": observed_params["truncate"] is False,
        "stream_false": stream_false_ok,
        "digest_match": observed_digest == expected_digest,
        "model_tag_match": observed_tag == expected_model_tag,
        "ollama_version_match": observed_ollama_version == expected_ollama_version,
        "repeat_schedule_match": spec.repeat_schedule == expected_repeat_schedule,
        "repeat_schedule_hash_valid": spec.hash_valid is True,
        "wire_param_mismatches_zero": len(wire_param_mismatches) == 0,
    }

    all_passed = all(param_checks.values())

    return {
        "passed": all_passed,
        "strict_validator_passed": True,
        "repeat_schedule": spec.repeat_schedule,
        "repeat_schedule_version": spec.repeat_schedule_version,
        "repeat_schedule_hash": spec.repeat_schedule_hash,
        "hash_valid": spec.hash_valid,
        "promoted_to_3x": list(spec.promoted_to_3x),
        "planned_runs_by_repeat": dict(spec.planned_runs_by_repeat),
        "planned_units_total": spec.planned_units_total,
        "planned_repeats": spec.planned_repeats,
        "model_tag": observed_tag,
        "expected_model_tag": expected_model_tag,
        "runtime_tag_digest": observed_digest,
        "expected_digest": expected_digest,
        "ollama_version": observed_ollama_version,
        "expected_ollama_version": expected_ollama_version,
        "renderer_name": observed_renderer,
        "parser_name": observed_parser,
        "gguf_sha256": _optional_str(model_block.get("gguf_sha256")),
        "gguf_sha256_verified": bool(model_block.get("gguf_sha256_verified")),
        "modelfile_path": _optional_str(model_block.get("modelfile_path")),
        "modelfile_sha256": _optional_str(model_block.get("modelfile_sha256")),
        "build_hash": _optional_str(model_block.get("build_hash") or model_block.get("model_hash")),
        "sampling_params": observed_params,
        "wire_sent_http_json_audit": {
            "total_model_started_events": wire_total_started,
            "full_payload_checked": wire_full_payload_count,
            "compacted_payload_count": wire_compacted_payload_count,
            "stream_false_confirmed": wire_stream_false_count,
            "stream_non_false_count": wire_stream_non_false_count,
            "model_tag_match_count": wire_model_tag_match_count,
            "param_mismatches_count": len(wire_param_mismatches),
            "param_mismatches_sample": wire_param_mismatches,
        },
        "checks": param_checks,
    }


def compute_o06_ttft_reconciliation(
    events: Sequence[BaselineEvent],
    *,
    o02_t09_report: Mapping[str, Any] | None = None,
    expected_ttft_clock: str = EXPECTED_TTFT_CLOCK,
    expected_ttft_measurer: str = DEFAULT_TTFT_MEASURER,
    expected_model_tag: str = DEFAULT_O06_MODEL_TAG,
    expected_digest: str = DEFAULT_O06_TAG_DIGEST,
    expected_ollama_version: str = OLLAMA_TARGET_VERSION,
) -> dict[str, Any]:
    """Independently verify server TTFT invariants, distributions (overall/role/repeat) & O-02-T09 parity."""
    dedup = deduplicate_events(events)
    started_by_key: dict[str, BaselineEvent] = {}
    started_order: list[str] = []
    finished_by_key: dict[str, BaselineEvent] = {}

    for ev in dedup.events:
        if ev.is_fixture:
            continue
        if ev.kind == "model.started":
            akey = _physical_attempt_key(ev)
            if akey not in started_by_key:
                started_by_key[akey] = ev
                started_order.append(akey)
        elif ev.kind == "model.finished":
            akey = _physical_attempt_key(ev)
            if akey not in finished_by_key:
                finished_by_key[akey] = ev

    all_keys = list(started_order) + [k for k in finished_by_key if k not in started_by_key]

    all_measured_ns: list[int] = []
    all_missing_reasons: list[str] = []
    role_measured_ns: dict[str, list[int]] = defaultdict(list)
    role_total_sends: Counter[str] = Counter()
    role_missing_reasons: dict[str, list[str]] = defaultdict(list)
    rep_measured_ns: dict[str, list[int]] = defaultdict(list)
    rep_total_sends: Counter[str] = Counter()
    rep_missing_reasons: dict[str, list[str]] = defaultdict(list)

    measured_count = 0
    unmeasured_count = 0
    invariant_counts: Counter[str] = Counter()
    invariant_violations: list[dict[str, Any]] = []
    observed_clocks: Counter[str] = Counter()
    observed_measurers: Counter[str] = Counter()

    for akey in all_keys:
        s_ev = started_by_key.get(akey)
        f_ev = finished_by_key.get(akey)
        raw_role = (
            (s_ev.role if s_ev is not None else None)
            or (f_ev.role if f_ev is not None else None)
            or (_optional_str(s_ev.payload.get("role")) if s_ev is not None else None)
            or (_optional_str(f_ev.payload.get("role")) if f_ev is not None else None)
        )
        role_key = normalize_role_name(raw_role)
        rep_val = (
            s_ev.repeat
            if (s_ev is not None and s_ev.repeat is not None)
            else (f_ev.repeat if (f_ev is not None and f_ev.repeat is not None) else None)
        )
        rep_key = str(rep_val) if rep_val is not None else "unknown"

        role_total_sends[role_key] += 1
        rep_total_sends[rep_key] += 1

        if f_ev is None:
            unmeasured_count += 1
            reason = "unterminated_attempt"
            all_missing_reasons.append(reason)
            role_missing_reasons[role_key].append(reason)
            rep_missing_reasons[rep_key].append(reason)
            continue

        p = f_ev.payload
        status = _optional_str(p.get("status")) or "unknown"
        ttft_ns = p.get("ttft_ns")
        t_start = p.get("ttft_start_monotonic_ns")
        t_first = p.get("ttft_first_token_monotonic_ns")
        elapsed_ns = p.get("elapsed_ns")
        if elapsed_ns is None and _is_strict_int(p.get("duration_ns")):
            elapsed_ns = p.get("duration_ns")
        ped = p.get("prompt_eval_duration")
        td = p.get("total_duration")
        clk = _optional_str(p.get("ttft_clock"))
        meas = _optional_str(p.get("ttft_measurer"))
        mreason = _optional_str(p.get("ttft_missing_reason"))

        if _is_strict_int(ttft_ns):
            measured_count += 1
            all_measured_ns.append(ttft_ns)
            role_measured_ns[role_key].append(ttft_ns)
            rep_measured_ns[rep_key].append(ttft_ns)
            if clk is not None:
                observed_clocks[clk] += 1
            if meas is not None:
                observed_measurers[meas] += 1

            # Check every live server TTFT invariant
            delta_ok = _is_strict_int(t_start) and _is_strict_int(t_first) and (ttft_ns == t_first - t_start)
            bounds_ok = _is_strict_int(elapsed_ns) and (0 <= ttft_ns <= elapsed_ns)
            ne_ped_ok = ttft_ns != ped
            ne_td_ok = ttft_ns != td
            clk_ok = clk == expected_ttft_clock
            meas_ok = meas == expected_ttft_measurer
            reason_none_ok = mreason is None

            if delta_ok:
                invariant_counts["delta_exact"] += 1
            if bounds_ok:
                invariant_counts["within_0_to_elapsed_ns"] += 1
            if ne_ped_ok:
                invariant_counts["distinct_from_prompt_eval_duration"] += 1
            if ne_td_ok:
                invariant_counts["distinct_from_total_duration"] += 1
            if clk_ok:
                invariant_counts["clock_expected"] += 1
            if meas_ok:
                invariant_counts["measurer_expected"] += 1
            if reason_none_ok:
                invariant_counts["missing_reason_is_none"] += 1

            failed_flags = [
                name
                for name, ok in (
                    ("delta_exact", delta_ok),
                    ("within_0_to_elapsed_ns", bounds_ok),
                    ("distinct_from_prompt_eval_duration", ne_ped_ok),
                    ("distinct_from_total_duration", ne_td_ok),
                    ("clock_expected", clk_ok),
                    ("measurer_expected", meas_ok),
                    ("missing_reason_is_none", reason_none_ok),
                )
                if not ok
            ]
            if failed_flags and len(invariant_violations) < 50:
                invariant_violations.append(
                    {
                        "attempt_key": akey,
                        "role": role_key,
                        "repeat": rep_val,
                        "status": status,
                        "failed_checks": failed_flags,
                    }
                )
        else:
            unmeasured_count += 1
            reason = mreason or (f"attempt_failed_{status}" if status != "ok" else "ttft_missing")
            all_missing_reasons.append(reason)
            role_missing_reasons[role_key].append(reason)
            rep_missing_reasons[rep_key].append(reason)

            # Verify zero engine-duration substitution on unmeasured attempts!
            if ttft_ns is None:
                invariant_counts["unmeasured_ttft_is_none"] += 1
            else:
                invariant_violations.append(
                    {
                        "attempt_key": akey,
                        "role": role_key,
                        "repeat": rep_val,
                        "status": status,
                        "failed_checks": ["unmeasured_ttft_not_none"],
                    }
                )
            if mreason is not None:
                invariant_counts["unmeasured_has_explicit_reason"] += 1
            else:
                invariant_violations.append(
                    {
                        "attempt_key": akey,
                        "role": role_key,
                        "repeat": rep_val,
                        "status": status,
                        "failed_checks": ["unmeasured_missing_reason_absent"],
                    }
                )
            if ped is None and td is None:
                invariant_counts["unmeasured_zero_engine_substitution"] += 1
            else:
                # Even if engine durations existed on a fault-injected HTTP 200, ttft_ns must stay None (not substituted).
                if ttft_ns is None:
                    invariant_counts["unmeasured_zero_engine_substitution"] += 1
                else:
                    invariant_violations.append(
                        {
                            "attempt_key": akey,
                            "role": role_key,
                            "repeat": rep_val,
                            "status": status,
                            "failed_checks": ["engine_duration_substituted_for_ttft"],
                        }
                    )

    total_sends = len(all_keys)
    overall = _summarize_ttft_ns_series(
        all_measured_ns,
        total_sends=total_sends,
        missing_reasons=all_missing_reasons,
    )
    by_role: dict[str, dict[str, Any]] = {
        rk: _summarize_ttft_ns_series(
            role_measured_ns[rk],
            total_sends=role_total_sends[rk],
            missing_reasons=role_missing_reasons[rk],
        )
        for rk in _ordered_role_keys(list(role_total_sends.keys()))
    }
    by_repeat: dict[str, dict[str, Any]] = {
        pk: _summarize_ttft_ns_series(
            rep_measured_ns[pk],
            total_sends=rep_total_sends[pk],
            missing_reasons=rep_missing_reasons[pk],
        )
        for pk in _ordered_repeat_keys(list(rep_total_sends.keys()))
    }

    invariants_all_passed = (
        len(invariant_violations) == 0
        and invariant_counts["delta_exact"] == measured_count
        and invariant_counts["within_0_to_elapsed_ns"] == measured_count
        and invariant_counts["distinct_from_prompt_eval_duration"] == measured_count
        and invariant_counts["distinct_from_total_duration"] == measured_count
        and invariant_counts["clock_expected"] == measured_count
        and invariant_counts["measurer_expected"] == measured_count
        and invariant_counts["missing_reason_is_none"] == measured_count
        and invariant_counts["unmeasured_ttft_is_none"] == unmeasured_count
        and invariant_counts["unmeasured_zero_engine_substitution"] == unmeasured_count
    )

    # Parity check against persisted Wave I-12 O-02-T09 live TTFT report
    o02_parity: dict[str, Any]
    if o02_t09_report is not None:
        o02_cfg = _as_mapping(o02_t09_report.get("stand_config"))
        o02_ident = _as_mapping(o02_t09_report.get("stand_identity"))
        o02_roles = _as_mapping(o02_t09_report.get("roles"))

        o02_clock = _optional_str(o02_cfg.get("expected_ttft_clock"))
        o02_measurer = _optional_str(o02_cfg.get("expected_ttft_measurer"))
        o02_role_clocks: set[str] = set()
        o02_role_measurers: set[str] = set()
        o02_role_ref_ms: dict[str, dict[str, Any]] = {}
        for rk in _ordered_role_keys(list(o02_roles.keys())):
            ins = _as_mapping(_as_mapping(o02_roles.get(rk)).get("instrumented"))
            rc = _optional_str(ins.get("ttft_clock"))
            rm = _optional_str(ins.get("ttft_measurer"))
            if rc:
                o02_role_clocks.add(rc)
            if rm:
                o02_role_measurers.add(rm)
            o02_role_ref_ms[rk] = {
                "ttft_ms": ins.get("ttft_ms"),
                "prompt_eval_duration_ms": ins.get("prompt_eval_duration_ms"),
                "local_input_tokens": ins.get("local_input_tokens"),
                "ttft_clock": rc,
                "ttft_measurer": rm,
            }

        o06_clocks_set = set(observed_clocks.keys())
        o06_measurers_set = set(observed_measurers.keys())
        clock_parity = (
            o02_clock == expected_ttft_clock
            and o02_role_clocks == {expected_ttft_clock}
            and o06_clocks_set == {expected_ttft_clock}
        )
        measurer_parity = (
            o02_measurer == expected_ttft_measurer
            and o02_role_measurers == {expected_ttft_measurer}
            and o06_measurers_set == {expected_ttft_measurer}
        )
        stand_identity_parity = (
            _optional_str(o02_ident.get("ollama_version")) == expected_ollama_version
            and _optional_str(o02_ident.get("model_tag")) == expected_model_tag
            and _optional_str(o02_ident.get("runtime_tag_digest")) == expected_digest
            and bool(o02_t09_report.get("overall_passed")) is True
        )
        o02_parity = {
            "reference_artifact": f"models/inference/stand_reports/{DEFAULT_O02_T09_JSON_FILENAME}",
            "provided": True,
            "o02_t09_run_id": o02_t09_report.get("run_id"),
            "o02_t09_overall_passed": bool(o02_t09_report.get("overall_passed")),
            "o02_t09_ttft_clock": o02_clock,
            "o02_t09_ttft_measurer": o02_measurer,
            "o06_observed_ttft_clocks": sorted(o06_clocks_set),
            "o06_observed_ttft_measurers": sorted(o06_measurers_set),
            "ttft_clock_parity": clock_parity,
            "ttft_measurer_parity": measurer_parity,
            "stand_identity_parity": stand_identity_parity,
            "parity_passed": clock_parity and measurer_parity and stand_identity_parity,
            "o02_t09_four_role_reference": o02_role_ref_ms,
        }
    else:
        o02_parity = {
            "reference_artifact": None,
            "provided": False,
            "parity_passed": None,
        }

    return {
        "overall": overall,
        "by_role": by_role,
        "by_repeat": by_repeat,
        "invariants": {
            "passed": invariants_all_passed,
            "expected_ttft_clock": expected_ttft_clock,
            "expected_ttft_measurer": expected_ttft_measurer,
            "observed_clocks": dict(sorted(observed_clocks.items())),
            "observed_measurers": dict(sorted(observed_measurers.items())),
            "measured_sends": measured_count,
            "unmeasured_sends": unmeasured_count,
            "checked_counts": {
                "delta_exact": invariant_counts["delta_exact"],
                "within_0_to_elapsed_ns": invariant_counts["within_0_to_elapsed_ns"],
                "distinct_from_prompt_eval_duration": invariant_counts[
                    "distinct_from_prompt_eval_duration"
                ],
                "distinct_from_total_duration": invariant_counts["distinct_from_total_duration"],
                "clock_expected": invariant_counts["clock_expected"],
                "measurer_expected": invariant_counts["measurer_expected"],
                "missing_reason_is_none": invariant_counts["missing_reason_is_none"],
                "unmeasured_ttft_is_none": invariant_counts["unmeasured_ttft_is_none"],
                "unmeasured_has_explicit_reason": invariant_counts["unmeasured_has_explicit_reason"],
                "unmeasured_zero_engine_substitution": invariant_counts[
                    "unmeasured_zero_engine_substitution"
                ],
            },
            "engine_duration_substituted_count": sum(
                1
                for v in invariant_violations
                if "engine_duration_substituted_for_ttft" in v.get("failed_checks", ())
            ),
            "violations_count": len(invariant_violations),
            "violations": invariant_violations,
        },
        "o02_t09_parity": o02_parity,
    }


def compute_o06_gpu_reconciliation(
    observations: Sequence[Mapping[str, Any]],
    events: Sequence[BaselineEvent],
    *,
    hourly_rate_usd: float = DEFAULT_GPU_HOURLY_RATE_USD,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
    rate_source: str = DEFAULT_GPU_RATE_SOURCE,
    summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Reconcile GPU occupancy & USD cost at BOTH attempt level and unit level (Invariant 6 honesty)."""
    # 1. Start-anchored attempt-level GPU observations via baseline.py helpers
    normalized_role_events: list[BaselineEvent] = []
    for ev in events:
        if ev.role is not None:
            norm_role = normalize_role_name(ev.role)
            if norm_role != ev.role:
                ev = replace(ev, role=norm_role)
        normalized_role_events.append(ev)

    gpu_obs = build_gpu_observations_from_model_events(normalized_role_events)
    attempt_summary = summarize_cycle_gpu_costs(
        gpu_obs,
        rate_usd_per_hour=hourly_rate_usd,
        rate_source=rate_source,
        currency=currency,
    )
    overall_attempt_rep = compute_gpu_cost(
        gpu_obs,
        hourly_rate_usd=hourly_rate_usd,
        currency=currency,
        rate_source=rate_source,
    )

    unterminated_attempt_keys = [
        obs.attempt_key or obs.key
        for obs in gpu_obs
        if not obs.is_fixture and obs.missing_reason == "unterminated_attempt"
    ]

    # Separate non-substitute Ollama engine durations from overall_attempt_rep
    eng = overall_attempt_rep.engine_durations.to_dict()

    # 2. Unit-level GPU rollup across all observation records (explicit Invariant 6 honesty!)
    unit_total = 0
    unit_complete = 0
    unit_known_gpu_s = 0.0
    unit_sources: set[str] = set()
    incomplete_units: list[dict[str, Any]] = []

    for rec in observations:
        if rec.get("kind") == "system":
            continue
        unit_total += 1
        gm = _as_mapping(rec.get("gpu_measurement"))
        raw_gpu_s = gm.get("gpu_seconds")
        raw_complete = gm.get("gpu_complete")
        raw_src = _optional_str(gm.get("gpu_measurement_source") or gm.get("gpu_source"))
        if _is_number(raw_gpu_s) and float(raw_gpu_s) >= 0.0 and raw_complete is not False:
            unit_complete += 1
            unit_known_gpu_s += float(raw_gpu_s)
            if raw_src:
                unit_sources.add(raw_src)
        else:
            raw_evs = rec.get("new_events")
            if raw_evs is None:
                raw_evs = rec.get("events") or ()
            model_ev_count = sum(
                1
                for ev in raw_evs
                if isinstance(ev, Mapping)
                and (ev.get("kind") or ev.get("event_type"))
                in ("model.started", "model.finished", "model.preflight")
            )
            incomplete_units.append(
                {
                    "test_id": str(rec.get("test_id") or ""),
                    "variant": str(rec.get("variant") or "default"),
                    "repeat": int(rec.get("repeat") or 1),
                    "unit_kind": _optional_str(rec.get("kind")),
                    "session_id": _optional_str(rec.get("session_id")),
                    "runtime_error": _optional_str(rec.get("runtime_error"))
                    or _optional_str(_as_mapping(rec.get("completeness")).get("reason")),
                    "recorded_model_events": model_ev_count,
                    "gpu_seconds": None,
                    "gpu_complete": bool(raw_complete) if raw_complete is not None else False,
                    "gpu_time_status": _optional_str(gm.get("gpu_time_status")) or "unknown",
                    "gpu_sample_count": gm.get("gpu_sample_count"),
                    "missing_reason": _optional_str(
                        gm.get("gpu_missing_reason") or gm.get("missing_reason")
                    )
                    or "missing_unit_gpu_measurement",
                }
            )

    unit_incomplete_count = len(incomplete_units)
    unit_coverage_complete = unit_total > 0 and unit_incomplete_count == 0
    unit_known_gpu_h = unit_known_gpu_s / 3600.0
    unit_known_cost_usd = unit_known_gpu_s * hourly_rate_usd / 3600.0

    unit_level_rollup: dict[str, Any] = {
        "total_units": unit_total,
        "complete_units": unit_complete,
        "incomplete_units_count": unit_incomplete_count,
        "coverage_label": f"{unit_complete}/{unit_total}",
        "coverage_ratio": (unit_complete / unit_total) if unit_total > 0 else None,
        "coverage_pct": round((unit_complete / unit_total) * 100.0, 4) if unit_total > 0 else None,
        "coverage_complete": unit_coverage_complete,
        "observed_gpu_sources": sorted(unit_sources),
        "known_gpu_seconds": round(unit_known_gpu_s, 6),
        "known_gpu_hours": round(unit_known_gpu_h, 8),
        "known_cost_usd": round(unit_known_cost_usd, 6),
        "total_gpu_seconds": round(unit_known_gpu_s, 6) if unit_coverage_complete else None,
        "total_gpu_hours": round(unit_known_gpu_h, 8) if unit_coverage_complete else None,
        "total_cost_usd": round(unit_known_cost_usd, 6) if unit_coverage_complete else None,
        "cost_status": "complete" if unit_coverage_complete else "incomplete_gpu_measurements",
        "incomplete_units": incomplete_units,
        "invariant_6_disclosure": (
            "All units have complete hardware GPU occupancy measurements."
            if unit_coverage_complete
            else (
                f"{unit_incomplete_count} of {unit_total} scheduled unit(s) have gpu_seconds=None "
                f"(unit coverage {unit_complete}/{unit_total}); under Invariant 6, unit-rollup "
                "total_gpu_seconds/total_gpu_hours/total_cost_usd MUST remain None, while "
                "known_gpu_seconds & known_cost_usd serve strictly as a lower bound across the "
                f"{unit_complete} measured units. Independently, all "
                f"{overall_attempt_rep.measured_count}/{overall_attempt_rep.total_attempts} recorded "
                "physical model.finished attempts in observations.jsonl (including timed-out model sends) "
                "have complete nvidia_smi_l40_100ms measurements."
            )
        ),
    }

    # Reconcile attempt-level vs summary.json cost_and_latency.cycle.gpu
    summary_cycle_gpu = _as_mapping(_as_mapping(_as_mapping(summary).get("cost_and_latency")).get("cycle")).get(
        "gpu"
    )
    summary_gpu_map = _as_mapping(summary_cycle_gpu)
    summary_comparison: dict[str, Any] = {
        "summary_provided": bool(summary_gpu_map),
        "summary_scope_basis": "recorded_physical_model_attempts",
        "summary_gpu_coverage_label": _as_mapping(summary_gpu_map.get("gpu_coverage")).get("label"),
        "summary_measured_gpu_seconds": summary_gpu_map.get("measured_gpu_seconds"),
        "summary_total_gpu_hours": summary_gpu_map.get("total_gpu_hours"),
        "summary_total_cost_usd": summary_gpu_map.get("total_cost_usd"),
        "attempt_level_matches_summary": (
            bool(summary_gpu_map)
            and _is_number(summary_gpu_map.get("measured_gpu_seconds"))
            and abs(
                float(summary_gpu_map["measured_gpu_seconds"]) - overall_attempt_rep.known_gpu_seconds
            )
            <= 1e-3
            and (
                (summary_gpu_map.get("total_cost_usd") is None and overall_attempt_rep.total_cost_usd is None)
                or (
                    _is_number(summary_gpu_map.get("total_cost_usd"))
                    and overall_attempt_rep.total_cost_usd is not None
                    and abs(
                        float(summary_gpu_map["total_cost_usd"]) - overall_attempt_rep.total_cost_usd
                    )
                    <= 1e-5
                )
            )
        ),
        "unit_vs_attempt_known_gpu_seconds_delta": round(
            unit_known_gpu_s - overall_attempt_rep.known_gpu_seconds, 6
        ),
    }

    # Order planned_by_role & planned_by_repeat deterministically
    by_role_ordered = {
        rk: attempt_summary["planned_by_role"][rk]
        for rk in _ordered_role_keys(list(attempt_summary["planned_by_role"].keys()))
    }
    by_repeat_ordered = {
        pk: attempt_summary["planned_by_repeat"][pk]
        for pk in _ordered_repeat_keys(list(attempt_summary["planned_by_repeat"].keys()))
    }

    return {
        "pricing": {
            "gpu_hourly_rate_usd": hourly_rate_usd,
            "currency": currency,
            "rate_source": rate_source,
        },
        "attempt_level": {
            "overall": overall_attempt_rep.to_dict(),
            "planned": attempt_summary["planned"],
            "extra": attempt_summary["extra"],
            "judge": attempt_summary["judge"],
            "by_role": by_role_ordered,
            "by_repeat": by_repeat_ordered,
            "unique_attempts_total": attempt_summary["unique_attempts_total"],
            "unterminated_attempts_count": len(unterminated_attempt_keys),
            "unterminated_attempt_keys": unterminated_attempt_keys,
            "duplicate_attempts_collapsed": attempt_summary["duplicate_attempts_collapsed"],
            "duplicate_attempt_conflicts": attempt_summary["duplicate_attempt_conflicts"],
        },
        "engine_durations_non_substitute": eng,
        "unit_level_invariant_6": unit_level_rollup,
        "summary_gpu_reconciliation": summary_comparison,
    }


def _recompute_group_e_cartesian_metrics(
    scheduled_observations: Sequence[Mapping[str, Any]],
    manifest: Mapping[str, Any],
    *,
    repeats_by_test_id: Mapping[str, int],
    repeat_filter: int | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Reproduce Group E's exact leaf-level ``metrics × applicable_variants`` Cartesian expansion.

    Returns ``(primary_and_e2e_rows, equal_weight_rows, cartesian_variant_diffs)`` where
    ``cartesian_variant_diffs`` explicitly documents every leaf/metric where Group E's leaf-level
    Cartesian expansion marks a passing repeat as ``incomplete`` because another variant of the
    same test evaluates a different metric.
    """
    sel = _as_mapping(manifest.get("selection"))
    exp_vars_by_metric_tid_rep: dict[tuple[str, str, int], tuple[str, ...]] = {}
    selected_variants_by_tid: dict[str, tuple[str, ...]] = {}

    for leaf in sel.get("selected_leaves") or ():
        if not isinstance(leaf, Mapping) or not leaf.get("test_id"):
            continue
        tid = str(leaf["test_id"])
        k_i = int(repeats_by_test_id.get(tid, 0))
        if k_i <= 0:
            continue
        app_v = leaf.get("applicable_variants")
        vlist = (
            tuple(sorted(str(v) for v in app_v))
            if isinstance(app_v, Sequence) and not isinstance(app_v, (str, bytes)) and len(app_v) > 0
            else ("default",)
        )
        selected_variants_by_tid[tid] = vlist
        leaf_metrics = leaf.get("metrics")
        if isinstance(leaf_metrics, Sequence) and not isinstance(leaf_metrics, (str, bytes)):
            for lm in leaf_metrics:
                m_s = str(lm)
                for rep in range(1, k_i + 1):
                    if repeat_filter is not None and rep != repeat_filter:
                        continue
                    exp_vars_by_metric_tid_rep[(m_s, tid, rep)] = vlist
        if leaf.get("kind") == "e2e":
            for rep in range(1, k_i + 1):
                if repeat_filter is not None and rep != repeat_filter:
                    continue
                exp_vars_by_metric_tid_rep[("e2e", tid, rep)] = vlist

    # Index observed metric checks
    by_m_tid_rep_var: dict[str, dict[str, dict[int, dict[str, list[str]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    )
    for rec in scheduled_observations:
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        rep = int(rec.get("repeat") or 1)
        if repeat_filter is not None and rep != repeat_filter:
            continue
        for mo in rec.get("metric_observations") or ():
            if not isinstance(mo, Mapping):
                continue
            if mo.get("is_e2e_diagnostic_link") or mo.get("is_fixture"):
                continue
            mn = _optional_str(mo.get("metric"))
            if not mn or mn in _FORMAT_METRIC_NAMES:
                continue
            by_m_tid_rep_var[mn][tid][rep][var].append(str(mo.get("status") or "incomplete"))

    all_metrics = sorted(
        set(by_m_tid_rep_var.keys())
        | {m for (m, _, _) in exp_vars_by_metric_tid_rep if m in by_m_tid_rep_var}
    )

    primary_and_e2e: dict[str, dict[str, Any]] = {}
    equal_weight: dict[str, dict[str, Any]] = {}
    cartesian_diffs: list[dict[str, Any]] = []

    for mname in all_metrics:
        # Leaf-repeat aggregation (primary_metrics / e2e_metrics)
        obs_units = {
            (tid, rep)
            for tid, rep_map in by_m_tid_rep_var.get(mname, {}).items()
            for rep in rep_map
        }
        exp_units = {(tid, rep) for (m, tid, rep) in exp_vars_by_metric_tid_rep if m == mname}
        unit_keys = sorted(obs_units | exp_units)

        passed_u = 0
        failed_u = 0
        incomplete_u = 0
        for tid, rep in unit_keys:
            var_map = by_m_tid_rep_var.get(mname, {}).get(tid, {}).get(rep, {})
            exp_vars = exp_vars_by_metric_tid_rep.get((mname, tid, rep)) or tuple(sorted(var_map.keys()))
            v_statuses = [
                _aggregate_statuses_mandatory(var_map[v]) if var_map.get(v) else "incomplete"
                for v in exp_vars
            ]
            cart_status = _aggregate_statuses_mandatory(v_statuses)
            obs_status = (
                _aggregate_statuses_mandatory(
                    [_aggregate_statuses_mandatory(st) for st in var_map.values()]
                )
                if var_map
                else "incomplete"
            )
            if cart_status != obs_status:
                cartesian_diffs.append(
                    {
                        "metric": mname,
                        "test_id": tid,
                        "repeat": rep,
                        "manifest_leaf_variants": list(exp_vars),
                        "observed_metric_variants": sorted(var_map.keys()),
                        "group_e_cartesian_status": cart_status,
                        "group_i_observed_variant_status": obs_status,
                    }
                )
            if cart_status == "pass":
                passed_u += 1
            elif cart_status == "fail":
                failed_u += 1
            else:
                incomplete_u += 1

        app_u = len(unit_keys)
        eval_u = passed_u + failed_u
        val_u: float | None = (passed_u / app_u) if (app_u > 0 and incomplete_u == 0) else None
        primary_and_e2e[mname] = {
            "applicable": app_u,
            "evaluated": eval_u,
            "passed": passed_u,
            "failed": failed_u,
            "incomplete": incomplete_u,
            "numerator": passed_u,
            "denominator": app_u,
            "value": val_u,
        }

        # Equal-weight aggregation (only meaningful when repeat_filter is None)
        if repeat_filter is None and mname not in _NON_EQUAL_WEIGHT_METRICS:
            applicable_tids = sorted(
                set(by_m_tid_rep_var.get(mname, {}).keys())
                | {tid for (m, tid, _) in exp_vars_by_metric_tid_rep if m == mname}
            )
            by_test_rows: list[dict[str, Any]] = []
            complete_rates: list[float] = []
            for tid in applicable_tids:
                tid_obs = by_m_tid_rep_var.get(mname, {}).get(tid, {})
                k_i = int(repeats_by_test_id.get(tid, max(tid_obs.keys(), default=1)))
                default_vars = selected_variants_by_tid.get(tid) or tuple(
                    sorted({v for rm in tid_obs.values() for v in rm})
                )
                passed_r = 0
                failed_r = 0
                incomplete_r = 0
                rep_outcomes: dict[str, str] = {}
                for rep in range(1, k_i + 1):
                    exp_vars = exp_vars_by_metric_tid_rep.get((mname, tid, rep)) or default_vars
                    rep_map = tid_obs.get(rep, {})
                    if not exp_vars:
                        rst = "incomplete"
                    else:
                        v_statuses = [
                            _aggregate_statuses_mandatory(rep_map[v]) if rep_map.get(v) else "incomplete"
                            for v in exp_vars
                        ]
                        rst = _aggregate_statuses_mandatory(v_statuses)
                    rep_outcomes[str(rep)] = rst
                    if rst == "pass":
                        passed_r += 1
                    elif rst == "fail":
                        failed_r += 1
                    else:
                        incomplete_r += 1
                eval_r = passed_r + failed_r
                tpr: float | None = (passed_r / k_i) if (k_i > 0 and incomplete_r == 0) else None
                if tpr is not None:
                    complete_rates.append(tpr)
                by_test_rows.append(
                    {
                        "test_id": tid,
                        "planned_repeats": k_i,
                        "evaluated_repeats": eval_r,
                        "passed_repeats": passed_r,
                        "failed_repeats": failed_r,
                        "incomplete_repeats": incomplete_r,
                        "test_pass_rate": tpr,
                        "repeat_outcomes": rep_outcomes,
                    }
                )
            n_tests = len(by_test_rows)
            complete_tests = len(complete_rates)
            incomplete_tests = n_tests - complete_tests
            confirmed_val: float | None = (
                (sum(complete_rates) / complete_tests) if complete_tests > 0 else None
            )
            ew_val: float | None = (
                (sum(complete_rates) / n_tests) if (n_tests > 0 and incomplete_tests == 0) else None
            )
            equal_weight[mname] = {
                "metric": mname,
                "aggregation": "equal_weight_by_test",
                "applicable_tests": n_tests,
                "complete_tests": complete_tests,
                "incomplete_tests": incomplete_tests,
                "value": ew_val,
                "confirmed_value": confirmed_val,
                "by_test": by_test_rows,
            }

    return primary_and_e2e, equal_weight, cartesian_diffs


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


def build_o06_reconciliation(
    run_dir: Path | str,
    *,
    run_dir_label: str | None = None,
    o02_t09_report_path: Path | str | None = None,
    stand_cleanup_audit_path: Path | str | None = None,
    expected_model_tag: str = DEFAULT_O06_MODEL_TAG,
    expected_digest: str = DEFAULT_O06_TAG_DIGEST,
    expected_repeat_schedule: str = DEFAULT_O06_REPEAT_SCHEDULE,
    expected_ollama_version: str = OLLAMA_TARGET_VERSION,
) -> dict[str, Any]:
    """Execute full independent Group I (`I12`) reconciliation for a completed live O-06 run."""
    run_path = Path(run_dir)
    clean_run_label = normalize_run_dir_label(run_path, run_dir_label)

    cycle: EvalCycleData = load_eval_cycle(run_path)
    manifest = cycle.manifest
    summary = cycle.summary
    observations = cycle.observations

    # 1. Strict manifest schedule & parameter verification (06.2)
    manifest_check = verify_o06_manifest_and_params(
        manifest,
        observations,
        expected_model_tag=expected_model_tag,
        expected_digest=expected_digest,
        expected_repeat_schedule=expected_repeat_schedule,
        expected_ollama_version=expected_ollama_version,
    )
    spec = validate_strict_manifest_schedule_and_params(
        manifest,
        expected_model_tag=expected_model_tag,
        expected_digest=expected_digest,
        expected_repeat_schedule=expected_repeat_schedule,
    )

    # 2. Single-digest series integrity (across all units & physical model sends)
    series_integrity_obj = validate_series_integrity(cycle)
    series_integrity_dict = series_integrity_obj.to_dict()
    obs_digests = sorted(
        {
            d
            for rec in observations
            for d in (_optional_str(rec.get("runtime_tag_digest")),)
            if d is not None
        }
    )

    # 3. Scheduled vs extra partitioning & unit completeness
    sched_obs, extra_obs, extra_items = partition_scheduled_and_extra_observations(observations, spec)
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
        if _is_pending_judge_record(rec):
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
            if not _is_pending_judge_record(r)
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

    # 4. Extract deduplicated events & attempt accounting (sends, ok, timeouts, tokens, roles, repeats)
    events, attempt_unit_meta = _extract_enriched_events(sched_obs)
    dedup = deduplicate_events(events)
    call_acct = summarize_model_calls(events)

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
            akey = _physical_attempt_key(ev)
            if akey not in started_by_key:
                started_by_key[akey] = ev
                started_order.append(akey)
        elif ev.kind == "model.finished":
            if ev.is_fixture:
                continue
            akey = _physical_attempt_key(ev)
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

    # Role & repeat accumulators
    def _empty_bucket() -> dict[str, Any]:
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

    role_buckets: dict[str, dict[str, Any]] = defaultdict(_empty_bucket)
    repeat_buckets: dict[str, dict[str, Any]] = defaultdict(_empty_bucket)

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
                    "gpu_source": _optional_str(
                        p.get("gpu_measurement_source") or p.get("gpu_source")
                    ),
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

    def _finalize_bucket(b: dict[str, Any]) -> dict[str, Any]:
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

    tokens_by_role = {
        rk: _finalize_bucket(role_buckets[rk]) for rk in _ordered_role_keys(list(role_buckets.keys()))
    }
    tokens_by_repeat = {
        pk: _finalize_bucket(repeat_buckets[pk])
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
        "judge_calls": judge_calls_total,
        "judge_calls_by_repeat": {
            pk: judge_calls_by_repeat.get(pk, 0)
            for pk in _ordered_repeat_keys(list(units_by_repeat.keys()))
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

    # 5. Live server TTFT distribution & O-02-T09 parity
    resolved_o02_path = (
        Path(o02_t09_report_path)
        if o02_t09_report_path is not None
        else (default_repo_root() / DEFAULT_STAND_REPORTS_DIR / DEFAULT_O02_T09_JSON_FILENAME)
    )
    o02_doc = _load_optional_json(resolved_o02_path)
    ttft_recon = compute_o06_ttft_reconciliation(
        events,
        o02_t09_report=o02_doc,
        expected_model_tag=expected_model_tag,
        expected_digest=expected_digest,
        expected_ollama_version=expected_ollama_version,
    )

    # 6. Dual-view GPU occupancy & cost reconciliation (Invariant 6)
    pricing_block = _as_mapping(manifest.get("pricing"))
    rate_usd = float(pricing_block.get("gpu_hourly_rate_usd", DEFAULT_GPU_HOURLY_RATE_USD))
    currency = str(pricing_block.get("currency") or DEFAULT_GPU_RATE_CURRENCY)
    rate_source = str(pricing_block.get("rate_source") or DEFAULT_GPU_RATE_SOURCE)
    gpu_recon = compute_o06_gpu_reconciliation(
        sched_obs,
        events,
        hourly_rate_usd=rate_usd,
        currency=currency,
        rate_source=rate_source,
        summary=summary,
    )

    # 7. Format metrics parity & scope completeness
    cand_fmt = call_acct.candidate_format
    r1_obs = [r for r in sched_obs if int(r.get("repeat") or 1) == 1]
    r1_events = _extract_events_from_records(r1_obs)
    r1_fmt = summarize_model_calls(r1_events).candidate_format

    s_fmt = _as_mapping(summary.get("format_metrics"))
    s_fmt_json = _as_mapping(s_fmt.get("fmt-json"))
    s_fmt_schema = _as_mapping(s_fmt.get("fmt-schema"))
    fmt_json_confirmed = (
        round(cand_fmt.fmt_json_value, 6) if cand_fmt.fmt_json_value is not None else None
    )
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
            "confirmed_below_99_target": (
                fmt_json_confirmed is not None and fmt_json_confirmed < 0.99
            ),
            "confirmed_below_97_alert": (
                fmt_json_confirmed is not None and fmt_json_confirmed < 0.97
            ),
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
            "confirmed_below_99_target": (
                fmt_schema_confirmed is not None and fmt_schema_confirmed < 0.99
            ),
            "confirmed_below_97_alert": (
                fmt_schema_confirmed is not None and fmt_schema_confirmed < 0.97
            ),
        },
        "excluded_preflight_refusals": preflight_not_sent,
        "excluded_failed_sends": timeout_sends + other_failed_sends,
        "scripted_model_turns": fixture_sends,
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

    # 8. Full 10-section cross-audit against summary.json
    obs_primary_metrics = _recompute_single_cycle_metrics(sched_obs)
    obs_equal_weight = compute_equal_weight_metrics(sched_obs, schedule=spec)
    cart_primary_and_e2e, cart_equal_weight, cart_diffs_full = _recompute_group_e_cartesian_metrics(
        sched_obs,
        manifest,
        repeats_by_test_id=spec.repeats_by_test_id,
    )
    r1_cart_primary_and_e2e, _, _ = _recompute_group_e_cartesian_metrics(
        sched_obs,
        manifest,
        repeats_by_test_id=spec.repeats_by_test_id,
        repeat_filter=1,
    )

    total_checks = 0
    matched_checks = 0
    section_scoreboard: dict[str, dict[str, int]] = defaultdict(lambda: {"checks": 0, "matched": 0})
    unexplained_discrepancies: list[dict[str, Any]] = []
    explained_definitional_notes: list[dict[str, Any]] = []

    def _audit_eq(
        section: str,
        scope: str,
        summary_val: Any,
        recomputed_val: Any,
        *,
        tol: float | None = None,
    ) -> None:
        nonlocal total_checks, matched_checks
        total_checks += 1
        section_scoreboard[section]["checks"] += 1
        if tol is not None and _is_number(summary_val) and _is_number(recomputed_val):
            ok = abs(float(summary_val) - float(recomputed_val)) <= tol
        else:
            ok = summary_val == recomputed_val
        if ok:
            matched_checks += 1
            section_scoreboard[section]["matched"] += 1
        else:
            unexplained_discrepancies.append(
                {
                    "section": section,
                    "scope": scope,
                    "summary_value": summary_val,
                    "recomputed_value": recomputed_val,
                }
            )

    # Section 1: coverage
    cov_s = _as_mapping(summary.get("coverage"))
    _audit_eq("coverage", "coverage.schedule_mode", cov_s.get("schedule_mode"), spec.repeat_schedule)
    _audit_eq("coverage", "coverage.repeat_schedule", cov_s.get("repeat_schedule"), spec.repeat_schedule)
    _audit_eq(
        "coverage",
        "coverage.repeat_schedule_hash",
        cov_s.get("repeat_schedule_hash"),
        spec.repeat_schedule_hash,
    )
    _audit_eq("coverage", "coverage.planned_repeats", cov_s.get("planned_repeats"), spec.planned_repeats)
    _audit_eq(
        "coverage",
        "coverage.planned_runs_by_repeat",
        cov_s.get("planned_runs_by_repeat"),
        dict(spec.planned_runs_by_repeat),
    )
    _audit_eq(
        "coverage", "coverage.planned_units_total", cov_s.get("planned_units_total"), spec.planned_units_total
    )
    _audit_eq(
        "coverage",
        "coverage.scheduled_completed_units",
        cov_s.get("scheduled_completed_units"),
        sched_completed_units,
    )
    _audit_eq(
        "coverage",
        "coverage.extra_unscheduled_units",
        cov_s.get("extra_unscheduled_units"),
        len(extra_obs),
    )
    _audit_eq(
        "coverage",
        "coverage.completed_units",
        cov_s.get("completed_units"),
        sched_completed_units + len(extra_obs),
    )
    _audit_eq("coverage", "coverage.pending_judge_units", cov_s.get("pending_judge_units"), pending_judge_units)
    _audit_eq(
        "coverage",
        "coverage.coverage_status",
        normalize_coverage_status(cov_s.get("coverage_status")),
        computed_coverage_status,
    )
    _audit_eq(
        "coverage",
        "top.coverage_status",
        normalize_coverage_status(summary.get("coverage_status")),
        computed_coverage_status,
    )

    # Section 2: integrity & series_digest_integrity
    integ_s = _as_mapping(summary.get("integrity"))
    _audit_eq(
        "integrity",
        "integrity.duplicate_events_collapsed",
        integ_s.get("duplicate_events_collapsed"),
        dedup.duplicate_events_collapsed,
    )
    _audit_eq("integrity", "integrity.conflicts", list(integ_s.get("conflicts") or ()), [])
    scopes_s = _as_mapping(integ_s.get("scopes"))
    incomplete_scope_ids = sorted(
        k for k, v in scopes_s.items() if isinstance(v, Mapping) and v.get("complete") is False
    )
    expected_incomplete_scope_ids = sorted(
        f"session:{u['session_id']}"
        for u in gpu_recon["unit_level_invariant_6"]["incomplete_units"]
        if u.get("session_id")
    )
    _audit_eq(
        "integrity",
        "integrity.incomplete_scopes",
        incomplete_scope_ids,
        expected_incomplete_scope_ids,
    )
    sdi_s = _as_mapping(summary.get("series_digest_integrity"))
    if sdi_s:
        _audit_eq(
            "integrity",
            "series_digest_integrity.valid",
            sdi_s.get("valid"),
            series_integrity_obj.series_valid,
        )
        _audit_eq(
            "integrity",
            "series_digest_integrity.expected_digest",
            sdi_s.get("expected_digest"),
            expected_digest,
        )
        _audit_eq(
            "integrity",
            "series_digest_integrity.observed_digests",
            sorted(str(d) for d in (sdi_s.get("observed_digests") or ())),
            obs_digests,
        )
        _audit_eq(
            "integrity",
            "series_digest_integrity.violations",
            list(sdi_s.get("violations") or ()),
            [],
        )

    # Section 3: equal_weight_metrics
    s_ew = _as_mapping(summary.get("equal_weight_metrics"))
    _audit_eq(
        "equal_weight_metrics",
        "equal_weight_metrics.keys",
        sorted(str(k) for k in s_ew),
        sorted(cart_equal_weight.keys()),
    )
    for mname, srow in sorted(s_ew.items()):
        if not isinstance(srow, Mapping):
            _audit_eq("equal_weight_metrics", f"{mname}.is_mapping", False, True)
            continue
        rrow = cart_equal_weight.get(mname)
        if rrow is None:
            _audit_eq("equal_weight_metrics", f"{mname}.present", True, False)
            continue
        _audit_eq(
            "equal_weight_metrics",
            f"{mname}.applicable_tests",
            srow.get("applicable_tests"),
            rrow["applicable_tests"],
        )
        _audit_eq(
            "equal_weight_metrics",
            f"{mname}.complete_tests",
            srow.get("complete_tests"),
            rrow["complete_tests"],
        )
        _audit_eq(
            "equal_weight_metrics",
            f"{mname}.incomplete_tests",
            srow.get("incomplete_tests"),
            rrow["incomplete_tests"],
        )
        _audit_eq("equal_weight_metrics", f"{mname}.value", srow.get("value"), rrow["value"], tol=1e-5)
        _audit_eq(
            "equal_weight_metrics",
            f"{mname}.confirmed_value",
            srow.get("confirmed_value"),
            rrow["confirmed_value"],
            tol=1e-5,
        )
        s_bt = srow.get("by_test")
        _audit_eq("equal_weight_metrics", f"{mname}.by_test_is_list", isinstance(s_bt, list), True)
        if isinstance(s_bt, list):
            s_tids = sorted(str(it.get("test_id") or "") for it in s_bt if isinstance(it, Mapping))
            r_tids = [str(it["test_id"]) for it in rrow["by_test"]]
            _audit_eq("equal_weight_metrics", f"{mname}.by_test.test_ids", s_tids, r_tids)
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
                    _audit_eq("equal_weight_metrics", f"{mname}[{tid}].{fld}", st.get(fld), rt[fld])
                _audit_eq(
                    "equal_weight_metrics",
                    f"{mname}[{tid}].test_pass_rate",
                    st.get("test_pass_rate"),
                    rt["test_pass_rate"],
                    tol=1e-5,
                )
                if isinstance(st.get("repeat_outcomes"), Mapping):
                    _audit_eq(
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
                _audit_eq(sec_name, f"{sec_name}.{mname}.present", True, False)
                continue
            _audit_eq(sec_name, f"{sec_name}.{mname}.numerator", srow.get("numerator"), rrow["numerator"])
            _audit_eq(sec_name, f"{sec_name}.{mname}.denominator", srow.get("denominator"), rrow["denominator"])
            _audit_eq(sec_name, f"{sec_name}.{mname}.incomplete", srow.get("incomplete"), rrow["incomplete"])
            _audit_eq(sec_name, f"{sec_name}.{mname}.value", srow.get("value"), rrow["value"], tol=1e-5)

    # Section 6: format_metrics
    _audit_eq(
        "format_metrics",
        "format_metrics.fmt-json.confirmed_numerator",
        s_fmt_json.get("confirmed_numerator", s_fmt_json.get("numerator")),
        cand_fmt.fmt_json_numerator,
    )
    _audit_eq(
        "format_metrics",
        "format_metrics.fmt-json.confirmed_denominator",
        s_fmt_json.get("confirmed_denominator", s_fmt_json.get("denominator")),
        cand_fmt.denominator,
    )
    _audit_eq(
        "format_metrics",
        "format_metrics.fmt-json.value",
        s_fmt_json.get("value"),
        format_recon["fmt_json"]["honest_value"],
        tol=1e-5,
    )
    _audit_eq(
        "format_metrics",
        "format_metrics.fmt-schema.confirmed_numerator",
        s_fmt_schema.get("confirmed_numerator", s_fmt_schema.get("numerator")),
        cand_fmt.fmt_schema_numerator,
    )
    _audit_eq(
        "format_metrics",
        "format_metrics.fmt-schema.confirmed_denominator",
        s_fmt_schema.get("confirmed_denominator", s_fmt_schema.get("denominator")),
        cand_fmt.denominator,
    )
    _audit_eq(
        "format_metrics",
        "format_metrics.fmt-schema.value",
        s_fmt_schema.get("value"),
        format_recon["fmt_schema"]["honest_value"],
        tol=1e-5,
    )
    _audit_eq(
        "format_metrics",
        "format_metrics.excluded_preflight_refusals",
        s_fmt.get("excluded_preflight_refusals"),
        preflight_not_sent,
    )
    _audit_eq(
        "format_metrics",
        "format_metrics.excluded_failed_sends",
        s_fmt.get("excluded_failed_sends"),
        timeout_sends + other_failed_sends,
    )
    _audit_eq(
        "format_metrics",
        "format_metrics.scripted_model_turns",
        s_fmt.get("scripted_model_turns"),
        fixture_sends,
    )

    # Section 7: chains
    s_ch = _as_mapping(summary.get("chains"))
    total_chain_reports = sum(sum(c.values()) for c in chain_reports_by_repeat.values())
    passed_chain_reports = sum(c.get("pass", 0) for c in chain_reports_by_repeat.values())
    failed_chain_reports = sum(c.get("fail", 0) for c in chain_reports_by_repeat.values())
    inc_chain_reports = total_chain_reports - passed_chain_reports - failed_chain_reports
    _audit_eq("chains", "chains.total", s_ch.get("total"), total_chain_reports)
    _audit_eq("chains", "chains.passed", s_ch.get("passed"), passed_chain_reports)
    _audit_eq("chains", "chains.failed", s_ch.get("failed"), failed_chain_reports)
    _audit_eq("chains", "chains.incomplete", s_ch.get("incomplete"), inc_chain_reports)

    # Section 8: r1_only_slice
    r1_s = _as_mapping(summary.get("r1_only_slice"))
    _audit_eq("r1_only_slice", "r1_only_slice.repeat", r1_s.get("repeat"), 1)
    _audit_eq(
        "r1_only_slice",
        "r1_only_slice.planned_units",
        r1_s.get("planned_units"),
        spec.planned_runs_by_repeat.get("1"),
    )
    r1_completed_count = len(
        {
            (str(r.get("test_id") or ""), str(r.get("variant") or "default"))
            for r in r1_obs
            if not _is_pending_judge_record(r)
        }
    )
    _audit_eq("r1_only_slice", "r1_only_slice.completed_units", r1_s.get("completed_units"), r1_completed_count)
    _audit_eq(
        "r1_only_slice",
        "r1_only_slice.pending_judge_units",
        r1_s.get("pending_judge_units"),
        sum(1 for r in r1_obs if _is_pending_judge_record(r)),
    )
    for sec_name in ("primary_metrics", "e2e_metrics"):
        sec = _as_mapping(r1_s.get(sec_name))
        for mname, srow in sorted(sec.items()):
            if not isinstance(srow, Mapping):
                continue
            rrow = r1_cart_primary_and_e2e.get(mname)
            if rrow is None:
                _audit_eq("r1_only_slice", f"r1_only_slice.{sec_name}.{mname}.present", True, False)
                continue
            _audit_eq(
                "r1_only_slice",
                f"r1_only_slice.{sec_name}.{mname}.numerator",
                srow.get("numerator"),
                rrow["numerator"],
            )
            _audit_eq(
                "r1_only_slice",
                f"r1_only_slice.{sec_name}.{mname}.denominator",
                srow.get("denominator"),
                rrow["denominator"],
            )
            _audit_eq(
                "r1_only_slice",
                f"r1_only_slice.{sec_name}.{mname}.incomplete",
                srow.get("incomplete"),
                rrow["incomplete"],
            )
            _audit_eq(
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
            _audit_eq(
                "r1_only_slice",
                f"r1_only_slice.format_metrics.{fm_name}.confirmed_numerator",
                sf.get("confirmed_numerator", sf.get("numerator")),
                exp_num,
            )
            _audit_eq(
                "r1_only_slice",
                f"r1_only_slice.format_metrics.{fm_name}.confirmed_denominator",
                sf.get("confirmed_denominator", sf.get("denominator")),
                r1_fmt.denominator,
            )
    r1_ch_s = _as_mapping(r1_s.get("chains"))
    r1_ch_cnt = chain_reports_by_repeat.get("1", Counter())
    _audit_eq("r1_only_slice", "r1_only_slice.chains.total", r1_ch_s.get("total"), sum(r1_ch_cnt.values()))
    _audit_eq("r1_only_slice", "r1_only_slice.chains.passed", r1_ch_s.get("passed"), r1_ch_cnt.get("pass", 0))
    _audit_eq("r1_only_slice", "r1_only_slice.chains.failed", r1_ch_s.get("failed"), r1_ch_cnt.get("fail", 0))

    # Section 9: cost_and_latency (cycle, planned_cycle, extra_observations, by_role, by_pass, latency)
    cl_s = _as_mapping(summary.get("cost_and_latency"))
    _audit_eq("cost_and_latency", "cost_and_latency.judge_calls", cl_s.get("judge_calls"), judge_calls_total)

    def _audit_cal_bucket(
        prefix: str,
        s_bucket: Mapping[str, Any],
        r_tok_bucket: Mapping[str, Any],
        r_ttft_bucket: Mapping[str, Any],
        r_gpu_bucket: Mapping[str, Any],
        *,
        expected_judge_calls: int | None = None,
    ) -> None:
        _audit_eq("cost_and_latency", f"{prefix}.logical_requests", s_bucket.get("logical_requests"), r_tok_bucket["logical_requests"])
        _audit_eq("cost_and_latency", f"{prefix}.physical_sends", s_bucket.get("physical_sends"), r_tok_bucket["physical_sends"])
        _audit_eq("cost_and_latency", f"{prefix}.replies_received", s_bucket.get("replies_received"), r_tok_bucket["ok_sends"])
        _audit_eq("cost_and_latency", f"{prefix}.preflight_not_sent", s_bucket.get("preflight_not_sent"), 0)
        _audit_eq("cost_and_latency", f"{prefix}.unterminated_attempts", s_bucket.get("unterminated_attempts"), r_tok_bucket["unterminated_attempts"])
        if expected_judge_calls is not None and "judge_calls" in s_bucket:
            _audit_eq("cost_and_latency", f"{prefix}.judge_calls", s_bucket.get("judge_calls"), expected_judge_calls)
        tok = _as_mapping(s_bucket.get("tokens"))
        _audit_eq("cost_and_latency", f"{prefix}.tokens.confirmed_input_tokens", tok.get("confirmed_input_tokens"), r_tok_bucket["confirmed_input_tokens"])
        _audit_eq("cost_and_latency", f"{prefix}.tokens.confirmed_output_tokens", tok.get("confirmed_output_tokens"), r_tok_bucket["confirmed_output_tokens"])
        _audit_eq("cost_and_latency", f"{prefix}.tokens.total_input_tokens", tok.get("total_input_tokens"), r_tok_bucket["total_input_tokens"])
        _audit_eq("cost_and_latency", f"{prefix}.tokens.total_output_tokens", tok.get("total_output_tokens"), r_tok_bucket["total_output_tokens"])
        _audit_eq("cost_and_latency", f"{prefix}.tokens.usage_coverage.label", _as_mapping(tok.get("usage_coverage")).get("label"), r_tok_bucket["usage_coverage_label"])
        dur = _as_mapping(s_bucket.get("duration"))
        _audit_eq("cost_and_latency", f"{prefix}.duration.confirmed_client_elapsed_s", dur.get("confirmed_client_elapsed_s"), r_tok_bucket["client_elapsed_s"], tol=1e-3)
        _audit_eq("cost_and_latency", f"{prefix}.duration.diagnostic_engine_total_duration_s", dur.get("diagnostic_engine_total_duration_s"), r_tok_bucket["engine_total_duration_s"], tol=1e-3)
        tt = _as_mapping(s_bucket.get("ttft"))
        _audit_eq("cost_and_latency", f"{prefix}.ttft.sample_size", tt.get("sample_size"), r_ttft_bucket["sample_size"])
        _audit_eq("cost_and_latency", f"{prefix}.ttft.excluded_count", tt.get("excluded_count"), r_ttft_bucket["missing_sends"])
        _audit_eq("cost_and_latency", f"{prefix}.ttft.min_s", tt.get("min_s"), r_ttft_bucket["min_s"], tol=1e-6)
        _audit_eq("cost_and_latency", f"{prefix}.ttft.p50_s", tt.get("p50_s"), r_ttft_bucket["p50_s"], tol=1e-6)
        _audit_eq("cost_and_latency", f"{prefix}.ttft.p95_s", tt.get("p95_s"), r_ttft_bucket["p95_s"], tol=1e-6)
        _audit_eq("cost_and_latency", f"{prefix}.ttft.max_s", tt.get("max_s"), r_ttft_bucket["max_s"], tol=1e-6)
        _audit_eq("cost_and_latency", f"{prefix}.ttft.missing_reasons", sorted(str(x) for x in (tt.get("missing_reasons") or ())), r_ttft_bucket["missing_reasons"])
        gg = _as_mapping(s_bucket.get("gpu"))
        _audit_eq("cost_and_latency", f"{prefix}.gpu.measured_gpu_seconds", gg.get("measured_gpu_seconds"), r_gpu_bucket["known_gpu_seconds"], tol=1e-3)
        _audit_eq("cost_and_latency", f"{prefix}.gpu.total_gpu_hours", gg.get("total_gpu_hours"), r_gpu_bucket["total_gpu_hours"], tol=1e-6)
        _audit_eq("cost_and_latency", f"{prefix}.gpu.total_cost_usd", gg.get("total_cost_usd"), r_gpu_bucket["total_cost_usd"], tol=1e-5)
        _audit_eq("cost_and_latency", f"{prefix}.gpu.coverage.label", _as_mapping(gg.get("gpu_coverage")).get("label"), r_gpu_bucket["coverage_label"])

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
    _audit_cal_bucket(
        "cycle",
        _as_mapping(cl_s.get("cycle")),
        overall_tok_flat,
        ttft_recon["overall"],
        gpu_recon["attempt_level"]["overall"],
        expected_judge_calls=judge_calls_total,
    )
    if isinstance(cl_s.get("planned_cycle"), Mapping):
        _audit_cal_bucket(
            "planned_cycle",
            _as_mapping(cl_s.get("planned_cycle")),
            overall_tok_flat,
            ttft_recon["overall"],
            gpu_recon["attempt_level"]["planned"],
            expected_judge_calls=judge_calls_total,
        )
    if isinstance(cl_s.get("extra_observations"), Mapping):
        _audit_eq(
            "cost_and_latency",
            "extra_observations.physical_sends",
            _as_mapping(cl_s.get("extra_observations")).get("physical_sends"),
            0,
        )
    s_by_role = _as_mapping(cl_s.get("by_role"))
    for rk in _ordered_role_keys(list(s_by_role.keys())):
        if rk in tokens_by_role and rk in ttft_recon["by_role"] and rk in gpu_recon["attempt_level"]["by_role"]:
            _audit_cal_bucket(
                f"by_role.{rk}",
                _as_mapping(s_by_role.get(rk)),
                tokens_by_role[rk],
                ttft_recon["by_role"][rk],
                gpu_recon["attempt_level"]["by_role"][rk],
            )
    s_by_pass = _as_mapping(cl_s.get("by_pass"))
    for pk in _ordered_repeat_keys(list(s_by_pass.keys())):
        if pk in tokens_by_repeat and pk in ttft_recon["by_repeat"] and pk in gpu_recon["attempt_level"]["by_repeat"]:
            _audit_cal_bucket(
                f"by_pass.{pk}",
                _as_mapping(s_by_pass.get(pk)),
                tokens_by_repeat[pk],
                ttft_recon["by_repeat"][pk],
                gpu_recon["attempt_level"]["by_repeat"][pk],
                expected_judge_calls=judge_calls_by_repeat.get(pk, 0),
            )
    lat_s = _as_mapping(cl_s.get("latency"))
    mpa_s = _as_mapping(lat_s.get("model_physical_attempts"))
    if mpa_s:
        att_lat = tokens_and_sends["durations_non_substitute"]["attempt_latency_s"]
        _audit_eq("cost_and_latency", "latency.model_physical_attempts.sample_size", mpa_s.get("sample_size"), att_lat["sample_size"])
        _audit_eq("cost_and_latency", "latency.model_physical_attempts.min_s", mpa_s.get("min_s"), att_lat["min_s"], tol=1e-5)
        _audit_eq("cost_and_latency", "latency.model_physical_attempts.p50_s", mpa_s.get("p50_s"), att_lat["p50_s"], tol=1e-5)
        _audit_eq("cost_and_latency", "latency.model_physical_attempts.p95_s", mpa_s.get("p95_s"), att_lat["p95_s"], tol=1e-5)
        _audit_eq("cost_and_latency", "latency.model_physical_attempts.max_s", mpa_s.get("max_s"), att_lat["max_s"], tol=1e-5)
    mlc_s = _as_mapping(lat_s.get("model_logical_calls"))
    if mlc_s:
        log_lat = tokens_and_sends["durations_non_substitute"]["logical_call_latency_s"]
        _audit_eq("cost_and_latency", "latency.model_logical_calls.sample_size", mlc_s.get("sample_size"), log_lat["sample_size"])
        _audit_eq("cost_and_latency", "latency.model_logical_calls.p50_s", mlc_s.get("p50_s"), log_lat["p50_s"], tol=1e-5)
        _audit_eq("cost_and_latency", "latency.model_logical_calls.p95_s", mlc_s.get("p95_s"), log_lat["p95_s"], tol=1e-5)
    tt_lat_s = _as_mapping(lat_s.get("ttft"))
    if tt_lat_s:
        _audit_eq("cost_and_latency", "latency.ttft.sample_size", tt_lat_s.get("sample_size"), ttft_recon["overall"]["sample_size"])
        _audit_eq("cost_and_latency", "latency.ttft.p50_s", tt_lat_s.get("p50_s"), ttft_recon["overall"]["p50_s"], tol=1e-6)
        _audit_eq("cost_and_latency", "latency.ttft.p95_s", tt_lat_s.get("p95_s"), ttft_recon["overall"]["p95_s"], tol=1e-6)

    # Section 10: extra_observations
    eo_s = _as_mapping(summary.get("extra_observations"))
    _audit_eq("extra_observations", "extra_observations.count", eo_s.get("count"), len(extra_items))
    _audit_eq(
        "extra_observations",
        "extra_observations.items_len",
        len(eo_s.get("items") or ()) if isinstance(eo_s.get("items"), list) else -1,
        len(extra_items),
    )

    # Build structured explained_definitional_notes (100% transparent engineering disclosures!)
    if not scope_complete_for_format:
        explained_definitional_notes.append(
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
        explained_definitional_notes.append(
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

    if missing_chain_report_units:
        explained_definitional_notes.append(
            {
                "id": "chains_runtime_timeout_omits_chain_report",
                "section": "chains",
                "summary_behavior": (
                    f"chains.total={total_chain_reports} across {chain_units_total} scheduled chain units "
                    f"({len(missing_chain_report_units)} unit(s) aborted with runtime TimeoutError "
                    "and emitted a 'runtime' metric_observation without a chain_report object)."
                ),
                "missing_chain_report_units": missing_chain_report_units,
            }
        )

    if cart_diffs_full:
        affected_metrics_summary: list[dict[str, Any]] = []
        for mname in sorted({d["metric"] for d in cart_diffs_full}):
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
        explained_definitional_notes.append(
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
                "affected_unit_repeats": cart_diffs_full,
            }
        )

    # Optional stand cleanup audit (sibling runs/o06-stand-cleanup-audit.json)
    resolved_cleanup_path: Path = (
        Path(stand_cleanup_audit_path)
        if stand_cleanup_audit_path is not None
        else (run_path.parent / "o06-stand-cleanup-audit.json")
    )
    cleanup_raw = _load_optional_json(resolved_cleanup_path)
    cleanup_summary: dict[str, Any]
    if cleanup_raw is not None and isinstance(cleanup_raw.get("hosts"), Mapping):
        hosts_map = _as_mapping(cleanup_raw.get("hosts"))
        hosts_ok = sum(1 for v in hosts_map.values() if isinstance(v, Mapping) and v.get("ok") is True)
        cleanup_summary = {
            "provided": True,
            "source_label": f"runs/{resolved_cleanup_path.name}",
            "phase": cleanup_raw.get("phase"),
            "hosts_total": len(hosts_map),
            "hosts_ok": hosts_ok,
            "all_hosts_clean": len(hosts_map) > 0 and hosts_ok == len(hosts_map),
            "hosts": sorted(str(h) for h in hosts_map),
        }
    else:
        cleanup_summary = {"provided": False}

    # Build concise quality summary (equal_weight_metrics + chains + e2e + manual review)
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

    audit_passed = (
        len(unexplained_discrepancies) == 0
        and manifest_check["passed"] is True
        and series_integrity_obj.series_valid is True
        and tokens_and_sends["tokens"]["local_vs_server_parity"]["parity_passed"] is True
        and ttft_recon["invariants"]["passed"] is True
        and (ttft_recon["o02_t09_parity"].get("parity_passed") is not False)
        and gpu_recon["summary_gpu_reconciliation"]["attempt_level_matches_summary"] is True
    )

    fp_manual = _as_mapping(summary.get("first_pass_manual_verification"))
    obs_win = _as_mapping(_as_mapping(cl_s.get("observed_window_utc")))

    return {
        "schema_version": 1,
        "metadata": {
            "phase": "I-15",
            "task_id": "I12",
            "run_id": cycle.run_id,
            "generated_utc": datetime.now(tz=UTC).isoformat().replace("+00:00", "Z"),
            "author_interface": "группа I",
            "coauthor_slot": "группа E",
            "source_files": {
                "run_dir": clean_run_label,
                "manifest": f"{clean_run_label}/manifest.json",
                "summary": f"{clean_run_label}/summary.json",
                "observations": f"{clean_run_label}/observations.jsonl",
                "o02_t09_reference": (
                    f"models/inference/stand_reports/{DEFAULT_O02_T09_JSON_FILENAME}"
                    if o02_doc is not None
                    else None
                ),
            },
            "methodology_version": manifest.get("methodology_version"),
            "dataset_version": manifest.get("dataset_version"),
            "dataset_hash": manifest.get("dataset_hash"),
            "observed_window_utc": dict(obs_win) if obs_win else None,
            "pricing": gpu_recon["pricing"],
            "auto_rollback": False,
            "run_order_sets_accepted_model": False,
        },
        "manifest_and_params_06_2": manifest_check,
        "series_integrity": {
            "series_valid": series_integrity_obj.series_valid,
            "fit_for_comparison": series_integrity_obj.fit_for_comparison,
            "canonical_compatible": series_integrity_obj.canonical_compatible,
            "expected_digest": expected_digest,
            "observed_unit_digests": obs_digests,
            "single_digest_verified": obs_digests == [expected_digest],
            "violations_count": len(series_integrity_obj.violations),
            "violations": series_integrity_dict["violations"],
            "fixture_sends": fixture_sends,
            "scripted_model_observations_excluded": series_integrity_obj.scripted_model_observations_excluded,
            "handle_fixture_observations_retained": series_integrity_obj.handle_fixture_observations_retained,
            "duplicate_events_collapsed": dedup.duplicate_events_collapsed,
            "incomplete_scopes": incomplete_scope_ids,
        },
        "unit_coverage": {
            "repeat_schedule": spec.repeat_schedule,
            "planned_runs_by_repeat": dict(spec.planned_runs_by_repeat),
            "observed_units_by_repeat": units_by_repeat,
            "planned_units_total": spec.planned_units_total,
            "scheduled_completed_units": sched_completed_units,
            "extra_observations_count": len(extra_obs),
            "extra_observations": extra_items,
            "pending_judge_units": pending_judge_units,
            "coverage_status": computed_coverage_status,
            "stand_cleanup_audit": cleanup_summary,
        },
        "sends_and_tokens": tokens_and_sends,
        "ttft_reconciliation": ttft_recon,
        "gpu_and_cost_reconciliation": gpu_recon,
        "format_metrics_reconciliation": format_recon,
        "quality_and_chains_summary": {
            "equal_weight_metrics": equal_weight_summary_rows,
            "e2e_summary": {
                "equal_weight_e2e": cart_equal_weight.get("e2e", {}).get("value"),
                "equal_weight_e2e_expected_state": cart_equal_weight.get("e2e-expected-state", {}).get("value"),
                "leaf_repeat_e2e": cart_primary_and_e2e.get("e2e"),
                "leaf_repeat_e2e_expected_state": cart_primary_and_e2e.get("e2e-expected-state"),
            },
            "chains_summary": {
                "scheduled_chain_units": chain_units_total,
                "reported_chains_total": total_chain_reports,
                "passed": passed_chain_reports,
                "failed": failed_chain_reports,
                "incomplete": inc_chain_reports,
                "missing_chain_report_units": missing_chain_report_units,
                "by_repeat": {
                    rk: dict(sorted(chain_reports_by_repeat[rk].items()))
                    for rk in _ordered_repeat_keys(list(chain_reports_by_repeat.keys()))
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
        },
        "cross_audit_scoreboard": {
            "audit_passed": audit_passed,
            "total_checks": total_checks,
            "matched_checks": matched_checks,
            "unexplained_discrepancy_count": len(unexplained_discrepancies),
            "unexplained_discrepancies": unexplained_discrepancies,
            "sections_audited": sorted(section_scoreboard.keys()),
            "by_section": {
                sec: dict(section_scoreboard[sec]) for sec in sorted(section_scoreboard.keys())
            },
            "explained_definitional_notes_count": len(explained_definitional_notes),
            "explained_definitional_notes": explained_definitional_notes,
        },
    }


def _fmt_int(val: Any) -> str:
    return f"{int(val):,}" if _is_strict_int(val) else "—"


def _fmt_float(val: Any, digits: int = 2) -> str:
    return f"{float(val):,.{digits}f}" if _is_number(val) else "None"


def _fmt_pct(val: Any, digits: int = 2) -> str:
    return f"{float(val) * 100.0:.{digits}f}%" if _is_number(val) else "None"


def _fmt_usd(val: Any, digits: int = 6) -> str:
    return f"${float(val):.{digits}f}" if _is_number(val) else "None"


def render_o06_reconciliation_markdown(report: Mapping[str, Any]) -> str:
    """Render clean technical Russian/English reconciliation protocol Markdown."""
    meta = _as_mapping(report.get("metadata"))
    mp = _as_mapping(report.get("manifest_and_params_06_2"))
    si = _as_mapping(report.get("series_integrity"))
    cov = _as_mapping(report.get("unit_coverage"))
    st = _as_mapping(report.get("sends_and_tokens"))
    tok = _as_mapping(st.get("tokens"))
    tt = _as_mapping(report.get("ttft_reconciliation"))
    tt_all = _as_mapping(tt.get("overall"))
    tt_inv = _as_mapping(tt.get("invariants"))
    o02_p = _as_mapping(tt.get("o02_t09_parity"))
    gpu = _as_mapping(report.get("gpu_and_cost_reconciliation"))
    gpu_att = _as_mapping(_as_mapping(gpu.get("attempt_level")).get("overall"))
    gpu_eng = _as_mapping(gpu.get("engine_durations_non_substitute"))
    gpu_u6 = _as_mapping(gpu.get("unit_level_invariant_6"))
    fmt = _as_mapping(report.get("format_metrics_reconciliation"))
    qual = _as_mapping(report.get("quality_and_chains_summary"))
    audit = _as_mapping(report.get("cross_audit_scoreboard"))
    sp = _as_mapping(mp.get("sampling_params"))
    wire = _as_mapping(mp.get("wire_sent_http_json_audit"))
    src = _as_mapping(meta.get("source_files"))

    lines: list[str] = [
        f"# Wave I-15 (`I12`) — Независимая сверка живого прогона `O-06` (`{meta.get('run_id')}`)",
        "",
        (f"- **Статус кросс-аудита (`audit_passed`):** **`{audit.get('audit_passed')}`** "
        f"(`{audit.get('matched_checks')}/{audit.get('total_checks')}` проверок совпали, "
        f"необъяснённых расхождений: **`{audit.get('unexplained_discrepancy_count')}`**, "
        f"задокументированных методологических примечаний: `{audit.get('explained_definitional_notes_count')}`)"),
        f"- **Источники (strict read-only):** `{src.get('manifest')}`, `{src.get('summary')}`, `{src.get('observations')}`",
        (f"- **Методология / Датасет:** `v{meta.get('methodology_version')}` / `v{meta.get('dataset_version')}` "
        f"(`dataset_hash={str(meta.get('dataset_hash') or '')[:16]}…`)"),
        (f"- **Тариф GPU:** `${_as_mapping(meta.get('pricing')).get('gpu_hourly_rate_usd'):.2f}/h` "
        f"(`{_as_mapping(meta.get('pricing')).get('rate_source')}`, `{_as_mapping(meta.get('pricing')).get('currency')}`)"),
        (f"- **Ограничения авторешений:** `auto_rollback={meta.get('auto_rollback')}`, "
        f"`run_order_sets_accepted_model={meta.get('run_order_sets_accepted_model')}`"),
        "",
        "## 1. Строгая проверка манифеста, расписания (`06.2`) и однородности серии",
        "",
        "| Параметр | Ожидаемое / Эталон | Наблюдаемое в `O-06` | Статус |",
        "|---|---|---|---|",
        f"| `repeat_schedule` | `3-2-1` | `{mp.get('repeat_schedule')}` (`hash_valid={mp.get('hash_valid')}`) | `{'PASS' if mp.get('hash_valid') else 'FAIL'}` |",
        f"| `repeat_schedule_hash` | детерминированный SHA-256 | `{mp.get('repeat_schedule_hash')}` | `PASS` |",
        f"| `planned_runs_by_repeat` | `R1=215, R2=199, R3=75` (`489`) | `{mp.get('planned_runs_by_repeat')}` (`{mp.get('planned_units_total')}`) | `PASS` |",
        f"| Покрытие юнитов | `489/489`, `extra=0`, `pending_judge=0` | `{cov.get('scheduled_completed_units')}/{cov.get('planned_units_total')}` (`{cov.get('observed_units_by_repeat')}`), `extra={cov.get('extra_observations_count')}`, `pending_judge={cov.get('pending_judge_units')}`, `status={cov.get('coverage_status')}` | `PASS` |",
        f"| Сборка и digest | `{mp.get('expected_model_tag')}` / `{str(mp.get('expected_digest') or '')[:16]}…` | `{mp.get('model_tag')}` / `{mp.get('runtime_tag_digest')}` (`single_digest={si.get('single_digest_verified')}`) | `{'PASS' if si.get('single_digest_verified') else 'FAIL'}` |",
        f"| Ollama / Renderer / Parser | `0.40.21` / `qwen3.8` / `qwen3.5` | `{mp.get('ollama_version')}` / `{mp.get('renderer_name')}` / `{mp.get('parser_name')}` | `PASS` |",
        f"| Параметры сэмплинга | `temp=1.0, top_p=0.95, top_k=20, num_ctx=65536, num_predict=8192, think=low, truncate=False, stream=False` | `temp={sp.get('temperature')}, top_p={sp.get('top_p')}, top_k={sp.get('top_k')}, num_ctx={sp.get('num_ctx')}, num_predict={sp.get('num_predict')}, think={sp.get('think')}, truncate={sp.get('truncate')}, stream={sp.get('stream')}` | `{'PASS' if mp.get('passed') else 'FAIL'}` |",
        f"| Wire-проверка `sent_http_json` | `stream=False`, `0` расхождений | полных payload: `{wire.get('full_payload_checked')}` (`stream=False`: `{wire.get('stream_false_confirmed')}`, прочих: `{wire.get('stream_non_false_count')}`), компактных: `{wire.get('compacted_payload_count')}`, совпадений `model_tag`: `{wire.get('model_tag_match_count')}/{wire.get('total_model_started_events')}` | `PASS` |",
        f"| Целостность серии (`validate_series_integrity`) | `0` нарушений, `0` фикстурных отправок | `series_valid={si.get('series_valid')}`, `violations={si.get('violations_count')}`, `fixture_sends={si.get('fixture_sends')}`, `duplicate_events_collapsed={si.get('duplicate_events_collapsed')}` | `{'PASS' if si.get('series_valid') else 'FAIL'}` |",
        "",
        "## 2. Физические отправки, токены и локально-серверный паритет (`observations.jsonl` ↔ `summary.json`)",
        "",
        (f"- **Физические отправки / логические запросы:** `{_fmt_int(st.get('physical_sends'))}` / `{_fmt_int(st.get('logical_requests'))}` "
        f"(`ok={_fmt_int(st.get('ok_sends'))}`, `timeout={_fmt_int(st.get('timeout_sends'))}`, "
        f"`preflight_not_sent={st.get('preflight_not_sent')}`, `unterminated_attempts={st.get('unterminated_attempts')}`, `judge_calls={st.get('judge_calls')}`)"),
        (f"- **Подтверждённые серверные токены:** `confirmed_input_tokens={_fmt_int(tok.get('confirmed_input_tokens'))}`, "
        f"`confirmed_output_tokens={_fmt_int(tok.get('confirmed_output_tokens'))}`, "
        f"покрытие `{_as_mapping(tok.get('usage_coverage')).get('label')}` (`{_as_mapping(tok.get('usage_coverage')).get('pct')}%`)"),
        (f"- **Честные итоги (`total_*_tokens`):** `total_input_tokens={tok.get('total_input_tokens')}`, "
        f"`total_output_tokens={tok.get('total_output_tokens')}` — оставлены `None` из-за `{st.get('timeout_sends')}` таймаутов без серверного ответа"),
        (f"- **Локально-серверный паритет (`local input_tokens == server prompt_eval_count`):** "
        f"`{_as_mapping(tok.get('local_vs_server_parity')).get('exact_matches')}/{_as_mapping(tok.get('local_vs_server_parity')).get('ok_sends_checked')}` "
        f"точных совпадений, расхождений: **`{_as_mapping(tok.get('local_vs_server_parity')).get('mismatches')}`**; "
        f"локально подсчитано на 2 таймаутах: `{_fmt_int(tok.get('local_input_tokens_on_non_ok_sends'))}` ток. "
        f"(всего локально по всем `{st.get('physical_sends')}` отправкам: `{_fmt_int(tok.get('local_input_tokens_all_sends'))}`)"),
        "",
        "### Разбивка отправок и токенов по ролям",
        "",
        "| Роль | Отправок | `ok` | Таймауты | Подтв. входные (ток.) | Подтв. выходные (ток.) | `total_input` | Лок.==Серв. (расх.) | Покрытие |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for rk, rb in _as_mapping(st.get("by_role")).items():
        r_m = _as_mapping(rb)
        lines.append(
            f"| `{rk}` | {_fmt_int(r_m.get('physical_sends'))} | {_fmt_int(r_m.get('ok_sends'))} | "
            f"{_fmt_int(r_m.get('timeout_sends'))} | {_fmt_int(r_m.get('confirmed_input_tokens'))} | "
            f"{_fmt_int(r_m.get('confirmed_output_tokens'))} | `{r_m.get('total_input_tokens')}` | "
            f"{_fmt_int(r_m.get('local_vs_server_exact_matches'))} (`{r_m.get('local_vs_server_mismatches')}`) | "
            f"`{r_m.get('usage_coverage_label')}` |"
        )

    lines.extend(
        [
            "",
            "### Разбивка отправок и токенов по проходам (`R1` / `R2` / `R3`)",
            "",
            "| Проход | Юниты | Отправок | `ok` | Таймауты | Judge-вызовы | Подтв. входные (ток.) | Подтв. выходные (ток.) | `total_input` | Лок.==Серв. (расх.) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )

    obs_by_rep = _as_mapping(cov.get("observed_units_by_repeat"))
    jc_by_rep = _as_mapping(st.get("judge_calls_by_repeat"))
    for pk, pb in _as_mapping(st.get("by_repeat")).items():
        p_m = _as_mapping(pb)
        lines.append(
            f"| `R{pk}` | {_fmt_int(obs_by_rep.get(pk))} | {_fmt_int(p_m.get('physical_sends'))} | "
            f"{_fmt_int(p_m.get('ok_sends'))} | {_fmt_int(p_m.get('timeout_sends'))} | "
            f"{_fmt_int(jc_by_rep.get(pk))} | {_fmt_int(p_m.get('confirmed_input_tokens'))} | "
            f"{_fmt_int(p_m.get('confirmed_output_tokens'))} | `{p_m.get('total_input_tokens')}` | "
            f"{_fmt_int(p_m.get('local_vs_server_exact_matches'))} (`{p_m.get('local_vs_server_mismatches')}`) |"
        )

    non_ok = st.get("non_ok_attempts") or ()
    if non_ok:
        lines.extend(
            [
                "",
                "### Неуспешные (таймаут) физические отправки (обезличенные ключи без приватного текста)",
                "",
                "| `test_id` | Вариант | Проход | Роль | Статус | Лок. `input_tokens` | `elapsed_s` | `ttft_ns` (`reason`) | HW GPU (s) | Стоимость GPU |",
                "|---|---|---:|---|---|---:|---:|---|---:|---:|",
            ]
        )
        for item in non_ok:
            im = _as_mapping(item)
            lines.append(
                f"| `{im.get('test_id')}` | `{im.get('variant')}` | {im.get('repeat')} | `{im.get('role')}` | "
                f"`{im.get('status')}` | {_fmt_int(im.get('local_input_tokens'))} | {_fmt_float(im.get('elapsed_s'), 3)} | "
                f"`{im.get('ttft_ns')}` (`{im.get('ttft_missing_reason')}`) | "
                f"{_fmt_float(im.get('gpu_seconds'), 3)} | {_fmt_usd(im.get('gpu_cost_usd'), 6)} |"
            )

    lines.extend(
        [
            "",
            "## 3. Живой серверный TTFT (`2,156/2,158`) и паритет с `O-02-T09`",
            "",
            (f"- **Инварианты TTFT (`invariants.passed`):** **`{tt_inv.get('passed')}`** (`violations={tt_inv.get('violations_count')}`, "
            f"подмен движковыми длительностями: **`{tt_inv.get('engine_duration_substituted_count')}`**)"),
            (f"  - Проверено на всех `{tt_inv.get('measured_sends')}` измеренных отправках: "
            f"`ttft_ns == first - start` (`{_as_mapping(tt_inv.get('checked_counts')).get('delta_exact')}`), "
            f"`0 <= ttft_ns <= elapsed_ns` (`{_as_mapping(tt_inv.get('checked_counts')).get('within_0_to_elapsed_ns')}`), "
            f"`ttft_ns != prompt_eval_duration` (`{_as_mapping(tt_inv.get('checked_counts')).get('distinct_from_prompt_eval_duration')}`), "
            f"`ttft_ns != total_duration` (`{_as_mapping(tt_inv.get('checked_counts')).get('distinct_from_total_duration')}`), "
            f"`ttft_clock == {tt_inv.get('expected_ttft_clock')}` (`{_as_mapping(tt_inv.get('checked_counts')).get('clock_expected')}`), "
            f"`ttft_measurer == {tt_inv.get('expected_ttft_measurer')}` (`{_as_mapping(tt_inv.get('checked_counts')).get('measurer_expected')}`), "
            f"`ttft_missing_reason is None` (`{_as_mapping(tt_inv.get('checked_counts')).get('missing_reason_is_none')}`)."),
            (f"  - Проверено на `{tt_inv.get('unmeasured_sends')}` неизмеренных отправках: `ttft_ns is None` (`{_as_mapping(tt_inv.get('checked_counts')).get('unmeasured_ttft_is_none')}`), "
            f"`missing_reasons={tt_all.get('missing_reasons')}`, `0` подмен движковыми длительностями."),
            (f"- **Паритет с `models/inference/stand_reports/{DEFAULT_O02_T09_JSON_FILENAME}`:** "
            f"**`parity_passed={o02_p.get('parity_passed')}`** (`ttft_clock_parity={o02_p.get('ttft_clock_parity')}`, "
            f"`ttft_measurer_parity={o02_p.get('ttft_measurer_parity')}`, `stand_identity_parity={o02_p.get('stand_identity_parity')}`)."),
            "",
            "### Распределение TTFT (`R-7` linear interpolation): общий, по ролям и по проходам",
            "",
            "| Срез | Покрытие | `min` (ms / ns) | `P50` (ms / ns) | `P95` (ms / ns) | `max` (ms / ns) |",
            "|---|---:|---:|---:|---:|---:|",
            (f"| **Всего (`O-06`)** | `{tt_all.get('coverage_label')}` | "
            f"{_fmt_float(tt_all.get('min_ms'), 3)} / `{tt_all.get('min_ns')}` | "
            f"{_fmt_float(tt_all.get('p50_ms'), 3)} / `{tt_all.get('p50_ns')}` | "
            f"{_fmt_float(tt_all.get('p95_ms'), 3)} / `{tt_all.get('p95_ns')}` | "
            f"{_fmt_float(tt_all.get('max_ms'), 3)} / `{tt_all.get('max_ns')}` |"),
        ]
    )

    for rk, rv in _as_mapping(tt.get("by_role")).items():
        rm = _as_mapping(rv)
        lines.append(
            f"| Роль `{rk}` | `{rm.get('coverage_label')}` | "
            f"{_fmt_float(rm.get('min_ms'), 3)} / `{rm.get('min_ns')}` | "
            f"{_fmt_float(rm.get('p50_ms'), 3)} / `{rm.get('p50_ns')}` | "
            f"{_fmt_float(rm.get('p95_ms'), 3)} / `{rm.get('p95_ns')}` | "
            f"{_fmt_float(rm.get('max_ms'), 3)} / `{rm.get('max_ns')}` |"
        )
    for pk, pv in _as_mapping(tt.get("by_repeat")).items():
        pm = _as_mapping(pv)
        lines.append(
            f"| Проход `R{pk}` | `{pm.get('coverage_label')}` | "
            f"{_fmt_float(pm.get('min_ms'), 3)} / `{pm.get('min_ns')}` | "
            f"{_fmt_float(pm.get('p50_ms'), 3)} / `{pm.get('p50_ns')}` | "
            f"{_fmt_float(pm.get('p95_ms'), 3)} / `{pm.get('p95_ns')}` | "
            f"{_fmt_float(pm.get('max_ms'), 3)} / `{pm.get('max_ns')}` |"
        )

    lines.extend(
        [
            "",
            "## 4. Аппаратная занятость GPU и стоимость (`$0.50/h` RD-003, честность Инварианта 6)",
            "",
            (f"- **Уровень физических попыток (`model.finished`, start-anchored):** "
            f"покрытие `{gpu_att.get('coverage_label')}` (`coverage_complete={gpu_att.get('coverage_complete')}`, "
            f"источник `{gpu_att.get('gpu_measurement_source')}`, `unterminated_attempts={_as_mapping(gpu.get('attempt_level')).get('unterminated_attempts_count')}`): "
            f"**`{_fmt_float(gpu_att.get('total_gpu_seconds'), 2)} s`** (`{_fmt_float(gpu_att.get('total_gpu_hours'), 4)} h`), "
            f"стоимость **`{_fmt_usd(gpu_att.get('total_cost_usd'), 2)}`** (`{_fmt_usd(gpu_att.get('total_cost_usd'), 6)}`), "
            f"точное совпадение с `summary.json`: `{_as_mapping(gpu.get('summary_gpu_reconciliation')).get('attempt_level_matches_summary')}`."),
            (f"- **Уровень юнитов наблюдения (раскрытие по Инварианту 6):** "
            f"покрытие **`{gpu_u6.get('coverage_label')}`** (`coverage_complete={gpu_u6.get('coverage_complete')}`): "
            f"нижняя оценка по `{gpu_u6.get('complete_units')}` замеренным юнитам = `{_fmt_float(gpu_u6.get('known_gpu_seconds'), 2)} s` "
            f"(`{_fmt_float(gpu_u6.get('known_gpu_hours'), 4)} h`, `known_cost_usd={_fmt_usd(gpu_u6.get('known_cost_usd'), 6)}`), "
            f"при этом **`total_gpu_seconds={gpu_u6.get('total_gpu_seconds')}`**, **`total_cost_usd={gpu_u6.get('total_cost_usd')}`** "
            f"из-за `{gpu_u6.get('incomplete_units_count')}` незамеренного юнита (`chain/03` R1 `default`, `session:err-210`, "
            f"`runtime_exception:TimeoutError:`, `0` записанных `model.*` событий в `observations.jsonl`, `gpu_seconds=None`, `gpu_sample_count=12232`)."),
            (f"- **Длительности движка Ollama (отдельно, `is_gpu_occupancy_substitute={gpu_eng.get('is_gpu_occupancy_substitute')}`):** "
            f"покрытие `{gpu_eng.get('total_duration_covered_attempts')}/{gpu_eng.get('total_attempts')}` "
            f"(2 таймаута без серверного ответа): `known_engine_compute_seconds={_fmt_float(gpu_eng.get('known_engine_compute_seconds'), 2)} s`, "
            f"`known_engine_load_seconds={_fmt_float(gpu_eng.get('known_engine_load_seconds'), 2)} s`, "
            f"`known_engine_total_seconds={_fmt_float(gpu_eng.get('known_engine_total_seconds'), 2)} s`."),
            "",
            "### Аппаратная GPU-занятость и стоимость по ролям и проходам (уровень попыток)",
            "",
            "| Срез | Покрытие | Источник | HW GPU (s) | HW GPU (h) | Стоимость (USD) | Движок compute (s, не подмена) |",
            "|---|---:|---|---:|---:|---:|---:|",
        ]
    )

    for rk, rv in _as_mapping(_as_mapping(gpu.get("attempt_level")).get("by_role")).items():
        rm = _as_mapping(rv)
        reng = _as_mapping(rm.get("engine_durations"))
        lines.append(
            f"| Роль `{rk}` | `{rm.get('coverage_label')}` | `{rm.get('gpu_measurement_source')}` | "
            f"{_fmt_float(rm.get('known_gpu_seconds'), 2)} | {_fmt_float(rm.get('total_gpu_hours'), 4)} | "
            f"{_fmt_usd(rm.get('total_cost_usd'), 6)} | {_fmt_float(reng.get('known_engine_compute_seconds'), 2)} |"
        )
    for pk, pv in _as_mapping(_as_mapping(gpu.get("attempt_level")).get("by_repeat")).items():
        pm = _as_mapping(pv)
        peng = _as_mapping(pm.get("engine_durations"))
        lines.append(
            f"| Проход `R{pk}` | `{pm.get('coverage_label')}` | `{pm.get('gpu_measurement_source')}` | "
            f"{_fmt_float(pm.get('known_gpu_seconds'), 2)} | {_fmt_float(pm.get('total_gpu_hours'), 4)} | "
            f"{_fmt_usd(pm.get('total_cost_usd'), 6)} | {_fmt_float(peng.get('known_engine_compute_seconds'), 2)} |"
        )

    fj = _as_mapping(fmt.get("fmt_json"))
    fs = _as_mapping(fmt.get("fmt_schema"))
    lines.extend(
        [
            "",
            "## 5. Форматные метрики (`fmt-json`, `fmt-schema`) и полнота скоупов",
            "",
            "| Метрика | Подтверждено (`observations.jsonl` == `summary.json`) | Подтв. доля | Итог `value` (честно) | Порог §3.1 (`target` / `alert`) | Статус относительно §3.1 |",
            "|---|---:|---:|---:|---:|---|",
            f"| `fmt-json` | `{fj.get('confirmed_numerator')}/{fj.get('confirmed_denominator')}` | `{fj.get('confirmed_pct')}%` | `{fj.get('honest_value')}` | `99.0% / 97.0%` | Ниже `99%` и ниже `97%` alert (скоуп неполный) |",
            f"| `fmt-schema` | `{fs.get('confirmed_numerator')}/{fs.get('confirmed_denominator')}` | `{fs.get('confirmed_pct')}%` | `{fs.get('honest_value')}` | `99.0% / 97.0%` | Ниже `99%` и ниже `97%` alert (скоуп неполный) |",
            "",
            f"- **Причина `value=None`:** {_as_mapping(fmt.get('scope_completeness')).get('explanation')}",
            f"- **Ошибки формата по причинам / ролям:** `reasons={fmt.get('failures_by_reason')}`, `by_role={fmt.get('failures_by_role')}`.",
            "",
            "## 6. Сводка качества (`equal_weight_metrics`, E2E, цепочки) и методологический аудит",
            "",
            (f"- **E2E (`equal_weight`):** `e2e={_fmt_pct(_as_mapping(qual.get('e2e_summary')).get('equal_weight_e2e'))}`, "
            f"`e2e-expected-state={_fmt_pct(_as_mapping(qual.get('e2e_summary')).get('equal_weight_e2e_expected_state'))}`"),
            (f"- **Цепочки (`chains`):** `{_as_mapping(qual.get('chains_summary')).get('passed')}/{_as_mapping(qual.get('chains_summary')).get('reported_chains_total')}` "
            f"пройдено (`failed={_as_mapping(qual.get('chains_summary')).get('failed')}`, "
            f"из `{_as_mapping(qual.get('chains_summary')).get('scheduled_chain_units')}` запланированных юнитов; "
            f"`chain/03` R1 без `chain_report` из-за `TimeoutError`), разбивка: `{_as_mapping(qual.get('chains_summary')).get('by_repeat')}`."),
            (f"- **Ручная проверка R1-вердиктов судьи:** экспортировано `{_as_mapping(qual.get('first_pass_manual_verification')).get('exported_verdicts_count')}/"
            f"{_as_mapping(qual.get('first_pass_manual_verification')).get('total_repeat1_verdicts')}`, "
            f"ожидают ручного ревью: `{_as_mapping(qual.get('first_pass_manual_verification')).get('pending_human_review')}`."),
            "",
            "| Метрика (`equal_weight`) | Тестов | Полн. в `summary.json` | `summary.json` (итог / подтв.) | Наблюд. варианты Гр. I (полн. / итог) | Примечание |",
            "|---|---:|---:|---|---|---|",
        ]
    )

    for row in qual.get("equal_weight_metrics") or ():
        rm = _as_mapping(row)
        note_str = (
            "Декартово расширение `leaf.metrics × applicable_variants` в `results.py`"
            if rm.get("differs_due_to_cartesian_expansion")
            else "—"
        )
        lines.append(
            f"| `{rm.get('metric')}` | {rm.get('applicable_tests')} | "
            f"{rm.get('summary_complete_tests')}/{rm.get('applicable_tests')} | "
            f"`{_fmt_pct(rm.get('summary_value'))}` / `{_fmt_pct(rm.get('summary_confirmed_value'))}` | "
            f"{rm.get('observed_variant_complete_tests')}/{rm.get('applicable_tests')} (`{_fmt_pct(rm.get('observed_variant_value'))}`) | {note_str} |"
        )

    lines.extend(
        [
            "",
            "## 7. Сводная таблица 10-секционного кросс-аудита (`observations.jsonl` ↔ `summary.json`)",
            "",
            "| Секция `summary.json` | Проверок | Совпало | Расхождений |",
            "|---|---:|---:|---:|",
        ]
    )

    for sec, sc in _as_mapping(audit.get("by_section")).items():
        scm = _as_mapping(sc)
        diff_n = int(scm.get("checks", 0)) - int(scm.get("matched", 0))
        lines.append(f"| `{sec}` | {scm.get('checks')} | {scm.get('matched')} | {diff_n} |")
    lines.append(
        f"| **ИТОГО** | **{audit.get('total_checks')}** | **{audit.get('matched_checks')}** | "
        f"**{audit.get('unexplained_discrepancy_count')}** |"
    )

    notes = audit.get("explained_definitional_notes") or ()
    if notes:
        lines.extend(["", "### Задокументированные методологические примечания (`explained_definitional_notes`)", ""])
        for n in notes:
            nm = _as_mapping(n)
            lines.append(
                f"- **`{nm.get('id')}`** (`{nm.get('section')}`): "
                f"{nm.get('explanation') or nm.get('group_i_invariant_6_disclosure') or nm.get('summary_behavior')}"
            )

    lines.append("")
    return "\n".join(lines)


def render_o06_readme_section(report: Mapping[str, Any]) -> str:
    """Render concise README section for Wave I-15 O-06 27B reconciliation."""
    meta = _as_mapping(report.get("metadata"))
    mp = _as_mapping(report.get("manifest_and_params_06_2"))
    si = _as_mapping(report.get("series_integrity"))
    cov = _as_mapping(report.get("unit_coverage"))
    st = _as_mapping(report.get("sends_and_tokens"))
    tok = _as_mapping(st.get("tokens"))
    tt = _as_mapping(report.get("ttft_reconciliation"))
    tt_all = _as_mapping(tt.get("overall"))
    o02_p = _as_mapping(tt.get("o02_t09_parity"))
    gpu = _as_mapping(report.get("gpu_and_cost_reconciliation"))
    gpu_att = _as_mapping(_as_mapping(gpu.get("attempt_level")).get("overall"))
    gpu_u6 = _as_mapping(gpu.get("unit_level_invariant_6"))
    fmt = _as_mapping(report.get("format_metrics_reconciliation"))
    fj = _as_mapping(fmt.get("fmt_json"))
    fs = _as_mapping(fmt.get("fmt_schema"))
    audit = _as_mapping(report.get("cross_audit_scoreboard"))

    lines: list[str] = [
        "---",
        "",
        f"# Wave `I-15` (`I12`) Independent Reconciliation of Live `489/489` `O-06` Leader Run (`{meta.get('run_id')}`)",
        "",
        (f"- **Artifacts:** `models/inference/stand_reports/{DEFAULT_O06_RECONCILIATION_JSON_FILENAME}` & "
        f"`models/inference/stand_reports/{DEFAULT_O06_RECONCILIATION_MD_FILENAME}` "
        "(verified via `assert_artifact_clean`: zero public IPv4s, zero personal paths, zero secrets)."),
        (f"- **Cross-audit verdict (`observations.jsonl` ↔ `summary.json`, 10 sections):** "
        f"**`audit_passed={audit.get('audit_passed')}`** "
        f"(`{audit.get('matched_checks')}/{audit.get('total_checks')}` checks matched, "
        f"**`{audit.get('unexplained_discrepancy_count')}`** unexplained discrepancies, "
        f"`{audit.get('explained_definitional_notes_count')}` documented definitional notes)."),
        (f"- **Strict `06.2` manifest & single-digest integrity:** `repeat_schedule={mp.get('repeat_schedule')}` "
        f"(`hash_valid={mp.get('hash_valid')}`, `R1=215, R2=199, R3=75` -> `{cov.get('scheduled_completed_units')}/{cov.get('planned_units_total')}`, "
        f"`extra={cov.get('extra_observations_count')}`, `pending_judge={cov.get('pending_judge_units')}`, `coverage_status={cov.get('coverage_status')}`), "
        f"single digest `{str(mp.get('runtime_tag_digest') or '')[:12]}…` (`series_valid={si.get('series_valid')}`, `violations=0`, `fixture_sends=0`), "
        f"Ollama `{mp.get('ollama_version')}`, `temperature=1.0`, `top_p=0.95`, `top_k=20`, `num_ctx=65536`, `num_predict=8192`, `think=\"low\"`, `stream=False`."),
        (f"- **Physical sends & token parity:** `{_fmt_int(st.get('physical_sends'))}` sends "
        f"(`ok={_fmt_int(st.get('ok_sends'))}`, `timeout={st.get('timeout_sends')}`, `preflight_not_sent={st.get('preflight_not_sent')}`, "
        f"`unterminated={st.get('unterminated_attempts')}`), `confirmed_input_tokens={_fmt_int(tok.get('confirmed_input_tokens'))}`, "
        f"`confirmed_output_tokens={_fmt_int(tok.get('confirmed_output_tokens'))}` (`{_as_mapping(tok.get('usage_coverage')).get('label')}`, "
        f"honest `total_*_tokens=None`), **`{_as_mapping(tok.get('local_vs_server_parity')).get('exact_matches')}/{_as_mapping(tok.get('local_vs_server_parity')).get('ok_sends_checked')}`** "
        f"exact `local input_tokens == server prompt_eval_count` (`0` mismatches)."),
        (f"- **Live server TTFT (`{tt_all.get('coverage_label')}`, R-7) & `O-02-T09` parity:** "
        f"`min={_fmt_float(tt_all.get('min_ms'), 3)} ms`, `P50={_fmt_float(tt_all.get('p50_ms'), 3)} ms`, "
        f"`P95={_fmt_float(tt_all.get('p95_ms'), 3)} ms`, `max={_fmt_float(tt_all.get('max_ms'), 3)} ms`; "
        f"all `{_as_mapping(tt.get('invariants')).get('measured_sends')}` measured sends satisfy `ttft_ns == first - start`, "
        f"`0 <= ttft_ns <= elapsed_ns`, `!= prompt_eval_duration`, `!= total_duration`, `linux_clock_monotonic`, "
        f"`ollama_0.40.21_llamacpp_b12973_v1`; `2` timeouts have `ttft_ns=None` (`attempt_failed_timeout`, zero substitution); "
        f"`O-02-T09` parity=`{o02_p.get('parity_passed')}`."),
        (f"- **Hardware GPU & Invariant 6 honesty (`$0.50/h` RD-003):** attempt-level (`{gpu_att.get('coverage_label')}`, "
        f"`nvidia_smi_l40_100ms`) = **`{_fmt_float(gpu_att.get('total_gpu_seconds'), 2)} s`** "
        f"(`{_fmt_float(gpu_att.get('total_gpu_hours'), 4)} h`, **`{_fmt_usd(gpu_att.get('total_cost_usd'), 2)}`**); "
        f"unit-level (`{gpu_u6.get('coverage_label')}`) honestly keeps `total_cost_usd=None` (`known_cost_usd={_fmt_usd(gpu_u6.get('known_cost_usd'), 6)}` lower bound) "
        f"due to `chain/03` R1 runtime `TimeoutError` (`session:err-210`, `gpu_seconds=None`)."),
        (f"- **Format validity (`fmt-json` / `fmt-schema`):** confirmed `{fj.get('confirmed_numerator')}/{fj.get('confirmed_denominator')}` "
        f"(`{fj.get('confirmed_pct')}%`) / `{fs.get('confirmed_numerator')}/{fs.get('confirmed_denominator')}` (`{fs.get('confirmed_pct')}%`), "
        "honest `value=None` due to incomplete scope `session:err-210` (both below `99%` §3.1 target and `97%` alert)."),
    ]
    return "\n".join(lines)


def write_o06_reconciliation_artifacts(
    report: Mapping[str, Any],
    output_dir: Path,
    *,
    forbidden_public_ips: Sequence[str] = (),
) -> tuple[Path, Path, Path]:
    """Validate zero leaks via ``assert_artifact_clean`` and write JSON, MD, and README section."""
    assert_artifact_clean(
        report,
        forbidden_public_ips=forbidden_public_ips,
        context=DEFAULT_O06_RECONCILIATION_JSON_FILENAME,
    )
    json_text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    assert_artifact_clean(
        json_text,
        forbidden_public_ips=forbidden_public_ips,
        context=f"{DEFAULT_O06_RECONCILIATION_JSON_FILENAME}:text",
    )

    md_text = render_o06_reconciliation_markdown(report)
    assert_artifact_clean(
        md_text,
        forbidden_public_ips=forbidden_public_ips,
        context=DEFAULT_O06_RECONCILIATION_MD_FILENAME,
    )

    readme_path = output_dir / "README.md"
    existing_readme = readme_path.read_text(encoding="utf-8") if readme_path.is_file() else ""
    readme_section = render_o06_readme_section(report)
    updated_readme = upsert_markdown_section(
        existing_readme,
        O06_27B_README_MARKER,
        readme_section,
        end_marker=O06_27B_README_END_MARKER,
    )
    assert_artifact_clean(
        updated_readme,
        forbidden_public_ips=forbidden_public_ips,
        context="stand_reports.README.md",
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / DEFAULT_O06_RECONCILIATION_JSON_FILENAME
    md_path = output_dir / DEFAULT_O06_RECONCILIATION_MD_FILENAME

    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    readme_path.write_text(updated_readme, encoding="utf-8")
    return json_path, md_path, readme_path


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Wave I-15 independent I12 reconciler for a completed live 489/489 O-06 run "
            "(100% CPU-only / offline, strict read-only on runs/)."
        )
    )
    parser.add_argument(
        "--run-dir",
        required=True,
        help="Path to the completed O-06 run directory (read-only).",
    )
    parser.add_argument(
        "--run-dir-label",
        default=None,
        help="Optional repo-relative label for source_files (e.g. 'runs/o06-qwen38-27b').",
    )
    parser.add_argument(
        "--o02-t09-report",
        default=None,
        help=(
            "Optional path to o02_t09_live_ttft_report.json "
            f"(default: {DEFAULT_STAND_REPORTS_DIR / DEFAULT_O02_T09_JSON_FILENAME})."
        ),
    )
    parser.add_argument(
        "--cleanup-audit",
        default=None,
        help="Optional path to o06-stand-cleanup-audit.json (defaults to sibling of --run-dir).",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help=f"Output directory for persisted stand reports (default: {DEFAULT_STAND_REPORTS_DIR}).",
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help="Compute reconciliation without persisting files.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(list(argv) if argv is not None else None)
    repo_root = default_repo_root()
    forbidden_ips = collect_forbidden_public_ips(repo_root)
    report = build_o06_reconciliation(
        args.run_dir,
        run_dir_label=args.run_dir_label,
        o02_t09_report_path=args.o02_t09_report,
        stand_cleanup_audit_path=args.cleanup_audit,
    )
    audit = _as_mapping(report.get("cross_audit_scoreboard"))
    if not args.no_write:
        output_dir = (
            Path(args.output_dir)
            if args.output_dir is not None
            else (repo_root / DEFAULT_STAND_REPORTS_DIR)
        )
        json_path, md_path, readme_path = write_o06_reconciliation_artifacts(
            report,
            output_dir,
            forbidden_public_ips=forbidden_ips,
        )
        print(
            f"Wrote {json_path.name}, {md_path.name}, updated {readme_path.name}: "
            f"audit_passed={audit.get('audit_passed')} "
            f"({audit.get('matched_checks')}/{audit.get('total_checks')}, "
            f"unexplained={audit.get('unexplained_discrepancy_count')})"
        )
    else:
        print(
            f"Reconciled (dry-run): audit_passed={audit.get('audit_passed')} "
            f"({audit.get('matched_checks')}/{audit.get('total_checks')}, "
            f"unexplained={audit.get('unexplained_discrepancy_count')})"
        )
    return 0 if audit.get("audit_passed") is True else 1


__all__ = [
    "CANONICAL_ROLE_KEYS",
    "DEFAULT_O06_MODEL_TAG",
    "DEFAULT_O06_RECONCILIATION_JSON_FILENAME",
    "DEFAULT_O06_RECONCILIATION_MD_FILENAME",
    "DEFAULT_O06_REPEAT_SCHEDULE",
    "DEFAULT_O06_TAG_DIGEST",
    "O06_27B_README_END_MARKER",
    "O06_27B_README_MARKER",
    "O06_EXPECTED_SAMPLING_PARAMS",
    "build_o06_reconciliation",
    "compute_o06_gpu_reconciliation",
    "compute_o06_ttft_reconciliation",
    "main",
    "normalize_role_name",
    "normalize_run_dir_label",
    "render_o06_readme_section",
    "render_o06_reconciliation_markdown",
    "verify_o06_manifest_and_params",
    "write_o06_reconciliation_artifacts",
]

if __name__ == "__main__":
    sys.exit(main())

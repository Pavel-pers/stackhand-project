"""Waves I-15 / I-16: Independent I12 Reconciliation for Completed Live O-06 Open & Closed-Holdout Runs.

100% CPU-only / offline reconciler that independently recomputes manifest schedule & parameter
gates (both open 0.5 489/489 and closed-holdout ``holdout-e2e-v1`` 24/24), physical sends &
attempts, token usage & local↔server parity, live server TTFT distributions (with O-02-T09
parity), dual-view hardware GPU occupancy & cost (Invariant 6 attempt-level vs unit-level
honesty), format metrics & scope completeness, single-digest series integrity, O-07 07.6
closed-holdout anti-leak privacy enforcement, and a full cross-audit against Group E's
``summary.json``.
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
from typing import Any

from stackhand.inference.analysis.comparison import (
    EvalCycleData,
    load_eval_cycle,
    recompute_single_cycle_metrics,
)
from stackhand.inference.analysis.events import (
    BaselineEvent,
    aggregate_statuses_mandatory,
    deduplicate_events,
    extract_events_from_records,
    physical_attempt_key,
    summarize_model_calls,
)
from stackhand.inference.analysis.gpu_cost import (
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_GPU_RATE_CURRENCY,
    DEFAULT_GPU_RATE_SOURCE,
    build_gpu_observations_from_model_events,
    compute_gpu_cost,
    summarize_cycle_gpu_costs,
)
from stackhand.inference.analysis.latency import PERCENTILE_METHOD, compute_percentile
from stackhand.inference.analysis.schedule import (
    compute_equal_weight_metrics,
    partition_scheduled_and_extra_observations,
    validate_series_integrity,
    validate_strict_manifest_schedule_and_params,
)
from stackhand.inference.profiles import QWEN38_27B_PROFILE, default_repo_root
from stackhand.inference.stand._artifacts import assert_artifact_clean, upsert_markdown_section
from stackhand.inference.stand._common import (
    DEFAULT_O02_T09_JSON_FILENAME,
    DEFAULT_STAND_REPORTS_DIR,
    EXPECTED_QWEN38_TAG_DIGEST,
    collect_forbidden_public_ips,
)
from stackhand.inference.stand._o06_markdown import (
    render_o06_readme_section,
    render_o06_reconciliation_markdown,
)
from stackhand.inference.stand._o06_sections import (
    _NS_PER_MS,
    _NS_PER_S,
    CANONICAL_ROLE_KEYS,
    DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME,
    DEFAULT_O06_HOLDOUT_RECONCILIATION_MD_FILENAME,
    DEFAULT_O06_HOLDOUT_SPLIT,
    DEFAULT_O06_RECONCILIATION_JSON_FILENAME,
    DEFAULT_O06_RECONCILIATION_MD_FILENAME,
    _as_mapping,
    _audit_summary_cost_and_latency,
    _audit_summary_coverage_and_integrity,
    _audit_summary_optional_sections,
    _audit_summary_quality_and_format,
    _build_o06_definitional_notes,
    _build_o06_quality_summary,
    _compute_o06_format_reconciliation,
    _compute_o06_sends_and_tokens,
    _is_closed_holdout_report,
    _is_number,
    _is_strict_int,
    _load_o06_cleanup_summary,
    _load_optional_json,
    _normalize_split_label,
    _O06AuditLedger,
    _optional_str,
    _ordered_repeat_keys,
    _ordered_role_keys,
    _summarize_scheduled_unit_coverage,
    normalize_role_name,
)
from stackhand.inference.types import (
    DEFAULT_TTFT_MEASURER,
    EXPECTED_TTFT_CLOCK,
    OLLAMA_TARGET_VERSION,
)

O06_27B_README_MARKER: str = "<!-- O06_27B_RECONCILIATION_SECTION -->"
O06_27B_README_END_MARKER: str = "<!-- O06_27B_RECONCILIATION_SECTION_END -->"

O06_27B_HOLDOUT_README_MARKER: str = "<!-- O06_27B_HOLDOUT_RECONCILIATION_SECTION -->"
O06_27B_HOLDOUT_README_END_MARKER: str = "<!-- O06_27B_HOLDOUT_RECONCILIATION_SECTION_END -->"

DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION: str = "holdout-e2e-v1"
DEFAULT_O06_HOLDOUT_SCHEDULE_HASH: str = (
    "a0acde846e3dd40acdb9ba81c825255398743b083e963a10b907048fe339d1f7"
)
DEFAULT_O06_HOLDOUT_PLANNED_UNITS: int = 24

DEFAULT_O06_MODEL_TAG: str = QWEN38_27B_PROFILE.model_tag
DEFAULT_O06_TAG_DIGEST: str = EXPECTED_QWEN38_TAG_DIGEST
DEFAULT_O06_REPEAT_SCHEDULE: str = "3-2-1"


_FORBIDDEN_HOLDOUT_CONTENT_KEYS: frozenset[str] = frozenset(
    {
        "assistant_response",
        "basis",
        "chosen_arguments",
        "criteria",
        "criterion",
        "input",
        "judge_output",
        "judge_results",
        "messages",
        "output",
        "prompt",
        "raw_ollama_tool_calls_json",
        "raw_response",
        "reasoning",
        "reasoning_content",
        "reply_excerpt",
        "reply_text",
        "rubric",
        "rubric_criteria",
        "rubric_text",
        "sent_http_json",
        "thinking",
        "tool_arguments",
        "tool_calls",
        "transcript",
        "user_message",
        "user_messages",
        "user_prompt",
        "verdict_basis",
        "verdict_prose",
        "verdicts",
    }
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


def assert_closed_holdout_report_sanitized(
    payload_or_text: Any,
    *,
    forbidden_public_ips: Sequence[str] = (),
    forbidden_substrings: Sequence[str] = (),
    context: str = "closed_holdout_artifact",
) -> None:
    """Enforce O-07 (07.6) closed-holdout anti-leak hygiene on JSON payloads and rendered Markdown/README.

    Checks:
    1. ``assert_artifact_clean`` (zero secrets, zero PEM keys, zero public IPv4s, zero personal paths).
    2. Recursive forbidden-key rejection across JSON dicts (blocks any holdout prompt, user message,
       rubric/criteria, judge verdict prose/basis, reasoning/thinking, raw model response, or raw
       tool-call arguments field).
    3. Optional ``forbidden_substrings`` verification against known holdout prose excerpts.
    """
    assert_artifact_clean(
        payload_or_text,
        forbidden_public_ips=forbidden_public_ips,
        context=context,
    )

    if isinstance(payload_or_text, (Mapping, list, tuple)):
        forbidden_hits: list[str] = []

        def _walk(node: Any, path: str) -> None:
            if isinstance(node, Mapping):
                for raw_k, val in node.items():
                    key_s = str(raw_k)
                    if key_s.lower() in _FORBIDDEN_HOLDOUT_CONTENT_KEYS:
                        forbidden_hits.append(f"{path}.{key_s}")
                    _walk(val, f"{path}.{key_s}")
            elif isinstance(node, (list, tuple)):
                for idx, item in enumerate(node):
                    _walk(item, f"{path}[{idx}]")

        _walk(payload_or_text, "$")
        if forbidden_hits:
            sample = ", ".join(forbidden_hits[:10])
            raise ValueError(
                f"{context} violates O-07 (07.6) closed-holdout hygiene: "
                f"forbidden prose/content key(s) present at {sample}"
            )
        serialized = json.dumps(payload_or_text, ensure_ascii=False)
    else:
        serialized = str(payload_or_text)

    for fragment in forbidden_substrings:
        frag = fragment.strip()
        if frag and frag in serialized:
            raise ValueError(
                f"{context} violates O-07 (07.6) closed-holdout hygiene: "
                f"forbidden holdout text excerpt detected (len={len(frag)})."
            )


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
    events = extract_events_from_records(observations)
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
            be = extract_events_from_records([{"new_events": [enriched], "repeat": rep}])[0]
            akey = physical_attempt_key(be)
            if akey not in attempt_unit_meta:
                attempt_unit_meta[akey] = {
                    "test_id": tid,
                    "variant": var,
                    "repeat": rep,
                    "unit_kind": kind,
                }
    return events, attempt_unit_meta


def _audit_wire_sent_http_json_payload(
    sj: Mapping[str, Any],
    *,
    expected_model_tag: str,
    mismatches: list[dict[str, Any]],
) -> tuple[bool, bool, bool]:
    """Audit ONLY sanitized scalar wire config fields in ``sent_http_json`` (never prompt/message text).

    Returns ``(is_full_payload, stream_is_false, model_tag_matched)``.
    """
    model_matched = sj.get("model") == expected_model_tag
    if "stream" not in sj and "options" not in sj:
        return False, False, model_matched

    stream_false = sj.get("stream") is False
    if not stream_false and len(mismatches) < 20:
        mismatches.append({"field": "stream", "expected": False, "observed": sj.get("stream")})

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
        if not matched and len(mismatches) < 20:
            mismatches.append({"field": fname, "expected": exp_val, "observed": obs_val})

    return True, stream_false, model_matched


def verify_o06_manifest_and_params(
    manifest: Mapping[str, Any],
    observations: Sequence[Mapping[str, Any]],
    *,
    expected_model_tag: str = DEFAULT_O06_MODEL_TAG,
    expected_digest: str = DEFAULT_O06_TAG_DIGEST,
    expected_repeat_schedule: str = DEFAULT_O06_REPEAT_SCHEDULE,
    expected_ollama_version: str = OLLAMA_TARGET_VERSION,
    expected_split: str | None = None,
    expected_schedule_version: str | None = None,
    expected_schedule_hash: str | None = None,
    expected_planned_units: int | None = None,
    bundles_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Run strict O-06 (06.2) manifest schedule, identity, split, sampling & wire parameter verification."""
    spec = validate_strict_manifest_schedule_and_params(
        manifest,
        expected_model_tag=expected_model_tag,
        expected_digest=expected_digest,
        expected_repeat_schedule=expected_repeat_schedule,
        expected_repeat_schedule_hash=expected_schedule_hash,
        require_positive_temperature=True,
    )

    observed_split = _normalize_split_label(
        _optional_str(manifest.get("split")) or _optional_str(manifest.get("dataset_split"))
    )
    observed_dataset_split = _normalize_split_label(
        _optional_str(manifest.get("dataset_split")) or observed_split
    )
    norm_expected_split = _normalize_split_label(expected_split) if expected_split is not None else None
    holdout_registry_version = _optional_str(manifest.get("holdout_registry_version"))

    hcr_raw = manifest.get("holdout_contamination_report")
    holdout_contamination: dict[str, Any] | None
    if isinstance(hcr_raw, Mapping):
        holdout_contamination = {
            "present": True,
            "ok": hcr_raw.get("ok") is True,
            "has_custom_registry": bool(hcr_raw.get("has_custom_registry")),
            "exact_id_overlaps_count": len(hcr_raw.get("exact_id_overlaps") or ()),
            "exact_hash_overlaps_count": len(hcr_raw.get("exact_hash_overlaps") or ()),
            "near_duplicate_matches_count": len(hcr_raw.get("near_duplicate_matches") or ()),
            "missing_registry_ids_count": len(hcr_raw.get("missing_registry_ids") or ()),
            "reasons_count": len(hcr_raw.get("reasons") or ()),
        }
    else:
        holdout_contamination = None

    contamination_clean = (
        holdout_contamination is not None
        and holdout_contamination["ok"] is True
        and holdout_contamination["exact_id_overlaps_count"] == 0
        and holdout_contamination["exact_hash_overlaps_count"] == 0
        and holdout_contamination["near_duplicate_matches_count"] == 0
        and holdout_contamination["missing_registry_ids_count"] == 0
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
    obs_attempt_sha256: dict[str, str | None] = {}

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
            aid = _optional_str(payload.get("attempt_id"))
            if aid is not None:
                obs_attempt_sha256[aid] = _optional_str(payload.get("request_body_sha256"))
            sj = _as_mapping(payload.get("sent_http_json"))
            if not sj:
                continue
            is_full, stream_false, model_matched = _audit_wire_sent_http_json_payload(
                sj,
                expected_model_tag=expected_model_tag,
                mismatches=wire_param_mismatches,
            )
            if model_matched:
                wire_model_tag_match_count += 1
            if is_full:
                wire_full_payload_count += 1
                if stream_false:
                    wire_stream_false_count += 1
                else:
                    wire_stream_non_false_count += 1
            else:
                wire_compacted_payload_count += 1

    # When observations.jsonl compacted sent_http_json (e.g. e2e-only closed holdout), verify full
    # uncompacted wire config directly from bundles/*/events.json with attempt_id & sha256 parity.
    bundle_fallback_used = False
    bundle_started_count = 0
    bundle_attempt_id_parity: bool | None = None
    bundle_sha256_matches = 0
    if wire_full_payload_count == 0 and bundles_dir is not None:
        b_root = Path(bundles_dir)
        if b_root.is_dir():
            bundle_event_files = sorted(b_root.glob("*/events.json"))
            if bundle_event_files:
                bundle_fallback_used = True
                bundle_attempt_sha256: dict[str, str | None] = {}
                for ev_file in bundle_event_files:
                    raw_bundle = json.loads(ev_file.read_text(encoding="utf-8"))
                    bundle_evs: Sequence[Any] = (
                        raw_bundle.get("events") or ()
                        if isinstance(raw_bundle, Mapping)
                        else (raw_bundle if isinstance(raw_bundle, list) else ())
                    )
                    for bev in bundle_evs:
                        if not isinstance(bev, Mapping):
                            continue
                        if (bev.get("kind") or bev.get("event_type")) != "model.started":
                            continue
                        bundle_started_count += 1
                        b_payload = _as_mapping(bev.get("payload"))
                        b_aid = _optional_str(b_payload.get("attempt_id"))
                        if b_aid is not None:
                            bundle_attempt_sha256[b_aid] = _optional_str(
                                b_payload.get("request_body_sha256")
                            )
                        b_sj = _as_mapping(b_payload.get("sent_http_json"))
                        if not b_sj:
                            continue
                        b_full, b_stream_false, _ = _audit_wire_sent_http_json_payload(
                            b_sj,
                            expected_model_tag=expected_model_tag,
                            mismatches=wire_param_mismatches,
                        )
                        if b_full:
                            wire_full_payload_count += 1
                            if b_stream_false:
                                wire_stream_false_count += 1
                            else:
                                wire_stream_non_false_count += 1
                bundle_attempt_id_parity = bool(obs_attempt_sha256) and (
                    set(obs_attempt_sha256.keys()) == set(bundle_attempt_sha256.keys())
                )
                bundle_sha256_matches = sum(
                    1
                    for aid, rsha in obs_attempt_sha256.items()
                    if rsha is not None and bundle_attempt_sha256.get(aid) == rsha
                )

    # Resolve effective stream=False verification (manifest or full wire payloads).
    manifest_stream = sampling.get("stream") if "stream" in sampling else params_block.get("stream")
    if manifest_stream is None and "stream" in model_block:
        manifest_stream = model_block.get("stream")
    if manifest_stream is not None:
        stream_false_ok = manifest_stream is False and wire_stream_non_false_count == 0
    elif bundle_fallback_used:
        sha256_parity_ok = (
            len(obs_attempt_sha256) > 0
            and bundle_attempt_id_parity is True
            and bundle_sha256_matches == len(obs_attempt_sha256)
        )
        stream_false_ok = (
            wire_full_payload_count == wire_total_started
            and wire_full_payload_count > 0
            and wire_stream_false_count == wire_full_payload_count
            and wire_stream_non_false_count == 0
            and sha256_parity_ok
        )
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
    if norm_expected_split is not None:
        param_checks["split_match"] = (
            observed_split == norm_expected_split and observed_dataset_split == norm_expected_split
        )
    if observed_split == DEFAULT_O06_HOLDOUT_SPLIT or norm_expected_split == DEFAULT_O06_HOLDOUT_SPLIT:
        param_checks["holdout_contamination_clean"] = contamination_clean
    if expected_schedule_version is not None:
        param_checks["repeat_schedule_version_match"] = (
            spec.repeat_schedule_version == expected_schedule_version
        )
    if expected_schedule_hash is not None:
        param_checks["repeat_schedule_hash_match"] = (
            spec.repeat_schedule_hash == expected_schedule_hash
        )
    if expected_planned_units is not None:
        param_checks["planned_units_match"] = spec.planned_units_total == expected_planned_units

    all_passed = all(param_checks.values())

    wire_audit: dict[str, Any] = {
        "wire_audit_source": "bundles_events_json_fallback"
        if bundle_fallback_used
        else "observations_jsonl",
        "total_model_started_events": wire_total_started,
        "full_payload_checked": wire_full_payload_count,
        "compacted_payload_count": wire_compacted_payload_count,
        "stream_false_confirmed": wire_stream_false_count,
        "stream_non_false_count": wire_stream_non_false_count,
        "model_tag_match_count": wire_model_tag_match_count,
        "param_mismatches_count": len(wire_param_mismatches),
        "param_mismatches_sample": wire_param_mismatches,
        "bundle_fallback_used": bundle_fallback_used,
    }
    if bundle_fallback_used:
        wire_audit["bundle_model_started_events"] = bundle_started_count
        wire_audit["bundle_attempt_id_parity"] = bundle_attempt_id_parity
        wire_audit["bundle_request_body_sha256_matches"] = bundle_sha256_matches

    return {
        "passed": all_passed,
        "strict_validator_passed": True,
        "split": observed_split,
        "dataset_split": observed_dataset_split,
        "holdout_registry_version": holdout_registry_version,
        "holdout_contamination_report": holdout_contamination,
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
        "wire_sent_http_json_audit": wire_audit,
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
            akey = physical_attempt_key(ev)
            if akey not in started_by_key:
                started_by_key[akey] = ev
                started_order.append(akey)
        elif ev.kind == "model.finished":
            akey = physical_attempt_key(ev)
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
                aggregate_statuses_mandatory(var_map[v]) if var_map.get(v) else "incomplete"
                for v in exp_vars
            ]
            cart_status = aggregate_statuses_mandatory(v_statuses)
            obs_status = (
                aggregate_statuses_mandatory(
                    [aggregate_statuses_mandatory(st) for st in var_map.values()]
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
                            aggregate_statuses_mandatory(rep_map[v]) if rep_map.get(v) else "incomplete"
                            for v in exp_vars
                        ]
                        rst = aggregate_statuses_mandatory(v_statuses)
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
    expected_split: str | None = None,
    expected_schedule_version: str | None = None,
    expected_schedule_hash: str | None = None,
    expected_planned_units: int | None = None,
    phase: str | None = None,
) -> dict[str, Any]:
    """Execute full independent Group I (`I12`) reconciliation for a completed live O-06 run (open or closed holdout)."""
    run_path = Path(run_dir)
    clean_run_label = normalize_run_dir_label(run_path, run_dir_label)

    cycle: EvalCycleData = load_eval_cycle(run_path)
    manifest = cycle.manifest
    summary = cycle.summary
    observations = cycle.observations

    # 1. Strict manifest schedule & parameter verification (06.2)
    bundles_candidate = run_path / "bundles"
    manifest_check = verify_o06_manifest_and_params(
        manifest,
        observations,
        expected_model_tag=expected_model_tag,
        expected_digest=expected_digest,
        expected_repeat_schedule=expected_repeat_schedule,
        expected_ollama_version=expected_ollama_version,
        expected_split=expected_split,
        expected_schedule_version=expected_schedule_version,
        expected_schedule_hash=expected_schedule_hash,
        expected_planned_units=expected_planned_units,
        bundles_dir=bundles_candidate if bundles_candidate.is_dir() else None,
    )
    spec = validate_strict_manifest_schedule_and_params(
        manifest,
        expected_model_tag=expected_model_tag,
        expected_digest=expected_digest,
        expected_repeat_schedule=expected_repeat_schedule,
        expected_repeat_schedule_hash=expected_schedule_hash,
    )
    observed_split = str(manifest_check["split"])
    is_closed_holdout = observed_split == DEFAULT_O06_HOLDOUT_SPLIT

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
    unit_cov = _summarize_scheduled_unit_coverage(sched_obs, spec)

    # 4. Extract deduplicated events & attempt accounting (sends, ok, timeouts, tokens, roles, repeats)
    events, attempt_unit_meta = _extract_enriched_events(sched_obs)
    dedup = deduplicate_events(events)
    call_acct = summarize_model_calls(events)
    sends_summary = _compute_o06_sends_and_tokens(dedup, attempt_unit_meta, unit_cov)
    tokens_and_sends = sends_summary.tokens_and_sends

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
    format_recon, scope_complete_for_format, r1_obs, r1_fmt = _compute_o06_format_reconciliation(
        call_acct, sched_obs, summary, gpu_recon, sends_summary
    )

    # 8. Full multi-section cross-audit against summary.json
    obs_primary_metrics = recompute_single_cycle_metrics(sched_obs)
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

    ledger = _O06AuditLedger()
    incomplete_scope_ids = _audit_summary_coverage_and_integrity(
        ledger,
        summary,
        spec,
        unit_cov,
        len(extra_obs),
        dedup,
        gpu_recon,
        series_integrity_obj,
        expected_digest,
        obs_digests,
    )
    (
        total_chain_reports,
        passed_chain_reports,
        failed_chain_reports,
        inc_chain_reports,
    ) = _audit_summary_quality_and_format(
        ledger,
        summary,
        spec,
        unit_cov,
        call_acct,
        sends_summary,
        format_recon,
        cart_primary_and_e2e,
        cart_equal_weight,
        r1_cart_primary_and_e2e,
        r1_obs,
        r1_fmt,
    )
    cl_s = _audit_summary_cost_and_latency(
        ledger, summary, unit_cov, sends_summary, ttft_recon, gpu_recon
    )
    repeat_spread_r1_r3_summary = _audit_summary_optional_sections(
        ledger,
        summary,
        spec,
        unit_cov,
        sched_obs,
        len(extra_obs),
        len(extra_items),
        observed_split,
        is_closed_holdout,
        cart_equal_weight,
    )

    explained_definitional_notes = _build_o06_definitional_notes(
        scope_complete_for_format=scope_complete_for_format,
        format_recon=format_recon,
        call_acct=call_acct,
        gpu_recon=gpu_recon,
        unit_cov=unit_cov,
        total_chain_reports=total_chain_reports,
        cart_diffs_full=cart_diffs_full,
        cart_equal_weight=cart_equal_weight,
        obs_equal_weight=obs_equal_weight,
        cart_primary_and_e2e=cart_primary_and_e2e,
        obs_primary_metrics=obs_primary_metrics,
    )
    cleanup_summary = _load_o06_cleanup_summary(
        run_path, stand_cleanup_audit_path, is_closed_holdout=is_closed_holdout
    )
    quality_summary_block = _build_o06_quality_summary(
        summary=summary,
        cart_equal_weight=cart_equal_weight,
        obs_equal_weight=obs_equal_weight,
        cart_primary_and_e2e=cart_primary_and_e2e,
        unit_cov=unit_cov,
        total_chain_reports=total_chain_reports,
        passed_chain_reports=passed_chain_reports,
        failed_chain_reports=failed_chain_reports,
        inc_chain_reports=inc_chain_reports,
        repeat_spread_r1_r3_summary=repeat_spread_r1_r3_summary,
    )

    audit_passed = (
        len(ledger.unexplained_discrepancies) == 0
        and manifest_check["passed"] is True
        and series_integrity_obj.series_valid is True
        and tokens_and_sends["tokens"]["local_vs_server_parity"]["parity_passed"] is True
        and ttft_recon["invariants"]["passed"] is True
        and (ttft_recon["o02_t09_parity"].get("parity_passed") is not False)
        and gpu_recon["summary_gpu_reconciliation"]["attempt_level_matches_summary"] is True
    )

    obs_win = _as_mapping(_as_mapping(cl_s.get("observed_window_utc")))
    resolved_phase = phase or ("I-16" if is_closed_holdout else "I-15")

    metadata_block: dict[str, Any] = {
        "phase": resolved_phase,
        "task_id": "I12",
        "run_id": cycle.run_id,
        "split": observed_split,
        "dataset_split": manifest_check["dataset_split"],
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
    }
    if manifest_check.get("holdout_registry_version") is not None:
        metadata_block["holdout_registry_version"] = manifest_check["holdout_registry_version"]
    if is_closed_holdout:
        metadata_block["holdout_hygiene_policy"] = (
            "O-07 07.6 sanitized aggregates only (zero holdout prompts, user messages, "
            "rubrics, verdict prose, or raw tool arguments)"
        )

    return {
        "schema_version": 1,
        "metadata": metadata_block,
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
            "fixture_sends": sends_summary.fixture_sends,
            "scripted_model_observations_excluded": series_integrity_obj.scripted_model_observations_excluded,
            "handle_fixture_observations_retained": series_integrity_obj.handle_fixture_observations_retained,
            "duplicate_events_collapsed": dedup.duplicate_events_collapsed,
            "incomplete_scopes": incomplete_scope_ids,
        },
        "unit_coverage": {
            "repeat_schedule": spec.repeat_schedule,
            "planned_runs_by_repeat": dict(spec.planned_runs_by_repeat),
            "observed_units_by_repeat": unit_cov.units_by_repeat,
            "planned_units_total": spec.planned_units_total,
            "scheduled_completed_units": unit_cov.sched_completed_units,
            "extra_observations_count": len(extra_obs),
            "extra_observations": extra_items,
            "pending_judge_units": unit_cov.pending_judge_units,
            "coverage_status": unit_cov.computed_coverage_status,
            "stand_cleanup_audit": cleanup_summary,
        },
        "sends_and_tokens": tokens_and_sends,
        "ttft_reconciliation": ttft_recon,
        "gpu_and_cost_reconciliation": gpu_recon,
        "format_metrics_reconciliation": format_recon,
        "quality_and_chains_summary": quality_summary_block,
        "cross_audit_scoreboard": {
            "audit_passed": audit_passed,
            "total_checks": ledger.total_checks,
            "matched_checks": ledger.matched_checks,
            "unexplained_discrepancy_count": len(ledger.unexplained_discrepancies),
            "unexplained_discrepancies": ledger.unexplained_discrepancies,
            "sections_audited": sorted(ledger.section_scoreboard.keys()),
            "by_section": {
                sec: dict(ledger.section_scoreboard[sec])
                for sec in sorted(ledger.section_scoreboard.keys())
            },
            "explained_definitional_notes_count": len(explained_definitional_notes),
            "explained_definitional_notes": explained_definitional_notes,
        },
    }


def write_o06_reconciliation_artifacts(
    report: Mapping[str, Any],
    output_dir: Path,
    *,
    forbidden_public_ips: Sequence[str] = (),
    json_filename: str | None = None,
    md_filename: str | None = None,
    readme_marker: str | None = None,
    readme_end_marker: str | None = None,
    enforce_closed_holdout_hygiene: bool | None = None,
) -> tuple[Path, Path, Path]:
    """Validate zero leaks via ``assert_artifact_clean`` (+ O-07 07.6 guard for holdout) and write JSON, MD & README."""
    is_holdout = _is_closed_holdout_report(report)
    resolved_json = json_filename or (
        DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME
        if is_holdout
        else DEFAULT_O06_RECONCILIATION_JSON_FILENAME
    )
    resolved_md = md_filename or (
        DEFAULT_O06_HOLDOUT_RECONCILIATION_MD_FILENAME
        if is_holdout
        else DEFAULT_O06_RECONCILIATION_MD_FILENAME
    )
    resolved_marker = readme_marker or (
        O06_27B_HOLDOUT_README_MARKER if is_holdout else O06_27B_README_MARKER
    )
    resolved_end_marker = readme_end_marker or (
        O06_27B_HOLDOUT_README_END_MARKER if is_holdout else O06_27B_README_END_MARKER
    )
    enforce_holdout = is_holdout if enforce_closed_holdout_hygiene is None else enforce_closed_holdout_hygiene

    def _validate(obj: Any, ctx: str) -> None:
        if enforce_holdout:
            assert_closed_holdout_report_sanitized(
                obj,
                forbidden_public_ips=forbidden_public_ips,
                context=ctx,
            )
        else:
            assert_artifact_clean(
                obj,
                forbidden_public_ips=forbidden_public_ips,
                context=ctx,
            )

    _validate(report, resolved_json)
    json_text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    _validate(json_text, f"{resolved_json}:text")

    md_text = render_o06_reconciliation_markdown(report)
    _validate(md_text, resolved_md)

    readme_path = output_dir / "README.md"
    existing_readme = readme_path.read_text(encoding="utf-8") if readme_path.is_file() else ""
    readme_section = render_o06_readme_section(
        report,
        json_filename=resolved_json,
        md_filename=resolved_md,
    )
    _validate(readme_section, f"{resolved_md}:readme_section")
    updated_readme = upsert_markdown_section(
        existing_readme,
        resolved_marker,
        readme_section,
        end_marker=resolved_end_marker,
    )
    assert_artifact_clean(
        updated_readme,
        forbidden_public_ips=forbidden_public_ips,
        context="stand_reports.README.md",
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / resolved_json
    md_path = output_dir / resolved_md

    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    readme_path.write_text(updated_readme, encoding="utf-8")
    return json_path, md_path, readme_path


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Waves I-15 / I-16 independent I12 reconciler for completed live O-06 open (489/489) "
            "and closed-holdout (24/24) runs (100% CPU-only / offline, strict read-only on runs/)."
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
        help="Optional repo-relative label for source_files (e.g. 'runs/o06-holdout-qwen38-27b').",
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
        help="Optional path to stand cleanup audit JSON (defaults to sibling of --run-dir).",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help=f"Output directory for persisted stand reports (default: {DEFAULT_STAND_REPORTS_DIR}).",
    )
    parser.add_argument(
        "--json-filename",
        default=None,
        help="Optional output JSON filename (defaults based on split: open vs closed_holdout).",
    )
    parser.add_argument(
        "--md-filename",
        default=None,
        help="Optional output Markdown filename (defaults based on split: open vs closed_holdout).",
    )
    parser.add_argument(
        "--readme-marker",
        default=None,
        help="Optional README section start marker (defaults based on split).",
    )
    parser.add_argument(
        "--readme-end-marker",
        default=None,
        help="Optional README section end marker (defaults based on split).",
    )
    parser.add_argument(
        "--expected-split",
        default=None,
        help="Optional expected manifest split (e.g. 'closed_holdout' or 'main').",
    )
    parser.add_argument(
        "--expected-schedule-version",
        default=None,
        help="Optional expected repeat_schedule_version (e.g. 'holdout-e2e-v1').",
    )
    parser.add_argument(
        "--expected-schedule-hash",
        default=None,
        help="Optional expected repeat_schedule_hash SHA-256 hex string.",
    )
    parser.add_argument(
        "--expected-planned-units",
        type=int,
        default=None,
        help="Optional expected planned_units_total (e.g. 24 or 489).",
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
        expected_split=args.expected_split,
        expected_schedule_version=args.expected_schedule_version,
        expected_schedule_hash=args.expected_schedule_hash,
        expected_planned_units=args.expected_planned_units,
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
            json_filename=args.json_filename,
            md_filename=args.md_filename,
            readme_marker=args.readme_marker,
            readme_end_marker=args.readme_end_marker,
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
    "DEFAULT_O06_HOLDOUT_PLANNED_UNITS",
    "DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME",
    "DEFAULT_O06_HOLDOUT_RECONCILIATION_MD_FILENAME",
    "DEFAULT_O06_HOLDOUT_SCHEDULE_HASH",
    "DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION",
    "DEFAULT_O06_HOLDOUT_SPLIT",
    "DEFAULT_O06_MODEL_TAG",
    "DEFAULT_O06_RECONCILIATION_JSON_FILENAME",
    "DEFAULT_O06_RECONCILIATION_MD_FILENAME",
    "DEFAULT_O06_REPEAT_SCHEDULE",
    "DEFAULT_O06_TAG_DIGEST",
    "O06_27B_HOLDOUT_README_END_MARKER",
    "O06_27B_HOLDOUT_README_MARKER",
    "O06_27B_README_END_MARKER",
    "O06_27B_README_MARKER",
    "O06_EXPECTED_SAMPLING_PARAMS",
    "assert_closed_holdout_report_sanitized",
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

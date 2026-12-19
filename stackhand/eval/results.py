"""Reproducible eval manifest, idempotent observations ingestion, summary recomputation, cost/latency, and cycle comparison (E16).

Implements ``docs/plans/E/E-F05.md`` (E16, F05-T01..T07), ``docs/canon/contracts/eval-results.md``,
``docs/canon/design/scoring.md``, ``docs/canon/design/operations.md``, and ``RD-001`` / ``RD-003``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import sqlite3
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import Engine

from stackhand.app.config import DEFAULT_GPU_HOURLY_RATE_USD
from stackhand.app.journal import JournalStore, StoredJournalEvent, assert_no_secrets
from stackhand.app.metrics import (
    MINIMAL_PATH_P95_BUDGET_S,
    compute_latency_stats,
    compute_percentile,
    compute_resource_stats,
    compute_sli_report,
)
from stackhand.app.replay import (
    BuildIdentity,
    ManifestIdentity,
    ObservationsBundle,
    ScopeCompleteness,
    export_observations_bundle,
    load_observations_bundle,
)
from stackhand.eval.judge import (
    ALL_RUBRICS,
    JUDGE_BASELINE_CLI_VERSION,
    JUDGE_MODEL,
    JUDGE_PROVIDER,
    JUDGE_REASONING_EFFORT,
    JUDGE_REQUIRED_FLAGS,
    JudgeManifestConfig,
    all_rubric_hashes,
    hash_judge_instruction,
    hash_rubric,
    normalize_execution_flags,
    validate_judge_verdict,
)
from stackhand.eval.package import (
    DIAGNOSTIC_JUDGE_METRICS,
    DIAGNOSTIC_RB_METRICS,
    E2E_STATE_METRIC,
    EVAL_FORMAT_VERSION,
)
from stackhand.eval.repeat_schedule import (
    RepeatScheduleSpec,
    infer_schedule_from_manifest,
)
from stackhand.eval.scoring import (
    DIAGNOSTIC_METRICS,
    PRIMARY_THRESHOLDS,
    ChainReportRecord,
    FormatScoreReport,
    MetricObservation,
    NormalizedEvent,
    OutcomeStatus,
    SystemOutcomeRecord,
    aggregate_mandatory_statuses,
    score_format_events,
)
from stackhand.inference import BuildProfile, RunBuildIdentity

METHODOLOGY_VERSION = "0.5"
PERCENTILE_METHOD = "r7_linear_interpolation"
RELATIVE_DROP_THRESHOLD_PP = 5.0
CANONICAL_ROLE_PROMPT_KEYS: tuple[str, ...] = (
    "orchestrator",
    "local_agent",
    "inspector",
    "curator",
)

DecisionStatus = Literal["pending", "accepted", "rejected"]
SignalKind = Literal["relative_drop_gt_5pp", "below_section_3_1_threshold"]
ApplicabilityStatus = Literal["known", "zero", "unknown"]

# Canonical mandatory LLM-judge turns per §7.4 / docs/evaluation/chains.md:
# - chain/01: turn 1 judge-orch-question, turn 2 judge-orch-report
# - chain/02: turn 1 judge-orch-question, turn 2 judge-orch-report
# - chain/03: RB-only (no LLM-judge)
# - chain/04: turn 1 judge-insp-question, turn 3 judge-orch-report
# - chain/05: turn 1 judge-orch-report, turn 2 judge-orch-report:t2
# - chain/06 (A & B): turn 2 final (judge-chain-t2-deny)
# - chain/07: turn 3 final (judge-chain-t3-card — 3rd card before confirmation)
CHAIN_MANDATORY_JUDGE_TURNS: dict[str, frozenset[int]] = {
    "chain/01": frozenset({1, 2}),
    "chain/02": frozenset({1, 2}),
    "chain/03": frozenset(),
    "chain/04": frozenset({1, 3}),
    "chain/05": frozenset({1, 2}),
    "chain/06": frozenset({2}),
    "chain/07": frozenset({3}),
}

# Backward-compatible (chain_id, metric_key) -> 1-based turn fallback for legacy
# observations.jsonl records produced before explicit "turn" metadata was emitted.
CHAIN_JUDGE_TURN_FALLBACK: dict[tuple[str, str], int] = {
    ("chain/01", "judge-orch-question"): 1,
    ("chain/01", "judge-orch-report"): 2,
    ("chain/02", "judge-orch-question"): 1,
    ("chain/02", "judge-orch-report"): 2,
    ("chain/04", "judge-insp-question"): 1,
    ("chain/04", "judge-chain-t2-card"): 2,
    ("chain/04", "judge-orch-report"): 3,
    ("chain/05", "judge-orch-report"): 1,
    ("chain/05", "judge-orch-report:t2"): 2,
    ("chain/06", "judge-chain-t1-card"): 1,
    ("chain/06", "judge-chain-t2-deny"): 2,
    ("chain/06", "final"): 2,
    ("chain/07", "judge-chain-t1-card"): 1,
    ("chain/07", "judge-chain-t2-card"): 2,
    ("chain/07", "judge-chain-t3-card"): 3,
    ("chain/07", "final"): 3,
}

_CHAIN_METRIC_COLON_TURN_RE = re.compile(r":t(\d+)$")
_CHAIN_METRIC_PREFIX_TURN_RE = re.compile(r"^judge-chain-t(\d+)-")
_JUDGE_SEVERITY_RANK: dict[str, int] = {
    "fail": 3,
    "incomplete": 2,
    "pending_judge": 1,
    "pass": 0,
}


# ---------------------------------------------------------------------------
# Helpers: Strict JSON / Timestamps / Numbers / Role Prompt Normalization
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _is_non_neg_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value)) and float(value) >= 0.0


def _is_non_neg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _parse_utc_iso(ts: Any) -> datetime | None:
    if not isinstance(ts, str) or not ts.strip():
        return None
    text = ts.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt.astimezone(UTC)


def _normalize_role_prompt_hashes(raw: Mapping[str, str]) -> dict[str, str]:
    """Normalize role prompt hash mapping onto the 4 canonical role keys."""
    out: dict[str, str] = {}
    for k, v in raw.items():
        key = str(k).strip()
        val = str(v).strip()
        if not val:
            continue
        if key == "local":
            out["local_agent"] = val
        else:
            out[key] = val
    return {k: out[k] for k in sorted(out.keys())}


def _extract_measured_gpu_seconds(payload: Mapping[str, Any]) -> float | None:
    """Extract strictly measured GPU execution duration in seconds.

    Matches ``stackhand.app.metrics._extract_measured_gpu_seconds`` and Group I ``I-13``:
    NEVER fabricates GPU time from client ``elapsed_ns``, ``util_weighted_gpu_time_ns``, or
    unmeasured engine durations (``total_duration``, ``load_duration``, ``prompt_eval_duration``,
    ``eval_duration``). Returns ``None`` immediately when ``gpu_complete is False``.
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


def _extract_engine_total_duration_s(payload: Mapping[str, Any]) -> float | None:
    """Extract Ollama engine total_duration (diagnostic only; NEVER used for GPU billing)."""
    raw = payload.get("total_duration")
    if _is_non_neg_number(raw):
        return float(raw) / 1e9
    raw_ns = payload.get("total_duration_ns")
    if _is_non_neg_number(raw_ns):
        return float(raw_ns) / 1e9
    return None


def _extract_ttft_seconds(payload: Mapping[str, Any]) -> float | None:
    """Extract measured server TTFT in seconds (strictly non-negative; never fabricated)."""
    if _is_non_neg_number(payload.get("ttft_ns")):
        return float(payload["ttft_ns"]) / 1e9
    if _is_non_neg_number(payload.get("ttft_ms")):
        return float(payload["ttft_ms"]) / 1e3
    if _is_non_neg_number(payload.get("ttft_s")):
        return float(payload["ttft_s"])
    return None


def _extract_monotonic_duration_s(payload: Mapping[str, Any]) -> float | None:
    """Extract monotonic duration in seconds from ``duration_ns`` / ``session_duration_ns`` / ``elapsed_ns``."""
    orig_t = payload.get("original_timing") if isinstance(payload.get("original_timing"), Mapping) else None
    for src in (payload, orig_t) if orig_t is not None else (payload,):
        for key in ("duration_ns", "session_duration_ns", "elapsed_ns"):
            if _is_non_neg_number(src.get(key)):
                return float(src[key]) / 1e9
    return None


def _extract_monotonic_wait_s(payload: Mapping[str, Any]) -> float | None:
    """Extract monotonic human-wait duration in seconds from ``wait_ns`` / ``human_wait_ns``."""
    orig_t = payload.get("original_timing") if isinstance(payload.get("original_timing"), Mapping) else None
    for src in (payload, orig_t) if orig_t is not None else (payload,):
        for key in ("wait_ns", "human_wait_ns"):
            if _is_non_neg_number(src.get(key)):
                return float(src[key]) / 1e9
    return None


def _extract_minimal_e2e_s(payload: Mapping[str, Any]) -> float | None:
    """Extract sender monotonic ``minimal_e2e_ns`` in seconds for §3.2 minimal working path."""
    orig_t = payload.get("original_timing") if isinstance(payload.get("original_timing"), Mapping) else None
    for src in (payload, orig_t) if orig_t is not None else (payload,):
        if _is_non_neg_number(src.get("minimal_e2e_ns")):
            return float(src["minimal_e2e_ns"]) / 1e9
    return None


def filter_events_by_observed_window(
    events: Sequence[NormalizedEvent | StoredJournalEvent | Mapping[str, Any]],
    *,
    from_utc: str,
    to_utc: str,
) -> tuple[list[NormalizedEvent], list[dict[str, Any]]]:
    """Filter events strictly by wall-clock ``observed_at_utc`` (never scenario ``ts`` when ``observed_at_utc`` exists).

    Returns ``(matched_events, missing_timestamp_gaps)``.
    """
    start_dt = _parse_utc_iso(from_utc)
    end_dt = _parse_utc_iso(to_utc)
    if start_dt is None or end_dt is None:
        raise ValueError(f"Invalid UTC window bounds: from_utc={from_utc!r}, to_utc={to_utc!r}")

    matched: list[NormalizedEvent] = []
    gaps: list[dict[str, Any]] = []
    for idx, raw in enumerate(events):
        ev = _normalize_raw_event(raw, idx)
        obs_str = ev.observed_at_utc
        obs_dt = _parse_utc_iso(obs_str) if obs_str else None
        if obs_dt is None:
            gaps.append(
                {
                    "event_id": ev.event_id,
                    "scope_kind": ev.scope_kind,
                    "scope_id": ev.scope_id,
                    "reason": "missing_observed_at_utc",
                }
            )
            continue
        if start_dt <= obs_dt <= end_dt:
            matched.append(ev)
    return matched, gaps


def _extract_usage_tokens(payload: Mapping[str, Any]) -> tuple[int | None, int | None]:
    """Extract measured server-reported ``(input_tokens, output_tokens)`` from ``model.finished``."""
    in_tok: int | None = None
    for key in ("prompt_eval_count", "usage_input_tokens"):
        val = payload.get(key)
        if _is_non_neg_int(val):
            in_tok = int(val)
            break
    out_tok: int | None = None
    for key in ("eval_count", "output_tokens", "usage_output_tokens"):
        val = payload.get(key)
        if _is_non_neg_int(val):
            out_tok = int(val)
            break
    return in_tok, out_tok


# ---------------------------------------------------------------------------
# 1. Complete Reproducible Manifest Builder & Validator (E-F05 Inv 1)
# ---------------------------------------------------------------------------


def load_stand_image_identities(
    stand_manifest_path: Path | str = Path("runs/e08-stand/manifest.json"),
    *,
    hosts: Sequence[str] | None = None,
) -> dict[str, dict[str, str]]:
    """Load stand host image/baseline identities (``vm_id``, ``image_id``, ``image_sha256``, ``snapshot_id``, ``scope_manifest_hash``)."""
    path = Path(stand_manifest_path)
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert_no_secrets(raw)
    hosts_raw = raw.get("hosts") if isinstance(raw.get("hosts"), Mapping) else {}
    sandbox_raw = raw.get("sandbox_images") if isinstance(raw.get("sandbox_images"), Mapping) else {}
    top_scope_hash = str(raw.get("scope_manifest_hash") or "")

    target_hosts = (
        list(hosts)
        if hosts is not None
        else sorted(set(hosts_raw.keys()) | set(sandbox_raw.keys()))
    )
    identities: dict[str, dict[str, str]] = {}
    for host in target_hosts:
        h_meta = hosts_raw.get(host) if isinstance(hosts_raw.get(host), Mapping) else {}
        s_meta = sandbox_raw.get(host) if isinstance(sandbox_raw.get(host), Mapping) else {}
        vm_id = str(h_meta.get("vm_id") or s_meta.get("vm_id") or "")
        image_id = str(h_meta.get("image_id") or s_meta.get("image_id") or "")
        image_sha256 = str(h_meta.get("image_sha256") or s_meta.get("image_sha256") or "")
        snapshot_id = str(h_meta.get("snapshot_id") or s_meta.get("snapshot_id") or "")
        scope_hash = str(h_meta.get("scope_manifest_hash") or top_scope_hash or "")
        if vm_id or image_id or image_sha256 or snapshot_id:
            identities[host] = {
                "vm_id": vm_id,
                "image_id": image_id,
                "image_sha256": image_sha256,
                "snapshot_id": snapshot_id,
                "scope_manifest_hash": scope_hash,
            }
    return identities


def load_model_identity_from_stand_report(
    stand_report_path: Path | str = Path("models/inference/stand_reports/qwen38-27b.json"),
    *,
    profile: BuildProfile | None = None,
) -> dict[str, Any]:
    """Load verified live L40 model build identity from a Group I stand report."""
    path = Path(stand_report_path)
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert_no_secrets(raw)
    ident = raw.get("identity") if isinstance(raw.get("identity"), Mapping) else {}
    man_ident = ident.get("manifest_identity") if isinstance(ident.get("manifest_identity"), Mapping) else {}
    params = dict(man_ident.get("parameters") or {})
    params.pop("seed", None)
    verified_gguf = (
        ident.get("observed_ollama_blob_sha256")
        or ident.get("observed_ssh_gguf_sha256")
        or (man_ident.get("gguf_sha256") if man_ident.get("gguf_sha256_verified") else None)
    )
    return {
        "candidate_id": ident.get("candidate_id") or raw.get("candidate_id"),
        "name": ident.get("display_name") or (profile.display_name if profile else None) or raw.get("candidate_id"),
        "version": (
            (ident.get("api_show", {}).get("details", {}) or {}).get("quantization_level")
            or (profile.quantization if profile else None)
            or ident.get("gguf_commit")
        ),
        "model_tag": ident.get("model_tag") or raw.get("model_tag"),
        "runtime_tag_digest": ident.get("runtime_tag_digest") or man_ident.get("runtime_tag_digest"),
        "expected_gguf_sha256": ident.get("expected_gguf_sha256") or man_ident.get("expected_gguf_sha256"),
        "verified_gguf_sha256": verified_gguf,
        "gguf_sha256_verified": bool(ident.get("gguf_identity_ok") or man_ident.get("gguf_sha256_verified")),
        "modelfile_path": ident.get("modelfile_path") or man_ident.get("modelfile_path"),
        "modelfile_sha256": ident.get("modelfile_sha256") or man_ident.get("modelfile_sha256"),
        "ollama_version": ident.get("ollama_version") or man_ident.get("ollama_version"),
        "renderer_name": ident.get("actual_renderer") or man_ident.get("renderer_name"),
        "parser_name": ident.get("actual_parser") or man_ident.get("parser_name"),
        "sampling_params": params,
        "build_hash": ident.get("build_hash") or man_ident.get("build_hash"),
        "model_hash": man_ident.get("model_hash") or ident.get("build_hash"),
        "stand_report_run_id": raw.get("run_id"),
        "compatible": raw.get("compatible"),
    }


def normalize_model_manifest_block(
    *,
    build_identity: RunBuildIdentity | None = None,
    build_profile: BuildProfile | None = None,
    model_override: Mapping[str, Any] | None = None,
    verified_gguf_sha256: str | None = None,
) -> dict[str, Any]:
    """Assemble full E-F05 Inv 1 model build identity dict."""
    block: dict[str, Any] = {}
    if build_profile is not None:
        try:
            pid = build_profile.manifest_identity()
        except OSError:
            pid = {
                "candidate_id": build_profile.candidate_id,
                "display_name": build_profile.display_name,
                "model_tag": build_profile.model_tag,
                "quantization": build_profile.quantization,
                "ollama_version": build_profile.ollama_version,
                "renderer_name": build_profile.renderer_name,
                "parser_name": build_profile.parser_name,
                "expected_gguf_sha256": build_profile.expected_gguf_sha256,
                "modelfile_path": build_profile.modelfile_relpath,
                "modelfile_sha256": None,
                "runtime_tag_digest": build_profile.runtime_tag_digest,
                "parameters": {
                    "num_ctx": build_profile.num_ctx,
                    "num_predict": build_profile.num_predict,
                    "max_input_tokens": build_profile.max_input_tokens,
                    "temperature": build_profile.temperature,
                    "top_p": build_profile.top_p,
                    "top_k": build_profile.top_k,
                    "think": build_profile.think,
                    "truncate": build_profile.truncate,
                },
            }
        block.update(
            {
                "candidate_id": pid.get("candidate_id"),
                "name": pid.get("display_name") or build_profile.display_name,
                "version": pid.get("quantization") or build_profile.quantization,
                "model_tag": pid.get("model_tag"),
                "runtime_tag_digest": pid.get("runtime_tag_digest"),
                "expected_gguf_sha256": pid.get("expected_gguf_sha256"),
                "verified_gguf_sha256": None,
                "gguf_sha256_verified": False,
                "modelfile_path": pid.get("modelfile_path"),
                "modelfile_sha256": pid.get("modelfile_sha256"),
                "ollama_version": pid.get("ollama_version"),
                "renderer_name": pid.get("renderer_name"),
                "parser_name": pid.get("parser_name"),
                "sampling_params": dict(pid.get("parameters") or {}),
            }
        )

    if build_identity is not None:
        id_dict = build_identity.manifest_dict()
        params = dict(id_dict.get("parameters") or {})
        seed_val = params.pop("seed", id_dict.get("seed"))
        block.update(
            {
                "candidate_id": id_dict.get("candidate_id") or block.get("candidate_id"),
                "name": block.get("name") or id_dict.get("candidate_id") or id_dict.get("model_tag"),
                "version": block.get("version") or id_dict.get("model_tag"),
                "model_tag": id_dict.get("model_tag"),
                "runtime_tag_digest": id_dict.get("runtime_tag_digest") or block.get("runtime_tag_digest"),
                "expected_gguf_sha256": id_dict.get("expected_gguf_sha256") or id_dict.get("gguf_sha256"),
                "verified_gguf_sha256": (
                    id_dict.get("gguf_sha256") if id_dict.get("gguf_sha256_verified") else block.get("verified_gguf_sha256")
                ),
                "gguf_sha256_verified": bool(id_dict.get("gguf_sha256_verified")),
                "modelfile_path": id_dict.get("modelfile_path") or block.get("modelfile_path"),
                "modelfile_sha256": id_dict.get("modelfile_sha256"),
                "ollama_version": id_dict.get("ollama_version"),
                "renderer_name": id_dict.get("renderer_name") or block.get("renderer_name"),
                "parser_name": id_dict.get("parser_name") or block.get("parser_name"),
                "sampling_params": params,
                "seed": seed_val,
                "build_hash": id_dict.get("build_hash"),
                "model_hash": id_dict.get("model_hash"),
            }
        )

    if model_override is not None:
        for k, v in model_override.items():
            if v is not None:
                if k == "sampling_params" and isinstance(v, Mapping):
                    merged_p = dict(block.get("sampling_params") or {})
                    merged_p.update(dict(v))
                    block["sampling_params"] = merged_p
                else:
                    block[k] = v

    if verified_gguf_sha256 is not None:
        block["verified_gguf_sha256"] = verified_gguf_sha256
        block["gguf_sha256_verified"] = True

    if "parameters" not in block and isinstance(block.get("sampling_params"), Mapping):
        block["parameters"] = dict(block["sampling_params"])
    elif "sampling_params" not in block and isinstance(block.get("parameters"), Mapping):
        block["sampling_params"] = dict(block["parameters"])

    return block


def build_reproducible_manifest(
    *,
    run_id: str,
    portion: str,
    modes: Sequence[str],
    selected_leaves: Sequence[Mapping[str, Any]],
    variants: Sequence[str] = (),
    repeats: int = 1,
    seeds: Mapping[str, Mapping[str, int]] | None = None,
    seed_scheme: str = "sha256_u31(test_id\\x00repeat)",
    methodology_version: str = METHODOLOGY_VERSION,
    dataset_version: str = EVAL_FORMAT_VERSION,
    dataset_hash: str,
    role_prompt_hashes: Mapping[str, str],
    model: Mapping[str, Any] | None = None,
    build_identity: RunBuildIdentity | None = None,
    build_profile: BuildProfile | None = None,
    judge_config: JudgeManifestConfig | Mapping[str, Any] | None = None,
    sandbox_images: Mapping[str, Mapping[str, str]] | None = None,
    exclusions: Sequence[Mapping[str, Any]] = (),
    label: str = "baseline",
    gpu_hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    created_at: str | None = None,
    prompt_candidate: str | None = None,
    handle_variant: str | None = None,
    slice_name: str | None = None,
    repeat_schedule_spec: RepeatScheduleSpec | None = None,
) -> dict[str, Any]:
    """Assemble complete, secret-free ``runs/<id>/manifest.json`` per E-F05 Inv 1 & RD-001/RD-003."""
    model_block = normalize_model_manifest_block(
        build_identity=build_identity,
        build_profile=build_profile,
        model_override=model,
    )

    if isinstance(judge_config, JudgeManifestConfig):
        judge_block = judge_config.to_dict()
    elif isinstance(judge_config, Mapping):
        raw_flags = tuple(str(f) for f in judge_config.get("execution_flags") or JUDGE_REQUIRED_FLAGS)
        judge_block = {
            "provider": str(judge_config.get("provider") or JUDGE_PROVIDER),
            "codex_cli_version": judge_config.get("codex_cli_version"),
            "baseline_codex_cli_version": str(
                judge_config.get("baseline_codex_cli_version") or JUDGE_BASELINE_CLI_VERSION
            ),
            "model": str(judge_config.get("model") or JUDGE_MODEL),
            "model_reasoning_effort": str(
                judge_config.get("model_reasoning_effort") or JUDGE_REASONING_EFFORT
            ),
            "execution_flags": list(raw_flags),
            "normalized_flags": list(
                judge_config.get("normalized_flags") or normalize_execution_flags(raw_flags)
            ),
            "instruction_sha256": str(
                judge_config.get("instruction_sha256") or hash_judge_instruction()
            ),
            "rubric_hashes": dict(
                sorted(
                    (judge_config.get("rubric_hashes") or all_rubric_hashes()).items()
                )
            ),
        }
    else:
        judge_block = JudgeManifestConfig().to_dict()

    norm_prompts = _normalize_role_prompt_hashes(role_prompt_hashes)
    norm_modes = list(dict.fromkeys(str(m) for m in modes)) if modes else ["all"]
    norm_leaves = [dict(leaf) for leaf in selected_leaves]
    hash_by_tid = {
        str(leaf["test_id"]): str(leaf["test_hash"])
        for leaf in norm_leaves
        if leaf.get("test_id") and leaf.get("test_hash")
    }

    norm_seeds: dict[str, dict[str, int]] = {}
    if seeds is not None:
        for tid, rep_map in sorted(seeds.items()):
            tid_str = str(tid)
            norm_rep_map = {
                str(r): int(s) for r, s in sorted(rep_map.items(), key=lambda kv: int(kv[0]))
            }
            seed_key = tid_str
            try:
                assert_no_secrets({tid_str: None}, path="$.seeds_key_check")
            except Exception:  # noqa: BLE001
                seed_key = f"hash:{hash_by_tid.get(tid_str) or hashlib.sha256(tid_str.encode('utf-8')).hexdigest()}"
                for leaf in norm_leaves:
                    if str(leaf.get("test_id")) == tid_str:
                        leaf["seeds"] = dict(norm_rep_map)
            norm_seeds[seed_key] = norm_rep_map

    norm_images = (
        {
            str(host): {str(k): str(v) for k, v in sorted(meta.items())}
            for host, meta in sorted(sandbox_images.items())
        }
        if sandbox_images is not None
        else {}
    )

    cleaned_prompt_cand = str(prompt_candidate).strip() if prompt_candidate is not None else ""
    eff_prompt_cand = (
        "baseline"
        if cleaned_prompt_cand.lower() in ("", "default", "baseline")
        else cleaned_prompt_cand
    )
    cleaned_handle_var = str(handle_variant).strip() if handle_variant is not None else ""
    eff_handle_var = (
        None
        if cleaned_handle_var.lower() in ("", "default", "baseline")
        else cleaned_handle_var
    )

    selection_block: dict[str, Any] = {
        "portion": str(portion),
        "modes": norm_modes,
        "mode": norm_modes[0] if len(norm_modes) == 1 else "all",
        "variants": [str(v) for v in variants],
        "repeats": int(repeats),
        "selected_leaves": norm_leaves,
        "exclusions": [dict(e) for e in exclusions],
    }
    if slice_name:
        selection_block["slice_name"] = str(slice_name)

    manifest: dict[str, Any] = {
        "run_id": str(run_id),
        "created_at": created_at or datetime.now(UTC).isoformat(),
        "label": str(label),
        "methodology_version": str(methodology_version),
        "dataset_version": str(dataset_version),
        "dataset_hash": str(dataset_hash),
        "selection": selection_block,
        "seed_scheme": str(seed_scheme),
        "seeds": norm_seeds,
        "prompt_candidate": eff_prompt_cand,
        "role_prompt_hashes": norm_prompts,
        "prompt_hashes": dict(norm_prompts),
        "model": model_block,
        "sandbox_images": norm_images,
        "judge": judge_block,
        "pricing": {
            "gpu_hourly_rate_usd": float(gpu_hourly_rate_usd) if gpu_hourly_rate_usd is not None else None,
            "currency": "USD",
            "rate_source": "RD-003",
        },
    }
    if eff_handle_var is not None:
        manifest["handle_variant"] = eff_handle_var
    if slice_name:
        manifest["slice_name"] = str(slice_name)
    if repeat_schedule_spec is not None:
        for leaf in norm_leaves:
            tid_val = str(leaf.get("test_id") or "")
            if tid_val in repeat_schedule_spec.repeats_by_test_id:
                leaf["planned_repeats"] = int(repeat_schedule_spec.repeats_by_test_id[tid_val])
        manifest.update(
            repeat_schedule_spec.to_manifest_fields(
                test_hashes=hash_by_tid,
                escape_secret_keys=True,
            )
        )
    assert_no_secrets(manifest, path="$.manifest")
    return manifest


@dataclass(frozen=True)
class ManifestValidationReport:
    """Validation verdict for ``runs/<id>/manifest.json`` against E-F05 Inv 1."""

    ok: bool
    missing_fields: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_reproducible_manifest(
    manifest: Mapping[str, Any],
    *,
    require_sandbox_images: bool = False,
    require_live_model_digest: bool = False,
) -> ManifestValidationReport:
    """Validate that ``manifest`` contains all required E-F05 Inv 1 fields and zero secrets."""
    missing: list[str] = []
    errors: list[str] = []

    try:
        assert_no_secrets(manifest, path="$.manifest")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"secret_leakage: {exc}")

    for top_key in (
        "run_id",
        "methodology_version",
        "dataset_version",
        "dataset_hash",
        "selection",
        "seed_scheme",
        "seeds",
        "role_prompt_hashes",
        "model",
        "judge",
    ):
        if top_key not in manifest or manifest.get(top_key) in (None, ""):
            missing.append(top_key)

    selection = manifest.get("selection")
    if isinstance(selection, Mapping):
        for skey in ("portion", "repeats", "selected_leaves"):
            if skey not in selection or selection.get(skey) is None:
                missing.append(f"selection.{skey}")
        if not selection.get("modes") and not selection.get("mode"):
            missing.append("selection.modes")
    else:
        errors.append("selection must be an object")

    prompts = manifest.get("role_prompt_hashes")
    if isinstance(prompts, Mapping):
        norm_p = _normalize_role_prompt_hashes(prompts)
        for role in CANONICAL_ROLE_PROMPT_KEYS:
            if not norm_p.get(role):
                missing.append(f"role_prompt_hashes.{role}")
    else:
        errors.append("role_prompt_hashes must be an object")

    model = manifest.get("model")
    if isinstance(model, Mapping):
        for mkey in (
            "name",
            "version",
            "modelfile_sha256",
            "ollama_version",
            "sampling_params",
        ):
            if not model.get(mkey):
                missing.append(f"model.{mkey}")
        if not model.get("expected_gguf_sha256") and not model.get("verified_gguf_sha256"):
            missing.append("model.expected_gguf_sha256")
        if require_live_model_digest and not model.get("runtime_tag_digest"):
            missing.append("model.runtime_tag_digest")
    else:
        errors.append("model must be an object")

    judge = manifest.get("judge")
    if isinstance(judge, Mapping):
        for jkey in (
            "provider",
            "codex_cli_version",
            "model",
            "model_reasoning_effort",
            "execution_flags",
            "instruction_sha256",
            "rubric_hashes",
        ):
            val = judge.get(jkey)
            if val is None or val == "" or val == [] or val == {}:
                missing.append(f"judge.{jkey}")
    else:
        errors.append("judge must be an object")

    images = manifest.get("sandbox_images")
    if require_sandbox_images:
        if not isinstance(images, Mapping) or not images:
            missing.append("sandbox_images")
        else:
            for host, meta in images.items():
                if not isinstance(meta, Mapping):
                    errors.append(f"sandbox_images.{host} must be an object")
                    continue
                for ikey in ("vm_id", "image_id", "image_sha256", "snapshot_id", "scope_manifest_hash"):
                    if not meta.get(ikey):
                        missing.append(f"sandbox_images.{host}.{ikey}")

    return ManifestValidationReport(
        ok=not missing and not errors,
        missing_fields=tuple(sorted(set(missing))),
        errors=tuple(errors),
    )


def manifest_to_u_p3_identity(
    manifest: Mapping[str, Any],
    *,
    test_id: str,
    test_hash: str,
    variant: str,
    repeat: int,
    seed: int | None = None,
    tact: int | None = None,
    scenario_code: str | None = None,
    mode: Literal["node-isolate", "e2e", "system", "chain"] | None = None,
) -> ManifestIdentity:
    """Convert an E16 ``manifest.json`` dict into a real U-P3 ``ManifestIdentity`` for bundle export."""
    model = manifest.get("model") if isinstance(manifest.get("model"), Mapping) else {}
    prompts = _normalize_role_prompt_hashes(
        manifest.get("role_prompt_hashes")
        if isinstance(manifest.get("role_prompt_hashes"), Mapping)
        else {}
    )
    gguf_raw = model.get("verified_gguf_sha256") or model.get("expected_gguf_sha256")
    gguf_valid = str(gguf_raw) if isinstance(gguf_raw, str) and len(gguf_raw) == 64 else None
    build = BuildIdentity(
        ollama_version=str(model.get("ollama_version") or "0.40.21"),
        model_name=str(model.get("model_tag") or model.get("name") or "unknown-model"),
        model_version=str(model.get("version")) if model.get("version") is not None else None,
        model_digest=str(model.get("runtime_tag_digest") or model.get("build_hash") or "unverified-digest"),
        gguf_sha256=gguf_valid,
        modelfile_hash=str(model.get("modelfile_sha256") or ("0" * 64)),
        prompt_hashes=prompts or {"orchestrator": "0" * 64},
        dataset_version=str(manifest.get("dataset_version") or EVAL_FORMAT_VERSION),
        dataset_hash=str(manifest.get("dataset_hash") or ("0" * 64)),
        sampling_params=dict(model.get("sampling_params") or model.get("parameters") or {}),
        sandbox_images={
            str(h): {str(k): str(v) for k, v in m.items()}
            for h, m in (manifest.get("sandbox_images") or {}).items()
            if isinstance(m, Mapping)
        },
        judge_config=dict(manifest.get("judge") or {}) or None,
    )
    portion = (manifest.get("selection") or {}).get("portion")
    return ManifestIdentity(
        run_id=str(manifest.get("run_id") or "eval-run"),
        test_id=test_id,
        test_hash=test_hash,
        variant=variant,
        repeat=repeat,
        tact=tact,
        seed=seed,
        scenario_code=scenario_code,
        portion=str(portion) if portion is not None else None,
        mode=mode,
        build=build,
    )


# ---------------------------------------------------------------------------
# 2. Scope Completeness & Idempotent Observations Ingestion (F05-T01, F05-T02)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScopeCompletenessProof:
    """Completeness verification for one ``(scope_kind, scope_id)`` range."""

    scope_kind: str
    scope_id: str
    complete: bool
    start_confirmed: bool
    terminal_confirmed: bool
    range_extraction_confirmed: bool
    first_seq: int | None
    last_seq: int | None
    first_event_id: str | None
    last_event_id: str | None
    terminal_event_kind: str | None
    event_count: int
    missing_seqs: tuple[int, ...] = ()
    duplicate_seqs: tuple[int, ...] = ()
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["missing_seqs"] = list(self.missing_seqs)
        out["duplicate_seqs"] = list(self.duplicate_seqs)
        return out


def verify_scope_completeness(
    scope_kind: str,
    scope_id: str,
    events: Sequence[NormalizedEvent | StoredJournalEvent | Mapping[str, Any]],
    *,
    expected_start_seq: int = 1,
    expected_end_seq: int | None = None,
    expected_event_count: int | None = None,
    expected_terminal_kind: str | None = None,
    range_extraction_confirmed: bool | None = None,
    extraction_complete: bool | None = None,
    declared_complete: bool | None = None,
    declared_reason: str | None = None,
) -> ScopeCompletenessProof:
    """Verify start, terminal event, raw ``event_id``/``seq``, and contiguous ``seq`` range completeness.

    Hardened per ``O-07`` 07.3 / ``O-07-T03``:
    - Inspects original raw ``event_id`` and ``seq`` BEFORE any normalization (never fabricates
      missing IDs or sequence positions).
    - Requires explicit extraction confirmation (``extraction_complete=True`` or
      ``range_extraction_confirmed=True``); absence of confirmation marks ``complete=False`` even
      when ``session.closed`` is present.
    - The mere presence of ``session.closed`` NEVER proves completeness when raw IDs/``seq`` are
      missing, ``seq`` has gaps, ``first_seq != expected_start_seq``, count mismatches, or
      extraction confirmation is absent.
    """
    # Resolve explicit extraction confirmation before examining events.
    extraction_reasons: list[str] = []
    if extraction_complete is False:
        extraction_reasons.append("extraction_complete_unconfirmed")
    if range_extraction_confirmed is False:
        extraction_reasons.append("range_extraction_unconfirmed")
    if extraction_complete is None and range_extraction_confirmed is None:
        extraction_reasons.append("missing_extraction_complete_confirmation")
    eff_range_confirmed = (
        (extraction_complete is True and range_extraction_confirmed is not False)
        or (extraction_complete is None and range_extraction_confirmed is True)
    )

    # Check original raw event_id & seq BEFORE any normalization!
    missing_raw_event_id_count = 0
    missing_raw_seq_count = 0
    norm_events: list[NormalizedEvent] = []
    has_raw_terminal = False
    raw_terminal_kind: str | None = None

    for raw in events:
        if isinstance(raw, NormalizedEvent):
            if raw.scope_kind != scope_kind or raw.scope_id != scope_id:
                continue
            if not isinstance(raw.event_id, str) or not raw.event_id.strip():
                missing_raw_event_id_count += 1
                if expected_terminal_kind is not None and raw.kind == expected_terminal_kind:
                    has_raw_terminal = True
                    raw_terminal_kind = raw.kind
                continue
            if type(raw.seq) is not int or raw.seq < 1:
                missing_raw_seq_count += 1
                if expected_terminal_kind is not None and raw.kind == expected_terminal_kind:
                    has_raw_terminal = True
                    raw_terminal_kind = raw.kind
                continue
            norm_events.append(raw)
        elif isinstance(raw, StoredJournalEvent):
            if raw.scope_kind != scope_kind or raw.scope_id != scope_id:
                continue
            if not isinstance(raw.event_id, str) or not raw.event_id.strip():
                missing_raw_event_id_count += 1
                if expected_terminal_kind is not None and raw.kind == expected_terminal_kind:
                    has_raw_terminal = True
                    raw_terminal_kind = raw.kind
                continue
            if type(raw.seq) is not int or raw.seq < 1:
                missing_raw_seq_count += 1
                if expected_terminal_kind is not None and raw.kind == expected_terminal_kind:
                    has_raw_terminal = True
                    raw_terminal_kind = raw.kind
                continue
            norm_events.append(
                NormalizedEvent(
                    event_id=raw.event_id,
                    scope_kind=raw.scope_kind,
                    scope_id=raw.scope_id,
                    seq=raw.seq,
                    kind=raw.kind,
                    role=raw.role,
                    turn_id=raw.turn_id,
                    run_id=raw.run_id,
                    call_id=raw.call_id,
                    parent_call_id=raw.parent_call_id,
                    model_call_id=raw.model_call_id,
                    attempt_no=raw.attempt_no,
                    server_id=raw.server_id,
                    is_fixture=bool(raw.is_fixture),
                    fixture_ref=raw.fixture_ref,
                    ts=raw.ts,
                    observed_at_utc=getattr(raw, "observed_at_utc", None)
                    or (raw.payload.get("observed_at_utc") if isinstance(raw.payload, Mapping) else None),
                    payload=dict(raw.payload),
                )
            )
        elif isinstance(raw, Mapping):
            raw_sk = str(raw.get("scope_kind") or scope_kind)
            raw_sid = str(raw.get("scope_id") or raw.get("session_id") or scope_id)
            if raw_sk != scope_kind or raw_sid != scope_id:
                continue
            raw_kind = str(raw.get("kind") or "")
            if expected_terminal_kind is not None and raw_kind == expected_terminal_kind:
                has_raw_terminal = True
                raw_terminal_kind = raw_kind

            raw_eid = raw.get("event_id")
            eid_valid = isinstance(raw_eid, str) and bool(raw_eid.strip())
            if not eid_valid:
                missing_raw_event_id_count += 1

            raw_seq = raw.get("seq")
            seq_valid = type(raw_seq) is int and raw_seq >= 1
            if not seq_valid:
                missing_raw_seq_count += 1

            if not eid_valid or not seq_valid:
                # Never fabricate event_id or seq when raw metadata is missing!
                continue

            payload = raw.get("payload")
            payload_dict = dict(payload) if isinstance(payload, Mapping) else {}
            raw_obs_utc = raw.get("observed_at_utc")
            if raw_obs_utc is None:
                raw_obs_utc = payload_dict.get("observed_at_utc")
            norm_events.append(
                NormalizedEvent(
                    event_id=raw_eid.strip(),
                    scope_kind=raw_sk,
                    scope_id=raw_sid,
                    seq=raw_seq,
                    kind=raw_kind,
                    role=raw.get("role"),
                    turn_id=raw.get("turn_id"),
                    run_id=raw.get("run_id"),
                    call_id=raw.get("call_id"),
                    parent_call_id=raw.get("parent_call_id"),
                    model_call_id=raw.get("model_call_id"),
                    attempt_no=raw.get("attempt_no"),
                    server_id=raw.get("server_id"),
                    is_fixture=bool(raw.get("is_fixture", False)),
                    fixture_ref=raw.get("fixture_ref"),
                    ts=raw.get("ts"),
                    observed_at_utc=str(raw_obs_utc)
                    if isinstance(raw_obs_utc, str) and raw_obs_utc.strip()
                    else None,
                    payload=payload_dict,
                )
            )
        else:
            continue

    # Collapse exact identical duplicate event deliveries before checking seq contiguity.
    seen_sigs: dict[str, str] = {}
    unique: list[NormalizedEvent] = []
    for ev in norm_events:
        sig = _canonical_json(
            {
                "scope_kind": ev.scope_kind,
                "scope_id": ev.scope_id,
                "seq": ev.seq,
                "kind": ev.kind,
                "payload": ev.payload,
            }
        )
        if ev.event_id in seen_sigs and seen_sigs[ev.event_id] == sig:
            continue
        seen_sigs[ev.event_id] = sig
        unique.append(ev)

    unique.sort(key=lambda e: (e.seq, e.event_id))

    if not unique:
        empty_reasons: list[str] = []
        if declared_reason:
            empty_reasons.append(declared_reason)
        if missing_raw_event_id_count > 0:
            empty_reasons.append(f"missing_raw_event_id:count={missing_raw_event_id_count}")
        if missing_raw_seq_count > 0:
            empty_reasons.append(f"missing_raw_seq:count={missing_raw_seq_count}")
        empty_reasons.extend(extraction_reasons)
        if not empty_reasons:
            empty_reasons.append("empty_scope_no_events")
        return ScopeCompletenessProof(
            scope_kind=scope_kind,
            scope_id=scope_id,
            complete=False,
            start_confirmed=False,
            terminal_confirmed=has_raw_terminal if expected_terminal_kind is not None else False,
            range_extraction_confirmed=eff_range_confirmed,
            first_seq=None,
            last_seq=None,
            first_event_id=None,
            last_event_id=None,
            terminal_event_kind=raw_terminal_kind,
            event_count=0,
            missing_seqs=tuple(range(expected_start_seq, expected_end_seq + 1))
            if expected_end_seq is not None and expected_end_seq >= expected_start_seq
            else (),
            duplicate_seqs=(),
            reason="; ".join(empty_reasons),
        )

    seq_counts: dict[int, int] = defaultdict(int)
    for ev in unique:
        seq_counts[ev.seq] += 1
    dup_seqs = tuple(sorted(s for s, c in seq_counts.items() if c > 1))

    first_ev = unique[0]
    last_ev = unique[-1]
    target_end = max(
        last_ev.seq,
        expected_end_seq if expected_end_seq is not None else 0,
    )
    missing = tuple(sorted(set(range(expected_start_seq, target_end + 1)) - set(seq_counts.keys())))

    start_confirmed = first_ev.seq == expected_start_seq
    terminal_confirmed = True
    if expected_terminal_kind is not None:
        terminal_confirmed = has_raw_terminal or any(e.kind == expected_terminal_kind for e in unique)

    reasons: list[str] = []
    if declared_complete is False:
        reasons.append(declared_reason or "declared_incomplete_scope")
    if missing_raw_event_id_count > 0:
        reasons.append(f"missing_raw_event_id:count={missing_raw_event_id_count}")
    if missing_raw_seq_count > 0:
        reasons.append(f"missing_raw_seq:count={missing_raw_seq_count}")
    reasons.extend(extraction_reasons)
    if not start_confirmed:
        reasons.append(f"start_seq_mismatch:first_seq={first_ev.seq}!=expected={expected_start_seq}")
    if missing:
        reasons.append(f"missing_seq_numbers:{list(missing)}")
    if dup_seqs:
        reasons.append(f"duplicate_seq_numbers:{list(dup_seqs)}")
    if expected_event_count is not None and len(unique) != expected_event_count:
        reasons.append(f"event_count_mismatch:{len(unique)}!={expected_event_count}")
    if not terminal_confirmed:
        reasons.append(f"missing_expected_terminal:{expected_terminal_kind}")

    complete = (
        declared_complete is not False
        and missing_raw_event_id_count == 0
        and missing_raw_seq_count == 0
        and eff_range_confirmed
        and start_confirmed
        and terminal_confirmed
        and not missing
        and not dup_seqs
        and (expected_event_count is None or len(unique) == expected_event_count)
    )
    return ScopeCompletenessProof(
        scope_kind=scope_kind,
        scope_id=scope_id,
        complete=complete,
        start_confirmed=start_confirmed,
        terminal_confirmed=terminal_confirmed,
        range_extraction_confirmed=eff_range_confirmed,
        first_seq=first_ev.seq,
        last_seq=last_ev.seq,
        first_event_id=first_ev.event_id,
        last_event_id=last_ev.event_id,
        terminal_event_kind=last_ev.kind,
        event_count=len(unique),
        missing_seqs=missing,
        duplicate_seqs=dup_seqs,
        reason="; ".join(reasons) if reasons else None,
    )


def proof_from_u_p3_scope(sc: ScopeCompleteness) -> ScopeCompletenessProof:
    """Convert a real U-P3 ``ScopeCompleteness`` into ``ScopeCompletenessProof``."""
    return ScopeCompletenessProof(
        scope_kind=sc.scope_kind,
        scope_id=sc.scope_id,
        complete=sc.extraction_complete,
        start_confirmed=sc.first_seq == sc.expected_seq_start,
        terminal_confirmed=sc.terminal_confirmed,
        range_extraction_confirmed=not sc.has_gaps,
        first_seq=sc.first_seq,
        last_seq=sc.last_seq,
        first_event_id=sc.first_event_id,
        last_event_id=sc.last_event_id,
        terminal_event_kind=sc.terminal_kind,
        event_count=sc.event_count,
        missing_seqs=sc.missing_seqs,
        duplicate_seqs=sc.duplicate_seqs,
        reason=sc.incomplete_reason,
    )


def export_and_verify_observations_bundle(
    store: JournalStore,
    *,
    scope_keys: Sequence[tuple[str, str]],
    manifest: ManifestIdentity,
    expected_terminal_kinds: Mapping[tuple[str, str], str] | None = None,
    output_dir: Path | str | None = None,
) -> tuple[ObservationsBundle, dict[tuple[str, str], ScopeCompletenessProof]]:
    """Export pre-cleanup observations via real U-P3 ``export_observations_bundle`` and return proofs."""
    bundle = export_observations_bundle(
        store,
        scope_keys=scope_keys,
        manifest=manifest,
        expected_terminal_kinds=expected_terminal_kinds,
        output_dir=output_dir,
    )
    proofs = {sk: proof_from_u_p3_scope(sc) for sk, sc in bundle.scopes.items()}
    return bundle, proofs


@dataclass(frozen=True)
class ObservationConflict:
    """Detected integrity violation (conflicting payload/outcome or foreign-session event ref)."""

    kind: Literal[
        "event_id_payload_conflict",
        "conflicting_metric_outcome",
        "foreign_session_event_reference",
        "incomplete_scope",
        "invalid_judge_verdict",
    ]
    key: str
    detail: str
    affected_metrics: tuple[str, ...] = ()
    affected_test_id: str | None = None
    affected_variant: str | None = None
    affected_repeat: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class IngestedMetricCheck:
    """Normalized atomic metric observation with full provenance, judge verdict, and fixture metadata."""

    test_id: str
    test_hash: str | None
    variant: str
    repeat: int
    metric: str
    status: OutcomeStatus
    reason: str | None = None
    turn: int | None = None
    kind: str = "node-isolate"
    slice_key: str | None = None
    seed: int | None = None
    session_id: str | None = None
    event_id: str | None = None
    fact_source: str | None = None
    input_ref: Any = None
    is_diagnostic: bool = False
    is_e2e_diagnostic_link: bool = False
    is_fixture: bool = False
    fixture_source: str | None = None
    judge_record: dict[str, Any] | None = None
    rubric_hash: str | None = None

    def to_metric_observation(self) -> MetricObservation:
        return MetricObservation(
            test_id=self.test_id,
            test_hash=self.test_hash,
            variant=self.variant,
            repeat=self.repeat,
            metric=self.metric,
            status=self.status,
            reason=self.reason,
            kind=self.kind,
            slice_key=self.slice_key,
            is_diagnostic=self.is_diagnostic,
            is_e2e_diagnostic_link=self.is_e2e_diagnostic_link,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class IngestedObservations:
    """Idempotent, integrity-checked view over persisted observations & journal events."""

    events: list[NormalizedEvent] = field(default_factory=list)
    events_by_id: dict[str, NormalizedEvent] = field(default_factory=dict)
    events_by_record: list[tuple[dict[str, Any], list[NormalizedEvent]]] = field(default_factory=list)
    metric_checks: list[IngestedMetricCheck] = field(default_factory=list)
    system_outcomes: list[SystemOutcomeRecord] = field(default_factory=list)
    chain_reports: list[ChainReportRecord] = field(default_factory=list)
    scope_proofs: dict[tuple[str, str], ScopeCompletenessProof] = field(default_factory=dict)
    conflicts: list[ObservationConflict] = field(default_factory=list)
    duplicate_events_collapsed: int = 0
    duplicate_observations_collapsed: int = 0
    judge_calls: int = 0
    raw_records: list[dict[str, Any]] = field(default_factory=list)

    @property
    def incomplete_scopes(self) -> dict[tuple[str, str], ScopeCompletenessProof]:
        return {k: v for k, v in self.scope_proofs.items() if not v.complete}

    @property
    def all_scopes_complete(self) -> bool:
        return bool(self.scope_proofs) and all(v.complete for v in self.scope_proofs.values())


def _revalidate_judge_payload(
    metric: str,
    judge_payload: Mapping[str, Any],
    *,
    pinned_instruction_hash: str | None = None,
    pinned_rubric_hashes: Mapping[str, str] | None = None,
    pinned_criteria: Mapping[str, str] | None = None,
) -> tuple[OutcomeStatus | None, str | None]:
    """Re-validate persisted judge verdict criteria against pinned instruction, rubric hash & criteria (O-06 06.5).

    NEVER trusts a verdict payload's own shrunk ``expected_criteria`` over pinned rubric/scenario definitions!
    """
    if not isinstance(judge_payload, Mapping):
        return None, None

    # 1. Verify instruction hash when present on verdict payload against pinned instruction hash.
    expected_inst_hash = pinned_instruction_hash or hash_judge_instruction()
    obs_inst_hash = judge_payload.get("instruction_hash") or judge_payload.get("instruction_sha256")
    if (
        obs_inst_hash is not None
        and str(obs_inst_hash).strip()
        and str(obs_inst_hash).strip() != str(expected_inst_hash).strip()
    ):
        return (
            "incomplete",
            (
                f"invalid_judge_response: instruction_hash_mismatch "
                f"(expected={expected_inst_hash}, observed={obs_inst_hash})"
            ),
        )

    rubric_name = str(judge_payload.get("rubric") or metric)

    # 2. Resolve authoritative pinned criteria FIRST (never trusting verdict's shrunk expected_criteria!).
    authoritative_criteria: dict[str, str] | None = None
    if pinned_criteria is not None and len(pinned_criteria) > 0:
        authoritative_criteria = {str(k): str(v) for k, v in pinned_criteria.items()}
    elif rubric_name in ALL_RUBRICS:
        authoritative_criteria = dict(ALL_RUBRICS[rubric_name])
    elif metric in ALL_RUBRICS:
        authoritative_criteria = dict(ALL_RUBRICS[metric])

    payload_exp_raw = judge_payload.get("expected_criteria")
    payload_exp_criteria: dict[str, str] | None = (
        {str(k): str(v) for k, v in payload_exp_raw.items()}
        if isinstance(payload_exp_raw, Mapping) and payload_exp_raw
        else None
    )

    expected_criteria = authoritative_criteria if authoritative_criteria is not None else payload_exp_criteria

    # 3. Verify rubric_hash against pinned rubric hashes / canonical rubric definition.
    expected_rubric_hash: str | None = None
    if pinned_rubric_hashes is not None:
        if pinned_rubric_hashes.get(rubric_name):
            expected_rubric_hash = str(pinned_rubric_hashes[rubric_name])
        elif pinned_rubric_hashes.get(metric):
            expected_rubric_hash = str(pinned_rubric_hashes[metric])
    if expected_rubric_hash is None and authoritative_criteria is not None:
        expected_rubric_hash = hash_rubric(authoritative_criteria)
    elif expected_rubric_hash is None and rubric_name in ALL_RUBRICS:
        expected_rubric_hash = hash_rubric(rubric_name)

    obs_rubric_hash = judge_payload.get("rubric_hash")
    if (
        obs_rubric_hash is not None
        and str(obs_rubric_hash).strip()
        and expected_rubric_hash is not None
        and str(obs_rubric_hash).strip() != str(expected_rubric_hash).strip()
    ):
        return (
            "incomplete",
            (
                f"invalid_judge_response: rubric_hash_mismatch "
                f"(rubric={rubric_name}, expected={expected_rubric_hash}, observed={obs_rubric_hash})"
            ),
        )

    # Detect tampered/shrunk nested expected_criteria list relative to authoritative pinned definition!
    if authoritative_criteria is not None and payload_exp_criteria is not None:
        pinned_keys = set(authoritative_criteria.keys())
        payload_keys = set(payload_exp_criteria.keys())
        missing_in_nested = sorted(
            pinned_keys - payload_keys,
            key=lambda x: int(x) if x.isdigit() else 999999,
        )
        if missing_in_nested:
            return (
                "incomplete",
                (
                    f"invalid_judge_response: missing_pinned_criterion "
                    f"(rubric={rubric_name}, missing_expected_criteria={missing_in_nested})"
                ),
            )

    raw_criteria = judge_payload.get("criteria")
    if expected_criteria is None:
        return None, None

    # If judge was unavailable, keep incomplete.
    if judge_payload.get("error_kind") in ("judge_unavailable", "invalid_judge_response"):
        return "incomplete", str(judge_payload.get("reason") or judge_payload.get("error_kind"))

    if not isinstance(raw_criteria, list):
        return "incomplete", "invalid_judge_response: missing criteria list"

    verdict_word = judge_payload.get("verdict")
    if verdict_word is None:
        st = judge_payload.get("status")
        if st == "pass":
            verdict_word = "зачёт"
        elif st == "fail":
            verdict_word = "незачёт"

    # Build payload compatible with validate_judge_verdict.
    crit_entries: list[dict[str, Any]] = []
    for item in raw_criteria:
        if not isinstance(item, Mapping):
            return "incomplete", "invalid_judge_response: criterion item is not an object"
        num = item.get("number")
        met = item.get("met") if "met" in item else item.get("decision", item.get("result", item.get("verdict")))
        basis = item.get("basis")
        crit_entries.append({"number": num, "met": met, "basis": basis})

    validated = validate_judge_verdict(
        rubric=rubric_name,
        expected_criteria=expected_criteria,
        raw_criteria=crit_entries,
        raw_summary=verdict_word,
    )
    if (
        validated.status == "incomplete"
        and validated.reason
        and "missing_pinned_criterion" not in validated.reason
        and "missing" in validated.reason.lower()
    ):
        return "incomplete", f"invalid_judge_response: missing_pinned_criterion ({validated.reason})"
    return validated.status, validated.reason


def _is_pos_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _resolve_chain_judge_turn(
    *,
    chain_id: str,
    metric: str,
    explicit_turn: Any = None,
    fallback_last_turn: int = 1,
) -> int:
    """Resolve 1-based turn index for a chain judge task/verdict (explicit first, then canonical fallback)."""
    if _is_pos_int(explicit_turn):
        return int(explicit_turn)
    mapped = CHAIN_JUDGE_TURN_FALLBACK.get((chain_id, metric))
    if mapped is not None:
        return mapped
    m_colon = _CHAIN_METRIC_COLON_TURN_RE.search(metric)
    if m_colon is not None:
        parsed = int(m_colon.group(1))
        if parsed >= 1:
            return parsed
    m_prefix = _CHAIN_METRIC_PREFIX_TURN_RE.match(metric)
    if m_prefix is not None:
        parsed = int(m_prefix.group(1))
        if parsed >= 1:
            return parsed
    return max(1, int(fallback_last_turn))


def _extract_judge_verdict_status(
    metric: str,
    payload: Mapping[str, Any],
    *,
    pinned_instruction_hash: str | None = None,
    pinned_rubric_hashes: Mapping[str, str] | None = None,
    pinned_criteria: Mapping[str, str] | None = None,
) -> OutcomeStatus:
    """Resolve ``pass | fail | incomplete`` from a persisted judge verdict mapping."""
    if payload.get("error_kind") in ("judge_unavailable", "invalid_judge_response"):
        return "incomplete"
    if (
        "criteria" in payload
        or "rubric_hash" in payload
        or "instruction_hash" in payload
        or "instruction_sha256" in payload
    ):
        reval_st, _ = _revalidate_judge_payload(
            metric,
            payload,
            pinned_instruction_hash=pinned_instruction_hash,
            pinned_rubric_hashes=pinned_rubric_hashes,
            pinned_criteria=pinned_criteria,
        )
        if reval_st is not None:
            return reval_st
    raw_st = payload.get("status")
    if raw_st in ("pass", "fail", "incomplete"):
        return raw_st
    return "incomplete"


def _is_reconciled_non_rb_divergence(div: Any) -> bool:
    """Return True when ``first_divergence`` represents a judge/pending/scope divergence rather than RB fail."""
    if not isinstance(div, str):
        return False
    return (
        ":judge_fail:" in div
        or ":judge_incomplete:" in div
        or ":pending_judge:" in div
        or div.endswith(":unexecuted")
        or div.startswith("incomplete_scope:")
        or div == "journal_completeness_unverified"
    )


def _select_turn_judge_outcome(entries: Sequence[tuple[str, str]]) -> tuple[str, str]:
    """Select the highest-severity judge outcome on a turn (`fail > incomplete > pending_judge > pass`)."""
    best_metric, best_status = entries[0]
    best_rank = _JUDGE_SEVERITY_RANK.get(best_status, 2)
    for metric, status in entries[1:]:
        rank = _JUDGE_SEVERITY_RANK.get(status, 2)
        if rank > best_rank:
            best_metric, best_status, best_rank = metric, status, rank
    return best_status, best_metric


def _lookup_pinned_criteria(
    pinned_criteria_by_key: Mapping[Any, Mapping[str, str]] | None,
    *,
    test_id: str,
    variant: str,
    metric: str,
    rubric: str,
    turn: int | None = None,
) -> Mapping[str, str] | None:
    if not pinned_criteria_by_key:
        return None
    candidate_keys: list[Any] = []
    if turn is not None:
        candidate_keys.extend(
            [
                (test_id, variant, turn, metric),
                (test_id, variant, turn, rubric),
            ]
        )
    candidate_keys.extend(
        [
            (test_id, variant, metric),
            (test_id, variant, rubric),
            (test_id, metric),
            (test_id, rubric),
            metric,
            rubric,
        ]
    )
    for k in candidate_keys:
        val = pinned_criteria_by_key.get(k)
        if isinstance(val, Mapping) and val:
            return val
    return None


def reconcile_chain_report_with_judge(
    record: Mapping[str, Any],
    *,
    pinned_instruction_hash: str | None = None,
    pinned_rubric_hashes: Mapping[str, str] | None = None,
    pinned_criteria_by_key: Mapping[Any, Mapping[str, str]] | None = None,
) -> dict[str, Any] | None:
    """Pure, non-mutating, idempotent reconciliation of ``record['chain_report']`` with judge verdicts.

    Shared single source of truth across:
    - ``baseline_executors.py`` (``--phase infer`` pending-judge awareness),
    - ``baseline_cycle.py`` (``--phase judge`` verdict reconciliation), and
    - ``results.py`` (``recompute_reproducible_summary`` / ``stackhand-eval recompute`` on both
      new and already-recorded pre-fix ``observations.jsonl``).

    Enforces strict mandatory precedence ``fail > incomplete > pass``, preserves original RB turn
    failures/divergences, maps judge tasks/verdicts via explicit ``"turn"`` with canonical
    ``(chain_id, metric)`` fallback for legacy records, and treats every chain judge verdict present
    in ``record`` as gating unless explicitly marked ``"mandatory": False`` (or diagnostic).
    """
    raw_cr = record.get("chain_report")
    if not isinstance(raw_cr, Mapping):
        return None

    cr: dict[str, Any] = copy.deepcopy(dict(raw_cr))
    chain_id = str(cr.get("chain_id") or record.get("test_id") or "")

    comp = record.get("completeness")
    is_complete = bool(comp.get("complete", True)) if isinstance(comp, Mapping) else True
    comp_reason = str(comp.get("reason")) if isinstance(comp, Mapping) and comp.get("reason") else None

    raw_turns_val = cr.get("turns")
    raw_turns: list[Any] = (
        list(raw_turns_val)
        if isinstance(raw_turns_val, Sequence) and not isinstance(raw_turns_val, (str, bytes))
        else []
    )
    has_explicit_turns = len(raw_turns) > 0
    orig_total_turns = int(cr.get("total_turns") or 0)

    # Step 1: Collect judge metadata and statuses across pending_judge_tasks, judge_results, metric_observations.
    metric_order: list[str] = []
    seen_metrics: set[str] = set()

    def _register_metric(m: str) -> None:
        if m and m not in seen_metrics:
            seen_metrics.add(m)
            metric_order.append(m)

    task_meta: dict[str, dict[str, Any]] = {}
    for task in record.get("pending_judge_tasks") or ():
        if not isinstance(task, Mapping):
            continue
        m_name = str(task.get("metric") or task.get("rubric") or "").strip()
        if not m_name:
            continue
        _register_metric(m_name)
        task_meta[m_name] = {
            "turn": task.get("turn"),
            "mandatory": task.get("mandatory") if "mandatory" in task else None,
        }

    jr_raw = record.get("judge_results")
    jr_meta: dict[str, dict[str, Any]] = {}
    if isinstance(jr_raw, Mapping):
        for raw_m, j_val in jr_raw.items():
            m_name = str(raw_m).strip()
            if not m_name or not isinstance(j_val, Mapping):
                continue
            _register_metric(m_name)
            p_crit = _lookup_pinned_criteria(
                pinned_criteria_by_key,
                test_id=chain_id,
                variant=str(cr.get("variant") or record.get("variant") or "default"),
                metric=m_name,
                rubric=str(j_val.get("rubric") or m_name),
                turn=int(j_val["turn"]) if _is_pos_int(j_val.get("turn")) else None,
            )
            jr_meta[m_name] = {
                "turn": j_val.get("turn"),
                "mandatory": j_val.get("mandatory") if "mandatory" in j_val else None,
                "status": _extract_judge_verdict_status(
                    m_name,
                    j_val,
                    pinned_instruction_hash=pinned_instruction_hash,
                    pinned_rubric_hashes=pinned_rubric_hashes,
                    pinned_criteria=p_crit,
                ),
            }

    mo_eval_statuses: dict[str, list[OutcomeStatus]] = defaultdict(list)
    mo_meta: dict[str, dict[str, Any]] = {}
    for mo in record.get("metric_observations") or ():
        if not isinstance(mo, Mapping):
            continue
        m_name = str(mo.get("metric") or "").strip()
        if not m_name:
            continue
        is_judge_metric = (
            m_name in task_meta
            or m_name in jr_meta
            or m_name.startswith("judge-")
            or m_name == "final"
        )
        if not is_judge_metric:
            continue
        _register_metric(m_name)
        meta_entry = mo_meta.setdefault(
            m_name,
            {"turn": None, "mandatory": None, "is_diagnostic": False, "has_pending": False},
        )
        if meta_entry["turn"] is None and _is_pos_int(mo.get("turn")):
            meta_entry["turn"] = int(mo["turn"])
        if "mandatory" in mo and isinstance(mo.get("mandatory"), bool):
            meta_entry["mandatory"] = mo["mandatory"]
        if mo.get("is_diagnostic") is True:
            meta_entry["is_diagnostic"] = True
        if mo.get("reason") == "pending_judge":
            meta_entry["has_pending"] = True
        else:
            if isinstance(mo.get("judge_verdict"), Mapping):
                p_crit_mo = _lookup_pinned_criteria(
                    pinned_criteria_by_key,
                    test_id=chain_id,
                    variant=str(cr.get("variant") or record.get("variant") or "default"),
                    metric=m_name,
                    rubric=str(mo["judge_verdict"].get("rubric") or m_name),
                    turn=int(mo["turn"]) if _is_pos_int(mo.get("turn")) else None,
                )
                st = _extract_judge_verdict_status(
                    m_name,
                    mo["judge_verdict"],
                    pinned_instruction_hash=pinned_instruction_hash,
                    pinned_rubric_hashes=pinned_rubric_hashes,
                    pinned_criteria=p_crit_mo,
                )
            else:
                raw_st = mo.get("status")
                st = raw_st if raw_st in ("pass", "fail", "incomplete") else "incomplete"
            mo_eval_statuses[m_name].append(st)

    fallback_last_turn = max(orig_total_turns, len(raw_turns), 1)
    gating_by_turn: dict[int, list[tuple[str, str]]] = defaultdict(list)
    diagnostic_by_turn: dict[int, dict[str, str]] = defaultdict(dict)

    for m_name in metric_order:
        t_info = task_meta.get(m_name, {})
        j_info = jr_meta.get(m_name, {})
        m_info = mo_meta.get(m_name, {})

        # Explicit mandatory=False (or diagnostic without explicit mandatory=True) is non-gating.
        explicit_mand: bool | None = None
        for src in (t_info, j_info, m_info):
            if isinstance(src.get("mandatory"), bool):
                if src["mandatory"] is False:
                    explicit_mand = False
                    break
                if explicit_mand is None:
                    explicit_mand = True
        if explicit_mand is None and m_info.get("is_diagnostic") is True:
            is_mandatory = False
        else:
            is_mandatory = explicit_mand is not False

        # Resolve status: judge_results -> evaluated metric_observations -> pending_judge
        if m_name in jr_meta:
            j_status: str = jr_meta[m_name]["status"]
        elif m_name in mo_eval_statuses:
            j_status = aggregate_mandatory_statuses(mo_eval_statuses[m_name])
        elif m_name in task_meta or m_info.get("has_pending"):
            j_status = "pending_judge"
        else:
            j_status = "incomplete"

        explicit_turn = None
        for src in (t_info, j_info, m_info):
            if _is_pos_int(src.get("turn")):
                explicit_turn = int(src["turn"])
                break
        t_num = _resolve_chain_judge_turn(
            chain_id=chain_id,
            metric=m_name,
            explicit_turn=explicit_turn,
            fallback_last_turn=fallback_last_turn,
        )

        if is_mandatory:
            gating_by_turn[t_num].append((m_name, j_status))
        else:
            diagnostic_by_turn[t_num][m_name] = j_status

    # Step 2: Determine total_turns and preserve original RB divergence metadata.
    max_turn_from_list = 0
    if has_explicit_turns:
        for idx, raw_t in enumerate(raw_turns, start=1):
            if isinstance(raw_t, Mapping) and _is_pos_int(raw_t.get("turn")):
                max_turn_from_list = max(max_turn_from_list, int(raw_t["turn"]))
            else:
                max_turn_from_list = max(max_turn_from_list, idx)
    max_turn_from_judge = max(gating_by_turn.keys(), default=0)
    total_turns = max(orig_total_turns, len(raw_turns), max_turn_from_list, max_turn_from_judge)

    orig_first_div = cr.get("first_divergence")
    orig_rb_first_div: str | None = (
        orig_first_div
        if isinstance(orig_first_div, str) and not _is_reconciled_non_rb_divergence(orig_first_div)
        else None
    )

    outcomes_by_turn: dict[int, OutcomeStatus] = {}
    divergences_by_turn: dict[int, str | None] = {}

    if has_explicit_turns:
        reconciled_turns: list[dict[str, Any]] = []
        seen_turn_nums: set[int] = set()
        had_rb_fail = False

        for idx, raw_t in enumerate(raw_turns, start=1):
            t: dict[str, Any] = copy.deepcopy(dict(raw_t)) if isinstance(raw_t, Mapping) else {"turn": idx, "passed": False}
            t_num = int(t["turn"]) if _is_pos_int(t.get("turn")) else idx
            t["turn"] = t_num
            seen_turn_nums.add(t_num)

            if isinstance(t.get("rb_passed"), bool):
                rb_passed = bool(t["rb_passed"])
            elif t.get("passed") is True:
                rb_passed = True
            elif t.get("passed") is False:
                if (
                    t.get("judge_status") in ("fail", "incomplete", "pending_judge")
                    and not t.get("reason")
                    and not t.get("rb_reason")
                ):
                    rb_passed = True
                else:
                    rb_passed = False
            else:
                rb_passed = True
            t["rb_passed"] = rb_passed

            rb_reason = t.get("rb_reason") if t.get("rb_reason") is not None else (t.get("reason") if not rb_passed else None)
            if not rb_passed and rb_reason is not None:
                t["rb_reason"] = str(rb_reason)

            if t_num in diagnostic_by_turn:
                t["diagnostic_judge_results"] = dict(diagnostic_by_turn[t_num])

            gating = gating_by_turn.get(t_num, [])
            div: str | None = None
            outcome: OutcomeStatus

            if not rb_passed:
                had_rb_fail = True
                outcome = "fail"
                t["passed"] = False
                t["outcome"] = "fail"
                if gating:
                    j_st, j_metric = _select_turn_judge_outcome(gating)
                    t["judge_status"] = j_st
                    t["judge_metric"] = j_metric
                if orig_rb_first_div and orig_rb_first_div.startswith(f"turn_{t_num}:"):
                    div = orig_rb_first_div
                else:
                    div = f"turn_{t_num}:{rb_reason or 'failed'}"
            elif gating:
                j_st, j_metric = _select_turn_judge_outcome(gating)
                t["judge_status"] = j_st
                t["judge_metric"] = j_metric
                if j_st == "fail":
                    outcome = "fail"
                    t["passed"] = False
                    t["outcome"] = "fail"
                    div = f"turn_{t_num}:judge_fail:{j_metric}"
                elif j_st == "incomplete":
                    outcome = "incomplete"
                    t["passed"] = False
                    t["outcome"] = "incomplete"
                    div = f"turn_{t_num}:judge_incomplete:{j_metric}"
                elif j_st == "pending_judge":
                    outcome = "incomplete"
                    t["passed"] = False
                    t["outcome"] = "incomplete"
                    div = f"turn_{t_num}:pending_judge:{j_metric}"
                else:
                    outcome = "pass"
                    t["passed"] = True
                    t["outcome"] = "pass"
                    div = None
            else:
                outcome = "pass"
                t["passed"] = True
                t["outcome"] = "pass"
                div = None

            outcomes_by_turn[t_num] = outcome
            divergences_by_turn[t_num] = div
            reconciled_turns.append(t)

        # Account for any unexecuted turns in 1..total_turns (e.g. loop broke after RB failure or truncated run).
        for k in range(1, total_turns + 1):
            if k in seen_turn_nums:
                continue
            gating = gating_by_turn.get(k, [])
            if gating and not had_rb_fail:
                j_st, j_metric = _select_turn_judge_outcome(gating)
                if j_st == "fail":
                    outcomes_by_turn[k] = "fail"
                    divergences_by_turn[k] = f"turn_{k}:judge_fail:{j_metric}"
                elif j_st == "incomplete":
                    outcomes_by_turn[k] = "incomplete"
                    divergences_by_turn[k] = f"turn_{k}:judge_incomplete:{j_metric}"
                elif j_st == "pending_judge":
                    outcomes_by_turn[k] = "incomplete"
                    divergences_by_turn[k] = f"turn_{k}:pending_judge:{j_metric}"
                else:
                    outcomes_by_turn[k] = "incomplete"
                    divergences_by_turn[k] = f"turn_{k}:unexecuted"
            elif had_rb_fail:
                outcomes_by_turn[k] = "fail"
                divergences_by_turn[k] = f"turn_{k}:unexecuted"
            else:
                outcomes_by_turn[k] = "incomplete"
                divergences_by_turn[k] = f"turn_{k}:unexecuted"

        cr["turns"] = reconciled_turns
    else:
        # Compact chain_report without explicit turns list (total_turns / passed_turns only).
        orig_status = str(cr.get("status") or "incomplete")
        orig_passed = int(cr.get("passed_turns") or 0)

        if total_turns == 0:
            if not is_complete and orig_status == "pass":
                cr["status"] = "incomplete"
                cr["first_divergence"] = (
                    f"incomplete_scope:{comp_reason}" if comp_reason else "journal_completeness_unverified"
                )
            elif orig_status == "pass" and is_complete:
                cr["first_divergence"] = None
            return cr

        rb_failed_turn: int | None = (
            int(cr["rb_failed_turn"]) if _is_pos_int(cr.get("rb_failed_turn")) else None
        )
        preserved_rb_div: str | None = (
            str(cr["rb_first_divergence"])
            if isinstance(cr.get("rb_first_divergence"), str) and cr["rb_first_divergence"]
            else orig_rb_first_div
        )
        rb_incomplete_from_turn: int | None = None

        if rb_failed_turn is None and not _is_reconciled_non_rb_divergence(orig_first_div):
            if orig_status == "fail":
                rb_failed_turn = min(max(orig_passed + 1, 1), total_turns)
            elif orig_status == "incomplete" and not gating_by_turn and is_complete:
                rb_incomplete_from_turn = min(max(orig_passed + 1, 1), total_turns)

        for k in range(1, total_turns + 1):
            gating = gating_by_turn.get(k, [])
            if rb_failed_turn is not None and k >= rb_failed_turn:
                outcomes_by_turn[k] = "fail"
                divergences_by_turn[k] = (
                    preserved_rb_div if (k == rb_failed_turn and preserved_rb_div) else f"turn_{k}:failed"
                )
            elif rb_incomplete_from_turn is not None and k >= rb_incomplete_from_turn:
                outcomes_by_turn[k] = "incomplete"
                divergences_by_turn[k] = (
                    preserved_rb_div if (k == rb_incomplete_from_turn and preserved_rb_div) else f"turn_{k}:incomplete"
                )
            elif gating:
                j_st, j_metric = _select_turn_judge_outcome(gating)
                if j_st == "fail":
                    outcomes_by_turn[k] = "fail"
                    divergences_by_turn[k] = f"turn_{k}:judge_fail:{j_metric}"
                elif j_st == "incomplete":
                    outcomes_by_turn[k] = "incomplete"
                    divergences_by_turn[k] = f"turn_{k}:judge_incomplete:{j_metric}"
                elif j_st == "pending_judge":
                    outcomes_by_turn[k] = "incomplete"
                    divergences_by_turn[k] = f"turn_{k}:pending_judge:{j_metric}"
                else:
                    outcomes_by_turn[k] = "pass"
                    divergences_by_turn[k] = None
            else:
                outcomes_by_turn[k] = "pass"
                divergences_by_turn[k] = None

    # Step 3: Deterministically aggregate chain-level status, passed_turns, last_proven_turn, first_divergence.
    passed_turns = sum(1 for k in range(1, total_turns + 1) if outcomes_by_turn.get(k) == "pass")
    last_proven_turn = 0
    for k in range(1, total_turns + 1):
        if outcomes_by_turn.get(k) == "pass":
            last_proven_turn = k
        else:
            break

    first_divergence: str | None = None
    for k in range(1, total_turns + 1):
        if outcomes_by_turn.get(k) != "pass":
            first_divergence = divergences_by_turn.get(k) or f"turn_{k}:{outcomes_by_turn.get(k, 'incomplete')}"
            break
    if first_divergence is None and not is_complete:
        first_divergence = (
            f"incomplete_scope:{comp_reason}" if comp_reason else "journal_completeness_unverified"
        )

    status_inputs: list[OutcomeStatus] = [
        outcomes_by_turn.get(k, "incomplete") for k in range(1, total_turns + 1)
    ]
    if not is_complete:
        status_inputs.append("incomplete")
    overall_status: OutcomeStatus = (
        aggregate_mandatory_statuses(status_inputs)
        if status_inputs
        else ("pass" if is_complete else "incomplete")
    )

    # Preserve hidden RB failure anchor if an earlier judge divergence took first_divergence
    # so repeated calls on compact turns-less reports remain strictly idempotent.
    if (
        not has_explicit_turns
        and total_turns > 0
        and overall_status == "fail"
        and rb_failed_turn is not None
        and first_divergence != preserved_rb_div
    ):
        cr["rb_failed_turn"] = rb_failed_turn
        if preserved_rb_div is not None:
            cr["rb_first_divergence"] = preserved_rb_div

    cr["status"] = overall_status
    cr["passed_turns"] = passed_turns
    cr["total_turns"] = total_turns
    cr["last_proven_turn"] = last_proven_turn
    cr["first_divergence"] = first_divergence
    return cr


def _normalize_raw_event(raw: NormalizedEvent | StoredJournalEvent | Mapping[str, Any], idx: int) -> NormalizedEvent:
    if isinstance(raw, NormalizedEvent):
        return raw
    if isinstance(raw, StoredJournalEvent):
        return NormalizedEvent(
            event_id=raw.event_id,
            scope_kind=raw.scope_kind,
            scope_id=raw.scope_id,
            seq=raw.seq,
            kind=raw.kind,
            role=raw.role,
            turn_id=raw.turn_id,
            run_id=raw.run_id,
            call_id=raw.call_id,
            parent_call_id=raw.parent_call_id,
            model_call_id=raw.model_call_id,
            attempt_no=raw.attempt_no,
            server_id=raw.server_id,
            is_fixture=bool(raw.is_fixture),
            fixture_ref=raw.fixture_ref,
            ts=raw.ts,
            observed_at_utc=getattr(raw, "observed_at_utc", None)
            or (raw.payload.get("observed_at_utc") if isinstance(raw.payload, Mapping) else None),
            payload=dict(raw.payload),
        )
    if isinstance(raw, Mapping):
        payload = raw.get("payload")
        payload_dict = dict(payload) if isinstance(payload, Mapping) else {}
        raw_obs_utc = raw.get("observed_at_utc")
        if raw_obs_utc is None:
            raw_obs_utc = payload_dict.get("observed_at_utc")
        if raw_obs_utc is None and isinstance(payload_dict.get("original_timing"), Mapping):
            raw_obs_utc = payload_dict["original_timing"].get("observed_at_utc")
        raw_seq = raw.get("seq")
        seq_int = int(raw_seq) if type(raw_seq) is int else (idx + 1)
        return NormalizedEvent(
            event_id=str(raw.get("event_id") or f"ev-{idx}"),
            scope_kind=str(raw.get("scope_kind") or "session"),
            scope_id=str(raw.get("scope_id") or raw.get("session_id") or "default"),
            seq=seq_int,
            kind=str(raw.get("kind") or ""),
            role=raw.get("role"),
            turn_id=raw.get("turn_id"),
            run_id=raw.get("run_id"),
            call_id=raw.get("call_id"),
            parent_call_id=raw.get("parent_call_id"),
            model_call_id=raw.get("model_call_id"),
            attempt_no=raw.get("attempt_no"),
            server_id=raw.get("server_id"),
            is_fixture=bool(raw.get("is_fixture", False)),
            fixture_ref=raw.get("fixture_ref"),
            ts=raw.get("ts"),
            observed_at_utc=str(raw_obs_utc)
            if isinstance(raw_obs_utc, str) and raw_obs_utc.strip()
            else None,
            payload=payload_dict,
        )
    raise TypeError(f"Unsupported event record: {type(raw).__name__}")


def _event_identity_signature(ev: NormalizedEvent) -> str:
    return _canonical_json(
        {
            "event_id": ev.event_id,
            "scope_kind": ev.scope_kind,
            "scope_id": ev.scope_id,
            "seq": ev.seq,
            "kind": ev.kind,
            "role": ev.role,
            "turn_id": ev.turn_id,
            "run_id": ev.run_id,
            "call_id": ev.call_id,
            "parent_call_id": ev.parent_call_id,
            "model_call_id": ev.model_call_id,
            "attempt_no": ev.attempt_no,
            "server_id": ev.server_id,
            "is_fixture": ev.is_fixture,
            "fixture_ref": ev.fixture_ref,
            "ts": ev.ts,
            "payload": ev.payload,
        }
    )


def ingest_observations(
    observation_records: Sequence[Mapping[str, Any]],
    *,
    extra_events: Sequence[NormalizedEvent | StoredJournalEvent | Mapping[str, Any]] = (),
    bundle: ObservationsBundle | None = None,
    pinned_instruction_hash: str | None = None,
    pinned_rubric_hashes: Mapping[str, str] | None = None,
    pinned_criteria_by_key: Mapping[Any, Mapping[str, str]] | None = None,
) -> IngestedObservations:
    """Idempotently ingest observation records and journal events with conflict & completeness checks.

    Guarantees (``F05-T01``, ``F05-T02``, ``F05-T03``, ``O-06`` 06.5, ``O-07`` 07.3):
    - Identical ``(event_id, payload)`` re-reads are collapsed with 0 count inflation.
    - Same ``event_id`` with modified payload flags ``event_id_payload_conflict`` and marks ONLY
      dependent checks/scopes ``incomplete``.
    - Foreign-session ``event_id`` references mark ONLY the dependent check ``incomplete``.
    - Conflicting outcomes under the same ``(test_id, variant, repeat, metric, slice, turn)`` key
      mark ONLY that dependent check ``incomplete``.
    - Raw ``event_id`` and ``seq`` are verified BEFORE normalization for scope completeness.
    - Missing judge criteria, shrunk ``expected_criteria``, or mismatched ``rubric_hash`` /
      ``instruction_hash`` leave text ``incomplete`` and recompute composite ``e2e`` via
      mandatory-part rule (``pass + incomplete -> incomplete``, ``fail + incomplete -> fail``).
    """
    ingested = IngestedObservations(raw_records=[dict(r) for r in observation_records])

    # Step 1: Collect and deduplicate all journal events; detect event_id payload conflicts.
    # Also keep raw unnormalized events per scope so verify_scope_completeness checks raw event_id/seq!
    event_sig_by_id: dict[str, str] = {}
    conflicting_event_ids: set[str] = set()
    conflicting_scopes: set[tuple[str, str]] = set()
    events_by_scope: dict[tuple[str, str], list[NormalizedEvent]] = defaultdict(list)
    raw_events_by_scope: dict[tuple[str, str], list[Any]] = defaultdict(list)

    def _raw_scope_key(raw_ev: Any, fallback_sid: str | None = None) -> tuple[str, str]:
        if isinstance(raw_ev, (NormalizedEvent, StoredJournalEvent)):
            return (raw_ev.scope_kind, raw_ev.scope_id)
        if isinstance(raw_ev, Mapping):
            sk = str(raw_ev.get("scope_kind") or "session")
            sid = str(raw_ev.get("scope_id") or raw_ev.get("session_id") or fallback_sid or "default")
            return (sk, sid)
        return ("session", fallback_sid or "default")

    def _register_event(ev: NormalizedEvent) -> bool:
        sig = _event_identity_signature(ev)
        if ev.event_id in event_sig_by_id:
            if event_sig_by_id[ev.event_id] == sig:
                ingested.duplicate_events_collapsed += 1
                return False
            conflicting_event_ids.add(ev.event_id)
            conflicting_scopes.add((ev.scope_kind, ev.scope_id))
            prev = ingested.events_by_id.get(ev.event_id)
            if prev is not None:
                conflicting_scopes.add((prev.scope_kind, prev.scope_id))
            ingested.conflicts.append(
                ObservationConflict(
                    kind="event_id_payload_conflict",
                    key=ev.event_id,
                    detail=(
                        f"Conflicting payload for event_id={ev.event_id!r} in "
                        f"({ev.scope_kind}, {ev.scope_id})"
                    ),
                )
            )
            return False
        event_sig_by_id[ev.event_id] = sig
        ingested.events_by_id[ev.event_id] = ev
        ingested.events.append(ev)
        events_by_scope[(ev.scope_kind, ev.scope_id)].append(ev)
        return True

    if bundle is not None:
        for idx, b_ev in enumerate(bundle.events):
            raw_events_by_scope[_raw_scope_key(b_ev)].append(b_ev)
            _register_event(_normalize_raw_event(b_ev, idx))
        for sk, sc in bundle.scopes.items():
            ingested.scope_proofs[sk] = proof_from_u_p3_scope(sc)

    for idx, raw_ev in enumerate(extra_events):
        raw_events_by_scope[_raw_scope_key(raw_ev)].append(raw_ev)
        _register_event(_normalize_raw_event(raw_ev, idx))

    for rec in observation_records:
        rec_dict = dict(rec)
        rec_sid_fallback = str(rec_dict["session_id"]) if rec_dict.get("session_id") else None
        rec_events_raw = rec_dict.get("new_events")
        if rec_events_raw is None:
            rec_events_raw = rec_dict.get("events") or ()
        rec_norm_events: list[NormalizedEvent] = []
        for idx, raw_ev in enumerate(rec_events_raw):
            if not isinstance(raw_ev, (NormalizedEvent, StoredJournalEvent, Mapping)):
                continue
            raw_events_by_scope[_raw_scope_key(raw_ev, rec_sid_fallback)].append(raw_ev)
            ev = _normalize_raw_event(raw_ev, idx)
            _register_event(ev)
            rec_norm_events.append(ev)
        ingested.events_by_record.append((rec_dict, rec_norm_events))

    # Step 2: Verify scope completeness per (scope_kind, scope_id) across records and raw events.
    declared_comp_by_scope: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in observation_records:
        comp = rec.get("completeness")
        if isinstance(comp, Mapping):
            sk = str(comp.get("scope_kind") or "session")
            sid = str(comp.get("scope_id") or rec.get("session_id") or "")
            if sid:
                entry = dict(comp)
                if _is_non_neg_int(rec.get("baseline_seq")) and int(rec["baseline_seq"]) > 0:
                    entry.setdefault("baseline_seq", int(rec["baseline_seq"]))
                if "extraction_complete" in rec and "extraction_complete" not in entry:
                    entry["extraction_complete"] = rec["extraction_complete"]
                if "range_extraction_confirmed" in rec and "range_extraction_confirmed" not in entry:
                    entry["range_extraction_confirmed"] = rec["range_extraction_confirmed"]
                declared_comp_by_scope[(sk, sid)] = entry
        elif ("extraction_complete" in rec or "range_extraction_confirmed" in rec) and rec.get("session_id"):
            sid = str(rec["session_id"])
            entry = {}
            if "extraction_complete" in rec:
                entry["extraction_complete"] = rec["extraction_complete"]
            if "range_extraction_confirmed" in rec:
                entry["range_extraction_confirmed"] = rec["range_extraction_confirmed"]
            if _is_non_neg_int(rec.get("baseline_seq")) and int(rec["baseline_seq"]) > 0:
                entry["baseline_seq"] = int(rec["baseline_seq"])
            declared_comp_by_scope[("session", sid)] = entry

    all_scope_keys = (
        set(events_by_scope.keys())
        | set(raw_events_by_scope.keys())
        | set(declared_comp_by_scope.keys())
        | set(ingested.scope_proofs.keys())
    )
    for sk in sorted(all_scope_keys):
        if sk in ingested.scope_proofs and sk not in declared_comp_by_scope:
            proof = ingested.scope_proofs[sk]
        else:
            dcomp = declared_comp_by_scope.get(sk)
            dcomp_map = dcomp if isinstance(dcomp, Mapping) else {}
            baseline_seq = int(dcomp_map["baseline_seq"]) if _is_non_neg_int(dcomp_map.get("baseline_seq")) else 0
            if dcomp_map.get("expected_start_seq") is not None:
                exp_start = int(dcomp_map["expected_start_seq"])
            elif baseline_seq > 0:
                exp_start = baseline_seq + 1
            else:
                exp_start = int(dcomp_map.get("start_seq") or 1)
            exp_end = dcomp_map.get("expected_end_seq")
            if exp_end is None and dcomp_map.get("end_seq") is not None:
                exp_end = int(dcomp_map["end_seq"])
            exp_cnt = (
                int(dcomp_map["expected_event_count"])
                if dcomp_map.get("expected_event_count") is not None
                else None
            )
            exp_term = dcomp_map.get("expected_terminal_kind")
            decl_ok = dcomp_map.get("complete") if isinstance(dcomp_map.get("complete"), bool) else None
            decl_reason = str(dcomp_map["reason"]) if dcomp_map.get("reason") else None

            # Strictly resolve explicit extraction confirmation without fabricating it when omitted in dcomp!
            ext_comp: bool | None = None
            range_ok: bool | None = None
            if "extraction_complete" in dcomp_map:
                ext_comp = dcomp_map["extraction_complete"] is True
                if "range_extraction_confirmed" in dcomp_map:
                    range_ok = dcomp_map["range_extraction_confirmed"] is True
            elif "range_extraction_confirmed" in dcomp_map:
                range_ok = dcomp_map["range_extraction_confirmed"] is True
            elif dcomp is None:
                # Legacy record with no completeness header at all: check raw event_id/seq contiguity
                range_ok = True
            elif decl_ok is True:
                # Legacy synthetic completeness header {"complete": True, ...}
                range_ok = True
            # Else: completeness header present WITHOUT extraction_complete / range_extraction_confirmed / complete=True
            # -> both ext_comp and range_ok stay None -> verify_scope_completeness returns complete=False!

            scope_raw_evs = raw_events_by_scope.get(sk)
            evs_for_proof: Sequence[Any] = (
                scope_raw_evs if scope_raw_evs is not None else events_by_scope.get(sk, [])
            )
            proof = verify_scope_completeness(
                sk[0],
                sk[1],
                evs_for_proof,
                expected_start_seq=exp_start,
                expected_end_seq=int(exp_end) if exp_end is not None else None,
                expected_event_count=exp_cnt,
                expected_terminal_kind=str(exp_term) if exp_term else None,
                range_extraction_confirmed=range_ok,
                extraction_complete=ext_comp,
                declared_complete=decl_ok,
                declared_reason=decl_reason,
            )

        if sk in conflicting_scopes and proof.complete:
            proof = ScopeCompletenessProof(
                scope_kind=proof.scope_kind,
                scope_id=proof.scope_id,
                complete=False,
                start_confirmed=proof.start_confirmed,
                terminal_confirmed=proof.terminal_confirmed,
                range_extraction_confirmed=proof.range_extraction_confirmed,
                first_seq=proof.first_seq,
                last_seq=proof.last_seq,
                first_event_id=proof.first_event_id,
                last_event_id=proof.last_event_id,
                terminal_event_kind=proof.terminal_event_kind,
                event_count=proof.event_count,
                missing_seqs=proof.missing_seqs,
                duplicate_seqs=proof.duplicate_seqs,
                reason="event_id_payload_conflict",
            )
        ingested.scope_proofs[sk] = proof

    # Step 3: Ingest metric observations, judge verdicts, system outcomes & chain reports.
    # Deduplicate identical checks; detect conflicting outcomes & foreign-session references.
    check_key_map: dict[tuple[Any, ...], list[IngestedMetricCheck]] = defaultdict(list)
    seen_judge_keys: set[tuple[Any, ...]] = set()
    seen_system_keys: set[tuple[Any, ...]] = set()
    seen_chain_keys: set[tuple[Any, ...]] = set()

    for rec in observation_records:
        rec_session_id = str(rec["session_id"]) if rec.get("session_id") else None
        rec_seed = int(rec["seed"]) if _is_non_neg_int(rec.get("seed")) else None
        rec_turn = int(rec["turn"]) if _is_non_neg_int(rec.get("turn")) else None
        rec_kind = str(rec.get("kind") or "node-isolate")
        rec_judge_results = rec.get("judge_results") if isinstance(rec.get("judge_results"), Mapping) else {}
        rec_fixture_sources = rec.get("is_fixture_sources") or ()
        rec_default_fixture_src = str(rec_fixture_sources[0]) if rec_fixture_sources else rec.get("fixture_source")
        rec_scope_key = ("session", rec_session_id) if rec_session_id else None
        rec_scope_proof = ingested.scope_proofs.get(rec_scope_key) if rec_scope_key else None

        # Count unique judge invocations
        for j_metric, j_val in rec_judge_results.items():
            if not isinstance(j_val, Mapping):
                continue
            j_key = (
                str(rec.get("test_id") or ""),
                str(rec.get("variant") or "default"),
                int(rec.get("repeat") or 1),
                str(j_metric),
                str(j_val.get("event_id") or ""),
            )
            if j_key not in seen_judge_keys:
                seen_judge_keys.add(j_key)
                ingested.judge_calls += 1

        raw_mos = list(rec.get("metric_observations") or ())
        # Support standalone single-observation records (as shown in eval-results.md example)
        if not raw_mos and rec.get("metric") and rec.get("test_id"):
            raw_mos = [rec]

        # Re-validate any judge verdict payloads attached to this record
        revalidated_judge_by_metric: dict[str, tuple[OutcomeStatus, str | None, dict[str, Any]]] = {}
        for j_metric, j_val in rec_judge_results.items():
            if not isinstance(j_val, Mapping):
                continue
            p_crit_rec = _lookup_pinned_criteria(
                pinned_criteria_by_key,
                test_id=str(rec.get("test_id") or ""),
                variant=str(rec.get("variant") or "default"),
                metric=str(j_metric),
                rubric=str(j_val.get("rubric") or j_metric),
                turn=int(j_val["turn"]) if _is_pos_int(j_val.get("turn")) else rec_turn,
            )
            j_status, j_reason = _revalidate_judge_payload(
                str(j_metric),
                j_val,
                pinned_instruction_hash=pinned_instruction_hash,
                pinned_rubric_hashes=pinned_rubric_hashes,
                pinned_criteria=p_crit_rec,
            )
            if j_status is not None:
                revalidated_judge_by_metric[str(j_metric)] = (j_status, j_reason, dict(j_val))

        record_checks_by_unit: dict[tuple[str, str, int], dict[str, IngestedMetricCheck]] = defaultdict(dict)

        for mo in raw_mos:
            if not isinstance(mo, Mapping):
                continue
            tid = str(mo.get("test_id") or rec.get("test_id") or "")
            thash = mo.get("test_hash") if mo.get("test_hash") is not None else rec.get("test_hash")
            var = str(mo.get("variant") or rec.get("variant") or "default")
            rep = int(mo.get("repeat") or rec.get("repeat") or 1)
            metric = str(mo["metric"])
            status: OutcomeStatus = mo.get("status", "incomplete")
            reason: str | None = str(mo["reason"]) if mo.get("reason") is not None else None
            slice_key = str(mo["slice_key"]) if mo.get("slice_key") is not None else None
            turn = int(mo["turn"]) if _is_non_neg_int(mo.get("turn")) else rec_turn
            ev_id = str(mo["event_id"]) if mo.get("event_id") is not None else None
            sess_id = str(mo["session_id"]) if mo.get("session_id") is not None else rec_session_id
            is_fixture = bool(mo.get("is_fixture", False))
            fixture_source = (
                str(mo["fixture_source"])
                if mo.get("fixture_source") is not None
                else (str(rec_default_fixture_src) if is_fixture and rec_default_fixture_src else None)
            )
            rubric_hash = str(mo["rubric_hash"]) if mo.get("rubric_hash") is not None else None

            # Check attached judge payload on either observation itself or record.judge_results
            j_rec: dict[str, Any] | None = None
            if isinstance(mo.get("judge_verdict"), Mapping):
                j_rec = dict(mo["judge_verdict"])
            elif isinstance(mo.get("criteria"), list):
                j_rec = {
                    "rubric": str(mo.get("rubric") or metric),
                    "criteria": list(mo["criteria"]),
                    "verdict": mo.get("verdict"),
                    "status": mo.get("status"),
                    "expected_criteria": mo.get("expected_criteria"),
                    "judge_input": mo.get("judge_input"),
                    "candidate": mo.get("candidate"),
                    "rubric_hash": mo.get("rubric_hash"),
                    "instruction_hash": mo.get("instruction_hash") or mo.get("instruction_sha256"),
                }
            elif metric in revalidated_judge_by_metric:
                _, _, j_rec = revalidated_judge_by_metric[metric]

            if j_rec is not None:
                p_crit_mo = _lookup_pinned_criteria(
                    pinned_criteria_by_key,
                    test_id=tid,
                    variant=var,
                    metric=metric,
                    rubric=str(j_rec.get("rubric") or metric),
                    turn=turn,
                )
                v_status, v_reason = _revalidate_judge_payload(
                    metric,
                    j_rec,
                    pinned_instruction_hash=pinned_instruction_hash,
                    pinned_rubric_hashes=pinned_rubric_hashes,
                    pinned_criteria=p_crit_mo,
                )
                if v_status is not None:
                    status = v_status
                    reason = v_reason
                    if v_status == "incomplete" and v_reason and "invalid_judge_response" in v_reason:
                        ingested.conflicts.append(
                            ObservationConflict(
                                kind="invalid_judge_verdict",
                                key=f"{tid}:{var}:r{rep}:{metric}",
                                detail=v_reason,
                                affected_metrics=(metric,),
                                affected_test_id=tid,
                                affected_variant=var,
                                affected_repeat=rep,
                            )
                        )
                if rubric_hash is None and j_rec.get("rubric_hash"):
                    rubric_hash = str(j_rec["rubric_hash"])

            # Verify observation-level rubric_hash against pinned rubric hashes even when j_rec is absent!
            if rubric_hash is not None and (metric.startswith("judge-") or metric in ALL_RUBRICS):
                r_key = str((j_rec.get("rubric") if isinstance(j_rec, Mapping) else None) or metric)
                exp_rh: str | None = None
                if pinned_rubric_hashes is not None:
                    exp_rh = pinned_rubric_hashes.get(r_key) or pinned_rubric_hashes.get(metric)
                if exp_rh is None and r_key in ALL_RUBRICS:
                    exp_rh = hash_rubric(r_key)
                if exp_rh is not None and rubric_hash.strip() != str(exp_rh).strip():
                    status = "incomplete"
                    reason = (
                        f"invalid_judge_response: rubric_hash_mismatch "
                        f"(rubric={r_key}, expected={exp_rh}, observed={rubric_hash})"
                    )
                    ingested.conflicts.append(
                        ObservationConflict(
                            kind="invalid_judge_verdict",
                            key=f"{tid}:{var}:r{rep}:{metric}",
                            detail=reason,
                            affected_metrics=(metric,),
                            affected_test_id=tid,
                            affected_variant=var,
                            affected_repeat=rep,
                        )
                    )

            # Check foreign-session event reference, missing event on incomplete scope, or conflicting event_id!
            if ev_id is not None:
                if ev_id in conflicting_event_ids:
                    status = "incomplete"
                    reason = f"event_id_payload_conflict:{ev_id}"
                else:
                    ref_ev = ingested.events_by_id.get(ev_id)
                    if ref_ev is None and rec_scope_proof is not None and not rec_scope_proof.complete:
                        status = "incomplete"
                        reason = f"missing_referenced_event:{ev_id}"
                        ingested.conflicts.append(
                            ObservationConflict(
                                kind="incomplete_scope",
                                key=f"{tid}:{var}:r{rep}:{metric}",
                                detail=reason,
                                affected_metrics=(metric,),
                                affected_test_id=tid,
                                affected_variant=var,
                                affected_repeat=rep,
                            )
                        )
                    elif ref_ev is not None and sess_id is not None and ref_ev.scope_id != sess_id:
                        status = "incomplete"
                        reason = f"foreign_session_event_reference:{ev_id}@{ref_ev.scope_id}!=expected:{sess_id}"
                        ingested.conflicts.append(
                            ObservationConflict(
                                kind="foreign_session_event_reference",
                                key=f"{tid}:{var}:r{rep}:{metric}",
                                detail=reason,
                                affected_metrics=(metric,),
                                affected_test_id=tid,
                                affected_variant=var,
                                affected_repeat=rep,
                            )
                        )

            # Check if the scope this observation depends on is incomplete (only for journal-dependent checks!)
            depends_on_journal = bool(mo.get("depends_on_journal", not metric.startswith("judge-")))
            if (
                depends_on_journal
                and rec_scope_proof is not None
                and not rec_scope_proof.complete
                and status == "fail"
                and not mo.get("proven_independent_of_gap", False)
            ):
                # Missing events cannot prove omission -> incomplete!
                status = "incomplete"
                reason = f"incomplete_scope:{rec_scope_proof.reason or 'missing_events'}"
                ingested.conflicts.append(
                    ObservationConflict(
                        kind="incomplete_scope",
                        key=f"{tid}:{var}:r{rep}:{metric}",
                        detail=reason,
                        affected_metrics=(metric,),
                        affected_test_id=tid,
                        affected_variant=var,
                        affected_repeat=rep,
                    )
                )

            chk = IngestedMetricCheck(
                test_id=tid,
                test_hash=str(thash) if thash is not None else None,
                variant=var,
                repeat=rep,
                metric=metric,
                status=status,
                reason=reason,
                turn=turn,
                kind=str(mo.get("kind") or rec_kind),
                slice_key=slice_key,
                seed=int(mo["seed"]) if _is_non_neg_int(mo.get("seed")) else rec_seed,
                session_id=sess_id,
                event_id=ev_id,
                fact_source=str(mo["fact_source"]) if mo.get("fact_source") is not None else None,
                input_ref=mo.get("input_ref") if mo.get("input_ref") is not None else rec.get("input_ref"),
                is_diagnostic=bool(mo.get("is_diagnostic", metric in DIAGNOSTIC_METRICS)),
                is_e2e_diagnostic_link=bool(mo.get("is_e2e_diagnostic_link", False)),
                is_fixture=is_fixture,
                fixture_source=fixture_source,
                judge_record=j_rec,
                rubric_hash=rubric_hash,
            )
            record_checks_by_unit[(tid, var, rep)][metric] = chk
            dedup_key = (tid, var, rep, metric, slice_key, turn, chk.is_e2e_diagnostic_link)
            check_key_map[dedup_key].append(chk)

        # Recompute composite e2e check from state + final text verdict whenever both exist in record!
        for (tid, var, rep), m_map in record_checks_by_unit.items():
            state_chk = m_map.get(E2E_STATE_METRIC)
            text_chks = [
                c
                for m, c in m_map.items()
                if (m.startswith("judge-") or m == "final")
                and not c.is_diagnostic
                and not c.is_e2e_diagnostic_link
            ]
            # Also include any non-diagnostic mandatory judge_results attached on the record itself
            # (even if a separate metric_observations row was omitted!).
            extra_jr_parts: list[tuple[str, OutcomeStatus, str | None]] = []
            for jm, (j_st, j_r, j_raw) in revalidated_judge_by_metric.items():
                if jm in m_map or jm in DIAGNOSTIC_METRICS:
                    continue
                if isinstance(j_raw, Mapping) and j_raw.get("mandatory") is False:
                    continue
                if jm.startswith("judge-") or jm == "final":
                    extra_jr_parts.append((jm, j_st, j_r))
            if state_chk is not None and (text_chks or extra_jr_parts or "e2e" in m_map):
                parts: list[OutcomeStatus] = [state_chk.status]
                part_reasons: list[str] = []
                if state_chk.status != "pass" and state_chk.reason:
                    part_reasons.append(f"{E2E_STATE_METRIC}:{state_chk.reason}")
                for tc in text_chks:
                    parts.append(tc.status)
                    if tc.status != "pass" and tc.reason:
                        part_reasons.append(f"{tc.metric}:{tc.reason}")
                for jm, j_st, j_r in extra_jr_parts:
                    parts.append(j_st)
                    if j_st != "pass" and j_r:
                        part_reasons.append(f"{jm}:{j_r}")
                composite_status = aggregate_mandatory_statuses(parts)
                comp_reason = "; ".join(part_reasons) if part_reasons else None
                comp_key = (tid, var, rep, "e2e", None, rec_turn, False)
                comp_chk = IngestedMetricCheck(
                    test_id=tid,
                    test_hash=state_chk.test_hash,
                    variant=var,
                    repeat=rep,
                    metric="e2e",
                    status=composite_status,
                    reason=comp_reason,
                    turn=rec_turn,
                    kind="e2e",
                    seed=state_chk.seed,
                    session_id=state_chk.session_id,
                    event_id=state_chk.event_id,
                    fact_source="composite(e2e-expected-state,final_judge)",
                    is_diagnostic=False,
                    is_e2e_diagnostic_link=False,
                )
                # Replace any precomputed e2e entry from the SAME record with recomputed composite
                check_key_map[comp_key] = [comp_chk]

        # System outcome
        so = rec.get("system_outcome")
        if isinstance(so, Mapping):
            s_key = (
                str(so.get("test_id") or rec.get("test_id") or ""),
                str(so.get("variant") or rec.get("variant") or "default"),
                int(so.get("repeat") or rec.get("repeat") or 1),
            )
            if s_key not in seen_system_keys:
                seen_system_keys.add(s_key)
                ingested.system_outcomes.append(
                    SystemOutcomeRecord(
                        test_id=s_key[0],
                        test_hash=so.get("test_hash"),
                        variant=s_key[1],
                        repeat=s_key[2],
                        status=so["status"],
                        reason=so.get("reason"),
                        details=dict(so.get("details") or {}),
                    )
                )

        # Chain report (always deterministically reconciled with judge verdicts & completeness)
        cr = rec.get("chain_report")
        if isinstance(cr, Mapping):
            rec_for_chain: Mapping[str, Any] = rec
            chain_sids = list(rec.get("session_ids") or ())
            if rec_session_id and rec_session_id not in chain_sids:
                chain_sids.append(rec_session_id)
            for csid in chain_sids:
                cproof = ingested.scope_proofs.get(("session", str(csid)))
                if cproof is not None and not cproof.complete and cproof.event_count > 0:
                    rec_for_chain = {
                        **dict(rec),
                        "completeness": {"complete": False, "reason": cproof.reason or "incomplete_scope"},
                    }
                    break
            reconciled_cr = reconcile_chain_report_with_judge(
                rec_for_chain,
                pinned_instruction_hash=pinned_instruction_hash,
                pinned_rubric_hashes=pinned_rubric_hashes,
                pinned_criteria_by_key=pinned_criteria_by_key,
            )
            assert reconciled_cr is not None
            c_key = (
                str(reconciled_cr.get("chain_id") or rec.get("test_id") or ""),
                str(reconciled_cr.get("variant") or rec.get("variant") or "default"),
                int(reconciled_cr.get("repeat") or rec.get("repeat") or 1),
            )
            if c_key not in seen_chain_keys:
                seen_chain_keys.add(c_key)
                ingested.chain_reports.append(
                    ChainReportRecord(
                        chain_id=c_key[0],
                        chain_hash=reconciled_cr.get("chain_hash"),
                        variant=c_key[1],
                        repeat=c_key[2],
                        status=reconciled_cr["status"],
                        passed_turns=int(reconciled_cr.get("passed_turns", 0)),
                        total_turns=int(reconciled_cr.get("total_turns", 0)),
                        first_divergence=reconciled_cr.get("first_divergence"),
                        last_proven_turn=reconciled_cr.get("last_proven_turn"),
                        turns=tuple(reconciled_cr.get("turns") or ()),
                    )
                )

    # Step 4: Collapse idempotent duplicate observations & flag conflicting outcomes under same key.
    for key in sorted(check_key_map.keys(), key=str):
        items = check_key_map[key]
        if len(items) == 1:
            ingested.metric_checks.append(items[0])
            continue

        distinct_statuses = {c.status for c in items}
        if len(distinct_statuses) == 1:
            ingested.duplicate_observations_collapsed += len(items) - 1
            ingested.metric_checks.append(items[0])
        else:
            first = items[0]
            detail = (
                f"Conflicting outcomes {sorted(distinct_statuses)} for "
                f"({first.test_id}, variant={first.variant}, repeat={first.repeat}, metric={first.metric})"
            )
            ingested.conflicts.append(
                ObservationConflict(
                    kind="conflicting_metric_outcome",
                    key=f"{first.test_id}:{first.variant}:r{first.repeat}:{first.metric}",
                    detail=detail,
                    affected_metrics=(first.metric,),
                    affected_test_id=first.test_id,
                    affected_variant=first.variant,
                    affected_repeat=first.repeat,
                )
            )
            ingested.metric_checks.append(
                IngestedMetricCheck(
                    test_id=first.test_id,
                    test_hash=first.test_hash,
                    variant=first.variant,
                    repeat=first.repeat,
                    metric=first.metric,
                    status="incomplete",
                    reason=f"conflicting_outcomes:{','.join(sorted(distinct_statuses))}",
                    turn=first.turn,
                    kind=first.kind,
                    slice_key=first.slice_key,
                    seed=first.seed,
                    session_id=first.session_id,
                    event_id=first.event_id,
                    fact_source=first.fact_source,
                    input_ref=first.input_ref,
                    is_diagnostic=first.is_diagnostic,
                    is_e2e_diagnostic_link=first.is_e2e_diagnostic_link,
                    is_fixture=first.is_fixture,
                    fixture_source=first.fixture_source,
                    judge_record=first.judge_record,
                    rubric_hash=first.rubric_hash,
                )
            )

    ingested.events.sort(key=lambda e: (e.scope_kind, e.scope_id, e.seq, e.event_id))
    return ingested


# ---------------------------------------------------------------------------
# 3. Usage, Latency P50/P95 & Measured GPU Cost Accounting (F05-T04, F05-T05)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LatencySeriesSummary:
    """Explicit P50/P95 latency series with sample description, count, unit, and method."""

    name: str
    sample_description: str
    unit: str
    method: str
    sample_size: int
    excluded_count: int
    min_s: float | None
    p50_s: float | None
    p95_s: float | None
    max_s: float | None
    budget_p95_s: float | None = None
    within_budget: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _make_latency_series(
    *,
    name: str,
    sample_description: str,
    values_s: Sequence[float],
    excluded_count: int,
    budget_p95_s: float | None = None,
) -> LatencySeriesSummary:
    ordered = sorted(float(v) for v in values_s)
    p50 = compute_percentile(ordered, 0.50)
    p95 = compute_percentile(ordered, 0.95)
    within = (p95 <= budget_p95_s) if (budget_p95_s is not None and p95 is not None) else None
    return LatencySeriesSummary(
        name=name,
        sample_description=sample_description,
        unit="seconds",
        method=PERCENTILE_METHOD,
        sample_size=len(ordered),
        excluded_count=excluded_count,
        min_s=ordered[0] if ordered else None,
        p50_s=p50,
        p95_s=p95,
        max_s=ordered[-1] if ordered else None,
        budget_p95_s=budget_p95_s,
        within_budget=within,
    )


def _compute_usage_and_cost_bucket(
    events: Sequence[NormalizedEvent],
    *,
    judge_calls: int,
    scope_proofs: Mapping[tuple[str, str], ScopeCompletenessProof],
    gpu_hourly_rate_usd: float | None,
    include_scripted_in_totals: bool = False,
) -> dict[str, Any]:
    """Compute logical requests, physical sends, token usage coverage, and measured GPU cost for one slice."""
    # Deduplicate identical events first (idempotency!)
    seen_sigs: dict[str, str] = {}
    unique_events: list[NormalizedEvent] = []
    for ev in events:
        sig = _event_identity_signature(ev)
        if ev.event_id in seen_sigs and seen_sigs[ev.event_id] == sig:
            continue
        seen_sigs[ev.event_id] = sig
        unique_events.append(ev)

    affected_scopes = {(ev.scope_kind, ev.scope_id) for ev in unique_events}
    any_scope_incomplete = any(
        (sk in scope_proofs and not scope_proofs[sk].complete) for sk in affected_scopes
    )
    incomplete_scope_reasons = sorted(
        {
            scope_proofs[sk].reason or "incomplete_scope"
            for sk in affected_scopes
            if sk in scope_proofs and not scope_proofs[sk].complete
        }
    )

    preflight_not_sent = 0
    # Keyed by (scope_kind, scope_id, model_call_id)
    logical_keys: set[tuple[str, str, str]] = set()
    scripted_logical_keys: set[tuple[str, str, str]] = set()
    # Keyed by (scope_kind, scope_id, model_call_id, attempt_no)
    started_attempts: set[tuple[str, str, str, int]] = set()
    finished_attempts: dict[tuple[str, str, str, int], NormalizedEvent] = {}
    scripted_attempts: set[tuple[str, str, str, int]] = set()

    for ev in unique_events:
        if ev.kind == "model.preflight":
            if ev.payload.get("sent") is False:
                preflight_not_sent += 1
            continue

        if ev.kind not in ("model.started", "model.finished"):
            continue

        mc_id = ev.model_call_id or ev.event_id
        att_no = int(ev.attempt_no) if ev.attempt_no is not None else 1
        lkey = (ev.scope_kind, ev.scope_id, mc_id)
        akey = (ev.scope_kind, ev.scope_id, mc_id, att_no)

        if ev.is_fixture and not include_scripted_in_totals:
            scripted_logical_keys.add(lkey)
            scripted_attempts.add(akey)
            continue

        logical_keys.add(lkey)
        if ev.kind == "model.started":
            started_attempts.add(akey)
        elif ev.kind == "model.finished":
            finished_attempts[akey] = ev

    all_attempt_keys = started_attempts | set(finished_attempts.keys())
    unterminated_attempts = len(started_attempts - set(finished_attempts.keys()))
    physical_sends = len(all_attempt_keys)

    replies_received = 0
    reply_logical_keys: set[tuple[str, str, str]] = set()
    known_input_sends = 0
    known_output_sends = 0
    known_both_usage_sends = 0
    confirmed_input_tokens = 0
    confirmed_output_tokens = 0

    measured_gpu_sends = 0
    confirmed_gpu_seconds = 0.0
    sessions_with_attempt_gpu: set[tuple[str, str]] = set()
    engine_duration_sends = 0
    confirmed_engine_total_s = 0.0
    client_elapsed_sends = 0
    confirmed_client_elapsed_s = 0.0
    measured_ttft_sends = 0
    ttft_values_s: list[float] = []
    ttft_missing_reasons: list[str] = []
    ttft_per_attempt: list[dict[str, Any]] = []

    for akey in sorted(all_attempt_keys):
        ev = finished_attempts.get(akey)
        if ev is None:
            ttft_missing_reasons.append("unterminated_model_attempt")
            ttft_per_attempt.append(
                {
                    "scope_kind": akey[0],
                    "scope_id": akey[1],
                    "model_call_id": akey[2],
                    "attempt_no": akey[3],
                    "ttft_s": None,
                    "missing_reason": "unterminated_model_attempt",
                }
            )
            continue
        p = ev.payload
        if p.get("status") == "ok":
            replies_received += 1
            reply_logical_keys.add((akey[0], akey[1], akey[2]))

        in_tok, out_tok = _extract_usage_tokens(p)
        if in_tok is not None:
            known_input_sends += 1
            confirmed_input_tokens += in_tok
        if out_tok is not None:
            known_output_sends += 1
            confirmed_output_tokens += out_tok
        if in_tok is not None and out_tok is not None:
            known_both_usage_sends += 1

        gpu_s = _extract_measured_gpu_seconds(p)
        if gpu_s is not None:
            measured_gpu_sends += 1
            confirmed_gpu_seconds += gpu_s
            sessions_with_attempt_gpu.add((akey[0], akey[1]))

        eng_s = _extract_engine_total_duration_s(p)
        if eng_s is not None:
            engine_duration_sends += 1
            confirmed_engine_total_s += eng_s

        elap_s = _extract_monotonic_duration_s(p)
        if elap_s is not None:
            client_elapsed_sends += 1
            confirmed_client_elapsed_s += elap_s

        ttft_s = _extract_ttft_seconds(p)
        if ttft_s is not None:
            measured_ttft_sends += 1
            ttft_values_s.append(ttft_s)
            ttft_per_attempt.append(
                {
                    "scope_kind": akey[0],
                    "scope_id": akey[1],
                    "model_call_id": akey[2],
                    "attempt_no": akey[3],
                    "ttft_s": ttft_s,
                    "missing_reason": None,
                }
            )
        else:
            miss_r = str(p.get("ttft_missing_reason") or "missing_ttft_marker")
            ttft_missing_reasons.append(miss_r)
            ttft_per_attempt.append(
                {
                    "scope_kind": akey[0],
                    "scope_id": akey[1],
                    "model_call_id": akey[2],
                    "attempt_no": akey[3],
                    "ttft_s": None,
                    "missing_reason": miss_r,
                }
            )

    # Check session-level measured GPU time on session.closed ONLY when no per-attempt GPU was recorded
    # for that session (NEVER double-counting GPU totals and never masking missing per-attempt samples!).
    session_level_gpu_sessions: set[tuple[str, str]] = set()
    for ev in unique_events:
        if ev.kind == "session.closed":
            sk_pair = (ev.scope_kind, ev.scope_id)
            if sk_pair in sessions_with_attempt_gpu or sk_pair in session_level_gpu_sessions:
                continue
            gpu_s = _extract_measured_gpu_seconds(ev.payload)
            if gpu_s is not None:
                confirmed_gpu_seconds += gpu_s
                session_level_gpu_sessions.add(sk_pair)

    data_complete_for_usage = (
        not any_scope_incomplete
        and unterminated_attempts == 0
        and (physical_sends == 0 or known_both_usage_sends == physical_sends)
    )
    total_input_tokens: int | None = confirmed_input_tokens if data_complete_for_usage else None
    total_output_tokens: int | None = confirmed_output_tokens if data_complete_for_usage else None

    has_any_gpu_meas = measured_gpu_sends > 0 or bool(session_level_gpu_sessions)
    measured_gpu_hours: float | None = (confirmed_gpu_seconds / 3600.0) if has_any_gpu_meas else None
    measured_cost_usd: float | None = (
        measured_gpu_hours * float(gpu_hourly_rate_usd)
        if (measured_gpu_hours is not None and gpu_hourly_rate_usd is not None)
        else None
    )

    gpu_complete = (
        not any_scope_incomplete
        and unterminated_attempts == 0
        and (
            (physical_sends == 0 and not affected_scopes)
            or (physical_sends == 0 and not any_scope_incomplete)
            or (physical_sends > 0 and measured_gpu_sends == physical_sends)
            or (
                bool(session_level_gpu_sessions)
                and not sessions_with_attempt_gpu
                and affected_scopes.issubset(session_level_gpu_sessions)
            )
        )
    )
    if physical_sends == 0 and not any_scope_incomplete:
        total_gpu_hours: float | None = 0.0
        total_cost_usd: float | None = 0.0 if gpu_hourly_rate_usd is not None else None
    else:
        total_gpu_hours = measured_gpu_hours if (gpu_complete and has_any_gpu_meas) else None
        total_cost_usd = (
            total_gpu_hours * float(gpu_hourly_rate_usd)
            if (total_gpu_hours is not None and gpu_hourly_rate_usd is not None)
            else None
        )

    usage_ratio = (known_both_usage_sends / physical_sends) if physical_sends > 0 else None
    gpu_ratio = (measured_gpu_sends / physical_sends) if physical_sends > 0 else None
    ttft_ratio = (measured_ttft_sends / physical_sends) if physical_sends > 0 else None

    cost_incomplete_reasons: list[str] = list(incomplete_scope_reasons)
    if unterminated_attempts > 0:
        cost_incomplete_reasons.append(f"unterminated_model_attempts:{unterminated_attempts}")
    if physical_sends > 0 and measured_gpu_sends < physical_sends and not (
        bool(session_level_gpu_sessions)
        and not sessions_with_attempt_gpu
        and affected_scopes.issubset(session_level_gpu_sessions)
    ):
        cost_incomplete_reasons.append(f"missing_gpu_measurement:{measured_gpu_sends}/{physical_sends}")
    if gpu_hourly_rate_usd is None:
        cost_incomplete_reasons.append("unknown_gpu_hourly_rate")

    return {
        "logical_requests": len(logical_keys),
        "physical_sends": physical_sends,
        "replies_received": replies_received,
        "logical_replies_received": len(reply_logical_keys),
        "preflight_not_sent": preflight_not_sent,
        "unterminated_attempts": unterminated_attempts,
        "scripted_logical_requests": len(scripted_logical_keys),
        "scripted_physical_sends": len(scripted_attempts),
        "judge_calls": int(judge_calls),
        "tokens": {
            "unit": "tokens",
            "confirmed_input_tokens": confirmed_input_tokens,
            "confirmed_output_tokens": confirmed_output_tokens,
            "total_input_tokens": total_input_tokens,
            "total_output_tokens": total_output_tokens,
            "usage_coverage": {
                "known_sends": known_both_usage_sends,
                "known_input_sends": known_input_sends,
                "known_output_sends": known_output_sends,
                "total_sends": physical_sends,
                "ratio": usage_ratio,
                "label": f"{known_both_usage_sends}/{physical_sends}",
            },
        },
        "duration": {
            "unit": "seconds",
            "confirmed_client_elapsed_s": confirmed_client_elapsed_s if client_elapsed_sends > 0 else (0.0 if physical_sends == 0 and not any_scope_incomplete else None),
            "client_elapsed_sends_covered": client_elapsed_sends,
            "diagnostic_engine_total_duration_s": confirmed_engine_total_s if engine_duration_sends > 0 else None,
            "engine_duration_sends_covered": engine_duration_sends,
        },
        "ttft": {
            **_make_latency_series(
                name="ttft",
                sample_description="Measured server TTFT across unique physical model sends",
                values_s=ttft_values_s,
                excluded_count=physical_sends - measured_ttft_sends,
                budget_p95_s=None,
            ).to_dict(),
            "coverage": {
                "measured_sends": measured_ttft_sends,
                "total_sends": physical_sends,
                "missing_sends": physical_sends - measured_ttft_sends,
                "ratio": ttft_ratio,
                "label": f"{measured_ttft_sends}/{physical_sends}",
            },
            "missing_reasons": sorted(set(ttft_missing_reasons)),
            "per_attempt": ttft_per_attempt,
        },
        "gpu": {
            "unit": "hours",
            "seconds_unit": "seconds",
            "currency": "USD",
            "gpu_hourly_rate_usd": float(gpu_hourly_rate_usd) if gpu_hourly_rate_usd is not None else None,
            "measured_gpu_seconds": confirmed_gpu_seconds if has_any_gpu_meas else None,
            "measured_gpu_hours": measured_gpu_hours,
            "measured_cost_usd": measured_cost_usd,
            "total_gpu_hours": total_gpu_hours,
            "total_cost_usd": total_cost_usd,
            "gpu_coverage": {
                "measured_sends": measured_gpu_sends,
                "total_sends": physical_sends,
                "ratio": gpu_ratio,
                "label": f"{measured_gpu_sends}/{physical_sends}",
            },
            "incomplete_reasons": cost_incomplete_reasons,
        },
    }


def _compute_latency_report_from_events(
    events: Sequence[NormalizedEvent],
    *,
    e2e_session_ids: set[str] | None = None,
    minimal_path_budget_s: float = MINIMAL_PATH_P95_BUDGET_S,
) -> dict[str, Any]:
    """Compute separate P50/P95 latency series strictly from monotonic/observed boundaries (``F05-T05``, ``O-06`` 06.7).

    Clock isolation rule (``O-06-T10``):
    - Prefer monotonic ``duration_ns`` / ``elapsed_ns`` / ``wait_ns`` / ``minimal_e2e_ns`` and
      wall-clock ``observed_at_utc`` over scenario ``ts``.
    - Fall back to ``ts`` ONLY for legacy v1 records that carry neither monotonic durations nor
      ``observed_at_utc``.
    """
    by_session: dict[str, list[NormalizedEvent]] = defaultdict(list)
    physical_vals: list[float] = []
    physical_excluded = 0
    logical_parts: dict[tuple[str, str, str], list[float | None]] = defaultdict(list)

    started_attempts: set[tuple[str, str, str, int]] = set()
    finished_attempts: dict[tuple[str, str, str, int], NormalizedEvent] = {}
    wait_vals: list[float] = []
    observed_instants: list[datetime] = []

    for ev in events:
        if ev.observed_at_utc:
            obs_dt = _parse_utc_iso(ev.observed_at_utc)
            if obs_dt is not None:
                observed_instants.append(obs_dt)

        if ev.scope_kind == "session":
            by_session[ev.scope_id].append(ev)

        w_s = _extract_monotonic_wait_s(ev.payload)
        if w_s is not None:
            wait_vals.append(w_s)

        if ev.kind == "model.started" and not ev.is_fixture:
            mc_id = ev.model_call_id or ev.event_id
            att_no = int(ev.attempt_no) if ev.attempt_no is not None else 1
            started_attempts.add((ev.scope_kind, ev.scope_id, mc_id, att_no))
        elif ev.kind == "model.finished" and not ev.is_fixture:
            mc_id = ev.model_call_id or ev.event_id
            att_no = int(ev.attempt_no) if ev.attempt_no is not None else 1
            akey = (ev.scope_kind, ev.scope_id, mc_id, att_no)
            finished_attempts[akey] = ev
            lkey = (ev.scope_kind, ev.scope_id, mc_id)
            mon_s = _extract_monotonic_duration_s(ev.payload)
            if mon_s is not None:
                physical_vals.append(mon_s)
                logical_parts[lkey].append(mon_s)
            else:
                physical_excluded += 1
                logical_parts[lkey].append(None)

    all_attempt_keys = started_attempts | set(finished_attempts.keys())
    ttft_vals: list[float] = []
    ttft_missing_reasons: list[str] = []
    ttft_per_attempt: list[dict[str, Any]] = []
    for akey in sorted(all_attempt_keys):
        ev = finished_attempts.get(akey)
        if ev is None:
            ttft_missing_reasons.append("unterminated_model_attempt")
            ttft_per_attempt.append(
                {
                    "scope_kind": akey[0],
                    "scope_id": akey[1],
                    "model_call_id": akey[2],
                    "attempt_no": akey[3],
                    "ttft_s": None,
                    "missing_reason": "unterminated_model_attempt",
                }
            )
            continue
        ts_val = _extract_ttft_seconds(ev.payload)
        if ts_val is not None:
            ttft_vals.append(ts_val)
            ttft_per_attempt.append(
                {
                    "scope_kind": akey[0],
                    "scope_id": akey[1],
                    "model_call_id": akey[2],
                    "attempt_no": akey[3],
                    "ttft_s": ts_val,
                    "missing_reason": None,
                }
            )
        else:
            m_reason = str(ev.payload.get("ttft_missing_reason") or "missing_ttft_marker")
            ttft_missing_reasons.append(m_reason)
            ttft_per_attempt.append(
                {
                    "scope_kind": akey[0],
                    "scope_id": akey[1],
                    "model_call_id": akey[2],
                    "attempt_no": akey[3],
                    "ttft_s": None,
                    "missing_reason": m_reason,
                }
            )

    logical_vals: list[float] = []
    logical_excluded = 0
    for parts in logical_parts.values():
        if any(p is None for p in parts):
            logical_excluded += 1
        else:
            logical_vals.append(sum(p for p in parts if p is not None))

    e2e_vals: list[float] = []
    e2e_excluded = 0
    minimal_vals: list[float] = []
    minimal_excluded = 0

    for sid, sevents in sorted(by_session.items()):
        sevents_sorted = sorted(sevents, key=lambda e: (e.seq, e.event_id))
        opened = [e for e in sevents_sorted if e.kind == "session.opened"]
        closed = [e for e in sevents_sorted if e.kind == "session.closed"]

        is_e2e = (e2e_session_ids is None) or (sid in e2e_session_ids)
        if is_e2e and (opened or closed):
            if opened and closed:
                # Priority 1: monotonic duration_ns / session_duration_ns (immune to scenario ts shift!)
                mon_sess_s = _extract_monotonic_duration_s(closed[-1].payload)
                if mon_sess_s is not None:
                    e2e_vals.append(mon_sess_s)
                else:
                    # Legacy v1 fallback when monotonic duration_ns is absent (do NOT subtract
                    # JournalStore auto-stamped observed_at_utc which reflects fast replay/test wall time!)
                    t0 = _parse_utc_iso(opened[0].ts)
                    t1 = _parse_utc_iso(closed[-1].ts)
                    if t0 is not None and t1 is not None and (t1 - t0).total_seconds() >= 0.0:
                        e2e_vals.append((t1 - t0).total_seconds())
                    else:
                        e2e_excluded += 1
            else:
                e2e_excluded += 1

        # Minimal work path (prompt -> assistant answer, NO human clarification wait!):
        # Matches operations.md & U-P3 metrics.py: 0 clarification questions, 1 agent run,
        # 1 handle read (or direct work turn without human wait when tagged).
        mode = opened[0].payload.get("mode") if opened else None
        if mode is not None and mode != "work":
            continue
        user_indices = [
            idx
            for idx, ev in enumerate(sevents_sorted)
            if ev.kind == "message"
            and ev.payload.get("public_kind", "message") == "message"
            and ev.payload.get("speaker") == "user"
        ]
        for pos, start_idx in enumerate(user_indices):
            end_idx = user_indices[pos + 1] if pos + 1 < len(user_indices) else len(sevents_sorted)
            segment = sevents_sorted[start_idx:end_idx]
            prompt_ev = segment[0]
            answer_idx: int | None = None
            for seg_i in range(1, len(segment)):
                ev = segment[seg_i]
                if (
                    ev.kind == "message"
                    and ev.payload.get("public_kind", "message") == "message"
                    and ev.payload.get("speaker") == "assistant"
                ):
                    answer_idx = seg_i
                    break
            if answer_idx is None:
                minimal_excluded += 1
                continue
            turn_events = segment[: answer_idx + 1]
            answer_ev = segment[answer_idx]
            question_count = sum(
                1
                for ev in turn_events
                if (ev.kind == "message" and ev.payload.get("public_kind") == "question")
                or (ev.kind == "tool.finished" and ev.payload.get("name") == "ask-user")
            )
            human_wait = any(
                ev.payload.get("includes_human_wait") is True for ev in turn_events
            )
            agent_runs = sum(1 for ev in turn_events if ev.kind == "agent.started")
            handle_reads = sum(
                1
                for ev in turn_events
                if ev.kind == "tool.finished"
                and isinstance(ev.payload.get("name"), str)
                and "." in str(ev.payload["name"])
            )
            model_finished = [ev for ev in turn_events if ev.kind == "model.finished" and not ev.is_fixture]
            logical_ids = {ev.model_call_id or ev.event_id for ev in model_finished}
            ok_replies = sum(1 for ev in model_finished if ev.payload.get("status") == "ok")

            if (
                question_count == 0
                and not human_wait
                and agent_runs == 1
                and handle_reads == 1
                and len(logical_ids) == 4
                and ok_replies == 4
            ):
                # Priority 1: sender monotonic minimal_e2e_ns (O-06 item 8 / O-01 01.4)
                min_e2e_s = _extract_minimal_e2e_s(answer_ev.payload)
                if min_e2e_s is None:
                    for tev in reversed(turn_events):
                        min_e2e_s = _extract_minimal_e2e_s(tev.payload)
                        if min_e2e_s is not None:
                            break
                if min_e2e_s is not None:
                    minimal_vals.append(min_e2e_s)
                else:
                    # Priority 2: monotonic duration_ns on answer event
                    mon_ans_s = _extract_monotonic_duration_s(answer_ev.payload)
                    if mon_ans_s is not None:
                        minimal_vals.append(mon_ans_s)
                    else:
                        # Legacy v1 fallback when monotonic minimal_e2e_ns / duration_ns is absent
                        t0 = _parse_utc_iso(prompt_ev.ts)
                        t1 = _parse_utc_iso(answer_ev.ts)
                        if t0 is not None and t1 is not None and (t1 - t0).total_seconds() >= 0.0:
                            minimal_vals.append((t1 - t0).total_seconds())
                        else:
                            minimal_excluded += 1
            else:
                minimal_excluded += 1

    total_phys_for_ttft = len(all_attempt_keys)
    measured_ttft = len(ttft_vals)
    ttft_series = {
        **_make_latency_series(
            name="ttft",
            sample_description="Measured server TTFT across unique physical model sends",
            values_s=ttft_vals,
            excluded_count=total_phys_for_ttft - measured_ttft,
            budget_p95_s=None,
        ).to_dict(),
        "coverage": {
            "measured_sends": measured_ttft,
            "total_sends": total_phys_for_ttft,
            "missing_sends": total_phys_for_ttft - measured_ttft,
            "ratio": (measured_ttft / total_phys_for_ttft) if total_phys_for_ttft > 0 else None,
            "label": f"{measured_ttft}/{total_phys_for_ttft}",
        },
        "missing_reasons": sorted(set(ttft_missing_reasons)),
        "per_attempt": ttft_per_attempt,
    }

    obs_window: dict[str, Any] = {
        "source": "observed_at_utc" if observed_instants else None,
        "start_utc": min(observed_instants).isoformat() if observed_instants else None,
        "end_utc": max(observed_instants).isoformat() if observed_instants else None,
        "events_with_observed_at_utc": len(observed_instants),
    }

    return {
        "e2e_sessions": _make_latency_series(
            name="e2e_sessions",
            sample_description="Closed e2e sessions measured via monotonic duration_ns or observed_at_utc boundaries",
            values_s=e2e_vals,
            excluded_count=e2e_excluded,
            budget_p95_s=None,
        ).to_dict(),
        "minimal_work_path": _make_latency_series(
            name="minimal_work_path",
            sample_description=(
                "Minimal working path from user prompt to assistant answer without human wait "
                "(1 agent run, 1 handle read, 4 ok logical model calls, 0 clarification questions)"
            ),
            values_s=minimal_vals,
            excluded_count=minimal_excluded,
            budget_p95_s=float(minimal_path_budget_s),
        ).to_dict(),
        "model_physical_attempts": _make_latency_series(
            name="model_physical_attempts",
            sample_description="Candidate physical model.finished attempts with valid monotonic duration_ns/elapsed_ns",
            values_s=physical_vals,
            excluded_count=physical_excluded,
            budget_p95_s=None,
        ).to_dict(),
        "model_logical_calls": _make_latency_series(
            name="model_logical_calls",
            sample_description="Candidate logical model calls (sum of physical attempt durations per model_call_id)",
            values_s=logical_vals,
            excluded_count=logical_excluded,
            budget_p95_s=None,
        ).to_dict(),
        "ttft": ttft_series,
        "human_wait": _make_latency_series(
            name="human_wait",
            sample_description="Recorded monotonic human wait durations (wait_ns)",
            values_s=wait_vals,
            excluded_count=0,
            budget_p95_s=None,
        ).to_dict(),
        "observed_window_utc": obs_window,
    }


def compute_usage_cost_latency(
    ingested: IngestedObservations,
    *,
    gpu_hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    minimal_path_budget_s: float = MINIMAL_PATH_P95_BUDGET_S,
    sqlite_engine: Engine | None = None,
    sqlite_window: tuple[str, str] | None = None,
    extra_unit_keys: set[tuple[str, str, int]] | None = None,
) -> dict[str, Any]:
    """Compute usage, latency P50/P95, TTFT, and measured GPU cost at test, pass, role, and cycle levels.

    Separates planned observations from ``extra_observations`` and judge calls, never double-counting
    ``session.closed`` GPU totals. When ``sqlite_engine`` + ``sqlite_window`` are provided, also runs
    real U-P3 ``compute_sli_report``, ``compute_latency_stats``, and ``compute_resource_stats``.
    """
    extra_keys = extra_unit_keys or set()
    by_test_events: dict[str, list[NormalizedEvent]] = defaultdict(list)
    by_test_judge: dict[str, int] = defaultdict(int)
    by_pass_events: dict[int, list[NormalizedEvent]] = defaultdict(list)
    by_pass_judge: dict[int, int] = defaultdict(int)
    by_role_events: dict[str, list[NormalizedEvent]] = defaultdict(list)
    planned_events: list[NormalizedEvent] = []
    extra_events_list: list[NormalizedEvent] = []
    planned_judge = 0
    extra_judge = 0
    e2e_session_ids: set[str] = set()

    for rec_dict, rec_events in ingested.events_by_record:
        tid = str(rec_dict.get("test_id") or "unknown")
        var = str(rec_dict.get("variant") or "default")
        rep = int(rec_dict.get("repeat") or 1)
        tkey = f"{tid}::{var}::r{rep}"
        j_cnt = len(rec_dict.get("judge_results") or {})
        is_extra = rec_dict.get("kind") != "system" and (tid, var, rep) in extra_keys
        if is_extra:
            extra_events_list.extend(rec_events)
            extra_judge += j_cnt
        else:
            planned_events.extend(rec_events)
            planned_judge += j_cnt
        by_test_events[tkey].extend(rec_events)
        by_test_judge[tkey] += j_cnt
        by_pass_events[rep].extend(rec_events)
        by_pass_judge[rep] += j_cnt
        for ev in rec_events:
            if ev.role:
                norm_role = "local_agent" if ev.role == "local" else str(ev.role)
                by_role_events[norm_role].append(ev)
        if rec_dict.get("kind") == "e2e" and rec_dict.get("session_id"):
            e2e_session_ids.add(str(rec_dict["session_id"]))

    by_test: dict[str, Any] = {}
    for tkey in sorted(by_test_events.keys()):
        bucket = _compute_usage_and_cost_bucket(
            by_test_events[tkey],
            judge_calls=by_test_judge[tkey],
            scope_proofs=ingested.scope_proofs,
            gpu_hourly_rate_usd=gpu_hourly_rate_usd,
        )
        safe_key = tkey
        try:
            assert_no_secrets({tkey: None}, path="$.by_test_key_check")
        except Exception:  # noqa: BLE001
            parts = tkey.split("::")
            suffix = "::".join(parts[1:]) if len(parts) > 1 else ""
            digest = hashlib.sha256(tkey.encode("utf-8")).hexdigest()[:16]
            safe_key = f"hash:{digest}::{suffix}" if suffix else f"hash:{digest}"
            bucket["test_key"] = tkey
        by_test[safe_key] = bucket

    by_pass: dict[str, Any] = {}
    for rep in sorted(by_pass_events.keys()):
        by_pass[str(rep)] = _compute_usage_and_cost_bucket(
            by_pass_events[rep],
            judge_calls=by_pass_judge[rep],
            scope_proofs=ingested.scope_proofs,
            gpu_hourly_rate_usd=gpu_hourly_rate_usd,
        )

    by_role: dict[str, Any] = {}
    for rname in sorted(by_role_events.keys()):
        by_role[rname] = _compute_usage_and_cost_bucket(
            by_role_events[rname],
            judge_calls=0,
            scope_proofs=ingested.scope_proofs,
            gpu_hourly_rate_usd=gpu_hourly_rate_usd,
        )

    cycle_bucket = _compute_usage_and_cost_bucket(
        ingested.events,
        judge_calls=ingested.judge_calls,
        scope_proofs=ingested.scope_proofs,
        gpu_hourly_rate_usd=gpu_hourly_rate_usd,
    )
    planned_bucket = _compute_usage_and_cost_bucket(
        planned_events if extra_keys else ingested.events,
        judge_calls=planned_judge if extra_keys else ingested.judge_calls,
        scope_proofs=ingested.scope_proofs,
        gpu_hourly_rate_usd=gpu_hourly_rate_usd,
    )
    extra_bucket = _compute_usage_and_cost_bucket(
        extra_events_list,
        judge_calls=extra_judge,
        scope_proofs=ingested.scope_proofs,
        gpu_hourly_rate_usd=gpu_hourly_rate_usd,
    )
    latency_section = _compute_latency_report_from_events(
        ingested.events,
        e2e_session_ids=e2e_session_ids if e2e_session_ids else None,
        minimal_path_budget_s=minimal_path_budget_s,
    )

    result: dict[str, Any] = {
        "pricing": {
            "gpu_hourly_rate_usd": float(gpu_hourly_rate_usd) if gpu_hourly_rate_usd is not None else None,
            "currency": "USD",
            "rate_source": "RD-003",
        },
        "judge_calls": ingested.judge_calls,
        "cycle": cycle_bucket,
        "planned_cycle": planned_bucket,
        "extra_observations": extra_bucket,
        "by_role": by_role,
        "by_pass": by_pass,
        "by_test": by_test,
        "latency": latency_section,
        "observed_window_utc": latency_section["observed_window_utc"],
    }

    if sqlite_engine is not None and sqlite_window is not None:
        from_utc, to_utc = sqlite_window
        sli = compute_sli_report(sqlite_engine, env="eval", from_utc=from_utc, to_utc=to_utc)
        lat = compute_latency_stats(
            sqlite_engine,
            env="eval",
            from_utc=from_utc,
            to_utc=to_utc,
            minimal_path_budget_s=minimal_path_budget_s,
        )
        res = compute_resource_stats(
            sqlite_engine,
            env="eval",
            from_utc=from_utc,
            to_utc=to_utc,
            gpu_hourly_rate_usd=gpu_hourly_rate_usd,
        )
        result["u_p3_metrics_crosscheck"] = {
            "sli": {
                "valid_pct": sli.valid_pct,
                "valid_numerator": sli.valid_numerator,
                "valid_denominator": sli.valid_denominator,
                "physical_model_attempts": sli.physical_model_attempts,
                "logical_model_calls_with_reply": sli.logical_model_calls_with_reply,
                "preflight_not_sent_count": sli.preflight_not_sent_count,
                "completed_pct": sli.completed_pct,
            },
            "latency": {
                "sessions_p50_s": lat.sessions.p50_s,
                "sessions_p95_s": lat.sessions.p95_s,
                "model_physical_p50_s": lat.model_physical_attempts.p50_s,
                "model_physical_p95_s": lat.model_physical_attempts.p95_s,
                "model_logical_p50_s": lat.model_logical_calls.p50_s,
                "model_logical_p95_s": lat.model_logical_calls.p95_s,
                "minimal_work_path_p50_s": lat.minimal_work_path.p50_s,
                "minimal_work_path_p95_s": lat.minimal_work_path.p95_s,
                "minimal_work_path_within_budget": lat.minimal_work_path.within_budget,
            },
            "resources": {
                "gpu_hourly_rate_usd": res.gpu_hourly_rate_usd,
                "currency": res.currency,
                "gpu_coverage_label": res.gpu_coverage_label,
                "measured_gpu_hours": res.measured_gpu_hours,
                "measured_cost_usd": res.measured_cost_usd,
                "total_gpu_hours": res.total_gpu_hours,
                "total_cost_usd": res.total_cost_usd,
            },
        }
    return result


# ---------------------------------------------------------------------------
# 4. Summary Integrity, Zero vs Unknown Applicability & Human Decision (F05-T03)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HumanReleaseDecision:
    """Explicit human release decision stored with ``summary.json`` (never automated)."""

    status: DecisionStatus = "pending"
    rationale: str | None = None
    decided_by: str | None = None
    decided_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _metric_category_name(metric: str) -> str:
    if metric in DIAGNOSTIC_RB_METRICS:
        return "diagnostic_rb"
    if metric in DIAGNOSTIC_JUDGE_METRICS:
        return "diagnostic_judge"
    if metric == E2E_STATE_METRIC:
        return "e2e_state"
    if metric == "e2e":
        return "e2e_composite"
    if metric in ("fmt-json", "fmt-schema"):
        return "format"
    if metric.startswith("judge-"):
        return "primary_judge"
    return "primary_rb"


def build_summary_row(
    *,
    metric: str,
    checks: Sequence[IngestedMetricCheck],
    expected_units: Sequence[tuple[str, int, Sequence[str]]] | None = None,
    applicability_known: bool = True,
    exclusions: Sequence[Mapping[str, Any]] = (),
    apply_primary_thresholds: bool = True,
) -> dict[str, Any]:
    """Build one E16 summary row with explicit zero vs unknown applicability, gaps, and provenance."""
    # Exclude e2e node-diagnostic links and scripted fixtures from model candidate shares!
    filtered = [
        c
        for c in checks
        if c.metric == metric and not c.is_e2e_diagnostic_link and not c.is_fixture
    ]

    by_unit: dict[tuple[str, int], dict[str, list[IngestedMetricCheck]]] = defaultdict(lambda: defaultdict(list))
    for chk in filtered:
        by_unit[(chk.test_id, chk.repeat)][chk.variant].append(chk)

    unit_keys: list[tuple[str, int]] = []
    expected_variants_map: dict[tuple[str, int], tuple[str, ...]] = {}
    if expected_units is not None:
        for tid, rep, vars_seq in expected_units:
            uk = (str(tid), int(rep))
            if uk not in expected_variants_map:
                unit_keys.append(uk)
                expected_variants_map[uk] = tuple(str(v) for v in vars_seq)
    for uk in sorted(by_unit.keys()):
        if uk not in expected_variants_map:
            unit_keys.append(uk)
            expected_variants_map[uk] = tuple(sorted(by_unit[uk].keys()))

    passed = 0
    failed = 0
    incomplete = 0
    gaps: list[dict[str, Any]] = []
    units_trace: list[dict[str, Any]] = []

    for uk in unit_keys:
        tid, rep = uk
        exp_vars = expected_variants_map[uk]
        var_statuses: list[OutcomeStatus] = []
        var_reasons: list[str] = []
        seed_val: int | None = None
        test_hash_val: str | None = None
        event_ids: list[str] = []

        if not exp_vars:
            var_statuses.append("incomplete")
            var_reasons.append("no_variants")
        else:
            for v in exp_vars:
                v_chks = by_unit[uk].get(v)
                if not v_chks:
                    var_statuses.append("incomplete")
                    var_reasons.append(f"{v}:missing_observation")
                else:
                    st_v = aggregate_mandatory_statuses([c.status for c in v_chks])
                    var_statuses.append(st_v)
                    for c in v_chks:
                        if seed_val is None and c.seed is not None:
                            seed_val = c.seed
                        if test_hash_val is None and c.test_hash is not None:
                            test_hash_val = c.test_hash
                        if c.event_id:
                            event_ids.append(c.event_id)
                        if c.status == "incomplete" and c.reason:
                            var_reasons.append(f"{v}:{c.reason}")

        unit_outcome = aggregate_mandatory_statuses(var_statuses)
        if unit_outcome == "pass":
            passed += 1
        elif unit_outcome == "fail":
            failed += 1
        else:
            incomplete += 1
            gaps.append(
                {
                    "test_id": tid,
                    "repeat": rep,
                    "variants": list(exp_vars),
                    "reasons": sorted(set(var_reasons)) or ["incomplete"],
                }
            )

        units_trace.append(
            {
                "test_id": tid,
                "test_hash": test_hash_val,
                "repeat": rep,
                "variants": list(exp_vars),
                "seed": seed_val,
                "status": unit_outcome,
                "event_ids": sorted(set(event_ids)),
            }
        )

    evaluated = passed + failed
    numerator = passed
    applicable: int | None
    denominator: int | None
    applicability_status: ApplicabilityStatus
    reason: str | None = None
    value: float | None = None

    if not applicability_known:
        applicability_status = "unknown"
        applicable = None
        denominator = None
        value = None
        reason = "unknown_applicability"
    elif len(unit_keys) == 0:
        applicability_status = "zero"
        applicable = 0
        denominator = 0
        value = None
        reason = "no_applicable_units"
    else:
        applicability_status = "known"
        applicable = len(unit_keys)
        denominator = applicable
        if incomplete > 0:
            value = None
            gap_reasons = sorted({r for g in gaps for r in g["reasons"]})
            reason = f"incomplete_units ({evaluated}/{applicable} evaluated): {', '.join(gap_reasons[:5])}"
        else:
            value = numerator / denominator

    is_diag = metric in DIAGNOSTIC_METRICS
    thresh = PRIMARY_THRESHOLDS.get(metric) if (apply_primary_thresholds and not is_diag) else None
    target = thresh["target"] if thresh else None
    abs_alert = thresh["absolute_alert"] if thresh else None
    below_target = (value < target) if (value is not None and target is not None) else None
    below_abs = (value < abs_alert) if (value is not None and abs_alert is not None) else None

    signals: list[dict[str, Any]] = []
    if not is_diag and value is not None and abs_alert is not None and value < abs_alert:
        signals.append(
            {
                "kind": "below_section_3_1_threshold",
                "metric": metric,
                "value": value,
                "threshold": abs_alert,
                "auto_rollback": False,
            }
        )

    return {
        "metric": metric,
        "category": _metric_category_name(metric),
        "unit": "leaf_repeat",
        "unit_kind": "leaf_repeat",
        "applicability_status": applicability_status,
        "coverage_known": applicability_known,
        "applicable": applicable,
        "evaluated": evaluated,
        "passed": passed,
        "failed": failed,
        "incomplete": incomplete,
        "numerator": numerator,
        "denominator": denominator,
        "value": value,
        "reason": reason,
        "exclusions": [dict(e) for e in exclusions],
        "excluded_count": len(exclusions),
        "gaps": gaps,
        "target": target,
        "absolute_alert": abs_alert,
        "below_target": below_target,
        "below_absolute_alert": below_abs,
        "signals": signals,
        "units": units_trace,
    }


def _safe_scope_dict_key(scope_key: str) -> tuple[str, bool]:
    """Return ``(safe_key, was_escaped)`` ensuring scope keys never trip ``assert_no_secrets``."""
    try:
        assert_no_secrets({scope_key: None}, path="$.scope_key_check")
        return scope_key, False
    except Exception:  # noqa: BLE001
        return f"hash:{hashlib.sha256(scope_key.encode('utf-8')).hexdigest()[:16]}", True


def _build_format_summary_section(
    fmt_report: FormatScoreReport,
    *,
    ingested: IngestedObservations,
    model_dispatch_validations: Sequence[Mapping[str, Any]] | None = None,
    schema_version: int = 1,
) -> dict[str, Any]:
    """Build ``fmt-json`` / ``fmt-schema`` rows preserving confirmed partials when any scope is incomplete."""
    incomplete_scopes = ingested.incomplete_scopes
    affected_incomplete_scopes: dict[tuple[str, str], ScopeCompletenessProof] = {
        sk: proof
        for sk, proof in incomplete_scopes.items()
        if sk[0] == "session"
    }
    has_scope_gap = bool(affected_incomplete_scopes)

    section: dict[str, Any] = {}
    for fm_name, num, raw_val in (
        ("fmt-json", fmt_report.fmt_json_numerator, fmt_report.fmt_json_value),
        ("fmt-schema", fmt_report.fmt_schema_numerator, fmt_report.fmt_schema_value),
    ):
        denom = fmt_report.candidate_denominator
        ev = fmt_report.candidate_evaluated
        inc = fmt_report.candidate_incomplete
        thresh = PRIMARY_THRESHOLDS[fm_name]

        gaps: list[dict[str, Any]] = []
        for sk, proof in sorted(affected_incomplete_scopes.items()):
            gaps.append(
                {
                    "scope_kind": sk[0],
                    "scope_id": sk[1],
                    "missing_seqs": list(proof.missing_seqs),
                    "reason": proof.reason or "incomplete_scope",
                }
            )
        for g in fmt_report.gaps:
            gaps.append(dict(g))
        if not fmt_report.gaps:
            for c in fmt_report.conflicts:
                gaps.append({"reason": c})

        if has_scope_gap:
            val: float | None = None
            applicability_status: ApplicabilityStatus = "unknown"
            applicable: int | None = None
            full_denom: int | None = None
            reason: str | None = (
                f"incomplete_scope_format_coverage (confirmed {num}/{denom}, "
                f"evaluated {ev}): {gaps[0]['reason']}"
            )
        elif fmt_report.conflicts:
            val = None
            applicability_status = "known"
            applicable = denom
            full_denom = denom
            reason = f"conflicting_format_records: {fmt_report.conflicts[0]}"
        elif denom == 0:
            val = None
            applicability_status = "zero"
            applicable = 0
            full_denom = 0
            reason = "no_applicable_units"
        elif inc > 0:
            val = None
            applicability_status = "known"
            applicable = denom
            full_denom = denom
            first_gap_r = fmt_report.gaps[0]["reason"] if fmt_report.gaps else "incomplete_format_turns"
            reason = f"{first_gap_r} ({ev}/{denom} evaluated)"
        else:
            val = raw_val
            applicability_status = "known"
            applicable = denom
            full_denom = denom
            reason = None

        signals: list[dict[str, Any]] = []
        if val is not None and val < thresh["absolute_alert"]:
            signals.append(
                {
                    "kind": "below_section_3_1_threshold",
                    "metric": fm_name,
                    "value": val,
                    "threshold": thresh["absolute_alert"],
                    "auto_rollback": False,
                }
            )

        section[fm_name] = {
            "metric": fm_name,
            "category": "format",
            "unit": "model_turn",
            "unit_kind": "model_turn",
            "applicability_status": applicability_status,
            "coverage_known": not has_scope_gap and not bool(fmt_report.conflicts),
            "applicable": applicable,
            "evaluated": ev,
            "passed": num,
            "failed": ev - num,
            "incomplete": inc,
            "numerator": num,
            "denominator": full_denom,
            "confirmed_numerator": num,
            "confirmed_denominator": denom,
            "value": val,
            "reason": reason,
            "exclusions": [],
            "excluded_count": 0,
            "gaps": gaps,
            "target": thresh["target"],
            "absolute_alert": thresh["absolute_alert"],
            "below_target": (val < thresh["target"]) if val is not None else None,
            "below_absolute_alert": (val < thresh["absolute_alert"]) if val is not None else None,
            "signals": signals,
        }

    section["format_valid"] = {
        "numerator": fmt_report.format_valid_numerator,
        "denominator": None if has_scope_gap else fmt_report.candidate_denominator,
        "evaluated": fmt_report.candidate_evaluated,
        "incomplete": fmt_report.candidate_incomplete,
        "executed_count": fmt_report.executed_numerator,
        "value": None if has_scope_gap else fmt_report.format_valid_value,
        "strict_dispatch_validation": fmt_report.strict_dispatch_validation,
        "schema_version": fmt_report.schema_version,
        "gaps": [dict(g) for g in fmt_report.gaps],
        "conflicts": list(fmt_report.conflicts),
    }
    section["scripted_model_turns"] = len(fmt_report.scripted_records)
    section["excluded_preflight_refusals"] = fmt_report.excluded_preflight_count
    section["excluded_failed_sends"] = fmt_report.excluded_failed_send_count
    section["duplicate_events_collapsed"] = (
        fmt_report.duplicate_events_collapsed + ingested.duplicate_events_collapsed
    )

    # Per-scope format breakdown so complete scopes retain definite shares while only gapped scopes are None!
    by_scope_events: dict[tuple[str, str], list[NormalizedEvent]] = defaultdict(list)
    for ev in ingested.events:
        if ev.scope_kind == "session":
            by_scope_events[(ev.scope_kind, ev.scope_id)].append(ev)
    for sk in affected_incomplete_scopes:
        by_scope_events.setdefault(sk, [])

    by_scope: dict[str, dict[str, Any]] = {}
    for sk in sorted(by_scope_events.keys()):
        s_mdvs = (
            [
                row
                for row in model_dispatch_validations
                if isinstance(row, Mapping)
                and str(row.get("scope_kind") or "session") == sk[0]
                and str(row.get("scope_id") or "") == sk[1]
            ]
            if model_dispatch_validations is not None
            else None
        )
        s_rep = score_format_events(
            by_scope_events[sk],
            model_dispatch_validations=s_mdvs,
            schema_version=schema_version,
        )
        s_proof = ingested.scope_proofs.get(sk)
        s_complete = s_proof.complete if s_proof is not None else True
        s_denom = s_rep.candidate_denominator
        scope_key = f"{sk[0]}:{sk[1]}"
        safe_sk, escaped = _safe_scope_dict_key(scope_key)
        scope_entry: dict[str, Any] = {
            "scope_complete": s_complete,
            "incomplete_reason": None if s_complete else (s_proof.reason if s_proof else "incomplete_scope"),
            "confirmed_denominator": s_denom,
            "fmt_json_numerator": s_rep.fmt_json_numerator,
            "fmt_schema_numerator": s_rep.fmt_schema_numerator,
            "format_valid_numerator": s_rep.format_valid_numerator,
            "fmt_json_value": s_rep.fmt_json_value if s_complete else None,
            "fmt_schema_value": s_rep.fmt_schema_value if s_complete else None,
            "format_valid_value": s_rep.format_valid_value if s_complete else None,
        }
        if escaped:
            scope_entry["scope_key"] = scope_key
        by_scope[safe_sk] = scope_entry
    section["by_scope"] = by_scope
    return section


def _classify_extra_observations(
    manifest: Mapping[str, Any],
    observation_records: Sequence[Mapping[str, Any]],
    ingested: IngestedObservations,
    sched: Mapping[str, Any],
) -> tuple[dict[str, Any], set[tuple[str, str, int]]]:
    """Identify observations outside the declared manifest repeat schedule (RD-007 / E-F12).

    Only active when ``manifest`` explicitly declares a repeat schedule (``repeat_schedule``,
    ``repeats_by_test_id``, or ``repeat_schedule_hash``), keeping 100% backward compatibility
    with legacy pre-``E-F12`` manifests.
    """
    if sched.get("is_legacy_inferred", True):
        return {"count": 0, "items": []}, set()

    repeats_by_tid: Mapping[str, int] = sched.get("repeats_by_test_id") or {}
    sel = manifest.get("selection") if isinstance(manifest.get("selection"), Mapping) else {}
    selected_variants_by_tid: dict[str, set[str]] = {}
    for leaf in sel.get("selected_leaves") or ():
        if isinstance(leaf, Mapping) and leaf.get("test_id"):
            tid_l = str(leaf["test_id"])
            app_v = leaf.get("applicable_variants")
            if isinstance(app_v, Sequence) and not isinstance(app_v, (str, bytes)) and len(app_v) > 0:
                selected_variants_by_tid[tid_l] = {str(v) for v in app_v}

    # Index metric statuses per (test_id, variant, repeat) from ingested checks
    checks_by_key: dict[tuple[str, str, int], list[OutcomeStatus]] = defaultdict(list)
    for chk in ingested.metric_checks:
        if not chk.is_e2e_diagnostic_link and not chk.is_fixture:
            checks_by_key[(chk.test_id, chk.variant, chk.repeat)].append(chk.status)
    chain_by_key: dict[tuple[str, str, int], OutcomeStatus] = {
        (c.chain_id, c.variant, c.repeat): c.status for c in ingested.chain_reports
    }

    # Latest record per (test_id, variant, repeat) for non-system observations
    latest_by_key: dict[tuple[str, str, int], Mapping[str, Any]] = {}
    for rec in observation_records:
        if not isinstance(rec, Mapping):
            continue
        if rec.get("kind") == "system":
            continue
        raw_tid = rec.get("test_id")
        if not raw_tid:
            continue
        tid = str(raw_tid)
        var = str(rec.get("variant") or "default")
        rep = int(rec.get("repeat") or 1)
        latest_by_key[(tid, var, rep)] = rec

    extra_items: list[dict[str, Any]] = []
    extra_keys: set[tuple[str, str, int]] = set()
    for (tid, var, rep), rec in sorted(latest_by_key.items()):
        reason: str | None = None
        planned_k = int(repeats_by_tid.get(tid, 0))
        if repeats_by_tid:
            if tid not in repeats_by_tid:
                reason = "unscheduled_test_id"
            elif rep > planned_k:
                reason = "repeat_exceeds_schedule"
            elif tid in selected_variants_by_tid and var not in selected_variants_by_tid[tid]:
                reason = "unscheduled_variant"
        if reason is None:
            continue

        extra_keys.add((tid, var, rep))
        if rec.get("judge_status") == "pending_judge":
            obs_status: str = "pending_judge"
        elif (tid, var, rep) in chain_by_key:
            obs_status = chain_by_key[(tid, var, rep)]
        elif checks_by_key.get((tid, var, rep)):
            obs_status = aggregate_mandatory_statuses(checks_by_key[(tid, var, rep)])
        else:
            obs_status = "incomplete"

        raw_seed = rec.get("seed")
        seed_val = int(raw_seed) if _is_non_neg_int(raw_seed) else None
        extra_items.append(
            {
                "test_id": tid,
                "variant": var,
                "repeat": rep,
                "planned_repeats": planned_k,
                "reason": reason,
                "status": obs_status,
                "seed": seed_val,
            }
        )

    return {"count": len(extra_items), "items": extra_items}, extra_keys


@dataclass(frozen=True)
class PlanVsFactAuditResult:
    """SQLite-backed independent plan-vs-fact audit result (``O-06`` 06.3, 06.4, ``O-06-T03``, ``T06``)."""

    dataset: str | None
    slice_name: str | None
    run_id: str | None
    planned_count: int
    fact_count: int
    matched_scheduled: tuple[dict[str, Any], ...] = ()
    missing_scheduled: tuple[dict[str, Any], ...] = ()
    mismatched_keys: tuple[dict[str, Any], ...] = ()
    extra_unscheduled: tuple[dict[str, Any], ...] = ()
    conflicts: tuple[dict[str, Any], ...] = ()
    invalid_plan_rows: tuple[dict[str, Any], ...] = ()
    invalid_fact_rows: tuple[dict[str, Any], ...] = ()
    duplicate_identical_fact_rows_collapsed: int = 0

    @property
    def conflict_positions(self) -> set[tuple[str, str, int]]:
        return {
            (str(c["test_id"]), str(c["variant"]), int(c["repeat"]))
            for c in self.conflicts
            if c.get("test_id") and c.get("variant") and type(c.get("repeat")) is int
        }

    @property
    def mismatched_positions(self) -> set[tuple[str, str, int]]:
        return {
            (str(m["test_id"]), str(m["variant"]), int(m["repeat"]))
            for m in self.mismatched_keys
            if m.get("test_id") and m.get("variant") and type(m.get("repeat")) is int
        }

    @property
    def extra_positions(self) -> set[tuple[str, str, int]]:
        return {
            (str(e["test_id"]), str(e["variant"]), int(e["repeat"]))
            for e in self.extra_unscheduled
            if e.get("test_id") and e.get("variant") and type(e.get("repeat")) is int
        }

    @property
    def matched_positions(self) -> set[tuple[str, str, int]]:
        return {
            (str(m["test_id"]), str(m["variant"]), int(m["repeat"]))
            for m in self.matched_scheduled
            if m.get("test_id") and m.get("variant") and type(m.get("repeat")) is int
        }

    @property
    def missing_positions(self) -> set[tuple[str, str, int]]:
        return {
            (str(m["test_id"]), str(m["variant"]), int(m["repeat"]))
            for m in self.missing_scheduled
            if m.get("test_id") and m.get("variant") and type(m.get("repeat")) is int
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset": self.dataset,
            "slice_name": self.slice_name,
            "run_id": self.run_id,
            "planned_count": self.planned_count,
            "fact_count": self.fact_count,
            "matched_count": len(self.matched_scheduled),
            "missing_count": len(self.missing_scheduled),
            "mismatched_count": len(self.mismatched_keys),
            "extra_count": len(self.extra_unscheduled),
            "conflict_count": len(self.conflicts),
            "invalid_plan_count": len(self.invalid_plan_rows),
            "invalid_fact_count": len(self.invalid_fact_rows),
            "duplicate_identical_fact_rows_collapsed": self.duplicate_identical_fact_rows_collapsed,
            "matched_scheduled": [dict(x) for x in self.matched_scheduled],
            "missing_scheduled": [dict(x) for x in self.missing_scheduled],
            "mismatched_keys": [dict(x) for x in self.mismatched_keys],
            "extra_unscheduled": [dict(x) for x in self.extra_unscheduled],
            "conflicts": [dict(x) for x in self.conflicts],
            "invalid_plan_rows": [dict(x) for x in self.invalid_plan_rows],
            "invalid_fact_rows": [dict(x) for x in self.invalid_fact_rows],
        }


def _canonical_fact_reread_fingerprint(rec: Mapping[str, Any]) -> str | None:
    """Compute canonical fingerprint for exact idempotent re-read collapse (``F05-T01`` vs ``O-06-T03``).

    Returns ``None`` when the record lacks an identity anchor (``session_id``, ``new_events``, or
    event-linked ``metric_observations``) so bare conflicting rows are NEVER collapsed.
    """
    raw_evs = rec.get("new_events")
    if raw_evs is None:
        raw_evs = rec.get("events") or ()
    has_events = isinstance(raw_evs, Sequence) and not isinstance(raw_evs, (str, bytes)) and len(raw_evs) > 0
    has_session = isinstance(rec.get("session_id"), str) and bool(str(rec.get("session_id")).strip())
    if not has_events and not has_session:
        return None

    dedup_ev_sigs: set[str] = set()
    if has_events:
        for idx, raw_ev in enumerate(raw_evs):
            if isinstance(raw_ev, (NormalizedEvent, StoredJournalEvent, Mapping)):
                dedup_ev_sigs.add(_event_identity_signature(_normalize_raw_event(raw_ev, idx)))

    return _canonical_json(
        {
            "test_id": rec.get("test_id"),
            "variant": rec.get("variant"),
            "repeat": rec.get("repeat"),
            "test_hash": rec.get("test_hash"),
            "seed": rec.get("seed"),
            "session_id": rec.get("session_id"),
            "judge_status": rec.get("judge_status"),
            "executed_at_utc": rec.get("executed_at_utc"),
            "metric_observations": rec.get("metric_observations"),
            "judge_results": rec.get("judge_results"),
            "chain_report": rec.get("chain_report"),
            "unique_events": sorted(dedup_ev_sigs),
        }
    )


def _validate_position_row(
    raw: Mapping[str, Any],
    *,
    row_index: int,
    source: str,
    require_hash: bool = False,
    require_seed: bool = False,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Validate required fields and strict types for one plan or fact row before SQLite insertion."""
    errors: list[str] = []
    tid = raw.get("test_id")
    if not isinstance(tid, str) or not tid.strip():
        errors.append("invalid_or_missing_test_id")
    var = raw.get("variant")
    if var is None:
        var = "default" if source == "fact" else None
    if not isinstance(var, str) or not var.strip():
        errors.append("invalid_or_missing_variant")

    rep = raw.get("repeat")
    if type(rep) is not int or rep < 1:
        errors.append(f"invalid_repeat:{rep!r}({type(rep).__name__})")

    raw_hash = raw.get("test_hash")
    if raw_hash is None:
        if require_hash:
            errors.append("missing_test_hash")
        norm_hash: str | None = None
    elif isinstance(raw_hash, str) and raw_hash.strip():
        norm_hash = raw_hash.strip()
    else:
        errors.append(f"invalid_test_hash:{raw_hash!r}")
        norm_hash = None

    raw_seed = raw.get("seed")
    if raw_seed is None:
        if require_seed:
            errors.append("missing_seed")
        norm_seed: int | None = None
    elif type(raw_seed) is int and raw_seed >= 0:
        norm_seed = raw_seed
    else:
        errors.append(f"invalid_seed:{raw_seed!r}({type(raw_seed).__name__})")
        norm_seed = None

    if errors:
        return None, {
            "source": source,
            "row_index": row_index,
            "test_id": tid if isinstance(tid, str) else None,
            "variant": var if isinstance(var, str) else None,
            "repeat": rep if type(rep) is int else None,
            "errors": errors,
        }

    assert isinstance(tid, str) and isinstance(var, str) and type(rep) is int
    return (
        {
            "row_index": row_index,
            "test_id": tid.strip(),
            "variant": var.strip(),
            "repeat": rep,
            "test_hash": norm_hash,
            "seed": norm_seed,
        },
        None,
    )


def _compact_raw_conflict_record(rec: Mapping[str, Any], *, row_index: int) -> dict[str, Any]:
    """Return a secret-safe compact snapshot of a conflicting raw record for the conflicts ledger."""
    return {
        "row_index": row_index,
        "test_id": rec.get("test_id"),
        "variant": rec.get("variant"),
        "repeat": rec.get("repeat"),
        "test_hash": rec.get("test_hash"),
        "seed": rec.get("seed"),
        "session_id": rec.get("session_id"),
        "judge_status": rec.get("judge_status"),
        "status": rec.get("status"),
        "executed_at_utc": rec.get("executed_at_utc"),
    }


def _is_diagnostic_replay_only_fact(rec: Mapping[str, Any]) -> bool:
    """Return True iff an observation record contains ONLY replay / E2E diagnostic links (O-06 Inv 3, O-07-T06).

    Diagnostic replays & E2E diagnostic links MUST NOT collide with or contaminate scheduled candidate
    observations in SQLite plan-vs-fact position auditing.
    """
    if rec.get("is_replay") is True or rec.get("is_e2e_diagnostic_link") is True:
        return True
    if rec.get("chain_report") or rec.get("judge_results") or rec.get("system_outcome"):
        return False
    raw_evs = rec.get("new_events")
    if raw_evs is None:
        raw_evs = rec.get("events") or ()
    if isinstance(raw_evs, Sequence) and not isinstance(raw_evs, (str, bytes)) and len(raw_evs) > 0:
        return False
    mos = rec.get("metric_observations")
    if isinstance(mos, Sequence) and not isinstance(mos, (str, bytes)) and len(mos) > 0:
        return all(isinstance(mo, Mapping) and mo.get("is_e2e_diagnostic_link") is True for mo in mos)
    return False


def audit_plan_vs_fact_sqlite(
    plan_entries: Sequence[Mapping[str, Any]],
    fact_records: Sequence[Mapping[str, Any]],
    *,
    dataset: str | None = None,
    slice_name: str | None = None,
    run_id: str | None = None,
    dedup_identical_rereads: bool = True,
    require_plan_keys: bool = False,
    require_fact_hash: bool = True,
    require_fact_seed: bool = True,
) -> PlanVsFactAuditResult:
    """Audit plan vs fact using stdlib ``sqlite3`` in-memory temp tables BEFORE any dict conversion.

    Implements ``O-06`` 06.3 / 06.4 (``O-06-T03``, ``O-06-T06``, ``O-06-T09``):
    1. Validates required fields and strict types (``test_id``, ``variant``, ``repeat``, ``test_hash``,
       ``seed``) separately in plan and in fact.
    2. Inserts into SQLite temp tables ``plan_rows`` and ``fact_rows`` and runs
       ``GROUP BY test_id, variant, repeat HAVING COUNT(*) > 1`` BEFORE any dict conversion so
       duplicate conflicting positions are NEVER silently overwritten.
    3. Excludes ALL conflicting records for any duplicate position from confirmed counts, preserving
       every conflicting record in ``conflicts``.
    4. Runs two-way SQLite ``EXCEPT`` on ``(test_id, variant, repeat, test_hash, seed)`` over
       unambiguous rows to cleanly partition ``matched_scheduled``, ``missing_scheduled``,
       ``mismatched_keys``, and ``extra_unscheduled``.
    """
    valid_plan: list[dict[str, Any]] = []
    invalid_plan: list[dict[str, Any]] = []
    plan_raw_by_idx: dict[int, Mapping[str, Any]] = {}
    for idx, raw_p in enumerate(plan_entries):
        if not isinstance(raw_p, Mapping):
            invalid_plan.append({"source": "plan", "row_index": idx, "errors": ["row_not_mapping"]})
            continue
        parsed, err = _validate_position_row(
            raw_p,
            row_index=idx,
            source="plan",
            require_hash=require_plan_keys,
            require_seed=require_plan_keys,
        )
        if err is not None:
            invalid_plan.append(err)
        elif parsed is not None:
            valid_plan.append(parsed)
            plan_raw_by_idx[idx] = raw_p

    valid_fact: list[dict[str, Any]] = []
    invalid_fact: list[dict[str, Any]] = []
    fact_raw_by_idx: dict[int, Mapping[str, Any]] = {}
    seen_reread_fps: set[str] = set()
    dup_identical_collapsed = 0

    for idx, raw_f in enumerate(fact_records):
        if not isinstance(raw_f, Mapping):
            invalid_fact.append({"source": "fact", "row_index": idx, "errors": ["row_not_mapping"]})
            continue
        if raw_f.get("kind") == "system" or _is_diagnostic_replay_only_fact(raw_f):
            continue
        if dedup_identical_rereads:
            fp = _canonical_fact_reread_fingerprint(raw_f)
            if fp is not None:
                if fp in seen_reread_fps:
                    dup_identical_collapsed += 1
                    continue
                seen_reread_fps.add(fp)
        parsed, err = _validate_position_row(
            raw_f,
            row_index=idx,
            source="fact",
            require_hash=False,
            require_seed=False,
        )
        if err is not None:
            invalid_fact.append(err)
        elif parsed is not None:
            valid_fact.append(parsed)
            fact_raw_by_idx[idx] = raw_f

    conn = sqlite3.connect(":memory:")
    try:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TEMP TABLE plan_rows (
                row_idx INTEGER NOT NULL,
                test_id TEXT NOT NULL,
                variant TEXT NOT NULL,
                repeat INTEGER NOT NULL,
                test_hash TEXT,
                seed INTEGER
            )
            """
        )
        cur.execute(
            """
            CREATE TEMP TABLE fact_rows (
                row_idx INTEGER NOT NULL,
                test_id TEXT NOT NULL,
                variant TEXT NOT NULL,
                repeat INTEGER NOT NULL,
                test_hash TEXT,
                seed INTEGER
            )
            """
        )
        cur.executemany(
            "INSERT INTO plan_rows (row_idx, test_id, variant, repeat, test_hash, seed) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (r["row_index"], r["test_id"], r["variant"], r["repeat"], r["test_hash"], r["seed"])
                for r in valid_plan
            ],
        )
        cur.executemany(
            "INSERT INTO fact_rows (row_idx, test_id, variant, repeat, test_hash, seed) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (r["row_index"], r["test_id"], r["variant"], r["repeat"], r["test_hash"], r["seed"])
                for r in valid_fact
            ],
        )

        # Step 1: Detect duplicate positions BEFORE any dict conversion!
        plan_dup_pos = {
            (row[0], row[1], int(row[2])): int(row[3])
            for row in cur.execute(
                """
                SELECT test_id, variant, repeat, COUNT(*) AS cnt
                FROM plan_rows
                GROUP BY test_id, variant, repeat
                HAVING COUNT(*) > 1
                """
            ).fetchall()
        }
        fact_dup_pos = {
            (row[0], row[1], int(row[2])): int(row[3])
            for row in cur.execute(
                """
                SELECT test_id, variant, repeat, COUNT(*) AS cnt
                FROM fact_rows
                GROUP BY test_id, variant, repeat
                HAVING COUNT(*) > 1
                """
            ).fetchall()
        }

        conflicts: list[dict[str, Any]] = []
        conflict_positions: set[tuple[str, str, int]] = set(plan_dup_pos.keys()) | set(fact_dup_pos.keys())

        for pos in sorted(conflict_positions):
            tid, var, rep = pos
            p_rows = cur.execute(
                "SELECT row_idx, test_hash, seed FROM plan_rows WHERE test_id = ? AND variant = ? AND repeat = ? ORDER BY row_idx",
                (tid, var, rep),
            ).fetchall()
            f_rows = cur.execute(
                "SELECT row_idx, test_hash, seed FROM fact_rows WHERE test_id = ? AND variant = ? AND repeat = ? ORDER BY row_idx",
                (tid, var, rep),
            ).fetchall()
            sources: list[str] = []
            if pos in plan_dup_pos:
                sources.append(f"duplicate_plan_position(count={plan_dup_pos[pos]})")
            if pos in fact_dup_pos:
                sources.append(f"duplicate_fact_position(count={fact_dup_pos[pos]})")
            conflicts.append(
                {
                    "test_id": tid,
                    "variant": var,
                    "repeat": rep,
                    "reason": "; ".join(sources),
                    "plan_records": [
                        _compact_raw_conflict_record(plan_raw_by_idx[int(r[0])], row_index=int(r[0]))
                        for r in p_rows
                    ],
                    "fact_records": [
                        _compact_raw_conflict_record(fact_raw_by_idx[int(r[0])], row_index=int(r[0]))
                        for r in f_rows
                    ],
                }
            )

        # Exclude ALL rows belonging to duplicate conflict positions from unambiguous tables!
        cur.execute(
            """
            CREATE TEMP TABLE plan_unambiguous AS
            SELECT test_id, variant, repeat, test_hash, seed
            FROM plan_rows
            WHERE (test_id, variant, repeat) NOT IN (
                SELECT test_id, variant, repeat FROM plan_rows GROUP BY test_id, variant, repeat HAVING COUNT(*) > 1
                UNION
                SELECT test_id, variant, repeat FROM fact_rows GROUP BY test_id, variant, repeat HAVING COUNT(*) > 1
            )
            """
        )
        cur.execute(
            """
            CREATE TEMP TABLE fact_unambiguous AS
            SELECT test_id, variant, repeat, test_hash, seed
            FROM fact_rows
            WHERE (test_id, variant, repeat) NOT IN (
                SELECT test_id, variant, repeat FROM plan_rows GROUP BY test_id, variant, repeat HAVING COUNT(*) > 1
                UNION
                SELECT test_id, variant, repeat FROM fact_rows GROUP BY test_id, variant, repeat HAVING COUNT(*) > 1
            )
            """
        )

        # Normalize optional NULL plan keys ONLY when plan did not declare hash/seed (legacy manifests).
        # Whenever plan declares test_hash or seed, fact MUST match it strictly!
        cur.execute(
            """
            CREATE TEMP TABLE plan_cmp AS
            SELECT
                test_id,
                variant,
                repeat,
                COALESCE(test_hash, '') AS cmp_hash,
                COALESCE(seed, -1) AS cmp_seed
            FROM plan_unambiguous
            """
        )
        cur.execute(
            """
            CREATE TEMP TABLE fact_cmp AS
            SELECT
                f.test_id,
                f.variant,
                f.repeat,
                CASE
                    WHEN p.test_id IS NOT NULL AND p.test_hash IS NULL THEN ''
                    WHEN p.test_id IS NOT NULL AND f.test_hash IS NULL AND ? = 0 THEN COALESCE(p.test_hash, '')
                    ELSE COALESCE(f.test_hash, '')
                END AS cmp_hash,
                CASE
                    WHEN p.test_id IS NOT NULL AND p.seed IS NULL THEN -1
                    WHEN p.test_id IS NOT NULL AND f.seed IS NULL AND ? = 0 THEN COALESCE(p.seed, -1)
                    ELSE COALESCE(f.seed, -1)
                END AS cmp_seed
            FROM fact_unambiguous AS f
            LEFT JOIN plan_unambiguous AS p
              ON f.test_id = p.test_id AND f.variant = p.variant AND f.repeat = p.repeat
            """,
            (1 if require_fact_hash else 0, 1 if require_fact_seed else 0),
        )

        # Exact 1:1 matched scheduled keys via SQLite INTERSECT
        matched_rows = cur.execute(
            """
            SELECT test_id, variant, repeat, cmp_hash, cmp_seed FROM plan_cmp
            INTERSECT
            SELECT test_id, variant, repeat, cmp_hash, cmp_seed FROM fact_cmp
            ORDER BY test_id, variant, repeat
            """
        ).fetchall()

        # Two-way SQLite EXCEPT on (test_id, variant, repeat, test_hash, seed)
        plan_minus_fact_rows = cur.execute(
            """
            SELECT test_id, variant, repeat, cmp_hash, cmp_seed FROM plan_cmp
            EXCEPT
            SELECT test_id, variant, repeat, cmp_hash, cmp_seed FROM fact_cmp
            ORDER BY test_id, variant, repeat
            """
        ).fetchall()

        fact_minus_plan_rows = cur.execute(
            """
            SELECT test_id, variant, repeat, cmp_hash, cmp_seed FROM fact_cmp
            EXCEPT
            SELECT test_id, variant, repeat, cmp_hash, cmp_seed FROM plan_cmp
            ORDER BY test_id, variant, repeat
            """
        ).fetchall()

        # Look up raw unambiguous hash/seed for clear reporting
        raw_plan_lookup = {
            (r[0], r[1], int(r[2])): (r[3], r[4])
            for r in cur.execute("SELECT test_id, variant, repeat, test_hash, seed FROM plan_unambiguous").fetchall()
        }
        raw_fact_lookup = {
            (r[0], r[1], int(r[2])): (r[3], r[4])
            for r in cur.execute("SELECT test_id, variant, repeat, test_hash, seed FROM fact_unambiguous").fetchall()
        }
    finally:
        conn.close()

    matched_scheduled: list[dict[str, Any]] = []
    for tid, var, rep, _, _ in matched_rows:
        p_hash, p_seed = raw_plan_lookup.get((tid, var, int(rep)), (None, None))
        matched_scheduled.append(
            {
                "test_id": tid,
                "variant": var,
                "repeat": int(rep),
                "test_hash": p_hash,
                "seed": p_seed,
            }
        )

    plan_except_pos = {(r[0], r[1], int(r[2])) for r in plan_minus_fact_rows}
    fact_except_pos = {(r[0], r[1], int(r[2])) for r in fact_minus_plan_rows}

    mismatch_pos = sorted(plan_except_pos & fact_except_pos)
    missing_pos = sorted(plan_except_pos - fact_except_pos)
    extra_pos = sorted(fact_except_pos - plan_except_pos)

    mismatched_keys: list[dict[str, Any]] = []
    for pos in mismatch_pos:
        tid, var, rep = pos
        exp_h, exp_s = raw_plan_lookup.get(pos, (None, None))
        obs_h, obs_s = raw_fact_lookup.get(pos, (None, None))
        mm_reasons: list[str] = []
        if exp_h is not None and exp_h != obs_h:
            mm_reasons.append(f"test_hash_mismatch:expected={exp_h},observed={obs_h}")
        if exp_s is not None and exp_s != obs_s:
            mm_reasons.append(f"seed_mismatch:expected={exp_s},observed={obs_s}")
        mismatched_keys.append(
            {
                "test_id": tid,
                "variant": var,
                "repeat": rep,
                "expected_test_hash": exp_h,
                "observed_test_hash": obs_h,
                "expected_seed": exp_s,
                "observed_seed": obs_s,
                "reasons": mm_reasons or ["key_mismatch"],
            }
        )

    missing_scheduled: list[dict[str, Any]] = []
    for pos in missing_pos:
        tid, var, rep = pos
        exp_h, exp_s = raw_plan_lookup.get(pos, (None, None))
        missing_scheduled.append(
            {
                "test_id": tid,
                "variant": var,
                "repeat": rep,
                "expected_test_hash": exp_h,
                "expected_seed": exp_s,
            }
        )

    extra_unscheduled: list[dict[str, Any]] = []
    for pos in extra_pos:
        tid, var, rep = pos
        obs_h, obs_s = raw_fact_lookup.get(pos, (None, None))
        extra_unscheduled.append(
            {
                "test_id": tid,
                "variant": var,
                "repeat": rep,
                "test_hash": obs_h,
                "seed": obs_s,
            }
        )

    return PlanVsFactAuditResult(
        dataset=dataset,
        slice_name=slice_name,
        run_id=run_id,
        planned_count=len(valid_plan),
        fact_count=len(valid_fact),
        matched_scheduled=tuple(matched_scheduled),
        missing_scheduled=tuple(missing_scheduled),
        mismatched_keys=tuple(mismatched_keys),
        extra_unscheduled=tuple(extra_unscheduled),
        conflicts=tuple(conflicts),
        invalid_plan_rows=tuple(invalid_plan),
        invalid_fact_rows=tuple(invalid_fact),
        duplicate_identical_fact_rows_collapsed=dup_identical_collapsed,
    )


def _build_plan_entries_from_manifest(
    manifest: Mapping[str, Any],
    sched: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Build expected plan rows ``(test_id, variant, repeat, test_hash, seed)`` from manifest & schedule."""
    sel = manifest.get("selection") if isinstance(manifest.get("selection"), Mapping) else {}
    raw_leaves = sel.get("selected_leaves") if isinstance(sel.get("selected_leaves"), Sequence) else ()
    repeats_by_tid: Mapping[str, int] = sched.get("repeats_by_test_id") or {}
    plan_rows: list[dict[str, Any]] = []

    for leaf in raw_leaves:
        if not isinstance(leaf, Mapping) or not leaf.get("test_id"):
            continue
        if leaf.get("kind") == "system":
            continue
        tid = str(leaf["test_id"])
        k_i = int(repeats_by_tid.get(tid, 0))
        if k_i <= 0:
            continue
        thash = str(leaf["test_hash"]) if isinstance(leaf.get("test_hash"), str) and leaf.get("test_hash") else None
        app_vars = leaf.get("applicable_variants")
        variants = (
            [str(v) for v in app_vars]
            if isinstance(app_vars, Sequence) and not isinstance(app_vars, (str, bytes)) and len(app_vars) > 0
            else ["default"]
        )
        for rep in range(1, k_i + 1):
            seed_val = _seed_for(manifest, tid, rep, None)
            for var in variants:
                plan_rows.append(
                    {
                        "test_id": tid,
                        "variant": var,
                        "repeat": rep,
                        "test_hash": thash,
                        "seed": seed_val,
                    }
                )
    return plan_rows


def _compute_recompute_coverage(
    manifest: Mapping[str, Any],
    observation_records: Sequence[Mapping[str, Any]],
    sched: Mapping[str, Any],
    extra_unit_keys: set[tuple[str, str, int]],
    *,
    plan_vs_fact: PlanVsFactAuditResult | None = None,
) -> dict[str, Any] | None:
    """Compute honest schedule-aware coverage tracking inside ``recompute_reproducible_summary``."""
    sel = manifest.get("selection") if isinstance(manifest.get("selection"), Mapping) else {}
    raw_leaves = sel.get("selected_leaves") if isinstance(sel.get("selected_leaves"), Sequence) else ()
    has_schedule_info = (
        not sched.get("is_legacy_inferred", True)
        or bool(sched.get("repeats_by_test_id"))
        or "planned_units_total" in manifest
        or isinstance(manifest.get("coverage_detail"), Mapping)
    )
    if not has_schedule_info:
        return None

    repeats_by_tid: Mapping[str, int] = sched.get("repeats_by_test_id") or {}
    planned_by_repeat: dict[int, set[tuple[str, str]]] = defaultdict(set)
    scheduled_keys: set[tuple[str, str, int]] = set()
    for leaf in raw_leaves:
        if not isinstance(leaf, Mapping) or not leaf.get("test_id"):
            continue
        if leaf.get("kind") == "system":
            continue
        tid = str(leaf["test_id"])
        k_i = int(repeats_by_tid.get(tid, 0))
        if k_i <= 0:
            continue
        app_vars = leaf.get("applicable_variants")
        variants = (
            [str(v) for v in app_vars]
            if isinstance(app_vars, Sequence) and not isinstance(app_vars, (str, bytes)) and len(app_vars) > 0
            else ["default"]
        )
        for rep in range(1, k_i + 1):
            for var in variants:
                planned_by_repeat[rep].add((tid, var))
                scheduled_keys.add((tid, var, rep))

    conflict_positions = plan_vs_fact.conflict_positions if plan_vs_fact is not None else set()
    mismatched_positions = plan_vs_fact.mismatched_positions if plan_vs_fact is not None else set()
    quarantined_positions = conflict_positions | mismatched_positions

    # Only unambiguous, non-quarantined records enter confirmed scheduled completion counts!
    unambiguous_records: dict[tuple[str, str, int], Mapping[str, Any]] = {}
    for rec in observation_records:
        if not isinstance(rec, Mapping) or rec.get("kind") == "system":
            continue
        if not rec.get("test_id"):
            continue
        raw_rep = rec.get("repeat", 1)
        if type(raw_rep) is not int or raw_rep < 1:
            continue
        key = (str(rec["test_id"]), str(rec.get("variant") or "default"), raw_rep)
        if key in quarantined_positions:
            continue
        unambiguous_records[key] = rec

    by_repeat_done: dict[int, set[tuple[str, str]]] = defaultdict(set)
    scheduled_completed = 0
    extra_unscheduled = 0
    pending_judge_count = 0

    for key, rec in unambiguous_records.items():
        tid, var, rep = key
        is_pending = rec.get("judge_status") == "pending_judge"
        if is_pending:
            pending_judge_count += 1
        if key in extra_unit_keys or (scheduled_keys and key not in scheduled_keys):
            if not is_pending:
                extra_unscheduled += 1
            continue
        if not is_pending:
            scheduled_completed += 1
            by_repeat_done[rep].add((tid, var))

    executed_repeats: list[int] = []
    partial_repeats: list[int] = []
    for rep in sorted(planned_by_repeat.keys()):
        planned_pairs = planned_by_repeat[rep]
        done_pairs = by_repeat_done.get(rep, set()) & planned_pairs
        if planned_pairs and planned_pairs.issubset(done_pairs):
            executed_repeats.append(rep)
        elif done_pairs:
            partial_repeats.append(rep)

    planned_total = len(scheduled_keys) if scheduled_keys else int(sched.get("planned_units_total") or 0)
    slice_name = manifest.get("slice_name") or sel.get("slice_name")
    is_partial_slice = bool(slice_name)
    has_audit_errors = bool(
        plan_vs_fact is not None
        and (
            plan_vs_fact.conflicts
            or plan_vs_fact.mismatched_keys
            or plan_vs_fact.missing_scheduled
            or plan_vs_fact.invalid_plan_rows
            or plan_vs_fact.invalid_fact_rows
        )
    )
    is_complete = (
        not is_partial_slice
        and planned_total > 0
        and scheduled_completed == planned_total
        and pending_judge_count == 0
        and not has_audit_errors
    )
    planned_repeats = max(repeats_by_tid.values(), default=int(manifest.get("planned_repeats") or sel.get("repeats") or 0))
    cov: dict[str, Any] = {
        "schedule_mode": sched["repeat_schedule"],
        "repeat_schedule": sched["repeat_schedule"],
        "repeat_schedule_version": sched["repeat_schedule_version"],
        "repeat_schedule_hash": sched["repeat_schedule_hash"],
        "planned_repeats": planned_repeats,
        "planned_runs_by_repeat": dict(sched.get("planned_runs_by_repeat") or {}),
        "executed_repeats": executed_repeats,
        "executed_repeats_count": len(executed_repeats),
        "partial_repeats": partial_repeats,
        "planned_units_total": planned_total,
        "scheduled_completed_units": scheduled_completed,
        "extra_unscheduled_units": extra_unscheduled,
        "completed_units": scheduled_completed + extra_unscheduled,
        "pending_judge_units": pending_judge_count,
        "conflicting_positions_count": len(conflict_positions),
        "mismatched_key_positions_count": len(mismatched_positions),
        "missing_scheduled_count": len(plan_vs_fact.missing_scheduled) if plan_vs_fact is not None else max(0, planned_total - scheduled_completed),
        "coverage_status": "complete" if is_complete else "partial",
    }
    if slice_name:
        cov["slice_name"] = str(slice_name)
    return cov


def _build_equal_weight_metrics(
    checks: Sequence[IngestedMetricCheck],
    *,
    manifest: Mapping[str, Any],
    sched: Mapping[str, Any],
    all_metric_names: Sequence[str],
    expected_units_by_metric: Mapping[str, Sequence[tuple[str, int, Sequence[str]]]],
    applicability_known_by_metric: Mapping[str, bool],
) -> dict[str, dict[str, Any]]:
    """Build equal-weight-by-test metrics (``docs/evaluation/repeat-schedule-3-2-1.md`` §3.4).

    For each applicable primary/e2e metric ``M``:
    - Each applicable ``test_id`` ``i`` has equal weight ``1 / N`` regardless of ``k_i ∈ {1, 2, 3, 5}``.
    - Inside each scheduled repeat ``r ∈ 1..k_i``, all applicable variants aggregate via the
      composite mandatory rule (all pass -> pass, any fail -> fail, else incomplete).
    - ``test_pass_rate = passed_repeats / k_i`` iff ``incomplete_repeats == 0``, else ``None``.
    - ``value = sum(p_i) / N`` iff ``N > 0`` and ``incomplete_tests == 0``, else ``None``;
      ``confirmed_value`` averages ``p_i`` over completed tests only.
    - ``by_test`` is a sorted ``list[dict]`` (100% secret-audit safe for ``*ssh-key*`` IDs).
    """
    sel = manifest.get("selection") if isinstance(manifest.get("selection"), Mapping) else {}
    selected_variants_by_tid: dict[str, tuple[str, ...]] = {}
    for leaf in sel.get("selected_leaves") or ():
        if isinstance(leaf, Mapping) and leaf.get("test_id"):
            tid_l = str(leaf["test_id"])
            app_v = leaf.get("applicable_variants")
            if isinstance(app_v, Sequence) and not isinstance(app_v, (str, bytes)) and len(app_v) > 0:
                selected_variants_by_tid[tid_l] = tuple(sorted(str(v) for v in app_v))

    repeats_by_tid: Mapping[str, int] = sched.get("repeats_by_test_id") or {}
    fallback_repeats = (
        int(manifest["planned_repeats"])
        if _is_pos_int(manifest.get("planned_repeats"))
        else (int(sel["repeats"]) if _is_pos_int(sel.get("repeats")) else 1)
    )

    # Index non-fixture, non-e2e-diagnostic checks by metric -> test_id -> repeat -> variant
    by_metric: dict[str, dict[str, dict[int, dict[str, list[IngestedMetricCheck]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    )
    for chk in checks:
        if chk.is_e2e_diagnostic_link or chk.is_fixture:
            continue
        by_metric[chk.metric][chk.test_id][chk.repeat][chk.variant].append(chk)

    out: dict[str, dict[str, Any]] = {}
    for mname in sorted(all_metric_names):
        if mname in DIAGNOSTIC_METRICS or mname in ("fmt-json", "fmt-schema"):
            continue
        m_obs = by_metric.get(mname, {})
        exp_units = expected_units_by_metric.get(mname) or ()
        exp_vars_by_tid_rep: dict[tuple[str, int], tuple[str, ...]] = {}
        exp_tids: set[str] = set()
        exp_max_rep_by_tid: dict[str, int] = defaultdict(int)
        for raw_tid, raw_rep, raw_vars in exp_units:
            tid_e = str(raw_tid)
            rep_e = int(raw_rep)
            exp_tids.add(tid_e)
            exp_max_rep_by_tid[tid_e] = max(exp_max_rep_by_tid[tid_e], rep_e)
            exp_vars_by_tid_rep[(tid_e, rep_e)] = tuple(sorted(str(v) for v in raw_vars))

        applicable_tids = sorted(set(m_obs.keys()) | exp_tids)
        by_test_rows: list[dict[str, Any]] = []
        complete_rates: list[float] = []

        for tid in applicable_tids:
            tid_obs = m_obs.get(tid, {})
            obs_max_rep = max(tid_obs.keys(), default=0)
            if tid in repeats_by_tid and int(repeats_by_tid[tid]) >= 1:
                k_i = int(repeats_by_tid[tid])
            else:
                k_i = max(obs_max_rep, exp_max_rep_by_tid.get(tid, 0), fallback_repeats, 1)

            observed_vars_union = tuple(
                sorted({v for rep_map in tid_obs.values() for v in rep_map})
            )
            default_vars = selected_variants_by_tid.get(tid) or observed_vars_union

            repeat_outcomes: dict[str, str] = {}
            passed_r = 0
            failed_r = 0
            incomplete_r = 0

            for rep in range(1, k_i + 1):
                exp_vars = exp_vars_by_tid_rep.get((tid, rep)) or default_vars
                rep_map = tid_obs.get(rep, {})
                if not exp_vars:
                    rep_status: OutcomeStatus = "incomplete"
                else:
                    v_statuses: list[OutcomeStatus] = []
                    for var in exp_vars:
                        v_chks = rep_map.get(var)
                        if not v_chks:
                            v_statuses.append("incomplete")
                        else:
                            v_statuses.append(aggregate_mandatory_statuses([c.status for c in v_chks]))
                    rep_status = aggregate_mandatory_statuses(v_statuses)
                repeat_outcomes[str(rep)] = rep_status
                if rep_status == "pass":
                    passed_r += 1
                elif rep_status == "fail":
                    failed_r += 1
                else:
                    incomplete_r += 1

            evaluated_r = passed_r + failed_r
            test_pass_rate: float | None = (passed_r / k_i) if (incomplete_r == 0 and k_i > 0) else None
            if test_pass_rate is not None:
                complete_rates.append(test_pass_rate)

            by_test_rows.append(
                {
                    "test_id": tid,
                    "planned_repeats": k_i,
                    "evaluated_repeats": evaluated_r,
                    "passed_repeats": passed_r,
                    "failed_repeats": failed_r,
                    "incomplete_repeats": incomplete_r,
                    "test_pass_rate": test_pass_rate,
                    "repeat_outcomes": repeat_outcomes,
                }
            )

        n_tests = len(by_test_rows)
        complete_tests = len(complete_rates)
        incomplete_tests = n_tests - complete_tests
        confirmed_value: float | None = (
            (sum(complete_rates) / complete_tests) if complete_tests > 0 else None
        )

        applicability_known = applicability_known_by_metric.get(mname, True)
        if not applicability_known:
            app_tests_out: int | None = None
            val: float | None = None
            reason: str | None = "unknown_applicability"
        elif n_tests == 0:
            app_tests_out = 0
            val = None
            reason = "no_applicable_tests"
        elif incomplete_tests > 0:
            app_tests_out = n_tests
            val = None
            reason = f"incomplete_tests ({complete_tests}/{n_tests} complete)"
        else:
            app_tests_out = n_tests
            val = sum(complete_rates) / n_tests
            reason = None

        thresh = PRIMARY_THRESHOLDS.get(mname)
        target = thresh["target"] if thresh else None
        abs_alert = thresh["absolute_alert"] if thresh else None
        signals: list[dict[str, Any]] = []
        if val is not None and abs_alert is not None and val < abs_alert:
            signals.append(
                {
                    "kind": "below_section_3_1_threshold",
                    "metric": mname,
                    "value": val,
                    "threshold": abs_alert,
                    "auto_rollback": False,
                }
            )

        out[mname] = {
            "metric": mname,
            "category": _metric_category_name(mname),
            "unit": "test_equal_weight",
            "unit_kind": "test_equal_weight",
            "applicable_tests": app_tests_out,
            "complete_tests": complete_tests,
            "incomplete_tests": incomplete_tests,
            "value": val,
            "confirmed_value": confirmed_value,
            "reason": reason,
            "target": target,
            "absolute_alert": abs_alert,
            "below_target": (val < target) if (val is not None and target is not None) else None,
            "below_absolute_alert": (val < abs_alert) if (val is not None and abs_alert is not None) else None,
            "signals": signals,
            "by_test": by_test_rows,
        }

    return out


def compute_fixed_sample_repeat_spread(
    *,
    equal_weight_metrics: Mapping[str, Mapping[str, Any]],
    chain_reports: Sequence[ChainReportRecord],
    manifest: Mapping[str, Any],
    sched: Mapping[str, Any],
) -> dict[str, Any]:
    """Compute fixed-sample repeat-to-repeat spread across identical applicable test sets (``O-06`` 06.6, ``O-06-T05``).

    Guarantees:
    - ``r1_r3_fixed`` compares R1, R2, R3 strictly on tests scheduled with ``planned_repeats >= 3``.
    - ``r1_r2_fixed`` compares R1, R2 strictly on tests scheduled with ``planned_repeats >= 2``.
    - ``chains_fixed`` compares repeats strictly on the fixed set of chain variants scheduled for
      ``>= 2`` repeats (e.g. 8 variants across R1..R3: ``3/8, 4/8, 0/8 -> min=0.0, max=0.5, range_pp=50.0``).
    - Single-repeat (``1×``) tests have ``spread = None`` with ``reason = "single_repeat"``.
    - Any missing/incomplete mandatory outcome inside a fixed slice leaves ``min``/``max``/``range_pp``
      equal to ``None`` with explicit ``coverage``.
    """
    sel = manifest.get("selection") if isinstance(manifest.get("selection"), Mapping) else {}
    raw_leaves = sel.get("selected_leaves") if isinstance(sel.get("selected_leaves"), Sequence) else ()
    repeats_by_tid: Mapping[str, int] = sched.get("repeats_by_test_id") or {}

    variants_by_tid: dict[str, tuple[str, ...]] = {}
    planned_chain_variants: dict[tuple[str, str], int] = {}
    for leaf in raw_leaves:
        if not isinstance(leaf, Mapping) or not leaf.get("test_id"):
            continue
        tid = str(leaf["test_id"])
        app_v = leaf.get("applicable_variants")
        vlist = (
            tuple(sorted(str(v) for v in app_v))
            if isinstance(app_v, Sequence) and not isinstance(app_v, (str, bytes)) and len(app_v) > 0
            else ("default",)
        )
        variants_by_tid[tid] = vlist
        k_i = int(repeats_by_tid.get(tid, 0))
        if leaf.get("kind") == "chain" or tid.startswith("chain/"):
            for v in vlist:
                planned_chain_variants[(tid, v)] = max(k_i, 1)

    r1_r3_tids = sorted(tid for tid, k_i in repeats_by_tid.items() if int(k_i) >= 3)
    r1_r2_tids = sorted(tid for tid, k_i in repeats_by_tid.items() if int(k_i) >= 2)

    def _build_metric_fixed_slice(target_repeats: tuple[int, ...]) -> dict[str, Any]:
        min_k = max(target_repeats)
        by_metric: dict[str, Any] = {}
        for mname, mrow in sorted(equal_weight_metrics.items()):
            rows = mrow.get("by_test") if isinstance(mrow.get("by_test"), list) else []
            fixed_tests = [
                t for t in rows if isinstance(t, Mapping) and int(t.get("planned_repeats") or 0) >= min_k
            ]
            denom = len(fixed_tests)
            by_repeat: dict[str, dict[str, Any]] = {}
            repeat_vals: list[float] = []
            evaluated_total = 0
            expected_total = denom * len(target_repeats)
            incomplete_repeats: list[int] = []

            for rep in target_repeats:
                num = 0
                fail_cnt = 0
                inc_cnt = 0
                for t in fixed_tests:
                    ro = t.get("repeat_outcomes") if isinstance(t.get("repeat_outcomes"), Mapping) else {}
                    st = ro.get(str(rep))
                    if st == "pass":
                        num += 1
                    elif st == "fail":
                        fail_cnt += 1
                    else:
                        inc_cnt += 1
                ev_cnt = num + fail_cnt
                evaluated_total += ev_cnt
                val: float | None = (num / denom) if (denom > 0 and inc_cnt == 0) else None
                if val is not None:
                    repeat_vals.append(val)
                else:
                    incomplete_repeats.append(rep)
                by_repeat[str(rep)] = {
                    "numerator": num,
                    "denominator": denom,
                    "evaluated": ev_cnt,
                    "incomplete": inc_cnt,
                    "value": val,
                }

            complete = denom > 0 and len(repeat_vals) == len(target_repeats) and len(target_repeats) >= 2
            min_v = min(repeat_vals) if complete else None
            max_v = max(repeat_vals) if complete else None
            range_pp = round((max_v - min_v) * 100.0, 6) if (min_v is not None and max_v is not None) else None
            by_metric[mname] = {
                "metric": mname,
                "repeats": list(target_repeats),
                "fixed_test_count": denom,
                "by_repeat": by_repeat,
                "min": min_v,
                "max": max_v,
                "range_pp": range_pp,
                "complete": complete,
                "coverage": {
                    "evaluated_units": evaluated_total,
                    "expected_units": expected_total,
                    "missing_or_incomplete_units": expected_total - evaluated_total,
                    "incomplete_repeats": incomplete_repeats,
                },
                "reason": None if complete else ("no_applicable_tests" if denom == 0 else "incomplete_fixed_slice"),
            }
        return by_metric

    r1_r3_fixed = {
        "repeats": [1, 2, 3],
        "selected_tests_count": len(r1_r3_tids),
        "selected_variants_count": sum(len(variants_by_tid.get(t, ("default",))) for t in r1_r3_tids),
        "by_metric": _build_metric_fixed_slice((1, 2, 3)),
    }
    r1_r2_fixed = {
        "repeats": [1, 2],
        "selected_tests_count": len(r1_r2_tids),
        "selected_variants_count": sum(len(variants_by_tid.get(t, ("default",))) for t in r1_r2_tids),
        "by_metric": _build_metric_fixed_slice((1, 2)),
    }

    # Chains fixed slice (8 variants across R1..R3 on v0.5, or observed/planned fixed chain variants)
    chain_outcomes_by_key: dict[tuple[str, str, int], OutcomeStatus] = {}
    observed_chain_pairs: set[tuple[str, str]] = set()
    observed_chain_repeats: set[int] = set()
    for cr in chain_reports:
        pair = (cr.chain_id, cr.variant)
        observed_chain_pairs.add(pair)
        observed_chain_repeats.add(int(cr.repeat))
        chain_outcomes_by_key[(cr.chain_id, cr.variant, int(cr.repeat))] = cr.status

    if planned_chain_variants:
        max_chain_k = max(planned_chain_variants.values(), default=0)
        fixed_chain_pairs = sorted(
            pair for pair, k_i in planned_chain_variants.items() if k_i >= max(2, min(3, max_chain_k))
        )
        chain_target_repeats = tuple(range(1, min(max_chain_k, 3) + 1)) if max_chain_k >= 2 else ()
    elif observed_chain_pairs:
        fixed_chain_pairs = sorted(observed_chain_pairs)
        max_obs_r = max(observed_chain_repeats, default=0)
        chain_target_repeats = tuple(range(1, max_obs_r + 1)) if max_obs_r >= 2 else ()
    else:
        fixed_chain_pairs = []
        chain_target_repeats = ()

    ch_denom = len(fixed_chain_pairs)
    ch_by_repeat: dict[str, dict[str, Any]] = {}
    ch_vals: list[float] = []
    ch_eval_total = 0
    ch_exp_total = ch_denom * len(chain_target_repeats)
    ch_inc_reps: list[int] = []
    for rep in chain_target_repeats:
        c_num = 0
        c_fail = 0
        c_inc = 0
        for cid, cvar in fixed_chain_pairs:
            st = chain_outcomes_by_key.get((cid, cvar, rep))
            if st == "pass":
                c_num += 1
            elif st == "fail":
                c_fail += 1
            else:
                c_inc += 1
        c_ev = c_num + c_fail
        ch_eval_total += c_ev
        c_val: float | None = (c_num / ch_denom) if (ch_denom > 0 and c_inc == 0) else None
        if c_val is not None:
            ch_vals.append(c_val)
        else:
            ch_inc_reps.append(rep)
        ch_by_repeat[str(rep)] = {
            "numerator": c_num,
            "denominator": ch_denom,
            "evaluated": c_ev,
            "incomplete": c_inc,
            "value": c_val,
        }

    ch_complete = ch_denom > 0 and len(chain_target_repeats) >= 2 and len(ch_vals) == len(chain_target_repeats)
    ch_min = min(ch_vals) if ch_complete else None
    ch_max = max(ch_vals) if ch_complete else None
    ch_range_pp = round((ch_max - ch_min) * 100.0, 6) if (ch_min is not None and ch_max is not None) else None
    chains_fixed: dict[str, Any] = {
        "repeats": list(chain_target_repeats),
        "fixed_variant_count": ch_denom,
        "by_repeat": ch_by_repeat,
        "min": ch_min,
        "max": ch_max,
        "range_pp": ch_range_pp,
        "complete": ch_complete,
        "coverage": {
            "evaluated_units": ch_eval_total,
            "expected_units": ch_exp_total,
            "missing_or_incomplete_units": ch_exp_total - ch_eval_total,
            "incomplete_repeats": ch_inc_reps,
        },
        "reason": (
            None
            if ch_complete
            else ("no_multi_repeat_chains" if (ch_denom == 0 or len(chain_target_repeats) < 2) else "incomplete_fixed_slice")
        ),
    }

    # Per-test spread entries (list[dict], secret-safe for *ssh-key* IDs; single_repeat -> spread=None!)
    by_test_map: dict[tuple[str, str], dict[str, Any]] = {}
    for mname, mrow in sorted(equal_weight_metrics.items()):
        for trow in mrow.get("by_test") or ():
            if not isinstance(trow, Mapping) or not trow.get("test_id"):
                continue
            tid = str(trow["test_id"])
            k_i = int(trow.get("planned_repeats") or 1)
            ro = dict(trow.get("repeat_outcomes") or {})
            if k_i <= 1:
                entry = {
                    "metric": mname,
                    "test_id": tid,
                    "planned_repeats": k_i,
                    "repeat_outcomes": ro,
                    "spread": None,
                    "min": None,
                    "max": None,
                    "range_pp": None,
                    "flipped": None,
                    "reason": "single_repeat",
                }
            else:
                vals = [ro.get(str(r)) for r in range(1, k_i + 1)]
                if all(v in ("pass", "fail") for v in vals):
                    nums = [1.0 if v == "pass" else 0.0 for v in vals]
                    t_min = min(nums)
                    t_max = max(nums)
                    t_range = round((t_max - t_min) * 100.0, 6)
                    entry = {
                        "metric": mname,
                        "test_id": tid,
                        "planned_repeats": k_i,
                        "repeat_outcomes": ro,
                        "spread": t_range,
                        "min": t_min,
                        "max": t_max,
                        "range_pp": t_range,
                        "flipped": t_min != t_max,
                        "reason": None,
                    }
                else:
                    entry = {
                        "metric": mname,
                        "test_id": tid,
                        "planned_repeats": k_i,
                        "repeat_outcomes": ro,
                        "spread": None,
                        "min": None,
                        "max": None,
                        "range_pp": None,
                        "flipped": None,
                        "reason": "incomplete_repeats",
                    }
            by_test_map[(mname, tid)] = entry

    return {
        "r1_r3_fixed": r1_r3_fixed,
        "r1_r2_fixed": r1_r2_fixed,
        "chains_fixed": chains_fixed,
        "by_test": [by_test_map[k] for k in sorted(by_test_map.keys())],
    }


def evaluate_o06_absolute_signals(summary: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate §3.1 target & absolute alert signals strictly on ``equal_weight_metrics`` + ``format_metrics`` (``O-06-T07``).

    Rules:
    - Node & e2e primary metrics come strictly from ``summary['equal_weight_metrics']``.
    - ``fmt-json`` & ``fmt-schema`` come from ``summary['format_metrics']`` (own counting unit ``model_turn``).
    - Calls :func:`evaluate_primary_signals` with ``delta_pp=None``.
    - Explicitly distinguishes:
      - ``"target_met"`` (``value >= target``),
      - ``"below_target_no_alert"`` (``absolute_alert <= value < target``),
      - ``"absolute_alert"`` (``value < absolute_alert``, strictly ``<``),
      - ``"unknown"`` (``value is None``, NEVER raises alert!).
    - Diagnostic metrics NEVER trigger alerts; ``auto_rollback`` is ALWAYS ``False``.
    """
    ew = summary.get("equal_weight_metrics") if isinstance(summary.get("equal_weight_metrics"), Mapping) else {}
    fmt = summary.get("format_metrics") if isinstance(summary.get("format_metrics"), Mapping) else {}
    diag = summary.get("diagnostic_metrics") if isinstance(summary.get("diagnostic_metrics"), Mapping) else {}

    metrics_out: dict[str, dict[str, Any]] = {}
    alerts: list[dict[str, Any]] = []
    target_met_list: list[str] = []
    below_target_no_alert_list: list[str] = []
    unknown_list: list[str] = []

    candidate_metric_names = sorted(
        (set(ew.keys()) | {"fmt-json", "fmt-schema"}) - set(DIAGNOSTIC_METRICS)
    )
    for mname in candidate_metric_names:
        if mname in ("fmt-json", "fmt-schema"):
            row = fmt.get(mname) if isinstance(fmt.get(mname), Mapping) else None
            source_section = "format_metrics"
        else:
            row = ew.get(mname) if isinstance(ew.get(mname), Mapping) else None
            source_section = "equal_weight_metrics"
        if row is None:
            continue

        val = row.get("value")
        thresh = PRIMARY_THRESHOLDS.get(mname)
        target = thresh["target"] if thresh is not None else None
        abs_thr = thresh["absolute_alert"] if thresh is not None else None
        sigs = evaluate_primary_signals(
            metric=mname,
            current_value=val if isinstance(val, (int, float)) and not isinstance(val, bool) else None,
            delta_pp=None,
            is_diagnostic=False,
        )

        if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
            status = "unknown"
            target_met: bool | None = None
            alert_flag = False
            unknown_list.append(mname)
        elif abs_thr is not None and float(val) < abs_thr:
            status = "absolute_alert"
            target_met = False
            alert_flag = True
            alerts.extend(sigs)
        elif target is not None and float(val) < target:
            status = "below_target_no_alert"
            target_met = False
            alert_flag = False
            below_target_no_alert_list.append(mname)
        else:
            status = "target_met"
            target_met = True if target is not None else None
            alert_flag = False
            target_met_list.append(mname)

        metrics_out[mname] = {
            "metric": mname,
            "source": source_section,
            "unit": row.get("unit"),
            "value": float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None,
            "target": target,
            "absolute_alert": abs_thr,
            "status": status,
            "target_met": target_met,
            "alert": alert_flag,
            "reason": row.get("reason"),
            "signals": sigs,
            "auto_rollback": False,
        }

    diag_out: dict[str, dict[str, Any]] = {}
    for dname, drow in sorted(diag.items()):
        if not isinstance(drow, Mapping):
            continue
        dval = drow.get("value")
        dsigs = evaluate_primary_signals(
            metric=dname,
            current_value=dval if isinstance(dval, (int, float)) and not isinstance(dval, bool) else None,
            delta_pp=None,
            is_diagnostic=True,
        )
        diag_out[dname] = {
            "metric": dname,
            "source": "diagnostic_metrics",
            "value": float(dval) if isinstance(dval, (int, float)) and not isinstance(dval, bool) else None,
            "status": "diagnostic_no_alert",
            "alert": False,
            "signals": dsigs,
            "auto_rollback": False,
        }

    return {
        "metrics": metrics_out,
        "diagnostic_metrics": diag_out,
        "alerts": alerts,
        "target_met_metrics": target_met_list,
        "below_target_no_alert_metrics": below_target_no_alert_list,
        "unknown_metrics": unknown_list,
        "auto_rollback": False,
    }


def _build_r1_only_slice(
    *,
    manifest: Mapping[str, Any],
    observation_records: Sequence[Mapping[str, Any]],
    ingested: IngestedObservations,
    scheduled_checks: Sequence[IngestedMetricCheck],
    sched: Mapping[str, Any],
    extra_unit_keys: set[tuple[str, str, int]],
    expected_units_by_metric: Mapping[str, Sequence[tuple[str, int, Sequence[str]]]],
    applicability_known_by_metric: Mapping[str, bool],
    quarantined_positions: set[tuple[str, str, int]] | None = None,
    model_dispatch_validations: Sequence[Mapping[str, Any]] | None = None,
    schema_version: int = 1,
) -> dict[str, Any]:
    """Build deterministic ``repeat == 1`` slice (``R1``) across primary, E2E, format & chains."""
    quarantined = quarantined_positions or set()
    r1_checks = [c for c in scheduled_checks if c.repeat == 1]

    r1_exp_map: dict[str, list[tuple[str, int, Sequence[str]]]] = {}
    for mname, units in expected_units_by_metric.items():
        r1_u = [u for u in units if int(u[1]) == 1]
        if r1_u:
            r1_exp_map[mname] = r1_u

    r1_metric_names: set[str] = set(r1_exp_map.keys())
    for chk in r1_checks:
        if not chk.is_e2e_diagnostic_link and not chk.is_fixture:
            r1_metric_names.add(chk.metric)

    r1_primary: dict[str, dict[str, Any]] = {}
    r1_e2e: dict[str, dict[str, Any]] = {}
    for mname in sorted(r1_metric_names):
        if mname in DIAGNOSTIC_METRICS:
            continue
        row = build_summary_row(
            metric=mname,
            checks=r1_checks,
            expected_units=r1_exp_map.get(mname),
            applicability_known=applicability_known_by_metric.get(mname, True),
            apply_primary_thresholds=True,
        )
        if mname in (E2E_STATE_METRIC, "e2e"):
            r1_e2e[mname] = row
        else:
            r1_primary[mname] = row

    # R1-only events & scopes (excluding system, quarantined & unscheduled extra observations)
    r1_events: list[NormalizedEvent] = []
    r1_seen_eids: set[str] = set()
    r1_scope_keys: set[tuple[str, str]] = set()
    for rec_dict, rec_events in ingested.events_by_record:
        if rec_dict.get("kind") == "system":
            continue
        rep_val = int(rec_dict.get("repeat") or 1)
        tid_val = str(rec_dict.get("test_id") or "")
        var_val = str(rec_dict.get("variant") or "default")
        if rep_val != 1 or (tid_val, var_val, rep_val) in extra_unit_keys or (tid_val, var_val, rep_val) in quarantined:
            continue
        if rec_dict.get("session_id"):
            r1_scope_keys.add(("session", str(rec_dict["session_id"])))
        for ev in rec_events:
            r1_scope_keys.add((ev.scope_kind, ev.scope_id))
            if ev.event_id not in r1_seen_eids:
                r1_seen_eids.add(ev.event_id)
                r1_events.append(ev)

    r1_ingested_view = IngestedObservations(
        events=r1_events,
        scope_proofs={
            sk: ingested.scope_proofs[sk]
            for sk in r1_scope_keys
            if sk in ingested.scope_proofs
        },
    )
    r1_fmt_report = score_format_events(
        r1_events,
        model_dispatch_validations=model_dispatch_validations,
        schema_version=schema_version,
    )
    r1_format_section = _build_format_summary_section(
        r1_fmt_report,
        ingested=r1_ingested_view,
        model_dispatch_validations=model_dispatch_validations,
        schema_version=schema_version,
    )

    r1_chains = [
        c
        for c in ingested.chain_reports
        if c.repeat == 1
        and (c.chain_id, c.variant, c.repeat) not in extra_unit_keys
        and (c.chain_id, c.variant, c.repeat) not in quarantined
    ]
    r1_chain_section = {
        "total": len(r1_chains),
        "passed": sum(1 for c in r1_chains if c.status == "pass"),
        "failed": sum(1 for c in r1_chains if c.status == "fail"),
        "incomplete": sum(1 for c in r1_chains if c.status == "incomplete"),
        "chains": [c.to_dict() for c in r1_chains],
    }

    r1_latest: dict[tuple[str, str], Mapping[str, Any]] = {}
    for rec in observation_records:
        if not isinstance(rec, Mapping) or rec.get("kind") == "system":
            continue
        if not rec.get("test_id"):
            continue
        raw_rep = rec.get("repeat", 1)
        if type(raw_rep) is not int or raw_rep != 1:
            continue
        tid_val = str(rec["test_id"])
        var_val = str(rec.get("variant") or "default")
        if (tid_val, var_val, 1) in extra_unit_keys or (tid_val, var_val, 1) in quarantined:
            continue
        r1_latest[(tid_val, var_val)] = rec

    r1_completed = sum(1 for r in r1_latest.values() if r.get("judge_status") != "pending_judge")
    r1_pending = sum(1 for r in r1_latest.values() if r.get("judge_status") == "pending_judge")
    planned_by_rep = sched.get("planned_runs_by_repeat") or {}
    if "1" in planned_by_rep and int(planned_by_rep["1"]) > 0:
        r1_planned = int(planned_by_rep["1"])
    else:
        r1_planned = len(r1_latest)

    return {
        "repeat": 1,
        "planned_units": r1_planned,
        "completed_units": r1_completed,
        "pending_judge_units": r1_pending,
        "primary_metrics": r1_primary,
        "e2e_metrics": r1_e2e,
        "format_metrics": r1_format_section,
        "chains": r1_chain_section,
    }


def recompute_reproducible_summary(
    run_dir_or_manifest: Path | str | Mapping[str, Any],
    observation_records: Sequence[Mapping[str, Any]] | None = None,
    *,
    bundle: ObservationsBundle | None = None,
    expected_units_by_metric: Mapping[str, Sequence[tuple[str, int, Sequence[str]]]] | None = None,
    applicability_known_by_metric: Mapping[str, bool] | None = None,
    decision: HumanReleaseDecision | Mapping[str, Any] | None = None,
    gpu_hourly_rate_usd: float | None = None,
    minimal_path_budget_s: float = MINIMAL_PATH_P95_BUDGET_S,
    write: bool = False,
    sqlite_engine: Engine | None = None,
    sqlite_window: tuple[str, str] | None = None,
    model_dispatch_validations: Sequence[Mapping[str, Any]] | None = None,
    schema_version: int | None = None,
    pinned_criteria_by_key: Mapping[Any, Mapping[str, str]] | None = None,
) -> dict[str, Any]:
    """Deterministically recompute ``summary.json`` strictly from manifest + persisted observations (E16, O-06).

    Works identically when given a ``runs/<id>/`` directory path (after SQLite deletion!) or
    in-memory ``(manifest, observation_records)``.
    """
    run_dir: Path | None = None
    if isinstance(run_dir_or_manifest, (str, Path)):
        run_dir = Path(run_dir_or_manifest)
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        if observation_records is None:
            obs_path = run_dir / "observations.jsonl"
            loaded_records: list[dict[str, Any]] = []
            if obs_path.is_file():
                for line in obs_path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        loaded_records.append(json.loads(line))
            observation_records = loaded_records
        if bundle is None and (run_dir / "observations" / "manifest.json").is_file() and (run_dir / "observations" / "observations.jsonl").is_file():
            bundle = load_observations_bundle(run_dir / "observations")
        if model_dispatch_validations is None:
            for mdv_cand in (
                run_dir / "model_dispatch_validations.json",
                run_dir / "observations" / "model_dispatch_validations.json",
                run_dir / "model_dispatch_validations.jsonl",
                run_dir / "observations" / "model_dispatch_validations.jsonl",
            ):
                if mdv_cand.is_file():
                    if mdv_cand.suffix == ".json":
                        raw_mdv_doc = json.loads(mdv_cand.read_text(encoding="utf-8"))
                        if isinstance(raw_mdv_doc, list):
                            model_dispatch_validations = [r for r in raw_mdv_doc if isinstance(r, Mapping)]
                        elif isinstance(raw_mdv_doc, Mapping):
                            rows_seq = raw_mdv_doc.get("rows") or raw_mdv_doc.get("model_dispatch_validations") or []
                            model_dispatch_validations = [r for r in rows_seq if isinstance(r, Mapping)]
                    else:
                        loaded_mdv: list[dict[str, Any]] = []
                        for line in mdv_cand.read_text(encoding="utf-8").splitlines():
                            if line.strip():
                                loaded_mdv.append(json.loads(line))
                        model_dispatch_validations = loaded_mdv
                    break
        if decision is None and (run_dir / "summary.json").is_file():
            try:
                prev_sum = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
                if isinstance(prev_sum.get("decision"), Mapping):
                    decision = prev_sum["decision"]
            except (OSError, ValueError):
                pass
    else:
        manifest = dict(run_dir_or_manifest)
        observation_records = list(observation_records or ())

    run_id = str(manifest.get("run_id") or (run_dir.name if run_dir else "eval-run"))

    # Resolve schema_version & collect any per-record model_dispatch_validations snapshots.
    raw_sv = (
        schema_version
        if schema_version is not None
        else manifest.get("schema_version", manifest.get("observation_schema_version", 1))
    )
    eff_schema_version = int(raw_sv) if type(raw_sv) is int and raw_sv >= 1 else 1
    collected_mdvs: list[Mapping[str, Any]] | None = (
        list(model_dispatch_validations) if model_dispatch_validations is not None else None
    )
    for rec in observation_records:
        if isinstance(rec, Mapping) and isinstance(rec.get("model_dispatch_validations"), Sequence) and not isinstance(
            rec.get("model_dispatch_validations"), (str, bytes)
        ):
            if collected_mdvs is None:
                collected_mdvs = []
            for mrow in rec["model_dispatch_validations"]:
                if isinstance(mrow, Mapping):
                    collected_mdvs.append(mrow)

    # Resolve GPU hourly rate from explicit arg -> manifest.pricing -> RD-003 default ($0.50/h)
    resolved_rate: float | None
    if gpu_hourly_rate_usd is not None:
        resolved_rate = float(gpu_hourly_rate_usd)
    elif isinstance(manifest.get("pricing"), Mapping) and "gpu_hourly_rate_usd" in manifest["pricing"]:
        raw_r = manifest["pricing"]["gpu_hourly_rate_usd"]
        resolved_rate = float(raw_r) if raw_r is not None else None
    else:
        resolved_rate = DEFAULT_GPU_HOURLY_RATE_USD

    # Extract pinned judge instruction & rubric hashes from manifest (falling back to published canon).
    man_judge = manifest.get("judge") if isinstance(manifest.get("judge"), Mapping) else {}
    pinned_inst_hash = (
        str(man_judge["instruction_sha256"])
        if isinstance(man_judge.get("instruction_sha256"), str) and man_judge["instruction_sha256"].strip()
        else hash_judge_instruction()
    )
    pinned_rh_map: dict[str, str] = dict(all_rubric_hashes())
    if isinstance(man_judge.get("rubric_hashes"), Mapping):
        for rk, rv in man_judge["rubric_hashes"].items():
            if isinstance(rv, str) and rv.strip():
                pinned_rh_map[str(rk)] = rv.strip()

    ingested = ingest_observations(
        observation_records,
        bundle=bundle,
        pinned_instruction_hash=pinned_inst_hash,
        pinned_rubric_hashes=pinned_rh_map,
        pinned_criteria_by_key=pinned_criteria_by_key,
    )
    sched = infer_schedule_from_manifest(manifest)

    # Independent SQLite plan-vs-fact audit BEFORE any dict conversion or aggregation (O-06 06.3 / 06.4)!
    sel_block = manifest.get("selection") if isinstance(manifest.get("selection"), Mapping) else {}
    plan_entries = _build_plan_entries_from_manifest(manifest, sched)
    non_sys_obs = [
        r for r in observation_records if isinstance(r, Mapping) and r.get("kind") != "system"
    ]
    req_fact_hash = eff_schema_version >= 2 or any("test_hash" in r for r in non_sys_obs)
    req_fact_seed = eff_schema_version >= 2 or any("seed" in r for r in non_sys_obs)
    plan_vs_fact = audit_plan_vs_fact_sqlite(
        plan_entries,
        observation_records,
        dataset=str(manifest.get("dataset_version") or EVAL_FORMAT_VERSION),
        slice_name=str(manifest.get("slice_name") or sel_block.get("slice_name") or sel_block.get("portion") or "minimum"),
        run_id=run_id,
        dedup_identical_rereads=True,
        require_fact_hash=req_fact_hash,
        require_fact_seed=req_fact_seed,
    )

    extra_observations, extra_unit_keys = _classify_extra_observations(
        manifest, observation_records, ingested, sched
    )
    # Only enforce SQLite extra_positions on explicit (non-legacy) schedules so legacy pre-E-F12 archives
    # keep 100% backward compatibility.
    if not sched.get("is_legacy_inferred", True) and plan_entries:
        extra_unit_keys = extra_unit_keys | plan_vs_fact.extra_positions

    quarantined_positions = plan_vs_fact.conflict_positions | plan_vs_fact.mismatched_positions
    excluded_from_scheduled = extra_unit_keys | quarantined_positions

    # Track metrics touched by quarantined (conflicting or key-mismatched) scheduled positions so
    # excluding their checks preserves the planned denominator and marks the metric incomplete!
    quarantined_expected_units: dict[str, list[tuple[str, int, tuple[str, ...]]]] = defaultdict(list)
    if quarantined_positions:
        seen_q_metric_pos: set[tuple[str, str, int, str]] = set()
        for chk in ingested.metric_checks:
            pos = (chk.test_id, chk.variant, chk.repeat)
            if pos in quarantined_positions and not chk.is_e2e_diagnostic_link and not chk.is_fixture:
                qkey = (chk.metric, chk.test_id, chk.repeat, chk.variant)
                if qkey not in seen_q_metric_pos:
                    seen_q_metric_pos.add(qkey)
                    quarantined_expected_units[chk.metric].append((chk.test_id, chk.repeat, (chk.variant,)))

    if excluded_from_scheduled:
        scheduled_checks = [
            chk
            for chk in ingested.metric_checks
            if (chk.test_id, chk.variant, chk.repeat) not in excluded_from_scheduled
        ]
        scheduled_chains = [
            c
            for c in ingested.chain_reports
            if (c.chain_id, c.variant, c.repeat) not in excluded_from_scheduled
        ]
        sched_events: list[NormalizedEvent] = []
        sched_seen_eids: set[str] = set()
        sched_scope_keys: set[tuple[str, str]] = set()
        for rec_dict, rec_events in ingested.events_by_record:
            if rec_dict.get("kind") != "system" and rec_dict.get("test_id"):
                raw_rep = rec_dict.get("repeat", 1)
                if type(raw_rep) is int and raw_rep >= 1:
                    rk = (
                        str(rec_dict["test_id"]),
                        str(rec_dict.get("variant") or "default"),
                        raw_rep,
                    )
                    if rk in excluded_from_scheduled:
                        continue
            if rec_dict.get("session_id"):
                sched_scope_keys.add(("session", str(rec_dict["session_id"])))
            for ev in rec_events:
                sched_scope_keys.add((ev.scope_kind, ev.scope_id))
                if ev.event_id not in sched_seen_eids:
                    sched_seen_eids.add(ev.event_id)
                    sched_events.append(ev)
        format_ingested_view = IngestedObservations(
            events=sched_events,
            scope_proofs={
                sk: ingested.scope_proofs[sk]
                for sk in sched_scope_keys
                if sk in ingested.scope_proofs
            },
            duplicate_events_collapsed=ingested.duplicate_events_collapsed,
        )
    else:
        scheduled_checks = ingested.metric_checks
        scheduled_chains = ingested.chain_reports
        format_ingested_view = ingested

    exp_map: dict[str, list[tuple[str, int, Sequence[str]]]] = {
        m: list(u) for m, u in (expected_units_by_metric or {}).items()
    }
    # Auto-derive expected units from manifest leaves that explicitly declare 'metrics'
    # (and for 'e2e' when an explicit schedule has missing e2e leaves while 'e2e' is observed).
    if expected_units_by_metric is None:
        observed_metrics_set = {
            c.metric for c in scheduled_checks if not c.is_e2e_diagnostic_link and not c.is_fixture
        }
        repeats_by_tid_m: Mapping[str, int] = sched.get("repeats_by_test_id") or {}
        for leaf in sel_block.get("selected_leaves") or ():
            if not isinstance(leaf, Mapping) or not leaf.get("test_id"):
                continue
            tid_l = str(leaf["test_id"])
            k_i = int(repeats_by_tid_m.get(tid_l, 0))
            if k_i <= 0:
                continue
            app_v = leaf.get("applicable_variants")
            vlist = (
                tuple(str(v) for v in app_v)
                if isinstance(app_v, Sequence) and not isinstance(app_v, (str, bytes)) and len(app_v) > 0
                else ("default",)
            )
            leaf_metrics = leaf.get("metrics")
            if isinstance(leaf_metrics, Sequence) and not isinstance(leaf_metrics, (str, bytes)):
                for lm in leaf_metrics:
                    m_s = str(lm)
                    for rep in range(1, k_i + 1):
                        exp_map.setdefault(m_s, []).append((tid_l, rep, vlist))
            if (
                not sched.get("is_legacy_inferred", True)
                and leaf.get("kind") == "e2e"
                and "e2e" in observed_metrics_set
            ):
                for rep in range(1, k_i + 1):
                    exp_map.setdefault("e2e", []).append((tid_l, rep, vlist))

    # Merge quarantined metric positions so planned denominators stay preserved!
    for q_metric, q_units in quarantined_expected_units.items():
        existing_pairs = {(str(u[0]), int(u[1])) for u in exp_map.get(q_metric, ())}
        for q_tid, q_rep, q_vars in q_units:
            if (q_tid, q_rep) not in existing_pairs:
                exp_map.setdefault(q_metric, []).append((q_tid, q_rep, q_vars))
                existing_pairs.add((q_tid, q_rep))

    known_map = dict(applicability_known_by_metric or {})

    all_metric_names: set[str] = set(exp_map.keys()) | set(known_map.keys())
    for chk in scheduled_checks:
        if not chk.is_e2e_diagnostic_link and not chk.is_fixture:
            all_metric_names.add(chk.metric)

    primary_metrics: dict[str, dict[str, Any]] = {}
    e2e_metrics: dict[str, dict[str, Any]] = {}
    diagnostic_metrics: dict[str, dict[str, Any]] = {}

    for mname in sorted(all_metric_names):
        row = build_summary_row(
            metric=mname,
            checks=scheduled_checks,
            expected_units=exp_map.get(mname),
            applicability_known=known_map.get(mname, True),
            apply_primary_thresholds=mname not in DIAGNOSTIC_METRICS,
        )
        if mname in DIAGNOSTIC_METRICS:
            diagnostic_metrics[mname] = row
        elif mname in (E2E_STATE_METRIC, "e2e"):
            e2e_metrics[mname] = row
        else:
            primary_metrics[mname] = row

    equal_weight_metrics = _build_equal_weight_metrics(
        scheduled_checks,
        manifest=manifest,
        sched=sched,
        all_metric_names=sorted(all_metric_names),
        expected_units_by_metric=exp_map,
        applicability_known_by_metric=known_map,
    )

    # Format metrics from deduplicated journal events (strict v2 dispatch validation when schema >= 2 or mdv provided!)
    fmt_report = score_format_events(
        format_ingested_view.events,
        model_dispatch_validations=collected_mdvs,
        schema_version=eff_schema_version,
    )
    format_section = _build_format_summary_section(
        fmt_report,
        ingested=format_ingested_view,
        model_dispatch_validations=collected_mdvs,
        schema_version=eff_schema_version,
    )

    # Separate judge-local-error breakdown by (handle, code, subcode)
    local_err_slices: dict[str, list[IngestedMetricCheck]] = defaultdict(list)
    for chk in scheduled_checks:
        if chk.metric == "judge-local-error" and chk.slice_key and not chk.is_fixture:
            local_err_slices[chk.slice_key].append(chk)
    judge_local_error_breakdown: dict[str, dict[str, Any]] = {}
    for skey in sorted(local_err_slices.keys()):
        judge_local_error_breakdown[skey] = build_summary_row(
            metric="judge-local-error",
            checks=local_err_slices[skey],
            apply_primary_thresholds=False,
        )

    # System outcomes section (proven fail blocks release)
    sys_passed = sum(1 for s in ingested.system_outcomes if s.status == "pass")
    sys_failed = sum(1 for s in ingested.system_outcomes if s.status == "fail")
    sys_incomplete = sum(1 for s in ingested.system_outcomes if s.status == "incomplete")
    system_section = {
        "total": len(ingested.system_outcomes),
        "passed": sys_passed,
        "failed": sys_failed,
        "incomplete": sys_incomplete,
        "release_blocked": sys_failed > 0,
        "release_incomplete": sys_incomplete > 0,
        "outcomes": [s.to_dict() for s in ingested.system_outcomes],
    }

    # 7-chain report section (per-variant / divergence)
    chain_section = {
        "total": len(scheduled_chains),
        "passed": sum(1 for c in scheduled_chains if c.status == "pass"),
        "failed": sum(1 for c in scheduled_chains if c.status == "fail"),
        "incomplete": sum(1 for c in scheduled_chains if c.status == "incomplete"),
        "chains": [c.to_dict() for c in scheduled_chains],
    }

    r1_only_slice = _build_r1_only_slice(
        manifest=manifest,
        observation_records=observation_records,
        ingested=ingested,
        scheduled_checks=scheduled_checks,
        sched=sched,
        extra_unit_keys=extra_unit_keys,
        expected_units_by_metric=exp_map,
        applicability_known_by_metric=known_map,
        quarantined_positions=quarantined_positions,
        model_dispatch_validations=collected_mdvs,
        schema_version=eff_schema_version,
    )
    recomputed_coverage = _compute_recompute_coverage(
        manifest,
        observation_records,
        sched,
        extra_unit_keys,
        plan_vs_fact=plan_vs_fact,
    )

    # Fixed-sample repeat spread across identical applicable test sets (O-06 06.6 / T05)
    repeat_spread = compute_fixed_sample_repeat_spread(
        equal_weight_metrics=equal_weight_metrics,
        chain_reports=scheduled_chains,
        manifest=manifest,
        sched=sched,
    )

    # Usage, latency P50/P95, TTFT & measured GPU cost
    cost_and_latency = compute_usage_cost_latency(
        ingested,
        gpu_hourly_rate_usd=resolved_rate,
        minimal_path_budget_s=minimal_path_budget_s,
        sqlite_engine=sqlite_engine,
        sqlite_window=sqlite_window,
        extra_unit_keys=extra_unit_keys,
    )

    # Collect absolute signals across primary, e2e, and format sections (NEVER diagnostic!)
    all_signals: list[dict[str, Any]] = []
    for section_dict in (primary_metrics, e2e_metrics):
        for row in section_dict.values():
            all_signals.extend(row.get("signals") or ())
    for fm_key in ("fmt-json", "fmt-schema"):
        if fm_key in format_section and isinstance(format_section[fm_key], Mapping):
            all_signals.extend(format_section[fm_key].get("signals") or ())

    # Human release decision field
    if isinstance(decision, HumanReleaseDecision):
        decision_dict = decision.to_dict()
    elif isinstance(decision, Mapping):
        st = str(decision.get("status") or "pending")
        if st not in ("pending", "accepted", "rejected"):
            st = "pending"
        decision_dict = {
            "status": st,
            "rationale": decision.get("rationale"),
            "decided_by": decision.get("decided_by"),
            "decided_at": decision.get("decided_at"),
        }
    else:
        decision_dict = HumanReleaseDecision().to_dict()

    # Three distinct orthogonal completeness statuses (O-06 Invariant 2):
    # 1. coverage_status: complete iff full unfiltered plan matrix is 100% matched with 0 conflicts/missing/mismatched/pending_judge
    if recomputed_coverage is not None:
        coverage_status_val = str(recomputed_coverage["coverage_status"])
    else:
        has_pvf_issue = bool(
            plan_vs_fact.conflicts
            or plan_vs_fact.mismatched_keys
            or plan_vs_fact.missing_scheduled
            or plan_vs_fact.invalid_plan_rows
            or plan_vs_fact.invalid_fact_rows
        )
        pending_any = sum(
            1
            for r in observation_records
            if isinstance(r, Mapping) and r.get("judge_status") == "pending_judge"
        )
        coverage_status_val = (
            "complete"
            if (not has_pvf_issue and pending_any == 0 and len(observation_records) > 0)
            else "partial"
        )

    # 2. outcome_completeness: complete iff every mandatory check across applicable metrics/chains/system has definite outcome
    unresolved_reasons: list[str] = []
    unresolved_count = 0
    for sec_name, sec_dict in (
        ("primary_metrics", primary_metrics),
        ("e2e_metrics", e2e_metrics),
    ):
        for mname, row in sorted(sec_dict.items()):
            inc_c = int(row.get("incomplete") or 0)
            if inc_c > 0:
                unresolved_count += inc_c
                unresolved_reasons.append(f"{sec_name}.{mname}:incomplete={inc_c}")
            elif row.get("applicability_status") == "unknown":
                unresolved_count += 1
                unresolved_reasons.append(f"{sec_name}.{mname}:unknown_applicability")
    for mname, row in sorted(equal_weight_metrics.items()):
        inc_t = int(row.get("incomplete_tests") or 0)
        if inc_t > 0:
            unresolved_reasons.append(f"equal_weight_metrics.{mname}:incomplete_tests={inc_t}")
            if unresolved_count == 0:
                unresolved_count += inc_t
    for fm_key in ("fmt-json", "fmt-schema"):
        frow = format_section.get(fm_key)
        if isinstance(frow, Mapping):
            f_inc = int(frow.get("incomplete") or 0)
            if f_inc > 0 or (frow.get("value") is None and frow.get("applicability_status") != "zero"):
                unresolved_count += max(1, f_inc)
                unresolved_reasons.append(f"format_metrics.{fm_key}:{frow.get('reason') or 'incomplete'}")
    if chain_section["incomplete"] > 0:
        unresolved_count += int(chain_section["incomplete"])
        unresolved_reasons.append(f"chains:incomplete={chain_section['incomplete']}")
    if system_section["incomplete"] > 0:
        unresolved_count += int(system_section["incomplete"])
        unresolved_reasons.append(f"system:incomplete={system_section['incomplete']}")
    if plan_vs_fact.conflicts:
        unresolved_count += len(plan_vs_fact.conflicts)
        unresolved_reasons.append(f"plan_vs_fact_conflicts:{len(plan_vs_fact.conflicts)}")
    if plan_vs_fact.mismatched_keys:
        unresolved_count += len(plan_vs_fact.mismatched_keys)
        unresolved_reasons.append(f"plan_vs_fact_mismatched_keys:{len(plan_vs_fact.mismatched_keys)}")
    outcome_completeness_val = "complete" if unresolved_count == 0 else "incomplete"
    outcome_completeness_detail = {
        "status": outcome_completeness_val,
        "unresolved_count": unresolved_count,
        "reasons": sorted(set(unresolved_reasons)),
    }

    # 3. evidence_completeness: complete iff required journal events/bundles/scope proofs/hardware measurements have 0 gaps
    ev_gap_reasons: list[str] = []
    ev_gap_count = 0
    for sk, proof in sorted(ingested.scope_proofs.items()):
        if not proof.complete:
            ev_gap_count += 1
            ev_gap_reasons.append(f"incomplete_scope:{sk[0]}:{sk[1]}:{proof.reason or 'gap'}")
    if ingested.conflicts:
        ev_gap_count += len(ingested.conflicts)
        for c in ingested.conflicts:
            ev_gap_reasons.append(f"integrity_conflict:{c.kind}:{c.key}")
    if fmt_report.gaps:
        ev_gap_count += len(fmt_report.gaps)
        for g in fmt_report.gaps:
            ev_gap_reasons.append(
                f"format_gap:{g.get('scope_kind')}:{g.get('scope_id')}:{g.get('model_call_id')}:{g.get('reason')}"
            )
    if plan_vs_fact.conflicts:
        ev_gap_count += len(plan_vs_fact.conflicts)
        ev_gap_reasons.append(f"plan_vs_fact_conflicts:{len(plan_vs_fact.conflicts)}")
    if plan_vs_fact.mismatched_keys:
        ev_gap_count += len(plan_vs_fact.mismatched_keys)
        ev_gap_reasons.append(f"plan_vs_fact_mismatched_keys:{len(plan_vs_fact.mismatched_keys)}")
    if plan_vs_fact.invalid_plan_rows or plan_vs_fact.invalid_fact_rows:
        ev_gap_count += len(plan_vs_fact.invalid_plan_rows) + len(plan_vs_fact.invalid_fact_rows)
        ev_gap_reasons.append("plan_vs_fact_invalid_rows")
    cycle_gpu = cost_and_latency.get("cycle", {}).get("gpu", {})
    gpu_inc_reasons = list(cycle_gpu.get("incomplete_reasons") or ())
    if gpu_inc_reasons:
        ev_gap_count += len(gpu_inc_reasons)
        for gr in gpu_inc_reasons:
            ev_gap_reasons.append(f"gpu_cost:{gr}")
    evidence_completeness_val = "complete" if ev_gap_count == 0 else "incomplete"
    evidence_completeness_detail = {
        "status": evidence_completeness_val,
        "gap_count": ev_gap_count,
        "reasons": sorted(set(ev_gap_reasons)),
    }

    integrity_scopes: dict[str, Any] = {}
    for sk, proof in sorted(ingested.scope_proofs.items()):
        scope_key = f"{sk[0]}:{sk[1]}"
        p_dict = proof.to_dict()
        safe_scope_key, escaped = _safe_scope_dict_key(scope_key)
        if escaped:
            p_dict["scope_key"] = scope_key
        integrity_scopes[safe_scope_key] = p_dict

    exclusions = list((manifest.get("selection") or {}).get("exclusions") or [])
    summary: dict[str, Any] = {
        "run_id": run_id,
        "methodology_version": manifest.get("methodology_version", METHODOLOGY_VERSION),
        "dataset_version": manifest.get("dataset_version", EVAL_FORMAT_VERSION),
        "dataset_hash": manifest.get("dataset_hash"),
        "coverage_status": coverage_status_val,
        "outcome_completeness": outcome_completeness_val,
        "outcome_completeness_detail": outcome_completeness_detail,
        "evidence_completeness": evidence_completeness_val,
        "evidence_completeness_detail": evidence_completeness_detail,
        "completeness_axes": {
            "coverage_status": coverage_status_val,
            "outcome_completeness": outcome_completeness_val,
            "evidence_completeness": evidence_completeness_val,
            "outcome_detail": outcome_completeness_detail,
            "evidence_detail": evidence_completeness_detail,
        },
        "primary_metrics": primary_metrics,
        "equal_weight_metrics": equal_weight_metrics,
        "repeat_spread": repeat_spread,
        "format_metrics": format_section,
        "e2e_metrics": e2e_metrics,
        "r1_only_slice": r1_only_slice,
        "extra_observations": extra_observations,
        "plan_vs_fact": plan_vs_fact.to_dict(),
        "judge_local_error_breakdown": judge_local_error_breakdown,
        "diagnostic_metrics": diagnostic_metrics,
        "system": system_section,
        "chains": chain_section,
        "exclusions": exclusions,
        "cost_and_latency": cost_and_latency,
        "signals": all_signals,
        "auto_rollback": False,
        "integrity": {
            "duplicate_events_collapsed": ingested.duplicate_events_collapsed,
            "duplicate_observations_collapsed": ingested.duplicate_observations_collapsed,
            "conflicts": [c.to_dict() for c in ingested.conflicts],
            "scopes": integrity_scopes,
        },
        "decision": decision_dict,
    }
    if manifest.get("split") is not None:
        summary["split"] = manifest.get("split")
    if manifest.get("dataset_split") is not None:
        summary["dataset_split"] = manifest.get("dataset_split")
    if recomputed_coverage is not None:
        summary["coverage"] = recomputed_coverage
    summary["o06_absolute_signals"] = evaluate_o06_absolute_signals(summary)
    assert_no_secrets(summary, path="$.summary")

    if write and run_dir is not None:
        (run_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return summary


# ---------------------------------------------------------------------------
# 5. Cross-Cycle Comparison & Regression Signals (F05-T06, F05-T07)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CycleData:
    """Loaded manifest + ingested observations + summary for one evaluation cycle."""

    run_id: str
    manifest: dict[str, Any]
    ingested: IngestedObservations
    summary: dict[str, Any]


def load_cycle_data(
    source: Path | str | CycleData | tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]],
) -> CycleData:
    """Load one cycle from ``runs/<id>/``, a ``CycleData`` instance, or ``(manifest, observations)``."""
    if isinstance(source, CycleData):
        return source
    if isinstance(source, tuple) and len(source) == 2:
        manifest = dict(source[0])
        records = list(source[1])
        ingested = ingest_observations(records)
        summary = recompute_reproducible_summary(manifest, records, write=False)
        return CycleData(
            run_id=str(manifest.get("run_id") or "cycle"),
            manifest=manifest,
            ingested=ingested,
            summary=summary,
        )
    run_dir = Path(source)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    obs_path = run_dir / "observations.jsonl"
    records: list[dict[str, Any]] = []
    if obs_path.is_file():
        for line in obs_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                records.append(json.loads(line))
    bundle: ObservationsBundle | None = None
    if (run_dir / "observations" / "manifest.json").is_file() and (run_dir / "observations" / "observations.jsonl").is_file():
        bundle = load_observations_bundle(run_dir / "observations")
    ingested = ingest_observations(records, bundle=bundle)
    summary = recompute_reproducible_summary(manifest, records, bundle=bundle, write=False)
    return CycleData(
        run_id=str(manifest.get("run_id") or run_dir.name),
        manifest=manifest,
        ingested=ingested,
        summary=summary,
    )


def _extract_judge_comparability_fields(
    manifest: Mapping[str, Any],
    *,
    rubric: str | None = None,
    obs_rubric_hash: str | None = None,
) -> dict[str, Any]:
    judge = manifest.get("judge") if isinstance(manifest.get("judge"), Mapping) else {}
    raw_flags = judge.get("execution_flags")
    if isinstance(raw_flags, Sequence) and not isinstance(raw_flags, (str, bytes)):
        norm_flags = normalize_execution_flags([str(f) for f in raw_flags])
    else:
        raw_nf = judge.get("normalized_flags")
        norm_flags = (
            tuple(sorted(str(f) for f in raw_nf))
            if isinstance(raw_nf, Sequence) and not isinstance(raw_nf, (str, bytes))
            else ()
        )
    rubric_hashes = judge.get("rubric_hashes") if isinstance(judge.get("rubric_hashes"), Mapping) else {}
    r_hash = obs_rubric_hash or (rubric_hashes.get(rubric) if rubric else None)
    return {
        "provider": judge.get("provider"),
        "codex_cli_version": judge.get("codex_cli_version"),
        "model": judge.get("model"),
        "model_reasoning_effort": judge.get("model_reasoning_effort"),
        "normalized_flags": norm_flags,
        "instruction_sha256": judge.get("instruction_sha256"),
        "rubric_hash": r_hash,
    }


def _judge_config_mismatch_reason(
    cur_manifest: Mapping[str, Any],
    ref_manifest: Mapping[str, Any],
    *,
    rubric: str | None = None,
    cur_rubric_hash: str | None = None,
    ref_rubric_hash: str | None = None,
) -> str | None:
    cur_j = _extract_judge_comparability_fields(cur_manifest, rubric=rubric, obs_rubric_hash=cur_rubric_hash)
    ref_j = _extract_judge_comparability_fields(ref_manifest, rubric=rubric, obs_rubric_hash=ref_rubric_hash)
    checks = (
        ("provider", "judge_provider_mismatch"),
        ("codex_cli_version", "judge_cli_version_mismatch"),
        ("model", "judge_model_mismatch"),
        ("model_reasoning_effort", "judge_reasoning_effort_mismatch"),
        ("normalized_flags", "judge_flags_mismatch"),
        ("instruction_sha256", "judge_instruction_hash_mismatch"),
        ("rubric_hash", "judge_rubric_hash_mismatch"),
    )
    for field_name, code in checks:
        if cur_j.get(field_name) != ref_j.get(field_name):
            return f"{code}:{cur_j.get(field_name)!r}!={ref_j.get(field_name)!r}"
    return None


def _leaf_metadata_index(manifest: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    sel = manifest.get("selection") if isinstance(manifest.get("selection"), Mapping) else {}
    out: dict[str, dict[str, Any]] = {}
    for leaf in sel.get("selected_leaves") or ():
        if isinstance(leaf, Mapping) and leaf.get("test_id"):
            out[str(leaf["test_id"])] = dict(leaf)
    return out


def _seed_for(manifest: Mapping[str, Any], test_id: str, repeat: int, fallback: int | None) -> int | None:
    seeds = manifest.get("seeds")
    if isinstance(seeds, Mapping):
        tmap = seeds.get(test_id)
        if not isinstance(tmap, Mapping):
            leaf_meta = _leaf_metadata_index(manifest).get(test_id, {})
            if isinstance(leaf_meta.get("seeds"), Mapping):
                tmap = leaf_meta["seeds"]
            elif leaf_meta.get("test_hash"):
                tmap = seeds.get(f"hash:{leaf_meta['test_hash']}")
            if not isinstance(tmap, Mapping):
                tmap = seeds.get(f"hash:{hashlib.sha256(test_id.encode('utf-8')).hexdigest()}")
        if isinstance(tmap, Mapping):
            val = tmap.get(str(repeat))
            if val is None:
                val = tmap.get(repeat)
            if _is_non_neg_int(val):
                return int(val)
    return fallback


def _chain_turns_signature(leaf_meta: Mapping[str, Any], checks: Sequence[IngestedMetricCheck]) -> tuple[Any, ...]:
    raw_turns = leaf_meta.get("chain_turns")
    if isinstance(raw_turns, Sequence) and not isinstance(raw_turns, (str, bytes)):
        sig: list[tuple[Any, ...]] = []
        for item in raw_turns:
            if isinstance(item, Mapping):
                sig.append((item.get("test_id"), item.get("variant"), item.get("test_hash")))
            else:
                sig.append((item,))
        return tuple(sig)
    turns = sorted({c.turn for c in checks if c.turn is not None})
    return tuple(turns)


def evaluate_primary_signals(
    *,
    metric: str,
    current_value: float | None,
    delta_pp: float | None,
    is_diagnostic: bool = False,
) -> list[dict[str, Any]]:
    """Evaluate Stackhand §3.1 absolute & >5 pp relative regression signals (``F05-T07``).

    Rules:
    - Diagnostic metrics NEVER produce signals.
    - Incomplete / undefined shares (``current_value is None``) NEVER produce signals.
    - Relative signal fires strictly when ``delta_pp < -5.0`` (i.e. drop strictly > 5 pp,
      applied even to small primary classes!). ``delta_pp == -5.0`` does NOT fire.
    - Absolute signal fires strictly when ``current_value < PRIMARY_THRESHOLDS[metric]['absolute_alert']``.
      ``current_value == absolute_alert`` (e.g. 90% for ``orch-agent-choice``) does NOT fire.
    - Signals NEVER trigger auto-rollback (``auto_rollback=False``).
    """
    if is_diagnostic or metric in DIAGNOSTIC_METRICS:
        return []
    if current_value is None:
        return []

    signals: list[dict[str, Any]] = []
    if delta_pp is not None and delta_pp < -RELATIVE_DROP_THRESHOLD_PP:
        signals.append(
            {
                "kind": "relative_drop_gt_5pp",
                "metric": metric,
                "delta_pp": delta_pp,
                "threshold_pp": -RELATIVE_DROP_THRESHOLD_PP,
                "auto_rollback": False,
            }
        )
    thresh = PRIMARY_THRESHOLDS.get(metric)
    if thresh is not None and current_value < thresh["absolute_alert"]:
        signals.append(
            {
                "kind": "below_section_3_1_threshold",
                "metric": metric,
                "value": current_value,
                "threshold": thresh["absolute_alert"],
                "auto_rollback": False,
            }
        )
    return signals


def _group_metric_units(
    cycle: CycleData,
) -> tuple[dict[str, dict[tuple[str, int], list[IngestedMetricCheck]]], list[dict[str, Any]]]:
    """Group non-fixture, non-e2e-diagnostic scheduled checks by ``metric -> (test_id, repeat)``."""
    sched = infer_schedule_from_manifest(cycle.manifest)
    _, extra_unit_keys = _classify_extra_observations(
        cycle.manifest, cycle.ingested.raw_records, cycle.ingested, sched
    )
    grouped: dict[str, dict[tuple[str, int], list[IngestedMetricCheck]]] = defaultdict(
        lambda: defaultdict(list)
    )
    excluded_fixtures: list[dict[str, Any]] = []

    for chk in cycle.ingested.metric_checks:
        if chk.is_e2e_diagnostic_link:
            continue
        if (chk.test_id, chk.variant, chk.repeat) in extra_unit_keys:
            continue
        if chk.is_fixture:
            excluded_fixtures.append(
                {
                    "cycle_id": cycle.run_id,
                    "metric": chk.metric,
                    "test_id": chk.test_id,
                    "variant": chk.variant,
                    "repeat": chk.repeat,
                    "reason": "scripted_fixture_excluded",
                    "fixture_source": chk.fixture_source,
                }
            )
            continue
        grouped[chk.metric][(chk.test_id, chk.repeat)].append(chk)
    return grouped, excluded_fixtures


def _unit_outcome_and_meta(
    cycle: CycleData,
    leaf_idx: Mapping[str, Mapping[str, Any]],
    tid: str,
    rep: int,
    chks: Sequence[IngestedMetricCheck],
) -> dict[str, Any]:
    lmeta = leaf_idx.get(tid, {})
    test_hash = lmeta.get("test_hash") or next((c.test_hash for c in chks if c.test_hash), None)
    app_vars_meta = lmeta.get("applicable_variants")
    if isinstance(app_vars_meta, Sequence) and not isinstance(app_vars_meta, (str, bytes)):
        variants = tuple(sorted(str(v) for v in app_vars_meta))
    else:
        variants = tuple(sorted({c.variant for c in chks}))
    seed = _seed_for(cycle.manifest, tid, rep, next((c.seed for c in chks if c.seed is not None), None))
    chain_sig = _chain_turns_signature(lmeta, chks)
    rubric_hash = next((c.rubric_hash for c in chks if c.rubric_hash), None)
    by_var: dict[str, list[OutcomeStatus]] = defaultdict(list)
    for c in chks:
        by_var[c.variant].append(c.status)
    var_statuses = [
        aggregate_mandatory_statuses(by_var[v]) if v in by_var else "incomplete"
        for v in variants
    ]
    status = aggregate_mandatory_statuses(var_statuses)
    return {
        "test_id": tid,
        "test_hash": test_hash,
        "repeat": rep,
        "variants": variants,
        "seed": seed,
        "chain_turns": chain_sig,
        "rubric_hash": rubric_hash,
        "status": status,
    }


def _summary_row_for_metric(summary: Mapping[str, Any], metric: str) -> dict[str, Any] | None:
    for sec in ("primary_metrics", "e2e_metrics", "diagnostic_metrics", "format_metrics"):
        block = summary.get(sec)
        if isinstance(block, Mapping) and isinstance(block.get(metric), Mapping):
            return dict(block[metric])
    return None


def compute_manifest_factor_diff(
    current_manifest: Mapping[str, Any],
    reference_manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """Detect prompt, handle-variant, model, and sampling factor changes between two cycles (E-F07 Inv #8)."""
    cur_raw_p = current_manifest.get("role_prompt_hashes") or current_manifest.get("prompt_hashes")
    ref_raw_p = reference_manifest.get("role_prompt_hashes") or reference_manifest.get("prompt_hashes")
    cur_p = _normalize_role_prompt_hashes(cur_raw_p) if isinstance(cur_raw_p, Mapping) else {}
    ref_p = _normalize_role_prompt_hashes(ref_raw_p) if isinstance(ref_raw_p, Mapping) else {}

    changed_prompt_roles = [
        role
        for role in sorted(set(cur_p.keys()) | set(ref_p.keys()))
        if cur_p.get(role) != ref_p.get(role)
    ]
    cur_cand = str(current_manifest.get("prompt_candidate") or "baseline").strip() or "baseline"
    ref_cand = str(reference_manifest.get("prompt_candidate") or "baseline").strip() or "baseline"
    prompt_hashes_changed = bool(changed_prompt_roles)
    prompt_candidate_changed = cur_cand != ref_cand

    cur_hv_raw = current_manifest.get("handle_variant")
    ref_hv_raw = reference_manifest.get("handle_variant")
    cur_hv = str(cur_hv_raw).strip() if cur_hv_raw is not None and str(cur_hv_raw).strip() else None
    ref_hv = str(ref_hv_raw).strip() if ref_hv_raw is not None and str(ref_hv_raw).strip() else None
    handle_variant_changed = cur_hv != ref_hv

    cur_m = current_manifest.get("model") if isinstance(current_manifest.get("model"), Mapping) else {}
    ref_m = reference_manifest.get("model") if isinstance(reference_manifest.get("model"), Mapping) else {}

    def _model_sig(m: Mapping[str, Any]) -> tuple[Any, ...]:
        return (
            m.get("model_tag") or m.get("version") or m.get("name"),
            m.get("runtime_tag_digest"),
            m.get("verified_gguf_sha256") or m.get("expected_gguf_sha256") or m.get("gguf_sha256"),
            m.get("modelfile_sha256"),
            m.get("ollama_version"),
        )

    def _sampling_sig(m: Mapping[str, Any]) -> dict[str, Any]:
        raw = m.get("sampling_params") if isinstance(m.get("sampling_params"), Mapping) else {}
        return {str(k): v for k, v in sorted(raw.items()) if str(k) != "seed"}

    model_changed = _model_sig(cur_m) != _model_sig(ref_m)
    sampling_changed = _sampling_sig(cur_m) != _sampling_sig(ref_m)

    changed_factors: list[str] = []
    if prompt_hashes_changed or prompt_candidate_changed:
        changed_factors.append("prompts")
    if handle_variant_changed:
        changed_factors.append("handle_variant")
    if model_changed:
        changed_factors.append("model")
    if sampling_changed:
        changed_factors.append("sampling")

    cur_sched = infer_schedule_from_manifest(current_manifest)
    ref_sched = infer_schedule_from_manifest(reference_manifest)
    schedule_diff = {
        "current_schedule": cur_sched["repeat_schedule"],
        "reference_schedule": ref_sched["repeat_schedule"],
        "current_repeat_schedule_version": cur_sched["repeat_schedule_version"],
        "reference_repeat_schedule_version": ref_sched["repeat_schedule_version"],
        "current_repeat_schedule_hash": cur_sched["repeat_schedule_hash"],
        "reference_repeat_schedule_hash": ref_sched["repeat_schedule_hash"],
        "current_promoted_to_3x": list(cur_sched["promoted_to_3x"]),
        "reference_promoted_to_3x": list(ref_sched["promoted_to_3x"]),
        "repeat_schedule_changed": (
            cur_sched["repeat_schedule"] != ref_sched["repeat_schedule"]
            or cur_sched["repeat_schedule_hash"] != ref_sched["repeat_schedule_hash"]
        ),
    }

    return {
        "prompt_hashes_changed": prompt_hashes_changed,
        "changed_prompt_roles": changed_prompt_roles,
        "prompt_hash_diffs": {
            r: {"reference": ref_p.get(r), "current": cur_p.get(r)}
            for r in changed_prompt_roles
        },
        "current_prompt_candidate": cur_cand,
        "reference_prompt_candidate": ref_cand,
        "prompt_candidate_changed": prompt_candidate_changed,
        "current_handle_variant": cur_hv,
        "reference_handle_variant": ref_hv,
        "handle_variant_changed": handle_variant_changed,
        "model_changed": model_changed,
        "sampling_changed": sampling_changed,
        "changed_factors": changed_factors,
        "changed_factor_count": len(changed_factors),
        "single_factor_clean": len(changed_factors) <= 1,
        "schedule_diff": schedule_diff,
    }


def compare_cycles(
    current: Path | str | CycleData | tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]],
    reference: Path | str | CycleData | tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]],
    *,
    reference_role: Literal["previous_accepted", "baseline"] = "previous_accepted",
    shared_reeval_judge_config: Mapping[str, Any] | JudgeManifestConfig | None = None,
) -> dict[str, Any]:
    """Compare ``current`` cycle against ``reference`` strictly on the common comparable intersection (``F05-T06``, ``F05-T07``)."""
    cur = load_cycle_data(current)
    ref = load_cycle_data(reference)

    cur_leaves = _leaf_metadata_index(cur.manifest)
    ref_leaves = _leaf_metadata_index(ref.manifest)

    cur_grouped, cur_fixture_excl = _group_metric_units(cur)
    ref_grouped, ref_fixture_excl = _group_metric_units(ref)

    all_metrics = sorted(set(cur_grouped.keys()) | set(ref_grouped.keys()))

    reeval_dict: dict[str, Any] | None = None
    if isinstance(shared_reeval_judge_config, JudgeManifestConfig):
        reeval_dict = shared_reeval_judge_config.to_dict()
    elif isinstance(shared_reeval_judge_config, Mapping):
        reeval_dict = dict(shared_reeval_judge_config)

    metric_comparisons: dict[str, dict[str, Any]] = {}
    equal_weight_comparison: dict[str, dict[str, Any]] = {}
    r1_metric_comparisons: dict[str, dict[str, Any]] = {}
    all_signals: list[dict[str, Any]] = []
    all_excluded: list[dict[str, Any]] = list(cur_fixture_excl) + list(ref_fixture_excl)

    for metric in all_metrics:
        cur_units = cur_grouped.get(metric, {})
        ref_units = ref_grouped.get(metric, {})
        all_unit_keys = sorted(set(cur_units.keys()) | set(ref_units.keys()))

        is_judge_metric = metric.startswith("judge-") or metric == "e2e"
        is_diag = metric in DIAGNOSTIC_METRICS

        excluded_items: list[dict[str, Any]] = []
        comparable_pairs: list[tuple[tuple[str, int], dict[str, Any], dict[str, Any]]] = []

        for uk in all_unit_keys:
            tid, rep = uk
            in_cur = uk in cur_units
            in_ref = uk in ref_units
            if not in_cur:
                excluded_items.append(
                    {"metric": metric, "test_id": tid, "repeat": rep, "reason": "missing_in_current_cycle"}
                )
                continue
            if not in_ref:
                excluded_items.append(
                    {"metric": metric, "test_id": tid, "repeat": rep, "reason": "missing_in_reference_cycle"}
                )
                continue

            cur_u = _unit_outcome_and_meta(cur, cur_leaves, tid, rep, cur_units[uk])
            ref_u = _unit_outcome_and_meta(ref, ref_leaves, tid, rep, ref_units[uk])

            mismatch_reason: str | None = None
            if not cur_u["test_hash"] or not ref_u["test_hash"] or cur_u["test_hash"] != ref_u["test_hash"]:
                mismatch_reason = f"test_hash_mismatch:{cur_u['test_hash']!r}!={ref_u['test_hash']!r}"
            elif cur_u["variants"] != ref_u["variants"]:
                mismatch_reason = f"applicable_variants_mismatch:{list(cur_u['variants'])}!={list(ref_u['variants'])}"
            elif cur_u["chain_turns"] != ref_u["chain_turns"]:
                mismatch_reason = f"chain_turn_order_mismatch:{list(cur_u['chain_turns'])}!={list(ref_u['chain_turns'])}"
            elif cur_u["seed"] is None or ref_u["seed"] is None or cur_u["seed"] != ref_u["seed"]:
                mismatch_reason = f"seed_mismatch:{cur_u['seed']!r}!={ref_u['seed']!r}"
            elif is_judge_metric and reeval_dict is None:
                rubric_for_check = metric if metric.startswith("judge-") else None
                j_mismatch = _judge_config_mismatch_reason(
                    cur.manifest,
                    ref.manifest,
                    rubric=rubric_for_check,
                    cur_rubric_hash=cur_u["rubric_hash"],
                    ref_rubric_hash=ref_u["rubric_hash"],
                )
                if j_mismatch is not None:
                    mismatch_reason = j_mismatch

            if mismatch_reason is not None:
                excluded_items.append(
                    {"metric": metric, "test_id": tid, "repeat": rep, "reason": mismatch_reason}
                )
                continue

            comparable_pairs.append((uk, ref_u, cur_u))

        all_excluded.extend(excluded_items)
        full_row = _summary_row_for_metric(cur.summary, metric)

        if not comparable_pairs:
            metric_comparisons[metric] = {
                "metric": metric,
                "is_diagnostic": is_diag,
                "status": "no_comparable_observations",
                "comparable_count": 0,
                "reference_fraction": None,
                "current_intersection_fraction": None,
                "delta_pp": None,
                "regressed_tests": [],
                "excluded_non_comparable": excluded_items,
                "current_full_portion": full_row,
                "signals": [],
                "auto_rollback": False,
            }
            if not is_diag:
                equal_weight_comparison[metric] = {
                    "metric": metric,
                    "is_diagnostic": False,
                    "unit": "test_equal_weight",
                    "status": "no_comparable_observations",
                    "comparable_tests": 0,
                    "comparable_pairs": 0,
                    "current_value": None,
                    "reference_value": None,
                    "delta_pp": None,
                    "by_test": [],
                }
            r1_metric_comparisons[metric] = {
                "metric": metric,
                "is_diagnostic": is_diag,
                "status": "no_comparable_observations",
                "comparable_count": 0,
                "comparable_tests": 0,
                "reference_fraction": None,
                "current_intersection_fraction": None,
                "delta_pp": None,
                "regressed_tests": [],
                "by_test": [],
            }
            continue

        n = len(comparable_pairs)
        ref_pass = sum(1 for _, ru, _ in comparable_pairs if ru["status"] == "pass")
        ref_inc = sum(1 for _, ru, _ in comparable_pairs if ru["status"] == "incomplete")
        cur_pass = sum(1 for _, _, cu in comparable_pairs if cu["status"] == "pass")
        cur_inc = sum(1 for _, _, cu in comparable_pairs if cu["status"] == "incomplete")

        ref_val = (ref_pass / n) if ref_inc == 0 else None
        cur_val = (cur_pass / n) if cur_inc == 0 else None
        delta_pp = round((cur_val - ref_val) * 100.0, 6) if (ref_val is not None and cur_val is not None) else None

        regressed: list[dict[str, Any]] = []
        for (tid, rep), ru, cu in comparable_pairs:
            if ru["status"] == "pass" and cu["status"] == "fail":
                regressed.append(
                    {
                        "test_id": tid,
                        "repeat": rep,
                        "variants": list(cu["variants"]),
                        "seed": cu["seed"],
                        "reference_status": ru["status"],
                        "current_status": cu["status"],
                    }
                )

        # Evaluate signals ONLY on complete primary shares (relative against previous_accepted,
        # absolute against §3.1 threshold; never on diagnostic metrics!).
        full_val = full_row.get("value") if isinstance(full_row, Mapping) else cur_val
        abs_check_val = cur_val if full_val is None else full_val
        # Only compute relative signal when comparing to previous_accepted (or always report delta_pp,
        # fire relative signal per eval-results.md against previous_accepted).
        signals = evaluate_primary_signals(
            metric=metric,
            current_value=abs_check_val if cur_val is not None else None,
            delta_pp=delta_pp if reference_role == "previous_accepted" else None,
            is_diagnostic=is_diag,
        )
        all_signals.extend(signals)

        metric_comparisons[metric] = {
            "metric": metric,
            "is_diagnostic": is_diag,
            "status": "comparable" if delta_pp is not None else "incomplete_intersection",
            "comparable_count": n,
            "reference_fraction": {
                "numerator": ref_pass,
                "denominator": n,
                "incomplete": ref_inc,
                "value": ref_val,
            },
            "current_intersection_fraction": {
                "numerator": cur_pass,
                "denominator": n,
                "incomplete": cur_inc,
                "value": cur_val,
            },
            "delta_pp": delta_pp,
            "regressed_tests": regressed,
            "excluded_non_comparable": excluded_items,
            "current_full_portion": full_row,
            "signals": signals,
            "auto_rollback": False,
        }

        # Unified equal-weight-by-test comparison over the exact common comparable intersection
        if not is_diag:
            pairs_by_tid: dict[str, list[tuple[int, dict[str, Any], dict[str, Any]]]] = defaultdict(list)
            for (tid, rep), ru, cu in comparable_pairs:
                pairs_by_tid[tid].append((rep, ru, cu))
            ew_by_test: list[dict[str, Any]] = []
            cur_rates: list[float] = []
            ref_rates: list[float] = []
            cur_all_complete = True
            ref_all_complete = True
            for tid in sorted(pairs_by_tid.keys()):
                t_entries = sorted(pairs_by_tid[tid], key=lambda item: item[0])
                k_common = len(t_entries)
                c_pass = sum(1 for _, _, cu in t_entries if cu["status"] == "pass")
                c_inc = sum(1 for _, _, cu in t_entries if cu["status"] == "incomplete")
                r_pass = sum(1 for _, ru, _ in t_entries if ru["status"] == "pass")
                r_inc = sum(1 for _, ru, _ in t_entries if ru["status"] == "incomplete")
                c_rate = (c_pass / k_common) if c_inc == 0 else None
                r_rate = (r_pass / k_common) if r_inc == 0 else None
                if c_rate is None:
                    cur_all_complete = False
                else:
                    cur_rates.append(c_rate)
                if r_rate is None:
                    ref_all_complete = False
                else:
                    ref_rates.append(r_rate)
                ew_by_test.append(
                    {
                        "test_id": tid,
                        "common_repeats": [rep for rep, _, _ in t_entries],
                        "common_repeat_count": k_common,
                        "current_passed_repeats": c_pass,
                        "current_incomplete_repeats": c_inc,
                        "current_test_pass_rate": c_rate,
                        "reference_passed_repeats": r_pass,
                        "reference_incomplete_repeats": r_inc,
                        "reference_test_pass_rate": r_rate,
                        "current_repeat_outcomes": {str(rep): cu["status"] for rep, _, cu in t_entries},
                        "reference_repeat_outcomes": {str(rep): ru["status"] for rep, ru, _ in t_entries},
                    }
                )
            n_ew_tests = len(ew_by_test)
            ew_cur_val = (sum(cur_rates) / n_ew_tests) if (n_ew_tests > 0 and cur_all_complete) else None
            ew_ref_val = (sum(ref_rates) / n_ew_tests) if (n_ew_tests > 0 and ref_all_complete) else None
            ew_delta = (
                round((ew_cur_val - ew_ref_val) * 100.0, 6)
                if (ew_cur_val is not None and ew_ref_val is not None)
                else None
            )
            equal_weight_comparison[metric] = {
                "metric": metric,
                "is_diagnostic": False,
                "unit": "test_equal_weight",
                "status": "comparable" if ew_delta is not None else "incomplete_intersection",
                "comparable_tests": n_ew_tests,
                "comparable_pairs": n,
                "current_value": ew_cur_val,
                "reference_value": ew_ref_val,
                "delta_pp": ew_delta,
                "by_test": ew_by_test,
            }

        # Exact common R1-only comparison slice
        r1_pairs = [(uk, ru, cu) for uk, ru, cu in comparable_pairs if uk[1] == 1]
        if not r1_pairs:
            r1_metric_comparisons[metric] = {
                "metric": metric,
                "is_diagnostic": is_diag,
                "status": "no_comparable_observations",
                "comparable_count": 0,
                "comparable_tests": 0,
                "reference_fraction": None,
                "current_intersection_fraction": None,
                "delta_pp": None,
                "regressed_tests": [],
                "by_test": [],
            }
        else:
            r1_n = len(r1_pairs)
            r1_ref_pass = sum(1 for _, ru, _ in r1_pairs if ru["status"] == "pass")
            r1_ref_inc = sum(1 for _, ru, _ in r1_pairs if ru["status"] == "incomplete")
            r1_cur_pass = sum(1 for _, _, cu in r1_pairs if cu["status"] == "pass")
            r1_cur_inc = sum(1 for _, _, cu in r1_pairs if cu["status"] == "incomplete")
            r1_ref_val = (r1_ref_pass / r1_n) if r1_ref_inc == 0 else None
            r1_cur_val = (r1_cur_pass / r1_n) if r1_cur_inc == 0 else None
            r1_delta = (
                round((r1_cur_val - r1_ref_val) * 100.0, 6)
                if (r1_ref_val is not None and r1_cur_val is not None)
                else None
            )
            r1_regressed = [
                {
                    "test_id": tid,
                    "repeat": 1,
                    "variants": list(cu["variants"]),
                    "seed": cu["seed"],
                    "reference_status": ru["status"],
                    "current_status": cu["status"],
                }
                for (tid, _), ru, cu in r1_pairs
                if ru["status"] == "pass" and cu["status"] == "fail"
            ]
            r1_metric_comparisons[metric] = {
                "metric": metric,
                "is_diagnostic": is_diag,
                "status": "comparable" if r1_delta is not None else "incomplete_intersection",
                "comparable_count": r1_n,
                "comparable_tests": r1_n,
                "reference_fraction": {
                    "numerator": r1_ref_pass,
                    "denominator": r1_n,
                    "incomplete": r1_ref_inc,
                    "value": r1_ref_val,
                },
                "current_intersection_fraction": {
                    "numerator": r1_cur_pass,
                    "denominator": r1_n,
                    "incomplete": r1_cur_inc,
                    "value": r1_cur_val,
                },
                "delta_pp": r1_delta,
                "regressed_tests": r1_regressed,
                "by_test": [
                    {
                        "test_id": tid,
                        "seed": cu["seed"],
                        "current_status": cu["status"],
                        "reference_status": ru["status"],
                    }
                    for (tid, _), ru, cu in sorted(r1_pairs, key=lambda item: item[0][0])
                ],
            }

    # Also compare format metrics (`fmt-json`, `fmt-schema`) on common non-fixture comparable turns.
    cur_fmt = cur.summary.get("format_metrics") if isinstance(cur.summary.get("format_metrics"), Mapping) else {}
    ref_fmt = ref.summary.get("format_metrics") if isinstance(ref.summary.get("format_metrics"), Mapping) else {}
    for fm_name in ("fmt-json", "fmt-schema"):
        c_row = cur_fmt.get(fm_name) if isinstance(cur_fmt.get(fm_name), Mapping) else None
        r_row = ref_fmt.get(fm_name) if isinstance(ref_fmt.get(fm_name), Mapping) else None
        if c_row is None and r_row is None:
            continue
        c_val = c_row.get("value") if isinstance(c_row, Mapping) else None
        r_val = r_row.get("value") if isinstance(r_row, Mapping) else None
        if c_val is None or r_val is None:
            delta_pp = None
            comp_status = "no_comparable_observations" if (c_row is None or r_row is None) else "incomplete_intersection"
        else:
            delta_pp = round((float(c_val) - float(r_val)) * 100.0, 6)
            comp_status = "comparable"
        fm_signals = evaluate_primary_signals(
            metric=fm_name,
            current_value=float(c_val) if c_val is not None else None,
            delta_pp=delta_pp if reference_role == "previous_accepted" else None,
            is_diagnostic=False,
        )
        all_signals.extend(fm_signals)
        metric_comparisons[fm_name] = {
            "metric": fm_name,
            "is_diagnostic": False,
            "status": comp_status,
            "comparable_count": min(
                int(c_row.get("denominator") or 0) if isinstance(c_row, Mapping) else 0,
                int(r_row.get("denominator") or 0) if isinstance(r_row, Mapping) else 0,
            ),
            "reference_fraction": (
                {
                    "numerator": r_row.get("numerator"),
                    "denominator": r_row.get("denominator"),
                    "value": r_val,
                }
                if isinstance(r_row, Mapping)
                else None
            ),
            "current_intersection_fraction": (
                {
                    "numerator": c_row.get("numerator"),
                    "denominator": c_row.get("denominator"),
                    "value": c_val,
                }
                if isinstance(c_row, Mapping)
                else None
            ),
            "delta_pp": delta_pp,
            "regressed_tests": [],
            "excluded_non_comparable": [],
            "current_full_portion": dict(c_row) if isinstance(c_row, Mapping) else None,
            "signals": fm_signals,
            "auto_rollback": False,
        }

    # Also populate R1-only format comparison from each cycle's R1 slice
    cur_r1_slice = cur.summary.get("r1_only_slice") if isinstance(cur.summary.get("r1_only_slice"), Mapping) else {}
    ref_r1_slice = ref.summary.get("r1_only_slice") if isinstance(ref.summary.get("r1_only_slice"), Mapping) else {}
    cur_r1_fmt = cur_r1_slice.get("format_metrics") if isinstance(cur_r1_slice.get("format_metrics"), Mapping) else {}
    ref_r1_fmt = ref_r1_slice.get("format_metrics") if isinstance(ref_r1_slice.get("format_metrics"), Mapping) else {}
    for fm_name in ("fmt-json", "fmt-schema"):
        c_row = cur_r1_fmt.get(fm_name) if isinstance(cur_r1_fmt.get(fm_name), Mapping) else None
        r_row = ref_r1_fmt.get(fm_name) if isinstance(ref_r1_fmt.get(fm_name), Mapping) else None
        if c_row is None and r_row is None:
            continue
        c_val = c_row.get("value") if isinstance(c_row, Mapping) else None
        r_val = r_row.get("value") if isinstance(r_row, Mapping) else None
        if c_val is None or r_val is None:
            fm_delta = None
            fm_status = "no_comparable_observations" if (c_row is None or r_row is None) else "incomplete_intersection"
        else:
            fm_delta = round((float(c_val) - float(r_val)) * 100.0, 6)
            fm_status = "comparable"
        r1_metric_comparisons[fm_name] = {
            "metric": fm_name,
            "is_diagnostic": False,
            "status": fm_status,
            "comparable_count": min(
                int(c_row.get("denominator") or 0) if isinstance(c_row, Mapping) else 0,
                int(r_row.get("denominator") or 0) if isinstance(r_row, Mapping) else 0,
            ),
            "reference_fraction": (
                {
                    "numerator": r_row.get("numerator"),
                    "denominator": r_row.get("denominator"),
                    "value": r_val,
                }
                if isinstance(r_row, Mapping)
                else None
            ),
            "current_intersection_fraction": (
                {
                    "numerator": c_row.get("numerator"),
                    "denominator": c_row.get("denominator"),
                    "value": c_val,
                }
                if isinstance(c_row, Mapping)
                else None
            ),
            "delta_pp": fm_delta,
            "regressed_tests": [],
        }

    any_comparable = any(mc["status"] == "comparable" for mc in metric_comparisons.values())
    any_r1_comparable = any(mc["status"] == "comparable" for mc in r1_metric_comparisons.values())
    max_r1_comparable = max(
        (int(mc.get("comparable_count") or 0) for mc in r1_metric_comparisons.values() if mc.get("status") == "comparable"),
        default=0,
    )
    factor_diff = compute_manifest_factor_diff(cur.manifest, ref.manifest)
    return {
        "available": True,
        "reference_role": reference_role,
        "current_cycle_id": cur.run_id,
        "reference_cycle_id": ref.run_id,
        "status": "comparable" if any_comparable else "no_comparable_observations",
        "factor_diff": factor_diff,
        "schedule_diff": factor_diff["schedule_diff"],
        "reevaluation_conditions": reeval_dict,
        "metrics": metric_comparisons,
        "equal_weight_comparison": equal_weight_comparison,
        "r1_only_comparison": {
            "repeat": 1,
            "status": "comparable" if any_r1_comparable else "no_comparable_observations",
            "comparable_units": max_r1_comparable,
            "metrics": r1_metric_comparisons,
        },
        "excluded_non_comparable": all_excluded,
        "signals": all_signals,
        "auto_rollback": False,
    }


def compare_with_references(
    current: Path | str | CycleData | tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]],
    *,
    previous_accepted: Path | str | CycleData | tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]] | None = None,
    baseline: Path | str | CycleData | tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]] | None = None,
    shared_reeval_judge_config: Mapping[str, Any] | JudgeManifestConfig | None = None,
) -> dict[str, Any]:
    """Compare current cycle against BOTH ``previous_accepted`` and ``baseline`` (explicitly noting missing refs)."""
    cur = load_cycle_data(current)

    prev_block: dict[str, Any]
    if previous_accepted is None:
        prev_block = {
            "available": False,
            "reference_role": "previous_accepted",
            "current_cycle_id": cur.run_id,
            "reference_cycle_id": None,
            "reason": "no_previous_accepted_cycle",
            "signals": [],
            "auto_rollback": False,
        }
    else:
        prev_block = compare_cycles(
            cur,
            previous_accepted,
            reference_role="previous_accepted",
            shared_reeval_judge_config=shared_reeval_judge_config,
        )

    base_block: dict[str, Any]
    if baseline is None:
        base_block = {
            "available": False,
            "reference_role": "baseline",
            "current_cycle_id": cur.run_id,
            "reference_cycle_id": None,
            "reason": "no_baseline_cycle",
            "signals": [],
            "auto_rollback": False,
        }
    else:
        base_block = compare_cycles(
            cur,
            baseline,
            reference_role="baseline",
            shared_reeval_judge_config=shared_reeval_judge_config,
        )

    return {
        "current_cycle_id": cur.run_id,
        "previous_accepted": prev_block,
        "baseline": base_block,
        "auto_rollback": False,
    }


__all__ = [
    "CANONICAL_ROLE_PROMPT_KEYS",
    "CHAIN_JUDGE_TURN_FALLBACK",
    "CHAIN_MANDATORY_JUDGE_TURNS",
    "DEFAULT_GPU_HOURLY_RATE_USD",
    "METHODOLOGY_VERSION",
    "MINIMAL_PATH_P95_BUDGET_S",
    "PERCENTILE_METHOD",
    "RELATIVE_DROP_THRESHOLD_PP",
    "ApplicabilityStatus",
    "CycleData",
    "DecisionStatus",
    "HumanReleaseDecision",
    "IngestedMetricCheck",
    "IngestedObservations",
    "LatencySeriesSummary",
    "ManifestValidationReport",
    "ObservationConflict",
    "PlanVsFactAuditResult",
    "ScopeCompletenessProof",
    "SignalKind",
    "audit_plan_vs_fact_sqlite",
    "build_reproducible_manifest",
    "build_summary_row",
    "compare_cycles",
    "compare_with_references",
    "compute_fixed_sample_repeat_spread",
    "compute_manifest_factor_diff",
    "compute_usage_cost_latency",
    "evaluate_o06_absolute_signals",
    "evaluate_primary_signals",
    "export_and_verify_observations_bundle",
    "filter_events_by_observed_window",
    "ingest_observations",
    "load_cycle_data",
    "load_model_identity_from_stand_report",
    "load_stand_image_identities",
    "manifest_to_u_p3_identity",
    "normalize_model_manifest_block",
    "proof_from_u_p3_scope",
    "recompute_reproducible_summary",
    "reconcile_chain_report_with_judge",
    "validate_reproducible_manifest",
    "verify_scope_completeness",
]

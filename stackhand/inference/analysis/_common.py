"""Shared constants, pure helpers, and cycle/provenance loaders for ``stackhand.inference.analysis``."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypeGuard

from stackhand.inference.types import DEFAULT_ATTEMPT_TIMEOUT_S as ATTEMPT_TIMEOUT_S  # noqa: F401

# ---------------------------------------------------------------------------
# Constants (RD-003, §3.1, §3.2, §7.2, §7.3, I-6 Invariants 1-6)
# ---------------------------------------------------------------------------

DEFAULT_GPU_HOURLY_RATE_USD: float = 0.50
DEFAULT_GPU_RATE_CURRENCY: str = "USD"
DEFAULT_GPU_RATE_SOURCE: str = "RD-003 (L40 48 GiB)"

MINIMAL_PATH_P95_BUDGET_S: float = 120.0
MINIMAL_PATH_LOGICAL_CALLS: int = 4
TYPICAL_PATH_MIN_CALLS: int = 5
TYPICAL_PATH_MAX_CALLS: int = 7

PERCENTILE_METHOD: str = "linear_interpolation"
PERCENTILE_METHOD_DESCRIPTION: str = (
    "R-7 linear interpolation (aligned with stackhand.app.metrics.compute_percentile)"
)

REGRESSION_DROP_PP_THRESHOLD: float = 5.0
ADR008_INTERFACE_AUTHOR: str = "группа I"
ADR008_COAUTHOR_SLOT: str = "группа E"
I12_README_MARKER: str = "<!-- I12_ADR008_SECTION -->"
I12_E19_A10_README_MARKER: str = "<!-- I12_E19_A10_ADR008_SECTION -->"
DEFAULT_ADR008_JSON_FILENAME: str = "adr008_baseline_analysis.json"
DEFAULT_ADR008_MD_FILENAME: str = "adr008_baseline_analysis.md"
E19_A10_ADR008_JSON_FILENAME: str = "adr008_e19_a10_analysis.json"
E19_A10_ADR008_MD_FILENAME: str = "adr008_e19_a10_analysis.md"

# E-F12 / RD-007 3/2/1 & legacy 5x repeat schedule contract constants.
DEFAULT_LEGACY_REPEAT_SCHEDULE: str = "5x"
DEFAULT_LEGACY_PLANNED_REPEATS: int = 5
DEFAULT_LEGACY_PLANNED_UNITS_TOTAL: int = 1075
SUPPORTED_REPEAT_SCHEDULES: frozenset[str] = frozenset({"5x", "3-2-1"})
STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS: tuple[str, ...] = (
    "repeat_schedule",
    "repeat_schedule_version",
    "repeat_schedule_hash",
    "promoted_to_3x",
    "repeats_by_test_id",
    "planned_runs_by_repeat",
    "planned_units_total",
)
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_CANONICAL_POS_INT_STR_RE = re.compile(r"^[1-9][0-9]*$")
_GPU_CATEGORIES: frozenset[str] = frozenset({"planned", "extra", "judge"})
_FORMAT_METRIC_NAMES: frozenset[str] = frozenset({"fmt-json", "fmt-schema", "tool-call-validity"})
_EF12_COVERAGE_KEYS: tuple[str, ...] = (
    "schedule_mode",
    "repeat_schedule",
    "repeat_schedule_hash",
    "scheduled_completed_units",
    "extra_unscheduled_units",
)

# Exact §3.1 target & absolute alert thresholds (docs/canon/contracts/eval-results.md:142-150).
PRIMARY_METRIC_THRESHOLDS: dict[str, dict[str, float]] = {
    "orch-agent-choice": {"target": 0.95, "absolute_alert": 0.90},
    "local-handle-choice": {"target": 0.90, "absolute_alert": 0.85},
    "fmt-json": {"target": 0.99, "absolute_alert": 0.97},
    "fmt-schema": {"target": 0.99, "absolute_alert": 0.97},
    "tool-call-validity": {"target": 0.99, "absolute_alert": 0.97},
    "insp-fields:tags": {"target": 0.90, "absolute_alert": 0.80},
    "orch-not-in-scope": {"target": 0.90, "absolute_alert": 0.80},
    "orch-clarify-A": {"target": 0.90, "absolute_alert": 0.80},
    "orch-clarify-B": {"target": 0.90, "absolute_alert": 0.80},
    "orch-clarify-C": {"target": 0.90, "absolute_alert": 0.80},
    "local-no-template": {"target": 0.90, "absolute_alert": 0.80},
    "local-wrong-addressee": {"target": 0.90, "absolute_alert": 0.80},
    "cur-conflict": {"target": 0.90, "absolute_alert": 0.80},
    "insp-clarify": {"target": 0.90, "absolute_alert": 0.80},
    "judge-local-answer": {"target": 0.95, "absolute_alert": 0.90},
    "e2e": {"target": 0.90, "absolute_alert": 0.80},
}

DIAGNOSTIC_METRIC_NAMES: frozenset[str] = frozenset(
    {
        "insp-checklist",
        "cur-deny",
        "cur-fields",
        "judge-readability",
        "judge-orch-refusal",
        "judge-cur-summary",
        "judge-cur-deny",
    }
)

_QUOTA_REJECTION_REASONS: frozenset[str] = frozenset(
    {"quota_exceeded", "question_limit", "last_card", "model_limit"}
)
_FORMAT_JSON_FAILURE_REASONS: frozenset[str] = frozenset(
    {
        "no_tool_call",
        "text_instead_of_tool",
        "multiple_tool_calls",
        "extra_text",
        "malformed_call",
        "malformed_arguments",
    }
)
_FORMAT_SCHEMA_FAILURE_REASONS: frozenset[str] = frozenset(
    {
        "unknown_name",
        "unknown_tool",
        "invalid_arguments",
        "wrong_type",
        "missing_required",
        "invalid_enum",
        "extra_field",
        "schema_error",
    }
)

_GPU_FIELD_UNITS: tuple[tuple[str, float, str], ...] = (
    ("active_gpu_time_ns", 1e-9, "measured:active_gpu_time_ns"),
    ("gpu_time_ns", 1e-9, "measured:gpu_time_ns"),
    ("gpu_ns", 1e-9, "measured:gpu_ns"),
    ("gpu_ms", 1e-3, "measured:gpu_ms"),
    ("gpu_time_s", 1.0, "measured:gpu_time_s"),
    ("gpu_seconds", 1.0, "measured:gpu_seconds"),
)
_GPU_INT_NS_FIELDS: frozenset[str] = frozenset({"active_gpu_time_ns", "gpu_time_ns", "gpu_ns"})

_BUILD_PARAM_KEYS: tuple[str, ...] = (
    "num_ctx",
    "num_predict",
    "temperature",
    "top_p",
    "top_k",
    "think",
    "truncate",
)

DecisionStatus = Literal[
    "recommended",
    "recommended_with_tradeoff",
    "recommended_single_compatible",
    "deferred",
]


# ---------------------------------------------------------------------------
# Internal Numeric, Timestamp & Flag Helpers
# ---------------------------------------------------------------------------


def _is_non_neg_number(value: Any) -> TypeGuard[int | float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value)) and float(value) >= 0.0


def _is_non_neg_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_strict_non_neg_int(value: Any) -> TypeGuard[int]:
    return type(value) is int and value >= 0


def _is_strict_pos_int(value: Any) -> TypeGuard[int]:
    return type(value) is int and value >= 1


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _parse_utc_datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"Timestamp must be timezone-aware, got naive datetime {value!r}")
        return value.astimezone(UTC)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Timestamp must be a non-empty ISO-8601 string, got {value!r}")
    raw = value.strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"Timestamp must include explicit timezone offset or 'Z': {value!r}")
    return dt.astimezone(UTC)


def _normalize_utc_str(value: datetime | str) -> str:
    return _parse_utc_datetime(value).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _optional_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def normalize_judge_flags(flags: Sequence[str]) -> tuple[str, ...]:
    """Order-insensitive CLI flag normalization aligned with ``stackhand.eval.judge``."""
    paired_options = {
        "-s": "--sandbox",
        "--sandbox": "--sandbox",
        "-m": "--model",
        "--model": "--model",
        "-c": "--config",
        "--config": "--config",
        "-p": "--profile",
        "--profile": "--profile",
    }
    tokens: list[str] = []
    raw = [str(f) for f in flags]
    i = 0
    while i < len(raw):
        tok = raw[i]
        if tok in paired_options and i + 1 < len(raw):
            tokens.append(f"{paired_options[tok]}={raw[i + 1]}")
            i += 2
            continue
        if "=" in tok:
            k, v = tok.split("=", 1)
            k = paired_options.get(k, k)
            tokens.append(f"{k}={v}")
            i += 1
            continue
        tokens.append(tok)
        i += 1
    return tuple(sorted(tokens))


@dataclass(frozen=True)
class StandProvenanceSummary:
    """Structured I-5 stand verification provenance loaded from ``models/inference/stand_reports/``."""

    candidate_id: str
    display_name: str
    model_tag: str
    run_id: str | None
    compatible: bool
    incompatibility_reasons: tuple[str, ...]
    ollama_version: str | None
    runtime_tag_digest: str | None
    build_hash: str | None
    gguf_sha256: str | None
    gguf_sha256_verified: bool
    modelfile_path: str | None
    modelfile_sha256: str | None
    renderer_name: str | None
    parser_name: str | None
    serving_context_length: int | None
    thinking_values: tuple[Any, ...]
    named_think_low_supported: bool
    orchestrator_thinking_retention_passed: bool
    vram_used_gib: float | None
    vram_total_gib: float | None
    full_vram_fit: bool | None
    gpu_name: str | None
    short_elapsed_s: float | None
    boundary_57344_elapsed_s: float | None
    calibration_closed: bool
    calibration_diagnostic_only: bool
    i10_executed: bool
    i10_passed: bool | None
    source_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_stand_provenance(
    source: Path | str | Mapping[str, Any],
    *,
    candidate_id: str | None = None,
) -> StandProvenanceSummary:
    """Load persisted I-5 stand verification provenance from JSON path or parsed mapping."""
    source_path: str | None = None
    if isinstance(source, (Path, str)):
        p = Path(source)
        source_path = str(p)
        raw_doc: Mapping[str, Any] = json.loads(p.read_text(encoding="utf-8"))
    elif isinstance(source, Mapping):
        raw_doc = source
    else:
        raise TypeError(f"Unsupported stand provenance source: {type(source).__name__}")

    # Support combined stand_verification_report.json with top-level "candidates" dict
    if "candidates" in raw_doc and isinstance(raw_doc["candidates"], Mapping):
        cands = raw_doc["candidates"]
        if candidate_id is None:
            raise ValueError("candidate_id is required when loading a multi-candidate stand report.")
        if candidate_id not in cands:
            raise KeyError(f"Candidate {candidate_id!r} not found in stand report.")
        doc: Mapping[str, Any] = cands[candidate_id]
    else:
        doc = raw_doc

    ident = _as_mapping(doc.get("identity"))
    named_low = _as_mapping(doc.get("named_think_low"))
    orch_ret = _as_mapping(doc.get("orchestrator_thinking_retention"))
    i10 = _as_mapping(doc.get("i10"))

    # Calibration may live under top-level "calibration" (compatible) or "diagnostic_probes" (diagnostic-only)
    raw_cal = doc.get("calibration")
    cal: Mapping[str, Any] | None = raw_cal if isinstance(raw_cal, Mapping) else None
    cal_diag_only = False
    if cal is None:
        dp = _as_mapping(doc.get("diagnostic_probes"))
        cand_cal = dp.get("calibration_and_vram_think_true") or dp.get("calibration")
        if isinstance(cand_cal, Mapping):
            cal = cand_cal
            cal_diag_only = True

    cal_cases = _as_mapping(cal.get("cases")) if cal is not None else {}
    short_case = _as_mapping(cal_cases.get("short"))
    b57_case = _as_mapping(cal_cases.get("boundary_ok_57344"))

    def _case_elapsed_s(case: Mapping[str, Any]) -> float | None:
        gm = case.get("generation_measurement")
        if isinstance(gm, Mapping) and _is_non_neg_number(gm.get("client_elapsed_ns")):
            return float(gm["client_elapsed_ns"]) / 1e9
        return None

    # Extract VRAM from ollama_ps (prefers boundary_ok_57344 or short)
    ps_block: Mapping[str, Any] = {}
    for case in (b57_case, short_case):
        if isinstance(case.get("ollama_ps"), Mapping) and case["ollama_ps"].get("size_vram_bytes"):
            ps_block = case["ollama_ps"]
            break
    gpu_probe: Mapping[str, Any] = {}
    for case in (b57_case, short_case):
        if isinstance(case.get("gpu_probe"), Mapping) and case["gpu_probe"].get("gpu_name"):
            gpu_probe = case["gpu_probe"]
            break
    if not gpu_probe and isinstance(ident.get("host_probe"), Mapping):
        gpu_probe = ident["host_probe"]

    vram_used_gib: float | None = None
    if _is_non_neg_number(ps_block.get("size_vram_bytes")):
        vram_used_gib = round(float(ps_block["size_vram_bytes"]) / (1024**3), 2)
    vram_total_gib: float | None = None
    if _is_non_neg_number(gpu_probe.get("gpu_memory_total_mib")):
        vram_total_gib = round(float(gpu_probe["gpu_memory_total_mib"]) / 1024.0, 2)
    elif _is_non_neg_number(ps_block.get("size_bytes")):
        vram_total_gib = round(float(ps_block["size_bytes"]) / (1024**3), 2)

    thinking_show = _as_mapping(ident.get("thinking_show"))
    thinking_vals = tuple(thinking_show.get("values") or named_low.get("show_thinking_values") or ())

    return StandProvenanceSummary(
        candidate_id=str(doc.get("candidate_id") or ident.get("candidate_id") or "unknown"),
        display_name=str(ident.get("display_name") or doc.get("candidate_id") or "unknown"),
        model_tag=str(doc.get("model_tag") or ident.get("model_tag") or "unknown"),
        run_id=_optional_str(doc.get("run_id")),
        compatible=bool(doc.get("compatible", False)),
        incompatibility_reasons=tuple(str(r) for r in (doc.get("incompatibility_reasons") or ())),
        ollama_version=_optional_str(ident.get("ollama_version")),
        runtime_tag_digest=_optional_str(ident.get("runtime_tag_digest")),
        build_hash=_optional_str(ident.get("build_hash") or ident.get("model_hash")),
        gguf_sha256=_optional_str(ident.get("observed_ssh_gguf_sha256") or ident.get("expected_gguf_sha256")),
        gguf_sha256_verified=bool(ident.get("gguf_identity_ok", False)),
        modelfile_path=_optional_str(ident.get("modelfile_path")),
        modelfile_sha256=_optional_str(ident.get("modelfile_sha256")),
        renderer_name=_optional_str(ident.get("actual_renderer") or ident.get("expected_renderer")),
        parser_name=_optional_str(ident.get("actual_parser")),
        serving_context_length=(
            int(ident["serving_context_length"])
            if _is_non_neg_int(ident.get("serving_context_length"))
            else None
        ),
        thinking_values=thinking_vals,
        named_think_low_supported=bool(named_low.get("supported", False)),
        orchestrator_thinking_retention_passed=bool(orch_ret.get("all_cases_passed", False)),
        vram_used_gib=vram_used_gib,
        vram_total_gib=vram_total_gib,
        full_vram_fit=bool(ps_block["full_vram_fit"]) if "full_vram_fit" in ps_block else None,
        gpu_name=_optional_str(gpu_probe.get("gpu_name")),
        short_elapsed_s=_case_elapsed_s(short_case),
        boundary_57344_elapsed_s=_case_elapsed_s(b57_case),
        calibration_closed=bool(cal.get("calibration_closed", False)) if isinstance(cal, Mapping) else False,
        calibration_diagnostic_only=bool(
            cal_diag_only or (isinstance(cal, Mapping) and cal.get("diagnostic_only", False))
        ),
        i10_executed=bool(i10.get("executed", False)),
        i10_passed=bool(i10["passed"]) if "passed" in i10 and i10["passed"] is not None else None,
        source_path=source_path,
    )


@dataclass(frozen=True)
class EvalCycleData:
    """In-memory representation of one ``runs/<id>/`` evaluation cycle."""

    run_id: str
    manifest: dict[str, Any]
    observations: tuple[dict[str, Any], ...]
    summary: dict[str, Any]
    run_dir: str | None = None
    stand_provenance: StandProvenanceSummary | None = None
    is_diagnostic_only: bool = False
    diagnostic_reason: str | None = None


def load_eval_cycle(
    run_dir: Path | str,
    *,
    stand_report: Path | str | Mapping[str, Any] | StandProvenanceSummary | None = None,
    is_diagnostic_only: bool | None = None,
    diagnostic_reason: str | None = None,
) -> EvalCycleData:
    """Load ``manifest.json``, ``observations.jsonl``, and ``summary.json`` from ``runs/<id>/``."""
    root = Path(run_dir)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    obs_path = root / "observations.jsonl"
    observations: list[dict[str, Any]] = []
    if obs_path.is_file():
        for line in obs_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                observations.append(json.loads(line))
    summary_path = root / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    run_id = str(manifest.get("run_id") or root.name)

    prov: StandProvenanceSummary | None = None
    if isinstance(stand_report, StandProvenanceSummary):
        prov = stand_report
    elif stand_report is not None:
        model_meta = manifest.get("model") if isinstance(manifest.get("model"), Mapping) else {}
        cand_id = _optional_str(model_meta.get("candidate_id"))
        prov = load_stand_provenance(stand_report, candidate_id=cand_id)

    inferred_diag = bool(is_diagnostic_only) if is_diagnostic_only is not None else (
        (prov is not None and not prov.compatible)
        or bool(manifest.get("diagnostic_only", False))
    )
    eff_diag_reason = diagnostic_reason
    if inferred_diag and eff_diag_reason is None:
        if prov is not None and prov.incompatibility_reasons:
            eff_diag_reason = "; ".join(prov.incompatibility_reasons)
        else:
            eff_diag_reason = _optional_str(manifest.get("diagnostic_reason")) or "non_canonical_diagnostic_series"

    return EvalCycleData(
        run_id=run_id,
        manifest=dict(manifest),
        observations=tuple(observations),
        summary=dict(summary),
        run_dir=str(root),
        stand_provenance=prov,
        is_diagnostic_only=inferred_diag,
        diagnostic_reason=eff_diag_reason,
    )

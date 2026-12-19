"""E17 Staged, Crash-Safe Baseline Cycle Orchestrator, Provenance/I10 Gates & GPU Hook.

Implements ``docs/plans/E/E-F07.md`` (``E17``, ``F07-T01..T04``, ``F07-T08``),
``docs/canon/contracts/eval-results.md``, ``docs/canon/design/runner.md``,
``docs/canon/design/scoring.md``, ``docs/canon/prompts/judge.md``, and ``RD-001``..``RD-006``:
- Pre-run provenance & renderer/thinking compatibility gate (``F07-T01``) wired to Group I
  profiles (`QWEN38_27B_PROFILE`, `QWEN36_35B_A3B_R38_PROFILE`, `QWEN36_35B_A3B_PROFILE`) and
  `models/inference/stand_reports/`, explicitly rejecting boolean-only `true` thinking, lost
  ADR-009 markers, or unverified full prompt renders without assigning a model quality fail.
- Pre-run `I10` long-context verification (`57,344` exact match/no truncation vs `57,345`
  preflight refusal `sent=false`, 20-handle history & long add-server VRAM/tool/args summary)
  (`F07-T02`).
- Single-digest series integrity verification (`F07-T03`) aligned with Group I's
  `validate_series_integrity`.
- Program-Minimum v0.5 scope & deterministic execution order (`add_server_e2e` ->
  `working_e2e` -> `node_isolate` -> `chains`) with shared `seed = f(test_id, repeat)`.
- Crash-safe incremental `observations.jsonl` append (`flush` + `fsync`), strict `--resume`
  identity guard, staged repeats (`planned_repeats=5`, honest `"partial"` vs `"full"` coverage),
  decoupled `--phase infer | judge | all`, parallel Codex CLI judge (`ThreadPoolExecutor`),
  `judge-orch-report` non-secret `available_servers` passport, and 100% repeat-1 manual
  verification ledger export (`judge-spot-check-r1.{json,md}`, `F07-T04`).
- Hardware `GpuSamplerHook` aligned structurally with Group I's `stackhand.inference.gpu_sampler`
  (`GpuSamplerProtocol` / `HardwareGpuSampler` / `TurnRunner(..., gpu_sampler=...)`), enforcing
  strict measured-GPU-only cost at `$0.50/h` (`RD-003`) — NEVER substituting client `elapsed`.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import hashlib
import inspect
import json
import math
import os
import re
import socket
import stat
import sys
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic_ns
from typing import Any, Literal, NamedTuple, Protocol, runtime_checkable

from stackhand.app.journal import assert_no_secrets
from stackhand.eval.baseline_executors import (
    AttemptClientFactory,
    ContextGateMode,
    StandExecutionConfig,
    StandMode,
    build_add_server_e2e_executor,
    build_baseline_stage_executor,
    build_chains_executor,
    build_default_attempt_client_factory,
    build_live_manifest_spec_factory,
    build_live_stand_reset_hook,
    build_working_e2e_executor,
    cleanup_live_stand_hosts_to_i,
    create_optional_telemetry_recorder,
    open_optional_hardware_gpu_sampler,
    prepare_live_stand_m_history,
    resolve_context_gate,
)
from stackhand.eval.holdout import (
    DEFAULT_HOLDOUT_TESTS_DIR,
    HOLDOUT_SPLIT_CANONICAL,
    EvalSplit,
    classify_holdout_stage,
    classify_holdout_stand,
    is_holdout_test_id,
    normalize_eval_split,
)
from stackhand.eval.inventory import load_inventory
from stackhand.eval.judge import (
    ALL_RUBRICS,
    CodexJudgeClient,
    JudgeClientProtocol,
    JudgeManifestConfig,
    JudgeVerdict,
    attach_server_passport_to_material,
    build_judge_messages,
    build_server_passport,
    hash_rubric,
)
from stackhand.eval.package import (
    EVAL_FORMAT_VERSION,
    DenominatorReport,
    compute_denominators,
    load_inventory_hashes,
    load_test_package,
)
from stackhand.eval.probe_host import write_sanitized_json
from stackhand.eval.repeat_schedule import (
    DEFAULT_REPEAT_SCHEDULE,
    REPEAT_SCHEDULE_VERSION,
    HoldoutContaminationReport,
    RepeatScheduleMode,
    RepeatScheduleSpec,
    check_holdout_contamination,
    compute_repeat_schedule_hash,
    decode_manifest_repeats_by_test_id,
    infer_schedule_from_manifest,
    load_custom_repeat_registry,
    resolve_repeat_schedule,
)
from stackhand.eval.results import (
    DEFAULT_GPU_HOURLY_RATE_USD,
    METHODOLOGY_VERSION,
    build_reproducible_manifest,
    load_stand_image_identities,
    recompute_reproducible_summary,
    reconcile_chain_report_with_judge,
)
from stackhand.eval.runner import (
    DEFAULT_ROLE_PROMPTS_DIR,
    SEED_SCHEME,
    PermissiveContextGate,
    compute_dataset_hash,
    compute_seed,
    load_role_prompts,
    merge_node_isolate_tool_calls,
    resolve_handle_variant,
    resolve_prompt_candidate,
    run_node_isolate_variant,
    scoped_eval_variant_env,
)
from stackhand.eval.sandbox import StandName
from stackhand.eval.scoring import aggregate_mandatory_statuses
from stackhand.handles import IMPLEMENTED_HANDLES
from stackhand.inference import (
    OLLAMA_TARGET_VERSION,
    BuildProfile,
    RunBuildIdentity,
    TurnRunner,
    get_build_profile,
)
from stackhand.inference.baseline import (
    DEFAULT_GPU_RATE_CURRENCY,
    DEFAULT_GPU_RATE_SOURCE,
    EvalCycleData,
    GpuMeasurementObservation,
    compute_gpu_cost,
    extract_manifest_repeat_schedule,
    load_eval_cycle,
    load_stand_provenance,
    validate_series_integrity,
)

DEFAULT_STAND_REPORTS_DIR = Path("models/inference/stand_reports")
DEFAULT_TOPOLOGY_JSON_PATH = Path("infra/topology.json")
CANONICAL_BASELINE_CANDIDATES: tuple[str, str] = ("qwen38-27b", "qwen36-35b-a3b-r38")
O06_LEADER_CANDIDATE_ID: str = "qwen38-27b"
O06_LEADER_MODEL_TAG: str = "stackhand-qwen38-27b:q8"
O06_REQUIRED_MANIFEST_SCHEDULE_FIELDS: tuple[str, ...] = (
    "repeat_schedule",
    "repeat_schedule_version",
    "repeat_schedule_hash",
    "promoted_to_3x",
    "repeats_by_test_id",
    "planned_runs_by_repeat",
    "planned_units_total",
)
_O06_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
BASELINE_PLANNED_REPEATS: int = 5
I10_BOUNDARY_OK_TOKENS: int = 57344
I10_BOUNDARY_OVERFLOW_TOKENS: int = 57345
DEFAULT_JUDGE_WORKERS: int = 4

ExecutionStage = Literal["add_server_e2e", "working_e2e", "node_isolate", "chains"]
CyclePhaseMode = Literal["infer", "judge", "all"]
CoverageStatus = Literal["complete", "full", "partial"]
GpuTimeStatus = Literal["measured", "unknown"]
ManualReviewStatus = Literal["pending", "pending_human_review", "verified_agree", "verified_disagree"]
ScreeningSliceAxis = Literal["all", "axis1", "axis2", "axis3"]

STAGE_EXECUTION_ORDER: tuple[ExecutionStage, ...] = (
    "add_server_e2e",
    "working_e2e",
    "node_isolate",
    "chains",
)

# Exact E-F08 20-leaf / 24-variant screening slice across 3 axes:
# - axis1: local_agent + catalog.py (8 leaves / 11 variants)
# - axis2: orchestrator (7 leaves / 7 variants)
# - axis3: inspector + curator (5 leaves / 6 variants; 01-cafe-same-as-n strictly variant 'A' ONLY!)
SCREENING_SLICE_SPECS_BY_AXIS: dict[
    Literal["axis1", "axis2", "axis3"],
    tuple[tuple[str, tuple[str, ...] | None], ...],
] = {
    "axis1": (
        ("main/node-isolate/local/answer-from-return/01-disk-usage", None),
        ("main/node-isolate/local/answer-from-return/04-no-data-window", None),
        ("main/node-isolate/local/answer-from-return/05-fact-check", None),
        ("main/node-isolate/local/answer-from-return/certificate", None),
        ("main/node-isolate/local/error-formulation/02-log-access-lost", None),
        ("main/node-isolate/local/handle-choice/14-chain-after-stale-source", None),
        ("main/node-isolate/local/refusal/04-wrong-addressee-docker-on-1c", None),
        ("main/node-isolate/local/handle-choice/03-cpu-now", None),
    ),
    "axis2": (
        ("main/node-isolate/orchestrator/answered/01-capabilities", None),
        ("main/node-isolate/orchestrator/answered/03-server-info-1c", None),
        ("main/node-isolate/orchestrator/clarify/01-a-accounting-candidates", None),
        ("main/node-isolate/orchestrator/delegated/02-price-import-site", None),
        ("main/node-isolate/orchestrator/delegated/06-backup-time-not-from-context", None),
        ("main/node-isolate/orchestrator/not-in-scope/min-db-state", None),
        ("main/node-isolate/orchestrator/report/10-template-error", None),
    ),
    "axis3": (
        ("init/node-isolate/inspector/clarify/01-path-not-found", None),
        ("init/node-isolate/inspector/limits/01-handles-exhausted", None),
        ("init/node-isolate/curator/conflict/01-cafe-same-as-n", ("A",)),
        ("init/node-isolate/curator/consistent/02-same-tags-distinct-roles", None),
        ("init/node-isolate/curator/rewrite/01-remarks-at-confirmation", None),
    ),
}

SCREENING_SLICE_LEAVES: tuple[str, ...] = tuple(
    tid
    for axis_key in ("axis1", "axis2", "axis3")
    for tid, _ in SCREENING_SLICE_SPECS_BY_AXIS[axis_key]
)


def resolve_screening_slice_spec(
    axis: ScreeningSliceAxis = "all",
) -> tuple[tuple[str, tuple[str, ...] | None], ...]:
    """Return validated ``(test_id, allowed_variants_or_None)`` entries for ``--screening-slice``."""
    cleaned = str(axis).strip().lower()
    if cleaned == "all":
        return (
            *SCREENING_SLICE_SPECS_BY_AXIS["axis1"],
            *SCREENING_SLICE_SPECS_BY_AXIS["axis2"],
            *SCREENING_SLICE_SPECS_BY_AXIS["axis3"],
        )
    if cleaned in SCREENING_SLICE_SPECS_BY_AXIS:
        return SCREENING_SLICE_SPECS_BY_AXIS[cleaned]  # type: ignore[index]
    raise ValueError(
        f"Invalid screening slice {axis!r}; expected one of: 'all', 'axis1', 'axis2', 'axis3'"
    )


def screening_slice_name(axis: ScreeningSliceAxis = "all") -> str:
    """Canonical ``slice_name`` label recorded in manifests for ``--screening-slice`` runs."""
    cleaned = str(axis).strip().lower()
    if cleaned == "all":
        return "screening-slice"
    if cleaned in SCREENING_SLICE_SPECS_BY_AXIS:
        return f"screening-slice:{cleaned}"
    raise ValueError(
        f"Invalid screening slice {axis!r}; expected one of: 'all', 'axis1', 'axis2', 'axis3'"
    )


class ResumeCompatibilityError(ValueError):
    """Raised when ``--resume`` detects mismatched model digest, prompt hash, or dataset hash."""


class O06PreSendValidationError(ResumeCompatibilityError):
    """Raised BEFORE any HTTP POST when an ``O-06`` leader-only / 3-2-1 guard is violated."""


class CompatibilityBlockedError(RuntimeError):
    """Raised when launching a canonical low-mode baseline on a build failing F07-T01 gate."""


class InfrastructureOutageError(RuntimeError):
    """Raised when consecutive infer units hit remote LLM/GPU infrastructure outage (Wave ``E-F19a``)."""

    def __init__(
        self,
        message: str,
        *,
        consecutive_failures: int,
        threshold: int,
        unit_key: tuple[str, str, int],
        reason: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.consecutive_failures: int = int(consecutive_failures)
        self.threshold: int = int(threshold)
        self.unit_key: tuple[str, str, int] = unit_key
        self.reason: str = str(reason)
        self.details: dict[str, Any] = dict(details or {})


class InfrastructureOutageClassification(NamedTuple):
    """Structured result from :func:`classify_infrastructure_outage`."""

    is_outage: bool
    reason: str | None
    details: dict[str, Any]


_INFRA_OS_ERRNOS: frozenset[int] = frozenset(
    code
    for name in ("ECONNREFUSED", "EHOSTUNREACH", "ENETUNREACH", "EHOSTDOWN", "ENETDOWN")
    if (code := getattr(errno, name, None)) is not None
)

_INFRA_EXC_CLASS_NAMES: frozenset[str] = frozenset(
    {
        "ConnectionRefusedError",
        "ConnectError",
        "ConnectTimeout",
        "APIConnectionError",
        "ProxyError",
    }
)

_PURE_TIMEOUT_EXC_CLASS_NAMES: frozenset[str] = frozenset(
    {
        "TimeoutError",
        "ReadTimeout",
        "WriteTimeout",
        "PoolTimeout",
    }
)

_INFRA_CONNECT_ERROR_RE = re.compile(
    r"(?:"
    r"connectionrefusederror|connection refused|econnrefused|"
    r"connecterror|connecttimeout|apiconnectionerror|"
    r"no route to host|ehostunreach|host is unreachable|"
    r"network is unreachable|enetunreach|"
    r"name or service not known|nodename nor servname|temporary failure in name resolution|"
    r"failed to establish a new connection|all connection attempts failed|"
    r"cannot connect to host|transport connect|network transport error|"
    r"nvidia-smi stream exited"
    r")",
    re.IGNORECASE,
)

_GPU_STREAM_OUTAGE_RE = re.compile(
    r"(?:"
    r"nvidia-smi stream exited|"
    r"connection refused|econnrefused|"
    r"no route to host|ehostunreach|host is unreachable|"
    r"network is unreachable|enetunreach|"
    r"name or service not known|nodename nor servname|"
    r"stream.*exited|sampler.*exited|"
    r"ssh.*(?:exited|failed|refused|closed|broken|unreachable|timeout)|"
    r"broken pipe|unreachable"
    r")",
    re.IGNORECASE,
)

_NON_OUTAGE_GPU_MISSING_REASONS: frozenset[str] = frozenset(
    {
        "sampler_not_configured",
        "gpu_sampler_not_attached",
        "scripted_attempt",
        "no_model_calls",
        "window_empty",
        "not_attached",
        "disabled",
    }
)


def _iter_exception_chain(exc: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        yield cur
        nxt = cur.__cause__ if cur.__cause__ is not None else cur.__context__
        cur = nxt


def _extract_gpu_fields(gpu_obj: Any) -> tuple[float | None, int | None, bool | None, list[str]]:
    if gpu_obj is None:
        return None, None, None, []
    if isinstance(gpu_obj, Mapping):
        gpu_sec = gpu_obj.get("gpu_seconds")
        gpu_ns = gpu_obj.get("gpu_time_ns")
        gpu_comp = gpu_obj.get("gpu_complete")
        raw_reasons = [
            gpu_obj.get("missing_reason"),
            gpu_obj.get("gpu_missing_reason"),
            gpu_obj.get("error"),
            gpu_obj.get("stream_error"),
        ]
    else:
        gpu_sec = getattr(gpu_obj, "gpu_seconds", None)
        gpu_ns = getattr(gpu_obj, "gpu_time_ns", None)
        gpu_comp = getattr(gpu_obj, "gpu_complete", None)
        raw_reasons = [
            getattr(gpu_obj, "missing_reason", None),
            getattr(gpu_obj, "gpu_missing_reason", None),
            getattr(gpu_obj, "error", None),
            getattr(gpu_obj, "stream_error", None),
        ]
    reasons: list[str] = []
    for r in raw_reasons:
        if isinstance(r, str) and r.strip() and r.strip() not in reasons:
            reasons.append(r.strip())
    eff_sec = float(gpu_sec) if isinstance(gpu_sec, (int, float)) and not isinstance(gpu_sec, bool) else None
    eff_ns = int(gpu_ns) if isinstance(gpu_ns, int) and not isinstance(gpu_ns, bool) else None
    eff_comp = bool(gpu_comp) if isinstance(gpu_comp, bool) else None
    return eff_sec, eff_ns, eff_comp, reasons


def classify_infrastructure_outage(
    record_or_exc: BaseException | Mapping[str, Any] | None = None,
    *,
    events: Sequence[Mapping[str, Any]] | None = None,
    gpu_measurement: Any | None = None,
) -> InfrastructureOutageClassification:
    """Classify whether a live ``--phase infer`` unit hit a remote LLM/GPU infrastructure outage.

    Strict non-misclassification guards:
    - Any unit with >= 1 completed ``model.finished(status='ok')`` call is NEVER an outage.
    - Any unit with measured positive ``gpu_seconds > 0`` / ``gpu_time_ns > 0`` is NEVER an outage.
    - Pure model/step read timeouts (e.g. ``TimeoutError``, ``ReadTimeout`` without connect or
      GPU-stream outage) are NEVER misclassified as outages.
    - Offline tests with unattached GPU sampler (``sampler_not_configured`` /
      ``gpu_sampler_not_attached``) never trigger false outages.
    """
    exc: BaseException | None = record_or_exc if isinstance(record_or_exc, BaseException) else None
    record: Mapping[str, Any] | None = (
        record_or_exc if isinstance(record_or_exc, Mapping) else None
    )

    if events is not None:
        ev_list = [e for e in events if isinstance(e, Mapping)]
    elif record is not None:
        raw_evs = record.get("new_events") or record.get("events") or ()
        ev_list = [e for e in raw_evs if isinstance(e, Mapping)] if isinstance(raw_evs, Sequence) else []
    else:
        ev_list = []

    gpu_obj = gpu_measurement if gpu_measurement is not None else (
        record.get("gpu_measurement") if record is not None else None
    )
    gpu_sec, gpu_ns, gpu_comp, gpu_missing_reasons = _extract_gpu_fields(gpu_obj)

    ok_model_calls = 0
    failed_model_events: list[tuple[str, str]] = []
    for ev in ev_list:
        if ev.get("kind") != "model.finished":
            continue
        payload = ev.get("payload")
        if not isinstance(payload, Mapping):
            continue
        status = str(payload.get("status") or "").strip().lower()
        if status == "ok":
            ok_model_calls += 1
        else:
            detail = str(payload.get("error_detail") or payload.get("detail") or payload.get("error") or "")
            failed_model_events.append((status, detail))

    # Hard guard 1: real model responses succeeded -> NOT an infrastructure outage.
    if ok_model_calls > 0:
        return InfrastructureOutageClassification(
            False,
            None,
            {"ok_model_calls": ok_model_calls, "guard": "model_calls_succeeded"},
        )

    # Hard guard 2: GPU actually ran and measured positive GPU time -> NOT an infrastructure outage.
    if (gpu_sec is not None and gpu_sec > 0.0) or (gpu_ns is not None and gpu_ns > 0):
        return InfrastructureOutageClassification(
            False,
            None,
            {"gpu_seconds": gpu_sec, "gpu_time_ns": gpu_ns, "guard": "gpu_measured_positive"},
        )

    # Path A: Raised transport/connectivity exception.
    if exc is not None:
        for cur in _iter_exception_chain(exc):
            cls_name = type(cur).__name__
            msg = str(cur)
            if isinstance(cur, (ConnectionRefusedError, ConnectionResetError, BrokenPipeError, socket.gaierror)):
                return InfrastructureOutageClassification(
                    True,
                    f"raised_transport_outage:{cls_name}",
                    {"exception_type": cls_name, "exception_detail": msg[:300], "ok_model_calls": 0},
                )
            if cls_name in _INFRA_EXC_CLASS_NAMES:
                return InfrastructureOutageClassification(
                    True,
                    f"raised_transport_outage:{cls_name}",
                    {"exception_type": cls_name, "exception_detail": msg[:300], "ok_model_calls": 0},
                )
            if (
                isinstance(cur, OSError)
                and not isinstance(cur, TimeoutError)
                and cur.errno in _INFRA_OS_ERRNOS
            ):
                return InfrastructureOutageClassification(
                    True,
                    f"raised_os_network_outage:errno_{cur.errno}",
                    {
                        "exception_type": cls_name,
                        "errno": cur.errno,
                        "exception_detail": msg[:300],
                        "ok_model_calls": 0,
                    },
                )
            if _INFRA_CONNECT_ERROR_RE.search(msg):
                return InfrastructureOutageClassification(
                    True,
                    f"raised_connect_outage:{cls_name}",
                    {"exception_type": cls_name, "exception_detail": msg[:300], "ok_model_calls": 0},
                )

    # Path B1: Returned unit record or model.finished events show Ollama/host connect outage (with 0 ok calls).
    for m_status, m_detail in failed_model_events:
        if _INFRA_CONNECT_ERROR_RE.search(m_detail):
            return InfrastructureOutageClassification(
                True,
                f"model_transport_outage:{m_status}",
                {
                    "ok_model_calls": 0,
                    "model_status": m_status,
                    "error_detail": m_detail[:300],
                },
            )
        if m_status in ("network", "transport", "transport_error") and "readtimeout" not in m_detail.lower():
            return InfrastructureOutageClassification(
                True,
                f"model_network_outage:{m_status}",
                {
                    "ok_model_calls": 0,
                    "model_status": m_status,
                    "error_detail": m_detail[:300],
                },
            )

    if record is not None:
        err_candidates: list[tuple[str, str]] = []
        for field_name in ("runtime_error", "error"):
            val = record.get(field_name)
            if isinstance(val, str) and val.strip():
                err_candidates.append((field_name, val.strip()))
        comp = record.get("completeness")
        if isinstance(comp, Mapping) and isinstance(comp.get("reason"), str) and comp["reason"].strip():
            err_candidates.append(("completeness.reason", comp["reason"].strip()))
        for src_field, err_text in err_candidates:
            if _INFRA_CONNECT_ERROR_RE.search(err_text):
                return InfrastructureOutageClassification(
                    True,
                    f"record_transport_outage:{src_field}",
                    {
                        "ok_model_calls": 0,
                        "source_field": src_field,
                        "error_detail": err_text[:300],
                    },
                )

    # Path B2: GPU sampler / host stream outage paired with zero completed model responses.
    if gpu_sec is None and gpu_comp is False:
        for reason_str in gpu_missing_reasons:
            low = reason_str.lower()
            if low in _NON_OUTAGE_GPU_MISSING_REASONS:
                continue
            if _GPU_STREAM_OUTAGE_RE.search(reason_str):
                return InfrastructureOutageClassification(
                    True,
                    "gpu_sampler_stream_outage",
                    {
                        "ok_model_calls": 0,
                        "gpu_seconds": None,
                        "gpu_complete": False,
                        "gpu_missing_reason": reason_str[:300],
                    },
                )

    if exc is not None and type(exc).__name__ in _PURE_TIMEOUT_EXC_CLASS_NAMES:
        return InfrastructureOutageClassification(
            False,
            None,
            {"guard": "pure_model_timeout", "exception_type": type(exc).__name__},
        )

    return InfrastructureOutageClassification(False, None, {"ok_model_calls": ok_model_calls})


def validate_o06_request_payload(
    payload: Mapping[str, Any],
    *,
    expected_seed: int | None = None,
    expected_model_tag: str = O06_LEADER_MODEL_TAG,
) -> list[str]:
    """Validate an outgoing Ollama ``/api/chat`` request payload under strict ``O-06`` rules (``O-06-T01``).

    Enforces strict Python runtime types (``type(v) is bool`` for booleans, rejecting ``0`` vs ``False``;
    ``type(v) is int`` for integers, rejecting ``11.0`` vs ``11``), ``temperature > 0``, ``think == 'low'``,
    and exact leader model tag.
    """
    errors: list[str] = []
    if not isinstance(payload, Mapping):
        return ["request_payload_must_be_mapping"]

    if "model" in payload and payload["model"] != expected_model_tag:
        errors.append(f"model_tag_mismatch:{payload['model']!r}!={expected_model_tag!r}")

    for bool_key in ("stream", "truncate"):
        if bool_key in payload:
            bv = payload[bool_key]
            if type(bv) is not bool:
                errors.append(
                    f"type_spoofing_bool_expected:{bool_key}={bv!r}({type(bv).__name__})"
                )
            elif bool_key == "stream" and bv is not False:
                errors.append(f"stream_must_be_false:got={bv!r}")

    if "think" in payload:
        tv = payload["think"]
        if not isinstance(tv, str) or tv != "low":
            errors.append(f"think_must_be_low:got={tv!r}({type(tv).__name__})")

    opts = payload.get("options") if isinstance(payload.get("options"), Mapping) else {}
    # Check both top-level and nested options dicts
    for container_name, container in (("payload", payload), ("options", opts)):
        if "temperature" in container and container["temperature"] is not None:
            temp = container["temperature"]
            if type(temp) is bool or not isinstance(temp, (int, float)) or not math.isfinite(float(temp)) or float(temp) <= 0.0:
                errors.append(
                    f"invalid_temperature_must_be_positive:{container_name}.temperature={temp!r}({type(temp).__name__})"
                )
        for bool_k in ("stream", "truncate"):
            if container_name == "options" and bool_k in container and type(container[bool_k]) is not bool:
                errors.append(
                    f"type_spoofing_bool_expected:options.{bool_k}={container[bool_k]!r}({type(container[bool_k]).__name__})"
                )
        for int_k in ("seed", "num_ctx", "num_predict", "top_k"):
            if int_k in container and container[int_k] is not None:
                iv = container[int_k]
                if type(iv) is not int:
                    errors.append(
                        f"type_spoofing_int_expected:{container_name}.{int_k}={iv!r}({type(iv).__name__})"
                    )
                elif int_k == "seed":
                    if iv < 0:
                        errors.append(f"invalid_negative_seed:{iv}")
                    elif expected_seed is not None and iv != expected_seed:
                        errors.append(f"seed_mismatch:{iv}!={expected_seed}")
                elif iv <= 0:
                    errors.append(f"invalid_non_positive_{int_k}:{iv}")

    return errors


def validate_o06_pre_send_config(
    *,
    candidate_profile: str,
    repeat_schedule: str | None,
    repeat_schedule_explicit: bool = True,
    verify_pair: str | None = None,
    repeat_list: Sequence[int] | None = None,
    expected_digest: str | None = None,
    observed_digest: str | None = None,
    temperature: Any = None,
    request_params: Mapping[str, Any] | None = None,
    manifest: Mapping[str, Any] | None = None,
    plan_variant_counts: Mapping[str, int] | None = None,
    expected_plan: BaselineCyclePlan | None = None,
    expected_seed: int | None = None,
    is_resume: bool = False,
) -> dict[str, Any]:
    """Enforce ALL strict ``O-06`` leader-only & ``3-2-1`` pre-send guards BEFORE the first HTTP POST.

    Raises :class:`O06PreSendValidationError` (a subclass of :class:`ResumeCompatibilityError` and
    ``ValueError``) with every detected violation on any failure.
    """
    errors: list[str] = []

    # 1. Reject --verify-pair in O-06 leader-only mode (O-06-T08)
    if verify_pair is not None and str(verify_pair).strip() != "":
        errors.append(f"verify_pair_forbidden_in_o06:{verify_pair!r}")

    # 2. Reject any candidate other than qwen38-27b (stackhand-qwen38-27b:q8)
    resolved_prof: BuildProfile | None = None
    try:
        resolved_prof = get_build_profile(candidate_profile)
    except Exception:  # noqa: BLE001
        resolved_prof = None
    if (
        resolved_prof is None
        or resolved_prof.candidate_id != O06_LEADER_CANDIDATE_ID
        or resolved_prof.model_tag != O06_LEADER_MODEL_TAG
    ):
        errors.append(
            f"o06_requires_leader_qwen38_27b_only:got={candidate_profile!r}"
        )

    # 3. Reject missing explicit --repeat-schedule or non-3-2-1 schedule (O-06-T08)
    if not repeat_schedule_explicit:
        errors.append("missing_explicit_repeat_schedule:o06_requires_explicit_3-2-1")
    elif repeat_schedule != "3-2-1":
        errors.append(f"o06_requires_repeat_schedule_3_2_1:got={repeat_schedule!r}")

    # 4. Require repeat_list is None for full O-06 execution plan (06.2)
    if repeat_list is not None:
        errors.append(f"o06_requires_repeat_list_none:got={list(repeat_list)!r}")

    # 5. Digest verification
    if (
        expected_digest is not None
        and observed_digest is not None
        and str(observed_digest).strip() != str(expected_digest).strip()
    ):
        errors.append(
            f"runtime_tag_digest_mismatch:expected={expected_digest!r},observed={observed_digest!r}"
        )

    # 6. Temperature > 0 (and reject bool/non-numeric)
    if temperature is not None and (
        type(temperature) is bool
        or not isinstance(temperature, (int, float))
        or not math.isfinite(float(temperature))
        or float(temperature) <= 0.0
    ):
        errors.append(
            f"invalid_temperature_must_be_positive:temperature={temperature!r}({type(temperature).__name__})"
        )

    # 7. Request payload strict type & parameter checks (0 vs False, 11.0 vs 11, temperature > 0, tag, seed)
    if request_params is not None:
        errors.extend(
            validate_o06_request_payload(
                request_params,
                expected_seed=expected_seed,
                expected_model_tag=O06_LEADER_MODEL_TAG,
            )
        )

    # 8. Raw 7-field manifest verification BEFORE normalization (catches tampered map/sum, empty map, deleted hash!)
    if manifest is not None:
        if not isinstance(manifest, Mapping):
            errors.append("manifest_must_be_mapping")
        else:
            # Model identity & sampling params inside manifest
            m_model = manifest.get("model")
            if isinstance(m_model, Mapping):
                m_tag = m_model.get("model_tag") or m_model.get("version")
                if m_tag != O06_LEADER_MODEL_TAG:
                    errors.append(f"manifest_model_tag_mismatch:{m_tag!r}!={O06_LEADER_MODEL_TAG!r}")
                m_cid = m_model.get("candidate_id")
                if m_cid is not None and m_cid != O06_LEADER_CANDIDATE_ID:
                    errors.append(
                        f"manifest_candidate_id_mismatch:{m_cid!r}!={O06_LEADER_CANDIDATE_ID!r}"
                    )
                m_dig = m_model.get("runtime_tag_digest")
                if expected_digest is not None:
                    if not isinstance(m_dig, str) or m_dig.strip() != str(expected_digest).strip():
                        errors.append(
                            f"manifest_runtime_tag_digest_mismatch:expected={expected_digest!r},observed={m_dig!r}"
                        )
                elif m_dig is None or not str(m_dig).strip():
                    errors.append("manifest_missing_runtime_tag_digest")

                for p_key in ("sampling_params", "parameters"):
                    sp = m_model.get(p_key)
                    if isinstance(sp, Mapping):
                        if "temperature" in sp:
                            t_v = sp["temperature"]
                            if (
                                type(t_v) is bool
                                or not isinstance(t_v, (int, float))
                                or not math.isfinite(float(t_v))
                                or float(t_v) <= 0.0
                            ):
                                errors.append(
                                    f"manifest_invalid_temperature:{p_key}.temperature={t_v!r}"
                                )
                        for bk in ("stream", "truncate"):
                            if bk in sp and type(sp[bk]) is not bool:
                                errors.append(
                                    f"manifest_type_spoofing_bool:{p_key}.{bk}={sp[bk]!r}({type(sp[bk]).__name__})"
                                )
                        for ik in ("seed", "num_ctx", "num_predict", "top_k"):
                            if ik in sp and sp[ik] is not None and type(sp[ik]) is not int:
                                errors.append(
                                    f"manifest_type_spoofing_int:{p_key}.{ik}={sp[ik]!r}({type(sp[ik]).__name__})"
                                )
            else:
                errors.append("manifest_missing_model_block")

            # Strict integer seed types in manifest['seeds'] (reject float 11.0 or bool!)
            m_seeds = manifest.get("seeds")
            if isinstance(m_seeds, Mapping):
                for s_tid, rep_map in m_seeds.items():
                    if not isinstance(rep_map, Mapping):
                        continue
                    for r_k, s_v in rep_map.items():
                        if type(s_v) is not int:
                            errors.append(
                                f"manifest_seed_type_spoofing:{s_tid}[{r_k}]={s_v!r}({type(s_v).__name__})"
                            )

            # Require ALL 7 raw to_manifest_fields present BEFORE normalization!
            missing_raw_fields = [
                f for f in O06_REQUIRED_MANIFEST_SCHEDULE_FIELDS if f not in manifest or manifest.get(f) is None
            ]
            if missing_raw_fields:
                errors.append(f"manifest_missing_raw_schedule_fields:{','.join(missing_raw_fields)}")
            else:
                raw_mode = manifest["repeat_schedule"]
                raw_ver = manifest["repeat_schedule_version"]
                raw_hash = manifest["repeat_schedule_hash"]
                raw_prom = manifest["promoted_to_3x"]
                raw_map = manifest["repeats_by_test_id"]
                raw_pbr = manifest["planned_runs_by_repeat"]
                raw_total = manifest["planned_units_total"]

                if raw_mode != "3-2-1":
                    errors.append(f"manifest_repeat_schedule_must_be_3_2_1:got={raw_mode!r}")
                if not isinstance(raw_ver, str) or not raw_ver.strip():
                    errors.append(f"manifest_invalid_repeat_schedule_version:{raw_ver!r}")
                if not isinstance(raw_hash, str) or not _O06_SHA256_RE.fullmatch(raw_hash):
                    errors.append(f"manifest_invalid_repeat_schedule_hash:{raw_hash!r}")
                if not isinstance(raw_prom, Sequence) or isinstance(raw_prom, (str, bytes)):
                    errors.append("manifest_invalid_promoted_to_3x")
                if not isinstance(raw_map, Mapping) or len(raw_map) == 0:
                    errors.append("manifest_empty_repeats_by_test_id")
                else:
                    bad_map_vals = [
                        f"{k}={v!r}({type(v).__name__})"
                        for k, v in raw_map.items()
                        if type(v) is not int or not (1 <= v <= 3)
                    ]
                    if bad_map_vals:
                        errors.append(f"manifest_invalid_repeats_by_test_id_values:{','.join(bad_map_vals[:5])}")

                if type(raw_total) is not int or raw_total <= 0:
                    errors.append(
                        f"manifest_invalid_planned_units_total:{raw_total!r}({type(raw_total).__name__})"
                    )
                if not isinstance(raw_pbr, Mapping) or len(raw_pbr) == 0:
                    errors.append("manifest_empty_planned_runs_by_repeat")
                else:
                    bad_pbr_vals = [
                        f"{k}={v!r}({type(v).__name__})"
                        for k, v in raw_pbr.items()
                        if type(v) is not int or v < 0
                    ]
                    if bad_pbr_vals:
                        errors.append(f"manifest_invalid_planned_runs_by_repeat_values:{','.join(bad_pbr_vals[:5])}")

                # Independently decode raw_map ONLY (never filling from leaf fallback!) and recompute SHA-256!
                if isinstance(raw_map, Mapping) and len(raw_map) > 0 and isinstance(raw_ver, str) and raw_ver.strip():
                    # Decode raw_map keys using leaf test_hash / sha256 reverse lookup ONLY for keys actually in raw_map
                    full_decoded = decode_manifest_repeats_by_test_id(manifest)
                    # Build exact reverse map so we only decode keys present in raw_map (never reviving deleted keys!)
                    sel = manifest.get("selection") if isinstance(manifest.get("selection"), Mapping) else {}
                    raw_leaves = sel.get("selected_leaves") if isinstance(sel.get("selected_leaves"), Sequence) else ()
                    h_to_tid: dict[str, str] = {}
                    vc_from_manifest: dict[str, int] = {}
                    for leaf in raw_leaves:
                        if not isinstance(leaf, Mapping) or not leaf.get("test_id"):
                            continue
                        ltid = str(leaf["test_id"])
                        lhash = str(leaf.get("test_hash") or "").strip()
                        if lhash:
                            h_to_tid[f"hash:{lhash}"] = ltid
                        h_to_tid[f"hash:{hashlib.sha256(ltid.encode('utf-8')).hexdigest()}"] = ltid
                        app_v = leaf.get("applicable_variants")
                        vc_from_manifest[ltid] = (
                            len(app_v)
                            if isinstance(app_v, Sequence) and not isinstance(app_v, (str, bytes)) and len(app_v) > 0
                            else 1
                        )
                    for ftid in full_decoded:
                        h_to_tid.setdefault(f"hash:{hashlib.sha256(ftid.encode('utf-8')).hexdigest()}", ftid)

                    decoded_raw_only: dict[str, int] = {}
                    for rk, rv in raw_map.items():
                        if type(rv) is int:
                            decoded_raw_only[h_to_tid.get(str(rk), str(rk))] = rv

                    prom_list = (
                        sorted({str(t).strip() for t in raw_prom if str(t).strip()})
                        if isinstance(raw_prom, Sequence) and not isinstance(raw_prom, (str, bytes))
                        else []
                    )
                    recomputed_hash = compute_repeat_schedule_hash(
                        str(raw_mode),
                        decoded_raw_only,
                        prom_list,
                        version=raw_ver,
                    )
                    if isinstance(raw_hash, str) and raw_hash != recomputed_hash:
                        errors.append(
                            f"repeat_schedule_hash_mismatch:manifest={raw_hash},recomputed={recomputed_hash}"
                        )

                    # Cross-check with Group I's extract_manifest_repeat_schedule (06.2)
                    i_sched = extract_manifest_repeat_schedule(manifest)
                    if i_sched.hash_valid is False:
                        errors.append(
                            f"group_i_repeat_schedule_hash_invalid:manifest={raw_hash},expected={i_sched.expected_repeat_schedule_hash}"
                        )

                    # Independently verify planned_runs_by_repeat & planned_units_total sum consistency!
                    eff_vc = dict(plan_variant_counts) if plan_variant_counts is not None else vc_from_manifest
                    if eff_vc and isinstance(raw_pbr, Mapping) and type(raw_total) is int:
                        max_r = max(decoded_raw_only.values(), default=0)
                        exp_pbr = {
                            str(r): sum(eff_vc.get(tid, 1) for tid, k_i in decoded_raw_only.items() if r <= k_i)
                            for r in range(1, max_r + 1)
                        }
                        exp_total = sum(exp_pbr.values())
                        norm_raw_pbr = {
                            str(k): v
                            for k, v in raw_pbr.items()
                            if type(v) is int
                        }
                        if norm_raw_pbr != exp_pbr:
                            errors.append(
                                f"planned_runs_by_repeat_sum_mismatch:manifest={norm_raw_pbr},expected={exp_pbr}"
                            )
                        if raw_total != exp_total:
                            errors.append(
                                f"planned_units_total_sum_mismatch:manifest={raw_total},expected={exp_total}"
                            )
                        if sum(norm_raw_pbr.values()) != raw_total:
                            errors.append(
                                f"planned_units_total_vs_pbr_mismatch:total={raw_total},sum_pbr={sum(norm_raw_pbr.values())}"
                            )
                    elif isinstance(raw_pbr, Mapping) and type(raw_total) is int:
                        pbr_sum = sum(v for v in raw_pbr.values() if type(v) is int)
                        if pbr_sum != raw_total:
                            errors.append(
                                f"planned_units_total_vs_pbr_mismatch:total={raw_total},sum_pbr={pbr_sum}"
                            )

                    # Independently compare against expected_plan when supplied!
                    if expected_plan is not None:
                        if raw_hash != expected_plan.repeat_schedule_hash:
                            errors.append(
                                f"manifest_vs_plan_hash_mismatch:manifest={raw_hash},plan={expected_plan.repeat_schedule_hash}"
                            )
                        if decoded_raw_only != expected_plan.repeats_by_test_id:
                            errors.append("manifest_vs_plan_repeats_by_test_id_mismatch")
                        if raw_total != expected_plan.planned_units_total:
                            errors.append(
                                f"manifest_vs_plan_total_mismatch:manifest={raw_total},plan={expected_plan.planned_units_total}"
                            )
                        if isinstance(raw_pbr, Mapping) and {
                            str(k): v for k, v in raw_pbr.items() if type(v) is int
                        } != dict(expected_plan.planned_runs_by_repeat):
                            errors.append("manifest_vs_plan_runs_by_repeat_mismatch")

    if errors:
        phase_tag = "resume" if is_resume else "start"
        raise O06PreSendValidationError(
            f"O-06 pre-send guard rejected configuration before HTTP POST ({phase_tag}): " + "; ".join(errors)
        )

    return {
        "ok": True,
        "o06_leader_only": True,
        "candidate_id": O06_LEADER_CANDIDATE_ID,
        "model_tag": O06_LEADER_MODEL_TAG,
        "repeat_schedule": "3-2-1",
        "is_resume": is_resume,
    }


def deterministic_seed(test_id: str, repeat: int) -> int:
    """Deterministic integer seed ``f(test_id, repeat)`` shared across candidates (Inv 3)."""
    return compute_seed(test_id, repeat)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


_FORBIDDEN_PUBLIC_IP_MAP_CACHE: dict[tuple[str, int, int], dict[str, str]] = {}


def _evict_forbidden_ip_cache_for_path(resolved_str: str) -> None:
    for stale_key in [k for k in _FORBIDDEN_PUBLIC_IP_MAP_CACHE if k[0] == resolved_str]:
        _FORBIDDEN_PUBLIC_IP_MAP_CACHE.pop(stale_key, None)


def load_forbidden_public_ip_map(
    topology_path: Path | str = DEFAULT_TOPOLOGY_JSON_PATH,
) -> dict[str, str]:
    """Load mapping ``{real_public_ip: safe_stand_overlay_or_label}`` from ``infra/topology.json`` (Seam B)."""
    p = Path(topology_path)
    try:
        resolved = p.resolve()
        resolved_str = str(resolved)
        st = resolved.stat()
    except OSError:
        try:
            _evict_forbidden_ip_cache_for_path(str(p.resolve()))
        except OSError:
            pass
        return {}
    if not stat.S_ISREG(st.st_mode):
        _evict_forbidden_ip_cache_for_path(resolved_str)
        return {}
    cache_key = (resolved_str, st.st_mtime_ns, st.st_size)
    cached = _FORBIDDEN_PUBLIC_IP_MAP_CACHE.get(cache_key)
    if cached is not None:
        return dict(cached)
    try:
        doc = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _evict_forbidden_ip_cache_for_path(resolved_str)
        return {}
    mapping: dict[str, str] = {}
    gpu = doc.get("gpu_host")
    if isinstance(gpu, Mapping) and isinstance(gpu.get("public_ip"), str) and gpu["public_ip"].strip():
        mapping[gpu["public_ip"].strip()] = str(gpu.get("name") or "gpu-l40")
    vps = doc.get("vps_hosts")
    if isinstance(vps, Mapping):
        for name, entry in vps.items():
            if not isinstance(entry, Mapping):
                continue
            pub = entry.get("public_ip")
            if isinstance(pub, str) and pub.strip():
                mapping[pub.strip()] = str(entry.get("stand_ip") or name)
    _evict_forbidden_ip_cache_for_path(resolved_str)
    _FORBIDDEN_PUBLIC_IP_MAP_CACHE[cache_key] = mapping
    return dict(mapping)


def scrub_public_ips(obj: Any, ip_map: Mapping[str, str]) -> Any:
    """Replace any accidental real DigitalOcean/GPU public IP occurrences with stand overlay IPs."""
    if not ip_map:
        return obj
    if isinstance(obj, str):
        out = obj
        for pub, repl in ip_map.items():
            if pub in out:
                out = out.replace(pub, repl)
        return out
    if isinstance(obj, list):
        return [scrub_public_ips(x, ip_map) for x in obj]
    if isinstance(obj, tuple):
        return [scrub_public_ips(x, ip_map) for x in obj]
    if isinstance(obj, Mapping):
        return {str(k): scrub_public_ips(v, ip_map) for k, v in obj.items()}
    return obj


def assert_no_public_ips_or_secrets(
    payload: Any,
    *,
    forbidden_public_ips: Iterable[str] | None = None,
    topology_path: Path | str = DEFAULT_TOPOLOGY_JSON_PATH,
    path: str = "$",
) -> None:
    """Enforce Seam B: ZERO secrets AND ZERO real DigitalOcean/GPU public IPs in persisted E17 artifacts."""
    assert_no_secrets(payload, path=path)
    forbidden = (
        tuple(str(ip).strip() for ip in forbidden_public_ips if str(ip).strip())
        if forbidden_public_ips is not None
        else tuple(load_forbidden_public_ip_map(topology_path).keys())
    )
    if not forbidden:
        return
    serialized = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    for pub_ip in forbidden:
        if pub_ip in serialized:
            raise ValueError(
                f"Forbidden real public IP {pub_ip!r} leaked into persisted E17 artifact ({path})!"
            )


def _atomic_write_json(path: Path, payload: Any) -> Path:
    ip_map = load_forbidden_public_ip_map()
    cleaned = scrub_public_ips(payload, ip_map)
    assert_no_public_ips_or_secrets(cleaned, forbidden_public_ips=ip_map.keys(), path=f"$.{path.name}")
    _atomic_write_text(path, json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n")
    return path


def _is_safe_anchor_dict_key(key: str) -> bool:
    """Return True iff ``key`` passes ``journal.assert_no_secrets`` as a JSON dict key."""
    try:
        assert_no_secrets({key: None}, path="$.bundle_anchors_key_check")
        return True
    except Exception:  # noqa: BLE001
        return False


def upsert_bundle_anchors(
    anchors_path: Path | str,
    records: Sequence[Mapping[str, Any]],
) -> bool:
    """Upsert bundle inventory SHA-256 anchors into ``bundle_anchors.json`` safely.

    Canonical records live in the list ``"entries"`` sorted deterministically by ``bundle_id``
    so test IDs / bundle slugs containing forbidden dict-key substrings (such as ``"ssh-key"``
    in ``01-ssh-key-rejected``, ``02-ssh-key-rejected``, ``04-c-ssh-key-rejected``) are stored
    exclusively as JSON values and NEVER trip ``journal.assert_no_secrets``.

    Backward-compatible ``"anchors"`` (``bundle_id -> inventory_sha256``) and ``"by_path"``
    (``bundle_path -> inventory_sha256``) dicts are populated ONLY for keys that pass
    ``_is_safe_anchor_dict_key``; any legacy forbidden keys found on disk are migrated into
    ``"entries"`` and pruned from the dict views.

    Returns ``True`` iff ``anchors_path`` was written (new/updated entries or schema sanitization).
    """
    target = Path(anchors_path)
    entries_by_id: dict[str, dict[str, Any]] = {}
    existing_doc: dict[str, Any] | None = None

    if target.is_file():
        with contextlib.suppress(Exception):
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, Mapping):
                existing_doc = dict(loaded)
                raw_by_path = loaded.get("by_path")
                path_by_slug: dict[str, str] = {}
                if isinstance(raw_by_path, Mapping):
                    for raw_p, raw_sha in raw_by_path.items():
                        p_str = str(raw_p).strip()
                        sha_str = str(raw_sha).strip()
                        if not p_str or not sha_str:
                            continue
                        slug = Path(p_str).name
                        path_by_slug[slug] = p_str
                        entries_by_id[slug] = {
                            "bundle_id": slug,
                            "bundle_path": p_str,
                            "inventory_sha256": sha_str,
                            "test_id": None,
                            "variant": None,
                            "repeat": None,
                        }
                raw_anchors = loaded.get("anchors")
                if isinstance(raw_anchors, Mapping):
                    for raw_slug, raw_sha in raw_anchors.items():
                        slug = str(raw_slug).strip()
                        sha_str = str(raw_sha).strip()
                        if not slug or not sha_str:
                            continue
                        if slug not in entries_by_id:
                            entries_by_id[slug] = {
                                "bundle_id": slug,
                                "bundle_path": path_by_slug.get(slug, f"bundles/{slug}"),
                                "inventory_sha256": sha_str,
                                "test_id": None,
                                "variant": None,
                                "repeat": None,
                            }
                raw_entries = loaded.get("entries")
                if isinstance(raw_entries, list):
                    for item in raw_entries:
                        if not isinstance(item, Mapping):
                            continue
                        bid = str(item.get("bundle_id") or "").strip()
                        bpath = str(item.get("bundle_path") or "").strip()
                        sha_str = str(item.get("inventory_sha256") or "").strip()
                        if not bid and bpath:
                            bid = Path(bpath).name
                        if not bid or not sha_str:
                            continue
                        if not bpath:
                            bpath = path_by_slug.get(bid, f"bundles/{bid}")
                        raw_rep = item.get("repeat")
                        rep_val = int(raw_rep) if type(raw_rep) is int else None
                        loaded_entry: dict[str, Any] = {
                            "bundle_id": bid,
                            "bundle_path": bpath,
                            "inventory_sha256": sha_str,
                            "test_id": str(item["test_id"]) if item.get("test_id") is not None else None,
                            "variant": str(item["variant"]) if item.get("variant") is not None else None,
                            "repeat": rep_val,
                        }
                        raw_inv_bid = item.get("inventory_bundle_id")
                        if isinstance(raw_inv_bid, str) and raw_inv_bid.strip() and raw_inv_bid.strip() != bid:
                            loaded_entry["inventory_bundle_id"] = raw_inv_bid.strip()
                        raw_tids = item.get("trace_ids")
                        if isinstance(raw_tids, list):
                            clean_tids = [str(t).strip() for t in raw_tids if isinstance(t, str) and t.strip()]
                            if clean_tids:
                                loaded_entry["trace_ids"] = clean_tids
                        entries_by_id[bid] = loaded_entry

    for rec in records:
        if not isinstance(rec, Mapping):
            continue
        raw_bp = rec.get("replay_bundle_path")
        raw_sha = rec.get("replay_bundle_inventory_sha256")
        if not raw_bp or not raw_sha:
            continue
        rel_bp = str(raw_bp).strip()
        inv_sha = str(raw_sha).strip()
        if not rel_bp or not inv_sha:
            continue
        b_slug = Path(rel_bp).name
        prev = entries_by_id.get(b_slug) or {}
        raw_tid = rec.get("test_id")
        raw_var = rec.get("variant")
        raw_rep = rec.get("repeat")
        tid_val = str(raw_tid) if raw_tid is not None else prev.get("test_id")
        var_val = str(raw_var) if raw_var is not None else prev.get("variant")
        rep_val = int(raw_rep) if type(raw_rep) is int else prev.get("repeat")

        inv_bid: str | None = (
            str(prev["inventory_bundle_id"]).strip()
            if isinstance(prev.get("inventory_bundle_id"), str) and str(prev["inventory_bundle_id"]).strip()
            else None
        )
        inv_file = target.parent / rel_bp / "bundle_inventory.json"
        if inv_file.is_file():
            with contextlib.suppress(Exception):
                inv_doc = json.loads(inv_file.read_text(encoding="utf-8"))
                if isinstance(inv_doc, Mapping) and isinstance(inv_doc.get("bundle_id"), str):
                    cand_bid = inv_doc["bundle_id"].strip()
                    if cand_bid:
                        inv_bid = cand_bid

        rec_tids_raw = rec.get("trace_ids")
        tids_list: list[str] = []
        if isinstance(rec_tids_raw, (list, tuple)):
            tids_list = [str(t).strip() for t in rec_tids_raw if isinstance(t, str) and t.strip()]
        elif isinstance(prev.get("trace_ids"), list):
            tids_list = [str(t).strip() for t in prev["trace_ids"] if isinstance(t, str) and t.strip()]

        entry_obj: dict[str, Any] = {
            "bundle_id": b_slug,
            "bundle_path": rel_bp,
            "inventory_sha256": inv_sha,
            "test_id": tid_val,
            "variant": var_val,
            "repeat": rep_val,
        }
        if inv_bid and inv_bid != b_slug:
            entry_obj["inventory_bundle_id"] = inv_bid
        if tids_list:
            entry_obj["trace_ids"] = tids_list
        entries_by_id[b_slug] = entry_obj

    if not entries_by_id and existing_doc is None:
        return False

    sorted_entries = [entries_by_id[bid] for bid in sorted(entries_by_id.keys())]
    safe_anchors: dict[str, str] = {}
    safe_by_path: dict[str, str] = {}
    for entry in sorted_entries:
        bid = str(entry["bundle_id"])
        bpath = str(entry["bundle_path"])
        sha_str = str(entry["inventory_sha256"])
        if _is_safe_anchor_dict_key(bid):
            safe_anchors[bid] = sha_str
        if _is_safe_anchor_dict_key(bpath):
            safe_by_path[bpath] = sha_str

    anchors_data: dict[str, Any] = {
        "entries": sorted_entries,
        "anchors": dict(sorted(safe_anchors.items())),
        "by_path": dict(sorted(safe_by_path.items())),
    }
    if existing_doc is not None and existing_doc == anchors_data:
        return False

    _atomic_write_json(target, anchors_data)
    return True


def _append_jsonl_crash_safe(path: Path, record: Mapping[str, Any]) -> None:
    ip_map = load_forbidden_public_ip_map()
    cleaned = scrub_public_ips(dict(record), ip_map)
    assert_no_public_ips_or_secrets(cleaned, forbidden_public_ips=ip_map.keys(), path="$.observation")
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(cleaned, ensure_ascii=False, separators=(",", ":")) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def _is_non_neg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_non_neg_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and float(value) >= 0.0


def _load_json_doc(source: Path | str | Mapping[str, Any]) -> tuple[dict[str, Any], str | None]:
    if isinstance(source, Mapping):
        return dict(source), None
    p = Path(source)
    return dict(json.loads(p.read_text(encoding="utf-8"))), str(p)


# ---------------------------------------------------------------------------
# 1. Pre-Run Provenance & Renderer/Thinking Compatibility Gate (F07-T01)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProvenanceCompatibilityReport:
    """F07-T01 pre-run build identity, renderer, thinking, ADR-009 & full-render verification."""

    candidate_id: str
    display_name: str
    model_tag: str
    ollama_version: str | None
    ollama_version_ok: bool
    gguf_sha256_expected: str
    gguf_sha256_observed: str | None
    gguf_sha256_ok: bool
    modelfile_path: str
    modelfile_sha256_expected: str
    modelfile_sha256_observed: str | None
    modelfile_sha256_ok: bool
    runtime_tag_digest: str | None
    tag_digest_present: bool
    serving_context_length: int | None
    serving_context_ok: bool
    expected_renderer: str
    actual_renderer: str | None
    thinking_values: tuple[Any, ...]
    declares_named_low: bool
    boolean_only_thinking: bool
    named_think_low_supported: bool
    post_clarification_thinking_retained: bool
    all_thinking_retention_passed: bool
    adr009_compatible: bool
    full_prompt_render_verified: bool
    compatible_for_low_mode: bool
    incompatibility_reasons: tuple[str, ...]
    model_quality_fail_assigned: Literal[False] = False
    stand_report_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "thinking_values": list(self.thinking_values),
            "incompatibility_reasons": list(self.incompatibility_reasons),
        }


@dataclass(frozen=True)
class PairCompatibilityVerdict:
    """F07-T01 paired gate verdict for comparing two candidate builds in ``low`` mode."""

    comparable_in_low_mode: bool
    low_mode_comparison_blocked: bool
    model_quality_fail_assigned: Literal[False]
    blocking_reasons: tuple[str, ...]
    candidates: tuple[ProvenanceCompatibilityReport, ProvenanceCompatibilityReport]

    def to_dict(self) -> dict[str, Any]:
        return {
            "comparable_in_low_mode": self.comparable_in_low_mode,
            "low_mode_comparison_blocked": self.low_mode_comparison_blocked,
            "model_quality_fail_assigned": False,
            "blocking_reasons": list(self.blocking_reasons),
            "candidates": [c.to_dict() for c in self.candidates],
        }


def resolve_default_stand_report_path(
    profile: str | BuildProfile,
    *,
    stand_reports_dir: Path | str = DEFAULT_STAND_REPORTS_DIR,
) -> Path:
    """Resolve tracked Group I stand report path for a candidate profile."""
    prof = get_build_profile(profile)
    return Path(stand_reports_dir) / f"{prof.candidate_id}.json"


def verify_candidate_provenance(
    profile: str | BuildProfile,
    stand_report: Path | str | Mapping[str, Any] | None = None,
    *,
    repo_root: Path | None = None,
    stand_reports_dir: Path | str = DEFAULT_STAND_REPORTS_DIR,
) -> ProvenanceCompatibilityReport:
    """Verify F07-T01 GGUF/Modelfile/digest provenance, renderer, named ``low``, ADR 009 & full render.

    Explicitly enforces:
    - Boolean ``[False, True]`` / ``true`` thinking NEVER proves named ``"low"`` support.
    - Losing any prior thinking marker (including post-clarification) marks ADR 009 incompatible.
    - Missing full prompt render verification leaves compatibility incomplete.
    - Failing compatibility NEVER assigns a model quality ``fail`` (``model_quality_fail_assigned=False``).
    """
    prof = get_build_profile(profile)
    if stand_report is None:
        report_src: Path | str | Mapping[str, Any] = resolve_default_stand_report_path(
            prof, stand_reports_dir=stand_reports_dir
        )
    else:
        report_src = stand_report

    doc, source_path = _load_json_doc(report_src)
    if "candidates" in doc and isinstance(doc["candidates"], Mapping):
        if prof.candidate_id not in doc["candidates"]:
            raise KeyError(f"Candidate {prof.candidate_id!r} not found in stand report")
        doc = dict(doc["candidates"][prof.candidate_id])

    # Cross-check with Group I's canonical loader
    prov = load_stand_provenance(doc)

    ident = doc.get("identity") if isinstance(doc.get("identity"), Mapping) else {}
    named_low = doc.get("named_think_low") if isinstance(doc.get("named_think_low"), Mapping) else {}
    orch_ret = (
        doc.get("orchestrator_thinking_retention")
        if isinstance(doc.get("orchestrator_thinking_retention"), Mapping)
        else {}
    )
    cal_raw = doc.get("calibration")
    cal: Mapping[str, Any] = cal_raw if isinstance(cal_raw, Mapping) else {}
    if not cal and isinstance(doc.get("diagnostic_probes"), Mapping):
        dp = doc["diagnostic_probes"]
        cand_cal = dp.get("calibration_and_vram_think_true") or dp.get("calibration")
        if isinstance(cand_cal, Mapping):
            cal = cand_cal

    reasons: list[str] = []

    # 1. Ollama version check
    ollama_ver = ident.get("ollama_version") or prov.ollama_version
    ollama_ok = ollama_ver == OLLAMA_TARGET_VERSION
    if not ollama_ok:
        reasons.append(f"ollama_version_mismatch:{ollama_ver!r}!={OLLAMA_TARGET_VERSION!r}")

    # 2. GGUF SHA-256 verification
    expected_gguf = prof.expected_gguf_sha256
    observed_gguf = (
        ident.get("observed_ssh_gguf_sha256")
        or ident.get("observed_ollama_blob_sha256")
        or ident.get("expected_gguf_sha256")
    )
    gguf_identity_flag = bool(ident.get("gguf_identity_ok", False))
    gguf_ok = bool(gguf_identity_flag and observed_gguf == expected_gguf)
    if not gguf_ok:
        reasons.append(
            f"gguf_sha256_unverified_or_mismatch:expected={expected_gguf},observed={observed_gguf},ok={gguf_identity_flag}"
        )

    # 3. Modelfile SHA-256 verification
    modelfile_expected = prof.modelfile_sha256(repo_root)
    modelfile_observed = ident.get("modelfile_sha256") or prov.modelfile_sha256
    modelfile_ok = bool(modelfile_observed == modelfile_expected)
    if not modelfile_ok:
        reasons.append(
            f"modelfile_sha256_mismatch:expected={modelfile_expected},observed={modelfile_observed}"
        )

    # 4. Runtime tag digest presence
    tag_digest = ident.get("runtime_tag_digest") or prov.runtime_tag_digest
    tag_digest_ok = isinstance(tag_digest, str) and bool(tag_digest.strip())
    if not tag_digest_ok:
        reasons.append("missing_runtime_tag_digest")

    # 5. Serving context length == 65536
    serving_ctx = ident.get("serving_context_length")
    serving_ctx_ok = _is_non_neg_int(serving_ctx) and int(serving_ctx) >= prof.num_ctx
    if not serving_ctx_ok:
        reasons.append(f"serving_context_insufficient:{serving_ctx!r}<{prof.num_ctx}")

    # 6. Renderer & thinking.values check (boolean true NEVER proves named "low"!)
    actual_renderer = ident.get("actual_renderer") or named_low.get("actual_renderer")
    thinking_show = ident.get("thinking_show") if isinstance(ident.get("thinking_show"), Mapping) else {}
    raw_tvals = thinking_show.get("values")
    if raw_tvals is None:
        raw_tvals = named_low.get("show_thinking_values") or ()
    thinking_values = tuple(raw_tvals)
    # Strictly test string "low" membership (bool True is NEVER equal to "low", check isinstance str!)
    declares_named_low = any(isinstance(v, str) and v == "low" for v in thinking_values)
    boolean_only_thinking = bool(thinking_values) and all(isinstance(v, bool) for v in thinking_values)
    low_instr_rendered = bool(named_low.get("low_instruction_present_in_render", False))
    debug_render_ok = named_low.get("debug_render_http_status") == 200 and named_low.get("debug_render_error") is None
    named_low_supported = bool(
        declares_named_low
        and not boolean_only_thinking
        and bool(named_low.get("supported", False))
        and low_instr_rendered
        and debug_render_ok
    )
    if boolean_only_thinking or not declares_named_low:
        reasons.append(
            f"named_think_low_not_supported:boolean_only={boolean_only_thinking},thinking_values={list(thinking_values)!r},renderer={actual_renderer!r}"
        )
    elif not named_low_supported:
        reasons.append(
            f"named_think_low_render_unconfirmed:supported={named_low.get('supported')},low_instr={low_instr_rendered},http={named_low.get('debug_render_http_status')}"
        )

    # 7. ADR 009 post-clarification & orchestrator thinking retention
    ret_cases = orch_ret.get("cases") if isinstance(orch_ret.get("cases"), Mapping) else {}
    all_ret_passed = bool(orch_ret.get("all_cases_passed", False)) and bool(ret_cases)
    post_clar_case = ret_cases.get("post_clarification_prompt")
    if isinstance(post_clar_case, Mapping):
        post_clar_passed = bool(post_clar_case.get("passed", False)) and not bool(
            post_clar_case.get("missing_markers")
        )
    else:
        post_clar_passed = False

    adr009_compatible = bool(all_ret_passed and post_clar_passed)
    if not adr009_compatible:
        reasons.append(
            f"adr009_thinking_retention_failed:all_cases_passed={all_ret_passed},post_clarification_passed={post_clar_passed}"
        )

    # 8. Full prompt render verification (short + 57,344 boundary exact match + calibration_closed)
    cal_cases = cal.get("cases") if isinstance(cal.get("cases"), Mapping) else {}
    short_case = cal_cases.get("short") if isinstance(cal_cases.get("short"), Mapping) else {}
    b57_case = (
        cal_cases.get("boundary_ok_57344")
        if isinstance(cal_cases.get("boundary_ok_57344"), Mapping)
        else {}
    )
    short_render_ok = (
        bool(short_case.get("render_exact_match", False))
        and short_case.get("server_debug_http_status") == 200
        and short_case.get("server_debug_error") is None
    )
    b57_render_ok = (
        bool(b57_case.get("render_exact_match", False))
        and b57_case.get("server_debug_http_status") == 200
        and b57_case.get("server_debug_error") is None
    )
    full_render_verified = bool(
        bool(cal.get("calibration_closed", False))
        and short_render_ok
        and b57_render_ok
        and debug_render_ok
    )
    if not full_render_verified:
        reasons.append(
            f"full_prompt_render_unverified:calibration_closed={cal.get('calibration_closed')},short_render={short_render_ok},boundary_57344_render={b57_render_ok},named_low_render={debug_render_ok}"
        )

    compatible = (
        ollama_ok
        and gguf_ok
        and modelfile_ok
        and tag_digest_ok
        and serving_ctx_ok
        and named_low_supported
        and adr009_compatible
        and full_render_verified
    )

    return ProvenanceCompatibilityReport(
        candidate_id=prof.candidate_id,
        display_name=prof.display_name,
        model_tag=prof.model_tag,
        ollama_version=str(ollama_ver) if ollama_ver is not None else None,
        ollama_version_ok=ollama_ok,
        gguf_sha256_expected=expected_gguf,
        gguf_sha256_observed=str(observed_gguf) if observed_gguf is not None else None,
        gguf_sha256_ok=gguf_ok,
        modelfile_path=prof.modelfile_relpath,
        modelfile_sha256_expected=modelfile_expected,
        modelfile_sha256_observed=str(modelfile_observed) if modelfile_observed is not None else None,
        modelfile_sha256_ok=modelfile_ok,
        runtime_tag_digest=str(tag_digest).strip() if tag_digest_ok else None,
        tag_digest_present=tag_digest_ok,
        serving_context_length=int(serving_ctx) if _is_non_neg_int(serving_ctx) else None,
        serving_context_ok=serving_ctx_ok,
        expected_renderer=prof.renderer_name,
        actual_renderer=str(actual_renderer) if actual_renderer is not None else None,
        thinking_values=thinking_values,
        declares_named_low=declares_named_low,
        boolean_only_thinking=boolean_only_thinking,
        named_think_low_supported=named_low_supported,
        post_clarification_thinking_retained=post_clar_passed,
        all_thinking_retention_passed=all_ret_passed,
        adr009_compatible=adr009_compatible,
        full_prompt_render_verified=full_render_verified,
        compatible_for_low_mode=compatible,
        incompatibility_reasons=tuple(reasons),
        model_quality_fail_assigned=False,
        stand_report_path=source_path,
    )


def check_pair_compatibility_for_low_mode(
    report_a: ProvenanceCompatibilityReport,
    report_b: ProvenanceCompatibilityReport,
) -> PairCompatibilityVerdict:
    """Check whether BOTH candidate builds support canonical comparison in ``low`` mode (F07-T01)."""
    reasons: list[str] = []
    for rep in (report_a, report_b):
        if not rep.compatible_for_low_mode:
            for r in rep.incompatibility_reasons:
                reasons.append(f"{rep.candidate_id}:{r}")
            if not rep.incompatibility_reasons:
                reasons.append(f"{rep.candidate_id}:incompatible_for_low_mode")
    blocked = len(reasons) > 0
    return PairCompatibilityVerdict(
        comparable_in_low_mode=not blocked,
        low_mode_comparison_blocked=blocked,
        model_quality_fail_assigned=False,
        blocking_reasons=tuple(reasons),
        candidates=(report_a, report_b),
    )


# ---------------------------------------------------------------------------
# 2. Pre-Run I10 Long-Context & Boundary Verification (F07-T02)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class I10StageSummary:
    """Preserved I10 long-context observation for one input-length stage."""

    stage_name: str
    input_tokens: int | None
    server_prompt_eval_count: int | None
    server_eval_count: int | None
    vram_used_gib: float | None
    vram_total_gib: float | None
    full_vram_fit: bool | None
    chosen_action: str | None
    chosen_arguments: dict[str, Any] | None
    matches_reference_handle_and_args: bool | None
    dispatch_format_valid: bool | None
    fact_grounding: dict[str, bool]
    stopped_before_send: bool
    passed: bool | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class I10LongContextVerification:
    """F07-T02 verification of 57,344 / 57,345 boundaries, 20-handle history & long add-server."""

    candidate_id: str
    model_tag: str
    boundary_57344_exact_match: bool
    boundary_57344_no_truncation: bool
    boundary_57344_local_tokens: int | None
    boundary_57344_server_tokens: int | None
    boundary_57344_vram_used_gib: float | None
    boundary_57344_full_vram_fit: bool | None
    boundary_57345_refused_preflight: bool
    boundary_57345_sent_flag: bool | None
    boundary_57345_http_posts_sent: int | None
    boundary_verified: bool
    i10_executed: bool
    i10_reported_passed: bool | None
    history_20_present: bool
    long_add_server_present: bool
    long_add_server_passed: bool | None
    long_add_server_summary: dict[str, Any]
    stages_by_input_length: tuple[I10StageSummary, ...]
    evidence_complete: bool
    all_stages_passed: bool
    findings: tuple[str, ...]
    stand_report_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "stages_by_input_length": [s.to_dict() for s in self.stages_by_input_length],
            "findings": list(self.findings),
        }


def _extract_vram_from_stage(stage: Mapping[str, Any]) -> tuple[float | None, float | None, bool | None]:
    ps = stage.get("ollama_ps") if isinstance(stage.get("ollama_ps"), Mapping) else {}
    gp = stage.get("gpu_probe") if isinstance(stage.get("gpu_probe"), Mapping) else {}
    used = (
        round(float(ps["size_vram_bytes"]) / (1024**3), 2)
        if _is_non_neg_number(ps.get("size_vram_bytes"))
        else None
    )
    total = (
        round(float(gp["gpu_memory_total_mib"]) / 1024.0, 2)
        if _is_non_neg_number(gp.get("gpu_memory_total_mib"))
        else None
    )
    full_fit = bool(ps["full_vram_fit"]) if "full_vram_fit" in ps else None
    return used, total, full_fit


def verify_i10_long_context(
    stand_report: Path | str | Mapping[str, Any],
    *,
    candidate_id: str | None = None,
) -> I10LongContextVerification:
    """Verify F07-T02 I10 boundary (57,344 vs 57,345), 20-handle history & long add-server evidence."""
    doc, source_path = _load_json_doc(stand_report)
    if "candidates" in doc and isinstance(doc["candidates"], Mapping):
        if candidate_id is None:
            raise ValueError("candidate_id is required for combined stand_verification_report.json")
        doc = dict(doc["candidates"][candidate_id])

    cid = str(doc.get("candidate_id") or candidate_id or "unknown")
    mtag = str(doc.get("model_tag") or "unknown")
    findings: list[str] = []

    cal_raw = doc.get("calibration")
    cal: Mapping[str, Any] = cal_raw if isinstance(cal_raw, Mapping) else {}
    if not cal and isinstance(doc.get("diagnostic_probes"), Mapping):
        dp = doc["diagnostic_probes"]
        cand_cal = dp.get("calibration_and_vram_think_true") or dp.get("calibration")
        if isinstance(cand_cal, Mapping):
            cal = cand_cal
    cal_cases = cal.get("cases") if isinstance(cal.get("cases"), Mapping) else {}

    # 1. Exact 57,344 boundary check (count parity + zero truncation)
    b57 = cal_cases.get("boundary_ok_57344") if isinstance(cal_cases.get("boundary_ok_57344"), Mapping) else {}
    b57_local = int(b57["local_input_tokens"]) if _is_non_neg_int(b57.get("local_input_tokens")) else None
    b57_server = (
        int(b57["server_prompt_eval_count"])
        if _is_non_neg_int(b57.get("server_prompt_eval_count"))
        else None
    )
    b57_exact = bool(
        b57_local == I10_BOUNDARY_OK_TOKENS
        and b57_server == I10_BOUNDARY_OK_TOKENS
        and b57.get("token_count_delta") == 0
        and b57.get("token_count_match") is True
        and b57.get("render_exact_match") is True
    )
    b57_no_trunc = b57.get("truncate_flag") is False
    b57_vram_used, _b57_vram_tot, b57_full_fit = _extract_vram_from_stage(b57)

    if not b57_exact:
        findings.append(
            f"boundary_57344_mismatch:local={b57_local},server={b57_server},render={b57.get('render_exact_match')}"
        )
    if not b57_no_trunc:
        findings.append(f"boundary_57344_truncation_not_disabled:truncate_flag={b57.get('truncate_flag')!r}")

    # 2. Exact 57,345 overflow preflight refusal (sent=false, http_posts_sent=0)
    b57_over = (
        cal_cases.get("boundary_overflow_57345")
        if isinstance(cal_cases.get("boundary_overflow_57345"), Mapping)
        else {}
    )
    j_pre = (
        b57_over.get("journal_preflight_payload")
        if isinstance(b57_over.get("journal_preflight_payload"), Mapping)
        else {}
    )
    outcome_over = b57_over.get("outcome") if isinstance(b57_over.get("outcome"), Mapping) else {}
    over_sent_flag = j_pre.get("sent") if isinstance(j_pre.get("sent"), bool) else None
    over_posts = (
        int(b57_over["http_posts_sent"])
        if _is_non_neg_int(b57_over.get("http_posts_sent"))
        else None
    )
    b57_over_ok = bool(
        b57_over.get("local_input_tokens") == I10_BOUNDARY_OVERFLOW_TOKENS
        and over_sent_flag is False
        and over_posts == 0
        and outcome_over.get("type") == "NotSent"
        and outcome_over.get("attempts_sent") == 0
        and b57_over.get("passed") is True
    )
    if not b57_over_ok:
        findings.append(
            f"boundary_57345_preflight_not_proven:tokens={b57_over.get('local_input_tokens')},sent={over_sent_flag},http_posts={over_posts}"
        )

    boundary_verified = b57_exact and b57_no_trunc and b57_over_ok

    # 3. I10 local-agent long context (up to 20-handle history) & long add-server
    i10 = doc.get("i10") if isinstance(doc.get("i10"), Mapping) else {}
    i10_exec = bool(i10.get("executed", False))
    i10_reported_passed = bool(i10["passed"]) if isinstance(i10.get("passed"), bool) else None

    lac = (
        i10.get("local_agent_long_context")
        if isinstance(i10.get("local_agent_long_context"), Mapping)
        else {}
    )
    raw_stages = lac.get("stages") if isinstance(lac.get("stages"), Mapping) else {}
    stage_summaries: list[I10StageSummary] = []
    for sname, sdata in raw_stages.items():
        if not isinstance(sdata, Mapping):
            continue
        meas = sdata.get("measurement") if isinstance(sdata.get("measurement"), Mapping) else {}
        in_tok = (
            int(meas["local_input_tokens"])
            if _is_non_neg_int(meas.get("local_input_tokens"))
            else (int(sdata["local_input_tokens"]) if _is_non_neg_int(sdata.get("local_input_tokens")) else None)
        )
        srv_in = (
            int(meas["server_prompt_eval_count"])
            if _is_non_neg_int(meas.get("server_prompt_eval_count"))
            else None
        )
        srv_out = (
            int(meas["server_eval_count"])
            if _is_non_neg_int(meas.get("server_eval_count"))
            else None
        )
        v_used, v_tot, v_fit = _extract_vram_from_stage(sdata)
        chosen = sdata.get("chosen_handle") or sdata.get("chosen_action")
        args_raw = sdata.get("chosen_arguments")
        args_dict = dict(args_raw) if isinstance(args_raw, Mapping) else None
        fg_raw = sdata.get("fact_grounding")
        fg = {str(k): bool(v) for k, v in fg_raw.items()} if isinstance(fg_raw, Mapping) else {}
        s_passed = bool(sdata["passed"]) if isinstance(sdata.get("passed"), bool) else None
        if s_passed is None and sdata.get("stopped_before_send") is True:
            s_passed = meas.get("outcome_type") == "NotSent"
        elif s_passed is None and isinstance(sdata.get("matches_reference_handle_and_args"), bool):
            s_passed = bool(
                sdata["matches_reference_handle_and_args"]
                and sdata.get("dispatch_format_valid", True)
            )
        stage_summaries.append(
            I10StageSummary(
                stage_name=str(sname),
                input_tokens=in_tok,
                server_prompt_eval_count=srv_in,
                server_eval_count=srv_out,
                vram_used_gib=v_used,
                vram_total_gib=v_tot,
                full_vram_fit=v_fit,
                chosen_action=str(chosen) if chosen is not None else None,
                chosen_arguments=args_dict,
                matches_reference_handle_and_args=(
                    bool(sdata["matches_reference_handle_and_args"])
                    if isinstance(sdata.get("matches_reference_handle_and_args"), bool)
                    else None
                ),
                dispatch_format_valid=(
                    bool(sdata["dispatch_format_valid"])
                    if isinstance(sdata.get("dispatch_format_valid"), bool)
                    else None
                ),
                fact_grounding=fg,
                stopped_before_send=bool(sdata.get("stopped_before_send", False)),
                passed=s_passed,
            )
        )
        if s_passed is False:
            findings.append(
                f"i10_stage_failed:{sname}:input_tokens={in_tok},format_valid={sdata.get('dispatch_format_valid')},first_problem={sdata.get('first_problem_code')}"
            )

    stage_summaries.sort(key=lambda s: (s.input_tokens is None, s.input_tokens or 0, s.stage_name))
    history_20_present = "full_accumulation_20" in raw_stages

    las = i10.get("long_add_server") if isinstance(i10.get("long_add_server"), Mapping) else {}
    las_present = bool(las)
    las_passed = bool(las["passed"]) if isinstance(las.get("passed"), bool) else None
    iso_audits = las.get("curator_isolation_audits") if isinstance(las.get("curator_isolation_audits"), list) else []
    iso_all_ok = bool(iso_audits) and all(
        isinstance(a, Mapping) and bool(a.get("isolation_passed")) for a in iso_audits
    )
    insp_turns = las.get("inspector_turns") if isinstance(las.get("inspector_turns"), list) else []
    cur_turns = las.get("curator_turns") if isinstance(las.get("curator_turns"), list) else []
    las_max_in_tok = 0
    las_vram_used: float | None = None
    las_full_fit: bool | None = None
    for turn_rec in (*insp_turns, *cur_turns):
        if not isinstance(turn_rec, Mapping):
            continue
        meas = turn_rec.get("measurement") if isinstance(turn_rec.get("measurement"), Mapping) else {}
        tok = meas.get("local_input_tokens") or turn_rec.get("local_input_tokens")
        if _is_non_neg_int(tok):
            las_max_in_tok = max(las_max_in_tok, int(tok))
        vu, _vt, vf = _extract_vram_from_stage(turn_rec)
        if vu is not None:
            las_vram_used = max(las_vram_used, vu) if las_vram_used is not None else vu
        if vf is not None:
            las_full_fit = vf if las_full_fit is None else (las_full_fit and vf)

    long_add_summary: dict[str, Any] = {
        "present": las_present,
        "passed": las_passed,
        "inspector_handoff_done": bool(las.get("inspector_handoff_done", False)),
        "curator_remark_applied": bool(las.get("curator_remark_applied", False)),
        "curator_revised_card_ok": bool(las.get("curator_revised_card_ok", False)),
        "curator_isolation_all_passed": iso_all_ok,
        "inspector_turns_count": len(insp_turns),
        "curator_turns_count": len(cur_turns),
        "max_input_tokens": las_max_in_tok if las_max_in_tok > 0 else None,
        "vram_used_gib": las_vram_used if las_vram_used is not None else b57_vram_used,
        "full_vram_fit": las_full_fit if las_full_fit is not None else b57_full_fit,
    }
    if not i10_exec:
        findings.append("i10_not_executed")
    if i10_exec and not history_20_present:
        findings.append("i10_missing_20_handle_history_stage")
    if i10_exec and not las_present:
        findings.append("i10_missing_long_add_server_stage")

    evidence_complete = bool(boundary_verified and i10_exec and history_20_present and las_present)
    all_stages_passed = bool(
        evidence_complete
        and all(s.passed is True for s in stage_summaries)
        and las_passed is True
    )

    return I10LongContextVerification(
        candidate_id=cid,
        model_tag=mtag,
        boundary_57344_exact_match=b57_exact,
        boundary_57344_no_truncation=b57_no_trunc,
        boundary_57344_local_tokens=b57_local,
        boundary_57344_server_tokens=b57_server,
        boundary_57344_vram_used_gib=b57_vram_used,
        boundary_57344_full_vram_fit=b57_full_fit,
        boundary_57345_refused_preflight=b57_over_ok,
        boundary_57345_sent_flag=over_sent_flag,
        boundary_57345_http_posts_sent=over_posts,
        boundary_verified=boundary_verified,
        i10_executed=i10_exec,
        i10_reported_passed=i10_reported_passed,
        history_20_present=history_20_present,
        long_add_server_present=las_present,
        long_add_server_passed=las_passed,
        long_add_server_summary=long_add_summary,
        stages_by_input_length=tuple(stage_summaries),
        evidence_complete=evidence_complete,
        all_stages_passed=all_stages_passed,
        findings=tuple(findings),
        stand_report_path=source_path,
    )


# ---------------------------------------------------------------------------
# 3. Single-Digest Series Integrity Guard (F07-T03)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SeriesDigestIntegrityResult:
    """Verification that a single evaluation cycle contains strictly one model build digest."""

    run_id: str
    valid: bool
    merge_allowed: bool
    expected_digest: str | None
    observed_digests: tuple[str, ...]
    violations: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "valid": self.valid,
            "merge_allowed": self.merge_allowed,
            "expected_digest": self.expected_digest,
            "observed_digests": list(self.observed_digests),
            "violations": list(self.violations),
        }


def check_single_digest_series_integrity(
    run_dir_or_cycle: Path | str | EvalCycleData,
) -> SeriesDigestIntegrityResult:
    """Verify no observation mixes different model tag digests or build hashes inside one series."""
    cycle = (
        run_dir_or_cycle
        if isinstance(run_dir_or_cycle, EvalCycleData)
        else load_eval_cycle(run_dir_or_cycle)
    )
    i_report = validate_series_integrity(cycle)
    manifest_model = cycle.manifest.get("model") if isinstance(cycle.manifest.get("model"), Mapping) else {}
    expected_digest = (
        str(manifest_model.get("runtime_tag_digest") or manifest_model.get("digest") or "").strip() or None
    )

    observed_digests: set[str] = set()
    if expected_digest:
        observed_digests.add(expected_digest)

    for rec in cycle.observations:
        if rec.get("is_scripted_model"):
            continue
        obs_model = rec.get("model") if isinstance(rec.get("model"), Mapping) else {}
        for d in (
            obs_model.get("runtime_tag_digest"),
            obs_model.get("digest"),
            rec.get("runtime_tag_digest"),
            rec.get("digest"),
        ):
            if isinstance(d, str) and d.strip():
                observed_digests.add(d.strip())
        for ev in rec.get("new_events") or rec.get("events") or ():
            if not isinstance(ev, Mapping) or ev.get("is_fixture"):
                continue
            payload = ev.get("payload") if isinstance(ev.get("payload"), Mapping) else {}
            for d in (
                payload.get("runtime_tag_digest"),
                payload.get("digest"),
                ev.get("runtime_tag_digest"),
            ):
                if isinstance(d, str) and d.strip():
                    observed_digests.add(d.strip())

    violations = [v.to_dict() for v in i_report.violations]
    if len(observed_digests) > 1 and not any(v.get("field") == "runtime_tag_digest" for v in violations):
        violations.append(
            {
                "field": "runtime_tag_digest",
                "expected": expected_digest,
                "observed": sorted(observed_digests),
                "location": f"series:{cycle.run_id}",
            }
        )

    valid = i_report.series_valid and len(observed_digests) <= 1 and len(violations) == 0
    return SeriesDigestIntegrityResult(
        run_id=cycle.run_id,
        valid=valid,
        merge_allowed=valid,
        expected_digest=expected_digest,
        observed_digests=tuple(sorted(observed_digests)),
        violations=tuple(violations),
    )


# ---------------------------------------------------------------------------
# 4. Hardware GPU Sampler Hook (Aligned with Group I stackhand.inference.gpu_sampler)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GpuIntervalSample:
    """Structural mirror of Group I's ``GpuIntervalMeasurement`` for offline & live runs."""

    source: str
    start_monotonic_ns: int
    end_monotonic_ns: int
    wall_ns: int
    active_gpu_time_ns: int | None
    util_weighted_gpu_time_ns: int | None = None
    sample_count: int = 0
    active_sample_count: int = 0
    mean_util_pct: float | None = None
    peak_util_pct: float | None = None
    peak_vram_mib: int | None = None
    complete: bool = True
    missing_reason: str | None = None

    @property
    def active_gpu_seconds(self) -> float | None:
        if not self.complete or self.active_gpu_time_ns is None:
            return None
        return float(self.active_gpu_time_ns) / 1e9

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "active_gpu_seconds": self.active_gpu_seconds,
        }


@runtime_checkable
class GpuSamplerProtocol(Protocol):
    """Structural protocol identical to Group I's ``stackhand.inference.GpuSamplerProtocol``."""

    def measure_interval(self, start_monotonic_ns: int, end_monotonic_ns: int) -> Any: ...


class StaticFakeGpuSampler:
    """Deterministic offline GPU sampler implementing ``GpuSamplerProtocol`` for Stage 1 tests."""

    def __init__(
        self,
        *,
        active_gpu_time_ns: int | None = 2_500_000_000,
        source: str = "nvidia_smi_l40_100ms",
        complete: bool = True,
        missing_reason: str | None = None,
        peak_vram_mib: int | None = 30957,
        per_call_ns: Sequence[int | None] | None = None,
    ) -> None:
        self._active_gpu_time_ns = active_gpu_time_ns
        self._source = source
        self._complete = complete
        self._missing_reason = missing_reason
        self._peak_vram_mib = peak_vram_mib
        self._queue = list(per_call_ns) if per_call_ns is not None else None
        self.calls: list[tuple[int, int]] = []

    @property
    def source(self) -> str:
        return self._source

    def measure_interval(self, start_monotonic_ns: int, end_monotonic_ns: int) -> GpuIntervalSample:
        self.calls.append((start_monotonic_ns, end_monotonic_ns))
        wall_ns = max(0, end_monotonic_ns - start_monotonic_ns)
        if self._queue is not None:
            val = self._queue.pop(0) if self._queue else None
            is_comp = val is not None
            return GpuIntervalSample(
                source=self._source,
                start_monotonic_ns=start_monotonic_ns,
                end_monotonic_ns=end_monotonic_ns,
                wall_ns=wall_ns,
                active_gpu_time_ns=val,
                peak_vram_mib=self._peak_vram_mib,
                sample_count=max(1, int(wall_ns // 100_000_000)) if is_comp else 0,
                active_sample_count=max(1, int((val or 0) // 100_000_000)) if is_comp else 0,
                complete=is_comp,
                missing_reason=None if is_comp else (self._missing_reason or "gpu_sampler_gap"),
            )
        is_comp = bool(self._complete and self._active_gpu_time_ns is not None)
        return GpuIntervalSample(
            source=self._source,
            start_monotonic_ns=start_monotonic_ns,
            end_monotonic_ns=end_monotonic_ns,
            wall_ns=wall_ns,
            active_gpu_time_ns=self._active_gpu_time_ns if is_comp else None,
            peak_vram_mib=self._peak_vram_mib,
            sample_count=10 if is_comp else 0,
            active_sample_count=10 if is_comp else 0,
            complete=is_comp,
            missing_reason=None if is_comp else (self._missing_reason or "missing_measured_gpu_time"),
        )


@dataclass(frozen=True)
class GpuCallMeasurement:
    """Normalized measured-only GPU occupancy & RD-003 cost record for one unit/call."""

    gpu_time_ns: int | None
    gpu_seconds: float | None
    gpu_cost_usd: float | None
    gpu_measurement_source: str | None
    gpu_time_status: GpuTimeStatus
    hourly_rate_usd: float | None
    peak_vram_mib: int | None = None
    missing_reason: str | None = None
    gpu_source: str | None = None
    gpu_sample_count: int | None = None
    gpu_complete: bool | None = None
    gpu_missing_reason: str | None = None
    active_gpu_time_ns: int | None = None
    util_weighted_gpu_time_ns: int | None = None
    gpu_rate_usd_per_hour: float | None = None
    gpu_rate_source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def discover_hardware_gpu_sampler() -> tuple[type[Any] | None, str | None]:
    """Runtime-discover Group I's ``HardwareGpuSampler`` & ``GPU_MEASUREMENT_SOURCE`` when merged."""
    import stackhand.inference as inf_pkg

    sampler_cls = getattr(inf_pkg, "HardwareGpuSampler", None)
    source_const = getattr(inf_pkg, "GPU_MEASUREMENT_SOURCE", None)
    return sampler_cls, (str(source_const) if isinstance(source_const, str) else None)


def turn_runner_supports_gpu_sampler() -> bool:
    """Return True once Group I's ``TurnRunner.__init__`` accepts ``gpu_sampler``."""
    sig = inspect.signature(TurnRunner.__init__)
    return "gpu_sampler" in sig.parameters


def create_turn_runner_with_optional_gpu_sampler(
    attempt_client: Any,
    context_gate: Any,
    *,
    gpu_sampler: GpuSamplerProtocol | None = None,
    gpu_rate_usd_per_hour: float | None = None,
    gpu_rate_source: str | None = None,
    **kwargs: Any,
) -> TurnRunner:
    """Instantiate ``TurnRunner`` forwarding ``gpu_sampler`` & GPU rate provenance when supported."""
    tr_params = inspect.signature(TurnRunner.__init__).parameters
    call_kwargs = dict(kwargs)
    if gpu_sampler is not None and "gpu_sampler" in tr_params:
        call_kwargs["gpu_sampler"] = gpu_sampler
    if gpu_rate_usd_per_hour is not None and "gpu_rate_usd_per_hour" in tr_params:
        call_kwargs["gpu_rate_usd_per_hour"] = gpu_rate_usd_per_hour
    if gpu_rate_source is not None and "gpu_rate_source" in tr_params:
        call_kwargs["gpu_rate_source"] = gpu_rate_source
    return TurnRunner(attempt_client, context_gate, **call_kwargs)


def _normalize_interval_result(
    raw: Any,
    *,
    hourly_rate_usd: float | None,
) -> GpuCallMeasurement:
    """Convert any ``GpuIntervalMeasurement``-shaped object or mapping into ``GpuCallMeasurement``.

    Enforces F07-T08: NEVER substitutes wall_ns / client elapsed when ``complete`` is False or
    ``active_gpu_time_ns`` is absent!
    """
    if raw is None:
        return GpuCallMeasurement(
            gpu_time_ns=None,
            gpu_seconds=None,
            gpu_cost_usd=None,
            gpu_measurement_source=None,
            gpu_time_status="unknown",
            hourly_rate_usd=hourly_rate_usd,
            missing_reason="gpu_sampler_not_attached",
            gpu_complete=False,
            gpu_missing_reason="gpu_sampler_not_attached",
            gpu_rate_usd_per_hour=hourly_rate_usd,
            gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
        )

    if isinstance(raw, Mapping):
        complete = bool(raw.get("complete", False))
        active_ns = raw.get("active_gpu_time_ns")
        active_s = raw.get("active_gpu_seconds")
        source = raw.get("source") or raw.get("gpu_measurement_source") or raw.get("gpu_source")
        peak_vram = raw.get("peak_vram_mib")
        miss = raw.get("missing_reason") or raw.get("gpu_missing_reason")
        sample_count = raw.get("sample_count", raw.get("gpu_sample_count"))
        util_weighted_ns = raw.get("util_weighted_gpu_time_ns")
    else:
        complete = bool(getattr(raw, "complete", False))
        active_ns = getattr(raw, "active_gpu_time_ns", None)
        active_s = getattr(raw, "active_gpu_seconds", None)
        source = getattr(raw, "source", None)
        peak_vram = getattr(raw, "peak_vram_mib", None)
        miss = getattr(raw, "missing_reason", None)
        sample_count = getattr(raw, "sample_count", None)
        util_weighted_ns = getattr(raw, "util_weighted_gpu_time_ns", None)

    if not complete or (not _is_non_neg_int(active_ns) and not _is_non_neg_number(active_s)):
        miss_str = str(miss or "incomplete_gpu_interval_measurement")
        src_opt = str(source) if isinstance(source, str) and source else None
        return GpuCallMeasurement(
            gpu_time_ns=None,
            gpu_seconds=None,
            gpu_cost_usd=None,
            gpu_measurement_source=src_opt,
            gpu_time_status="unknown",
            hourly_rate_usd=hourly_rate_usd,
            peak_vram_mib=int(peak_vram) if _is_non_neg_int(peak_vram) else None,
            missing_reason=miss_str,
            gpu_source=src_opt,
            gpu_sample_count=int(sample_count) if _is_non_neg_int(sample_count) else None,
            gpu_complete=False,
            gpu_missing_reason=miss_str,
            active_gpu_time_ns=None,
            util_weighted_gpu_time_ns=int(util_weighted_ns) if _is_non_neg_int(util_weighted_ns) else None,
            gpu_rate_usd_per_hour=hourly_rate_usd,
            gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
        )

    gpu_ns = int(active_ns) if _is_non_neg_int(active_ns) else round(float(active_s) * 1e9)
    gpu_s = float(gpu_ns) / 1e9
    src_str = str(source) if isinstance(source, str) and source.strip() else "measured_gpu_sampler"
    cost_rep = compute_gpu_cost(
        [
            GpuMeasurementObservation(
                key="call",
                gpu_seconds=gpu_s,
                gpu_measurement_source=src_str,
            )
        ],
        hourly_rate_usd=hourly_rate_usd,
        currency=DEFAULT_GPU_RATE_CURRENCY,
        rate_source=DEFAULT_GPU_RATE_SOURCE,
    )
    return GpuCallMeasurement(
        gpu_time_ns=gpu_ns,
        gpu_seconds=gpu_s,
        gpu_cost_usd=cost_rep.total_cost_usd,
        gpu_measurement_source=src_str,
        gpu_time_status="measured",
        hourly_rate_usd=hourly_rate_usd,
        peak_vram_mib=int(peak_vram) if _is_non_neg_int(peak_vram) else None,
        missing_reason=None,
        gpu_source=src_str,
        gpu_sample_count=int(sample_count) if _is_non_neg_int(sample_count) else None,
        gpu_complete=True,
        gpu_missing_reason=None,
        active_gpu_time_ns=gpu_ns,
        util_weighted_gpu_time_ns=int(util_weighted_ns) if _is_non_neg_int(util_weighted_ns) else None,
        gpu_rate_usd_per_hour=hourly_rate_usd,
        gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
    )


class GpuSamplerHook:
    """Adapter bridging Group I's ``GpuSamplerProtocol`` into E17 orchestration and events."""

    def __init__(
        self,
        sampler: GpuSamplerProtocol | None = None,
        *,
        hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
        clock_ns: Callable[[], int] = monotonic_ns,
    ) -> None:
        self.sampler = sampler
        self.hourly_rate_usd = hourly_rate_usd
        self._clock_ns = clock_ns

    @property
    def attached(self) -> bool:
        return self.sampler is not None

    def make_turn_runner(self, attempt_client: Any, context_gate: Any, **kwargs: Any) -> TurnRunner:
        """Build a ``TurnRunner`` forwarding ``gpu_sampler`` automatically once I11 merges."""
        return create_turn_runner_with_optional_gpu_sampler(
            attempt_client,
            context_gate,
            gpu_sampler=self.sampler,
            **kwargs,
        )

    @contextlib.contextmanager
    def measure_interval_context(self) -> Iterator[list[GpuCallMeasurement]]:
        """Measure one inference interval; yields a single-element box populated on exit."""
        box: list[GpuCallMeasurement] = []
        t0 = self._clock_ns()
        try:
            yield box
        finally:
            t1 = self._clock_ns()
            if self.sampler is None:
                box.append(
                    GpuCallMeasurement(
                        gpu_time_ns=None,
                        gpu_seconds=None,
                        gpu_cost_usd=None,
                        gpu_measurement_source=None,
                        gpu_time_status="unknown",
                        hourly_rate_usd=self.hourly_rate_usd,
                        missing_reason="gpu_sampler_not_attached",
                    )
                )
            else:
                raw = self.sampler.measure_interval(t0, t1)
                box.append(_normalize_interval_result(raw, hourly_rate_usd=self.hourly_rate_usd))

    def enrich_model_events(
        self,
        events: Sequence[Mapping[str, Any]],
        interval_measurement: GpuCallMeasurement | None,
    ) -> tuple[list[dict[str, Any]], GpuCallMeasurement]:
        """Extract native ``gpu_ns`` from ``model.finished`` events or apply measured interval fallback.

        Strictly preserves F07-T08: client ``elapsed_ns`` is NEVER copied into ``gpu_ns``.
        """
        out_events = [dict(ev) for ev in events]
        native_ns_list: list[int] = []
        native_sources: set[str] = set()
        native_missing_reasons: list[str] = []
        has_explicit_native_incomplete = False
        candidate_finished_indices: list[int] = []
        sampler_src = getattr(self.sampler, "source", None)
        if not isinstance(sampler_src, str) or not sampler_src.strip():
            _, discovered_src = discover_hardware_gpu_sampler()
            sampler_src = discovered_src if self.sampler is not None else None
        default_native_src = str(sampler_src) if sampler_src else "measured_gpu_ns"

        for idx, ev in enumerate(out_events):
            if ev.get("kind") != "model.finished" or ev.get("is_fixture"):
                continue
            candidate_finished_indices.append(idx)
            payload = dict(ev.get("payload") or {}) if isinstance(ev.get("payload"), Mapping) else {}
            if payload.get("gpu_complete") is False:
                miss_raw = payload.get("gpu_missing_reason") or payload.get("missing_reason")
                miss_val = str(miss_raw).strip() if isinstance(miss_raw, str) and miss_raw.strip() else None
                if miss_val is not None:
                    native_missing_reasons.append(miss_val)
                if miss_val != "sampler_not_configured":
                    has_explicit_native_incomplete = True
                continue
            if _is_non_neg_int(payload.get("active_gpu_time_ns")):
                gns: int | None = int(payload["active_gpu_time_ns"])
            elif _is_non_neg_int(payload.get("gpu_time_ns")):
                gns = int(payload["gpu_time_ns"])
            elif _is_non_neg_int(payload.get("gpu_ns")):
                gns = int(payload["gpu_ns"])
            else:
                gns = None
            if gns is not None:
                native_ns_list.append(gns)
                src = str(
                    payload.get("gpu_time_source")
                    or payload.get("gpu_measurement_source")
                    or payload.get("gpu_source")
                    or default_native_src
                )
                payload["gpu_time_source"] = src
                payload["gpu_measurement_source"] = src
                ev["payload"] = payload
                out_events[idx] = ev
                native_sources.add(src)

        # Case 1: Native TurnRunner gpu_sampler already stamped EVERY candidate model.finished event!
        if candidate_finished_indices and len(native_ns_list) == len(candidate_finished_indices):
            total_ns = sum(native_ns_list)
            src = next(iter(native_sources)) if len(native_sources) == 1 else None
            total_s = total_ns / 1e9
            total_samples = 0
            has_samples = False
            total_util_ns = 0
            has_util = False
            rate_sources: set[str] = set()
            for idx in candidate_finished_indices:
                p_i = out_events[idx].get("payload") or {}
                if _is_non_neg_int(p_i.get("gpu_sample_count")):
                    total_samples += int(p_i["gpu_sample_count"])
                    has_samples = True
                if _is_non_neg_int(p_i.get("util_weighted_gpu_time_ns")):
                    total_util_ns += int(p_i["util_weighted_gpu_time_ns"])
                    has_util = True
                if isinstance(p_i.get("gpu_rate_source"), str) and p_i["gpu_rate_source"].strip():
                    rate_sources.add(str(p_i["gpu_rate_source"]).strip())
            cost_rep = compute_gpu_cost(
                [
                    GpuMeasurementObservation(
                        key="unit",
                        gpu_seconds=total_s,
                        gpu_measurement_source=src or "measured_gpu_ns",
                    )
                ],
                hourly_rate_usd=self.hourly_rate_usd,
            )
            eff_rate_src = next(iter(rate_sources)) if len(rate_sources) == 1 else DEFAULT_GPU_RATE_SOURCE
            return out_events, GpuCallMeasurement(
                gpu_time_ns=total_ns,
                gpu_seconds=total_s,
                gpu_cost_usd=cost_rep.total_cost_usd,
                gpu_measurement_source=src,
                gpu_time_status="measured" if len(native_sources) <= 1 else "unknown",
                hourly_rate_usd=self.hourly_rate_usd,
                missing_reason=None if len(native_sources) <= 1 else "mixed_gpu_sources",
                gpu_source=src,
                gpu_sample_count=total_samples if has_samples else None,
                gpu_complete=(len(native_sources) <= 1),
                gpu_missing_reason=None if len(native_sources) <= 1 else "mixed_gpu_sources",
                active_gpu_time_ns=total_ns if len(native_sources) <= 1 else None,
                util_weighted_gpu_time_ns=total_util_ns if has_util else None,
                gpu_rate_usd_per_hour=self.hourly_rate_usd,
                gpu_rate_source=eff_rate_src,
            )

        # Case 2: Fallback interval measurement from GpuSamplerHook (e.g. offline on main@b11bd0e).
        # Never overwrite an explicit native sampler failure (gpu_complete=False with reason != sampler_not_configured).
        if (
            not has_explicit_native_incomplete
            and interval_measurement is not None
            and interval_measurement.gpu_time_status == "measured"
            and interval_measurement.gpu_time_ns is not None
            and candidate_finished_indices
        ):
            n_calls = len(candidate_finished_indices)
            base_share = interval_measurement.gpu_time_ns // n_calls
            rem = interval_measurement.gpu_time_ns % n_calls
            for pos, idx in enumerate(candidate_finished_indices):
                ev = out_events[idx]
                payload = dict(ev.get("payload") or {}) if isinstance(ev.get("payload"), Mapping) else {}
                share_ns = base_share + (1 if pos == 0 else 0) * rem
                payload["gpu_ns"] = share_ns
                payload["gpu_time_ns"] = share_ns
                payload["active_gpu_time_ns"] = share_ns
                payload["gpu_time_source"] = interval_measurement.gpu_measurement_source
                payload["gpu_measurement_source"] = interval_measurement.gpu_measurement_source
                payload["gpu_source"] = interval_measurement.gpu_source or interval_measurement.gpu_measurement_source
                payload["gpu_complete"] = True
                payload["gpu_missing_reason"] = None
                if interval_measurement.gpu_sample_count is not None and payload.get("gpu_sample_count") is None:
                    payload["gpu_sample_count"] = interval_measurement.gpu_sample_count
                if self.hourly_rate_usd is not None:
                    payload.setdefault("gpu_rate_usd_per_hour", self.hourly_rate_usd)
                    payload.setdefault("gpu_rate_source", DEFAULT_GPU_RATE_SOURCE)
                ev["payload"] = payload
                out_events[idx] = ev
            return out_events, interval_measurement

        # Case 3: No measured hardware GPU time available -> strictly unknown (NEVER elapsed_ns!)
        miss_r = (
            native_missing_reasons[0]
            if has_explicit_native_incomplete and native_missing_reasons
            else (
                interval_measurement.missing_reason
                if interval_measurement is not None and interval_measurement.missing_reason
                else (native_missing_reasons[0] if native_missing_reasons else "gpu_sampler_not_attached")
            )
        )
        return out_events, GpuCallMeasurement(
            gpu_time_ns=None,
            gpu_seconds=None,
            gpu_cost_usd=None,
            gpu_measurement_source=None,
            gpu_time_status="unknown",
            hourly_rate_usd=self.hourly_rate_usd,
            missing_reason=miss_r,
            gpu_source=None,
            gpu_sample_count=interval_measurement.gpu_sample_count if interval_measurement is not None else None,
            gpu_complete=False,
            gpu_missing_reason=miss_r,
            active_gpu_time_ns=None,
            util_weighted_gpu_time_ns=None,
            gpu_rate_usd_per_hour=self.hourly_rate_usd,
            gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
        )


# ---------------------------------------------------------------------------
# 5. Admitted Program-Minimum Scope & Execution Order (Invariants #1-#3)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BaselineExecutionItem:
    """Single scheduled ``(test_id, variant, repeat)`` unit in an E17 baseline cycle."""

    stage: ExecutionStage
    order_index: int
    test_id: str
    test_hash: str
    variant: str
    repeat: int
    seed: int
    kind: Literal["e2e", "node-isolate", "chain"]
    stand: StandName | None
    role: str | None
    metrics: tuple[str, ...]
    diagnostic_metrics: tuple[str, ...]

    @property
    def unit_key(self) -> tuple[str, str, int]:
        return (self.test_id, self.variant, self.repeat)

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "metrics": list(self.metrics),
            "diagnostic_metrics": list(self.diagnostic_metrics),
        }


@dataclass(frozen=True)
class BaselineCyclePlan:
    """Deterministic E17 Program-Minimum v0.5 scope, order, exclusions & seeds."""

    dataset_version: str
    dataset_hash: str
    planned_repeats: int
    repeat_list: tuple[int, ...]
    minimum_active_leaves: int
    minimum_active_variants: int
    node_isolate_variants: int
    e2e_variants: int
    add_server_e2e_variants: int
    working_e2e_variants: int
    chain_leaves: int
    chain_variants: int
    excluded_variants: tuple[dict[str, Any], ...]
    stage_order: tuple[ExecutionStage, ...]
    items: tuple[BaselineExecutionItem, ...]
    slice_name: str | None = None
    repeat_schedule: RepeatScheduleMode = DEFAULT_REPEAT_SCHEDULE
    repeat_schedule_version: str = REPEAT_SCHEDULE_VERSION
    repeat_schedule_hash: str = ""
    promoted_to_3x: tuple[str, ...] = ()
    repeats_by_test_id: dict[str, int] = field(default_factory=dict)
    planned_runs_by_repeat: dict[str, int] = field(default_factory=dict)
    planned_units_total: int = 0

    def schedule_spec(self) -> RepeatScheduleSpec:
        return RepeatScheduleSpec(
            repeat_schedule=self.repeat_schedule,
            repeat_schedule_version=self.repeat_schedule_version,
            repeat_schedule_hash=self.repeat_schedule_hash,
            promoted_to_3x=self.promoted_to_3x,
            repeats_by_test_id=dict(self.repeats_by_test_id),
            planned_runs_by_repeat=dict(self.planned_runs_by_repeat),
            planned_units_total=int(self.planned_units_total),
        )

    def to_dict(self) -> dict[str, Any]:
        selected_leaf_ids = sorted({it.test_id for it in self.items})
        selected_variant_pairs = sorted({(it.test_id, it.variant) for it in self.items})
        test_hashes = {it.test_id: it.test_hash for it in self.items if it.test_hash}
        sched_fields = self.schedule_spec().to_manifest_fields(
            test_hashes=test_hashes,
            escape_secret_keys=True,
        )
        out: dict[str, Any] = {
            "dataset_version": self.dataset_version,
            "dataset_hash": self.dataset_hash,
            "planned_repeats": self.planned_repeats,
            "repeat_list": list(self.repeat_list),
            **sched_fields,
            "minimum_active_leaves": self.minimum_active_leaves,
            "minimum_active_variants": self.minimum_active_variants,
            "node_isolate_variants": self.node_isolate_variants,
            "e2e_variants": self.e2e_variants,
            "add_server_e2e_variants": self.add_server_e2e_variants,
            "working_e2e_variants": self.working_e2e_variants,
            "chain_leaves": self.chain_leaves,
            "chain_variants": self.chain_variants,
            "excluded_variants": list(self.excluded_variants),
            "stage_order": list(self.stage_order),
            "total_scheduled_items": len(self.items),
            "selected_leaves_count": len(selected_leaf_ids),
            "selected_variants_count": len(selected_variant_pairs),
            "items": [it.to_dict() for it in self.items],
        }
        if self.slice_name is not None:
            out["slice_name"] = self.slice_name
            out["coverage_status"] = "partial"
        return out


def _classify_stand_for_leaf(test_id: str, kind: str) -> StandName | None:
    if kind == "node-isolate":
        return None
    if is_holdout_test_id(test_id):
        return classify_holdout_stand(test_id)
    if test_id.startswith("init/"):
        return "I"
    if "n-server-cafe" in test_id:
        return "K"
    if "too-many-servers" in test_id:
        return "K-20"
    return "M"


def _classify_stage_for_leaf(test_id: str, kind: str) -> ExecutionStage:
    if kind == "chain":
        return "chains"
    if kind == "node-isolate":
        return "node_isolate"
    if is_holdout_test_id(test_id):
        return classify_holdout_stage(test_id)
    if test_id.startswith("init/e2e/"):
        return "add_server_e2e"
    return "working_e2e"


def resolve_holdout_cycle_inputs(
    *,
    split: str | None = "main",
    tests_dir: Path | str = Path("tests"),
    holdout_tests_dir: Path | str | None = None,
    open_tests_dir: Path | str = Path("tests"),
    custom_repeats_by_test_id: Mapping[str, int] | Path | str | None = None,
    registry_version: str | None = None,
) -> tuple[
    EvalSplit,
    Path,
    Mapping[str, int] | Path | str | None,
    str | None,
    HoldoutContaminationReport | None,
]:
    """Resolve effective tests dir / repeat registry and enforce fail-closed holdout decontamination.

    When ``split`` normalizes to ``'closed_holdout'``:
    - Defaults ``tests_dir`` to ``holdout_tests_dir`` (or ``tests_holdout`` if ``tests_dir`` was left at ``tests``).
    - Auto-resolves ``<eff_tests_dir>/repeats.yaml`` when ``custom_repeats_by_test_id`` is omitted.
    - Runs ``check_holdout_contamination(...)`` fail-closed BEFORE planning or sending any request!
    """
    norm_split = normalize_eval_split(split)
    if norm_split != HOLDOUT_SPLIT_CANONICAL:
        return norm_split, Path(tests_dir), custom_repeats_by_test_id, registry_version, None

    if holdout_tests_dir is not None:
        eff_tests_dir = Path(holdout_tests_dir)
    else:
        raw_td = Path(tests_dir)
        eff_tests_dir = DEFAULT_HOLDOUT_TESTS_DIR if raw_td == Path("tests") else raw_td

    eff_registry = custom_repeats_by_test_id
    if eff_registry is None:
        auto_reg = eff_tests_dir / "repeats.yaml"
        if auto_reg.is_file():
            eff_registry = auto_reg

    contam_report = check_holdout_contamination(
        eff_tests_dir,
        open_tests_dir=Path(open_tests_dir),
        custom_repeats_by_test_id=eff_registry,
    )
    if not contam_report.ok:
        raise O06PreSendValidationError(
            "Holdout decontamination gate failed (fail-closed pre-flight): "
            + "; ".join(contam_report.reasons)
        )

    eff_reg_ver = registry_version
    if eff_reg_ver is None and isinstance(eff_registry, (str, Path)):
        _, loaded_ver = load_custom_repeat_registry(eff_registry)
        eff_reg_ver = loaded_ver

    return norm_split, eff_tests_dir, eff_registry, eff_reg_ver, contam_report


def build_expected_units_by_metric_from_plan(
    plan: BaselineCyclePlan,
) -> dict[str, list[tuple[str, int, tuple[str, ...]]]]:
    """Build ``expected_units_by_metric`` mapping ``metric -> [(test_id, repeat, variants)]`` from a full plan."""
    by_metric_unit: dict[str, dict[tuple[str, int], set[str]]] = {}
    for item in plan.items:
        for m in item.metrics:
            by_metric_unit.setdefault(str(m), {}).setdefault((item.test_id, item.repeat), set()).add(item.variant)
        if item.kind == "e2e":
            by_metric_unit.setdefault("e2e", {}).setdefault((item.test_id, item.repeat), set()).add(item.variant)
            by_metric_unit.setdefault("e2e-expected-state", {}).setdefault(
                (item.test_id, item.repeat), set()
            ).add(item.variant)
    return {
        m: [
            (tid, rep, tuple(sorted(vars_set)))
            for (tid, rep), vars_set in sorted(unit_map.items())
        ]
        for m, unit_map in sorted(by_metric_unit.items())
    }


def build_baseline_cycle_plan(
    tests_dir: Path | str = Path("tests"),
    *,
    planned_repeats: int = BASELINE_PLANNED_REPEATS,
    repeat_list: Sequence[int] | None = None,
    repeat_schedule: RepeatScheduleMode = DEFAULT_REPEAT_SCHEDULE,
    promoted_to_3x: Sequence[str] = (),
    custom_repeats_by_test_id: Mapping[str, int] | Path | str | None = None,
    registry_version: str | None = None,
    stages: Sequence[ExecutionStage] | None = None,
    test_ids: Sequence[str] | None = None,
    variant_filters: Mapping[str, Sequence[str]] | None = None,
    screening_slice: ScreeningSliceAxis | None = None,
    available_handles: Iterable[str] | None = None,
    include_chains: bool = True,
) -> BaselineCyclePlan:
    """Build deterministic E17 execution plan matching admitted Program-Minimum v0.5 scope & order.

    Enforces Invariant #3 execution order within each repeat:
    1. ``add_server_e2e`` (clean Stand I hosts without Telegraf),
    2. ``working_e2e`` (Stand M/K/K-20),
    3. ``node_isolate`` (fixtures),
    4. ``chains`` (7 multi-turn chains / 8 variants, separate report).

    Supports both canonical ``RD-007`` profiles:
    - ``repeat_schedule="5x"`` (default, 1,075 runs at ``planned_repeats=5``),
    - ``repeat_schedule="3-2-1"`` (489 runs: ``R1=215, R2=199, R3=75``; up to 521
      with pre-start ``promoted_to_3x``).
    """
    if repeat_schedule not in ("5x", "3-2-1"):
        raise ValueError(
            f"repeat_schedule must be '5x' or '3-2-1', got {repeat_schedule!r}"
        )
    if not _is_non_neg_int(planned_repeats) or planned_repeats < 1:
        raise ValueError(f"planned_repeats must be a positive int, got {planned_repeats!r}")

    resolved_slice_name: str | None = None
    eff_variant_filters: dict[str, set[str]] = {
        str(k): {str(v) for v in vs}
        for k, vs in (variant_filters or {}).items()
    }
    expected_slice_specs: tuple[tuple[str, tuple[str, ...] | None], ...] = ()
    if screening_slice is not None:
        expected_slice_specs = resolve_screening_slice_spec(screening_slice)
        resolved_slice_name = screening_slice_name(screening_slice)
        slice_tids = {tid for tid, _ in expected_slice_specs}
        allowed_test_ids = (
            slice_tids & set(test_ids) if test_ids else slice_tids
        )
        for tid, req_vars in expected_slice_specs:
            if req_vars is not None:
                if tid in eff_variant_filters:
                    eff_variant_filters[tid] &= set(req_vars)
                else:
                    eff_variant_filters[tid] = set(req_vars)
        allowed_stages = (
            tuple(s for s in STAGE_EXECUTION_ORDER if s in set(stages) and s == "node_isolate")
            if stages is not None
            else ("node_isolate",)
        )
        include_chains = False
    else:
        allowed_stages = (
            tuple(s for s in STAGE_EXECUTION_ORDER if s in set(stages))
            if stages is not None
            else STAGE_EXECUTION_ORDER
        )
        allowed_test_ids = set(test_ids) if test_ids else None

    root = Path(tests_dir).resolve()
    avail = (
        frozenset(available_handles)
        if available_handles is not None
        else frozenset(IMPLEMENTED_HANDLES.keys())
    )
    denom: DenominatorReport = compute_denominators(root, available_handles=avail)
    inv_hashes = load_inventory_hashes(root)
    excluded_keys = {(ex.test_id, ex.variant) for ex in denom.excluded_variants}
    chain_variant_set = set(denom.chain_variants)

    # Enumerate active Program-Minimum (147 leaves / 207 variants) + 7 chains (8 variants),
    # or discover leaf config.yaml packages when evaluating an independent synthetic holdout tree.
    inv_path = root / "inventory.jsonl"
    if inv_path.is_file():
        inv_records = load_inventory(root)
        leaf_entries: list[tuple[str, str]] = [
            (rec.path, rec.kind) for rec in sorted(inv_records, key=lambda r: r.path)
        ]
    else:
        leaf_entries = []
        for cfg_p in sorted(root.rglob("config.yaml")):
            rel_tid = cfg_p.parent.relative_to(root).as_posix()
            pkg_probe = load_test_package(root, rel_tid, inventory_hashes=inv_hashes)
            leaf_entries.append((rel_tid, str(pkg_probe.kind or "")))

    per_stage_templates: dict[ExecutionStage, list[dict[str, Any]]] = {
        s: [] for s in STAGE_EXECUTION_ORDER
    }

    min_leaves_set: set[str] = set()
    node_iso_count = 0
    e2e_count = 0
    add_e2e_count = 0
    work_e2e_count = 0
    chain_leaves_set: set[str] = set()
    chain_var_count = 0

    for tid, kind in leaf_entries:
        is_chain_leaf = tid.startswith("chain/") or any(c_tid == tid for c_tid, _ in chain_variant_set)
        if not is_chain_leaf and kind not in ("node-isolate", "e2e"):
            continue
        if is_chain_leaf and not include_chains:
            continue

        pkg = load_test_package(root, tid, inventory_hashes=inv_hashes)
        if pkg.chain_turn_of is not None:
            continue
        thash = pkg.expected_test_hash or pkg.computed_test_hash or ("0" * 64)

        for vkey, lv in sorted(pkg.variants.items()):
            if (tid, vkey) in excluded_keys or lv.exclude_reason:
                continue

            is_chain_variant = (tid, vkey) in chain_variant_set
            if is_chain_variant:
                if not include_chains:
                    continue
                eff_kind: Literal["e2e", "node-isolate", "chain"] = "chain"
                stage: ExecutionStage = "chains"
                chain_leaves_set.add(tid)
                chain_var_count += 1
            else:
                if kind not in ("node-isolate", "e2e") or lv.portion != "minimum":
                    continue
                eff_kind = kind  # type: ignore[assignment]
                stage = _classify_stage_for_leaf(tid, kind)
                min_leaves_set.add(tid)
                if kind == "node-isolate":
                    node_iso_count += 1
                else:
                    e2e_count += 1
                    if stage == "add_server_e2e":
                        add_e2e_count += 1
                    else:
                        work_e2e_count += 1

            if allowed_test_ids is not None and tid not in allowed_test_ids:
                continue
            if tid in eff_variant_filters and vkey not in eff_variant_filters[tid]:
                continue

            per_stage_templates[stage].append(
                {
                    "stage": stage,
                    "test_id": tid,
                    "test_hash": thash,
                    "variant": vkey,
                    "kind": eff_kind,
                    "stand": _classify_stand_for_leaf(tid, eff_kind),
                    "role": pkg.role,
                    "metrics": tuple(sorted(lv.metrics.keys())),
                    "diagnostic_metrics": tuple(sorted(lv.diagnostic_metrics.keys())),
                }
            )

    if screening_slice is not None and not test_ids:
        found_variants_by_tid: dict[str, set[str]] = {}
        for tmpl in per_stage_templates["node_isolate"]:
            found_variants_by_tid.setdefault(tmpl["test_id"], set()).add(tmpl["variant"])
        missing_entries: list[str] = []
        for req_tid, req_vars in expected_slice_specs:
            found_vars = found_variants_by_tid.get(req_tid, set())
            if not found_vars:
                missing_entries.append(req_tid)
            elif req_vars is not None:
                for rv in req_vars:
                    if rv not in found_vars:
                        missing_entries.append(f"{req_tid}[{rv}]")
        if missing_entries:
            raise ValueError(
                f"Screening slice {resolved_slice_name!r} failed to resolve required leaves/variants "
                f"under {root}: {', '.join(missing_entries)}"
            )

    # Resolve canonical repeat schedule over all selected (test_id, variant_count) pairs
    applicable_variant_counts: dict[str, int] = {}
    for stage in allowed_stages:
        for tmpl in per_stage_templates[stage]:
            tid_s = str(tmpl["test_id"])
            applicable_variant_counts[tid_s] = applicable_variant_counts.get(tid_s, 0) + 1

    schedule_spec = resolve_repeat_schedule(
        repeat_schedule,
        applicable_test_variants=applicable_variant_counts,
        promoted_to_3x=promoted_to_3x,
        uniform_repeats=planned_repeats if repeat_schedule == "5x" else None,
        custom_repeats_by_test_id=custom_repeats_by_test_id,
        registry_version=registry_version,
    )
    eff_planned_repeats = (
        schedule_spec.max_planned_repeats
        if repeat_schedule == "3-2-1" and schedule_spec.max_planned_repeats > 0
        else int(planned_repeats)
    )
    max_allowed_repeat = max(eff_planned_repeats, 3 if repeat_schedule == "3-2-1" else eff_planned_repeats)

    if repeat_list is None:
        resolved_repeats = tuple(range(1, eff_planned_repeats + 1))
    else:
        seen_r: list[int] = []
        for r in repeat_list:
            if not _is_non_neg_int(r) or r < 1 or r > max_allowed_repeat:
                raise ValueError(
                    f"Each repeat must be in 1..{max_allowed_repeat}, got {r!r}"
                )
            if r not in seen_r:
                seen_r.append(r)
        if not seen_r:
            raise ValueError("repeat_list must not be empty")
        resolved_repeats = tuple(seen_r)

    items: list[BaselineExecutionItem] = []
    idx = 0
    for rep in resolved_repeats:
        for stage in allowed_stages:
            for tmpl in per_stage_templates[stage]:
                tid_s = str(tmpl["test_id"])
                if rep > schedule_spec.repeats_by_test_id[tid_s]:
                    continue
                idx += 1
                items.append(
                    BaselineExecutionItem(
                        stage=stage,
                        order_index=idx,
                        test_id=tmpl["test_id"],
                        test_hash=tmpl["test_hash"],
                        variant=tmpl["variant"],
                        repeat=rep,
                        seed=deterministic_seed(tmpl["test_id"], rep),
                        kind=tmpl["kind"],
                        stand=tmpl["stand"],
                        role=tmpl["role"],
                        metrics=tmpl["metrics"],
                        diagnostic_metrics=tmpl["diagnostic_metrics"],
                    )
                )

    return BaselineCyclePlan(
        dataset_version=EVAL_FORMAT_VERSION,
        dataset_hash=compute_dataset_hash(root),
        planned_repeats=eff_planned_repeats,
        repeat_list=resolved_repeats,
        minimum_active_leaves=len(min_leaves_set),
        minimum_active_variants=node_iso_count + e2e_count,
        node_isolate_variants=node_iso_count,
        e2e_variants=e2e_count,
        add_server_e2e_variants=add_e2e_count,
        working_e2e_variants=work_e2e_count,
        chain_leaves=len(chain_leaves_set),
        chain_variants=chain_var_count,
        excluded_variants=tuple(asdict(ex) for ex in denom.excluded_variants),
        stage_order=allowed_stages,
        items=tuple(items),
        slice_name=resolved_slice_name,
        repeat_schedule=schedule_spec.repeat_schedule,
        repeat_schedule_version=schedule_spec.repeat_schedule_version,
        repeat_schedule_hash=schedule_spec.repeat_schedule_hash,
        promoted_to_3x=schedule_spec.promoted_to_3x,
        repeats_by_test_id=dict(schedule_spec.repeats_by_test_id),
        planned_runs_by_repeat=dict(schedule_spec.planned_runs_by_repeat),
        planned_units_total=schedule_spec.planned_units_total,
    )


# ---------------------------------------------------------------------------
# 6. First-Pass Manual Verification Ledger (F07-T04)
# ---------------------------------------------------------------------------


def build_r1_full_key(
    *,
    dataset: str,
    slice_name: str,
    cycle_id: str,
    test_id: str,
    test_hash: str | None,
    variant: str,
    repeat: int,
    seed: int | None,
    turn_index: int | None,
    rubric_id: str,
    verdict_version: str,
) -> dict[str, Any]:
    """Return the exact 11-field unique composite key for one R1 manual-verification entry (``O-07`` 07.4)."""
    return {
        "dataset": str(dataset),
        "slice": str(slice_name),
        "cycle_id": str(cycle_id),
        "test_id": str(test_id),
        "test_hash": str(test_hash) if test_hash is not None else None,
        "variant": str(variant),
        "repeat": int(repeat),
        "seed": int(seed) if type(seed) is int else None,
        "turn_index": int(turn_index) if type(turn_index) is int else None,
        "rubric_id": str(rubric_id),
        "verdict_version": str(verdict_version),
    }


def build_r1_review_key(full_key: Mapping[str, Any]) -> str:
    """Serialize an 11-field R1 composite key into a deterministic canonical string."""
    parts = [
        str(full_key.get("dataset") or ""),
        str(full_key.get("slice") or ""),
        str(full_key.get("cycle_id") or ""),
        str(full_key.get("test_id") or ""),
        str(full_key.get("test_hash") or ""),
        str(full_key.get("variant") or ""),
        f"r{full_key.get('repeat') if full_key.get('repeat') is not None else 1}",
        str(full_key.get("seed") if full_key.get("seed") is not None else ""),
        f"t{full_key.get('turn_index') if full_key.get('turn_index') is not None else 0}",
        str(full_key.get("rubric_id") or ""),
        str(full_key.get("verdict_version") or ""),
    ]
    return "|".join(parts)


def _normalize_manual_review_status(raw_status: Any) -> str:
    if raw_status in ("verified_agree", "verified_disagree"):
        return str(raw_status)
    return "pending"


def _resolve_manifest_dataset_and_slice(
    manifest: Mapping[str, Any],
    *,
    dataset: str | None = None,
    slice_name: str | None = None,
) -> tuple[str, str]:
    ds = str(dataset or manifest.get("dataset_version") or EVAL_FORMAT_VERSION)
    sel = manifest.get("selection") if isinstance(manifest.get("selection"), Mapping) else {}
    sl = str(
        slice_name
        or manifest.get("slice_name")
        or sel.get("slice_name")
        or (manifest.get("split") if manifest.get("split") == HOLDOUT_SPLIT_CANONICAL else None)
        or sel.get("portion")
        or "minimum"
    )
    return ds, sl


def export_first_pass_manual_verification_ledger(
    run_dir: Path | str,
    *,
    is_canary: bool = False,
    manual_reviews: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None = None,
    dataset: str | None = None,
    slice_name: str | None = None,
) -> dict[str, Any]:
    """Export 100% repeat-1 judge verification ledger with full 11-field composite keys (``F07-T04``, ``O-07`` 07.4)."""
    root = Path(run_dir)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    obs_path = root / "observations.jsonl"
    records: list[dict[str, Any]] = []
    if obs_path.is_file():
        for line in obs_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                records.append(json.loads(line))

    cycle_id = str(manifest.get("run_id") or root.name)
    ds_name, sl_name = _resolve_manifest_dataset_and_slice(
        manifest, dataset=dataset, slice_name=slice_name
    )

    # Index manual_reviews supporting both Mapping[key -> review] and Sequence[review_dict]
    reviews_by_key: dict[str, list[dict[str, Any]]] = {}
    if isinstance(manual_reviews, Mapping):
        for rk, rv in manual_reviews.items():
            if isinstance(rv, Mapping):
                reviews_by_key.setdefault(str(rk), []).append(dict(rv))
    elif isinstance(manual_reviews, Sequence) and not isinstance(manual_reviews, (str, bytes)):
        for rv in manual_reviews:
            if not isinstance(rv, Mapping):
                continue
            rkey = rv.get("review_key") or rv.get("item_id")
            if rkey is None and rv.get("test_id") and rv.get("rubric_id"):
                rkey = build_r1_review_key(rv)
            if rkey is not None:
                reviews_by_key.setdefault(str(rkey), []).append(dict(rv))

    entries: list[dict[str, Any]] = []

    for rec in records:
        if int(rec.get("repeat") or 0) != 1:
            continue
        tid = str(rec.get("test_id") or "")
        thash = rec.get("test_hash")
        var = str(rec.get("variant") or "default")
        raw_seed = rec.get("seed")
        seed_val = raw_seed if type(raw_seed) is int else None
        j_results = rec.get("judge_results") if isinstance(rec.get("judge_results"), Mapping) else {}
        j_tasks = {
            str(t.get("metric") or t.get("rubric") or ""): t
            for t in (rec.get("pending_judge_tasks") or ())
            if isinstance(t, Mapping)
        }
        for metric_name, verdict_raw in sorted(j_results.items()):
            if not isinstance(verdict_raw, Mapping):
                continue
            item_id = f"{tid}::{var}::r1::{metric_name}"
            task = j_tasks.get(str(metric_name), {})
            rubric_id = str(verdict_raw.get("rubric") or metric_name)
            r_hash = verdict_raw.get("rubric_hash") or (
                hash_rubric(rubric_id) if rubric_id in ALL_RUBRICS else None
            )
            raw_turn = verdict_raw.get("turn", task.get("turn", rec.get("turn")))
            turn_index = raw_turn if type(raw_turn) is int else None
            verdict_version = str(
                verdict_raw.get("verdict_version")
                or (f"v1:{str(r_hash)[:12]}" if r_hash else "v1")
            )
            full_key = build_r1_full_key(
                dataset=ds_name,
                slice_name=sl_name,
                cycle_id=cycle_id,
                test_id=tid,
                test_hash=str(thash) if thash is not None else None,
                variant=var,
                repeat=1,
                seed=seed_val,
                turn_index=turn_index,
                rubric_id=rubric_id,
                verdict_version=verdict_version,
            )
            review_key = build_r1_review_key(full_key)

            matched_reviews = reviews_by_key.get(review_key) or reviews_by_key.get(item_id) or []
            rev = matched_reviews[0] if matched_reviews else {}
            rev_status = _normalize_manual_review_status(rev.get("manual_review_status"))
            reviewer_val = rev.get("reviewer") if "reviewer" in rev else rev.get("manual_reviewer")
            review_basis_val = rev.get("review_basis") if "review_basis" in rev else rev.get("note")

            criteria_raw = verdict_raw.get("criteria") if isinstance(verdict_raw.get("criteria"), list) else []
            entries.append(
                {
                    "item_id": item_id,
                    "review_key": review_key,
                    "full_key": full_key,
                    "dataset": ds_name,
                    "slice": sl_name,
                    "cycle_id": cycle_id,
                    "test_id": tid,
                    "test_hash": thash,
                    "variant": var,
                    "repeat": 1,
                    "seed": seed_val,
                    "turn_index": turn_index,
                    "metric": str(metric_name),
                    "rubric": rubric_id,
                    "rubric_id": rubric_id,
                    "rubric_hash": r_hash,
                    "verdict_version": verdict_version,
                    "request": task.get("request") or rec.get("request") or "",
                    "facts_and_material": task.get("material") or verdict_raw.get("material") or {},
                    "candidate_reply": task.get("candidate") or verdict_raw.get("candidate") or "",
                    # Judge verdict block strictly separated from human review
                    "judge_verdict": {
                        "status": verdict_raw.get("status"),
                        "summary_passed": verdict_raw.get("summary_passed"),
                        "reason": verdict_raw.get("reason"),
                        "criteria": criteria_raw,
                        "rubric_id": rubric_id,
                        "rubric_hash": r_hash,
                        "verdict_version": verdict_version,
                    },
                    "verdict_status": verdict_raw.get("status"),
                    "summary_passed": verdict_raw.get("summary_passed"),
                    "reason": verdict_raw.get("reason"),
                    "criteria": criteria_raw,
                    # Human review fields strictly separated from judge verdict (O-07 07.4)
                    "human_review": {
                        "manual_review_status": rev_status,
                        "reviewer": reviewer_val,
                        "review_basis": review_basis_val,
                    },
                    "manual_review_status": rev_status,
                    "reviewer": reviewer_val,
                    "review_basis": review_basis_val,
                    "manual_reviewer": reviewer_val,
                    "manual_review_note": review_basis_val,
                }
            )

    verified_keys = {
        e["review_key"]
        for e in entries
        if e["manual_review_status"] in ("verified_agree", "verified_disagree")
    }
    reviewed_cnt = len(verified_keys)
    agree_cnt = sum(1 for e in entries if e["manual_review_status"] == "verified_agree")
    disagree_cnt = sum(1 for e in entries if e["manual_review_status"] == "verified_disagree")
    pending_cnt = len(entries) - reviewed_cnt
    all_have_facts = all(
        e["facts_and_material"] is not None
        and isinstance(e["candidate_reply"], (str, Mapping))
        for e in entries
    )

    ledger: dict[str, Any] = {
        "run_id": cycle_id,
        "cycle_id": cycle_id,
        "dataset": ds_name,
        "slice": sl_name,
        "is_canary": bool(is_canary),
        "repeat_covered": 1,
        "expected_count": len(entries),
        "exported_count": len(entries),
        "total_repeat1_verdicts": len(entries),
        "exported_verdicts_count": len(entries),
        "coverage_ratio": 1.0 if entries else 0.0,
        "full_first_pass_exported": True,
        "all_entries_have_facts_and_reply": all_have_facts,
        "manual_review_summary": {
            "expected_count": len(entries),
            "exported_count": len(entries),
            "unique_verified_count": reviewed_cnt,
            "reviewed": reviewed_cnt,
            "verified_agree": agree_cnt,
            "verified_disagree": disagree_cnt,
            "pending_count": pending_cnt,
            "pending_human_review": pending_cnt,
            "duplicate_review_keys": [],
            "all_reviewed": len(entries) > 0 and pending_cnt == 0,
        },
        "judge_config": manifest.get("judge"),
        "entries": entries,
    }
    ip_map = load_forbidden_public_ip_map()
    ledger = scrub_public_ips(ledger, ip_map)
    assert_no_public_ips_or_secrets(
        ledger, forbidden_public_ips=ip_map.keys(), path="$.judge_spot_check_r1"
    )
    write_sanitized_json(root / "judge-spot-check-r1.json", ledger)

    md_lines: list[str] = [
        f"# Ручная сверка вердиктов судьи (проход 1) — `{ledger['run_id']}`",
        "",
        f"- **Тип прогона:** {'Release Canary' if is_canary else 'Baseline Cycle (E17)'}",
        f"- **Набор / срез:** `{ds_name}` / `{sl_name}`",
        f"- **Всего вердиктов прохода 1:** {len(entries)} (охват выгрузки: 100%)",
        f"- **Уникально проверено вручную:** {reviewed_cnt} / {len(entries)} (согласие: {agree_cnt}, расхождение: {disagree_cnt}, ожидает: {pending_cnt})",
        "",
    ]
    for idx, entry in enumerate(entries, start=1):
        cand_rep = entry["candidate_reply"]
        cand_str = (
            json.dumps(cand_rep, ensure_ascii=False)
            if isinstance(cand_rep, Mapping)
            else str(cand_rep)
        )
        md_lines.extend(
            [
                f"## {idx}. `{entry['item_id']}`",
                f"- **Полный ключ:** `{entry['review_key']}`",
                f"- **Рубрика:** `{entry['rubric_id']}` (hash: `{entry['rubric_hash']}`, version: `{entry['verdict_version']}`)",
                f"- **Вердикт судьи:** `{entry['verdict_status']}`"
                + (f" ({entry['reason']})" if entry.get("reason") else ""),
                f"- **Статус ручной сверки:** `{entry['manual_review_status']}`"
                + (f" (проверяющий: `{entry['reviewer']}`)" if entry.get("reviewer") else ""),
                f"- **Запрос:** {entry['request']}",
                f"- **Реплика кандидата:** {cand_str}",
                "- **Факты и материал:**",
                "```json",
                json.dumps(entry["facts_and_material"], ensure_ascii=False, indent=2),
                "```",
                "- **Критерии:**",
            ]
        )
        for crit in entry["criteria"]:
            dec = "выполнен" if crit.get("met") else "не выполнен"
            md_lines.append(f"  - №{crit.get('number')}: **{dec}** — {crit.get('basis', '')}")
        md_lines.append("")

    md_text = scrub_public_ips("\n".join(md_lines) + "\n", ip_map)
    assert_no_public_ips_or_secrets(
        md_text, forbidden_public_ips=ip_map.keys(), path="$.judge_spot_check_r1_md"
    )
    _atomic_write_text(root / "judge-spot-check-r1.md", md_text)
    return ledger


def audit_first_pass_manual_verification(
    run_dir: Path | str,
    *,
    is_canary: bool = False,
    review_records: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Audit repeat-1 manual verification completeness & uniqueness per full key (``F07-T04``, ``O-07-T09``).

    Requires at most ONE unique human mark (``verified_agree`` or ``verified_disagree``) per
    expected full key. Duplicating a human mark for item A while item B is pending yields:
    ``unique_verified_count == 1``, ``expected_count == 2``, ``pending_count == 1``,
    ``all_reviewed is False``, and ``duplicate_review_keys`` containing A.
    """
    root = Path(run_dir)
    manifest_path = root / "manifest.json"
    manifest: dict[str, Any] = (
        json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    )
    cycle_id = str(manifest.get("run_id") or root.name)
    ds_name, sl_name = _resolve_manifest_dataset_and_slice(manifest)

    obs_path = root / "observations.jsonl"
    expected_item_to_full: dict[str, str] = {}
    expected_full_to_item: dict[str, str] = {}
    if obs_path.is_file():
        for line in obs_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if int(rec.get("repeat") or 0) != 1:
                continue
            tid = str(rec.get("test_id") or "")
            thash = rec.get("test_hash")
            var = str(rec.get("variant") or "default")
            raw_seed = rec.get("seed")
            seed_val = raw_seed if type(raw_seed) is int else None
            j_tasks = {
                str(t.get("metric") or t.get("rubric") or ""): t
                for t in (rec.get("pending_judge_tasks") or ())
                if isinstance(t, Mapping)
            }
            j_res = rec.get("judge_results") if isinstance(rec.get("judge_results"), Mapping) else {}
            for mname, vraw in j_res.items():
                if not isinstance(vraw, Mapping):
                    continue
                item_id = f"{tid}::{var}::r1::{mname}"
                task = j_tasks.get(str(mname), {})
                rubric_id = str(vraw.get("rubric") or mname)
                r_hash = vraw.get("rubric_hash") or (
                    hash_rubric(rubric_id) if rubric_id in ALL_RUBRICS else None
                )
                raw_turn = vraw.get("turn", task.get("turn", rec.get("turn")))
                turn_index = raw_turn if type(raw_turn) is int else None
                verdict_version = str(
                    vraw.get("verdict_version")
                    or (f"v1:{str(r_hash)[:12]}" if r_hash else "v1")
                )
                fkey = build_r1_full_key(
                    dataset=ds_name,
                    slice_name=sl_name,
                    cycle_id=cycle_id,
                    test_id=tid,
                    test_hash=str(thash) if thash is not None else None,
                    variant=var,
                    repeat=1,
                    seed=seed_val,
                    turn_index=turn_index,
                    rubric_id=rubric_id,
                    verdict_version=verdict_version,
                )
                rkey = build_r1_review_key(fkey)
                expected_item_to_full[item_id] = rkey
                expected_full_to_item[rkey] = item_id

    expected_full_keys = set(expected_full_to_item.keys())
    expected_item_ids = set(expected_item_to_full.keys())

    ledger_path = root / "judge-spot-check-r1.json"
    if not ledger_path.is_file():
        return {
            "run_id": cycle_id,
            "is_canary": is_canary,
            "ledger_present": False,
            "expected_count": len(expected_full_keys),
            "exported_count": 0,
            "unique_verified_count": 0,
            "pending_count": len(expected_full_keys),
            "duplicate_review_keys": [],
            "duplicate_entry_keys": [],
            "expected_repeat1_verdicts": len(expected_item_ids),
            "covered_repeat1_verdicts": 0,
            "missing_verdict_ids": sorted(expected_item_ids),
            "missing_review_keys": sorted(expected_full_keys),
            "coverage_complete": False,
            "all_reviewed": False,
            "reviewed_count": 0,
            "pending_review_count": len(expected_item_ids),
            "all_have_facts_and_reply": False,
        }

    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    entries = ledger.get("entries") if isinstance(ledger.get("entries"), list) else []

    def _resolve_entry_canonical_key(entry: Mapping[str, Any]) -> tuple[str | None, str | None]:
        rkey = entry.get("review_key")
        iid = entry.get("item_id")
        if isinstance(rkey, str) and rkey in expected_full_to_item:
            return rkey, expected_full_to_item[rkey]
        if isinstance(iid, str) and iid in expected_item_to_full:
            return expected_item_to_full[iid], iid
        if isinstance(entry.get("full_key"), Mapping):
            built = build_r1_review_key(entry["full_key"])
            if built in expected_full_to_item:
                return built, expected_full_to_item[built]
            return built, str(iid) if iid is not None else built
        if "test_id" in entry and "rubric_id" in entry:
            built_flat = build_r1_review_key(entry)
            if built_flat in expected_full_to_item:
                return built_flat, expected_full_to_item[built_flat]
            return built_flat, str(iid) if iid is not None else built_flat
        if isinstance(rkey, str) and rkey:
            return rkey, str(iid) if iid is not None else rkey
        if isinstance(iid, str) and iid:
            return iid, iid
        return None, None

    covered_full_keys: set[str] = set()
    covered_item_ids: set[str] = set()
    entry_counts: Counter[str] = Counter()
    verified_mark_counts: Counter[str] = Counter()
    verified_agree_keys: set[str] = set()
    verified_disagree_keys: set[str] = set()

    for e in entries:
        if not isinstance(e, Mapping):
            continue
        rkey, iid = _resolve_entry_canonical_key(e)
        if rkey is not None:
            entry_counts[rkey] += 1
            covered_full_keys.add(rkey)
        if iid is not None:
            covered_item_ids.add(iid)

        # If external review_records were NOT supplied, read human marks directly from ledger entries.
        if review_records is None:
            hr = e.get("human_review") if isinstance(e.get("human_review"), Mapping) else {}
            st = hr.get("manual_review_status", e.get("manual_review_status"))
            if st in ("verified_agree", "verified_disagree") and rkey is not None:
                verified_mark_counts[rkey] += 1
                if st == "verified_agree":
                    verified_agree_keys.add(rkey)
                else:
                    verified_disagree_keys.add(rkey)

    # Process explicit external review_records when provided (e.g. separate human review log)
    if review_records is not None:
        for rr in review_records:
            if not isinstance(rr, Mapping):
                continue
            rkey, _ = _resolve_entry_canonical_key(rr)
            st = rr.get("manual_review_status")
            if st in ("verified_agree", "verified_disagree") and rkey is not None:
                verified_mark_counts[rkey] += 1
                if st == "verified_agree":
                    verified_agree_keys.add(rkey)
                else:
                    verified_disagree_keys.add(rkey)

    missing_items = sorted(expected_item_ids - covered_item_ids)
    missing_full_keys = sorted(expected_full_keys - covered_full_keys)
    all_facts = all(
        isinstance(e, Mapping)
        and e.get("facts_and_material") is not None
        and isinstance(e.get("candidate_reply"), (str, Mapping))
        and ("manual_review_status" in e or isinstance(e.get("human_review"), Mapping))
        for e in entries
    )

    duplicate_entry_keys = sorted(k for k, cnt in entry_counts.items() if cnt > 1)
    duplicate_review_keys = sorted(k for k, cnt in verified_mark_counts.items() if cnt > 1)
    unique_verified_expected = {k for k in verified_mark_counts if k in expected_full_keys}
    expected_count = len(expected_full_keys)
    unique_verified_count = len(unique_verified_expected)
    pending_count = len(expected_full_keys - unique_verified_expected)
    all_reviewed = (
        len(missing_full_keys) == 0
        and expected_count > 0
        and unique_verified_count == expected_count
        and pending_count == 0
        and len(duplicate_review_keys) == 0
    )

    return {
        "run_id": str(ledger.get("run_id") or cycle_id),
        "is_canary": bool(is_canary or ledger.get("is_canary", False)),
        "ledger_present": True,
        "expected_count": expected_count,
        "exported_count": len(entries),
        "unique_verified_count": unique_verified_count,
        "verified_agree_count": len(verified_agree_keys & expected_full_keys),
        "verified_disagree_count": len(verified_disagree_keys & expected_full_keys),
        "pending_count": pending_count,
        "duplicate_review_keys": duplicate_review_keys,
        "duplicate_entry_keys": duplicate_entry_keys,
        "expected_repeat1_verdicts": expected_count,
        "covered_repeat1_verdicts": len(expected_full_keys & covered_full_keys),
        "missing_verdict_ids": missing_items,
        "missing_review_keys": missing_full_keys,
        "coverage_complete": len(missing_full_keys) == 0 and all_facts and len(duplicate_entry_keys) == 0,
        "all_reviewed": all_reviewed,
        "reviewed_count": unique_verified_count,
        "pending_review_count": pending_count,
        "all_have_facts_and_reply": all_facts,
    }


# ---------------------------------------------------------------------------
# 7. Staged, Crash-Safe Baseline Cycle Orchestrator (E17)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BaselineCycleConfig:
    """Configuration for executing or resuming one E17 baseline cycle."""

    run_id: str
    candidate_profile: str = "qwen38-27b"
    runs_dir: Path = field(default_factory=lambda: Path("runs"))
    tests_dir: Path = field(default_factory=lambda: Path("tests"))
    split: str = "main"
    holdout_tests_dir: Path | None = None
    open_tests_dir: Path = field(default_factory=lambda: Path("tests"))
    prompts_dir: Path = field(default_factory=lambda: DEFAULT_ROLE_PROMPTS_DIR)
    prompt_candidate: str | None = None
    handle_variant: str | None = None
    screening_slice: ScreeningSliceAxis | None = None
    eval_docs_dir: Path = field(default_factory=lambda: Path("docs/evaluation"))
    stand_reports_dir: Path = field(default_factory=lambda: DEFAULT_STAND_REPORTS_DIR)
    stand_report_path: Path | None = None
    planned_repeats: int = BASELINE_PLANNED_REPEATS
    repeat_list: tuple[int, ...] | None = (1,)
    repeat_schedule: RepeatScheduleMode = DEFAULT_REPEAT_SCHEDULE
    repeat_schedule_explicit: bool = True
    promoted_to_3x: tuple[str, ...] = ()
    custom_repeats_by_test_id: Mapping[str, int] | Path | str | None = None
    registry_version: str | None = None
    o06_leader_only: bool = False
    verify_pair: str | None = None
    temperature: float | None = None
    phase: CyclePhaseMode = "all"
    resume: bool = False
    judge_workers: int = DEFAULT_JUDGE_WORKERS
    gpu_hourly_rate_usd: float = DEFAULT_GPU_HOURLY_RATE_USD
    ollama_url: str = "http://127.0.0.1:11434"
    codex_bin: str = "codex"
    stages: tuple[ExecutionStage, ...] | None = None
    test_ids: tuple[str, ...] = ()
    runtime_tag_digest: str | None = None
    require_compatible_low_mode: bool = True
    is_canary: bool = False
    include_chains: bool = True
    stratified_order: bool = False
    option1_order: bool = False
    p4_first_order: bool = False
    priority_test_ids: tuple[str, ...] = ()
    skip_stratified_p5: bool = False
    deadline_utc: str | None = None
    stand_config: StandExecutionConfig | None = None
    max_consecutive_infra_failures: int | None = 2

    @property
    def run_dir(self) -> Path:
        return self.runs_dir / self.run_id


# Executor callback protocol for running one (test_id, variant, repeat) during --phase infer.
# Returns a dict containing at minimum:
#   session_id, new_events, completeness, metric_observations, pending_judge_tasks,
#   e2e_broken_before_final (bool), chain_report (optional), system_outcome (optional),
#   available_servers (optional list of server dicts for judge-orch-report passport).
ItemExecutorFn = Callable[
    [BaselineExecutionItem, RunBuildIdentity, Mapping[str, str], Mapping[str, str]],
    Awaitable[dict[str, Any]] | dict[str, Any],
]

StandResetHookFn = Callable[[ExecutionStage, int, Path], Awaitable[dict[str, Any]] | dict[str, Any]]


# Root-approved high-signal Priority 1 add_server_e2e slice (5 read-only concurrent + 1 live H13 confirm/remark/probe)
STRATIFIED_PRIORITY_ADD_VARIANTS: tuple[tuple[str, str], ...] = (
    ("init/e2e/1c-site/01-no-question", "srv-1c"),
    ("init/e2e/1c-site/03-qa-question", "srv-1c"),
    ("init/e2e/n-server-cafe/01-new-cafe-question", "A"),
    ("init/e2e/rewrite-short-desc/02-request-outside-borders", "A"),
    ("init/e2e/bad-ssh/03-refill-with-correct-key", "default"),
    ("init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe", "default"),
)


def reorder_plan_items_stratified(
    items: Sequence[BaselineExecutionItem],
    *,
    priority_add_variants: Sequence[tuple[str, str]] = STRATIFIED_PRIORITY_ADD_VARIANTS,
    include_p5: bool = True,
) -> tuple[BaselineExecutionItem, ...]:
    """Reorder scheduled items into Root's stratified high-signal sequence per repeat.

    Order per repeat (preserving fresh Stand I add-before-work Invariant #3):
    1. Priority 1: representative ``add_server_e2e`` slice on clean Stand I,
    2. Priority 2: all ``working_e2e`` (Stand M/K/K-20),
    3. Priority 3: all ``chains`` (7 multi-turn chains / 8 variants),
    4. Priority 4: all ``node_isolate`` (155 variants across all 4 roles),
    5. Priority 5: remaining ``add_server_e2e`` variants in canonical order (clean Stand I).
    """
    prio_rank = {pair: idx for idx, pair in enumerate(priority_add_variants)}
    by_repeat: dict[int, list[BaselineExecutionItem]] = {}
    for it in items:
        by_repeat.setdefault(it.repeat, []).append(it)

    ordered: list[BaselineExecutionItem] = []
    for rep in sorted(by_repeat.keys()):
        rep_items = by_repeat[rep]
        p1 = sorted(
            [it for it in rep_items if it.stage == "add_server_e2e" and (it.test_id, it.variant) in prio_rank],
            key=lambda it: prio_rank[(it.test_id, it.variant)],
        )
        p2 = [it for it in rep_items if it.stage == "working_e2e"]
        p3 = [it for it in rep_items if it.stage == "chains"]
        p4 = [it for it in rep_items if it.stage == "node_isolate"]
        p5 = [it for it in rep_items if it.stage == "add_server_e2e" and (it.test_id, it.variant) not in prio_rank]
        ordered.extend(p1)
        ordered.extend(p2)
        ordered.extend(p3)
        ordered.extend(p4)
        if include_p5:
            ordered.extend(p5)
    return tuple(ordered)


def reorder_node_isolate_round_robin_by_metric(
    items: Sequence[BaselineExecutionItem],
) -> tuple[BaselineExecutionItem, ...]:
    """Interleave ``node_isolate`` whole leaves round-robin across all primary §7.2 metrics & all 4 roles.

    Guarantees two invariants:
    1. Every variant of a leaf (``test_id``) stays strictly contiguous so stopping at a hard
       deadline NEVER strands a half-completed multi-variant leaf.
    2. All 16 §7.2 primary metrics across ``orchestrator``, ``local``, ``inspector``, and ``curator``
       receive balanced, dense coverage in the earliest items.
    """
    # Group all variants of each leaf together in canonical order
    leaf_items: dict[str, list[BaselineExecutionItem]] = {}
    leaf_order: list[str] = []
    for it in items:
        if it.test_id not in leaf_items:
            leaf_items[it.test_id] = []
            leaf_order.append(it.test_id)
        leaf_items[it.test_id].append(it)

    # Assign each leaf to its primary metric bucket (prioritizing §3.1 target metrics first)
    metric_priority: tuple[str, ...] = (
        "orch-agent-choice",
        "orch-clarify-A",
        "orch-clarify-B",
        "orch-clarify-C",
        "orch-not-in-scope",
        "orch-no-delegation",
        "local-handle-choice",
        "local-handle-args",
        "local-no-template",
        "local-wrong-addressee",
        "insp-fields",
        "insp-clarify",
        "cur-conflict",
        "judge-local-answer",
        "judge-local-error",
        "judge-orch-report",
        "judge-orch-task",
        "judge-orch-question",
        "judge-orch-arch",
        "judge-cur-question",
        "judge-insp-question",
    )
    buckets: dict[str, list[str]] = {}
    bucket_order: list[str] = []
    for tid in leaf_order:
        metrics_union: set[str] = set()
        for it in leaf_items[tid]:
            metrics_union.update(it.metrics)
        chosen_bucket = next((m for m in metric_priority if m in metrics_union), None)
        if chosen_bucket is None:
            chosen_bucket = min(metrics_union) if metrics_union else "other"
        if chosen_bucket not in buckets:
            buckets[chosen_bucket] = []
            bucket_order.append(chosen_bucket)
        buckets[chosen_bucket].append(tid)

    # Order bucket keys by canonical priority, and within each bucket prefer fewer variants first
    ordered_buckets = [b for b in metric_priority if b in buckets] + [
        b for b in bucket_order if b not in metric_priority
    ]
    for b in ordered_buckets:
        buckets[b].sort(key=lambda tid: (len(leaf_items[tid]), tid))

    out: list[BaselineExecutionItem] = []
    seen_leaves: set[str] = set()
    while True:
        progressed = False
        for b in ordered_buckets:
            while buckets[b] and buckets[b][0] in seen_leaves:
                buckets[b].pop(0)
            if buckets[b]:
                tid = buckets[b].pop(0)
                seen_leaves.add(tid)
                out.extend(leaf_items[tid])
                progressed = True
        if not progressed:
            break
    return tuple(out)


def reorder_plan_items_option1(
    items: Sequence[BaselineExecutionItem],
    *,
    priority_add_variants: Sequence[tuple[str, str]] = STRATIFIED_PRIORITY_ADD_VARIANTS,
) -> tuple[BaselineExecutionItem, ...]:
    """Reorder scheduled items per Root's approved Option 1 sequence per repeat.

    Order per repeat:
    1. Priority 1: representative ``add_server_e2e`` slice (6 variants on clean Stand I),
    2. Priority 2: all ``working_e2e`` (26 variants on Stand M/K/K-20),
    3. Priority 4: all ``node_isolate`` (155 variants in whole-leaf round-robin across all 4 roles & all 16 metrics),
    4. Priority 3: all ``chains`` (8 variants, if time remains before deadline).
    """
    prio_rank = {pair: idx for idx, pair in enumerate(priority_add_variants)}
    by_repeat: dict[int, list[BaselineExecutionItem]] = {}
    for it in items:
        by_repeat.setdefault(it.repeat, []).append(it)

    ordered: list[BaselineExecutionItem] = []
    for rep in sorted(by_repeat.keys()):
        rep_items = by_repeat[rep]
        p1 = sorted(
            [it for it in rep_items if it.stage == "add_server_e2e" and (it.test_id, it.variant) in prio_rank],
            key=lambda it: prio_rank[(it.test_id, it.variant)],
        )
        p2 = [it for it in rep_items if it.stage == "working_e2e"]
        p4 = list(reorder_node_isolate_round_robin_by_metric([it for it in rep_items if it.stage == "node_isolate"]))
        p3 = [it for it in rep_items if it.stage == "chains"]
        ordered.extend(p1)
        ordered.extend(p2)
        ordered.extend(p4)
        ordered.extend(p3)
    return tuple(ordered)


def reorder_plan_items_p4_first(
    items: Sequence[BaselineExecutionItem],
    *,
    priority_add_variants: Sequence[tuple[str, str]] = STRATIFIED_PRIORITY_ADD_VARIANTS,
) -> tuple[BaselineExecutionItem, ...]:
    """Execute whole-leaf metric round-robin ``node_isolate`` first, then ``working_e2e``, ``chains``, ``add_server_e2e``."""
    prio_rank = {pair: idx for idx, pair in enumerate(priority_add_variants)}
    by_repeat: dict[int, list[BaselineExecutionItem]] = {}
    for it in items:
        by_repeat.setdefault(it.repeat, []).append(it)

    ordered: list[BaselineExecutionItem] = []
    for rep in sorted(by_repeat.keys()):
        rep_items = by_repeat[rep]
        p4 = list(reorder_node_isolate_round_robin_by_metric([it for it in rep_items if it.stage == "node_isolate"]))
        p2 = [it for it in rep_items if it.stage == "working_e2e"]
        p3 = [it for it in rep_items if it.stage == "chains"]
        p1 = sorted(
            [it for it in rep_items if it.stage == "add_server_e2e" and (it.test_id, it.variant) in prio_rank],
            key=lambda it: prio_rank[(it.test_id, it.variant)],
        )
        ordered.extend(p4)
        ordered.extend(p2)
        ordered.extend(p3)
        ordered.extend(p1)
    return tuple(ordered)


def _extract_existing_completed_keys(obs_path: Path) -> tuple[list[dict[str, Any]], set[tuple[str, str, int]], int]:
    """Read persisted ``observations.jsonl`` tolerating an incomplete trailing line after a crash."""
    records: list[dict[str, Any]] = []
    completed: set[tuple[str, str, int]] = set()
    truncated_lines_ignored = 0
    if not obs_path.is_file():
        return records, completed, truncated_lines_ignored

    raw_lines = obs_path.read_text(encoding="utf-8").splitlines()
    for idx, line in enumerate(raw_lines):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            if idx == len(raw_lines) - 1:
                truncated_lines_ignored += 1
                continue
            raise
        if isinstance(rec, dict) and rec.get("test_id") and rec.get("variant") and rec.get("repeat"):
            records.append(rec)
            completed.add((str(rec["test_id"]), str(rec["variant"]), int(rec["repeat"])))
    return records, completed, truncated_lines_ignored


def _verify_resume_manifest_compatibility(
    existing_manifest: Mapping[str, Any],
    *,
    expected_model: Mapping[str, Any],
    expected_prompt_hashes: Mapping[str, str],
    expected_dataset_hash: str,
    expected_prompt_candidate: str | None = None,
    expected_handle_variant: str | None = None,
    expected_repeat_schedule: RepeatScheduleMode = DEFAULT_REPEAT_SCHEDULE,
    expected_repeat_schedule_hash: str | None = None,
    expected_promoted_to_3x: Sequence[str] = (),
    expected_split: EvalSplit | None = None,
) -> None:
    """Strictly reject ``--resume`` if digest, model identity, prompt hashes, dataset, or repeat schedule drifted."""
    mismatches: list[str] = []
    ex_model = existing_manifest.get("model") if isinstance(existing_manifest.get("model"), Mapping) else {}

    for key in ("model_tag", "runtime_tag_digest", "gguf_sha256", "modelfile_sha256", "ollama_version"):
        old_v = ex_model.get(key)
        new_v = expected_model.get(key)
        if old_v != new_v:
            mismatches.append(f"model.{key}:{old_v!r}!={new_v!r}")

    def _norm_prompt_map(raw_map: Mapping[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for rk, rv in raw_map.items():
            norm_k = "local_agent" if str(rk) == "local" else str(rk)
            out[norm_k] = rv
        return out

    ex_prompts = _norm_prompt_map(
        existing_manifest.get("role_prompt_hashes")
        if isinstance(existing_manifest.get("role_prompt_hashes"), Mapping)
        else {}
    )
    exp_prompts = _norm_prompt_map(expected_prompt_hashes)
    for role in sorted(set(ex_prompts.keys()) | set(exp_prompts.keys())):
        if ex_prompts.get(role) != exp_prompts.get(role):
            mismatches.append(
                f"role_prompt_hashes.{role}:{ex_prompts.get(role)!r}!={exp_prompts.get(role)!r}"
            )

    if existing_manifest.get("dataset_hash") != expected_dataset_hash:
        mismatches.append(
            f"dataset_hash:{existing_manifest.get('dataset_hash')!r}!={expected_dataset_hash!r}"
        )

    if expected_prompt_candidate is not None and "prompt_candidate" in existing_manifest:
        ex_cand = str(existing_manifest.get("prompt_candidate") or "baseline")
        if ex_cand != expected_prompt_candidate:
            mismatches.append(f"prompt_candidate:{ex_cand!r}!={expected_prompt_candidate!r}")

    if expected_handle_variant is not None or existing_manifest.get("handle_variant") is not None:
        ex_hv = existing_manifest.get("handle_variant")
        if ex_hv != expected_handle_variant:
            mismatches.append(f"handle_variant:{ex_hv!r}!={expected_handle_variant!r}")

    # Repeat schedule compatibility guard (with 100% backward compatibility for legacy 5x manifests!)
    exp_prom = sorted({str(t).strip() for t in expected_promoted_to_3x if str(t).strip()})
    ex_sched = infer_schedule_from_manifest(existing_manifest)
    ex_mode = ex_sched["repeat_schedule"]
    ex_prom = list(ex_sched["promoted_to_3x"])
    if ex_mode != expected_repeat_schedule:
        mismatches.append(f"repeat_schedule:{ex_mode!r}!={expected_repeat_schedule!r}")
    if ex_prom != exp_prom:
        mismatches.append(f"promoted_to_3x:{ex_prom!r}!={exp_prom!r}")
    if not ex_sched["is_legacy_inferred"] and expected_repeat_schedule_hash is not None:
        ex_hash = existing_manifest.get("repeat_schedule_hash")
        if ex_hash and ex_hash != expected_repeat_schedule_hash:
            mismatches.append(f"repeat_schedule_hash:{ex_hash!r}!={expected_repeat_schedule_hash!r}")

    if expected_split is not None:
        ex_split = normalize_eval_split(
            existing_manifest.get("split") or existing_manifest.get("dataset_split") or "main"
        )
        if ex_split != expected_split:
            mismatches.append(f"split:{ex_split!r}!={expected_split!r}")

    if mismatches:
        raise ResumeCompatibilityError(
            "Cannot resume run with incompatible build/prompt/dataset/schedule identity: " + "; ".join(mismatches)
        )


def _compute_coverage_tracking(
    *,
    plan_full: BaselineCyclePlan,
    records: Sequence[Mapping[str, Any]],
    is_partial_slice: bool = False,
    slice_name: str | None = None,
) -> dict[str, Any]:
    """Compute honest schedule-aware coverage separating scheduled vs extra unscheduled units."""
    by_repeat_planned: dict[int, set[tuple[str, str]]] = {}
    scheduled_keys: set[tuple[str, str, int]] = set()
    for item in plan_full.items:
        by_repeat_planned.setdefault(item.repeat, set()).add((item.test_id, item.variant))
        scheduled_keys.add(item.unit_key)

    # Latest record per (test_id, variant, repeat) for non-system observations
    latest_by_key: dict[tuple[str, str, int], Mapping[str, Any]] = {}
    for rec in records:
        if not isinstance(rec, Mapping) or rec.get("kind") == "system":
            continue
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "")
        rep = int(rec.get("repeat") or 0)
        if not tid or rep < 1:
            continue
        latest_by_key[(tid, var, rep)] = rec

    by_repeat_done: dict[int, set[tuple[str, str]]] = {}
    scheduled_completed_units = 0
    extra_unscheduled_units = 0
    pending_judge_count = 0

    for key, rec in latest_by_key.items():
        tid, var, rep = key
        is_pending = rec.get("judge_status") == "pending_judge"
        if is_pending:
            pending_judge_count += 1
            continue
        if key in scheduled_keys:
            scheduled_completed_units += 1
            by_repeat_done.setdefault(rep, set()).add((tid, var))
        else:
            extra_unscheduled_units += 1

    executed_repeats: list[int] = []
    partial_repeats: list[int] = []
    for rep in sorted(by_repeat_planned.keys()):
        planned_pairs = by_repeat_planned[rep]
        done_pairs = by_repeat_done.get(rep, set()) & planned_pairs
        if planned_pairs and planned_pairs.issubset(done_pairs):
            executed_repeats.append(rep)
        elif done_pairs:
            partial_repeats.append(rep)

    planned_total = len(scheduled_keys)
    eff_partial_slice = bool(is_partial_slice or plan_full.slice_name is not None)
    eff_slice_name = slice_name or plan_full.slice_name
    is_complete = (
        not eff_partial_slice
        and scheduled_completed_units == planned_total
        and pending_judge_count == 0
        and planned_total > 0
    )
    status: CoverageStatus = "complete" if is_complete else "partial"
    out: dict[str, Any] = {
        "schedule_mode": plan_full.repeat_schedule,
        "repeat_schedule": plan_full.repeat_schedule,
        "repeat_schedule_version": plan_full.repeat_schedule_version,
        "repeat_schedule_hash": plan_full.repeat_schedule_hash,
        "planned_repeats": plan_full.planned_repeats,
        "planned_runs_by_repeat": dict(plan_full.planned_runs_by_repeat),
        "executed_repeats": executed_repeats,
        "executed_repeats_count": len(executed_repeats),
        "partial_repeats": partial_repeats,
        "planned_units_total": planned_total,
        "scheduled_completed_units": scheduled_completed_units,
        "extra_unscheduled_units": extra_unscheduled_units,
        "completed_units": scheduled_completed_units + extra_unscheduled_units,
        "pending_judge_units": pending_judge_count,
        "coverage_status": status,
    }
    if eff_slice_name is not None:
        out["slice_name"] = eff_slice_name
    return out


def _broken_chain_cutoff_turn(chain_report: Mapping[str, Any] | None) -> int | None:
    """Return the first RB-failed/broken turn number in a chain report (``O-07-T05``)."""
    if not isinstance(chain_report, Mapping):
        return None
    raw_turns = chain_report.get("turns")
    if isinstance(raw_turns, Sequence) and not isinstance(raw_turns, (str, bytes)):
        for idx, t in enumerate(raw_turns, start=1):
            if not isinstance(t, Mapping):
                continue
            t_num = int(t["turn"]) if type(t.get("turn")) is int and int(t["turn"]) >= 1 else idx
            if t.get("rb_passed") is False or (t.get("passed") is False and not t.get("judge_status")):
                return t_num
    return None


def _evaluate_pending_judge_record(
    rec: Mapping[str, Any],
    judge_client: JudgeClientProtocol,
) -> dict[str, Any]:
    """Evaluate all ``pending_judge_tasks`` for one observation record using ``judge_client``.

    Hard canon guard (``O-07-T05``): broken E2E before final reply and broken/unreached chain
    replies NEVER invoke ``judge_client.evaluate(...)``.
    """
    updated = dict(rec)
    if updated.get("e2e_broken_before_final") is True:
        updated["judge_status"] = "skipped_broken_e2e"
        updated["pending_judge_tasks"] = []
        return updated

    raw_tasks = list(updated.get("pending_judge_tasks") or ())
    chain_rep = updated.get("chain_report") if isinstance(updated.get("chain_report"), Mapping) else None
    broken_turn = _broken_chain_cutoff_turn(chain_rep)

    # Filter out any judge tasks belonging to broken/unreached chain turns or missing replies (O-07-T05)
    tasks: list[Mapping[str, Any]] = []
    skipped_broken_chain = False
    for t in raw_tasks:
        if not isinstance(t, Mapping):
            continue
        t_turn = t.get("turn") if type(t.get("turn")) is int else None
        cand = t.get("candidate")
        cand_missing = cand is None or (isinstance(cand, str) and not cand.strip())
        if broken_turn is not None:
            if t_turn is not None and t_turn >= broken_turn:
                skipped_broken_chain = True
                continue
            if cand_missing:
                skipped_broken_chain = True
                continue
        if chain_rep is not None and cand_missing:
            skipped_broken_chain = True
            continue
        tasks.append(t)

    if not tasks:
        updated["pending_judge_tasks"] = []
        updated["judge_status"] = "skipped_broken_chain" if skipped_broken_chain else "not_required"
        if isinstance(updated.get("chain_report"), Mapping):
            updated["chain_report"] = reconcile_chain_report_with_judge(updated)
        return updated

    tid = str(updated.get("test_id") or "")
    thash = updated.get("test_hash")
    var = str(updated.get("variant") or "default")
    rep = int(updated.get("repeat") or 1)
    seed = updated.get("seed")
    kind = str(updated.get("kind") or "node-isolate")
    session_id = updated.get("session_id")

    judge_results = dict(updated.get("judge_results") or {})
    metric_obs = [
        dict(mo)
        for mo in (updated.get("metric_observations") or ())
        if isinstance(mo, Mapping)
    ]
    # Remove placeholder pending_judge observations before adding evaluated ones
    metric_obs = [mo for mo in metric_obs if mo.get("reason") != "pending_judge"]

    avail_servers = updated.get("available_servers")
    for task in tasks:
        if not isinstance(task, Mapping):
            continue
        metric = str(task.get("metric") or task.get("rubric") or "judge-orch-report")
        rubric = str(task.get("rubric") or metric)
        criteria = dict(task.get("criteria") or ALL_RUBRICS.get(rubric, ALL_RUBRICS["judge-orch-report"]))
        raw_material = task.get("material")
        task_servers = task.get("available_servers") if task.get("available_servers") is not None else avail_servers
        if rubric == "judge-orch-report" and task_servers is not None:
            material = attach_server_passport_to_material(raw_material, task_servers)
        else:
            material = raw_material

        sys_p, user_j = build_judge_messages(
            state_and_input=str(task.get("state_and_input") or ""),
            goal=str(task.get("goal") or f"Оценка {metric}"),
            assignment=str(task.get("assignment") or ""),
            rubric=rubric,
            criteria=criteria,
            request=task.get("request") or "",
            evidence=material,
            candidate=task.get("candidate") or "",
            available_servers=task_servers if rubric == "judge-orch-report" else None,
        )
        verdict: JudgeVerdict = judge_client.evaluate(
            rubric=rubric,
            system_prompt=sys_p,
            user_json=user_j,
            expected_criteria=criteria,
        )
        v_dict = verdict.to_dict()
        v_dict["material"] = material
        v_dict["candidate"] = task.get("candidate") or ""
        v_dict["request"] = task.get("request") or ""
        v_dict["expected_criteria"] = criteria
        if task.get("event_id"):
            v_dict["event_id"] = task["event_id"]
        if isinstance(task.get("turn"), int) and not isinstance(task.get("turn"), bool):
            v_dict["turn"] = int(task["turn"])
        if isinstance(task.get("mandatory"), bool):
            v_dict["mandatory"] = task["mandatory"]
        judge_results[metric] = v_dict

        # Update task material in record so repeat-1 ledger sees exact sanitized passport!
        task_copy = dict(task)
        task_copy["material"] = material
        for idx_t, orig_t in enumerate(tasks):
            if orig_t is task:
                tasks[idx_t] = task_copy

        mo_entry: dict[str, Any] = {
            "test_id": tid,
            "test_hash": thash,
            "variant": var,
            "repeat": rep,
            "seed": seed,
            "metric": metric,
            "status": verdict.status,
            "reason": verdict.reason,
            "kind": kind,
            "session_id": session_id,
            "event_id": task.get("event_id"),
            "rubric_hash": verdict.rubric_hash or (hash_rubric(criteria) if criteria else None),
            "judge_verdict": v_dict,
            "slice_key": task.get("slice_key"),
        }
        if isinstance(task.get("turn"), int) and not isinstance(task.get("turn"), bool):
            mo_entry["turn"] = int(task["turn"])
        if isinstance(task.get("mandatory"), bool):
            mo_entry["mandatory"] = task["mandatory"]
        metric_obs.append(mo_entry)

    # Recompute composite e2e verdict if e2e-expected-state is present!
    state_mo = next((mo for mo in metric_obs if mo.get("metric") == "e2e-expected-state"), None)
    if state_mo is not None:
        text_statuses = [
            mo["status"]
            for mo in metric_obs
            if str(mo.get("metric", "")).startswith("judge-")
            and not mo.get("is_diagnostic")
            and not mo.get("is_e2e_diagnostic_link")
        ]
        if text_statuses:
            comp_status = aggregate_mandatory_statuses([state_mo["status"], *text_statuses])
            metric_obs = [mo for mo in metric_obs if mo.get("metric") != "e2e"]
            metric_obs.append(
                {
                    "test_id": tid,
                    "test_hash": thash,
                    "variant": var,
                    "repeat": rep,
                    "seed": seed,
                    "metric": "e2e",
                    "status": comp_status,
                    "reason": None if comp_status == "pass" else "composite_e2e_from_state_and_judge",
                    "kind": "e2e",
                    "session_id": session_id,
                }
            )

    updated["pending_judge_tasks"] = tasks
    updated["judge_results"] = judge_results
    updated["metric_observations"] = metric_obs
    updated["judge_status"] = "judged"
    if isinstance(updated.get("chain_report"), Mapping):
        updated["chain_report"] = reconcile_chain_report_with_judge(updated)
    return updated


def build_node_isolate_executor(
    *,
    tests_dir: Path | str = Path("tests"),
    attempt_client_factory: Callable[[BaselineExecutionItem, RunBuildIdentity], Any],
    context_gate: Any | None = None,
    gpu_sampler: GpuSamplerProtocol | None = None,
    max_steps: int = 8,
    is_scripted_model: bool = False,
    telemetry_recorder: Any | None = None,
    run_id: str = "baseline",
    bundle_export_root: Path | None = None,
    export_bundles: bool = True,
    gpu_rate_usd_per_hour: float | None = None,
    gpu_rate_source: str | None = None,
    journal_store_factory: Callable[[BaselineExecutionItem], Any] | None = None,
) -> ItemExecutorFn:
    """Build a production ``node-isolate`` ``ItemExecutorFn`` ready for both offline & Stage 2 L40 runs.

    - Injects a configured ``JournalStore(env="eval", series_id=run_id, telemetry=telemetry_recorder)``
      (01.3 / ``O-01-T09``) instead of letting ``run_node_isolate_variant`` create an unconfigured store.
    - Exports a strict v2 ``O-04`` bundle BEFORE disposing SQLite when ``bundle_export_root`` is set.
    - Runs inference + RB + format checks via ``run_node_isolate_variant`` with ``judge_client=None``
      and emits sanitized ``pending_judge_tasks`` (with compact non-secret ``available_servers``
      passport for ``judge-orch-report``) so ``--phase judge`` can run in parallel off-GPU!
    """
    from stackhand.app.db import create_schema, create_sqlite_engine
    from stackhand.app.journal import JournalStore

    root = Path(tests_dir).resolve()
    inv_hashes = load_inventory_hashes(root)
    gate = context_gate if context_gate is not None else PermissiveContextGate()

    async def _exec(
        item: BaselineExecutionItem,
        build_id: RunBuildIdentity,
        role_prompts: Mapping[str, str],
        role_prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        pkg = load_test_package(root, item.test_id, inventory_hashes=inv_hashes)
        lv = pkg.variants[item.variant]
        client = attempt_client_factory(item, build_id)

        slug_raw = f"{item.stage}__{item.test_id}__{item.variant}__r{item.repeat}"
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", slug_raw).strip("._-")[:128] or "node_isolate_unit"
        bundle_dir = (
            (bundle_export_root / slug)
            if (export_bundles and bundle_export_root is not None)
            else None
        )
        rel_bundle_path = f"bundles/{slug}" if bundle_dir is not None else None

        owned_engine: Any | None = None
        if journal_store_factory is not None:
            j_store = journal_store_factory(item)
        else:
            owned_engine = create_sqlite_engine("sqlite:///:memory:")
            create_schema(owned_engine)
            j_store = JournalStore(
                owned_engine,
                env="eval",
                series_id=run_id,
                telemetry=telemetry_recorder,
            )

        try:
            res = await run_node_isolate_variant(
                pkg=pkg,
                variant=lv,
                repeat=item.repeat,
                attempt_client=client,
                context_gate=gate,
                role_prompts=role_prompts,
                role_prompt_hashes=role_prompt_hashes,
                build_identity=build_id,
                judge_client=None,
                is_scripted_model=is_scripted_model,
                max_steps=max_steps,
                journal_store=j_store,
                gpu_sampler=gpu_sampler,
                gpu_rate_usd_per_hour=gpu_rate_usd_per_hour,
                gpu_rate_source=gpu_rate_source,
                bundle_export_dir=bundle_dir,
                bundle_manifest_extra={
                    "run_id": run_id,
                    "test_id": item.test_id,
                    "test_hash": item.test_hash,
                    "variant": item.variant,
                    "repeat": item.repeat,
                    "seed": item.seed,
                    "stage": item.stage,
                },
            )
        finally:
            if owned_engine is not None:
                owned_engine.dispose()

        # Convert RB metric observations (drop judge_not_configured placeholders -> move into pending_judge_tasks)
        metric_obs: list[dict[str, Any]] = []
        pending_tasks: list[dict[str, Any]] = []
        input_data = dict(lv.input_data or {})
        raw_servers = (
            input_data.get("available_servers")
            or input_data.get("servers")
            or input_data.get("records")
            or ([input_data["server"]] if isinstance(input_data.get("server"), Mapping) and input_data["server"] else None)
        )
        passport = build_server_passport(raw_servers) if raw_servers is not None else None

        # Merge pre-seeded tool_calls with newly executed tool.finished observations (E-BUG-5)
        merged_tool_calls = merge_node_isolate_tool_calls(
            input_data.get("tool_calls"),
            res.new_events,
            include_delegate=True,
        )
        candidate_text: str | None = None
        candidate_event_id: str | None = None
        executed_delegate: dict[str, Any] | None = None
        for tc_item in merged_tool_calls:
            if tc_item.get("tool") == "delegate":
                tc_args = tc_item.get("arguments") if isinstance(tc_item.get("arguments"), Mapping) else {}
                executed_delegate = {
                    "tool": "delegate",
                    "server-name": tc_args.get("server-name"),
                    "prompt": tc_args.get("prompt"),
                }
        for ev in reversed(res.new_events):
            if ev.kind == "tool.finished" and ev.payload.get("executed") is True:
                args = ev.payload.get("args") if isinstance(ev.payload.get("args"), Mapping) else {}
                for field_k in ("text", "question", "prompt", "reason", "short-desc"):
                    val = args.get(field_k)
                    if isinstance(val, str) and val.strip():
                        candidate_text = val.strip()
                        candidate_event_id = ev.event_id
                        break
                if candidate_text is not None:
                    break

        for mo in res.observations:
            if mo.metric.startswith("judge-") and mo.reason == "judge_not_configured":
                if candidate_text is None:
                    metric_obs.append(
                        {
                            "test_id": item.test_id,
                            "test_hash": item.test_hash,
                            "variant": item.variant,
                            "repeat": item.repeat,
                            "seed": item.seed,
                            "metric": mo.metric,
                            "status": "fail",
                            "reason": "missing_candidate_reply_for_judge",
                            "kind": "node-isolate",
                            "session_id": res.session_id,
                        }
                    )
                    continue
                mdata = lv.metric_data.get(mo.metric) or {}
                criteria = mdata.get("criteria") or ALL_RUBRICS.get(mo.metric, {})
                selected_server_rec: dict[str, Any] = dict(input_data.get("server") or {})
                if mo.metric == "judge-orch-task" and executed_delegate is not None:
                    chosen_srv = str(executed_delegate.get("server-name") or "")
                    if not selected_server_rec and chosen_srv:
                        for srec in input_data.get("records") or ():
                            if isinstance(srec, Mapping) and str(srec.get("server-name") or srec.get("server_name") or "") == chosen_srv:
                                selected_server_rec = {
                                    "server-name": srec.get("server-name") or srec.get("server_name"),
                                    "ip": srec.get("ip"),
                                    "tags": list(srec.get("tags") or ()),
                                    "short-desc": srec.get("short-desc") or srec.get("short_desc"),
                                    "tags-short-desc": dict(srec.get("tags-short-desc") or srec.get("tags_short_desc") or {}),
                                }
                                break
                material: dict[str, Any] = {
                    "tool_calls": list(merged_tool_calls),
                    "records": input_data.get("records") or [],
                    "server": selected_server_rec,
                    "facts": mdata,
                }
                if executed_delegate is not None and mo.metric == "judge-orch-task":
                    material["executed_delegate"] = executed_delegate
                if input_data.get("history"):
                    material["history"] = list(input_data.get("history") or ())
                if mo.metric in ("judge-orch-report", "judge-orch-question", "judge-orch-task") and passport is not None:
                    material = attach_server_passport_to_material(material, passport)
                pending_tasks.append(
                    {
                        "metric": mo.metric,
                        "rubric": mo.metric,
                        "criteria": dict(criteria),
                        "state_and_input": str(
                            mdata.get("state_and_input")
                            or input_data.get("task")
                            or input_data.get("question")
                            or ""
                        ),
                        "goal": str(mdata.get("goal") or f"Реплика роли {pkg.role}"),
                        "assignment": str(mdata.get("assignment") or ""),
                        "request": input_data.get("task") or input_data.get("question") or input_data.get("form") or "",
                        "material": material,
                        "candidate": candidate_text,
                        "event_id": candidate_event_id,
                        "available_servers": passport,
                    }
                )
            else:
                d = asdict(mo)
                d["seed"] = item.seed
                d["session_id"] = res.session_id
                metric_obs.append(d)

        trace_ids_out: list[str] = []
        if res.trace_id:
            trace_ids_out.append(res.trace_id)
        for ev in res.new_events:
            if ev.trace_id and ev.trace_id not in trace_ids_out:
                trace_ids_out.append(ev.trace_id)

        return {
            "session_id": res.session_id,
            "request_id": res.request_id,
            "trace_ids": trace_ids_out,
            "new_events": [asdict(e) for e in res.new_events],
            "completeness": {
                "complete": res.completeness.complete,
                "scope_kind": res.completeness.scope_kind,
                "scope_id": res.completeness.scope_id,
                "start_seq": res.completeness.start_seq,
                "end_seq": res.completeness.end_seq,
                "baseline_seq": res.baseline_seq,
                "terminal_event_kind": res.completeness.terminal_event_kind,
            },
            "metric_observations": metric_obs,
            "rb_results": {k: asdict(v) for k, v in res.rb_results.items()},
            "pending_judge_tasks": pending_tasks,
            "available_servers": passport,
            "model_dispatch_validations": list(res.model_dispatch_validations),
            "replay_bundle_path": rel_bundle_path if res.replay_bundle_path is not None else None,
            "replay_bundle_inventory_sha256": res.replay_bundle_inventory_sha256,
        }

    return _exec


class BaselineCycleOrchestrator:
    """Staged, crash-safe E17 baseline cycle orchestrator with decoupled infer & judge phases."""

    def __init__(
        self,
        config: BaselineCycleConfig,
        *,
        item_executor: ItemExecutorFn | None = None,
        judge_client: JudgeClientProtocol | None = None,
        gpu_sampler: GpuSamplerProtocol | None = None,
        stand_reset_hook: StandResetHookFn | None = None,
    ) -> None:
        self.config = config
        self._item_executor = item_executor
        self._judge_client = judge_client
        self._gpu_hook = GpuSamplerHook(
            gpu_sampler,
            hourly_rate_usd=config.gpu_hourly_rate_usd,
        )
        self._stand_reset_hook = stand_reset_hook

    def _build_identity_and_gates(
        self,
    ) -> tuple[
        BuildProfile,
        ProvenanceCompatibilityReport,
        I10LongContextVerification,
        RunBuildIdentity,
    ]:
        profile = get_build_profile(self.config.candidate_profile)
        report_path = (
            self.config.stand_report_path
            if self.config.stand_report_path is not None
            else resolve_default_stand_report_path(
                profile, stand_reports_dir=self.config.stand_reports_dir
            )
        )
        prov = verify_candidate_provenance(
            profile,
            stand_report=report_path,
            stand_reports_dir=self.config.stand_reports_dir,
        )
        i10 = verify_i10_long_context(report_path, candidate_id=profile.candidate_id)

        if self.config.require_compatible_low_mode and not prov.compatible_for_low_mode:
            raise CompatibilityBlockedError(
                f"Candidate {profile.candidate_id!r} failed F07-T01 low-mode compatibility gate "
                f"(model_quality_fail_assigned=False): {'; '.join(prov.incompatibility_reasons)}"
            )

        digest = self.config.runtime_tag_digest or prov.runtime_tag_digest
        build_id = RunBuildIdentity.from_profile(
            profile,
            seed=1,
            runtime_tag_digest=digest,
            verified_gguf_sha256=prov.gguf_sha256_observed if prov.gguf_sha256_ok else None,
            ollama_version=prov.ollama_version or profile.ollama_version,
        )
        return profile, prov, i10, build_id

    def _build_manifest_payload(
        self,
        *,
        plan_full: BaselineCyclePlan,
        plan_stage: BaselineCyclePlan,
        profile: BuildProfile,
        prov: ProvenanceCompatibilityReport,
        i10: I10LongContextVerification,
        build_id: RunBuildIdentity,
        prompt_hashes: Mapping[str, str],
        judge_cfg: JudgeManifestConfig,
        coverage: Mapping[str, Any],
        prompt_candidate: str = "baseline",
        handle_variant: str | None = None,
        resolved_split: EvalSplit = "main",
        holdout_registry_version: str | None = None,
        holdout_contamination_report: HoldoutContaminationReport | None = None,
    ) -> dict[str, Any]:
        # Build selected_leaves & seeds mapping from full planned minimum scope
        leaf_map: dict[str, dict[str, Any]] = {}
        seeds_map: dict[str, dict[str, int]] = {}
        for item in plan_full.items:
            if item.test_id not in leaf_map:
                leaf_map[item.test_id] = {
                    "test_id": item.test_id,
                    "test_hash": item.test_hash,
                    "kind": item.kind,
                    "applicable_variants": [],
                    "metrics": list(item.metrics),
                }
            else:
                for m_name in item.metrics:
                    if m_name not in leaf_map[item.test_id]["metrics"]:
                        leaf_map[item.test_id]["metrics"].append(m_name)
            if item.variant not in leaf_map[item.test_id]["applicable_variants"]:
                leaf_map[item.test_id]["applicable_variants"].append(item.variant)
            seeds_map.setdefault(item.test_id, {})[str(item.repeat)] = item.seed

        model_block = build_id.manifest_dict()
        model_block["name"] = profile.display_name
        model_block["version"] = profile.model_tag
        model_block["display_name"] = prov.display_name
        model_block["canonical_compatible"] = prov.compatible_for_low_mode

        manifest = build_reproducible_manifest(
            run_id=self.config.run_id,
            portion="minimum",
            modes=sorted({it.kind for it in plan_full.items}),
            selected_leaves=list(leaf_map.values()),
            variants=sorted({it.variant for it in plan_full.items}),
            repeats=plan_full.planned_repeats,
            seeds=seeds_map,
            seed_scheme=SEED_SCHEME,
            methodology_version=METHODOLOGY_VERSION,
            dataset_version=plan_full.dataset_version,
            dataset_hash=plan_full.dataset_hash,
            role_prompt_hashes=prompt_hashes,
            model=model_block,
            build_identity=build_id,
            build_profile=profile,
            sandbox_images=load_stand_image_identities(),
            judge_config=judge_cfg,
            exclusions=list(plan_full.excluded_variants),
            gpu_hourly_rate_usd=self.config.gpu_hourly_rate_usd,
            label="canary" if self.config.is_canary else "baseline",
            prompt_candidate=prompt_candidate,
            handle_variant=handle_variant,
            slice_name=plan_full.slice_name,
            repeat_schedule_spec=plan_full.schedule_spec(),
        )
        manifest["is_canary"] = bool(self.config.is_canary)
        manifest["planned_repeats"] = int(plan_full.planned_repeats)
        manifest["scheduled_repeat_list"] = list(plan_stage.repeat_list)
        manifest["executed_repeats"] = list(coverage["executed_repeats"])
        manifest["coverage_status"] = coverage["coverage_status"]
        manifest["coverage_detail"] = dict(coverage)
        manifest["stage_order"] = list(plan_stage.stage_order)
        manifest["provenance_gate"] = prov.to_dict()
        manifest["i10_verification"] = i10.to_dict()
        manifest["gpu_sampler_attached"] = self._gpu_hook.attached
        if resolved_split == HOLDOUT_SPLIT_CANONICAL:
            manifest["split"] = HOLDOUT_SPLIT_CANONICAL
            manifest["dataset_split"] = HOLDOUT_SPLIT_CANONICAL
            manifest["holdout_registry_version"] = (
                holdout_registry_version or plan_full.repeat_schedule_version
            )
            if holdout_contamination_report is not None:
                manifest["holdout_contamination_report"] = holdout_contamination_report.to_dict()
        if self.config.stand_config is not None:
            manifest["stand_mode"] = self.config.stand_config.stand_mode
            manifest["context_gate_mode"] = self.config.stand_config.context_gate_mode
            manifest["phoenix_configured"] = bool(self.config.stand_config.phoenix_url)
            manifest["gpu_ssh_target_configured"] = bool(self.config.stand_config.gpu_ssh_target)
        return manifest

    async def arun(self) -> dict[str, Any]:
        """Execute configured phase(s) (``infer``, ``judge``, or ``all``) with crash safety."""
        # Strict O-06 leader-only & 3-2-1 pre-send guard BEFORE touching run_dir or making ANY HTTP POST!
        if self.config.o06_leader_only:
            validate_o06_pre_send_config(
                candidate_profile=self.config.candidate_profile,
                repeat_schedule=self.config.repeat_schedule,
                repeat_schedule_explicit=self.config.repeat_schedule_explicit,
                verify_pair=self.config.verify_pair,
                repeat_list=self.config.repeat_list,
                temperature=self.config.temperature,
                is_resume=self.config.resume,
            )

        # Fail-closed holdout decontamination pre-flight gate (runs BEFORE touching run_dir or sending requests,
        # including on --resume!).
        (
            resolved_split,
            eff_tests_dir,
            eff_custom_registry,
            eff_registry_version,
            holdout_contam_report,
        ) = resolve_holdout_cycle_inputs(
            split=self.config.split,
            tests_dir=self.config.tests_dir,
            holdout_tests_dir=self.config.holdout_tests_dir,
            open_tests_dir=self.config.open_tests_dir,
            custom_repeats_by_test_id=self.config.custom_repeats_by_test_id,
            registry_version=self.config.registry_version,
        )

        run_dir = self.config.run_dir
        run_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = run_dir / "manifest.json"
        obs_path = run_dir / "observations.jsonl"

        profile, prov, i10, build_id = self._build_identity_and_gates()
        resolved_prompt_cand = resolve_prompt_candidate(self.config.prompt_candidate)
        resolved_handle_var = resolve_handle_variant(self.config.handle_variant)
        role_prompts, prompt_hashes = load_role_prompts(
            self.config.prompts_dir,
            prompt_candidate=resolved_prompt_cand,
        )

        plan_full = build_baseline_cycle_plan(
            eff_tests_dir,
            planned_repeats=self.config.planned_repeats,
            repeat_list=None,
            repeat_schedule=self.config.repeat_schedule,
            promoted_to_3x=self.config.promoted_to_3x,
            custom_repeats_by_test_id=eff_custom_registry,
            registry_version=eff_registry_version,
            stages=self.config.stages,
            test_ids=self.config.test_ids or None,
            screening_slice=self.config.screening_slice,
            include_chains=(
                False if resolved_split == HOLDOUT_SPLIT_CANONICAL else self.config.include_chains
            ),
        )
        plan_stage = build_baseline_cycle_plan(
            eff_tests_dir,
            planned_repeats=self.config.planned_repeats,
            repeat_list=self.config.repeat_list,
            repeat_schedule=self.config.repeat_schedule,
            promoted_to_3x=self.config.promoted_to_3x,
            custom_repeats_by_test_id=eff_custom_registry,
            registry_version=eff_registry_version,
            stages=self.config.stages,
            test_ids=self.config.test_ids or None,
            screening_slice=self.config.screening_slice,
            include_chains=(
                False if resolved_split == HOLDOUT_SPLIT_CANONICAL else self.config.include_chains
            ),
        )

        if self.config.o06_leader_only:
            validate_o06_pre_send_config(
                candidate_profile=profile.candidate_id,
                repeat_schedule=plan_full.repeat_schedule,
                repeat_schedule_explicit=self.config.repeat_schedule_explicit,
                verify_pair=self.config.verify_pair,
                repeat_list=self.config.repeat_list,
                expected_digest=prov.runtime_tag_digest,
                observed_digest=build_id.runtime_tag_digest,
                temperature=(
                    self.config.temperature
                    if self.config.temperature is not None
                    else profile.temperature
                ),
                is_resume=self.config.resume,
            )

        # Resolve judge config without forcing live CLI call during offline --phase infer
        if self._judge_client is not None:
            judge_cfg = self._judge_client.manifest_config()
        else:
            judge_cfg = JudgeManifestConfig(codex_cli_version=None)

        existing_records: list[dict[str, Any]] = []
        completed_keys: set[tuple[str, str, int]] = set()
        truncated_recovered = 0

        if self.config.resume or self.config.phase == "judge":
            if not manifest_path.is_file():
                raise FileNotFoundError(
                    f"Cannot run phase={self.config.phase!r} / resume without existing {manifest_path}"
                )
            existing_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if self.config.o06_leader_only:
                validate_o06_pre_send_config(
                    candidate_profile=profile.candidate_id,
                    repeat_schedule=self.config.repeat_schedule,
                    repeat_schedule_explicit=self.config.repeat_schedule_explicit,
                    verify_pair=self.config.verify_pair,
                    repeat_list=self.config.repeat_list,
                    expected_digest=build_id.runtime_tag_digest,
                    observed_digest=(existing_manifest.get("model") or {}).get("runtime_tag_digest")
                    if isinstance(existing_manifest.get("model"), Mapping)
                    else None,
                    temperature=self.config.temperature,
                    manifest=existing_manifest,
                    expected_plan=plan_full,
                    is_resume=True,
                )
            _verify_resume_manifest_compatibility(
                existing_manifest,
                expected_model=build_id.manifest_dict(),
                expected_prompt_hashes=prompt_hashes,
                expected_dataset_hash=plan_full.dataset_hash,
                expected_prompt_candidate=resolved_prompt_cand,
                expected_handle_variant=resolved_handle_var,
                expected_repeat_schedule=plan_full.repeat_schedule,
                expected_repeat_schedule_hash=plan_full.repeat_schedule_hash,
                expected_promoted_to_3x=plan_full.promoted_to_3x,
                expected_split=resolved_split,
            )
            existing_records, completed_keys, truncated_recovered = _extract_existing_completed_keys(obs_path)
            # Backfill any anchored records from observations.jsonl (e.g. after mid-run crash recovery)
            # into bundle_anchors.json so no persisted bundle (including *ssh-key* IDs) is ever unanchored.
            upsert_bundle_anchors(run_dir / "bundle_anchors.json", existing_records)
        else:
            if obs_path.exists():
                obs_path.unlink()
            initial_cov = _compute_coverage_tracking(
                plan_full=plan_full,
                records=[],
                is_partial_slice=(plan_full.slice_name is not None),
                slice_name=plan_full.slice_name,
            )
            manifest_payload = self._build_manifest_payload(
                plan_full=plan_full,
                plan_stage=plan_stage,
                profile=profile,
                prov=prov,
                i10=i10,
                build_id=build_id,
                prompt_hashes=prompt_hashes,
                judge_cfg=judge_cfg,
                coverage=initial_cov,
                prompt_candidate=resolved_prompt_cand,
                handle_variant=resolved_handle_var,
                resolved_split=resolved_split,
                holdout_registry_version=eff_registry_version,
                holdout_contamination_report=holdout_contam_report,
            )
            _atomic_write_json(manifest_path, manifest_payload)

        executed_this_run: list[dict[str, Any]] = []
        skipped_on_resume: list[dict[str, Any]] = []
        stand_resets: list[dict[str, Any]] = []

        # --- PHASE 1: INFER ---
        if self.config.phase in ("infer", "all"):
            if self._item_executor is None and self.config.stand_config is None:
                raise RuntimeError(
                    "No item_executor configured for --phase infer. Provide an item_executor "
                    "(live runner or deterministic offline executor) or stand_config."
                )

            stand_cfg = (
                replace(
                    self.config.stand_config,
                    bundle_export_root=(
                        self.config.stand_config.bundle_export_root
                        if self.config.stand_config.bundle_export_root is not None
                        else ((run_dir / "bundles") if self.config.stand_config.export_bundles else None)
                    ),
                    gpu_rate_usd_per_hour=(
                        self.config.stand_config.gpu_rate_usd_per_hour
                        if self.config.stand_config.gpu_rate_usd_per_hour is not None
                        else self.config.gpu_hourly_rate_usd
                    ),
                    gpu_rate_source=(
                        self.config.stand_config.gpu_rate_source
                        if self.config.stand_config.gpu_rate_source is not None
                        else DEFAULT_GPU_RATE_SOURCE
                    ),
                    prompt_candidate=(
                        self.config.stand_config.prompt_candidate
                        if self.config.stand_config.prompt_candidate is not None
                        else resolved_prompt_cand
                    ),
                    handle_variant=(
                        self.config.stand_config.handle_variant
                        if self.config.stand_config.handle_variant is not None
                        else resolved_handle_var
                    ),
                )
                if self.config.stand_config is not None
                else None
            )
            auto_gpu_cm = (
                open_optional_hardware_gpu_sampler(
                    ssh_target=stand_cfg.gpu_ssh_target,
                    ssh_key=stand_cfg.gpu_ssh_key,
                    interval_ms=stand_cfg.gpu_interval_ms,
                )
                if (
                    stand_cfg is not None
                    and self._gpu_hook.sampler is None
                    and stand_cfg.gpu_ssh_target
                )
                else contextlib.nullcontext(None)
            )
            async with contextlib.AsyncExitStack() as infer_stack:
                infer_stack.enter_context(
                    scoped_eval_variant_env(
                        prompt_candidate=resolved_prompt_cand,
                        handle_variant=resolved_handle_var,
                    )
                )
                auto_sampler = await infer_stack.enter_async_context(auto_gpu_cm)
                prev_sampler = self._gpu_hook.sampler
                if auto_sampler is not None and self._gpu_hook.sampler is None:
                    self._gpu_hook.sampler = auto_sampler
                infer_concurrency = (
                    max(1, int(stand_cfg.infer_concurrency))
                    if stand_cfg is not None and self._item_executor is None
                    else 1
                )
                shared_gpu_slot = asyncio.Lock() if infer_concurrency > 1 else None
                active_executor = (
                    self._item_executor
                    if self._item_executor is not None
                    else build_baseline_stage_executor(
                        profile=profile,
                        tests_dir=eff_tests_dir,
                        stand_config=stand_cfg,
                        gpu_sampler=self._gpu_hook.sampler,
                        gpu_slot=shared_gpu_slot,
                        run_id=self.config.run_id,
                    )
                )
                from stackhand.eval.baseline_executors import is_readonly_concurrent_item

                try:
                    last_stand_stage: tuple[ExecutionStage, int] | None = None
                    if self.config.priority_test_ids:
                        prio_rank = {tid: idx for idx, tid in enumerate(self.config.priority_test_ids)}
                        exec_items = tuple(
                            sorted(
                                (it for it in plan_stage.items if it.test_id in prio_rank),
                                key=lambda it: (it.repeat, prio_rank[it.test_id], it.order_index),
                            )
                        )
                    elif self.config.p4_first_order:
                        exec_items = reorder_plan_items_p4_first(plan_stage.items)
                    elif self.config.option1_order:
                        exec_items = reorder_plan_items_option1(plan_stage.items)
                    elif self.config.stratified_order:
                        exec_items = reorder_plan_items_stratified(
                            plan_stage.items,
                            include_p5=not self.config.skip_stratified_p5,
                        )
                    else:
                        exec_items = plan_stage.items
                    total_items = len(exec_items)
                    live_catch = bool(stand_cfg is not None and stand_cfg.stand_mode == "live")
                    write_lock = asyncio.Lock()
                    infra_threshold = (
                        int(self.config.max_consecutive_infra_failures)
                        if (
                            self.config.max_consecutive_infra_failures is not None
                            and int(self.config.max_consecutive_infra_failures) > 0
                        )
                        else None
                    )
                    consecutive_infra_failures = 0
                    breaker_error: InfrastructureOutageError | None = None
                    deadline_dt: datetime | None = None
                    if self.config.deadline_utc:
                        raw_dl = str(self.config.deadline_utc).strip()
                        if raw_dl.endswith(("Z", "z")):
                            raw_dl = raw_dl[:-1] + "+00:00"
                        deadline_dt = datetime.fromisoformat(raw_dl).astimezone(UTC)

                    async def _ensure_stage_reset(stage: ExecutionStage, repeat: int) -> None:
                        nonlocal last_stand_stage
                        if (
                            self._stand_reset_hook is not None
                            and stage in ("add_server_e2e", "working_e2e", "chains")
                            and last_stand_stage != (stage, repeat)
                        ):
                            last_stand_stage = (stage, repeat)
                            hook_res = self._stand_reset_hook(stage, repeat, run_dir)
                            if inspect.isawaitable(hook_res):
                                hook_res = await hook_res
                            stand_resets.append(dict(hook_res))
                            if live_catch:
                                sys.stderr.write(
                                    f"[stand-reset] stage={stage} r={repeat} "
                                    f"phase={hook_res.get('phase')}\n"
                                )
                                sys.stderr.flush()

                    async def _execute_one(
                        item_idx: int,
                        item: BaselineExecutionItem,
                        *,
                        use_unit_interval_fallback: bool,
                    ) -> None:
                        nonlocal consecutive_infra_failures, breaker_error
                        if breaker_error is not None:
                            return
                        item_build = build_id.with_seed(item.seed)
                        t_item_start = monotonic_ns()
                        interval_ctx = (
                            self._gpu_hook.measure_interval_context()
                            if use_unit_interval_fallback
                            else contextlib.nullcontext([])
                        )
                        raised_exc: BaseException | None = None
                        raw_res: dict[str, Any] | None = None
                        with interval_ctx as gpu_box:
                            try:
                                maybe_res = active_executor(item, item_build, role_prompts, prompt_hashes)
                                if inspect.isawaitable(maybe_res):
                                    raw_res = await maybe_res
                                else:
                                    raw_res = maybe_res
                            except Exception as exc:
                                raised_exc = exc
                                exc_cls = (
                                    classify_infrastructure_outage(
                                        exc,
                                        gpu_measurement=gpu_box[0] if gpu_box else None,
                                    )
                                    if infra_threshold is not None
                                    else InfrastructureOutageClassification(False, None, {})
                                )
                                if not live_catch and not exc_cls.is_outage:
                                    raise
                                err_msg = f"runtime_exception:{type(exc).__name__}:{exc}"
                                sys.stderr.write(
                                    f"[infer {item_idx}/{total_items}] ERROR {item.stage} "
                                    f"{item.test_id}[{item.variant}] r={item.repeat}: {err_msg}\n"
                                )
                                sys.stderr.flush()
                                raw_res = {
                                    "session_id": f"err-{item.order_index}",
                                    "new_events": [],
                                    "completeness": {"complete": False, "reason": err_msg},
                                    "metric_observations": [
                                        {
                                            "test_id": item.test_id,
                                            "test_hash": item.test_hash,
                                            "variant": item.variant,
                                            "repeat": item.repeat,
                                            "seed": item.seed,
                                            "metric": "e2e-expected-state" if item.kind == "e2e" else "runtime",
                                            "status": "incomplete",
                                            "reason": err_msg,
                                            "kind": item.kind,
                                        }
                                    ],
                                    "pending_judge_tasks": [],
                                    "e2e_broken_before_final": False,
                                    "runtime_error": err_msg,
                                }
                        wall_s = (monotonic_ns() - t_item_start) / 1e9

                        assert raw_res is not None
                        raw_events = list(raw_res.get("new_events") or raw_res.get("events") or ())
                        enriched_events, gpu_meas = self._gpu_hook.enrich_model_events(
                            raw_events,
                            gpu_box[0] if gpu_box else None,
                        )

                        # Wave E-F19a circuit-breaker: detect genuine remote LLM/GPU infrastructure outage
                        # BEFORE appending corrupted zero-call records to observations.jsonl / bundle_anchors.json!
                        if infra_threshold is not None:
                            outage_cls = (
                                classify_infrastructure_outage(
                                    raised_exc,
                                    events=enriched_events,
                                    gpu_measurement=gpu_meas,
                                )
                                if raised_exc is not None
                                else classify_infrastructure_outage(
                                    raw_res,
                                    events=enriched_events,
                                    gpu_measurement=gpu_meas,
                                )
                            )
                            if not outage_cls.is_outage and raised_exc is not None:
                                outage_cls = classify_infrastructure_outage(
                                    raw_res,
                                    events=enriched_events,
                                    gpu_measurement=gpu_meas,
                                )
                            if outage_cls.is_outage:
                                async with write_lock:
                                    consecutive_infra_failures += 1
                                    count_now = consecutive_infra_failures
                                    reason_str = outage_cls.reason or "infrastructure_outage"
                                    sys.stderr.write(
                                        f"[infra-outage {count_now}/{infra_threshold}] "
                                        f"{item.stage} {item.test_id}[{item.variant}] r={item.repeat}: "
                                        f"{reason_str} (record NOT persisted so --resume retries cleanly)\n"
                                    )
                                    sys.stderr.flush()
                                    if count_now >= infra_threshold:
                                        err_obj = InfrastructureOutageError(
                                            f"Infrastructure outage circuit-breaker tripped after "
                                            f"{count_now} consecutive outage unit(s) "
                                            f"(threshold={infra_threshold}, last_unit={item.unit_key}, "
                                            f"reason={reason_str}). Stopped scheduling new units; "
                                            f"observations.jsonl and bundle_anchors.json were left clean "
                                            f"for --resume once infrastructure recovers.",
                                            consecutive_failures=count_now,
                                            threshold=infra_threshold,
                                            unit_key=item.unit_key,
                                            reason=reason_str,
                                            details=outage_cls.details,
                                        )
                                        if breaker_error is None:
                                            breaker_error = err_obj
                                        raise breaker_error
                                return

                        e2e_broken = bool(raw_res.get("e2e_broken_before_final", False))
                        raw_pending = list(raw_res.get("pending_judge_tasks") or ())
                        raw_avail_servers = raw_res.get("available_servers")
                        avail_servers = (
                            build_server_passport(raw_avail_servers)
                            if raw_avail_servers is not None
                            else None
                        )
                        metric_obs = [
                            dict(mo)
                            for mo in (raw_res.get("metric_observations") or ())
                            if isinstance(mo, Mapping)
                        ]

                        sanitized_pending: list[dict[str, Any]] = []
                        if e2e_broken:
                            # Hard canon rule (eval-results.md): broken e2e before final reply -> NO judge call!
                            judge_status = "skipped_broken_e2e"
                            has_state = any(mo.get("metric") == "e2e-expected-state" for mo in metric_obs)
                            if not has_state:
                                metric_obs.append(
                                    {
                                        "test_id": item.test_id,
                                        "test_hash": item.test_hash,
                                        "variant": item.variant,
                                        "repeat": item.repeat,
                                        "seed": item.seed,
                                        "metric": "e2e-expected-state",
                                        "status": "fail",
                                        "reason": str(raw_res.get("break_reason") or "e2e_broken_before_final_reply"),
                                        "kind": "e2e",
                                        "session_id": raw_res.get("session_id"),
                                    }
                                )
                            metric_obs = [mo for mo in metric_obs if mo.get("metric") != "e2e"]
                            metric_obs.append(
                                {
                                    "test_id": item.test_id,
                                    "test_hash": item.test_hash,
                                    "variant": item.variant,
                                    "repeat": item.repeat,
                                    "seed": item.seed,
                                    "metric": "e2e",
                                    "status": "fail",
                                    "reason": str(raw_res.get("break_reason") or "e2e_broken_before_final_reply"),
                                    "kind": "e2e",
                                    "session_id": raw_res.get("session_id"),
                                }
                            )
                        elif raw_pending:
                            judge_status = "pending_judge"
                            for t in raw_pending:
                                if not isinstance(t, Mapping):
                                    continue
                                t_copy = dict(t)
                                rubric = str(t_copy.get("rubric") or t_copy.get("metric") or "")
                                metric_name = str(t_copy.get("metric") or rubric)
                                t_raw_servers = (
                                    t_copy.get("available_servers")
                                    if t_copy.get("available_servers") is not None
                                    else raw_avail_servers
                                )
                                t_passport = (
                                    build_server_passport(t_raw_servers)
                                    if t_raw_servers is not None
                                    else None
                                )
                                if t_passport is not None:
                                    t_copy["available_servers"] = t_passport
                                if rubric == "judge-orch-report" and t_passport is not None:
                                    t_copy["material"] = attach_server_passport_to_material(
                                        t_copy.get("material"),
                                        t_passport,
                                    )
                                sanitized_pending.append(t_copy)
                                if not any(mo.get("metric") == metric_name for mo in metric_obs):
                                    pending_mo: dict[str, Any] = {
                                        "test_id": item.test_id,
                                        "test_hash": item.test_hash,
                                        "variant": item.variant,
                                        "repeat": item.repeat,
                                        "seed": item.seed,
                                        "metric": metric_name,
                                        "status": "incomplete",
                                        "reason": "pending_judge",
                                        "kind": item.kind,
                                        "session_id": raw_res.get("session_id"),
                                    }
                                    if isinstance(t_copy.get("turn"), int) and not isinstance(t_copy.get("turn"), bool):
                                        pending_mo["turn"] = int(t_copy["turn"])
                                    if isinstance(t_copy.get("mandatory"), bool):
                                        pending_mo["mandatory"] = t_copy["mandatory"]
                                    metric_obs.append(pending_mo)
                        else:
                            judge_status = "not_required"

                        obs_record: dict[str, Any] = {
                            "test_id": item.test_id,
                            "test_hash": item.test_hash,
                            "variant": item.variant,
                            "repeat": item.repeat,
                            "seed": item.seed,
                            "stage": item.stage,
                            "order_index": item.order_index,
                            "kind": item.kind,
                            "stand": item.stand,
                            "session_id": raw_res.get("session_id") or f"eval-{item.order_index}",
                            "model": item_build.manifest_dict(),
                            "runtime_tag_digest": item_build.runtime_tag_digest,
                            "new_events": enriched_events,
                            "completeness": dict(raw_res.get("completeness") or {"complete": True}),
                            "metric_observations": metric_obs,
                            "rb_results": dict(raw_res.get("rb_results") or {}),
                            "judge_status": judge_status,
                            "pending_judge_tasks": sanitized_pending,
                            "judge_results": dict(raw_res.get("judge_results") or {}),
                            "available_servers": avail_servers,
                            "chain_report": raw_res.get("chain_report"),
                            "system_outcome": raw_res.get("system_outcome"),
                            "gpu_measurement": gpu_meas.to_dict(),
                            "executed_at_utc": datetime.now(UTC).isoformat(),
                        }
                        if raw_res.get("session_ids") is not None:
                            obs_record["session_ids"] = list(raw_res["session_ids"])
                        if raw_res.get("request_id") is not None:
                            obs_record["request_id"] = str(raw_res["request_id"])
                        if raw_res.get("trace_ids") is not None:
                            obs_record["trace_ids"] = [str(t) for t in raw_res["trace_ids"] if t]
                        if raw_res.get("model_dispatch_validations") is not None:
                            obs_record["model_dispatch_validations"] = [
                                dict(v) for v in raw_res["model_dispatch_validations"] if isinstance(v, Mapping)
                            ]
                        if raw_res.get("replay_bundle_path") is not None:
                            obs_record["replay_bundle_path"] = str(raw_res["replay_bundle_path"])
                        if raw_res.get("replay_bundle_inventory_sha256") is not None:
                            obs_record["replay_bundle_inventory_sha256"] = str(
                                raw_res["replay_bundle_inventory_sha256"]
                            )
                        if raw_res.get("pre_cleanup_export_dir") is not None:
                            obs_record["pre_cleanup_export_dir"] = str(raw_res["pre_cleanup_export_dir"])
                        if raw_res.get("runtime_error") is not None:
                            obs_record["runtime_error"] = str(raw_res["runtime_error"])
                        if resolved_split == HOLDOUT_SPLIT_CANONICAL or is_holdout_test_id(item.test_id):
                            obs_record["split"] = HOLDOUT_SPLIT_CANONICAL
                            obs_record["is_closed_holdout"] = True
                        if isinstance(obs_record.get("chain_report"), Mapping):
                            obs_record["chain_report"] = reconcile_chain_report_with_judge(obs_record)

                        async with write_lock:
                            if breaker_error is not None:
                                return
                            consecutive_infra_failures = 0
                            _append_jsonl_crash_safe(obs_path, obs_record)
                            if (
                                obs_record.get("replay_bundle_path")
                                and obs_record.get("replay_bundle_inventory_sha256")
                            ):
                                upsert_bundle_anchors(run_dir / "bundle_anchors.json", (obs_record,))
                            existing_records.append(obs_record)
                            completed_keys.add(item.unit_key)
                            executed_this_run.append(
                                {
                                    "test_id": item.test_id,
                                    "variant": item.variant,
                                    "repeat": item.repeat,
                                    "stage": item.stage,
                                    "seed": item.seed,
                                    "judge_status": judge_status,
                                }
                            )
                            if stand_cfg is not None and stand_cfg.stand_mode == "live":
                                gpu_str = (
                                    f"{gpu_meas.gpu_seconds:.2f}s"
                                    if gpu_meas.gpu_seconds is not None
                                    else "unknown"
                                )
                                sys.stderr.write(
                                    f"[infer {item_idx}/{total_items}] {item.stage} "
                                    f"{item.test_id}[{item.variant}] r={item.repeat} "
                                    f"judge={judge_status} gpu={gpu_str} wall={wall_s:.1f}s\n"
                                )
                                sys.stderr.flush()

                    # Group pending items into sequential vs safe read-only concurrent batches
                    pending_indexed: list[tuple[int, BaselineExecutionItem]] = []
                    for item_idx, item in enumerate(exec_items, start=1):
                        if item.unit_key in completed_keys:
                            skipped_on_resume.append(
                                {"test_id": item.test_id, "variant": item.variant, "repeat": item.repeat}
                            )
                            continue
                        pending_indexed.append((item_idx, item))

                    cursor = 0
                    while cursor < len(pending_indexed):
                        if breaker_error is not None:
                            raise breaker_error
                        if deadline_dt is not None and datetime.now(UTC) >= deadline_dt:
                            sys.stderr.write(
                                f"[deadline] reached {deadline_dt.isoformat()} after "
                                f"{len(completed_keys)}/{total_items} items — stopping cleanly on checkpoint.\n"
                            )
                            sys.stderr.flush()
                            break
                        item_idx, item = pending_indexed[cursor]
                        await _ensure_stage_reset(item.stage, item.repeat)
                        if infer_concurrency > 1 and is_readonly_concurrent_item(item):
                            batch: list[tuple[int, BaselineExecutionItem]] = [(item_idx, item)]
                            cursor += 1
                            while cursor < len(pending_indexed):
                                next_idx, next_item = pending_indexed[cursor]
                                if (
                                    next_item.stage == item.stage
                                    and next_item.repeat == item.repeat
                                    and is_readonly_concurrent_item(next_item)
                                ):
                                    batch.append((next_idx, next_item))
                                    cursor += 1
                                else:
                                    break
                            sem = asyncio.Semaphore(infer_concurrency)

                            async def _bounded_run(
                                idx_i: int,
                                it_i: BaselineExecutionItem,
                                _sem: asyncio.Semaphore = sem,
                            ) -> None:
                                async with _sem:
                                    if breaker_error is not None:
                                        return
                                    if deadline_dt is not None and datetime.now(UTC) >= deadline_dt:
                                        return
                                    await _execute_one(idx_i, it_i, use_unit_interval_fallback=False)

                            batch_results = await asyncio.gather(
                                *(_bounded_run(ix, it) for ix, it in batch),
                                return_exceptions=True,
                            )
                            if breaker_error is not None:
                                raise breaker_error
                            for b_res in batch_results:
                                if isinstance(b_res, BaseException):
                                    raise b_res
                        else:
                            await _execute_one(item_idx, item, use_unit_interval_fallback=True)
                            if breaker_error is not None:
                                raise breaker_error
                            cursor += 1
                finally:
                    self._gpu_hook.sampler = prev_sampler

        # --- PHASE 2: PARALLEL JUDGE (STRICTLY ZERO GPU CALLS) ---
        judged_count = 0
        if self.config.phase in ("judge", "all"):
            j_client = self._judge_client or CodexJudgeClient(codex_bin=self.config.codex_bin)
            judge_cfg = j_client.manifest_config()

            pending_indices = [
                idx
                for idx, rec in enumerate(existing_records)
                if rec.get("judge_status") == "pending_judge" and rec.get("pending_judge_tasks")
            ]
            if pending_indices:
                workers = max(1, int(self.config.judge_workers))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    future_map = {
                        pool.submit(_evaluate_pending_judge_record, existing_records[idx], j_client): idx
                        for idx in pending_indices
                    }
                    total_pending = len(pending_indices)
                    for fut in as_completed(future_map):
                        idx = future_map[fut]
                        existing_records[idx] = fut.result()
                        judged_count += 1
                        if self._judge_client is None:
                            jrec = existing_records[idx]
                            sys.stderr.write(
                                f"[judge {judged_count}/{total_pending}] "
                                f"{jrec.get('test_id')}[{jrec.get('variant')}] r={jrec.get('repeat')} "
                                f"status={jrec.get('judge_status')}\n"
                            )
                            sys.stderr.flush()

                # Atomically rewrite observations.jsonl with completed judge verdicts
                ip_map = load_forbidden_public_ip_map()
                existing_records = [scrub_public_ips(rec, ip_map) for rec in existing_records]
                assert_no_public_ips_or_secrets(
                    existing_records, forbidden_public_ips=ip_map.keys(), path="$.observations"
                )
                lines = [
                    json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
                    for rec in existing_records
                ]
                _atomic_write_text(obs_path, ("\n".join(lines) + "\n") if lines else "")

        # Update manifest with honest coverage tracking and actual judge config
        coverage = _compute_coverage_tracking(
            plan_full=plan_full,
            records=existing_records,
            is_partial_slice=(plan_full.slice_name is not None),
            slice_name=plan_full.slice_name,
        )
        final_manifest = self._build_manifest_payload(
            plan_full=plan_full,
            plan_stage=plan_stage,
            profile=profile,
            prov=prov,
            i10=i10,
            build_id=build_id,
            prompt_hashes=prompt_hashes,
            judge_cfg=judge_cfg,
            coverage=coverage,
            prompt_candidate=resolved_prompt_cand,
            handle_variant=resolved_handle_var,
            resolved_split=resolved_split,
            holdout_registry_version=eff_registry_version,
            holdout_contamination_report=holdout_contam_report,
        )
        _atomic_write_json(manifest_path, final_manifest)

        # Export 100% repeat-1 manual verification ledger (F07-T04)
        spot_check = export_first_pass_manual_verification_ledger(
            run_dir,
            is_canary=self.config.is_canary,
        )

        # Recompute reproducible summary.json strictly from manifest + observations
        summary = recompute_reproducible_summary(
            run_dir,
            gpu_hourly_rate_usd=self.config.gpu_hourly_rate_usd,
            write=True,
        )
        # Attach coverage metadata & series digest integrity proof to summary
        digest_integrity = check_single_digest_series_integrity(run_dir)
        summary["coverage"] = coverage
        summary["series_digest_integrity"] = digest_integrity.to_dict()
        summary["first_pass_manual_verification"] = {
            "total_repeat1_verdicts": spot_check["total_repeat1_verdicts"],
            "exported_verdicts_count": spot_check["exported_verdicts_count"],
            "coverage_ratio": spot_check["coverage_ratio"],
            "ledger_json": "judge-spot-check-r1.json",
            "ledger_md": "judge-spot-check-r1.md",
            "manual_review_summary": spot_check["manual_review_summary"],
        }
        _atomic_write_json(run_dir / "summary.json", summary)

        return {
            "run_id": self.config.run_id,
            "run_dir": str(run_dir),
            "phase": self.config.phase,
            "resumed": self.config.resume,
            "truncated_lines_recovered": truncated_recovered,
            "executed_this_run": executed_this_run,
            "skipped_on_resume": skipped_on_resume,
            "judged_records_count": judged_count,
            "stand_resets": stand_resets,
            "coverage": coverage,
            "series_digest_integrity": digest_integrity.to_dict(),
            "first_pass_manual_verification": summary["first_pass_manual_verification"],
            "summary": summary,
        }

    def run(self) -> dict[str, Any]:
        """Synchronous wrapper around :meth:`arun`."""
        return asyncio.run(self.arun())


__all__ = [
    "BASELINE_PLANNED_REPEATS",
    "CANONICAL_BASELINE_CANDIDATES",
    "DEFAULT_JUDGE_WORKERS",
    "DEFAULT_STAND_REPORTS_DIR",
    "I10_BOUNDARY_OK_TOKENS",
    "I10_BOUNDARY_OVERFLOW_TOKENS",
    "O06_LEADER_CANDIDATE_ID",
    "O06_LEADER_MODEL_TAG",
    "O06_REQUIRED_MANIFEST_SCHEDULE_FIELDS",
    "SCREENING_SLICE_LEAVES",
    "SCREENING_SLICE_SPECS_BY_AXIS",
    "STAGE_EXECUTION_ORDER",
    "AttemptClientFactory",
    "BaselineCycleConfig",
    "BaselineCycleOrchestrator",
    "BaselineCyclePlan",
    "BaselineExecutionItem",
    "CompatibilityBlockedError",
    "ContextGateMode",
    "CoverageStatus",
    "CyclePhaseMode",
    "ExecutionStage",
    "GpuCallMeasurement",
    "GpuIntervalSample",
    "GpuSamplerHook",
    "GpuSamplerProtocol",
    "GpuTimeStatus",
    "I10LongContextVerification",
    "I10StageSummary",
    "InfrastructureOutageClassification",
    "InfrastructureOutageError",
    "ItemExecutorFn",
    "ManualReviewStatus",
    "O06PreSendValidationError",
    "PairCompatibilityVerdict",
    "ProvenanceCompatibilityReport",
    "ResumeCompatibilityError",
    "ScreeningSliceAxis",
    "SeriesDigestIntegrityResult",
    "StandExecutionConfig",
    "StandMode",
    "StandResetHookFn",
    "StaticFakeGpuSampler",
    "assert_no_public_ips_or_secrets",
    "audit_first_pass_manual_verification",
    "build_add_server_e2e_executor",
    "build_baseline_cycle_plan",
    "build_baseline_stage_executor",
    "build_chains_executor",
    "build_default_attempt_client_factory",
    "build_expected_units_by_metric_from_plan",
    "build_live_manifest_spec_factory",
    "build_live_stand_reset_hook",
    "build_node_isolate_executor",
    "build_r1_full_key",
    "build_r1_review_key",
    "build_working_e2e_executor",
    "check_pair_compatibility_for_low_mode",
    "check_single_digest_series_integrity",
    "classify_infrastructure_outage",
    "cleanup_live_stand_hosts_to_i",
    "create_optional_telemetry_recorder",
    "create_turn_runner_with_optional_gpu_sampler",
    "deterministic_seed",
    "discover_hardware_gpu_sampler",
    "export_first_pass_manual_verification_ledger",
    "load_forbidden_public_ip_map",
    "open_optional_hardware_gpu_sampler",
    "prepare_live_stand_m_history",
    "reconcile_chain_report_with_judge",
    "resolve_context_gate",
    "resolve_default_stand_report_path",
    "resolve_holdout_cycle_inputs",
    "resolve_screening_slice_spec",
    "screening_slice_name",
    "scrub_public_ips",
    "turn_runner_supports_gpu_sampler",
    "upsert_bundle_anchors",
    "validate_o06_pre_send_config",
    "validate_o06_request_payload",
    "verify_candidate_provenance",
    "verify_i10_long_context",
]

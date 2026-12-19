"""Strict v2 ``O-04`` replay bundle exporter and full-task offline replay runner (Wave ``E-F15``).

Implements ``docs/plans/O/O-04.md`` (``04.1``–``04.7``, ``O-04-T01``–``O-04-T11``) strictly over
real production Group A/H/I/U boundaries and ``stackhand.observability.replay_bundle``:
- ``export_strict_v2_replay_bundle_from_journal``: exports all 8 required v2 files +
  ``bundle_inventory.json`` BEFORE SQLite reset / VM cleanup, preserving nullable
  ``model_dispatch_validations`` (never coercing ``None -> 0``), separating ``scenario_ticks``
  from ``original_timing`` (``observed_at_utc``, ``duration_ns``, ``wait_ns``, ``minimal_e2e_ns``),
  and strictly rejecting ``env="client"``.
- ``replay_trace_strict`` / ``areplay_trace_strict``: verifies bundle integrity, external
  ``BundleRegistryAnchor`` hash, full-scope ``seq`` continuity, and 12-axis manifest compatibility
  BEFORE entering any graph; replays ONLY the target ``trace_id`` through real production
  ``work_graph`` (using Group A's ``A-13`` ``seed_work_graph_at_wait_prompt`` for multi-request
  resumption), ``local_agent``, ``add_graph`` (using ``ReplaySentinelCredentials`` + fresh
  in-memory SQLite), or direct-entry ``run_node_isolate_variant`` / ``run_system_i06_scenario``;
  enforces pre-pop model request verification (semantic JSON + raw bytes via
  ``compare_json_and_raw_bytes``), pre-advance handle matching by ``(session_id, run_id, call_id)``
  via ``HandleReplayCallContext``, ``O-03-T11`` interrupted-delegate closing-evidence verification,
  provable 5-boundary ``ReplayIsolationGuard`` isolation, bundle immutability, and zero secret or
  private-message leakage in the output report.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal, NoReturn

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.orm import Session

from stackhand.agents import (
    AddGraphDeps,
    HandleExecutionOutput,
    HandleReplayCallContext,
    InstructionTemplate,
    ReplaySentinelCredentials,
    WorkGraphDeps,
    WorkGraphState,
    compile_add_graph,
    compile_work_graph,
    load_curator_prompt,
    load_inspector_prompt,
    load_local_agent_prompt,
    load_orchestrator_prompt,
    mark_replay_propagating_exception,
    seed_work_graph_at_wait_prompt,
    work_state_from_dict,
)
from stackhand.agents.observability import extract_telemetry_meta_dict
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import InstallReceipt
from stackhand.app.install import (
    CompensationReceipt,
    InstallManifestSpec,
    RequiredSourceSpec,
    RightsRecheckResult,
)
from stackhand.app.journal import (
    JournalEventRow,
    JournalStore,
    RequestRecordRow,
    RequestWaitRow,
    assert_no_secrets,
    redact_secrets,
)
from stackhand.app.servers import LocalAgentProjection, ServerRepository
from stackhand.eval.package import LoadedPackage, LoadedVariant
from stackhand.eval.runner import (
    read_dispatch_validations_from_journal,
    run_node_isolate_variant,
    run_system_i06_scenario,
)
from stackhand.handles import (
    HANDLES_BY_NAME,
    HandleError,
    HandleExecutor,
    HostReader,
    HostRuntimeContext,
    Observation,
    TransportFailure,
    get_handle,
    validate_handle_arguments,
)
from stackhand.handles.telemetry import build_validation_error_meta
from stackhand.inference import (
    LOCAL_TOOL_CALL_IDS_KEY,
    QWEN38_27B_PROFILE,
    RAW_TOOL_CALLS_KEY,
    AttemptOutcome,
    ContextBudgetResult,
    Failure,
    ModelConfig,
    ModelInput,
    NotSent,
    PreparedRequest,
    Reply,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedQueueExhaustedError,
    ScriptedQueueLeftoverError,
    ScriptedStep,
    SessionCallBudget,
    TurnContext,
    TurnRunner,
)
from stackhand.observability.contracts import (
    normalize_role_name,
)
from stackhand.observability.replay_bundle import (
    BundleImmutabilityResult,
    BundleRegistryAnchor,
    BundleVerificationResult,
    BundleWriteResult,
    ClientBundleExportForbiddenError,
    IsolationCheckReport,
    ObservedReplayStep,
    RawVsSemanticComparison,
    RecordedStepExpectation,
    ReplayClockExhaustedError,
    ReplayComparisonReport,
    ReplayIdQueueExhaustedError,
    ReplayIsolationGuard,
    StrictReplayIdQueue,
    StrictSequenceClock,
    compare_json_and_raw_bytes,
    compare_replay_execution,
    compute_bundle_directory_digest,
    load_and_verify_replay_bundle,
    verify_bundle_immutability,
    write_strict_replay_bundle,
)

# ---------------------------------------------------------------------------
# Helpers: Safe Hashing, Timestamp Parsing & Redaction
# ---------------------------------------------------------------------------


def strict_json_equal(left: Any, right: Any) -> bool:
    """Deep JSON equality treating booleans, ints, and floats as strictly distinct types."""
    if type(left) is not type(right):
        return False
    if isinstance(left, Mapping):
        if left.keys() != right.keys():
            return False
        return all(strict_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, (list, tuple)):
        if len(left) != len(right):
            return False
        return all(strict_json_equal(a, b) for a, b in zip(left, right, strict=True))
    return bool(left == right)


def _to_plain_dict(obj: Any) -> Any:
    """Convert nested dataclasses / MappingProxyType / tuples into pure JSON-safe Python primitives."""
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if hasattr(obj, "to_dict") and callable(obj.to_dict):
        return _to_plain_dict(obj.to_dict())
    if is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _to_plain_dict(getattr(obj, f.name)) for f in fields(obj)}
    if isinstance(obj, Mapping):
        return {str(k): _to_plain_dict(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [_to_plain_dict(v) for v in obj]
    return str(obj)


def _sha256_text(text: str | None) -> str | None:
    if text is None:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _parse_iso_utc(value: str) -> datetime:
    raw = value.strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _canonical_json_str(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _safe_ref_for_report(value: Any) -> str:
    """Produce a secret-free, private-text-free reference string for replay reports."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        if len(value) <= 64 and "\n" not in value and " " not in value and "BEGIN " not in value:
            return value
        return f"sha256:{_sha256_text(value)} len={len(value)}"
    encoded = _canonical_json_str(value)
    return f"sha256:{_sha256_text(encoded)} len={len(encoded)}"


def _extract_event_payload(ev: Mapping[str, Any]) -> dict[str, Any]:
    raw = ev.get("payload")
    return dict(raw) if isinstance(raw, Mapping) else {}


def _find_canaries_in_obj(value: Any, canaries: Sequence[str], *, path: str = "$") -> list[str]:
    if not canaries:
        return []
    hits: list[str] = []
    if isinstance(value, str):
        for c in canaries:
            if c and c in value:
                hits.append(f"{path}:canary_leaked")
        return hits
    if isinstance(value, Mapping):
        for k, v in value.items():
            hits.extend(_find_canaries_in_obj(str(k), canaries, path=f"{path}.{k}"))
            hits.extend(_find_canaries_in_obj(v, canaries, path=f"{path}.{k}"))
        return hits
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        for idx, item in enumerate(value):
            hits.extend(_find_canaries_in_obj(item, canaries, path=f"{path}[{idx}]"))
    return hits


# ---------------------------------------------------------------------------
# Strict Replay Exceptions (Marked Propagating Through Group A Graphs)
# ---------------------------------------------------------------------------


class StrictReplayDivergenceError(RuntimeError):
    """Raised immediately before consuming the next queued model/handle response on mismatch."""

    def __init__(
        self,
        *,
        step_index: int,
        step_id: str,
        field: str,
        divergence_kind: str,
        expected_ref: str,
        actual_ref: str,
        detail: str,
        raw_vs_semantic: RawVsSemanticComparison | None = None,
        detected_before_next_model: bool = True,
    ) -> None:
        super().__init__(detail)
        self.step_index = step_index
        self.step_id = step_id
        self.field = field
        self.divergence_kind = divergence_kind
        self.expected_ref = expected_ref
        self.actual_ref = actual_ref
        self.detail = detail
        self.raw_vs_semantic = raw_vs_semantic
        self.detected_before_next_model = detected_before_next_model
        mark_replay_propagating_exception(self)


class StrictReplayInsufficientDataError(RuntimeError):
    """Raised when mandatory recorded evidence (closing event, receipt, snapshot) is missing."""

    def __init__(self, reason: str, *, step_id: str | None = None, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.step_id = step_id
        self.detail = detail or reason
        mark_replay_propagating_exception(self)


# ---------------------------------------------------------------------------
# Part 1: Strict v2 O-04 Bundle Exporter (Pre-Reset Export from JournalStore)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StrictBundleExportResult:
    """Result of exporting a strict v2 ``O-04`` bundle from SQLite ``JournalStore``."""

    write_result: BundleWriteResult
    bundle_dir: Path
    inventory_sha256: str
    trace_ids: tuple[str, ...]
    model_dispatch_validations: list[dict[str, Any]]
    scope_keys: tuple[tuple[str, str], ...]


def _serialize_journal_row_for_bundle(row: JournalEventRow) -> dict[str, Any]:
    raw_payload = row.payload
    if isinstance(raw_payload, str):
        payload = json.loads(raw_payload) if raw_payload else {}
    elif isinstance(raw_payload, Mapping):
        payload = dict(raw_payload)
    else:
        payload = {}
    if not isinstance(payload, dict):
        payload = {"value": payload}
    if row.kind == "model.finished":
        status = payload.get("status")
        if status == "ok":
            payload.setdefault("reply_received", True)
        elif "reply_received" not in payload:
            payload["reply_received"] = False
    return {
        "event_id": row.event_id,
        "scope_kind": row.scope_kind,
        "scope_id": row.scope_id,
        "seq": int(row.seq),
        "public_seq": int(row.public_seq) if row.public_seq is not None else None,
        "kind": row.kind,
        "ts": row.ts,
        "observed_at_utc": row.observed_at_utc,
        "request_id": row.request_id,
        "trace_id": row.trace_id,
        "span_id": row.span_id,
        "parent_span_id": row.parent_span_id,
        "trace_mode": row.trace_mode,
        "clock_source": row.clock_source,
        "duration_ns": row.duration_ns,
        "duration_reason": row.duration_reason,
        "sli_excluded": bool(row.sli_excluded),
        "role": row.role,
        "turn_id": row.turn_id,
        "run_id": row.run_id,
        "call_id": row.call_id,
        "parent_call_id": row.parent_call_id,
        "model_call_id": row.model_call_id,
        "attempt_no": row.attempt_no,
        "server_id": row.server_id,
        "operation_id": row.operation_id,
        "message_id": row.message_id,
        "is_fixture": bool(row.is_fixture),
        "fixture_ref": row.fixture_ref,
        "env": row.env,
        "series_id": row.series_id,
        "payload": payload,
    }


def _build_trace_tree_for_events(
    events: Sequence[Mapping[str, Any]],
    request_rows: Sequence[RequestRecordRow],
) -> dict[str, Any]:
    """Build valid single-root ``trace_tree.json`` for every observed trace in ``events``."""
    events_by_trace: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    trace_order: list[str] = []
    for ev in events:
        tid = ev.get("trace_id")
        if isinstance(tid, str) and tid.strip():
            if tid not in events_by_trace:
                trace_order.append(tid)
            events_by_trace[tid].append(ev)

    req_by_trace: dict[str, RequestRecordRow] = {}
    for req in request_rows:
        if req.trace_id and req.trace_id not in req_by_trace:
            req_by_trace[req.trace_id] = req

    traces_out: list[dict[str, Any]] = []
    for tid in trace_order:
        t_events = events_by_trace[tid]
        real_span_events = [
            ev for ev in t_events if isinstance(ev.get("span_id"), str) and str(ev["span_id"]).strip()
        ]
        spans: list[dict[str, Any]] = []
        root_span_id: str | None = None

        if real_span_events:
            seen_spans: dict[str, dict[str, Any]] = {}
            for ev in real_span_events:
                sp_id = str(ev["span_id"])
                if sp_id in seen_spans:
                    continue
                psid = ev.get("parent_span_id")
                entry: dict[str, Any] = {
                    "trace_id": tid,
                    "span_id": sp_id,
                    "parent_span_id": psid if isinstance(psid, str) and psid.strip() else None,
                    "event_id": str(ev["event_id"]),
                }
                if ev.get("parent_call_id") is not None:
                    entry["parent_call_id"] = ev["parent_call_id"]
                seen_spans[sp_id] = entry

            # Ensure single root: if every span points to a request root_span_id not on an event row,
            # add the request root span explicitly.
            all_ids = set(seen_spans.keys())
            missing_parents = {
                str(sp["parent_span_id"])
                for sp in seen_spans.values()
                if sp["parent_span_id"] is not None and sp["parent_span_id"] not in all_ids
            }
            req_row = req_by_trace.get(tid)
            if len(missing_parents) == 1 and not any(sp["parent_span_id"] is None for sp in seen_spans.values()):
                mp = next(iter(missing_parents))
                root_ev = next(
                    (e for e in t_events if e.get("kind") == "request.started"),
                    t_events[0],
                )
                root_entry: dict[str, Any] = {
                    "trace_id": tid,
                    "span_id": mp,
                    "parent_span_id": None,
                    "event_id": str(root_ev["event_id"]),
                }
                if root_ev.get("parent_call_id") is not None:
                    root_entry["parent_call_id"] = root_ev["parent_call_id"]
                spans.append(root_entry)
                root_span_id = mp
            elif (
                req_row is not None
                and isinstance(req_row.root_span_id, str)
                and req_row.root_span_id.strip()
                and req_row.root_span_id in seen_spans
            ):
                root_span_id = req_row.root_span_id
            spans.extend(seen_spans.values())
            if root_span_id is None:
                for sp in spans:
                    if sp["parent_span_id"] is None:
                        root_span_id = sp["span_id"]
                        break
        else:
            # eval_untraced mode: construct deterministic single-root technical tree over all trace events.
            req_start_ev = next(
                (ev for ev in t_events if ev.get("kind") == "request.started"),
                t_events[0],
            )
            root_span_id = f"root-{hashlib.sha256(tid.encode('utf-8')).hexdigest()[:16]}"
            root_entry = {
                "trace_id": tid,
                "span_id": root_span_id,
                "parent_span_id": None,
                "event_id": str(req_start_ev["event_id"]),
            }
            if req_start_ev.get("parent_call_id") is not None:
                root_entry["parent_call_id"] = req_start_ev["parent_call_id"]
            spans.append(root_entry)
            for idx, ev in enumerate(t_events):
                if ev["event_id"] == req_start_ev["event_id"]:
                    continue
                sp_hash = hashlib.sha256(
                    f"{tid}:{ev['scope_kind']}:{ev['scope_id']}:{ev['seq']}:{idx}".encode()
                ).hexdigest()[:16]
                child_entry: dict[str, Any] = {
                    "trace_id": tid,
                    "span_id": f"ev-{sp_hash}",
                    "parent_span_id": root_span_id,
                    "event_id": str(ev["event_id"]),
                }
                if ev.get("parent_call_id") is not None:
                    child_entry["parent_call_id"] = ev["parent_call_id"]
                spans.append(child_entry)

        traces_out.append(
            {
                "trace_id": tid,
                "root_span_id": root_span_id,
                "spans": spans,
            }
        )

    return {"traces": traces_out}


def _extract_recorded_ids_by_trace(events: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, list[str]]]:
    """Extract newly-allocated deterministic IDs per trace strictly from their allocation events."""
    by_trace: dict[str, dict[str, list[str]]] = {}
    fallback_turns_by_trace: dict[str, list[str]] = defaultdict(list)
    for ev in events:
        tid = ev.get("trace_id")
        if not isinstance(tid, str) or not tid.strip():
            continue
        bucket = by_trace.setdefault(
            tid,
            {
                "request_ids": [],
                "run_ids": [],
                "turn_ids": [],
                "model_call_ids": [],
                "call_ids": [],
                "wait_ids": [],
                "operation_ids": [],
                "server_ids": [],
            },
        )
        kind = str(ev.get("kind") or "")
        payload = _extract_event_payload(ev)

        def _add(bkey: str, raw_val: Any, _bucket: dict[str, list[str]] = bucket) -> None:
            if isinstance(raw_val, str) and raw_val.strip() and raw_val not in _bucket[bkey]:
                _bucket[bkey].append(raw_val)

        if kind == "request.started":
            _add("request_ids", ev.get("request_id"))
        if kind == "agent.started":
            _add("run_ids", ev.get("run_id"))
        if kind == "turn.started":
            _add("turn_ids", ev.get("turn_id"))
        elif kind in ("model.started", "model.preflight"):
            tv = ev.get("turn_id")
            if isinstance(tv, str) and tv.strip() and tv not in fallback_turns_by_trace[tid]:
                fallback_turns_by_trace[tid].append(tv)
        if kind in ("model.started", "model.preflight"):
            _add("model_call_ids", ev.get("model_call_id"))
        if kind in ("tool.started", "tool.rejected"):
            _add("call_ids", ev.get("call_id"))
        if kind == "wait.presented":
            _add("wait_ids", payload.get("wait_id"))
        elif kind == "state.write" and payload.get("field_name") == "wait":
            after_s = payload.get("after_safe")
            if isinstance(after_s, Mapping) and after_s.get("open") is True:
                _add("wait_ids", payload.get("wait_id") or after_s.get("wait_id"))
        _add("operation_ids", ev.get("operation_id") or payload.get("operation_id"))
        _add("server_ids", ev.get("server_id") or payload.get("server_id"))

    for tid, bucket in by_trace.items():
        if not bucket["turn_ids"] and fallback_turns_by_trace.get(tid):
            bucket["turn_ids"] = list(fallback_turns_by_trace[tid])
    return by_trace


def _extract_receipts_from_events(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    receipts: list[dict[str, Any]] = []
    for ev in events:
        if ev.get("kind") != "add.step":
            continue
        payload = _extract_event_payload(ev)
        step = str(payload.get("step") or "")
        if step in (
            "install_toolkit",
            "validate_install_receipt",
            "save_server",
            "reconcile_commit",
            "rights_recheck",
            "verify_manifest_rights",
            "compensate",
            "preflight",
        ):
            receipts.append(
                {
                    "event_id": ev.get("event_id"),
                    "trace_id": ev.get("trace_id"),
                    "scope_kind": ev.get("scope_kind"),
                    "scope_id": ev.get("scope_id"),
                    "operation_id": ev.get("operation_id") or payload.get("operation_id"),
                    "server_id": ev.get("server_id") or payload.get("server_id"),
                    "step": step,
                    "outcome": payload.get("outcome"),
                    "payload": dict(payload),
                }
            )
    return receipts


def export_strict_v2_replay_bundle_from_journal(
    journal: JournalStore,
    *,
    output_dir: Path | str,
    scope_keys: Sequence[tuple[str, str]] | None = None,
    bundle_id: str | None = None,
    manifest_extra: Mapping[str, Any] | None = None,
    state_snapshots: Sequence[Mapping[str, Any]] | None = None,
    receipts: Sequence[Mapping[str, Any]] | None = None,
    direct_entry_snapshot: Mapping[str, Any] | None = None,
    raw_secrets: Sequence[str] = (),
    overwrite: bool = True,
) -> StrictBundleExportResult:
    """Export a complete strict v2 ``O-04`` bundle directly from SQLite ``JournalStore`` BEFORE reset.

    - Strictly forbids ``env == "client"`` (raises ``ClientBundleExportForbiddenError``).
    - Exports all 8 required v2 files + ``bundle_inventory.json`` via ``write_strict_replay_bundle``.
    - Preserves nullable ``model_dispatch_validations`` (never coercing ``None -> 0``) and links
      each validation row's ``linked_event_id`` to the matching received ``model.finished`` event
      (preserving the original tool/rejection event ID under ``dispatch_event_id``).
    - Separates ``scenario_ticks`` from ``original_timing`` (``observed_at_utc``, ``duration_ns``,
      ``wait_ns``, ``minimal_e2e_ns``) in ``clocks.json``.
    """
    if journal.env == "client" or (
        isinstance(manifest_extra, Mapping) and manifest_extra.get("env") == "client"
    ):
        raise ClientBundleExportForbiddenError(
            "Strict v2 replay bundle export is strictly forbidden when env='client'."
        )

    out_path = Path(output_dir)
    scope_set = set(scope_keys) if scope_keys is not None else None

    events_out: list[dict[str, Any]] = []
    request_rows: list[RequestRecordRow] = []
    wait_rows: list[RequestWaitRow] = []
    discovered_scopes: list[tuple[str, str]] = []
    seen_scopes: set[tuple[str, str]] = set()

    with Session(journal.engine) as db_session:
        ev_stmt = select(JournalEventRow).order_by(
            JournalEventRow.scope_kind.asc(),
            JournalEventRow.scope_id.asc(),
            JournalEventRow.seq.asc(),
        )
        for row in db_session.scalars(ev_stmt).all():
            skey = (row.scope_kind, row.scope_id)
            if scope_set is not None and skey not in scope_set:
                continue
            if row.env == "client":
                raise ClientBundleExportForbiddenError(
                    f"Refusing to export bundle containing client event {row.event_id!r}."
                )
            if skey not in seen_scopes:
                seen_scopes.add(skey)
                discovered_scopes.append(skey)
            events_out.append(_serialize_journal_row_for_bundle(row))

        req_stmt = select(RequestRecordRow).order_by(
            RequestRecordRow.started_at_utc.asc(),
            RequestRecordRow.request_id.asc(),
        )
        for rrow in db_session.scalars(req_stmt).all():
            skey = (rrow.scope_kind, rrow.scope_id)
            if scope_set is not None and skey not in scope_set:
                continue
            request_rows.append(rrow)

        wait_stmt = select(RequestWaitRow).order_by(
            RequestWaitRow.presented_mono_ns.asc(),
            RequestWaitRow.wait_id.asc(),
        )
        req_id_set = {r.request_id for r in request_rows}
        for wrow in db_session.scalars(wait_stmt).all():
            if scope_set is not None and wrow.request_id not in req_id_set:
                continue
            wait_rows.append(wrow)

    resolved_scopes = tuple(scope_keys) if scope_keys is not None else tuple(discovered_scopes)

    # Read exact SQLite model_dispatch_validations preserving None (never coerce None -> 0!)
    sqlite_validations = read_dispatch_validations_from_journal(
        journal,
        scope_keys=resolved_scopes if resolved_scopes else None,
    )

    # Map (scope_kind, scope_id, model_call_id) -> received model.finished(status='ok') event_id
    model_reply_event_id_by_key: dict[tuple[str, str, str], str] = {}
    for ev in events_out:
        if ev.get("kind") == "model.finished":
            p = _extract_event_payload(ev)
            mcid = ev.get("model_call_id")
            if p.get("status") == "ok" and isinstance(mcid, str) and mcid.strip():
                model_reply_event_id_by_key[(str(ev["scope_kind"]), str(ev["scope_id"]), mcid)] = str(
                    ev["event_id"]
                )

    bundle_validations: list[dict[str, Any]] = []
    for vrow in sqlite_validations:
        vcopy = dict(vrow)
        vkey = (str(vcopy["scope_kind"]), str(vcopy["scope_id"]), str(vcopy["model_call_id"]))
        reply_ev_id = model_reply_event_id_by_key.get(vkey)
        orig_linked = vcopy.get("linked_event_id")
        if orig_linked is not None and orig_linked != reply_ev_id:
            vcopy["dispatch_event_id"] = orig_linked
        if reply_ev_id is not None:
            vcopy["linked_event_id"] = reply_ev_id
        bundle_validations.append(vcopy)

    # Build completeness.json
    events_by_scope: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for ev in events_out:
        events_by_scope[(str(ev["scope_kind"]), str(ev["scope_id"]))].append(ev)

    scopes_meta: list[dict[str, Any]] = []
    for skey in sorted(events_by_scope.keys()):
        sc_evs = sorted(events_by_scope[skey], key=lambda e: int(e["seq"]))
        scopes_meta.append(
            {
                "scope_kind": skey[0],
                "scope_id": skey[1],
                "seq_start": int(sc_evs[0]["seq"]),
                "seq_end": int(sc_evs[-1]["seq"]),
                "event_count": len(sc_evs),
                "first_event_id": str(sc_evs[0]["event_id"]),
                "last_event_id": str(sc_evs[-1]["event_id"]),
                "extraction_verified": True,
            }
        )

    completeness_doc: dict[str, Any] = {
        "schema_version": 2,
        "env": "eval",
        "extraction_verified": True,
        "scopes": scopes_meta,
    }

    # Build trace_tree.json
    trace_tree_doc = _build_trace_tree_for_events(events_out, request_rows)
    trace_ids = tuple(str(t["trace_id"]) for t in trace_tree_doc.get("traces") or ())

    # Build clocks.json separating scenario_ticks from original_timing
    scenario_ticks: list[dict[str, Any]] = [
        {
            "ts": str(ev["ts"]),
            "source": str(ev.get("clock_source") or "scenario_clock"),
            "event_id": str(ev["event_id"]),
            "kind": str(ev["kind"]),
            "trace_id": ev.get("trace_id"),
        }
        for ev in events_out
    ]
    by_request_id: dict[str, dict[str, Any]] = {}
    by_trace_id: dict[str, dict[str, Any]] = {}
    for req in request_rows:
        timing_entry = {
            "request_id": req.request_id,
            "trace_id": req.trace_id,
            "scope_kind": req.scope_kind,
            "scope_id": req.scope_id,
            "request_kind": req.request_kind,
            "eval_unit_ref": req.eval_unit_ref,
            "repeat_no": req.repeat_no,
            "outcome": req.outcome,
            "close_reason": req.close_reason,
            "observed_at_utc": req.started_at_utc,
            "finished_observed_at_utc": req.ended_at_utc,
            "duration_ns": req.duration_ns,
            "duration_reason": req.duration_reason,
            "wait_ns": req.wait_ns,
            "wait_reason": req.wait_reason,
            "minimal_e2e_ns": req.minimal_e2e_ns,
            "minimal_e2e_reason": req.minimal_e2e_reason,
        }
        by_request_id[req.request_id] = timing_entry
        if req.trace_id:
            by_trace_id[req.trace_id] = timing_entry

    primary_req = request_rows[-1] if request_rows else None
    primary_observed = (
        primary_req.started_at_utc
        if primary_req is not None
        else (str(events_out[0]["observed_at_utc"]) if events_out else None)
    )
    clocks_doc: dict[str, Any] = {
        "clock_source": (
            str(events_out[0].get("clock_source") or "scenario_clock")
            if events_out
            else "scenario_clock"
        ),
        "scenario_ticks": scenario_ticks,
        "original_timing": {
            "observed_at_utc": primary_observed,
            "duration_ns": primary_req.duration_ns if primary_req is not None else None,
            "wait_ns": primary_req.wait_ns if primary_req is not None else None,
            "minimal_e2e_ns": primary_req.minimal_e2e_ns if primary_req is not None else None,
            "by_request_id": by_request_id,
            "by_trace_id": by_trace_id,
        },
        "recorded_ids_by_trace": _extract_recorded_ids_by_trace(events_out),
        "waits": [
            {
                "wait_id": w.wait_id,
                "request_id": w.request_id,
                "wait_kind": w.wait_kind,
                "presented_mono_ns": w.presented_mono_ns,
                "resolved_mono_ns": w.resolved_mono_ns,
                "close_kind": w.close_kind,
            }
            for w in wait_rows
        ],
    }

    # Build state_snapshots.json (scrubbing any secrets defensively; preserve exact key order via raw JSON string)
    snaps_out: list[dict[str, Any]] = []
    if state_snapshots:
        for snap in state_snapshots:
            clean_snap = redact_secrets(dict(snap))
            for field_name, raw_field_name in (
                ("snapshot_state", "snapshot_state_raw_json"),
                ("initial_state", "initial_state_raw_json"),
                ("local_server_projections", "local_server_projections_raw_json"),
                ("others", "others_raw_json"),
            ):
                field_val = clean_snap.get(field_name)
                if isinstance(field_val, (Mapping, list)) and raw_field_name not in clean_snap:
                    clean_snap[raw_field_name] = json.dumps(
                        field_val,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
            snaps_out.append(clean_snap)
    if direct_entry_snapshot is not None:
        de_copy = redact_secrets(dict(direct_entry_snapshot))
        de_copy.setdefault("kind", "direct_entry")
        if isinstance(de_copy.get("input_data"), Mapping) and "input_data_raw_json" not in de_copy:
            de_copy["input_data_raw_json"] = json.dumps(
                de_copy["input_data"],
                ensure_ascii=False,
                separators=(",", ":"),
            )
        snaps_out.append(de_copy)

    # Build receipts.json
    receipts_out: list[dict[str, Any]] = []
    if receipts:
        for rc in receipts:
            receipts_out.append(redact_secrets(dict(rc)))
    auto_receipts = _extract_receipts_from_events(events_out)
    existing_ev_ids = {r.get("event_id") for r in receipts_out if r.get("event_id")}
    for ar in auto_receipts:
        if ar.get("event_id") not in existing_ev_ids:
            receipts_out.append(redact_secrets(ar))

    # Build manifest.json
    resolved_bundle_id = bundle_id or (
        f"bundle-{resolved_scopes[0][1]}" if resolved_scopes else "bundle-eval"
    )
    manifest_doc: dict[str, Any] = {
        "schema_version": 2,
        "env": "eval",
        "bundle_id": resolved_bundle_id,
        "series_id": journal.series_id,
        "scopes": [{"scope_kind": sk, "scope_id": sid} for sk, sid in resolved_scopes],
        "trace_ids": list(trace_ids),
    }
    if manifest_extra:
        for k, v in manifest_extra.items():
            if k in ("schema_version", "env"):
                continue
            manifest_doc[str(k)] = redact_secrets(v)

    write_res = write_strict_replay_bundle(
        out_path,
        manifest=manifest_doc,
        events=events_out,
        completeness=completeness_doc,
        trace_tree=trace_tree_doc,
        state_snapshots=snaps_out,
        model_dispatch_validations=bundle_validations,
        receipts=receipts_out,
        clocks=clocks_doc,
        bundle_id=resolved_bundle_id,
        raw_secrets=raw_secrets,
        overwrite=overwrite,
    )
    return StrictBundleExportResult(
        write_result=write_res,
        bundle_dir=out_path,
        inventory_sha256=write_res.inventory_sha256,
        trace_ids=trace_ids,
        model_dispatch_validations=sqlite_validations,
        scope_keys=resolved_scopes,
    )


# ---------------------------------------------------------------------------
# Part 2: Strict Replay Boundary Adapters (Model, ContextGate, Handle, SSH, Add)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _RecordedModelAttempt:
    index: int
    started_event: Mapping[str, Any]
    finished_event: Mapping[str, Any]
    role: str
    scope_kind: str
    scope_id: str
    run_id: str | None
    turn_id: str | None
    model_call_id: str
    attempt_no: int
    sent_http_json: dict[str, Any]
    request_body_sha256: str | None
    status: str


def _reconstruct_attempt_outcome_from_finished(
    finished_event: Mapping[str, Any],
) -> AttemptOutcome:
    """Losslessly reconstruct ``Reply`` or ``Failure`` from a recorded ``model.finished`` event."""
    payload = _extract_event_payload(finished_event)
    status = str(payload.get("status") or "ok")
    elapsed_ns = int(payload.get("elapsed_ns") or 1_000_000)
    http_status = payload.get("http_status")
    if status != "ok":
        detail = str(payload.get("error_detail") or f"recorded_{status}_failure")
        kind_map = {
            "network": "network",
            "timeout": "timeout",
            "http": "http",
            "protocol": "protocol",
        }
        fkind = kind_map.get(status, "protocol")
        return Failure(
            kind=fkind,  # type: ignore[arg-type]
            elapsed_ns=elapsed_ns,
            detail=detail,
            status=int(http_status) if isinstance(http_status, int) else None,
            attempt_id=str(payload.get("attempt_id")) if payload.get("attempt_id") else None,
        )

    out_obj = payload.get("output") if isinstance(payload.get("output"), Mapping) else {}
    content = out_obj.get("content", "")
    if not isinstance(content, str):
        content = str(content)
    raw_tool_calls = list(out_obj.get("tool_calls") or ())
    raw_invalid_calls = list(out_obj.get("invalid_tool_calls") or ())
    raw_ollama_calls = out_obj.get(RAW_TOOL_CALLS_KEY)
    raw_ollama_json = out_obj.get("raw_ollama_tool_calls_json")
    local_ids = out_obj.get(LOCAL_TOOL_CALL_IDS_KEY)
    thinking = payload.get("thinking")

    additional_kwargs: dict[str, Any] = {}
    plain_tool_calls = _to_plain_dict(raw_tool_calls)
    plain_invalid_calls = _to_plain_dict(raw_invalid_calls)

    # Restore exact wire key order from raw_ollama_tool_calls_json when present
    # (write_strict_replay_bundle writes events.json with sort_keys=True!).
    parsed_wire_calls: list[Any] | None = None
    if isinstance(raw_ollama_json, str) and raw_ollama_json.strip():
        try:
            loaded_wire = json.loads(raw_ollama_json)
            if isinstance(loaded_wire, list):
                parsed_wire_calls = loaded_wire
        except json.JSONDecodeError:
            parsed_wire_calls = None

    if parsed_wire_calls is not None:
        additional_kwargs[RAW_TOOL_CALLS_KEY] = parsed_wire_calls
        # Preserve original wire key order inside tool_calls[i]["args"] as well!
        for idx, tc in enumerate(plain_tool_calls):
            if idx < len(parsed_wire_calls) and isinstance(tc, dict) and isinstance(parsed_wire_calls[idx], dict):
                fn_obj = parsed_wire_calls[idx].get("function")
                if isinstance(fn_obj, dict) and isinstance(fn_obj.get("arguments"), dict):
                    tc["args"] = fn_obj["arguments"]
    elif isinstance(raw_ollama_calls, (list, tuple)):
        additional_kwargs[RAW_TOOL_CALLS_KEY] = _to_plain_dict(raw_ollama_calls)
    if isinstance(local_ids, Mapping):
        additional_kwargs[LOCAL_TOOL_CALL_IDS_KEY] = dict(local_ids)
    if isinstance(thinking, str):
        additional_kwargs["reasoning_content"] = thinking

    response_metadata: dict[str, Any] = {}
    if isinstance(out_obj.get("done_reason"), str):
        response_metadata["done_reason"] = out_obj["done_reason"]
    for mkey in (
        "prompt_eval_count",
        "eval_count",
        "total_duration",
        "load_duration",
        "prompt_eval_duration",
        "eval_duration",
    ):
        if payload.get(mkey) is not None:
            response_metadata[mkey] = payload[mkey]

    msg = AIMessage(
        content=content,
        tool_calls=plain_tool_calls,
        invalid_tool_calls=plain_invalid_calls,
        additional_kwargs=additional_kwargs,
        response_metadata=response_metadata,
    )
    return Reply(
        message=msg,
        elapsed_ns=elapsed_ns,
        http_status=int(http_status) if isinstance(http_status, int) else 200,
        attempt_id=str(payload.get("attempt_id")) if payload.get("attempt_id") else None,
        raw_ollama_tool_calls_json=raw_ollama_json if isinstance(raw_ollama_json, str) else None,
    )


class StrictReplayContextGate:
    """Offline ``ContextGateProtocol`` replaying local window budget checks & verifying preflight inputs (``04.3``, ``O-04-T10``)."""

    def __init__(
        self,
        *,
        preflight_events: Sequence[Mapping[str, Any]],
        started_events: Sequence[Mapping[str, Any]],
        profile: Any | None = None,
        tool_schema_mutator: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
        strict_raw_bytes: bool = True,
    ) -> None:
        self._preflights = list(preflight_events)
        self._started = list(started_events)
        self._profile = profile or QWEN38_27B_PROFILE
        self._tool_schema_mutator = tool_schema_mutator
        self._strict_raw_bytes = strict_raw_bytes
        self._preflight_idx = 0
        self._started_idx = 0
        self.preflight_checks: list[dict[str, Any]] = []
        self.budget_source: str = "recorded_window_budget"
        self.captured_divergence: StrictReplayDivergenceError | None = None

    def _raise_divergence(self, err: StrictReplayDivergenceError) -> NoReturn:
        if self.captured_divergence is None:
            self.captured_divergence = err
        raise err

    def check_prepared(
        self,
        prepared: PreparedRequest,
        *,
        num_ctx: int | None = None,
        num_predict: int | None = None,
    ) -> ContextBudgetResult:
        effective_body = prepared.body
        effective_payload = _to_plain_dict(prepared.payload)
        if self._tool_schema_mutator is not None and isinstance(effective_payload.get("tools"), list):
            effective_payload["tools"] = self._tool_schema_mutator(list(effective_payload["tools"]))
            effective_body = json.dumps(
                effective_payload,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")

        actual_sha = hashlib.sha256(effective_body).hexdigest()
        body_text = effective_body.decode("utf-8")

        # Check if the next recorded event is a recorded NotSent / context_overflow preflight
        if self._preflight_idx < len(self._preflights):
            pf_ev = self._preflights[self._preflight_idx]
            pf_payload = _extract_event_payload(pf_ev)
            pf_reason = str(pf_payload.get("reason") or "context_overflow")
            if pf_payload.get("sent") is False and pf_reason == "context_overflow":
                rec_sha = pf_payload.get("request_body_sha256")
                rec_tokens = pf_payload.get("input_tokens")
                rec_reserve = pf_payload.get("reserve")
                rec_limit = pf_payload.get("context_limit")
                ctx = int(rec_limit) if isinstance(rec_limit, int) else int(num_ctx or getattr(self._profile, "num_ctx", 65536))
                pred = int(rec_reserve) if isinstance(rec_reserve, int) else int(num_predict or getattr(self._profile, "num_predict", 8192))
                max_in = ctx - pred

                # Verify prepared body SHA-256 / tool schemas BEFORE accepting the recorded preflight rejection!
                if isinstance(rec_sha, str) and rec_sha.strip() and actual_sha != rec_sha:
                    self._raise_divergence(
                        StrictReplayDivergenceError(
                            step_index=self._preflight_idx,
                            step_id=str(pf_ev.get("event_id") or f"preflight-{self._preflight_idx}"),
                            field="preflight.request_body_sha256",
                            divergence_kind="preflight_input_mismatch",
                            expected_ref=f"sha256:{rec_sha}",
                            actual_ref=f"sha256:{actual_sha}",
                            detail=(
                                f"Preflight context_overflow input changed before consumption: "
                                f"expected request_body_sha256={rec_sha}, got {actual_sha}."
                            ),
                            detected_before_next_model=True,
                        )
                    )

                tokens = int(rec_tokens) if isinstance(rec_tokens, int) else (max_in + 1)
                allowed = tokens <= max_in
                self._preflight_idx += 1
                self.preflight_checks.append(
                    {
                        "event_id": pf_ev.get("event_id"),
                        "model_call_id": pf_ev.get("model_call_id"),
                        "budget_source": self.budget_source,
                        "input_tokens": tokens,
                        "reserve": pred,
                        "num_ctx": ctx,
                        "max_input_tokens": max_in,
                        "allowed": allowed,
                        "request_body_sha256": actual_sha,
                    }
                )
                return ContextBudgetResult(
                    allowed=allowed,
                    prepared=prepared,
                    rendered_prompt=body_text,
                    rendered_sha256=actual_sha,
                    request_body_sha256=actual_sha,
                    input_tokens=tokens,
                    output_reserve=pred,
                    num_ctx=ctx,
                    max_input_tokens=max_in,
                    not_sent=(
                        None
                        if allowed
                        else NotSent(reason="context_overflow", input_tokens=tokens, attempts_sent=0)
                    ),
                    profile=self._profile,
                )

        # Normal admitted call: verify against recorded input_tokens / budget without network
        ctx = int(num_ctx if num_ctx is not None else getattr(self._profile, "num_ctx", 65536))
        pred = int(num_predict if num_predict is not None else getattr(self._profile, "num_predict", 8192))
        max_in = ctx - pred
        rec_tokens_val: int | None = None
        if self._started_idx < len(self._started):
            sp = _extract_event_payload(self._started[self._started_idx])
            if isinstance(sp.get("input_tokens"), int):
                rec_tokens_val = int(sp["input_tokens"])
            self._started_idx += 1
        tokens = rec_tokens_val if rec_tokens_val is not None else max(1, len(body_text) // 4)
        allowed = tokens <= max_in
        self.preflight_checks.append(
            {
                "budget_source": self.budget_source,
                "input_tokens": tokens,
                "reserve": pred,
                "num_ctx": ctx,
                "max_input_tokens": max_in,
                "allowed": allowed,
                "request_body_sha256": actual_sha,
            }
        )
        return ContextBudgetResult(
            allowed=allowed,
            prepared=prepared,
            rendered_prompt=body_text,
            rendered_sha256=actual_sha,
            request_body_sha256=actual_sha,
            input_tokens=tokens,
            output_reserve=pred,
            num_ctx=ctx,
            max_input_tokens=max_in,
            not_sent=(
                None
                if allowed
                else NotSent(reason="context_overflow", input_tokens=tokens, attempts_sent=0)
            ),
            profile=self._profile,
        )


class StrictReplayAttemptClient:
    """Strict ``AttemptClient`` wrapping real ``ScriptedAttemptClient`` with pre-pop verification (``04.3`` / ``04.4``).

    Before popping each recorded response from ``ScriptedAttemptClient``, verifies:
    - ``(role, run_id, turn_id, scope_kind, scope_id, model_call_id, attempt_no)`` (via active context hook)
    - ``messages``, ``tools``/schemas, and ``sent_http_json`` (semantic JSON parity via ``strict_json_equal``)
    - ``request_body_sha256`` and raw JSON bytes (via ``compare_json_and_raw_bytes``, catching
      key-order/formatting drift BEFORE consuming the next response!)
    """

    def __init__(
        self,
        recorded_attempts: Sequence[_RecordedModelAttempt],
        *,
        config: ModelConfig,
        bundle_id: str,
        strict_raw_bytes: bool = True,
        extra_steps: Sequence[ScriptedStep] = (),
        drop_last_step: bool = False,
        on_cancelled_started: Callable[[asyncio.Event], None] | None = None,
    ) -> None:
        self._recorded = list(recorded_attempts)
        self._strict_raw_bytes = strict_raw_bytes
        self._config = config
        self._on_cancelled_started = on_cancelled_started
        self._active_context: TurnContext | None = None
        self._current_attempt_no: int = 0
        self._last_model_call_id: str | None = None
        self.verified_attempts: list[dict[str, Any]] = []
        self.cancel_wait_events: list[asyncio.Event] = []
        self.captured_divergence: StrictReplayDivergenceError | None = None
        self.captured_exhausted: ScriptedQueueExhaustedError | None = None

        steps: list[ScriptedStep] = []
        source_attempts = self._recorded[:-1] if (drop_last_step and self._recorded) else self._recorded
        for rec in source_attempts:
            if rec.status == "cancelled":
                ev = asyncio.Event()
                self.cancel_wait_events.append(ev)
                steps.append(
                    ScriptedStep(
                        outcome=Failure(kind="network", elapsed_ns=1_000_000, detail="cancelled_before_reply"),
                        wait_event=ev,
                    )
                )
            else:
                steps.append(
                    ScriptedStep(outcome=_reconstruct_attempt_outcome_from_finished(rec.finished_event))
                )
        steps.extend(extra_steps)

        self._scripted = ScriptedAttemptClient(
            steps,
            config=config,
            provenance=ScriptedProvenance(
                leaf_version="0.5",
                fixture_ref=f"replay:{bundle_id}",
                test_id=bundle_id,
                variant="replay",
            ),
        )
        self._cursor = 0

    @property
    def is_scripted(self) -> bool:
        return True

    @property
    def config(self) -> ModelConfig:
        return self._scripted.config

    @property
    def provenance(self) -> ScriptedProvenance:
        return self._scripted.provenance

    @property
    def consumed_count(self) -> int:
        return self._scripted.consumed_count

    @property
    def total_steps(self) -> int:
        return self._scripted.total_steps

    @property
    def remaining(self) -> int:
        return self._scripted.remaining

    @property
    def http_requests_count(self) -> int:
        return self._scripted.http_requests_count

    @property
    def exhausted_calls(self) -> int:
        return self._scripted.exhausted_calls

    def set_active_context(self, context: TurnContext | None) -> None:
        self._active_context = context
        if context is not None and context.model_call_id != self._last_model_call_id:
            self._last_model_call_id = context.model_call_id
            self._current_attempt_no = 0

    def bind_context(self, *args: Any, **kwargs: Any) -> TurnContext:
        return self._scripted.bind_context(*args, **kwargs)

    def prepare(self, model_input: ModelInput) -> PreparedRequest:
        return self._scripted.prepare(model_input)

    def assert_complete(self) -> None:
        self._scripted.assert_complete()

    def _verify_before_pop(self, prepared: PreparedRequest) -> _RecordedModelAttempt | None:
        if self._cursor >= len(self._recorded):
            # Let ScriptedAttemptClient raise ScriptedQueueExhaustedError (or consume extra_steps)
            return None
        rec = self._recorded[self._cursor]
        step_id = str(rec.started_event.get("event_id") or f"model-attempt-{self._cursor}")
        self._current_attempt_no += 1

        # 1. Context identity verification (when active TurnContext is observed)
        ctx = self._active_context
        if ctx is not None:
            ctx_role = normalize_role_name(ctx.role)
            if rec.role and ctx_role != rec.role:
                raise StrictReplayDivergenceError(
                    step_index=self._cursor,
                    step_id=step_id,
                    field="model_attempt.role",
                    divergence_kind="context_mismatch",
                    expected_ref=rec.role,
                    actual_ref=ctx_role,
                    detail=f"Model attempt {self._cursor} role mismatch: expected {rec.role!r}, got {ctx_role!r}.",
                )
            if rec.run_id != ctx.run_id:
                raise StrictReplayDivergenceError(
                    step_index=self._cursor,
                    step_id=step_id,
                    field="model_attempt.run_id",
                    divergence_kind="context_mismatch",
                    expected_ref=_safe_ref_for_report(rec.run_id),
                    actual_ref=_safe_ref_for_report(ctx.run_id),
                    detail=f"Model attempt {self._cursor} run_id mismatch: expected {rec.run_id!r}, got {ctx.run_id!r}.",
                )
            if rec.turn_id is not None and ctx.turn_id != rec.turn_id:
                raise StrictReplayDivergenceError(
                    step_index=self._cursor,
                    step_id=step_id,
                    field="model_attempt.turn_id",
                    divergence_kind="context_mismatch",
                    expected_ref=_safe_ref_for_report(rec.turn_id),
                    actual_ref=_safe_ref_for_report(ctx.turn_id),
                    detail=f"Model attempt {self._cursor} turn_id mismatch: expected {rec.turn_id!r}, got {ctx.turn_id!r}.",
                )
            if rec.scope_id and ctx.session_id != rec.scope_id:
                raise StrictReplayDivergenceError(
                    step_index=self._cursor,
                    step_id=step_id,
                    field="model_attempt.scope_id",
                    divergence_kind="context_mismatch",
                    expected_ref=_safe_ref_for_report(rec.scope_id),
                    actual_ref=_safe_ref_for_report(ctx.session_id),
                    detail=f"Model attempt {self._cursor} scope_id mismatch: expected {rec.scope_id!r}, got {ctx.session_id!r}.",
                )
            if rec.model_call_id and ctx.model_call_id != rec.model_call_id:
                raise StrictReplayDivergenceError(
                    step_index=self._cursor,
                    step_id=step_id,
                    field="model_attempt.model_call_id",
                    divergence_kind="context_mismatch",
                    expected_ref=_safe_ref_for_report(rec.model_call_id),
                    actual_ref=_safe_ref_for_report(ctx.model_call_id),
                    detail=(
                        f"Model attempt {self._cursor} model_call_id mismatch: "
                        f"expected {rec.model_call_id!r}, got {ctx.model_call_id!r}."
                    ),
                )
            if rec.attempt_no != self._current_attempt_no:
                raise StrictReplayDivergenceError(
                    step_index=self._cursor,
                    step_id=step_id,
                    field="model_attempt.attempt_no",
                    divergence_kind="context_mismatch",
                    expected_ref=str(rec.attempt_no),
                    actual_ref=str(self._current_attempt_no),
                    detail=(
                        f"Model attempt {self._cursor} attempt_no mismatch: "
                        f"expected {rec.attempt_no}, got {self._current_attempt_no}."
                    ),
                )

        # 2. Semantic messages / tools / sent_http_json comparison BEFORE popping
        actual_payload = dict(prepared.payload)
        if rec.sent_http_json:
            exp_tools = rec.sent_http_json.get("tools")
            act_tools = actual_payload.get("tools")
            if exp_tools is not None and not strict_json_equal(exp_tools, act_tools):
                raise StrictReplayDivergenceError(
                    step_index=self._cursor,
                    step_id=step_id,
                    field="sent_http_json.tools",
                    divergence_kind="tools_schema_mismatch",
                    expected_ref=_safe_ref_for_report(exp_tools),
                    actual_ref=_safe_ref_for_report(act_tools),
                    detail=f"Model attempt {self._cursor} tool schemas diverged before popping response.",
                )

            exp_msgs = rec.sent_http_json.get("messages")
            act_msgs = actual_payload.get("messages")
            if isinstance(exp_msgs, (list, tuple)) and isinstance(act_msgs, (list, tuple)):
                if len(exp_msgs) != len(act_msgs):
                    raise StrictReplayDivergenceError(
                        step_index=self._cursor,
                        step_id=step_id,
                        field="sent_http_json.messages.length",
                        divergence_kind="messages_mismatch",
                        expected_ref=str(len(exp_msgs)),
                        actual_ref=str(len(act_msgs)),
                        detail=(
                            f"Model attempt {self._cursor} message count diverged: "
                            f"expected {len(exp_msgs)}, got {len(act_msgs)}."
                        ),
                    )
                for m_idx, (em, am) in enumerate(zip(exp_msgs, act_msgs, strict=True)):
                    # Check ToolMessage content raw bytes vs semantic JSON explicitly (04.4 / O-04-T07!)
                    if (
                        isinstance(em, Mapping)
                        and isinstance(am, Mapping)
                        and em.get("role") == "tool"
                        and am.get("role") == "tool"
                        and isinstance(em.get("content"), str)
                        and isinstance(am.get("content"), str)
                        and em["content"] != am["content"]
                    ):
                        cmp_tool = compare_json_and_raw_bytes(
                            expected_raw=em["content"],
                            actual_raw=am["content"],
                            label=f"messages[{m_idx}].content",
                        )
                        if cmp_tool.status != "exact_match" and (
                            self._strict_raw_bytes or not cmp_tool.semantic_equal
                        ):
                            div_kind = (
                                "wire_str_raw_bytes"
                                if cmp_tool.status == "key_order_or_formatting_diff"
                                else "wire_str_semantic"
                            )
                            raise StrictReplayDivergenceError(
                                step_index=self._cursor,
                                step_id=step_id,
                                field=f"sent_http_json.messages[{m_idx}].content",
                                divergence_kind=div_kind,
                                expected_ref=f"sha256:{cmp_tool.expected_sha256} len={cmp_tool.expected_byte_len}",
                                actual_ref=f"sha256:{cmp_tool.actual_sha256} len={cmp_tool.actual_byte_len}",
                                detail=(
                                    f"ToolMessage content diverged ({cmp_tool.status}) at message {m_idx} "
                                    f"before popping model attempt {self._cursor}."
                                ),
                                raw_vs_semantic=cmp_tool,
                                detected_before_next_model=True,
                            )
                    if not strict_json_equal(em, am):
                        raise StrictReplayDivergenceError(
                            step_index=self._cursor,
                            step_id=step_id,
                            field=f"sent_http_json.messages[{m_idx}]",
                            divergence_kind="messages_mismatch",
                            expected_ref=_safe_ref_for_report(em),
                            actual_ref=_safe_ref_for_report(am),
                            detail=f"Model attempt {self._cursor} messages[{m_idx}] diverged before popping response.",
                        )

            if not strict_json_equal(rec.sent_http_json, actual_payload):
                # Check raw vs semantic on the full JSON payload
                exp_raw = json.dumps(rec.sent_http_json, ensure_ascii=False, separators=(",", ":"))
                act_raw = prepared.body.decode("utf-8")
                cmp_body = compare_json_and_raw_bytes(
                    expected_raw=exp_raw,
                    actual_raw=act_raw,
                    label="sent_http_json",
                )
                raise StrictReplayDivergenceError(
                    step_index=self._cursor,
                    step_id=step_id,
                    field="sent_http_json",
                    divergence_kind="request_payload_mismatch",
                    expected_ref=f"sha256:{cmp_body.expected_sha256}",
                    actual_ref=f"sha256:{cmp_body.actual_sha256}",
                    detail=f"Model attempt {self._cursor} sent_http_json diverged before popping response.",
                    raw_vs_semantic=cmp_body,
                    detected_before_next_model=True,
                )

        # 3. Exact prepared request_body_sha256 comparison BEFORE popping!
        actual_sha = hashlib.sha256(prepared.body).hexdigest()
        if self._strict_raw_bytes and rec.request_body_sha256 and actual_sha != rec.request_body_sha256:
            cmp_sha: RawVsSemanticComparison | None = None
            if rec.sent_http_json:
                cmp_sha = compare_json_and_raw_bytes(
                    expected_raw=json.dumps(rec.sent_http_json, ensure_ascii=False, separators=(",", ":")),
                    actual_raw=prepared.body.decode("utf-8"),
                    label="prepared_body",
                )
            raise StrictReplayDivergenceError(
                step_index=self._cursor,
                step_id=step_id,
                field="request_body_sha256",
                divergence_kind="request_body_hash",
                expected_ref=f"sha256:{rec.request_body_sha256}",
                actual_ref=f"sha256:{actual_sha}",
                detail=(
                    f"Model attempt {self._cursor} request_body_sha256 mismatch before popping: "
                    f"expected {rec.request_body_sha256}, got {actual_sha}."
                ),
                raw_vs_semantic=cmp_sha,
                detected_before_next_model=True,
            )

        self.verified_attempts.append(
            {
                "index": self._cursor,
                "model_call_id": rec.model_call_id,
                "attempt_no": rec.attempt_no,
                "role": rec.role,
                "turn_id": rec.turn_id,
                "run_id": rec.run_id,
                "request_body_sha256": actual_sha,
                "status": rec.status,
            }
        )
        return rec

    async def attempt_prepared(
        self,
        prepared: PreparedRequest,
        *,
        attempt_id: str | None = None,
    ) -> AttemptOutcome:
        try:
            rec = self._verify_before_pop(prepared)
        except StrictReplayDivergenceError as div_exc:
            if self.captured_divergence is None:
                self.captured_divergence = div_exc
            raise
        cur_idx = self._cursor
        self._cursor += 1
        if rec is not None and rec.status == "cancelled" and self._on_cancelled_started is not None:
            # Notify Stop trigger once the in-flight attempt starts waiting
            ev_idx = sum(1 for r in self._recorded[:cur_idx] if r.status == "cancelled")
            if ev_idx < len(self.cancel_wait_events):
                self._on_cancelled_started(self.cancel_wait_events[ev_idx])
        try:
            return await self._scripted.attempt_prepared(prepared, attempt_id=attempt_id)
        except ScriptedQueueExhaustedError as exc:
            if self.captured_exhausted is None:
                self.captured_exhausted = exc
            mark_replay_propagating_exception(exc)
            raise

    async def attempt(
        self,
        request: ModelInput,
        *,
        attempt_id: str | None = None,
    ) -> AttemptOutcome:
        prepared = self.prepare(request)
        return await self.attempt_prepared(prepared, attempt_id=attempt_id)


class _StrictContextTrackingTurnRunner(TurnRunner):
    """Thin ``TurnRunner`` subclass notifying ``StrictReplayAttemptClient`` of each turn's ``TurnContext``."""

    def __init__(self, attempt_client: StrictReplayAttemptClient, *args: Any, **kwargs: Any) -> None:
        super().__init__(attempt_client, *args, **kwargs)
        self._strict_client = attempt_client

    async def run_turn(
        self,
        request: ModelInput,
        *,
        context: TurnContext,
        admission: Any = None,
        observer: Any = None,
    ) -> Any:
        self._strict_client.set_active_context(context)
        try:
            return await super().run_turn(
                request,
                context=context,
                admission=admission,
                observer=observer,
            )
        finally:
            self._strict_client.set_active_context(None)


@dataclass(frozen=True)
class _RecordedHandleResult:
    event_id: str
    scope_id: str
    run_id: str | None
    call_id: str
    parent_call_id: str | None
    handle_name: str
    args: dict[str, Any]
    outcome: Literal["ok", "error"]
    result_obj: dict[str, Any] | None
    error_obj: dict[str, Any] | None
    wire_str: str | None


class StrictHandleReplayAdapter:
    """Context-aware offline handle replay handler checking all fields BEFORE advancing cursor (``04.5``, ``O-04-T02``)."""

    def __init__(
        self,
        recorded_handles: Sequence[_RecordedHandleResult],
        *,
        bundle_id: str,
        strict_raw_bytes: bool = True,
        wire_override_by_call_id: Mapping[str, str] | None = None,
    ) -> None:
        self._records = list(recorded_handles)
        self._by_key: dict[tuple[str, str | None, str], _RecordedHandleResult] = {
            (r.scope_id, r.run_id, r.call_id): r for r in self._records
        }
        self._bundle_id = bundle_id
        self._strict_raw_bytes = strict_raw_bytes
        self._wire_override_by_call_id = dict(wire_override_by_call_id or {})
        self._consumed_keys: list[tuple[str, str | None, str]] = []
        self.observed_calls: list[dict[str, Any]] = []

    @property
    def expected_count(self) -> int:
        return len(self._records)

    @property
    def consumed_count(self) -> int:
        return len(self._consumed_keys)

    @property
    def remaining(self) -> int:
        return max(0, len(self._records) - len(self._consumed_keys))

    def _validate_and_resolve(
        self,
        *,
        scope_id: str,
        run_id: str | None,
        call_id: str,
        parent_call_id: str | None,
        handle_name: str,
        arguments: Mapping[str, Any],
    ) -> HandleExecutionOutput:
        # 1. Run REAL stackhand.handles semantic validation FIRST (03.5 / O-03-T05)
        args_dict = dict(arguments)
        if handle_name in HANDLES_BY_NAME:
            spec = get_handle(handle_name)
            parsed = spec.arguments.model_validate(args_dict)
            sem_err = validate_handle_arguments(handle_name, parsed)
            if sem_err is not None:
                err_meta = build_validation_error_meta(handle_name, args_dict, sem_err)
                return HandleExecutionOutput(
                    result=sem_err,
                    is_fixture=False,
                    fixture_ref=None,
                    telemetry_meta=err_meta.to_safe_dict(),
                )

        # 2. Exact key lookup by (session_id, run_id, call_id) — NO neighbor fallback! (O-04-T02)
        key = (scope_id, run_id, call_id)
        rec = self._by_key.get(key)
        step_idx = len(self._consumed_keys)
        if rec is None:
            raise StrictReplayDivergenceError(
                step_index=step_idx,
                step_id=f"handle:{call_id}",
                field="handle.lookup_key",
                divergence_kind="handle_not_found",
                expected_ref=f"recorded_keys={len(self._by_key)}",
                actual_ref=f"session={scope_id}:run={run_id}:call={call_id}",
                detail=(
                    f"No recorded handle result for exact key (session_id={scope_id!r}, "
                    f"run_id={run_id!r}, call_id={call_id!r}); neighbor fallback is forbidden."
                ),
            )
        if key in self._consumed_keys:
            raise StrictReplayDivergenceError(
                step_index=step_idx,
                step_id=rec.event_id,
                field="handle.duplicate_consumption",
                divergence_kind="handle_duplicate_call",
                expected_ref="1",
                actual_ref="2",
                detail=f"Recorded handle result {key!r} already consumed.",
            )

        # 3. Verify parent_call_id, handle_name, exact arg JSON types, and window BEFORE advancing!
        if rec.parent_call_id is not None and parent_call_id != rec.parent_call_id:
            raise StrictReplayDivergenceError(
                step_index=step_idx,
                step_id=rec.event_id,
                field="handle.parent_call_id",
                divergence_kind="handle_parent_mismatch",
                expected_ref=_safe_ref_for_report(rec.parent_call_id),
                actual_ref=_safe_ref_for_report(parent_call_id),
                detail=(
                    f"Handle {call_id!r} parent_call_id mismatch: "
                    f"expected {rec.parent_call_id!r}, got {parent_call_id!r}."
                ),
            )
        if rec.handle_name != handle_name:
            raise StrictReplayDivergenceError(
                step_index=step_idx,
                step_id=rec.event_id,
                field="handle.name",
                divergence_kind="handle_name_mismatch",
                expected_ref=rec.handle_name,
                actual_ref=handle_name,
                detail=f"Handle {call_id!r} name mismatch: expected {rec.handle_name!r}, got {handle_name!r}.",
            )
        if not strict_json_equal(rec.args, args_dict):
            rec_win = rec.args.get("window")
            act_win = args_dict.get("window")
            mismatch_field = "handle.window" if not strict_json_equal(rec_win, act_win) else "handle.args"
            raise StrictReplayDivergenceError(
                step_index=step_idx,
                step_id=rec.event_id,
                field=mismatch_field,
                divergence_kind="handle_args_mismatch",
                expected_ref=_safe_ref_for_report(rec_win if mismatch_field == "handle.window" else rec.args),
                actual_ref=_safe_ref_for_report(act_win if mismatch_field == "handle.window" else args_dict),
                detail=f"Handle {handle_name!r} ({call_id!r}) {mismatch_field} diverged before advancing cursor.",
            )

        # 4. Reconstruct exact Observation or HandleError.
        # Because write_strict_replay_bundle serializes events.json with sort_keys=True,
        # rec.result_obj / rec.error_obj have alphabetically sorted nested dict keys, whereas
        # rec.wire_str is an embedded JSON string preserving the original wire key order verbatim.
        # Prefer parsing rec.wire_str for model_validate while strictly verifying semantic parity
        # with rec.result_obj / rec.error_obj (if present) and keeping byte-for-byte wire checks strict!
        parsed_wire_obj: dict[str, Any] | None = None
        if isinstance(rec.wire_str, str) and rec.wire_str.strip():
            try:
                loaded_wire = json.loads(rec.wire_str)
                if isinstance(loaded_wire, dict):
                    parsed_wire_obj = loaded_wire
            except json.JSONDecodeError:
                parsed_wire_obj = None

        if rec.outcome == "error":
            if parsed_wire_obj is not None:
                if rec.error_obj is not None and not strict_json_equal(rec.error_obj, parsed_wire_obj):
                    raise StrictReplayDivergenceError(
                        step_index=step_idx,
                        step_id=rec.event_id,
                        field="handle.error_vs_wire_str",
                        divergence_kind="wire_str_semantic",
                        expected_ref=_safe_ref_for_report(rec.error_obj),
                        actual_ref=_safe_ref_for_report(parsed_wire_obj),
                        detail=f"Handle {handle_name!r} error payload semantically disagrees with recorded wire_str.",
                        detected_before_next_model=True,
                    )
                raw_err: Mapping[str, Any] = parsed_wire_obj
            else:
                raw_err = rec.error_obj or {"code": "infra"}
            typed: Observation | HandleError = HandleError.model_validate(raw_err)
        else:
            if parsed_wire_obj is not None:
                if rec.result_obj is not None and not strict_json_equal(rec.result_obj, parsed_wire_obj):
                    raise StrictReplayDivergenceError(
                        step_index=step_idx,
                        step_id=rec.event_id,
                        field="handle.result_vs_wire_str",
                        divergence_kind="wire_str_semantic",
                        expected_ref=_safe_ref_for_report(rec.result_obj),
                        actual_ref=_safe_ref_for_report(parsed_wire_obj),
                        detail=f"Handle {handle_name!r} result payload semantically disagrees with recorded wire_str.",
                        detected_before_next_model=True,
                    )
                raw_obs: Mapping[str, Any] = parsed_wire_obj
            else:
                raw_obs = rec.result_obj or {}
            typed = Observation.model_validate(raw_obs)

        actual_wire = self._wire_override_by_call_id.get(call_id, typed.wire())
        if rec.wire_str is not None and actual_wire != rec.wire_str:
            cmp_wire = compare_json_and_raw_bytes(
                expected_raw=rec.wire_str,
                actual_raw=actual_wire,
                label="wire_str",
            )
            if cmp_wire.status != "exact_match" and (self._strict_raw_bytes or not cmp_wire.semantic_equal):
                div_kind = (
                    "wire_str_raw_bytes"
                    if cmp_wire.status == "key_order_or_formatting_diff"
                    else "wire_str_semantic"
                )
                raise StrictReplayDivergenceError(
                    step_index=step_idx,
                    step_id=rec.event_id,
                    field="handle.wire_str",
                    divergence_kind=div_kind,
                    expected_ref=f"sha256:{cmp_wire.expected_sha256} len={cmp_wire.expected_byte_len}",
                    actual_ref=f"sha256:{cmp_wire.actual_sha256} len={cmp_wire.actual_byte_len}",
                    detail=f"Handle {handle_name!r} wire_str diverged ({cmp_wire.status}) before next model POST.",
                    raw_vs_semantic=cmp_wire,
                    detected_before_next_model=True,
                )

        # Advance cursor ONLY after all checks pass!
        self._consumed_keys.append(key)
        self.observed_calls.append(
            {
                "event_id": rec.event_id,
                "scope_id": scope_id,
                "run_id": run_id,
                "call_id": call_id,
                "parent_call_id": parent_call_id,
                "handle_name": handle_name,
                "outcome": rec.outcome,
                "wire_sha256": _sha256_text(actual_wire),
            }
        )
        return HandleExecutionOutput(
            result=typed,
            is_fixture=True,
            fixture_ref=f"replay:{self._bundle_id}:{rec.event_id}",
            telemetry_meta=extract_telemetry_meta_dict(typed),
        )

    def __call__(self, ctx: HandleReplayCallContext) -> HandleExecutionOutput:
        return self._validate_and_resolve(
            scope_id=ctx.scope_id,
            run_id=ctx.run_id,
            call_id=ctx.call_id,
            parent_call_id=ctx.parent_call_id,
            handle_name=ctx.handle_name,
            arguments=ctx.arguments,
        )

    def execute_direct_request(
        self,
        req: Any,
        *,
        scope_id: str,
        run_id: str | None,
        parent_call_id: str | None = None,
    ) -> HandleExecutionOutput:
        return self._validate_and_resolve(
            scope_id=scope_id,
            run_id=run_id,
            call_id=str(req.call_id),
            parent_call_id=parent_call_id,
            handle_name=str(req.name),
            arguments=dict(req.arguments),
        )


class _StrictExplodingHandleExecutor(HandleExecutor):
    """Fail-closed ``HandleExecutor`` proving offline replay NEVER falls back to live execution."""

    async def execute(self, name: str, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        raise AssertionError(f"Live HandleExecutor.execute({name!r}) must NEVER run during strict replay.")

    async def execute_with_telemetry(self, name: str, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        raise AssertionError(
            f"Live HandleExecutor.execute_with_telemetry({name!r}) must NEVER run during strict replay."
        )


class StrictReplayHostReader(HostReader):
    """Offline ``HostReader`` replaying ``before_delegate`` and ``recheck_install_rights`` with zero SSH."""

    def __init__(
        self,
        *,
        before_delegate_outcomes: Sequence[Exception | None] = (),
        recheck_error: Exception | None = None,
    ) -> None:
        self._outcomes = list(before_delegate_outcomes)
        self._recheck_error = recheck_error
        self.before_delegate_calls = 0
        self.recheck_calls: list[tuple[tuple[str, ...], float]] = []

    async def before_delegate(
        self,
        timeout_s: float = 30.0,
        *,
        attempt_observer: Any = None,
    ) -> None:
        _ = (timeout_s, attempt_observer)
        idx = self.before_delegate_calls
        self.before_delegate_calls += 1
        outcome = self._outcomes[idx] if idx < len(self._outcomes) else None
        if outcome is not None:
            raise outcome

    async def recheck_install_rights(
        self,
        selected_tags: Iterable[str],
        policies_by_tag: Any,
        *,
        timeout_s: float = 30.0,
        attempt_observer: Any = None,
    ) -> None:
        _ = (policies_by_tag, attempt_observer)
        self.recheck_calls.append((tuple(selected_tags), timeout_s))
        if self._recheck_error is not None:
            raise self._recheck_error


class StrictReplayRightsRechecker:
    """Isolated offline ``RightsRechecker`` accepting ``ReplaySentinelCredentials`` (``04.6`` / ``O-04-T05``)."""

    def __init__(self, results: Sequence[RightsRecheckResult] = ()) -> None:
        self._results = list(results)
        self._idx = 0
        self.calls: list[tuple[str, ...]] = []

    async def recheck(self, credentials: Any, supported_tags: Sequence[str]) -> RightsRecheckResult:
        _ = credentials
        self.calls.append(tuple(supported_tags))
        if self._idx < len(self._results):
            res = self._results[self._idx]
            self._idx += 1
            return res
        return RightsRecheckResult(ok=True)


class StrictReplayInstaller:
    """Isolated offline ``ToolkitInstaller`` returning ONLY recorded receipts from ``receipts.json`` (``04.6``).

    If a required install or compensation receipt is missing from ``receipts.json``, raises
    ``StrictReplayInsufficientDataError`` immediately without fabricating an outcome!
    """

    def __init__(
        self,
        *,
        install_receipts: Sequence[InstallReceipt] = (),
        compensation_receipts: Sequence[CompensationReceipt] = (),
    ) -> None:
        self._install_receipts = list(install_receipts)
        self._comp_receipts = list(compensation_receipts)
        self.install_calls: list[dict[str, Any]] = []
        self.compensate_calls: list[dict[str, Any]] = []
        self.captured_insufficient: StrictReplayInsufficientDataError | None = None

    async def install(
        self,
        *,
        intent: Any,
        credentials: Any,
    ) -> InstallReceipt:
        _ = credentials
        op_id = str(getattr(intent, "operation_id", ""))
        srv_id = str(getattr(intent, "server_id", ""))
        idx = len(self.install_calls)
        self.install_calls.append(
            {
                "operation_id": op_id,
                "server_id": srv_id,
                "manifest_version": str(getattr(intent, "manifest_version", "1")),
            }
        )
        if idx >= len(self._install_receipts):
            err = StrictReplayInsufficientDataError(
                "missing_install_receipt",
                step_id=f"install:{op_id}:{srv_id}",
                detail=(
                    f"Missing recorded install receipt in receipts.json for "
                    f"operation_id={op_id!r}, server_id={srv_id!r}."
                ),
            )
            if self.captured_insufficient is None:
                self.captured_insufficient = err
            raise err
        return self._install_receipts[idx]

    async def compensate(
        self,
        *,
        intent: Any,
        credentials: Any,
    ) -> tuple[str, tuple[str, ...]]:
        _ = credentials
        op_id = str(getattr(intent, "operation_id", ""))
        srv_id = str(getattr(intent, "server_id", ""))
        idx = len(self.compensate_calls)
        self.compensate_calls.append(
            {
                "operation_id": op_id,
                "server_id": srv_id,
                "manifest_version": str(getattr(intent, "manifest_version", "1")),
            }
        )
        if idx >= len(self._comp_receipts):
            err = StrictReplayInsufficientDataError(
                "missing_compensation_receipt",
                step_id=f"compensate:{op_id}:{srv_id}",
                detail=(
                    f"Missing recorded compensation receipt in receipts.json for "
                    f"operation_id={op_id!r}, server_id={srv_id!r}."
                ),
            )
            if self.captured_insufficient is None:
                self.captured_insufficient = err
            raise err
        comp = self._comp_receipts[idx]
        return (comp.outcome, tuple(comp.residual))


# ---------------------------------------------------------------------------
# Part 3: Strict Replay Report & Runner (`replay_trace_strict`)
# ---------------------------------------------------------------------------


StrictReplayStatus = Literal[
    "matched",
    "diverged",
    "rejected",
    "inspect_only",
    "insufficient_data",
]


@dataclass(frozen=True)
class StrictReplayReport:
    """Auditable, secret-free report from ``replay_trace_strict`` (``O-04`` / ``O-04-T01..T11``)."""

    trace_id: str
    bundle_dir: str
    bundle_id: str | None
    status: StrictReplayStatus
    full_replay_verified: bool
    inspect_only: bool
    replay_mode: str | None
    entered_graph: bool
    verification_ok: bool
    verification_issues: tuple[dict[str, Any], ...] = ()
    manifest_compatibility: dict[str, Any] | None = None
    immutability: dict[str, Any] | None = None
    isolation: dict[str, Any] | None = None
    comparison: dict[str, Any] | None = None
    first_divergence: dict[str, Any] | None = None
    insufficient_data_reason: str | None = None
    original_timing: dict[str, Any] | None = None
    original_dispatch_validations: tuple[dict[str, Any], ...] = ()
    control_dispatch_validations: tuple[dict[str, Any], ...] = ()
    original_validations_incomplete: bool = False
    missing_original_validations: tuple[str, ...] = ()
    model_queue_usage: dict[str, Any] = field(default_factory=dict)
    handle_queue_usage: dict[str, Any] = field(default_factory=dict)
    preflight_checks: tuple[dict[str, Any], ...] = ()
    expected_outcome: str | None = None
    actual_outcome: str | None = None
    expected_close_reason: str | None = None
    actual_close_reason: str | None = None
    expected_final_reply_sha256: str | None = None
    actual_final_reply_sha256: str | None = None
    final_reply_matched: bool | None = None
    original_verdict_preserved: bool = True
    replay_journal_sli_excluded: bool = True
    replayed_event_count: int = 0
    replayed_fixture_count: int = 0
    executed_child_runs: tuple[str, ...] = ()
    consent_count: int = 0
    install_count: int = 0
    compensation_count: int = 0
    saved_server_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _extract_model_attempts_for_trace(
    trace_events: Sequence[Mapping[str, Any]],
) -> tuple[list[_RecordedModelAttempt], list[Mapping[str, Any]]]:
    """Pair ``model.started`` and ``model.finished`` events in exact sequence order, plus ``model.preflight``."""
    preflights: list[Mapping[str, Any]] = []
    started_queue: dict[tuple[str, int], list[Mapping[str, Any]]] = defaultdict(list)
    ordered_attempts: list[_RecordedModelAttempt] = []
    started_order: list[Mapping[str, Any]] = []

    for ev in trace_events:
        kind = ev.get("kind")
        if kind == "model.preflight":
            preflights.append(ev)
        elif kind == "model.started":
            p = _extract_event_payload(ev)
            mcid = str(ev.get("model_call_id") or "")
            att = int(ev.get("attempt_no") or p.get("attempt_no") or 1)
            started_queue[(mcid, att)].append(ev)
            started_order.append(ev)
        elif kind == "model.finished":
            p = _extract_event_payload(ev)
            mcid = str(ev.get("model_call_id") or "")
            att = int(ev.get("attempt_no") or p.get("attempt_no") or 1)
            q = started_queue.get((mcid, att))
            if not q:
                continue
            st_ev = q.pop(0)
            st_payload = _extract_event_payload(st_ev)
            sent_http = st_payload.get("sent_http_json")
            ordered_attempts.append(
                _RecordedModelAttempt(
                    index=len(ordered_attempts),
                    started_event=st_ev,
                    finished_event=ev,
                    role=normalize_role_name(str(st_ev.get("role") or ev.get("role") or "orchestrator")),
                    scope_kind=str(st_ev.get("scope_kind") or "session"),
                    scope_id=str(st_ev.get("scope_id") or ""),
                    run_id=st_ev.get("run_id"),
                    turn_id=st_ev.get("turn_id"),
                    model_call_id=mcid,
                    attempt_no=att,
                    sent_http_json=dict(sent_http) if isinstance(sent_http, Mapping) else {},
                    request_body_sha256=(
                        str(st_payload["request_body_sha256"])
                        if isinstance(st_payload.get("request_body_sha256"), str)
                        else None
                    ),
                    status=str(p.get("status") or "ok"),
                )
            )
    return ordered_attempts, preflights


def _extract_handle_results_for_trace(
    trace_events: Sequence[Mapping[str, Any]],
) -> list[_RecordedHandleResult]:
    out: list[_RecordedHandleResult] = []
    for ev in trace_events:
        if ev.get("kind") != "tool.finished":
            continue
        p = _extract_event_payload(ev)
        name = str(p.get("name") or "")
        if "." not in name:
            continue
        outcome_raw = str(p.get("outcome") or "ok")
        outcome: Literal["ok", "error"] = "error" if outcome_raw == "error" else "ok"
        res_obj = p.get("result") if isinstance(p.get("result"), Mapping) else None
        err_obj = p.get("error") if isinstance(p.get("error"), Mapping) else None
        # Skip pre-execution invalid-param rejections (they run real validate_handle_arguments in replay!)
        if outcome == "error" and isinstance(err_obj, Mapping) and err_obj.get("code") == "invalid-param":
            tmeta = p.get("telemetry_meta")
            if isinstance(tmeta, Mapping) and tmeta.get("pre_execution_invalid_param") is True:
                continue
            if not ev.get("is_fixture"):
                continue
        out.append(
            _RecordedHandleResult(
                event_id=str(ev["event_id"]),
                scope_id=str(ev.get("scope_id") or ""),
                run_id=ev.get("run_id"),
                call_id=str(ev.get("call_id") or ""),
                parent_call_id=ev.get("parent_call_id"),
                handle_name=name,
                args=dict(p.get("args") or {}) if isinstance(p.get("args"), Mapping) else {},
                outcome=outcome,
                result_obj=dict(res_obj) if res_obj is not None else None,
                error_obj=dict(err_obj) if err_obj is not None else None,
                wire_str=str(p["wire_str"]) if isinstance(p.get("wire_str"), str) else None,
            )
        )
    return out


def _extract_before_delegate_outcomes(
    trace_events: Sequence[Mapping[str, Any]],
) -> list[Exception | None]:
    """Derive ordered ``HostReader.before_delegate`` outcomes strictly from recorded events (``O-04-T04``)."""
    started_parent_call_ids: set[str] = {
        str(ev["parent_call_id"])
        for ev in trace_events
        if ev.get("kind") == "agent.started" and isinstance(ev.get("parent_call_id"), str)
    }
    delegate_finish_by_cid: dict[str, Mapping[str, Any]] = {}
    delegate_starts: list[str] = []
    for ev in trace_events:
        kind = ev.get("kind")
        p = _extract_event_payload(ev)
        if kind == "tool.started" and p.get("name") == "delegate" and isinstance(ev.get("call_id"), str):
            delegate_starts.append(str(ev["call_id"]))
        elif kind == "tool.finished" and p.get("name") == "delegate" and isinstance(ev.get("call_id"), str):
            delegate_finish_by_cid[str(ev["call_id"])] = ev

    outcomes: list[Exception | None] = []
    for cid in delegate_starts:
        if cid in started_parent_call_ids:
            outcomes.append(None)
            continue
        fin = delegate_finish_by_cid.get(cid)
        if fin is not None:
            fp = _extract_event_payload(fin)
            err = fp.get("error") if isinstance(fp.get("error"), Mapping) else None
            if err is None and isinstance(fp.get("wire_str"), str):
                try:
                    wire_parsed = json.loads(fp["wire_str"])
                    if isinstance(wire_parsed, Mapping) and isinstance(wire_parsed.get("error"), Mapping):
                        err = wire_parsed["error"]
                except json.JSONDecodeError:
                    err = None
            if fp.get("outcome") == "error" and isinstance(err, Mapping) and err.get("code") == "infra":
                subcode = str(err.get("subcode") or "unreachable")
                comment = str(err.get("comment") or "Pre-delegate SSH failure in replay.")
                example = str(err.get("example") or "")
                outcomes.append(TransportFailure(subcode, comment, example))  # type: ignore[arg-type]
                continue
        outcomes.append(None)
    return outcomes


def _check_interrupted_delegate_closing_evidence(
    trace_events: Sequence[Mapping[str, Any]],
) -> str | None:
    """Verify ``O-03-T11`` / ``O-04-T09``: open delegate without ``tool.finished`` MUST have ``session.closed``."""
    delegate_started_cids: set[str] = set()
    delegate_finished_cids: set[str] = set()
    has_session_closed = False
    for ev in trace_events:
        kind = ev.get("kind")
        p = _extract_event_payload(ev)
        if kind == "tool.started" and p.get("name") == "delegate" and isinstance(ev.get("call_id"), str):
            delegate_started_cids.add(str(ev["call_id"]))
        elif kind == "tool.finished" and p.get("name") == "delegate" and isinstance(ev.get("call_id"), str):
            delegate_finished_cids.add(str(ev["call_id"]))
        elif kind == "session.closed":
            has_session_closed = True

    unclosed_delegates = delegate_started_cids - delegate_finished_cids
    if unclosed_delegates and not has_session_closed:
        return (
            f"Missing session.closed closing evidence for interrupted delegate call(s) "
            f"{sorted(unclosed_delegates)} (O-04-T09)."
        )
    return None


def _extract_final_reply_and_close_from_events(
    events: Sequence[Mapping[str, Any]],
) -> tuple[str | None, str | None]:
    final_reply: str | None = None
    close_reason: str | None = None
    for ev in events:
        kind = ev.get("kind")
        p = _extract_event_payload(ev)
        if kind == "session.closed" and isinstance(p.get("reason"), str):
            close_reason = str(p["reason"])
        elif kind == "tool.finished" and p.get("outcome") == "ok":
            tname = str(p.get("name") or "")
            args = p.get("args") if isinstance(p.get("args"), Mapping) else {}
            if tname in ("answer-user", "reject", "answer", "escalate") and isinstance(args.get("text"), str):
                final_reply = str(args["text"])
            elif tname in ("ask-user", "QA") and isinstance(args.get("question"), str):
                final_reply = str(args["question"])
            elif tname == "deny" and isinstance(args.get("reason"), str):
                final_reply = str(args["reason"])
    return final_reply, close_reason


def _extract_step_expectations_from_events(
    events: Sequence[Mapping[str, Any]],
    validations_by_mcid: Mapping[str, Mapping[str, Any]],
    *,
    as_observed: bool = False,
) -> list[RecordedStepExpectation] | list[ObservedReplayStep]:
    cls = ObservedReplayStep if as_observed else RecordedStepExpectation
    out: list[Any] = []
    idx = 0
    for ev in events:
        kind = str(ev.get("kind") or "")
        p = _extract_event_payload(ev)
        if kind == "model.started":
            mcid = str(ev.get("model_call_id") or "")
            out.append(
                cls(
                    step_index=idx,
                    step_id=f"model:{mcid}:a{ev.get('attempt_no') or 1}",
                    node_name=f"{ev.get('role') or 'role'}_model_attempt",
                    request_body_sha256=(
                        str(p["request_body_sha256"])
                        if isinstance(p.get("request_body_sha256"), str)
                        else None
                    ),
                    consumes_model_response=True,
                )
            )
            idx += 1
        elif kind == "model.finished":
            mcid = str(ev.get("model_call_id") or "")
            out_obj = p.get("output") if isinstance(p.get("output"), Mapping) else {}
            raw_tc_json = out_obj.get("raw_ollama_tool_calls_json")
            dv_row = validations_by_mcid.get(mcid)
            dv_clean = (
                {
                    "format_valid": dv_row.get("format_valid"),
                    "fmt_json": dv_row.get("fmt_json"),
                    "fmt_schema": dv_row.get("fmt_schema"),
                    "executed": dv_row.get("executed"),
                }
                if dv_row is not None
                else None
            )
            out.append(
                cls(
                    step_index=idx,
                    step_id=f"model_fin:{mcid}:a{ev.get('attempt_no') or 1}",
                    node_name=f"{ev.get('role') or 'role'}_model_finished",
                    raw_ollama_tool_calls_json=(
                        raw_tc_json if isinstance(raw_tc_json, str) else None
                    ),
                    dispatch_validation=dv_clean,
                    outcome=str(p.get("status") or "ok"),
                )
            )
            idx += 1
        elif kind == "tool.finished":
            tname = str(p.get("name") or "")
            cid = str(ev.get("call_id") or "")
            wstr = p.get("wire_str")
            raw_wire_cmp: str | None = None
            if isinstance(wstr, str):
                try:
                    json.loads(wstr)
                    raw_wire_cmp = wstr
                except json.JSONDecodeError:
                    raw_wire_cmp = json.dumps({"plain_text": wstr}, ensure_ascii=False, separators=(",", ":"))
            args = p.get("args") if isinstance(p.get("args"), Mapping) else {}
            f_reply: str | None = None
            if tname in ("answer-user", "reject", "answer", "escalate") and isinstance(args.get("text"), str):
                f_reply = str(args["text"])
            out.append(
                cls(
                    step_index=idx,
                    step_id=f"tool:{tname}:{cid}",
                    node_name=f"tool:{tname}",
                    wire_str=raw_wire_cmp,
                    final_reply=f_reply,
                    outcome=str(p.get("outcome") or "ok"),
                    consumes_tool_response=("." in tname),
                )
            )
            idx += 1
        elif kind == "state.write":
            fname = str(p.get("field_name") or "state")
            after_safe = p.get("after_safe") if isinstance(p.get("after_safe"), Mapping) else {}
            out.append(
                cls(
                    step_index=idx,
                    step_id=f"state_write:{ev.get('turn_id') or idx}:{fname}:{p.get('phase') or 'applied'}",
                    node_name=f"state_write:{fname}",
                    state_writes={fname: dict(after_safe)},
                    transition_to=str(p["next_node"]) if isinstance(p.get("next_node"), str) else None,
                    outcome=str(p.get("phase") or "applied"),
                )
            )
            idx += 1
        elif kind == "session.closed":
            out.append(
                cls(
                    step_index=idx,
                    step_id=f"session_closed:{p.get('reason') or 'closed'}",
                    node_name="session_closed",
                    outcome=str(p.get("reason") or "closed"),
                )
            )
            idx += 1
    return out


def _build_replay_clock_for_trace(
    clocks_raw: Mapping[str, Any],
    trace_events: Sequence[Mapping[str, Any]],
) -> StrictSequenceClock:
    """Build deterministic ``StrictSequenceClock`` from recorded ticks for ``trace_id`` (with generous buffer)."""
    trace_ticks: list[datetime] = []
    for ev in trace_events:
        ts_val = ev.get("ts")
        if isinstance(ts_val, str) and ts_val.strip():
            trace_ticks.append(_parse_iso_utc(ts_val))
    if not trace_ticks:
        for tick in clocks_raw.get("scenario_ticks") or ():
            if isinstance(tick, Mapping) and isinstance(tick.get("ts"), str):
                trace_ticks.append(_parse_iso_utc(tick["ts"]))
    if not trace_ticks:
        trace_ticks = [datetime(2026, 4, 10, 9, 0, 0, tzinfo=UTC)]
    # Provide sufficient deterministic ticks matching the trace's scenario clock
    last_dt = trace_ticks[-1]
    padded = list(trace_ticks) + [last_dt] * max(32, len(trace_ticks) * 4)
    return StrictSequenceClock(
        padded,
        source=str(clocks_raw.get("clock_source") or "scenario_clock"),
    )


def _derive_replay_host_runtime_context(
    trace_events: Sequence[Mapping[str, Any]],
    *,
    clock: StrictSequenceClock,
) -> HostRuntimeContext:
    """Derive recorded ``https_sites`` / ``backup_paths`` context for pre-execution validation parity in O-04 replay.

    Only records sites/paths from ``tool.finished`` events that actually reached handle execution
    (``pre_execution_invalid_param`` is not True), so genuinely pre-rejected invalid-param calls
    continue to fail ``validate_handle_arguments`` identically during strict offline replay.
    """
    https_sites: dict[str, str] = {}
    backup_paths: list[str] = []
    for ev in trace_events:
        if ev.get("kind") != "tool.finished":
            continue
        p = ev.get("payload")
        if not isinstance(p, Mapping) or p.get("executed") is not True:
            continue
        tmeta = p.get("telemetry_meta") if isinstance(p.get("telemetry_meta"), Mapping) else {}
        if tmeta.get("pre_execution_invalid_param") is True:
            continue
        name = str(p.get("name") or "")
        args = p.get("args") if isinstance(p.get("args"), Mapping) else {}
        result = p.get("result") if isinstance(p.get("result"), Mapping) else {}
        if name == "web.cert_expiry":
            site_arg = args.get("site")
            if isinstance(site_arg, str) and site_arg.strip():
                https_sites[site_arg.strip()] = f"/replay/ssl/{site_arg.strip()}.pem"
            rows = result.get("data")
            if isinstance(rows, Sequence) and not isinstance(rows, (str, bytes)):
                for row in rows:
                    if isinstance(row, Mapping):
                        rsite = row.get("site")
                        if isinstance(rsite, str) and rsite.strip():
                            https_sites[rsite.strip()] = f"/replay/ssl/{rsite.strip()}.pem"
        elif name == "host.backup_files":
            p_arg = args.get("path")
            if isinstance(p_arg, str) and p_arg.strip() and p_arg.strip() not in backup_paths:
                backup_paths.append(p_arg.strip())
            rows = result.get("data")
            if isinstance(rows, Sequence) and not isinstance(rows, (str, bytes)):
                for row in rows:
                    if isinstance(row, Mapping):
                        rdir = row.get("directory")
                        if isinstance(rdir, str) and rdir.strip() and rdir.strip() not in backup_paths:
                            backup_paths.append(rdir.strip())
    return HostRuntimeContext(
        clock=clock.now,
        cpu_sample_interval_s=0.0,
        backup_paths=tuple(backup_paths),
        https_sites=https_sites,
    )


def _extract_trace_id_queues(
    trace_events: Sequence[Mapping[str, Any]],
    *,
    recorded_ids_entry: Mapping[str, Any] | None = None,
) -> dict[str, list[str]]:
    derived_map = _extract_recorded_ids_by_trace(trace_events)
    derived = next(iter(derived_map.values()), None)
    buckets: dict[str, list[str]] = {
        "run_ids": [],
        "turn_ids": [],
        "model_call_ids": [],
        "call_ids": [],
        "wait_ids": [],
        "operation_ids": [],
        "server_ids": [],
    }
    if derived is not None:
        for k in buckets:
            buckets[k] = list(derived.get(k) or ())
    if isinstance(recorded_ids_entry, Mapping):
        for k, cur_vals in buckets.items():
            if not cur_vals:
                raw = recorded_ids_entry.get(k)
                if isinstance(raw, (list, tuple)):
                    buckets[k] = [str(v) for v in raw if isinstance(v, str) and v.strip()]
    return buckets


def _make_model_config_from_manifest(manifest: Mapping[str, Any]) -> ModelConfig:
    model_block = manifest.get("model") if isinstance(manifest.get("model"), Mapping) else {}
    build_block = manifest.get("build") if isinstance(manifest.get("build"), Mapping) else {}
    sp_sources: tuple[Mapping[str, Any], ...] = tuple(
        src
        for src in (
            model_block.get("sampling_params"),
            model_block.get("parameters"),
            manifest.get("sampling_params"),
            manifest.get("parameters"),
            build_block.get("sampling_params"),
            build_block.get("parameters"),
        )
        if isinstance(src, Mapping)
    )

    seed_val = 42
    for candidate in (
        *(src.get("seed") for src in sp_sources),
        model_block.get("seed"),
        manifest.get("seed"),
        build_block.get("seed"),
    ):
        if isinstance(candidate, int) and not isinstance(candidate, bool):
            seed_val = candidate
            break

    profile = QWEN38_27B_PROFILE
    tag = profile.model_tag
    for candidate_tag in (
        model_block.get("model_tag"),
        model_block.get("model"),
        manifest.get("model_tag"),
        manifest.get("model") if isinstance(manifest.get("model"), str) else None,
        build_block.get("model_tag"),
        build_block.get("model_version"),
    ):
        if isinstance(candidate_tag, str) and candidate_tag.strip():
            tag = candidate_tag.strip()
            break

    base_cfg = profile.to_model_config(seed=seed_val)

    def _first_number(key: str, default: float) -> float:
        for src in sp_sources:
            val = src.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return float(val)
        return default

    def _first_pos_int(key: str, default: int) -> int:
        for src in sp_sources:
            val = src.get(key)
            if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                return val
        return default

    think_val: str | bool | None = base_cfg.think
    for src in sp_sources:
        if "think" in src:
            raw_think = src["think"]
            if raw_think is None or isinstance(raw_think, (str, bool)):
                think_val = raw_think
                break

    truncate_val: bool | None = base_cfg.truncate
    for src in sp_sources:
        if "truncate" in src:
            raw_truncate = src["truncate"]
            if raw_truncate is None or type(raw_truncate) is bool:
                truncate_val = raw_truncate
                break

    return ModelConfig(
        model=tag,
        seed=seed_val,
        think=think_val,
        num_ctx=_first_pos_int("num_ctx", base_cfg.num_ctx),
        num_predict=_first_pos_int("num_predict", base_cfg.num_predict),
        temperature=_first_number("temperature", base_cfg.temperature),
        top_p=_first_number("top_p", base_cfg.top_p),
        top_k=_first_pos_int("top_k", base_cfg.top_k),
        truncate=truncate_val,
    )


def _parse_receipt_objects(
    receipts_raw: Sequence[Mapping[str, Any]],
) -> tuple[list[InstallReceipt], list[CompensationReceipt], list[RightsRecheckResult], InstallManifestSpec | None]:
    explicit_install_receipts: list[InstallReceipt] = []
    fallback_install_receipts: list[InstallReceipt] = []
    comp_receipts: list[CompensationReceipt] = []
    recheck_results: list[RightsRecheckResult] = []
    manifest_spec: InstallManifestSpec | None = None

    for item in receipts_raw:
        if not isinstance(item, Mapping):
            continue
        rkind = str(item.get("receipt_kind") or item.get("kind") or item.get("step") or "")
        if rkind == "install_receipt":
            explicit_install_receipts.append(
                InstallReceipt(
                    operation_id=str(item["operation_id"]),
                    server_id=str(item["server_id"]),
                    outcome=str(item.get("outcome") or item.get("reported_outcome") or "ready"),  # type: ignore[arg-type]
                    records=tuple(dict(r) for r in (item.get("records") or ()) if isinstance(r, Mapping)),
                    applied=tuple(str(x) for x in (item.get("applied") or ())),
                    residual=tuple(str(x) for x in (item.get("residual") or ())),
                    failure_step=str(item["failure_step"]) if item.get("failure_step") is not None else None,
                    warning=str(item["warning"]) if item.get("warning") is not None else None,
                )
            )
        elif rkind == "install_toolkit" and ("outcome" in item or "reported_outcome" in item):
            fallback_install_receipts.append(
                InstallReceipt(
                    operation_id=str(item["operation_id"]),
                    server_id=str(item["server_id"]),
                    outcome=str(item.get("outcome") or item.get("reported_outcome") or "ready"),  # type: ignore[arg-type]
                    records=tuple(dict(r) for r in (item.get("records") or ()) if isinstance(r, Mapping)),
                    applied=tuple(str(x) for x in (item.get("applied") or ())),
                    residual=tuple(str(x) for x in (item.get("residual") or ())),
                    failure_step=str(item["failure_step"]) if item.get("failure_step") is not None else None,
                    warning=str(item["warning"]) if item.get("warning") is not None else None,
                )
            )
        elif rkind == "compensation_receipt":
            comp_receipts.append(
                CompensationReceipt(
                    outcome=str(item["outcome"]),  # type: ignore[arg-type]
                    residual=tuple(str(x) for x in (item.get("residual") or ())),
                    detail=str(item.get("detail") or ""),
                )
            )
        elif rkind == "rights_recheck":
            recheck_results.append(
                RightsRecheckResult(
                    ok=bool(item.get("ok", True)),
                    code=str(item["code"]) if item.get("code") is not None else None,
                    detail=str(item.get("detail") or ""),
                )
            )
        elif rkind == "install_manifest_spec":
            req_sources = tuple(
                RequiredSourceSpec(
                    profile=str(s.get("profile") or "host"),
                    src=str(s.get("src") or "cpu"),
                    kind=str(s.get("kind") or "periodic"),  # type: ignore[arg-type]
                    v=str(s.get("v") or "1"),
                    site=str(s["site"]) if s.get("site") is not None else None,
                    target=str(s["target"]) if s.get("target") is not None else None,
                    input=str(s["input"]) if s.get("input") is not None else None,
                )
                for s in (item.get("required_sources") or ())
                if isinstance(s, Mapping)
            )
            manifest_spec = InstallManifestSpec(
                manifest_version=str(item.get("manifest_version") or "1"),
                supported_tags=tuple(str(t) for t in (item.get("supported_tags") or ("host",))),
                required_sources=req_sources,
            )

    install_receipts = explicit_install_receipts if explicit_install_receipts else fallback_install_receipts
    return install_receipts, comp_receipts, recheck_results, manifest_spec


def _load_snapshot_json_field(
    snap: Mapping[str, Any],
    field_name: str,
    raw_field_name: str,
    *,
    default: Any,
) -> Any:
    """Load snapshot field preferring key-order-preserving ``*_raw_json`` string when present."""
    raw_str = snap.get(raw_field_name)
    if isinstance(raw_str, str) and raw_str.strip():
        try:
            return json.loads(raw_str)
        except json.JSONDecodeError:
            pass
    val = snap.get(field_name)
    return val if val is not None else default


def _restore_legacy_direct_entry_input_data(
    ni_input: Mapping[str, Any],
    bundle_events: Sequence[Mapping[str, Any]],
    *,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Restore original key order for pre-``E-F18`` ``direct_entry`` snapshots lacking ``input_data_raw_json``.

    Pre-``E-F18`` strict bundles serialized ``direct_entry.input_data`` via ``sort_keys=True``,
    alphabetically reordering:
    1. Pre-seeded ``tool_calls[*].result`` nested dicts (restored strictly from the bundle's own
       recorded pre-seeded ``tool.finished`` ``wire_str`` when semantically identical).
    2. Pre-seeded ``tool_calls[*].arguments`` dicts (restored strictly to the handle's declared
       Pydantic argument field order when semantically identical).

    NEVER weakens ``request_body_sha256`` or ``compare_json_and_raw_bytes`` checks — any value/type
    or byte mismatch still halts replay immediately before consuming the next model response.
    """
    restored: dict[str, Any] = json.loads(json.dumps(dict(ni_input), ensure_ascii=False))
    tcs = restored.get("tool_calls")
    if not isinstance(tcs, list):
        return restored

    pre_wire_by_cid: dict[str, str] = {}
    for ev in bundle_events:
        if session_id is not None and ev.get("scope_id") not in (None, session_id):
            continue
        if ev.get("kind") == "tool.finished" and ev.get("is_fixture"):
            cid = ev.get("call_id")
            payload = _extract_event_payload(ev)
            wstr = payload.get("wire_str")
            if isinstance(cid, str) and cid and isinstance(wstr, str) and wstr.strip():
                pre_wire_by_cid.setdefault(cid, wstr)

    for tc in tcs:
        if not isinstance(tc, dict):
            continue
        cid = tc.get("call_id")
        if isinstance(cid, str) and cid in pre_wire_by_cid and isinstance(tc.get("result"), dict):
            try:
                parsed_wire = json.loads(pre_wire_by_cid[cid])
                if isinstance(parsed_wire, dict) and strict_json_equal(tc["result"], parsed_wire):
                    tc["result"] = parsed_wire
            except json.JSONDecodeError:
                pass
        hname = str(tc.get("handle") or tc.get("name") or "")
        args = tc.get("arguments")
        if hname in HANDLES_BY_NAME and isinstance(args, dict) and args:
            with contextlib.suppress(KeyError, TypeError, ValueError):
                spec = get_handle(hname)
                parsed_args = spec.arguments.model_validate(args)
                dumped_args = parsed_args.model_dump(mode="json", exclude_unset=True)
                if isinstance(dumped_args, dict) and strict_json_equal(dumped_args, args):
                    tc["arguments"] = dumped_args
    return restored


def _select_snapshot_for_trace(
    snapshots: Sequence[Mapping[str, Any]],
    trace_id: str,
    *,
    kind: str,
) -> Mapping[str, Any] | None:
    for snap in snapshots:
        if not isinstance(snap, Mapping):
            continue
        if snap.get("kind") == kind and snap.get("trace_id") == trace_id:
            return snap
    for snap in snapshots:
        if not isinstance(snap, Mapping):
            continue
        if snap.get("kind") == kind and snap.get("trace_id") is None:
            return snap
    return None


async def areplay_trace_strict(
    bundle_dir: Path | str,
    *,
    trace_id: str,
    expected_inventory_sha256: str | None = None,
    registry_anchor: BundleRegistryAnchor | None = None,
    runtime_manifest: Mapping[str, Any] | None = None,
    allow_legacy_partial: bool = True,
    allow_partial_dispatch_validations: bool = False,
    strict_raw_bytes: bool = True,
    raw_secrets: Sequence[str] = (),
    forbidden_canaries: Sequence[str] = (),
    isolation_guard: ReplayIsolationGuard | None = None,
    state_write_mutator: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    tool_schema_mutator: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
    wire_override_by_call_id: Mapping[str, str] | None = None,
    extra_model_steps: Sequence[ScriptedStep] = (),
    drop_last_model_step: bool = False,
) -> StrictReplayReport:
    """Strictly verify and offline-replay one recorded ``trace_id`` through real production graphs/runners.

    Implements ``O-04`` (``04.1``–``04.7``, ``O-04-T01``–``O-04-T11``):
    - Pre-graph verification via ``load_and_verify_replay_bundle`` (checksums, external anchor,
      duplicate keys, full-scope ``seq``, span tree, 12-axis manifest compatibility).
    - Legacy/partial bundles return ``status="inspect_only", inspect_only=True, full_replay_verified=False``.
    - Executes inside ``ReplayIsolationGuard`` (5 external boundaries proved == 0 calls).
    - Uses fresh in-memory ``JournalStore(env="eval")`` (``sli_excluded=True``) and fresh in-memory
      SQLite DB for ``add_graph``.
    - Verifies source bundle immutability before and after execution.
    - Audits final report for zero secrets and zero leaked private-message canaries.
    """
    bdir = Path(bundle_dir)
    before_digest = compute_bundle_directory_digest(bdir) if bdir.is_dir() else {}

    verification: BundleVerificationResult = load_and_verify_replay_bundle(
        bdir,
        target_trace_id=trace_id,
        expected_inventory_sha256=expected_inventory_sha256,
        registry_anchor=registry_anchor,
        runtime_manifest=runtime_manifest,
        allow_legacy_partial=allow_legacy_partial,
        raw_secrets=raw_secrets,
    )

    bundle_id = verification.bundle.bundle_id if verification.bundle is not None else None
    manifest_compat_dict = (
        _to_plain_dict(verification.manifest_compatibility)
        if verification.manifest_compatibility is not None
        else None
    )
    issues_dicts = tuple(_to_plain_dict(i) for i in verification.issues)

    # Legacy / partial bundle -> inspect-only without entering graph (04.1)
    if verification.bundle_tier == "legacy_partial":
        after_digest = compute_bundle_directory_digest(bdir) if bdir.is_dir() else {}
        immut = verify_bundle_immutability(before_digest, after_digest)
        return StrictReplayReport(
            trace_id=trace_id,
            bundle_dir=bdir.name,
            bundle_id=bundle_id,
            status="inspect_only",
            full_replay_verified=False,
            inspect_only=True,
            replay_mode=None,
            entered_graph=False,
            verification_ok=False,
            verification_issues=issues_dicts,
            manifest_compatibility=manifest_compat_dict,
            immutability=_to_plain_dict(immut),
        )

    # Determine whether ONLY missing mandatory dispatch validation prevented verification.ok (O-04-T03)
    only_missing_dispatch_validation = (
        bool(verification.issues)
        and all(i.code == "dispatch_missing_mandatory_validation" for i in verification.issues)
        and (
            verification.manifest_compatibility is None
            or verification.manifest_compatibility.compatible
        )
    )
    can_enter_control_replay = verification.ok or (
        allow_partial_dispatch_validations and only_missing_dispatch_validation
    )

    loaded_bundle_obj: Any = verification.bundle
    if loaded_bundle_obj is None and can_enter_control_replay and bdir.is_dir():
        # Bundle integrity/manifest/continuity already verified; ONLY dispatch validation row was missing.
        # Load the verified JSON files read-only so O-04-T03 control replay can execute while
        # strictly keeping verification_ok=False, full_replay_verified=False, original_validations_incomplete=True!
        from types import SimpleNamespace

        m_doc = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
        e_doc = json.loads((bdir / "events.json").read_text(encoding="utf-8"))
        c_doc = json.loads((bdir / "clocks.json").read_text(encoding="utf-8"))
        s_doc = json.loads((bdir / "state_snapshots.json").read_text(encoding="utf-8"))
        v_doc = json.loads((bdir / "model_dispatch_validations.json").read_text(encoding="utf-8"))
        r_doc = json.loads((bdir / "receipts.json").read_text(encoding="utf-8"))
        orig_t = c_doc.get("original_timing") if isinstance(c_doc.get("original_timing"), Mapping) else {}
        loaded_bundle_obj = SimpleNamespace(
            bundle_id=str(m_doc.get("bundle_id") or bdir.name),
            manifest=m_doc,
            events=e_doc,
            clocks=SimpleNamespace(
                raw_clocks=c_doc,
                observed_at_utc=orig_t.get("observed_at_utc"),
                duration_ns=orig_t.get("duration_ns"),
                wait_ns=orig_t.get("wait_ns"),
                minimal_e2e_ns=orig_t.get("minimal_e2e_ns"),
            ),
            state_snapshots=s_doc,
            model_dispatch_validations=v_doc,
            receipts=r_doc,
        )

    if not can_enter_control_replay or loaded_bundle_obj is None:
        after_digest = compute_bundle_directory_digest(bdir) if bdir.is_dir() else {}
        immut = verify_bundle_immutability(before_digest, after_digest)
        return StrictReplayReport(
            trace_id=trace_id,
            bundle_dir=bdir.name,
            bundle_id=bundle_id,
            status="rejected",
            full_replay_verified=False,
            inspect_only=False,
            replay_mode=None,
            entered_graph=False,
            verification_ok=False,
            verification_issues=issues_dicts,
            manifest_compatibility=manifest_compat_dict,
            immutability=_to_plain_dict(immut),
            original_validations_incomplete=not verification.dispatch_validation_complete,
        )

    bundle = loaded_bundle_obj
    all_bundle_events = _to_plain_dict(bundle.events)
    trace_events = sorted(
        [ev for ev in all_bundle_events if ev.get("trace_id") == trace_id],
        key=lambda e: (int(e.get("seq") or 0), str(e.get("event_id") or "")),
    )

    # Extract original timing from clocks.json (NEVER overwritten by replay timing!)
    clocks_raw = _to_plain_dict(bundle.clocks.raw_clocks) if bundle.clocks is not None else {}
    orig_timing_root = (
        dict(clocks_raw.get("original_timing") or {})
        if isinstance(clocks_raw.get("original_timing"), Mapping)
        else {}
    )
    by_trace_timing = (
        orig_timing_root.get("by_trace_id")
        if isinstance(orig_timing_root.get("by_trace_id"), Mapping)
        else {}
    )
    trace_original_timing = (
        dict(by_trace_timing[trace_id])
        if trace_id in by_trace_timing and isinstance(by_trace_timing[trace_id], Mapping)
        else {
            "observed_at_utc": bundle.clocks.observed_at_utc if bundle.clocks else None,
            "duration_ns": bundle.clocks.duration_ns if bundle.clocks else None,
            "wait_ns": bundle.clocks.wait_ns if bundle.clocks else None,
            "minimal_e2e_ns": bundle.clocks.minimal_e2e_ns if bundle.clocks else None,
        }
    )

    # Extract original model_dispatch_validations for this trace's model_call_ids (preserving None!)
    trace_mcids = {
        str(ev["model_call_id"])
        for ev in trace_events
        if isinstance(ev.get("model_call_id"), str) and str(ev["model_call_id"]).strip()
    }
    original_validations_for_trace = tuple(
        _to_plain_dict(v)
        for v in bundle.model_dispatch_validations
        if str(v.get("model_call_id") or "") in trace_mcids
    )
    orig_val_by_mcid = {
        str(v["model_call_id"]): v for v in original_validations_for_trace
    }
    missing_orig_vals = tuple(
        sorted(
            {
                str(ev["model_call_id"])
                for ev in trace_events
                if ev.get("kind") == "model.finished"
                and _extract_event_payload(ev).get("status") == "ok"
                and _extract_event_payload(ev).get("reply_received") is not False
                and isinstance(ev.get("model_call_id"), str)
                and str(ev["model_call_id"]) not in orig_val_by_mcid
            }
        )
    )
    original_validations_incomplete = bool(missing_orig_vals) or (
        not verification.dispatch_validation_complete
    )

    # Check O-04-T09 closing evidence BEFORE entering graph
    missing_closing_err = _check_interrupted_delegate_closing_evidence(trace_events)
    if missing_closing_err is not None:
        after_digest = compute_bundle_directory_digest(bdir)
        immut = verify_bundle_immutability(before_digest, after_digest)
        return StrictReplayReport(
            trace_id=trace_id,
            bundle_dir=bdir.name,
            bundle_id=bundle.bundle_id,
            status="insufficient_data",
            full_replay_verified=False,
            inspect_only=False,
            replay_mode="work_graph",
            entered_graph=False,
            verification_ok=verification.ok,
            verification_issues=issues_dicts,
            manifest_compatibility=manifest_compat_dict,
            immutability=_to_plain_dict(immut),
            insufficient_data_reason=missing_closing_err,
            original_timing=trace_original_timing,
            original_dispatch_validations=original_validations_for_trace,
            original_validations_incomplete=original_validations_incomplete,
            missing_original_validations=missing_orig_vals,
        )

    # Identify replay mode from state_snapshots & request_kind (thaw frozen mappingproxy!)
    snapshots = _to_plain_dict(bundle.state_snapshots)
    plain_receipts = _to_plain_dict(bundle.receipts)
    direct_snap = _select_snapshot_for_trace(snapshots, trace_id, kind="direct_entry")
    wait_prompt_snap = _select_snapshot_for_trace(snapshots, trace_id, kind="wait_prompt")
    work_init_snap = _select_snapshot_for_trace(snapshots, trace_id, kind="work_initial")
    add_init_snap = _select_snapshot_for_trace(snapshots, trace_id, kind="add_initial")
    req_kind = str(trace_original_timing.get("request_kind") or "")

    if direct_snap is not None:
        replay_mode = str(direct_snap.get("entry_kind") or req_kind or "eval_node_isolate")
    elif wait_prompt_snap is not None:
        replay_mode = "work_graph_wait_prompt"
    elif add_init_snap is not None or req_kind == "add_session":
        replay_mode = "add_graph"
    elif work_init_snap is not None or req_kind in ("work_prompt", "work_reply", ""):
        replay_mode = "work_graph_fresh"
    else:
        replay_mode = "work_graph_fresh"

    recorded_attempts, recorded_preflights = _extract_model_attempts_for_trace(trace_events)
    recorded_handles = _extract_handle_results_for_trace(trace_events)
    before_delegate_outcomes = _extract_before_delegate_outcomes(trace_events)
    expected_final_reply, expected_close_reason = _extract_final_reply_and_close_from_events(trace_events)
    expected_outcome = (
        str(trace_original_timing["outcome"])
        if isinstance(trace_original_timing.get("outcome"), str)
        else ("closed" if expected_close_reason else "completed")
    )

    model_cfg = _make_model_config_from_manifest(bundle.manifest)
    clock = _build_replay_clock_for_trace(clocks_raw, trace_events)
    rec_ids_map = (
        clocks_raw.get("recorded_ids_by_trace")
        if isinstance(clocks_raw.get("recorded_ids_by_trace"), Mapping)
        else {}
    )
    id_buckets = _extract_trace_id_queues(
        trace_events,
        recorded_ids_entry=rec_ids_map.get(trace_id) if isinstance(rec_ids_map, Mapping) else None,
    )

    # Fresh in-memory replay SQLite DB + JournalStore (env="eval", sli_excluded=True!)
    replay_engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(replay_engine)
    replay_repo = ServerRepository(replay_engine)
    replay_journal = JournalStore(replay_engine, env="eval")

    context_gate = StrictReplayContextGate(
        preflight_events=recorded_preflights,
        started_events=[a.started_event for a in recorded_attempts],
        profile=QWEN38_27B_PROFILE,
        tool_schema_mutator=tool_schema_mutator,
        strict_raw_bytes=strict_raw_bytes,
    )

    active_cancel_task: list[asyncio.Task[Any]] = []

    def _trigger_stop_on_cancelled(_ev: asyncio.Event) -> None:
        if active_cancel_task:
            active_cancel_task[0].cancel()

    strict_client = StrictReplayAttemptClient(
        recorded_attempts,
        config=model_cfg,
        bundle_id=bundle.bundle_id,
        strict_raw_bytes=strict_raw_bytes,
        extra_steps=extra_model_steps,
        drop_last_step=drop_last_model_step,
        on_cancelled_started=_trigger_stop_on_cancelled,
    )
    handle_adapter = StrictHandleReplayAdapter(
        recorded_handles,
        bundle_id=bundle.bundle_id,
        strict_raw_bytes=strict_raw_bytes,
        wire_override_by_call_id=wire_override_by_call_id,
    )

    guard_cm: Any
    owned_guard: ReplayIsolationGuard
    if isolation_guard is not None:
        owned_guard = isolation_guard
        guard_cm = contextlib.nullcontext(isolation_guard)
    else:
        owned_guard = ReplayIsolationGuard()
        guard_cm = owned_guard

    first_div_dict: dict[str, Any] | None = None
    insufficient_reason: str | None = None
    entered_graph = False
    actual_outcome: str | None = None
    actual_close_reason: str | None = None
    consent_count = 0
    install_count = 0
    compensation_count = 0
    saved_server_ids: list[str] = []
    replay_session_id = str(trace_events[0]["scope_id"]) if trace_events else f"replay-{trace_id[:12]}"
    replay_baseline_seq = 0

    def _make_flex_id_queue(names: Sequence[str], purpose: str) -> Callable[..., str] | None:
        if not names:
            return None
        q = StrictReplayIdQueue(names, purpose=purpose)
        return lambda *_args, **_kwargs: q.next_id()

    with guard_cm:
        try:
            # --- MODE 1: Direct-entry node-isolate (O-04-T11) ---
            if replay_mode == "eval_node_isolate" and direct_snap is not None:
                entered_graph = True
                role = str(direct_snap.get("role") or "local")
                ni_session_id = str(direct_snap.get("session_id") or replay_session_id)
                raw_ni_input_json = direct_snap.get("input_data_raw_json")
                if isinstance(raw_ni_input_json, str) and raw_ni_input_json.strip():
                    ni_input = json.loads(raw_ni_input_json)
                else:
                    ni_input = _restore_legacy_direct_entry_input_data(
                        dict(direct_snap.get("input_data") or {}),
                        all_bundle_events,
                        session_id=ni_session_id,
                    )
                ni_test_id = str(direct_snap.get("test_id") or "replay/node-isolate")
                ni_variant = str(direct_snap.get("variant") or "A")
                ni_repeat = int(direct_snap.get("repeat") or 1)
                ni_prompt = str(direct_snap.get("prompt_text") or f"Role instruction for {role}")
                ni_prompt_hash = str(direct_snap.get("prompt_hash") or "")
                ni_run_id = str(direct_snap.get("run_id") or (id_buckets["run_ids"][0] if id_buckets["run_ids"] else "run-replay"))
                ni_req_id = str(direct_snap.get("request_id") or f"req-replay-{ni_repeat}")
                replay_session_id = ni_session_id

                mc_queue = StrictReplayIdQueue(id_buckets["model_call_ids"], purpose="model_call_id") if id_buckets["model_call_ids"] else None

                def _direct_id_gen(prefix: str) -> str:
                    if prefix.startswith("mc-") and mc_queue is not None and mc_queue.remaining > 0:
                        return mc_queue.next_id()
                    return f"{prefix}-replay"

                pkg = LoadedPackage(
                    test_id=ni_test_id,
                    requested_test_id=ni_test_id,
                    leaf_dir=bdir,
                    kind="node-isolate",
                    role=role,
                    codes=(),
                    step=None,
                    chain_path=None,
                    variants={},
                    computed_test_hash=None,
                    expected_test_hash=None,
                    executable=True,
                )
                lv = LoadedVariant(
                    variant=ni_variant,
                    portion="minimum",
                    exclude_reason=None,
                    executable=True,
                    input_path="input.json",
                    input_data=ni_input,
                    expected_raw=None,
                    expected_action=None,
                    metrics=(),
                )

                def _ni_handle_exec(req: Any) -> HandleExecutionOutput:
                    return handle_adapter.execute_direct_request(
                        req,
                        scope_id=ni_session_id,
                        run_id=ni_run_id if role == "local" else None,
                        parent_call_id="eval-parent-delegate" if role == "local" else None,
                    )

                ni_res = await run_node_isolate_variant(
                    pkg=pkg,
                    variant=lv,
                    repeat=ni_repeat,
                    attempt_client=strict_client,
                    context_gate=context_gate,
                    role_prompts={role: ni_prompt},
                    role_prompt_hashes={role: ni_prompt_hash} if ni_prompt_hash else {},
                    is_scripted_model=True,
                    scripted_fixture_ref=f"replay:{bundle.bundle_id}",
                    journal_store=replay_journal,
                    utc_now=clock.now,
                    id_generator=_direct_id_gen,
                    handle_executor_override=_ni_handle_exec if role in ("local", "inspector") else None,
                    session_id_override=ni_session_id,
                    run_id_override=ni_run_id,
                    request_id_override=ni_req_id,
                )
                replay_baseline_seq = ni_res.baseline_seq
                actual_outcome = "completed"

            # --- MODE 2: Direct-entry system I06 scenario (O-04-T11) ---
            elif replay_mode == "eval_system" and direct_snap is not None:
                entered_graph = True
                role_str = str(direct_snap.get("role") or "orchestrator")
                sys_session_id = str(direct_snap.get("session_id") or replay_session_id)
                replay_session_id = sys_session_id
                sys_instruction = str(direct_snap.get("instruction") or "System replay instruction")
                sys_steps = int(direct_snap.get("steps") or max(1, len(recorded_attempts)))
                sys_test_id = str(direct_snap.get("test_id") or "replay/system")
                sys_variant = str(direct_snap.get("variant") or "A")
                sys_repeat = int(direct_snap.get("repeat") or 1)
                raw_state_dict = direct_snap.get("state")
                if isinstance(raw_state_dict, Mapping) and role_str == "orchestrator":
                    sys_state: Any = work_state_from_dict(raw_state_dict)
                else:
                    sys_state = WorkGraphState(
                        thread_id=sys_session_id,
                        initial_prompt=str(direct_snap.get("initial_prompt") or "System check prompt"),
                        initial_prompt_received_at=clock.now().isoformat(),
                        servers=(),
                    )
                mc_queue_sys = StrictReplayIdQueue(id_buckets["model_call_ids"], purpose="model_call_id") if id_buckets["model_call_ids"] else None

                def _sys_id_gen(prefix: str) -> str:
                    if prefix.startswith("sys-mc-") and mc_queue_sys is not None and mc_queue_sys.remaining > 0:
                        return mc_queue_sys.next_id()
                    return f"{prefix}-replay"

                budget = SessionCallBudget.for_mode("add" if role_str in ("inspector", "curator") else "work")
                sys_outcome, _, _ = await run_system_i06_scenario(
                    test_id=sys_test_id,
                    test_hash=None,
                    variant=sys_variant,
                    repeat=sys_repeat,
                    role=role_str,  # type: ignore[arg-type]
                    state=sys_state,
                    instruction=sys_instruction,
                    scripted_client=strict_client,  # type: ignore[arg-type]
                    context_gate=context_gate,
                    budget=budget,
                    steps=sys_steps,
                    journal_store=replay_journal,
                    utc_now=clock.now,
                    id_generator=_sys_id_gen,
                    request_id_override=str(direct_snap.get("request_id") or f"req-sys-replay-{sys_repeat}"),
                )
                actual_outcome = "closed" if sys_outcome.details.get("close_reason") else "completed"
                actual_close_reason = sys_outcome.details.get("close_reason")

            # --- MODE 3: Work Graph (Resumed at wait_prompt via A-13 OR fresh work chat) ---
            elif replay_mode in ("work_graph_wait_prompt", "work_graph_fresh"):
                entered_graph = True
                snap_obj = wait_prompt_snap if replay_mode == "work_graph_wait_prompt" else work_init_snap
                if snap_obj is None:
                    raise StrictReplayInsufficientDataError(
                        "missing_work_state_snapshot",
                        detail=f"Bundle {bundle.bundle_id!r} missing work state snapshot for trace {trace_id!r}.",
                    )

                session_id = str(snap_obj.get("session_id") or replay_session_id)
                replay_session_id = session_id
                replay_journal.open_session(
                    session_id,
                    mode="work",
                    ts=clock.now(),
                    clock_source="scenario_clock",
                    sli_excluded=True,
                    env="eval",
                )

                # Resolve prompt instructions (respecting snapshot overrides if provided)
                orch_instr = (
                    InstructionTemplate(
                        role="orchestrator",
                        text=str(snap_obj["orchestrator_instruction"]),
                        version_hash=str(
                            snap_obj.get("orchestrator_instruction_hash")
                            or _sha256_text(str(snap_obj["orchestrator_instruction"]))
                            or ""
                        ),
                    )
                    if isinstance(snap_obj.get("orchestrator_instruction"), str)
                    else load_orchestrator_prompt()
                )
                local_instr = (
                    InstructionTemplate(
                        role="local_agent",
                        text=str(snap_obj["local_agent_instruction"]),
                        version_hash=str(
                            snap_obj.get("local_agent_instruction_hash")
                            or _sha256_text(str(snap_obj["local_agent_instruction"]))
                            or ""
                        ),
                    )
                    if isinstance(snap_obj.get("local_agent_instruction"), str)
                    else load_local_agent_prompt()
                )

                initial_used_calls = int(snap_obj.get("initial_model_calls") or 0)
                budget = SessionCallBudget.for_mode("work", used=initial_used_calls)
                max_calls_override = snap_obj.get("session_call_limit")
                if isinstance(max_calls_override, int) and max_calls_override > 0:
                    budget = SessionCallBudget(limit=max_calls_override, used=initial_used_calls)

                turn_runner = _StrictContextTrackingTurnRunner(
                    strict_client,
                    context_gate,
                    admission=budget,
                    utc_now=clock.now,
                )

                host_reader = StrictReplayHostReader(
                    before_delegate_outcomes=before_delegate_outcomes,
                )
                raw_local_projs = _load_snapshot_json_field(
                    snap_obj,
                    "local_server_projections",
                    "local_server_projections_raw_json",
                    default={},
                )
                local_projs = dict(raw_local_projs) if isinstance(raw_local_projs, Mapping) else {}

                def _proj_loader(target: Any) -> Any:
                    found_proj: Mapping[str, Any] | None = None
                    tid_key = getattr(target, "server_id", None)
                    name_ip_key = f"{target.server_name}@{target.ip}"
                    for cand_key in (tid_key, name_ip_key, target.server_name):
                        if isinstance(cand_key, str) and cand_key in local_projs:
                            cand_val = local_projs[cand_key]
                            if isinstance(cand_val, Mapping):
                                found_proj = cand_val
                                break
                    if found_proj is not None:
                        if (
                            isinstance(found_proj.get("server_id"), str)
                            and isinstance(found_proj.get("full-desc"), str)
                            and isinstance(found_proj.get("tags-full-desc"), Mapping)
                        ):
                            return LocalAgentProjection(
                                server_id=str(found_proj["server_id"]),
                                full_desc=str(found_proj["full-desc"]),
                                tags=tuple(str(t) for t in (found_proj.get("tags") or target.tags or ("host",))),
                                tags_full_desc={
                                    str(k): str(v) for k, v in found_proj["tags-full-desc"].items()
                                },
                            )
                        return dict(found_proj)
                    return {
                        "server-name": target.server_name,
                        "ip": target.ip,
                        "user": "replay",
                        "full-desc": f"Replay projection for {target.server_name}",
                        "tags": list(target.tags or ("host",)),
                        "tags-full-desc": {t: f"Tag {t}" for t in (target.tags or ("host",))},
                    }

                run_id_f = _make_flex_id_queue(id_buckets["run_ids"], "run_id")
                turn_id_f = _make_flex_id_queue(id_buckets["turn_ids"], "turn_id")
                mc_id_f = _make_flex_id_queue(id_buckets["model_call_ids"], "model_call_id")
                wait_id_f = _make_flex_id_queue(id_buckets["wait_ids"], "wait_id")

                with replay_journal.open_technical_request(
                    scope_kind="session",
                    scope_id=session_id,
                    request_kind="eval_system",
                    eval_unit_ref=f"replay:{bundle.bundle_id}"[:128],
                    repeat_no=1,
                    ts=clock.now(),
                    clock_source="scenario_clock",
                    env="eval",
                ) as req_handle:
                    replay_host_ctx = _derive_replay_host_runtime_context(
                        trace_events,
                        clock=clock,
                    )
                    deps_kwargs: dict[str, Any] = {
                        "turn_runner": turn_runner,
                        "instruction": orch_instr,
                        "local_agent_instruction": local_instr,
                        "journal": replay_journal,
                        "parent_context": req_handle.telemetry_parent,
                        "handle_executor": _StrictExplodingHandleExecutor(),
                        "replay_handle_handler": handle_adapter,
                        "host_reader_factory": lambda _target, _creds: host_reader,
                        "host_runtime_context_factory": lambda _target: replay_host_ctx,
                        "local_agent_projection_loader": _proj_loader,
                        "transport_credentials": ReplaySentinelCredentials(),
                        "admission_factory": lambda _sid, _mode, _init: budget,
                        "env": "eval",
                        "is_fixture": True,
                        "fixture_ref": f"replay:{bundle.bundle_id}",
                        "clock_fn": clock.now,
                    }
                    if run_id_f is not None:
                        deps_kwargs["run_id_factory"] = run_id_f
                    if turn_id_f is not None:
                        deps_kwargs["turn_id_factory"] = turn_id_f
                    if mc_id_f is not None:
                        deps_kwargs["model_call_id_factory"] = mc_id_f
                    if wait_id_f is not None:
                        deps_kwargs["wait_id_factory"] = wait_id_f

                    deps = WorkGraphDeps(**deps_kwargs)
                    graph = compile_work_graph(deps, checkpointer=InMemorySaver())
                    cfg: dict[str, Any] = {"configurable": {"thread_id": session_id}}

                    user_inputs = list(snap_obj.get("user_inputs") or ())

                    async def _run_work_sequence() -> dict[str, Any]:
                        if replay_mode == "work_graph_wait_prompt":
                            raw_snap_state = snap_obj["snapshot_state"]
                            if isinstance(snap_obj.get("snapshot_state_raw_json"), str):
                                try:
                                    parsed_raw = json.loads(snap_obj["snapshot_state_raw_json"])
                                    if isinstance(parsed_raw, Mapping):
                                        raw_snap_state = parsed_raw
                                except json.JSONDecodeError:
                                    pass
                            seeded = await seed_work_graph_at_wait_prompt(
                                graph,
                                cfg,
                                raw_snap_state,
                                expected_wait_id=snap_obj.get("expected_wait_id"),
                                enter_interrupt=bool(snap_obj.get("enter_interrupt", False)),
                            )
                            _ = seeded
                            if not user_inputs:
                                raise StrictReplayInsufficientDataError(
                                    "missing_resume_user_input",
                                    detail="wait_prompt snapshot has no recorded resume user_inputs.",
                                )
                            res_out: dict[str, Any] = {}
                            for u_inp in user_inputs:
                                res_out = await graph.ainvoke(Command(resume=dict(u_inp)), config=cfg)
                            return res_out

                        loaded_init_state = _load_snapshot_json_field(
                            snap_obj,
                            "initial_state",
                            "initial_state_raw_json",
                            default={},
                        )
                        init_state = dict(loaded_init_state) if isinstance(loaded_init_state, Mapping) else {}
                        init_state.setdefault("session_id", session_id)
                        res_out = await graph.ainvoke(init_state, config=cfg)
                        for u_inp in user_inputs:
                            res_out = await graph.ainvoke(Command(resume=dict(u_inp)), config=cfg)
                        return res_out

                    work_task = asyncio.create_task(_run_work_sequence())
                    active_cancel_task.append(work_task)
                    try:
                        final_graph_out = await work_task
                        actual_close_reason = final_graph_out.get("close_reason")
                        actual_outcome = "closed" if actual_close_reason else "completed"
                        if actual_close_reason is not None:
                            replay_journal.close_session(
                                session_id,
                                reason=str(actual_close_reason),
                                ts=clock.now(),
                                clock_source="scenario_clock",
                                sli_excluded=True,
                            )
                        replay_journal.finish_request(
                            req_handle.request_id,
                            outcome=actual_outcome or "completed",
                            close_reason=actual_close_reason,
                            ts=clock.now(),
                            clock_source="scenario_clock",
                        )
                    except asyncio.CancelledError:
                        actual_outcome = "cancelled"
                        actual_close_reason = "stopped"
                        replay_journal.finish_request(
                            req_handle.request_id,
                            outcome="cancelled",
                            close_reason="stopped",
                            ts=clock.now(),
                            clock_source="scenario_clock",
                        )
                    finally:
                        active_cancel_task.clear()

            # --- MODE 4: Add-Server Graph with Isolated Adapters & ReplaySentinelCredentials (O-04-T05) ---
            elif replay_mode == "add_graph":
                entered_graph = True
                if add_init_snap is None:
                    raise StrictReplayInsufficientDataError(
                        "missing_add_state_snapshot",
                        detail=f"Bundle {bundle.bundle_id!r} missing add_initial snapshot for trace {trace_id!r}.",
                    )

                session_id = str(add_init_snap.get("session_id") or replay_session_id)
                replay_session_id = session_id
                replay_journal.open_session(
                    session_id,
                    mode="add",
                    ts=clock.now(),
                    clock_source="scenario_clock",
                    sli_excluded=True,
                    env="eval",
                )

                trace_receipts = [
                    r
                    for r in plain_receipts
                    if isinstance(r, Mapping) and r.get("trace_id") == trace_id
                ]
                untagged_receipts = [
                    r
                    for r in plain_receipts
                    if isinstance(r, Mapping) and not r.get("trace_id")
                ]
                effective_receipts = trace_receipts + untagged_receipts if trace_receipts else plain_receipts
                install_receipts, comp_receipts, recheck_results, spec_from_receipts = (
                    _parse_receipt_objects(effective_receipts)
                )
                replay_installer = StrictReplayInstaller(
                    install_receipts=install_receipts,
                    compensation_receipts=comp_receipts,
                )
                replay_rechecker = StrictReplayRightsRechecker(recheck_results)
                replay_host_reader = StrictReplayHostReader()

                def _manifest_spec_factory(payload: Any) -> InstallManifestSpec:
                    if spec_from_receipts is not None:
                        return spec_from_receipts
                    return InstallManifestSpec(
                        manifest_version="1",
                        supported_tags=tuple(payload.supported_manifest_tags or ("host",)),
                        required_sources=(
                            RequiredSourceSpec(
                                profile="host",
                                src="cpu",
                                kind="periodic",
                                v="1",
                            ),
                        ),
                    )

                insp_instr = (
                    InstructionTemplate(
                        role="inspector",
                        text=str(add_init_snap["inspector_instruction"]),
                        version_hash=str(
                            add_init_snap.get("inspector_instruction_hash")
                            or _sha256_text(str(add_init_snap["inspector_instruction"]))
                            or ""
                        ),
                    )
                    if isinstance(add_init_snap.get("inspector_instruction"), str)
                    else load_inspector_prompt()
                )
                cur_instr = (
                    InstructionTemplate(
                        role="curator",
                        text=str(add_init_snap["curator_instruction"]),
                        version_hash=str(
                            add_init_snap.get("curator_instruction_hash")
                            or _sha256_text(str(add_init_snap["curator_instruction"]))
                            or ""
                        ),
                    )
                    if isinstance(add_init_snap.get("curator_instruction"), str)
                    else load_curator_prompt()
                )
                budget_add = SessionCallBudget.for_mode("add")
                turn_runner_add = _StrictContextTrackingTurnRunner(
                    strict_client,
                    context_gate,
                    admission=budget_add,
                    utc_now=clock.now,
                )

                turn_id_f = _make_flex_id_queue(id_buckets["turn_ids"], "turn_id")
                mc_id_f = _make_flex_id_queue(id_buckets["model_call_ids"], "model_call_id")
                wait_id_f = _make_flex_id_queue(id_buckets["wait_ids"], "wait_id")
                op_id_f = _make_flex_id_queue(id_buckets["operation_ids"], "operation_id")
                srv_id_f = _make_flex_id_queue(id_buckets["server_ids"], "server_id")

                with replay_journal.open_technical_request(
                    scope_kind="session",
                    scope_id=session_id,
                    request_kind="eval_system",
                    eval_unit_ref=f"replay:{bundle.bundle_id}"[:128],
                    repeat_no=1,
                    ts=clock.now(),
                    clock_source="scenario_clock",
                    env="eval",
                ) as req_handle:
                    add_deps_kwargs: dict[str, Any] = {
                        "turn_runner": turn_runner_add,
                        "inspector_instruction": insp_instr,
                        "curator_instruction": cur_instr,
                        "server_repo": replay_repo,
                        "journal": replay_journal,
                        "parent_context": req_handle.telemetry_parent,
                        "handle_executor": _StrictExplodingHandleExecutor(),
                        "replay_handle_handler": handle_adapter,
                        "host_reader_factory": lambda _form, _creds: replay_host_reader,
                        "rights_rechecker": replay_rechecker,
                        "installer": replay_installer,
                        "manifest_spec_factory": _manifest_spec_factory,
                        "transport_credentials": ReplaySentinelCredentials(),
                        "admission_factory": lambda _sid, _mode, _init: budget_add,
                        "env": "eval",
                        "is_fixture": True,
                        "fixture_ref": f"replay:{bundle.bundle_id}",
                        "clock_fn": clock.now,
                    }
                    if turn_id_f is not None:
                        add_deps_kwargs["turn_id_factory"] = turn_id_f
                    if mc_id_f is not None:
                        add_deps_kwargs["model_call_id_factory"] = mc_id_f
                    if wait_id_f is not None:
                        add_deps_kwargs["wait_id_factory"] = wait_id_f
                    if op_id_f is not None:
                        add_deps_kwargs["operation_id_factory"] = op_id_f
                    if srv_id_f is not None:
                        add_deps_kwargs["server_id_factory"] = srv_id_f
                    if "others" in add_init_snap or "others_raw_json" in add_init_snap:
                        loaded_others = _load_snapshot_json_field(
                            add_init_snap,
                            "others",
                            "others_raw_json",
                            default=[],
                        )
                        if isinstance(loaded_others, list):
                            add_deps_kwargs["others_loader"] = lambda _o=list(loaded_others): list(_o)
                    raw_inspected_on = add_init_snap.get("inspected_on")
                    if isinstance(raw_inspected_on, str) and raw_inspected_on.strip():
                        parsed_insp_date = date.fromisoformat(raw_inspected_on.strip())
                        add_deps_kwargs["inspected_on_factory"] = lambda _d=parsed_insp_date: _d
                    raw_manifest_ver = add_init_snap.get("manifest_version")
                    if isinstance(raw_manifest_ver, str) and raw_manifest_ver.strip():
                        add_deps_kwargs["manifest_version"] = raw_manifest_ver.strip()

                    add_deps = AddGraphDeps(**add_deps_kwargs)
                    add_graph = compile_add_graph(add_deps, checkpointer=InMemorySaver())
                    cfg_add: dict[str, Any] = {"configurable": {"thread_id": session_id}}

                    loaded_add_init = _load_snapshot_json_field(
                        add_init_snap,
                        "initial_state",
                        "initial_state_raw_json",
                        default={},
                    )
                    init_add_state = dict(loaded_add_init) if isinstance(loaded_add_init, Mapping) else {}
                    init_add_state.setdefault("session_id", session_id)
                    final_add_out = await add_graph.ainvoke(init_add_state, config=cfg_add)

                    # Replay recorded user inputs with strict idempotency on duplicate confirm delivery (04.6 / O-04-T05)
                    seen_confirm_keys: set[tuple[str | None, str | None, int | None]] = set()
                    for u_inp in list(add_init_snap.get("user_inputs") or ()):
                        u_dict = dict(u_inp)
                        u_type = str(u_dict.get("type") or u_dict.get("kind") or "")
                        if u_type == "confirm":
                            ckey = (
                                str(u_dict["command_id"]) if u_dict.get("command_id") is not None else None,
                                str(u_dict["wait_id"]) if u_dict.get("wait_id") is not None else None,
                                int(u_dict["revision"]) if isinstance(u_dict.get("revision"), int) else None,
                            )
                            if ckey in seen_confirm_keys:
                                # Duplicate confirm delivery for same (command_id, wait_id, revision) -> idempotent no-op!
                                continue
                            seen_confirm_keys.add(ckey)
                            consent_count += 1
                        final_add_out = await add_graph.ainvoke(Command(resume=u_dict), config=cfg_add)

                    actual_close_reason = final_add_out.get("close_reason")
                    actual_outcome = "closed" if actual_close_reason else "completed"
                    if actual_close_reason is not None:
                        replay_journal.close_session(
                            session_id,
                            reason=str(actual_close_reason),
                            ts=clock.now(),
                            clock_source="scenario_clock",
                            sli_excluded=True,
                        )
                    install_count = len(replay_installer.install_calls)
                    compensation_count = len(replay_installer.compensate_calls)
                    if replay_installer.captured_insufficient is not None and insufficient_reason is None:
                        ci = replay_installer.captured_insufficient
                        insufficient_reason = f"{ci.reason}: {ci.detail}" if ci.reason not in ci.detail else ci.detail
                    saved_server_ids = [
                        str(s["server_id"]) if isinstance(s, Mapping) else str(s.server_id)
                        for s in replay_repo.list_servers_public()
                    ]
                    replay_journal.finish_request(
                        req_handle.request_id,
                        outcome=actual_outcome,
                        close_reason=actual_close_reason,
                        ts=clock.now(),
                        clock_source="scenario_clock",
                    )

        except StrictReplayDivergenceError as div_exc:
            first_div_dict = {
                "step_index": div_exc.step_index,
                "step_id": div_exc.step_id,
                "field": div_exc.field,
                "divergence_kind": div_exc.divergence_kind,
                "expected_ref": div_exc.expected_ref,
                "actual_ref": div_exc.actual_ref,
                "detected_before_next_model": div_exc.detected_before_next_model,
                "raw_vs_semantic": (
                    _to_plain_dict(div_exc.raw_vs_semantic)
                    if div_exc.raw_vs_semantic is not None
                    else None
                ),
            }
        except StrictReplayInsufficientDataError as ins_exc:
            insufficient_reason = (
                f"{ins_exc.reason}: {ins_exc.detail}"
                if ins_exc.reason not in ins_exc.detail
                else ins_exc.detail
            )
        except ScriptedQueueExhaustedError as exh_exc:
            first_div_dict = {
                "step_index": strict_client.consumed_count,
                "step_id": "model_queue",
                "field": "model_queue.exhausted",
                "divergence_kind": "queue_exhausted",
                "expected_ref": str(strict_client.total_steps),
                "actual_ref": str(strict_client.consumed_count + strict_client.exhausted_calls),
                "detected_before_next_model": True,
                "detail": str(exh_exc),
            }
        except (ReplayClockExhaustedError, ReplayIdQueueExhaustedError) as q_exc:
            first_div_dict = {
                "step_index": strict_client.consumed_count,
                "step_id": "replay_sequence",
                "field": "deterministic_queue",
                "divergence_kind": "queue_exhausted",
                "expected_ref": "exact_sequence",
                "actual_ref": type(q_exc).__name__,
                "detected_before_next_model": True,
            }

        # Surface any pre-pop divergence or queue exhaustion caught inside TurnRunner/execute_role_turn FIRST!
        if first_div_dict is None and insufficient_reason is None:
            captured_div = context_gate.captured_divergence or strict_client.captured_divergence
            if captured_div is not None:
                first_div_dict = {
                    "step_index": captured_div.step_index,
                    "step_id": captured_div.step_id,
                    "field": captured_div.field,
                    "divergence_kind": captured_div.divergence_kind,
                    "expected_ref": captured_div.expected_ref,
                    "actual_ref": captured_div.actual_ref,
                    "detected_before_next_model": captured_div.detected_before_next_model,
                    "detail": str(captured_div),
                    "raw_vs_semantic": (
                        _to_plain_dict(captured_div.raw_vs_semantic)
                        if captured_div.raw_vs_semantic is not None
                        else None
                    ),
                }
            elif strict_client.captured_exhausted is not None:
                first_div_dict = {
                    "step_index": strict_client.consumed_count,
                    "step_id": "model_queue",
                    "field": "model_queue.exhausted",
                    "divergence_kind": "queue_exhausted",
                    "expected_ref": str(strict_client.total_steps),
                    "actual_ref": str(strict_client.consumed_count + strict_client.exhausted_calls),
                    "detected_before_next_model": True,
                    "detail": str(strict_client.captured_exhausted),
                }

        # Check leftover unconsumed items in ScriptedAttemptClient (O-04-T07)
        if first_div_dict is None and insufficient_reason is None:
            try:
                strict_client.assert_complete()
            except ScriptedQueueLeftoverError as left_exc:
                first_div_dict = {
                    "step_index": strict_client.consumed_count,
                    "step_id": "model_queue",
                    "field": "model_queue.unconsumed",
                    "divergence_kind": "queue_leftover",
                    "expected_ref": str(strict_client.total_steps),
                    "actual_ref": str(strict_client.consumed_count),
                    "detected_before_next_model": False,
                    "detail": str(left_exc),
                }
            except ScriptedQueueExhaustedError as exh_exc:
                first_div_dict = {
                    "step_index": strict_client.consumed_count,
                    "step_id": "model_queue",
                    "field": "model_queue.exhausted",
                    "divergence_kind": "queue_exhausted",
                    "expected_ref": str(strict_client.total_steps),
                    "actual_ref": str(strict_client.consumed_count + strict_client.exhausted_calls),
                    "detected_before_next_model": True,
                    "detail": str(exh_exc),
                }

        isolation_report: IsolationCheckReport = owned_guard.build_report()

    # Extract replayed events & control model_dispatch_validations from fresh in-memory journal
    replayed_rows = replay_journal.list_events(scope_kind="session", scope_id=replay_session_id)
    replayed_events_all = [
        {
            "event_id": r.event_id,
            "scope_kind": r.scope_kind,
            "scope_id": r.scope_id,
            "seq": r.seq,
            "kind": r.kind,
            "role": r.role,
            "turn_id": r.turn_id,
            "run_id": r.run_id,
            "call_id": r.call_id,
            "parent_call_id": r.parent_call_id,
            "model_call_id": r.model_call_id,
            "attempt_no": r.attempt_no,
            "is_fixture": r.is_fixture,
            "fixture_ref": r.fixture_ref,
            "sli_excluded": r.sli_excluded,
            "payload": dict(r.payload),
        }
        for r in replayed_rows
        if r.seq > replay_baseline_seq
    ]
    if state_write_mutator is not None:
        for ev in replayed_events_all:
            if ev.get("kind") == "state.write" and isinstance(ev.get("payload"), dict):
                ev["payload"] = state_write_mutator(dict(ev["payload"]))

    control_validations = tuple(
        read_dispatch_validations_from_journal(
            replay_journal,
            scope_keys=[("session", replay_session_id)],
        )
    )
    control_val_by_mcid = {str(v["model_call_id"]): v for v in control_validations}

    # Build step-by-step comparison via canonical compare_replay_execution (04.4 / O-04-T07)
    exp_steps = _extract_step_expectations_from_events(
        trace_events,
        orig_val_by_mcid,
        as_observed=False,
    )
    obs_steps = _extract_step_expectations_from_events(
        replayed_events_all,
        control_val_by_mcid,
        as_observed=True,
    )
    cmp_report: ReplayComparisonReport = compare_replay_execution(
        trace_id=trace_id,
        expected_steps=exp_steps,  # type: ignore[arg-type]
        observed_steps=obs_steps,  # type: ignore[arg-type]
        expected_model_queue_size=len(recorded_attempts),
        observed_model_calls=strict_client.consumed_count + strict_client.exhausted_calls,
        expected_tool_queue_size=handle_adapter.expected_count,
        observed_tool_calls=handle_adapter.consumed_count,
        forbidden_canaries=forbidden_canaries,
    )

    if first_div_dict is None and insufficient_reason is None and not cmp_report.replay_matched:
        # Ignore pure missing-original-dispatch-validation diff when O-04-T03 control check intentionally ran
        is_only_orig_val_missing = (
            allow_partial_dispatch_validations
            and original_validations_incomplete
            and cmp_report.first_divergence_kind == "dispatch_validation"
            and cmp_report.expected_ref == "null"
        )
        if not is_only_orig_val_missing:
            first_div_dict = {
                "step_index": cmp_report.first_divergence_step,
                "step_id": cmp_report.first_divergence_step_id,
                "field": cmp_report.first_divergence_field,
                "divergence_kind": cmp_report.first_divergence_kind,
                "expected_ref": cmp_report.expected_ref,
                "actual_ref": cmp_report.actual_ref,
                "detected_before_next_model": cmp_report.detected_before_next_model_response,
                "raw_vs_semantic": (
                    _to_plain_dict(cmp_report.raw_vs_semantic)
                    if cmp_report.raw_vs_semantic is not None
                    else None
                ),
            }

    actual_final_reply, observed_close_from_journal = _extract_final_reply_and_close_from_events(
        replayed_events_all
    )
    if actual_close_reason is None:
        actual_close_reason = observed_close_from_journal

    exp_reply_sha = _sha256_text(expected_final_reply)
    act_reply_sha = _sha256_text(actual_final_reply)
    final_reply_matched: bool | None = (
        (exp_reply_sha == act_reply_sha)
        if (exp_reply_sha is not None or act_reply_sha is not None)
        else True
    )
    if (
        first_div_dict is None
        and insufficient_reason is None
        and final_reply_matched is False
    ):
        first_div_dict = {
            "step_index": len(obs_steps),
            "step_id": "final_reply",
            "field": "final_reply_sha256",
            "divergence_kind": "final_reply",
            "expected_ref": f"sha256:{exp_reply_sha}",
            "actual_ref": f"sha256:{act_reply_sha}",
            "detected_before_next_model": False,
        }

    executed_child_runs = tuple(
        sorted(
            {
                str(ev["run_id"])
                for ev in replayed_events_all
                if ev.get("kind") == "agent.started" and isinstance(ev.get("run_id"), str)
            }
        )
    )
    replayed_sli_excluded = all(bool(ev.get("sli_excluded")) for ev in replayed_events_all) if replayed_events_all else True
    replayed_fixture_count = sum(1 for ev in replayed_events_all if ev.get("is_fixture"))

    # Verify source bundle byte-immutability BEFORE returning!
    after_digest = compute_bundle_directory_digest(bdir)
    immut_res: BundleImmutabilityResult = verify_bundle_immutability(before_digest, after_digest)
    replay_engine.dispose()

    if insufficient_reason is not None:
        final_status: StrictReplayStatus = "insufficient_data"
    elif first_div_dict is not None or not immut_res.unchanged or not isolation_report.isolated:
        final_status = "diverged"
    else:
        final_status = "matched"

    full_verified = (
        final_status == "matched"
        and verification.ok
        and not original_validations_incomplete
        and immut_res.unchanged
        and isolation_report.isolated
    )

    report = StrictReplayReport(
        trace_id=trace_id,
        bundle_dir=bdir.name,
        bundle_id=bundle.bundle_id,
        status=final_status,
        full_replay_verified=full_verified,
        inspect_only=False,
        replay_mode=replay_mode,
        entered_graph=entered_graph,
        verification_ok=verification.ok,
        verification_issues=issues_dicts,
        manifest_compatibility=manifest_compat_dict,
        immutability=_to_plain_dict(immut_res),
        isolation=_to_plain_dict(isolation_report),
        comparison=_to_plain_dict(cmp_report),
        first_divergence=first_div_dict,
        insufficient_data_reason=insufficient_reason,
        original_timing=trace_original_timing,
        original_dispatch_validations=original_validations_for_trace,
        control_dispatch_validations=control_validations,
        original_validations_incomplete=original_validations_incomplete,
        missing_original_validations=missing_orig_vals,
        model_queue_usage={
            "expected": len(recorded_attempts),
            "total_steps": strict_client.total_steps,
            "consumed": strict_client.consumed_count,
            "remaining": strict_client.remaining,
            "exhausted_calls": strict_client.exhausted_calls,
            "http_requests_count": strict_client.http_requests_count,
        },
        handle_queue_usage={
            "expected": handle_adapter.expected_count,
            "consumed": handle_adapter.consumed_count,
            "remaining": handle_adapter.remaining,
        },
        preflight_checks=tuple(context_gate.preflight_checks),
        expected_outcome=expected_outcome,
        actual_outcome=actual_outcome,
        expected_close_reason=expected_close_reason,
        actual_close_reason=actual_close_reason,
        expected_final_reply_sha256=exp_reply_sha,
        actual_final_reply_sha256=act_reply_sha,
        final_reply_matched=final_reply_matched,
        original_verdict_preserved=True,
        replay_journal_sli_excluded=replayed_sli_excluded,
        replayed_event_count=len(replayed_events_all),
        replayed_fixture_count=replayed_fixture_count,
        executed_child_runs=executed_child_runs,
        consent_count=consent_count,
        install_count=install_count,
        compensation_count=compensation_count,
        saved_server_ids=tuple(saved_server_ids),
    )

    # Zero secrets / zero private-message canary leakage self-audit (O-04-T08)
    report_dict = report.to_dict()
    assert_no_secrets(report_dict, path="$.strict_replay_report")
    canary_hits = _find_canaries_in_obj(report_dict, forbidden_canaries)
    if canary_hits:
        raise AssertionError(f"Private message canary leaked into StrictReplayReport: {canary_hits}")

    return report


def replay_trace_strict(
    bundle_dir: Path | str,
    *,
    trace_id: str,
    expected_inventory_sha256: str | None = None,
    registry_anchor: BundleRegistryAnchor | None = None,
    runtime_manifest: Mapping[str, Any] | None = None,
    allow_legacy_partial: bool = True,
    allow_partial_dispatch_validations: bool = False,
    strict_raw_bytes: bool = True,
    raw_secrets: Sequence[str] = (),
    forbidden_canaries: Sequence[str] = (),
    isolation_guard: ReplayIsolationGuard | None = None,
    state_write_mutator: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    tool_schema_mutator: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
    wire_override_by_call_id: Mapping[str, str] | None = None,
    extra_model_steps: Sequence[ScriptedStep] = (),
    drop_last_model_step: bool = False,
) -> StrictReplayReport:
    """Synchronous entry point for :func:`areplay_trace_strict`."""
    def _run() -> StrictReplayReport:
        return asyncio.run(
            areplay_trace_strict(
                bundle_dir,
                trace_id=trace_id,
                expected_inventory_sha256=expected_inventory_sha256,
                registry_anchor=registry_anchor,
                runtime_manifest=runtime_manifest,
                allow_legacy_partial=allow_legacy_partial,
                allow_partial_dispatch_validations=allow_partial_dispatch_validations,
                strict_raw_bytes=strict_raw_bytes,
                raw_secrets=raw_secrets,
                forbidden_canaries=forbidden_canaries,
                isolation_guard=isolation_guard,
                state_write_mutator=state_write_mutator,
                tool_schema_mutator=tool_schema_mutator,
                wire_override_by_call_id=wire_override_by_call_id,
                extra_model_steps=extra_model_steps,
                drop_last_model_step=drop_last_model_step,
            )
        )

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _run()

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_run).result()


__all__ = [
    "StrictBundleExportResult",
    "StrictHandleReplayAdapter",
    "StrictReplayAttemptClient",
    "StrictReplayContextGate",
    "StrictReplayDivergenceError",
    "StrictReplayHostReader",
    "StrictReplayInstaller",
    "StrictReplayInsufficientDataError",
    "StrictReplayReport",
    "StrictReplayRightsRechecker",
    "StrictReplayStatus",
    "areplay_trace_strict",
    "export_strict_v2_replay_bundle_from_journal",
    "replay_trace_strict",
]

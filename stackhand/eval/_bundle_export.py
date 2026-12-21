"""Leaf strict v2 ``O-04`` replay bundle exporter and SQLite dispatch-validation reader (EV-04).

Breaks the ``runner <-> replay <-> strict_replay`` circular import by owning the pure
SQLite-to-bundle export path (zero imports from any other ``stackhand.eval`` submodule).
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from stackhand.app.journal import (
    JournalEventRow,
    JournalStore,
    ModelDispatchValidationRow,
    RequestRecordRow,
    RequestWaitRow,
    redact_secrets,
)
from stackhand.observability.replay_bundle import (
    BundleWriteResult,
    ClientBundleExportForbiddenError,
    write_strict_replay_bundle,
)


def _extract_event_payload(ev: Mapping[str, Any]) -> dict[str, Any]:
    raw = ev.get("payload")
    return dict(raw) if isinstance(raw, Mapping) else {}


def read_dispatch_validations_from_journal(
    journal: JournalStore,
    *,
    scope_keys: Sequence[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Read exact ``model_dispatch_validations`` rows from SQLite preserving ``None`` values (04.2).

    Maps ``linked_event_id`` to the corresponding received ``model.finished(status='ok')`` event ID
    (matching the ``O-04`` / ``scoring.py`` contract) while preserving any distinct tool/rejection
    event ID from SQLite under ``dispatch_event_id``.
    """
    scope_set = set(scope_keys) if scope_keys is not None else None
    rows_out: list[dict[str, Any]] = []
    with Session(journal.engine) as db_session:
        # Index received model.finished(status='ok') event_ids by (scope_kind, scope_id, model_call_id)
        reply_event_by_key: dict[tuple[str, str, str], str] = {}
        ev_stmt = select(JournalEventRow).where(JournalEventRow.kind == "model.finished").order_by(
            JournalEventRow.seq.asc()
        )
        for ev_row in db_session.scalars(ev_stmt).all():
            if scope_set is not None and (ev_row.scope_kind, ev_row.scope_id) not in scope_set:
                continue
            if not ev_row.model_call_id:
                continue
            raw_p = ev_row.payload
            p_dict = (
                json.loads(raw_p)
                if isinstance(raw_p, str) and raw_p
                else (dict(raw_p) if isinstance(raw_p, Mapping) else {})
            )
            if p_dict.get("status") == "ok":
                reply_event_by_key[(ev_row.scope_kind, ev_row.scope_id, ev_row.model_call_id)] = (
                    ev_row.event_id
                )

        stmt = select(ModelDispatchValidationRow).order_by(
            ModelDispatchValidationRow.scope_kind.asc(),
            ModelDispatchValidationRow.scope_id.asc(),
            ModelDispatchValidationRow.ts.asc(),
            ModelDispatchValidationRow.model_call_id.asc(),
        )
        for row in db_session.scalars(stmt).all():
            if scope_set is not None and (row.scope_kind, row.scope_id) not in scope_set:
                continue
            rkey = (row.scope_kind, row.scope_id, row.model_call_id)
            reply_ev_id = reply_event_by_key.get(rkey)
            entry: dict[str, Any] = {
                "scope_kind": row.scope_kind,
                "scope_id": row.scope_id,
                "model_call_id": row.model_call_id,
                "format_valid": row.format_valid,
                "fmt_json": row.fmt_json,
                "fmt_schema": row.fmt_schema,
                "executed": row.executed,
                "first_problem": row.first_problem,
                "linked_event_id": reply_ev_id if reply_ev_id is not None else row.linked_event_id,
                "ts": row.ts,
            }
            if (
                row.linked_event_id is not None
                and reply_ev_id is not None
                and row.linked_event_id != reply_ev_id
            ):
                entry["dispatch_event_id"] = row.linked_event_id
            rows_out.append(entry)
    return rows_out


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
            if len(missing_parents) == 1 and not any(
                sp["parent_span_id"] is None for sp in seen_spans.values()
            ):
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


def _extract_recorded_ids_by_trace(
    events: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, list[str]]]:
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
                model_reply_event_id_by_key[
                    (str(ev["scope_kind"]), str(ev["scope_id"]), mcid)
                ] = str(ev["event_id"])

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


__all__ = [
    "StrictBundleExportResult",
    "_build_trace_tree_for_events",
    "_extract_event_payload",
    "_extract_receipts_from_events",
    "_extract_recorded_ids_by_trace",
    "_serialize_journal_row_for_bundle",
    "export_strict_v2_replay_bundle_from_journal",
    "read_dispatch_validations_from_journal",
]

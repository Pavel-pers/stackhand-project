"""Phase O-04 Part 1 tests: strict offline replay bundle, integrity verifier & isolation guardrails.

Covers ``docs/plans/O/O-04.md`` (items 1–4, 8, ``04.1``, ``04.4``, ``04.7``, ``O-04-T06``,
``O-04-T07``, ``O-04-T08``), ``docs/plans/O/OSS.md`` (``04a``–``04d``), and the client import firewall.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import socket
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
import pytest_socket
from pytest_httpx import HTTPXMock

from stackhand.observability.replay_bundle import (
    BUNDLE_SCHEMA_VERSION,
    EXTERNAL_BOUNDARY_KINDS,
    INVENTORY_FILENAME,
    STRICT_BUNDLE_REQUIRED_FILES,
    BundleRegistryAnchor,
    BundleSecretLeakError,
    BundleWriteResult,
    ClientBundleExportForbiddenError,
    DuplicateJsonKeyError,
    ExternalBoundaryViolationError,
    ObservedReplayStep,
    RecordedStepExpectation,
    ReplayClockExhaustedError,
    ReplayIdPurposeMismatchError,
    ReplayIdQueueExhaustedError,
    ReplayIsolationGuard,
    ReplayQueueUnconsumedError,
    StrictReplayIdQueue,
    StrictSequenceClock,
    check_manifest_compatibility,
    compare_json_and_raw_bytes,
    compare_replay_execution,
    compute_bundle_directory_digest,
    load_and_verify_replay_bundle,
    loads_json_strict,
    verify_bundle_immutability,
    write_strict_replay_bundle,
)

# ---------------------------------------------------------------------------
# Synthetic Stand Fixture Builders (Pure In-Memory / tmp_path, Zero Secrets)
# ---------------------------------------------------------------------------

TRACE_1 = "11111111111111111111111111111111"
TRACE_2 = "22222222222222222222222222222222"
SPAN_T1_ROOT = "1000000000000001"
SPAN_T1_MODEL = "1000000000000002"
SPAN_T2_ROOT = "2000000000000001"
SPAN_T2_MODEL = "2000000000000002"
SPAN_T2_TOOL = "2000000000000003"
SPAN_T2_REPLY = "2000000000000004"

WIRE_MR1E_ORDERED = '{"available_bytes":10,"mount":"/"}'
WIRE_MR1E_REORDERED = '{"mount":"/","available_bytes":10}'
RAW_TOOL_CALLS_ORDERED = (
    '[{"function":{"arguments":{"mount":"/","window":"5m"},"name":"host.volumes_usage"}}]'
)
RAW_TOOL_CALLS_REORDERED = (
    '[{"function":{"name":"host.volumes_usage","arguments":{"window":"5m","mount":"/"}}}]'
)


def _make_valid_bundle_payloads() -> dict[str, Any]:
    """Build a realistic 2-request chat stand bundle (TRACE_1 + TRACE_2) with exact integrity."""
    manifest: dict[str, Any] = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "bundle_id": "bundle-o04-eval-001",
        "run_id": "run-o04-eval-001",
        "env": "eval",
        "graph_revision": "5d2cbe8b624619bff0958bd6fcc45e6025502bb0",
        "dataset_version": "0.5.0",
        "dataset_hash": "a" * 64,
        "test_id": "main/e2e/mr-1e",
        "test_hash": "b" * 64,
        "variant": "base",
        "repeat": 1,
        "seed": 42,
        "tact": 2,
        "model_name": "qwen38-27b",
        "model_hash": "sha256:" + "c" * 64,
        "ollama_version": "0.40.21",
        "modelfile_hash": "d" * 64,
        "sampling_params": {
            "temperature": 0.6,
            "top_p": 0.95,
            "top_k": 20,
            "repeat_penalty": 1,
            "think": True,
            "num_ctx": 32768,
            "seed": 42,
        },
        "prompt_hashes": {
            "orchestrator": "1" * 64,
            "local": "2" * 64,
            "inspector": "3" * 64,
            "curator": "4" * 64,
        },
        "stand_image_ids": {
            "work-01": "sha256:" + "e" * 64,
            "add-01": "sha256:" + "f" * 64,
        },
        "judge_version": "codex-cli-0.42.0",
        "judge_rubric_hashes": {
            "e2e_v1": "9" * 64,
        },
    }

    events: list[dict[str, Any]] = [
        # Request 1 in same chat session (seq 1..2)
        {
            "event_id": "ev-001",
            "env": "eval",
            "scope_kind": "session",
            "scope_id": "sess-chat-1",
            "seq": 1,
            "kind": "request.started",
            "trace_id": TRACE_1,
            "span_id": SPAN_T1_ROOT,
            "parent_span_id": None,
            "payload": {"request_kind": "work_prompt"},
        },
        {
            "event_id": "ev-002",
            "env": "eval",
            "scope_kind": "session",
            "scope_id": "sess-chat-1",
            "seq": 2,
            "kind": "model.finished",
            "trace_id": TRACE_1,
            "span_id": SPAN_T1_MODEL,
            "parent_span_id": SPAN_T1_ROOT,
            "model_call_id": "mc-t1-1",
            "payload": {
                "outcome": "ok",
                "reply_received": True,
                "request_body_sha256": "1" * 64,
            },
        },
        # Request 2 in same chat session (seq 3..6) — target trace with delegate/tool + model reply
        {
            "event_id": "ev-003",
            "env": "eval",
            "scope_kind": "session",
            "scope_id": "sess-chat-1",
            "seq": 3,
            "kind": "request.started",
            "trace_id": TRACE_2,
            "span_id": SPAN_T2_ROOT,
            "parent_span_id": None,
            "payload": {"request_kind": "work_prompt"},
        },
        {
            "event_id": "ev-004",
            "env": "eval",
            "scope_kind": "session",
            "scope_id": "sess-chat-1",
            "seq": 4,
            "kind": "model.finished",
            "trace_id": TRACE_2,
            "span_id": SPAN_T2_MODEL,
            "parent_span_id": SPAN_T2_ROOT,
            "model_call_id": "mc-t2-1",
            "payload": {
                "outcome": "ok",
                "reply_received": True,
                "request_body_sha256": "2" * 64,
                "raw_ollama_tool_calls_json": RAW_TOOL_CALLS_ORDERED,
            },
        },
        {
            "event_id": "ev-005",
            "env": "eval",
            "scope_kind": "session",
            "scope_id": "sess-chat-1",
            "seq": 5,
            "kind": "tool.finished",
            "trace_id": TRACE_2,
            "span_id": SPAN_T2_TOOL,
            "parent_span_id": SPAN_T2_MODEL,
            "parent_call_id": "call-delegate-1",
            "call_id": "call-read-2",
            "payload": {
                "tool_name": "host.volumes_usage",
                "wire_str": WIRE_MR1E_ORDERED,
                "is_fixture": False,
            },
        },
        {
            "event_id": "ev-006",
            "env": "eval",
            "scope_kind": "session",
            "scope_id": "sess-chat-1",
            "seq": 6,
            "kind": "model.finished",
            "trace_id": TRACE_2,
            "span_id": SPAN_T2_REPLY,
            "parent_span_id": SPAN_T2_ROOT,
            "model_call_id": "mc-t2-2",
            "payload": {
                "outcome": "ok",
                "reply_received": True,
                "request_body_sha256": "3" * 64,
            },
        },
    ]

    completeness: dict[str, Any] = {
        "env": "eval",
        "extraction_verified": True,
        "scopes": [
            {
                "scope_kind": "session",
                "scope_id": "sess-chat-1",
                "seq_start": 1,
                "seq_end": 6,
                "event_count": 6,
                "first_event_id": "ev-001",
                "last_event_id": "ev-006",
                "extraction_verified": True,
            }
        ],
    }

    trace_tree: dict[str, Any] = {
        "traces": [
            {
                "trace_id": TRACE_1,
                "root_span_id": SPAN_T1_ROOT,
                "spans": [
                    {
                        "trace_id": TRACE_1,
                        "span_id": SPAN_T1_ROOT,
                        "parent_span_id": None,
                        "event_id": "ev-001",
                    },
                    {
                        "trace_id": TRACE_1,
                        "span_id": SPAN_T1_MODEL,
                        "parent_span_id": SPAN_T1_ROOT,
                        "event_id": "ev-002",
                    },
                ],
            },
            {
                "trace_id": TRACE_2,
                "root_span_id": SPAN_T2_ROOT,
                "spans": [
                    {
                        "trace_id": TRACE_2,
                        "span_id": SPAN_T2_ROOT,
                        "parent_span_id": None,
                        "event_id": "ev-003",
                    },
                    {
                        "trace_id": TRACE_2,
                        "span_id": SPAN_T2_MODEL,
                        "parent_span_id": SPAN_T2_ROOT,
                        "event_id": "ev-004",
                    },
                    {
                        "trace_id": TRACE_2,
                        "span_id": SPAN_T2_TOOL,
                        "parent_span_id": SPAN_T2_MODEL,
                        "event_id": "ev-005",
                        "parent_call_id": "call-delegate-1",
                    },
                    {
                        "trace_id": TRACE_2,
                        "span_id": SPAN_T2_REPLY,
                        "parent_span_id": SPAN_T2_ROOT,
                        "event_id": "ev-006",
                    },
                ],
            },
        ]
    }

    state_snapshots: list[dict[str, Any]] = [
        {
            "trace_id": TRACE_2,
            "checkpoint": "entry",
            "quotas": {"model_turns_remaining": 6, "delegations_remaining": 2},
            "wait_state": None,
        }
    ]

    model_dispatch_validations: list[dict[str, Any]] = [
        {
            "scope_kind": "session",
            "scope_id": "sess-chat-1",
            "model_call_id": "mc-t1-1",
            "format_valid": 1,
            "fmt_json": 1,
            "fmt_schema": 1,
            "executed": None,  # Genuine NULL preserved!
            "first_problem": None,
            "linked_event_id": "ev-002",
            "ts": "2026-12-18T10:00:01.000000Z",
        },
        {
            "scope_kind": "session",
            "scope_id": "sess-chat-1",
            "model_call_id": "mc-t2-1",
            "format_valid": 1,
            "fmt_json": 1,
            "fmt_schema": 1,
            "executed": 1,
            "first_problem": None,
            "linked_event_id": "ev-004",
            "ts": "2026-12-18T10:01:02.000000Z",
        },
        {
            "scope_kind": "session",
            "scope_id": "sess-chat-1",
            "model_call_id": "mc-t2-2",
            "format_valid": 1,
            "fmt_json": None,  # Genuine NULL preserved!
            "fmt_schema": None,
            "executed": None,
            "first_problem": None,
            "linked_event_id": "ev-006",
            "ts": "2026-12-18T10:01:05.000000Z",
        },
    ]

    receipts: list[dict[str, Any]] = []

    clocks: dict[str, Any] = {
        "clock_source": "scenario_clock",
        "scenario_ticks": [
            {"ts": "2026-01-01T00:00:00Z", "source": "scenario_clock"},
            {"ts": "2026-01-01T00:05:00Z", "source": "scenario_clock"},
        ],
        "original_timing": {
            "observed_at_utc": "2026-12-18T10:01:00.123456Z",
            "duration_ns": 4_250_000_000,
            "wait_ns": 0,
            "minimal_e2e_ns": 4_250_000_000,
        },
    }

    return {
        "manifest": manifest,
        "events": events,
        "completeness": completeness,
        "trace_tree": trace_tree,
        "state_snapshots": state_snapshots,
        "model_dispatch_validations": model_dispatch_validations,
        "receipts": receipts,
        "clocks": clocks,
    }


def _write_valid_bundle(bundle_dir: Path, overrides: dict[str, Any] | None = None) -> BundleWriteResult:
    payloads = _make_valid_bundle_payloads()
    if overrides:
        payloads.update(overrides)
    return write_strict_replay_bundle(
        bundle_dir,
        manifest=payloads["manifest"],
        events=payloads["events"],
        completeness=payloads["completeness"],
        trace_tree=payloads["trace_tree"],
        state_snapshots=payloads["state_snapshots"],
        model_dispatch_validations=payloads["model_dispatch_validations"],
        receipts=payloads["receipts"],
        clocks=payloads["clocks"],
    )


def _recompute_local_inventory(bundle_dir: Path) -> str:
    """Recompute bundle_inventory.json in place (simulating a local tampering attacker!)."""
    inv_path = bundle_dir / INVENTORY_FILENAME
    inv = json.loads(inv_path.read_text(encoding="utf-8"))
    new_files = []
    for fname in sorted(STRICT_BUNDLE_REQUIRED_FILES, key=lambda p: p.encode("utf-8")):
        raw = (bundle_dir / fname).read_bytes()
        new_files.append(
            {
                "path": fname,
                "sha256": hashlib.sha256(raw).hexdigest(),
                "size_bytes": len(raw),
            }
        )
    inv["files"] = new_files
    inv_bytes = (json.dumps(inv, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode(
        "utf-8"
    )
    inv_path.write_bytes(inv_bytes)
    return hashlib.sha256(inv_bytes).hexdigest()


# ===========================================================================
# 1. O-04-T06: Strict Multi-File Bundle Integrity & Manifest Compatibility
# ===========================================================================


def test_o04_t06_valid_v2_bundle_roundtrip_clock_separation_and_immutability(
    tmp_path: Path,
) -> None:
    bundle_dir = tmp_path / "valid_bundle"
    written = _write_valid_bundle(bundle_dir)
    anchor = BundleRegistryAnchor().with_anchor(TRACE_2, written.inventory_sha256)

    before_digest = compute_bundle_directory_digest(bundle_dir)
    runtime_manifest = _make_valid_bundle_payloads()["manifest"]

    res = load_and_verify_replay_bundle(
        bundle_dir,
        target_trace_id=TRACE_2,
        registry_anchor=anchor,
        runtime_manifest=runtime_manifest,
    )
    after_digest = compute_bundle_directory_digest(bundle_dir)
    immutability = verify_bundle_immutability(before_digest, after_digest)

    assert res.ok is True
    assert res.full_replay_verified is True
    assert res.bundle_tier == "strict_v2"
    assert res.inspect_only is False
    assert res.bundle is not None
    assert res.inventory_sha256 == written.inventory_sha256
    assert res.manifest_compatibility is not None and res.manifest_compatibility.compatible is True
    assert res.span_tree_verification is not None and res.span_tree_verification.ok is True
    assert res.dispatch_validation_complete is True
    assert immutability.unchanged is True
    assert immutability.added_files == ()
    assert immutability.removed_files == ()
    assert immutability.modified_files == ()

    # Full scope events preserved + target trace events cleanly isolated after full-scope check.
    assert len(res.bundle.events) == 6
    assert [e["event_id"] for e in res.bundle.target_events] == [
        "ev-003",
        "ev-004",
        "ev-005",
        "ev-006",
    ]

    # Exact wire_str & raw_ollama_tool_calls_json strings preserved byte-for-byte!
    ev_tool = next(e for e in res.bundle.target_events if e["event_id"] == "ev-005")
    ev_model = next(e for e in res.bundle.target_events if e["event_id"] == "ev-004")
    assert ev_tool["payload"]["wire_str"] == WIRE_MR1E_ORDERED
    assert ev_model["payload"]["raw_ollama_tool_calls_json"] == RAW_TOOL_CALLS_ORDERED

    # Clocks strictly separate scenario ticks from original observed timing.
    assert len(res.bundle.clocks.scenario_ticks) == 2
    assert res.bundle.clocks.scenario_ticks[0]["ts"] == "2026-01-01T00:00:00Z"
    assert res.bundle.clocks.observed_at_utc == "2026-12-18T10:01:00.123456Z"
    assert res.bundle.clocks.duration_ns == 4_250_000_000
    assert res.bundle.clocks.wait_ns == 0
    assert res.bundle.clocks.minimal_e2e_ns == 4_250_000_000

    # Genuine NULLs preserved in model_dispatch_validations (never coerced to 0!).
    mdv_t2_2 = next(row for row in res.bundle.model_dispatch_validations if row["model_call_id"] == "mc-t2-2")
    assert mdv_t2_2["fmt_json"] is None
    assert mdv_t2_2["fmt_schema"] is None
    assert mdv_t2_2["executed"] is None

    # Immutability detector catches post-replay modification too.
    (bundle_dir / "receipts.json").write_text('[{"tampered":true}]\n', encoding="utf-8")
    mutated_check = verify_bundle_immutability(before_digest, compute_bundle_directory_digest(bundle_dir))
    assert mutated_check.unchanged is False
    assert mutated_check.modified_files == ("receipts.json",)


def test_o04_t06_a_rejects_deleted_model_reply_event(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "deleted_reply"
    _write_valid_bundle(bundle_dir)
    events = json.loads((bundle_dir / "events.json").read_text(encoding="utf-8"))
    events = [ev for ev in events if ev["event_id"] != "ev-006"]
    (bundle_dir / "events.json").write_text(json.dumps(events), encoding="utf-8")
    # Even if local inventory is recomputed, completeness + trace_tree + dispatch checks reject!
    _recompute_local_inventory(bundle_dir)

    res = load_and_verify_replay_bundle(bundle_dir, target_trace_id=TRACE_2)
    assert res.ok is False
    assert res.full_replay_verified is False
    assert res.bundle is None
    assert "completeness_count_mismatch" in res.error_codes
    assert "trace_tree_event_missing" in res.error_codes


def test_o04_t06_b_rejects_deleted_state_snapshots(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "deleted_snapshots"
    _write_valid_bundle(bundle_dir)
    (bundle_dir / "state_snapshots.json").unlink()

    res = load_and_verify_replay_bundle(bundle_dir, target_trace_id=TRACE_2)
    assert res.ok is False
    assert res.full_replay_verified is False
    assert res.bundle is None
    assert res.inspect_only is False
    assert "state_snapshots.json" in res.missing_files
    assert "missing_required_file" in res.error_codes


def test_o04_t06_c_rejects_deleted_completeness(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "deleted_completeness"
    _write_valid_bundle(bundle_dir)
    (bundle_dir / "completeness.json").unlink()

    res = load_and_verify_replay_bundle(bundle_dir, target_trace_id=TRACE_2)
    assert res.ok is False
    assert res.full_replay_verified is False
    assert res.bundle is None
    assert res.inspect_only is False
    assert "completeness.json" in res.missing_files
    assert "missing_required_file" in res.error_codes


def test_o04_t06_d_rejects_unexpected_extra_file(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "extra_file"
    _write_valid_bundle(bundle_dir)
    (bundle_dir / "rogue_notes.txt").write_text("unexpected sidecar\n", encoding="utf-8")

    res = load_and_verify_replay_bundle(bundle_dir, target_trace_id=TRACE_2)
    assert res.ok is False
    assert res.full_replay_verified is False
    assert res.bundle is None
    assert "rogue_notes.txt" in res.extra_files
    assert "unexpected_extra_file" in res.error_codes


def test_o04_t06_e_rejects_duplicate_seq_in_neighboring_request_before_target_selection(
    tmp_path: Path,
) -> None:
    bundle_dir = tmp_path / "dup_seq_neighbor"
    payloads = _make_valid_bundle_payloads()
    # Corrupt seq ONLY in neighboring request TRACE_1 (ev-002 duplicates seq=1 of ev-001),
    # while target request TRACE_2 (seq 3..6) itself looks locally intact!
    payloads["events"][1]["seq"] = 1
    _write_valid_bundle(bundle_dir, overrides=payloads)

    res = load_and_verify_replay_bundle(bundle_dir, target_trace_id=TRACE_2)
    assert res.ok is False
    assert res.full_replay_verified is False
    assert res.bundle is None
    assert "duplicate_seq" in res.error_codes


def test_o04_t06_f_rejects_duplicate_json_keys_at_any_depth(tmp_path: Path) -> None:
    # Direct strict JSON parser check (top-level + deeply nested).
    with pytest.raises(DuplicateJsonKeyError) as exc_top:
        loads_json_strict('{"a": 1, "a": 2}')
    assert exc_top.value.key == "a"

    with pytest.raises(DuplicateJsonKeyError) as exc_nested:
        loads_json_strict('{"outer": [{"inner": {"x": 1, "x": 2}}]}')
    assert exc_nested.value.key == "x"

    # Inside a bundle JSON file (even if inventory checksums are locally recomputed!).
    bundle_dir = tmp_path / "dup_json_key_bundle"
    _write_valid_bundle(bundle_dir)
    (bundle_dir / "receipts.json").write_text('[{"a": 1, "a": 2}]\n', encoding="utf-8")
    _recompute_local_inventory(bundle_dir)

    res = load_and_verify_replay_bundle(bundle_dir, target_trace_id=TRACE_2)
    assert res.ok is False
    assert res.full_replay_verified is False
    assert res.bundle is None
    assert "duplicate_json_key" in res.error_codes


def test_o04_t06_g_rejects_single_byte_checksum_corruption(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "one_byte_corrupt"
    _write_valid_bundle(bundle_dir)
    clocks_path = bundle_dir / "clocks.json"
    raw = bytearray(clocks_path.read_bytes())
    # Flip a single ASCII digit inside duration_ns (valid JSON, exact 1-byte mutation!).
    idx = raw.index(b"4250000000")
    raw[idx] = ord("5")
    clocks_path.write_bytes(bytes(raw))

    res = load_and_verify_replay_bundle(bundle_dir, target_trace_id=TRACE_2)
    assert res.ok is False
    assert res.full_replay_verified is False
    assert res.bundle is None
    assert "clocks.json" in res.checksum_mismatches
    assert "checksum_mismatch" in res.error_codes


def test_o04_t06_h_rejects_incompatible_prompt_hashes_and_strict_sampling_types(
    tmp_path: Path,
) -> None:
    bundle_dir = tmp_path / "manifest_drift"
    _write_valid_bundle(bundle_dir)

    runtime_manifest = _make_valid_bundle_payloads()["manifest"]
    runtime_manifest["prompt_hashes"]["local"] = "f" * 64
    runtime_manifest["sampling_params"]["think"] = 1  # bool True vs int 1 -> type_mismatch!
    runtime_manifest["sampling_params"]["top_k"] = 20.0  # int 20 vs float 20.0 -> type_mismatch!
    runtime_manifest["sampling_params"]["repeat_penalty"] = False  # int 1 vs bool False!
    runtime_manifest["graph_revision"] = "deadbeef"
    runtime_manifest["judge_rubric_hashes"]["e2e_v1"] = "8" * 64

    res = load_and_verify_replay_bundle(
        bundle_dir,
        target_trace_id=TRACE_2,
        runtime_manifest=runtime_manifest,
    )
    assert res.ok is False
    assert res.full_replay_verified is False
    assert res.bundle is None
    assert "manifest_incompatible" in res.error_codes
    assert res.manifest_compatibility is not None
    assert res.manifest_compatibility.compatible is False
    assert "prompt_hashes.local" in res.manifest_compatibility.incompatible_fields
    assert "sampling_params.think" in res.manifest_compatibility.incompatible_fields
    assert "sampling_params.top_k" in res.manifest_compatibility.incompatible_fields
    assert "sampling_params.repeat_penalty" in res.manifest_compatibility.incompatible_fields
    assert "graph_revision" in res.manifest_compatibility.incompatible_fields
    assert "judge_rubric_hashes.e2e_v1" in res.manifest_compatibility.incompatible_fields

    # Direct 0 vs False & 11 vs 11.0 strict JSON type test on check_manifest_compatibility.
    m1 = {"sampling_params": {"temperature": 0, "top_k": 11}}
    m2 = {"sampling_params": {"temperature": False, "top_k": 11.0}}
    compat = check_manifest_compatibility(m1, m2)
    assert compat.compatible is False
    assert compat.incompatible_fields == ("sampling_params.temperature", "sampling_params.top_k")
    assert all(m.reason == "type_mismatch" for m in compat.mismatches)


def test_o04_t06_i_rejects_unknown_trace_id(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "unknown_trace"
    _write_valid_bundle(bundle_dir)

    res = load_and_verify_replay_bundle(
        bundle_dir,
        target_trace_id="99999999999999999999999999999999",
    )
    assert res.ok is False
    assert res.full_replay_verified is False
    assert res.bundle is None
    assert "unknown_trace_id" in res.error_codes


def test_o04_t06_j_independent_registry_anchor_catches_rechecksummed_parent_call_id_tamper(
    tmp_path: Path,
) -> None:
    bundle_dir = tmp_path / "tampered_parent_call_id"
    written = _write_valid_bundle(bundle_dir)

    # Persist independent external registry anchor OUTSIDE bundle_dir!
    anchor_file = tmp_path / "external_registry_anchor.json"
    BundleRegistryAnchor().with_anchor(TRACE_2, written.inventory_sha256).save(anchor_file)
    reloaded_anchor = BundleRegistryAnchor.load(anchor_file)

    # Attacker tampers ONLY parent_call_id in BOTH events.json & trace_tree.json
    # AND recomputes local bundle_inventory.json so internal checksums look self-consistent!
    events = json.loads((bundle_dir / "events.json").read_text(encoding="utf-8"))
    for ev in events:
        if ev["event_id"] == "ev-005":
            ev["parent_call_id"] = "call-delegate-TAMPERED"
    (bundle_dir / "events.json").write_text(json.dumps(events), encoding="utf-8")

    tree = json.loads((bundle_dir / "trace_tree.json").read_text(encoding="utf-8"))
    for tr in tree["traces"]:
        for sp in tr["spans"]:
            if sp.get("event_id") == "ev-005":
                sp["parent_call_id"] = "call-delegate-TAMPERED"
    (bundle_dir / "trace_tree.json").write_text(json.dumps(tree), encoding="utf-8")

    recomputed_inv_sha = _recompute_local_inventory(bundle_dir)
    assert recomputed_inv_sha != written.inventory_sha256

    # Caught via expected_inventory_sha256 AND via BundleRegistryAnchor!
    res_hash = load_and_verify_replay_bundle(
        bundle_dir,
        target_trace_id=TRACE_2,
        expected_inventory_sha256=written.inventory_sha256,
    )
    assert res_hash.ok is False
    assert res_hash.full_replay_verified is False
    assert res_hash.bundle is None
    assert "inventory_anchor_mismatch" in res_hash.error_codes

    res_anchor = load_and_verify_replay_bundle(
        bundle_dir,
        target_trace_id=TRACE_2,
        registry_anchor=reloaded_anchor,
    )
    assert res_anchor.ok is False
    assert res_anchor.full_replay_verified is False
    assert "inventory_anchor_mismatch" in res_anchor.error_codes

    # Also verify BagIt single-listing rule catches duplicate file path inside bundle_inventory.json!
    inv_obj = json.loads((bundle_dir / INVENTORY_FILENAME).read_text(encoding="utf-8"))
    inv_obj["files"].append(dict(inv_obj["files"][0]))
    (bundle_dir / INVENTORY_FILENAME).write_text(json.dumps(inv_obj), encoding="utf-8")
    res_dup_inv = load_and_verify_replay_bundle(bundle_dir, target_trace_id=TRACE_2)
    assert res_dup_inv.ok is False
    assert "duplicate_inventory_entry" in res_dup_inv.error_codes


def test_o04_t06_legacy_v1_partial_bundle_marked_inspect_only_never_full_replay(
    tmp_path: Path,
) -> None:
    legacy_dir = tmp_path / "legacy_v1"
    legacy_dir.mkdir()
    (legacy_dir / "manifest.json").write_text(
        json.dumps({"schema_version": 1, "env": "eval", "run_id": "legacy-run-1"}),
        encoding="utf-8",
    )
    (legacy_dir / "observations.jsonl").write_text('{"event_id":"old-1"}\n', encoding="utf-8")

    res = load_and_verify_replay_bundle(legacy_dir, allow_legacy_partial=True)
    assert res.ok is False
    assert res.full_replay_verified is False
    assert res.bundle_tier == "legacy_partial"
    assert res.inspect_only is True
    assert res.bundle is None
    assert "completeness.json" in res.missing_files
    assert "legacy_partial_bundle" in res.error_codes

    # Disallowing legacy partial forces invalid + inspect_only=False.
    res_strict = load_and_verify_replay_bundle(legacy_dir, allow_legacy_partial=False)
    assert res_strict.ok is False
    assert res_strict.bundle_tier == "invalid"
    assert res_strict.inspect_only is False

    # Client-env v1 bundle is NEVER allowed even for inspect_only!
    client_v1 = tmp_path / "legacy_client"
    client_v1.mkdir()
    (client_v1 / "manifest.json").write_text(
        json.dumps({"schema_version": 1, "env": "client", "run_id": "client-1"}),
        encoding="utf-8",
    )
    (client_v1 / "observations.jsonl").write_text('{"event_id":"c-1"}\n', encoding="utf-8")
    res_client = load_and_verify_replay_bundle(client_v1, allow_legacy_partial=True)
    assert res_client.ok is False
    assert res_client.bundle_tier == "invalid"
    assert res_client.inspect_only is False
    assert "client_env_forbidden" in res_client.error_codes


def test_o04_t06_dispatch_validations_flag_missing_or_conflicting_without_coercing_null(
    tmp_path: Path,
) -> None:
    # 1. Missing mandatory validation row for received model reply mc-t2-2 -> rejected, never coerced.
    missing_dir = tmp_path / "missing_mdv"
    payloads = _make_valid_bundle_payloads()
    payloads["model_dispatch_validations"] = [
        row for row in payloads["model_dispatch_validations"] if row["model_call_id"] != "mc-t2-2"
    ]
    _write_valid_bundle(missing_dir, overrides=payloads)

    res_missing = load_and_verify_replay_bundle(missing_dir, target_trace_id=TRACE_2)
    assert res_missing.ok is False
    assert res_missing.full_replay_verified is False
    assert res_missing.dispatch_validation_complete is False
    assert any(
        d.code == "missing_mandatory_validation" and d.model_call_id == "mc-t2-2"
        for d in res_missing.dispatch_validation_issues
    )

    # 2. Conflicting duplicate row for same (scope_kind, scope_id, model_call_id).
    conflict_dir = tmp_path / "conflict_mdv"
    payloads_conflict = _make_valid_bundle_payloads()
    dup_row = dict(payloads_conflict["model_dispatch_validations"][1])
    dup_row["format_valid"] = 0
    payloads_conflict["model_dispatch_validations"].append(dup_row)
    _write_valid_bundle(conflict_dir, overrides=payloads_conflict)

    res_conflict = load_and_verify_replay_bundle(conflict_dir, target_trace_id=TRACE_2)
    assert res_conflict.ok is False
    assert res_conflict.dispatch_validation_complete is False
    assert any(d.code == "conflicting_validation" for d in res_conflict.dispatch_validation_issues)

    # 3. Network failure without reply does NOT require a validation row (O-04 item 2).
    net_fail_dir = tmp_path / "network_fail_no_reply"
    payloads_net = _make_valid_bundle_payloads()
    payloads_net["events"].append(
        {
            "event_id": "ev-007",
            "env": "eval",
            "scope_kind": "session",
            "scope_id": "sess-chat-1",
            "seq": 7,
            "kind": "model.finished",
            "trace_id": TRACE_2,
            "span_id": "2000000000000005",
            "parent_span_id": SPAN_T2_ROOT,
            "model_call_id": "mc-t2-net-fail",
            "payload": {"outcome": "network", "reply_received": False},
        }
    )
    payloads_net["completeness"]["scopes"][0]["seq_end"] = 7
    payloads_net["completeness"]["scopes"][0]["event_count"] = 7
    payloads_net["completeness"]["scopes"][0]["last_event_id"] = "ev-007"
    payloads_net["trace_tree"]["traces"][1]["spans"].append(
        {
            "trace_id": TRACE_2,
            "span_id": "2000000000000005",
            "parent_span_id": SPAN_T2_ROOT,
            "event_id": "ev-007",
        }
    )
    _write_valid_bundle(net_fail_dir, overrides=payloads_net)
    res_net = load_and_verify_replay_bundle(net_fail_dir, target_trace_id=TRACE_2)
    assert res_net.ok is True
    assert res_net.dispatch_validation_complete is True


def test_o04_t06_extra_integrity_edges_manifest_axes_trace_tree_cycle_and_extraction_unverified(
    tmp_path: Path,
) -> None:
    # 1. All 12 manifest axes checked cleanly across nested E16 / U-build shapes.
    base_e16 = {
        "graph_revision": "rev-1",
        "dataset_version": "0.5.0",
        "dataset_hash": "a" * 64,
        "model": {
            "name": "qwen38-27b",
            "runtime_tag_digest": "sha256:" + "b" * 64,
            "ollama_version": "0.40.21",
            "modelfile_sha256": "c" * 64,
            "sampling_params": {"temperature": 0.6, "seed": 42},
        },
        "role_prompt_hashes": {"orchestrator": "1" * 64, "local": "2" * 64},
        "sandbox_images": {"work-01": "img-1"},
        "judge": {
            "codex_cli_version": "0.42.0",
            "rubric_hashes": {"r1": "9" * 64},
        },
    }
    drifted_e16 = {
        "graph_revision": "rev-2",
        "dataset_version": "0.5.1",
        "dataset_hash": "0" * 64,
        "model": {
            "name": "qwen38-9b",
            "runtime_tag_digest": "sha256:" + "0" * 64,
            "ollama_version": "0.40.22",
            "modelfile_sha256": "0" * 64,
            "sampling_params": {"temperature": 0.6, "seed": 42.0},
        },
        "role_prompt_hashes": {"orchestrator": "1" * 64, "local": "0" * 64},
        "sandbox_images": {"work-01": "img-2"},
        "judge": {
            "codex_cli_version": "0.43.0",
            "rubric_hashes": {"r1": "0" * 64},
        },
    }
    compat = check_manifest_compatibility(base_e16, drifted_e16)
    assert compat.compatible is False
    assert set(compat.incompatible_axes) == {
        "graph_revision",
        "dataset_version",
        "dataset_hash",
        "model_name",
        "model_hash",
        "ollama_version",
        "modelfile_hash",
        "sampling_params",
        "prompt_hashes",
        "stand_image_ids",
        "judge_version",
        "judge_rubric_hashes",
    }

    # 2. Trace tree cycle / two roots rejected via verify_span_tree.
    cycle_dir = tmp_path / "trace_cycle"
    p_cycle = _make_valid_bundle_payloads()
    # Create a cycle between SPAN_T2_MODEL and SPAN_T2_TOOL.
    p_cycle["trace_tree"]["traces"][1]["spans"][1]["parent_span_id"] = SPAN_T2_TOOL
    _write_valid_bundle(cycle_dir, overrides=p_cycle)
    res_cycle = load_and_verify_replay_bundle(cycle_dir, target_trace_id=TRACE_2)
    assert res_cycle.ok is False
    assert "trace_tree_invalid" in res_cycle.error_codes
    assert res_cycle.span_tree_verification is not None
    assert res_cycle.span_tree_verification.ok is False

    # 3. completeness.json extraction_verified=False rejected.
    unverified_dir = tmp_path / "extraction_unverified"
    p_unv = _make_valid_bundle_payloads()
    p_unv["completeness"]["extraction_verified"] = False
    _write_valid_bundle(unverified_dir, overrides=p_unv)
    res_unv = load_and_verify_replay_bundle(unverified_dir, target_trace_id=TRACE_2)
    assert res_unv.ok is False
    assert "extraction_unverified" in res_unv.error_codes

    # 4. Duplicate event_id with conflicting payload rejected.
    dup_ev_dir = tmp_path / "dup_event_id"
    p_dup = _make_valid_bundle_payloads()
    conflicting = dict(p_dup["events"][-1])
    conflicting["seq"] = 7
    conflicting["payload"] = {"outcome": "ok", "reply_received": True, "request_body_sha256": "9" * 64}
    p_dup["events"].append(conflicting)
    p_dup["completeness"]["scopes"][0]["seq_end"] = 7
    p_dup["completeness"]["scopes"][0]["event_count"] = 7
    _write_valid_bundle(dup_ev_dir, overrides=p_dup)
    res_dup = load_and_verify_replay_bundle(dup_ev_dir, target_trace_id=TRACE_2)
    assert res_dup.ok is False
    assert "duplicate_event_id_conflict" in res_dup.error_codes


# ===========================================================================
# 2. O-04-T07: Semantic vs Raw Bytes & First-Divergence Execution Report
# ===========================================================================


def _make_sample_expected_steps() -> list[RecordedStepExpectation]:
    return [
        RecordedStepExpectation(
            step_index=1,
            step_id="step-1-tool-read",
            node_name="execute_local_tool",
            transition_to="local_turn",
            state_reads={"active_host": "work-01"},
            state_writes={"last_tool": "host.volumes_usage"},
            wire_str=WIRE_MR1E_ORDERED,
            consumes_tool_response=True,
        ),
        RecordedStepExpectation(
            step_index=2,
            step_id="step-2-model-turn",
            node_name="local_turn",
            transition_to="finalize",
            state_reads={"quota_remaining": 3},
            state_writes={"quota_remaining": 2},
            request_body_sha256="a" * 64,
            raw_ollama_tool_calls_json=RAW_TOOL_CALLS_ORDERED,
            dispatch_validation={"format_valid": 1, "fmt_json": 1, "fmt_schema": 1, "executed": None},
            consumes_model_response=True,
        ),
        RecordedStepExpectation(
            step_index=3,
            step_id="step-3-finalize",
            node_name="finalize",
            transition_to="__end__",
            final_reply="Volume / has 28.8 GiB available (erroneous rounding reproduced).",
            outcome="answer",
        ),
    ]


def _to_observed_steps(steps: list[RecordedStepExpectation]) -> list[ObservedReplayStep]:
    return [
        ObservedReplayStep(
            step_index=s.step_index,
            step_id=s.step_id,
            node_name=s.node_name,
            transition_to=s.transition_to,
            state_reads=dict(s.state_reads),
            state_writes=dict(s.state_writes),
            request_body_sha256=s.request_body_sha256,
            wire_str=s.wire_str,
            raw_ollama_tool_calls_json=s.raw_ollama_tool_calls_json,
            dispatch_validation=dict(s.dispatch_validation) if s.dispatch_validation else None,
            final_reply=s.final_reply,
            outcome=s.outcome,
            consumes_model_response=s.consumes_model_response,
            consumes_tool_response=s.consumes_tool_response,
        )
        for s in steps
    ]


def test_o04_t07_exact_match_reproduces_erroneous_original_verdict_unchanged() -> None:
    expected = _make_sample_expected_steps()
    observed = _to_observed_steps(expected)

    report = compare_replay_execution(
        trace_id=TRACE_2,
        expected_steps=expected,
        observed_steps=observed,
        original_verdict="wrong_answer",
    )
    assert report.replay_matched is True
    assert report.exact_byte_matched is True
    assert report.original_verdict == "wrong_answer"
    assert report.original_verdict_unchanged is True
    assert report.steps_compared == 3
    assert report.last_matched_step == 3
    assert report.first_divergence_step is None
    assert report.first_divergence_kind == "none"
    assert report.queue_usage.balanced is True
    assert report.violations == ()


def test_o04_t07_mutated_state_field_reports_exact_first_divergence() -> None:
    expected = _make_sample_expected_steps()
    observed = _to_observed_steps(expected)
    # Mutate a state field in executed transition step 2!
    observed[1] = ObservedReplayStep(
        **{
            **observed[1].__dict__,
            "state_writes": {"quota_remaining": 1},
        }
    )

    report = compare_replay_execution(
        trace_id=TRACE_2,
        expected_steps=expected,
        observed_steps=observed,
        original_verdict="pass",
    )
    assert report.replay_matched is False
    assert report.exact_byte_matched is False
    assert report.original_verdict == "pass"
    assert report.original_verdict_unchanged is True
    assert report.last_matched_step == 1
    assert report.last_matched_step_id == "step-1-tool-read"
    assert report.first_divergence_step == 2
    assert report.first_divergence_step_id == "step-2-model-turn"
    assert report.first_divergence_field == "state_writes.quota_remaining"
    assert report.first_divergence_kind == "state_field"
    assert report.expected_ref == 2
    assert report.actual_ref == 1


def test_o04_t07_reordered_json_keys_detected_before_next_model_response() -> None:
    # Direct MR-1e 04.4 check on compare_json_and_raw_bytes!
    cmp_mr1e = compare_json_and_raw_bytes(
        expected_raw=WIRE_MR1E_ORDERED,
        actual_raw=WIRE_MR1E_REORDERED,
        label="ToolMessage.content",
    )
    assert cmp_mr1e.semantic_equal is True
    assert cmp_mr1e.raw_bytes_equal is False
    assert cmp_mr1e.status == "key_order_or_formatting_diff"
    assert cmp_mr1e.expected_sha256 != cmp_mr1e.actual_sha256

    # Strict JSON semantic mismatch (10 vs 10.0) & duplicate JSON key invalid_json.
    cmp_type = compare_json_and_raw_bytes(
        expected_raw='{"available_bytes":10}',
        actual_raw='{"available_bytes":10.0}',
    )
    assert cmp_type.semantic_equal is False
    assert cmp_type.status == "semantic_mismatch"

    cmp_dup = compare_json_and_raw_bytes(
        expected_raw='{"a":1,"a":2}',
        actual_raw='{"a":2}',
    )
    assert cmp_dup.semantic_equal is False
    assert cmp_dup.status == "invalid_json"
    assert cmp_dup.detail_code == "duplicate_json_key"

    # Execution replay: reordered keys in step 1 wire_str detected BEFORE step 2 consumes model response!
    expected = _make_sample_expected_steps()
    observed = _to_observed_steps(expected)
    observed[0] = ObservedReplayStep(**{**observed[0].__dict__, "wire_str": WIRE_MR1E_REORDERED})

    report = compare_replay_execution(
        trace_id=TRACE_2,
        expected_steps=expected,
        observed_steps=observed,
        original_verdict="wrong_answer",
    )
    assert report.replay_matched is False
    assert report.exact_byte_matched is False
    assert report.original_verdict_unchanged is True
    assert report.first_divergence_step == 1
    assert report.first_divergence_field == "wire_str"
    assert report.first_divergence_kind == "wire_str_raw_bytes"
    assert report.detected_before_next_model_response is True
    assert report.raw_vs_semantic is not None
    assert report.raw_vs_semantic.semantic_equal is True
    assert report.raw_vs_semantic.raw_bytes_equal is False
    assert report.raw_vs_semantic.status == "key_order_or_formatting_diff"

    # Also verify raw_ollama_tool_calls_json key reordering detection.
    observed_tc = _to_observed_steps(expected)
    observed_tc[1] = ObservedReplayStep(
        **{**observed_tc[1].__dict__, "raw_ollama_tool_calls_json": RAW_TOOL_CALLS_REORDERED}
    )
    report_tc = compare_replay_execution(
        trace_id=TRACE_2,
        expected_steps=expected,
        observed_steps=observed_tc,
    )
    assert report_tc.replay_matched is False
    assert report_tc.exact_byte_matched is False
    assert report_tc.first_divergence_kind == "tool_calls_raw_bytes"
    assert report_tc.raw_vs_semantic is not None
    assert report_tc.raw_vs_semantic.semantic_equal is True
    assert report_tc.raw_vs_semantic.raw_bytes_equal is False


def test_o04_t07_detects_queue_overrun_and_unconsumed_leftovers() -> None:
    expected = _make_sample_expected_steps()
    observed = _to_observed_steps(expected)

    # 1. Extra model call (overrun)
    overrun_model = compare_replay_execution(
        trace_id=TRACE_2,
        expected_steps=expected,
        observed_steps=observed,
        expected_model_queue_size=1,
        observed_model_calls=2,
    )
    assert overrun_model.replay_matched is False
    assert overrun_model.queue_usage.balanced is False
    assert overrun_model.queue_usage.extra_model_calls == 1
    assert overrun_model.first_divergence_kind == "queue_overrun"
    assert overrun_model.first_divergence_field == "model_queue"

    # 2. Unconsumed model entry leftover
    unconsumed_model = compare_replay_execution(
        trace_id=TRACE_2,
        expected_steps=expected,
        observed_steps=observed,
        expected_model_queue_size=2,
        observed_model_calls=1,
    )
    assert unconsumed_model.replay_matched is False
    assert unconsumed_model.queue_usage.unconsumed_model_entries == 1
    assert unconsumed_model.first_divergence_kind == "queue_unconsumed"
    assert unconsumed_model.first_divergence_field == "model_queue"

    # 3. Extra tool call (overrun) & unconsumed tool entry leftover
    overrun_tool = compare_replay_execution(
        trace_id=TRACE_2,
        expected_steps=expected,
        observed_steps=observed,
        expected_tool_queue_size=1,
        observed_tool_calls=2,
    )
    assert overrun_tool.replay_matched is False
    assert overrun_tool.queue_usage.extra_tool_calls == 1
    assert overrun_tool.first_divergence_kind == "queue_overrun"
    assert overrun_tool.first_divergence_field == "tool_queue"

    unconsumed_tool = compare_replay_execution(
        trace_id=TRACE_2,
        expected_steps=expected,
        observed_steps=observed,
        expected_tool_queue_size=2,
        observed_tool_calls=1,
    )
    assert unconsumed_tool.replay_matched is False
    assert unconsumed_tool.queue_usage.unconsumed_tool_entries == 1
    assert unconsumed_tool.first_divergence_kind == "queue_unconsumed"
    assert unconsumed_tool.first_divergence_field == "tool_queue"


def test_o04_t07_request_body_hash_and_null_vs_zero_dispatch_validation_divergence() -> None:
    expected = _make_sample_expected_steps()

    # 1. Prepared POST request_body_sha256 mismatch detected BEFORE consuming model response.
    obs_hash = _to_observed_steps(expected)
    obs_hash[1] = ObservedReplayStep(**{**obs_hash[1].__dict__, "request_body_sha256": "f" * 64})
    rep_hash = compare_replay_execution(
        trace_id=TRACE_2,
        expected_steps=expected,
        observed_steps=obs_hash,
    )
    assert rep_hash.replay_matched is False
    assert rep_hash.first_divergence_step == 2
    assert rep_hash.first_divergence_kind == "request_body_hash"
    assert rep_hash.first_divergence_field == "request_body_sha256"
    assert rep_hash.detected_before_next_model_response is True

    # 2. Dispatch validation NULL vs 0 divergence caught strictly (no coercion!).
    obs_dv = _to_observed_steps(expected)
    obs_dv[1] = ObservedReplayStep(
        **{
            **obs_dv[1].__dict__,
            "dispatch_validation": {"format_valid": 1, "fmt_json": 1, "fmt_schema": 1, "executed": 0},
        }
    )
    rep_dv = compare_replay_execution(
        trace_id=TRACE_2,
        expected_steps=expected,
        observed_steps=obs_dv,
    )
    assert rep_dv.replay_matched is False
    assert rep_dv.first_divergence_kind == "dispatch_validation"
    assert rep_dv.first_divergence_field == "dispatch_validation.executed"
    assert rep_dv.expected_ref is None
    assert rep_dv.actual_ref == 0


# ===========================================================================
# 3. O-04-T08: Zero-External-Call Isolation, HTTPX, Sockets, Secrets & Clocks
# ===========================================================================


def test_o04_t08_clean_replay_isolation_zero_counters_and_zero_httpx(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    bundle_dir = tmp_path / "clean_replay_iso"
    written = _write_valid_bundle(bundle_dir)

    with ReplayIsolationGuard() as guard:
        ver = load_and_verify_replay_bundle(
            bundle_dir,
            target_trace_id=TRACE_2,
            expected_inventory_sha256=written.inventory_sha256,
        )
        assert ver.ok is True
        expected = _make_sample_expected_steps()
        cmp_report = compare_replay_execution(
            trace_id=TRACE_2,
            expected_steps=expected,
            observed_steps=_to_observed_steps(expected),
        )
        assert cmp_report.replay_matched is True
        iso_report = guard.assert_isolated(httpx_mock=httpx_mock)

    assert iso_report.isolated is True
    assert iso_report.httpx_requests_count == 0
    assert len(httpx_mock.get_requests()) == 0
    assert iso_report.violations == ()
    for kind in EXTERNAL_BOUNDARY_KINDS:
        assert iso_report.boundary_counts[kind].call_count == 0
        assert iso_report.boundary_counts[kind].await_count == 0


async def test_o04_t08_swallowed_exception_and_unawaited_call_still_caught() -> None:
    import asyncssh

    async with ReplayIsolationGuard() as guard:
        # 1. Swallowed exception around tripped async boundary stub!
        swallowed = False
        try:
            await asyncssh.connect("127.0.0.1")
        except Exception:  # noqa: BLE001 — intentionally simulating swallowed external-call error
            swallowed = True
        assert swallowed is True

        # 2. Unawaited call to tripped async boundary stub (04a: call_count=2, await_count=1)!
        coro: Any = asyncssh.connect("127.0.0.1")
        coro.close()

        report = guard.build_report()

    assert report.isolated is False
    assert report.boundary_counts["ssh_connect"].call_count == 2
    assert report.boundary_counts["ssh_connect"].await_count == 1
    assert any(v.startswith("ssh_connect:") for v in report.violations)
    with pytest.raises(ExternalBoundaryViolationError) as exc_info:
        guard.assert_isolated()
    assert exc_info.value.boundary == "ssh_connect"

    # Error message & IsolationCheckReport MUST NEVER echo raw IPs, URLs, or passwords!
    async with ReplayIsolationGuard() as safe_guard:
        with pytest.raises(ExternalBoundaryViolationError) as safe_exc:
            await asyncssh.connect("10.99.88.77", password="SUPER_SECRET_PASSWORD_123")
        safe_rep = safe_guard.build_report()
    err_text = str(safe_exc.value)
    rep_json = json.dumps(safe_rep.to_safe_dict())
    assert "10.99.88.77" not in err_text and "10.99.88.77" not in rep_json
    assert "SUPER_SECRET_PASSWORD_123" not in err_text and "SUPER_SECRET_PASSWORD_123" not in rep_json


async def test_o04_t08_positive_self_test_triggers_all_five_live_boundaries() -> None:
    # Sync positive self-test proves all 5 boundaries trip with counter == 1.
    sync_counts = ReplayIsolationGuard.run_positive_self_test()
    assert set(sync_counts.keys()) == set(EXTERNAL_BOUNDARY_KINDS)
    assert all(count == 1 for count in sync_counts.values())

    # Async positive self-test genuinely awaits all async boundaries.
    async_counts = await ReplayIsolationGuard.run_positive_self_test_async()
    assert async_counts == {kind: 1 for kind in EXTERNAL_BOUNDARY_KINDS}

    # Verify all secondary SystemToolkitInstaller & SystemServerRemover live methods are also guarded.
    lifecycle_mod: Any = importlib.import_module("stackhand.handles.lifecycle")
    installer_cls: Any = lifecycle_mod.SystemToolkitInstaller
    remover_cls: Any = lifecycle_mod.SystemServerRemover

    async with ReplayIsolationGuard() as guard:
        for method in (
            installer_cls.reconcile_install,
            installer_cls.compensate_install,
            installer_cls.compensate,
            remover_cls.remove,
        ):
            with pytest.raises(ExternalBoundaryViolationError) as exc_info:
                await method(None)
            assert exc_info.value.boundary == "toolkit_installer"
        rep = guard.build_report()

    assert rep.isolated is False
    assert rep.boundary_counts["toolkit_installer"].call_count == 4
    assert rep.boundary_counts["toolkit_installer"].await_count == 4


async def test_o04_t08_httpx_mock_catches_caught_read_timeout(httpx_mock: HTTPXMock) -> None:
    # 04b: Even if a client catches httpx.ReadTimeout, httpx_mock records the attempted request!
    httpx_mock.add_exception(httpx.ReadTimeout("simulated timeout"))

    caught = False
    async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport()) as client:
        try:
            await client.post("http://127.0.0.1:11434/api/chat", json={"model": "qwen38-27b"})
        except httpx.ReadTimeout:
            caught = True

    assert caught is True
    assert len(httpx_mock.get_requests()) == 1

    with ReplayIsolationGuard() as guard:
        iso_rep = guard.build_report(httpx_mock=httpx_mock)
    assert iso_rep.isolated is False
    assert iso_rep.httpx_requests_count == 1
    assert "httpx_requests:count=1" in iso_rep.violations


def test_o04_t08_pytest_socket_blocks_inet_and_dns_while_asyncio_replay_runs(
    tmp_path: Path,
) -> None:
    bundle_dir = tmp_path / "socket_blocked_bundle"
    written = _write_valid_bundle(bundle_dir)

    # 04c: allow_unix_socket=True permits asyncio's POSIX self-pipe while blocking all AF_INET/DNS!
    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        with pytest.raises(pytest_socket.SocketBlockedError):
            socket.socket(socket.AF_INET, socket.SOCK_STREAM)

        with pytest.raises(pytest_socket.SocketBlockedError):
            socket.getaddrinfo("example.com", 443)

        async def _offline_replay_check() -> bool:
            await asyncio.sleep(0)
            ver = load_and_verify_replay_bundle(
                bundle_dir,
                target_trace_id=TRACE_2,
                expected_inventory_sha256=written.inventory_sha256,
            )
            return ver.full_replay_verified

        assert asyncio.run(_offline_replay_check()) is True
    finally:
        pytest_socket.enable_socket()


def test_o04_t08_rejects_client_export_ssh_secrets_and_redacts_private_canary(
    tmp_path: Path,
) -> None:
    # 1. Client manifest export forbidden (leaves zero files written!).
    client_manifest_payloads = _make_valid_bundle_payloads()
    client_manifest_payloads["manifest"]["env"] = "client"
    client_dir = tmp_path / "client_forbidden"
    with pytest.raises(ClientBundleExportForbiddenError):
        write_strict_replay_bundle(client_dir, **client_manifest_payloads)
    assert not client_dir.exists()

    # 2. Client event inside eval manifest forbidden.
    client_ev_payloads = _make_valid_bundle_payloads()
    client_ev_payloads["events"][0]["env"] = "client"
    with pytest.raises(ClientBundleExportForbiddenError):
        write_strict_replay_bundle(tmp_path / "client_event_forbidden", **client_ev_payloads)

    # 3. SSH private key PEM marker & secret field key rejected BEFORE writing!
    pem_payloads = _make_valid_bundle_payloads()
    pem_payloads["state_snapshots"][0]["leaked_note"] = (
        "-----BEGIN OPENSSH PRIVATE KEY-----\nSECRET_KEY_MATERIAL\n-----END OPENSSH PRIVATE KEY-----"
    )
    pem_dir = tmp_path / "pem_forbidden"
    with pytest.raises(BundleSecretLeakError):
        write_strict_replay_bundle(pem_dir, **pem_payloads)
    assert not pem_dir.exists()

    key_name_payloads = _make_valid_bundle_payloads()
    key_name_payloads["receipts"] = [{"conn_ssh_key": "not-even-pem"}]
    with pytest.raises(BundleSecretLeakError):
        write_strict_replay_bundle(tmp_path / "keyname_forbidden", **key_name_payloads)

    # 4. Loading a tampered bundle on disk containing env='client' or PEM is rejected (inspect_only=False).
    tampered_dir = tmp_path / "tampered_client_on_disk"
    _write_valid_bundle(tampered_dir)
    man = json.loads((tampered_dir / "manifest.json").read_text(encoding="utf-8"))
    man["env"] = "client"
    (tampered_dir / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
    _recompute_local_inventory(tampered_dir)
    res_client_disk = load_and_verify_replay_bundle(tampered_dir, target_trace_id=TRACE_2)
    assert res_client_disk.ok is False
    assert res_client_disk.inspect_only is False
    assert "client_env_forbidden" in res_client_disk.error_codes

    # 5. Private user message canary NEVER leaks into ReplayComparisonReport!
    canary = "PRIVATE_USER_CHAT_CANARY_987654321"
    expected = _make_sample_expected_steps()
    observed = _to_observed_steps(expected)
    observed[2] = ObservedReplayStep(
        **{
            **observed[2].__dict__,
            "final_reply": f"User asked about {canary} on server 10.20.30.40",
        }
    )
    report = compare_replay_execution(
        trace_id=TRACE_2,
        expected_steps=expected,
        observed_steps=observed,
        forbidden_canaries=(canary,),
    )
    assert report.replay_matched is False
    assert report.first_divergence_kind == "final_reply"
    rendered_json = json.dumps(report.to_safe_dict(), ensure_ascii=False)
    assert canary not in rendered_json
    assert "10.20.30.40" not in rendered_json
    assert isinstance(report.actual_ref, str) and report.actual_ref.startswith("sha256:")


def test_o04_auth_scheme_detector_allows_prose_in_thinking_and_rejects_real_secrets(
    tmp_path: Path,
) -> None:
    """O-Hotfix-1: natural-language prose in payload.thinking passes strict v2 bundle export/verify; real auth secrets fail."""
    prose_samples = (
        "Let me start with the basic checks that can be done in parallel.",
        "Collect basic metrics, basic info, basic authentication, basic system, and basic inspection.",
        "Check basic Healthcheck, bearer token, bearer scheme, and bearer Token handling.",
        "First gather basic metrics. Then verify basic authentication. Never log a bearer token.",
    )
    prose_payloads = _make_valid_bundle_payloads()
    prose_payloads["events"][3]["payload"]["thinking"] = "\n".join(prose_samples)
    prose_dir = tmp_path / "prose_thinking_ok"
    written = write_strict_replay_bundle(prose_dir, **prose_payloads)
    anchor = BundleRegistryAnchor().with_anchor(TRACE_2, written.inventory_sha256)

    verified = load_and_verify_replay_bundle(
        prose_dir,
        target_trace_id=TRACE_2,
        registry_anchor=anchor,
        runtime_manifest=prose_payloads["manifest"],
    )
    assert verified.ok is True
    assert verified.full_replay_verified is True
    assert verified.bundle is not None
    ev_thinking = next(e for e in verified.bundle.target_events if e["event_id"] == "ev-004")
    assert "basic checks" in ev_thinking["payload"]["thinking"]

    # Every real HTTP Authorization / Bearer / Basic credential is rejected BEFORE writing AND on tampered load.
    real_secrets = (
        "Bearer SECRET_CANARY_123",
        "Bearer eyJhbGciOiJIUzI1NiJ9.abc",
        "Bearer sk-abc123",
        "Bearer abcdef123",
        "Bearer my_token",
        "Bearer aBcDeFg",
        "Basic dXNlcjpwYXNz",
        "Basic YWRtaW46cGFzcw==",
        "Basic SECRET_CANARY",
        "Authorization: Basic secret123",
        "Authorization: Bearer lowercaseword",
    )
    for idx, secret_text in enumerate(real_secrets):
        bad_payloads = _make_valid_bundle_payloads()
        bad_payloads["events"][3]["payload"]["thinking"] = (
            f"Let me start with the basic checks: {secret_text}"
        )
        bad_dir = tmp_path / f"real_secret_rejected_{idx}"
        with pytest.raises(BundleSecretLeakError):
            write_strict_replay_bundle(bad_dir, **bad_payloads)
        assert not bad_dir.exists()

    # Tampered on-disk events.json injecting a real secret is also rejected on load.
    tampered_secret_dir = tmp_path / "tampered_secret_on_disk"
    _write_valid_bundle(tampered_secret_dir)
    events_on_disk = json.loads((tampered_secret_dir / "events.json").read_text(encoding="utf-8"))
    events_on_disk[3]["payload"]["thinking"] = "leaked Basic dXNlcjpwYXNz"
    (tampered_secret_dir / "events.json").write_text(json.dumps(events_on_disk), encoding="utf-8")
    _recompute_local_inventory(tampered_secret_dir)
    res_secret_disk = load_and_verify_replay_bundle(tampered_secret_dir, target_trace_id=TRACE_2)
    assert res_secret_disk.ok is False
    assert res_secret_disk.inspect_only is False
    assert "secret_material_detected" in res_secret_disk.error_codes


def test_o04_t08_strict_sequence_clock_and_id_queue_exhaustion() -> None:
    t1 = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)
    t2 = datetime(2026, 1, 1, 0, 5, 0, tzinfo=UTC)
    t3 = datetime(2026, 1, 1, 0, 10, 0, tzinfo=UTC)
    t4 = datetime(2026, 1, 1, 0, 15, 0, tzinfo=UTC)

    # 04a: Direct Mock(side_effect=...) 5th call gives StopIteration.
    raw_mock_clock = Mock(side_effect=[t1, t2, t3, t4])
    assert [raw_mock_clock() for _ in range(4)] == [t1, t2, t3, t4]
    with pytest.raises(StopIteration):
        raw_mock_clock()

    # StrictSequenceClock returns exact deterministic timestamps, then raises ReplayClockExhaustedError
    # chained from StopIteration (safe inside async def coroutines without PEP 479 RuntimeError!).
    clock = StrictSequenceClock([t1, t2, t3, t4])
    assert clock.remaining == 4
    assert clock() == t1
    assert clock.now() == t2
    with pytest.raises(ReplayQueueUnconsumedError):
        clock.assert_complete()
    assert clock() == t3
    assert clock() == t4
    assert clock.is_exhausted is True
    clock.assert_complete()

    with pytest.raises(ReplayClockExhaustedError) as clock_exc:
        clock()
    assert isinstance(clock_exc.value.__cause__, StopIteration)

    # StrictSequenceClock.from_clocks_payload reads scenario_ticks directly.
    clock_from_bundle = StrictSequenceClock.from_clocks_payload(_make_valid_bundle_payloads()["clocks"])
    assert clock_from_bundle() == t1
    assert clock_from_bundle() == t2
    with pytest.raises(ReplayClockExhaustedError):
        clock_from_bundle()

    # 04.2: StrictReplayIdQueue checks purpose BEFORE advancing cursor and raises on exhaustion!
    id_queue = StrictReplayIdQueue(["wait-001", "wait-002"], purpose="wait_id")
    with pytest.raises(ReplayIdPurposeMismatchError):
        id_queue("run_id")
    # Purpose mismatch did NOT consume the first entry!
    assert id_queue.consumed_count == 0
    assert id_queue.remaining == 2
    assert id_queue("wait_id") == "wait-001"
    with pytest.raises(ReplayQueueUnconsumedError):
        id_queue.assert_complete()
    assert id_queue.next_id("wait_id") == "wait-002"
    id_queue.assert_complete()
    with pytest.raises(ReplayIdQueueExhaustedError):
        id_queue("wait_id")


# ===========================================================================
# 4. Client Import Firewall
# ===========================================================================


def test_client_import_firewall_replay_bundle_zero_restricted_modules() -> None:
    """Clean subprocess importing observability + replay_bundle loads ZERO restricted modules."""
    code = (
        "import sys\n"
        "import stackhand.observability\n"
        "import stackhand.observability.replay_bundle\n"
        "forbidden = (\n"
        "    'openinference',\n"
        "    'phoenix',\n"
        "    'opentelemetry',\n"
        "    'markdown_it',\n"
        "    'stackhand.app',\n"
        "    'stackhand.eval',\n"
        ")\n"
        "leaked = [\n"
        "    m for m in sys.modules\n"
        "    if any(m == pref or m.startswith(pref + '.') for pref in forbidden)\n"
        "]\n"
        "assert not leaked, f'Client import firewall breached: {leaked}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"

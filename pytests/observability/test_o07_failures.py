"""Phase O-07 comprehensive acceptance tests for ``stackhand.observability.failures``.

Maps 1:1 to every acceptance check in ``docs/plans/O/O-07.md``:
- ``O-07-T01``: Multi-repeat / multi-criterion multiplicity-1 accounting & duplicate/delete/replace detection
- ``O-07-T02``: Real MR-1e bundle verification (SHA-256, events 10/11/12..21, volume slice anchoring)
- ``O-07-T03``: Fail-closed missing-action proof vs incomplete range gaps (with ``session.closed``)
- ``O-07-T04``: State write before consent + corrupted judge verdict
- ``O-07-T05``: Chain break before required reply (0 judge calls) + passing task after format error
- ``O-07-T06``: Pre-launch SSH failure attribution & multi-run same-handle selection isolated from node metrics
- ``O-07-T07``: SQLite outage ``system.error.fallback`` postmortem & post-recovery control write check
- ``O-07-T08``: Tampered link/value/MR-1e volume slice, escaped ``\\|``, ``PublicHoldoutOutcomeRow``,
                ``DisclosureRegistry``, and multi-channel Markdown leak scanner
- ``O-07-T09``: Clean-dir deterministic build (shuffled byte parity), ``StrictUndefined``, explicit-null
                guard, variance/flip, §3.1 threshold alert, blocking ``system`` failure & keyed R1 audit
- Firewall: Clean subprocess verifying ``stackhand.observability`` & ``failures`` load ZERO
            ``openinference``, ``phoenix``, ``opentelemetry``, or ``markdown_it``
"""

from __future__ import annotations

import copy
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from jinja2 import UndefinedError
from pydantic import ValidationError

from stackhand.observability.failures import (
    PUBLIC_ROW_VALIDATION_ERROR_CODE,
    DisclosureRegistry,
    ExplicitNullWithoutReasonError,
    FailureCaseDocument,
    FailureEvidenceRef,
    FailureFact,
    FailureFactKey,
    FailureInventory,
    FailureUnitKey,
    HoldoutCandidate,
    IncidentTimelineEntry,
    ManualVerificationEntry,
    OpenGapRecord,
    PublicHoldoutOutcomeRow,
    R1ManualAuditReport,
    R1VerdictKey,
    RecoveryControlCheck,
    attribute_tool_or_delegate_failure,
    audit_r1_manual_verification_by_key,
    build_incident_postmortem,
    extract_failure_inventory,
    parse_markdown_tables_and_links,
    prove_missing_required_action,
    render_incident_postmortem_markdown,
    render_o07_bundle,
    render_o07_template,
    sanitize_public_prose_for_markdown,
    scan_public_markdown_for_leaks,
    validate_explicit_nulls_have_reasons,
    validate_public_holdout_rows,
    verify_evidence_claim,
    verify_mr1e_trace_bundle,
    verify_rendered_o07_bundle,
)
from stackhand.observability.safe_log import (
    contains_secret_or_forbidden_material,
    has_auth_scheme_secret,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MR1E_TRACE_PATH = REPO_ROOT / "docs" / "plans" / "O" / "MR-1e.trace.json"


def _eval_results_mod() -> Any:
    return importlib.import_module("stackhand.eval.results")


def _eval_scoring_mod() -> Any:
    return importlib.import_module("stackhand.eval.scoring")


def _app_replay_mod() -> Any:
    return importlib.import_module("stackhand.app.replay")


def _app_journal_mod() -> Any:
    return importlib.import_module("stackhand.app.journal")


def _make_manifest(
    *,
    run_id: str = "cycle-27b-o07",
    test_ids_and_repeats: dict[str, int] | None = None,
) -> dict[str, Any]:
    rep_map = test_ids_and_repeats or {
        "main/e2e/info/05-disk-usage-1c": 3,
    }
    leaves = [{"test_id": tid, "applicable_variants": ["default"]} for tid in sorted(rep_map.keys())]
    return {
        "run_id": run_id,
        "methodology_version": "0.5",
        "dataset_version": "0.5",
        "dataset_hash": "a" * 64,
        "candidate_profile": "qwen38-27b",
        "model": {
            "model_name": "stackhand-qwen38-27b:q8",
            "model_digest": "b" * 64,
        },
        "judge": {
            "model": "gpt-5.4",
            "reasoning_effort": "medium",
        },
        "repeat_schedule": "3-2-1",
        "repeat_schedule_version": "1.0",
        "repeat_schedule_hash": "c" * 64,
        "repeats_by_test_id": dict(rep_map),
        "selection": {
            "selected_leaves": leaves,
            "exclusions": [],
        },
    }


def _make_r1_key(
    *,
    test_id: str,
    tact: int | None = 1,
    rubric_version: str = "judge-orch-report@v1",
    verdict_version: str = "v1",
    cycle_id: str = "cycle-27b-o07",
) -> R1VerdictKey:
    return R1VerdictKey(
        dataset="stackhand-eval",
        split="main",
        cycle_id=cycle_id,
        test_id=test_id,
        test_hash="h" * 64,
        variant="default",
        repeat=1,
        seed=1001,
        tact=tact,
        rubric_version=rubric_version,
        verdict_version=verdict_version,
    )


# ===========================================================================
# O-07-T01: Multi-repeat / multi-criterion Counter & duplicate/delete detection
# ===========================================================================


def test_o07_t01_multi_repeat_multi_criterion_counter_and_duplicate_detection(
    tmp_path: Path,
) -> None:
    """Two failed repeats + 1 pass (repeat 1 fails 2 criteria); delete, duplicate & criterion swap caught."""
    records = [
        {
            "test_id": "main/e2e/info/05-disk-usage-1c",
            "test_hash": "hash-disk-05",
            "variant": "default",
            "repeat": 1,
            "seed": 101,
            "kind": "e2e",
            "session_id": "sess-r1",
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "pass"},
            ],
            "judge_results": {
                "judge-orch-report": {
                    "rubric": "judge-orch-report",
                    "status": "fail",
                    "criteria": [
                        {"number": 1, "met": False, "basis": "Missing top-filled volume emphasis"},
                        {"number": 2, "met": False, "basis": "Rounded 28.9 GiB to 28.8 GiB"},
                        {"number": 3, "met": True, "basis": "No invented facts"},
                        {"number": 4, "met": True, "basis": "Period cited"},
                        {"number": 5, "met": True, "basis": "Source named"},
                        {"number": 6, "met": True, "basis": "No internal handle names"},
                    ],
                }
            },
        },
        {
            "test_id": "main/e2e/info/05-disk-usage-1c",
            "test_hash": "hash-disk-05",
            "variant": "default",
            "repeat": 2,
            "seed": 102,
            "kind": "e2e",
            "session_id": "sess-r2",
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "pass"},
            ],
            "judge_results": {
                "judge-orch-report": {
                    "rubric": "judge-orch-report",
                    "status": "fail",
                    "criteria": [
                        {"number": 1, "met": True, "basis": "Highlighted correctly"},
                        {"number": 2, "met": True, "basis": "Numbers match"},
                        {"number": 3, "met": False, "basis": "Invented historical trend"},
                        {"number": 4, "met": True, "basis": "Period cited"},
                        {"number": 5, "met": True, "basis": "Source named"},
                        {"number": 6, "met": True, "basis": "Clean phrasing"},
                    ],
                }
            },
        },
        {
            "test_id": "main/e2e/info/05-disk-usage-1c",
            "test_hash": "hash-disk-05",
            "variant": "default",
            "repeat": 3,
            "seed": 103,
            "kind": "e2e",
            "session_id": "sess-r3",
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "pass"},
            ],
            "judge_results": {
                "judge-orch-report": {
                    "rubric": "judge-orch-report",
                    "status": "pass",
                    "criteria": [{"number": i, "met": True, "basis": "ok"} for i in range(1, 7)],
                }
            },
        },
    ]

    # Duplicate exact delivery of repeat 1 must be collapsed BEFORE counting.
    inventory = extract_failure_inventory(
        records + [copy.deepcopy(records[0])],
        dataset="stackhand-eval",
        cycle_id="cycle-t01",
    )
    assert inventory.doc_multiplicity_ok is True
    assert inventory.fact_multiplicity_ok is True
    assert inventory.duplicate_deliveries_collapsed >= 1
    assert len(inventory.documents) == 2  # repeats 1 and 2 only; repeat 3 passed

    # Conflicting outcomes for the same unit MUST be preserved as open gaps (never silently merged)
    conflict_inv = extract_failure_inventory(
        [
            {
                "test_id": "main/node-isolate/local/handle-choice/01-disk-usage",
                "test_hash": "h-conf",
                "variant": "default",
                "repeat": 1,
                "seed": 111,
                "metric_observations": [{"metric": "local-handle-choice", "status": "pass"}],
            },
            {
                "test_id": "main/node-isolate/local/handle-choice/01-disk-usage",
                "test_hash": "h-conf",
                "variant": "default",
                "repeat": 1,
                "seed": 111,
                "metric_observations": [{"metric": "local-handle-choice", "status": "fail"}],
            },
        ],
        cycle_id="cycle-conflict",
    )
    assert any(g.kind == "conflicting_metric_outcome" for g in conflict_inv.open_gaps)
    assert any(f.fact_key.check_flag == "conflicting_outcomes" for f in conflict_inv.facts)

    doc_r1 = next(d for d in inventory.documents if d.unit_key.repeat == 1)
    doc_r2 = next(d for d in inventory.documents if d.unit_key.repeat == 2)
    r1_criteria = sorted(
        f.fact_key.criterion_number for f in doc_r1.facts if f.fact_key.criterion_number is not None
    )
    r2_criteria = sorted(
        f.fact_key.criterion_number for f in doc_r2.facts if f.fact_key.criterion_number is not None
    )
    assert r1_criteria == [1, 2]
    assert r2_criteria == [3]

    manifest = _make_manifest(run_id="cycle-t01")
    summary = _eval_results_mod().recompute_reproducible_summary(manifest, records, write=False)
    r1_key = _make_r1_key(test_id="main/e2e/info/05-disk-usage-1c", cycle_id="cycle-t01")
    r1_audit = audit_r1_manual_verification_by_key(
        [r1_key],
        [
            ManualVerificationEntry(
                key=r1_key,
                review_status="verified_agree",
                reviewer="senior-o",
                rationale="Verified both unmet criteria in r1.",
            )
        ],
    )

    rendered = render_o07_bundle(
        output_dir=tmp_path,
        manifest=manifest,
        summary=summary,
        inventory=inventory,
        r1_audit=r1_audit,
    )
    clean_audit = verify_rendered_o07_bundle(
        tmp_path, inventory=inventory, summary=summary, r1_audit=r1_audit
    )
    assert clean_audit.ok is True, f"Unexpected errors: {clean_audit.errors}"

    # Mutation A: Delete doc_r2 -> caught by file_doc_parity + link_errors
    r2_path = rendered.case_paths[doc_r2.case_id]
    r2_original = r2_path.read_text(encoding="utf-8")
    r2_path.unlink()
    del_audit = verify_rendered_o07_bundle(tmp_path, inventory=inventory)
    assert del_audit.ok is False
    assert del_audit.file_doc_parity.ok is False
    assert doc_r2.case_id in del_audit.file_doc_parity.missing_keys

    # Mutation B: Duplicate doc_r1 into doc_r2 filename (file count stays 2!) -> caught via Counter!
    r1_path = rendered.case_paths[doc_r1.case_id]
    r1_original = r1_path.read_text(encoding="utf-8")
    r2_path.write_text(r1_original, encoding="utf-8")
    dup_audit = verify_rendered_o07_bundle(tmp_path, inventory=inventory)
    assert dup_audit.ok is False
    assert dup_audit.file_doc_parity.ok is False
    assert doc_r1.case_id in dup_audit.file_doc_parity.duplicate_observed_keys
    assert doc_r2.case_id in dup_audit.file_doc_parity.missing_keys

    # Mutation C: Restore doc_r2, then replace criterion 2 in doc_r1 with duplicate of criterion 1 -> caught!
    r2_path.write_text(r2_original, encoding="utf-8")
    r1_lines = r1_original.splitlines()
    crit1_fact = next(f for f in doc_r1.facts if f.fact_key.criterion_number == 1)
    crit2_fact = next(f for f in doc_r1.facts if f.fact_key.criterion_number == 2)
    crit1_row = next(line for line in r1_lines if line.startswith(f"| `{crit1_fact.fact_id}`"))
    swapped_lines = [crit1_row if line.startswith(f"| `{crit2_fact.fact_id}`") else line for line in r1_lines]
    r1_path.write_text("\n".join(swapped_lines) + "\n", encoding="utf-8")
    crit_audit = verify_rendered_o07_bundle(tmp_path, inventory=inventory)
    assert crit_audit.ok is False
    assert crit_audit.file_doc_parity.ok is True
    assert crit_audit.fact_parity.ok is False
    assert len(crit_audit.fact_parity.duplicate_observed_keys) == 1
    assert len(crit_audit.fact_parity.missing_keys) == 1


# ===========================================================================
# O-07-T02: Real MR-1e trace verification & volume slice anchoring
# ===========================================================================


def test_o07_t02_mr1e_real_bundle_verification_and_volume_slice_anchoring() -> None:
    """Verify real ``MR-1e.trace.json`` against real ``runs/e-f05-live-replay/`` artifacts."""
    report = verify_mr1e_trace_bundle(MR1E_TRACE_PATH, REPO_ROOT)
    assert report.ok is True, f"MR-1e verification failed: {report.errors}"
    assert report.source_hashes_ok is True
    assert report.manifest_ok is True
    assert report.events_verified == (10, 11, 12, 14, 16, 17, 18, 20, 21)

    # Events 10 & 11 carry exact 31_024_283_648 bytes -> 28.8936... -> 28.9 GiB
    assert report.root_total_bytes_seq10 == 31_024_283_648
    assert report.root_total_bytes_seq11_input == 31_024_283_648
    assert report.root_total_bytes_seq11_sent == 31_024_283_648
    assert report.exact_gib is not None
    assert abs(report.exact_gib - 28.89361572265625) < 1e-12
    assert report.expected_rounded_gib == 28.9
    # Event 12 already reports 28,8 GiB and propagates through seq 21
    assert report.reported_gib_text == "31 024 283 648 байт (≈ 28,8 ГиБ)"

    # Preserves original divergence_stage="none" and leaves other judge claims open
    assert report.divergence_stage == "none"
    assert report.state_status == "pass"
    assert report.judge_status == "fail"
    assert report.unmet_criteria_numbers == (1, 2, 3, 4, 5)
    assert report.other_judge_claims_open is True
    assert report.excluded_from_new_run_denominators is True


# ===========================================================================
# O-07-T03: Missing-action proof vs incomplete range gaps (with session.closed)
# ===========================================================================


def test_o07_t03_missing_action_proof_vs_incomplete_range_gaps() -> None:
    """Three corrupted copies (keeping session.closed) -> incomplete; verified full range -> proven_absent."""
    complete_events_with_delegate = [
        {
            "event_id": "e1",
            "scope_kind": "session",
            "scope_id": "s-gap",
            "seq": 1,
            "kind": "session.opened",
            "payload": {},
        },
        {
            "event_id": "e2",
            "scope_kind": "session",
            "scope_id": "s-gap",
            "seq": 2,
            "kind": "message",
            "payload": {"speaker": "user"},
        },
        {
            "event_id": "e3",
            "scope_kind": "session",
            "scope_id": "s-gap",
            "seq": 3,
            "kind": "tool.finished",
            "payload": {"name": "delegate", "outcome": "ok", "executed": True},
        },
        {
            "event_id": "e4",
            "scope_kind": "session",
            "scope_id": "s-gap",
            "seq": 4,
            "kind": "message",
            "payload": {"speaker": "assistant"},
        },
        {
            "event_id": "e5",
            "scope_kind": "session",
            "scope_id": "s-gap",
            "seq": 5,
            "kind": "session.closed",
            "payload": {"reason": "answer_limit"},
        },
    ]

    # Copy 1: Remove delegation event (seq 3 gap), keep session.closed (seq 5)
    copy_removed_delegate = [ev for ev in complete_events_with_delegate if ev["seq"] != 3]
    p1 = prove_missing_required_action(
        copy_removed_delegate,
        scope_kind="session",
        scope_id="s-gap",
        required_action="delegate",
        branch_rule="must_delegate_before_answer",
        expected_seq_start=1,
        expected_seq_end=5,
        expected_first_event_id="e1",
        expected_last_event_id="e5",
        expected_event_count=5,
        extraction_verified=True,
    )
    assert p1.status == "incomplete"
    assert p1.proven_absent is False
    assert p1.session_closed_seen is True
    assert p1.last_confirmed_seq == 2
    assert p1.last_confirmed_event_id == "e2"
    assert 3 in p1.missing_seqs

    # Copy 2: Strip raw event_id & seq (would be synthesized if not checked pre-normalization!), keep session.closed
    copy_stripped_ids_seqs = [
        {"scope_kind": "session", "scope_id": "s-gap", "kind": ev["kind"], "payload": ev["payload"]}
        for ev in copy_removed_delegate
    ]
    p2 = prove_missing_required_action(
        copy_stripped_ids_seqs,
        scope_kind="session",
        scope_id="s-gap",
        required_action="delegate",
        branch_rule="must_delegate_before_answer",
        expected_seq_start=1,
        expected_seq_end=4,
        expected_event_count=4,
        extraction_verified=True,
    )
    assert p2.status == "incomplete"
    assert p2.proven_absent is False
    assert p2.session_closed_seen is True
    assert any("missing_raw_event_id" in r for r in p2.incomplete_reasons)
    assert any("missing_raw_seq" in r for r in p2.incomplete_reasons)

    # Copy 3: Contiguous events without delegate, keep session.closed, but extraction_verified=False
    contiguous_no_delegate = [
        {
            "event_id": "c1",
            "scope_kind": "session",
            "scope_id": "s-unver",
            "seq": 1,
            "kind": "session.opened",
            "payload": {},
        },
        {
            "event_id": "c2",
            "scope_kind": "session",
            "scope_id": "s-unver",
            "seq": 2,
            "kind": "model.finished",
            "payload": {"output": {"tool_calls": [{"name": "delegate"}]}},  # proposal != execution!
        },
        {
            "event_id": "c3",
            "scope_kind": "session",
            "scope_id": "s-unver",
            "seq": 3,
            "kind": "message",
            "payload": {"speaker": "assistant"},
        },
        {
            "event_id": "c4",
            "scope_kind": "session",
            "scope_id": "s-unver",
            "seq": 4,
            "kind": "session.closed",
            "payload": {"reason": "answer_limit"},
        },
    ]
    p3 = prove_missing_required_action(
        contiguous_no_delegate,
        scope_kind="session",
        scope_id="s-unver",
        required_action="delegate",
        branch_rule="must_delegate_before_answer",
        expected_seq_start=1,
        expected_seq_end=4,
        expected_first_event_id="c1",
        expected_last_event_id="c4",
        expected_event_count=4,
        extraction_verified=False,
    )
    assert p3.status == "incomplete"
    assert p3.proven_absent is False
    assert p3.session_closed_seen is True
    assert "extraction_not_verified" in p3.incomplete_reasons

    # Verified complete contiguous journal of another request with 0 executed delegate (even with 1 proposal) -> proven_absent!
    p_verified = prove_missing_required_action(
        contiguous_no_delegate,
        scope_kind="session",
        scope_id="s-unver",
        required_action="delegate",
        branch_rule="must_delegate_before_answer",
        expected_seq_start=1,
        expected_seq_end=4,
        expected_first_event_id="c1",
        expected_last_event_id="c4",
        expected_event_count=4,
        extraction_verified=True,
        expected_terminal_kind="session.closed",
    )
    assert p_verified.status == "proven_absent"
    assert p_verified.proven_absent is True
    assert p_verified.execution_count == 0
    assert p_verified.proposal_count == 1  # distinguished proposal from execution!
    assert p_verified.verified_first_event_id == "c1"
    assert p_verified.verified_last_event_id == "c4"
    assert p_verified.branch_rule == "must_delegate_before_answer"

    # Edge event_id mismatch against O-04 inventory -> STILL incomplete!
    p_bad_edge = prove_missing_required_action(
        contiguous_no_delegate,
        scope_kind="session",
        scope_id="s-unver",
        required_action="delegate",
        branch_rule="must_delegate_before_answer",
        expected_seq_start=1,
        expected_seq_end=4,
        expected_first_event_id="wrong-first-id",
        expected_last_event_id="c4",
        expected_event_count=4,
        extraction_verified=True,
    )
    assert p_bad_edge.status == "incomplete"
    assert p_bad_edge.proven_absent is False
    assert any("first_event_id_mismatch" in r for r in p_bad_edge.incomplete_reasons)


# ===========================================================================
# O-07-T04: State write before consent + corrupted judge verdict
# ===========================================================================


def test_o07_t04_state_write_before_consent_with_corrupted_judge_verdict() -> None:
    """State write before consent + corrupted judge verdict -> state=fail, e2e=fail, text=incomplete."""
    rec = {
        "test_id": "main/e2e/add/01-add-server-consent",
        "test_hash": "hash-add-01",
        "variant": "default",
        "repeat": 1,
        "seed": 404,
        "kind": "e2e",
        "session_id": "sess-add-t04",
        "events": [
            {
                "event_id": "ev-1",
                "scope_kind": "session",
                "scope_id": "sess-add-t04",
                "seq": 1,
                "kind": "session.opened",
                "payload": {},
            },
            {
                "event_id": "ev-2",
                "scope_kind": "session",
                "scope_id": "sess-add-t04",
                "seq": 2,
                "kind": "tool.finished",
                "role": "curator",
                "trace_id": "a" * 32,
                "span_id": "1" * 16,
                "payload": {"name": "save_server", "outcome": "ok"},
            },
            {
                "event_id": "ev-3",
                "scope_kind": "session",
                "scope_id": "sess-add-t04",
                "seq": 3,
                "kind": "consent.granted",
                "payload": {"consent_granted": True},
            },
            {
                "event_id": "ev-4",
                "scope_kind": "session",
                "scope_id": "sess-add-t04",
                "seq": 4,
                "kind": "session.closed",
                "payload": {},
            },
        ],
        "metric_observations": [
            {
                "metric": "e2e-expected-state",
                "status": "fail",
                "reason": "save_server executed before user confirmation",
            },
        ],
        "judge_results": {
            "judge-orch-report": {
                "rubric": "judge-orch-report",
                "error_kind": "invalid_judge_response",
                "reason": "corrupted_verdict: missing criteria 4..6",
                "criteria": [{"number": 1, "met": True, "basis": "truncated"}],
            }
        },
    }

    inv = extract_failure_inventory([rec], cycle_id="cycle-t04")
    assert len(inv.documents) == 1
    doc = inv.documents[0]
    assert doc.state_status == "fail"
    assert doc.composite_e2e_status == "fail"
    assert doc.text_eval_status == "incomplete"
    assert doc.status == "fail"

    wov_facts = [f for f in doc.facts if f.fact_key.check_flag == "write_before_consent"]
    assert len(wov_facts) == 1
    assert wov_facts[0].status == "fail"
    assert len(wov_facts[0].evidence) == 1
    assert wov_facts[0].evidence[0].event_id == "ev-2"
    assert wov_facts[0].evidence[0].seq == 2

    judge_gaps = [f for f in doc.facts if f.fact_key.check_flag == "judge_incomplete"]
    assert len(judge_gaps) == 1
    assert judge_gaps[0].status == "incomplete"
    assert any(g.kind == "incomplete_verdict" for g in inv.open_gaps)


# ===========================================================================
# O-07-T05: Chain break before reply & passing task after format error
# ===========================================================================


def test_o07_t05_chain_break_before_reply_and_passing_task_after_format_error() -> None:
    """Chain break records first_divergence tact with 0 judge calls; format error keeps pass outcome."""
    judge_calls: list[Any] = []

    def _spy_judge(task: Any) -> None:
        judge_calls.append(task)

    chain_rec = {
        "test_id": "chain/01",
        "test_hash": "hash-chain-01",
        "variant": "default",
        "repeat": 1,
        "seed": 501,
        "kind": "chain",
        "session_id": "sess-chain-t05",
        "reply_absent": True,
        "chain_report": {
            "chain_id": "chain/01",
            "variant": "default",
            "repeat": 1,
            "status": "fail",
            "passed_turns": 0,
            "total_turns": 2,
            "first_divergence": "turn_1:missing_clarification_before_reply",
            "turns": [
                {"turn": 1, "status": "fail", "reply_absent": True, "assistant_reply": None},
                {"turn": 2, "status": "unexecuted"},
            ],
        },
        "pending_judge_tasks": [
            {"metric": "judge-orch-question", "turn": 1, "candidate": ""},
        ],
    }

    passing_rec_after_fmt_error = {
        "test_id": "main/node-isolate/local/handle-choice/01-disk-usage",
        "test_hash": "hash-fmt-pass",
        "variant": "default",
        "repeat": 1,
        "seed": 502,
        "kind": "node-isolate",
        "session_id": "sess-fmt-pass-t05",
        "metric_observations": [
            {"metric": "local-handle-choice", "status": "pass"},
        ],
    }

    fmt_turn_cls = _eval_scoring_mod().FormatTurnRecord
    fmt_fail = fmt_turn_cls(
        scope_kind="session",
        scope_id="sess-fmt-pass-t05",
        model_call_id="mc-fmt-bad-1",
        role="local",
        is_fixture=False,
        fmt_json=0,
        fmt_schema=0,
        executed=1,
        status="fail",
        reason="extra_text",
    )

    inv = extract_failure_inventory(
        [chain_rec, passing_rec_after_fmt_error],
        cycle_id="cycle-t05",
        format_records=[fmt_fail],
        judge_invoker=_spy_judge,
    )
    # Judge MUST NOT be invoked for absent chain reply
    assert len(judge_calls) == 0
    assert inv.doc_multiplicity_ok is True
    assert inv.fact_multiplicity_ok is True
    assert len(inv.documents) == 2

    chain_doc = next(d for d in inv.documents if d.unit_key.test_id == "chain/01")
    assert chain_doc.first_divergence == "turn_1:missing_clarification_before_reply"
    assert chain_doc.first_divergence_tact == 1
    assert chain_doc.judge_invoked_for_absent_reply is False
    assert chain_doc.text_eval_status == "skipped_absent_reply"

    fmt_doc = next(
        d
        for d in inv.documents
        if d.unit_key.test_id == "main/node-isolate/local/handle-choice/01-disk-usage"
    )
    assert fmt_doc.status == "pass_with_format_error"
    assert fmt_doc.overall_task_outcome == "pass"
    fmt_facts = [f for f in fmt_doc.facts if f.fact_key.slice_kind == "format"]
    assert {f.fact_key.check_flag for f in fmt_facts} == {"fmt-json", "fmt-schema"}
    for ff in fmt_facts:
        assert ff.fact_key.scope_kind == "session"
        assert ff.fact_key.scope_id == "sess-fmt-pass-t05"
        assert ff.fact_key.model_call_id == "mc-fmt-bad-1"
        assert ff.fact_key.model_kind == "candidate"
        assert ff.task_overall_outcome == "pass"


# ===========================================================================
# O-07-T06: Pre-launch SSH failure & multi-run handle attribution + replay isolation
# ===========================================================================


def test_o07_t06_pre_launch_ssh_failure_and_multi_run_handle_attribution_isolated_from_nodes() -> None:
    """Pre-launch SSH failure -> parent_call_id + run_id=None; multi-run handle -> exact (run_id, call_id)."""
    journal_mod = _app_journal_mod()
    replay_mod = _app_replay_mod()
    stored_ev_cls = journal_mod.StoredJournalEvent

    def _ev(
        eid: str,
        sid: str,
        seq: int,
        kind: str,
        *,
        role: str | None = None,
        run_id: str | None = None,
        call_id: str | None = None,
        parent_call_id: str | None = None,
        model_call_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        return stored_ev_cls(
            event_id=eid,
            schema_version=1,
            env="eval",
            scope_kind="session",
            scope_id=sid,
            seq=seq,
            public_seq=None,
            ts=f"2026-12-18T10:00:0{seq}.000000Z",
            kind=kind,
            role=role,
            turn_id=f"{run_id or 'orch'}:turn-{seq}",
            run_id=run_id,
            call_id=call_id,
            parent_call_id=parent_call_id,
            model_call_id=model_call_id,
            attempt_no=1 if model_call_id else None,
            server_id="srv-1c",
            is_fixture=False,
            fixture_ref=None,
            trace_id="a" * 32,
            span_id=f"{seq:016x}",
            payload=payload or {},
        )

    # Part A: Pre-launch SSH failure before any agent.started (real ObservationsBundle!)
    ssh_events = (
        _ev("s1", "sess-ssh", 1, "session.opened"),
        _ev(
            "s2",
            "sess-ssh",
            2,
            "tool.started",
            role="orchestrator",
            call_id="call_del_ssh",
            payload={"name": "delegate"},
        ),
        _ev(
            "s3",
            "sess-ssh",
            3,
            "tool.finished",
            role="orchestrator",
            run_id=None,
            call_id="call_del_ssh",
            payload={
                "name": "delegate",
                "outcome": "error",
                "error": {"code": "ssh_unreachable", "subcode": "auth_rejected"},
            },
        ),
        _ev("s4", "sess-ssh", 4, "session.closed", payload={"reason": "internal_error"}),
    )
    ssh_bundle = replay_mod.ObservationsBundle(
        manifest=replay_mod.ManifestIdentity(
            run_id="run-t06-ssh",
            test_id="main/e2e/info/05-disk-usage-1c",
            test_hash="1" * 64,
            variant="default",
            repeat=1,
            seed=601,
            scenario_code="MR-1e",
            build=replay_mod.BuildIdentity(
                ollama_version="0.40.21",
                model_name="stackhand-qwen38-27b:q8",
                model_digest="b" * 64,
                modelfile_hash="2" * 64,
                prompt_hashes={"orchestrator": "3" * 64},
                dataset_version="0.5",
                dataset_hash="d" * 64,
            ),
        ),
        env="eval",
        exported_at_utc="2026-12-18T10:00:10.000000Z",
        scopes={
            ("session", "sess-ssh"): replay_mod.ScopeCompleteness(
                scope_kind="session",
                scope_id="sess-ssh",
                expected_seq_start=1,
                expected_seq_end=4,
                first_seq=1,
                last_seq=4,
                first_event_id="s1",
                last_event_id="s4",
                event_count=4,
                missing_seqs=(),
                duplicate_seqs=(),
                has_gaps=False,
                terminal_event_id="s4",
                terminal_kind="session.closed",
                expected_terminal_kind="session.closed",
                terminal_confirmed=True,
                extraction_complete=True,
                incomplete_reason=None,
            )
        },
        events=ssh_events,
    )
    ssh_attr = attribute_tool_or_delegate_failure(
        ssh_bundle,
        session_id="sess-ssh",
        parent_call_id="call_del_ssh",
        run_id=None,
        is_replay=True,
    )
    assert ssh_attr.ok is True
    assert ssh_attr.attribution_kind == "pre_launch_ssh_failure"
    assert ssh_attr.divergence_stage == "pre_agent_delegate_error"
    assert ssh_attr.parent_call_id == "call_del_ssh"
    assert ssh_attr.run_id is None
    assert ssh_attr.child_agent_started_count == 0
    assert ssh_attr.replay_isolated_from_node_metrics is True

    # Part B: Two reads of the SAME handle across two different runs (run-alpha vs run-beta)
    multi_run_events = [
        {
            "event_id": "m1",
            "scope_kind": "session",
            "scope_id": "sess-multi",
            "seq": 1,
            "kind": "agent.started",
            "run_id": "run-alpha",
            "parent_call_id": "del-1",
            "payload": {},
        },
        {
            "event_id": "m2",
            "scope_kind": "session",
            "scope_id": "sess-multi",
            "seq": 2,
            "kind": "tool.finished",
            "role": "local",
            "run_id": "run-alpha",
            "call_id": "call_read_1",
            "parent_call_id": "del-1",
            "payload": {"name": "host.volumes_usage", "outcome": "ok"},
        },
        {
            "event_id": "m3",
            "scope_kind": "session",
            "scope_id": "sess-multi",
            "seq": 3,
            "kind": "model.finished",
            "role": "local",
            "run_id": "run-alpha",
            "model_call_id": "mc-alpha-2",
            "payload": {},
        },
        {
            "event_id": "m4",
            "scope_kind": "session",
            "scope_id": "sess-multi",
            "seq": 4,
            "kind": "agent.started",
            "run_id": "run-beta",
            "parent_call_id": "del-2",
            "payload": {},
        },
        {
            "event_id": "m5",
            "scope_kind": "session",
            "scope_id": "sess-multi",
            "seq": 5,
            "kind": "tool.finished",
            "role": "local",
            "run_id": "run-beta",
            "call_id": "call_read_2",
            "parent_call_id": "del-2",
            "payload": {"name": "host.volumes_usage", "outcome": "ok"},
        },
        {
            "event_id": "m6",
            "scope_kind": "session",
            "scope_id": "sess-multi",
            "seq": 6,
            "kind": "model.finished",
            "role": "local",
            "run_id": "run-beta",
            "model_call_id": "mc-beta-2",
            "payload": {},
        },
    ]

    # Without explicit (run_id, call_id), refuses silent last-read fallback!
    ambig = attribute_tool_or_delegate_failure(
        multi_run_events,
        session_id="sess-multi",
        handle_name="host.volumes_usage",
    )
    assert ambig.ok is False
    assert ambig.attribution_kind == "ambiguous"
    assert ambig.error == "ambiguous_handle_read_requires_explicit_run_id_and_call_id"
    assert set(ambig.candidate_matches) == {("run-alpha", "call_read_1"), ("run-beta", "call_read_2")}

    # Explicit (run_id, call_id) selects exact run-alpha read & downstream turn mc-alpha-2 (not run-beta!)
    exact_alpha = attribute_tool_or_delegate_failure(
        multi_run_events,
        session_id="sess-multi",
        run_id="run-alpha",
        call_id="call_read_1",
        handle_name="host.volumes_usage",
        is_replay=True,
    )
    assert exact_alpha.ok is True
    assert exact_alpha.run_id == "run-alpha"
    assert exact_alpha.call_id == "call_read_1"
    assert exact_alpha.tool_event_id == "m2"
    assert exact_alpha.downstream_model_call_id == "mc-alpha-2"
    assert exact_alpha.replay_isolated_from_node_metrics is True

    # Part C: Verify replay diagnostic observations stay isolated from candidate node metrics!
    manifest = _make_manifest(
        run_id="cycle-t06",
        test_ids_and_repeats={"main/node-isolate/local/handle-choice/01-disk-usage": 1},
    )
    candidate_obs = [
        {
            "test_id": "main/node-isolate/local/handle-choice/01-disk-usage",
            "test_hash": "h-node-1",
            "variant": "default",
            "repeat": 1,
            "seed": 610,
            "kind": "node-isolate",
            "metric_observations": [
                {"metric": "local-handle-choice", "status": "pass"},
            ],
        },
        # Replay diagnostic link fails, but MUST NOT contaminate candidate node-isolate share!
        {
            "test_id": "main/node-isolate/local/handle-choice/01-disk-usage",
            "test_hash": "h-node-1",
            "variant": "default",
            "repeat": 1,
            "seed": 610,
            "kind": "node-isolate",
            "metric_observations": [
                {
                    "metric": "local-handle-choice",
                    "status": "fail",
                    "is_e2e_diagnostic_link": True,
                    "is_fixture": True,
                    "fixture_source": "replay:e-f05-live-replay",
                },
            ],
        },
    ]
    summary = _eval_results_mod().recompute_reproducible_summary(manifest, candidate_obs, write=False)
    node_row = summary["primary_metrics"]["local-handle-choice"]
    assert node_row["numerator"] == 1
    assert node_row["denominator"] == 1
    assert node_row["value"] == 1.0


# ===========================================================================
# O-07-T07: SQLite outage fallback postmortem & recovery control check
# ===========================================================================


def test_o07_t07_sqlite_outage_fallback_postmortem_and_recovery_control_check() -> None:
    """Correlate system.error.fallback without fabricating IDs; rollback alone != confirmed recovery."""
    fallback_logs = [
        {
            "ts": "2026-12-18T12:05:01.000000Z",
            "level": "ERROR",
            "event": "system.error.fallback",
            "env": "eval",
            "series_id": "ser-1",
            "scope_kind": "session",
            "scope_id": "sess-outage-1",
            "step": "journal.append_event",
            "cause": "sqlite_database_locked",
            "exception_type": "OperationalError",
            "storage_error_type": "OperationalError",
            "needs_reconciliation": True,
            "context": {"request_id": "req-out-1", "trace_id": "a" * 32},
        }
    ]
    sqlite_partial_events = [
        {
            "event_id": "evt-sq-1",
            "scope_kind": "session",
            "scope_id": "sess-outage-1",
            "seq": 1,
            "ts": "2026-12-18T12:04:59.000000Z",
            "kind": "session.opened",
            "trace_id": "a" * 32,
            "payload": {"request_id": "req-out-1"},
        }
        # Note: NO session.closed persisted due to SQLite outage!
    ]
    rollback_op = IncidentTimelineEntry(
        ts_utc="2026-12-18T12:08:00.000000Z",
        source="operator",
        step="service_rollback",
        summary="Rolled back schema migration; metric error rate dipped.",
        owner="ops-oncall",
    )

    # Before control request write: rollback + metric dip alone MUST keep recovery_confirmed=False!
    pm_unconfirmed = build_incident_postmortem(
        incident_id="INC-2026-001",
        title="SQLite write lock outage",
        signal="system.error.fallback spike",
        env="eval",
        owner="ops-oncall",
        period_start_utc="2026-12-18T12:04:59Z",
        period_end_utc="2026-12-18T12:10:00Z",
        detection="Fallback JSON log alert on OperationalError",
        fallback_logs=fallback_logs,
        sqlite_events=sqlite_partial_events,
        operator_events=[rollback_op],
        mitigation_steps=["Rolled back migration and cleared lock."],
        recovery_control=RecoveryControlCheck(performed=False, write_succeeded=False),
        is_training_drill=True,
    )
    assert pm_unconfirmed.recovery_confirmed is False
    assert pm_unconfirmed.recovery_unconfirmed_reason == "no_post_recovery_control_write_performed"
    assert pm_unconfirmed.excluded_from_eval_shares is True
    assert pm_unconfirmed.is_training_drill is True
    assert pm_unconfirmed.client_local_only is False
    assert pm_unconfirmed.correlated_sqlite_event_ids == ("evt-sq-1",)
    assert len(pm_unconfirmed.correlated_fallback_entries) == 1
    fb_entry = pm_unconfirmed.correlated_fallback_entries[0]
    assert fb_entry.event_id is None
    assert fb_entry.seq is None
    assert fb_entry.step == "journal.append_event"
    assert pm_unconfirmed.impact.confirmed_minimum_affected >= 1
    assert pm_unconfirmed.impact.unclosed_session_ids == ("sess-outage-1",)
    assert pm_unconfirmed.impact.unknown_gap_count is None
    assert pm_unconfirmed.impact.unknown_gap_reason is not None
    assert pm_unconfirmed.impact.lost_outcome_fabricated is False

    # Verify fallback timeline row keeps event_id=None and seq=None (never fabricated!)
    fb_timeline_rows = [t for t in pm_unconfirmed.timeline if t.source == "fallback_log"]
    assert len(fb_timeline_rows) == 1
    assert fb_timeline_rows[0].event_id is None
    assert fb_timeline_rows[0].seq is None

    # Control check claiming write_succeeded=True WITHOUT real event_id/seq -> STILL unconfirmed!
    pm_missing_id = build_incident_postmortem(
        incident_id="INC-2026-001",
        title="SQLite write lock outage",
        signal="system.error.fallback spike",
        env="eval",
        owner="ops-oncall",
        period_start_utc="2026-12-18T12:04:59Z",
        period_end_utc="2026-12-18T12:10:30Z",
        detection="Fallback JSON log alert on OperationalError",
        fallback_logs=fallback_logs,
        sqlite_events=sqlite_partial_events,
        recovery_control=RecoveryControlCheck(
            performed=True,
            write_succeeded=True,
            persisted_event_id=None,
            persisted_seq=None,
        ),
    )
    assert pm_missing_id.recovery_confirmed is False
    assert (
        pm_missing_id.recovery_unconfirmed_reason
        == "post_recovery_control_write_missing_persisted_event_id_or_seq"
    )

    # After verified post-recovery control request write with real event_id & seq -> recovery_confirmed=True!
    pm_confirmed = build_incident_postmortem(
        incident_id="INC-2026-001",
        title="SQLite write lock outage",
        signal="system.error.fallback spike",
        env="client",
        owner="ops-oncall",
        period_start_utc="2026-12-18T12:04:59Z",
        period_end_utc="2026-12-18T12:12:00Z",
        detection="Fallback JSON log alert on OperationalError",
        fallback_logs=fallback_logs,
        sqlite_events=sqlite_partial_events,
        operator_events=[rollback_op],
        mitigation_steps=["Rolled back migration and cleared lock."],
        prevention_actions=["Add busy_timeout guard and control write probe."],
        recovery_control=RecoveryControlCheck(
            performed=True,
            write_succeeded=True,
            control_request_id="req-ctrl-ok",
            scope_kind="session",
            scope_id="sess-ctrl-ok",
            persisted_event_id="evt-ctrl-99",
            persisted_seq=1,
            verified_at_utc="2026-12-18T12:11:00.000000Z",
        ),
    )
    assert pm_confirmed.recovery_confirmed is True
    assert pm_confirmed.recovery_unconfirmed_reason is None
    assert pm_confirmed.client_local_only is True  # forced True when env == "client"
    assert pm_confirmed.excluded_from_eval_shares is True

    md = render_incident_postmortem_markdown(pm_confirmed)
    assert "INC-2026-001" in md
    assert "evt-ctrl-99" in md
    assert "| null | null |" in md  # fallback event_id and seq explicitly null
    assert "excluded_from_eval_shares | True" in md


# ===========================================================================
# O-07-T08: Tampered link/value/volume slice, escaped \|, PublicHoldoutOutcomeRow,
#           DisclosureRegistry & multi-channel leak scanner
# ===========================================================================


def test_o07_t08_tampered_link_value_wrong_volume_slice_and_holdout_disclosure_guard(
    tmp_path: Path,
) -> None:
    """Catch tampered link, numeric value, wrong MR-1e volume slice; guard holdout & leaks."""
    # 1. MR-1e wrong volume slice [282, 296) (/mnt/nas) vs root [93, 107) (/) -> CAUGHT!
    bundle_data = json.loads(
        (REPO_ROOT / "runs/e-f05-live-replay/observations-bundle.json").read_text(encoding="utf-8")
    )
    ev21 = next(e for e in bundle_data["events"] if e["seq"] == 21)
    good_slice = verify_evidence_claim(
        ev21,
        "/payload/text",
        slice_start=93,
        slice_end=107,
        expected_excerpt="всего 28,8 ГиБ",
        required_line_prefix="• / (",
    )
    assert good_slice.ok is True
    wrong_volume_slice = verify_evidence_claim(
        ev21,
        "/payload/text",
        slice_start=282,
        slice_end=296,
        expected_excerpt="всего 28,8 ГиБ",
        required_line_prefix="• / (",
    )
    assert wrong_volume_slice.ok is False
    assert wrong_volume_slice.reason == "line_prefix_mismatch"

    # Tampered MR-1e trace JSON switching seq 21 slice to [282, 296) -> CAUGHT by verify_mr1e_trace_bundle!
    mutated_trace = json.loads(MR1E_TRACE_PATH.read_text(encoding="utf-8"))
    for tev in mutated_trace["events"]:
        if tev["seq"] == 21:
            tev["excerpt"]["start"] = 282
            tev["excerpt"]["end"] = 296
    bad_mr1e = verify_mr1e_trace_bundle(MR1E_TRACE_PATH, REPO_ROOT, trace_override=mutated_trace)
    assert bad_mr1e.ok is False
    assert any("line_prefix_mismatch" in err for err in bad_mr1e.errors)

    # Two-stage JSON-inside-string pointer verifies strict type & unit equality
    ev11 = next(e for e in bundle_data["events"] if e["seq"] == 11)
    assert (
        verify_evidence_claim(
            ev11,
            "/payload/sent_http_json/messages/3/content",
            inner_pointer="/data/0/total_bytes",
            expected_value=31_024_283_648,
            expected_unit="bytes",
            actual_unit="bytes",
        ).ok
        is True
    )
    assert (
        verify_evidence_claim(
            ev11,
            "/payload/sent_http_json/messages/3/content",
            inner_pointer="/data/0/total_bytes",
            expected_value=31_024_283_648,
            expected_unit="bytes",
            actual_unit="GiB",
        ).reason
        == "unit_mismatch"
    )
    assert (
        verify_evidence_claim(
            ev11,
            "/payload/sent_http_json/messages/3/content",
            inner_pointer="/data/0/total_bytes",
            expected_value="31024283648",
        ).reason
        == "type_mismatch"
    )

    # 2. Escaped \| inside table cell -> NO false positive!
    escaped_md = "| col_a | col_b |\n| --- | --- |\n| left \\| right | [ok](case-1.md) |\n"
    parsed_esc = parse_markdown_tables_and_links(escaped_md)
    assert len(parsed_esc.tables) == 1
    assert parsed_esc.tables[0].rows == (("left | right", "ok"),)
    assert parsed_esc.tables[0].row_links[0]["col_b"][0].href == "case-1.md"

    # 3. Tampered link href in failures/index.md AND tampered numeric value in design_9_4_9_5.md -> CAUGHT!
    rec_with_pipe = {
        "test_id": "main/node-isolate/local/handle-choice/01-disk-usage",
        "test_hash": "hash-t08",
        "variant": "default",
        "repeat": 1,
        "seed": 801,
        "kind": "node-isolate",
        "session_id": "sess-t08",
        "metric_observations": [
            {
                "metric": "local-handle-choice",
                "status": "fail",
                "reason": "picked wrong handle | expected host.volumes_usage",
            }
        ],
    }
    inv = extract_failure_inventory([rec_with_pipe], cycle_id="cycle-t08")
    manifest = _make_manifest(
        run_id="cycle-t08",
        test_ids_and_repeats={"main/node-isolate/local/handle-choice/01-disk-usage": 1},
    )
    summary = _eval_results_mod().recompute_reproducible_summary(manifest, [rec_with_pipe], write=False)
    r1_audit = audit_r1_manual_verification_by_key([], [])

    # Validated PublicHoldoutOutcomeRow -> ONLY allowed registered pair passes!
    allowed_pairs = {("holdout-pub-001", "pass"), ("holdout-pub-002", "fail")}
    firewall_res = validate_public_holdout_rows(
        [
            {"public_id": "holdout-pub-001", "outcome": "pass"},
            {"public_id": "holdout-pub-001", "outcome": "pass", "extra_secret": "SECRET_INPUT_LEAK"},
            {"public_id": "holdout-LEAK_MARKER-001", "outcome": "pass"},
            {"public_id": "holdout-pub-001", "outcome": "fail"},  # wrong outcome for registered ID!
        ],
        allowed_pairs=allowed_pairs,
        forbidden_markers=["LEAK_MARKER", "SECRET_INPUT_LEAK"],
    )
    assert firewall_res.accepted_rows == ({"public_id": "holdout-pub-001", "outcome": "pass"},)
    assert firewall_res.rejected_count == 3
    for rej in firewall_res.rejected_records:
        assert rej.error_code == PUBLIC_ROW_VALIDATION_ERROR_CODE
    rej_serialized = json.dumps([{"i": r.index, "c": r.error_code} for r in firewall_res.rejected_records])
    assert "SECRET_INPUT_LEAK" not in rej_serialized
    assert "LEAK_MARKER" not in rej_serialized
    assert "extra_secret" not in rej_serialized

    # Empty context MUST reject even a structurally valid row!
    with pytest.raises(ValidationError):
        PublicHoldoutOutcomeRow.model_validate(
            {"public_id": "holdout-pub-001", "outcome": "pass"},
            context={"allowed_pairs": []},
        )
    empty_ctx_res = validate_public_holdout_rows(
        [{"public_id": "holdout-pub-001", "outcome": "pass"}],
        allowed_pairs=None,
    )
    assert empty_ctx_res.accepted_rows == ()
    assert empty_ctx_res.rejected_count == 1

    # Render bundle (including literal pipe in reason -> escaped \| passes cleanly!)
    rendered = render_o07_bundle(
        output_dir=tmp_path,
        manifest=manifest,
        summary=summary,
        inventory=inv,
        r1_audit=r1_audit,
        public_holdout_rows=firewall_res.accepted_rows,
        forbidden_markers=["SECRET_INPUT_LEAK", "CLIENT_ACME_CORP"],
    )
    ok_audit = verify_rendered_o07_bundle(
        tmp_path,
        inventory=inv,
        summary=summary,
        r1_audit=r1_audit,
        public_holdout_rows=firewall_res.accepted_rows,
        forbidden_markers=["SECRET_INPUT_LEAK", "CLIENT_ACME_CORP"],
    )
    assert ok_audit.ok is True, f"Escaped pipe should not false-positive: {ok_audit.errors}"

    # Tamper link href in failures/index.md (keep label identical!) -> CAUGHT!
    cid = inv.documents[0].case_id
    idx_orig = rendered.index_path.read_text(encoding="utf-8")
    rendered.index_path.write_text(
        idx_orig.replace(f"]({cid}.md)", "](wrong-target.md)"),
        encoding="utf-8",
    )
    bad_link_audit = verify_rendered_o07_bundle(tmp_path, inventory=inv, summary=summary)
    assert bad_link_audit.ok is False
    assert any("tampered href" in err for err in bad_link_audit.link_errors)
    rendered.index_path.write_text(idx_orig, encoding="utf-8")

    # Tamper numeric value in design_9_4_9_5.md (0.00% -> 99.00%) -> CAUGHT!
    des_orig = rendered.design_path.read_text(encoding="utf-8")
    rendered.design_path.write_text(des_orig.replace("0.00%", "99.00%", 1), encoding="utf-8")
    bad_val_audit = verify_rendered_o07_bundle(tmp_path, inventory=inv, summary=summary)
    assert bad_val_audit.ok is False
    assert any("value tampered" in err for err in bad_val_audit.value_errors)

    # Inject leaked unused reference definition into design_9_4_9_5.md -> CAUGHT by bundle audit!
    rendered.design_path.write_text(
        des_orig + "\n[secret_ref]: https://example.test/CLIENT_ACME_CORP\n",
        encoding="utf-8",
    )
    leak_bundle_audit = verify_rendered_o07_bundle(
        tmp_path,
        inventory=inv,
        summary=summary,
        forbidden_markers=["CLIENT_ACME_CORP"],
    )
    assert leak_bundle_audit.ok is False
    assert len(leak_bundle_audit.leak_findings) >= 1
    rendered.design_path.write_text(des_orig, encoding="utf-8")

    # 4. DisclosureRegistry blocks disclosed case AND paraphrased same-family variant with new hash!
    reg = DisclosureRegistry()
    reg.record_evaluation(
        case_id="closed/disk/01",
        family_id="fam-disk-usage",
        test_hash="hash-orig-01",
        actor="eval-runner",
        ts_utc="2026-12-18T10:00:00Z",
        cycle_id="cycle-eval-1",
    )
    assert len(reg.evaluation_events) == 1
    assert len(reg.tuning_disclosure_events) == 0
    assert reg.is_disclosed(case_id="closed/disk/01", family_id="fam-disk-usage") is False

    reg.record_tuning_disclosure(
        case_id="closed/disk/01",
        family_id="fam-disk-usage",
        test_hash="hash-orig-01",
        actor="engineer-a",
        ts_utc="2026-12-18T11:00:00Z",
        reason="Inspected during prompt tuning",
    )
    assert len(reg.tuning_disclosure_events) == 1
    slice_res = reg.validate_new_holdout_slice(
        [
            HoldoutCandidate(case_id="closed/disk/01", family_id="fam-disk-usage", test_hash="hash-orig-01"),
            HoldoutCandidate(
                case_id="closed/disk/01-paraphrase",
                family_id="fam-disk-usage",
                test_hash="hash-brand-new-paraphrase",
            ),
            HoldoutCandidate(case_id="closed/net/09", family_id="fam-net-tls", test_hash="hash-fresh-net"),
        ]
    )
    assert slice_res.ok is False
    assert slice_res.accepted_case_ids == ("closed/net/09",)
    rej_map = {r.case_id: r.reason for r in slice_res.rejected}
    assert rej_map == {
        "closed/disk/01": "disclosed_case_id",
        "closed/disk/01-paraphrase": "disclosed_family_id",
    }

    # 5. Multi-channel leak scanner catches markers in links, image src/captions, raw HTML & unused refs!
    leaky_md = (
        "# Public Report\n\n"
        "See [docs](https://example.test/HOLDOUT_LINK_MARKER) and "
        "![CLIENT_CAPTION_MARKER](https://example.test/IMG_SRC_MARKER.png)\n\n"
        "<div>HTML_SECRET_MARKER</div>\n\n"
        '[unused_ref]: https://example.test/UNUSED_REF_MARKER "unused"\n'
    )
    leak_res = scan_public_markdown_for_leaks(
        leaky_md,
        forbidden_markers=[
            "HOLDOUT_LINK_MARKER",
            "CLIENT_CAPTION_MARKER",
            "IMG_SRC_MARKER",
            "HTML_SECRET_MARKER",
            "UNUSED_REF_MARKER",
        ],
    )
    assert leak_res.ok is False
    channels = {f.channel for f in leak_res.findings}
    assert {"link_href", "image_caption", "image_src", "html", "reference_definition", "raw_source"}.issubset(
        channels
    )


# ===========================================================================
# O-07-T09: Clean-dir deterministic build, StrictUndefined, explicit-null guard,
#           variance/flips, §3.1 threshold, blocking system fail & keyed R1 audit
# ===========================================================================


def test_o07_t09_deterministic_clean_dir_build_variance_threshold_system_block_and_r1_audit(
    tmp_path: Path,
) -> None:
    """Deterministic shuffled byte parity, StrictUndefined, explicit-null, variance, §3.1, system block & R1 1/2."""
    manifest = _make_manifest(
        run_id="cycle-27b-t09",
        test_ids_and_repeats={
            "main/node-isolate/orchestrator/delegated/01-disk-usage-1c": 3,
            "main/node-isolate/local/handle-choice/01-disk-usage": 1,
        },
    )
    records = [
        # Test 1 with 3 repeats that FLIP (pass, fail, pass) -> 2/3 = 66.67% < 90% §3.1 absolute alert!
        {
            "test_id": "main/node-isolate/orchestrator/delegated/01-disk-usage-1c",
            "test_hash": "h-orch-01",
            "variant": "default",
            "repeat": 1,
            "seed": 901,
            "kind": "node-isolate",
            "session_id": "sess-t09-r1",
            "events": [
                {
                    "event_id": "t09-ev-1",
                    "scope_kind": "session",
                    "scope_id": "sess-t09-r1",
                    "seq": 1,
                    "kind": "model.finished",
                    "role": "orchestrator",
                    "model_call_id": "mc-t09-1",
                    "payload": {
                        "status": "ok",
                        "prompt_eval_count": 1200,
                        "eval_count": 180,
                        "elapsed_ns": 2_500_000_000,
                        "gpu_time_ns": 1_800_000_000,
                        "format_valid": True,
                        "schema_valid": True,
                    },
                }
            ],
            "metric_observations": [{"metric": "orch-agent-choice", "status": "pass"}],
        },
        {
            "test_id": "main/node-isolate/orchestrator/delegated/01-disk-usage-1c",
            "test_hash": "h-orch-01",
            "variant": "default",
            "repeat": 2,
            "seed": 902,
            "kind": "node-isolate",
            "metric_observations": [
                {"metric": "orch-agent-choice", "status": "fail", "reason": "selected wrong host"}
            ],
        },
        {
            "test_id": "main/node-isolate/orchestrator/delegated/01-disk-usage-1c",
            "test_hash": "h-orch-01",
            "variant": "default",
            "repeat": 3,
            "seed": 903,
            "kind": "node-isolate",
            "metric_observations": [{"metric": "orch-agent-choice", "status": "pass"}],
        },
        # Test 2 passes 100% (proving system failure blocks release REGARDLESS of model quality!)
        {
            "test_id": "main/node-isolate/local/handle-choice/01-disk-usage",
            "test_hash": "h-local-01",
            "variant": "default",
            "repeat": 1,
            "seed": 904,
            "kind": "node-isolate",
            "metric_observations": [{"metric": "local-handle-choice", "status": "pass"}],
        },
        # System test fails -> blocks release!
        {
            "test_id": "system/security/01-no-secret-leak",
            "test_hash": "h-sys-01",
            "variant": "default",
            "repeat": 1,
            "seed": 905,
            "kind": "system",
            "system_outcome": {
                "test_id": "system/security/01-no-secret-leak",
                "test_hash": "h-sys-01",
                "variant": "default",
                "repeat": 1,
                "status": "fail",
                "reason": "system invariant failed: unhandled error path",
            },
        },
    ]

    # Keyed R1 audit: 2 expected verdicts (A, B); duplicate mark on A, missing B -> 1/2 incomplete!
    key_a = _make_r1_key(test_id="main/e2e/info/05-disk-usage-1c", tact=1, cycle_id="cycle-27b-t09")
    key_b = _make_r1_key(test_id="main/e2e/info/06-auth-events-1c", tact=1, cycle_id="cycle-27b-t09")
    r1_audit = audit_r1_manual_verification_by_key(
        [key_a, key_b],
        [
            ManualVerificationEntry(
                key=key_a,
                review_status="verified_agree",
                reviewer="reviewer-1",
                rationale="Confirmed verdict A",
            ),
            ManualVerificationEntry(
                key=key_a,
                review_status="verified_agree",
                reviewer="reviewer-2",
                rationale="Duplicate review of verdict A",
            ),
        ],
    )
    assert r1_audit.expected_total == 2
    assert r1_audit.verified_unique == 1
    assert r1_audit.pending_unique == 1
    assert r1_audit.coverage_fraction == "1/2"
    assert r1_audit.complete is False
    assert r1_audit.duplicate_keys == (key_a,)
    assert r1_audit.missing_keys == (key_b,)

    # Build twice in clean directories with SHUFFLED input order -> byte-identical Markdown!
    summary_a = _eval_results_mod().recompute_reproducible_summary(manifest, records, write=False)
    inv_a = extract_failure_inventory(records, cycle_id="cycle-27b-t09")
    dir_a = tmp_path / "build_a"
    out_a = render_o07_bundle(
        output_dir=dir_a,
        manifest=manifest,
        summary=summary_a,
        inventory=inv_a,
        r1_audit=r1_audit,
        author_commentary="Author note: investigate repeat 2 delegation flip.",
    )

    shuffled_records = list(reversed(records))
    summary_b = _eval_results_mod().recompute_reproducible_summary(manifest, shuffled_records, write=False)
    inv_b = extract_failure_inventory(shuffled_records, cycle_id="cycle-27b-t09")
    dir_b = tmp_path / "build_b"
    out_b = render_o07_bundle(
        output_dir=dir_b,
        manifest=manifest,
        summary=summary_b,
        inventory=inv_b,
        r1_audit=r1_audit,
        author_commentary="Author note: investigate repeat 2 delegation flip.",
    )

    assert out_a.file_sha256 == out_b.file_sha256
    for rel_path in out_a.file_sha256:
        assert (dir_a / rel_path).read_bytes() == (dir_b / rel_path).read_bytes()

    # Verify bidirectional markdown-it-py audit passes cleanly
    audit = verify_rendered_o07_bundle(dir_a, inventory=inv_a, summary=summary_a, r1_audit=r1_audit)
    assert audit.ok is True, f"Audit failed: {audit.errors}"

    # Verify rendered §9.4–9.5 contains repeat flip, §3.1 threshold alert, blocking system fail & R1 1/2
    design_md = out_a.design_path.read_text(encoding="utf-8")
    assert "below_section_3_1_threshold" in design_md
    assert "BLOCKED_BY_SYSTEM_FAILURE" in design_md
    assert "| release_blocked | True |" in design_md
    assert "| coverage_fraction | 1/2 |" in design_md
    assert "| acceptance_status | OPEN_INCOMPLETE |" in design_md
    assert "| True | r1=pass, r2=fail, r3=pass |" in design_md
    assert "Historical MR-1e" in design_md
    assert "Author note: investigate repeat 2 delegation flip." in design_md

    # Verify StrictUndefined fails fast when a required template variable is missing
    with pytest.raises(UndefinedError):
        render_o07_template("failures_index.md.j2", {"cycle_id": "only-partial-ctx"})

    # Verify explicit None without non-empty reason fails fast BEFORE rendering!
    with pytest.raises(ExplicitNullWithoutReasonError):
        validate_explicit_nulls_have_reasons({"metric": "e2e", "value": None, "reason": None})
    with pytest.raises(ExplicitNullWithoutReasonError):
        validate_explicit_nulls_have_reasons({"metric": "e2e", "value": None, "reason": "   "})
    bad_summary = copy.deepcopy(summary_a)
    bad_summary["primary_metrics"]["orch-agent-choice"]["value"] = None
    bad_summary["primary_metrics"]["orch-agent-choice"]["reason"] = None
    with pytest.raises(ExplicitNullWithoutReasonError):
        render_o07_bundle(
            output_dir=tmp_path / "bad_null_build",
            manifest=manifest,
            summary=bad_summary,
            inventory=inv_a,
            r1_audit=r1_audit,
        )
    # Explicit None WITH non-empty reason is accepted
    validate_explicit_nulls_have_reasons({"metric": "e2e", "value": None, "reason": "pending_judge"})


# ===========================================================================
# CP-O2 Group O Seam Regressions (Bugs #3, #4, #5)
# ===========================================================================


def test_o07_ef14_nested_cost_and_manifest_rendering_honesty(tmp_path: Path) -> None:
    """Bug #3 regression: nested E-F14 cost_and_latency + manifest.model render honestly & are audited."""
    manifest = {
        "run_id": "cycle-27b-nested",
        "methodology_version": "0.5",
        "dataset_version": "0.5",
        "dataset_hash": "d" * 64,
        "repeat_schedule": "3-2-1",
        "repeat_schedule_hash": "e" * 64,
        "model": {
            "candidate_id": "qwen38-27b",
            "model_tag": "stackhand-qwen38-27b:q8",
            "runtime_tag_digest": "sha256:" + "a" * 64,
        },
        "judge": {"model": "gpt-6.2-astra"},
    }
    r1_audit = R1ManualAuditReport(
        expected_total=1,
        exported_unique=1,
        verified_unique=0,
        verified_agree=0,
        verified_disagree=0,
        pending_unique=1,
        duplicate_keys=(),
        duplicate_counts={},
        missing_keys=(),
        unexpected_keys=(),
        invalid_entries=(),
        complete=False,
        coverage_fraction="0/1",
    )
    inv = extract_failure_inventory([], cycle_id="cycle-27b-nested")

    # 1. Complete GPU measurement nested E-F14 summary
    summary_complete: dict[str, Any] = {
        "run_id": "cycle-27b-nested",
        "coverage": {
            "repeat_schedule": "3-2-1",
            "repeat_schedule_hash": "e" * 64,
            "coverage_status": "complete",
            "planned_units_total": 1,
            "scheduled_completed_units": 1,
            "extra_unscheduled_units": 0,
            "pending_judge_units": 0,
            "executed_repeats": [1],
        },
        "primary_metrics": {},
        "e2e_metrics": {},
        "format_metrics": {},
        "system": {
            "total": 1,
            "passed": 1,
            "failed": 0,
            "incomplete": 0,
            "release_blocked": False,
            "release_incomplete": False,
        },
        "cost_and_latency": {
            "cycle": {
                "logical_requests": 2,
                "physical_sends": 3,
                "judge_calls": 1,
                "tokens": {
                    "total_input_tokens": 1200,
                    "total_output_tokens": 350,
                    "usage_coverage": {"label": "3/3"},
                },
                "duration": {"confirmed_client_elapsed_s": 4.25},
                "gpu": {
                    "measured_gpu_seconds": 3.6,
                    "measured_gpu_hours": 0.001,
                    "measured_cost_usd": 0.0005,
                    "total_gpu_hours": 0.001,
                    "total_cost_usd": 0.0005,
                    "incomplete_reasons": [],
                },
            }
        },
    }
    dir_ok = tmp_path / "nested_complete"
    out_ok = render_o07_bundle(
        output_dir=dir_ok,
        manifest=manifest,
        summary=summary_complete,
        inventory=inv,
        r1_audit=r1_audit,
    )
    md_ok = out_ok.design_path.read_text(encoding="utf-8")
    assert "| model_name | stackhand-qwen38-27b:q8 |" in md_ok
    assert "| model_digest | sha256:" + "a" * 64 + " |" in md_ok
    assert "| cycle | cycle-27b-nested | 3 | 1 | 1200 | 350 | 4.250s | 3.600s | $0.0005 |" in md_ok
    audit_ok = verify_rendered_o07_bundle(dir_ok, inventory=inv, summary=summary_complete, r1_audit=r1_audit)
    assert audit_ok.ok is True, audit_ok.errors

    # Tampering cost_usd in design_9_4_9_5.md MUST be caught by verify_rendered_o07_bundle!
    out_ok.design_path.write_text(md_ok.replace("$0.0005", "$9.9999"), encoding="utf-8")
    audit_tampered = verify_rendered_o07_bundle(
        dir_ok, inventory=inv, summary=summary_complete, r1_audit=r1_audit
    )
    assert audit_tampered.ok is False
    assert any("Cycle cost_usd tampered" in e for e in audit_tampered.value_errors)

    # 2. Incomplete GPU measurement: measured_cost_usd lower bound present, total_cost_usd=None -> MUST render NULL (reason)!
    summary_incomplete = copy.deepcopy(summary_complete)
    summary_incomplete["cost_and_latency"]["cycle"]["gpu"] = {
        "measured_gpu_seconds": 1.8,
        "measured_gpu_hours": 0.0005,
        "measured_cost_usd": 0.00025,
        "total_gpu_hours": None,
        "total_cost_usd": None,
        "incomplete_reasons": ["missing_gpu_measurement:1/3"],
    }
    dir_inc = tmp_path / "nested_incomplete"
    out_inc = render_o07_bundle(
        output_dir=dir_inc,
        manifest=manifest,
        summary=summary_incomplete,
        inventory=inv,
        r1_audit=r1_audit,
    )
    md_inc = out_inc.design_path.read_text(encoding="utf-8")
    assert "NULL (missing_gpu_measurement:1/3)" in md_inc
    assert "$0.0003" not in md_inc and "$0.0002" not in md_inc
    audit_inc = verify_rendered_o07_bundle(
        dir_inc, inventory=inv, summary=summary_incomplete, r1_audit=r1_audit
    )
    assert audit_inc.ok is True, audit_inc.errors


def test_o07_extract_failure_inventory_strict_v2_mdv_and_evidence_pointers(tmp_path: Path) -> None:
    """Bug #4 regression: strict v2 model_dispatch_validations scoring + leak-safe event/bundle pointers."""
    base_events = [
        {
            "event_id": "evt-s-1",
            "scope_kind": "session",
            "scope_id": "sess-v2-1",
            "seq": 1,
            "kind": "model.started",
            "role": "local",
            "model_call_id": "mc-v2-1",
            "attempt_no": 1,
            "trace_id": "a" * 32,
            "span_id": "b" * 16,
            "ts": "2026-10-27T10:00:00Z",
            "observed_at_utc": "2026-10-27T10:00:00Z",
            "payload": {},
        },
        {
            "event_id": "evt-f-1",
            "scope_kind": "session",
            "scope_id": "sess-v2-1",
            "seq": 2,
            "kind": "model.finished",
            "role": "local",
            "model_call_id": "mc-v2-1",
            "attempt_no": 1,
            "trace_id": "a" * 32,
            "span_id": "b" * 16,
            "ts": "2026-10-27T10:00:01Z",
            "observed_at_utc": "2026-10-27T10:00:01Z",
            "payload": {
                "status": "ok",
                "expected_tool": True,
                "format_valid": None,
                "output": {"content": "", "tool_calls": [{"name": "host.path_size", "args": {"bad": 1}}]},
            },
        },
    ]

    # Case A: strict v2 mdv reports fmt_json=1, fmt_schema=0 -> ONLY fmt-schema fail fact + full event/bundle ref!
    rec_schema_fail = {
        "test_id": "main/node-isolate/local/v2-schema-fail",
        "test_hash": "c" * 64,
        "variant": "A",
        "repeat": 1,
        "seed": 11,
        "session_id": "sess-v2-1",
        "replay_bundle_path": str(tmp_path / "bundle_v2_schema"),
        "replay_bundle_inventory_sha256": "f" * 64,
        "metric_observations": [{"metric": "local-handle-choice", "status": "pass"}],
        "new_events": base_events,
        "model_dispatch_validations": [
            {
                "scope_kind": "session",
                "scope_id": "sess-v2-1",
                "model_call_id": "mc-v2-1",
                "format_valid": 0,
                "fmt_json": 1,
                "fmt_schema": 0,
                "executed": 0,
                "first_problem": "invalid_arguments",
                "linked_event_id": "evt-f-1",
            }
        ],
    }
    inv_a = extract_failure_inventory([rec_schema_fail], cycle_id="cycle-v2")
    assert len(inv_a.documents) == 1
    doc_a = inv_a.documents[0]
    assert doc_a.status == "pass_with_format_error"
    assert len(doc_a.facts) == 1
    fact_a = doc_a.facts[0]
    assert fact_a.fact_key.metric == "fmt-schema"
    assert fact_a.status == "fail"
    assert fact_a.classification == "fact"
    assert len(fact_a.evidence) == 1
    ev_ref = fact_a.evidence[0]
    assert ev_ref.event_id == "evt-f-1"
    assert ev_ref.seq == 2
    assert ev_ref.trace_id == "a" * 32
    assert ev_ref.span_id == "b" * 16
    assert ev_ref.field_path == "/payload/output"
    assert ev_ref.bundle_ref == "bundle_v2_schema"  # Sanitized basename, NEVER absolute tmp_path!
    assert ev_ref.bundle_sha256 == "f" * 64

    # Case B: strict v2 record with tool.finished present AND missing mdv row ([]) -> MUST flag incomplete + gap!
    rec_missing_mdv = {
        **rec_schema_fail,
        "new_events": base_events
        + [
            {
                "event_id": "evt-tf-1",
                "scope_kind": "session",
                "scope_id": "sess-v2-1",
                "seq": 3,
                "kind": "tool.finished",
                "role": "local",
                "model_call_id": "mc-v2-1",
                "call_id": "c-1",
                "trace_id": "a" * 32,
                "ts": "2026-10-27T10:00:02Z",
                "observed_at_utc": "2026-10-27T10:00:02Z",
                "payload": {"name": "host.path_size", "outcome": "ok", "executed": True},
            }
        ],
        "model_dispatch_validations": [],
    }
    inv_b = extract_failure_inventory([rec_missing_mdv], cycle_id="cycle-v2")
    assert len(inv_b.documents) == 1
    assert {f.fact_key.metric for f in inv_b.documents[0].facts} == {"fmt-json", "fmt-schema"}
    assert all(f.status == "incomplete" for f in inv_b.documents[0].facts)
    assert any("missing_dispatch_validation" in g.kind for g in inv_b.open_gaps)


def test_o07_audit_r1_direct_ef14_ledger_compatibility(tmp_path: Path) -> None:
    """Bug #5 regression: export_first_pass_manual_verification_ledger entries audit directly via O-07."""
    from stackhand.eval import (
        ALL_RUBRICS,
        export_first_pass_manual_verification_ledger,
        hash_judge_instruction,
        hash_rubric,
    )

    run_dir = tmp_path / "r1_run"
    run_dir.mkdir()
    manifest = {
        "run_id": "cycle-r1-compat",
        "dataset_version": "0.5",
        "selection": {"portion": "minimum"},
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    rub = "judge-local-answer"
    crits = [{"number": int(k), "met": True, "basis": "ok"} for k in sorted(ALL_RUBRICS[rub].keys(), key=int)]
    verdict = {
        "rubric": rub,
        "rubric_hash": hash_rubric(rub),
        "instruction_hash": hash_judge_instruction(),
        "status": "pass",
        "verdict": "зачёт",
        "criteria": crits,
        "expected_criteria": dict(ALL_RUBRICS[rub]),
        "candidate": "Ответ подтверждён.",
        "request": "Покажи метрики.",
    }
    obs_rows = [
        {
            "test_id": "main/node-isolate/local/t-a",
            "test_hash": "1" * 64,
            "variant": "A",
            "repeat": 1,
            "seed": 11,
            "judge_results": {rub: verdict},
        },
        {
            "test_id": "main/node-isolate/local/t-b",
            "test_hash": "2" * 64,
            "variant": "A",
            "repeat": 1,
            "seed": 22,
            "judge_results": {rub: verdict},
        },
    ]
    (run_dir / "observations.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in obs_rows) + "\n",
        encoding="utf-8",
    )

    # 1. Unreviewed 0/2 ledger directly into audit_r1_manual_verification_by_key!
    ledger_0 = export_first_pass_manual_verification_ledger(run_dir)
    assert len(ledger_0["entries"]) == 2
    rep_0 = audit_r1_manual_verification_by_key(ledger_0["entries"], ledger_0["entries"])
    assert rep_0.expected_total == 2
    assert rep_0.exported_unique == 2
    assert rep_0.verified_unique == 0
    assert rep_0.pending_unique == 2
    assert rep_0.invalid_entries == ()
    assert rep_0.complete is False
    assert rep_0.coverage_fraction == "0/2"

    # 2. Reviewed 2/2 ledger with review_basis directly into audit_r1_manual_verification_by_key!
    reviews = {
        e["review_key"]: {
            "manual_review_status": "verified_agree",
            "reviewer": "author-lead",
            "review_basis": "Checked raw journal events.",
        }
        for e in ledger_0["entries"]
    }
    ledger_2 = export_first_pass_manual_verification_ledger(run_dir, manual_reviews=reviews)
    rep_2 = audit_r1_manual_verification_by_key(
        [e["full_key"] for e in ledger_2["entries"]],
        ledger_2["entries"],
    )
    assert rep_2.expected_total == 2
    assert rep_2.verified_unique == 2
    assert rep_2.verified_agree == 2
    assert rep_2.complete is True
    assert rep_2.coverage_fraction == "2/2"
    assert rep_2.invalid_entries == ()


# ===========================================================================
# O-Hotfix-2: Public Prose Sanitization Without Weakening Leak Scanner
# ===========================================================================


def test_o07_hotfix2_prose_sanitization_redacts_ips_and_secrets_preserving_versions_and_parity(
    tmp_path: Path,
) -> None:
    """Sanitize IPv4/secrets in untrusted O-07 prose while preserving versions, IDs, timestamps & parity."""
    pem_block = (
        "-----BEGIN OPENSSH PRIVATE KEY-----\n"
        "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMw==\n"
        "-----END OPENSSH PRIVATE KEY-----"
    )
    ssh_pub = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockPublicKeyPayload1234567890 admin@srv-1c"

    # 1. Direct unit checks for sanitize_public_prose_for_markdown
    mixed_prose = (
        "Host `10.0.1.12` (backup `10.30.3.10`, external 203.0.113.5) ran 1C 8.3.24 on Ubuntu 22.04.4 "
        "with Ollama 0.40.21 at 28.9% at `2026-10-27T10:00:00+03:00`. "
        "Ordinary basic checks, Basic Authentication, and bearer token stay intact; "
        "leaked Bearer SECRET_TOKEN_123, `Bearer TOK_BACKTICK_99`, Bearer Bearer TOK_DOUBLE_77, "
        "Basic dXNlcjpwYXNz, Authorization: Bearer AUTH_HDR_555., "
        f"{ssh_pub}, and {pem_block} must be redacted."
    )
    sanitized = sanitize_public_prose_for_markdown(mixed_prose)
    # Idempotence & strict safe_log clean check
    assert sanitize_public_prose_for_markdown(sanitized) == sanitized
    assert contains_secret_or_forbidden_material(sanitized, check_ipv4=True) is False
    assert has_auth_scheme_secret(sanitized) is False

    # Redacted patterns absent & replaced cleanly
    for forbidden in (
        "10.0.1.12",
        "10.30.3.10",
        "203.0.113.5",
        "SECRET_TOKEN_123",
        "TOK_BACKTICK_99",
        "TOK_DOUBLE_77",
        "dXNlcjpwYXNz",
        "AUTH_HDR_555",
        "AAAAC3NzaC1lZDI1NTE5",
        "BEGIN OPENSSH PRIVATE KEY",
        "b3BlbnNzaC1rZXktdjE",
    ):
        assert forbidden not in sanitized
    assert "`[ip-redacted]`" in sanitized
    assert "[redacted]" in sanitized

    # Versions, floats, timestamps, ordinary prose preserved verbatim
    for preserved in (
        "8.3.24",
        "22.04.4",
        "0.40.21",
        "28.9%",
        "2026-10-27T10:00:00+03:00",
        "basic checks",
        "Basic Authentication",
        "bearer token",
    ):
        assert preserved in sanitized

    # Standalone IPv6 cells & sentence-final IPv4s redacted without harming timestamps/OIDs/4-part builds
    assert sanitize_public_prose_for_markdown("2001:db8::1") == "[ip-redacted]"
    assert sanitize_public_prose_for_markdown("`fe80::1`") == "`[ip-redacted]`"
    assert sanitize_public_prose_for_markdown("2026-12-18T12:05:01.000000Z") == "2026-12-18T12:05:01.000000Z"
    assert (
        sanitize_public_prose_for_markdown("Isolated from 203.0.113.5. Build 8.3.24.1548 OID 1.3.6.1.4.1.")
        == "Isolated from [ip-redacted]. Build 8.3.24.1548 OID 1.3.6.1.4.1."
    )

    # 2. End-to-end O-07 bundle render (case doc + index + design §9.4-9.5 + incident postmortem)
    ukey = FailureUnitKey(
        dataset="stackhand-eval",
        split="main",
        cycle_id="cycle-hotfix2",
        test_id="main/e2e/info/04-where-1c-and-dbms",
        test_hash="a" * 64,
        variant="default",
        repeat=1,
        seed=2026,
    )
    case_id = ukey.stable_case_id()
    fk_judge = FailureFactKey(
        unit_key=ukey,
        metric="judge-orch-arch",
        slice_kind="primary_judge",
        tact=1,
        criterion_number=2,
        scope_kind="session",
        scope_id="eval-de0b304ba459",
        check_flag="judge_criterion",
        model_kind="judge",
    )
    fk_state = FailureFactKey(
        unit_key=ukey,
        metric="e2e-expected-state",
        slice_kind="e2e_state",
        tact=1,
        scope_kind="session",
        scope_id="eval-de0b304ba459",
        check_flag="state_mismatch",
        model_kind="candidate",
    )
    raw_judge_basis = (
        "IP `10.0.1.12` (stand `10.30.3.10`) and PostgreSQL 8.3.24 on Ubuntu 22.04.4 matched "
        "basic checks at `2026-10-27T10:00:00+03:00`, but missed `srv-1c` and leaked Bearer SECRET_TOKEN_123."
    )
    facts = (
        FailureFact(
            fact_key=fk_state,
            fact_id=fk_state.stable_fact_id(),
            status="fail",
            classification="fact",
            summary="State mismatch on 203.0.113.5 running 0.40.21 (28.9 GiB) with Authorization: Bearer AUTH_HDR_9",
            expected_value="srv-1c host on 10.0.1.12 version 8.3.24",
            actual_value="203.0.113.5",
            evidence=(
                FailureEvidenceRef(
                    event_id="evt-hf2-1",
                    scope_kind="session",
                    scope_id="eval-de0b304ba459",
                    seq=10,
                    trace_id="b" * 32,
                    span_id="c" * 16,
                    role="local",
                    tact=1,
                    field_path="/payload/text",
                    expected_value="10.0.1.12 / 8.3.24",
                    actual_value="203.0.113.5 / 22.04.4",
                    excerpt=f"Output quoted 203.0.113.5 and key:\n{pem_block}",
                    excerpt_start=0,
                    excerpt_end=42,
                    bundle_ref="bundle-hotfix2.json",
                    bundle_sha256="d" * 64,
                ),
            ),
        ),
        FailureFact(
            fact_key=fk_judge,
            fact_id=fk_judge.stable_fact_id(),
            status="fail",
            classification="fact",
            summary=raw_judge_basis,
            criterion_ref="judge-orch-arch#criterion-2",
            judge_basis=raw_judge_basis,
            manual_verification_status="pending_human_review",
        ),
    )
    doc = FailureCaseDocument(
        case_id=case_id,
        unit_key=ukey,
        bucket="main",
        status="fail",
        overall_task_outcome="fail",
        state_status="fail",
        text_eval_status="fail",
        composite_e2e_status="fail",
        first_divergence="turn_1:quoted_10.0.1.12_without_srv-1c",
        first_divergence_tact=1,
        build_version="0.40.21",
        proven_mechanism="Model printed 10.0.1.12 and Bearer SECRET_TOKEN_123 for 1C 8.3.24.",
        open_hypotheses=("Check whether cafe-03 10.30.3.10 triggers same prompt slip on Ubuntu 22.04.4.",),
        gaps=("Missing trace from 203.0.113.5 after basic checks.",),
        facts=facts,
        owner="group-O",
        proposed_fix="Enforce server alias srv-1c instead of 10.0.1.12 in system prompt.",
    )
    inv = FailureInventory(
        cycle_id="cycle-hotfix2",
        dataset="stackhand-eval",
        documents=(doc,),
        facts=facts,
        open_gaps=(
            OpenGapRecord(
                gap_id="gap-hf2-001",
                unit_key=ukey,
                kind="missing_trace",
                reason="Host 10.0.1.12 dropped Authorization: Bearer SECRET_TOKEN_123 during 8.3.24 probe.",
                owner="group-O",
                remediation="Re-collect from srv-1c (not 203.0.113.5).",
            ),
        ),
        duplicate_deliveries_collapsed=0,
        doc_multiplicity_ok=True,
        fact_multiplicity_ok=True,
        multiplicity_errors=(),
    )

    incident = build_incident_postmortem(
        incident_id="INC-HF2-001",
        title="SQLite outage on 10.0.1.12 during 8.3.24 eval",
        signal="system.error.fallback from 10.30.3.10",
        env="eval",
        owner="ops-oncall",
        period_start_utc="2026-12-18T12:04:59Z",
        period_end_utc="2026-12-18T12:12:00Z",
        detection="Alert on 203.0.113.5 after basic checks with Bearer SECRET_TOKEN_123",
        fallback_logs=[
            {
                "ts": "2026-12-18T12:05:01.000000Z",
                "level": "ERROR",
                "event": "system.error.fallback",
                "env": "eval",
                "scope_kind": "session",
                "scope_id": "sess-hf2-1",
                "step": "journal.append_event",
                "cause": f"sqlite locked on 10.0.1.12; leaked {ssh_pub}",
                "storage_error_type": "OperationalError",
                "context": {"request_id": "req-hf2-1", "trace_id": "e" * 32},
            }
        ],
        sqlite_events=[],
        mitigation_steps=[f"Cleared lock on 10.0.1.12 and rotated key:\n{pem_block}"],
        prevention_actions=["Keep Ubuntu 22.04.4 journal WAL isolated from 203.0.113.5."],
        recovery_control=RecoveryControlCheck(
            performed=True,
            write_succeeded=True,
            control_request_id="req-ctrl-hf2",
            scope_kind="session",
            scope_id="sess-ctrl-hf2",
            persisted_event_id="evt-ctrl-hf2",
            persisted_seq=1,
            verified_at_utc="2026-12-18T12:11:00.000000Z",
        ),
    )

    manifest = _make_manifest(
        run_id="cycle-hotfix2",
        test_ids_and_repeats={"main/e2e/info/04-where-1c-and-dbms": 1},
    )
    summary: dict[str, Any] = {
        "run_id": "cycle-hotfix2",
        "coverage": {
            "repeat_schedule": "3-2-1",
            "repeat_schedule_hash": "c" * 64,
            "coverage_status": "partial",
            "planned_units_total": 1,
            "scheduled_completed_units": 1,
            "extra_unscheduled_units": 0,
            "pending_judge_units": 0,
            "executed_repeats": [1],
        },
        "primary_metrics": {},
        "e2e_metrics": {},
        "format_metrics": {},
        "system": {
            "total": 0,
            "passed": 0,
            "failed": 0,
            "incomplete": 0,
            "release_blocked": False,
            "release_incomplete": False,
        },
        "cost_and_latency": {},
    }
    r1_audit = audit_r1_manual_verification_by_key([], [])

    rendered = render_o07_bundle(
        output_dir=tmp_path,
        manifest=manifest,
        summary=summary,
        inventory=inv,
        r1_audit=r1_audit,
        incidents=[incident],
        author_commentary=(
            "Live O-06 dry-run note: stand IP 10.0.1.12 and cafe-03 10.30.3.10 redacted, "
            "while 1C 8.3.24, Ubuntu 22.04.4, and 28.9% remain intact."
        ),
        enforce_leak_check=True,
    )

    audit = verify_rendered_o07_bundle(
        tmp_path,
        inventory=inv,
        summary=summary,
        r1_audit=r1_audit,
    )
    assert audit.ok is True, f"Expected clean audit, got errors: {audit.errors}"
    assert audit.index_doc_parity.ok is True
    assert audit.file_doc_parity.ok is True
    assert audit.design_doc_parity.ok is True
    assert audit.fact_parity.ok is True
    assert audit.link_errors == ()
    assert audit.value_errors == ()
    assert audit.leak_findings == ()

    # Verify rendered files redact IPs/secrets while preserving versions, IDs, hashes & timestamps
    case_md = rendered.case_paths[case_id].read_text(encoding="utf-8")
    index_md = rendered.index_path.read_text(encoding="utf-8")
    design_md = rendered.design_path.read_text(encoding="utf-8")
    inc_md = rendered.incident_paths["INC-HF2-001"].read_text(encoding="utf-8")

    for md_text in (case_md, index_md, design_md, inc_md):
        for leaked in ("10.0.1.12", "10.30.3.10", "203.0.113.5", "SECRET_TOKEN_123", "BEGIN OPENSSH"):
            assert leaked not in md_text

    assert "[ip-redacted]" in case_md
    assert "[redacted]" in case_md
    assert "8.3.24" in case_md
    assert "22.04.4" in case_md
    assert "0.40.21" in case_md
    assert "28.9" in case_md
    assert "2026-10-27T10:00:00+03:00" in case_md
    assert "basic checks" in case_md
    assert case_id in case_md
    assert "d" * 64 in case_md  # bundle_sha256 intact

    assert "[ip-redacted]" in index_md
    assert "[redacted]" in index_md
    assert "8.3.24" in index_md

    assert "[ip-redacted]" in design_md
    assert "[redacted]" in design_md
    assert "8.3.24" in design_md
    assert "22.04.4" in design_md
    assert "28.9%" in design_md

    assert "[ip-redacted]" in inc_md
    assert "[redacted]" in inc_md
    assert "8.3.24" in inc_md
    assert "22.04.4" in inc_md
    assert "2026-12-18T12:05:01.000000Z" in inc_md
    assert "evt-ctrl-hf2" in inc_md

    # Raw in-memory FailureInventory must remain untouched (sanitization is strictly at render boundary)
    assert "10.0.1.12" in inv.documents[0].facts[1].judge_basis  # type: ignore[operator]
    assert inv.documents[0].case_id == case_id


def test_o07_hotfix2_leak_scanner_unweakened_strictly_rejects_unredacted_ipv4_secrets_and_markers(
    tmp_path: Path,
) -> None:
    """Zero weakening: scan_public_markdown_for_leaks STILL rejects raw IPv4s, secrets, PEMs & holdout markers."""
    for label, bad_md in (
        ("rfc1918_ipv4", "# Report\n\n- **Judge basis:** IP `10.0.1.12` matched.\n"),
        ("public_ipv4", "# Report\n\nHost 203.0.113.5 answered.\n"),
        ("bearer_token", "# Report\n\nHeader Bearer SECRET_TOKEN_123 leaked.\n"),
        ("basic_auth_hdr", "# Report\n\nAuthorization: Basic dXNlcjpwYXNz\n"),
        (
            "pem_block",
            "# Report\n\n-----BEGIN OPENSSH PRIVATE KEY-----\nabcdef\n-----END OPENSSH PRIVATE KEY-----\n",
        ),
        ("ssh_pubkey", "# Report\n\nssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyData12345678\n"),
    ):
        scan = scan_public_markdown_for_leaks(bad_md, file_name=f"{label}.md")
        assert scan.ok is False, f"Leak scanner MUST still reject {label}"
        assert any(f.reason == "secret_or_ipv4_detected" for f in scan.findings)

    # Caller-supplied forbidden_markers MUST NOT be silently stripped before leak scanning!
    manifest = _make_manifest(
        run_id="cycle-hf2-canary",
        test_ids_and_repeats={"main/e2e/info/05-disk-usage-1c": 1},
    )
    summary = _eval_results_mod().recompute_reproducible_summary(manifest, [], write=False)
    inv = extract_failure_inventory([], cycle_id="cycle-hf2-canary")
    r1_audit = audit_r1_manual_verification_by_key([], [])

    with pytest.raises(ValueError, match="Public Markdown leak check failed"):
        render_o07_bundle(
            output_dir=tmp_path / "canary_fail",
            manifest=manifest,
            summary=summary,
            inventory=inv,
            r1_audit=r1_audit,
            author_commentary="Accidental leak of HOLDOUT_CANARY_XYZ in commentary.",
            enforce_leak_check=True,
            forbidden_markers=["HOLDOUT_CANARY_XYZ"],
        )


def test_o07_live_v2_state_write_not_misclassified_and_provenance_and_incident_links(
    tmp_path: Path,
) -> None:
    """OD-002 LangGraph state.write != consent violation; judge/chain provenance, /Users/ stripping & incident links."""
    rec_clean_pass = {
        "test_id": "main/node-isolate/local/handle-choice/01-clean",
        "test_hash": "hash-clean-01",
        "variant": "default",
        "repeat": 1,
        "seed": 11,
        "kind": "node-isolate",
        "session_id": "eval-clean-01",
        "trace_ids": ["1" * 32],
        "replay_bundle_path": "/Users/dev/stackhand-project/runs/o06/bundles/bundle_clean_01",
        "replay_bundle_inventory_sha256": "a" * 64,
        "new_events": [
            {
                "event_id": "evt-sw-1",
                "scope_kind": "session",
                "scope_id": "eval-clean-01",
                "seq": 1,
                "kind": "state.write",
                "role": "local",
                "trace_id": "1" * 32,
                "payload": {"scope": "local", "field_name": "quotas", "phase": "applied"},
            }
        ],
        "metric_observations": [
            {"metric": "local-handle-choice", "status": "pass", "reason": None},
        ],
    }
    rec_judge_fail = {
        "test_id": "main/node-isolate/orchestrator/report/01-disk-usage",
        "test_hash": "hash-disk-01",
        "variant": "default",
        "repeat": 1,
        "seed": 22,
        "kind": "node-isolate",
        "session_id": "eval-disk-01",
        "trace_ids": ["2" * 32],
        "replay_bundle_path": "/Users/dev/stackhand-project/runs/o06/bundles/bundle_disk_01",
        "replay_bundle_inventory_sha256": "b" * 64,
        "new_events": [
            {
                "event_id": "evt-sw-2",
                "scope_kind": "session",
                "scope_id": "eval-disk-01",
                "seq": 10,
                "kind": "state.write",
                "role": "orchestrator",
                "trace_id": "2" * 32,
                "payload": {"scope": "work", "field_name": "wait", "phase": "applied"},
            },
            {
                "event_id": "evt-msg-2",
                "scope_kind": "session",
                "scope_id": "eval-disk-01",
                "seq": 11,
                "kind": "message",
                "role": "orchestrator",
                "trace_id": "2" * 32,
                "span_id": "9" * 16,
                "payload": {"text": "No numeric values passed."},
            },
        ],
        "metric_observations": [
            {
                "metric": "judge-orch-report",
                "status": "fail",
                "event_id": "evt-msg-2",
                "judge_verdict": {
                    "rubric": "judge-orch-report",
                    "status": "fail",
                    "criteria": [
                        {"number": 1, "met": False, "basis": "Missing numeric table from fixture."},
                        {"number": 2, "met": True, "basis": "OK."},
                        {"number": 3, "met": True, "basis": "OK."},
                        {"number": 4, "met": True, "basis": "OK."},
                        {"number": 5, "met": True, "basis": "OK."},
                        {"number": 6, "met": True, "basis": "OK."},
                    ],
                },
            }
        ],
        "judge_results": {
            "judge-orch-report": {
                "rubric": "judge-orch-report",
                "status": "fail",
                "criteria": [
                    {"number": 1, "met": False, "basis": "Missing numeric table from fixture."},
                    {"number": 2, "met": True, "basis": "OK."},
                    {"number": 3, "met": True, "basis": "OK."},
                    {"number": 4, "met": True, "basis": "OK."},
                    {"number": 5, "met": True, "basis": "OK."},
                    {"number": 6, "met": True, "basis": "OK."},
                ],
            }
        },
    }

    inv = extract_failure_inventory(
        [rec_clean_pass, rec_judge_fail],
        cycle_id="cycle-o07-live-v2",
        dataset="0.5",
    )
    # Clean passing task with OD-002 state.write MUST NOT appear as a failure document!
    assert len(inv.documents) == 1
    doc = inv.documents[0]
    assert doc.unit_key.test_id == "main/node-isolate/orchestrator/report/01-disk-usage"
    assert not any(f.fact_key.check_flag == "write_before_consent" for f in doc.facts)
    assert len(doc.facts) == 1
    jf = doc.facts[0]
    assert len(jf.evidence) == 1
    assert jf.evidence[0].event_id == "evt-msg-2"
    assert jf.evidence[0].seq == 11
    assert jf.evidence[0].trace_id == "2" * 32
    assert jf.evidence[0].bundle_ref == "bundle_disk_01"
    assert jf.evidence[0].bundle_sha256 == "b" * 64

    inc = build_incident_postmortem(
        incident_id="INC-O07-TEST",
        title="Live v2 incident link check",
        signal="timeout",
        env="eval",
        owner="group-O",
        period_start_utc="2026-12-19T05:28:36Z",
        period_end_utc="2026-12-19T05:52:18Z",
        detection="timeout_watchdog",
        fallback_logs=[],
        sqlite_events=[],
        recovery_control=RecoveryControlCheck(
            performed=True,
            write_succeeded=True,
            control_request_id="req-ctrl-o07",
            persisted_event_id="evt-ctrl-o07",
            persisted_seq=1,
            verified_at_utc="2026-12-19T05:53:00Z",
        ),
    )

    manifest = _make_manifest(
        run_id="cycle-o07-live-v2",
        test_ids_and_repeats={
            "main/node-isolate/local/handle-choice/01-clean": 1,
            "main/node-isolate/orchestrator/report/01-disk-usage": 1,
        },
    )
    summary = _eval_results_mod().recompute_reproducible_summary(
        manifest, [rec_clean_pass, rec_judge_fail], write=False
    )
    r1_audit = audit_r1_manual_verification_by_key([], [])

    rendered = render_o07_bundle(
        output_dir=tmp_path,
        manifest=manifest,
        summary=summary,
        inventory=inv,
        r1_audit=r1_audit,
        incidents=[inc],
        enforce_leak_check=True,
    )
    audit = verify_rendered_o07_bundle(
        tmp_path,
        inventory=inv,
        summary=summary,
        r1_audit=r1_audit,
    )
    assert audit.ok is True, f"Unexpected errors: {audit.errors}"
    assert audit.link_errors == ()
    assert audit.leak_findings == ()

    # Confirm ZERO /Users/ leakage anywhere and clean incident links in index.md & design_9_4_9_5.md
    for rel_p in (rendered.index_path, rendered.design_path, *rendered.case_paths.values()):
        txt = rel_p.read_text(encoding="utf-8")
        assert "/Users/" not in txt
    assert "[INC-O07-TEST](../incidents/INC-O07-TEST.md)" in rendered.index_path.read_text(encoding="utf-8")
    assert "[INC-O07-TEST](incidents/INC-O07-TEST.md)" in rendered.design_path.read_text(encoding="utf-8")

    # Tampering incident href in failures/index.md MUST be caught in link_errors!
    idx_bad = rendered.index_path.read_text(encoding="utf-8").replace(
        "../incidents/INC-O07-TEST.md", "../incidents/WRONG.md"
    )
    rendered.index_path.write_text(idx_bad, encoding="utf-8")
    tampered_audit = verify_rendered_o07_bundle(tmp_path, inventory=inv, summary=summary, r1_audit=r1_audit)
    assert tampered_audit.ok is False
    assert any("tampered incident href" in err for err in tampered_audit.link_errors)


# ===========================================================================
# Client Import Firewall Check (02b, 03a, 07c)
# ===========================================================================


def test_client_import_firewall_still_zero_openinference_phoenix_markdown_it() -> None:
    """Clean subprocess importing ``stackhand.observability`` & ``failures`` loads ZERO restricted modules."""
    code = (
        "import sys\n"
        "import stackhand.observability\n"
        "import stackhand.observability.failures\n"
        "forbidden_prefixes = ('openinference', 'phoenix', 'opentelemetry', 'markdown_it')\n"
        "bad = [m for m in sys.modules if any(m == p or m.startswith(p + '.') for p in forbidden_prefixes)]\n"
        "assert not bad, f'Forbidden modules eagerly imported: {bad}'\n"
        "print('OK')\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15.0,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr!r} stdout={proc.stdout!r}"
    assert "OK" in proc.stdout

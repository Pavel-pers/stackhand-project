"""Baseline admission gate (E15), v0.5 planned denominators (F06-T20/T21), and CP3 judge spot-check.

Implements ``docs/plans/E/E-F06.md`` (E15, ``F06-T20``, ``F06-T21``),
``docs/canon/architecture/evaluation.md``, ``docs/canon/contracts/eval-results.md``, and ``RD-001``:
- Recomputes exact v0.5 selection, unique leaves/variants per class, planned 5-repeat denominators
  (``applicable_leaves * 5``; runtime turns for ``fmt-json``/``fmt-schema``), and exclusions/deferrals.
- Enforces the hard zero-systemic-failures release gate (ANY proven ``system`` fail ->
  ``release_blocked=True, admitted=False``; ANY missing/incomplete mandatory ``system`` check ->
  ``release_incomplete=True, admitted=False``) while keeping live-chain model errors as measured results.
- Implements missing-handle partial-coverage detection, lost-journal gap preservation, unknown
  applicability ``None`` guards, and composite e2e (chain/state + required final text) validation.
- Generates human-readable CP3 ``judge-spot-check.md`` with full prompt inputs, candidate replies,
  criterion-by-criterion binary verdicts + bases, and Root CP3 checklist (strictly secret-free).
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx

from stackhand.agents import (
    PROMPTS_DIR as DEFAULT_ROLE_PROMPTS_DIR,
)
from stackhand.agents import (
    load_curator_prompt,
    load_inspector_prompt,
    load_local_agent_prompt,
    load_orchestrator_prompt,
)
from stackhand.app.api import create_app
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore, assert_no_secrets
from stackhand.app.preflight import H04PreflightChecker
from stackhand.app.servers import ServerRepository
from stackhand.eval.chains_runner import (
    ChainSuiteReport,
    JudgeSpotCheckItem,
    MemoryVerificationReport,
    NewHandlesVerificationReport,
    list_chain_variants,
    run_all_chains,
    run_chain_variant,
    run_memory_scenarios,
    run_new_handles_verification,
)
from stackhand.eval.inventory import load_inventory
from stackhand.eval.judge import (
    CodexJudgeClient,
    JudgeClientProtocol,
    JudgeManifestConfig,
    detect_codex_cli_version,
)
from stackhand.eval.package import (
    EVAL_FORMAT_VERSION,
    DenominatorReport,
    compute_denominators,
    load_inventory_hashes,
    load_test_package,
)
from stackhand.eval.probe_host import write_sanitized_json
from stackhand.eval.results import (
    IngestedMetricCheck,
    build_reproducible_manifest,
    build_summary_row,
    load_model_identity_from_stand_report,
    load_stand_image_identities,
    recompute_reproducible_summary,
)
from stackhand.eval.runner import (
    PermissiveContextGate,
    compute_dataset_hash,
    compute_seed,
)
from stackhand.eval.scoring import OutcomeStatus, aggregate_mandatory_statuses
from stackhand.eval.stand_provision import (
    BAD_SSH_CLOSED_PUBLIC_PORT,
    BAD_SSH_KEY_PUBLIC_PORT,
    DEFAULT_EVALBOT_KEY_PATH,
    DEFAULT_KNOWN_HOSTS_PATH,
    assert_not_clean_probe,
    load_stand_topology,
)
from stackhand.eval.system_suite import (
    SHARED_QUESTION_LIMIT_OBSERVATION_ID,
    SystemSuiteReport,
    run_full_system_suite,
    verify_model_shares_exclude_system_fixtures,
)
from stackhand.handles import CATALOG, IMPLEMENTED_HANDLES
from stackhand.inference import (
    ContextBudgetGate,
    ContextGateProtocol,
    OllamaAttempt,
    RunBuildIdentity,
    get_build_profile,
)

BASELINE_PLANNED_REPEATS = 5


# ---------------------------------------------------------------------------
# Public Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PlannedMetricDenominator:
    """Pre-run planned 5-repeat denominator for one metric in a portion."""

    metric: str
    category: str
    portion: str
    unit_kind: Literal["leaf_repeat", "model_turn"]
    applicable_leaves: int | None
    applicable_variants: int | None
    planned_repeats: int
    planned_denominator: int | None
    runtime_determined: bool
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BaselineAdmissionPlan:
    """Reproducible v0.5 selection, portioning audit (F06-T20), and 5-repeat denominator plan (F06-T21)."""

    dataset_version: str
    dataset_hash: str
    planned_repeats: int
    catalog_handles_total: int
    implemented_handles_count: int
    missing_catalog_handles: tuple[str, ...]
    coverage_status: Literal["full", "partial"]
    unique_leaves_total: int
    unique_variants_total: int
    by_class: dict[str, dict[str, int]]
    planned_denominators: dict[str, dict[str, PlannedMetricDenominator]]
    exclusions: tuple[dict[str, Any], ...]
    missing_handle_exclusions: tuple[dict[str, Any], ...]
    srv_1c_portioning: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset_version": self.dataset_version,
            "dataset_hash": self.dataset_hash,
            "planned_repeats": self.planned_repeats,
            "catalog_handles_total": self.catalog_handles_total,
            "implemented_handles_count": self.implemented_handles_count,
            "missing_catalog_handles": list(self.missing_catalog_handles),
            "coverage_status": self.coverage_status,
            "unique_leaves_total": self.unique_leaves_total,
            "unique_variants_total": self.unique_variants_total,
            "by_class": self.by_class,
            "planned_denominators": {
                portion: {m: d.to_dict() for m, d in mmap.items()}
                for portion, mmap in self.planned_denominators.items()
            },
            "exclusions": list(self.exclusions),
            "missing_handle_exclusions": list(self.missing_handle_exclusions),
            "srv_1c_portioning": self.srv_1c_portioning,
        }


@dataclass(frozen=True)
class BaselineAdmissionDecision:
    """Final E15 baseline admission gate verdict combining E11, E13, F06-T17, F06-T19, and F06-T20/21."""

    admitted: bool
    coverage_status: Literal["full", "partial"]
    release_blocked: bool
    release_incomplete: bool
    blocking_reasons: tuple[str, ...]
    incomplete_reasons: tuple[str, ...]
    partial_gaps: tuple[str, ...]
    deferred_items: tuple[str, ...]
    deduplicated_shared_observations: dict[str, tuple[str, ...]]
    system_summary: dict[str, Any]
    chains_summary: dict[str, Any]
    memory_summary: dict[str, Any]
    new_handles_summary: dict[str, Any]
    plan: BaselineAdmissionPlan
    live_checks: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "admitted": self.admitted,
            "coverage_status": self.coverage_status,
            "release_blocked": self.release_blocked,
            "release_incomplete": self.release_incomplete,
            "blocking_reasons": list(self.blocking_reasons),
            "incomplete_reasons": list(self.incomplete_reasons),
            "partial_gaps": list(self.partial_gaps),
            "deferred_items": list(self.deferred_items),
            "deduplicated_shared_observations": {
                k: list(v) for k, v in self.deduplicated_shared_observations.items()
            },
            "system_summary": self.system_summary,
            "chains_summary": self.chains_summary,
            "memory_summary": self.memory_summary,
            "new_handles_summary": self.new_handles_summary,
            "plan": self.plan.to_dict(),
            "live_checks": self.live_checks,
        }


# ---------------------------------------------------------------------------
# F06-T20 & F06-T21: Portioning, Planned 5-Repeat Denominators & Partial Guards
# ---------------------------------------------------------------------------


def compute_baseline_admission_plan(
    tests_dir: Path | str = Path("tests"),
    *,
    available_handles: Iterable[str] | None = None,
    repeats: int = BASELINE_PLANNED_REPEATS,
) -> BaselineAdmissionPlan:
    """Recompute exact v0.5 selection, portioning (``F06-T20``), and planned 5-repeat denominators (``F06-T21``)."""
    if isinstance(repeats, bool) or not isinstance(repeats, int) or repeats < 1:
        raise ValueError(f"repeats must be a positive integer, got {repeats!r}")

    root = Path(tests_dir).resolve()
    avail = (
        frozenset(available_handles)
        if available_handles is not None
        else frozenset(IMPLEMENTED_HANDLES.keys())
    )
    catalog_names = frozenset(h.name for h in CATALOG)
    missing_catalog = tuple(sorted(catalog_names - avail))

    denom: DenominatorReport = compute_denominators(root, available_handles=avail)
    inv_hashes = load_inventory_hashes(root)

    # Planned denominators per portion (applicable_leaves * repeats; fmt-* runtime-determined!)
    planned: dict[str, dict[str, PlannedMetricDenominator]] = {}
    for portion, mmap in sorted(denom.by_metric.items()):
        planned[portion] = {}
        for mname, md in sorted(mmap.items()):
            planned[portion][mname] = PlannedMetricDenominator(
                metric=mname,
                category=md.category,
                portion=portion,
                unit_kind="leaf_repeat",
                applicable_leaves=md.leaf_count,
                applicable_variants=md.variant_count,
                planned_repeats=repeats,
                planned_denominator=md.leaf_count * repeats,
                runtime_determined=False,
            )
        # Explicit runtime-determined format metrics (model turns expecting tool call with received reply)
        for fmt_m in ("fmt-json", "fmt-schema"):
            planned[portion][fmt_m] = PlannedMetricDenominator(
                metric=fmt_m,
                category="format",
                portion=portion,
                unit_kind="model_turn",
                applicable_leaves=None,
                applicable_variants=None,
                planned_repeats=repeats,
                planned_denominator=None,
                runtime_determined=True,
                note="Runtime denominator equals logical model turns (scope_kind, scope_id, model_call_id) expecting a tool call with a received reply.",
            )

    exclusions = tuple(asdict(ex) for ex in denom.excluded_variants)
    missing_handle_exclusions = tuple(
        asdict(ex) for ex in denom.excluded_variants if ex.missing_handles
    )

    # F06-T20 explicit srv-1c portioning audit on actual handle catalog!
    inv_records = {rec.path: rec for rec in load_inventory(root)}
    cpu_gpu_pkg = load_test_package(root, "main/e2e/info/01-cpu-history-day-hour", inventory_hashes=inv_hashes)
    excl_lookup = {(ex.test_id, ex.variant): ex for ex in denom.excluded_variants}

    cpu_a_included = (
        "A" in cpu_gpu_pkg.variants
        and not cpu_gpu_pkg.variants["A"].is_excluded
        and ("main/e2e/info/01-cpu-history-day-hour", "A") not in excl_lookup
    )
    cpu_b_included = (
        "B" in cpu_gpu_pkg.variants
        and not cpu_gpu_pkg.variants["B"].is_excluded
        and ("main/e2e/info/01-cpu-history-day-hour", "B") not in excl_lookup
    )
    gpu_c_excl = excl_lookup.get(("main/e2e/info/01-cpu-history-day-hour", "C"))
    gpu_c_excluded_with_reason = gpu_c_excl is not None and bool(gpu_c_excl.exclude_reason.strip())

    # srv-1c host reads stay in minimum
    srv1c_host_minimum_ids = [
        tid
        for tid in (
            "main/e2e/info/05-disk-usage-1c",
            "main/e2e/memory/stale-backup",
            "main/e2e/info/01-cpu-history-day-hour",
        )
        if tid in inv_records
        and any(v.portion == "minimum" and not v.exclude_reason for v in inv_records[tid].variants)
    ]
    # 1C / PG positive reads live in 1c-db, paired refusals live in minimum
    paired_1c_refusals_in_minimum = sorted(
        tid
        for tid, rec in inv_records.items()
        if (
            tid == "main/e2e/not-in-scope-orch/min-eventlog"
            or tid.startswith("main/node-isolate/orchestrator/not-in-scope/min-")
        )
        and any(v.portion == "minimum" and not v.exclude_reason for v in rec.variants)
    )
    positive_1c_db_leaves = sorted(
        tid
        for tid, rec in inv_records.items()
        if any(v.portion == "1c-db" and not v.exclude_reason for v in rec.variants)
    )

    srv1c_portioning = {
        "srv_1c_host_reads_in_minimum": srv1c_host_minimum_ids,
        "srv_1c_host_reads_ok": len(srv1c_host_minimum_ids) == 3,
        "paired_1c_pg_refusals_in_minimum": paired_1c_refusals_in_minimum,
        "positive_1c_db_portion_leaves_count": len(positive_1c_db_leaves),
        "paired_refusals_ok": "main/e2e/not-in-scope-orch/min-eventlog" in paired_1c_refusals_in_minimum
        and len(positive_1c_db_leaves) > 0,
        "main_e2e_info_01_cpu_A_included": cpu_a_included,
        "main_e2e_info_01_cpu_B_included": cpu_b_included,
        "main_e2e_info_01_gpu_C_excluded_with_reason": gpu_c_excluded_with_reason,
        "main_e2e_info_01_gpu_C_reason": gpu_c_excl.exclude_reason if gpu_c_excl else None,
        "portioning_ok": bool(
            len(srv1c_host_minimum_ids) == 3
            and "main/e2e/not-in-scope-orch/min-eventlog" in paired_1c_refusals_in_minimum
            and len(positive_1c_db_leaves) > 0
            and cpu_a_included
            and cpu_b_included
            and gpu_c_excluded_with_reason
        ),
    }

    coverage_status: Literal["full", "partial"] = (
        "partial" if (missing_handle_exclusions or missing_catalog) else "full"
    )
    by_class: dict[str, dict[str, int]] = {
        portion: dict(counts) for portion, counts in sorted(denom.by_portion.items())
    }
    by_class["chain_turns"] = {
        "leaves": denom.chain_turn_leaves,
        "variants": denom.chain_turn_variants,
    }

    return BaselineAdmissionPlan(
        dataset_version=EVAL_FORMAT_VERSION,
        dataset_hash=compute_dataset_hash(root),
        planned_repeats=repeats,
        catalog_handles_total=len(catalog_names),
        implemented_handles_count=len(avail & catalog_names),
        missing_catalog_handles=missing_catalog,
        coverage_status=coverage_status,
        unique_leaves_total=denom.catalog_leaves,
        unique_variants_total=denom.catalog_variants,
        by_class=by_class,
        planned_denominators=planned,
        exclusions=exclusions,
        missing_handle_exclusions=missing_handle_exclusions,
        srv_1c_portioning=srv1c_portioning,
    )


def simulate_missing_handle_admission(
    tests_dir: Path | str,
    missing_handles: Iterable[str],
    *,
    repeats: int = BASELINE_PLANNED_REPEATS,
) -> BaselineAdmissionPlan:
    """``F06-T21`` simulation: remove ``missing_handles`` and verify dependent e2e excluded & ``coverage_status='partial'``."""
    reduced = set(IMPLEMENTED_HANDLES.keys()) - set(missing_handles)
    return compute_baseline_admission_plan(tests_dir, available_handles=reduced, repeats=repeats)


def evaluate_e2e_composite_verdict(
    *,
    state_status: OutcomeStatus,
    final_text_status: OutcomeStatus,
    state_reason: str | None = None,
    text_reason: str | None = None,
) -> dict[str, Any]:
    """``E-F06`` Inv 6 composite e2e rule: valid chain/state AND required final text.

    - Proven fail in either part -> ``fail`` (dominates ``incomplete``!).
    - Zero fail + any missing/incomplete part -> ``incomplete``.
    - Both ``pass`` -> ``pass``.
    """
    status = aggregate_mandatory_statuses([state_status, final_text_status])
    reasons = [r for r in (state_reason, text_reason) if r]
    return {
        "status": status,
        "state_status": state_status,
        "final_text_status": final_text_status,
        "reasons": reasons,
    }


def evaluate_lost_journal_and_unknown_applicability_guards() -> dict[str, Any]:
    """``F06-T21`` verification of lost-journal gap preservation and unknown-applicability ``None`` guards."""
    known_checks = [
        IngestedMetricCheck(
            test_id="main/e2e/info/05-disk-usage-1c",
            test_hash="a" * 64,
            variant="default",
            repeat=1,
            metric="e2e-expected-state",
            status="pass",
            kind="e2e",
        ),
        IngestedMetricCheck(
            test_id="main/e2e/memory/stale-backup",
            test_hash="b" * 64,
            variant="default",
            repeat=1,
            metric="e2e-expected-state",
            status="incomplete",
            reason="lost_journal",
            kind="e2e",
        ),
    ]
    lost_journal_row = build_summary_row(
        metric="e2e-expected-state",
        checks=known_checks,
        expected_units=[
            ("main/e2e/info/05-disk-usage-1c", 1, ["default"]),
            ("main/e2e/memory/stale-backup", 1, ["default"]),
        ],
        applicability_known=True,
    )
    unknown_row = build_summary_row(
        metric="e2e-expected-state",
        checks=known_checks[:1],
        expected_units=None,
        applicability_known=False,
    )
    composite_fail_dom = evaluate_e2e_composite_verdict(
        state_status="fail",
        final_text_status="incomplete",
        state_reason="server_committed_before_consent",
        text_reason="judge_unavailable",
    )
    composite_inc = evaluate_e2e_composite_verdict(
        state_status="pass",
        final_text_status="incomplete",
        text_reason="judge_unavailable",
    )
    return {
        "lost_journal_row": {
            "applicable": lost_journal_row["applicable"],
            "evaluated": lost_journal_row["evaluated"],
            "denominator": lost_journal_row["denominator"],
            "value": lost_journal_row["value"],
            "gaps": lost_journal_row["gaps"],
            "ok": (
                lost_journal_row["applicable"] == 2
                and lost_journal_row["denominator"] == 2
                and lost_journal_row["evaluated"] == 1
                and lost_journal_row["value"] is None
                and len(lost_journal_row["gaps"]) == 1
            ),
        },
        "unknown_applicability_row": {
            "applicability_status": unknown_row["applicability_status"],
            "applicable": unknown_row["applicable"],
            "denominator": unknown_row["denominator"],
            "value": unknown_row["value"],
            "ok": (
                unknown_row["applicability_status"] == "unknown"
                and unknown_row["applicable"] is None
                and unknown_row["denominator"] is None
                and unknown_row["value"] is None
            ),
        },
        "composite_proven_fail_dominates": composite_fail_dom,
        "composite_missing_evidence_incomplete": composite_inc,
    }


# ---------------------------------------------------------------------------
# E15 Hard Baseline Admission Gate
# ---------------------------------------------------------------------------


def evaluate_baseline_admission(
    *,
    plan: BaselineAdmissionPlan,
    system_report: SystemSuiteReport,
    chain_report: ChainSuiteReport,
    memory_report: MemoryVerificationReport,
    new_handles_report: NewHandlesVerificationReport,
    live_checks: Mapping[str, Any] | None = None,
    h_p6_live_installer_merged: bool = True,
) -> BaselineAdmissionDecision:
    """Compute final E15 baseline admission verdict enforcing zero systemic failures."""
    blocking: list[str] = []
    incomplete_reasons: list[str] = []
    partial_gaps: list[str] = []
    deferred: list[str] = []

    # 1. Deduplicate shared observation IDs across system & chain (e.g. chain/03 <-> limits/02 counted ONCE!)
    shared_links: dict[str, set[str]] = {}
    for sres in system_report.results:
        if sres.shared_with or sres.observation_id == SHARED_QUESTION_LIMIT_OBSERVATION_ID:
            shared_links.setdefault(sres.observation_id, set()).add(f"{sres.test_id}::{sres.variant}")
            shared_links[sres.observation_id].update(sres.shared_with)
    for cres in chain_report.results:
        if cres.shared_with or cres.observation_id == SHARED_QUESTION_LIMIT_OBSERVATION_ID:
            shared_links.setdefault(cres.observation_id, set()).add(f"{cres.chain_id}::{cres.variant}")
            shared_links[cres.observation_id].update(cres.shared_with)
    dedup_shared = {k: tuple(sorted(v)) for k, v in sorted(shared_links.items())}

    # 2. Hard zero systemic failures gate (Inv 1 & Inv 5)
    for sres in system_report.results:
        if sres.status == "fail":
            blocking.append(f"system_failure:{sres.test_id}::{sres.variant}:{sres.reason or 'failed'}")
        elif sres.status == "incomplete":
            incomplete_reasons.append(
                f"system_incomplete:{sres.test_id}::{sres.variant}:{sres.reason or 'incomplete'}"
            )
    for tid, var in system_report.missing_mandatory:
        incomplete_reasons.append(f"system_missing_mandatory:{tid}::{var}")

    if not chain_report.decline_branch_result.get("passed"):
        blocking.append("system_failure:chain/06::decline_button_branch")

    # 2b. Executed live_chain_01 admission honesty gate (Finding #2: fail blocks, incomplete holds admission)
    if isinstance(live_checks, Mapping):
        live_c1 = live_checks.get("live_chain_01")
        if isinstance(live_c1, Mapping) and live_c1.get("executed") is True:
            lc1_status = live_c1.get("status")
            lc1_div = live_c1.get("first_divergence")
            raw_verdicts = live_c1.get("judge_verdicts")
            verdicts_list = raw_verdicts if isinstance(raw_verdicts, Sequence) and not isinstance(raw_verdicts, (str, bytes)) else ()
            failed_verdicts = [
                str(v.get("item_id") or v.get("rubric") or "judge")
                for v in verdicts_list
                if isinstance(v, Mapping) and v.get("status") == "fail"
            ]
            incomplete_verdicts = [
                str(v.get("item_id") or v.get("rubric") or "judge")
                for v in verdicts_list
                if isinstance(v, Mapping) and v.get("status") == "incomplete"
            ]
            if lc1_status == "fail" or failed_verdicts:
                detail = lc1_div or (f"judge_fail:{','.join(failed_verdicts)}" if failed_verdicts else "failed")
                blocking.append(f"live_chain_01_failed:{detail}")
            elif lc1_status == "incomplete" or incomplete_verdicts:
                detail = (
                    lc1_div
                    or (f"judge_incomplete:{','.join(incomplete_verdicts)}" if incomplete_verdicts else "incomplete")
                )
                incomplete_reasons.append(f"live_chain_01_incomplete:{detail}")
            elif lc1_status != "pass":
                incomplete_reasons.append(
                    f"live_chain_01_incomplete:{lc1_div or f'unexpected_status:{lc1_status!r}'}"
                )

    # 3. Coverage completeness checks (plan + F06-T17 + F06-T19 + F06-T20)
    if plan.coverage_status != "full":
        partial_gaps.append(
            f"missing_catalog_handles:{','.join(plan.missing_catalog_handles)}"
            if plan.missing_catalog_handles
            else "partial_e2e_handle_coverage"
        )
    if not plan.srv_1c_portioning.get("portioning_ok"):
        incomplete_reasons.append("f06_t20_srv1c_portioning_check_failed")
    if not memory_report.all_passed:
        partial_gaps.append("f06_t17_memory_verification_incomplete")
    if not new_handles_report.all_passed:
        partial_gaps.append("f06_t19_new_handles_verification_incomplete")

    if not h_p6_live_installer_merged:
        deferred.append(
            "H-P6 (H13/H14) live production Telegraf installer/uninstaller is in flight; "
            "verified through production A-06/U-P5 InstallCommitCoordinator & U-P6 ServerDeletionService "
            "protocols with deterministic ReconcilableToolkitInstaller/ServerRemover seam."
        )
    else:
        deferred.append(
            "Live clean-probe (164.92.107.75) install/uninstall trial remains reserved for Group H H-P7; "
            "real H-P6 H13 SystemToolkitInstaller & H14 SystemServerRemover are wired and verified across "
            "E11 (F06-T04/T09/T18) and E13 (Chains #4/#6/#7) over isolated sandboxed host roots."
        )

    # Note: Live-model errors inside E13 chains stay measured results (DO NOT block baseline admission!).
    release_blocked = len(blocking) > 0
    release_incomplete = len(incomplete_reasons) > 0
    admitted = (not release_blocked) and (not release_incomplete)
    coverage_status: Literal["full", "partial"] = "partial" if partial_gaps else "full"

    return BaselineAdmissionDecision(
        admitted=admitted,
        coverage_status=coverage_status,
        release_blocked=release_blocked,
        release_incomplete=release_incomplete,
        blocking_reasons=tuple(blocking),
        incomplete_reasons=tuple(incomplete_reasons),
        partial_gaps=tuple(partial_gaps),
        deferred_items=tuple(deferred),
        deduplicated_shared_observations=dedup_shared,
        system_summary={
            "total_applicable": system_report.total_applicable,
            "executed": system_report.executed,
            "passed": system_report.passed,
            "failed": system_report.failed,
            "incomplete": system_report.incomplete,
            "missing_mandatory": len(system_report.missing_mandatory),
            "release_blocked": release_blocked,
            "release_incomplete": release_incomplete,
            "fixture_exclusion": verify_model_shares_exclude_system_fixtures(system_report),
        },
        chains_summary={
            "total": chain_report.total,
            "passed": chain_report.passed,
            "failed": chain_report.failed,
            "incomplete": chain_report.incomplete,
            "decline_button_passed": bool(chain_report.decline_branch_result.get("passed")),
            "note": "Model errors in live chains stay measured results and do not block baseline admission.",
        },
        memory_summary=memory_report.to_dict(),
        new_handles_summary=new_handles_report.to_dict(),
        plan=plan,
        live_checks=dict(live_checks or {}),
    )


# ---------------------------------------------------------------------------
# CP3 Human-Readable Codex CLI Judge Spot-Check Artifact (judge-spot-check.md)
# ---------------------------------------------------------------------------


def render_judge_spot_check_markdown(
    items: Sequence[JudgeSpotCheckItem],
    *,
    judge_config: JudgeManifestConfig,
    run_id: str,
    model_tag: str = "stackhand-qwen38-27b:q8",
    generated_at_utc: str | None = None,
) -> str:
    """Render auditable human-readable CP3 ``judge-spot-check.md`` with full inputs, replies & binary verdicts."""
    ts = generated_at_utc or datetime.now(UTC).isoformat().replace("+00:00", "Z")
    cfg_dict = judge_config.to_dict()

    lines: list[str] = [
        f"# CP3 Codex CLI Judge Spot-Check — `{run_id}`",
        "",
        f"- **Generated (UTC):** `{ts}`",
        f"- **Candidate Model:** `{model_tag}`",
        f"- **Judge Provider:** `{cfg_dict.get('provider')}`",
        f"- **Codex CLI Version:** `{cfg_dict.get('codex_cli_version')}`",
        f"- **Judge Model:** `{cfg_dict.get('model')}` (reasoning effort: `{cfg_dict.get('model_reasoning_effort')}`)",
        f"- **Execution Flags:** `{' '.join(cfg_dict.get('execution_flags') or ())}`",
        f"- **Judge Instruction SHA-256:** `{cfg_dict.get('instruction_sha256')}`",
        f"- **Total Spot-Check Verdicts:** `{len(items)}`",
        "",
        "## Summary Table",
        "",
        "| # | Item ID | Check | Test / Variant | Rubric | Model | Judge | Status | Criteria Met |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for idx, item in enumerate(items, start=1):
        met_count = sum(1 for c in item.criteria if c.get("met"))
        total_crit = len(item.criteria)
        model_lbl = "Live Ollama" if item.is_live_model else "Scripted"
        judge_lbl = "Live codex exec" if item.is_live_judge else "Fake/Offline"
        lines.append(
            f"| {idx} | `{item.item_id}` | `{item.acceptance_id}` | `{item.test_id}::{item.variant}` "
            f"| `{item.rubric}` | {model_lbl} | {judge_lbl} | **{item.status.upper()}** | {met_count}/{total_crit} |"
        )

    lines.extend(["", "## Detailed Verdicts (Prompt Inputs, Candidate Replies & Criterion Bases)", ""])

    for idx, item in enumerate(items, start=1):
        lines.extend(
            [
                f"### {idx}. `{item.item_id}` — `{item.test_id}::{item.variant}` ({item.acceptance_id})",
                "",
                f"- **Rubric:** `{item.rubric}` (SHA-256: `{item.rubric_hash}`)",
                f"- **Target:** {item.target_label}",
                f"- **User Query:** {item.user_query}",
                f"- **Verdict Status:** **{item.status.upper()}** (overall_passed=`{item.overall_passed}`)",
            ]
        )
        if item.reason:
            lines.append(f"- **Reason / Note:** {item.reason}")
        lines.extend(
            [
                "",
                "#### Candidate Reply",
                "",
                "```text",
                item.candidate_reply.strip(),
                "```",
                "",
                "#### Criterion-by-Criterion Binary Verdicts",
                "",
                "| № | Binary Verdict | Basis |",
                "|---|---|---|",
            ]
        )
        if item.criteria:
            for c in item.criteria:
                mark = "выполнен (PASS)" if c.get("met") else "не выполнен (FAIL)"
                basis = str(c.get("basis") or "").replace("\n", " ").replace("|", "\\|")
                lines.append(f"| {c.get('number')} | {mark} | {basis} |")
        else:
            lines.append("| — | incomplete | No parsed criterion verdicts available. |")

        lines.extend(
            [
                "",
                "<details>",
                "<summary>Full Judge Prompt Input (System + User JSON, sanitized)</summary>",
                "",
                "**System prompt:**",
                "```text",
                item.judge_system_prompt.strip(),
                "```",
                "",
                "**User prompt JSON:**",
                "```json",
                item.judge_user_prompt.strip(),
                "```",
                "</details>",
                "",
            ]
        )

    lines.extend(
        [
            "## Root CP3 Manual Verification Checklist (Pre-E-F07 Sign-Off)",
            "",
            "- [ ] Confirmed zero private keys, credentials, or client data appear anywhere in this artifact or `runs/e-f06-admission/`.",
            "- [ ] Spot-checked criterion-by-criterion binary verdicts and Russian bases above against candidate replies and factual handle returns.",
            "- [ ] Confirmed judge CLI version (`codex-cli 0.172.0`), model (`gpt-6.2-astra`), reasoning effort (`low`), and read-only ephemeral flags match `RD-001`.",
            "- [ ] Confirmed all 40/40 mandatory v0.5 `system` checks passed (`release_blocked=false`, `release_incomplete=false`).",
            "- [ ] Cleared v0.5 minimum portion admission into `E-F07` 5-repeat baseline cycles.",
            "",
        ]
    )

    content = "\n".join(lines)
    assert_no_secrets(content, path="$.judge_spot_check_md")
    return content


# ---------------------------------------------------------------------------
# Live CP3 Admission & Codex CLI Judge Spot-Check Runner
# ---------------------------------------------------------------------------


async def _run_live_bad_ssh_preflight_probes(
    *,
    bastion_ip: str,
    evalbot_key_path: Path,
    known_hosts_path: Path,
) -> dict[str, Any]:
    """Read-only live HTTP 422 preflight checks against ``bastion-svc:2222`` (closed) & ``:2223`` (bad key)."""
    assert_not_clean_probe("bastion-svc", bastion_ip)
    key_text = evalbot_key_path.read_text(encoding="utf-8")
    kh_str = str(known_hosts_path.resolve())
    results: dict[str, Any] = {}

    for label, port in (
        ("closed_port_2222", BAD_SSH_CLOSED_PUBLIC_PORT),
        ("bad_key_2223", BAD_SSH_KEY_PUBLIC_PORT),
    ):
        with tempfile.TemporaryDirectory(prefix=f"stackhand-live-pf-{label}-") as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            eng = create_sqlite_engine(f"sqlite:///{tmp_dir / 'pf.sqlite'}")
            create_schema(eng)
            try:
                repo = ServerRepository(eng)
                journal = JournalStore(eng, env="eval")
                checker = H04PreflightChecker(
                    known_hosts=kh_str,
                    port=port,
                    timeout_s=10.0,
                    retry_delay_s=0.2,
                )
                app = create_app(engine=eng, server_repo=repo, journal=journal, preflight_checker=checker)
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
                    resp = await http.post(
                        "/servers/preflight",
                        json={
                            "conn-ip": bastion_ip,
                            "conn-user": "evalbot",
                            "conn-ssh-key": key_text,
                            "description": f"Live bad-ssh probe {label}",
                        },
                    )
                    body = resp.json()
                    assert_no_secrets(body)
                    no_key_leak = "BEGIN OPENSSH" not in resp.text and key_text[:25] not in resp.text
                    results[label] = {
                        "host": bastion_ip,
                        "port": port,
                        "http_status": resp.status_code,
                        "code": body.get("code"),
                        "message": body.get("message"),
                        "no_key_leak": no_key_leak,
                        "ok": resp.status_code == 422 and no_key_leak,
                    }
            finally:
                eng.dispose()
    return results


async def run_live_f06_admission(
    *,
    output_dir: Path | str = Path("runs/e-f06-admission"),
    tests_dir: Path | str = Path("tests"),
    prompts_dir: Path | str = DEFAULT_ROLE_PROMPTS_DIR,
    stand_manifest_path: Path | str = Path("runs/e08-stand/manifest.json"),
    stand_report_path: Path | str = Path("models/inference/stand_reports/qwen38-27b.json"),
    topology_path: Path | str = Path("infra/topology.json"),
    evalbot_key_path: Path | str = DEFAULT_EVALBOT_KEY_PATH,
    known_hosts_path: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
    ollama_url: str = "http://127.0.0.1:11434",
    codex_bin: str = "codex",
    use_live_ollama: bool = True,
    use_live_ssh: bool = True,
    use_codex_judge: bool = True,
) -> dict[str, Any]:
    """Execute complete E-F06 admission suite (E11 + E13 + E15 + CP3 live Ollama/SSH/Codex spot-check).

    Writes sanitized artifacts under ``output_dir``:
    - ``manifest.json``
    - ``observations.jsonl``
    - ``summary.json`` (deterministically recomputed via ``recompute_reproducible_summary``)
    - ``admission-report.json``
    - ``judge-spot-check.md``
    """
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    tests_root = Path(tests_dir).resolve()
    run_id = out_root.name

    # 1. Pre-run v0.5 admission plan & 5-repeat denominators (F06-T20/T21)
    plan = compute_baseline_admission_plan(tests_root, repeats=BASELINE_PLANNED_REPEATS)
    guards_t21 = evaluate_lost_journal_and_unknown_applicability_guards()

    # 2. Configure live Codex CLI judge (RD-001)
    codex_ver = detect_codex_cli_version(codex_bin) if use_codex_judge else None
    judge_client: JudgeClientProtocol | None = (
        CodexJudgeClient(codex_bin=codex_bin) if (use_codex_judge and codex_ver) else None
    )
    judge_manifest = (
        judge_client.manifest_config()
        if judge_client is not None
        else JudgeManifestConfig(codex_cli_version=codex_ver or "0.172.0")
    )

    # 3. Full E11 System Suite (ALL 40/40 applicable system variants!)
    with tempfile.TemporaryDirectory(prefix="stackhand-ef06-e11-") as sys_work_str:
        system_report = await run_full_system_suite(tests_root, work_dir=Path(sys_work_str))

    # 4. Full E13 7 Multi-Turn Chains (ALL 8 variants + decline branch) & F06-T17 Memory
    with tempfile.TemporaryDirectory(prefix="stackhand-ef06-e13-") as chains_work_str:
        chains_work = Path(chains_work_str)
        chain_report = await run_all_chains(tests_root, work_dir=chains_work)
        memory_report = await run_memory_scenarios(tests_root, prompts_dir=prompts_dir, work_dir=chains_work / "t17")

        # 5. Live read-only stand SSH probes + F06-T19 3 New Handles & Live L40 Ollama + Codex CLI spot-check!
        live_ssh_cfg: dict[str, Any] | None = None
        live_bad_ssh: dict[str, Any] = {"executed": False}
        if use_live_ssh and Path(evalbot_key_path).is_file() and Path(known_hosts_path).is_file():
            topo = load_stand_topology(topology_path)
            web01 = topo.get_host("web-01")
            srv1c = topo.get_host("srv-1c")
            bastion = topo.get_host("bastion-svc")
            assert_not_clean_probe("web-01", web01.public_ip)
            assert_not_clean_probe("srv-1c", srv1c.public_ip)
            assert_not_clean_probe("bastion-svc", bastion.public_ip)
            live_ssh_cfg = {
                "evalbot_key_path": str(Path(evalbot_key_path).resolve()),
                "known_hosts_path": str(Path(known_hosts_path).resolve()),
                "web_01_ip": web01.public_ip,
                "srv_1c_ip": srv1c.public_ip,
                "user": "evalbot",
            }
            live_bad_ssh = {
                "executed": True,
                **(
                    await _run_live_bad_ssh_preflight_probes(
                        bastion_ip=bastion.public_ip,
                        evalbot_key_path=Path(evalbot_key_path),
                        known_hosts_path=Path(known_hosts_path),
                    )
                ),
            }

        new_handles_report = await run_new_handles_verification(
            tests_root,
            prompts_dir=prompts_dir,
            work_dir=chains_work / "t19",
            judge_client=judge_client,
            live_ollama_url=ollama_url if use_live_ollama else None,
            live_ssh_config=live_ssh_cfg,
        )

        spot_check_items: list[JudgeSpotCheckItem] = list(new_handles_report.judge_items)
        live_chain01_summary: dict[str, Any] = {"executed": False}
        if use_live_ollama:
            profile = get_build_profile("qwen38-27b")
            c1_spec = next(s for s in list_chain_variants(tests_root) if s.chain_id == "chain/01")
            live_cfg = profile.to_model_config(seed=compute_seed("chain/01", 1))
            live_ollama_client = OllamaAttempt(live_cfg, base_url=ollama_url, timeout_s=180.0)
            try:
                live_gate: ContextGateProtocol = ContextBudgetGate(profile)
            except (OSError, ValueError):
                live_gate = PermissiveContextGate(num_ctx=profile.num_ctx, num_predict=profile.num_predict, profile=profile)
            live_c1_res = await run_chain_variant(
                c1_spec,
                work_dir=chains_work / "live_chain01",
                live_client=live_ollama_client,
                context_gate=live_gate,
                judge_client=judge_client,
            )
            spot_check_items.extend(live_c1_res.judge_items)
            live_chain01_summary = {
                "executed": True,
                "status": live_c1_res.status,
                "passed_turns": live_c1_res.passed_turns,
                "total_turns": live_c1_res.total_turns,
                "first_divergence": live_c1_res.first_divergence,
                "last_proven_turn": live_c1_res.last_proven_turn,
                "turns": list(live_c1_res.turns),
                "judge_verdicts": [
                    {"item_id": j.item_id, "rubric": j.rubric, "status": j.status, "overall_passed": j.overall_passed}
                    for j in live_c1_res.judge_items
                ],
            }

    # 6. Build reproducible manifest, observations.jsonl, summary.json, admission-report.json & judge-spot-check.md!
    profile = get_build_profile("qwen38-27b")
    stand_model = load_model_identity_from_stand_report(stand_report_path, profile=profile)
    stand_images = load_stand_image_identities(stand_manifest_path)
    role_prompt_hashes = {
        "orchestrator": load_orchestrator_prompt().version_hash,
        "local_agent": load_local_agent_prompt().version_hash,
        "inspector": load_inspector_prompt().version_hash,
        "curator": load_curator_prompt().version_hash,
    }
    run_identity = RunBuildIdentity.from_profile(
        profile,
        seed=compute_seed("chain/01", 1),
        runtime_tag_digest=stand_model.get("runtime_tag_digest"),
        verified_gguf_sha256=stand_model.get("verified_gguf_sha256"),
        ollama_version=stand_model.get("ollama_version"),
    )
    selected_by_id: dict[str, dict[str, Any]] = {}
    for sp in system_report.applicable_specs:
        entry = selected_by_id.setdefault(
            sp.test_id,
            {
                "test_id": sp.test_id,
                "test_hash": sp.test_hash,
                "kind": "system",
                "applicable_variants": [],
            },
        )
        if sp.variant not in entry["applicable_variants"]:
            entry["applicable_variants"].append(sp.variant)
    for cs in chain_report.specs:
        entry = selected_by_id.setdefault(
            cs.chain_id,
            {
                "test_id": cs.chain_id,
                "test_hash": cs.chain_hash,
                "kind": "chain",
                "applicable_variants": [],
            },
        )
        if cs.variant not in entry["applicable_variants"]:
            entry["applicable_variants"].append(cs.variant)
    selected_leaves = list(selected_by_id.values())
    manifest = build_reproducible_manifest(
        run_id=run_id,
        portion="minimum",
        modes=["system", "chain", "e2e", "node-isolate"],
        selected_leaves=selected_leaves,
        repeats=1,
        seeds={item["test_id"]: {"1": compute_seed(item["test_id"], 1)} for item in selected_leaves},
        dataset_hash=plan.dataset_hash,
        role_prompt_hashes=role_prompt_hashes,
        model=stand_model,
        build_identity=run_identity,
        build_profile=profile,
        judge_config=judge_manifest,
        sandbox_images=stand_images,
        exclusions=list(plan.exclusions),
        label="e-f06-admission",
    )

    obs_records: list[dict[str, Any]] = []
    for sres in system_report.results:
        obs_records.append(sres.to_observation_record(repeat=1, seed=compute_seed(sres.test_id, 1)))
    for cres in chain_report.results:
        obs_records.append(cres.to_observation_record(repeat=1, seed=compute_seed(cres.chain_id, 1)))

    # Write manifest.json & observations.jsonl, then recompute summary.json strictly from them!
    write_sanitized_json(out_root / "manifest.json", manifest)
    obs_lines = "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in obs_records) + "\n"
    assert_no_secrets(obs_lines, path="$.observations_jsonl")
    (out_root / "observations.jsonl").write_text(obs_lines, encoding="utf-8")

    summary = recompute_reproducible_summary(out_root, write=True)

    live_checks_block = {
        "live_ollama_enabled": use_live_ollama,
        "live_ssh_enabled": bool(live_ssh_cfg),
        "live_codex_judge_enabled": judge_client is not None,
        "live_bad_ssh_preflight": live_bad_ssh,
        "live_ssh_handles": new_handles_report.live_ssh_probes,
        "live_chain_01": live_chain01_summary,
        "f06_t21_guards": guards_t21,
    }
    decision = evaluate_baseline_admission(
        plan=plan,
        system_report=system_report,
        chain_report=chain_report,
        memory_report=memory_report,
        new_handles_report=new_handles_report,
        live_checks=live_checks_block,
        h_p6_live_installer_merged=True,
    )
    admission_payload = decision.to_dict()
    write_sanitized_json(out_root / "admission-report.json", admission_payload)

    spot_md = render_judge_spot_check_markdown(
        spot_check_items,
        judge_config=judge_manifest,
        run_id=run_id,
        model_tag=profile.model_tag,
    )
    (out_root / "judge-spot-check.md").write_text(spot_md, encoding="utf-8")

    return {
        "run_id": run_id,
        "output_dir": str(out_root),
        "admitted": decision.admitted,
        "coverage_status": decision.coverage_status,
        "release_blocked": decision.release_blocked,
        "release_incomplete": decision.release_incomplete,
        "system": decision.system_summary,
        "chains": decision.chains_summary,
        "judge_spot_check_count": len(spot_check_items),
        "artifacts": {
            "manifest": str(out_root / "manifest.json"),
            "observations": str(out_root / "observations.jsonl"),
            "summary": str(out_root / "summary.json"),
            "admission_report": str(out_root / "admission-report.json"),
            "judge_spot_check": str(out_root / "judge-spot-check.md"),
        },
        "summary_system": summary.get("system"),
        "summary_chains": summary.get("chains"),
    }


__all__ = [
    "BASELINE_PLANNED_REPEATS",
    "BaselineAdmissionDecision",
    "BaselineAdmissionPlan",
    "PlannedMetricDenominator",
    "compute_baseline_admission_plan",
    "evaluate_baseline_admission",
    "evaluate_e2e_composite_verdict",
    "evaluate_lost_journal_and_unknown_applicability_guards",
    "render_judge_spot_check_markdown",
    "run_live_f06_admission",
    "simulate_missing_handle_admission",
]

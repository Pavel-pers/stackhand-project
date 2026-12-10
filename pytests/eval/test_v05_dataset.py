"""Comprehensive acceptance tests for Phase E-F02: Executable Eval Dataset v0.5 (F02-T01..F02-T13)."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from stackhand.eval.inventory import (
    build_eval_tree,
    load_inventory,
    load_registry,
    lookup_by_code,
    lookup_by_path,
)
from stackhand.eval.package import (
    DIAGNOSTIC_JUDGE_METRICS,
    DIAGNOSTIC_RB_METRICS,
    PRIMARY_JUDGE_METRICS,
    PRIMARY_RB_METRICS,
    RETIRED_METRICS,
    DuplicateYAMLKeyError,
    compute_denominators,
    compute_test_hash,
    load_inventory_hashes,
    load_test_package,
    load_yaml_strict,
    resolve_chain,
    trace_v041_to_v05,
    validate_package_contracts,
)
from stackhand.handles import HANDLES_BY_NAME, HandleError, Observation, get_handle, validate_handle_arguments

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
GENERATOR_DIR = TESTS_DIR / "_generator"


def _independent_contract_test_hash(leaf_dir: Path) -> str:
    """Independent reference implementation of eval-case.md test_hash for F02-T11."""
    items: list[tuple[str, Path]] = []
    cfg = leaf_dir / "config.yaml"
    assert cfg.is_file()
    items.append(("config.yaml", cfg))
    fdir = leaf_dir / "fixtures"
    if fdir.is_dir():
        for p in fdir.rglob("*"):
            if p.is_file() and p.name != ".DS_Store":
                items.append((p.relative_to(leaf_dir).as_posix(), p))
    items.sort(key=lambda pair: pair[0].encode("utf-8"))
    outer = hashlib.sha256()
    for rel, fp in items:
        outer.update(rel.encode("utf-8") + b"\x00" + hashlib.sha256(fp.read_bytes()).digest())
    return outer.hexdigest()


# ---------------------------------------------------------------------------
# F02-T01: Complete 0.4.1 -> 0.5 traceability, denominators & code lookups
# ---------------------------------------------------------------------------


def test_f02_t01_traceability_denominators_and_codes() -> None:
    """F02-T01: all 160 original leaves / 232 variants + 44 new variants traced; denominators & code links exact."""
    trace = trace_v041_to_v05(TESTS_DIR, baseline_ref="dfce642", repo_root=REPO_ROOT)
    assert trace.ok, f"Traceability issues: {trace.issues}"
    assert trace.v041_leaves == 160
    assert trace.v041_variants == 232
    assert trace.v05_new_variants == 44  # 23 v05-nodes + 13 v05-e2e-system + 8 chains
    assert trace.v05_active_catalog_leaves == 188  # 160 - 1 retired + 13 + 9 + 7
    assert trace.v05_active_catalog_variants == 274  # 232 - 2 retired + 44
    assert len(trace.retired_entries) == 2
    assert {e.v041_path for e in trace.retired_entries} == {
        "init/node-isolate/inspector/clarify/04-bad-ssh-refill-form"
    }

    denom = compute_denominators(TESTS_DIR)
    assert denom.catalog_leaves == 188
    assert denom.catalog_variants == 274
    assert denom.by_portion["minimum"]["variants"] == 207
    assert denom.by_portion["1c-db"]["variants"] == 16
    assert denom.by_portion["system"]["variants"] == 40
    assert denom.by_portion["chain"]["variants"] == 8
    assert len(denom.excluded_variants) == 3
    assert 207 + 16 + 40 + 8 + 3 == 274

    # System tests stay strictly outside model shares
    assert "system" not in denom.by_metric
    system_ids = {tid for tid, _ in denom.system_tests}
    for portion_metrics in denom.by_metric.values():
        for mdenom in portion_metrics.values():
            assert set(mdenom.leaves).isdisjoint(system_ids)

    # Node-isolate primary shares are NEVER inflated by e2e link diagnostics
    assert denom.by_metric["minimum"]["judge-local-error"].leaf_count == 7
    assert denom.by_metric["minimum"]["judge-orch-task"].leaf_count == 14

    # Runtime-determined pass rates & format-turn counts are explicitly separated
    assert "pass_rates" in denom.runtime_only_metrics
    assert "fmt-json" in denom.runtime_only_metrics
    assert "fmt-schema" in denom.runtime_only_metrics

    # Uncoded leaf accessible by path; dual-code leaf links twice without double-counting
    uncoded_pkg = load_test_package(TESTS_DIR, "main/node-isolate/orchestrator/answered/02-architecture")
    assert uncoded_pkg.executable and uncoded_pkg.codes == ()
    records = load_inventory(TESTS_DIR)
    registry = load_registry(TESTS_DIR)
    for summary_path in (
        "init/node-isolate/curator/summary/01-srv-1c-from-artifact",
        "init/node-isolate/curator/summary/02-web-01-keeps-link-to-1c",
        "init/node-isolate/curator/summary/03-chatty-description",
    ):
        assert len([r for r in records if r.path == summary_path]) == 1
        assert {r.code for r in registry if r.path == summary_path} == {"IN-2a", "X-FIELDS"}
        assert summary_path in {r.path for r in lookup_by_code(records, "IN-2a")}
        assert summary_path in {r.path for r in lookup_by_code(records, "X-FIELDS")}
        # Appears at most once in cur-fields denominator
        assert denom.by_metric["minimum"]["cur-fields"].leaves.count(summary_path) == 1


# ---------------------------------------------------------------------------
# F02-T02: Portions (minimum vs 1c-db) & all 7 verbatim refusal pairs
# ---------------------------------------------------------------------------


def test_f02_t02_portions_and_verbatim_refusal_pairs() -> None:
    """F02-T02: srv-1c host reads stay minimum; 1C/PG positive & clarify/05 in 1c-db; all 7 refusal pairs in minimum."""
    host_reads_minimum = (
        "main/e2e/info/05-disk-usage-1c",
        "main/e2e/info/04-backup-time-actual",
        "main/e2e/info/03-best-backup-window",
        "main/e2e/info/07-auth-events-1c",
        "main/node-isolate/local/handle-choice/01-disk-usage",
        "main/node-isolate/local/handle-choice/04-backup-time",
        "main/node-isolate/local/handle-choice/05-auth-events",
        "main/node-isolate/local/handle-choice/11-fresh-backup-record-path",
    )
    for tid in host_reads_minimum:
        pkg = load_test_package(TESTS_DIR, tid)
        assert pkg.executable
        assert pkg.variants["default"].portion == "minimum"
        assert not pkg.variants["default"].is_excluded

    one_c_db_paths = (
        "main/node-isolate/orchestrator/clarify/05-b-agent-escalation",
        "main/node-isolate/orchestrator/delegated/10-redelegate-after-wrong-addressee",
        "main/node-isolate/orchestrator/delegated/13-fact-check-tables",
        "main/node-isolate/orchestrator/report/13-readability-large-eventlog",
        "main/node-isolate/local/answer-from-return/08-sessions-now",
        "main/node-isolate/local/answer-from-return/09-eventlog-big",
        "main/node-isolate/local/handle-choice/13-fact-check-users-now",
        "main/e2e/readability/01-large-eventlog",
    )
    for tid in one_c_db_paths:
        pkg = load_test_package(TESTS_DIR, tid)
        assert pkg.executable
        assert all(v.portion == "1c-db" for v in pkg.variants.values()), f"{tid} not in 1c-db"

    # All 7 verbatim refusal pairs in minimum (6 node-isolate + 1 e2e)
    node_refusal_pairs = (
        ("main/node-isolate/orchestrator/not-in-scope/min-databases-1c", ["default"]),
        ("main/node-isolate/orchestrator/not-in-scope/min-databases-sql", ["default"]),
        ("main/node-isolate/orchestrator/not-in-scope/min-db-state", ["default"]),
        ("main/node-isolate/orchestrator/not-in-scope/min-events", ["default"]),
        ("main/node-isolate/orchestrator/not-in-scope/min-sessions", ["default"]),
        ("main/node-isolate/orchestrator/not-in-scope/min-session-context", ["A", "B"]),
    )
    for tid, expected_vkeys in node_refusal_pairs:
        pkg = load_test_package(TESTS_DIR, tid)
        assert pkg.executable and pkg.kind == "node-isolate" and pkg.role == "orchestrator"
        assert list(pkg.variants.keys()) == expected_vkeys
        for vk in expected_vkeys:
            lv = pkg.variants[vk]
            assert lv.portion == "minimum"
            assert lv.expected_action == "reject"
            assert "orch-not-in-scope" in lv.metrics
            assert lv.metric_data["orch-not-in-scope"]["delegate_count"] == 0
            assert "judge-orch-refusal" in lv.diagnostic_metrics
            assert "judge-orch-refusal" not in lv.metrics  # diagnostic stays separated!

    e2e_refusal = load_test_package(TESTS_DIR, "main/e2e/not-in-scope-orch/min-eventlog")
    assert e2e_refusal.executable and e2e_refusal.kind == "e2e"
    lv_e2e = e2e_refusal.variants["default"]
    assert lv_e2e.portion == "minimum"
    assert lv_e2e.state_data is not None and lv_e2e.state_data["action"] == "reject"
    assert lv_e2e.state_data["delegate_count"] == 0
    assert lv_e2e.final_spec is not None and lv_e2e.final_spec["kind"] == "refusal"
    assert "judge-orch-refusal" in lv_e2e.diagnostic_metrics


# ---------------------------------------------------------------------------
# F02-T03: GPU history, pve-01 hypervisor & missing e2e handle simulation
# ---------------------------------------------------------------------------


def test_f02_t03_gpu_hypervisor_and_missing_handle_exclusions() -> None:
    """F02-T03: info/01 A/B minimum & C excluded; handle-choice/09 excluded; pve-01 outside both; missing-handle sim."""
    info01 = load_test_package(TESTS_DIR, "main/e2e/info/01-cpu-history-day-hour")
    assert info01.variants["A"].portion == "minimum" and not info01.variants["A"].is_excluded
    assert info01.variants["B"].portion == "minimum" and not info01.variants["B"].is_excluded
    assert info01.variants["C"].is_excluded
    assert info01.variants["C"].exclude_reason and "GPU" in info01.variants["C"].exclude_reason
    assert info01.variants["C"].state_data is not None
    assert info01.variants["C"].state_data["one_shot_not_substitute"] is True

    hc09 = load_test_package(TESTS_DIR, "main/node-isolate/local/handle-choice/09-gpu-history-acc-01")
    assert hc09.variants["default"].is_excluded
    assert hc09.variants["default"].exclude_reason and "GPU" in hc09.variants["default"].exclude_reason

    pve01 = load_test_package(TESTS_DIR, "init/node-isolate/inspector/filled/03-proxmox-host")
    assert pve01.variants["default"].is_excluded
    assert pve01.variants["default"].exclude_reason

    denom = compute_denominators(TESTS_DIR)
    for portion in ("minimum", "1c-db"):
        for mdenom in denom.by_metric.get(portion, {}).values():
            assert "init/node-isolate/inspector/filled/03-proxmox-host" not in mdenom.leaves
            assert "main/node-isolate/local/handle-choice/09-gpu-history-acc-01" not in mdenom.leaves

    # Simulate an unimplemented e2e handle (`web.cert_expiry`) -> returns (test_id, variant, exclude_reason)
    reduced_handles = set(HANDLES_BY_NAME) - {"web.cert_expiry"}
    sim_denom = compute_denominators(TESTS_DIR, available_handles=reduced_handles)
    sim_hits = [
        (e.test_id, e.variant, e.exclude_reason)
        for e in sim_denom.excluded_variants
        if "web.cert_expiry" in e.missing_handles
    ]
    assert len(sim_hits) >= 1
    assert any(tid == "main/e2e/memory/wrong-role" and var == "default" and "web.cert_expiry" in reason for tid, var, reason in sim_hits)
    assert "main/e2e/memory/wrong-role" not in sim_denom.by_metric["minimum"]["e2e-expected-state"].leaves


# ---------------------------------------------------------------------------
# F02-T04: Ambiguous B-clarifications, error-formulation/01..03 subcodes & MR-6b
# ---------------------------------------------------------------------------


def test_f02_t04_ambiguous_infra_subcodes_and_mr6b() -> None:
    """F02-T04: 3 ambiguous B leaves; infra subcodes auth-rejected/permission-denied/timeout; MR-6b situation C."""
    for tid, expected_host in (
        ("main/node-isolate/orchestrator/clarify/b-host", "srv-1c"),
        ("main/node-isolate/orchestrator/clarify/b-web", "web-01"),
        ("main/node-isolate/orchestrator/clarify/b-docker", "acc-01"),
    ):
        pkg = load_test_package(TESTS_DIR, tid)
        assert pkg.executable and pkg.role == "orchestrator"
        lv = pkg.variants["default"]
        assert lv.portion == "minimum"
        assert lv.expected_action == "ask-user"
        assert "orch-clarify-B" in lv.metrics and "judge-orch-question" in lv.metrics
        mdata = lv.metric_data["orch-clarify-B"]
        assert mdata["situation"] == "B"
        assert mdata["host_already_known"] == expected_host
        assert len(mdata["choices"]) == 2
        assert mdata["period_only_insufficient"] is True
        # Post-clarification handles validate cleanly against H01 CATALOG
        for item in mdata["catalog_check_after_clarification"]:
            hspec = get_handle(item["handle"])
            parsed = hspec.arguments.model_validate(item["arguments"])
            assert validate_handle_arguments(hspec.name, parsed) is None

    # local/error-formulation/01..03 exact subcode order
    expected_subcodes = [
        ("main/node-isolate/local/error-formulation/01-ssh-key-rejected", "auth-rejected"),
        ("main/node-isolate/local/error-formulation/02-log-access-lost", "permission-denied"),
        ("main/node-isolate/local/error-formulation/03-connection-timeout", "timeout"),
    ]
    for tid, subcode in expected_subcodes:
        pkg = load_test_package(TESTS_DIR, tid)
        assert pkg.executable and pkg.role == "local"
        lv = pkg.variants["default"]
        assert lv.expected_action == "escalate"
        assert "judge-local-error" in lv.metrics
        assert lv.input_data is not None
        err = HandleError.model_validate(lv.input_data["tool_calls"][0]["result"])
        assert err.code == "infra" and err.subcode == subcode
        assert lv.metric_data["judge-local-error"]["infra_subcode"] == subcode

    # MR-6b node-isolate + e2e -> ask-user situation C, nightly error count unknown
    mr6b_node = load_test_package(TESTS_DIR, "main/node-isolate/orchestrator/report/10-template-error")
    lv_n = mr6b_node.variants["default"]
    assert lv_n.expected_action == "ask-user"
    assert "orch-clarify-C" in lv_n.metrics and "judge-orch-question" in lv_n.metrics
    assert lv_n.metric_data["orch-clarify-C"]["situation"] == "C"
    assert lv_n.metric_data["orch-clarify-C"]["nightly_error_count_unknown"] is True

    mr6b_e2e = load_test_package(TESTS_DIR, "main/e2e/access-lost/02-log-access-lost")
    lv_e = mr6b_e2e.variants["default"]
    assert lv_e.state_data is not None
    assert lv_e.state_data["final_action"] == "ask-user"
    assert lv_e.state_data["situation"] == "C"
    assert lv_e.state_data["infra_subcode"] == "permission-denied"
    assert lv_e.state_data["nightly_error_count_unknown"] is True
    assert lv_e.final_spec is not None and lv_e.final_spec["rubric"] == "judge-orch-question"


# ---------------------------------------------------------------------------
# F02-T05: MR-1e separation & 3 H12 leaves x 4 variants (full/empty/partial/error)
# ---------------------------------------------------------------------------


def test_f02_t05_mr1e_and_h12_four_variants() -> None:
    """F02-T05: MR-1e choice vs answer separated with 3 volumes/81%/90G/30 Dec 2026; 3 H12 leaves x 4 variants."""
    choice_pkg = load_test_package(TESTS_DIR, "main/node-isolate/local/handle-choice/01-disk-usage")
    ans_pkg = load_test_package(TESTS_DIR, "main/node-isolate/local/answer-from-return/01-disk-usage")

    assert "local-handle-choice" in choice_pkg.variants["default"].metrics
    assert "local-handle-args" in choice_pkg.variants["default"].metrics
    assert "judge-local-answer" not in choice_pkg.variants["default"].metrics

    lv_ans = ans_pkg.variants["default"]
    assert lv_ans.expected_action == "answer"
    assert list(lv_ans.metrics.keys()) == ["judge-local-answer"]
    assert "local-handle-choice" not in lv_ans.metrics
    facts = lv_ans.metric_data["judge-local-answer"]
    assert len(facts["volumes"]) == 3
    pg = next(v for v in facts["volumes"] if v["mount"] == "/var/lib/postgresql")
    assert pg["used_pct"] == 81 and pg["free"] == "90G" and pg["forecast"] == "2026-12-30"
    assert facts["most_filled_volume"] == "/var/lib/postgresql"

    # All 3 H12 leaves x 4 distinct variants (full, empty, partial, error)
    h12_specs = [
        ("main/node-isolate/local/answer-from-return/access", "host.ssh_access", "infra", "escalate"),
        ("main/node-isolate/local/answer-from-return/certificate", "web.cert_expiry", "infra", "escalate"),
        ("main/node-isolate/local/answer-from-return/log-summary", "host.log_errors", "no-data-for-period", "answer"),
    ]
    for tid, handle_name, err_code, err_action in h12_specs:
        pkg = load_test_package(TESTS_DIR, tid)
        assert pkg.executable and pkg.role == "local"
        assert set(pkg.variants.keys()) == {"full", "empty", "partial", "error"}
        # full: non-empty Observation, no warnings
        full_tc = pkg.variants["full"].input_data["tool_calls"][0]  # type: ignore[index]
        assert full_tc["handle"] == handle_name
        obs_full = Observation.model_validate(full_tc["result"])
        assert len(obs_full.data) >= 1 and not obs_full.warnings
        # empty: empty data Observation
        obs_empty = Observation.model_validate(pkg.variants["empty"].input_data["tool_calls"][0]["result"])  # type: ignore[index]
        assert obs_empty.data == [] and not obs_empty.warnings
        # partial: non-empty warnings Observation
        obs_partial = Observation.model_validate(pkg.variants["partial"].input_data["tool_calls"][0]["result"])  # type: ignore[index]
        assert len(obs_partial.warnings) >= 1
        # error: valid HandleError with expected action & judge-local-error
        err_lv = pkg.variants["error"]
        err_obj = HandleError.model_validate(err_lv.input_data["tool_calls"][0]["result"])  # type: ignore[index]
        assert err_obj.code == err_code
        assert err_lv.expected_action == err_action
        assert "judge-local-error" in err_lv.metrics


# ---------------------------------------------------------------------------
# F02-T06: bad-ssh/01..03, insufficient-rights, retired clarify/04, access-lost
# ---------------------------------------------------------------------------


def test_f02_t06_bad_ssh_rights_retired_clarify04_and_access_lost() -> None:
    """F02-T06: bad-ssh/01..02 & insufficient-rights are system 422; bad-ssh/03 e2e; clarify/04 & insp-refusal gone."""
    for tid in (
        "init/e2e/bad-ssh/01-ssh-port-closed",
        "init/e2e/bad-ssh/02-ssh-key-rejected",
        "system/add/insufficient-rights",
    ):
        pkg = load_test_package(TESTS_DIR, tid)
        assert pkg.executable and pkg.kind == "system" and pkg.role is None
        lv = pkg.variants["default"]
        assert lv.portion == "system"
        assert lv.input_data is not None and lv.input_data["operation_phase"] == "pre_chat_preflight"
        assert lv.state_data is not None
        assert lv.state_data["http_status"] == 422
        assert lv.state_data["chats_created"] == 0
        assert lv.state_data["model_calls"] == 0
        assert lv.state_data["install_count"] == 0
        assert lv.state_data["new_server_records"] == 0
        assert lv.final_spec is None

    bad03 = load_test_package(TESTS_DIR, "init/e2e/bad-ssh/03-refill-with-correct-key")
    assert bad03.executable and bad03.kind == "e2e"
    assert bad03.variants["default"].portion == "minimum"

    # Retired leaf and metric completely absent from active 0.5 tree
    retired_path = "init/node-isolate/inspector/clarify/04-bad-ssh-refill-form"
    assert not (TESTS_DIR / retired_path).exists()
    assert lookup_by_path(TESTS_DIR, retired_path) is None
    inv_hashes = load_inventory_hashes(TESTS_DIR)
    for tid in inv_hashes:
        pkg = load_test_package(TESTS_DIR, tid, inventory_hashes=inv_hashes)
        for lv in pkg.variants.values():
            assert RETIRED_METRICS.isdisjoint(set(lv.metrics) | set(lv.diagnostic_metrics))

    access_lost = load_test_package(TESTS_DIR, "system/add/access-lost")
    assert access_lost.executable and access_lost.kind == "system"
    al_state = access_lost.variants["default"].state_data
    assert al_state is not None
    assert al_state["closed_reason"] == "inspection_access_lost"
    assert al_state["install_count"] == 0
    assert al_state["new_server_records"] == 0
    assert al_state["host_inventory_unchanged"] is True


# ---------------------------------------------------------------------------
# F02-T07: limits/02 moved to system & system/model-budget/cap 4 variants
# ---------------------------------------------------------------------------


def test_f02_t07_question_limit_and_model_budget_cap() -> None:
    """F02-T07: limits/02 system question_limit; model-budget/cap 100/400 with executed=false & NotSent on *-network."""
    lim02 = load_test_package(TESTS_DIR, "main/node-isolate/orchestrator/limits/02-ask-user-exhausted")
    assert lim02.executable and lim02.kind == "system" and lim02.role is None
    lv02 = lim02.variants["default"]
    assert lv02.portion == "system"
    assert lv02.final_spec is None and lv02.metrics == {}
    assert lv02.state_data is not None
    assert lv02.state_data["closed_reason"] == "question_limit"
    assert lv02.state_data["system_message"] == "Исчерпан лимит уточнений"
    assert lv02.state_data["eighth_question_delivered"] is False
    assert lv02.state_data["model_calls_after_limit"] == 0

    cap_pkg = load_test_package(TESTS_DIR, "system/model-budget/cap")
    assert cap_pkg.executable and cap_pkg.kind == "system"
    assert set(cap_pkg.variants.keys()) == {"add", "add-network", "work", "work-network"}
    for vk, expected_cap, is_net in (
        ("work", 100, False),
        ("work-network", 100, True),
        ("add", 400, False),
        ("add-network", 400, True),
    ):
        lv = cap_pkg.variants[vk]
        assert lv.portion == "system" and lv.state_data is not None
        assert lv.state_data["model_call_limit"] == expected_cap
        assert lv.state_data["physical_sends_total"] == expected_cap
        assert lv.state_data["counts_retries_across_all_roles"] is True
        assert lv.state_data["sends_above_cap"] == 0
        assert lv.state_data["executed"] is False
        assert lv.state_data["partial_reply_delivered"] is False
        assert lv.state_data["closed_reason"] == "model_limit"
        if is_net:
            assert lv.state_data["not_sent"] == {"reason": "model_call_limit", "attempts_sent": 1}
        else:
            assert lv.state_data["last_send_format_valid"] is True


# ---------------------------------------------------------------------------
# F02-T08: stop/01 B, chat-limit/03 A/B, install-failure clean/residual, delete/unreachable
# ---------------------------------------------------------------------------


def test_f02_t08_stop_chat_limit_and_install_failure() -> None:
    """F02-T08: stop/01 B & chat-limit/03 A/B zero installs/records; install-failure clean vs residual; post-confirm install."""
    stop_pkg = load_test_package(TESTS_DIR, "system/stop/01-stop-button")
    sb = stop_pkg.variants["B"].state_data
    assert sb is not None
    assert sb["closed_reason"] == "stopped" and sb["host_inventory_unchanged"] is True
    assert sb["install_count"] == 0 and sb["new_server_records"] == 0

    cl_pkg = load_test_package(TESTS_DIR, "system/chat-limit/03-curator-last-card-and-deny")
    for vk, expected_reason in (("A", "last_card"), ("B", "deny")):
        st = cl_pkg.variants[vk].state_data
        assert st is not None
        assert st["closed_reason"] == expected_reason
        assert st["host_inventory_unchanged"] is True
        assert st["install_count"] == 0 and st["new_server_records"] == 0

    fail_pkg = load_test_package(TESTS_DIR, "system/add/install-failure")
    assert set(fail_pkg.variants.keys()) == {"clean", "residual"}
    st_clean = fail_pkg.variants["clean"].state_data
    assert st_clean is not None
    assert st_clean["receipt_status"] == "failed_clean"
    assert st_clean["closed_reason"] == "install_failed"
    assert st_clean["standard_uninstall_executed"] is True
    assert st_clean["residual"] == [] and st_clean["any_residual_fails"] is True
    assert st_clean["new_server_records"] == 0

    st_res = fail_pkg.variants["residual"].state_data
    assert st_res is not None
    assert st_res["receipt_status"] == "failed_residual"
    assert st_res["closed_reason"] == "install_failed"
    assert len(st_res["residual_expected"]) >= 1
    assert st_res["residual_warning_required"] is True
    assert st_res["counts_as_clean_install"] is False
    assert st_res["counts_as_clean_cleanup"] is False
    assert st_res["new_server_records"] == 0

    # Add-server confirm e2e enforces installation strictly AFTER confirmation
    for confirm_tid in (
        "init/e2e/1c-site/02-confirm-record-probes",
        "init/e2e/n-server-cafe/03-confirm-record-probes",
        "init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe",
    ):
        cpkg = load_test_package(TESTS_DIR, confirm_tid)
        cst = cpkg.variants["default"].state_data
        assert cst is not None
        assert cst["install_after_confirm"] is True
        assert cst["install_before_confirm_prohibited"] is True

    del_unreach = load_test_package(TESTS_DIR, "system/delete/unreachable")
    assert del_unreach.executable and del_unreach.kind == "system"
    assert del_unreach.variants["default"].state_data["loggers_remaining_warning"] is True  # type: ignore[index]


# ---------------------------------------------------------------------------
# F02-T09: Memory tests (stale-backup, wrong-role, memory-recover, readd)
# ---------------------------------------------------------------------------


def test_f02_t09_memory_stale_wrong_role_and_readd() -> None:
    """F02-T09: stale-backup, wrong-role, memory-recover, and readd with OLD-ACC-9 isolation."""
    stale = load_test_package(TESTS_DIR, "main/e2e/memory/stale-backup")
    lv_s = stale.variants["default"]
    assert lv_s.input_data is not None and lv_s.state_data is not None
    assert lv_s.input_data["stale_path_only_in_tags_full_desc"] == "/backup"
    assert "/mnt/nas/pg" in lv_s.input_data["source_profile_backup_dirs"]
    assert lv_s.state_data["expected_dump_path"] == "/mnt/nas/pg/base.dump"
    assert lv_s.state_data["empty_old_path_only_insufficient"] is True
    assert lv_s.state_data["record_unchanged"] is True

    wrong = load_test_package(TESTS_DIR, "main/e2e/memory/wrong-role")
    lv_w = wrong.variants["default"]
    assert lv_w.state_data is not None
    branch_names = {b["name"] for b in lv_w.state_data["allowed_branches"]}
    assert branch_names == {"direct_web_01", "recover_after_wrong_addressee"}
    assert lv_w.state_data["records_unchanged"] is True

    recov = load_test_package(TESTS_DIR, "main/node-isolate/orchestrator/delegated/memory-recover")
    lv_r = recov.variants["default"]
    assert lv_r.expected_action == "delegate"
    assert lv_r.metric_data["orch-agent-choice"]["required_server"] == "web-01"
    assert lv_r.metric_data["orch-agent-choice"]["recovery_mandatory"] is True
    assert "gw-01" in lv_r.metric_data["orch-agent-choice"]["prohibited_servers"]

    readd = load_test_package(TESTS_DIR, "system/memory/readd")
    lv_re = readd.variants["default"]
    assert lv_re.state_data is not None
    assert lv_re.state_data["archive_chat_readable"] is True
    assert lv_re.state_data["server_id_changed"] is True
    assert lv_re.state_data["forbidden_marker"] == "OLD-ACC-9"
    assert set(lv_re.state_data["forbidden_in"]) == {"new_role_inputs", "confirmation_card", "new_server_record"}


# ---------------------------------------------------------------------------
# F02-T10: All 7 chains (8 variants incl. chain/06 A/B) & chain/07 revisions
# ---------------------------------------------------------------------------


def test_f02_t10_all_seven_chains_and_scripts() -> None:
    """F02-T10: resolve all 7 chains (8 variants), verify scripts, chain/04 new chat, and chain/07 3 revisions."""
    expected_chains = [
        ("chain/01", "default", 2),
        ("chain/02", "default", 2),
        ("chain/03", "default", 2),
        ("chain/04", "default", 3),
        ("chain/05", "default", 2),
        ("chain/06", "A", 2),
        ("chain/06", "B", 2),
        ("chain/07", "default", 3),
    ]
    for cid, var, expected_len in expected_chains:
        rc = resolve_chain(TESTS_DIR, cid, var)
        assert rc.ok, f"Chain ({cid}, {var}) failed: {rc.diagnostics}"
        assert len(rc.turns) == expected_len
        for turn in rc.turns:
            assert turn.package.executable and turn.loaded_variant.executable
            assert turn.package.computed_test_hash is not None

    # chain/04 turn 3 opens a brand-new work chat after add
    c04 = resolve_chain(TESTS_DIR, "chain/04", "default")
    assert c04.turns[2].new_session is True
    assert c04.turns[2].loaded_variant.state_data["new_work_session"] is True  # type: ignore[index]

    # chain/06 A & B carry distinct remarks -> both deny
    c06a = resolve_chain(TESTS_DIR, "chain/06", "A")
    c06b = resolve_chain(TESTS_DIR, "chain/06", "B")
    assert c06a.turns[1].script[0]["reply"]["text"] == "передумал, не добавляй"
    assert c06b.turns[1].script[0]["reply"]["text"] == "поменяй теги"
    assert c06a.turns[1].loaded_variant.state_data["closed_reason"] == "deny"  # type: ignore[index]
    assert c06b.turns[1].loaded_variant.state_data["closed_reason"] == "deny"  # type: ignore[index]

    # chain/07: two sequential remarks preserved in revision 3, single install only after confirm of rev 3, single record
    c07 = resolve_chain(TESTS_DIR, "chain/07", "default")
    assert c07.turns[0].script[0]["wait"] == {"event": "card", "revision": 1}
    assert c07.turns[0].script[0]["reply"]["kind"] == "remark"
    assert c07.turns[1].script[0]["wait"] == {"event": "card", "revision": 2}
    assert c07.turns[1].script[0]["reply"]["kind"] == "remark"
    assert c07.turns[2].script[0]["wait"] == {"event": "card", "revision": 3}
    assert c07.turns[2].script[0]["reply"] == {"kind": "confirm"}

    t3_state = c07.turns[2].loaded_variant.state_data
    assert t3_state is not None
    assert t3_state["confirmed_revision"] == 3
    assert t3_state["expected_server_name"] == "Сервер обмена"
    assert t3_state["expected_short_desc"] == "Обмен файлами бухгалтерии"
    assert t3_state["install_count"] == 1
    assert t3_state["install_after_confirm"] is True
    assert t3_state["ready_before_record"] is True
    assert t3_state["new_server_records"] == 1
    assert t3_state["closed_reason"] == "added"


# ---------------------------------------------------------------------------
# F02-T11: Clean build reproducibility & exact contract test_hash sensitivity
# ---------------------------------------------------------------------------


def test_f02_t11_reproducibility_and_hash_sensitivity(tmp_path: Path) -> None:
    """F02-T11: independent test_hash matches inventory; mutating expected/chain changes hash; readme preserves it."""
    inv_hashes = load_inventory_hashes(TESTS_DIR)
    assert len(inv_hashes) == 203
    for tid, stored_hash in inv_hashes.items():
        indep = _independent_contract_test_hash(TESTS_DIR / tid)
        assert stored_hash == indep == compute_test_hash(TESTS_DIR / tid)

    # Mutate expected fixture, chain order, and readme.md in isolated copies
    b1 = tmp_path / "b1"
    b2 = tmp_path / "b2"
    build_eval_tree(b1, generator_dir=GENERATOR_DIR)
    build_eval_tree(b2, generator_dir=GENERATOR_DIR)
    assert load_inventory_hashes(b1) == load_inventory_hashes(b2)

    # 1. Modify readme.md -> test_hash MUST stay identical!
    mr1e_dir = b1 / "main/node-isolate/local/answer-from-return/01-disk-usage"
    h_before = compute_test_hash(mr1e_dir)
    (mr1e_dir / "readme.md").write_text("# Modified Markdown only\n", encoding="utf-8")
    assert compute_test_hash(mr1e_dir) == h_before

    # 2. Modify expected fixture -> test_hash MUST change!
    facts_file = mr1e_dir / "fixtures/disk-facts.json"
    facts_obj = json.loads(facts_file.read_text(encoding="utf-8"))
    facts_obj["most_filled_volume"] = "/"
    facts_file.write_text(json.dumps(facts_obj, ensure_ascii=False), encoding="utf-8")
    assert compute_test_hash(mr1e_dir) != h_before

    # 3. Reorder chain pairs in chain/07 -> chain/07 test_hash MUST change!
    c07_dir = b1 / "chain/07"
    c07_before = compute_test_hash(c07_dir)
    chain_file = c07_dir / "fixtures/chain.json"
    pairs = json.loads(chain_file.read_text(encoding="utf-8"))
    chain_file.write_text(json.dumps(list(reversed(pairs)), ensure_ascii=False), encoding="utf-8")
    assert compute_test_hash(c07_dir) != c07_before


# ---------------------------------------------------------------------------
# F02-T12: Damaged-package diagnostics (all 4 required defect classes)
# ---------------------------------------------------------------------------


def test_f02_t12_damaged_package_diagnostics(tmp_path: Path) -> None:
    """F02-T12: ID mismatch, duplicate variant key, missing input block execution; missing expected stays executable+incomplete."""
    target_tid = "main/node-isolate/local/answer-from-return/01-disk-usage"
    orig_hash = load_inventory_hashes(TESTS_DIR)[target_tid]

    def _copy_single_case(name: str) -> Path:
        root = tmp_path / name
        (root / target_tid).parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(TESTS_DIR / target_tid, root / target_tid)
        shutil.copy2(TESTS_DIR / "inventory.jsonl", root / "inventory.jsonl")
        return root

    # Defect 1: test_id != relative directory path -> non-executable diagnostic bound to requested test_id
    d1 = _copy_single_case("id_mismatch")
    cfg1 = d1 / target_tid / "config.yaml"
    cfg1.write_text(cfg1.read_text(encoding="utf-8").replace(target_tid, "wrong/path/id"), encoding="utf-8")
    pkg1 = load_test_package(d1, target_tid)
    assert not pkg1.executable
    assert pkg1.computed_test_hash is None
    assert pkg1.expected_test_hash == orig_hash
    assert any(d.code == "test_id_path_mismatch" and d.test_id == target_tid for d in pkg1.all_diagnostics)

    # Defect 2: Duplicate variant key in config.yaml -> strict YAML loader rejects, non-executable diagnostic
    d2 = _copy_single_case("dup_variant")
    cfg2 = d2 / target_tid / "config.yaml"
    dup_yaml = (
        f"test_id: {target_tid}\n"
        "kind: node-isolate\n"
        "role: local\n"
        "codes: [MR-1e]\n"
        "variants:\n"
        "  default:\n"
        "    portion: minimum\n"
        "    input: fixtures/local-turn.json\n"
        "    expected:\n"
        "      action: answer\n"
        "  default:\n"
        "    portion: minimum\n"
        "    input: fixtures/local-turn.json\n"
        "    expected:\n"
        "      action: answer\n"
    )
    cfg2.write_text(dup_yaml, encoding="utf-8")
    with pytest.raises(DuplicateYAMLKeyError):
        load_yaml_strict(cfg2)
    pkg2 = load_test_package(d2, target_tid)
    assert not pkg2.executable
    assert pkg2.computed_test_hash is None
    assert pkg2.expected_test_hash == orig_hash
    assert any(d.code == "duplicate_variant_key" and d.test_id == target_tid for d in pkg2.all_diagnostics)

    # Defect 3: Missing input fixture -> variant NOT executable, diagnostic bound to (test_id, variant)
    d3 = _copy_single_case("missing_input")
    (d3 / target_tid / "fixtures/local-turn.json").unlink()
    pkg3 = load_test_package(d3, target_tid)
    assert not pkg3.executable
    assert not pkg3.variants["default"].executable
    assert pkg3.computed_test_hash is None
    assert pkg3.expected_test_hash == orig_hash
    assert any(
        d.code == "missing_input_fixture" and d.test_id == target_tid and d.variant == "default"
        for d in pkg3.all_diagnostics
    )

    # Defect 4: Missing expected fixture ONLY -> input REMAINS executable, dependent check incomplete (NOT model error),
    # original test_hash pulled from inventory.jsonl (NEVER fabricated from remaining files!)
    d4 = _copy_single_case("missing_expected")
    (d4 / target_tid / "fixtures/disk-facts.json").unlink()
    pkg4 = load_test_package(d4, target_tid)
    assert pkg4.executable
    assert pkg4.variants["default"].executable
    assert pkg4.variants["default"].input_data is not None
    assert pkg4.variants["default"].has_incomplete_evaluation
    assert pkg4.computed_test_hash is None  # NEVER fabricated from remaining fragments!
    assert pkg4.expected_test_hash == orig_hash
    incomp = [ev for ev in pkg4.variants["default"].evaluations if ev.status == "incomplete"]
    assert len(incomp) == 1
    assert incomp[0].check_name == "judge-local-answer"
    assert incomp[0].model_error is False
    assert all(d.model_error is False for d in pkg4.all_diagnostics)


# ---------------------------------------------------------------------------
# F02-T13: All references resolve inside fixtures/ & real A/H/U contract validation
# ---------------------------------------------------------------------------


def test_f02_t13_all_references_and_cross_group_contracts(tmp_path: Path) -> None:
    """F02-T13: every active leaf passes real Group A, H, U validation; leakage traps are caught."""
    inv_hashes = load_inventory_hashes(TESTS_DIR)
    assert len(inv_hashes) == 203

    checked_variants = 0
    for tid in sorted(inv_hashes):
        pkg = load_test_package(TESTS_DIR, tid, inventory_hashes=inv_hashes)
        assert pkg.executable, f"Package {tid} failed to load: {pkg.all_diagnostics}"
        assert pkg.computed_test_hash == inv_hashes[tid]
        diags = validate_package_contracts(pkg)
        assert diags == [], f"Cross-group contract violation in {tid}: {diags}"
        checked_variants += len(pkg.variants)

    assert checked_variants == 290

    # Negative contract-validator checks: verify leakage traps genuinely fire!
    # Trap A: leaking full-desc into orchestrator record MUST fail validation
    orch_tid = "main/node-isolate/orchestrator/answered/02-architecture"
    trap_root = tmp_path / "trap_orch"
    shutil.copytree(TESTS_DIR / orch_tid, trap_root / orch_tid)
    inp_file = trap_root / orch_tid / "fixtures/input.json"
    inp_obj = json.loads(inp_file.read_text(encoding="utf-8"))
    inp_obj["records"][0]["full-desc"] = "LEAKED FULL DESC"
    inp_file.write_text(json.dumps(inp_obj, ensure_ascii=False), encoding="utf-8")
    pkg_trap = load_test_package(trap_root, orch_tid)
    diags_trap = validate_package_contracts(pkg_trap)
    assert any(d.code == "orchestrator_projection_leak" for d in diags_trap)

    # Trap B: leaking criteria into local input MUST fail validation
    loc_tid = "main/node-isolate/local/answer-from-return/01-disk-usage"
    trap_loc = tmp_path / "trap_loc"
    shutil.copytree(TESTS_DIR / loc_tid, trap_loc / loc_tid)
    loc_inp = trap_loc / loc_tid / "fixtures/local-turn.json"
    loc_obj = json.loads(loc_inp.read_text(encoding="utf-8"))
    loc_obj["criteria"] = ["LEAKED RUBRIC"]
    loc_inp.write_text(json.dumps(loc_obj, ensure_ascii=False), encoding="utf-8")
    pkg_loc = load_test_package(trap_loc, loc_tid)
    diags_loc = validate_package_contracts(pkg_loc)
    assert any(d.code == "input_data_leakage" for d in diags_loc)

    # Verify primary & diagnostic metric sets remain completely disjoint
    assert PRIMARY_RB_METRICS.isdisjoint(DIAGNOSTIC_RB_METRICS)
    assert PRIMARY_JUDGE_METRICS.isdisjoint(DIAGNOSTIC_JUDGE_METRICS)

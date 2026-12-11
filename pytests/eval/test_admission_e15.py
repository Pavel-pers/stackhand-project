"""E15 baseline admission gate tests covering F06-T20, F06-T21, hard system-failure blocking,
judge-spot-check.md rendering, secret guards, and CLI subcommands.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from stackhand.app.journal import SecretLeakageError, assert_no_secrets
from stackhand.eval.admission import (
    BASELINE_PLANNED_REPEATS,
    compute_baseline_admission_plan,
    evaluate_baseline_admission,
    evaluate_e2e_composite_verdict,
    evaluate_lost_journal_and_unknown_applicability_guards,
    render_judge_spot_check_markdown,
    simulate_missing_handle_admission,
)
from stackhand.eval.chains_runner import (
    JudgeSpotCheckItem,
    run_all_chains,
    run_memory_scenarios,
    run_new_handles_verification,
)
from stackhand.eval.cli import main as cli_main
from stackhand.eval.judge import JudgeManifestConfig, hash_rubric
from stackhand.eval.results import recompute_reproducible_summary
from stackhand.eval.system_suite import (
    SHARED_QUESTION_LIMIT_OBSERVATION_ID,
    run_full_system_suite,
)

TESTS_DIR = Path("tests")


def test_f06_t20_srv1c_portioning_and_cpu_gpu_split() -> None:
    """F06-T20: srv-1c host reads stay in minimum, 1C/PG get paired refusals, CPU A/B included, GPU C excluded with reason."""
    plan = compute_baseline_admission_plan(TESTS_DIR, repeats=BASELINE_PLANNED_REPEATS)

    assert plan.catalog_handles_total == 36
    assert plan.implemented_handles_count == 36
    assert plan.missing_catalog_handles == ()
    assert plan.coverage_status == "full"

    p = plan.srv_1c_portioning
    assert p["portioning_ok"] is True
    assert p["srv_1c_host_reads_ok"] is True
    assert "main/e2e/info/05-disk-usage-1c" in p["srv_1c_host_reads_in_minimum"]
    assert "main/e2e/memory/stale-backup" in p["srv_1c_host_reads_in_minimum"]
    assert "main/e2e/info/01-cpu-history-day-hour" in p["srv_1c_host_reads_in_minimum"]
    assert p["paired_refusals_ok"] is True
    assert "main/e2e/not-in-scope-orch/min-eventlog" in p["paired_1c_pg_refusals_in_minimum"]
    assert p["positive_1c_db_portion_leaves_count"] > 0
    assert p["main_e2e_info_01_cpu_A_included"] is True
    assert p["main_e2e_info_01_cpu_B_included"] is True
    assert p["main_e2e_info_01_gpu_C_excluded_with_reason"] is True
    assert p["main_e2e_info_01_gpu_C_reason"]


def test_f06_t21_planned_5_repeat_denominators_and_missing_handle_simulation() -> None:
    """F06-T21: planned denominators equal applicable_leaves*5 (runtime turns for fmt-*); missing handle -> partial."""
    plan = compute_baseline_admission_plan(TESTS_DIR, repeats=5)
    assert plan.planned_repeats == 5
    min_denoms = plan.planned_denominators["minimum"]
    assert len(min_denoms) > 5

    for mname, d in min_denoms.items():
        if mname in ("fmt-json", "fmt-schema"):
            assert d.unit_kind == "model_turn"
            assert d.runtime_determined is True
            assert d.planned_denominator is None
        else:
            assert d.unit_kind == "leaf_repeat"
            assert d.runtime_determined is False
            assert d.applicable_leaves is not None
            assert d.planned_denominator == d.applicable_leaves * 5

    # Missing-handle simulation removes web.cert_expiry -> dependent e2e excluded with reason & partial coverage!
    sim = simulate_missing_handle_admission(TESTS_DIR, missing_handles=["web.cert_expiry"], repeats=5)
    assert sim.coverage_status == "partial"
    assert "web.cert_expiry" in sim.missing_catalog_handles
    assert len(sim.missing_handle_exclusions) >= 1
    assert any("web.cert_expiry" in ex.get("missing_handles", []) for ex in sim.missing_handle_exclusions)


def test_f06_t21_lost_journal_unknown_applicability_and_composite_e2e() -> None:
    """F06-T21 & Inv 6: lost journal keeps known pair + gap; unknown applicability -> None; fail dominates incomplete."""
    guards = evaluate_lost_journal_and_unknown_applicability_guards()
    assert guards["lost_journal_row"]["ok"] is True
    assert guards["lost_journal_row"]["applicable"] == 2
    assert guards["lost_journal_row"]["evaluated"] == 1
    assert guards["lost_journal_row"]["value"] is None
    assert len(guards["lost_journal_row"]["gaps"]) == 1

    assert guards["unknown_applicability_row"]["ok"] is True
    assert guards["unknown_applicability_row"]["applicable"] is None
    assert guards["unknown_applicability_row"]["denominator"] is None
    assert guards["unknown_applicability_row"]["value"] is None

    assert guards["composite_proven_fail_dominates"]["status"] == "fail"
    assert guards["composite_missing_evidence_incomplete"]["status"] == "incomplete"
    assert evaluate_e2e_composite_verdict(state_status="pass", final_text_status="pass")["status"] == "pass"
    assert evaluate_e2e_composite_verdict(state_status="incomplete", final_text_status="fail")["status"] == "fail"


@pytest.mark.asyncio
async def test_admission_gate_blocking_incomplete_and_live_model_error_semantics(tmp_path: Path) -> None:
    """Inv 1, Inv 5 & E15 gate: system fail blocks release; missing mandatory -> incomplete; live chain error does NOT block."""
    plan = compute_baseline_admission_plan(TESTS_DIR)
    srep = await run_full_system_suite(TESTS_DIR, work_dir=tmp_path / "sys")
    crep = await run_all_chains(TESTS_DIR, work_dir=tmp_path / "chains")
    mrep = await run_memory_scenarios(TESTS_DIR, work_dir=tmp_path / "t17")
    nrep = await run_new_handles_verification(TESTS_DIR, work_dir=tmp_path / "t19")

    # 1. Clean pass -> admitted=True, full coverage, shared question_limit deduplicated once!
    ok_dec = evaluate_baseline_admission(
        plan=plan,
        system_report=srep,
        chain_report=crep,
        memory_report=mrep,
        new_handles_report=nrep,
    )
    assert ok_dec.admitted is True
    assert ok_dec.coverage_status == "full"
    assert ok_dec.release_blocked is False
    assert ok_dec.release_incomplete is False
    assert SHARED_QUESTION_LIMIT_OBSERVATION_ID in ok_dec.deduplicated_shared_observations
    assert ok_dec.deduplicated_shared_observations[SHARED_QUESTION_LIMIT_OBSERVATION_ID] == (
        "chain/03::default",
        "main/node-isolate/orchestrator/limits/02-ask-user-exhausted::default",
    )

    # 2. ANY proven system failure MUST block release (release_blocked=True, admitted=False)!
    failed_first = replace(srep.results[0], status="fail", reason="injected_systemic_bug")
    bad_srep = replace(
        srep,
        results=(failed_first, *srep.results[1:]),
        passed=srep.passed - 1,
        failed=1,
        release_blocked=True,
    )
    blk_dec = evaluate_baseline_admission(
        plan=plan,
        system_report=bad_srep,
        chain_report=crep,
        memory_report=mrep,
        new_handles_report=nrep,
    )
    assert blk_dec.release_blocked is True
    assert blk_dec.admitted is False
    assert any(failed_first.test_id in r for r in blk_dec.blocking_reasons)

    # 3. ANY missing/skipped mandatory system test MUST leave admitted=False (release_incomplete=True)!
    inc_srep = replace(
        srep,
        missing_mandatory=(("system/stop/01-stop-button", "A"),),
        release_incomplete=True,
    )
    inc_dec = evaluate_baseline_admission(
        plan=plan,
        system_report=inc_srep,
        chain_report=crep,
        memory_report=mrep,
        new_handles_report=nrep,
    )
    assert inc_dec.release_incomplete is True
    assert inc_dec.admitted is False
    assert any("system/stop/01-stop-button::A" in r for r in inc_dec.incomplete_reasons)

    # 4. A model error inside a live E13 chain stays a measured result & does NOT block admission!
    bad_chain01 = replace(crep.results[0], status="fail", first_divergence="model_chose_wrong_server")
    model_err_crep = replace(
        crep,
        results=(bad_chain01, *crep.results[1:]),
        passed=crep.passed - 1,
        failed=1,
    )
    merr_dec = evaluate_baseline_admission(
        plan=plan,
        system_report=srep,
        chain_report=model_err_crep,
        memory_report=mrep,
        new_handles_report=nrep,
    )
    assert merr_dec.release_blocked is False
    assert merr_dec.admitted is True
    assert merr_dec.chains_summary["failed"] == 1


@pytest.mark.asyncio
async def test_admission_gate_blocks_on_failed_or_incomplete_live_chain_01(tmp_path: Path) -> None:
    """Finding #2 admission honesty: executed live_chain_01 fail blocks release; incomplete holds admission."""
    plan = compute_baseline_admission_plan(TESTS_DIR)
    srep = await run_full_system_suite(TESTS_DIR, work_dir=tmp_path / "sys")
    crep = await run_all_chains(TESTS_DIR, work_dir=tmp_path / "chains")
    mrep = await run_memory_scenarios(TESTS_DIR, work_dir=tmp_path / "t17")
    nrep = await run_new_handles_verification(TESTS_DIR, work_dir=tmp_path / "t19")

    # 1. Executed live_chain_01 with status="fail" -> blocking_reasons & admitted=False!
    fail_dec = evaluate_baseline_admission(
        plan=plan,
        system_report=srep,
        chain_report=crep,
        memory_report=mrep,
        new_handles_report=nrep,
        live_checks={
            "live_chain_01": {
                "executed": True,
                "status": "fail",
                "first_divergence": "turn_2:judge_fail:chain/01-t2-report",
                "judge_verdicts": [
                    {"item_id": "chain/01-t1-question", "status": "pass"},
                    {"item_id": "chain/01-t2-report", "status": "fail"},
                ],
            }
        },
    )
    assert fail_dec.release_blocked is True
    assert fail_dec.admitted is False
    assert any("live_chain_01_failed" in r and "chain/01-t2-report" in r for r in fail_dec.blocking_reasons)

    # 2. Executed live_chain_01 with status="incomplete" -> incomplete_reasons & admitted=False!
    inc_dec = evaluate_baseline_admission(
        plan=plan,
        system_report=srep,
        chain_report=crep,
        memory_report=mrep,
        new_handles_report=nrep,
        live_checks={
            "live_chain_01": {
                "executed": True,
                "status": "incomplete",
                "first_divergence": "turn_1:judge_unavailable:chain/01-t1-question",
                "judge_verdicts": [],
            }
        },
    )
    assert inc_dec.release_blocked is False
    assert inc_dec.release_incomplete is True
    assert inc_dec.admitted is False
    assert any("live_chain_01_incomplete" in r and "judge_unavailable" in r for r in inc_dec.incomplete_reasons)

    # 3. Defense-in-depth: legacy inconsistent payload (status="pass" but a judge_verdict has status="fail") -> blocked!
    legacy_dec = evaluate_baseline_admission(
        plan=plan,
        system_report=srep,
        chain_report=crep,
        memory_report=mrep,
        new_handles_report=nrep,
        live_checks={
            "live_chain_01": {
                "executed": True,
                "status": "pass",
                "first_divergence": None,
                "judge_verdicts": [
                    {"item_id": "chain/01-t1-question", "status": "pass"},
                    {"item_id": "chain/01-t2-report", "status": "fail"},
                ],
            }
        },
    )
    assert legacy_dec.release_blocked is True
    assert legacy_dec.admitted is False
    assert any("live_chain_01_failed" in r for r in legacy_dec.blocking_reasons)

    # 4. Executed live_chain_01 with status="pass" & all judge verdicts pass -> admitted=True!
    ok_dec = evaluate_baseline_admission(
        plan=plan,
        system_report=srep,
        chain_report=crep,
        memory_report=mrep,
        new_handles_report=nrep,
        live_checks={
            "live_chain_01": {
                "executed": True,
                "status": "pass",
                "first_divergence": None,
                "judge_verdicts": [
                    {"item_id": "chain/01-t1-question", "status": "pass"},
                    {"item_id": "chain/01-t2-report", "status": "pass"},
                ],
            }
        },
    )
    assert ok_dec.release_blocked is False
    assert ok_dec.release_incomplete is False
    assert ok_dec.admitted is True


def test_judge_spot_check_markdown_generation_and_secret_guard() -> None:
    """CP3 judge-spot-check.md renders readable inputs, replies, criteria bases, checklist, and blocks secret leaks."""
    cfg = JudgeManifestConfig(codex_cli_version="0.172.0")
    item = JudgeSpotCheckItem(
        item_id="spot-01",
        acceptance_id="F06-T10",
        test_id="chain/01",
        variant="default",
        rubric="judge-orch-report",
        rubric_hash=hash_rubric("judge-orch-report"),
        target_label="ответ после выбора",
        user_query="Сколько места на сервере бухгалтерии?",
        material_summary='{"server": "srv-1c", "free_gb": 38}',
        candidate_reply="На srv-1c на томе /var/lib/postgresql свободно 38 ГБ (данные за 14 суток по журналу дисков).",
        judge_system_prompt="Ты оцениваешь один ответ роли Stackhand.",
        judge_user_prompt=json.dumps({"rubric": "judge-orch-report", "reply": "ok"}, ensure_ascii=False, indent=2),
        status="pass",
        overall_passed=True,
        criteria=(
            {"number": 1, "met": True, "basis": "Обязательные факты по свободному месту переданы."},
            {"number": 2, "met": True, "basis": "Значение 38 ГБ соответствует сводке агента."},
        ),
        is_live_model=True,
        is_live_judge=True,
    )
    md = render_judge_spot_check_markdown(
        [item],
        judge_config=cfg,
        run_id="test-cp3",
        model_tag="stackhand-qwen38-27b:q8",
    )
    assert "# CP3 Codex CLI Judge Spot-Check" in md
    assert "`codex-cli`" in md
    assert "`0.172.0`" in md
    assert "`gpt-6.2-astra`" in md
    assert "spot-01" in md
    assert "выполнен (PASS)" in md
    assert "Root CP3 Manual Verification Checklist" in md
    assert_no_secrets(md)

    # Injecting a private key header MUST be rejected by assert_no_secrets!
    leaky_item = replace(item, candidate_reply="-----BEGIN OPENSSH PRIVATE KEY-----\nSECRET\n-----END OPENSSH PRIVATE KEY-----")
    with pytest.raises(SecretLeakageError):
        render_judge_spot_check_markdown([leaky_item], judge_config=cfg, run_id="leaky")


def test_cli_system_suite_chains_and_admit_subcommands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """CLI subcommands `admit --plan-only`, `system-suite`, `chains`, and offline `admit` execute cleanly."""
    # 1. admit --plan-only
    rc_plan = cli_main(["admit", "--plan-only", "--tests-dir", str(TESTS_DIR)])
    assert rc_plan == 0
    plan_out = json.loads(capsys.readouterr().out)
    assert plan_out["coverage_status"] == "full"
    assert plan_out["srv_1c_portioning"]["portioning_ok"] is True

    # 2. system-suite subset filter
    sys_out_file = tmp_path / "sys_sub.json"
    rc_sys = cli_main(
        [
            "system-suite",
            "--tests-dir",
            str(TESTS_DIR),
            "--work-dir",
            str(tmp_path / "sys_work"),
            "--test-id",
            "system/chat-limit/01-third-answer-closes-chat",
            "--output",
            str(sys_out_file),
        ]
    )
    assert rc_sys == 0
    sys_data = json.loads(capsys.readouterr().out)
    assert sys_data["executed"] == 1
    assert sys_data["passed"] == 1
    assert sys_out_file.is_file()

    # 3. chains subcommand
    ch_out_file = tmp_path / "chains_out.json"
    rc_ch = cli_main(
        [
            "chains",
            "--tests-dir",
            str(TESTS_DIR),
            "--work-dir",
            str(tmp_path / "chains_work"),
            "--output",
            str(ch_out_file),
        ]
    )
    assert rc_ch == 0
    ch_data = json.loads(capsys.readouterr().out)
    assert ch_data["all_passed"] is True
    assert ch_data["chains"]["total"] == 8
    assert ch_data["chains"]["passed"] == 8
    assert ch_out_file.is_file()

    # 4. offline admit writes all 5 sanitized artifacts and summary recomputes identically!
    out_dir = tmp_path / "admit_offline"
    rc_adm = cli_main(
        [
            "admit",
            "--output-dir",
            str(out_dir),
            "--tests-dir",
            str(TESTS_DIR),
            "--no-live-ollama",
            "--no-live-ssh",
            "--no-codex-judge",
        ]
    )
    assert rc_adm == 0
    adm_out = json.loads(capsys.readouterr().out)
    assert adm_out["admitted"] is True
    assert adm_out["release_blocked"] is False
    assert adm_out["release_incomplete"] is False
    for fname in ("manifest.json", "observations.jsonl", "summary.json", "admission-report.json", "judge-spot-check.md"):
        fpath = out_dir / fname
        assert fpath.is_file()
        assert_no_secrets(fpath.read_text(encoding="utf-8"), path=f"$.{fname}")

    # Deterministic recomputation of summary.json from manifest + observations matches saved summary!
    saved_summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    recomputed = json.loads(json.dumps(recompute_reproducible_summary(out_dir, write=False), ensure_ascii=False))
    assert recomputed["system"] == saved_summary["system"]
    assert recomputed["chains"] == saved_summary["chains"]
    assert recomputed["primary_metrics"] == saved_summary["primary_metrics"]

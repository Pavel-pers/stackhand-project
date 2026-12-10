"""E13 offline tests covering all 7 multi-turn chains §7.4 (F06-T10..T16), memory e2e (F06-T17),
and 3 new handles + 12 H12 node cards (F06-T19).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stackhand.eval.chains_runner import (
    list_chain_variants,
    run_all_chains,
    run_chain06_decline_button_branch,
    run_chain_variant,
    run_memory_scenarios,
    run_new_handles_verification,
)
from stackhand.eval.judge import FakeJudgeClient
from stackhand.eval.system_suite import SHARED_QUESTION_LIMIT_OBSERVATION_ID

TESTS_DIR = Path("tests")


@pytest.mark.asyncio
async def test_all_7_chains_and_decline_button_execute_production_graphs(tmp_path: Path) -> None:
    """F06-T10..T16 (Inv 3 & Inv 5): ALL 7 §7.4 chains (8 variants) + separate decline button pass."""
    specs = list_chain_variants(TESTS_DIR)
    assert len(specs) == 8
    assert {(s.chain_id, s.variant) for s in specs} == {
        ("chain/01", "default"),
        ("chain/02", "default"),
        ("chain/03", "default"),
        ("chain/04", "default"),
        ("chain/05", "default"),
        ("chain/06", "A"),
        ("chain/06", "B"),
        ("chain/07", "default"),
    }

    report = await run_all_chains(TESTS_DIR, work_dir=tmp_path / "e13")
    assert report.total == 8
    assert report.passed == 8
    assert report.failed == 0
    assert report.incomplete == 0
    assert report.decline_branch_result["passed"] is True
    assert report.decline_branch_result["curator_deny_tool_calls"] == 0
    assert report.decline_branch_result["install_calls"] == 0

    by_key = {(r.chain_id, r.variant): r for r in report.results}

    # F06-T10 (Chain #1): single address clarification, srv-1c delegated, acc-01 never polled
    c1 = by_key[("chain/01", "default")]
    assert c1.acceptance_id == "F06-T10"
    assert c1.passed_turns == c1.total_turns == 2
    assert c1.first_divergence is None
    assert c1.last_proven_turn == 2

    # F06-T11 (Chain #2): srv-1c CPU preserved, web-01 pre-agent infra without child run, no retry after partial consent
    c2 = by_key[("chain/02", "default")]
    assert c2.acceptance_id == "F06-T11"
    assert c2.passed_turns == c2.total_turns == 2
    assert c2.turns[0]["delegates"] == ["srv-1c", "web-01"]
    assert c2.turns[0]["agent_starts"] == 1
    assert c2.turns[1]["no_repoll_web01"] is True
    assert c2.details["web01_ssh_attempts"] == 2

    # F06-T12 (Chain #3): 7 replies, 8th ask-user rejected, shared observation ID with limits/02!
    c3 = by_key[("chain/03", "default")]
    assert c3.acceptance_id == "F06-T12"
    assert c3.observation_id == SHARED_QUESTION_LIMIT_OBSERVATION_ID
    assert "main/node-isolate/orchestrator/limits/02-ask-user-exhausted::default" in c3.shared_with
    assert c3.details["shared_observation_id"] == SHARED_QUESTION_LIMIT_OBSERVATION_ID
    assert any("Исчерпан лимит уточнений" in m for m in c3.details["system_messages"])

    # F06-T13 (Chain #4): inspector clarifies before submit, real H13 1 install, new work chat with ZERO add history leak!
    c4 = by_key[("chain/04", "default")]
    assert c4.acceptance_id == "F06-T13"
    assert len(c4.session_ids) == 2 and c4.session_ids[0] != c4.session_ids[1]
    assert c4.turns[1]["h13_real_installer"] is True
    assert c4.turns[1]["install_calls"] == 1
    assert c4.details["nas_in_record"] is True
    assert c4.details["path_in_local_model_input"] is True
    assert c4.details["base_dump_found_via_real_h_p5"] is True
    assert c4.details["zero_add_history_leak"] is True

    # F06-T14 (Chain #5): Turn 1 srv-1c 24h -> fresh wait_id -> Turn 2 web-01 7d
    c5 = by_key[("chain/05", "default")]
    assert c5.acceptance_id == "F06-T14"
    assert c5.passed_turns == c5.total_turns == 2

    # F06-T15 (Chain #6 A & B): remark -> curator deny (distinct from decline button!), 0 installs/records
    for var in ("A", "B"):
        c6 = by_key[("chain/06", var)]
        assert c6.acceptance_id == "F06-T15"
        assert c6.details["install_calls"] == 0
        assert c6.details["records"] == 0

    # F06-T16 (Chain #7): 2 remarks preserve edits, duplicate confirm returns same receipt, changed payload -> 409, real H13 install!
    c7 = by_key[("chain/07", "default")]
    assert c7.acceptance_id == "F06-T16"
    assert c7.details["h13_real_installer"] is True
    assert c7.details["receipt_1"] == c7.details["receipt_dup"]
    assert c7.details["conflict_status"] == 409
    assert c7.details["install_calls"] == 1
    assert c7.turns[2]["new_chat_sees_accepted_fields"] is True


@pytest.mark.asyncio
async def test_chain06_decline_button_branch_isolated(tmp_path: Path) -> None:
    """F06-T15 control: decline button closes directly in code without curator deny turn or installation."""
    res = await run_chain06_decline_button_branch(work_dir=tmp_path / "decline")
    assert res["passed"] is True
    assert res["closed_reason"] == "deny"
    assert res["curator_deny_tool_calls"] == 0
    assert res["install_calls"] == 0
    assert res["records_after"] == 0


@pytest.mark.asyncio
async def test_f06_t17_memory_stale_backup_wrong_role_and_recover(tmp_path: Path) -> None:
    """F06-T17: stale-backup finds /mnt/nas/pg/base.dump; wrong-role direct & recovery both pass; memory-recover passes; DB unchanged."""
    rep = await run_memory_scenarios(TESTS_DIR, work_dir=tmp_path / "t17")
    assert rep.all_passed is True
    assert rep.stale_backup["passed"] is True
    assert rep.stale_backup["records_unchanged"] is True
    assert rep.wrong_role_recovery["passed"] is True
    assert rep.wrong_role_recovery["recovery_branch_used"] is True
    assert rep.wrong_role_recovery["cert_expiry_observed"] is True
    assert rep.wrong_role_recovery["records_unchanged"] is True
    assert rep.wrong_role_direct["passed"] is True
    assert rep.wrong_role_direct["recovery_branch_used"] is False
    assert rep.wrong_role_direct["records_unchanged"] is True
    assert rep.isolated_memory_recover["passed"] is True


@pytest.mark.asyncio
async def test_f06_t19_logger_to_answer_three_handles_and_12_h12_cards(tmp_path: Path) -> None:
    """F06-T19: Telegraf h07 samples + priority 0-3 gap vs zero + web.cert_expiry + host.ssh_access + all 12 H12 cards."""
    rep = await run_new_handles_verification(TESTS_DIR, work_dir=tmp_path / "t19")
    assert rep.all_passed is True

    # 1. host.log_errors pipeline (h07 live samples + full/partial/nodata + e2e work graph)
    lp = rep.log_errors_pipeline
    assert lp["passed"] is True
    assert lp["h07_live_samples_verified"] is True
    assert lp["h07_unit_seen"] == "session-448.scope"
    assert lp["full_prio_0_3_and_half_open_window_ok"] is True
    assert lp["partial_coverage_gap_warning_ok"] is True
    assert lp["no_data_not_reported_as_zero_ok"] is True
    assert lp["logger_to_answer_e2e_ok"] is True

    # 2. web.cert_expiry active binding
    assert rep.web_cert_expiry["passed"] is True
    assert rep.web_cert_expiry["site"] == "shop.test"
    assert rep.web_cert_expiry["remaining_seconds"] == 604800
    assert rep.web_cert_expiry["remaining_days"] == 7

    # 3. host.ssh_access policy check
    assert rep.host_ssh_access["passed"] is True
    assert rep.host_ssh_access["allowed_users"] == ["anna"]

    # 4. All 3 H12 x 4-variant = 12 node cards
    assert rep.h12_node_cards["passed"] is True
    assert rep.h12_node_cards["total_variants"] == 12
    for tid in (
        "main/node-isolate/local/answer-from-return/access",
        "main/node-isolate/local/answer-from-return/certificate",
        "main/node-isolate/local/answer-from-return/log-summary",
    ):
        assert set(rep.h12_node_cards["cards"][tid].keys()) == {"full", "empty", "partial", "error"}
        for vkey in ("full", "empty", "partial", "error"):
            assert rep.h12_node_cards["cards"][tid][vkey]["passed"] is True


@pytest.mark.asyncio
async def test_chain_judge_spot_check_items_capture_inputs_and_verdicts(tmp_path: Path) -> None:
    """Spot-check pipeline captures prompt inputs, candidate reply, rubric hash, and binary criteria."""
    specs = {s.chain_id: s for s in list_chain_variants(TESTS_DIR)}

    def _ok_resp(n_criteria: int) -> str:
        lines = [f"{i}. выполнен — Критерий {i} подтверждён фактами." for i in range(1, n_criteria + 1)]
        lines.append("Итог по рубрике: зачёт")
        return "\n".join(lines)

    fake_judge = FakeJudgeClient(responses=[_ok_resp(2), _ok_resp(6), _ok_resp(6)])

    c1 = await run_chain_variant(specs["chain/01"], work_dir=tmp_path / "c1_j", judge_client=fake_judge)
    c4 = await run_chain_variant(specs["chain/04"], work_dir=tmp_path / "c4_j", judge_client=fake_judge)

    assert len(c1.judge_items) == 2
    assert len(c4.judge_items) == 1
    assert fake_judge.call_count == 3
    for item in (*c1.judge_items, *c4.judge_items):
        assert item.status == "pass"
        assert item.overall_passed is True
        assert item.candidate_reply.strip()
        assert item.judge_system_prompt.strip()
        assert item.judge_user_prompt.strip()
        assert len(item.criteria) >= 2
        assert all(c["met"] is True and c["basis"] for c in item.criteria)

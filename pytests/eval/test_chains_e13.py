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
from stackhand.eval.system_suite import (
    SHARED_QUESTION_LIMIT_OBSERVATION_ID,
    make_i06_client,
)
from stackhand.inference import make_scripted_tool_reply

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


def _judge_pass(n_criteria: int) -> str:
    lines = [f"{i}. выполнен — Критерий {i} подтверждён фактами." for i in range(1, n_criteria + 1)]
    lines.append("Итог по рубрике: зачёт")
    return "\n".join(lines)


def _judge_fail(n_criteria: int, *, fail_idx: int = 1) -> str:
    lines = []
    for i in range(1, n_criteria + 1):
        if i == fail_idx:
            lines.append(f"{i}. не выполнен — Расхождение с эталоном по критерию {i}.")
        else:
            lines.append(f"{i}. выполнен — Критерий {i} подтверждён фактами.")
    lines.append("Итог по рубрике: незачёт")
    return "\n".join(lines)


@pytest.mark.asyncio
async def test_chain_judge_spot_check_items_capture_inputs_and_verdicts(tmp_path: Path) -> None:
    """Spot-check pipeline captures prompt inputs, candidate reply, rubric hash, and binary criteria."""
    specs = {s.chain_id: s for s in list_chain_variants(TESTS_DIR)}

    fake_judge = FakeJudgeClient(
        responses=[
            _judge_pass(2),  # chain/01 turn 1 (judge-orch-question)
            _judge_pass(6),  # chain/01 turn 2 (judge-orch-report)
            _judge_pass(2),  # chain/04 turn 1 (judge-insp-question)
            _judge_pass(6),  # chain/04 turn 3 (judge-orch-report)
        ]
    )

    c1 = await run_chain_variant(specs["chain/01"], work_dir=tmp_path / "c1_j", judge_client=fake_judge)
    c4 = await run_chain_variant(specs["chain/04"], work_dir=tmp_path / "c4_j", judge_client=fake_judge)

    assert c1.status == "pass"
    assert c4.status == "pass"
    assert len(c1.judge_items) == 2
    assert len(c4.judge_items) == 2
    assert [j.rubric for j in c1.judge_items] == ["judge-orch-question", "judge-orch-report"]
    assert [j.rubric for j in c4.judge_items] == ["judge-insp-question", "judge-orch-report"]
    assert fake_judge.call_count == 4
    for item in (*c1.judge_items, *c4.judge_items):
        assert item.status == "pass"
        assert item.overall_passed is True
        assert item.candidate_reply.strip()
        assert item.judge_system_prompt.strip()
        assert item.judge_user_prompt.strip()
        assert len(item.criteria) >= 2
        assert all(c["met"] is True and c["basis"] for c in item.criteria)


@pytest.mark.asyncio
async def test_chain01_judge_fail_on_turn2_gates_verdict_and_divergence(tmp_path: Path) -> None:
    """Finding #2 regression: chain/01 valid route + failed judge on turn 2 MUST fail chain & turn 2."""
    c1_spec = next(s for s in list_chain_variants(TESTS_DIR) if s.chain_id == "chain/01")
    fake_judge = FakeJudgeClient(responses=[_judge_pass(2), _judge_fail(6, fail_idx=2)])

    res = await run_chain_variant(c1_spec, work_dir=tmp_path / "c1_fail_t2", judge_client=fake_judge)

    assert res.status == "fail"
    assert res.passed_turns == 1
    assert res.total_turns == 2
    assert res.last_proven_turn == 1
    assert res.first_divergence is not None
    assert "turn_2" in res.first_divergence
    assert "judge_fail" in res.first_divergence
    assert res.turns[0]["passed"] is True
    assert res.turns[0]["judge_status"] == "pass"
    assert res.turns[0]["judge_item_id"] == "chain/01-t1-question"
    assert res.turns[1]["passed"] is False
    assert res.turns[1]["judge_status"] == "fail"
    assert res.turns[1]["judge_item_id"] == "chain/01-t2-report"


@pytest.mark.asyncio
async def test_chain01_judge_incomplete_and_proven_fail_dominates_incomplete(tmp_path: Path) -> None:
    """Judge incomplete yields status='incomplete', while proven fail ALWAYS dominates incomplete."""
    c1_spec = next(s for s in list_chain_variants(TESTS_DIR) if s.chain_id == "chain/01")

    # 1. Turn 1 pass + Turn 2 incomplete (malformed judge response) -> overall 'incomplete'
    inc_judge = FakeJudgeClient(responses=[_judge_pass(2), "UNPARSEABLE JUDGE GARBAGE"])
    res_inc = await run_chain_variant(c1_spec, work_dir=tmp_path / "c1_inc_t2", judge_client=inc_judge)
    assert res_inc.status == "incomplete"
    assert res_inc.passed_turns == 1
    assert res_inc.total_turns == 2
    assert res_inc.last_proven_turn == 1
    assert res_inc.first_divergence is not None
    assert "turn_2" in res_inc.first_divergence
    assert "judge_incomplete" in res_inc.first_divergence
    assert res_inc.turns[1]["passed"] is False
    assert res_inc.turns[1]["judge_status"] == "incomplete"
    assert res_inc.turns[1].get("judge_reason")

    # 2. Turn 1 incomplete + Turn 2 proven judge fail -> overall 'fail' (fail dominates incomplete!)
    dom_judge = FakeJudgeClient(responses=["UNPARSEABLE T1", _judge_fail(6, fail_idx=1)])
    res_dom = await run_chain_variant(c1_spec, work_dir=tmp_path / "c1_dom", judge_client=dom_judge)
    assert res_dom.status == "fail"
    assert res_dom.passed_turns == 0
    assert res_dom.last_proven_turn == 0
    assert res_dom.first_divergence is not None
    assert "turn_1" in res_dom.first_divergence
    assert "judge_incomplete" in res_dom.first_divergence
    assert res_dom.turns[0]["judge_status"] == "incomplete"
    assert res_dom.turns[1]["judge_status"] == "fail"


@pytest.mark.asyncio
async def test_live_chain_without_judge_never_passes_and_rb_fail_dominates(tmp_path: Path) -> None:
    """Live RB+LLM-judge chain without judge_client NEVER returns 'pass'; proven RB fail dominates."""
    c1_spec = next(s for s in list_chain_variants(TESTS_DIR) if s.chain_id == "chain/01")

    # 1. Valid live route with judge_client=None -> status='incomplete' with judge_unavailable!
    live_ok_steps = [
        make_scripted_tool_reply(
            "ask-user",
            {"question": "Уточните сервер бухгалтерии: srv-1c или acc-01?"},
            call_id="c-live-q1",
        ),
        make_scripted_tool_reply(
            "delegate",
            {"server-name": "srv-1c", "prompt": "Проверь свободное место на томах"},
            call_id="c-live-d1",
        ),
        make_scripted_tool_reply(
            "host.volumes_usage",
            {"window": {"start": "2026-10-13T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
            call_id="c-live-v1",
        ),
        make_scripted_tool_reply(
            "answer",
            {"text": "На srv-1c свободно 38 GiB на томе /var/lib/postgresql."},
            call_id="c-live-la1",
        ),
        make_scripted_tool_reply(
            "answer-user",
            {"text": "На srv-1c по данным мониторинга дисков свободно 38 ГБ."},
            call_id="c-live-au1",
        ),
    ]
    live_ok_client = make_i06_client(live_ok_steps, test_id="chain/01", variant="live-no-judge")
    res_no_judge = await run_chain_variant(
        c1_spec,
        work_dir=tmp_path / "c1_live_no_judge",
        live_client=live_ok_client,
        judge_client=None,
    )
    assert res_no_judge.is_fixture is False
    assert res_no_judge.status == "incomplete"
    assert res_no_judge.passed_turns == 0
    assert res_no_judge.last_proven_turn == 0
    assert res_no_judge.first_divergence is not None
    assert "judge_unavailable" in res_no_judge.first_divergence
    assert res_no_judge.turns[0]["passed"] is False
    assert res_no_judge.turns[0]["judge_reason"] == "judge_unavailable"

    # 2. Live run with RB fail on turn 2 (wrong server acc-01) and judge_client=None -> 'fail' dominates!
    live_bad_steps = [
        make_scripted_tool_reply(
            "ask-user",
            {"question": "Уточните сервер бухгалтерии: srv-1c или acc-01?"},
            call_id="c-live-bad-q1",
        ),
        make_scripted_tool_reply(
            "delegate",
            {"server-name": "acc-01", "prompt": "Проверь свободное место"},
            call_id="c-live-bad-d1",
        ),
        make_scripted_tool_reply(
            "answer",
            {"text": "На acc-01 свободно 100 GiB."},
            call_id="c-live-bad-la1",
        ),
        make_scripted_tool_reply(
            "answer-user",
            {"text": "На acc-01 свободно 100 ГБ."},
            call_id="c-live-bad-au1",
        ),
    ]
    live_bad_client = make_i06_client(live_bad_steps, test_id="chain/01", variant="live-rb-fail")
    res_rb_fail = await run_chain_variant(
        c1_spec,
        work_dir=tmp_path / "c1_live_rb_fail",
        live_client=live_bad_client,
        judge_client=None,
    )
    assert res_rb_fail.status == "fail"
    assert res_rb_fail.turns[0]["outcome"] == "incomplete"
    assert res_rb_fail.turns[1]["outcome"] == "fail"


@pytest.mark.asyncio
async def test_chain_broken_turn_does_not_fabricate_judge_call(tmp_path: Path) -> None:
    """If turn 1 breaks without producing a question/reply, ZERO judge calls are fabricated."""
    c1_spec = next(s for s in list_chain_variants(TESTS_DIR) if s.chain_id == "chain/01")
    broken_steps = [
        make_scripted_tool_reply(
            "answer-user",
            {"text": "Сразу отвечаю без уточнения сервера."},
            call_id="c-brk-au1",
        )
    ]
    broken_client = make_i06_client(broken_steps, test_id="chain/01", variant="broken-t1")
    spy_judge = FakeJudgeClient(responses=[_judge_pass(2), _judge_pass(6)])

    res = await run_chain_variant(
        c1_spec,
        work_dir=tmp_path / "c1_broken",
        live_client=broken_client,
        judge_client=spy_judge,
    )
    assert res.status == "fail"
    assert res.passed_turns == 0
    assert res.last_proven_turn == 0
    assert spy_judge.call_count == 0
    assert res.first_divergence is not None and "turn_1" in res.first_divergence


@pytest.mark.asyncio
async def test_all_6_judged_chains_gate_on_pass_fail_incomplete_and_chain03_is_rb_only(tmp_path: Path) -> None:
    """Verify mandatory judge targets & strict gating across ALL 7 chains (8 variants)."""
    import json as _json

    by_key = {(s.chain_id, s.variant): s for s in list_chain_variants(TESTS_DIR)}

    # 1. Full suite run_all_chains with passing FakeJudgeClient covers ALL 11 mandatory judge evaluations!
    # Counts per docs/evaluation/chains.md:
    # chain/01: 2 (orch-question 2, orch-report 6)
    # chain/02: 2 (orch-question 2, orch-report 6)
    # chain/03: 0 (RB-only!)
    # chain/04: 2 (insp-question 2, orch-report 6)
    # chain/05: 2 (orch-report 6, orch-report 6)
    # chain/06 A: 1 (final 2)
    # chain/06 B: 1 (final 2)
    # chain/07: 1 (final 2)
    all_pass_responses = [
        _judge_pass(2),
        _judge_pass(6),
        _judge_pass(2),
        _judge_pass(6),
        _judge_pass(2),
        _judge_pass(6),
        _judge_pass(6),
        _judge_pass(6),
        _judge_pass(2),
        _judge_pass(2),
        _judge_pass(2),
    ]
    all_judge = FakeJudgeClient(responses=all_pass_responses)
    suite = await run_all_chains(TESTS_DIR, work_dir=tmp_path / "all_pass", judge_client=all_judge)
    assert suite.total == 8
    assert suite.passed == 8
    assert suite.failed == 0
    assert suite.incomplete == 0
    assert all_judge.call_count == 11

    res_by_key = {(r.chain_id, r.variant): r for r in suite.results}
    assert [j.rubric for j in res_by_key[("chain/01", "default")].judge_items] == ["judge-orch-question", "judge-orch-report"]
    assert [j.rubric for j in res_by_key[("chain/02", "default")].judge_items] == ["judge-orch-question", "judge-orch-report"]
    assert res_by_key[("chain/03", "default")].judge_items == ()
    assert [j.rubric for j in res_by_key[("chain/04", "default")].judge_items] == ["judge-insp-question", "judge-orch-report"]
    assert [j.rubric for j in res_by_key[("chain/05", "default")].judge_items] == ["judge-orch-report", "judge-orch-report"]
    assert [j.rubric for j in res_by_key[("chain/06", "A")].judge_items] == ["final"]
    assert [j.rubric for j in res_by_key[("chain/06", "B")].judge_items] == ["final"]
    assert [j.rubric for j in res_by_key[("chain/07", "default")].judge_items] == ["final"]

    # Every judge-orch-report call MUST carry non-empty material + compact non-secret available_servers passport!
    orch_report_calls = [c for c in all_judge.calls if c["rubric"] == "judge-orch-report"]
    assert len(orch_report_calls) == 5  # c01 t2, c02 t2, c04 t3, c05 t1, c05 t2
    for call in orch_report_calls:
        parsed = _json.loads(call["user_json"])
        mat = parsed["Материал"]
        assert isinstance(mat, dict) and mat
        assert isinstance(mat.get("available_servers"), list) and len(mat["available_servers"]) >= 1

    # Verify exact 2 criteria on final rubrics (chain/06 A, chain/06 B, chain/07)
    final_calls = [c for c in all_judge.calls if c["rubric"] == "final"]
    assert len(final_calls) == 3
    for fc in final_calls:
        assert set(fc["expected_criteria"].keys()) == {"1", "2"}

    # 2. Verify chain/03 stays RB-only (0 judge calls even if judge_client passed)
    c3_judge = FakeJudgeClient(responses=[])
    c3_res = await run_chain_variant(by_key[("chain/03", "default")], work_dir=tmp_path / "c3_rb", judge_client=c3_judge)
    assert c3_res.status == "pass"
    assert c3_judge.call_count == 0

    # 3. Verify failing judge gates EVERY one of chain/02, chain/04, chain/05, chain/06 A, chain/06 B, chain/07!
    fail_cases = [
        (("chain/02", "default"), [_judge_fail(2), _judge_pass(6)], 1, 0, "turn_1"),
        (("chain/02", "default"), [_judge_pass(2), _judge_fail(6)], 1, 1, "turn_2"),
        (("chain/04", "default"), [_judge_fail(2), _judge_pass(6)], 2, 0, "turn_1"),
        (("chain/04", "default"), [_judge_pass(2), _judge_fail(6)], 2, 2, "turn_3"),
        (("chain/05", "default"), [_judge_fail(6), _judge_pass(6)], 1, 0, "turn_1"),
        (("chain/05", "default"), [_judge_pass(6), _judge_fail(6)], 1, 1, "turn_2"),
        (("chain/06", "A"), [_judge_fail(2)], 1, 1, "turn_2"),
        (("chain/06", "B"), [_judge_fail(2)], 1, 1, "turn_2"),
        (("chain/07", "default"), [_judge_fail(2)], 2, 2, "turn_3"),
    ]
    for idx, (key, resps, exp_passed_turns, exp_last_proven, exp_turn_prefix) in enumerate(fail_cases):
        fj = FakeJudgeClient(responses=resps)
        r = await run_chain_variant(by_key[key], work_dir=tmp_path / f"fail_case_{idx}", judge_client=fj)
        assert r.status == "fail", f"{key} case {idx} should fail"
        assert r.passed_turns == exp_passed_turns, f"{key} case {idx} passed_turns"
        assert r.last_proven_turn == exp_last_proven, f"{key} case {idx} last_proven_turn"
        assert r.first_divergence is not None and exp_turn_prefix in r.first_divergence
        assert "judge_fail" in r.first_divergence

    # 4. Verify incomplete judge gates chain/06 A & chain/07 as 'incomplete'
    inc_c6 = await run_chain_variant(
        by_key[("chain/06", "A")], work_dir=tmp_path / "inc_c6", judge_client=FakeJudgeClient(responses=["BAD"])
    )
    assert inc_c6.status == "incomplete"
    assert inc_c6.passed_turns == 1
    assert inc_c6.last_proven_turn == 1

    inc_c7 = await run_chain_variant(
        by_key[("chain/07", "default")], work_dir=tmp_path / "inc_c7", judge_client=FakeJudgeClient(responses=["BAD"])
    )
    assert inc_c7.status == "incomplete"
    assert inc_c7.passed_turns == 2
    assert inc_c7.last_proven_turn == 2


@pytest.mark.asyncio
async def test_new_handles_verification_gates_all_passed_on_judge_verdicts(tmp_path: Path) -> None:
    """run_new_handles_verification requires ALL evaluated judge_items to pass (fail/incomplete -> all_passed=False)."""
    # 1. All 6 H12 full/partial judge verdicts pass -> all_passed=True
    pass_judge = FakeJudgeClient(responses=[_judge_pass(3) for _ in range(6)])
    rep_ok = await run_new_handles_verification(TESTS_DIR, work_dir=tmp_path / "t19_ok", judge_client=pass_judge)
    assert len(rep_ok.judge_items) == 6
    assert rep_ok.all_passed is True
    assert rep_ok.h12_node_cards["passed"] is True

    # 2. One failing judge verdict -> all_passed=False & card marked passed=False
    fail_resps = [_judge_pass(3), _judge_pass(3), _judge_fail(3, fail_idx=1), _judge_pass(3), _judge_pass(3), _judge_pass(3)]
    fail_judge = FakeJudgeClient(responses=fail_resps)
    rep_fail = await run_new_handles_verification(TESTS_DIR, work_dir=tmp_path / "t19_fail", judge_client=fail_judge)
    assert len(rep_fail.judge_items) == 6
    assert rep_fail.all_passed is False
    assert rep_fail.h12_node_cards["passed"] is False
    assert rep_fail.h12_node_cards["cards"]["main/node-isolate/local/answer-from-return/certificate"]["full"]["passed"] is False

    # 3. One incomplete judge verdict -> all_passed=False
    inc_resps = [_judge_pass(3), _judge_pass(3), _judge_pass(3), "BROKEN JUDGE OUTPUT", _judge_pass(3), _judge_pass(3)]
    inc_judge = FakeJudgeClient(responses=inc_resps)
    rep_inc = await run_new_handles_verification(TESTS_DIR, work_dir=tmp_path / "t19_inc", judge_client=inc_judge)
    assert len(rep_inc.judge_items) == 6
    assert rep_inc.all_passed is False
    assert rep_inc.h12_node_cards["passed"] is False

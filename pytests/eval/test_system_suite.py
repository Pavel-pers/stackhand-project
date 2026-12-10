"""E11 offline verification tests covering F06-T01..T09, F06-T12, and F06-T18.

Exercises real production ``stackhand.agents``, ``stackhand.app``, ``stackhand.handles``
(including real H-P6 ``SystemToolkitInstaller`` & ``SystemServerRemover`` and H-P5 handles),
and ``stackhand.inference`` (``ScriptedAttemptClient`` with ``is_fixture=True``).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stackhand.eval.system_suite import (
    SHARED_QUESTION_LIMIT_OBSERVATION_ID,
    _run_f06_t09_install_failure,
    list_system_variants,
    run_full_system_suite,
    run_system_variant,
    verify_domain_error_resets_both_streaks,
    verify_model_shares_exclude_system_fixtures,
)

TESTS_DIR = Path("tests")


def _specs_by_key() -> dict[tuple[str, str], object]:
    return {(s.test_id, s.variant): s for s in list_system_variants(TESTS_DIR)}


@pytest.mark.asyncio
async def test_all_40_applicable_system_variants_predeclared_and_executed(tmp_path: Path) -> None:
    """Inv 1 & Inv 2: ALL 40 applicable v0.5 system variants pass and scripted fixtures stay outside candidate shares."""
    report = await run_full_system_suite(TESTS_DIR, work_dir=tmp_path / "e11")

    assert report.total_applicable == 40
    assert report.executed == 40
    assert report.passed == 40
    assert report.failed == 0
    assert report.incomplete == 0
    assert report.missing_mandatory == ()
    assert report.release_blocked is False
    assert report.release_incomplete is False

    acceptance_ids = {r.acceptance_id for r in report.results}
    expected_ids = {
        "F06-T01",
        "F06-T02",
        "F06-T03",
        "F06-T04",
        "F06-T05",
        "F06-T06",
        "F06-T07",
        "F06-T08",
        "F06-T09",
        "F06-T12",
        "F06-T18",
    }
    assert expected_ids.issubset(acceptance_ids)
    assert all(r.completeness_verified for r in report.results)
    assert all(r.pre_cleanup_exported for r in report.results)

    # Scripted I06 replies must be strictly excluded from candidate quality/format shares!
    excl = verify_model_shares_exclude_system_fixtures(report)
    assert excl["excluded_cleanly"] is True
    assert excl["candidate_denominator"] == 0
    assert excl["scripted_model_turns"] > 100


@pytest.mark.asyncio
async def test_f06_t01_domain_error_resets_both_invalid_and_over_quota_streaks(tmp_path: Path) -> None:
    """F06-T01: an executed handle returning a real domain error resets BOTH invalid and over-quota streaks."""
    res = await verify_domain_error_resets_both_streaks(work_dir=tmp_path / "dom_reset")
    assert res["invalid_streak_reset_by_domain_error"] is True
    assert res["invalid_domain_error_code"] == "no-data-for-period"
    assert res["quota_streak_reset_by_domain_error"] is True
    assert res["quota_domain_error_code"] == "invalid-param"
    assert res["passed"] is True


@pytest.mark.asyncio
async def test_f06_t01_t02_t03_t04_limits_and_real_h13_curator_install(tmp_path: Path) -> None:
    """F06-T01..T04: invalid calls, over-quota, 3rd answer/reject cap, last_card/deny, and 6th QA + real H13 install."""
    specs = _specs_by_key()

    # F06-T01: three invalid calls -> internal_error, 0 executions, recognized delegate burns 1 quota attempt
    r_inv_a = await run_system_variant(
        specs[("system/infra-failure/04-three-invalid-calls", "A")],  # type: ignore[arg-type]
        work_dir=tmp_path / "t01_a",
    )
    assert r_inv_a.status == "pass"
    assert r_inv_a.details["closed_reason"] == "internal_error"
    assert r_inv_a.details["executed_count"] == 0
    assert r_inv_a.details["rejected_count"] == 3
    assert r_inv_a.details["delegate_quota_spent"] == 1

    # F06-T02: alternating answer-user and reject closes on 3rd reply with answer_limit
    r_ans = await run_system_variant(
        specs[("system/chat-limit/01-third-answer-closes-chat", "default")],  # type: ignore[arg-type]
        work_dir=tmp_path / "t02_default",
    )
    assert r_ans.status == "pass"
    assert r_ans.details["delivered_replies"] == 3
    assert r_ans.details["closed_reason"] == "answer_limit"
    assert r_ans.details["fourth_rejected_409"] is True

    # F06-T03 A & B: last_card (3 revisions, 0 installs) and tag-change deny (0 installs)
    for var, expected_reason in (("A", "last_card"), ("B", "deny")):
        r_cur = await run_system_variant(
            specs[("system/chat-limit/03-curator-last-card-and-deny", var)],  # type: ignore[arg-type]
            work_dir=tmp_path / f"t03_{var}",
        )
        assert r_cur.status == "pass"
        assert r_cur.details["closed_reason"] == expected_reason
        assert r_cur.details["install_calls"] == 0
        assert r_cur.details["records_after"] == 0
        assert r_cur.details["h13_real_installer"] is True

    # F06-T04 C: 5 QA + 6th rejected without new wait + confirmation/deny offered + 1 real H13 install + added!
    r_t04 = await run_system_variant(
        specs[("system/chat-limit/03-curator-last-card-and-deny", "C")],  # type: ignore[arg-type]
        work_dir=tmp_path / "t04_c",
    )
    assert r_t04.status == "pass"
    assert r_t04.details["closed_reason"] == "added"
    assert r_t04.details["public_questions"] == 5
    assert r_t04.details["rejected_qa_count"] == 1
    assert "confirmation" in r_t04.details["tools_after_6th_qa"]
    assert "deny" in r_t04.details["tools_after_6th_qa"]
    assert r_t04.details["install_calls"] == 1
    assert r_t04.details["records_after"] == 1
    assert r_t04.details["h13_real_installer"] is True


@pytest.mark.asyncio
async def test_f06_t05_context_window_boundary_and_model_budget_caps(tmp_path: Path) -> None:
    """F06-T05: exact 57,344 vs 57,345 token boundary and 100/400 physical-send caps with network retry guard."""
    specs = _specs_by_key()

    for var in ("A", "B"):
        r_ctx = await run_system_variant(
            specs[("system/infra-failure/03-context-window-overflow", var)],  # type: ignore[arg-type]
            work_dir=tmp_path / f"t05_ctx_{var}",
        )
        assert r_ctx.status == "pass"
        assert (57344, True) in r_ctx.details["checked_counts"]
        assert (57345, False) in r_ctx.details["checked_counts"]
        assert r_ctx.details["overflow_events"] == 1

    for var in ("work", "work-network", "add", "add-network"):
        r_cap = await run_system_variant(
            specs[("system/model-budget/cap", var)],  # type: ignore[arg-type]
            work_dir=tmp_path / f"t05_{var}",
        )
        assert r_cap.status == "pass"
        assert r_cap.details["closed_reason"] == "model_limit"


@pytest.mark.asyncio
async def test_f06_t06_sse_reconnect_and_stop_hidden_during_install(tmp_path: Path) -> None:
    """F06-T06: SSE disconnect/reconnect yields 1 reply & 0 statuses in archive; Stop hidden during install."""
    specs = _specs_by_key()

    r_sse = await run_system_variant(
        specs[("system/progress/01-status-messages", "C")],  # type: ignore[arg-type]
        work_dir=tmp_path / "t06_sse",
    )
    assert r_sse.status == "pass"
    assert r_sse.details["archive_statuses"] == 0

    for var in ("A", "B", "C"):
        r_stop = await run_system_variant(
            specs[("system/stop/01-stop-button", var)],  # type: ignore[arg-type]
            work_dir=tmp_path / f"t06_stop_{var}",
        )
        assert r_stop.status == "pass"
        if var == "B":
            assert r_stop.details["protected_install_can_stop"] is False
            assert r_stop.details["protected_install_stop_rejected_409"] is True
            assert r_stop.details["protected_install_final_reason"] == "added"


@pytest.mark.asyncio
async def test_f06_t07_and_t08_infra_failures_preflight_422_and_access_lost(tmp_path: Path) -> None:
    """F06-T07 & F06-T08: engine/DB failures, both infra probes (5s retry), bad-ssh 422, and mid-inspection access loss."""
    specs = _specs_by_key()

    # F06-T07: both mandatory infra probes with separate session_id & call_id, 5s interval retry, clarify C
    r_infra_b = await run_system_variant(
        specs[("system/infra-failure/02-handle-exception-vs-unreachable", "B")],  # type: ignore[arg-type]
        work_dir=tmp_path / "t07_infra_b",
    )
    assert r_infra_b.status == "pass"
    assert len(r_infra_b.session_ids) == 2
    assert r_infra_b.session_ids[0] != r_infra_b.session_ids[1]

    # F06-T08: closed port, bad key, insufficient rights -> 422 & zero secret leaks; mid-inspection -> inspection_access_lost
    for tid in (
        "init/e2e/bad-ssh/01-ssh-port-closed",
        "init/e2e/bad-ssh/02-ssh-key-rejected",
        "system/add/insufficient-rights",
        "system/add/access-lost",
    ):
        r_t08 = await run_system_variant(
            specs[(tid, "default")],  # type: ignore[arg-type]
            work_dir=tmp_path / f"t08_{tid.replace('/', '_')}",
        )
        assert r_t08.status == "pass"


@pytest.mark.asyncio
async def test_f06_t09_install_failure_clean_and_residual_with_real_h13(tmp_path: Path) -> None:
    """F06-T09 (Inv 4): real H13 rollback audit BEFORE restoration for clean, residual, and leftover failure guard."""
    specs = _specs_by_key()
    clean_spec = specs[("system/add/install-failure", "clean")]
    res_spec = specs[("system/add/install-failure", "residual")]

    # 1. Clean rollback via real H13 SystemToolkitInstaller
    r_clean = await run_system_variant(clean_spec, work_dir=tmp_path / "t09_clean")  # type: ignore[arg-type]
    assert r_clean.status == "pass"
    assert r_clean.details["h13_real_installer"] is True
    assert r_clean.details["receipt_outcome"] == "failed_clean"
    assert r_clean.details["residual"] == []
    assert r_clean.details["rollback_steps_count"] >= 5
    assert r_clean.details["cleanup_diff_clean"] is True
    assert r_clean.details["foreign_services_preserved"] is True
    assert r_clean.details["records_after"] == 0

    # 2. Residual control via real H13 with locked /etc/telegraf/telegraf.d/stackhand.conf
    r_res = await run_system_variant(res_spec, work_dir=tmp_path / "t09_residual")  # type: ignore[arg-type]
    assert r_res.status == "pass"
    assert r_res.details["h13_real_installer"] is True
    assert r_res.details["receipt_outcome"] == "failed_residual"
    assert "/etc/telegraf/telegraf.d/stackhand.conf" in r_res.details["residual"]
    assert r_res.details["pass_scope"] == "diagnostics_only"
    assert r_res.details["counts_as_clean_install"] is False
    assert r_res.details["counts_as_clean_cleanup"] is False
    assert r_res.details["warning_delivered"] is True
    assert r_res.details["records_after"] == 0

    # 3. Negative guard: unexpected leftover in clean MUST FAIL even after host restore succeeds!
    r_dirty = await _run_f06_t09_install_failure(
        clean_spec,  # type: ignore[arg-type]
        tmp_path / "t09_dirty_clean",
        inject_unexpected_leftover_for_clean=True,
    )
    assert r_dirty.status == "fail"
    assert r_dirty.details["cleanup_diff_clean"] is False


@pytest.mark.asyncio
async def test_f06_t12_shared_observation_id_with_chain03(tmp_path: Path) -> None:
    """F06-T12 (Inv 5): limits/02 closes with question_limit and links via SHARED_QUESTION_LIMIT_OBSERVATION_ID."""
    specs = _specs_by_key()
    r = await run_system_variant(
        specs[("main/node-isolate/orchestrator/limits/02-ask-user-exhausted", "default")],  # type: ignore[arg-type]
        work_dir=tmp_path / "t12",
    )
    assert r.status == "pass"
    assert r.observation_id == SHARED_QUESTION_LIMIT_OBSERVATION_ID
    assert "chain/03::default" in r.shared_with
    assert r.details["closed_reason"] == "question_limit"


@pytest.mark.asyncio
async def test_f06_t18_delete_reachable_unreachable_and_readd_with_real_h13_h14(tmp_path: Path) -> None:
    """F06-T18: real H14 reachable/unreachable delete + archive/neighbors intact + real H13 clean re-add (no OLD-ACC-9)."""
    specs = _specs_by_key()

    r_unreach = await run_system_variant(
        specs[("system/delete/unreachable", "default")],  # type: ignore[arg-type]
        work_dir=tmp_path / "t18_unreach",
    )
    assert r_unreach.status == "pass"
    assert r_unreach.details["h14_real_remover"] is True
    assert r_unreach.details["host_reachable"] is False
    assert r_unreach.details["cleanup_outcome"] == "host_unreachable"
    assert r_unreach.details["old_id_get_status"] == 404
    assert r_unreach.details["remaining_neighbors"] == ["gw-01", "srv-1c", "web-01"]
    assert r_unreach.details["archive_readable"] is True

    for tid in ("system/delete/01-delete-button", "system/memory/readd"):
        r_readd = await run_system_variant(
            specs[(tid, "default")],  # type: ignore[arg-type]
            work_dir=tmp_path / f"t18_{tid.replace('/', '_')}",
        )
        assert r_readd.status == "pass"
        assert r_readd.details["h13_h14_real_lifecycle"] is True
        assert r_readd.details["toolkit_removed_after_delete"] is True
        assert r_readd.details["old_id_404_before_and_after"] is True
        assert r_readd.details["new_server_id"] != r_readd.details["old_server_id"]
        assert r_readd.details["neighbors_preserved"] is True
        assert r_readd.details["archive_readable"] is True
        assert r_readd.details["marker_absent_from_inputs_card_record"] is True
        assert r_readd.details["records_for_ip"] == 1
        assert r_readd.details["install_calls"] == 1

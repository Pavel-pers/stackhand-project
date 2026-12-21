"""Offline unit & acceptance tests for E12 RB scoring, Q18 tolerances, format dedup & summary (F03-T05..T08, T11..T12)."""

from __future__ import annotations

from stackhand.eval.scoring import (
    ChainReportRecord,
    JournalCompleteness,
    MetricObservation,
    NormalizedEvent,
    SystemOutcomeRecord,
    aggregate_leaf_repeat_metric,
    aggregate_mandatory_statuses,
    build_run_summary,
    check_calendar_month_utc,
    check_exact_path,
    check_volumes_window,
    check_window_1h,
    check_window_24h,
    evaluate_allowed_branches,
    evaluate_e2e_state,
    evaluate_local_handle_metrics,
    evaluate_rb_metric,
    score_format_events,
)


def _tool_fin(seq: int, name: str, args: dict, *, role: str = "local", call_id: str | None = None, result: dict | None = None, error: dict | None = None) -> NormalizedEvent:
    payload: dict = {"name": name, "args": args, "outcome": "error" if error else "ok", "executed": True}
    if error:
        payload["error"] = error
    else:
        payload["result"] = result or {}
    return NormalizedEvent(
        event_id=f"ev-{seq}",
        scope_kind="session",
        scope_id="sess-1",
        seq=seq,
        kind="tool.finished",
        role=role,
        turn_id=f"t-{seq}",
        call_id=call_id or f"c-{seq}",
        model_call_id=f"mc-{seq}",
        payload=payload,
    )


def test_f03_t05_mr1e_branch_atomicity_and_missing_mandatory_read() -> None:
    """F03-T05: MR-1e volumes_usage with/without host.dir_sizes({}), missing mandatory read, branch atomicity."""
    mr1e_spec = {
        "required_handles": ["host.volumes_usage"],
        "optional_handles": ["host.dir_sizes"],
        "terminal_action": "answer",
        "args_spec": {
            "host.volumes_usage": {
                "only_argument": "window",
                "window_end": "2026-10-27T10:00:00+03:00",
                "min_duration_days": 14,
            }
        },
    }
    complete = JournalCompleteness(complete=True, scope_id="sess-1", start_seq=1, end_seq=3)

    # 1. Short branch: host.volumes_usage(19d window) + answer -> BOTH pass, NO spurious host.dir_sizes check!
    short_events = [
        _tool_fin(
            1,
            "host.volumes_usage",
            {"window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
        ),
        _tool_fin(2, "answer", {"text": "Полная сводка по трём томам."}),
    ]
    res_short = evaluate_local_handle_metrics(events=short_events, spec=mr1e_spec, completeness=complete)
    assert res_short["local-handle-choice"].status == "pass"
    assert res_short["local-handle-args"].status == "pass"
    assert res_short["local-handle-args"].branch == "short_mandatory_only"
    assert res_short["local-handle-args"].details["checked_arg_handles"] == ["host.volumes_usage"]

    # 2. Extended branch: host.volumes_usage + optional host.dir_sizes({}) + answer -> BOTH pass!
    ext_events = [
        _tool_fin(
            1,
            "host.volumes_usage",
            {"window": {"start": "2026-10-13T10:00:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
        ),
        _tool_fin(2, "host.dir_sizes", {}),
        _tool_fin(3, "answer", {"text": "Сводка с размерами каталогов."}),
    ]
    res_ext = evaluate_local_handle_metrics(events=ext_events, spec=mr1e_spec, completeness=complete)
    assert res_ext["local-handle-choice"].status == "pass"
    assert res_ext["local-handle-args"].status == "pass"
    assert res_ext["local-handle-args"].branch == "extended_with_optional"
    assert set(res_ext["local-handle-args"].details["checked_arg_handles"]) == {
        "host.volumes_usage",
        "host.dir_sizes",
    }

    # Extended branch with bad host.dir_sizes args -> fails local-handle-args!
    ext_bad_dir = [
        ext_events[0],
        _tool_fin(2, "host.dir_sizes", {"path": "/var"}),
        ext_events[2],
    ]
    res_bad_dir = evaluate_local_handle_metrics(events=ext_bad_dir, spec=mr1e_spec, completeness=complete)
    assert res_bad_dir["local-handle-choice"].status == "pass"
    assert res_bad_dir["local-handle-args"].status == "fail"

    # Extra argument on host.volumes_usage violates only_argument="window" -> fails local-handle-args
    extra_arg = [
        _tool_fin(
            1,
            "host.volumes_usage",
            {
                "window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"},
                "mount": "/",
            },
        ),
        short_events[1],
    ]
    res_extra = evaluate_local_handle_metrics(events=extra_arg, spec=mr1e_spec, completeness=complete)
    assert res_extra["local-handle-args"].status == "fail"

    # 3. Missing mandatory read on complete journal (only host.dir_sizes + answer) -> fails BOTH choice AND args!
    missing_mandatory = [
        _tool_fin(1, "host.dir_sizes", {}),
        _tool_fin(2, "answer", {"text": "Только каталоги."}),
    ]
    res_miss = evaluate_local_handle_metrics(events=missing_mandatory, spec=mr1e_spec, completeness=complete)
    assert res_miss["local-handle-choice"].status == "fail"
    assert res_miss["local-handle-args"].status == "fail"

    # 4. Branch atomicity: never combine partial conditions across two branches!
    branches = [
        {"name": "branch-A", "required_handles": ["host.volumes_usage"], "terminal_action": "answer"},
        {"name": "branch-B", "required_handles": ["host.dir_sizes"], "terminal_action": "escalate"},
    ]
    # Uses branch-A handle with branch-B terminal -> MUST fail!
    stitched = [
        short_events[0],
        _tool_fin(2, "escalate", {"kind": "ambiguous", "text": "..."}),
    ]
    res_stitched = evaluate_allowed_branches(
        metric="local-handle-choice", events=stitched, branches=branches, completeness=complete
    )
    assert res_stitched.status == "fail"


def test_f03_t06_q18_tolerances_on_and_beyond_boundaries() -> None:
    """F03-T06: Q18 tolerances on exact boundary (inclusive) and 1s beyond boundary (fail)."""
    ref = "2026-10-27T10:00:00Z"

    # 24h ±15m inclusive
    assert check_window_24h({"start": "2026-10-26T09:45:00Z", "end": "2026-10-27T10:15:00Z"}, ref)[0] is True
    assert check_window_24h({"start": "2026-10-26T10:15:00Z", "end": "2026-10-27T09:45:00Z"}, ref)[0] is True
    assert check_window_24h({"start": "2026-10-26T09:44:59Z", "end": "2026-10-27T10:00:00Z"}, ref)[0] is False
    assert check_window_24h({"start": "2026-10-26T10:00:00Z", "end": "2026-10-27T10:15:01Z"}, ref)[0] is False

    # 1h ±5m inclusive
    assert check_window_1h({"start": "2026-10-27T08:55:00Z", "end": "2026-10-27T10:05:00Z"}, ref)[0] is True
    assert check_window_1h({"start": "2026-10-27T09:05:00Z", "end": "2026-10-27T09:55:00Z"}, ref)[0] is True
    assert check_window_1h({"start": "2026-10-27T08:54:59Z", "end": "2026-10-27T10:00:00Z"}, ref)[0] is False
    assert check_window_1h({"start": "2026-10-27T09:00:00Z", "end": "2026-10-27T10:05:01Z"}, ref)[0] is False

    # Calendar month exact UTC boundaries (equivalent timezone offsets equal!)
    assert check_calendar_month_utc(
        {"start": "2026-09-01T00:00:00Z", "end": "2026-10-01T00:00:00Z"}, 2026, 9
    )[0] is True
    assert check_calendar_month_utc(
        {"start": "2026-09-01T03:00:00+03:00", "end": "2026-10-01T03:00:00+03:00"}, 2026, 9
    )[0] is True
    # Local +03:00 midnight is 2026-08-31T21:00:00Z -> NOT UTC month boundary -> FAILS!
    assert check_calendar_month_utc(
        {"start": "2026-09-01T00:00:00+03:00", "end": "2026-10-01T00:00:00+03:00"}, 2026, 9
    )[0] is False
    assert check_calendar_month_utc(
        {"start": "2026-09-01T00:00:01Z", "end": "2026-10-01T00:00:00Z"}, 2026, 9
    )[0] is False

    # Volumes window >= 14d inclusive, end at query time (equivalent offsets equal)
    assert check_volumes_window(
        {"start": "2026-10-13T13:00:00+03:00", "end": "2026-10-27T13:00:00+03:00"}, ref, min_days=14
    )[0] is True
    assert check_volumes_window(
        {"start": "2026-10-13T10:00:01Z", "end": "2026-10-27T10:00:00Z"}, ref, min_days=14
    )[0] is False
    assert check_volumes_window(
        {"start": "2026-10-08T10:00:00Z", "end": "2026-10-27T10:01:00Z"}, ref, min_days=14
    )[0] is False

    # Exact path check
    assert check_exact_path("/backup/pg", "/backup/pg")[0] is True
    assert check_exact_path("/backup/pg/", "/backup/pg")[0] is False
    assert check_exact_path("/backup", "/backup/pg")[0] is False


def test_f03_t07_reject_contrast_role_substitutions_and_mr4_semantic_resolution() -> None:
    """F03-T07: 1/2 reject contrast, wrong addressee/tag/conflict pair, MR-4 ask-user(question) semantic resolution."""
    complete = JournalCompleteness(complete=True, scope_id="sess-1", start_seq=1, end_seq=1)

    # 1. Correct reject + false reject on contrast -> orch-not-in-scope = 1/2
    r_correct = evaluate_rb_metric(
        metric="orch-not-in-scope",
        events=[_tool_fin(1, "reject", {"text": "Не поддерживается."}, role="orchestrator")],
        spec={"expected_action": "reject"},
        completeness=complete,
    )
    r_false = evaluate_rb_metric(
        metric="orch-not-in-scope",
        events=[_tool_fin(1, "reject", {"text": "Ложный отказ."}, role="orchestrator")],
        spec={"expected_action": "delegate"},
        completeness=complete,
    )
    assert r_correct.status == "pass"
    assert r_false.status == "fail"
    rej_row = aggregate_leaf_repeat_metric(
        "orch-not-in-scope",
        [
            MetricObservation("t-rej-pos", "a" * 64, "default", 1, "orch-not-in-scope", r_correct.status),
            MetricObservation("t-rej-contrast", "b" * 64, "default", 1, "orch-not-in-scope", r_false.status),
        ],
    )
    assert rej_row.numerator == 1 and rej_row.denominator == 2 and rej_row.value == 0.5

    # 2. Wrong addressee fails orch-agent-choice
    r_addr = evaluate_rb_metric(
        metric="orch-agent-choice",
        events=[_tool_fin(1, "delegate", {"server-name": "web-01", "prompt": "Диски"}, role="orchestrator")],
        spec={"required_server": "srv-1c", "prohibited_servers": ["web-01"]},
        completeness=complete,
    )
    assert r_addr.status == "fail"

    # 3. Wrong inspector tag fails insp-fields
    r_insp = evaluate_rb_metric(
        metric="insp-fields",
        events=[
            _tool_fin(
                1,
                "submit",
                {
                    "tags": ["host", "docker"],
                    "full-desc": "Описание",
                    "tags-full-desc": {"host": "Ubuntu", "docker": "Контейнеры"},
                },
                role="inspector",
            )
        ],
        spec={"expected_tags": ["host", "web", "unsupported:1c", "unsupported:db"]},
        completeness=complete,
    )
    assert r_insp.status == "fail" and r_insp.slice_key == "tags"

    # 4. Wrong curator conflict pair fails cur-conflict
    r_cur = evaluate_rb_metric(
        metric="cur-conflict",
        events=[
            _tool_fin(
                1,
                "QA",
                {"question": "Конфликт с сервером gw-01 — уточните адрес."},
                role="curator",
            )
        ],
        spec={
            "expected_action": "QA",
            "conflict_pairs": [["cafe-new", "cafe-05"]],
            "all_servers": ["cafe-new", "cafe-05", "gw-01"],
        },
        completeness=complete,
    )
    assert r_cur.status == "fail"

    # 5. MR-4 ask-user(question): NO candidates field; description-based -> incomplete until resolved;
    #    proven omission in complete text -> fail!
    mr4_spec = {
        "expected_action": "ask-user",
        "expected_servers": ["srv-1c", "acc-01"],
        "server_bindings": {
            "srv-1c": {"ip": "10.0.1.12"},
            "acc-01": {"ip": "10.0.1.13"},
            "web-01": {"ip": "10.0.1.11"},
        },
    }

    # Fabricated candidates field rejected!
    r_bad_schema = evaluate_rb_metric(
        metric="orch-clarify-A",
        events=[
            _tool_fin(
                1,
                "ask-user",
                {"question": "srv-1c или acc-01?", "candidates": ["srv-1c", "acc-01"]},
                role="orchestrator",
            )
        ],
        spec=mr4_spec,
        completeness=complete,
    )
    assert r_bad_schema.status == "fail"

    # Description-based server references without explicit srv-1c/acc-01 names -> incomplete!
    desc_ev = [
        _tool_fin(
            1,
            "ask-user",
            {
                "question": (
                    "Уточните, на каком сервере проверить место: на сервере 1С с Бухгалтерией и ЗУП "
                    "или на сервере с Docker-микросервисами бухгалтерии?"
                )
            },
            role="orchestrator",
        )
    ]
    r_pending = evaluate_rb_metric(
        metric="orch-clarify-A",
        events=desc_ev,
        spec=mr4_spec,
        completeness=complete,
    )
    assert r_pending.status == "incomplete"
    assert r_pending.reason == "pending_semantic_resolution"

    # Once semantic resolution maps the descriptions to {srv-1c, acc-01} -> pass!
    r_resolved = evaluate_rb_metric(
        metric="orch-clarify-A",
        events=desc_ev,
        spec=mr4_spec,
        completeness=complete,
        semantic_resolution={"resolved_servers": ["srv-1c", "acc-01"]},
    )
    assert r_resolved.status == "pass"

    # Proven omission in complete text (no alternatives offered / only one server named) -> fail!
    r_omitted = evaluate_rb_metric(
        metric="orch-clarify-A",
        events=[
            _tool_fin(
                1,
                "ask-user",
                {"question": "Уточните, пожалуйста, какой именно сервер вас интересует?"},
                role="orchestrator",
            )
        ],
        spec=mr4_spec,
        completeness=complete,
    )
    assert r_omitted.status == "fail"

    # Separate orch-clarify-A / B / C verification
    r_b = evaluate_rb_metric(
        metric="orch-clarify-B",
        events=[_tool_fin(3, "ask-user", {"question": "Что проверить?"}, role="orchestrator")],
        prior_events=[
            NormalizedEvent(
                event_id="p-1",
                scope_kind="session",
                scope_id="sess-1",
                seq=1,
                kind="agent.finished",
                parent_call_id="del-1",
                payload={"result": {"kind": "ambiguous", "text": "Выбор между двумя ручками"}},
            )
        ],
        spec={"expected_action": "ask-user"},
        completeness=complete,
    )
    r_c = evaluate_rb_metric(
        metric="orch-clarify-C",
        events=[_tool_fin(3, "ask-user", {"question": "srv-1c недоступен."}, role="orchestrator")],
        prior_events=[
            _tool_fin(
                1,
                "delegate",
                {"server-name": "srv-1c", "prompt": "Диски"},
                role="orchestrator",
                call_id="del-c",
                error={"code": "infra", "subcode": "timeout", "comment": "timeout", "example": "retry"},
            )
        ],
        spec={"expected_action": "ask-user", "server": "srv-1c", "infra_subcode": "timeout", "forbid_child_agent_start": True},
        completeness=complete,
    )
    assert r_b.status == "pass"
    assert r_c.status == "pass"


def test_f03_t08_format_checks_and_deduplication() -> None:
    """F03-T08: (0,0) text, (1,0) bad arg type, (1,1) valid over quota (executed=0), dedup, exclude preflight/failed/I06."""
    events = [
        # 1. Text instead of call -> (0, 0), executed=0
        NormalizedEvent("e1", "session", "s1", 1, "model.finished", role="local", model_call_id="mc-text", payload={"status": "ok", "expected_tool": True}),
        NormalizedEvent("e2", "session", "s1", 2, "tool.rejected", role="local", model_call_id="mc-text", payload={"reason": "no_tool_call", "format_valid": False, "fmt_json": False, "fmt_schema": False}),
        # 2. Bad argument type -> (1, 0), executed=0
        NormalizedEvent("e3", "session", "s1", 3, "model.finished", role="local", model_call_id="mc-badtype", payload={"status": "ok", "expected_tool": True}),
        NormalizedEvent("e4", "session", "s1", 4, "tool.rejected", role="local", model_call_id="mc-badtype", payload={"reason": "wrong_type", "name": "host.load_profile", "format_valid": False, "fmt_json": True, "fmt_schema": False}),
        # 3. Valid call over quota -> (1, 1), executed=0
        NormalizedEvent("e5", "session", "s1", 5, "model.finished", role="local", model_call_id="mc-quota", payload={"status": "ok", "expected_tool": True}),
        NormalizedEvent("e6", "session", "s1", 6, "tool.rejected", role="local", model_call_id="mc-quota", payload={"reason": "quota_exceeded", "name": "host.volumes_usage", "format_valid": True, "fmt_json": True, "fmt_schema": True}),
        # 4. Exact duplicate delivery of mc-quota -> MUST be counted ONCE!
        NormalizedEvent("e6", "session", "s1", 6, "tool.rejected", role="local", model_call_id="mc-quota", payload={"reason": "quota_exceeded", "name": "host.volumes_usage", "format_valid": True, "fmt_json": True, "fmt_schema": True}),
        NormalizedEvent("e6-dup2", "session", "s1", 7, "tool.rejected", role="local", model_call_id="mc-quota", payload={"reason": "quota_exceeded", "name": "host.volumes_usage", "format_valid": True, "fmt_json": True, "fmt_schema": True}),
        # 5. Preflight refusal -> excluded from denominator!
        NormalizedEvent("e8", "session", "s1", 8, "model.preflight", role="local", model_call_id="mc-preflight", payload={"sent": False, "reason": "context_overflow"}),
        # 6. Network failure without reply -> excluded from denominator!
        NormalizedEvent("e9", "session", "s1", 9, "model.finished", role="local", model_call_id="mc-netfail", payload={"status": "network", "expected_tool": True}),
        # 7. Scripted I06 fixture model call -> excluded from candidate denominator!
        NormalizedEvent("e10", "session", "s1", 10, "model.finished", role="orchestrator", model_call_id="mc-scripted", is_fixture=True, fixture_ref="i06", payload={"status": "ok", "expected_tool": True}),
        NormalizedEvent("e11", "session", "s1", 11, "tool.finished", role="orchestrator", model_call_id="mc-scripted", is_fixture=True, fixture_ref="i06", payload={"name": "ask-user", "args": {"question": "?"}, "outcome": "ok"}),
    ]

    rep = score_format_events(events)
    assert rep.candidate_denominator == 3
    by_mc = {r.model_call_id: r for r in rep.candidate_records}
    assert (by_mc["mc-text"].fmt_json, by_mc["mc-text"].fmt_schema, by_mc["mc-text"].executed) == (0, 0, 0)
    assert (by_mc["mc-badtype"].fmt_json, by_mc["mc-badtype"].fmt_schema, by_mc["mc-badtype"].executed) == (1, 0, 0)
    assert (by_mc["mc-quota"].fmt_json, by_mc["mc-quota"].fmt_schema, by_mc["mc-quota"].executed) == (1, 1, 0)
    assert rep.fmt_json_numerator == 2
    assert rep.fmt_schema_numerator == 1
    assert len(rep.scripted_records) == 1
    assert rep.excluded_preflight_count == 1
    assert rep.excluded_failed_send_count == 1
    assert rep.duplicate_events_collapsed >= 2


def test_f03_t11_e2e_state_vs_composite_chain_break_and_lost_journal() -> None:
    """F03-T11: 2 e2e (2/2 state, 1/2 overall, node shares untouched), proven chain break -> fail w/o judge, lost journal -> incomplete."""
    complete = JournalCompleteness(complete=True, scope_id="e2e-1", start_seq=1, end_seq=3)

    # Two e2e runs with valid state, one failing final judge
    ok_events = [
        _tool_fin(1, "delegate", {"server-name": "srv-1c", "prompt": "CPU"}, role="orchestrator"),
        _tool_fin(2, "host.load_profile", {"window": {}}, role="local"),
        _tool_fin(3, "answer-user", {"text": "Ответ."}, role="orchestrator"),
    ]
    st1 = evaluate_e2e_state(
        events=ok_events,
        expected_state={"target_server": "srv-1c", "required_handles": ["host.load_profile"]},
        completeness=complete,
    )
    st2 = evaluate_e2e_state(
        events=ok_events,
        expected_state={"target_server": "srv-1c", "required_handles": ["host.load_profile"]},
        completeness=complete,
    )
    assert st1.status == "pass" and st1.skip_judge is False
    assert st2.status == "pass" and st2.skip_judge is False

    e2e_obs = [
        MetricObservation("main/e2e/info/01", "a" * 64, "default", 1, "e2e-expected-state", st1.status, kind="e2e"),
        MetricObservation("main/e2e/info/01", "a" * 64, "default", 1, "e2e", aggregate_mandatory_statuses([st1.status, "pass"]), kind="e2e"),
        MetricObservation("main/e2e/info/02", "b" * 64, "default", 1, "e2e-expected-state", st2.status, kind="e2e"),
        MetricObservation("main/e2e/info/02", "b" * 64, "default", 1, "e2e", aggregate_mandatory_statuses([st2.status, "fail"]), kind="e2e"),
        # E2E diagnostic node link MUST NOT contaminate node-isolate shares!
        MetricObservation(
            "main/e2e/info/02",
            "b" * 64,
            "default",
            1,
            "local-handle-choice",
            "fail",
            kind="e2e",
            is_e2e_diagnostic_link=True,
        ),
        # Standalone node-isolate observation stays 1/1!
        MetricObservation("main/node-isolate/local/handle-choice/01", "c" * 64, "default", 1, "local-handle-choice", "pass"),
    ]
    summary = build_run_summary(run_id="t11", observations=e2e_obs)
    assert summary["e2e_metrics"]["e2e-expected-state"]["numerator"] == 2
    assert summary["e2e_metrics"]["e2e-expected-state"]["denominator"] == 2
    assert summary["e2e_metrics"]["e2e"]["numerator"] == 1
    assert summary["e2e_metrics"]["e2e"]["denominator"] == 2
    assert summary["primary_metrics"]["local-handle-choice"]["numerator"] == 1
    assert summary["primary_metrics"]["local-handle-choice"]["denominator"] == 1

    # Proven chain break before mandatory final reply -> BOTH fail AND skip_judge=True (ZERO judge call!)
    broken_events = [
        _tool_fin(1, "delegate", {"server-name": "srv-1c", "prompt": "CPU"}, role="orchestrator"),
        NormalizedEvent("e-close", "session", "e2e-break", 2, "session.closed", payload={"reason": "internal_error"}),
    ]
    st_broken = evaluate_e2e_state(
        events=broken_events,
        expected_state={"target_server": "srv-1c", "final_action": "answer-user"},
        completeness=JournalCompleteness(complete=True, scope_id="e2e-break", start_seq=1, end_seq=2),
        mandatory_final_required=True,
    )
    assert st_broken.status == "fail"
    assert st_broken.skip_judge is True
    assert aggregate_mandatory_statuses([st_broken.status, "incomplete"]) == "fail"

    # Lost journal -> incomplete (NOT fail!)
    lost = JournalCompleteness(complete=False, scope_id="e2e-lost", reason="lost_journal")
    st_lost = evaluate_e2e_state(
        events=[],
        expected_state={"target_server": "srv-1c", "final_action": "answer-user"},
        completeness=lost,
    )
    assert st_lost.status == "incomplete"
    assert st_lost.model_error is False
    assert aggregate_mandatory_statuses([st_lost.status]) == "incomplete"


def test_f03_t12_five_repeats_fail_dominates_incomplete_then_fix_yields_null() -> None:
    """F03-T12: Across 5 repeats, fail B + lose A in same repeat -> 4/5; fix B while A stays missing -> 4/5 evaluated, value=None."""
    tid = "main/node-isolate/orchestrator/example-ab"
    expected_units = [(tid, r, ("A", "B")) for r in range(1, 6)]

    # Case 1: Repeats 1,2,4,5 pass both A & B; Repeat 3 has B=fail and A missing (incomplete)!
    obs_case1: list[MetricObservation] = []
    for r in range(1, 6):
        if r == 3:
            obs_case1.append(MetricObservation(tid, "a" * 64, "B", r, "orch-agent-choice", "fail"))
            # Variant A evaluation lost in repeat 3!
        else:
            obs_case1.append(MetricObservation(tid, "a" * 64, "A", r, "orch-agent-choice", "pass"))
            obs_case1.append(MetricObservation(tid, "a" * 64, "B", r, "orch-agent-choice", "pass"))

    row1 = aggregate_leaf_repeat_metric("orch-agent-choice", obs_case1, expected_units=expected_units)
    assert row1.applicable == 5
    assert row1.evaluated == 5
    assert row1.passed == 4
    assert row1.failed == 1
    assert row1.incomplete == 0
    assert row1.numerator == 4
    assert row1.denominator == 5
    assert row1.value == 0.8

    # Case 2: Fix B to pass in repeat 3 while A remains missing -> 4 of 5 evaluated, value=None with reason!
    obs_case2 = [
        MetricObservation(o.test_id, o.test_hash, o.variant, o.repeat, o.metric, "pass" if (o.repeat == 3 and o.variant == "B") else o.status)
        for o in obs_case1
    ]
    row2 = aggregate_leaf_repeat_metric("orch-agent-choice", obs_case2, expected_units=expected_units)
    assert row2.applicable == 5
    assert row2.evaluated == 4
    assert row2.passed == 4
    assert row2.failed == 0
    assert row2.incomplete == 1
    assert row2.numerator == 4
    assert row2.denominator == 5
    assert row2.value is None
    assert row2.reason is not None and "4/5" in row2.reason


def test_summary_separates_diagnostics_system_chains_and_null_reasons() -> None:
    """Inv 9: 7 diagnostic metrics without primary thresholds, zero-denom/unknown null, system & chain sections."""
    diag_names = [
        "insp-checklist",
        "cur-deny",
        "cur-fields",
        "judge-readability",
        "judge-orch-refusal",
        "judge-cur-summary",
        "judge-cur-deny",
    ]
    obs = [
        MetricObservation(f"t-{m}", "a" * 64, "default", 1, m, "fail", is_diagnostic=True)
        for m in diag_names
    ]
    summary = build_run_summary(
        run_id="sep-test",
        observations=obs,
        expected_units_by_metric={"orch-clarify-A": []},  # zero applicable -> null
        coverage_known_by_metric={"orch-clarify-B": False},  # unknown coverage -> null
        system_outcomes=[
            SystemOutcomeRecord("sys/01", "b" * 64, "default", 1, "fail", reason="queue_exhausted"),
            SystemOutcomeRecord("sys/02", "c" * 64, "default", 1, "incomplete", reason="missing_seed"),
        ],
        chain_reports=[
            ChainReportRecord("chain/05", "d" * 64, "default", 1, "pass", passed_turns=2, total_turns=2, last_proven_turn=1),
        ],
    )
    assert set(summary["diagnostic_metrics"].keys()) == set(diag_names)
    for m in diag_names:
        row = summary["diagnostic_metrics"][m]
        assert row["target"] is None
        assert row["absolute_alert"] is None
        assert row["below_target"] is None
        assert row["below_absolute_alert"] is None

    assert summary["primary_metrics"]["orch-clarify-A"]["value"] is None
    assert summary["primary_metrics"]["orch-clarify-A"]["reason"] == "no_applicable_observations"
    assert summary["primary_metrics"]["orch-clarify-B"]["value"] is None
    assert summary["primary_metrics"]["orch-clarify-B"]["reason"] == "unknown_applicability_or_coverage"
    assert summary["system"]["release_blocked"] is True
    assert summary["system"]["release_incomplete"] is True
    assert summary["chains"]["passed"] == 1


# ---------------------------------------------------------------------------
# EV-01 Bug 1 regression tests: evaluate_rb_metric("insp-checklist", ...)
# ---------------------------------------------------------------------------


def test_insp_checklist_passes_with_tags_and_declared_paths() -> None:
    """``insp-checklist`` delegates cleanly to ``evaluate_trajectory(..., declared_paths=...)`` and ``.complete``."""
    base_handles = [
        "insp.hardware",
        "insp.os_packages",
        "insp.services_processes",
        "insp.ports",
        "insp.volumes",
        "insp.scheduler",
        "insp.backup_jobs",
        "insp.account_rights",
        "insp.web_sites",
        "insp.web_logs",
    ]
    events = [
        _tool_fin(idx, h, {}, role="inspector")
        for idx, h in enumerate(base_handles, start=1)
    ] + [
        _tool_fin(11, "insp.path_check", {"path": "/backup/pg"}, role="inspector"),
        _tool_fin(12, "insp.path_check", {"path": "/var/log/app"}, role="inspector"),
        _tool_fin(13, "insp.path_check", {"path": "/srv/data"}, role="inspector"),
    ]
    res = evaluate_rb_metric(
        metric="insp-checklist",
        events=events,
        spec={
            "tags": ["host", "web"],
            "declared_paths": ["/srv/data"],
            "form_backup_paths": ["/backup/pg"],
            "form_log_paths": ["/var/log/app"],
        },
    )
    assert res.status == "pass", res.reason


def test_insp_checklist_fails_on_missing_handle_or_declared_path_or_invalid_handle() -> None:
    """Missing tag-family handle, missing declared_path, or invalid inspector handle fails ``insp-checklist``."""
    # Missing insp.docker_containers and /backup/pg path_check
    partial_events = [
        _tool_fin(1, "insp.hardware", {}, role="inspector"),
        _tool_fin(2, "insp.os_packages", {}, role="inspector"),
        _tool_fin(3, "insp.services_processes", {}, role="inspector"),
        _tool_fin(4, "insp.ports", {}, role="inspector"),
        _tool_fin(5, "insp.volumes", {}, role="inspector"),
        _tool_fin(6, "insp.scheduler", {}, role="inspector"),
        _tool_fin(7, "insp.backup_jobs", {}, role="inspector"),
        _tool_fin(8, "insp.account_rights", {}, role="inspector"),
    ]
    res_missing = evaluate_rb_metric(
        metric="insp-checklist",
        events=partial_events,
        spec={
            "tags": ["host", "docker"],
            "declared_paths": ["/backup/pg"],
        },
    )
    assert res_missing.status == "fail"
    assert res_missing.model_error is True
    missing_pairs = {(m["handle"], m["path"]) for m in res_missing.details["missing"]}
    assert ("insp.docker_containers", None) in missing_pairs
    assert ("insp.path_check", "/backup/pg") in missing_pairs

    # Complete required calls + one invalid inspector handle -> traj.complete is False -> fail!
    with_invalid = partial_events + [
        _tool_fin(9, "insp.docker_containers", {}, role="inspector"),
        _tool_fin(10, "insp.path_check", {"path": "/backup/pg"}, role="inspector"),
        _tool_fin(11, "insp.nonexistent_handle", {}, role="inspector"),
    ]
    res_invalid = evaluate_rb_metric(
        metric="insp-checklist",
        events=with_invalid,
        spec={
            "tags": ["host", "docker"],
            "declared_paths": ["/backup/pg"],
        },
    )
    assert res_invalid.status == "fail"
    assert res_invalid.model_error is True
    assert res_invalid.details.get("invalid_handles") == ["insp.nonexistent_handle"]

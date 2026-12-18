"""Acceptance tests for U13: operational SLI SQL, latency P50/P95, role input lengths, and GPU cost (U-P3-T03..T09)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore
from stackhand.app.metrics import (
    MINIMAL_PATH_P95_BUDGET_S,
    compute_latency_stats,
    compute_percentile,
    compute_resource_stats,
    compute_sli_report,
)


def test_u_p3_t03_weekly_sli_dedup_feedback_and_closures(tmp_path: Path) -> None:
    """U-P3-T03: 3 valid + 1 text-instead-of-tool (75%), 2/3 non-crash closures, 2 dedup dislikes."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't03.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="client", series_id="week-t03")

        # Session 1 (closed by stopped): 3 valid model responses + 1 text-instead-of-tool.
        store.open_session("s-stop", mode="work", ts="2026-10-20T09:00:00Z")
        for idx in range(1, 4):
            store.record_model_finished(
                "s-stop",
                role="local",
                turn_id=f"t-ok-{idx}",
                model_call_id=f"mc-ok-{idx}",
                attempt_no=1,
                status="ok",
                elapsed_ns=1_000_000_000,
                expected_tool=True,
                format_valid=True,
                output={"tool_calls": [{"id": f"c-{idx}", "name": "host.now_resources", "args": {}}]},
                ts=f"2026-10-20T09:0{idx}:00Z",
            )
        # 4th reply: plain text instead of expected tool call -> format_valid=False via tool.rejected.
        store.record_model_finished(
            "s-stop",
            role="local",
            turn_id="t-text",
            model_call_id="mc-text",
            attempt_no=1,
            status="ok",
            elapsed_ns=1_000_000_000,
            expected_tool=True,
            format_valid=None,
            output={"content": "Обычный текст вместо вызова ручки"},
            ts="2026-10-20T09:04:00Z",
        )
        store.record_tool_rejected(
            "s-stop",
            reason="text_instead_of_tool",
            format_valid=False,
            fmt_json=False,
            fmt_schema=False,
            role="local",
            turn_id="t-text",
            model_call_id="mc-text",
            ts="2026-10-20T09:04:01Z",
        )
        msg_1, _ = store.record_message(
            "s-stop",
            speaker="assistant",
            text="Ответ 1",
            ts="2026-10-20T09:05:00Z",
        )
        store.close_session("s-stop", reason="stopped", ts="2026-10-20T09:06:00Z")

        # Deliver the SAME negative feedback twice with identical command_id -> must count ONCE!
        fb_first = store.record_feedback(
            "s-stop",
            command_id="cmd-fb-dup",
            message_id=msg_1,
            rating="down",
            comment="Неполный ответ",
            ts="2026-10-20T09:07:00Z",
        )
        fb_retry = store.record_feedback(
            "s-stop",
            command_id="cmd-fb-dup",
            message_id=msg_1,
            rating="down",
            comment="Неполный ответ",
            ts="2026-10-20T09:07:05Z",
        )
        assert fb_first.deduplicated is False
        assert fb_retry.deduplicated is True

        # Session 2 (closed by answer_limit) + second distinct dislike.
        store.open_session("s-limit", mode="work", ts="2026-10-21T10:00:00Z")
        msg_2, _ = store.record_message(
            "s-limit",
            speaker="assistant",
            text="Ответ 2",
            ts="2026-10-21T10:01:00Z",
        )
        store.close_session("s-limit", reason="answer_limit", ts="2026-10-21T10:02:00Z")
        store.record_feedback(
            "s-limit",
            command_id="cmd-fb-2",
            message_id=msg_2,
            rating="down",
            ts="2026-10-21T10:03:00Z",
        )

        # Session 3 (closed by internal_error).
        store.open_session("s-crash", mode="work", ts="2026-10-22T11:00:00Z")
        store.close_session("s-crash", reason="internal_error", ts="2026-10-22T11:01:00Z")

        report = compute_sli_report(
            engine,
            env="client",
            from_utc="2026-10-19T00:00:00Z",
            to_utc="2026-10-26T00:00:00Z",
            series_id="week-t03",
        )
        assert report.valid_pct == pytest.approx(75.0)
        assert report.valid_numerator == 3
        assert report.valid_denominator == 4
        assert report.completed_pct == pytest.approx(200.0 / 3.0)
        assert report.completed_numerator == 2
        assert report.closed_sessions_count == 3
        assert report.opened_sessions_count == 3
        assert report.unclosed_sessions_count == 0
        assert report.dislikes == 2
        assert report.feedback_total == 2
        assert report.incomplete_metrics == {}
        assert report.dislikes_within_budget is True
    finally:
        engine.dispose()


def test_u_p3_t04_preflight_not_sent_network_retry_and_quota_rejection(tmp_path: Path) -> None:
    """U-P3-T04: Pre-send reject + network retry + valid call over quota -> 2 attempts, 1 reply, 100%, 0 execs."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't04.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval", series_id="series-t04")
        sid = "s-t04"
        store.open_session(sid, mode="work", ts="2026-10-20T10:00:00Z")

        # 1. Pre-send rejection (overflow before POST): zero physical attempts, zero replies.
        store.record_model_preflight(
            sid,
            model_call_id="mc-presend",
            sent=False,
            reason="context_overflow",
            input_tokens=60000,
            attempts_sent=0,
            reserve=8192,
            context_limit=65536,
            role="orchestrator",
            turn_id="t-pre",
            ts="2026-10-20T10:00:05Z",
        )

        # 2. Attempt 1: network error (no reply) -> attempt 2: ok reply with valid tool call rejected over quota.
        store.record_model_started(
            sid,
            role="local",
            turn_id="t-quota",
            model_call_id="mc-retry",
            attempt_no=1,
            model_input={"messages": []},
            sent_http_json={"model": "qwen3"},
            ts="2026-10-20T10:01:00Z",
        )
        store.record_model_finished(
            sid,
            role="local",
            turn_id="t-quota",
            model_call_id="mc-retry",
            attempt_no=1,
            status="network",
            elapsed_ns=400_000_000,
            expected_tool=True,
            format_valid=None,
            error_detail="Connection reset",
            ts="2026-10-20T10:01:00.400000Z",
        )
        store.record_model_started(
            sid,
            role="local",
            turn_id="t-quota",
            model_call_id="mc-retry",
            attempt_no=2,
            model_input={"messages": []},
            sent_http_json={"model": "qwen3"},
            ts="2026-10-20T10:01:02Z",
        )
        store.record_model_finished(
            sid,
            role="local",
            turn_id="t-quota",
            model_call_id="mc-retry",
            attempt_no=2,
            status="ok",
            elapsed_ns=900_000_000,
            expected_tool=True,
            format_valid=None,  # Linked via tool.rejected(reason='limit', format_valid=True)
            output={"tool_calls": [{"id": "c-over", "name": "host.now_resources", "args": {}}]},
            ts="2026-10-20T10:01:02.900000Z",
        )
        store.record_tool_rejected(
            sid,
            call_id="c-over",
            name="host.now_resources",
            args={},
            reason="limit",
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            used=20,
            limit=20,
            role="local",
            turn_id="t-quota",
            model_call_id="mc-retry",
            ts="2026-10-20T10:01:03Z",
        )

        report = compute_sli_report(
            engine,
            env="eval",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t04",
        )
        assert report.physical_model_attempts == 2
        assert report.logical_model_calls_with_reply == 1
        assert report.valid_denominator == 1
        assert report.valid_numerator == 1
        assert report.valid_pct == pytest.approx(100.0)
        assert report.preflight_not_sent_count == 1
        assert report.executed_tool_calls == 0
        assert report.rejected_tool_calls == 1
        assert report.incomplete_metrics == {}
    finally:
        engine.dispose()


def test_u_p3_t05_infra_normal_close_model_limit_and_unclosed_session(tmp_path: Path) -> None:
    """U-P3-T05: Normal close after infra error + model_limit close + unclosed session -> 100%, 2 closed, 1 unclosed."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't05.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="client", series_id="series-t05")

        # 1. Session with handle infra error closed cleanly (not internal_error).
        store.open_session("s-infra-ok", mode="work", ts="2026-10-20T10:00:00Z")
        store.record_tool_finished(
            "s-infra-ok",
            call_id="c-infra",
            name="delegate",
            args={"server-name": "web-01"},
            outcome="error",
            error={
                "code": "infra",
                "subcode": "unreachable",
                "comment": "Хост недоступен по SSH.",
                "example": "Проверьте доступность web-01.",
            },
            run_id=None,
            ts="2026-10-20T10:00:10Z",
        )
        store.close_session("s-infra-ok", reason="answer_limit", ts="2026-10-20T10:01:00Z")

        # 2. Session closed by model ceiling (`model_limit`) -> not a crash.
        store.open_session("s-ceiling", mode="work", ts="2026-10-20T11:00:00Z")
        store.close_session("s-ceiling", reason="model_limit", ts="2026-10-20T11:05:00Z")

        # 3. Session opened without any recorded `session.closed`.
        store.open_session("s-unclosed", mode="work", ts="2026-10-20T12:00:00Z")

        report = compute_sli_report(
            engine,
            env="client",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t05",
        )
        assert report.completed_pct == pytest.approx(100.0)
        assert report.completed_numerator == 2
        assert report.closed_sessions_count == 2
        assert report.opened_sessions_count == 3
        assert report.unclosed_sessions_count == 1
        assert report.unclosed_session_ids == ("s-unclosed",)
        assert report.incomplete_metrics == {}
    finally:
        engine.dispose()


def test_u_p3_t06_utc_boundaries_series_env_fixture_exclusion_and_empty_week(
    tmp_path: Path,
) -> None:
    """U-P3-T06: [from_utc, to_utc), series_id, env, fixture exclusions, and empty period semantics."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't06.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="client", series_id="week-43")

        from_utc = "2026-10-19T00:00:00Z"
        to_utc = "2026-10-26T00:00:00Z"

        # 1. INCLUDED: exact start boundary (given in +03:00 -> normalizes to 2026-10-19T00:00:00.000000Z).
        start_plus3 = datetime(2026, 10, 19, 3, 0, 0, tzinfo=timezone(timedelta(hours=3)))
        store.open_session("s-start", mode="work", ts=start_plus3)
        store.record_model_finished(
            "s-start",
            role="orchestrator",
            turn_id="t-start",
            model_call_id="mc-start",
            attempt_no=1,
            status="ok",
            elapsed_ns=500_000_000,
            expected_tool=True,
            format_valid=True,
            ts=start_plus3,
        )
        store.close_session("s-start", reason="stopped", ts=start_plus3)

        # 2. EXCLUDED: exact end boundary `to_utc` (half-open interval [from, to)).
        store.open_session("s-end", mode="work", ts=to_utc)
        store.record_model_finished(
            "s-end",
            role="orchestrator",
            turn_id="t-end",
            model_call_id="mc-end",
            attempt_no=1,
            status="ok",
            elapsed_ns=500_000_000,
            expected_tool=True,
            format_valid=False,
            ts=to_utc,
        )
        store.close_session("s-end", reason="internal_error", ts=to_utc)

        # 3. EXCLUDED: foreign series_id inside target UTC window.
        store.open_session("s-foreign-series", mode="work", ts="2026-10-20T12:00:00Z", series_id="week-42")
        store.record_model_finished(
            "s-foreign-series",
            role="local",
            turn_id="t-fs",
            model_call_id="mc-fs",
            attempt_no=1,
            status="ok",
            elapsed_ns=500_000_000,
            expected_tool=True,
            format_valid=False,
            ts="2026-10-20T12:00:01Z",
            series_id="week-42",
        )
        store.close_session(
            "s-foreign-series",
            reason="internal_error",
            ts="2026-10-20T12:00:02Z",
            series_id="week-42",
        )

        # 4. EXCLUDED: different env (`eval`) inside target UTC window & series.
        store.open_session("s-other-env", mode="work", ts="2026-10-21T12:00:00Z", env="eval")
        store.record_model_finished(
            "s-other-env",
            role="local",
            turn_id="t-oe",
            model_call_id="mc-oe",
            attempt_no=1,
            status="ok",
            elapsed_ns=500_000_000,
            expected_tool=True,
            format_valid=False,
            ts="2026-10-21T12:00:01Z",
            env="eval",
        )
        store.close_session("s-other-env", reason="internal_error", ts="2026-10-21T12:00:02Z", env="eval")

        # 5. EXCLUDED: instructional fixture (`is_fixture=True`) with same env & series inside window.
        store.open_session(
            "s-fixture",
            mode="work",
            ts="2026-10-22T12:00:00Z",
            is_fixture=True,
            fixture_ref="tutorial-week",
        )
        store.record_model_finished(
            "s-fixture",
            role="local",
            turn_id="t-fix",
            model_call_id="mc-fix",
            attempt_no=1,
            status="ok",
            elapsed_ns=500_000_000,
            expected_tool=True,
            format_valid=False,
            is_fixture=True,
            fixture_ref="tutorial-week",
            ts="2026-10-22T12:00:01Z",
        )
        store.close_session(
            "s-fixture",
            reason="internal_error",
            ts="2026-10-22T12:00:02Z",
            is_fixture=True,
            fixture_ref="tutorial-week",
        )

        report = compute_sli_report(
            engine,
            env="client",
            from_utc=from_utc,
            to_utc=to_utc,
            series_id="week-43",
        )
        # ONLY the start-boundary event entered!
        assert report.valid_denominator == 1
        assert report.valid_numerator == 1
        assert report.valid_pct == pytest.approx(100.0)
        assert report.closed_sessions_count == 1
        assert report.opened_sessions_count == 1
        assert report.completed_pct == pytest.approx(100.0)
        assert report.dislikes == 0

        # Empty week: both percentages NULL, dislikes == 0, no incompleteness errors.
        empty_report = compute_sli_report(
            engine,
            env="client",
            from_utc="2026-11-02T00:00:00Z",
            to_utc="2026-11-09T00:00:00Z",
            series_id="week-43",
        )
        assert empty_report.valid_pct is None
        assert empty_report.completed_pct is None
        assert empty_report.dislikes == 0
        assert empty_report.valid_denominator == 0
        assert empty_report.closed_sessions_count == 0
        assert empty_report.incomplete_metrics == {}
    finally:
        engine.dispose()


def test_u_p3_t07_independent_sli_incompleteness_on_field_corruption(tmp_path: Path) -> None:
    """U-P3-T07: Corrupting one SLI's required field makes ONLY that SLI NULL with explicit diagnosis."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't07.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="client", series_id="series-t07")

        store.open_session("s-1", mode="work", ts="2026-10-20T10:00:00Z")
        m_pos = store.record_model_finished(
            "s-1",
            role="local",
            turn_id="t-1",
            model_call_id="mc-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=1_000_000_000,
            expected_tool=True,
            format_valid=True,
            ts="2026-10-20T10:00:05Z",
        )
        msg_id, _ = store.record_message("s-1", speaker="assistant", text="Готово", ts="2026-10-20T10:00:10Z")
        c_pos = store.close_session("s-1", reason="stopped", ts="2026-10-20T10:00:20Z")
        fb = store.record_feedback(
            "s-1",
            command_id="cmd-fb-1",
            message_id=msg_id,
            rating="down",
            ts="2026-10-20T10:00:30Z",
        )

        # Save original payloads so we can corrupt one field at a time and restore cleanly.
        with engine.connect() as conn:
            orig_model_payload = str(
                conn.execute(
                    text("SELECT payload FROM journal_events WHERE event_id = :eid"),
                    {"eid": m_pos.event_id},
                ).scalar_one()
            )
            orig_close_payload = str(
                conn.execute(
                    text("SELECT payload FROM journal_events WHERE event_id = :eid"),
                    {"eid": c_pos.event_id},
                ).scalar_one()
            )
            orig_fb_payload = str(
                conn.execute(
                    text("SELECT payload FROM journal_events WHERE event_id = :eid"),
                    {"eid": fb.position.event_id},
                ).scalar_one()
            )

        def _query() -> object:
            return compute_sli_report(
                engine,
                env="client",
                from_utc="2026-10-20T00:00:00Z",
                to_utc="2026-10-21T00:00:00Z",
                series_id="series-t07",
            )

        baseline = compute_sli_report(
            engine,
            env="client",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t07",
        )
        assert baseline.valid_pct == pytest.approx(100.0)
        assert baseline.completed_pct == pytest.approx(100.0)
        assert baseline.dislikes == 1

        # (a) Corrupt attempt status -> ONLY valid_pct becomes NULL.
        bad_status = json.loads(orig_model_payload)
        bad_status["status"] = "corrupted_unknown_status"
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                {"p": json.dumps(bad_status), "eid": m_pos.event_id},
            )
        r_status = compute_sli_report(
            engine,
            env="client",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t07",
        )
        assert r_status.valid_pct is None
        assert "valid_pct" in r_status.incomplete_metrics
        assert "invalid_or_missing_model_status" in r_status.incomplete_metrics["valid_pct"]
        assert r_status.completed_pct == pytest.approx(100.0)
        assert r_status.dislikes == 1

        # Restore status; (b1) corrupt required format_valid (remove mdv row & null format_valid).
        bad_fv = json.loads(orig_model_payload)
        bad_fv["format_valid"] = None
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM model_dispatch_validations"))
            conn.execute(
                text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                {"p": json.dumps(bad_fv), "eid": m_pos.event_id},
            )
        r_fv = compute_sli_report(
            engine,
            env="client",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t07",
        )
        assert r_fv.valid_pct is None
        assert "missing_or_invalid_format_valid" in r_fv.incomplete_metrics["valid_pct"]
        assert r_fv.completed_pct == pytest.approx(100.0)
        assert r_fv.dislikes == 1

        # (b2) Corrupt expected_tool to NULL -> ONLY valid_pct becomes NULL.
        bad_exp = json.loads(orig_model_payload)
        bad_exp["expected_tool"] = None
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                {"p": json.dumps(bad_exp), "eid": m_pos.event_id},
            )
        r_exp = compute_sli_report(
            engine,
            env="client",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t07",
        )
        assert r_exp.valid_pct is None
        assert "missing_or_invalid_expected_tool" in r_exp.incomplete_metrics["valid_pct"]
        assert r_exp.completed_pct == pytest.approx(100.0)
        assert r_exp.dislikes == 1

        # Restore model row & dispatch validation row; (c) corrupt close reason -> ONLY completed_pct becomes NULL.
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                {"p": orig_model_payload, "eid": m_pos.event_id},
            )
            conn.execute(
                text(
                    "INSERT INTO model_dispatch_validations "
                    "(scope_kind, scope_id, model_call_id, format_valid, fmt_json, fmt_schema, executed, ts) "
                    "VALUES ('session', 's-1', 'mc-1', 1, NULL, NULL, NULL, '2026-10-20T10:00:05.000000Z')"
                )
            )
            conn.execute(
                text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                {"p": json.dumps({"reason": "bogus_reason"}), "eid": c_pos.event_id},
            )
        r_close = compute_sli_report(
            engine,
            env="client",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t07",
        )
        assert r_close.completed_pct is None
        assert "completed_pct" in r_close.incomplete_metrics
        assert "missing_or_invalid_close_reason" in r_close.incomplete_metrics["completed_pct"]
        assert r_close.valid_pct == pytest.approx(100.0)
        assert r_close.dislikes == 1

        # Restore close row; (d) corrupt feedback rating -> ONLY dislikes becomes NULL.
        bad_fb = json.loads(orig_fb_payload)
        bad_fb["rating"] = "neutral_invalid"
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                {"p": orig_close_payload, "eid": c_pos.event_id},
            )
            conn.execute(
                text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                {"p": json.dumps(bad_fb), "eid": fb.position.event_id},
            )
        r_fb = compute_sli_report(
            engine,
            env="client",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t07",
        )
        assert r_fb.dislikes is None
        assert "dislikes" in r_fb.incomplete_metrics
        assert "missing_or_invalid_feedback_rating" in r_fb.incomplete_metrics["dislikes"]
        assert r_fb.valid_pct == pytest.approx(100.0)
        assert r_fb.completed_pct == pytest.approx(100.0)
        assert _query() == r_fb

        # Verify explicit JSON null values for status, close reason, and feedback rating also trigger NULL.
        null_fb = json.loads(orig_fb_payload)
        null_fb["rating"] = None
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                {"p": json.dumps(null_fb), "eid": fb.position.event_id},
            )
        r_null_fb = compute_sli_report(
            engine,
            env="client",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t07",
        )
        assert r_null_fb.dislikes is None
        assert r_null_fb.valid_pct == pytest.approx(100.0)
        assert r_null_fb.completed_pct == pytest.approx(100.0)
    finally:
        engine.dispose()


def test_u_p3_t08_separate_p50_p95_latencies_and_minimal_path_budget(tmp_path: Path) -> None:
    """U-P3-T08: Separate P50/P95 series (300 s sessions, 2 s attempts, 100 s minimal path <= 120 s budget)."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't08.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        base_dt = datetime(2026, 10, 20, 10, 0, 0, tzinfo=UTC)

        # Series 1: closed sessions lasting exactly 300 s.
        for idx in range(3):
            sid = f"sess-dur-{idx}"
            t0 = base_dt + timedelta(minutes=idx * 10)
            store.open_session(sid, mode="work", ts=t0, series_id="series-sessions")
            store.close_session(
                sid,
                reason="stopped",
                ts=t0 + timedelta(seconds=300),
                series_id="series-sessions",
            )

        # Series 2: physical model attempts each 2 s (including a retried logical call of 2 + 2 = 4 s).
        store.open_session("sess-att", mode="work", ts=base_dt, series_id="series-attempts")
        for idx in range(3):
            store.record_model_finished(
                "sess-att",
                role="local",
                turn_id=f"t-{idx}",
                model_call_id=f"mc-single-{idx}",
                attempt_no=1,
                status="ok",
                elapsed_ns=2_000_000_000,
                expected_tool=True,
                format_valid=True,
                ts=base_dt + timedelta(seconds=10 + idx * 5),
                series_id="series-attempts",
            )
        # Retried logical call: two 2 s attempts under one model_call_id -> logical = 4 s, physical = 2 s each.
        store.record_model_finished(
            "sess-att",
            role="local",
            turn_id="t-retry",
            model_call_id="mc-retried",
            attempt_no=1,
            status="network",
            elapsed_ns=2_000_000_000,
            expected_tool=True,
            format_valid=None,
            ts=base_dt + timedelta(seconds=40),
            series_id="series-attempts",
        )
        store.record_model_finished(
            "sess-att",
            role="local",
            turn_id="t-retry",
            model_call_id="mc-retried",
            attempt_no=2,
            status="ok",
            elapsed_ns=2_000_000_000,
            expected_tool=True,
            format_valid=True,
            ts=base_dt + timedelta(seconds=43),
            series_id="series-attempts",
        )

        # Series 3: minimal working path turns (1 agent run, 1 handle read, 4 model calls, 0 clarifications;
        # prompt -> answer = 100 s inside a longer 500 s open chat!).
        for idx in range(3):
            sid = f"sess-min-{idx}"
            t_open = base_dt + timedelta(hours=idx)
            t_prompt = t_open + timedelta(seconds=30)
            store.open_session(sid, mode="work", ts=t_open, series_id="series-minimal")
            store.record_message(
                sid,
                speaker="user",
                text="Проверь свободное место",
                ts=t_prompt,
                series_id="series-minimal",
            )
            # Call 1 (orchestrator -> delegate)
            store.record_model_finished(
                sid,
                role="orchestrator",
                turn_id="t-1",
                model_call_id="mc-1",
                attempt_no=1,
                status="ok",
                elapsed_ns=2_000_000_000,
                expected_tool=True,
                format_valid=True,
                ts=t_prompt + timedelta(seconds=10),
                series_id="series-minimal",
            )
            store.record_agent_started(
                sid,
                run_id="run-1",
                parent_call_id="del-1",
                server_id="srv-1",
                task="Проверь диски",
                ts=t_prompt + timedelta(seconds=15),
                series_id="series-minimal",
            )
            # Call 2 (local -> host.volumes_usage)
            store.record_model_finished(
                sid,
                role="local",
                turn_id="t-2",
                model_call_id="mc-2",
                attempt_no=1,
                status="ok",
                elapsed_ns=2_000_000_000,
                expected_tool=True,
                format_valid=True,
                run_id="run-1",
                ts=t_prompt + timedelta(seconds=30),
                series_id="series-minimal",
            )
            store.record_tool_finished(
                sid,
                call_id="read-1",
                name="host.volumes_usage",
                args={},
                outcome="ok",
                result={
                    "data": [{"volume": "/", "used_pct": 55}],
                    "observed_at": "2026-10-20T10:01:00Z",
                    "warnings": [],
                    "truncated": False,
                },
                role="local",
                turn_id="t-2",
                run_id="run-1",
                model_call_id="mc-2",
                ts=t_prompt + timedelta(seconds=40),
                series_id="series-minimal",
            )
            # Call 3 (local -> answer)
            store.record_model_finished(
                sid,
                role="local",
                turn_id="t-3",
                model_call_id="mc-3",
                attempt_no=1,
                status="ok",
                elapsed_ns=2_000_000_000,
                expected_tool=True,
                format_valid=True,
                run_id="run-1",
                ts=t_prompt + timedelta(seconds=65),
                series_id="series-minimal",
            )
            # Call 4 (orchestrator -> answer-user)
            store.record_model_finished(
                sid,
                role="orchestrator",
                turn_id="t-4",
                model_call_id="mc-4",
                attempt_no=1,
                status="ok",
                elapsed_ns=2_000_000_000,
                expected_tool=True,
                format_valid=True,
                ts=t_prompt + timedelta(seconds=95),
                series_id="series-minimal",
            )
            store.record_message(
                sid,
                speaker="assistant",
                text="На томе / занято 55 %.",
                role="orchestrator",
                turn_id="t-4",
                model_call_id="mc-4",
                ts=t_prompt + timedelta(seconds=100),
                series_id="series-minimal",
            )
            # Session remains open much longer (500 s) -> MUST NOT affect minimal path duration!
            store.close_session(
                sid,
                reason="new_chat",
                ts=t_open + timedelta(seconds=500),
                series_id="series-minimal",
            )

        # Add a non-minimal turn with clarification question (250 s) -> MUST be excluded from minimal_work_path!
        store.open_session("sess-clarify", mode="work", ts=base_dt, series_id="series-minimal")
        store.record_message("sess-clarify", speaker="user", text="Проверь сервер", ts=base_dt + timedelta(seconds=1), series_id="series-minimal")
        store.record_question(
            "sess-clarify",
            wait_id="w-1",
            text="Какой сервер?",
            options=["srv-1", "srv-2"],
            ts=base_dt + timedelta(seconds=10),
            series_id="series-minimal",
        )
        store.record_agent_started("sess-clarify", run_id="r-c", parent_call_id="d-c", server_id="srv-1", task="x", ts=base_dt + timedelta(seconds=20), series_id="series-minimal")
        store.record_tool_finished(
            "sess-clarify",
            call_id="c-c",
            name="host.now_resources",
            args={},
            outcome="ok",
            result={"data": [], "observed_at": "2026-10-20T10:01:00Z", "warnings": [], "truncated": False},
            run_id="r-c",
            ts=base_dt + timedelta(seconds=30),
            series_id="series-minimal",
        )
        for k in range(1, 5):
            store.record_model_finished(
                "sess-clarify",
                role="local",
                turn_id=f"tc-{k}",
                model_call_id=f"mcc-{k}",
                attempt_no=1,
                status="ok",
                elapsed_ns=2_000_000_000,
                expected_tool=True,
                format_valid=True,
                ts=base_dt + timedelta(seconds=40 + k),
                series_id="series-minimal",
            )
        store.record_message("sess-clarify", speaker="assistant", text="Готово", ts=base_dt + timedelta(seconds=251), series_id="series-minimal")

        from_utc = "2026-10-20T00:00:00Z"
        to_utc = "2026-10-21T00:00:00Z"

        rep_sessions = compute_latency_stats(engine, env="eval", from_utc=from_utc, to_utc=to_utc, series_id="series-sessions")
        assert rep_sessions.sessions.unit == "seconds"
        assert rep_sessions.sessions.method == "linear_interpolation"
        assert rep_sessions.sessions.sample_size == 3
        assert rep_sessions.sessions.p50_s == pytest.approx(300.0)
        assert rep_sessions.sessions.p95_s == pytest.approx(300.0)
        assert rep_sessions.sessions.budget_p95_s is None
        assert rep_sessions.sessions.within_budget is None

        rep_attempts = compute_latency_stats(engine, env="eval", from_utc=from_utc, to_utc=to_utc, series_id="series-attempts")
        assert rep_attempts.model_physical_attempts.observation_unit == "physical_attempt"
        assert rep_attempts.model_physical_attempts.sample_size == 5
        assert rep_attempts.model_physical_attempts.p50_s == pytest.approx(2.0)
        assert rep_attempts.model_physical_attempts.p95_s == pytest.approx(2.0)
        assert rep_attempts.model_physical_attempts.budget_p95_s is None
        assert rep_attempts.model_physical_attempts.within_budget is None
        assert rep_attempts.model_logical_calls.observation_unit == "logical_call"
        assert rep_attempts.model_logical_calls.sample_size == 4
        assert rep_attempts.model_logical_calls.max_s == pytest.approx(4.0)
        assert rep_attempts.model_logical_calls.budget_p95_s is None

        rep_minimal = compute_latency_stats(engine, env="eval", from_utc=from_utc, to_utc=to_utc, series_id="series-minimal")
        assert rep_minimal.minimal_work_path.sample_size == 3
        assert rep_minimal.minimal_work_path.excluded_count == 1  # clarified turn excluded!
        assert rep_minimal.minimal_work_path.p50_s == pytest.approx(100.0)
        assert rep_minimal.minimal_work_path.p95_s == pytest.approx(100.0)
        assert rep_minimal.minimal_work_path.budget_p95_s == pytest.approx(MINIMAL_PATH_P95_BUDGET_S)
        assert rep_minimal.minimal_work_path.within_budget is True
        # Meanwhile the same series' closed sessions were 500 s, unaffected by the 120 s budget!
        assert rep_minimal.sessions.p50_s == pytest.approx(500.0)
        assert rep_minimal.sessions.budget_p95_s is None

        # Verify >120 s minimal path exceeds budget (`within_budget=False`) and linear percentile interpolation.
        rep_strict_budget = compute_latency_stats(
            engine,
            env="eval",
            from_utc=from_utc,
            to_utc=to_utc,
            series_id="series-minimal",
            minimal_path_budget_s=90.0,
        )
        assert rep_strict_budget.minimal_work_path.within_budget is False
        assert compute_percentile([50.0, 10.0, 40.0, 20.0, 30.0], 0.50) == pytest.approx(30.0)
        assert compute_percentile([50.0, 10.0, 40.0, 20.0, 30.0], 0.95) == pytest.approx(48.0)
    finally:
        engine.dispose()


def test_u_p3_t09_role_input_lengths_gpu_cost_coverage_and_rd003_default(tmp_path: Path) -> None:
    """U-P3-T09: Role input lengths (1000/2000), 72 s GPU @ $0.35/h (0.02 h, $0.007), unmeasured NULL, 1/2 coverage."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't09.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval", series_id="series-t09")

        # Session 1: orchestrator input 1000 tokens + local input 2000 tokens, total 72 s measured GPU time.
        store.open_session("s-gpu", mode="work", ts="2026-10-20T10:00:00Z")
        store.record_model_finished(
            "s-gpu",
            role="orchestrator",
            turn_id="t-orch",
            model_call_id="mc-orch",
            attempt_no=1,
            status="ok",
            elapsed_ns=40_000_000_000,
            expected_tool=True,
            format_valid=True,
            input_tokens=1000,
            gpu_time_ns=36_000_000_000,  # 36 s
            ts="2026-10-20T10:00:40Z",
        )
        store.record_model_finished(
            "s-gpu",
            role="local",
            turn_id="t-local",
            model_call_id="mc-local",
            attempt_no=1,
            status="ok",
            elapsed_ns=45_000_000_000,
            expected_tool=True,
            format_valid=True,
            input_tokens=2000,
            gpu_ns=36_000_000_000,  # +36 s -> 72 s total
            ts="2026-10-20T10:01:25Z",
        )
        store.close_session("s-gpu", reason="answer_limit", ts="2026-10-20T10:02:00Z")

        # Session 2: ONLY client elapsed_ns and Ollama engine durations (NO measured GPU time!).
        store.open_session("s-no-gpu", mode="work", ts="2026-10-20T11:00:00Z")
        store.record_model_finished(
            "s-no-gpu",
            role="inspector",
            turn_id="t-insp",
            model_call_id="mc-insp",
            attempt_no=1,
            status="ok",
            elapsed_ns=90_000_000_000,
            expected_tool=True,
            format_valid=True,
            total_duration=80_000_000_000,
            load_duration=5_000_000_000,
            prompt_eval_duration=25_000_000_000,
            eval_duration=50_000_000_000,
            gpu_ns=None,
            ts="2026-10-20T11:01:30Z",
        )
        store.close_session("s-no-gpu", reason="stopped", ts="2026-10-20T11:02:00Z")

        # Check U-P3-T09 explicit rate $0.35/hour.
        rep_035 = compute_resource_stats(
            engine,
            env="eval",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t09",
            gpu_hourly_rate_usd=0.35,
        )
        assert rep_035.role_input_lengths["orchestrator"].values == (1000,)
        assert rep_035.role_input_lengths["orchestrator"].avg_tokens == pytest.approx(1000.0)
        assert rep_035.role_input_lengths["local"].values == (2000,)
        assert rep_035.role_input_lengths["local"].avg_tokens == pytest.approx(2000.0)

        s1 = rep_035.session_gpu_costs["s-gpu"]
        assert s1.gpu_seconds == pytest.approx(72.0)
        assert s1.gpu_hours == pytest.approx(0.02)
        assert s1.cost_usd == pytest.approx(0.007)
        assert s1.gpu_measurement_complete is True

        s2 = rep_035.session_gpu_costs["s-no-gpu"]
        assert s2.gpu_seconds is None
        assert s2.gpu_hours is None
        assert s2.cost_usd is None
        assert s2.gpu_measurement_complete is False

        assert rep_035.gpu_measured_sessions == 1
        assert rep_035.total_sessions == 2
        assert rep_035.gpu_coverage_ratio == pytest.approx(0.5)
        assert rep_035.gpu_coverage_label == "1/2"
        assert rep_035.measured_gpu_hours == pytest.approx(0.02)
        assert rep_035.measured_cost_usd == pytest.approx(0.007)
        # Full sample total remains NULL because coverage is incomplete (1/2).
        assert rep_035.total_gpu_hours is None
        assert rep_035.total_cost_usd is None

        # Check RD-003 default rate ($0.50/hour): 0.02 GPU-h * $0.50/h = $0.010.
        rep_default = compute_resource_stats(
            engine,
            env="eval",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t09",
        )
        assert rep_default.gpu_hourly_rate_usd == pytest.approx(0.50)
        assert rep_default.session_gpu_costs["s-gpu"].cost_usd == pytest.approx(0.010)
        assert rep_default.session_gpu_costs["s-no-gpu"].cost_usd is None

        # Unknown tariff (`gpu_hourly_rate_usd=None`) keeps gpu_hours while setting cost_usd to NULL.
        rep_no_rate = compute_resource_stats(
            engine,
            env="eval",
            from_utc="2026-10-20T00:00:00Z",
            to_utc="2026-10-21T00:00:00Z",
            series_id="series-t09",
            gpu_hourly_rate_usd=None,
        )
        assert rep_no_rate.session_gpu_costs["s-gpu"].gpu_hours == pytest.approx(0.02)
        assert rep_no_rate.session_gpu_costs["s-gpu"].cost_usd is None
        assert rep_no_rate.measured_cost_usd is None

        # Full coverage series (100% measured, including gpu_ms payload support) sets total_gpu_hours & total_cost_usd.
        store.open_session("s-full-gpu", mode="work", ts="2026-10-22T10:00:00Z", series_id="series-full-gpu")
        store.record_model_finished(
            "s-full-gpu",
            role="local",
            turn_id="t-fg",
            model_call_id="mc-fg",
            attempt_no=1,
            status="ok",
            elapsed_ns=10_000_000_000,
            expected_tool=True,
            format_valid=True,
            input_tokens=1500,
            gpu_ns=36_000_000_000,  # 0.01 GPU-h
            ts="2026-10-22T10:00:10Z",
            series_id="series-full-gpu",
        )
        rep_full = compute_resource_stats(
            engine,
            env="eval",
            from_utc="2026-10-22T00:00:00Z",
            to_utc="2026-10-23T00:00:00Z",
            series_id="series-full-gpu",
        )
        assert rep_full.gpu_coverage_label == "1/1"
        assert rep_full.gpu_coverage_ratio == pytest.approx(1.0)
        assert rep_full.total_gpu_hours == pytest.approx(0.01)
        assert rep_full.total_cost_usd == pytest.approx(0.005)
    finally:
        engine.dispose()
